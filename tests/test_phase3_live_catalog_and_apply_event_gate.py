"""
ORDURA Phase 3 Backend Prep — Live PostgreSQL 18.4 Verification Gate Suite.

Prepared in `Stage A — Live Test Authoring (Offline Only)` per approved:
- `docs/planning/ordura_phase3_backend_prep_plan_v1.0.3.md` (§8.2)
- `ORDURA — Phase 3 Backend Prep: Live PostgreSQL Verification Plan v1.1.1 (Remediated)`

Scope & Security Guardrails:
- Executes EXCLUSIVELY against isolated PostgreSQL 18.4 (`127.0.0.1:15432 / ordura_test`)
  under explicit least-privilege role DSNs validated by frozen `tests/db_guard.py` and
  `tests/conftest.py::PER_TEST_REQUIRED_DSNS` (`F-14` Fail-Closed Default-Require).
- NEVER executed during Offline runs (`--collect-only` only in Stage A; ZERO module-level
  DB connections or app engine initialization).
- NEVER touches `ordura_dev` or port `5432`.
- NEVER requires `ORDURA_BOOTSTRAP_ADMIN_URL` or superuser `postgres` (all negative FK and
  Append-Only trigger probes run strictly as non-superuser `ordura_migrator` via
  transaction-local RLS-aware temporary policies inside rolled-back transactions).
- NEVER executes `DROP DATABASE`, `CREATE DATABASE`, `DISABLE TRIGGER`, `NO FORCE RLS`,
  `BYPASSRLS`, or `session_replication_role` (disposable `REV_006` clean restore remains
  isolated in separately authorized `Stage B2`).

Covered Scenarios (13 Live Tests):
- `Stage 0` (`S0`): Read-Only Preflight (`REV_006`, `alembic check`, 8 roles LOGIN/NOLOGIN,
  3 definer memberships, `pg_database.datacl`, 24/24 `ENABLE + FORCE RLS`).
- `Track 1 — Catalog Database Security`:
  * `L1-01`: `ordura_app` exact table/column grants (`relacl`/`attacl`) + live `CatalogService`
    & `PartnerMappingService` Core SQL CRUD + `trg_touch_updated_at`.
  * `L1-02`: `FORCE RLS` fail-closed + `Alpha`/`Beta` SQL & HTTP isolation across exact 8
    catalog routes (`19` functional / `21` OpenAPI) + `BRANCH_SUPERVISOR` branch isolation
    & anti-oracle `403` + `PLATFORM_SUPER_ADMIN` `403`.
  * `L1-03`: 21 isolated `ordura_app` negative probes proving `SQLSTATE 42501` on `DELETE`
    and all protected/immutable columns under valid `Alpha` tenant context.
  * `L1-04`: `Option A` all-row partial unique indexes (`uq_pmim_scope_external_item_id`,
    `uq_pmim_scope_normalized_name`) + `uq_menu_items_tenant_sku` (`SQLSTATE 23505` -> `409`)
    + `ck_pmim_match_key_coupling` (`SQLSTATE 23514`).
  * `L1-05`: All 4 Composite FKs (`SQLSTATE 23503`) + `RLS-aware` `ordura_migrator` negative
    probe reaching `ON DELETE RESTRICT` (`fk_pmim_menu_item`, `fk_order_items_menu_item`) with
    post-`ROLLBACK` zero-residue proof.
  * `L1-06`: `ordura_worker_apply` `SELECT`-only under `FORCE RLS` + `ordura_worker_parse` /
    `ordura_worker_queue` `42501` on all `SELECT`/`INSERT`/`UPDATE`/`DELETE` (24-cell matrix).
- `Track 2 — APPLY_EVENT End-to-End`:
  * `L2-01`: Live `EXTERNAL_ID`, `NORMALIZED_NAME`, `No Fallback`, `OAD-01` Arabic/identifier
    preservation, `pmim.is_active` vs `menu_items.is_active`, store isolation, and
    `UNMAPPED_STORE -> NEEDS_REVIEW` (0 `Order Core` writes).
  * `L2-02`: `CREATED` + `ARCHIVE_AND_REPLACE` `menu_item_id` persistence + `order_content_revision_items`
    historical snapshot + `RLS-aware` `ordura_migrator` Append-Only trigger probe (`SQLSTATE P0001`
    on `UPDATE`/`DELETE`/`TRUNCATE`) with post-`ROLLBACK` zero-residue proof.
  * `L2-03`: `DUPLICATE_IGNORED`, `SAFE_BUMP`, and `STATUS_CHANGE` preserving existing
    `order_items.menu_item_id IS NULL` and `content_hash v1` after later catalog mapping creation.
  * `L2-04`: `Idempotency`, `SAVEPOINT` rollback (`UD-P2-06 Option B`), and 100% deterministic
    `L3 CAS = 0` (`LK-2`) full outer `T2` rollback via real `claim_next_job(lease_seconds=1)` +
    DB-clock polling + real `run_reaper_batch()` + full recovery.
  * `L2-05`: Repeatable `L1/L2` concurrency with exact 64-bit `hashtextextended(ordering_key, 0)`
    `pg_locks` contention proof (holder PID + 3 blocked peers) + 14-way `asyncio.Barrier`
    multi-key + concurrent `ordura_app` `PATCH` stress proving `delta_deadlocks == 0` (`40P01 = 0`).
  * `L2-06`: 4-layer `T45` (`relacl`, `attacl`, `has_table_privilege` incl. PG 18 `MAINTAIN`,
    `has_column_privilege`) + 60 live SQL `42501` worker denials + live `PARSE_RAW` zero-catalog proof.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Optional, Sequence, Tuple
import uuid

import asyncpg
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.pool import NullPool

from backend.app.api.deps import get_db
from backend.app.core.config import Settings
from backend.app.core.database import (
    create_app_async_engine,
    create_worker_session_factory,
)
from backend.app.core.exceptions import (
    LeaseLostRollbackSignal,
    TransientProcessingError,
)
from backend.app.core.rls import (
    APP_ROLE_NAME,
    WORKER_APPLY_ROLE_NAME,
    WORKER_PARSE_ROLE_NAME,
    WORKER_QUEUE_ROLE_NAME,
    worker_rls_transaction,
)
from backend.app.core.security import create_access_token, hash_password
from backend.app.main import create_application
from backend.app.schemas.catalog import (
    MenuItemCreateRequest,
    MenuItemUpdateRequest,
    PartnerMappingCreateRequest,
    PartnerMappingUpdateRequest,
)
from backend.app.schemas.ingestion import CanonicalOrderItem
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.catalog_normalization import normalize_catalog_item_name
from backend.app.services.catalog_resolution_service import resolve_order_items_catalog
from backend.app.services.catalog_service import (
    CatalogService,
    CatalogSkuConflictError,
)
from backend.app.services.order_management_service import (
    DEFAULT_ORDER_CORE_GATEWAY,
    OrderControlEnvelope,
    SqlOrderCoreGateway,
    format_utc_ms_iso,
)
from backend.app.services.partner_mapping_service import (
    PartnerMappingConflictError,
    PartnerMappingService,
)
from backend.app.workers.apply_event_processor import execute_apply_event
from backend.app.workers.lifecycle import (
    ClaimedJob,
    claim_next_job,
    record_transient_failure,
)
from backend.app.workers.maintenance import (
    check_slice4_invariants,
    run_reaper_batch,
)
from backend.app.workers.parse_raw_processor import execute_parse_raw
from tests.conftest import (
    require_test_alembic_database_url,
    require_test_app_database_url,
    require_test_worker_database_url,
)
from tests.db_guard import (
    assert_safe_live_db,
    assert_safe_test_db_url,
    get_expected_isolated_port,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

REV_006 = "b2c3d4e5f606"

EXPECTED_REV006_LOGIN_ROLES: frozenset[str] = frozenset(
    {
        "ordura_migrator",
        "ordura_app",
        "ordura_worker_queue",
        "ordura_worker_parse",
        "ordura_worker_apply",
    }
)
EXPECTED_REV006_NOLOGIN_ROLES: frozenset[str] = frozenset(
    {
        "ordura_definer_order_core",
        "ordura_definer_releaser",
        "ordura_definer_auth",
    }
)
EXPECTED_REV006_ALL_ROLES: frozenset[str] = (
    EXPECTED_REV006_LOGIN_ROLES | EXPECTED_REV006_NOLOGIN_ROLES
)
EXPECTED_REV006_TEMP_ROLES: frozenset[str] = frozenset(
    {
        "ordura_app",
        "ordura_worker_queue",
        "ordura_worker_apply",
    }
)
EXPECTED_REV006_MEMBERSHIPS: frozenset[tuple[str, str, bool, bool, bool]] = frozenset(
    {
        ("ordura_definer_order_core", "ordura_migrator", False, True, False),
        ("ordura_definer_releaser", "ordura_migrator", False, True, False),
        ("ordura_definer_auth", "ordura_migrator", False, True, False),
    }
)
EXPECTED_REV006_24_APP_TABLES: frozenset[str] = frozenset(
    {
        "tenants",
        "branches",
        "users",
        "user_branch_assignments",
        "delivery_partners",
        "partner_api_credentials",
        "branch_partner_mappings",
        "security_audit_logs",
        "integrations",
        "source_status_mapping_versions",
        "source_status_mapping_entries",
        "source_configs",
        "raw_events",
        "processing_jobs",
        "job_attempt_history",
        "orders",
        "order_items",
        "order_status_history",
        "order_content_revisions",
        "order_content_revision_items",
        "menu_items",
        "partner_menu_item_mappings",
        "auth_sessions",
        "auth_refresh_tokens",
    }
)
EXPECTED_8_CATALOG_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/v1/catalog/items"),
        ("GET", "/api/v1/catalog/items/{menu_item_id}"),
        ("POST", "/api/v1/catalog/items"),
        ("PATCH", "/api/v1/catalog/items/{menu_item_id}"),
        ("GET", "/api/v1/catalog/stores"),
        ("GET", "/api/v1/catalog/mappings"),
        ("POST", "/api/v1/catalog/mappings"),
        ("PATCH", "/api/v1/catalog/mappings/{mapping_id}"),
    }
)
ORDER_CORE_5_TABLES: tuple[str, ...] = (
    "orders",
    "order_items",
    "order_status_history",
    "order_content_revisions",
    "order_content_revision_items",
)


# =============================================================================
# 1. Fail-Closed Connection, Seeding, Pipeline & Invariant Helpers
# =============================================================================


def _to_asyncpg_dsn(sqlalchemy_url: str) -> str:
    return sqlalchemy_url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def _connect_role_checked(sqlalchemy_url: str, expected_role: str) -> asyncpg.Connection:
    """
    Opens a direct asyncpg connection to `127.0.0.1:15432 / ordura_test` and runs
    both pre-connect and live `tests.db_guard` identity verification (`F-14`).
    """
    expected_port = get_expected_isolated_port()
    dsn = _to_asyncpg_dsn(sqlalchemy_url)
    assert_safe_test_db_url(
        dsn,
        scope="functional",
        expected_port=expected_port,
        allowed_users={expected_role},
    )
    conn = await asyncpg.connect(dsn, timeout=10)
    try:
        await assert_safe_live_db(
            conn,
            scope="functional",
            expected_port=expected_port,
            allowed_users={expected_role},
            allowed_current_users={expected_role},
        )
    except BaseException:
        await conn.close()
        raise
    return conn


def _create_isolated_app_sf(app_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    eng = create_app_async_engine(app_url, testing=True)
    return eng, async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)


def _create_isolated_worker_sf(
    worker_url: str,
    role_name: str,
) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    return create_worker_session_factory(
        worker_url,
        expected_role=role_name,
        testing=True,
    )


async def _seed_catalog_tenant_fixture(
    app_conn: asyncpg.Connection,
    *,
    label: str,
    create_second_branch: bool = True,
    create_users: bool = False,
) -> dict[str, Any]:
    """
    Seeds an isolated `uuid4`-tagged tenant with branches, Partner A source/config/mappings,
    active integration, active trusted store mappings (`Store-1` on `B1`, optional `Store-2`
    on `B2`), and optional `RESTAURANT_ADMIN` + `BRANCH_SUPERVISOR` (assigned to `B1` only).
    """
    tag = uuid.uuid4().hex[:10]
    pw_plain = f"Ordura-P3Live-{tag}!"
    pw_hash = hash_password(pw_plain) if create_users else ""
    async with app_conn.transaction():
        await app_conn.execute(
            "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)"
        )
        tid = await app_conn.fetchval(
            "INSERT INTO public.tenants (name, slug, is_active) VALUES ($1, $2, true) RETURNING id",
            f"P3Live {label} {tag}",
            f"p3live-{label.lower()}-{tag}",
        )
        await app_conn.execute(
            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
            str(tid),
        )
        b1 = await app_conn.fetchval(
            "INSERT INTO public.branches (tenant_id, name, code, city, is_active) "
            "VALUES ($1, $2, $3, 'Riyadh', true) RETURNING id",
            tid,
            f"{label} Branch 1 {tag}",
            f"{label[:3].upper()}-B1-{tag[:6]}",
        )
        b2: Optional[uuid.UUID] = None
        if create_second_branch:
            b2 = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city, is_active) "
                "VALUES ($1, $2, $3, 'Jeddah', true) RETURNING id",
                tid,
                f"{label} Branch 2 {tag}",
                f"{label[:3].upper()}-B2-{tag[:6]}",
            )

        partner_code = f"p3live_{label.lower()}_{tag}"
        pid = await app_conn.fetchval(
            "INSERT INTO public.delivery_partners (name, code, adapter_name, is_active) "
            "VALUES ($1, $2, 'mock_partner_a', true) RETURNING id",
            f"P3Live Partner {label} {tag}",
            partner_code,
        )
        await app_conn.execute(
            "INSERT INTO public.source_status_mapping_versions (source_id, mapping_version, notes) "
            "VALUES ($1, 1, 'Phase 3 live gate v1')",
            pid,
        )
        for raw_st, can_st in (
            ("CREATED", "NEW"),
            ("ACCEPTED", "PENDING_CONFIRMATION"),
            ("COOKING", "PREPARING"),
            ("READY_FOR_PICKUP", "READY"),
            ("DISPATCHED", "OUT_FOR_DELIVERY"),
            ("COMPLETED", "DELIVERED"),
            ("CANCELED", "CANCELLED"),
        ):
            await app_conn.execute(
                "INSERT INTO public.source_status_mapping_entries "
                "(source_id, mapping_version, source_status_raw, canonical_status) "
                "VALUES ($1, 1, $2, $3)",
                pid,
                raw_st,
                can_st,
            )
        await app_conn.execute(
            "INSERT INTO public.source_configs "
            "(source_id, active_mapping_version, freshness_mode, require_freshness_token, "
            " latest_snapshot_guaranteed, declared_timezone) "
            "VALUES ($1, 1, 'VERSION', false, true, NULL)",
            pid,
        )
        iid = await app_conn.fetchval(
            "INSERT INTO public.integrations (tenant_id, source_id, is_active) "
            "VALUES ($1, $2, true) RETURNING id",
            tid,
            pid,
        )
        store_1 = f"P3-{label.upper()}-S1-{tag}"
        await app_conn.execute(
            "INSERT INTO public.branch_partner_mappings "
            "(tenant_id, branch_id, integration_id, external_store_id, is_active) "
            "VALUES ($1, $2, $3, $4, true)",
            tid,
            b1,
            iid,
            store_1,
        )
        store_2: Optional[str] = None
        if b2 is not None:
            store_2 = f"P3-{label.upper()}-S2-{tag}"
            await app_conn.execute(
                "INSERT INTO public.branch_partner_mappings "
                "(tenant_id, branch_id, integration_id, external_store_id, is_active) "
                "VALUES ($1, $2, $3, $4, true)",
                tid,
                b2,
                iid,
                store_2,
            )

        admin_uid: Optional[uuid.UUID] = None
        admin_email: Optional[str] = None
        sup_uid: Optional[uuid.UUID] = None
        sup_email: Optional[str] = None
        if create_users:
            admin_email = f"p3live.admin.{label.lower()}.{tag}@ordura.example"
            admin_uid = await app_conn.fetchval(
                "INSERT INTO public.users (tenant_id, email, hashed_password, full_name, role, is_active) "
                "VALUES ($1, $2, $3, $4, 'RESTAURANT_ADMIN', true) RETURNING id",
                tid,
                admin_email,
                pw_hash,
                f"P3Live {label} Admin",
            )
            sup_email = f"p3live.sup.{label.lower()}.{tag}@ordura.example"
            sup_uid = await app_conn.fetchval(
                "INSERT INTO public.users (tenant_id, email, hashed_password, full_name, role, is_active) "
                "VALUES ($1, $2, $3, $4, 'BRANCH_SUPERVISOR', true) RETURNING id",
                tid,
                sup_email,
                pw_hash,
                f"P3Live {label} Supervisor",
            )
            await app_conn.execute(
                "INSERT INTO public.user_branch_assignments (tenant_id, user_id, branch_id) "
                "VALUES ($1, $2, $3)",
                tid,
                sup_uid,
                b1,
            )

    return {
        "tag": tag,
        "tenant_id": tid,
        "branch_1_id": b1,
        "branch_2_id": b2,
        "partner_id": pid,
        "partner_code": partner_code,
        "integration_id": iid,
        "store_1": store_1,
        "store_2": store_2,
        "admin_user_id": admin_uid,
        "admin_email": admin_email,
        "supervisor_user_id": sup_uid,
        "supervisor_email": sup_email,
        "password_plain": pw_plain,
    }


def _make_admin_principal(seed: dict[str, Any]) -> TenantDashboardPrincipal:
    return TenantDashboardPrincipal(
        user_id=seed["admin_user_id"] or uuid.uuid4(),
        tenant_id=seed["tenant_id"],
        role="RESTAURANT_ADMIN",
        email=seed["admin_email"] or f"svc.{seed['tag']}@ordura.example",
        assigned_branch_ids=frozenset(),
    )


def _build_partner_a_upsert_payload_bytes(
    *,
    event_type: str,
    event_id: str,
    store_id: str,
    order_ref: str,
    occurred_at: str,
    placed_at: str,
    lines: Sequence[dict[str, Any]],
    total: str,
    status: Optional[str] = "CREATED",
    revision_seq: Optional[int] = 1,
) -> bytes:
    env: dict[str, Any] = {
        "event_type": event_type,
        "event_id": event_id,
        "occurred_at": occurred_at,
    }
    order: dict[str, Any] = {
        "order_ref": order_ref,
        "placed_at": placed_at,
        "currency": "SAR",
        "totals": {
            "total": total,
            "subtotal": total,
            "discount": "0.000",
            "delivery_fee": "0.000",
            "tax": "0.000",
        },
        "lines": list(lines),
    }
    if status is not None:
        order["status"] = status
    if revision_seq is not None:
        order["revision_seq"] = revision_seq
    return json.dumps(
        {"envelope": env, "merchant": {"store_id": store_id}, "order": order},
        ensure_ascii=False,
    ).encode("utf-8")


def _build_partner_a_status_payload_bytes(
    *,
    event_id: str,
    store_id: str,
    order_ref: str,
    occurred_at: str,
    status: str,
) -> bytes:
    return json.dumps(
        {
            "envelope": {
                "event_type": "ORDER_STATUS_CHANGED",
                "event_id": event_id,
                "occurred_at": occurred_at,
            },
            "merchant": {"store_id": store_id},
            "order": {
                "order_ref": order_ref,
                "status": status,
            },
        },
        ensure_ascii=False,
    ).encode("utf-8")


async def _enqueue_raw_and_parse(
    app_conn: asyncpg.Connection,
    queue_sf: async_sessionmaker[AsyncSession],
    parse_sf: async_sessionmaker[AsyncSession],
    *,
    tenant_id: uuid.UUID,
    source_id: uuid.UUID,
    integration_id: uuid.UUID,
    payload_bytes: bytes,
    worker_id: str = "p3-live-parse",
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    """
    Executes T1 (`raw_events` + `PARSE_RAW` via `ordura_app`), claims the `PARSE_RAW`
    job via `ordura_worker_queue`, runs `execute_parse_raw` via `ordura_worker_parse`,
    and returns `(raw_event_id, created_apply_job_ids)`.
    """
    sha = hashlib.sha256(payload_bytes).hexdigest()
    sig = hashlib.sha256(f"{integration_id}:{uuid.uuid4().hex}".encode("utf-8")).hexdigest()
    async with app_conn.transaction():
        await app_conn.execute(
            "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
        )
        await app_conn.execute(
            "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
            str(tenant_id),
        )
        raw_id = await app_conn.fetchval(
            "INSERT INTO public.raw_events "
            "(tenant_id, source_id, integration_id, raw_payload, payload_sha256, "
            " payload_size_bytes, filtered_headers, signature_fingerprint, derived_state) "
            "VALUES ($1, $2, $3, $4, $5, $6, '{}'::jsonb, $7, 'RECEIVED') RETURNING id",
            tenant_id,
            source_id,
            integration_id,
            payload_bytes,
            sha,
            len(payload_bytes),
            sig,
        )
        parse_job_id = await app_conn.fetchval(
            "INSERT INTO public.processing_jobs "
            "(tenant_id, source_id, integration_id, raw_event_id, job_type, state) "
            "VALUES ($1, $2, $3, $4, 'PARSE_RAW', 'QUEUED') RETURNING id",
            tenant_id,
            source_id,
            integration_id,
            raw_id,
        )

    claimed_parse = await _claim_target_job(
        queue_sf,
        target_job_id=parse_job_id,
        job_type="PARSE_RAW",
        worker_id=worker_id,
    )
    parse_res = await execute_parse_raw(claimed_parse, parse_raw_session_factory=parse_sf)
    assert parse_res.final_job_state == "SUCCEEDED", f"PARSE_RAW failed: {parse_res}"
    return raw_id, list(parse_res.created_apply_job_ids)


async def _claim_target_job(
    queue_sf: async_sessionmaker[AsyncSession],
    *,
    target_job_id: uuid.UUID,
    job_type: str,
    worker_id: str,
    lease_seconds: int = 60,
) -> ClaimedJob:
    """
    Fail-safe claim helper for `ordura_worker_queue`:
    1. Executes a read-only pre-check using the EXACT selection predicates and ordering of
       `claim_next_job()` (`WHERE state = 'QUEUED' AND run_at <= pg_catalog.clock_timestamp()
       AND job_type = :job_type ORDER BY run_at ASC, id ASC LIMIT 1`). If no ready job exists
       or a different older job sits ahead of `target_job_id`, aborts BEFORE claiming so no
       unintended job is transitioned to `RUNNING`.
    2. Invokes real `claim_next_job()`.
    3. Defense-in-depth post-claim guard: if an unexpected concurrent race still yields a job
       other than `target_job_id`, immediately releases it back out of `RUNNING` via
       `record_transient_failure()` (with testing 0-second backoff) before raising `AssertionError`,
       guaranteeing zero unintended jobs remain stuck in `RUNNING` with an active lease.
    """
    async with queue_sf() as pre_sess:
        async with worker_rls_transaction(pre_sess, expected_role=WORKER_QUEUE_ROLE_NAME):
            next_ready_id = (
                await pre_sess.execute(
                    text(
                        """
                        SELECT id
                        FROM public.processing_jobs
                        WHERE state = 'QUEUED'
                          AND run_at <= pg_catalog.clock_timestamp()
                          AND job_type = :job_type
                        ORDER BY run_at ASC, id ASC
                        LIMIT 1
                        """
                    ),
                    {"job_type": job_type},
                )
            ).scalar_one_or_none()

    if next_ready_id is None:
        raise AssertionError(
            f"Pre-claim check aborted: expected ready QUEUED {job_type} job {target_job_id}, found none."
        )
    if uuid.UUID(str(next_ready_id)) != target_job_id:
        raise AssertionError(
            f"Pre-claim check aborted BEFORE claiming: next eligible {job_type} job is "
            f"{next_ready_id} instead of target {target_job_id}. No unintended job was claimed."
        )

    claimed = await claim_next_job(
        queue_sf,
        worker_id=worker_id,
        lease_seconds=lease_seconds,
        allowed_job_types=(job_type,),  # type: ignore[arg-type]
    )
    if claimed is None:
        raise AssertionError(
            f"Expected QUEUED {job_type} job {target_job_id} to be claimable, got None."
        )
    if claimed.job_id != target_job_id:
        await record_transient_failure(
            queue_sf,
            job=claimed,
            reason_code="TRANSIENT_ERROR",
            backoff_schedule_seconds=(0, 0, 0, 0),
            settings_obj=Settings(
                _env_file=None,
                ENVIRONMENT="testing",
                JWT_SECRET_KEY="p3live-claim-cleanup-secret-0123456789",
            ),
        )
        raise AssertionError(
            f"Claimed unexpected {job_type} job {claimed.job_id} instead of target {target_job_id}; "
            "released the unintended job out of RUNNING via record_transient_failure() before failing."
        )
    return claimed


async def _assert_invariants_zero_for_tenants(
    app_conn: asyncpg.Connection,
    queue_sf: async_sessionmaker[AsyncSession],
    tenant_ids: Sequence[uuid.UUID],
) -> None:
    """
    Verifies pipeline invariants `I1, I2, I3, I5` (via `ordura_worker_queue`) and
    per-tenant `I4, I6, I7` + bidirectional `I10` (via `ordura_app` under strict RLS).
    """
    inv4 = await check_slice4_invariants(queue_sf)
    assert inv4.all_zero is True, f"Slice 4 invariants violation: {inv4}"

    for tid in tenant_ids:
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
            )
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(tid),
            )
            i4 = await app_conn.fetchval(
                """
                SELECT COUNT(*)::int FROM public.orders o
                WHERE o.tenant_id = $1
                  AND NOT EXISTS (
                      SELECT 1 FROM public.order_status_history h
                      WHERE h.tenant_id = o.tenant_id AND h.order_id = o.id
                  )
                """,
                tid,
            )
            assert i4 == 0, f"I4 violation for tenant {tid}: {i4}"

            i6 = await app_conn.fetchval(
                """
                SELECT COUNT(*)::int FROM public.processing_jobs j
                WHERE j.tenant_id = $1
                  AND j.job_type = 'APPLY_EVENT'
                  AND j.state = 'SUCCEEDED'
                  AND j.last_outcome IN ('CREATED', 'UPDATED', 'STATUS_APPLIED', 'STATUS_RECORDED_ONLY')
                  AND (j.order_id IS NULL OR NOT EXISTS (
                      SELECT 1 FROM public.orders o
                      WHERE o.tenant_id = j.tenant_id AND o.id = j.order_id
                  ))
                """,
                tid,
            )
            assert i6 == 0, f"I6 violation for tenant {tid}: {i6}"

            i7 = await app_conn.fetchval(
                """
                SELECT COUNT(*)::int FROM public.orders o
                WHERE o.tenant_id = $1
                  AND NOT EXISTS (
                      SELECT 1 FROM public.order_items oi
                      WHERE oi.tenant_id = o.tenant_id AND oi.order_id = o.id
                  )
                """,
                tid,
            )
            assert i7 == 0, f"I7 violation for tenant {tid}: {i7}"

            i10_gaps = await app_conn.fetchval(
                """
                SELECT COUNT(*)::int FROM (
                    SELECT order_id,
                           COUNT(*)::int AS cnt,
                           COUNT(DISTINCT revision_no)::int AS dcnt,
                           MIN(revision_no)::int AS min_r,
                           MAX(revision_no)::int AS max_r
                    FROM public.order_content_revisions
                    WHERE tenant_id = $1
                    GROUP BY order_id
                ) r
                WHERE r.min_r <> 1 OR r.max_r <> r.cnt OR r.dcnt <> r.cnt
                """,
                tid,
            )
            assert i10_gaps == 0, f"I10 gapless sequence violation for tenant {tid}: {i10_gaps}"

            i10_fwd = await app_conn.fetchval(
                """
                SELECT COUNT(*)::int FROM public.processing_jobs j
                WHERE j.tenant_id = $1
                  AND j.job_type = 'APPLY_EVENT'
                  AND j.state = 'SUCCEEDED'
                  AND j.last_outcome = 'UPDATED'
                  AND (
                      j.order_id IS NULL
                      OR (
                          SELECT COUNT(*)::int FROM public.order_content_revisions r
                          WHERE r.tenant_id = j.tenant_id
                            AND r.order_id = j.order_id
                            AND r.job_id = j.id
                      ) <> 1
                  )
                """,
                tid,
            )
            assert i10_fwd == 0, f"I10 forward violation for tenant {tid}: {i10_fwd}"

            i10_rev = await app_conn.fetchval(
                """
                SELECT COUNT(*)::int FROM public.order_content_revisions r
                WHERE r.tenant_id = $1
                  AND (
                      r.job_id IS NULL
                      OR NOT EXISTS (
                          SELECT 1 FROM public.processing_jobs j
                          WHERE j.tenant_id = r.tenant_id
                            AND j.id = r.job_id
                            AND j.order_id = r.order_id
                            AND j.job_type = 'APPLY_EVENT'
                            AND j.state = 'SUCCEEDED'
                            AND j.last_outcome = 'UPDATED'
                      )
                      OR (
                          SELECT COUNT(*)::int FROM public.order_content_revisions r2
                          WHERE r2.tenant_id = r.tenant_id AND r2.job_id = r.job_id
                      ) <> 1
                  )
                """,
                tid,
            )
            assert i10_rev == 0, f"I10 reverse violation for tenant {tid}: {i10_rev}"


async def _assert_zero_temp_probe_policies_and_gucs(mig_conn: asyncpg.Connection) -> None:
    """Proves ZERO `_tmp_probe_%` policies and ZERO `ordura.live_probe_*` GUCs survived ROLLBACK."""
    async with mig_conn.transaction():
        leftover_policies = await mig_conn.fetch(
            """
            SELECT tablename, policyname
            FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND (
                  policyname LIKE '_tmp_probe_%'
                  OR COALESCE(qual, '') LIKE '%live_probe_%'
                  OR COALESCE(with_check, '') LIKE '%live_probe_%'
              )
            """
        )
        assert len(leftover_policies) == 0, f"Temporary probe policies leaked: {leftover_policies}"

        for guc_name in ("ordura.live_probe_mode", "ordura.live_probe_tenant_id"):
            guc_val = await mig_conn.fetchval(
                "SELECT pg_catalog.current_setting($1, true)",
                guc_name,
            )
            assert guc_val in (None, ""), f"Transaction-local GUC {guc_name} leaked: {guc_val!r}"


# =============================================================================
# 2. Gateway Proxies for Deterministic L2-04 (`L3 CAS = 0`) & L2-05 (`L1` Proof)
# =============================================================================


class _DelegatingOrderCoreGatewayProxy:
    """Thin base proxy delegating all 5 `OrderCoreGateway` calls to `SqlOrderCoreGateway`."""

    def __init__(self, inner: SqlOrderCoreGateway = DEFAULT_ORDER_CORE_GATEWAY) -> None:
        self._inner = inner

    async def get_order_control_envelope(
        self, session: AsyncSession, **kwargs: Any
    ) -> Optional[OrderControlEnvelope]:
        return await self._inner.get_order_control_envelope(session, **kwargs)

    async def insert_new_order(
        self, session: AsyncSession, **kwargs: Any
    ) -> Tuple[bool, uuid.UUID]:
        return await self._inner.insert_new_order(session, **kwargs)

    async def record_status_event(self, session: AsyncSession, **kwargs: Any) -> bool:
        return await self._inner.record_status_event(session, **kwargs)

    async def bump_order_freshness(self, session: AsyncSession, **kwargs: Any) -> bool:
        return await self._inner.bump_order_freshness(session, **kwargs)

    async def archive_and_replace_order_content(
        self, session: AsyncSession, **kwargs: Any
    ) -> Tuple[bool, Optional[int]]:
        return await self._inner.archive_and_replace_order_content(session, **kwargs)


class _BumpSpyOrderCoreGatewayProxy(_DelegatingOrderCoreGatewayProxy):
    """
    Read-only spy proxy for `L2-03` (`SAFE_BUMP` vs `DUPLICATE_IGNORED`):
    Delegates all 5 `OrderCoreGateway` calls to the real `SqlOrderCoreGateway` while recording
    every invocation of `bump_order_freshness()` (`public.fn_t2_bump_order_freshness`) and its
    boolean return value so `L2-03` explicitly proves `0` bump calls on identical-version
    `DUPLICATE_IGNORED` and `1` successful bump call (`bumped=True`) on `SAFE_BUMP`.
    """

    def __init__(self) -> None:
        super().__init__()
        self.bump_calls: list[dict[str, Any]] = []

    async def bump_order_freshness(self, session: AsyncSession, **kwargs: Any) -> bool:
        bumped = await super().bump_order_freshness(session, **kwargs)
        self.bump_calls.append(
            {
                "order_id": kwargs.get("order_id"),
                "expected_source_version": kwargs.get("expected_source_version"),
                "new_source_version": kwargs.get("new_source_version"),
                "bumped": bumped,
            }
        )
        return bumped


class _PeerPidCapturingSessionFactory:
    """
    Thin `async_sessionmaker` wrapper for `L2-05` peer workers (`W2`, `W3`, `W4`):
    Yields the real `AsyncSession` (preserving `isinstance(..., AsyncSession)`) and intercepts
    `session.execute` strictly when `_ACQUIRE_L1_ADVISORY_LOCK_SQL` (`pg_advisory_xact_lock`)
    is about to execute inside the already-open `T2` transaction, capturing that exact pinned
    PostgreSQL connection's `pg_catalog.pg_backend_pid()` right before it blocks on `L1`.
    """

    def __init__(
        self,
        base_sf: async_sessionmaker[AsyncSession],
        *,
        peer_label: str,
        pid_registry: dict[str, int],
    ) -> None:
        self._base_sf = base_sf
        self._peer_label = peer_label
        self._pid_registry = pid_registry

    @asynccontextmanager
    async def __call__(self):
        async with self._base_sf() as session:
            orig_execute = session.execute

            async def _wrapped_execute(statement: Any, *args: Any, **kwargs: Any) -> Any:
                if "pg_advisory_xact_lock" in str(statement):
                    pid = int(
                        (
                            await orig_execute(text("SELECT pg_catalog.pg_backend_pid()"))
                        ).scalar_one()
                    )
                    self._pid_registry[self._peer_label] = pid
                return await orig_execute(statement, *args, **kwargs)

            session.execute = _wrapped_execute  # type: ignore[method-assign]
            try:
                yield session
            finally:
                session.execute = orig_execute  # type: ignore[method-assign]


class _DeterministicLeaseExpiryGatewayProxy(_DelegatingOrderCoreGatewayProxy):
    """
    Deterministic `L2-04` (`L3 CAS = 0 / LK-2`) hook:
    1. Executes the REAL `fn_t2_insert_new_order` inside `T2`'s `SAVEPOINT` (writing the order
       and resolved `order_items.menu_item_id` inside the uncommitted outer `T2` transaction).
    2. Polls PostgreSQL's own `pg_catalog.clock_timestamp() > lease_expires_at` on a separate
       `ordura_worker_queue` connection (bounded timeout, zero blind `sleep` assumption).
    3. Runs REAL `run_reaper_batch(queue_sf, backoff_schedule_seconds=(0, 0, 0, 0))` so the
       expired job transitions cleanly `RUNNING -> QUEUED` (`attempt_token = NULL`,
       `attempt_1.outcome = 'LEASE_EXPIRED'`) with ZERO lock conflict against `T2` Step 9.
    4. Returns `(True, order_id)` so Step 10 `_CAS_TRANSITION_APPLY_JOB_SQL` deterministically
       updates `0` rows (`L3 CAS = 0`) and raises `LeaseLostRollbackSignal`, triggering a full
       outer `T2` `ROLLBACK`.
    """

    def __init__(
        self,
        *,
        queue_sf: async_sessionmaker[AsyncSession],
        queue_clock_conn: asyncpg.Connection,
        target_job: ClaimedJob,
        timeout_seconds: float = 10.0,
    ) -> None:
        super().__init__()
        self._queue_sf = queue_sf
        self._queue_clock_conn = queue_clock_conn
        self._target_job = target_job
        self._timeout_seconds = timeout_seconds
        self.created_order_id_before_rollback: Optional[uuid.UUID] = None
        self.reaper_result: Any = None

    async def insert_new_order(
        self, session: AsyncSession, **kwargs: Any
    ) -> Tuple[bool, uuid.UUID]:
        inserted, order_id = await super().insert_new_order(session, **kwargs)
        assert inserted is True
        self.created_order_id_before_rollback = order_id

        # Deterministically wait until PostgreSQL's own `clock_timestamp()` passes `lease_expires_at`
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._timeout_seconds
        while True:
            expired = bool(
                await self._queue_clock_conn.fetchval(
                    "SELECT pg_catalog.clock_timestamp() > $1",
                    self._target_job.lease_expires_at,
                )
            )
            if expired:
                break
            if loop.time() >= deadline:
                raise TimeoutError(
                    "Timed out waiting for PostgreSQL clock_timestamp() to pass lease_expires_at."
                )
            await asyncio.sleep(0.05)

        # Fail-closed pre-check: ensure ZERO unrelated expired RUNNING jobs exist before invoking Reaper
        other_expired = int(
            await self._queue_clock_conn.fetchval(
                """
                SELECT COUNT(*)::int
                FROM public.processing_jobs
                WHERE state = 'RUNNING'
                  AND lease_expires_at < pg_catalog.clock_timestamp()
                  AND id <> $1
                """,
                self._target_job.job_id,
            )
        )
        assert other_expired == 0, (
            f"Pre-reaper guard aborted: found {other_expired} unrelated expired RUNNING job(s) "
            f"besides target {self._target_job.job_id}."
        )

        reaper_res = await run_reaper_batch(
            self._queue_sf,
            backoff_schedule_seconds=(0, 0, 0, 0),
            settings_obj=Settings(
                _env_file=None,
                ENVIRONMENT="testing",
                JWT_SECRET_KEY="p3live-reaper-testing-secret-0123456789",
            ),
        )
        assert reaper_res.lock_acquired is True
        assert reaper_res.requeued == 1, f"Expected exactly 1 requeued job, got {reaper_res}"
        assert reaper_res.exhausted == 0, f"Expected 0 exhausted jobs, got {reaper_res}"
        assert reaper_res.job_ids == (self._target_job.job_id,), (
            f"Expected Reaper to recover ONLY {self._target_job.job_id}, got {reaper_res.job_ids}"
        )
        self.reaper_result = reaper_res
        return inserted, order_id


class _ContentionGatewayProxy(_DelegatingOrderCoreGatewayProxy):
    """
    Repeatable `L2-05` (`L1` lock contention) hook for Worker 1:
    - Captures Worker 1's real PostgreSQL `pg_backend_pid()` on the live `T2` session while
      Worker 1 holds the exact `L1` transactional advisory lock + `SAVEPOINT`.
    - Signals `w1_holding_l1` after `fn_t2_insert_new_order` succeeds inside `T2`.
    - Awaits `release_w1` (with bounded timeout so failures never hang pytest), allowing the
      external monitor to confirm in `pg_locks` that Worker 1 is the sole holder and all 3 peer
      workers are genuinely blocked on that exact 64-bit `hashtextextended(ordering_key, 0)` key.
    """

    def __init__(
        self,
        *,
        w1_holding_l1: asyncio.Event,
        release_w1: asyncio.Event,
        timeout_seconds: float = 15.0,
    ) -> None:
        super().__init__()
        self._w1_holding_l1 = w1_holding_l1
        self._release_w1 = release_w1
        self._timeout_seconds = timeout_seconds
        self.w1_backend_pid: Optional[int] = None
        self.timeline: list[str] = []

    async def insert_new_order(
        self, session: AsyncSession, **kwargs: Any
    ) -> Tuple[bool, uuid.UUID]:
        pid = int((await session.execute(text("SELECT pg_catalog.pg_backend_pid()"))).scalar_one())
        self.w1_backend_pid = pid
        inserted, order_id = await super().insert_new_order(session, **kwargs)
        assert inserted is True
        self.timeline.append("w1_inserted_while_holding_l1")
        self._w1_holding_l1.set()
        await asyncio.wait_for(self._release_w1.wait(), timeout=self._timeout_seconds)
        self.timeline.append("w1_released_to_commit")
        return inserted, order_id


# =============================================================================
# 3. Stage 0 — Read-Only Live Preflight Gate (`REV_006`, 8 Roles, FORCE RLS)
# =============================================================================


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_p3_s0_preflight_rev006_8_roles_datacl_and_force_rls():
    """
    Stage 0 (`Read-Only Preflight`):
    - Verifies `LiveDbIdentity` on `127.0.0.1:15432 / ordura_test` across all 5 LOGIN roles.
    - Verifies `alembic_version == b2c3d4e5f606 (REV_006)` and `alembic check` (0 drift).
    - Verifies exact 8 ORDURA roles (`5 LOGIN + 3 NOLOGIN`), all 6 security flags False,
      and exact 3 `pg_auth_members` grants (`ordura_definer_* -> ordura_migrator`).
    - Verifies `pg_database.datacl` hygiene (0 PUBLIC, 0 non-owner CREATE, exact CONNECT/TEMP).
    - Verifies exact 24 application tables + `alembic_version`, all 24 with `ENABLE + FORCE RLS`.
    - Performs ZERO writes to `ordura_test`.
    """
    alembic_url = require_test_alembic_database_url()
    app_url = require_test_app_database_url()
    wq_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    wp_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)
    wa_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", WORKER_APPLY_ROLE_NAME)

    # 1. Verify live isolated identity for all 5 LOGIN roles
    conns: dict[str, asyncpg.Connection] = {}
    try:
        for role_name, role_url in (
            ("ordura_migrator", alembic_url),
            ("ordura_app", app_url),
            ("ordura_worker_queue", wq_url),
            ("ordura_worker_parse", wp_url),
            ("ordura_worker_apply", wa_url),
        ):
            conns[role_name] = await _connect_role_checked(role_url, role_name)

        mig = conns["ordura_migrator"]

        # 2. Verify REV_006 + `alembic check` (0 schema drift)
        rev = await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1")
        assert rev == REV_006, f"Expected REV_006 ({REV_006}), got {rev!r}"

        alembic_env = dict(os.environ)
        alembic_env["ALEMBIC_DATABASE_URL"] = alembic_url
        chk = subprocess.run(
            [sys.executable, "-m", "alembic", "check"],
            cwd=str(REPO_ROOT),
            env=alembic_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        assert chk.returncode == 0, f"alembic check detected drift:\n{chk.stdout}\n{chk.stderr}"

        # 3. Verify exact 8 ORDURA roles (`5 LOGIN + 3 NOLOGIN`) & exact 3 memberships
        role_rows = await mig.fetch(
            r"""
            SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb,
                   rolcanlogin, rolbypassrls, rolreplication
            FROM pg_catalog.pg_roles
            WHERE rolname LIKE 'ordura\_%' ESCAPE '\'
            ORDER BY rolname
            """
        )
        assert {r["rolname"] for r in role_rows} == set(EXPECTED_REV006_ALL_ROLES), (
            f"Expected exact 8 ORDURA roles, got {[r['rolname'] for r in role_rows]}"
        )
        for rr in role_rows:
            for flag in (
                "rolsuper",
                "rolinherit",
                "rolcreaterole",
                "rolcreatedb",
                "rolbypassrls",
                "rolreplication",
            ):
                assert rr[flag] is False, f"Unsafe {flag}=True on role {rr['rolname']}"
            expected_login = rr["rolname"] in EXPECTED_REV006_LOGIN_ROLES
            assert rr["rolcanlogin"] is expected_login, (
                f"Role {rr['rolname']} rolcanlogin={rr['rolcanlogin']}, expected {expected_login}"
            )

        mem_rows = await mig.fetch(
            r"""
            SELECT r.rolname AS roleid_granted_role,
                   m.rolname AS member_grantee_role,
                   am.inherit_option,
                   am.set_option,
                   am.admin_option
            FROM pg_catalog.pg_auth_members am
            JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
            JOIN pg_catalog.pg_roles m ON m.oid = am.member
            WHERE r.rolname LIKE 'ordura\_%' ESCAPE '\'
               OR m.rolname LIKE 'ordura\_%' ESCAPE '\'
            """
        )
        observed_memberships = {
            (
                str(m["roleid_granted_role"]),
                str(m["member_grantee_role"]),
                bool(m["inherit_option"]),
                bool(m["set_option"]),
                bool(m["admin_option"]),
            )
            for m in mem_rows
        }
        assert observed_memberships == set(EXPECTED_REV006_MEMBERSHIPS), (
            f"pg_auth_members mismatch: expected {sorted(EXPECTED_REV006_MEMBERSHIPS)}, "
            f"got {sorted(observed_memberships)}"
        )

        # 4. Verify `pg_database.datacl` hygiene (0 PUBLIC, 0 non-owner CREATE, exact CONNECT/TEMP)
        datacl_rows = await mig.fetch(
            """
            SELECT a.grantee,
                   CASE WHEN a.grantee = 0 THEN 'PUBLIC'
                        ELSE pg_catalog.pg_get_userbyid(a.grantee)
                   END AS grantee_name,
                   a.privilege_type,
                   a.is_grantable,
                   (a.grantee = d.datdba) AS is_owner
            FROM pg_catalog.pg_database d
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(d.datacl, pg_catalog.acldefault('d', d.datdba))
            ) a
            WHERE d.datname = current_database()
            """
        )
        connect_grantees: set[str] = set()
        temp_grantees: set[str] = set()
        for dr in datacl_rows:
            assert dr["grantee"] != 0 and str(dr["grantee_name"]).upper() != "PUBLIC", (
                f"Forbidden PUBLIC DB privilege on ordura_test: {dict(dr)}"
            )
            if dr["is_owner"] is True:
                continue
            assert dr["is_grantable"] is False, f"Forbidden WITH GRANT OPTION on ordura_test: {dict(dr)}"
            priv = str(dr["privilege_type"]).upper()
            assert priv != "CREATE", f"Forbidden non-owner CREATE on ordura_test: {dict(dr)}"
            assert priv in {"CONNECT", "TEMPORARY"}, f"Unexpected DB privilege: {dict(dr)}"
            if priv == "CONNECT":
                connect_grantees.add(str(dr["grantee_name"]))
            elif priv == "TEMPORARY":
                temp_grantees.add(str(dr["grantee_name"]))
        assert connect_grantees == set(EXPECTED_REV006_LOGIN_ROLES)
        assert temp_grantees == set(EXPECTED_REV006_TEMP_ROLES)

        # 5. Verify exact 24 application tables + `alembic_version`, owned by `ordura_migrator`,
        #    with `ENABLE + FORCE RLS` on all 24 app tables
        rel_rows = await mig.fetch(
            """
            SELECT c.relname,
                   pg_catalog.pg_get_userbyid(c.relowner) AS owner_name,
                   c.relrowsecurity,
                   c.relforcerowsecurity
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
            ORDER BY c.relname
            """
        )
        rel_map = {str(r["relname"]): dict(r) for r in rel_rows}
        assert "alembic_version" in rel_map
        assert rel_map["alembic_version"]["owner_name"] == "ordura_migrator"
        app_tables = {k: v for k, v in rel_map.items() if k != "alembic_version"}
        assert set(app_tables.keys()) == set(EXPECTED_REV006_24_APP_TABLES)
        for tbl_name, info in app_tables.items():
            assert info["owner_name"] == "ordura_migrator", f"Owner mismatch on {tbl_name}: {info}"
            assert info["relrowsecurity"] is True and info["relforcerowsecurity"] is True, (
                f"Missing ENABLE + FORCE RLS on {tbl_name}: {info}"
            )
    finally:
        for conn in conns.values():
            await conn.close()


# =============================================================================
# 4. Track 1 — Catalog Database Security (`L1-01` .. `L1-06`)
# =============================================================================


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_p3_l1_01_ordura_app_column_grants_and_catalog_services_crud():
    """
    L1-01:
    - Verifies exact `relacl` (table-level `SELECT` only for `ordura_app` and `ordura_worker_apply`)
      and `attacl` (exact 6/5 `menu_items` and 8/2 `partner_menu_item_mappings` columns for
      `ordura_app` only) in PostgreSQL system catalogs.
    - Runs real `CatalogService` and `PartnerMappingService` Core SQL `INSERT`/`UPDATE` as
      `ordura_app` under `FORCE RLS`, proving defaults and `trg_touch_updated_at` fire live.
    """
    alembic_url = require_test_alembic_database_url()
    app_url = require_test_app_database_url()

    mig_conn = await _connect_role_checked(alembic_url, "ordura_migrator")
    app_conn = await _connect_role_checked(app_url, APP_ROLE_NAME)
    app_eng, app_sf = _create_isolated_app_sf(app_url)
    try:
        # 1. Exact table-level ACL on catalog tables (strictly SELECT for ordura_app & ordura_worker_apply)
        tbl_acl = await mig_conn.fetch(
            """
            SELECT c.relname,
                   CASE WHEN a.grantee = 0 THEN 'PUBLIC'
                        ELSE pg_catalog.pg_get_userbyid(a.grantee)
                   END AS grantee_name,
                   a.privilege_type,
                   a.is_grantable
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
            ) a
            WHERE n.nspname = 'public'
              AND c.relname IN ('menu_items', 'partner_menu_item_mappings')
              AND a.grantee <> c.relowner
            ORDER BY c.relname, grantee_name, a.privilege_type
            """
        )
        observed_tbl_acl = {
            (str(r["relname"]), str(r["grantee_name"]), str(r["privilege_type"]), bool(r["is_grantable"]))
            for r in tbl_acl
        }
        expected_tbl_acl = {
            ("menu_items", "ordura_app", "SELECT", False),
            ("menu_items", "ordura_worker_apply", "SELECT", False),
            ("partner_menu_item_mappings", "ordura_app", "SELECT", False),
            ("partner_menu_item_mappings", "ordura_worker_apply", "SELECT", False),
        }
        assert observed_tbl_acl == expected_tbl_acl, (
            f"Catalog table ACL mismatch: expected {sorted(expected_tbl_acl)}, got {sorted(observed_tbl_acl)}"
        )

        # 2. Exact column-level ACL (`pg_attribute.attacl`) for `ordura_app`
        col_acl = await mig_conn.fetch(
            """
            SELECT c.relname,
                   att.attname,
                   CASE WHEN a.grantee = 0 THEN 'PUBLIC'
                        ELSE pg_catalog.pg_get_userbyid(a.grantee)
                   END AS grantee_name,
                   a.privilege_type,
                   a.is_grantable
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_catalog.pg_attribute att ON att.attrelid = c.oid
            CROSS JOIN LATERAL pg_catalog.aclexplode(att.attacl) a
            WHERE n.nspname = 'public'
              AND c.relname IN ('menu_items', 'partner_menu_item_mappings')
              AND att.attnum > 0
              AND NOT att.attisdropped
              AND att.attacl IS NOT NULL
              AND a.grantee <> c.relowner
            """
        )
        observed_col_acl = {
            (
                str(r["relname"]),
                str(r["attname"]),
                str(r["grantee_name"]),
                str(r["privilege_type"]),
                bool(r["is_grantable"]),
            )
            for r in col_acl
        }
        expected_col_acl: set[tuple[str, str, str, str, bool]] = set()
        for col in ("tenant_id", "internal_sku", "canonical_name_ar", "canonical_name_en", "category", "is_active"):
            expected_col_acl.add(("menu_items", col, "ordura_app", "INSERT", False))
        for col in ("internal_sku", "canonical_name_ar", "canonical_name_en", "category", "is_active"):
            expected_col_acl.add(("menu_items", col, "ordura_app", "UPDATE", False))
        for col in (
            "tenant_id",
            "integration_id",
            "external_store_id",
            "external_item_id",
            "normalized_name_key",
            "menu_item_id",
            "match_method",
            "is_active",
        ):
            expected_col_acl.add(("partner_menu_item_mappings", col, "ordura_app", "INSERT", False))
        for col in ("menu_item_id", "is_active"):
            expected_col_acl.add(("partner_menu_item_mappings", col, "ordura_app", "UPDATE", False))
        assert observed_col_acl == expected_col_acl, (
            f"Catalog column ACL mismatch:\nmissing={sorted(expected_col_acl - observed_col_acl)}\n"
            f"extra={sorted(observed_col_acl - expected_col_acl)}"
        )

        # 3. Live `CatalogService` & `PartnerMappingService` CRUD under direct `ordura_app` + RLS
        alpha = await _seed_catalog_tenant_fixture(app_conn, label="L101", create_second_branch=False)
        principal = _make_admin_principal(alpha)
        cat_svc = CatalogService()
        map_svc = PartnerMappingService()

        async with app_sf() as session:
            item_1 = await cat_svc.create_menu_item(
                session,
                principal,
                MenuItemCreateRequest(
                    internal_sku=f"SKU-L101-A-{alpha['tag'][:6]}",
                    canonical_name_ar="شاورما دجاج عربي",
                    canonical_name_en="Arabic Chicken Shawarma",
                    category="مشويات",
                ),
            )
            item_2 = await cat_svc.create_menu_item(
                session,
                principal,
                MenuItemCreateRequest(
                    internal_sku=f"SKU-L101-B-{alpha['tag'][:6]}",
                    canonical_name_ar="برجر لحم مشوي",
                ),
            )
            assert item_1.id is not None and item_1.is_active is True
            assert item_1.created_at is not None and item_1.updated_at is not None

            await asyncio.sleep(0.02)
            updated_item_1 = await cat_svc.update_menu_item(
                session,
                principal,
                item_1.id,
                MenuItemUpdateRequest(
                    canonical_name_ar="شاورما دجاج عربي دبل",
                    category=None,
                ),
            )
            assert updated_item_1.canonical_name_ar == "شاورما دجاج عربي دبل"
            assert updated_item_1.category is None
            assert updated_item_1.created_at == item_1.created_at
            assert updated_item_1.updated_at > item_1.updated_at

            mapping_1 = await map_svc.create_partner_mapping(
                session,
                principal,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item_1.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="00123-AbC",
                ),
            )
            assert mapping_1.menu_item_id == item_1.id and mapping_1.is_active is True

            await asyncio.sleep(0.02)
            updated_map = await map_svc.update_partner_mapping(
                session,
                principal,
                mapping_1.id,
                PartnerMappingUpdateRequest(menu_item_id=item_2.id, is_active=False),
            )
            assert updated_map.menu_item_id == item_2.id
            assert updated_map.is_active is False
            assert updated_map.created_at == mapping_1.created_at
            assert updated_map.updated_at > mapping_1.updated_at
    finally:
        await mig_conn.close()
        await app_conn.close()
        await app_eng.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_p3_l1_02_force_rls_alpha_beta_isolation_and_8_catalog_routes_rbac():
    """
    L1-02:
    - Verifies exact 8 mounted `/api/v1/catalog/*` routes (19 functional / 21 OpenAPI total;
      zero `/unmapped-items` and zero `DELETE`).
    - Verifies fail-closed `FORCE RLS` (0 rows on missing/empty tenant context; `42501` on INSERT).
    - Verifies SQL cross-tenant isolation (`Alpha` vs `Beta`).
    - Verifies live HTTP RBAC & isolation over real `ordura_app` PostgreSQL 18.4:
      `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (assigned-branch scope + unified `403` anti-oracle),
      `PLATFORM_SUPER_ADMIN` (`403` on all 8 routes), and unauthenticated (`401` on all 8 routes).
    """
    app_url = require_test_app_database_url()
    app_conn = await _connect_role_checked(app_url, APP_ROLE_NAME)
    app_eng, app_sf = _create_isolated_app_sf(app_url)
    try:
        alpha = await _seed_catalog_tenant_fixture(
            app_conn, label="L102A", create_second_branch=True, create_users=True
        )
        beta = await _seed_catalog_tenant_fixture(
            app_conn, label="L102B", create_second_branch=False, create_users=True
        )
        sa_email = f"p3live.sa.{alpha['tag']}@ordura.example"
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)"
            )
            sa_uid = await app_conn.fetchval(
                "INSERT INTO public.users (tenant_id, email, hashed_password, full_name, role, is_active) "
                "VALUES (NULL, $1, $2, 'P3Live Super Admin', 'PLATFORM_SUPER_ADMIN', true) RETURNING id",
                sa_email,
                hash_password(alpha["password_plain"]),
            )

        # Seed 1 menu item & 2 mappings for Alpha (Store-1 on B1, Store-2 on B2) and 1 each for Beta
        cat_svc = CatalogService()
        map_svc = PartnerMappingService()
        async with app_sf() as session:
            alpha_item = await cat_svc.create_menu_item(
                session,
                _make_admin_principal(alpha),
                MenuItemCreateRequest(
                    internal_sku=f"SKU-A-{alpha['tag'][:6]}",
                    canonical_name_ar="مندي دجاج ألفا",
                ),
            )
            alpha_map_b1 = await map_svc.create_partner_mapping(
                session,
                _make_admin_principal(alpha),
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=alpha_item.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="A-B1-ITEM",
                ),
            )
            alpha_map_b2 = await map_svc.create_partner_mapping(
                session,
                _make_admin_principal(alpha),
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_2"],
                    menu_item_id=alpha_item.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="A-B2-ITEM",
                ),
            )
            beta_item = await cat_svc.create_menu_item(
                session,
                _make_admin_principal(beta),
                MenuItemCreateRequest(
                    internal_sku=f"SKU-B-{beta['tag'][:6]}",
                    canonical_name_ar="مظبي لحم بيتا",
                ),
            )
            beta_map = await map_svc.create_partner_mapping(
                session,
                _make_admin_principal(beta),
                PartnerMappingCreateRequest(
                    integration_id=beta["integration_id"],
                    external_store_id=beta["store_1"],
                    menu_item_id=beta_item.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="B-B1-ITEM",
                ),
            )

        # 1. Fail-Closed SQL check: absent or empty `ordura.current_tenant_id` -> 0 rows & 42501 INSERT
        for ctx_val in (None, ""):
            async with app_conn.transaction():
                await app_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
                )
                if ctx_val is not None:
                    await app_conn.execute(
                        "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                        ctx_val,
                    )
                assert (
                    await app_conn.fetchval(
                        "SELECT COUNT(*) FROM public.menu_items WHERE id = ANY($1::uuid[])",
                        [alpha_item.id, beta_item.id],
                    )
                    == 0
                )
                assert (
                    await app_conn.fetchval(
                        "SELECT COUNT(*) FROM public.partner_menu_item_mappings WHERE id = ANY($1::uuid[])",
                        [alpha_map_b1.id, beta_map.id],
                    )
                    == 0
                )
                sp = app_conn.transaction()
                await sp.start()
                try:
                    with pytest.raises(asyncpg.InsufficientPrivilegeError) as exc_ins:
                        await app_conn.execute(
                            "INSERT INTO public.menu_items (tenant_id, internal_sku, canonical_name_ar) "
                            "VALUES ($1, $2, 'مرفوض')",
                            alpha["tenant_id"],
                            f"FAIL-NOCTX-{alpha['tag']}",
                        )
                    assert exc_ins.value.sqlstate == "42501"
                finally:
                    await sp.rollback()

        # 2. SQL Alpha vs Beta isolation
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
            )
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            vis_items = await app_conn.fetch(
                "SELECT id FROM public.menu_items WHERE id = ANY($1::uuid[])",
                [alpha_item.id, beta_item.id],
            )
            assert [r["id"] for r in vis_items] == [alpha_item.id]
            upd_beta = await app_conn.execute(
                "UPDATE public.menu_items SET is_active = false WHERE id = $1",
                beta_item.id,
            )
            assert upd_beta == "UPDATE 0"
            sp_cross = app_conn.transaction()
            await sp_cross.start()
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError) as exc_cross:
                    await app_conn.execute(
                        "INSERT INTO public.menu_items (tenant_id, internal_sku, canonical_name_ar) "
                        "VALUES ($1, $2, 'تسلل بيتا')",
                        beta["tenant_id"],
                        f"CROSS-TENANT-{alpha['tag']}",
                    )
                assert exc_cross.value.sqlstate == "42501"
            finally:
                await sp_cross.rollback()

        # 3. Live HTTP ASGI RBAC & Isolation over exact 8 Catalog routes (`19` functional / `21` OpenAPI)
        test_cfg = Settings(
            _env_file=None,
            ENVIRONMENT="testing",
            APP_DATABASE_URL=app_url,
            JWT_SECRET_KEY=f"p3live-secret-{alpha['tag']}-0123456789abcdef",
            CORS_ORIGINS=["http://localhost:5173"],
        )
        test_app = create_application(test_cfg)

        # Verify exact OpenAPI 3.1 route inventory (21 operations = 2 health + 19 functional; 8 catalog)
        schema = test_app.openapi()
        all_ops = {
            (method.upper(), path)
            for path, methods in schema["paths"].items()
            for method in methods
            if method.lower() in {"get", "post", "put", "patch", "delete"}
        }
        assert len(all_ops) == 21, f"Expected 21 OpenAPI operations, got {len(all_ops)}"
        catalog_ops = {op for op in all_ops if op[1].startswith("/api/v1/catalog")}
        assert catalog_ops == set(EXPECTED_8_CATALOG_ROUTES), (
            f"Expected exact 8 catalog routes, got {sorted(catalog_ops)}"
        )

        async def _override_get_db():
            async with app_sf() as sess:
                yield sess

        test_app.dependency_overrides[get_db] = _override_get_db
        try:
            tok_alpha_admin = create_access_token(
                alpha["admin_user_id"],
                alpha["tenant_id"],
                "RESTAURANT_ADMIN",
                alpha["admin_email"],
                settings_obj=test_cfg,
            )
            tok_alpha_sup = create_access_token(
                alpha["supervisor_user_id"],
                alpha["tenant_id"],
                "BRANCH_SUPERVISOR",
                alpha["supervisor_email"],
                settings_obj=test_cfg,
            )
            tok_super_admin = create_access_token(
                sa_uid,
                None,
                "PLATFORM_SUPER_ADMIN",
                sa_email,
                settings_obj=test_cfg,
            )

            hdr_admin = {"Authorization": f"Bearer {tok_alpha_admin}"}
            hdr_sup = {"Authorization": f"Bearer {tok_alpha_sup}"}
            hdr_sa = {"Authorization": f"Bearer {tok_super_admin}"}

            async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://testserver") as client:
                # 3a. All 8 routes reject unauthenticated (401) and PLATFORM_SUPER_ADMIN (403)
                probe_calls: tuple[tuple[str, str, Optional[dict[str, Any]]], ...] = (
                    ("GET", "/api/v1/catalog/items", None),
                    ("GET", f"/api/v1/catalog/items/{alpha_item.id}", None),
                    (
                        "POST",
                        "/api/v1/catalog/items",
                        {"internal_sku": f"SA-{alpha['tag'][:4]}", "canonical_name_ar": "صنف"},
                    ),
                    ("PATCH", f"/api/v1/catalog/items/{alpha_item.id}", {"is_active": False}),
                    ("GET", "/api/v1/catalog/stores", None),
                    ("GET", "/api/v1/catalog/mappings", None),
                    (
                        "POST",
                        "/api/v1/catalog/mappings",
                        {
                            "integration_id": str(alpha["integration_id"]),
                            "external_store_id": alpha["store_1"],
                            "menu_item_id": str(alpha_item.id),
                            "match_method": "EXTERNAL_ID",
                            "external_item_id": "SA-EXT",
                        },
                    ),
                    ("PATCH", f"/api/v1/catalog/mappings/{alpha_map_b1.id}", {"is_active": False}),
                )
                assert len(probe_calls) == 8
                for method, path, body in probe_calls:
                    r_unauth = await client.request(method, path, json=body)
                    assert r_unauth.status_code == 401, f"Expected 401 unauth on {method} {path}"
                    r_sa = await client.request(method, path, json=body, headers=hdr_sa)
                    assert r_sa.status_code == 403, f"Expected 403 SUPER_ADMIN on {method} {path}"

                # 3b. Alpha RESTAURANT_ADMIN read coverage (4/4 read routes) + Beta 404 isolation
                r_adm_items = await client.get("/api/v1/catalog/items", headers=hdr_admin)
                assert r_adm_items.status_code == 200
                assert [i["id"] for i in r_adm_items.json()["items"]] == [str(alpha_item.id)]

                r_adm_item_get = await client.get(
                    f"/api/v1/catalog/items/{alpha_item.id}", headers=hdr_admin
                )
                assert r_adm_item_get.status_code == 200
                adm_item_body = r_adm_item_get.json()
                assert adm_item_body["id"] == str(alpha_item.id)
                assert adm_item_body["internal_sku"] == alpha_item.internal_sku
                assert "tenant_id" not in adm_item_body

                r_adm_stores = await client.get("/api/v1/catalog/stores", headers=hdr_admin)
                assert r_adm_stores.status_code == 200
                adm_store_ids = [s["external_store_id"] for s in r_adm_stores.json()]
                assert set(adm_store_ids) == {alpha["store_1"], alpha["store_2"]}
                assert beta["store_1"] not in adm_store_ids

                r_adm_maps = await client.get("/api/v1/catalog/mappings", headers=hdr_admin)
                assert r_adm_maps.status_code == 200
                adm_map_ids = [m["id"] for m in r_adm_maps.json()["items"]]
                assert set(adm_map_ids) == {str(alpha_map_b1.id), str(alpha_map_b2.id)}
                assert str(beta_map.id) not in adm_map_ids

                assert (
                    await client.get(f"/api/v1/catalog/items/{beta_item.id}", headers=hdr_admin)
                ).status_code == 404
                assert (
                    await client.patch(
                        f"/api/v1/catalog/items/{beta_item.id}",
                        json={"is_active": False},
                        headers=hdr_admin,
                    )
                ).status_code == 404
                assert (
                    await client.patch(
                        f"/api/v1/catalog/mappings/{beta_map.id}",
                        json={"is_active": False},
                        headers=hdr_admin,
                    )
                ).status_code == 404

                # 3c. Alpha BRANCH_SUPERVISOR (assigned B1 only): read-only items, B1-only stores/mappings,
                #     403 on all writes, and unified 403 anti-oracle on unassigned/foreign/missing branch_id
                assert (await client.get("/api/v1/catalog/items", headers=hdr_sup)).status_code == 200
                assert (
                    await client.get(f"/api/v1/catalog/items/{alpha_item.id}", headers=hdr_sup)
                ).status_code == 200
                for method, path, body in (
                    ("POST", "/api/v1/catalog/items", {"internal_sku": "SUP-1", "canonical_name_ar": "صنف"}),
                    ("PATCH", f"/api/v1/catalog/items/{alpha_item.id}", {"is_active": False}),
                    (
                        "POST",
                        "/api/v1/catalog/mappings",
                        {
                            "integration_id": str(alpha["integration_id"]),
                            "external_store_id": alpha["store_1"],
                            "menu_item_id": str(alpha_item.id),
                            "match_method": "EXTERNAL_ID",
                            "external_item_id": "SUP-EXT",
                        },
                    ),
                    ("PATCH", f"/api/v1/catalog/mappings/{alpha_map_b1.id}", {"is_active": False}),
                ):
                    r_w = await client.request(method, path, json=body, headers=hdr_sup)
                    assert r_w.status_code == 403, f"Expected 403 supervisor write on {method} {path}"

                r_sup_stores = await client.get("/api/v1/catalog/stores", headers=hdr_sup)
                assert r_sup_stores.status_code == 200
                assert [s["external_store_id"] for s in r_sup_stores.json()] == [alpha["store_1"]]

                r_sup_maps = await client.get("/api/v1/catalog/mappings", headers=hdr_sup)
                assert r_sup_maps.status_code == 200
                assert [m["id"] for m in r_sup_maps.json()["items"]] == [str(alpha_map_b1.id)]
                assert str(alpha_map_b2.id) not in [m["id"] for m in r_sup_maps.json()["items"]]

                # Unified 403 anti-oracle across unassigned Alpha-B2, foreign Beta-B1, and random UUID
                for bad_bid in (alpha["branch_2_id"], beta["branch_1_id"], uuid.uuid4()):
                    for ep in ("/api/v1/catalog/stores", "/api/v1/catalog/mappings"):
                        r_ora = await client.get(f"{ep}?branch_id={bad_bid}", headers=hdr_sup)
                        assert r_ora.status_code == 403, f"Expected unified 403 on {ep}?branch_id={bad_bid}"
                for bad_admin_bid in (beta["branch_1_id"], uuid.uuid4()):
                    for ep in ("/api/v1/catalog/stores", "/api/v1/catalog/mappings"):
                        r_adm_ora = await client.get(f"{ep}?branch_id={bad_admin_bid}", headers=hdr_admin)
                        assert r_adm_ora.status_code == 403, (
                            f"Expected unified 403 for admin on {ep}?branch_id={bad_admin_bid}"
                        )

                # 3d. Alpha RESTAURANT_ADMIN write coverage over live HTTP (4/4 write routes -> 8/8 total)
                r_adm_create_item = await client.post(
                    "/api/v1/catalog/items",
                    json={
                        "internal_sku": f"SKU-HTTP-{alpha['tag'][:6]}",
                        "canonical_name_ar": "صنف HTTP ألفا",
                        "canonical_name_en": "Alpha HTTP Item",
                        "category": "مشويات",
                    },
                    headers=hdr_admin,
                )
                assert r_adm_create_item.status_code == 201
                http_item = r_adm_create_item.json()
                assert http_item["canonical_name_ar"] == "صنف HTTP ألفا"
                assert http_item["is_active"] is True
                assert "tenant_id" not in http_item

                r_adm_patch_item = await client.patch(
                    f"/api/v1/catalog/items/{http_item['id']}",
                    json={"canonical_name_ar": "صنف HTTP محدث", "is_active": False},
                    headers=hdr_admin,
                )
                assert r_adm_patch_item.status_code == 200
                patched_item = r_adm_patch_item.json()
                assert patched_item["id"] == http_item["id"]
                assert patched_item["canonical_name_ar"] == "صنف HTTP محدث"
                assert patched_item["is_active"] is False

                r_adm_create_map = await client.post(
                    "/api/v1/catalog/mappings",
                    json={
                        "integration_id": str(alpha["integration_id"]),
                        "external_store_id": alpha["store_1"],
                        "menu_item_id": str(alpha_item.id),
                        "match_method": "EXTERNAL_ID",
                        "external_item_id": "A-HTTP-CREATED",
                    },
                    headers=hdr_admin,
                )
                assert r_adm_create_map.status_code == 201
                http_map = r_adm_create_map.json()
                assert http_map["menu_item_id"] == str(alpha_item.id)
                assert http_map["external_item_id"] == "A-HTTP-CREATED"
                assert http_map["is_active"] is True

                r_adm_patch_map = await client.patch(
                    f"/api/v1/catalog/mappings/{http_map['id']}",
                    json={"menu_item_id": http_item["id"], "is_active": False},
                    headers=hdr_admin,
                )
                assert r_adm_patch_map.status_code == 200
                patched_map = r_adm_patch_map.json()
                assert patched_map["id"] == http_map["id"]
                assert patched_map["menu_item_id"] == http_item["id"]
                assert patched_map["is_active"] is False
        finally:
            test_app.dependency_overrides.clear()
    finally:
        await app_conn.close()
        await app_eng.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_p3_l1_03_deny_delete_and_protected_columns_sqlstate_42501():
    """
    L1-03:
    Executes 21 isolated negative SQL probes as `ordura_app` under valid `Alpha` tenant RLS,
    proving exact `SQLSTATE 42501` (`insufficient_privilege`) on:
    - `DELETE` on `menu_items` (1) and `partner_menu_item_mappings` (1).
    - `INSERT` on protected system columns (`id`, `created_at`, `updated_at`) for both tables (6).
    - `UPDATE` on protected/immutable columns for `menu_items` (4) and
      `partner_menu_item_mappings` (9).
    """
    app_url = require_test_app_database_url()
    app_conn = await _connect_role_checked(app_url, APP_ROLE_NAME)
    app_eng, app_sf = _create_isolated_app_sf(app_url)
    try:
        alpha = await _seed_catalog_tenant_fixture(app_conn, label="L103", create_second_branch=False)
        principal = _make_admin_principal(alpha)
        async with app_sf() as session:
            item = await CatalogService().create_menu_item(
                session,
                principal,
                MenuItemCreateRequest(
                    internal_sku=f"SKU-L103-{alpha['tag'][:6]}",
                    canonical_name_ar="صنف محمي",
                ),
            )
            mapping = await PartnerMappingService().create_partner_mapping(
                session,
                principal,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="L103-EXT",
                ),
            )

        now_utc = datetime.now(timezone.utc)
        dummy_id = uuid.uuid4()
        probes: list[tuple[str, str, tuple[Any, ...]]] = [
            # 2 DELETE denials
            ("menu_items.DELETE", "DELETE FROM public.menu_items WHERE id = $1", (item.id,)),
            (
                "pmim.DELETE",
                "DELETE FROM public.partner_menu_item_mappings WHERE id = $1",
                (mapping.id,),
            ),
            # 3 menu_items INSERT protected columns
            (
                "menu_items.INSERT.id",
                "INSERT INTO public.menu_items (id, tenant_id, internal_sku, canonical_name_ar) "
                "VALUES ($1, $2, 'P-ID', 'صنف')",
                (dummy_id, alpha["tenant_id"]),
            ),
            (
                "menu_items.INSERT.created_at",
                "INSERT INTO public.menu_items (tenant_id, internal_sku, canonical_name_ar, created_at) "
                "VALUES ($1, 'P-CR', 'صنف', $2)",
                (alpha["tenant_id"], now_utc),
            ),
            (
                "menu_items.INSERT.updated_at",
                "INSERT INTO public.menu_items (tenant_id, internal_sku, canonical_name_ar, updated_at) "
                "VALUES ($1, 'P-UP', 'صنف', $2)",
                (alpha["tenant_id"], now_utc),
            ),
            # 4 menu_items UPDATE protected columns
            ("menu_items.UPDATE.id", "UPDATE public.menu_items SET id = $1 WHERE id = $2", (dummy_id, item.id)),
            (
                "menu_items.UPDATE.tenant_id",
                "UPDATE public.menu_items SET tenant_id = $1 WHERE id = $2",
                (alpha["tenant_id"], item.id),
            ),
            (
                "menu_items.UPDATE.created_at",
                "UPDATE public.menu_items SET created_at = $1 WHERE id = $2",
                (now_utc, item.id),
            ),
            (
                "menu_items.UPDATE.updated_at",
                "UPDATE public.menu_items SET updated_at = $1 WHERE id = $2",
                (now_utc, item.id),
            ),
            # 3 pmim INSERT protected columns
            (
                "pmim.INSERT.id",
                "INSERT INTO public.partner_menu_item_mappings "
                "(id, tenant_id, integration_id, external_store_id, external_item_id, menu_item_id, match_method) "
                "VALUES ($1, $2, $3, $4, 'P-ID', $5, 'EXTERNAL_ID')",
                (dummy_id, alpha["tenant_id"], alpha["integration_id"], alpha["store_1"], item.id),
            ),
            (
                "pmim.INSERT.created_at",
                "INSERT INTO public.partner_menu_item_mappings "
                "(tenant_id, integration_id, external_store_id, external_item_id, menu_item_id, match_method, created_at) "
                "VALUES ($1, $2, $3, 'P-CR', $4, 'EXTERNAL_ID', $5)",
                (alpha["tenant_id"], alpha["integration_id"], alpha["store_1"], item.id, now_utc),
            ),
            (
                "pmim.INSERT.updated_at",
                "INSERT INTO public.partner_menu_item_mappings "
                "(tenant_id, integration_id, external_store_id, external_item_id, menu_item_id, match_method, updated_at) "
                "VALUES ($1, $2, $3, 'P-UP', $4, 'EXTERNAL_ID', $5)",
                (alpha["tenant_id"], alpha["integration_id"], alpha["store_1"], item.id, now_utc),
            ),
            # 9 pmim UPDATE protected/immutable columns
            (
                "pmim.UPDATE.id",
                "UPDATE public.partner_menu_item_mappings SET id = $1 WHERE id = $2",
                (dummy_id, mapping.id),
            ),
            (
                "pmim.UPDATE.tenant_id",
                "UPDATE public.partner_menu_item_mappings SET tenant_id = $1 WHERE id = $2",
                (alpha["tenant_id"], mapping.id),
            ),
            (
                "pmim.UPDATE.integration_id",
                "UPDATE public.partner_menu_item_mappings SET integration_id = $1 WHERE id = $2",
                (alpha["integration_id"], mapping.id),
            ),
            (
                "pmim.UPDATE.external_store_id",
                "UPDATE public.partner_menu_item_mappings SET external_store_id = $1 WHERE id = $2",
                (alpha["store_1"], mapping.id),
            ),
            (
                "pmim.UPDATE.external_item_id",
                "UPDATE public.partner_menu_item_mappings SET external_item_id = 'NEW' WHERE id = $1",
                (mapping.id,),
            ),
            (
                "pmim.UPDATE.normalized_name_key",
                "UPDATE public.partner_menu_item_mappings SET normalized_name_key = 'x' WHERE id = $1",
                (mapping.id,),
            ),
            (
                "pmim.UPDATE.match_method",
                "UPDATE public.partner_menu_item_mappings SET match_method = 'NORMALIZED_NAME' WHERE id = $1",
                (mapping.id,),
            ),
            (
                "pmim.UPDATE.created_at",
                "UPDATE public.partner_menu_item_mappings SET created_at = $1 WHERE id = $2",
                (now_utc, mapping.id),
            ),
            (
                "pmim.UPDATE.updated_at",
                "UPDATE public.partner_menu_item_mappings SET updated_at = $1 WHERE id = $2",
                (now_utc, mapping.id),
            ),
        ]
        assert len(probes) == 21

        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
            )
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            for label, sql_stmt, params in probes:
                sp = app_conn.transaction()
                await sp.start()
                try:
                    with pytest.raises(asyncpg.InsufficientPrivilegeError) as exc_info:
                        await app_conn.execute(sql_stmt, *params)
                    assert exc_info.value.sqlstate == "42501", (
                        f"Probe {label} expected 42501, got {exc_info.value.sqlstate}"
                    )
                finally:
                    await sp.rollback()

            # Confirm both rows survived intact
            assert (
                await app_conn.fetchval("SELECT COUNT(*) FROM public.menu_items WHERE id = $1", item.id)
                == 1
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.partner_menu_item_mappings WHERE id = $1", mapping.id
                )
                == 1
            )
    finally:
        await app_conn.close()
        await app_eng.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_p3_l1_04_option_a_partial_unique_indexes_and_check_constraints():
    """
    L1-04:
    - Verifies `uq_menu_items_tenant_sku` (`SQLSTATE 23505` -> `CatalogSkuConflictError` across
      active AND inactive rows, while allowing identical SKU on Tenant Beta).
    - Verifies Option A all-row partial unique indexes `uq_pmim_scope_external_item_id` and
      `uq_pmim_scope_normalized_name` (`SQLSTATE 23505` -> `PartnerMappingConflictError` even
      when the existing row is `is_active = false`, plus in-place `PATCH` remap/reactivation).
    - Verifies `ck_pmim_match_key_coupling` (`SQLSTATE 23514`).
    """
    app_url = require_test_app_database_url()
    app_conn = await _connect_role_checked(app_url, APP_ROLE_NAME)
    app_eng, app_sf = _create_isolated_app_sf(app_url)
    try:
        alpha = await _seed_catalog_tenant_fixture(
            app_conn, label="L104A", create_second_branch=True, create_users=True
        )
        beta = await _seed_catalog_tenant_fixture(app_conn, label="L104B", create_second_branch=False)
        p_alpha = _make_admin_principal(alpha)
        p_beta = _make_admin_principal(beta)
        cat_svc = CatalogService()
        map_svc = PartnerMappingService()

        shared_sku = f"SKU-OPT-A-{alpha['tag'][:6]}"
        async with app_sf() as session:
            item_1 = await cat_svc.create_menu_item(
                session,
                p_alpha,
                MenuItemCreateRequest(internal_sku=shared_sku, canonical_name_ar="برجر دجاج"),
            )
            item_2 = await cat_svc.create_menu_item(
                session,
                p_alpha,
                MenuItemCreateRequest(
                    internal_sku=f"SKU-OPT-A2-{alpha['tag'][:6]}",
                    canonical_name_ar="برجر لحم",
                ),
            )
            # Duplicate SKU on active row -> CatalogSkuConflictError (23505 on uq_menu_items_tenant_sku)
            with pytest.raises(CatalogSkuConflictError):
                await cat_svc.create_menu_item(
                    session,
                    p_alpha,
                    MenuItemCreateRequest(internal_sku=shared_sku, canonical_name_ar="مكرر"),
                )
            # Deactivate item_1 -> duplicate SKU STILL rejected
            await cat_svc.update_menu_item(
                session, p_alpha, item_1.id, MenuItemUpdateRequest(is_active=False)
            )
            with pytest.raises(CatalogSkuConflictError):
                await cat_svc.create_menu_item(
                    session,
                    p_alpha,
                    MenuItemCreateRequest(internal_sku=shared_sku, canonical_name_ar="مكرر معطل"),
                )
            # Identical SKU on Beta succeeds
            beta_item = await cat_svc.create_menu_item(
                session,
                p_beta,
                MenuItemCreateRequest(internal_sku=shared_sku, canonical_name_ar="برجر بيتا"),
            )
            assert beta_item.internal_sku == shared_sku

            # Option A EXTERNAL_ID: create -> deactivate -> duplicate INSERT blocked -> in-place PATCH succeeds
            m_ext = await map_svc.create_partner_mapping(
                session,
                p_alpha,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item_1.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="00123-AbC",
                ),
            )
            await map_svc.update_partner_mapping(
                session, p_alpha, m_ext.id, PartnerMappingUpdateRequest(is_active=False)
            )
            with pytest.raises(PartnerMappingConflictError):
                await map_svc.create_partner_mapping(
                    session,
                    p_alpha,
                    PartnerMappingCreateRequest(
                        integration_id=alpha["integration_id"],
                        external_store_id=alpha["store_1"],
                        menu_item_id=item_2.id,
                        match_method="EXTERNAL_ID",
                        external_item_id="00123-AbC",
                    ),
                )
            # Same external_item_id in Store-2 is permitted
            m_ext_s2 = await map_svc.create_partner_mapping(
                session,
                p_alpha,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_2"],
                    menu_item_id=item_2.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="00123-AbC",
                ),
            )
            assert m_ext_s2.external_store_id == alpha["store_2"]

            # In-place PATCH remaps & reactivates existing row (row count stays 1)
            m_ext_remapped = await map_svc.update_partner_mapping(
                session,
                p_alpha,
                m_ext.id,
                PartnerMappingUpdateRequest(menu_item_id=item_2.id, is_active=True),
            )
            assert m_ext_remapped.id == m_ext.id
            assert m_ext_remapped.menu_item_id == item_2.id and m_ext_remapped.is_active is True

            # Option A NORMALIZED_NAME: create -> deactivate -> duplicate INSERT blocked
            m_name = await map_svc.create_partner_mapping(
                session,
                p_alpha,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item_1.id,
                    match_method="NORMALIZED_NAME",
                    raw_item_name="  برجر  دجاج\u00A0عربي ",
                ),
            )
            await map_svc.update_partner_mapping(
                session, p_alpha, m_name.id, PartnerMappingUpdateRequest(is_active=False)
            )
            with pytest.raises(PartnerMappingConflictError):
                await map_svc.create_partner_mapping(
                    session,
                    p_alpha,
                    PartnerMappingCreateRequest(
                        integration_id=alpha["integration_id"],
                        external_store_id=alpha["store_1"],
                        menu_item_id=item_2.id,
                        match_method="NORMALIZED_NAME",
                        raw_item_name="برجر دجاج عربي",
                    ),
                )

        # Direct SQL check of exact PostgreSQL constraint_name for all 3 unique indexes + CHECK 23514
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
            )
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            for sql_stmt, params, expected_constraint in (
                (
                    "INSERT INTO public.menu_items (tenant_id, internal_sku, canonical_name_ar) "
                    "VALUES ($1, $2, 'مكرر')",
                    (alpha["tenant_id"], shared_sku),
                    "uq_menu_items_tenant_sku",
                ),
                (
                    "INSERT INTO public.partner_menu_item_mappings "
                    "(tenant_id, integration_id, external_store_id, external_item_id, menu_item_id, match_method) "
                    "VALUES ($1, $2, $3, '00123-AbC', $4, 'EXTERNAL_ID')",
                    (alpha["tenant_id"], alpha["integration_id"], alpha["store_1"], item_2.id),
                    "uq_pmim_scope_external_item_id",
                ),
                (
                    "INSERT INTO public.partner_menu_item_mappings "
                    "(tenant_id, integration_id, external_store_id, normalized_name_key, menu_item_id, match_method) "
                    "VALUES ($1, $2, $3, $4, $5, 'NORMALIZED_NAME')",
                    (
                        alpha["tenant_id"],
                        alpha["integration_id"],
                        alpha["store_1"],
                        normalize_catalog_item_name("برجر دجاج عربي"),
                        item_2.id,
                    ),
                    "uq_pmim_scope_normalized_name",
                ),
            ):
                sp = app_conn.transaction()
                await sp.start()
                try:
                    with pytest.raises(asyncpg.UniqueViolationError) as exc_u:
                        await app_conn.execute(sql_stmt, *params)
                    assert exc_u.value.sqlstate == "23505"
                    assert exc_u.value.constraint_name == expected_constraint
                finally:
                    await sp.rollback()

            # `ck_pmim_match_key_coupling` (SQLSTATE 23514): both keys non-null rejected
            sp_ck = app_conn.transaction()
            await sp_ck.start()
            try:
                with pytest.raises(asyncpg.CheckViolationError) as exc_ck:
                    await app_conn.execute(
                        "INSERT INTO public.partner_menu_item_mappings "
                        "(tenant_id, integration_id, external_store_id, external_item_id, "
                        " normalized_name_key, menu_item_id, match_method) "
                        "VALUES ($1, $2, $3, 'BOTH-1', 'both key', $4, 'EXTERNAL_ID')",
                        alpha["tenant_id"],
                        alpha["integration_id"],
                        alpha["store_1"],
                        item_2.id,
                    )
                assert exc_ck.value.sqlstate == "23514"
                assert exc_ck.value.constraint_name == "ck_pmim_match_key_coupling"
            finally:
                await sp_ck.rollback()

        # Live HTTP ASGI proof that Option A unique conflicts map cleanly to HTTP 409 Conflict
        test_cfg = Settings(
            _env_file=None,
            ENVIRONMENT="testing",
            APP_DATABASE_URL=app_url,
            JWT_SECRET_KEY=f"p3live-l104-secret-{alpha['tag']}-0123456789abcdef",
            CORS_ORIGINS=["http://localhost:5173"],
        )
        test_app = create_application(test_cfg)

        async def _override_get_db():
            async with app_sf() as sess:
                yield sess

        test_app.dependency_overrides[get_db] = _override_get_db
        try:
            tok_admin = create_access_token(
                alpha["admin_user_id"],
                alpha["tenant_id"],
                "RESTAURANT_ADMIN",
                alpha["admin_email"],
                settings_obj=test_cfg,
            )
            hdr_admin = {"Authorization": f"Bearer {tok_admin}"}
            async with AsyncClient(
                transport=ASGITransport(app=test_app), base_url="http://testserver"
            ) as client:
                # 1. Duplicate SKU against ACTIVE item_2 -> HTTP 409
                r_sku_active = await client.post(
                    "/api/v1/catalog/items",
                    json={"internal_sku": item_2.internal_sku, "canonical_name_ar": "تعارض نشط"},
                    headers=hdr_admin,
                )
                assert r_sku_active.status_code == 409

                # 2. Duplicate SKU against INACTIVE item_1 -> HTTP 409
                r_sku_inactive = await client.post(
                    "/api/v1/catalog/items",
                    json={"internal_sku": shared_sku, "canonical_name_ar": "تعارض معطل"},
                    headers=hdr_admin,
                )
                assert r_sku_inactive.status_code == 409

                # 3. Duplicate EXTERNAL_ID against ACTIVE m_ext -> HTTP 409
                r_ext_active = await client.post(
                    "/api/v1/catalog/mappings",
                    json={
                        "integration_id": str(alpha["integration_id"]),
                        "external_store_id": alpha["store_1"],
                        "menu_item_id": str(item_2.id),
                        "match_method": "EXTERNAL_ID",
                        "external_item_id": "00123-AbC",
                    },
                    headers=hdr_admin,
                )
                assert r_ext_active.status_code == 409

                # 4. Deactivate m_ext via HTTP PATCH -> duplicate EXTERNAL_ID against INACTIVE row -> HTTP 409 (Option A)
                r_deact = await client.patch(
                    f"/api/v1/catalog/mappings/{m_ext.id}",
                    json={"is_active": False},
                    headers=hdr_admin,
                )
                assert r_deact.status_code == 200 and r_deact.json()["is_active"] is False

                r_ext_inactive = await client.post(
                    "/api/v1/catalog/mappings",
                    json={
                        "integration_id": str(alpha["integration_id"]),
                        "external_store_id": alpha["store_1"],
                        "menu_item_id": str(item_2.id),
                        "match_method": "EXTERNAL_ID",
                        "external_item_id": "00123-AbC",
                    },
                    headers=hdr_admin,
                )
                assert r_ext_inactive.status_code == 409

                # 5. Duplicate NORMALIZED_NAME against INACTIVE m_name -> HTTP 409 (Option A)
                r_name_inactive = await client.post(
                    "/api/v1/catalog/mappings",
                    json={
                        "integration_id": str(alpha["integration_id"]),
                        "external_store_id": alpha["store_1"],
                        "menu_item_id": str(item_2.id),
                        "match_method": "NORMALIZED_NAME",
                        "raw_item_name": "برجر دجاج عربي",
                    },
                    headers=hdr_admin,
                )
                assert r_name_inactive.status_code == 409
        finally:
            test_app.dependency_overrides.clear()
    finally:
        await app_conn.close()
        await app_eng.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_p3_l1_05_composite_fks_and_rls_aware_on_delete_restrict():
    """
    L1-05 (Remediated v1.1 — RLS-Aware Negative Probe):
    - Proves all 4 Composite FKs (`fk_pmim_integration`, `fk_pmim_store_mapping`,
      `fk_pmim_menu_item`, `fk_order_items_menu_item`) reject invalid/cross-tenant references
      with exact `SQLSTATE 23503` and `constraint_name`, while preserving nullable `menu_item_id`
      (`MATCH SIMPLE`).
    - Proves `ON DELETE RESTRICT` physically fires (`SQLSTATE 23503`) under non-superuser
      `ordura_migrator` via transaction-local temporary RLS policies scoped strictly to `Alpha`
      inside a rolled-back transaction (NEVER `DELETE 0`, NEVER `BYPASSRLS`, NEVER superuser),
      then proves ZERO temporary policies or GUCs remain after `ROLLBACK`.
    """
    alembic_url = require_test_alembic_database_url()
    app_url = require_test_app_database_url()
    apply_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", WORKER_APPLY_ROLE_NAME)

    mig_conn = await _connect_role_checked(alembic_url, "ordura_migrator")
    app_conn = await _connect_role_checked(app_url, APP_ROLE_NAME)
    apply_conn = await _connect_role_checked(apply_url, WORKER_APPLY_ROLE_NAME)
    app_eng, app_sf = _create_isolated_app_sf(app_url)
    try:
        # Catalog verification: all 4 Composite FKs have `confdeltype = 'r'` (RESTRICT)
        fk_rows = await mig_conn.fetch(
            """
            SELECT conname, confdeltype::text AS del_type
            FROM pg_catalog.pg_constraint
            WHERE conname IN (
                'fk_pmim_integration',
                'fk_pmim_store_mapping',
                'fk_pmim_menu_item',
                'fk_order_items_menu_item'
            )
            """
        )
        assert {r["conname"]: r["del_type"] for r in fk_rows} == {
            "fk_pmim_integration": "r",
            "fk_pmim_store_mapping": "r",
            "fk_pmim_menu_item": "r",
            "fk_order_items_menu_item": "r",
        }

        alpha = await _seed_catalog_tenant_fixture(app_conn, label="L105A", create_second_branch=False)
        beta = await _seed_catalog_tenant_fixture(app_conn, label="L105B", create_second_branch=False)
        cat_svc = CatalogService()
        map_svc = PartnerMappingService()

        async with app_sf() as session:
            alpha_item_pmim = await cat_svc.create_menu_item(
                session,
                _make_admin_principal(alpha),
                MenuItemCreateRequest(
                    internal_sku=f"L105-PMIM-{alpha['tag'][:6]}",
                    canonical_name_ar="صنف مربوط بجدول الروابط",
                ),
            )
            alpha_item_ord = await cat_svc.create_menu_item(
                session,
                _make_admin_principal(alpha),
                MenuItemCreateRequest(
                    internal_sku=f"L105-ORD-{alpha['tag'][:6]}",
                    canonical_name_ar="صنف مربوط ببنود الطلبات فقط",
                ),
            )
            beta_item = await cat_svc.create_menu_item(
                session,
                _make_admin_principal(beta),
                MenuItemCreateRequest(
                    internal_sku=f"L105-BETA-{beta['tag'][:6]}",
                    canonical_name_ar="صنف بيتا",
                ),
            )
            await map_svc.create_partner_mapping(
                session,
                _make_admin_principal(alpha),
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=alpha_item_pmim.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="L105-PMIM-EXT",
                ),
            )

        # Part A: Composite FK INSERT violations (23503) under `ordura_app` + `ordura_worker_apply`
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
            )
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            for sql_stmt, params, expected_fk in (
                (
                    "INSERT INTO public.partner_menu_item_mappings "
                    "(tenant_id, integration_id, external_store_id, external_item_id, menu_item_id, match_method) "
                    "VALUES ($1, $2, $3, 'FK-INT', $4, 'EXTERNAL_ID')",
                    (alpha["tenant_id"], beta["integration_id"], beta["store_1"], alpha_item_pmim.id),
                    "fk_pmim_integration",
                ),
                (
                    "INSERT INTO public.partner_menu_item_mappings "
                    "(tenant_id, integration_id, external_store_id, external_item_id, menu_item_id, match_method) "
                    "VALUES ($1, $2, 'UNREGISTERED-STORE-999', 'FK-STR', $3, 'EXTERNAL_ID')",
                    (alpha["tenant_id"], alpha["integration_id"], alpha_item_pmim.id),
                    "fk_pmim_store_mapping",
                ),
                (
                    "INSERT INTO public.partner_menu_item_mappings "
                    "(tenant_id, integration_id, external_store_id, external_item_id, menu_item_id, match_method) "
                    "VALUES ($1, $2, $3, 'FK-MI', $4, 'EXTERNAL_ID')",
                    (alpha["tenant_id"], alpha["integration_id"], alpha["store_1"], beta_item.id),
                    "fk_pmim_menu_item",
                ),
            ):
                sp = app_conn.transaction()
                await sp.start()
                try:
                    with pytest.raises(asyncpg.ForeignKeyViolationError) as exc_fk:
                        await app_conn.execute(sql_stmt, *params)
                    assert exc_fk.value.sqlstate == "23503"
                    assert exc_fk.value.constraint_name == expected_fk
                finally:
                    await sp.rollback()

        now_utc = datetime.now(timezone.utc).replace(microsecond=0)
        # `fk_order_items_menu_item`: accepts NULL (MATCH SIMPLE), rejects cross-tenant Beta item,
        # and accepts same-tenant `alpha_item_ord` (creating the link for Part B).
        async with apply_conn.transaction():
            await apply_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            ins_ok = await apply_conn.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'CREATED', $6, $6, 'SAR', 40.000,
                    $7::char(64), false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, $10, $11, 1::bigint, NULL::timestamptz
                )
                """,
                alpha["tenant_id"],
                alpha["branch_1_id"],
                alpha["partner_id"],
                alpha["integration_id"],
                f"ORD-L105-OK-{alpha['tag']}",
                now_utc,
                hashlib.sha256(f"l105-ok-{alpha['tag']}".encode()).hexdigest(),
                json.dumps(
                    [
                        {
                            "line_no": 1,
                            "item_name": "Unmapped",
                            "unit_price": "20.000",
                            "quantity": 1,
                            "line_total": "20.000",
                            "menu_item_id": None,
                        },
                        {
                            "line_no": 2,
                            "item_name": "Mapped",
                            "unit_price": "20.000",
                            "quantity": 1,
                            "line_total": "20.000",
                            "menu_item_id": str(alpha_item_ord.id),
                        },
                    ]
                ),
                f"ev-l105-ok-{alpha['tag']}",
                uuid.uuid4(),
                uuid.uuid4(),
            )
            assert ins_ok["inserted"] is True

            sp_cross_oi = apply_conn.transaction()
            await sp_cross_oi.start()
            try:
                with pytest.raises(asyncpg.ForeignKeyViolationError) as exc_oi_fk:
                    await apply_conn.fetchrow(
                        """
                        SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                            $1, $2, $3, $4, $5, $6, 'NEW', 'CREATED', $6, $6, 'SAR', 20.000,
                            $7::char(64), false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, $10, $11, 1::bigint, NULL::timestamptz
                        )
                        """,
                        alpha["tenant_id"],
                        alpha["branch_1_id"],
                        alpha["partner_id"],
                        alpha["integration_id"],
                        f"ORD-L105-BAD-{alpha['tag']}",
                        now_utc,
                        hashlib.sha256(f"l105-bad-{alpha['tag']}".encode()).hexdigest(),
                        json.dumps(
                            [
                                {
                                    "line_no": 1,
                                    "item_name": "Foreign Beta Item",
                                    "unit_price": "20.000",
                                    "quantity": 1,
                                    "line_total": "20.000",
                                    "menu_item_id": str(beta_item.id),
                                }
                            ]
                        ),
                        f"ev-l105-bad-{alpha['tag']}",
                        uuid.uuid4(),
                        uuid.uuid4(),
                    )
                assert exc_oi_fk.value.sqlstate == "23503"
                assert exc_oi_fk.value.constraint_name == "fk_order_items_menu_item"
            finally:
                await sp_cross_oi.rollback()

        # Part B: RLS-Aware `ON DELETE RESTRICT` Probe as non-superuser `ordura_migrator`
        # 1. Pre-probe confirmation: under FORCE RLS without temporary policy, migrator sees 0 rows
        assert (
            await mig_conn.fetchval(
                "SELECT COUNT(*) FROM public.menu_items WHERE id = ANY($1::uuid[])",
                [alpha_item_pmim.id, alpha_item_ord.id],
            )
            == 0
        )

        # 2. Single explicit transaction rolled back unconditionally in `finally:`
        tx = mig_conn.transaction()
        await tx.start()
        try:
            await mig_conn.execute(
                "SELECT pg_catalog.set_config('ordura.live_probe_mode', 'l1_05_fk_restrict', true)"
            )
            await mig_conn.execute(
                "SELECT pg_catalog.set_config('ordura.live_probe_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            await mig_conn.execute(
                """
                CREATE POLICY _tmp_probe_l105_mi_sel ON public.menu_items
                FOR SELECT TO ordura_migrator
                USING (
                    pg_catalog.current_setting('ordura.live_probe_mode', true) = 'l1_05_fk_restrict'
                    AND tenant_id = NULLIF(pg_catalog.current_setting('ordura.live_probe_tenant_id', true), '')::uuid
                )
                """
            )
            await mig_conn.execute(
                """
                CREATE POLICY _tmp_probe_l105_mi_del ON public.menu_items
                FOR DELETE TO ordura_migrator
                USING (
                    pg_catalog.current_setting('ordura.live_probe_mode', true) = 'l1_05_fk_restrict'
                    AND tenant_id = NULLIF(pg_catalog.current_setting('ordura.live_probe_tenant_id', true), '')::uuid
                )
                """
            )
            # Confirm strict Alpha-only row visibility (2 Alpha rows visible, 0 Beta rows visible)
            assert (
                await mig_conn.fetchval(
                    "SELECT COUNT(*) FROM public.menu_items WHERE id = ANY($1::uuid[])",
                    [alpha_item_pmim.id, alpha_item_ord.id],
                )
                == 2
            )
            assert (
                await mig_conn.fetchval(
                    "SELECT COUNT(*) FROM public.menu_items WHERE id = $1",
                    beta_item.id,
                )
                == 0
            )

            # Probe 1: DELETE item referenced by `partner_menu_item_mappings` -> 23001 `fk_pmim_menu_item`
            sp1 = mig_conn.transaction()
            await sp1.start()
            try:
                with pytest.raises(asyncpg.RestrictViolationError) as exc_del_pmim:
                    await mig_conn.execute(
                        "DELETE FROM public.menu_items WHERE id = $1",
                        alpha_item_pmim.id,
                    )
                assert exc_del_pmim.value.sqlstate == "23001"
                assert exc_del_pmim.value.constraint_name == "fk_pmim_menu_item"
            finally:
                await sp1.rollback()

            # Probe 2: DELETE item referenced only by `order_items` -> 23001 `fk_order_items_menu_item`
            sp2 = mig_conn.transaction()
            await sp2.start()
            try:
                with pytest.raises(asyncpg.RestrictViolationError) as exc_del_oi:
                    await mig_conn.execute(
                        "DELETE FROM public.menu_items WHERE id = $1",
                        alpha_item_ord.id,
                    )
                assert exc_del_oi.value.sqlstate == "23001"
                assert exc_del_oi.value.constraint_name == "fk_order_items_menu_item"
            finally:
                await sp2.rollback()
        finally:
            await tx.rollback()

        # 3. Post-ROLLBACK proof: ZERO lingering temporary policies, ZERO GUCs, Alpha rows intact
        await _assert_zero_temp_probe_policies_and_gucs(mig_conn)
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
            )
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.menu_items WHERE id = ANY($1::uuid[])",
                    [alpha_item_pmim.id, alpha_item_ord.id],
                )
                == 2
            )
    finally:
        await mig_conn.close()
        await app_conn.close()
        await apply_conn.close()
        await app_eng.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_p3_l1_06_worker_apply_select_only_rls_and_parse_queue_42501():
    """
    L1-06:
    - Proves `ordura_worker_apply` holds `SELECT`-only under `FORCE RLS` on `menu_items` and
      `partner_menu_item_mappings` (0 rows without context, Alpha-only with context, live
      `resolve_order_items_catalog()` succeeds, and all 6 `INSERT`/`UPDATE`/`DELETE` raise `42501`).
    - Proves `ordura_worker_parse` and `ordura_worker_queue` receive `SQLSTATE 42501` on all 16
      `SELECT`/`INSERT`/`UPDATE`/`DELETE` attempts across both catalog tables even with Alpha context.
    """
    app_url = require_test_app_database_url()
    wq_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    wp_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)
    wa_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", WORKER_APPLY_ROLE_NAME)

    app_conn = await _connect_role_checked(app_url, APP_ROLE_NAME)
    wq_conn = await _connect_role_checked(wq_url, WORKER_QUEUE_ROLE_NAME)
    wp_conn = await _connect_role_checked(wp_url, WORKER_PARSE_ROLE_NAME)
    wa_conn = await _connect_role_checked(wa_url, WORKER_APPLY_ROLE_NAME)
    app_eng, app_sf = _create_isolated_app_sf(app_url)
    wa_eng, wa_sf = _create_isolated_worker_sf(wa_url, WORKER_APPLY_ROLE_NAME)
    try:
        alpha = await _seed_catalog_tenant_fixture(app_conn, label="L106A", create_second_branch=False)
        beta = await _seed_catalog_tenant_fixture(app_conn, label="L106B", create_second_branch=False)

        async with app_sf() as session:
            a_item = await CatalogService().create_menu_item(
                session,
                _make_admin_principal(alpha),
                MenuItemCreateRequest(internal_sku=f"L106A-{alpha['tag'][:6]}", canonical_name_ar="كبسة ألفا"),
            )
            a_map = await PartnerMappingService().create_partner_mapping(
                session,
                _make_admin_principal(alpha),
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=a_item.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="L106-A-EXT",
                ),
            )
            b_item = await CatalogService().create_menu_item(
                session,
                _make_admin_principal(beta),
                MenuItemCreateRequest(internal_sku=f"L106B-{beta['tag'][:6]}", canonical_name_ar="كبسة بيتا"),
            )
            b_map = await PartnerMappingService().create_partner_mapping(
                session,
                _make_admin_principal(beta),
                PartnerMappingCreateRequest(
                    integration_id=beta["integration_id"],
                    external_store_id=beta["store_1"],
                    menu_item_id=b_item.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="L106-B-EXT",
                ),
            )

        # 1. `ordura_worker_apply`: 0 rows without context; Alpha-only with context; writes -> 42501
        async with wa_conn.transaction():
            assert (
                await wa_conn.fetchval(
                    "SELECT COUNT(*) FROM public.menu_items WHERE id = ANY($1::uuid[])",
                    [a_item.id, b_item.id],
                )
                == 0
            )
            assert (
                await wa_conn.fetchval(
                    "SELECT COUNT(*) FROM public.partner_menu_item_mappings WHERE id = ANY($1::uuid[])",
                    [a_map.id, b_map.id],
                )
                == 0
            )

        async with wa_conn.transaction():
            await wa_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            assert [
                r["id"]
                for r in await wa_conn.fetch(
                    "SELECT id FROM public.menu_items WHERE id = ANY($1::uuid[])",
                    [a_item.id, b_item.id],
                )
            ] == [a_item.id]
            assert [
                r["id"]
                for r in await wa_conn.fetch(
                    "SELECT id FROM public.partner_menu_item_mappings WHERE id = ANY($1::uuid[])",
                    [a_map.id, b_map.id],
                )
            ] == [a_map.id]

            wa_write_probes: tuple[tuple[str, tuple[Any, ...]], ...] = (
                (
                    "INSERT INTO public.menu_items (tenant_id, internal_sku, canonical_name_ar) "
                    "VALUES ($1, 'WA', 'x')",
                    (alpha["tenant_id"],),
                ),
                ("UPDATE public.menu_items SET is_active = false WHERE id = $1", (a_item.id,)),
                ("DELETE FROM public.menu_items WHERE id = $1", (a_item.id,)),
                (
                    "INSERT INTO public.partner_menu_item_mappings "
                    "(tenant_id, integration_id, external_store_id, external_item_id, menu_item_id, match_method) "
                    "VALUES ($1, $2, $3, 'WA', $4, 'EXTERNAL_ID')",
                    (alpha["tenant_id"], alpha["integration_id"], alpha["store_1"], a_item.id),
                ),
                (
                    "UPDATE public.partner_menu_item_mappings SET is_active = false WHERE id = $1",
                    (a_map.id,),
                ),
                (
                    "DELETE FROM public.partner_menu_item_mappings WHERE id = $1",
                    (a_map.id,),
                ),
            )
            for exec_sql, exec_args in wa_write_probes:
                sp = wa_conn.transaction()
                await sp.start()
                try:
                    with pytest.raises(asyncpg.InsufficientPrivilegeError) as exc_wa:
                        await wa_conn.execute(exec_sql, *exec_args)
                    assert exc_wa.value.sqlstate == "42501"
                finally:
                    await sp.rollback()

        # Live `resolve_order_items_catalog()` call via `worker_rls_transaction(ordura_worker_apply)`
        async with wa_sf() as wa_sess:
            async with worker_rls_transaction(
                wa_sess,
                expected_role=WORKER_APPLY_ROLE_NAME,
                tenant_id=alpha["tenant_id"],
            ):
                resolved = await resolve_order_items_catalog(
                    wa_sess,
                    tenant_id=alpha["tenant_id"],
                    integration_id=alpha["integration_id"],
                    trusted_external_store_id=alpha["store_1"],
                    items=(
                        CanonicalOrderItem(
                            line_no=1,
                            external_item_id="L106-A-EXT",
                            item_name="كبسة ألفا",
                            unit_price=Decimal("45.000"),
                            quantity=1,
                            line_total=Decimal("45.000"),
                        ),
                    ),
                )
                assert resolved[1] == a_item.id

        # 2. `ordura_worker_parse` & `ordura_worker_queue`: 16/16 SELECT/INSERT/UPDATE/DELETE -> 42501
        denials = 0
        for role_conn in (wp_conn, wq_conn):
            async with role_conn.transaction():
                await role_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                    str(alpha["tenant_id"]),
                )
                for tbl in ("menu_items", "partner_menu_item_mappings"):
                    for stmt in (
                        f"SELECT id FROM public.{tbl} LIMIT 1",
                        f"INSERT INTO public.{tbl} DEFAULT VALUES",
                        f"UPDATE public.{tbl} SET is_active = false WHERE false",
                        f"DELETE FROM public.{tbl} WHERE false",
                    ):
                        sp = role_conn.transaction()
                        await sp.start()
                        try:
                            with pytest.raises(asyncpg.InsufficientPrivilegeError) as exc_w:
                                await role_conn.execute(stmt)
                            assert exc_w.value.sqlstate == "42501"
                            denials += 1
                        finally:
                            await sp.rollback()
        assert denials == 16
    finally:
        await app_conn.close()
        await wq_conn.close()
        await wp_conn.close()
        await wa_conn.close()
        await app_eng.dispose()
        await wa_eng.dispose()


# =============================================================================
# 5. Track 2 — `APPLY_EVENT` End-to-End (`L2-01` .. `L2-06`)
# =============================================================================


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_p3_l2_01_apply_event_catalog_resolution_semantics_oad01_and_unmapped_store():
    """
    L2-01:
    Live E2E (`T1 -> PARSE_RAW -> APPLY_EVENT -> fn_t2_insert_new_order`) proving all 8 item
    resolution semantics on PostgreSQL 18.4:
    1. Exact `EXTERNAL_ID` preserving leading zeros & mixed case (`00123-AbC` -> `Item-Ext`).
    2. Case mismatch `00123-abc` with matching Arabic name -> strict `No Fallback` (`NULL`).
    3. `external_item_id IS NULL` + Arabic diacritics/`ZWNJ`/NBSP/tabs -> `Item-ArName`.
    4. Arabic spelling/diacritic distinction (`ة/ه`, `ى/ي`, missing diacritics) -> `NULL`.
    5. Active mapping pointing to inactive `menu_items` (`pmim.is_active=true`,
       `menu_items.is_active=false`) -> still resolves to `Item-InactiveCat`.
    6. Inactive mapping (`pmim.is_active=false`) -> `NULL`.
    7. Mapping registered only on `Store-2` -> `NULL` when order arrives on `Store-1`.
    8. Inbound `external_item_id = 'BAD\\u200CID'` (ineligible under `OAD-01` catalog key rules,
       accepted by unchanged inbound contract) -> order succeeds, raw ID preserved verbatim,
       `menu_item_id IS NULL`, zero fallback to `NORMALIZED_NAME`.
    9. `UNMAPPED_STORE` -> `NEEDS_REVIEW / UNMAPPED_STORE` with `0` `Order Core` writes.
    """
    app_url = require_test_app_database_url()
    wq_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    wp_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)
    wa_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", WORKER_APPLY_ROLE_NAME)

    app_conn = await _connect_role_checked(app_url, APP_ROLE_NAME)
    app_eng, app_sf = _create_isolated_app_sf(app_url)
    wq_eng, q_sf = _create_isolated_worker_sf(wq_url, WORKER_QUEUE_ROLE_NAME)
    wp_eng, p_sf = _create_isolated_worker_sf(wp_url, WORKER_PARSE_ROLE_NAME)
    wa_eng, a_sf = _create_isolated_worker_sf(wa_url, WORKER_APPLY_ROLE_NAME)
    try:
        alpha = await _seed_catalog_tenant_fixture(app_conn, label="L201", create_second_branch=True)
        principal = _make_admin_principal(alpha)
        cat_svc = CatalogService()
        map_svc = PartnerMappingService()

        ar_canonical_input = "شاورما  عربي\u00A0مُشَكَّل\u200Cكبير"
        async with app_sf() as session:
            item_ext = await cat_svc.create_menu_item(
                session,
                principal,
                MenuItemCreateRequest(internal_sku=f"L201-EXT-{alpha['tag'][:5]}", canonical_name_ar="صنف خارجي"),
            )
            item_ar = await cat_svc.create_menu_item(
                session,
                principal,
                MenuItemCreateRequest(internal_sku=f"L201-AR-{alpha['tag'][:5]}", canonical_name_ar="شاورما عربي مشكل كبير"),
            )
            item_inact_cat = await cat_svc.create_menu_item(
                session,
                principal,
                MenuItemCreateRequest(
                    internal_sku=f"L201-ICAT-{alpha['tag'][:5]}",
                    canonical_name_ar="صنف معطل بالكتالوج",
                    is_active=False,
                ),
            )
            item_dis_map = await cat_svc.create_menu_item(
                session,
                principal,
                MenuItemCreateRequest(internal_sku=f"L201-DMAP-{alpha['tag'][:5]}", canonical_name_ar="صنف ربطه معطل"),
            )
            item_store2 = await cat_svc.create_menu_item(
                session,
                principal,
                MenuItemCreateRequest(internal_sku=f"L201-S2-{alpha['tag'][:5]}", canonical_name_ar="صنف متجر 2"),
            )

            await map_svc.create_partner_mapping(
                session,
                principal,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item_ext.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="00123-AbC",
                ),
            )
            await map_svc.create_partner_mapping(
                session,
                principal,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item_ar.id,
                    match_method="NORMALIZED_NAME",
                    raw_item_name=ar_canonical_input,
                ),
            )
            await map_svc.create_partner_mapping(
                session,
                principal,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item_inact_cat.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="EXT-INACTIVE-CAT",
                ),
            )
            await map_svc.create_partner_mapping(
                session,
                principal,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item_dis_map.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="EXT-DISABLED-MAP",
                    is_active=False,
                ),
            )
            await map_svc.create_partner_mapping(
                session,
                principal,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_2"],
                    menu_item_id=item_store2.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="EXT-OTHER-STORE",
                ),
            )

        now_utc = datetime.now(timezone.utc)
        placed_iso = format_utc_ms_iso(now_utc - timedelta(minutes=2))
        ev_iso = format_utc_ms_iso(now_utc - timedelta(seconds=30))

        lines_8 = [
            {
                "line_no": 1,
                "external_item_id": "00123-AbC",
                "item_name": "Any Name",
                "unit_price": "10.000",
                "quantity": 1,
                "line_total": "10.000",
            },
            {
                "line_no": 2,
                "external_item_id": "00123-abc",  # Case mismatch + matching Arabic name -> NO FALLBACK
                "item_name": ar_canonical_input,
                "unit_price": "10.000",
                "quantity": 1,
                "line_total": "10.000",
            },
            {
                "line_no": 3,
                "external_item_id": None,
                "item_name": "  شاورما\tعربي\u00A0مُشَكَّل\u200Cكبير  ",
                "unit_price": "10.000",
                "quantity": 1,
                "line_total": "10.000",
            },
            {
                "line_no": 4,
                "external_item_id": None,
                "item_name": "شاورما عربى مشكل كبير",  # `ى` vs `ي` + missing diacritics/ZWNJ -> NULL
                "unit_price": "10.000",
                "quantity": 1,
                "line_total": "10.000",
            },
            {
                "line_no": 5,
                "external_item_id": "EXT-INACTIVE-CAT",
                "item_name": "Inactive Catalog Item",
                "unit_price": "10.000",
                "quantity": 1,
                "line_total": "10.000",
            },
            {
                "line_no": 6,
                "external_item_id": "EXT-DISABLED-MAP",
                "item_name": "Disabled Mapping Item",
                "unit_price": "10.000",
                "quantity": 1,
                "line_total": "10.000",
            },
            {
                "line_no": 7,
                "external_item_id": "EXT-OTHER-STORE",
                "item_name": "Other Store Item",
                "unit_price": "10.000",
                "quantity": 1,
                "line_total": "10.000",
            },
            {
                "line_no": 8,
                "external_item_id": "BAD\u200CID",  # Non-OAD01 Cf in ID + matching name -> verbatim + NULL
                "item_name": ar_canonical_input,
                "unit_price": "10.000",
                "quantity": 1,
                "line_total": "10.000",
            },
        ]
        payload_ok = _build_partner_a_upsert_payload_bytes(
            event_type="ORDER_CREATED",
            event_id=f"EV-L201-OK-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=f"ORD-L201-OK-{alpha['tag']}",
            occurred_at=ev_iso,
            placed_at=placed_iso,
            lines=lines_8,
            total="80.000",
            status="CREATED",
            revision_seq=1,
        )
        _, [apply_ok_id] = await _enqueue_raw_and_parse(
            app_conn,
            q_sf,
            p_sf,
            tenant_id=alpha["tenant_id"],
            source_id=alpha["partner_id"],
            integration_id=alpha["integration_id"],
            payload_bytes=payload_ok,
        )
        c_ok = await _claim_target_job(q_sf, target_job_id=apply_ok_id, job_type="APPLY_EVENT", worker_id="w-l201-ok")
        r_ok = await execute_apply_event(c_ok, t2_session_factory=a_sf)
        assert r_ok.final_job_state == "SUCCEEDED"
        assert r_ok.last_outcome == "CREATED"
        assert r_ok.order_id is not None

        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'false', true)"
            )
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            oi_rows = await app_conn.fetch(
                "SELECT line_no, external_item_id, menu_item_id "
                "FROM public.order_items WHERE order_id = $1 ORDER BY line_no ASC",
                r_ok.order_id,
            )
            by_line = {int(r["line_no"]): dict(r) for r in oi_rows}
            assert len(by_line) == 8
            assert by_line[1]["menu_item_id"] == item_ext.id
            assert by_line[2]["menu_item_id"] is None
            assert by_line[3]["menu_item_id"] == item_ar.id
            assert by_line[4]["menu_item_id"] is None
            assert by_line[5]["menu_item_id"] == item_inact_cat.id
            assert by_line[6]["menu_item_id"] is None
            assert by_line[7]["menu_item_id"] is None
            assert by_line[8]["menu_item_id"] is None
            assert by_line[8]["external_item_id"] == "BAD\u200CID"

        # 9. `UNMAPPED_STORE` -> `NEEDS_REVIEW / UNMAPPED_STORE`, 0 Order Core writes
        payload_unmapped = _build_partner_a_upsert_payload_bytes(
            event_type="ORDER_CREATED",
            event_id=f"EV-L201-UM-{alpha['tag']}",
            store_id=f"UNKNOWN-STORE-{alpha['tag']}",
            order_ref=f"ORD-L201-UM-{alpha['tag']}",
            occurred_at=ev_iso,
            placed_at=placed_iso,
            lines=[lines_8[0]],
            total="10.000",
            status="CREATED",
            revision_seq=1,
        )
        _, [apply_um_id] = await _enqueue_raw_and_parse(
            app_conn,
            q_sf,
            p_sf,
            tenant_id=alpha["tenant_id"],
            source_id=alpha["partner_id"],
            integration_id=alpha["integration_id"],
            payload_bytes=payload_unmapped,
        )
        c_um = await _claim_target_job(q_sf, target_job_id=apply_um_id, job_type="APPLY_EVENT", worker_id="w-l201-um")
        r_um = await execute_apply_event(c_um, t2_session_factory=a_sf)
        assert r_um.final_job_state == "NEEDS_REVIEW"
        assert r_um.reason_code == "UNMAPPED_STORE"
        assert r_um.order_id is None

        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.orders WHERE external_order_id = $1",
                    f"ORD-L201-UM-{alpha['tag']}",
                )
                == 0
            )

        await _assert_invariants_zero_for_tenants(app_conn, q_sf, (alpha["tenant_id"],))
    finally:
        await app_conn.close()
        await app_eng.dispose()
        await wq_eng.dispose()
        await wp_eng.dispose()
        await wa_eng.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_p3_l2_02_created_archive_replace_and_rls_aware_append_only_triggers():
    """
    L2-02 (Remediated v1.1 — RLS-Aware Append-Only Trigger Probe):
    - Event 1 (`CREATED`, v1) persists `order_items.menu_item_id == Item-A`.
    - In-place Option A `PATCH` remaps `EXT-1 -> Item-B`.
    - Event 2 (`ARCHIVE_AND_REPLACE`, v2) updates `order_items.menu_item_id == Item-B` while
      archiving historical `Item-A` snapshot in `order_content_revision_items`.
    - Layer 1 (`ordura_app`): `UPDATE`/`DELETE`/`TRUNCATE` on `order_content_revision_items` -> `42501`.
    - Layer 2 (`ordura_migrator`, non-superuser, `NOBYPASSRLS`): transaction-local RLS-aware
      temporary policies scoped strictly to `Alpha` prove row visibility (`Alpha=1`, `Beta=0`),
      then `UPDATE`/`DELETE`/`TRUNCATE` reach `trg_append_only_immutable` and
      `trg_prevent_immutable_truncate` (`SQLSTATE P0001`), followed by mandatory outer `ROLLBACK`
      and post-`ROLLBACK` zero-residue proof.
    """
    alembic_url = require_test_alembic_database_url()
    app_url = require_test_app_database_url()
    wq_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    wp_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)
    wa_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", WORKER_APPLY_ROLE_NAME)

    mig_conn = await _connect_role_checked(alembic_url, "ordura_migrator")
    app_conn = await _connect_role_checked(app_url, APP_ROLE_NAME)
    app_eng, app_sf = _create_isolated_app_sf(app_url)
    wq_eng, q_sf = _create_isolated_worker_sf(wq_url, WORKER_QUEUE_ROLE_NAME)
    wp_eng, p_sf = _create_isolated_worker_sf(wp_url, WORKER_PARSE_ROLE_NAME)
    wa_eng, a_sf = _create_isolated_worker_sf(wa_url, WORKER_APPLY_ROLE_NAME)
    try:
        alpha = await _seed_catalog_tenant_fixture(app_conn, label="L202A", create_second_branch=False)
        beta = await _seed_catalog_tenant_fixture(app_conn, label="L202B", create_second_branch=False)
        p_alpha = _make_admin_principal(alpha)
        cat_svc = CatalogService()
        map_svc = PartnerMappingService()

        async with app_sf() as session:
            item_a = await cat_svc.create_menu_item(
                session,
                p_alpha,
                MenuItemCreateRequest(internal_sku=f"L202-A-{alpha['tag'][:5]}", canonical_name_ar="صنف أ"),
            )
            item_b = await cat_svc.create_menu_item(
                session,
                p_alpha,
                MenuItemCreateRequest(internal_sku=f"L202-B-{alpha['tag'][:5]}", canonical_name_ar="صنف ب"),
            )
            mapping = await map_svc.create_partner_mapping(
                session,
                p_alpha,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item_a.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="EXT-L202-1",
                ),
            )

        now_utc = datetime.now(timezone.utc)
        placed_iso = format_utc_ms_iso(now_utc - timedelta(minutes=3))
        ev1_iso = format_utc_ms_iso(now_utc - timedelta(seconds=40))
        ev2_iso = format_utc_ms_iso(now_utc - timedelta(seconds=20))
        ord_ref = f"ORD-L202-{alpha['tag']}"

        # 1. Alpha Event 1 (`CREATED`, v1) -> `menu_item_id == item_a.id`
        p1 = _build_partner_a_upsert_payload_bytes(
            event_type="ORDER_CREATED",
            event_id=f"EV-L202-1-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=ord_ref,
            occurred_at=ev1_iso,
            placed_at=placed_iso,
            lines=[
                {
                    "line_no": 1,
                    "external_item_id": "EXT-L202-1",
                    "item_name": "Meal v1",
                    "unit_price": "25.000",
                    "quantity": 1,
                    "line_total": "25.000",
                }
            ],
            total="25.000",
            status="CREATED",
            revision_seq=1,
        )
        _, [j1] = await _enqueue_raw_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=alpha["tenant_id"], source_id=alpha["partner_id"],
            integration_id=alpha["integration_id"], payload_bytes=p1,
        )
        c1 = await _claim_target_job(q_sf, target_job_id=j1, job_type="APPLY_EVENT", worker_id="w-l202-1")
        r1 = await execute_apply_event(c1, t2_session_factory=a_sf)
        assert r1.final_job_state == "SUCCEEDED" and r1.last_outcome == "CREATED" and r1.order_id is not None

        # 2. Option A `PATCH` remap: `EXT-L202-1 -> item_b.id`
        async with app_sf() as session:
            await map_svc.update_partner_mapping(
                session, p_alpha, mapping.id, PartnerMappingUpdateRequest(menu_item_id=item_b.id)
            )

        # 3. Alpha Event 2 (`ARCHIVE_AND_REPLACE`, v2) -> `order_items == item_b`, `ocri == item_a`
        p2 = _build_partner_a_upsert_payload_bytes(
            event_type="ORDER_UPDATED",
            event_id=f"EV-L202-2-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=ord_ref,
            occurred_at=ev2_iso,
            placed_at=placed_iso,
            lines=[
                {
                    "line_no": 1,
                    "external_item_id": "EXT-L202-1",
                    "item_name": "Meal v2",
                    "unit_price": "25.000",
                    "quantity": 2,
                    "line_total": "50.000",
                }
            ],
            total="50.000",
            status="COOKING",
            revision_seq=2,
        )
        _, [j2] = await _enqueue_raw_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=alpha["tenant_id"], source_id=alpha["partner_id"],
            integration_id=alpha["integration_id"], payload_bytes=p2,
        )
        c2 = await _claim_target_job(q_sf, target_job_id=j2, job_type="APPLY_EVENT", worker_id="w-l202-2")
        r2 = await execute_apply_event(c2, t2_session_factory=a_sf)
        assert r2.final_job_state == "SUCCEEDED" and r2.last_outcome == "UPDATED"
        assert r2.apply_result is not None and r2.apply_result.revision_no == 1

        # Also create 1 Beta revision to prove Alpha-only visibility inside the migrator probe
        beta_ord_ref = f"ORD-L202B-{beta['tag']}"
        for seq_no, total_str in ((1, "15.000"), (2, "30.000")):
            pb = _build_partner_a_upsert_payload_bytes(
                event_type="ORDER_CREATED" if seq_no == 1 else "ORDER_UPDATED",
                event_id=f"EV-L202B-{seq_no}-{beta['tag']}",
                store_id=beta["store_1"],
                order_ref=beta_ord_ref,
                occurred_at=ev1_iso if seq_no == 1 else ev2_iso,
                placed_at=placed_iso,
                lines=[
                    {
                        "line_no": 1,
                        "item_name": f"Beta v{seq_no}",
                        "unit_price": total_str,
                        "quantity": 1,
                        "line_total": total_str,
                    }
                ],
                total=total_str,
                status="CREATED" if seq_no == 1 else "COOKING",
                revision_seq=seq_no,
            )
            _, [jb] = await _enqueue_raw_and_parse(
                app_conn, q_sf, p_sf,
                tenant_id=beta["tenant_id"], source_id=beta["partner_id"],
                integration_id=beta["integration_id"], payload_bytes=pb,
            )
            cb = await _claim_target_job(q_sf, target_job_id=jb, job_type="APPLY_EVENT", worker_id=f"w-l202b-{seq_no}")
            rb = await execute_apply_event(cb, t2_session_factory=a_sf)
            assert rb.final_job_state == "SUCCEEDED"

        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            live_item = await app_conn.fetchrow(
                "SELECT quantity, menu_item_id FROM public.order_items WHERE order_id = $1 AND line_no = 1",
                r1.order_id,
            )
            assert live_item["quantity"] == 2 and live_item["menu_item_id"] == item_b.id

            alpha_rev_item = await app_conn.fetchrow(
                """
                SELECT ri.id, ri.quantity, ri.menu_item_id
                FROM public.order_content_revision_items ri
                JOIN public.order_content_revisions r ON r.id = ri.revision_id
                WHERE r.order_id = $1 AND r.revision_no = 1 AND ri.line_no = 1
                """,
                r1.order_id,
            )
            assert alpha_rev_item["quantity"] == 1 and alpha_rev_item["menu_item_id"] == item_a.id
            alpha_rev_item_id = alpha_rev_item["id"]

            # Layer 1 (`ordura_app` GRANT defense): UPDATE / DELETE / TRUNCATE -> SQLSTATE 42501
            for app_sql in (
                "UPDATE public.order_content_revision_items SET menu_item_id = NULL WHERE id = $1",
                "DELETE FROM public.order_content_revision_items WHERE id = $1",
                "TRUNCATE public.order_content_revision_items",
            ):
                sp_app = app_conn.transaction()
                await sp_app.start()
                try:
                    with pytest.raises(asyncpg.InsufficientPrivilegeError) as exc_app:
                        if "$1" in app_sql:
                            await app_conn.execute(app_sql, alpha_rev_item_id)
                        else:
                            await app_conn.execute(app_sql)
                    assert exc_app.value.sqlstate == "42501"
                finally:
                    await sp_app.rollback()

        # Layer 2 (`ordura_migrator` RLS-Aware Append-Only Trigger Probe — NO superuser, NO BYPASSRLS)
        # Pre-probe confirmation: under FORCE RLS without temporary policy, migrator sees 0 rows
        assert (
            await mig_conn.fetchval(
                "SELECT COUNT(*) FROM public.order_content_revision_items WHERE id = $1",
                alpha_rev_item_id,
            )
            == 0
        )

        tx = mig_conn.transaction()
        await tx.start()
        try:
            await mig_conn.execute(
                "SELECT pg_catalog.set_config('ordura.live_probe_mode', 'l2_02_append_only', true)"
            )
            await mig_conn.execute(
                "SELECT pg_catalog.set_config('ordura.live_probe_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            await mig_conn.execute(
                """
                CREATE POLICY _tmp_probe_l202_ocri_sel ON public.order_content_revision_items
                FOR SELECT TO ordura_migrator
                USING (
                    pg_catalog.current_setting('ordura.live_probe_mode', true) = 'l2_02_append_only'
                    AND tenant_id = NULLIF(pg_catalog.current_setting('ordura.live_probe_tenant_id', true), '')::uuid
                )
                """
            )
            await mig_conn.execute(
                """
                CREATE POLICY _tmp_probe_l202_ocri_upd ON public.order_content_revision_items
                FOR UPDATE TO ordura_migrator
                USING (
                    pg_catalog.current_setting('ordura.live_probe_mode', true) = 'l2_02_append_only'
                    AND tenant_id = NULLIF(pg_catalog.current_setting('ordura.live_probe_tenant_id', true), '')::uuid
                )
                WITH CHECK (
                    pg_catalog.current_setting('ordura.live_probe_mode', true) = 'l2_02_append_only'
                    AND tenant_id = NULLIF(pg_catalog.current_setting('ordura.live_probe_tenant_id', true), '')::uuid
                )
                """
            )
            await mig_conn.execute(
                """
                CREATE POLICY _tmp_probe_l202_ocri_del ON public.order_content_revision_items
                FOR DELETE TO ordura_migrator
                USING (
                    pg_catalog.current_setting('ordura.live_probe_mode', true) = 'l2_02_append_only'
                    AND tenant_id = NULLIF(pg_catalog.current_setting('ordura.live_probe_tenant_id', true), '')::uuid
                )
                """
            )

            # Confirm strict Alpha-only row visibility (Alpha row == 1, Beta rows == 0)
            assert (
                await mig_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_content_revision_items WHERE id = $1",
                    alpha_rev_item_id,
                )
                == 1
            )
            assert (
                await mig_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_content_revision_items WHERE tenant_id = $1",
                    beta["tenant_id"],
                )
                == 0
            )

            # UPDATE reaches `trg_append_only_immutable` (`SQLSTATE P0001`, NOT `UPDATE 0`)
            sp_upd = mig_conn.transaction()
            await sp_upd.start()
            try:
                with pytest.raises(asyncpg.RaiseError, match="cannot be updated or deleted") as exc_upd:
                    await mig_conn.execute(
                        "UPDATE public.order_content_revision_items SET menu_item_id = NULL WHERE id = $1",
                        alpha_rev_item_id,
                    )
                assert exc_upd.value.sqlstate == "P0001"
            finally:
                await sp_upd.rollback()

            # DELETE reaches `trg_append_only_immutable` (`SQLSTATE P0001`, NOT `DELETE 0`)
            sp_del = mig_conn.transaction()
            await sp_del.start()
            try:
                with pytest.raises(asyncpg.RaiseError, match="cannot be updated or deleted") as exc_del:
                    await mig_conn.execute(
                        "DELETE FROM public.order_content_revision_items WHERE id = $1",
                        alpha_rev_item_id,
                    )
                assert exc_del.value.sqlstate == "P0001"
            finally:
                await sp_del.rollback()

            # TRUNCATE reaches `trg_prevent_immutable_truncate` (`SQLSTATE P0001`)
            sp_trn = mig_conn.transaction()
            await sp_trn.start()
            try:
                with pytest.raises(asyncpg.RaiseError, match="cannot be truncated") as exc_trn:
                    await mig_conn.execute("TRUNCATE public.order_content_revision_items")
                assert exc_trn.value.sqlstate == "P0001"
            finally:
                await sp_trn.rollback()
        finally:
            await tx.rollback()

        # Post-ROLLBACK proof: 0 temp policies, 0 GUCs, archived snapshot intact (`menu_item_id == item_a.id`)
        await _assert_zero_temp_probe_policies_and_gucs(mig_conn)
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            archived_after = await app_conn.fetchval(
                "SELECT menu_item_id FROM public.order_content_revision_items WHERE id = $1",
                alpha_rev_item_id,
            )
            assert archived_after == item_a.id

        await _assert_invariants_zero_for_tenants(
            app_conn, q_sf, (alpha["tenant_id"], beta["tenant_id"])
        )
    finally:
        await mig_conn.close()
        await app_conn.close()
        await app_eng.dispose()
        await wq_eng.dispose()
        await wp_eng.dispose()
        await wa_eng.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_p3_l2_03_duplicate_ignored_and_safe_bump_preserve_menu_item_id_and_hash():
    """
    L2-03:
    Proves `v1.0.3 §3.3.b (8)` & `§8.2` live on PostgreSQL 18.4:
    - Order created BEFORE any catalog mapping exists -> `order_items.menu_item_id IS NULL`.
    - Active mapping `EXT-LATE -> Item-Late` created afterwards.
    - Subsequent `DUPLICATE_IGNORED` (v1 identical), `SAFE_BUMP` (v2 identical content via
      `fn_t2_bump_order_freshness`), and `STATUS_CHANGE` do NOT rewrite `order_items.menu_item_id`
      (stays `NULL`) and preserve `orders.content_hash` (`content_hash v1`), with `0` revisions.
    """
    app_url = require_test_app_database_url()
    wq_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    wp_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)
    wa_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", WORKER_APPLY_ROLE_NAME)

    app_conn = await _connect_role_checked(app_url, APP_ROLE_NAME)
    app_eng, app_sf = _create_isolated_app_sf(app_url)
    wq_eng, q_sf = _create_isolated_worker_sf(wq_url, WORKER_QUEUE_ROLE_NAME)
    wp_eng, p_sf = _create_isolated_worker_sf(wp_url, WORKER_PARSE_ROLE_NAME)
    wa_eng, a_sf = _create_isolated_worker_sf(wa_url, WORKER_APPLY_ROLE_NAME)
    try:
        alpha = await _seed_catalog_tenant_fixture(app_conn, label="L203", create_second_branch=False)
        principal = _make_admin_principal(alpha)

        now_utc = datetime.now(timezone.utc)
        placed_iso = format_utc_ms_iso(now_utc - timedelta(minutes=2))
        ev1_iso = format_utc_ms_iso(now_utc - timedelta(seconds=40))
        ev2_iso = format_utc_ms_iso(now_utc - timedelta(seconds=30))
        ev3_iso = format_utc_ms_iso(now_utc - timedelta(seconds=20))
        ev4_iso = format_utc_ms_iso(now_utc - timedelta(seconds=10))
        ord_ref = f"ORD-L203-{alpha['tag']}"
        line_late = [
            {
                "line_no": 1,
                "external_item_id": "EXT-LATE-MAP",
                "item_name": "Late Mapped Burger",
                "unit_price": "35.000",
                "quantity": 1,
                "line_total": "35.000",
            }
        ]

        # 1. Event 1 (`CREATED`, v1) BEFORE mapping exists -> `menu_item_id IS NULL`
        p1 = _build_partner_a_upsert_payload_bytes(
            event_type="ORDER_CREATED",
            event_id=f"EV-L203-1-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=ord_ref,
            occurred_at=ev1_iso,
            placed_at=placed_iso,
            lines=line_late,
            total="35.000",
            status="CREATED",
            revision_seq=1,
        )
        _, [j1] = await _enqueue_raw_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=alpha["tenant_id"], source_id=alpha["partner_id"],
            integration_id=alpha["integration_id"], payload_bytes=p1,
        )
        c1 = await _claim_target_job(q_sf, target_job_id=j1, job_type="APPLY_EVENT", worker_id="w-l203-1")
        r1 = await execute_apply_event(c1, t2_session_factory=a_sf)
        assert r1.final_job_state == "SUCCEEDED" and r1.last_outcome == "CREATED" and r1.order_id is not None

        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            hash_1 = await app_conn.fetchval(
                "SELECT content_hash FROM public.orders WHERE id = $1", r1.order_id
            )
            assert (
                await app_conn.fetchval(
                    "SELECT menu_item_id FROM public.order_items WHERE order_id = $1 AND line_no = 1",
                    r1.order_id,
                )
                is None
            )

        # 2. Create active catalog mapping AFTER order already exists
        async with app_sf() as session:
            item_late = await CatalogService().create_menu_item(
                session,
                principal,
                MenuItemCreateRequest(internal_sku=f"L203-LATE-{alpha['tag'][:5]}", canonical_name_ar="برجر مربوط لاحقاً"),
            )
            await PartnerMappingService().create_partner_mapping(
                session,
                principal,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item_late.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="EXT-LATE-MAP",
                ),
            )

        # 3. Event 2 (`DUPLICATE_IGNORED`, same content + v1) -> 0 bump calls, `source_version=1`, `menu_item_id` stays NULL
        bump_spy = _BumpSpyOrderCoreGatewayProxy()
        p2 = _build_partner_a_upsert_payload_bytes(
            event_type="ORDER_UPDATED",
            event_id=f"EV-L203-2-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=ord_ref,
            occurred_at=ev2_iso,
            placed_at=placed_iso,
            lines=line_late,
            total="35.000",
            status=None,
            revision_seq=1,
        )
        _, [j2] = await _enqueue_raw_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=alpha["tenant_id"], source_id=alpha["partner_id"],
            integration_id=alpha["integration_id"], payload_bytes=p2,
        )
        c2 = await _claim_target_job(q_sf, target_job_id=j2, job_type="APPLY_EVENT", worker_id="w-l203-2")
        r2 = await execute_apply_event(c2, t2_session_factory=a_sf, gateway=bump_spy)
        assert r2.final_job_state == "SUCCEEDED" and r2.last_outcome == "DUPLICATE_IGNORED"
        assert r2.apply_result is not None
        assert r2.apply_result.content_outcome == "DUPLICATE_IGNORED"
        assert r2.apply_result.content_reason == "CONTENT_HASH_MATCH"
        assert len(bump_spy.bump_calls) == 0, f"Event 2 (v1 duplicate) must NOT invoke bump_order_freshness: {bump_spy.bump_calls}"

        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            ord_after_e2 = await app_conn.fetchrow(
                "SELECT source_version, content_hash FROM public.orders WHERE id = $1",
                r1.order_id,
            )
            assert ord_after_e2["source_version"] == 1
            assert ord_after_e2["content_hash"] == hash_1
            assert (
                await app_conn.fetchval(
                    "SELECT menu_item_id FROM public.order_items WHERE order_id = $1 AND line_no = 1",
                    r1.order_id,
                )
                is None
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_content_revisions WHERE order_id = $1",
                    r1.order_id,
                )
                == 0
            )

        # 4. Event 3 (`SAFE_BUMP` internal ContentPathDecision.action: identical content + newer `revision_seq = 2`):
        #    Per frozen Migration 002 `ck_jobs_last_outcome_values` and `order_management_service.py`,
        #    `SAFE_BUMP` calls `fn_t2_bump_order_freshness` (`source_version: 1 -> 2`) while persisting
        #    `last_outcome == 'DUPLICATE_IGNORED'` (`content_outcome == 'DUPLICATE_IGNORED'`,
        #    `content_reason == 'CONTENT_HASH_MATCH'`) and NEVER rewriting `order_items.menu_item_id`.
        p3 = _build_partner_a_upsert_payload_bytes(
            event_type="ORDER_UPDATED",
            event_id=f"EV-L203-3-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=ord_ref,
            occurred_at=ev3_iso,
            placed_at=placed_iso,
            lines=line_late,
            total="35.000",
            status=None,
            revision_seq=2,
        )
        _, [j3] = await _enqueue_raw_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=alpha["tenant_id"], source_id=alpha["partner_id"],
            integration_id=alpha["integration_id"], payload_bytes=p3,
        )
        c3 = await _claim_target_job(q_sf, target_job_id=j3, job_type="APPLY_EVENT", worker_id="w-l203-3")
        r3 = await execute_apply_event(c3, t2_session_factory=a_sf, gateway=bump_spy)
        assert r3.final_job_state == "SUCCEEDED" and r3.last_outcome == "DUPLICATE_IGNORED"
        assert r3.apply_result is not None
        assert r3.apply_result.content_outcome == "DUPLICATE_IGNORED"
        assert r3.apply_result.content_reason == "CONTENT_HASH_MATCH"
        assert len(bump_spy.bump_calls) == 1, f"Event 3 (SAFE_BUMP) must invoke bump_order_freshness exactly once: {bump_spy.bump_calls}"
        assert bump_spy.bump_calls[0]["order_id"] == r1.order_id
        assert bump_spy.bump_calls[0]["expected_source_version"] == 1
        assert bump_spy.bump_calls[0]["new_source_version"] == 2
        assert bump_spy.bump_calls[0]["bumped"] is True

        # Immediate DB check right after Event 3 (before Event 4) proving `source_version: 1 -> 2`
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            ord_after_e3 = await app_conn.fetchrow(
                "SELECT source_version, content_hash FROM public.orders WHERE id = $1",
                r1.order_id,
            )
            assert ord_after_e3["source_version"] == 2
            assert ord_after_e3["content_hash"] == hash_1
            assert (
                await app_conn.fetchval(
                    "SELECT menu_item_id FROM public.order_items WHERE order_id = $1 AND line_no = 1",
                    r1.order_id,
                )
                is None
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_content_revisions WHERE order_id = $1",
                    r1.order_id,
                )
                == 0
            )

        # 5. Event 4 (`STATUS_CHANGE`) -> status advances cleanly, `menu_item_id` stays NULL
        p4 = _build_partner_a_status_payload_bytes(
            event_id=f"EV-L203-4-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=ord_ref,
            occurred_at=ev4_iso,
            status="COOKING",
        )
        _, [j4] = await _enqueue_raw_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=alpha["tenant_id"], source_id=alpha["partner_id"],
            integration_id=alpha["integration_id"], payload_bytes=p4,
        )
        c4 = await _claim_target_job(q_sf, target_job_id=j4, job_type="APPLY_EVENT", worker_id="w-l203-4")
        r4 = await execute_apply_event(c4, t2_session_factory=a_sf)
        assert r4.final_job_state == "SUCCEEDED" and r4.last_outcome == "STATUS_APPLIED"

        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            ord_after = await app_conn.fetchrow(
                "SELECT status, source_version, content_hash FROM public.orders WHERE id = $1",
                r1.order_id,
            )
            assert ord_after["status"] == "PREPARING"
            assert ord_after["source_version"] == 2
            assert ord_after["content_hash"] == hash_1
            assert (
                await app_conn.fetchval(
                    "SELECT menu_item_id FROM public.order_items WHERE order_id = $1 AND line_no = 1",
                    r1.order_id,
                )
                is None
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_content_revisions WHERE order_id = $1",
                    r1.order_id,
                )
                == 0
            )

        await _assert_invariants_zero_for_tenants(app_conn, q_sf, (alpha["tenant_id"],))
    finally:
        await app_conn.close()
        await app_eng.dispose()
        await wq_eng.dispose()
        await wp_eng.dispose()
        await wa_eng.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_p3_l2_04_idempotency_savepoint_and_deterministic_l3_cas0_rollback():
    """
    L2-04 (Remediated v1.1 — 100% Deterministic `L3 CAS = 0` Mechanism):
    - Part A (`Idempotency`): duplicate replay leaves 1 order, 1 order_item (`Item-CAS`), 1 status row.
    - Part B (`SAVEPOINT` rollback — `UD-P2-06 Option B`): `FRESHNESS_TIE_CONFLICT` after catalog
      lookup rolls back `SAVEPOINT`, preserving `Order Core` and marking job `NEEDS_REVIEW`.
    - Part C (Deterministic `L3 CAS = 0 / LK-2`): real `claim_next_job(lease_seconds=1)` +
      `_DeterministicLeaseExpiryGatewayProxy` polling PostgreSQL `clock_timestamp() > lease_expires_at`
      + real `run_reaper_batch(backoff_schedule_seconds=(0,0,0,0))` -> deterministic
      `LeaseLostRollbackSignal`, 0 orphan rows in `Order Core`, then clean recovery saving `Item-CAS`.
    """
    app_url = require_test_app_database_url()
    wq_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    wp_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)
    wa_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", WORKER_APPLY_ROLE_NAME)

    app_conn = await _connect_role_checked(app_url, APP_ROLE_NAME)
    wq_clock_conn = await _connect_role_checked(wq_url, WORKER_QUEUE_ROLE_NAME)
    app_eng, app_sf = _create_isolated_app_sf(app_url)
    wq_eng, q_sf = _create_isolated_worker_sf(wq_url, WORKER_QUEUE_ROLE_NAME)
    wp_eng, p_sf = _create_isolated_worker_sf(wp_url, WORKER_PARSE_ROLE_NAME)
    wa_eng, a_sf = _create_isolated_worker_sf(wa_url, WORKER_APPLY_ROLE_NAME)
    try:
        alpha = await _seed_catalog_tenant_fixture(app_conn, label="L204", create_second_branch=False)
        principal = _make_admin_principal(alpha)

        async with app_sf() as session:
            item_cas = await CatalogService().create_menu_item(
                session,
                principal,
                MenuItemCreateRequest(internal_sku=f"L204-CAS-{alpha['tag'][:5]}", canonical_name_ar="صنف كاس"),
            )
            await PartnerMappingService().create_partner_mapping(
                session,
                principal,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item_cas.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="EXT-L204-CAS",
                ),
            )

        now_utc = datetime.now(timezone.utc)
        placed_iso = format_utc_ms_iso(now_utc - timedelta(minutes=2))
        ev1_iso = format_utc_ms_iso(now_utc - timedelta(seconds=30))
        ev2_iso = format_utc_ms_iso(now_utc - timedelta(seconds=15))

        # Part A & B: Idempotency + SAVEPOINT rollback (`FRESHNESS_TIE_CONFLICT`)
        ord_idem_ref = f"ORD-L204-IDEM-{alpha['tag']}"
        base_lines = [
            {
                "line_no": 1,
                "external_item_id": "EXT-L204-CAS",
                "item_name": "CAS Meal",
                "unit_price": "40.000",
                "quantity": 1,
                "line_total": "40.000",
            }
        ]
        p_init = _build_partner_a_upsert_payload_bytes(
            event_type="ORDER_CREATED",
            event_id=f"EV-L204-IDEM-1-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=ord_idem_ref,
            occurred_at=ev1_iso,
            placed_at=placed_iso,
            lines=base_lines,
            total="40.000",
            status="COOKING",
            revision_seq=2,
        )
        _, [j_init] = await _enqueue_raw_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=alpha["tenant_id"], source_id=alpha["partner_id"],
            integration_id=alpha["integration_id"], payload_bytes=p_init,
        )
        c_init = await _claim_target_job(q_sf, target_job_id=j_init, job_type="APPLY_EVENT", worker_id="w-l204-init")
        r_init = await execute_apply_event(c_init, t2_session_factory=a_sf)
        assert r_init.final_job_state == "SUCCEEDED" and r_init.last_outcome == "CREATED" and r_init.order_id is not None

        # Replay exact duplicate & assert explicit Idempotency row counts across all 5 Order Core tables
        _, [j_dup] = await _enqueue_raw_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=alpha["tenant_id"], source_id=alpha["partner_id"],
            integration_id=alpha["integration_id"], payload_bytes=p_init,
        )
        c_dup = await _claim_target_job(q_sf, target_job_id=j_dup, job_type="APPLY_EVENT", worker_id="w-l204-dup")
        r_dup = await execute_apply_event(c_dup, t2_session_factory=a_sf)
        assert r_dup.final_job_state == "SUCCEEDED" and r_dup.last_outcome == "DUPLICATE_IGNORED"

        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.orders WHERE external_order_id = $1",
                    ord_idem_ref,
                )
                == 1
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_items WHERE order_id = $1",
                    r_init.order_id,
                )
                == 1
            )
            assert (
                await app_conn.fetchval(
                    "SELECT menu_item_id FROM public.order_items WHERE order_id = $1 AND line_no = 1",
                    r_init.order_id,
                )
                == item_cas.id
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_status_history WHERE order_id = $1",
                    r_init.order_id,
                )
                == 1
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_content_revisions WHERE order_id = $1",
                    r_init.order_id,
                )
                == 0
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_content_revision_items WHERE tenant_id = $1",
                    alpha["tenant_id"],
                )
                == 0
            )

        # SAVEPOINT rollback: changed content with tied `revision_seq = 2` + valid READY status
        p_tie = _build_partner_a_upsert_payload_bytes(
            event_type="ORDER_UPDATED",
            event_id=f"EV-L204-TIE-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=ord_idem_ref,
            occurred_at=ev2_iso,
            placed_at=placed_iso,
            lines=[
                {
                    "line_no": 1,
                    "external_item_id": "EXT-L204-CAS",
                    "item_name": "CAS Meal XL",
                    "unit_price": "55.000",
                    "quantity": 1,
                    "line_total": "55.000",
                }
            ],
            total="55.000",
            status="READY_FOR_PICKUP",
            revision_seq=2,
        )
        _, [j_tie] = await _enqueue_raw_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=alpha["tenant_id"], source_id=alpha["partner_id"],
            integration_id=alpha["integration_id"], payload_bytes=p_tie,
        )
        c_tie = await _claim_target_job(q_sf, target_job_id=j_tie, job_type="APPLY_EVENT", worker_id="w-l204-tie")
        r_tie = await execute_apply_event(c_tie, t2_session_factory=a_sf)
        assert r_tie.final_job_state == "NEEDS_REVIEW"
        assert r_tie.reason_code == "FRESHNESS_TIE_CONFLICT"
        assert r_tie.savepoint_rolled_back is True

        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            ord_tie = await app_conn.fetchrow(
                "SELECT status, total_amount FROM public.orders WHERE id = $1", r_init.order_id
            )
            assert ord_tie["status"] == "PREPARING" and ord_tie["total_amount"] == Decimal("40.000")
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_content_revisions WHERE order_id = $1",
                    r_init.order_id,
                )
                == 0
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_status_history "
                    "WHERE order_id = $1 AND status = 'READY'",
                    r_init.order_id,
                )
                == 0
            )
            assert (
                await app_conn.fetchval(
                    "SELECT menu_item_id FROM public.order_items WHERE order_id = $1 AND line_no = 1",
                    r_init.order_id,
                )
                == item_cas.id
            )

        # Part C: 100% Deterministic `L3 CAS = 0` (`LK-2`) Full Outer T2 Rollback + Recovery
        ord_cas_ref = f"ORD-L204-CAS0-{alpha['tag']}"
        p_cas = _build_partner_a_upsert_payload_bytes(
            event_type="ORDER_CREATED",
            event_id=f"EV-L204-CAS0-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=ord_cas_ref,
            occurred_at=ev1_iso,
            placed_at=placed_iso,
            lines=base_lines,
            total="40.000",
            status="CREATED",
            revision_seq=1,
        )
        _, [j_cas] = await _enqueue_raw_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=alpha["tenant_id"], source_id=alpha["partner_id"],
            integration_id=alpha["integration_id"], payload_bytes=p_cas,
        )
        c_stale = await _claim_target_job(
            q_sf,
            target_job_id=j_cas,
            job_type="APPLY_EVENT",
            worker_id="w-l204-stale",
            lease_seconds=1,
        )
        proxy = _DeterministicLeaseExpiryGatewayProxy(
            queue_sf=q_sf,
            queue_clock_conn=wq_clock_conn,
            target_job=c_stale,
        )
        with pytest.raises(LeaseLostRollbackSignal):
            await execute_apply_event(c_stale, t2_session_factory=a_sf, gateway=proxy)

        assert proxy.created_order_id_before_rollback is not None
        assert proxy.reaper_result is not None

        # Verify ZERO orphan rows across ALL 5 Order Core tables after outer T2 rollback
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.orders WHERE external_order_id = $1 OR id = $2",
                    ord_cas_ref,
                    proxy.created_order_id_before_rollback,
                )
                == 0
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_items WHERE order_id = $1",
                    proxy.created_order_id_before_rollback,
                )
                == 0
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_status_history WHERE order_id = $1",
                    proxy.created_order_id_before_rollback,
                )
                == 0
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_content_revisions WHERE order_id = $1",
                    proxy.created_order_id_before_rollback,
                )
                == 0
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_content_revision_items WHERE tenant_id = $1",
                    alpha["tenant_id"],
                )
                == 0
            )
            job_after_reap = await app_conn.fetchrow(
                "SELECT state, failed_attempts, attempt_token FROM public.processing_jobs WHERE id = $1",
                j_cas,
            )
            assert job_after_reap["state"] == "QUEUED"
            assert job_after_reap["failed_attempts"] == 1
            assert job_after_reap["attempt_token"] is None
            att1_outcome = await app_conn.fetchval(
                "SELECT outcome FROM public.job_attempt_history WHERE id = $1",
                c_stale.attempt_id,
            )
            assert att1_outcome == "LEASE_EXPIRED"

        # Clean Recovery: re-claim & execute with default gateway -> SUCCEEDED / CREATED + `item_cas.id`
        c_rec = await _claim_target_job(
            q_sf,
            target_job_id=j_cas,
            job_type="APPLY_EVENT",
            worker_id="w-l204-recovery",
            lease_seconds=60,
        )
        r_rec = await execute_apply_event(c_rec, t2_session_factory=a_sf)
        assert r_rec.final_job_state == "SUCCEEDED" and r_rec.last_outcome == "CREATED"
        assert r_rec.order_id is not None

        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            assert (
                await app_conn.fetchval(
                    "SELECT menu_item_id FROM public.order_items WHERE order_id = $1 AND line_no = 1",
                    r_rec.order_id,
                )
                == item_cas.id
            )

        await _assert_invariants_zero_for_tenants(app_conn, q_sf, (alpha["tenant_id"],))
    finally:
        await app_conn.close()
        await wq_clock_conn.close()
        await app_eng.dispose()
        await wq_eng.dispose()
        await wp_eng.dispose()
        await wa_eng.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_p3_l2_05_l1_l2_concurrency_exact_pg_locks_proof_and_zero_deadlocks():
    """
    L2-05 (Remediated v1.1 — Exact 64-Bit `L1` `pg_locks` Contention Proof & Zero Deadlocks):
    - Phase A (Deterministic Same-`ordering_key` Contention):
      * Worker 1 (`v1 CREATED`) acquires `L1` and pauses inside `_ContentionGatewayProxy` after
        `fn_t2_insert_new_order` while holding the exact `L1` advisory lock (`w1_backend_pid`).
      * Workers 2, 3, 4 (`v2 ARCHIVE_AND_REPLACE`, `v2 DUPLICATE`, `STATUS_CHANGE -> PREPARING`)
        launch simultaneously via `asyncio.Barrier(3)` and block inside PostgreSQL on `L1`.
      * External monitor (`ordura_migrator`) polls `pg_catalog.pg_locks` matching the exact
        64-bit `hashtextextended(ordering_key, 0)` split into unsigned 32-bit `classid`/`objid`
        (`objsubid = 1`, `locktype = 'advisory'`, `mode = 'ExclusiveLock'`, `database = current_database()`),
        asserting `granted_pids == [w1_backend_pid]` AND `len(waiting_pids) == 3` (all distinct
        from `w1_backend_pid`) BEFORE releasing Worker 1!
      * Proves order-invariant final state (`status='PREPARING'`, `source_version=2`,
        `order_items.menu_item_id == item_b.id`, `order_content_revision_items.menu_item_id == item_a.id`).
    - Phase B (14-Way `asyncio.Barrier` Multi-Key + Concurrent `ordura_app` `PATCH` Stress):
      * 12 concurrent `execute_apply_event()` workers across 6 distinct `ordering_key`s + 2
        concurrent `PartnerMappingService.update_partner_mapping()` tasks launch simultaneously.
      * Asserts `delta_deadlocks == 0` in `pg_stat_database`, `0` `SQLSTATE 40P01` errors,
        `0` `TransientProcessingError(reason_code='DEADLOCK')`, and `I1..I7 == 0`, `I10 == 0`.
    """
    alembic_url = require_test_alembic_database_url()
    app_url = require_test_app_database_url()
    wq_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    wp_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)
    wa_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", WORKER_APPLY_ROLE_NAME)

    mig_conn = await _connect_role_checked(alembic_url, "ordura_migrator")
    app_conn = await _connect_role_checked(app_url, APP_ROLE_NAME)
    app_eng, app_sf = _create_isolated_app_sf(app_url)
    wq_eng, q_sf = _create_isolated_worker_sf(wq_url, WORKER_QUEUE_ROLE_NAME)
    wp_eng, p_sf = _create_isolated_worker_sf(wp_url, WORKER_PARSE_ROLE_NAME)
    wa_eng, a_sf = _create_isolated_worker_sf(wa_url, WORKER_APPLY_ROLE_NAME)
    try:
        # Explicitly verify NullPool on worker_apply (>= 12 concurrent tasks) & app (>= 2 concurrent PATCHes)
        assert isinstance(wa_eng.pool, NullPool), (
            f"L2-05 requires NullPool (unbounded >=12 concurrent connections) on worker_apply, got {type(wa_eng.pool)}"
        )
        assert isinstance(app_eng.pool, NullPool), (
            f"L2-05 requires NullPool (unbounded >=2 concurrent connections) on ordura_app, got {type(app_eng.pool)}"
        )

        deadlocks_before = int(
            await mig_conn.fetchval(
                "SELECT deadlocks FROM pg_catalog.pg_stat_database WHERE datname = current_database()"
            )
        )

        alpha = await _seed_catalog_tenant_fixture(app_conn, label="L205", create_second_branch=False)
        principal = _make_admin_principal(alpha)
        cat_svc = CatalogService()
        map_svc = PartnerMappingService()

        async with app_sf() as session:
            item_a = await cat_svc.create_menu_item(
                session,
                principal,
                MenuItemCreateRequest(internal_sku=f"L205-A-{alpha['tag'][:5]}", canonical_name_ar="صنف توازي أ"),
            )
            item_b = await cat_svc.create_menu_item(
                session,
                principal,
                MenuItemCreateRequest(internal_sku=f"L205-B-{alpha['tag'][:5]}", canonical_name_ar="صنف توازي ب"),
            )
            await map_svc.create_partner_mapping(
                session,
                principal,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item_a.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="EXT-L205-V1",
                ),
            )
            await map_svc.create_partner_mapping(
                session,
                principal,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item_b.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="EXT-L205-V2",
                ),
            )
            patch_map_1 = await map_svc.create_partner_mapping(
                session,
                principal,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item_a.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="EXT-L205-PATCH-1",
                ),
            )
            patch_map_2 = await map_svc.create_partner_mapping(
                session,
                principal,
                PartnerMappingCreateRequest(
                    integration_id=alpha["integration_id"],
                    external_store_id=alpha["store_1"],
                    menu_item_id=item_a.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="EXT-L205-PATCH-2",
                ),
            )

        now_utc = datetime.now(timezone.utc)
        placed_iso = format_utc_ms_iso(now_utc - timedelta(minutes=2))
        ev1_iso = format_utc_ms_iso(now_utc - timedelta(seconds=40))
        ev2_iso = format_utc_ms_iso(now_utc - timedelta(seconds=25))
        ev3_iso = format_utc_ms_iso(now_utc - timedelta(seconds=10))

        # ---------------------------------------------------------------------
        # Phase A: Deterministic `L1` Contention on Exact `ordering_key`
        # ---------------------------------------------------------------------
        ord_a_ref = f"ORD-L205-A-{alpha['tag']}"
        v1_bytes = _build_partner_a_upsert_payload_bytes(
            event_type="ORDER_CREATED",
            event_id=f"EV-L205-A1-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=ord_a_ref,
            occurred_at=ev1_iso,
            placed_at=placed_iso,
            lines=[
                {
                    "line_no": 1,
                    "external_item_id": "EXT-L205-V1",
                    "item_name": "Conc v1",
                    "unit_price": "25.000",
                    "quantity": 1,
                    "line_total": "25.000",
                }
            ],
            total="25.000",
            status="CREATED",
            revision_seq=1,
        )
        v2_lines = [
            {
                "line_no": 1,
                "external_item_id": "EXT-L205-V2",
                "item_name": "Conc v2",
                "unit_price": "50.000",
                "quantity": 1,
                "line_total": "50.000",
            }
        ]
        v2a_bytes = _build_partner_a_upsert_payload_bytes(
            event_type="ORDER_UPDATED",
            event_id=f"EV-L205-A2A-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=ord_a_ref,
            occurred_at=ev2_iso,
            placed_at=placed_iso,
            lines=v2_lines,
            total="50.000",
            status=None,  # Status-less replacement so ordering vs STATUS_CHANGE is 100% invariant
            revision_seq=2,
        )
        v2b_bytes = _build_partner_a_upsert_payload_bytes(
            event_type="ORDER_UPDATED",
            event_id=f"EV-L205-A2B-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=ord_a_ref,
            occurred_at=ev2_iso,
            placed_at=placed_iso,
            lines=v2_lines,
            total="50.000",
            status=None,
            revision_seq=2,
        )
        st_bytes = _build_partner_a_status_payload_bytes(
            event_id=f"EV-L205-AST-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=ord_a_ref,
            occurred_at=ev3_iso,
            status="COOKING",
        )

        claimed_phase_a: list[ClaimedJob] = []
        for idx, raw_b in enumerate((v1_bytes, v2a_bytes, v2b_bytes, st_bytes), start=1):
            _, [jid] = await _enqueue_raw_and_parse(
                app_conn, q_sf, p_sf,
                tenant_id=alpha["tenant_id"], source_id=alpha["partner_id"],
                integration_id=alpha["integration_id"], payload_bytes=raw_b,
                worker_id=f"p3-l205a-parse-{idx}",
            )
            claimed_phase_a.append(
                await _claim_target_job(
                    q_sf,
                    target_job_id=jid,
                    job_type="APPLY_EVENT",
                    worker_id=f"w-l205a-{idx}",
                    lease_seconds=60,
                )
            )

        c_w1, c_w2, c_w3, c_w4 = claimed_phase_a
        target_ordering_key = c_w1.ordering_key
        assert target_ordering_key is not None
        assert c_w2.ordering_key == target_ordering_key
        assert c_w3.ordering_key == target_ordering_key
        assert c_w4.ordering_key == target_ordering_key

        w1_holding_l1 = asyncio.Event()
        release_w1 = asyncio.Event()
        peers_barrier = asyncio.Barrier(3)
        w1_proxy = _ContentionGatewayProxy(
            w1_holding_l1=w1_holding_l1,
            release_w1=release_w1,
            timeout_seconds=15.0,
        )
        observed_lock_proof: dict[str, Any] = {}
        peer_pids: dict[str, int] = {}

        async def _run_w1():
            return await execute_apply_event(c_w1, t2_session_factory=a_sf, gateway=w1_proxy)

        async def _run_peer(peer_label: str, claimed_peer: ClaimedJob):
            await asyncio.wait_for(w1_holding_l1.wait(), timeout=10.0)
            await asyncio.wait_for(peers_barrier.wait(), timeout=10.0)
            peer_sf = _PeerPidCapturingSessionFactory(
                a_sf,
                peer_label=peer_label,
                pid_registry=peer_pids,
            )
            return await execute_apply_event(
                claimed_peer,
                t2_session_factory=peer_sf,  # type: ignore[arg-type]
            )

        async def _monitor_exact_l1_pg_locks() -> None:
            try:
                await asyncio.wait_for(w1_holding_l1.wait(), timeout=10.0)
                assert w1_proxy.w1_backend_pid is not None
                loop = asyncio.get_running_loop()
                deadline = loop.time() + 10.0
                while True:
                    lock_rows = await mig_conn.fetch(
                        """
                        SELECT l.pid, l.mode, l.granted
                        FROM pg_catalog.pg_locks l
                        WHERE l.locktype = 'advisory'
                          AND l.database = (
                              SELECT oid FROM pg_catalog.pg_database WHERE datname = current_database()
                          )
                          AND l.objsubid = 1
                          AND l.mode = 'ExclusiveLock'
                          AND l.classid::bigint = (
                              (pg_catalog.hashtextextended($1, 0) >> 32) & 4294967295::bigint
                          )
                          AND l.objid::bigint = (
                              pg_catalog.hashtextextended($1, 0) & 4294967295::bigint
                          )
                        ORDER BY l.granted DESC, l.pid ASC
                        """,
                        target_ordering_key,
                    )
                    granted_pids = [int(r["pid"]) for r in lock_rows if r["granted"] is True]
                    waiting_pids = [int(r["pid"]) for r in lock_rows if r["granted"] is False]
                    captured_peer_pid_set = set(peer_pids.values())
                    if (
                        len(peer_pids) == 3
                        and len(captured_peer_pid_set) == 3
                        and w1_proxy.w1_backend_pid not in captured_peer_pid_set
                        and granted_pids == [w1_proxy.w1_backend_pid]
                        and len(waiting_pids) == 3
                        and len(set(waiting_pids)) == 3
                        and set(waiting_pids) == captured_peer_pid_set
                    ):
                        observed_lock_proof["granted_pids"] = granted_pids
                        observed_lock_proof["waiting_pids"] = waiting_pids
                        observed_lock_proof["peer_pids"] = dict(peer_pids)
                        return
                    if loop.time() >= deadline:
                        raise AssertionError(
                            "Did not observe exact L1 pg_locks contention matching W1 + W2/W3/W4 "
                            f"for ordering_key={target_ordering_key!r}: "
                            f"w1_pid={w1_proxy.w1_backend_pid}, peer_pids={peer_pids}, "
                            f"granted={granted_pids}, waiting={waiting_pids}"
                        )
                    await asyncio.sleep(0.03)
            finally:
                release_w1.set()

        r_w1, r_w2, r_w3, r_w4, _ = await asyncio.gather(
            _run_w1(),
            _run_peer("w2", c_w2),
            _run_peer("w3", c_w3),
            _run_peer("w4", c_w4),
            _monitor_exact_l1_pg_locks(),
        )

        # Assert exact L1 lock contention matched W1 holder + exact W2/W3/W4 peer PIDs
        assert observed_lock_proof.get("granted_pids") == [w1_proxy.w1_backend_pid]
        assert len(observed_lock_proof.get("waiting_pids", [])) == 3
        assert len(peer_pids) == 3 and len(set(peer_pids.values())) == 3
        assert set(observed_lock_proof.get("waiting_pids", [])) == set(peer_pids.values())
        assert w1_proxy.w1_backend_pid not in set(peer_pids.values())
        assert w1_proxy.timeline == ["w1_inserted_while_holding_l1", "w1_released_to_commit"]
        assert r_w1.final_job_state == "SUCCEEDED" and r_w1.last_outcome == "CREATED"
        assert sorted([r_w2.last_outcome, r_w3.last_outcome]) == ["DUPLICATE_IGNORED", "UPDATED"]
        assert r_w4.final_job_state == "SUCCEEDED" and r_w4.last_outcome == "STATUS_APPLIED"

        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            ord_a = await app_conn.fetchrow(
                "SELECT id, status, source_version, total_amount FROM public.orders WHERE external_order_id = $1",
                ord_a_ref,
            )
            assert ord_a["status"] == "PREPARING"
            assert ord_a["source_version"] == 2
            assert ord_a["total_amount"] == Decimal("50.000")
            assert (
                await app_conn.fetchval(
                    "SELECT menu_item_id FROM public.order_items WHERE order_id = $1 AND line_no = 1",
                    ord_a["id"],
                )
                == item_b.id
            )
            assert (
                await app_conn.fetchval(
                    """
                    SELECT ri.menu_item_id
                    FROM public.order_content_revision_items ri
                    JOIN public.order_content_revisions r ON r.id = ri.revision_id
                    WHERE r.order_id = $1 AND r.revision_no = 1 AND ri.line_no = 1
                    """,
                    ord_a["id"],
                )
                == item_a.id
            )

        # ---------------------------------------------------------------------
        # Phase B: 14-Way `asyncio.Barrier` Multi-Key + Concurrent Catalog PATCH Stress
        # ---------------------------------------------------------------------
        phase_b_claimed: list[ClaimedJob] = []
        phase_b_refs: list[str] = []
        for k in range(6):
            ref_k = f"ORD-L205-B{k}-{alpha['tag']}"
            phase_b_refs.append(ref_k)
            p_k1 = _build_partner_a_upsert_payload_bytes(
                event_type="ORDER_CREATED",
                event_id=f"EV-L205-B{k}-1-{alpha['tag']}",
                store_id=alpha["store_1"],
                order_ref=ref_k,
                occurred_at=ev1_iso,
                placed_at=placed_iso,
                lines=[
                    {
                        "line_no": 1,
                        "external_item_id": "EXT-L205-PATCH-1" if k % 2 == 0 else "EXT-L205-PATCH-2",
                        "item_name": f"Stress v1 {k}",
                        "unit_price": "20.000",
                        "quantity": 1,
                        "line_total": "20.000",
                    }
                ],
                total="20.000",
                status="CREATED",
                revision_seq=1,
            )
            p_k2 = _build_partner_a_upsert_payload_bytes(
                event_type="ORDER_UPDATED",
                event_id=f"EV-L205-B{k}-2-{alpha['tag']}",
                store_id=alpha["store_1"],
                order_ref=ref_k,
                occurred_at=ev2_iso,
                placed_at=placed_iso,
                lines=[
                    {
                        "line_no": 1,
                        "external_item_id": "EXT-L205-PATCH-1" if k % 2 == 0 else "EXT-L205-PATCH-2",
                        "item_name": f"Stress v2 {k}",
                        "unit_price": "30.000",
                        "quantity": 1,
                        "line_total": "30.000",
                    }
                ],
                total="30.000",
                status="COOKING",
                revision_seq=2,
            )
            for ver_i, raw_k in enumerate((p_k1, p_k2), start=1):
                _, [jk] = await _enqueue_raw_and_parse(
                    app_conn, q_sf, p_sf,
                    tenant_id=alpha["tenant_id"], source_id=alpha["partner_id"],
                    integration_id=alpha["integration_id"], payload_bytes=raw_k,
                    worker_id=f"p3-l205b-p-{k}-{ver_i}",
                )
                phase_b_claimed.append(
                    await _claim_target_job(
                        q_sf,
                        target_job_id=jk,
                        job_type="APPLY_EVENT",
                        worker_id=f"w-l205b-{k}-{ver_i}",
                        lease_seconds=60,
                    )
                )

        assert len(phase_b_claimed) == 12
        stress_barrier = asyncio.Barrier(14)

        async def _stress_apply(cj: ClaimedJob):
            await asyncio.wait_for(stress_barrier.wait(), timeout=10.0)
            return await execute_apply_event(cj, t2_session_factory=a_sf)

        async def _stress_catalog_patch(mapping_id: uuid.UUID):
            await asyncio.wait_for(stress_barrier.wait(), timeout=10.0)
            async with app_sf() as sess:
                return await map_svc.update_partner_mapping(
                    sess,
                    principal,
                    mapping_id,
                    PartnerMappingUpdateRequest(menu_item_id=item_b.id),
                )

        phase_b_results = await asyncio.gather(
            *[_stress_apply(cj) for cj in phase_b_claimed],
            _stress_catalog_patch(patch_map_1.id),
            _stress_catalog_patch(patch_map_2.id),
            return_exceptions=True,
        )

        # Assert ZERO exceptions (especially ZERO 40P01 deadlocks or TransientProcessingError)
        for idx, res in enumerate(phase_b_results):
            if isinstance(res, BaseException):
                if isinstance(res, TransientProcessingError):
                    raise AssertionError(
                        f"Phase B task #{idx} raised TransientProcessingError(reason={res.reason_code}): {res}"
                    ) from res
                raise AssertionError(f"Phase B task #{idx} raised unexpected {type(res).__name__}: {res}") from res

        for res in phase_b_results[:12]:
            assert res.final_job_state == "SUCCEEDED"

        deadlocks_after = int(
            await mig_conn.fetchval(
                "SELECT deadlocks FROM pg_catalog.pg_stat_database WHERE datname = current_database()"
            )
        )
        assert deadlocks_after - deadlocks_before == 0, (
            f"Detected PostgreSQL deadlocks during L2-05: before={deadlocks_before}, after={deadlocks_after}"
        )

        # Verify every Phase B order converged cleanly to `source_version == 2`, `total == 30.000`, `PREPARING`
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(alpha["tenant_id"]),
            )
            for ref_k in phase_b_refs:
                ok_row = await app_conn.fetchrow(
                    "SELECT id, status, source_version, total_amount FROM public.orders WHERE external_order_id = $1",
                    ref_k,
                )
                assert ok_row["status"] == "PREPARING"
                assert ok_row["source_version"] == 2
                assert ok_row["total_amount"] == Decimal("30.000")
                mid = await app_conn.fetchval(
                    "SELECT menu_item_id FROM public.order_items WHERE order_id = $1 AND line_no = 1",
                    ok_row["id"],
                )
                assert mid in {item_a.id, item_b.id}

        await _assert_invariants_zero_for_tenants(app_conn, q_sf, (alpha["tenant_id"],))
    finally:
        await mig_conn.close()
        await app_conn.close()
        await app_eng.dispose()
        await wq_eng.dispose()
        await wp_eng.dispose()
        await wa_eng.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_p3_l2_06_t45_four_layers_60_live_denials_and_parse_raw_zero_catalog():
    """
    L2-06:
    - Proves all 4 `T45` layers on PostgreSQL 18.4 (`relacl`, `attacl`, effective
      `has_table_privilege` including PG 18 `MAINTAIN`, and effective `has_column_privilege`)
      equal `(0, 0, 0, 0)` across all 5 `Order Core` tables and all 3 worker roles + `PUBLIC`.
    - Proves 60/60 live SQL `SELECT`/`INSERT`/`UPDATE`/`DELETE` denials (`SQLSTATE 42501`).
    - Proves live `execute_parse_raw()` under `ordura_worker_parse` succeeds cleanly while
      `ordura_worker_parse` is physically denied `SELECT` on `menu_items` and
      `partner_menu_item_mappings` (`SQLSTATE 42501`).
    """
    alembic_url = require_test_alembic_database_url()
    app_url = require_test_app_database_url()
    wq_url = require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", WORKER_QUEUE_ROLE_NAME)
    wp_url = require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", WORKER_PARSE_ROLE_NAME)
    wa_url = require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", WORKER_APPLY_ROLE_NAME)

    mig_conn = await _connect_role_checked(alembic_url, "ordura_migrator")
    app_conn = await _connect_role_checked(app_url, APP_ROLE_NAME)
    wq_conn = await _connect_role_checked(wq_url, WORKER_QUEUE_ROLE_NAME)
    wp_conn = await _connect_role_checked(wp_url, WORKER_PARSE_ROLE_NAME)
    wa_conn = await _connect_role_checked(wa_url, WORKER_APPLY_ROLE_NAME)
    wq_eng, q_sf = _create_isolated_worker_sf(wq_url, WORKER_QUEUE_ROLE_NAME)
    wp_eng, p_sf = _create_isolated_worker_sf(wp_url, WORKER_PARSE_ROLE_NAME)
    wa_eng, a_sf = _create_isolated_worker_sf(wa_url, WORKER_APPLY_ROLE_NAME)
    try:
        # 1. 4-Layer T45 Catalog Proof (identical to frozen Migration 005 self-assertion)
        relacl_leaks = int(
            await mig_conn.fetchval(
                """
                SELECT COUNT(*)
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                CROSS JOIN LATERAL pg_catalog.aclexplode(
                    COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
                ) a
                WHERE n.nspname = 'public'
                  AND c.relname = ANY($1::text[])
                  AND (
                      a.grantee = 0
                      OR pg_catalog.pg_get_userbyid(a.grantee) IN (
                          'ordura_worker_queue', 'ordura_worker_parse', 'ordura_worker_apply'
                      )
                  )
                """,
                list(ORDER_CORE_5_TABLES),
            )
        )
        assert relacl_leaks == 0, f"T45 Layer 1 (relacl) leak count: {relacl_leaks}"

        attacl_leaks = int(
            await mig_conn.fetchval(
                """
                SELECT COUNT(*)
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_catalog.pg_attribute att ON att.attrelid = c.oid
                CROSS JOIN LATERAL pg_catalog.aclexplode(att.attacl) a
                WHERE n.nspname = 'public'
                  AND c.relname = ANY($1::text[])
                  AND att.attnum > 0
                  AND NOT att.attisdropped
                  AND att.attacl IS NOT NULL
                  AND (
                      a.grantee = 0
                      OR pg_catalog.pg_get_userbyid(a.grantee) IN (
                          'ordura_worker_queue', 'ordura_worker_parse', 'ordura_worker_apply'
                      )
                  )
                """,
                list(ORDER_CORE_5_TABLES),
            )
        )
        assert attacl_leaks == 0, f"T45 Layer 2 (attacl) leak count: {attacl_leaks}"

        eff_tbl_leaks = int(
            await mig_conn.fetchval(
                """
                SELECT COUNT(*)
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                CROSS JOIN unnest(ARRAY[
                    'ordura_worker_queue', 'ordura_worker_parse', 'ordura_worker_apply'
                ]) AS w(rolname)
                CROSS JOIN unnest(ARRAY[
                    'SELECT', 'INSERT', 'UPDATE', 'DELETE',
                    'TRUNCATE', 'REFERENCES', 'TRIGGER', 'MAINTAIN'
                ]) AS tp(priv)
                WHERE n.nspname = 'public'
                  AND c.relname = ANY($1::text[])
                  AND pg_catalog.has_table_privilege(w.rolname, c.oid, tp.priv)
                """,
                list(ORDER_CORE_5_TABLES),
            )
        )
        assert eff_tbl_leaks == 0, f"T45 Layer 3 (effective table) leak count: {eff_tbl_leaks}"

        eff_col_leaks = int(
            await mig_conn.fetchval(
                """
                SELECT COUNT(*)
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_catalog.pg_attribute att ON att.attrelid = c.oid
                CROSS JOIN unnest(ARRAY[
                    'ordura_worker_queue', 'ordura_worker_parse', 'ordura_worker_apply'
                ]) AS w(rolname)
                CROSS JOIN unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'REFERENCES']) AS cp(priv)
                WHERE n.nspname = 'public'
                  AND c.relname = ANY($1::text[])
                  AND att.attnum > 0
                  AND NOT att.attisdropped
                  AND pg_catalog.has_column_privilege(w.rolname, c.oid, att.attnum, cp.priv)
                """,
                list(ORDER_CORE_5_TABLES),
            )
        )
        assert eff_col_leaks == 0, f"T45 Layer 4 (effective column) leak count: {eff_col_leaks}"

        # 2. 60/60 Live SQL Direct Denial Matrix (3 worker roles x 5 Order Core tables x 4 DML verbs)
        denials = 0
        for worker_conn in (wq_conn, wp_conn, wa_conn):
            for tbl in ORDER_CORE_5_TABLES:
                for sql_stmt in (
                    f"SELECT 1 FROM public.{tbl} LIMIT 1",
                    f"INSERT INTO public.{tbl} DEFAULT VALUES",
                    f"UPDATE public.{tbl} SET id = id WHERE false",
                    f"DELETE FROM public.{tbl} WHERE false",
                ):
                    tx = worker_conn.transaction()
                    await tx.start()
                    try:
                        with pytest.raises(asyncpg.InsufficientPrivilegeError) as exc_t45:
                            await worker_conn.execute(sql_stmt)
                        assert exc_t45.value.sqlstate == "42501"
                        denials += 1
                    finally:
                        await tx.rollback()
        assert denials == 60

        # 3. Live `PARSE_RAW` succeeds while `ordura_worker_parse` has ZERO catalog SELECT access
        for cat_tbl in ("menu_items", "partner_menu_item_mappings"):
            tx_p = wp_conn.transaction()
            await tx_p.start()
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError) as exc_pc:
                    await wp_conn.execute(f"SELECT id FROM public.{cat_tbl} LIMIT 1")
                assert exc_pc.value.sqlstate == "42501"
            finally:
                await tx_p.rollback()

        alpha = await _seed_catalog_tenant_fixture(app_conn, label="L206", create_second_branch=False)
        now_utc = datetime.now(timezone.utc)
        payload = _build_partner_a_upsert_payload_bytes(
            event_type="ORDER_CREATED",
            event_id=f"EV-L206-{alpha['tag']}",
            store_id=alpha["store_1"],
            order_ref=f"ORD-L206-{alpha['tag']}",
            occurred_at=format_utc_ms_iso(now_utc - timedelta(seconds=10)),
            placed_at=format_utc_ms_iso(now_utc - timedelta(minutes=1)),
            lines=[
                {
                    "line_no": 1,
                    "external_item_id": "L206-ITEM",
                    "item_name": "Parse Zero Catalog Proof",
                    "unit_price": "20.000",
                    "quantity": 1,
                    "line_total": "20.000",
                }
            ],
            total="20.000",
            status="CREATED",
            revision_seq=1,
        )
        _, [apply_id] = await _enqueue_raw_and_parse(
            app_conn, q_sf, p_sf,
            tenant_id=alpha["tenant_id"], source_id=alpha["partner_id"],
            integration_id=alpha["integration_id"], payload_bytes=payload,
            worker_id="w-l206-parse",
        )
        # Drain the produced APPLY_EVENT cleanly so zero QUEUED jobs remain
        c_app = await _claim_target_job(q_sf, target_job_id=apply_id, job_type="APPLY_EVENT", worker_id="w-l206-apply")
        r_app = await execute_apply_event(c_app, t2_session_factory=a_sf)
        assert r_app.final_job_state == "SUCCEEDED"

        await _assert_invariants_zero_for_tenants(app_conn, q_sf, (alpha["tenant_id"],))
    finally:
        await mig_conn.close()
        await app_conn.close()
        await wq_conn.close()
        await wp_conn.close()
        await wa_conn.close()
        await wq_eng.dispose()
        await wp_eng.dispose()
        await wa_eng.dispose()
