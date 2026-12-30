"""
ORDURA Phase 1 (Slices 1-3) Pre-003 Gate Verification Suite.

Runs EXCLUSIVELY against the isolated PostgreSQL 18.4 instance (`port != 5432`,
default `15432`, database `ordura_test`) at Revision `7a8b9c0d1e02` (Migration `002`)
WITHOUT executing Migration `003`.

Proves live:
1. Slice 1 model metadata, column counts, `ORM passive_deletes`, `B-2`/`B-3`/`D17`,
   `OD-02`/`OD-03` open, zero `SAWarning`, fail-closed worker session factories, and
   `alembic/env.py` `transaction_per_migration=True`.
2. `AC-DB-01` at `002` (`F-03`, `F-05`, `F-06 / v1.4`):
   - Separated `Schema / Function / Table-Sequence ACL` and separate `alembic_version` ownership.
   - Real `pg_proc.proacl` check via `aclexplode(COALESCE(proacl, acldefault('f', proowner)))`
     yielding 0 `PUBLIC EXECUTE` rows across ALL 16 functions in `public` (zero `has_function_privilege`).
   - Dynamic fail-closed function ownership audit using FULL function identity & signature
     (`oid::regprocedure` AND `(proname, pg_get_function_identity_arguments(oid))`),
     plus negative test proving an overloaded function with the same `proname` is rejected.
3. `partner_api_credentials` physical quarantine (`GRANT = NONE`, `FORCE RLS`, 0 policies).
4. Direct non-superuser runtime role connections (`ordura_app`, `ordura_worker_*`) + `T45` smoke denial.
5. `F-02` physical dual composite FKs on `migration_bpm_integration_overrides`
   (`fk_mig_override_bpm_identity` & `fk_mig_override_target_integration`) AND live
   `scripts/inspect_bpm_backfill.py` verification across all `match_count` cases (`0`, `1`, `> 1`)
   and Pre-003 Readiness Query (`False -> True`), cleaning up synthetic rows afterward while
   keeping `alembic_version == 7a8b9c0d1e02` (NEVER running `003`).
"""

import os
from pathlib import Path
from typing import Dict, Iterable, Tuple
import uuid
import warnings

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import SAWarning
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import configure_mappers

