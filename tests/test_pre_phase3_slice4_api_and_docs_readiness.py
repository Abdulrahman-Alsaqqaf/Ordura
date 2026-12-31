"""
ORDURA Pre-Phase 3 Gate — Slice 4 Focused Acceptance Suite:
API Readiness & Documentation Alignment (Offline / ASGI Verification ONLY).

Covers:
1. Objective A — `GET /api/v1/auth/me` `tenant_name` resolution under direct `ordura_app`
   single-tenant RLS, explicit `tenant_name: null` without tenant lookup for
   `PLATFORM_SUPER_ADMIN`, client-supplied `tenant_id` non-authority, backward compatibility,
   and preserved auth/authorization failure semantics.
2. Objective B — `GET /api/v1/integrations/active` safe read-only endpoint:
   tenant isolation under RLS, exclusion of inactive integrations and inactive partners,
   `PLATFORM_SUPER_ADMIN` `403 Forbidden`, unauthenticated `401 Unauthorized`, exact 5-field
   allowlist DTO (`ActiveIntegrationSummaryDTO`), zero secret leakage, empty list handling,
   and strict read-only HTTP method enforcement.
3. Objective C — Single canonical API inventory (`docs/api/phase2_backend_api_contract.md`),
   OpenAPI `3.1` contract parity, operational vs functional vs docs-utility separation, and
   positive + negative drift-detection verification (`scripts/check_api_inventory.py`).
4. Objective D & Governance — Descriptive documentation metadata alignment
   (`Multi-Tenant Cloud-Based Platform` / `منصة سحابية متعددة المستأجرين`, zero `SaaS` in
   active Markdown docs), AST purity of Slice 4 modules, and SHA-256 verification of all
   frozen baselines (including Migrations 001–006, `alembic/env.py`, `tests/db_guard.py`,
   `ADR-001..006`, frozen specs, and legacy `.docx` artifacts).

Execution Mode Guarantee:
- Runs 100% Offline / ASGI (`@pytest.mark.structural`, registered per-function in
  `tests/conftest.py::EXPLICIT_OFFLINE_TESTS_BY_PATH`).
- Opens ZERO PostgreSQL connections (`app_engine_proxy.is_initialized is False`).
- Does NOT claim live PostgreSQL RLS execution (live DB verification remains separate).
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from datetime import timedelta
import hashlib
from pathlib import Path
import re
from typing import Any, Optional
import uuid

from fastapi import APIRouter
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
import pytest
from sqlalchemy.dialects import postgresql

from backend.app.api.deps import get_db
from backend.app.core.config import Settings
from backend.app.core.database import engine as app_engine_proxy
from backend.app.core.rls import SETTING_PLATFORM_ADMIN, SETTING_TENANT_ID
from backend.app.core.security import create_access_token, create_refresh_token
from backend.app.main import app, create_application
from backend.app.schemas.auth import CurrentUserResponse
from backend.app.schemas.integration import ActiveIntegrationSummaryDTO
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.integration_query_service import (
    IntegrationAccessDeniedError,
    IntegrationQueryService,
)
from scripts.check_api_inventory import (
    DEFAULT_API_CONTRACT_PATH,
    extract_registered_routes,
    main as check_api_inventory_main,
    validate_inventory_parity,
)
from tests.conftest import EXPLICIT_OFFLINE_TESTS_BY_PATH

REPO_ROOT = Path(__file__).resolve().parent.parent

FROZEN_FILES_SHA256: dict[str, str] = {
    "docs/architecture/ordura_ingestion_pipeline_v0.3.1.1.docx": (
        "7CC1DE580DE0F53BD9F2F459A18E92622A0DD2EC8D04433A8650EEFF62EE7F32"
    ),
    "docs/architecture/ordura_canonical_order_model_v1.1.docx": (
        "126F41C004167DBF53AD65984F233DEC5E120C8E90596F5B4A8C1D9CF406EC0C"
    ),
    "docs/architecture/ORDURA – Backend Architecture & Project Structure v0.1.md": (
        "1468D69700987B947CC3811F484770347379640ED132F57EBFE41617ACA3C9F7"
    ),
    "docs/architecture/ORDURA – Database Design & ERD v0.1.md": (
        "84D366E904E7259173A27C4B75A82B7BCD45F1E8DC70759A9F858AF9690B95C5"
    ),
    "docs/academic/ordura_graduation_project_report_v6.docx": (
        "F8AADB09D287D8B4C91AE403903DAA8F0E370AF27E9014F14B1F84C50C5B069E"
    ),
    "docs/decisions/ADR-001-platform-scope-and-core-stack.md": (
        "D9F7C48E2F7AF396C6AF8135965FCE8C86DD968F3E5CBCBAD91216B8D0FA5873"
    ),
    "docs/decisions/ADR-002-webhook-ingestion-and-polling-deferral.md": (
        "7DF4215E0793D97FEC2D59CF8608DD78D992F2B3CCEA39DFFB3D817EAA4BD6A8"
    ),
    "docs/decisions/ADR-003-partner-api-key-and-branch-mapping.md": (
        "166C69A438119206D1E1E576D687E56B86BE294D8C4BA3A6497FBA7D69DF26D6"
    ),
    "docs/decisions/ADR-004-out-of-order-events-and-state-resolution.md": (
        "1A353C3E5B5874BB55E875B441A7D36F2C6D7D14398AC9CB97FEB6B2BBC48528"
    ),
    "docs/decisions/ADR-005-direct-indexed-analytics-queries.md": (
        "09B5D79CDB8FF6120BFBDC18D96E36C512F8E694711801FDBD2EB5349559C941"
    ),
    "docs/decisions/ADR-006-durable-pg-queue-and-tenant-integration.md": (
        "0BED93FE28FA9721166529654DC455E84F404A43B717C9DB9C439255527B616C"
    ),
    "docs/planning/ORDURA_Phase_2_Backend_Core_and_Order_Processing_Plan.md": (
        "B5EF8E76C9F2942F5162585277B1DD844AD62982E87220D51969B9A61AFB3D0C"
    ),
    "alembic/env.py": (
        "305153BD8BBFED0D02B931A9D9356B8AD209571C0CA626B8F19BBB1010467706"
    ),
    "tests/db_guard.py": (
        "1707B0F784B2F088659BA4535631B114AF15D612E4944A90E4D862225DF9DE2D"
    ),
    "alembic/versions/2026_11_14_1632-314d8a6057e6_001_initial_phase1_schema.py": (
        "2AD3A6266F925F749113A2EB15648C4B23CC76BF8818D0EA8F073ED5E0E83F89"
    ),
    "alembic/versions/2026_12_05_2230-7a8b9c0d1e02_002_mvp_expand_schema_and_security.py": (
        "34C9BF20EE7B0B81725346A37B0E70E386721BB8E539668BDB61B13C8DF5D844"
    ),
    "alembic/versions/2026_12_05_2231-8b9c0d1e2f03_003_bpm_backfill_validate_contract.py": (
        "201F6EFAAD918E8C94BF08B3EB114AB643987A5376BC6466A285E6A511E8217B"
    ),
    "alembic/versions/2026_12_08_0001-9c0d1e2f3a04_004_order_content_revisions_and_t2_replace_gateway.py": (
        "FD02ED9F3DC0A1DDBF2753CE6FE1E89CBEE472CEC522025D9DD8BD82D5B34B41"
    ),
    "alembic/versions/2026_12_15_2200-a1b2c3d4e505_005_canonical_catalog_and_partner_item_mappings.py": (
        "16FD0358E6157AA769BB16D8A1FCDF735C0E2F5B4E291C28E30F7F5F7B4A4285"
    ),
    "alembic/versions/2026_12_16_1930-b2c3d4e5f606_006_auth_sessions_and_refresh_rotation.py": (
        "8BC26A97F9AE9E25BE1E27441781A81E115F8139C97FFB3B4B8713EEE7FC7B58"
    ),
}

FORBIDDEN_INTEGRATION_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "access_token",
        "refresh_token",
        "password",
        "hashed_password",
        "webhook_secret",
        "signing_secret",
        "dev_secret",
        "raw_credentials",
        "credentials",
        "dsn",
        "connection_string",
        "encrypted_credentials",
        "source_configs",
        "source_config",
        "config",
        "metadata",
        "adapter_name",
        "clock_skew_suspected",
        "tenant_id",
        "pepper",
        "secret_key",
    }
)


def _sha256_upper(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


# =============================================================================
# Offline RLS-Enforcing In-Memory AsyncSession Double (ZERO PostgreSQL)
# =============================================================================


@dataclass
class _FakeUser:
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    email: str
    full_name: str
    role: str
    is_active: bool = True
    assigned_branch_ids: tuple[uuid.UUID, ...] = ()


@dataclass(frozen=True)
class _FakePartner:
    id: uuid.UUID
    code: str
    name: str
    adapter_name: str
    is_active: bool = True
    # Sentinel secret-like field stored internally on fake catalog to prove non-leakage
    internal_webhook_secret: str = "SENTINEL_PARTNER_SECRET_NEVER_EXPOSE"


@dataclass(frozen=True)
class _FakeIntegration:
    id: uuid.UUID
    tenant_id: uuid.UUID
    source_id: uuid.UUID
    is_active: bool = True
    clock_skew_suspected: bool = False
    # Sentinel secret fields to verify allowlist DTO strips / never projects them
    dev_secret: str = "SENTINEL_DEV_SECRET_DO_NOT_LEAK"
    dsn: str = "postgresql://ordura_app:SENTINEL_DB_PASS@127.0.0.1:5432/ordura_dev"


class _FakeMappings:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def one(self) -> dict[str, Any]:
        if len(self._rows) != 1:
            raise AssertionError(f"Expected 1 row, got {len(self._rows)}")
        return self._rows[0]


class _FakeResult:
    def __init__(
        self,
        *,
        scalar_value: Any = None,
        has_scalar: bool = False,
        rows: Optional[list[dict[str, Any]]] = None,
        tuples: Optional[list[tuple[Any, ...]]] = None,
    ) -> None:
        self._scalar_value = scalar_value
        self._has_scalar = has_scalar
        self._rows = rows or []
        self._tuples = tuples or []

    def scalar_one_or_none(self) -> Any:
        if self._has_scalar:
            return self._scalar_value
        return None

    def mappings(self) -> _FakeMappings:
        return _FakeMappings(self._rows)

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._tuples)


class _RLSEnforcingFakeAsyncSession:
    """
    In-memory AsyncSession double that models direct `ordura_app` role checks and
    fail-closed transaction-local PostgreSQL RLS (`ordura.current_tenant_id` and
    `ordura.is_platform_admin`) across `users`, `user_branch_assignments`, `tenants`,
    `integrations`, and `delivery_partners`.
    """

    def __init__(
        self,
        *,
        users_by_id: dict[uuid.UUID, _FakeUser],
        tenants_by_id: dict[uuid.UUID, str],
        partners_by_id: Optional[dict[uuid.UUID, _FakePartner]] = None,
        integrations: Optional[list[_FakeIntegration]] = None,
    ) -> None:
        self._users_by_id = users_by_id
        self._tenants_by_id = tenants_by_id
        self._partners_by_id = partners_by_id or {}
        self._integrations = list(integrations or [])
        self._in_tx = False
        self.role_verified = False
        self.config_calls: list[tuple[str, str]] = []
        self.current_settings: dict[str, str] = {}
        self.executed_sql: list[tuple[str, dict[str, Any]]] = []

    def in_transaction(self) -> bool:
        return self._in_tx

    async def begin(self) -> None:
        self._in_tx = True

    async def close(self) -> None:
        self._in_tx = False

    def _effective_tenant_ctx(self) -> Optional[uuid.UUID]:
        raw = self.current_settings.get(SETTING_TENANT_ID, "").strip()
        if not raw:
            return None
        return uuid.UUID(raw)

    def _is_platform_admin_ctx(self) -> bool:
        return self.current_settings.get(SETTING_PLATFORM_ADMIN, "").strip() == "true"

    async def execute(self, statement: Any, params: Optional[dict[str, Any]] = None) -> _FakeResult:
        compiled = statement.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": False},
        )
        sql = str(compiled)
        bound = dict(params or {})
        if not bound and hasattr(compiled, "params"):
            bound = dict(compiled.params)
        self.executed_sql.append((sql, bound))

        # 1. Direct ordura_app role verification (`switch_to_app_role`)
        if "FROM pg_catalog.pg_roles sr" in sql:
            self.role_verified = True
            return _FakeResult(
                rows=[
                    {
                        "session_role": "ordura_app",
                        "current_role": "ordura_app",
                        "session_rolsuper": False,
                        "session_rolbypassrls": False,
                        "current_rolsuper": False,
                        "current_rolbypassrls": False,
                    }
                ]
            )

        # 2. Transaction-local RLS GUC updates
        if "pg_catalog.set_config" in sql:
            name = str(bound["name"])
            val = str(bound["val"])
            self.config_calls.append((name, val))
            self.current_settings[name] = val
            return _FakeResult(scalar_value=val, has_scalar=True)

        # 3. `public.users` (fail-closed RLS)
        if "FROM users" in sql:
            target_uid = next((v for v in bound.values() if isinstance(v, uuid.UUID)), None)
            user_rec = self._users_by_id.get(target_uid) if target_uid else None
            if user_rec is not None:
                is_admin = self._is_platform_admin_ctx()
                ctx_tid = self._effective_tenant_ctx()
                # RLS policy: platform admin OR tenant_id == current_tenant_id
                if not is_admin and (ctx_tid is None or user_rec.tenant_id != ctx_tid):
                    user_rec = None
                elif "users.tenant_id IS NULL" in sql and user_rec.tenant_id is not None:
                    user_rec = None
                elif "users.tenant_id =" in sql:
                    uuid_vals = [v for v in bound.values() if isinstance(v, uuid.UUID)]
                    if len(uuid_vals) >= 2 and user_rec.tenant_id != uuid_vals[1]:
                        user_rec = None
            return _FakeResult(scalar_value=user_rec, has_scalar=True)

        # 4. `public.user_branch_assignments` (fail-closed RLS)
        if "FROM user_branch_assignments" in sql:
            ctx_tid = self._effective_tenant_ctx()
            is_admin = self._is_platform_admin_ctx()
            target_uid = next(
                (v for v in reversed(list(bound.values())) if isinstance(v, uuid.UUID)),
                None,
            )
            user_rec = self._users_by_id.get(target_uid) if target_uid else None
            if user_rec is None:
                return _FakeResult(tuples=[])
            if not is_admin and (ctx_tid is None or user_rec.tenant_id != ctx_tid):
                return _FakeResult(tuples=[])
            return _FakeResult(tuples=[(bid,) for bid in user_rec.assigned_branch_ids])

        # 5. `public.tenants` (fail-closed RLS: `tenants_tenant_isolation_policy`)
        if "FROM tenants" in sql:
            ctx_tid = self._effective_tenant_ctx()
            is_admin = self._is_platform_admin_ctx()
            target_tid = next((v for v in bound.values() if isinstance(v, uuid.UUID)), None)
            if target_tid is None:
                return _FakeResult(scalar_value=None, has_scalar=True)
            if not is_admin and (ctx_tid is None or ctx_tid != target_tid):
                return _FakeResult(scalar_value=None, has_scalar=True)
            return _FakeResult(scalar_value=self._tenants_by_id.get(target_tid), has_scalar=True)

        # 6. `public.integrations JOIN public.delivery_partners` (fail-closed RLS)
        if "FROM integrations" in sql and "JOIN delivery_partners" in sql:
            ctx_tid = self._effective_tenant_ctx()
            is_admin = self._is_platform_admin_ctx()
            param_tid = next((v for v in bound.values() if isinstance(v, uuid.UUID)), None)
            enforce_int_active = "integrations.is_active IS true" in sql
            enforce_dp_active = "delivery_partners.is_active IS true" in sql

            matched_rows: list[dict[str, Any]] = []
            for integ in self._integrations:
                # Fail-closed PostgreSQL RLS policy `integrations_app_isolation_rls`
                if not is_admin and (ctx_tid is None or integ.tenant_id != ctx_tid):
                    continue
                if param_tid is not None and integ.tenant_id != param_tid:
                    continue
                partner = self._partners_by_id.get(integ.source_id)
                if partner is None:
                    continue
                if enforce_int_active and not integ.is_active:
                    continue
                if enforce_dp_active and not partner.is_active:
                    continue
                matched_rows.append(
                    {
                        "integration_id": integ.id,
                        "source_id": integ.source_id,
                        "source_code": partner.code,
                        "source_name": partner.name,
                        "is_active": integ.is_active,
                    }
                )
            matched_rows.sort(key=lambda r: (r["source_code"], str(r["integration_id"])))
            return _FakeResult(rows=matched_rows)

        raise AssertionError(f"Unexpected SQL executed in Slice 4 offline double: {sql}")


# =============================================================================
# 1. Objective A — GET /api/v1/auth/me `tenant_name` & PLATFORM_SUPER_ADMIN
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice4_a_auth_me_tenant_name_rls_and_superadmin_null_offline():
    """
    Verifies Objective A offline via real FastAPI ASGI (`ZERO PostgreSQL`):
    - Tenant-scoped `RESTAURANT_ADMIN` and `BRANCH_SUPERVISOR` receive the exact `tenant_name`
      of their authenticated tenant resolved under direct `ordura_app` single-tenant RLS.
    - Client-supplied `?tenant_id=<other_tenant>` is ignored (never authoritative).
    - `PLATFORM_SUPER_ADMIN` receives `tenant_id = null` and `tenant_name = null` with ZERO
      SQL queries executed against `public.tenants`.
    - Existing `/auth/me` contract remains backward-compatible and preserves `401` / `403`
      authentication and authorization failure semantics.
    """
    assert app_engine_proxy.is_initialized is False

    tid_a = uuid.uuid4()
    tid_b = uuid.uuid4()
    bid_a1 = uuid.uuid4()
    admin_a_uid = uuid.uuid4()
    sup_a_uid = uuid.uuid4()
    admin_b_uid = uuid.uuid4()
    inactive_uid = uuid.uuid4()
    sa_uid = uuid.uuid4()

    users_by_id = {
        admin_a_uid: _FakeUser(
            id=admin_a_uid,
            tenant_id=tid_a,
            email="admin.a@ordura.example",
            full_name="Tenant A Admin",
            role="RESTAURANT_ADMIN",
            is_active=True,
        ),
        sup_a_uid: _FakeUser(
            id=sup_a_uid,
            tenant_id=tid_a,
            email="sup.a@ordura.example",
            full_name="Tenant A Supervisor",
            role="BRANCH_SUPERVISOR",
            is_active=True,
            assigned_branch_ids=(bid_a1,),
        ),
        admin_b_uid: _FakeUser(
            id=admin_b_uid,
            tenant_id=tid_b,
            email="admin.b@ordura.example",
            full_name="Tenant B Admin",
            role="RESTAURANT_ADMIN",
            is_active=True,
        ),
        inactive_uid: _FakeUser(
            id=inactive_uid,
            tenant_id=tid_a,
            email="inactive.a@ordura.example",
            full_name="Inactive User",
            role="RESTAURANT_ADMIN",
            is_active=False,
        ),
        sa_uid: _FakeUser(
            id=sa_uid,
            tenant_id=None,
            email="superadmin@ordura.example",
            full_name="ORDURA Platform Super Admin",
            role="PLATFORM_SUPER_ADMIN",
            is_active=True,
        ),
    }
    tenants_by_id = {
        tid_a: "مطعم ألفا التجريبي (Restaurant Alpha)",
        tid_b: "مطعم بيتا التجريبي (Restaurant Beta)",
    }

    recorded_sessions: list[_RLSEnforcingFakeAsyncSession] = []

    async def _fake_get_db():
        sess = _RLSEnforcingFakeAsyncSession(
            users_by_id=users_by_id,
            tenants_by_id=tenants_by_id,
        )
        recorded_sessions.append(sess)
        yield sess

    test_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        CORS_ORIGINS=["http://localhost:5173"],
    )
    test_app = create_application(test_cfg)
    test_app.dependency_overrides[get_db] = _fake_get_db

    try:
        async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://testserver") as client:
            # 1. Tenant A RESTAURANT_ADMIN -> receives Tenant A name under active tenant RLS
            tok_a = create_access_token(
                admin_a_uid, tid_a, "RESTAURANT_ADMIN", "admin.a@ordura.example", settings_obj=test_cfg
            )
            r_a = await client.get(
                f"/api/v1/auth/me?tenant_id={tid_b}",  # hostile client-supplied tenant_id MUST be ignored
                headers={"Authorization": f"Bearer {tok_a}"},
            )
            assert r_a.status_code == 200
            body_a = r_a.json()
            assert set(body_a.keys()) == set(CurrentUserResponse.model_fields.keys())
            assert body_a == {
                "id": str(admin_a_uid),
                "email": "admin.a@ordura.example",
                "full_name": "Tenant A Admin",
                "role": "RESTAURANT_ADMIN",
                "tenant_id": str(tid_a),
                "tenant_name": tenants_by_id[tid_a],
                "is_active": True,
                "assigned_branch_ids": [],
            }
            assert tenants_by_id[tid_b] not in r_a.text
            sess_a = recorded_sessions[-1]
            assert sess_a.role_verified is True
            assert sess_a.current_settings.get(SETTING_PLATFORM_ADMIN) == "false"
            assert sess_a.current_settings.get(SETTING_TENANT_ID) == str(tid_a)
            tenant_queries_a = [sql for sql, _ in sess_a.executed_sql if "FROM tenants" in sql]
            assert len(tenant_queries_a) == 1
            assert "SELECT tenants.name" in tenant_queries_a[0]
            for sql, _ in sess_a.executed_sql:
                assert "SET ROLE" not in sql.upper()
                assert "SET LOCAL ROLE" not in sql.upper()

            # 2. Tenant A BRANCH_SUPERVISOR -> receives Tenant A name AND assigned branches
            tok_sup = create_access_token(
                sup_a_uid, tid_a, "BRANCH_SUPERVISOR", "sup.a@ordura.example", settings_obj=test_cfg
            )
            r_sup = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {tok_sup}"},
            )
            assert r_sup.status_code == 200
            body_sup = r_sup.json()
            assert body_sup["tenant_id"] == str(tid_a)
            assert body_sup["tenant_name"] == tenants_by_id[tid_a]
            assert body_sup["assigned_branch_ids"] == [str(bid_a1)]

            # 3. Tenant B RESTAURANT_ADMIN -> receives Tenant B name (never Tenant A)
            tok_b = create_access_token(
                admin_b_uid, tid_b, "RESTAURANT_ADMIN", "admin.b@ordura.example", settings_obj=test_cfg
            )
            r_b = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {tok_b}"},
            )
            assert r_b.status_code == 200
            assert r_b.json()["tenant_id"] == str(tid_b)
            assert r_b.json()["tenant_name"] == tenants_by_id[tid_b]
            assert tenants_by_id[tid_a] not in r_b.text

            # 4. PLATFORM_SUPER_ADMIN -> explicit tenant_id=None, tenant_name=None, ZERO tenant queries
            tok_sa = create_access_token(
                sa_uid, None, "PLATFORM_SUPER_ADMIN", "superadmin@ordura.example", settings_obj=test_cfg
            )
            r_sa = await client.get(
                f"/api/v1/auth/me?tenant_id={tid_a}",
                headers={"Authorization": f"Bearer {tok_sa}"},
            )
            assert r_sa.status_code == 200
            body_sa = r_sa.json()
            assert body_sa == {
                "id": str(sa_uid),
                "email": "superadmin@ordura.example",
                "full_name": "ORDURA Platform Super Admin",
                "role": "PLATFORM_SUPER_ADMIN",
                "tenant_id": None,
                "tenant_name": None,
                "is_active": True,
                "assigned_branch_ids": [],
            }
            assert "tenant_name" in body_sa and body_sa["tenant_name"] is None
            sess_sa = recorded_sessions[-1]
            assert sess_sa.role_verified is True
            assert all("FROM tenants" not in sql for sql, _ in sess_sa.executed_sql), (
                "PLATFORM_SUPER_ADMIN /auth/me MUST NOT execute any query against public.tenants"
            )
            assert all("FROM user_branch_assignments" not in sql for sql, _ in sess_sa.executed_sql)

            # 5. Auth & authorization failures retain established status codes
            assert (await client.get("/api/v1/auth/me")).status_code == 401

            tok_refresh = create_refresh_token(
                admin_a_uid, tid_a, "RESTAURANT_ADMIN", "admin.a@ordura.example", settings_obj=test_cfg
            )
            assert (
                await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_refresh}"})
            ).status_code == 401

            tok_expired = create_access_token(
                admin_a_uid,
                tid_a,
                "RESTAURANT_ADMIN",
                "admin.a@ordura.example",
                expires_delta=timedelta(seconds=-10),
                settings_obj=test_cfg,
            )
            assert (
                await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_expired}"})
            ).status_code == 401

            tok_inactive = create_access_token(
                inactive_uid, tid_a, "RESTAURANT_ADMIN", "inactive.a@ordura.example", settings_obj=test_cfg
            )
            assert (
                await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_inactive}"})
            ).status_code == 403

            tok_drift = create_access_token(
                admin_a_uid, tid_b, "RESTAURANT_ADMIN", "admin.a@ordura.example", settings_obj=test_cfg
            )
            assert (
                await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_drift}"})
            ).status_code == 401
            assert recorded_sessions[-1].current_settings.get(SETTING_TENANT_ID) == ""
    finally:
        test_app.dependency_overrides.clear()

    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 2. Objective B — GET /api/v1/integrations/active Safe Read-Only Endpoint
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice4_b_active_integrations_rls_isolation_allowlist_and_zero_secrets_offline():
    """
    Verifies Objective B offline via real FastAPI ASGI + `require_tenant_dashboard_user` +
    `IntegrationQueryService` (`ZERO PostgreSQL`):
    - Tenant A sees ONLY Tenant A's active integrations (excluding inactive integrations,
      integrations whose DeliveryPartner is inactive, and Tenant B's integrations).
    - Tenant A `BRANCH_SUPERVISOR` also sees Tenant A's active integrations for order filtering.
    - Client-supplied `?tenant_id=...` cannot select another tenant.
    - Tenant C with zero active integrations receives `200 OK` with `[]`.
    - Unauthenticated requests fail fast with `401` before acquiring a DB session.
    - `PLATFORM_SUPER_ADMIN` receives `403 Forbidden` (no global listing) with RLS cleared.
    - Inactive users receive `403 Forbidden`.
    - Serialized payload uses the exact 5-field allowlist DTO (`ActiveIntegrationSummaryDTO`),
      contains ZERO secret fields or secret sentinel values, and rejects mutation verbs (`405`).
    """
    assert app_engine_proxy.is_initialized is False

    tid_a = uuid.uuid4()
    tid_b = uuid.uuid4()
    tid_empty = uuid.uuid4()

    admin_a_uid = uuid.uuid4()
    sup_a_uid = uuid.uuid4()
    admin_b_uid = uuid.uuid4()
    admin_empty_uid = uuid.uuid4()
    inactive_uid = uuid.uuid4()
    sa_uid = uuid.uuid4()

    partner_a = _FakePartner(
        id=uuid.uuid4(),
        code="mock_partner_a",
        name="Synthetic Mock Partner A",
        adapter_name="PartnerAAdapter",
        is_active=True,
    )
    partner_b = _FakePartner(
        id=uuid.uuid4(),
        code="mock_partner_b",
        name="Synthetic Mock Partner B",
        adapter_name="PartnerBAdapter",
        is_active=True,
    )
    partner_disabled = _FakePartner(
        id=uuid.uuid4(),
        code="mock_partner_disabled",
        name="Disabled Platform Partner",
        adapter_name="DisabledAdapter",
        is_active=False,
    )

    integ_a_1 = _FakeIntegration(
        id=uuid.uuid4(),
        tenant_id=tid_a,
        source_id=partner_b.id,  # intentionally inserted before partner_a to verify deterministic sort
        is_active=True,
    )
    integ_a_2 = _FakeIntegration(
        id=uuid.uuid4(),
        tenant_id=tid_a,
        source_id=partner_a.id,
        is_active=True,
    )
    integ_a_inactive = _FakeIntegration(
        id=uuid.uuid4(),
        tenant_id=tid_a,
        source_id=partner_a.id,
        is_active=False,
    )
    integ_a_disabled_partner = _FakeIntegration(
        id=uuid.uuid4(),
        tenant_id=tid_a,
        source_id=partner_disabled.id,
        is_active=True,
    )
    integ_b_1 = _FakeIntegration(
        id=uuid.uuid4(),
        tenant_id=tid_b,
        source_id=partner_a.id,
        is_active=True,
    )

    users_by_id = {
        admin_a_uid: _FakeUser(
            id=admin_a_uid,
            tenant_id=tid_a,
            email="admin.a@ordura.example",
            full_name="Tenant A Admin",
            role="RESTAURANT_ADMIN",
        ),
        sup_a_uid: _FakeUser(
            id=sup_a_uid,
            tenant_id=tid_a,
            email="sup.a@ordura.example",
            full_name="Tenant A Supervisor",
            role="BRANCH_SUPERVISOR",
        ),
        admin_b_uid: _FakeUser(
            id=admin_b_uid,
            tenant_id=tid_b,
            email="admin.b@ordura.example",
            full_name="Tenant B Admin",
            role="RESTAURANT_ADMIN",
        ),
        admin_empty_uid: _FakeUser(
            id=admin_empty_uid,
            tenant_id=tid_empty,
            email="admin.empty@ordura.example",
            full_name="Tenant Empty Admin",
            role="RESTAURANT_ADMIN",
        ),
        inactive_uid: _FakeUser(
            id=inactive_uid,
            tenant_id=tid_a,
            email="inactive.a@ordura.example",
            full_name="Inactive User",
            role="RESTAURANT_ADMIN",
            is_active=False,
        ),
        sa_uid: _FakeUser(
            id=sa_uid,
            tenant_id=None,
            email="superadmin@ordura.example",
            full_name="Platform Super Admin",
            role="PLATFORM_SUPER_ADMIN",
        ),
    }

    recorded_sessions: list[_RLSEnforcingFakeAsyncSession] = []

    async def _fake_get_db():
        sess = _RLSEnforcingFakeAsyncSession(
            users_by_id=users_by_id,
            tenants_by_id={tid_a: "Alpha", tid_b: "Beta", tid_empty: "Empty"},
            partners_by_id={
                partner_a.id: partner_a,
                partner_b.id: partner_b,
                partner_disabled.id: partner_disabled,
            },
            integrations=[
                integ_a_1,
                integ_a_2,
                integ_a_inactive,
                integ_a_disabled_partner,
                integ_b_1,
            ],
        )
        recorded_sessions.append(sess)
        yield sess

    # Note: `require_tenant_dashboard_user` uses global `settings` in `_extract_dashboard_token_claims`,
    # so we test directly against the live mounted `app` with dependency override on `get_db` ONLY.
    try:
        app.dependency_overrides.clear()

        # 1. Unauthenticated requests -> 401 BEFORE acquiring DB session
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            r_unauth = await client.get("/api/v1/integrations/active")
            assert r_unauth.status_code == 401

            bad_ref = create_refresh_token(admin_a_uid, tid_a, "RESTAURANT_ADMIN", "admin.a@ordura.example")
            r_ref = await client.get(
                "/api/v1/integrations/active",
                headers={"Authorization": f"Bearer {bad_ref}"},
            )
            assert r_ref.status_code == 401
        assert app_engine_proxy.is_initialized is False

        app.dependency_overrides[get_db] = _fake_get_db

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            # 2. Tenant A RESTAURANT_ADMIN -> only Tenant A's 2 active integrations, sorted by code ASC
            tok_a = create_access_token(admin_a_uid, tid_a, "RESTAURANT_ADMIN", "admin.a@ordura.example")
            r_a = await client.get(
                f"/api/v1/integrations/active?tenant_id={tid_b}",  # hostile param MUST be ignored
                headers={"Authorization": f"Bearer {tok_a}"},
            )
            assert r_a.status_code == 200
            data_a = r_a.json()
            assert isinstance(data_a, list) and len(data_a) == 2
            assert data_a == [
                {
                    "integration_id": str(integ_a_2.id),
                    "source_id": str(partner_a.id),
                    "source_code": "mock_partner_a",
                    "source_name": "Synthetic Mock Partner A",
                    "is_active": True,
                },
                {
                    "integration_id": str(integ_a_1.id),
                    "source_id": str(partner_b.id),
                    "source_code": "mock_partner_b",
                    "source_name": "Synthetic Mock Partner B",
                    "is_active": True,
                },
            ]

            # Excluded: Tenant A inactive integration, Tenant A disabled-partner integration, Tenant B integration
            returned_ids_a = {item["integration_id"] for item in data_a}
            assert str(integ_a_inactive.id) not in returned_ids_a
            assert str(integ_a_disabled_partner.id) not in returned_ids_a
            assert str(integ_b_1.id) not in returned_ids_a

            # Strict allowlist & zero secret leakage checks
            for item in data_a:
                assert set(item.keys()) == set(ActiveIntegrationSummaryDTO.model_fields.keys())
                assert set(item.keys()).isdisjoint(FORBIDDEN_INTEGRATION_SECRET_KEYS)
            raw_text_a = r_a.text
            for sentinel in (
                "SENTINEL_DEV_SECRET_DO_NOT_LEAK",
                "SENTINEL_DB_PASS",
                "SENTINEL_PARTNER_SECRET_NEVER_EXPOSE",
                "PartnerAAdapter",
                "PartnerBAdapter",
                "source_configs",
                str(tid_a),
                str(tid_b),
            ):
                assert sentinel not in raw_text_a

            # Verify actual RLS-scoped session/SQL execution path
            sess_a = recorded_sessions[-1]
            assert sess_a.role_verified is True
            assert (SETTING_PLATFORM_ADMIN, "false") in sess_a.config_calls
            assert (SETTING_TENANT_ID, str(tid_a)) in sess_a.config_calls
            integ_sqls = [sql for sql, _ in sess_a.executed_sql if "FROM integrations" in sql]
            assert len(integ_sqls) == 1
            integ_sql = integ_sqls[0]
            assert "JOIN delivery_partners" in integ_sql
            assert "integrations.is_active IS true" in integ_sql
            assert "delivery_partners.is_active IS true" in integ_sql
            assert "ORDER BY delivery_partners.code ASC, integrations.id ASC" in integ_sql
            for forbidden_sql_ref in (
                "source_configs",
                "partner_api_credentials",
                "adapter_name",
                "clock_skew_suspected",
                "SET ROLE",
                "SET LOCAL ROLE",
            ):
                assert forbidden_sql_ref.lower() not in integ_sql.lower()

            # 3. Tenant A BRANCH_SUPERVISOR -> receives Tenant A's 2 active integrations
            tok_sup = create_access_token(sup_a_uid, tid_a, "BRANCH_SUPERVISOR", "sup.a@ordura.example")
            r_sup = await client.get(
                "/api/v1/integrations/active",
                headers={"Authorization": f"Bearer {tok_sup}"},
            )
            assert r_sup.status_code == 200
            assert r_sup.json() == data_a

            # 4. Tenant B -> receives ONLY Tenant B's 1 active integration (zero Tenant A visibility)
            tok_b = create_access_token(admin_b_uid, tid_b, "RESTAURANT_ADMIN", "admin.b@ordura.example")
            r_b = await client.get(
                f"/api/v1/integrations/active?tenant_id={tid_a}",
                headers={"Authorization": f"Bearer {tok_b}"},
            )
            assert r_b.status_code == 200
            data_b = r_b.json()
            assert data_b == [
                {
                    "integration_id": str(integ_b_1.id),
                    "source_id": str(partner_a.id),
                    "source_code": "mock_partner_a",
                    "source_name": "Synthetic Mock Partner A",
                    "is_active": True,
                }
            ]
            assert str(integ_a_1.id) not in r_b.text
            assert str(integ_a_2.id) not in r_b.text

            # 5. Tenant with zero active integrations -> consistent empty list []
            tok_empty = create_access_token(
                admin_empty_uid, tid_empty, "RESTAURANT_ADMIN", "admin.empty@ordura.example"
            )
            r_empty = await client.get(
                "/api/v1/integrations/active",
                headers={"Authorization": f"Bearer {tok_empty}"},
            )
            assert r_empty.status_code == 200
            assert r_empty.json() == []

            # 6. PLATFORM_SUPER_ADMIN -> 403 Forbidden (never returns global listing; RLS cleared)
            tok_sa = create_access_token(sa_uid, None, "PLATFORM_SUPER_ADMIN", "superadmin@ordura.example")
            for sa_path in (
                "/api/v1/integrations/active",
                f"/api/v1/integrations/active?tenant_id={tid_a}",
            ):
                r_sa = await client.get(sa_path, headers={"Authorization": f"Bearer {tok_sa}"})
                assert r_sa.status_code == 403
                assert str(integ_a_1.id) not in r_sa.text
                assert str(integ_b_1.id) not in r_sa.text
                sess_sa = recorded_sessions[-1]
                assert sess_sa.current_settings.get(SETTING_PLATFORM_ADMIN) == "false"
                assert all("FROM integrations" not in sql for sql, _ in sess_sa.executed_sql)

            # 7. Inactive user -> 403 Forbidden
            tok_inactive = create_access_token(
                inactive_uid, tid_a, "RESTAURANT_ADMIN", "inactive.a@ordura.example"
            )
            r_inact = await client.get(
                "/api/v1/integrations/active",
                headers={"Authorization": f"Bearer {tok_inactive}"},
            )
            assert r_inact.status_code == 403

            # 8. Strictly read-only: mutation verbs rejected with 405
            for verb in ("post", "put", "patch", "delete"):
                r_mut = await client.request(
                    verb.upper(),
                    "/api/v1/integrations/active",
                    headers={"Authorization": f"Bearer {tok_a}"},
                )
                assert r_mut.status_code == 405, f"Expected 405 on {verb.upper()} /integrations/active"
    finally:
        app.dependency_overrides.clear()

    # 9. DTO allowlist validation rejects extra secret fields and non-bool is_active
    with pytest.raises(ValidationError):
        ActiveIntegrationSummaryDTO(
            integration_id=uuid.uuid4(),
            source_id=uuid.uuid4(),
            source_code="mock_partner_a",
            source_name="Partner A",
            is_active=True,
            webhook_secret="forbidden",  # type: ignore[call-arg]
        )
    with pytest.raises(ValidationError):
        ActiveIntegrationSummaryDTO(
            integration_id=uuid.uuid4(),
            source_id=uuid.uuid4(),
            source_code="mock_partner_a",
            source_name="Partner A",
            is_active="true",  # type: ignore[arg-type]
        )

    # 10. Direct service guard rejects non-TenantDashboardPrincipal fail-closed
    svc = IntegrationQueryService()
    dummy_sess = _RLSEnforcingFakeAsyncSession(users_by_id={}, tenants_by_id={})
    with pytest.raises(IntegrationAccessDeniedError):
        await svc.list_active_integrations(dummy_sess, "not-a-principal")  # type: ignore[arg-type]

    # Direct service call with valid principal and verify_role=True succeeds under RLS
    direct_sess = _RLSEnforcingFakeAsyncSession(
        users_by_id=users_by_id,
        tenants_by_id={tid_a: "Alpha"},
        partners_by_id={partner_a.id: partner_a},
        integrations=[integ_a_2],
    )
    direct_principal = TenantDashboardPrincipal(
        user_id=admin_a_uid,
        tenant_id=tid_a,
        role="RESTAURANT_ADMIN",
        email="admin.a@ordura.example",
    )
    direct_res = await svc.list_active_integrations(direct_sess, direct_principal, verify_role=True)  # type: ignore[arg-type]
    assert len(direct_res) == 1
    assert direct_res[0].integration_id == integ_a_2.id
    assert direct_sess.role_verified is True
    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 3. Objective C — Canonical API Inventory, OpenAPI Parity & Drift Detection
# =============================================================================


@pytest.mark.structural
def test_slice4_c_canonical_api_inventory_openapi_and_drift_detection_offline():
    """
    Verifies Objective C offline (`ZERO PostgreSQL`):
    - Canonical inventory in `docs/api/phase2_backend_api_contract.md` matches live FastAPI
      route registry (`app.routes`) and OpenAPI `3.1` (`app.openapi()["paths"]`) with zero drift.
    - Operational/health routes (`2`) and FastAPI docs utility routes (`4`) are cleanly
      separated from functional business routes (`11`).
    - OpenAPI `3.1` reflects `CurrentUserResponse.tenant_name` and `ActiveIntegrationSummaryDTO`
      without any secret fields or `tenant_id` query parameters.
    - Negative tests prove the drift detector catches added, removed, hidden, duplicated, or
      misclassified routes.
    """
    assert app_engine_proxy.is_initialized is False

    # 1. Zero drift between live FastAPI app and canonical inventory doc
    drift_errors = validate_inventory_parity(app, doc_path=DEFAULT_API_CONTRACT_PATH)
    assert drift_errors == [], f"Unexpected API inventory drift: {drift_errors}"
    assert check_api_inventory_main(["--doc-path", str(DEFAULT_API_CONTRACT_PATH)]) == 0

    # 2. Exact route classification snapshot
    snapshot = extract_registered_routes(app)
    assert snapshot.operational_routes == frozenset(
        {
            ("GET", "/health"),
            ("GET", "/api/v1/health"),
        }
    )
    assert snapshot.functional_routes == frozenset(
        {
            ("GET", "/api/v1/insights/items"),
            ("GET", "/api/v1/insights/partner-scorecard"),
            ("GET", "/api/v1/catalog/unlinked-order-items"),
            ("GET", "/api/v1/insights/sales-goal"),
            ("PUT", "/api/v1/insights/sales-goal"),
            ("GET", "/api/v1/insights/dayparts"),
            ("GET", "/api/v1/unit-economics/overview"),
            ("PUT", "/api/v1/unit-economics/items/{menu_item_id}"),
            ("PUT", "/api/v1/unit-economics/categories/{category_id}"),
            ("POST", "/api/v1/unit-economics/commission-terms"),
            ("GET", "/api/v1/actions/feed"),
            ("POST", "/api/v1/actions/{decision_id}/act"),
            ("POST", "/api/v1/promotions/guardrail-preview"),
            ("POST", "/api/v1/promotions/{promotion_id}/freeze-baseline"),
            ("GET", "/api/v1/promotions/{promotion_id}/impact"),
            ("POST", "/api/v1/auth/login"),
            ("POST", "/api/v1/auth/refresh"),
            ("POST", "/api/v1/auth/logout"),
            ("POST", "/api/v1/auth/password"),
            ("POST", "/api/v1/auth/password/reset-requests"),
            ("GET", "/api/v1/auth/password/reset-requests"),
            ("GET", "/api/v1/auth/me"),
            ("POST", "/api/v1/ingest/{source_code}"),
            ("GET", "/api/v1/ingest/events/{raw_event_id}"),
            ("GET", "/api/v1/branches"),
            ("GET", "/api/v1/integrations/active"),
            ("GET", "/api/v1/orders"),
            ("GET", "/api/v1/orders/summary"),
            ("GET", "/api/v1/orders/{order_id}"),
            ("GET", "/api/v1/orders/{order_id}/history"),
            ("GET", "/api/v1/catalog/items"),
            ("GET", "/api/v1/catalog/items/{menu_item_id}"),
            ("POST", "/api/v1/catalog/items"),
            ("PATCH", "/api/v1/catalog/items/{menu_item_id}"),
            ("GET", "/api/v1/catalog/stores"),
            ("GET", "/api/v1/catalog/mappings"),
            ("POST", "/api/v1/catalog/mappings"),
            ("PATCH", "/api/v1/catalog/mappings/{mapping_id}"),
            ("GET", "/api/v1/catalog/mapping-health"),
            ("GET", "/api/v1/permissions"),
            ("GET", "/api/v1/permissions/me"),
            ("GET", "/api/v1/permissions/users/{user_id}"),
            ("PUT", "/api/v1/permissions/users/{user_id}"),
            ("DELETE", "/api/v1/permissions/users/{user_id}/{permission_id}"),
            ("GET", "/api/v1/order-ops/queue"),
            ("GET", "/api/v1/order-ops/{order_id}"),
            ("POST", "/api/v1/order-ops/{order_id}/transitions"),
            ("GET", "/api/v1/settlements/agreements"),
            ("GET", "/api/v1/settlements/history"),
            ("GET", "/api/v1/admin/overview"),
            ("GET", "/api/v1/admin/audit-events"),
            ("PUT", "/api/v1/settlements/agreements"),
            ("GET", "/api/v1/settlements/eligible-orders"),
            ("GET", "/api/v1/settlements"),
            ("POST", "/api/v1/settlements"),
            ("GET", "/api/v1/settlements/{settlement_id}"),
            ("POST", "/api/v1/settlements/{settlement_id}/approve"),
            ("POST", "/api/v1/settlements/{settlement_id}/payments"),
            ("POST", "/api/v1/settlements/{settlement_id}/cancel"),
            ("GET", "/api/v1/catalog/categories"),
            ("POST", "/api/v1/catalog/categories"),
            ("PATCH", "/api/v1/catalog/categories/{category_id}"),
            ("GET", "/api/v1/catalog/pricing"),
            ("GET", "/api/v1/catalog/items/{menu_item_id}/pricing"),
            ("PATCH", "/api/v1/catalog/items/{menu_item_id}/pricing"),
            ("PATCH", "/api/v1/catalog/items/{menu_item_id}/availability"),
            ("PUT", "/api/v1/catalog/items/{menu_item_id}/partner-prices/{integration_id}"),
            ("POST", "/api/v1/catalog/items/{menu_item_id}/apply-price/preview"),
            ("POST", "/api/v1/catalog/items/{menu_item_id}/apply-price"),
            ("GET", "/api/v1/catalog/audit-events"),
            ("GET", "/api/v1/promotions"),
            ("POST", "/api/v1/promotions"),
            ("PATCH", "/api/v1/promotions/{promotion_id}"),
            ("GET", "/api/v1/users"),
            ("POST", "/api/v1/users"),
            ("PATCH", "/api/v1/users/{user_id}"),
            ("PUT", "/api/v1/users/{user_id}/branches"),
            ("GET", "/api/v1/catalog/sync/events"),
            ("GET", "/api/v1/catalog/sync/states"),
            ("GET", "/api/v1/catalog/sync/circuit-breakers"),
            ("POST", "/api/v1/catalog/sync/events/{event_id}/retry"),
            ("POST", "/api/v1/catalog/sync/resync-item/{menu_item_id}"),
            ("POST", "/api/v1/catalog/sync/reconcile"),
            ("GET", "/api/v1/catalog/sync/reconcile/runs"),
        }
    )
    assert snapshot.docs_utility_routes == frozenset(
        {
            ("GET", "/openapi.json"),
            ("GET", "/docs"),
            ("GET", "/docs/oauth2-redirect"),
            ("GET", "/redoc"),
        }
    )
    assert snapshot.unclassified_hidden_routes == frozenset()
    assert snapshot.openapi_total == 86
    assert snapshot.operational_routes.isdisjoint(snapshot.functional_routes)
    assert snapshot.docs_utility_routes.isdisjoint(snapshot.functional_routes)

    # 3. OpenAPI 3.1 contract verification for `/auth/me` and `/integrations/active`
    schema = app.openapi()
    paths = schema["paths"]
    components = schema["components"]["schemas"]

    assert "/api/v1/auth/me" in paths and set(paths["/api/v1/auth/me"].keys()) == {"get"}
    assert paths["/api/v1/auth/me"]["get"].get("parameters", []) == []
    me_props = components["CurrentUserResponse"]["properties"]
    assert set(me_props.keys()) == set(CurrentUserResponse.model_fields.keys())
    assert "tenant_name" in me_props
    tenant_name_anyof = me_props["tenant_name"].get("anyOf", [])
    assert {entry.get("type") for entry in tenant_name_anyof} == {"string", "null"}

    integrations_paths = {p for p in paths if p.startswith("/api/v1/integrations")}
    assert integrations_paths == {"/api/v1/integrations/active"}
    assert set(paths["/api/v1/integrations/active"].keys()) == {"get"}
    assert paths["/api/v1/integrations/active"]["get"].get("parameters", []) == []

    assert "ActiveIntegrationSummaryDTO" in components
    integ_props = set(components["ActiveIntegrationSummaryDTO"]["properties"].keys())
    assert integ_props == {
        "integration_id",
        "source_id",
        "source_code",
        "source_name",
        "is_active",
    }
    assert integ_props.isdisjoint(FORBIDDEN_INTEGRATION_SECRET_KEYS)

    # 4. Negative drift-detection proofs (validator MUST fail on every drift type)
    doc_text = DEFAULT_API_CONTRACT_PATH.read_text(encoding="utf-8")

    # (a) Missing documented route
    missing_route_doc = doc_text.replace(
        "| `GET` | `/api/v1/integrations/active` |",
        "| `GET` | `/api/v1/integrations/removed_placeholder` |",
    )
    assert validate_inventory_parity(app, markdown_text=missing_route_doc) != []

    # (b) Health probe misclassified into Functional Business table
    misclassified_doc = doc_text.replace(
        "<!-- API_INVENTORY:FUNCTIONAL:END -->",
        "| `GET` | `/health` | Operational Probe | None | None | Public | Misplaced |\n<!-- API_INVENTORY:FUNCTIONAL:END -->",
    )
    misclassified_errs = validate_inventory_parity(app, markdown_text=misclassified_doc)
    assert any("Operational/health" in err for err in misclassified_errs)

    # (c) Mismatched summary count
    expected_fn_count = len(snapshot.functional_routes)
    wrong_count_doc = doc_text.replace(
        f"| `functional_business_routes` | Functional Business APIs | `{expected_fn_count}` | Yes |",
        f"| `functional_business_routes` | Functional Business APIs | `{expected_fn_count - 1}` | Yes |",
    )
    assert any("functional_business_routes" in err for err in validate_inventory_parity(app, markdown_text=wrong_count_doc))

    # (d) Unregistered new route added on an isolated FastAPI app copy
    drift_app = create_application(Settings(_env_file=None, ENVIRONMENT="testing"))
    extra_router = APIRouter()

    @extra_router.get("/api/v1/undocumented-drift-probe")
    async def _undocumented_probe():
        return {"ok": True}

    @extra_router.get("/api/v1/hidden-drift-probe", include_in_schema=False)
    async def _hidden_probe():
        return {"ok": True}

    drift_app.include_router(extra_router)
    app_drift_errs = validate_inventory_parity(drift_app, doc_path=DEFAULT_API_CONTRACT_PATH)
    assert any("/api/v1/undocumented-drift-probe" in err for err in app_drift_errs)
    assert any("/api/v1/hidden-drift-probe" in err for err in app_drift_errs)
    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 4. Objective D & Governance — Docs Metadata, AST Purity & Frozen Baselines
# =============================================================================


@pytest.mark.structural
def test_slice4_d_docs_metadata_alignment_ast_purity_and_frozen_baselines_offline():
    """
    Verifies Objective D and Slice 4 governance offline (`ZERO PostgreSQL`):
    - Official platform classification (`Multi-Tenant Cloud-Based Platform` /
      `منصة سحابية متعددة المستأجرين`) is present across all aligned descriptive docs.
    - ZERO `SaaS` occurrences remain across all non-skill Markdown files in the repository.
    - ZERO stale `11 mounted routes` / `11 endpoints` / `11 مساراً` references remain.
    - All Slice 4 production modules satisfy strict AST purity (zero bare `assert`, zero
      executable `SET ROLE` / `SET LOCAL ROLE`, strict layering boundaries).
    - All 20 frozen baseline files (Migrations 001–006, `alembic/env.py`, `tests/db_guard.py`,
      `ADR-001..006`, frozen specs, and legacy `.docx` artifacts) remain byte-for-byte unchanged.
    - All 4 Slice 4 offline tests are explicitly registered in `tests/conftest.py`.
    """
    assert app_engine_proxy.is_initialized is False

    # 1. Official classification present in aligned descriptive docs
    english_classification = "Multi-Tenant Cloud-Based Platform"
    arabic_classification = "منصة سحابية متعددة المستأجرين"

    aligned_bilingual_docs = (
        REPO_ROOT / "README.md",
        REPO_ROOT / "docs" / "README.md",
        REPO_ROOT / "docs" / "api" / "phase2_backend_api_contract.md",
        REPO_ROOT / "docs" / "project" / "PROJECT_BRIEF.md",
        REPO_ROOT / "docs" / "project" / "PROJECT_ROADMAP.md",
        REPO_ROOT / "docs" / "project" / "PROJECT_STATUS.md",
        REPO_ROOT / "docs" / "architecture" / "system_design.md",
        REPO_ROOT / "docs" / "architecture" / "ORDURA_MVP_Scope_v0.1.1-draft.md",
    )
    for doc_path in aligned_bilingual_docs:
        text = doc_path.read_text(encoding="utf-8")
        assert english_classification in text, f"Missing official English classification in {doc_path}"
        assert arabic_classification in text, f"Missing official Arabic classification in {doc_path}"

    # 2. Zero `SaaS` in any repository Markdown file (excluding external agent skills)
    saas_re = re.compile(r"\bsaas\b", re.IGNORECASE)
    for md_path in REPO_ROOT.rglob("*.md"):
        if ".agents" in md_path.parts or ".git" in md_path.parts:
            continue
        content = md_path.read_text(encoding="utf-8")
        assert not saas_re.search(content), f"Found disallowed 'SaaS' classification in {md_path}"

    # 3. Zero stale endpoint counts in updated active docs
    for stale_check_path in (
        REPO_ROOT / "README.md",
        REPO_ROOT / "docs" / "README.md",
        REPO_ROOT / "docs" / "api" / "phase2_backend_api_contract.md",
    ):
        txt = stale_check_path.read_text(encoding="utf-8")
        for stale_phrase in ("11 mounted routes", "11 endpoints", "11 مساراً"):
            assert stale_phrase not in txt, f"Stale count {stale_phrase!r} remains in {stale_check_path}"

    # 4. AST purity & layering checks across Slice 4 production modules
    forbidden_sql_re = re.compile(r"\bSET\s+(?:LOCAL\s+|SESSION\s+)?ROLE\b", re.IGNORECASE)
    slice4_prod_files = (
        REPO_ROOT / "backend" / "app" / "schemas" / "auth.py",
        REPO_ROOT / "backend" / "app" / "schemas" / "integration.py",
        REPO_ROOT / "backend" / "app" / "services" / "integration_query_service.py",
        REPO_ROOT / "backend" / "app" / "api" / "v1" / "auth.py",
        REPO_ROOT / "backend" / "app" / "api" / "v1" / "integrations.py",
        REPO_ROOT / "backend" / "app" / "api" / "router.py",
    )
    for prod_path in slice4_prod_files:
        src = prod_path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(prod_path))

        # Zero bare `assert` (`python -O` / F-16)
        assert [n for n in ast.walk(tree) if isinstance(n, ast.Assert)] == [], (
            f"Forbidden bare assert in {prod_path}"
        )

        # Zero executable SET ROLE / SET LOCAL ROLE literals
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if forbidden_sql_re.search(node.value):
                    is_doc = any(
                        isinstance(p, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                        and p.body
                        and isinstance(p.body[0], ast.Expr)
                        and p.body[0].value is node
                        for p in ast.walk(tree)
                    )
                    assert is_doc, f"Forbidden SET ROLE literal in {prod_path}: {node.value!r}"

        imports: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.add(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module)

        rel = prod_path.relative_to(REPO_ROOT).as_posix()
        if rel == "backend/app/schemas/integration.py":
            for forbidden in ("sqlalchemy", "fastapi", "starlette", "asyncpg", "backend.app.adapters", "backend.app.workers"):
                assert not any(m == forbidden or m.startswith(f"{forbidden}.") for m in imports)
        elif rel == "backend/app/services/integration_query_service.py":
            for forbidden in (
                "fastapi",
                "starlette",
                "backend.app.api",
                "backend.app.adapters",
                "backend.app.workers",
                "backend.app.services.intake_service",
                "backend.app.services.order_management_service",
                "backend.app.models.partner_api_credential",
                "backend.app.models.ingestion_models",
            ):
                assert not any(m == forbidden or m.startswith(f"{forbidden}.") for m in imports)
        elif rel == "backend/app/api/v1/integrations.py":
            assert "BackgroundTasks" not in src
            for forbidden in ("backend.app.adapters", "backend.app.workers", "backend.app.services.intake_service"):
                assert not any(m == forbidden or m.startswith(f"{forbidden}.") for m in imports)

    # 5. All 20 frozen baseline files remain byte-for-byte unchanged
    for rel_path, expected_sha in FROZEN_FILES_SHA256.items():
        full_path = REPO_ROOT / rel_path
        assert full_path.is_file(), f"Missing frozen baseline file: {rel_path}"
        assert _sha256_upper(full_path) == expected_sha, f"Frozen baseline modified: {rel_path}"

    # 6. Verify exact F-14 offline registration in tests/conftest.py
    slice4_rel = "tests/test_pre_phase3_slice4_api_and_docs_readiness.py"
    assert slice4_rel in EXPLICIT_OFFLINE_TESTS_BY_PATH
    assert EXPLICIT_OFFLINE_TESTS_BY_PATH[slice4_rel] == frozenset(
        {
            "test_slice4_a_auth_me_tenant_name_rls_and_superadmin_null_offline",
            "test_slice4_b_active_integrations_rls_isolation_allowlist_and_zero_secrets_offline",
            "test_slice4_c_canonical_api_inventory_openapi_and_drift_detection_offline",
            "test_slice4_d_docs_metadata_alignment_ast_purity_and_frozen_baselines_offline",
        }
    )
    assert app_engine_proxy.is_initialized is False