from backend.app.core.config import settings
from backend.app.core.database import create_role_async_engine
from backend.app.core.rls import assert_non_superuser_role, switch_to_app_role
from backend.app.models import (
    Base,
    Branch,
    BranchPartnerMapping,
    DeliveryPartner,
    Integration,
    JobAttemptHistory,
    Order,
    OrderItem,
    OrderStatusHistory,
    PartnerApiCredential,
    ProcessingJob,
    RawEvent,
    SecurityAuditLog,
    SourceConfig,
    SourceStatusMappingEntry,
    SourceStatusMappingVersion,
    Tenant,
    User,
    UserBranchAssignment,
)
from scripts.inspect_bpm_backfill import EXPECTED_REV_002, inspect_bpm_backfill
from tests.db_guard import (
    assert_destructive_ops_allowed,
    assert_safe_live_db,
    assert_safe_test_db_url,
    get_allowed_functional_session_users,
    get_expected_isolated_port,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent

NON_OWNER_ROLES = frozenset(
    {
        "ordura_app",
        "ordura_worker_queue",
        "ordura_worker_parse",
        "ordura_worker_apply",
        "ordura_definer_order_core",
        "ordura_definer_releaser",
    }
)

# Exact F-06 / v1.4 function identity catalog: (proname, pg_get_function_identity_arguments(oid)) -> (expected_owner, expected_executors)
EXPECTED_PUBLIC_FUNCTIONS_002: Dict[Tuple[str, str], Tuple[str, frozenset[str]]] = {
    # Category 1: T2 Order Core SECURITY DEFINER gateway functions (3) -> ordura_definer_order_core
    (
        "fn_t2_get_order_control_envelope",
        "p_tenant_id uuid, p_source_id uuid, p_integration_id uuid, p_external_order_id text",
    ): ("ordura_definer_order_core", frozenset({"ordura_worker_apply"})),
    (
        "fn_t2_insert_new_order",
        "p_tenant_id uuid, p_branch_id uuid, p_source_id uuid, p_integration_id uuid, "
        "p_external_order_id text, p_placed_at timestamp with time zone, p_status text, "
        "p_source_status_raw text, p_status_event_time timestamp with time zone, "
        "p_status_received_at timestamp with time zone, p_currency text, p_total_amount numeric, "
        "p_content_hash character, p_has_quality_warning boolean, p_items jsonb, "
        "p_dedup_key text, p_dedup_key_type text, p_external_event_id text, "
        "p_mapping_version integer, p_raw_event_id uuid, p_job_id uuid, "
        "p_source_version bigint, p_source_updated_at timestamp with time zone, "
        "p_subtotal_amount numeric, p_discount_total numeric, p_delivery_fee numeric, "
        "p_tax_total numeric, p_cancelled_at timestamp with time zone, "
        "p_cancel_reason_raw text, p_source_extras jsonb",
    ): ("ordura_definer_order_core", frozenset({"ordura_worker_apply"})),
    (
        "fn_t2_record_status_event",
        "p_tenant_id uuid, p_order_id uuid, p_status text, p_previous_status text, "
        "p_source_status_raw text, p_mapping_version integer, p_external_event_id text, "
        "p_dedup_key text, p_dedup_key_type text, p_event_time timestamp with time zone, "
        "p_received_at timestamp with time zone, p_applied boolean, p_transition_kind text, "
        "p_ignored_reason text, p_raw_event_id uuid, p_job_id uuid, "
        "p_status_conflict boolean, p_cancelled_at timestamp with time zone, p_cancel_reason_raw text",
    ): ("ordura_definer_order_core", frozenset({"ordura_worker_apply"})),
    # Category 2: Releaser 4-key SECURITY DEFINER function (1) -> ordura_definer_releaser
    (
        "fn_filter_existing_order_keys",
        "p_keys jsonb",
    ): ("ordura_definer_releaser", frozenset({"ordura_worker_queue"})),
    # Category 3: Trigger functions (1 from 001/Bootstrap + 11 from 002 = 12) -> ordura_migrator
    ("prevent_audit_log_mutation", ""): ("ordura_migrator", frozenset()),
    ("trg_fn_append_only_immutable", ""): ("ordura_migrator", frozenset()),
    ("trg_fn_prevent_immutable_truncate", ""): ("ordura_migrator", frozenset()),
    ("trg_fn_integrations_immutable_cols_guard", ""): ("ordura_migrator", frozenset()),
    ("trg_fn_users_tenant_immutable_guard", ""): ("ordura_migrator", frozenset()),
    ("trg_fn_raw_events_payload_guard", ""): ("ordura_migrator", frozenset()),
    ("trg_fn_jobs_immutable_cols_guard", ""): ("ordura_migrator", frozenset()),
    ("trg_fn_jobs_state_transition_guard", ""): ("ordura_migrator", frozenset()),
    ("trg_fn_job_attempts_write_once_guard", ""): ("ordura_migrator", frozenset()),
    ("trg_fn_orders_immutable_cols_guard", ""): ("ordura_migrator", frozenset()),
    ("trg_fn_osh_actor_tenant_guard", ""): ("ordura_migrator", frozenset()),
    ("trg_fn_touch_updated_at", ""): ("ordura_migrator", frozenset()),
}


def validate_public_function_inventory(
    observed_rows: Iterable[dict],
    expected_catalog: Dict[Tuple[str, str], Tuple[str, frozenset[str]]],
) -> None:
    """
    Fail-closed F-06 (v1.4) classifier: validates EVERY function in schema `public`
    by full identity `(proname, pg_get_function_identity_arguments(oid))` AND `regprocedure`.
    Rejects any extra, missing, or overloaded unclassified function and any owner mismatch.
    """
    seen_identities: set[Tuple[str, str]] = set()
    for row in observed_rows:
        identity = (str(row["proname"]), str(row["identity_args"]))
        regproc = str(row["regprocedure"])
        owner = str(row["owner"])

        if identity in seen_identities:
            raise AssertionError(f"F-06 VIOLATION: Duplicate function identity observed: {regproc}")
        if identity not in expected_catalog:
            raise AssertionError(
                f"F-06 VIOLATION: Unclassified / extra / overloaded function in public: "
                f"regprocedure='{regproc}', proname='{identity[0]}', identity_args='{identity[1]}', owner='{owner}'."
            )
        expected_owner, _ = expected_catalog[identity]
        if owner != expected_owner:
            raise AssertionError(
                f"F-06 VIOLATION: Ownership mismatch for '{regproc}': "
                f"expected '{expected_owner}', got '{owner}'."
            )
        seen_identities.add(identity)

    missing = set(expected_catalog.keys()) - seen_identities
    if missing:
        raise AssertionError(f"F-06 VIOLATION: Missing expected public function(s): {sorted(missing)}")


def _require_role_dsn(env_var: str, role_name: str) -> str:
    raw = os.environ.get(env_var, "").strip()
    if not raw:
        pytest.skip(f"{env_var} not set; skipping live Slice 3 DB test.")
    dsn = raw.replace("postgresql+asyncpg://", "postgresql://", 1)
    assert_safe_test_db_url(
        dsn,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users={role_name},
    )
    return dsn


async def _connect_role(env_var: str, role_name: str) -> asyncpg.Connection:
    dsn = _require_role_dsn(env_var, role_name)
    conn = await asyncpg.connect(dsn, timeout=10)
    await assert_safe_live_db(
        conn,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users={role_name},
        allowed_current_users={role_name},
    )
    return conn


# =============================================================================
# 1. Slice 1 Model, Metadata, Core & Alembic Config Tests
# =============================================================================


def test_slice1_mappers_zero_warnings_and_exact_18_tables():
    """
    Verify SQLAlchemy mappers configure with zero SAWarnings and explicitly distinguish
    the historical Phase 1 REV_003 baseline (18 tables / 16 functions) from the current
    Phase 2 REV_004 ORM metadata baseline (20 tables / 20 functions) per Plan §11.7.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("error", SAWarning)
        configure_mappers()

    rev_003_historical_tables = {
        # 9 IAM & Partner Mapping (8 active + 1 quarantined partner_api_credentials)
        "tenants",
        "branches",
        "users",
        "user_branch_assignments",
        "delivery_partners",
        "partner_api_credentials",
        "integrations",
        "branch_partner_mappings",
        "security_audit_logs",
        # 6 Ingestion & Durable Queue
        "source_status_mapping_versions",
        "source_status_mapping_entries",
        "source_configs",
        "raw_events",
        "processing_jobs",
        "job_attempt_history",
        # 3 Phase 1 Order Core
        "orders",
        "order_items",
        "order_status_history",
    }
    rev_004_added_tables = {
        # 2 Phase 2 Migration 004 Order Core Revision Archive Tables (UD-P2-01)
        "order_content_revisions",
        "order_content_revision_items",
    }
    rev_005_added_tables = {
        # 2 Pre-Phase 3 Gate Migration 005 Canonical Menu Catalog Tables
        "menu_items",
        "partner_menu_item_mappings",
    }
    rev_006_added_tables = {
        # 2 Pre-Phase 3 Gate Migration 006 Auth Sessions & Refresh Rotation Tables
        "auth_sessions",
        "auth_refresh_tokens",
    }
    rev_004_added_functions = {
        "fn_t2_archive_and_replace_order_content",
        "fn_t2_bump_order_freshness",
        "trg_fn_ocr_enforce_gapless_sequence",
        "trg_fn_source_configs_timezone_immutable_guard",
    }

    registered_tables = set(Base.metadata.tables.keys())

    # 1. Historical REV_003 baseline (18 tables / 16 public functions) preserved distinct
    assert len(rev_003_historical_tables) == 18
    assert len(EXPECTED_PUBLIC_FUNCTIONS_002) == 16
    assert rev_003_historical_tables.issubset(registered_tables)

    # 2. Historical REV_004 baseline (20 tables / 20 public functions per §11.7) preserved distinct
    rev_004_expected_tables = rev_003_historical_tables | rev_004_added_tables
    assert rev_004_expected_tables.issubset(registered_tables)
    assert len(rev_004_expected_tables) == 20
    assert len(EXPECTED_PUBLIC_FUNCTIONS_002) + len(rev_004_added_functions) == 20

    # 3. Historical REV_005 baseline (22 tables / 20 public functions) preserved distinct
    rev_005_expected_tables = rev_004_expected_tables | rev_005_added_tables
    assert rev_005_expected_tables.issubset(registered_tables)
    assert len(rev_005_expected_tables) == 22

    # 4. Historical REV_006 baseline (24 tables / 23 public functions) preserved distinct
    rev_006_expected_tables = rev_005_expected_tables | rev_006_added_tables
    assert rev_006_expected_tables.issubset(registered_tables)
    assert len(rev_006_expected_tables) == 24

    # 5. Historical REV_008 ORM metadata baseline (28 tables: +S1 permissions +S2 order_ops)
    rev_007_008_added_tables = {
        "permissions",
        "user_permissions",
        "order_operations_states",
        "order_operation_events",
    }
    rev_008_expected_tables = rev_006_expected_tables | rev_007_008_added_tables
    assert rev_008_expected_tables.issubset(registered_tables)
    assert len(rev_008_expected_tables) == 28

    # 6. Historical REV_009 ORM metadata baseline (32 tables: +S4 settlements ledger)
    rev_009_added_tables = {
        "settlements",
        "settlement_orders",
        "settlement_payments",
        "settlement_audit_events",
    }
    rev_009_expected_tables = rev_008_expected_tables | rev_009_added_tables
    assert rev_009_expected_tables.issubset(registered_tables)
    assert len(rev_009_expected_tables) == 32

    # 7. Historical REV_010/011 ORM metadata baseline (38 tables: +S5 catalog pricing/promotions)
    rev_010_added_tables = {
        "menu_categories",
        "menu_item_partner_prices",
        "promotions",
        "promotion_items",
        "promotion_integrations",
        "catalog_audit_events",
    }
    rev_011_expected_tables = rev_009_expected_tables | rev_010_added_tables
    assert rev_011_expected_tables.issubset(registered_tables)
    assert len(rev_011_expected_tables) == 38

    # 8. Historical REV_012 baseline (42 tables: +S6 outbound catalog sync)
    rev_012_added_tables = {
        "outbound_sync_events",
        "partner_sync_states",
        "partner_circuit_breakers",
        "partner_sync_reconciliation_runs",
    }
    rev_012_expected_tables = rev_011_expected_tables | rev_012_added_tables
    assert rev_012_expected_tables.issubset(registered_tables)
    assert len(rev_012_expected_tables) == 42

    # 9. Historical REV_014 baseline (44 tables) & current REV_016 ORM metadata baseline (49 tables: +M2a)
    rev_013_added_tables = {"menu_item_display_metadata", "settlement_agreements"}
    rev_014_expected_tables = rev_012_expected_tables | rev_013_added_tables
    assert rev_014_expected_tables.issubset(registered_tables)
    assert len(rev_014_expected_tables) == 44

    rev_016_added_tables = {
        "partner_commission_terms",
        "category_margin_defaults",
        "item_unit_economics",
        "decision_items",
        "decision_audit_events",
    }
    rev_017_added_tables = {"promotion_baseline_snapshots"}
    assert registered_tables - rev_014_expected_tables == (rev_016_added_tables | rev_017_added_tables)
    assert registered_tables == (rev_014_expected_tables | rev_016_added_tables | rev_017_added_tables)
    assert len(registered_tables) == 50

    # Exact physical column counts (REV_003 + REV_004 + REV_005 + REV_006)
    assert len(Base.metadata.tables["raw_events"].c) == 18
    assert len(Base.metadata.tables["processing_jobs"].c) == 29
    assert len(Base.metadata.tables["job_attempt_history"].c) == 11
    assert len(Base.metadata.tables["orders"].c) == 29
    assert len(Base.metadata.tables["order_items"].c) == 12
    assert len(Base.metadata.tables["order_status_history"].c) == 20
    assert len(Base.metadata.tables["order_content_revisions"].c) == 17
    assert len(Base.metadata.tables["order_content_revision_items"].c) == 12
    assert len(Base.metadata.tables["menu_items"].c) == 16
    assert len(Base.metadata.tables["partner_menu_item_mappings"].c) == 11
    assert len(Base.metadata.tables["auth_sessions"].c) == 13
    assert len(Base.metadata.tables["auth_refresh_tokens"].c) == 13


def test_slice1_decisions_b2_b3_d17_od02_od03_and_orm_passive_deletes():
    """Verify B-2, B-3, D17, OD-02, OD-03, and ERD §6.3 ORM cascade fix."""
    orders_tbl = Base.metadata.tables["orders"]
    assert "customer_rating" not in orders_tbl.c
    assert "customer_review" not in orders_tbl.c

    # Pre-Phase 3 Gate / Migration 005: `order_items.menu_item_id` stays nullable and enforces
    # tenant-scoped Composite FK `(tenant_id, menu_item_id) -> menu_items(tenant_id, id) ON DELETE RESTRICT`,
    # while Append-Only `order_content_revision_items.menu_item_id` remains plain nullable UUID without FK.
    order_items_tbl = Base.metadata.tables["order_items"]
    assert "menu_item_id" in order_items_tbl.c
    assert order_items_tbl.c.menu_item_id.nullable is True
    oi_fks = {fk.name: fk for fk in order_items_tbl.foreign_key_constraints if fk.name}
    assert "fk_order_items_menu_item" in oi_fks
    assert [col.name for col in oi_fks["fk_order_items_menu_item"].columns] == [
        "tenant_id",
        "menu_item_id",
    ]
    assert [e.target_fullname for e in oi_fks["fk_order_items_menu_item"].elements] == [
        "menu_items.tenant_id",
        "menu_items.id",
    ]
    assert oi_fks["fk_order_items_menu_item"].ondelete == "RESTRICT"

    ocri_tbl = Base.metadata.tables["order_content_revision_items"]
    assert ocri_tbl.c.menu_item_id.nullable is True
    assert not any(
        "menu_item_id" in [col.name for col in fk.columns]
        for fk in ocri_tbl.foreign_key_constraints
    )

    # D17: no FK on processing_jobs.order_id or order_status_history.{raw_event_id, job_id}
    jobs_tbl = Base.metadata.tables["processing_jobs"]
    assert not any(
        "order_id" in [col.name for col in fk.columns]
        for fk in jobs_tbl.foreign_key_constraints
    )
    osh_tbl = Base.metadata.tables["order_status_history"]
    for col_name in ("raw_event_id", "job_id"):
        assert not any(
            col_name in [col.name for col in fk.columns]
            for fk in osh_tbl.foreign_key_constraints
        )

    # OD-02 & OD-03 kept open on branch_partner_mappings
    bpm_tbl = Base.metadata.tables["branch_partner_mappings"]
    uq_col_sets = {
        tuple(c.name for c in con.columns)
        for con in bpm_tbl.constraints
        if getattr(con, "columns", None) and con.__class__.__name__ == "UniqueConstraint"
    }
    assert ("integration_id", "external_store_id") in uq_col_sets
    assert ("branch_id", "integration_id") not in uq_col_sets  # OD-02 open
    assert ("source_id", "external_store_id") not in uq_col_sets  # OD-03 open

    # ERD §6.3: passive_deletes=True & no delete-orphan on RESTRICT relationships
    for model_cls, rel_name in (
        (Tenant, "branches"),
        (Tenant, "users"),
        (Tenant, "integrations"),
        (Tenant, "branch_partner_mappings"),
        (Branch, "partner_mappings"),
        (DeliveryPartner, "credentials"),
    ):
        rel = model_cls.__mapper__.relationships[rel_name]
        assert rel.passive_deletes is True, f"{model_cls.__name__}.{rel_name} must use passive_deletes=True"
        assert "delete-orphan" not in rel.cascade


def test_slice1_alembic_env_transaction_per_migration_configured():
    """Verify alembic/env.py sets transaction_per_migration=True and reads ALEMBIC_DATABASE_URL (F-01)."""
    env_source = (PROJECT_ROOT / "alembic" / "env.py").read_text(encoding="utf-8")
    assert "transaction_per_migration=True" in env_source
    assert "ALEMBIC_DATABASE_URL" in env_source


def test_f06_signature_classifier_rejects_overloaded_function():
    """
    Negative test for F-06 (v1.4): an overloaded function sharing `proname`
    with an allowed function (`fn_filter_existing_order_keys(text)`) MUST be rejected!
    """
    fake_rows = [
        {
            "regprocedure": f"{proname}({args})",
            "proname": proname,
            "identity_args": args,
            "owner": owner,
        }
        for (proname, args), (owner, _) in EXPECTED_PUBLIC_FUNCTIONS_002.items()
    ]
    # Baseline passes
    validate_public_function_inventory(fake_rows, EXPECTED_PUBLIC_FUNCTIONS_002)

    # Inject an overloaded copy sharing `proname='fn_filter_existing_order_keys'` with different args
    overloaded = list(fake_rows) + [
        {
            "regprocedure": "fn_filter_existing_order_keys(text)",
            "proname": "fn_filter_existing_order_keys",
            "identity_args": "text",
            "owner": "ordura_definer_releaser",
        }
    ]
    with pytest.raises(AssertionError, match="Unclassified / extra / overloaded function"):
        validate_public_function_inventory(overloaded, EXPECTED_PUBLIC_FUNCTIONS_002)


async def _require_pre003_revision_002(conn: asyncpg.Connection) -> None:
    """Skips Pre-003 Gate tests explicitly when live DB is already upgraded to Migration 003 (Decision 2-A)."""
    rev = await conn.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1")
    if rev == "8b9c0d1e2f03":
        pytest.skip(
            "Pre-003 Gate test applies exclusively to Revision 7a8b9c0d1e02 (Migration 002); "
            "live DB is already at 8b9c0d1e2f03 (Migration 003) — post-003 invariants are verified "
            "in tests/test_phase1_slice5_ac_security_and_rls.py."
        )
    assert rev == EXPECTED_REV_002, f"Expected Migration 002 ({EXPECTED_REV_002}), got {rev}"


# =============================================================================
# 2. Live Isolated PG 18.4 (port=15432) Tests at Revision 002 (7a8b9c0d1e02)
# =============================================================================


@pytest.mark.asyncio
async def test_live_ac_db_01_at_002_ownership_signatures_and_separated_acl():
    """
    LIVE AC-DB-01 verification at Migration 002 (`F-03`, `F-05`, `F-06 / v1.4`):
    - Separated ownership (`public` schema, 18 app tables + overrides, separate `alembic_version`).
    - Dynamic fail-closed function ownership by `oid::regprocedure` & `(proname, identity_args)`.
    - Separated Schema ACL, Function ACL via `aclexplode(COALESCE(proacl, acldefault('f', proowner)))`
      (0 `grantee = 0 AND privilege_type = 'EXECUTE'` across ALL 16 functions), and Table/Sequence ACL.
    - Future `CREATE OR REPLACE FUNCTION` by `ordura_migrator` via `SET LOCAL ROLE` (rolled back).
    """
    conn = await _connect_role("ALEMBIC_DATABASE_URL", "ordura_migrator")
    try:
        await _require_pre003_revision_002(conn)

        # 1) Schema & DB CREATE ownership checks
        schema_owner = await conn.fetchval(
            "SELECT pg_catalog.pg_get_userbyid(nspowner) FROM pg_catalog.pg_namespace WHERE nspname = 'public'"
        )
        assert schema_owner == "ordura_migrator"
        assert (
            await conn.fetchval(
                "SELECT pg_catalog.has_database_privilege('ordura_migrator', current_database(), 'CREATE')"
            )
            is False
        )

        # 2) Separate ownership check: 18 app tables + transitional overrides + separate alembic_version
        rel_rows = await conn.fetch(
            """
            SELECT c.relname, c.relkind::text AS relkind,
                   pg_catalog.pg_get_userbyid(c.relowner) AS owner
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'S')
            ORDER BY c.relname
            """
        )
        rel_owners = {r["relname"]: r["owner"] for r in rel_rows}
        assert rel_owners["alembic_version"] == "ordura_migrator"
        assert rel_owners["migration_bpm_integration_overrides"] == "ordura_migrator"
        app_tables = {
            name
            for name in rel_owners
            if name not in {"alembic_version", "migration_bpm_integration_overrides"}
        }
        assert len(app_tables) == 18
        for name, owner in rel_owners.items():
            assert owner == "ordura_migrator", f"Object {name} owned by {owner}"

        # 3) Role memberships: ONLY migrator -> 2 definers (INHERIT FALSE, SET TRUE, ADMIN FALSE)
        memberships = await conn.fetch(
            """
            SELECT r.rolname AS role_name, m.rolname AS member_name,
                   am.inherit_option, am.set_option, am.admin_option
            FROM pg_catalog.pg_auth_members am
            JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
            JOIN pg_catalog.pg_roles m ON m.oid = am.member
            WHERE r.rolname LIKE 'ordura_%' OR m.rolname LIKE 'ordura_%'
            """
        )
        observed_memberships = {
            (
                m["role_name"],
                m["member_name"],
                bool(m["inherit_option"]),
                bool(m["set_option"]),
                bool(m["admin_option"]),
            )
            for m in memberships
        }
        assert observed_memberships == {
            ("ordura_definer_order_core", "ordura_migrator", False, True, False),
            ("ordura_definer_releaser", "ordura_migrator", False, True, False),
        }

        # 4) F-06 (v1.4): Dynamic fail-closed ownership audit over ALL functions in public by full signature
        func_rows = await conn.fetch(
            """
            SELECT p.oid::regprocedure::text AS regprocedure,
                   p.proname,
                   pg_catalog.pg_get_function_identity_arguments(p.oid) AS identity_args,
                   pg_catalog.pg_get_userbyid(p.proowner) AS owner
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public'
            ORDER BY regprocedure
            """
        )
        assert len(func_rows) == 16
        validate_public_function_inventory(
            [dict(r) for r in func_rows], EXPECTED_PUBLIC_FUNCTIONS_002
        )

        # 5) Schema ACL (pg_namespace.nspacl)
        schema_acl_violations = await conn.fetch(
            """
            SELECT a.grantee, a.privilege_type, a.is_grantable
            FROM pg_catalog.pg_namespace n
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(n.nspacl, pg_catalog.acldefault('n', n.nspowner))
            ) a
            WHERE n.nspname = 'public'
              AND (
                  a.grantee = 0
                  OR (a.privilege_type = 'CREATE' AND a.grantee <> n.nspowner)
                  OR (a.is_grantable = true AND a.grantee <> n.nspowner)
              )
            """
        )
        assert len(schema_acl_violations) == 0, f"Schema ACL violations: {schema_acl_violations}"

        # 6) F-05 Function ACL strictly from pg_proc.proacl + COALESCE(..., acldefault('f', proowner)) + aclexplode
        pub_exec_rows = await conn.fetch(
            """
            SELECT p.oid::regprocedure::text AS regprocedure, a.grantee, a.privilege_type
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))
            ) a
            WHERE n.nspname = 'public'
              AND a.grantee = 0
              AND a.privilege_type = 'EXECUTE'
            """
        )
        assert len(pub_exec_rows) == 0, f"F-05 VIOLATION: PUBLIC EXECUTE found: {pub_exec_rows}"

        # Verify exact non-owner EXECUTE grantees per function signature
        exec_rows = await conn.fetch(
            """
            SELECT p.proname,
                   pg_catalog.pg_get_function_identity_arguments(p.oid) AS identity_args,
                   pg_catalog.pg_get_userbyid(a.grantee) AS grantee_name
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))
            ) a
            WHERE n.nspname = 'public'
              AND a.privilege_type = 'EXECUTE'
              AND a.grantee <> p.proowner
            """
        )
        observed_executors: Dict[Tuple[str, str], set[str]] = {
            k: set() for k in EXPECTED_PUBLIC_FUNCTIONS_002
        }
        for er in exec_rows:
            observed_executors[(er["proname"], er["identity_args"])].add(er["grantee_name"])
        for ident, (_, expected_execs) in EXPECTED_PUBLIC_FUNCTIONS_002.items():
            assert observed_executors[ident] == set(expected_execs), (
                f"Executor mismatch for {ident}: expected {expected_execs}, got {observed_executors[ident]}"
            )

        # pg_default_acl: zero PUBLIC (grantee=0) and zero wide ordura_app grants
        bad_default_acl = await conn.fetch(
            """
            SELECT pg_catalog.pg_get_userbyid(d.defaclrole) AS defrole,
                   d.defaclobjtype::text AS objtype,
                   a.grantee,
                   a.privilege_type
            FROM pg_catalog.pg_default_acl d
            CROSS JOIN LATERAL pg_catalog.aclexplode(d.defaclacl) a
            WHERE a.grantee = 0
               OR pg_catalog.pg_get_userbyid(a.grantee) = 'ordura_app'
            """
        )
        assert len(bad_default_acl) == 0, f"Unexpected pg_default_acl grants: {bad_default_acl}"

        # 7) Table/Sequence ACL (pg_class.relacl with acldefault)
        table_acl_violations = await conn.fetch(
            """
            SELECT c.relname, a.grantee, a.privilege_type, a.is_grantable
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
            ) a
            WHERE n.nspname = 'public'
              AND c.relkind IN ('r', 'p', 'S')
              AND (
                  a.grantee = 0
                  OR (a.is_grantable = true AND a.grantee <> c.relowner)
              )
            """
        )
        assert len(table_acl_violations) == 0, f"Table ACL violations: {table_acl_violations}"

        # alembic_version, partner_api_credentials, migration_bpm_integration_overrides: NONE for non-migrators
        locked_table_grants = await conn.fetch(
            """
            SELECT c.relname, pg_catalog.pg_get_userbyid(a.grantee) AS grantee_name, a.privilege_type
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
            ) a
            WHERE n.nspname = 'public'
              AND c.relname IN ('alembic_version', 'partner_api_credentials', 'migration_bpm_integration_overrides')
              AND a.grantee <> c.relowner
            """
        )
        assert len(locked_table_grants) == 0, f"Locked tables have non-owner grants: {locked_table_grants}"

        # 8) Future CREATE OR REPLACE FUNCTION under SET LOCAL ROLE succeeds for BOTH definers (rolled back cleanly)
        tx = conn.transaction()
        await tx.start()
        try:
            await conn.execute("GRANT CREATE ON SCHEMA public TO ordura_definer_releaser")
            await conn.execute("SET LOCAL ROLE ordura_definer_releaser")
            await conn.execute(
                """
                CREATE OR REPLACE FUNCTION public.fn_filter_existing_order_keys(p_keys JSONB)
                RETURNS TABLE (
                    tenant_id UUID,
                    source_id UUID,
                    integration_id UUID,
                    external_order_id VARCHAR(128)
                )
                LANGUAGE plpgsql
                SECURITY DEFINER
                SET search_path = pg_catalog, public, pg_temp
                AS $$
                BEGIN
                    RETURN QUERY
                    SELECT o.tenant_id, o.source_id, o.integration_id, o.external_order_id
                    FROM public.orders o
                    WHERE false;
                END;
                $$
                """
            )
            await conn.execute("RESET ROLE")
            await conn.execute("REVOKE CREATE ON SCHEMA public FROM ordura_definer_releaser")

            await conn.execute("GRANT CREATE ON SCHEMA public TO ordura_definer_order_core")
            await conn.execute("SET LOCAL ROLE ordura_definer_order_core")
            await conn.execute(
                """
                CREATE OR REPLACE FUNCTION public.fn_t2_get_order_control_envelope(
                    p_tenant_id UUID,
                    p_source_id UUID,
                    p_integration_id UUID,
                    p_external_order_id TEXT
                )
                RETURNS TABLE (
                    order_id UUID,
                    status VARCHAR(32),
                    status_event_time TIMESTAMPTZ,
                    status_received_at TIMESTAMPTZ,
                    status_origin VARCHAR(16),
                    status_conflict BOOLEAN,
                    content_hash CHAR(64),
                    has_quality_warning BOOLEAN,
                    source_version BIGINT,
                    source_updated_at TIMESTAMPTZ
                )
                LANGUAGE plpgsql
                SECURITY DEFINER
                SET search_path = pg_catalog, public, pg_temp
                AS $$
                BEGIN
                    RETURN QUERY
                    SELECT o.id, o.status, o.status_event_time, o.status_received_at,
                           o.status_origin, o.status_conflict, o.content_hash,
                           o.has_quality_warning, o.source_version, o.source_updated_at
                    FROM public.orders o
                    WHERE false;
                END;
                $$
                """
            )
            await conn.execute("RESET ROLE")
            await conn.execute("REVOKE CREATE ON SCHEMA public FROM ordura_definer_order_core")
        finally:
            await tx.rollback()
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_live_partner_api_credentials_quarantine_and_direct_roles_at_002():
    """Verify partner_api_credentials quarantine, direct role logins, rls.py, and T45 denial at 002."""
    mig_conn = await _connect_role("ALEMBIC_DATABASE_URL", "ordura_migrator")
    try:
        await _require_pre003_revision_002(mig_conn)
        row = await mig_conn.fetchrow(
            """
            SELECT c.relrowsecurity, c.relforcerowsecurity,
                   (SELECT COUNT(*) FROM pg_catalog.pg_policies p
                    WHERE p.schemaname = 'public' AND p.tablename = 'partner_api_credentials') AS policy_count
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relname = 'partner_api_credentials'
            """
        )
        assert row is not None
        assert row["relrowsecurity"] is True
        assert row["relforcerowsecurity"] is True
        assert row["policy_count"] == 0
    finally:
        await mig_conn.close()

    # Direct ordura_app via SQLAlchemy + rls.py without SET LOCAL ROLE from postgres
    app_url = _require_role_dsn("APP_DATABASE_URL", "ordura_app")
    app_engine = create_role_async_engine(app_url)
    app_sf = async_sessionmaker(bind=app_engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with app_sf() as session:
            async with session.begin():
                role = await assert_non_superuser_role(session, expected_role="ordura_app")
                assert role == "ordura_app"
                await switch_to_app_role(session)
                with pytest.raises(Exception):
                    await session.execute(text("SELECT * FROM public.partner_api_credentials"))
    finally:
        await app_engine.dispose()

    # Direct worker_apply connection: T45 direct SELECT on Order Core denied!
    apply_conn = await _connect_role("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    try:
        for order_tbl in ("orders", "order_items", "order_status_history", "partner_api_credentials"):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await apply_conn.fetch(f"SELECT * FROM public.{order_tbl} LIMIT 1")
    finally:
        await apply_conn.close()

    # Direct worker_queue & worker_parse connections verify non-superuser/NOBYPASSRLS
    for env_var, role_name in (
        ("WORKER_QUEUE_DATABASE_URL", "ordura_worker_queue"),
        ("WORKER_PARSE_DATABASE_URL", "ordura_worker_parse"),
    ):
        w_conn = await _connect_role(env_var, role_name)
        try:
            attrs = await w_conn.fetchrow(
                "SELECT rolsuper, rolbypassrls FROM pg_catalog.pg_roles WHERE rolname = current_user"
            )
            assert attrs["rolsuper"] is False and attrs["rolbypassrls"] is False
        finally:
            await w_conn.close()


@pytest.mark.asyncio
async def test_live_f02_dual_fk_overrides_and_pre003_inspect_all_match_counts():
    """
    LIVE Pre-003 Overrides Window & F-02 Dual Composite FK verification at Revision 002
    (WITHOUT running Migration 003!):
    - Seeds synthetic `match_count = 0` (3 branches false/true/false -> bool_or=True),
      `match_count = 1`, and `match_count = 2 (> 1)` cases via `ordura_app`.
    - Proves `scripts/inspect_bpm_backfill.py` detects all 3 match_count buckets and returns
      `ready_for_003 == False` while the `match_count > 1` row lacks an override.
    - Proves BOTH F-02 negative composite FKs raise physical `ForeignKeyViolationError`:
      1. `fk_mig_override_bpm_identity`
      2. `fk_mig_override_target_integration`
    - Inserts valid override as `ordura_migrator`, proves `inspect_bpm_backfill()` now
      returns `ready_for_003 == True` with 0 unresolved rows.
    - Cleans up synthetic rows cleanly so `ordura_test` remains spotless at `7a8b9c0d1e02`.
    """
    app_conn = await _connect_role("APP_DATABASE_URL", "ordura_app")
    mig_conn = await _connect_role("ALEMBIC_DATABASE_URL", "ordura_migrator")
    try:
        await _require_pre003_revision_002(mig_conn)
    except pytest.skip.Exception:
        await app_conn.close()
        await mig_conn.close()
        raise
    admin_url = os.environ.get("ORDURA_BOOTSTRAP_ADMIN_URL", "").strip()
    if not admin_url:
        await app_conn.close()
        await mig_conn.close()
        pytest.skip("ORDURA_BOOTSTRAP_ADMIN_URL not set for guarded synthetic teardown.")
    admin_dsn = admin_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    assert_safe_test_db_url(
        admin_dsn,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users=get_allowed_functional_session_users(),
    )
    admin_conn = await asyncpg.connect(admin_dsn, timeout=10)
    await assert_destructive_ops_allowed(
        admin_conn,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users=get_allowed_functional_session_users(),
        allowed_current_users=get_allowed_functional_session_users(),
        operation="slice3_pre003_synthetic_bpm_fixture_cleanup",
    )

    tag = uuid.uuid4().hex[:8]
    created_tenant_ids: list[uuid.UUID] = []
    created_partner_ids: list[uuid.UUID] = []
    try:
        # 1. Seed synthetic multi-case dataset via ordura_app (platform admin)
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)"
            )
            t1_id = await app_conn.fetchval(
                "INSERT INTO public.tenants (name, slug) VALUES ($1, $2) RETURNING id",
                f"Tenant One {tag}",
                f"tenant-one-{tag}",
            )
            t2_id = await app_conn.fetchval(
                "INSERT INTO public.tenants (name, slug) VALUES ($1, $2) RETURNING id",
                f"Tenant Two {tag}",
                f"tenant-two-{tag}",
            )
            created_tenant_ids.extend([t1_id, t2_id])

            s1_id = await app_conn.fetchval(
                "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, $3) RETURNING id",
                f"Mock Partner A {tag}",
                f"partner_a_{tag}",
                "mock_partner_a",
            )
            s2_id = await app_conn.fetchval(
                "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, $3) RETURNING id",
                f"Mock Partner B {tag}",
                f"partner_b_{tag}",
                "mock_partner_b",
            )
            created_partner_ids.extend([s1_id, s2_id])

            # Branches for T1 (3 branches for match_count=0 case) + 1 branch for T2
            b1_id = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'B1', 'B1', 'Riyadh') RETURNING id",
                t1_id,
            )
            b2_id = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'B2', 'B2', 'Riyadh') RETURNING id",
                t1_id,
            )
            b3_id = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'B3', 'B3', 'Jeddah') RETURNING id",
                t1_id,
            )
            t2_b1_id = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'T2B1', 'T2B1', 'Dammam') RETURNING id",
                t2_id,
            )

            # Case A: (T1, S1) -> match_count = 0 with 3 BPM rows (false, true, false)
            await app_conn.execute(
                """
                INSERT INTO public.branch_partner_mappings (tenant_id, branch_id, delivery_partner_id, external_store_id, is_active)
                VALUES
                    ($1, $2, $5, $6, false),
                    ($1, $3, $5, $7, true),
                    ($1, $4, $5, $8, false)
                """,
                t1_id,
                b1_id,
                b2_id,
                b3_id,
                s1_id,
                f"store-a1-{tag}",
                f"store-a2-{tag}",
                f"store-a3-{tag}",
            )

            # Case B: (T1, S2) -> match_count = 1 (1 pre-existing Integration)
            int_t1_s2 = await app_conn.fetchval(
                "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
                t1_id,
                s2_id,
            )
            await app_conn.execute(
                """
                INSERT INTO public.branch_partner_mappings (tenant_id, branch_id, delivery_partner_id, external_store_id, is_active)
                VALUES ($1, $2, $3, $4, true)
                """,
                t1_id,
                b1_id,
                s2_id,
                f"store-b1-{tag}",
            )

            # Case C: (T2, S1) -> match_count = 2 (> 1 pre-existing Integrations)
            int_t2_s1_first = await app_conn.fetchval(
                "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
                t2_id,
                s1_id,
            )
            int_t2_s1_second = await app_conn.fetchval(
                "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
                t2_id,
                s1_id,
            )
            bpm_t2_s1_id = await app_conn.fetchval(
                """
                INSERT INTO public.branch_partner_mappings (tenant_id, branch_id, delivery_partner_id, external_store_id, is_active)
                VALUES ($1, $2, $3, $4, true)
                RETURNING id
                """,
                t2_id,
                t2_b1_id,
                s1_id,
                f"store-t2a1-{tag}",
            )

        # 2. Run read-only Pre-003 inspection BEFORE overrides -> must report ready_for_003 = False
        before_report = await inspect_bpm_backfill(
            migrator_url=os.environ["ALEMBIC_DATABASE_URL"],
            app_url=os.environ["APP_DATABASE_URL"],
        )
        assert before_report["alembic_version"] == EXPECTED_REV_002
        assert before_report["match_count_summary"] == {
            "match_count_0": 1,
            "match_count_1": 1,
            "match_count_gt_1": 1,
        }
        assert before_report["pre_003_readiness_query"]["checks"]["unresolved_ambiguous_bpm_count"] == 1
        assert before_report["pre_003_readiness_query"]["ready_for_003"] is False

        # Verify match_count=0 proposed action computes bool_or(false, true, false) == True
        pair_a = next(
            p for p in before_report["distinct_pair_analysis"]
            if p["tenant_id"] == str(t1_id) and p["source_id"] == str(s1_id)
        )
        assert pair_a["match_count"] == 0
        assert pair_a["pending_bpm_count"] == 3
        assert pair_a["bool_or_is_active"] is True

        # 3. F-02 Negative FK Test #1: fk_mig_override_bpm_identity (BPM belongs to T2/S1, but override claims T1/S2)
        with pytest.raises(asyncpg.ForeignKeyViolationError) as exc1:
            await mig_conn.execute(
                """
                INSERT INTO public.migration_bpm_integration_overrides
                    (bpm_id, tenant_id, source_id, target_integration_id, reviewed_by)
                VALUES ($1, $2, $3, $4, 'qa_reviewer')
                """,
                bpm_t2_s1_id,
                t1_id,
                s2_id,
                int_t1_s2,
            )
        assert exc1.value.constraint_name == "fk_mig_override_bpm_identity"

        # 4. F-02 Negative FK Test #2: fk_mig_override_target_integration (BPM identity T2/S1 matches,
        #    but target_integration_id belongs to T1/S2!)
        with pytest.raises(asyncpg.ForeignKeyViolationError) as exc2:
            await mig_conn.execute(
                """
                INSERT INTO public.migration_bpm_integration_overrides
                    (bpm_id, tenant_id, source_id, target_integration_id, reviewed_by)
                VALUES ($1, $2, $3, $4, 'qa_reviewer')
                """,
                bpm_t2_s1_id,
                t2_id,
                s1_id,
                int_t1_s2,
            )
        assert exc2.value.constraint_name == "fk_mig_override_target_integration"

        # 5. Valid override insertion succeeds -> Pre-003 Readiness Query becomes True!
        assert int_t2_s1_first != int_t2_s1_second
        await mig_conn.execute(
            """
            INSERT INTO public.migration_bpm_integration_overrides
                (bpm_id, tenant_id, source_id, target_integration_id, reviewed_by)
            VALUES ($1, $2, $3, $4, 'lead_engineer')
            """,
            bpm_t2_s1_id,
            t2_id,
            s1_id,
            int_t2_s1_second,
        )

        after_report = await inspect_bpm_backfill(
            migrator_url=os.environ["ALEMBIC_DATABASE_URL"],
            app_url=os.environ["APP_DATABASE_URL"],
        )
        assert after_report["registered_overrides_count"] == 1
        assert after_report["pre_003_readiness_query"]["checks"]["unresolved_ambiguous_bpm_count"] == 0
        assert after_report["pre_003_readiness_query"]["checks"]["invalid_overrides_count"] == 0
        assert after_report["pre_003_readiness_query"]["checks"]["duplicate_resolved_store_count"] == 0
        assert after_report["pre_003_readiness_query"]["checks"]["blank_external_store_id_count"] == 0
        assert after_report["pre_003_readiness_query"]["ready_for_003"] is True

        # Confirm Migration 003 was NOT executed
        assert after_report["alembic_version"] == EXPECTED_REV_002
    finally:
        # Guarded teardown of ONLY the synthetic rows created by this test
        if created_tenant_ids:
            async with admin_conn.transaction():
                await admin_conn.execute(
                    "DELETE FROM public.migration_bpm_integration_overrides WHERE tenant_id = ANY($1::uuid[])",
                    created_tenant_ids,
                )
                await admin_conn.execute(
                    "DELETE FROM public.branch_partner_mappings WHERE tenant_id = ANY($1::uuid[])",
                    created_tenant_ids,
                )
                await admin_conn.execute(
                    "DELETE FROM public.integrations WHERE tenant_id = ANY($1::uuid[])",
                    created_tenant_ids,
                )
                await admin_conn.execute(
                    "DELETE FROM public.branches WHERE tenant_id = ANY($1::uuid[])",
                    created_tenant_ids,
                )
                await admin_conn.execute(
                    "DELETE FROM public.tenants WHERE id = ANY($1::uuid[])",
                    created_tenant_ids,
                )
                if created_partner_ids:
                    await admin_conn.execute(
                        "DELETE FROM public.delivery_partners WHERE id = ANY($1::uuid[])",
                        created_partner_ids,
                    )
        await app_conn.close()
        await mig_conn.close()
        await admin_conn.close()
