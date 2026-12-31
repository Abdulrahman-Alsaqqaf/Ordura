"""
ORDURA Phase 3 Backend Prep — Slice P3-BP-2 Focused Acceptance Suite:
Trusted Stores Discovery & Partner Item Mapping Management (`Option A`, Excludes `/unmapped-items`)
(100% Offline / ASGI Verification — ZERO PostgreSQL Connections).

Authoritative Baseline:
- `docs/planning/ordura_phase3_backend_prep_plan_v1.0.3.md` (§3.1, §3.2, §4.2 OAD-07 A1, §6 P3-BP-2, §8.1)

Covers:
1. `test_bp2_a_schemas_option_a_oad01_coupling_and_patch_openapi_nullability`
2. `test_bp2_b_trusted_stores_and_mappings_rls_branch_isolation_and_anti_oracle_offline`
3. `test_bp2_c_option_a_lifecycle_parent_eligibility_sql_grants_and_unique_classification_offline`
4. `test_bp2_d_http_asgi_rbac_branch_oracle_option_a_and_zero_secrets_offline`
5. `test_bp2_e_openapi_inventory_parity_no_unmapped_items_ast_purity_and_frozen_assets_offline`

Execution Mode Guarantee:
- Runs 100% Offline / ASGI (`@pytest.mark.structural`, registered per-function in
  `tests/conftest.py::EXPLICIT_OFFLINE_TESTS_BY_PATH`).
- Opens ZERO PostgreSQL connections (`app_engine_proxy.is_initialized is False`).
- Does NOT claim live PostgreSQL execution (live DB verification remains separate).
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
from typing import Any, Optional
import uuid

from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from backend.app.api.deps import get_db
from backend.app.core.config import Settings
from backend.app.core.database import engine as app_engine_proxy
from backend.app.core.rls import SETTING_PLATFORM_ADMIN, SETTING_TENANT_ID
from backend.app.core.security import create_access_token
from backend.app.main import app, create_application
from backend.app.schemas.catalog import (
    PartnerMappingCreateRequest,
    PartnerMappingDTO,
    PartnerMappingListFilterParams,
    PartnerMappingUpdateRequest,
    TrustedStoreDTO,
    TrustedStoreListFilterParams,
)
from backend.app.schemas.order import OrderItemDTO, TenantDashboardPrincipal
from backend.app.services.partner_mapping_service import (
    PMIM_ALLOWED_INSERT_COLUMNS,
    PMIM_ALLOWED_UPDATE_COLUMNS,
    PartnerMappingAccessDeniedError,
    PartnerMappingConflictError,
    PartnerMappingEligibilityError,
    PartnerMappingNotFoundError,
    PartnerMappingService,
    _is_mapping_scope_unique_violation,
)
from scripts.check_api_inventory import (
    DEFAULT_API_CONTRACT_PATH,
    extract_registered_routes,
    main as check_api_inventory_main,
    validate_inventory_parity,
)
from tests.conftest import EXPLICIT_OFFLINE_TESTS_BY_PATH
from tests.test_pre_phase3_slice4_api_and_docs_readiness import FROZEN_FILES_SHA256

REPO_ROOT = Path(__file__).resolve().parent.parent
APPROVED_PLAN_PATH = "docs/planning/ordura_phase3_backend_prep_plan_v1.0.3.md"
APPROVED_PLAN_SHA256 = "48EA8A98312A4CA4474B7BEE14CA0778A80A40C144E5CF4BEE31FBE46DB1DA45"

FORBIDDEN_SECRET_DTO_KEYS: frozenset[str] = frozenset(
    {
        "tenant_id",
        "api_key",
        "access_token",
        "refresh_token",
        "password",
        "hashed_password",
        "webhook_secret",
        "signing_secret",
        "dev_secret",
        "credentials",
        "dsn",
        "source_configs",
        "source_config",
        "adapter_name",
        "clock_skew_suspected",
    }
)


def _sha256_upper(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _extract_pmim_insert_columns(sql: str) -> list[str]:
    match = re.search(
        r"INSERT INTO\s+partner_menu_item_mappings\s*\(([^)]+)\)",
        sql,
        flags=re.IGNORECASE,
    )
    if not match:
        raise AssertionError(f"Could not parse INSERT columns from SQL: {sql}")
    return [col.strip().strip('"') for col in match.group(1).split(",")]


def _extract_pmim_update_columns(sql: str) -> list[str]:
    match = re.search(
        r"UPDATE\s+partner_menu_item_mappings\s+SET\s+(.*?)\s+WHERE\b",
        sql,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not match:
        raise AssertionError(f"Could not parse UPDATE SET columns from SQL: {sql}")
    assignments = [part.strip() for part in match.group(1).split(",")]
    return [part.split("=", 1)[0].strip().strip('"') for part in assignments]


class _FakePgOrig(Exception):
    def __init__(
        self,
        message: str = "duplicate key value violates unique constraint",
        *,
        sqlstate: Optional[str] = "23505",
        constraint_name: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate
        self.pgcode = sqlstate
        self.constraint_name = constraint_name


@dataclass
class _FakeUser:
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    email: str
    full_name: str
    role: str
    is_active: bool = True
    assigned_branch_ids: tuple[uuid.UUID, ...] = ()


@dataclass
class _FakePartner:
    id: uuid.UUID
    code: str
    name: str
    adapter_name: str = "SENTINEL_ADAPTER_NEVER_LEAK"
    is_active: bool = True


@dataclass
class _FakeIntegration:
    id: uuid.UUID
    tenant_id: uuid.UUID
    source_id: uuid.UUID
    is_active: bool = True
    clock_skew_suspected: bool = False
    dev_secret: str = "SENTINEL_DEV_SECRET_NEVER_LEAK"


@dataclass
class _FakeBranch:
    id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    is_active: bool = True


@dataclass
class _FakeStoreMapping:
    id: uuid.UUID
    tenant_id: uuid.UUID
    branch_id: uuid.UUID
    integration_id: uuid.UUID
    external_store_id: str
    is_active: bool = True


@dataclass
class _FakeMenuItem:
    id: uuid.UUID
    tenant_id: uuid.UUID
    internal_sku: str
    canonical_name_ar: str
    is_active: bool = True


@dataclass
class _FakePartnerItemMapping:
    id: uuid.UUID
    tenant_id: uuid.UUID
    integration_id: uuid.UUID
    external_store_id: str
    external_item_id: Optional[str]
    normalized_name_key: Optional[str]
    menu_item_id: uuid.UUID
    match_method: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class _FakeMappings:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def one(self) -> dict[str, Any]:
        if len(self._rows) != 1:
            raise AssertionError(f"Expected 1 row, got {len(self._rows)}")
        return self._rows[0]

    def one_or_none(self) -> Optional[dict[str, Any]]:
        if len(self._rows) > 1:
            raise AssertionError(f"Expected at most 1 row, got {len(self._rows)}")
        return self._rows[0] if self._rows else None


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

    def scalar_one(self) -> Any:
        if not self._has_scalar:
            raise AssertionError("No scalar value present")
        return self._scalar_value

    def scalar_one_or_none(self) -> Any:
        if self._has_scalar:
            return self._scalar_value
        return None

    def mappings(self) -> _FakeMappings:
        return _FakeMappings(self._rows)

    def scalars(self) -> "_FakeResult":
        return self

    def all(self) -> list[Any]:
        return list(self._rows)

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._tuples)


class _PartnerMappingRLSFakeSession:
    """
    In-memory AsyncSession double modeling direct `ordura_app` + transaction-local RLS +
    Migration 005 column-level GRANTs + Option A unique partial indexes (`uq_pmim_scope_*`,
    enforced across BOTH active and inactive rows) + composite FKs.
    """

    def __init__(
        self,
        *,
        users_by_id: Optional[dict[uuid.UUID, _FakeUser]] = None,
        partners_by_id: Optional[dict[uuid.UUID, _FakePartner]] = None,
        integrations_by_id: Optional[dict[uuid.UUID, _FakeIntegration]] = None,
        branches_by_id: Optional[dict[uuid.UUID, _FakeBranch]] = None,
        stores_by_id: Optional[dict[uuid.UUID, _FakeStoreMapping]] = None,
        menu_items_by_id: Optional[dict[uuid.UUID, _FakeMenuItem]] = None,
        mappings_store: Optional[dict[uuid.UUID, _FakePartnerItemMapping]] = None,
    ) -> None:
        self._users = users_by_id or {}
        self._partners = partners_by_id or {}
        self._integrations = integrations_by_id or {}
        self._branches = branches_by_id or {}
        self._stores = stores_by_id or {}
        self._menu_items = menu_items_by_id or {}
        self.mappings_store = mappings_store if mappings_store is not None else {}
        self._in_tx = False
        self.role_verified = False
        self.commit_count = 0
        self.rollback_count = 0
        self.config_calls: list[tuple[str, str]] = []
        self.current_settings: dict[str, str] = {}
        self.executed_sql: list[tuple[str, dict[str, Any]]] = []
        self.forced_write_orig: Optional[Exception] = None
        self._tick = 0

    def _next_now(self) -> datetime:
        self._tick += 1
        return datetime(2026, 12, 17, 16, 0, self._tick % 60, tzinfo=timezone.utc)

    def in_transaction(self) -> bool:
        return self._in_tx

    async def begin(self) -> None:
        self._in_tx = True

    async def commit(self) -> None:
        self.commit_count += 1
        self._in_tx = False

    async def rollback(self) -> None:
        self.rollback_count += 1
        self._in_tx = False

    async def close(self) -> None:
        self._in_tx = False

    def _ctx_tid(self) -> Optional[uuid.UUID]:
        raw = self.current_settings.get(SETTING_TENANT_ID, "").strip()
        return uuid.UUID(raw) if raw else None

    def _is_sa_ctx(self) -> bool:
        return self.current_settings.get(SETTING_PLATFORM_ADMIN, "").strip() == "true"

    def _find_store(
        self,
        tenant_id: uuid.UUID,
        integration_id: uuid.UUID,
        external_store_id: str,
    ) -> Optional[_FakeStoreMapping]:
        for s in self._stores.values():
            if (
                s.tenant_id == tenant_id
                and s.integration_id == integration_id
                and s.external_store_id == external_store_id
            ):
                return s
        return None

    def _store_projection_row(self, s: _FakeStoreMapping) -> Optional[dict[str, Any]]:
        integ = self._integrations.get(s.integration_id)
        branch = self._branches.get(s.branch_id)
        if integ is None or branch is None or integ.tenant_id != s.tenant_id or branch.tenant_id != s.tenant_id:
            return None
        partner = self._partners.get(integ.source_id)
        if partner is None:
            return None
        return {
            "id": s.id,
            "integration_id": s.integration_id,
            "source_id": partner.id,
            "source_code": partner.code,
            "source_name": partner.name,
            "branch_id": branch.id,
            "branch_code": branch.code,
            "branch_name": branch.name,
            "external_store_id": s.external_store_id,
            "is_active": s.is_active,
            "branch_is_active": branch.is_active,
            "integration_is_active": integ.is_active,
        }

    def _mapping_joined_row(self, m: _FakePartnerItemMapping) -> Optional[dict[str, Any]]:
        s = self._find_store(m.tenant_id, m.integration_id, m.external_store_id)
        if s is None:
            return None
        store_row = self._store_projection_row(s)
        mi = self._menu_items.get(m.menu_item_id)
        if store_row is None or mi is None or mi.tenant_id != m.tenant_id:
            return None
        return {
            "id": m.id,
            "integration_id": m.integration_id,
            "source_id": store_row["source_id"],
            "source_code": store_row["source_code"],
            "source_name": store_row["source_name"],
            "branch_id": store_row["branch_id"],
            "branch_code": store_row["branch_code"],
            "branch_name": store_row["branch_name"],
            "external_store_id": m.external_store_id,
            "match_method": m.match_method,
            "external_item_id": m.external_item_id,
            "normalized_name_key": m.normalized_name_key,
            "menu_item_id": m.menu_item_id,
            "menu_item_sku": mi.internal_sku,
            "menu_item_name_ar": mi.canonical_name_ar,
            "menu_item_is_active": mi.is_active,
            "store_is_active": store_row["is_active"],
            "branch_is_active": store_row["branch_is_active"],
            "is_active": m.is_active,
            "created_at": m.created_at,
            "updated_at": m.updated_at,
        }

    def _returning_row(self, m: _FakePartnerItemMapping) -> dict[str, Any]:
        return {
            "id": m.id,
            "integration_id": m.integration_id,
            "external_store_id": m.external_store_id,
            "match_method": m.match_method,
            "external_item_id": m.external_item_id,
            "normalized_name_key": m.normalized_name_key,
            "menu_item_id": m.menu_item_id,
            "is_active": m.is_active,
            "created_at": m.created_at,
            "updated_at": m.updated_at,
        }

    def _filter_pmim_rows(self, sql: str, bound: dict[str, Any]) -> list[dict[str, Any]]:
        ctx_tid = self._ctx_tid()
        if ctx_tid is None:
            return []
        matched: list[dict[str, Any]] = []
        for m in self.mappings_store.values():
            if m.tenant_id != ctx_tid:
                continue
            jr = self._mapping_joined_row(m)
            if jr is None:
                continue
            matched.append(jr)

        # Apply explicit WHERE filters from bound params
        for k, v in bound.items():
            if k.startswith("branch_id_") and isinstance(v, uuid.UUID):
                matched = [r for r in matched if r["branch_id"] == v]
            elif k.startswith("branch_id_") and isinstance(v, (list, tuple)):
                allowed = set(v)
                matched = [r for r in matched if r["branch_id"] in allowed]
            elif k.startswith("integration_id_") and isinstance(v, uuid.UUID):
                matched = [r for r in matched if r["integration_id"] == v]
            elif k.startswith("external_store_id_") and isinstance(v, str):
                matched = [r for r in matched if r["external_store_id"] == v]
            elif k.startswith("menu_item_id_") and isinstance(v, uuid.UUID):
                matched = [r for r in matched if r["menu_item_id"] == v]
            elif k.startswith("match_method_") and isinstance(v, str):
                matched = [r for r in matched if r["match_method"] == v]
            elif k.startswith("id_") and isinstance(v, uuid.UUID):
                matched = [r for r in matched if r["id"] == v]

        # Handle `branch_partner_mappings.branch_id IN (__[POSTCOMPILE_branch_id_1])`
        for k, v in bound.items():
            if "branch_id" in k and isinstance(v, (list, tuple, set)):
                allowed = set(v)
                matched = [r for r in matched if r["branch_id"] in allowed]

        if "partner_menu_item_mappings.is_active IS true" in sql:
            matched = [r for r in matched if r["is_active"] is True]
        elif "partner_menu_item_mappings.is_active IS false" in sql:
            matched = [r for r in matched if r["is_active"] is False]

        return matched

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

        upper_sql = sql.upper()
        if "DELETE FROM" in upper_sql:
            raise AssertionError(f"FORBIDDEN DELETE executed: {sql}")
        if "SET ROLE" in upper_sql or "SET LOCAL ROLE" in upper_sql:
            raise AssertionError(f"FORBIDDEN SET ROLE executed: {sql}")
        if "SOURCE_CONFIGS" in upper_sql or "PARTNER_API_CREDENTIALS" in upper_sql:
            raise AssertionError(f"FORBIDDEN secret table referenced: {sql}")

        # 1. ordura_app role verification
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

        # 2. set_config
        if "pg_catalog.set_config" in sql:
            name = str(bound["name"])
            val = str(bound["val"])
            self.config_calls.append((name, val))
            self.current_settings[name] = val
            return _FakeResult(scalar_value=val, has_scalar=True)

        # 3. users
        if "FROM users" in sql:
            target_uid = next((v for v in bound.values() if isinstance(v, uuid.UUID)), None)
            user_rec = self._users.get(target_uid) if target_uid else None
            if user_rec is not None:
                if not self._is_sa_ctx() and (self._ctx_tid() is None or user_rec.tenant_id != self._ctx_tid()):
                    user_rec = None
            return _FakeResult(scalar_value=user_rec, has_scalar=True)

        # 4. user_branch_assignments
        if "FROM user_branch_assignments" in sql:
            target_uid = next(
                (v for v in reversed(list(bound.values())) if isinstance(v, uuid.UUID)),
                None,
            )
            user_rec = self._users.get(target_uid) if target_uid else None
            if user_rec is None or (not self._is_sa_ctx() and user_rec.tenant_id != self._ctx_tid()):
                return _FakeResult(tuples=[])
            return _FakeResult(tuples=[(bid,) for bid in user_rec.assigned_branch_ids])

        # 5. Branch existence check (`SELECT branches.id FROM branches WHERE ...`)
        if sql.startswith("SELECT branches.id") and "FROM branches" in sql:
            ctx_tid = self._ctx_tid()
            target_bid = bound.get("id_1")
            b = self._branches.get(target_bid) if isinstance(target_bid, uuid.UUID) else None
            if b is None or ctx_tid is None or b.tenant_id != ctx_tid:
                return _FakeResult(scalar_value=None, has_scalar=True)
            return _FakeResult(scalar_value=b.id, has_scalar=True)

        # 6. Menu item lookup (`SELECT menu_items.id AS menu_item_id ... FROM menu_items`)
        if "FROM menu_items" in sql and "partner_menu_item_mappings" not in sql:
            ctx_tid = self._ctx_tid()
            target_mid = bound.get("id_1")
            mi = self._menu_items.get(target_mid) if isinstance(target_mid, uuid.UUID) else None
            if mi is None or ctx_tid is None or mi.tenant_id != ctx_tid:
                return _FakeResult(rows=[])
            return _FakeResult(
                rows=[
                    {
                        "menu_item_id": mi.id,
                        "menu_item_sku": mi.internal_sku,
                        "menu_item_name_ar": mi.canonical_name_ar,
                        "menu_item_is_active": mi.is_active,
                    }
                ]
            )

        # 7. Trusted stores query (`FROM branch_partner_mappings JOIN integrations ...`)
        if "FROM branch_partner_mappings" in sql and "partner_menu_item_mappings" not in sql:
            ctx_tid = self._ctx_tid()
            if ctx_tid is None:
                return _FakeResult(rows=[])
            rows: list[dict[str, Any]] = []
            for s in self._stores.values():
                if s.tenant_id != ctx_tid:
                    continue
                proj = self._store_projection_row(s)
                if proj is not None:
                    rows.append(proj)

            for k, v in bound.items():
                if "branch_id" in k and isinstance(v, uuid.UUID):
                    rows = [r for r in rows if r["branch_id"] == v]
                elif "branch_id" in k and isinstance(v, (list, tuple, set)):
                    allowed = set(v)
                    rows = [r for r in rows if r["branch_id"] in allowed]
                elif "integration_id" in k and isinstance(v, uuid.UUID):
                    rows = [r for r in rows if r["integration_id"] == v]
                elif "external_store_id" in k and isinstance(v, str):
                    rows = [r for r in rows if r["external_store_id"] == v]

            if "branch_partner_mappings.is_active IS true" in sql:
                rows = [r for r in rows if r["is_active"] is True]
            elif "branch_partner_mappings.is_active IS false" in sql:
                rows = [r for r in rows if r["is_active"] is False]

            rows.sort(
                key=lambda r: (
                    r["source_code"],
                    r["branch_code"],
                    r["external_store_id"],
                    str(r["id"]),
                )
            )
            return _FakeResult(rows=rows)

        # 8. INSERT INTO partner_menu_item_mappings (Migration 005 8-col GRANT + Option A unique indexes)
        if sql.startswith("INSERT INTO partner_menu_item_mappings"):
            cols = _extract_pmim_insert_columns(sql)
            if not set(cols).issubset(PMIM_ALLOWED_INSERT_COLUMNS):
                raise AssertionError(
                    f"Migration 005 GRANT violation on pmim INSERT: got {cols}, "
                    f"allowed={sorted(PMIM_ALLOWED_INSERT_COLUMNS)}"
                )
            ctx_tid = self._ctx_tid()
            row_tid = bound["tenant_id"]
            if ctx_tid is None or row_tid != ctx_tid:
                raise AssertionError("RLS WITH CHECK failure on INSERT into pmim")
            if self.forced_write_orig is not None:
                err_orig = self.forced_write_orig
                self.forced_write_orig = None
                raise IntegrityError(sql, bound, err_orig)

            integ_id = bound["integration_id"]
            ext_store = bound["external_store_id"]
            ext_item = bound.get("external_item_id")
            norm_key = bound.get("normalized_name_key")

            # Enforce Option A unique partial indexes across ALL rows (active AND inactive!)
            for existing in self.mappings_store.values():
                if (
                    existing.tenant_id == row_tid
                    and existing.integration_id == integ_id
                    and existing.external_store_id == ext_store
                ):
                    if ext_item is not None and existing.external_item_id == ext_item:
                        raise IntegrityError(
                            sql,
                            bound,
                            _FakePgOrig(
                                'duplicate key value violates unique constraint "uq_pmim_scope_external_item_id"',
                                sqlstate="23505",
                                constraint_name="uq_pmim_scope_external_item_id",
                            ),
                        )
                    if (
                        ext_item is None
                        and norm_key is not None
                        and existing.external_item_id is None
                        and existing.normalized_name_key == norm_key
                    ):
                        raise IntegrityError(
                            sql,
                            bound,
                            _FakePgOrig(
                                'duplicate key value violates unique constraint "uq_pmim_scope_normalized_name"',
                                sqlstate="23505",
                                constraint_name="uq_pmim_scope_normalized_name",
                            ),
                        )

            now = self._next_now()
            new_row = _FakePartnerItemMapping(
                id=uuid.uuid4(),
                tenant_id=row_tid,
                integration_id=integ_id,
                external_store_id=ext_store,
                external_item_id=ext_item,
                normalized_name_key=norm_key,
                menu_item_id=bound["menu_item_id"],
                match_method=bound["match_method"],
                is_active=bool(bound.get("is_active", True)),
                created_at=now,
                updated_at=now,
            )
            self.mappings_store[new_row.id] = new_row
            return _FakeResult(rows=[self._returning_row(new_row)])

        # 9. UPDATE partner_menu_item_mappings (Migration 005 2-col GRANT strictly)
        if sql.startswith("UPDATE partner_menu_item_mappings"):
            cols = _extract_pmim_update_columns(sql)
            if not set(cols).issubset(PMIM_ALLOWED_UPDATE_COLUMNS):
                raise AssertionError(
                    f"Migration 005 GRANT violation on pmim UPDATE: got {cols}, "
                    f"allowed={sorted(PMIM_ALLOWED_UPDATE_COLUMNS)}"
                )
            ctx_tid = self._ctx_tid()
            target_tid = bound.get("tenant_id_1")
            target_id = bound.get("id_1")
            if ctx_tid is None or target_tid != ctx_tid:
                return _FakeResult(rows=[])
            m = self.mappings_store.get(target_id) if isinstance(target_id, uuid.UUID) else None
            if m is None or m.tenant_id != ctx_tid:
                return _FakeResult(rows=[])
            if self.forced_write_orig is not None:
                err_orig = self.forced_write_orig
                self.forced_write_orig = None
                raise IntegrityError(sql, bound, err_orig)

            if "menu_item_id" in cols:
                m.menu_item_id = bound["menu_item_id"]
            if "is_active" in cols:
                m.is_active = bool(bound["is_active"])
            m.updated_at = self._next_now()
            return _FakeResult(rows=[self._returning_row(m)])

        # 10. SELECT count(partner_menu_item_mappings.id)
        if "count(partner_menu_item_mappings.id)" in sql and "FROM partner_menu_item_mappings" in sql:
            matched = self._filter_pmim_rows(sql, bound)
            return _FakeResult(scalar_value=len(matched), has_scalar=True)

        # 11. SELECT ... FROM partner_menu_item_mappings
        if "FROM partner_menu_item_mappings" in sql:
            matched = self._filter_pmim_rows(sql, bound)
            if "ORDER BY" in upper_sql:
                matched.sort(
                    key=lambda r: (
                        not r["is_active"],
                        r["source_code"],
                        r["external_store_id"],
                        r["match_method"],
                        str(r["id"]),
                    )
                )
            offset_val = int(bound.get("param_2", 0)) if "OFFSET" in upper_sql else 0
            limit_val = int(bound.get("param_1", len(matched))) if "LIMIT" in upper_sql else len(matched)
            return _FakeResult(rows=matched[offset_val : offset_val + limit_val])

        if "FROM user_permissions" in sql:
            return _FakeResult(rows=[])

        raise AssertionError(f"Unexpected SQL in P3-BP-2 offline double: {sql}")


# =============================================================================
# 1. Schemas, OAD-01 Coupling, extra="forbid", and PATCH OpenAPI Nullability
# =============================================================================


@pytest.mark.structural
def test_bp2_a_schemas_option_a_oad01_coupling_and_patch_openapi_nullability():
    """
    Verifies P3-BP-2 schemas:
    - `TrustedStoreDTO` & `PartnerMappingDTO` exclude `tenant_id` and all secret keys.
    - `PartnerMappingCreateRequest` enforces `EXTERNAL_ID` vs `NORMALIZED_NAME` coupling,
      `OAD-01` identifier preservation (leading zeros, case, punctuation, internal spaces) and
      unsafe ID rejection (incl. `ZWJ`/`ZWNJ`/`Bidi`/`Cc`), and Arabic `NORMALIZED_NAME`
      normalization (preserving diacritics/`ZWNJ`).
    - `PartnerMappingUpdateRequest` restricts edits to `(menu_item_id, is_active)`, rejects all
      scope/identity fields (`422`), rejects `{}` and explicit `null`, and emits strictly
      non-nullable OpenAPI 3.1 schema without `required` or `default: null`.
    """
    assert app_engine_proxy.is_initialized is False

    assert set(TrustedStoreDTO.model_fields.keys()).isdisjoint(FORBIDDEN_SECRET_DTO_KEYS)
    assert set(PartnerMappingDTO.model_fields.keys()).isdisjoint(FORBIDDEN_SECRET_DTO_KEYS)

    integ_id = uuid.uuid4()
    item_id = uuid.uuid4()

    # Valid EXTERNAL_ID: preserves leading zeros, case, punctuation, internal spaces; boundary NFC+trim only
    c_ext = PartnerMappingCreateRequest(
        integration_id=integ_id,
        external_store_id="  STORE-001  ",
        menu_item_id=item_id,
        match_method="EXTERNAL_ID",
        external_item_id="  00123-AbC_1/2  ",
    )
    assert c_ext.external_store_id == "STORE-001"
    assert c_ext.external_item_id == "00123-AbC_1/2"
    assert c_ext.raw_item_name is None
    assert c_ext.is_active is True

    c_spaces = PartnerMappingCreateRequest(
        integration_id=integ_id,
        external_store_id="STORE-001",
        menu_item_id=item_id,
        match_method="EXTERNAL_ID",
        external_item_id="A  B",
    )
    assert c_spaces.external_item_id == "A  B"

    # Valid NORMALIZED_NAME: accepts Arabic diacritics & ZWNJ
    c_name = PartnerMappingCreateRequest(
        integration_id=integ_id,
        external_store_id="STORE-001",
        menu_item_id=item_id,
        match_method="NORMALIZED_NAME",
        raw_item_name="  بُرْجَر\u200cدجاج   Classic  ",
    )
    assert c_name.external_item_id is None
    assert c_name.raw_item_name == "  بُرْجَر\u200cدجاج   Classic  "

    # Invalid create payloads: wrong coupling, unsafe external_item_id (incl. ZWJ/ZWNJ/Bidi/Cc),
    # bad raw_item_name, or forbidden extra fields (normalized_name_key, tenant_id, id)
    for bad_payload in (
        {"integration_id": integ_id, "external_store_id": "S1", "menu_item_id": item_id, "match_method": "EXTERNAL_ID"},
        {"integration_id": integ_id, "external_store_id": "S1", "menu_item_id": item_id, "match_method": "EXTERNAL_ID", "external_item_id": "ID-1", "raw_item_name": "Burger"},
        {"integration_id": integ_id, "external_store_id": "S1", "menu_item_id": item_id, "match_method": "EXTERNAL_ID", "external_item_id": "ID\u200c1"},
        {"integration_id": integ_id, "external_store_id": "S1", "menu_item_id": item_id, "match_method": "EXTERNAL_ID", "external_item_id": "ID\u200d1"},
        {"integration_id": integ_id, "external_store_id": "S1", "menu_item_id": item_id, "match_method": "EXTERNAL_ID", "external_item_id": "ID\u202e1"},
        {"integration_id": integ_id, "external_store_id": "S1", "menu_item_id": item_id, "match_method": "EXTERNAL_ID", "external_item_id": "ID\n1"},
        {"integration_id": integ_id, "external_store_id": "S1", "menu_item_id": item_id, "match_method": "NORMALIZED_NAME"},
        {"integration_id": integ_id, "external_store_id": "S1", "menu_item_id": item_id, "match_method": "NORMALIZED_NAME", "external_item_id": "ID-1", "raw_item_name": "Burger"},
        {"integration_id": integ_id, "external_store_id": "S1", "menu_item_id": item_id, "match_method": "NORMALIZED_NAME", "raw_item_name": "Burger\u202eBad"},
        {"integration_id": integ_id, "external_store_id": "S1", "menu_item_id": item_id, "match_method": "NORMALIZED_NAME", "raw_item_name": "   "},
        {"integration_id": integ_id, "external_store_id": "S1", "menu_item_id": item_id, "match_method": "NORMALIZED_NAME", "raw_item_name": "Burger", "normalized_name_key": "burger"},
        {"integration_id": integ_id, "external_store_id": "S1", "menu_item_id": item_id, "match_method": "EXTERNAL_ID", "external_item_id": "ID-1", "tenant_id": uuid.uuid4()},
    ):
        with pytest.raises(ValidationError):
            PartnerMappingCreateRequest(**bad_payload)  # type: ignore[arg-type]

    # PartnerMappingUpdateRequest: empty, null, and immutable scope/identity fields rejected
    with pytest.raises(ValidationError):
        PartnerMappingUpdateRequest()
    with pytest.raises(ValidationError):
        PartnerMappingUpdateRequest(menu_item_id=None)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        PartnerMappingUpdateRequest(is_active=None)  # type: ignore[arg-type]

    for forbidden_patch in (
        {"is_active": False, "integration_id": uuid.uuid4()},
        {"is_active": False, "external_store_id": "OTHER"},
        {"is_active": False, "external_item_id": "OTHER"},
        {"is_active": False, "normalized_name_key": "other"},
        {"is_active": False, "raw_item_name": "other"},
        {"is_active": False, "match_method": "EXTERNAL_ID"},
        {"is_active": False, "tenant_id": uuid.uuid4()},
        {"is_active": False, "id": uuid.uuid4()},
    ):
        with pytest.raises(ValidationError):
            PartnerMappingUpdateRequest(**forbidden_patch)  # type: ignore[arg-type]

    # Valid partial PATCH payloads preserve exact model_fields_set
    p_deact = PartnerMappingUpdateRequest(is_active=False)
    assert p_deact.model_fields_set == {"is_active"}
    p_remap = PartnerMappingUpdateRequest(menu_item_id=item_id)
    assert p_remap.model_fields_set == {"menu_item_id"}
    p_both = PartnerMappingUpdateRequest(menu_item_id=item_id, is_active=True)
    assert p_both.model_fields_set == {"menu_item_id", "is_active"}

    # Strict OpenAPI 3.1 nullability parity on PartnerMappingUpdateRequest
    upd_schema = PartnerMappingUpdateRequest.model_json_schema()
    assert upd_schema.get("required", []) == []
    assert upd_schema.get("additionalProperties") is False
    assert upd_schema["properties"]["menu_item_id"].get("type") == "string"
    assert upd_schema["properties"]["menu_item_id"].get("format") == "uuid"
    assert "anyOf" not in upd_schema["properties"]["menu_item_id"]
    assert "default" not in upd_schema["properties"]["menu_item_id"]
    assert upd_schema["properties"]["is_active"].get("type") == "boolean"
    assert "anyOf" not in upd_schema["properties"]["is_active"]
    assert "default" not in upd_schema["properties"]["is_active"]
    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 2. Trusted Stores & Mappings Branch Isolation + Zero Branch Oracle
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_bp2_b_trusted_stores_and_mappings_rls_branch_isolation_and_anti_oracle_offline():
    """
    Verifies branch-scoped isolation and zero-oracle `403` for `GET /stores` & `GET /mappings`:
    - `BRANCH_SUPERVISOR` sees ONLY stores and mappings belonging to `assigned_branch_ids`.
    - Requesting unassigned same-tenant, foreign-tenant, OR non-existent `branch_id` raises
      identical `PartnerMappingAccessDeniedError` (`403`) for both supervisor and admin.
    - Zero-branch supervisor receives empty `[]` / empty page cleanly.
    - Existing mappings whose store or parent branch later became inactive remain readable.
    """
    assert app_engine_proxy.is_initialized is False

    tid_a, tid_b = uuid.uuid4(), uuid.uuid4()
    p_a = _FakePartner(id=uuid.uuid4(), code="mock_partner_a", name="Partner A")
    i_a = _FakeIntegration(id=uuid.uuid4(), tenant_id=tid_a, source_id=p_a.id, is_active=True)
    i_b = _FakeIntegration(id=uuid.uuid4(), tenant_id=tid_b, source_id=p_a.id, is_active=True)

    b_a1 = _FakeBranch(id=uuid.uuid4(), tenant_id=tid_a, code="A-01", name="Alpha Main", is_active=True)
    b_a2 = _FakeBranch(id=uuid.uuid4(), tenant_id=tid_a, code="A-02", name="Alpha Closed", is_active=False)
    b_b1 = _FakeBranch(id=uuid.uuid4(), tenant_id=tid_b, code="B-01", name="Beta Main", is_active=True)

    s_a1 = _FakeStoreMapping(id=uuid.uuid4(), tenant_id=tid_a, branch_id=b_a1.id, integration_id=i_a.id, external_store_id="ST-A1", is_active=True)
    s_a2 = _FakeStoreMapping(id=uuid.uuid4(), tenant_id=tid_a, branch_id=b_a2.id, integration_id=i_a.id, external_store_id="ST-A2", is_active=False)
    s_b1 = _FakeStoreMapping(id=uuid.uuid4(), tenant_id=tid_b, branch_id=b_b1.id, integration_id=i_b.id, external_store_id="ST-B1", is_active=True)

    mi_a = _FakeMenuItem(id=uuid.uuid4(), tenant_id=tid_a, internal_sku="SKU-A1", canonical_name_ar="برجر ألفا")
    mi_b = _FakeMenuItem(id=uuid.uuid4(), tenant_id=tid_b, internal_sku="SKU-B1", canonical_name_ar="برجر بيتا")

    now = datetime(2026, 12, 17, 16, 0, 0, tzinfo=timezone.utc)
    m_a1 = _FakePartnerItemMapping(id=uuid.uuid4(), tenant_id=tid_a, integration_id=i_a.id, external_store_id="ST-A1", external_item_id="001", normalized_name_key=None, menu_item_id=mi_a.id, match_method="EXTERNAL_ID", is_active=True, created_at=now, updated_at=now)
    m_a2 = _FakePartnerItemMapping(id=uuid.uuid4(), tenant_id=tid_a, integration_id=i_a.id, external_store_id="ST-A2", external_item_id="002", normalized_name_key=None, menu_item_id=mi_a.id, match_method="EXTERNAL_ID", is_active=True, created_at=now, updated_at=now)
    m_b1 = _FakePartnerItemMapping(id=uuid.uuid4(), tenant_id=tid_b, integration_id=i_b.id, external_store_id="ST-B1", external_item_id="001", normalized_name_key=None, menu_item_id=mi_b.id, match_method="EXTERNAL_ID", is_active=True, created_at=now, updated_at=now)

    sess = _PartnerMappingRLSFakeSession(
        partners_by_id={p_a.id: p_a},
        integrations_by_id={i_a.id: i_a, i_b.id: i_b},
        branches_by_id={b_a1.id: b_a1, b_a2.id: b_a2, b_b1.id: b_b1},
        stores_by_id={s_a1.id: s_a1, s_a2.id: s_a2, s_b1.id: s_b1},
        menu_items_by_id={mi_a.id: mi_a, mi_b.id: mi_b},
        mappings_store={m_a1.id: m_a1, m_a2.id: m_a2, m_b1.id: m_b1},
    )
    svc = PartnerMappingService()

    admin_a = TenantDashboardPrincipal(user_id=uuid.uuid4(), tenant_id=tid_a, role="RESTAURANT_ADMIN", email="a@ordura.example")
    sup_a1 = TenantDashboardPrincipal(user_id=uuid.uuid4(), tenant_id=tid_a, role="BRANCH_SUPERVISOR", email="s1@ordura.example", assigned_branch_ids=frozenset({b_a1.id}))
    sup_empty = TenantDashboardPrincipal(user_id=uuid.uuid4(), tenant_id=tid_a, role="BRANCH_SUPERVISOR", email="s0@ordura.example", assigned_branch_ids=frozenset())

    # 1. RESTAURANT_ADMIN sees both Tenant A stores & mappings (including inactive store/branch mapping for audit)
    admin_stores = await svc.list_trusted_stores(sess, admin_a, verify_role=True)  # type: ignore[arg-type]
    assert {s.id for s in admin_stores} == {s_a1.id, s_a2.id}
    assert s_b1.id not in {s.id for s in admin_stores}

    admin_mappings = await svc.list_partner_mappings(sess, admin_a)  # type: ignore[arg-type]
    assert admin_mappings.total == 2
    assert {m.id for m in admin_mappings.items} == {m_a1.id, m_a2.id}

    # Admin anti-oracle: foreign branch & random UUID both raise unified PartnerMappingAccessDeniedError
    for bad_branch in (b_b1.id, uuid.uuid4()):
        with pytest.raises(PartnerMappingAccessDeniedError):
            await svc.list_trusted_stores(sess, admin_a, TrustedStoreListFilterParams(branch_id=bad_branch))  # type: ignore[arg-type]
        with pytest.raises(PartnerMappingAccessDeniedError):
            await svc.list_partner_mappings(sess, admin_a, PartnerMappingListFilterParams(branch_id=bad_branch))  # type: ignore[arg-type]

    # 2. BRANCH_SUPERVISOR sees strictly assigned branch b_a1 ONLY
    sup_stores = await svc.list_trusted_stores(sess, sup_a1)  # type: ignore[arg-type]
    assert [s.id for s in sup_stores] == [s_a1.id]

    sup_mappings = await svc.list_partner_mappings(sess, sup_a1)  # type: ignore[arg-type]
    assert sup_mappings.total == 1
    assert [m.id for m in sup_mappings.items] == [m_a1.id]

    # Supervisor anti-oracle: unassigned same-tenant b_a2, foreign b_b1, random UUID -> unified 403
    for bad_branch in (b_a2.id, b_b1.id, uuid.uuid4()):
        with pytest.raises(PartnerMappingAccessDeniedError):
            await svc.list_trusted_stores(sess, sup_a1, TrustedStoreListFilterParams(branch_id=bad_branch))  # type: ignore[arg-type]
        with pytest.raises(PartnerMappingAccessDeniedError):
            await svc.list_partner_mappings(sess, sup_a1, PartnerMappingListFilterParams(branch_id=bad_branch))  # type: ignore[arg-type]

    # 3. Zero-branch supervisor returns empty cleanly
    assert await svc.list_trusted_stores(sess, sup_empty) == []  # type: ignore[arg-type]
    empty_page = await svc.list_partner_mappings(sess, sup_empty)  # type: ignore[arg-type]
    assert empty_page.items == () and empty_page.total == 0 and empty_page.total_pages == 0
    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 3. Option A Lifecycle, Parent Store/Branch Eligibility, SQL Column Grants & 23505
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_bp2_c_option_a_lifecycle_parent_eligibility_sql_grants_and_unique_classification_offline():
    """
    Verifies:
    - Full Option A lifecycle (`Create -> Deactivate -> 409 on duplicate active & inactive ->
      Re-map/Reactivate in place via PATCH`) for both `EXTERNAL_ID` and `NORMALIZED_NAME`.
    - Exact SQLAlchemy Core column-level GRANT compliance (8 cols INSERT, <=2 cols UPDATE,
      ZERO DELETE, ZERO SET ROLE).
    - Complete parent store & parent branch eligibility matrix:
      * When `bpm.is_active=False` OR `branches.is_active=False`:
        - `POST /mappings` -> `PartnerMappingEligibilityError` (409)
        - `PATCH {"is_active": true}` (alone or with `menu_item_id`) -> `PartnerMappingEligibilityError` (409)
        - `PATCH {"menu_item_id": DIFFERENT}` (alone or paired with `is_active`) -> `PartnerMappingEligibilityError` (409)
        - `PATCH {"menu_item_id": SAME_CURRENT}` (no actual remap) -> SUCCEEDS (200)
        - `PATCH {"menu_item_id": SAME_CURRENT, "is_active": false}` -> SUCCEEDS (200, treated as deactivation-only)
        - `PATCH {"is_active": false}` ALONE -> SUCCEEDS (200)
        - `GET /mappings` -> SUCCEEDS (200)
    - Fail-closed `_is_mapping_scope_unique_violation()` requiring BOTH `23505` AND proven
      `uq_pmim_scope_*` constraint, with `rollback()` on every `IntegrityError` across BOTH
      `CREATE` and `UPDATE`.
    """
    assert app_engine_proxy.is_initialized is False

    tid_a = uuid.uuid4()
    p_a = _FakePartner(id=uuid.uuid4(), code="mock_partner_a", name="Partner A")
    i_a = _FakeIntegration(id=uuid.uuid4(), tenant_id=tid_a, source_id=p_a.id, is_active=True)

    b_active = _FakeBranch(id=uuid.uuid4(), tenant_id=tid_a, code="A-01", name="Active Branch", is_active=True)
    b_inactive = _FakeBranch(id=uuid.uuid4(), tenant_id=tid_a, code="A-02", name="Inactive Branch", is_active=False)

    s_ok = _FakeStoreMapping(id=uuid.uuid4(), tenant_id=tid_a, branch_id=b_active.id, integration_id=i_a.id, external_store_id="ST-OK", is_active=True)
    s_store_off = _FakeStoreMapping(id=uuid.uuid4(), tenant_id=tid_a, branch_id=b_active.id, integration_id=i_a.id, external_store_id="ST-OFF", is_active=False)
    s_branch_off = _FakeStoreMapping(id=uuid.uuid4(), tenant_id=tid_a, branch_id=b_inactive.id, integration_id=i_a.id, external_store_id="ST-BR-OFF", is_active=True)

    mi_1 = _FakeMenuItem(id=uuid.uuid4(), tenant_id=tid_a, internal_sku="SKU-1", canonical_name_ar="برجر 1", is_active=True)
    mi_2 = _FakeMenuItem(id=uuid.uuid4(), tenant_id=tid_a, internal_sku="SKU-2", canonical_name_ar="برجر 2", is_active=False)  # inactive menu_item still allowed!

    sess = _PartnerMappingRLSFakeSession(
        partners_by_id={p_a.id: p_a},
        integrations_by_id={i_a.id: i_a},
        branches_by_id={b_active.id: b_active, b_inactive.id: b_inactive},
        stores_by_id={s_ok.id: s_ok, s_store_off.id: s_store_off, s_branch_off.id: s_branch_off},
        menu_items_by_id={mi_1.id: mi_1, mi_2.id: mi_2},
    )
    svc = PartnerMappingService()
    admin_a = TenantDashboardPrincipal(user_id=uuid.uuid4(), tenant_id=tid_a, role="RESTAURANT_ADMIN", email="a@ordura.example")

    # 1. Create EXTERNAL_ID mapping (preserves leading zeros & case) + verify 8-col INSERT
    m_ext = await svc.create_partner_mapping(
        sess,  # type: ignore[arg-type]
        admin_a,
        PartnerMappingCreateRequest(
            integration_id=i_a.id,
            external_store_id="ST-OK",
            menu_item_id=mi_1.id,
            match_method="EXTERNAL_ID",
            external_item_id="  00123-AbC_1/2  ",
        ),
    )
    assert m_ext.external_item_id == "00123-AbC_1/2"
    assert m_ext.normalized_name_key is None
    assert m_ext.is_active is True
    ins_sqls = [sql for sql, _ in sess.executed_sql if sql.startswith("INSERT INTO partner_menu_item_mappings")]
    assert len(ins_sqls) == 1
    assert set(_extract_pmim_insert_columns(ins_sqls[0])) == PMIM_ALLOWED_INSERT_COLUMNS

    # 2. Create NORMALIZED_NAME mapping against inactive menu_item (allowed!) + Arabic preservation
    m_name = await svc.create_partner_mapping(
        sess,  # type: ignore[arg-type]
        admin_a,
        PartnerMappingCreateRequest(
            integration_id=i_a.id,
            external_store_id="ST-OK",
            menu_item_id=mi_2.id,
            match_method="NORMALIZED_NAME",
            raw_item_name="  بُرْجَر\u200cدجاج\u00a0  Classic  ",
        ),
    )
    assert m_name.external_item_id is None
    assert m_name.normalized_name_key == "بُرْجَر\u200cدجاج classic"
    assert m_name.menu_item_is_active is False

    # 3. Option A duplicate on ACTIVE row -> 409 Conflict + rollback
    rb = sess.rollback_count
    with pytest.raises(PartnerMappingConflictError):
        await svc.create_partner_mapping(
            sess,  # type: ignore[arg-type]
            admin_a,
            PartnerMappingCreateRequest(
                integration_id=i_a.id,
                external_store_id="ST-OK",
                menu_item_id=mi_2.id,
                match_method="EXTERNAL_ID",
                external_item_id="00123-AbC_1/2",
            ),
        )
    assert sess.rollback_count == rb + 1

    # 4. Deactivate m_ext -> verify UPDATE emits ONLY `is_active`
    m_deact = await svc.update_partner_mapping(
        sess,  # type: ignore[arg-type]
        admin_a,
        m_ext.id,
        PartnerMappingUpdateRequest(is_active=False),
    )
    assert m_deact.is_active is False
    upd_sqls = [sql for sql, _ in sess.executed_sql if sql.startswith("UPDATE partner_menu_item_mappings")]
    assert set(_extract_pmim_update_columns(upd_sqls[-1])) == {"is_active"}

    # 5. Option A duplicate on INACTIVE row -> STILL 409 Conflict + rollback (must use PATCH!)
    rb = sess.rollback_count
    with pytest.raises(PartnerMappingConflictError):
        await svc.create_partner_mapping(
            sess,  # type: ignore[arg-type]
            admin_a,
            PartnerMappingCreateRequest(
                integration_id=i_a.id,
                external_store_id="ST-OK",
                menu_item_id=mi_2.id,
                match_method="EXTERNAL_ID",
                external_item_id="00123-AbC_1/2",
            ),
        )
    assert sess.rollback_count == rb + 1

    # 6. Re-map & Reactivate IN PLACE via PATCH -> verify UPDATE emits ONLY `{menu_item_id, is_active}`
    m_remapped = await svc.update_partner_mapping(
        sess,  # type: ignore[arg-type]
        admin_a,
        m_ext.id,
        PartnerMappingUpdateRequest(menu_item_id=mi_2.id, is_active=True),
    )
    assert m_remapped.id == m_ext.id
    assert m_remapped.menu_item_id == mi_2.id
    assert m_remapped.is_active is True
    upd_sqls = [sql for sql, _ in sess.executed_sql if sql.startswith("UPDATE partner_menu_item_mappings")]
    assert set(_extract_pmim_update_columns(upd_sqls[-1])) == PMIM_ALLOWED_UPDATE_COLUMNS

    # 7. Parent Store & Branch Eligibility Matrix
    # (a) POST rejected when store inactive (bpm.is_active=False) OR parent branch inactive (branches.is_active=False)
    for ineligible_store_id in ("ST-OFF", "ST-BR-OFF"):
        with pytest.raises(PartnerMappingEligibilityError):
            await svc.create_partner_mapping(
                sess,  # type: ignore[arg-type]
                admin_a,
                PartnerMappingCreateRequest(
                    integration_id=i_a.id,
                    external_store_id=ineligible_store_id,
                    menu_item_id=mi_1.id,
                    match_method="EXTERNAL_ID",
                    external_item_id="ITEM-INELIGIBLE",
                ),
            )

    # (b) Existing mapping (`m_ext`, current `menu_item_id == mi_2.id`, `is_active == True`)
    #     whose store becomes inactive (`bpm.is_active = False`, `branches.is_active = True`):
    s_ok.is_active = False
    for blocked_patch in (
        PartnerMappingUpdateRequest(is_active=True),
        PartnerMappingUpdateRequest(menu_item_id=mi_2.id, is_active=True),
        PartnerMappingUpdateRequest(menu_item_id=mi_1.id),
        PartnerMappingUpdateRequest(menu_item_id=mi_1.id, is_active=False),
        PartnerMappingUpdateRequest(menu_item_id=mi_1.id, is_active=True),
    ):
        with pytest.raises(PartnerMappingEligibilityError):
            await svc.update_partner_mapping(sess, admin_a, m_ext.id, blocked_patch)  # type: ignore[arg-type]

    # Case 1: PATCH with SAME current `menu_item_id` alone (no actual change) -> NOT rejected!
    noop_when_store_off = await svc.update_partner_mapping(
        sess,  # type: ignore[arg-type]
        admin_a,
        m_ext.id,
        PartnerMappingUpdateRequest(menu_item_id=mi_2.id),
    )
    assert noop_when_store_off.menu_item_id == mi_2.id
    assert noop_when_store_off.is_active is True

    # Case 2: PATCH with SAME current `menu_item_id` + `is_active=False` -> treated strictly as deactivation-only!
    deact_same_id_store_off = await svc.update_partner_mapping(
        sess,  # type: ignore[arg-type]
        admin_a,
        m_ext.id,
        PartnerMappingUpdateRequest(menu_item_id=mi_2.id, is_active=False),
    )
    assert deact_same_id_store_off.menu_item_id == mi_2.id
    assert deact_same_id_store_off.is_active is False
    upd_sqls = [sql for sql, _ in sess.executed_sql if sql.startswith("UPDATE partner_menu_item_mappings")]
    assert set(_extract_pmim_update_columns(upd_sqls[-1])) == {"is_active"}

    # Deactivation-only ALONE succeeds even when store is inactive!
    deact_when_store_off = await svc.update_partner_mapping(
        sess,  # type: ignore[arg-type]
        admin_a,
        m_ext.id,
        PartnerMappingUpdateRequest(is_active=False),
    )
    assert deact_when_store_off.is_active is False

    # Existing mapping remains readable via GET /mappings even when store is inactive!
    listed_when_store_off = await svc.list_partner_mappings(sess, admin_a)  # type: ignore[arg-type]
    assert m_ext.id in {m.id for m in listed_when_store_off.items}

    # (c) Re-enable store, then disable parent branch (`bpm.is_active = True`, `branches.is_active = False`)
    #     for `m_name` (current `menu_item_id == mi_2.id`, `is_active == True`):
    s_ok.is_active = True
    b_active.is_active = False
    for blocked_patch in (
        PartnerMappingUpdateRequest(is_active=True),
        PartnerMappingUpdateRequest(menu_item_id=mi_2.id, is_active=True),
        PartnerMappingUpdateRequest(menu_item_id=mi_1.id),
        PartnerMappingUpdateRequest(menu_item_id=mi_1.id, is_active=False),
        PartnerMappingUpdateRequest(menu_item_id=mi_1.id, is_active=True),
    ):
        with pytest.raises(PartnerMappingEligibilityError):
            await svc.update_partner_mapping(sess, admin_a, m_name.id, blocked_patch)  # type: ignore[arg-type]

    # Case 1 (branch inactive): PATCH with SAME current `menu_item_id` alone -> NOT rejected!
    noop_when_branch_off = await svc.update_partner_mapping(
        sess,  # type: ignore[arg-type]
        admin_a,
        m_name.id,
        PartnerMappingUpdateRequest(menu_item_id=mi_2.id),
    )
    assert noop_when_branch_off.menu_item_id == mi_2.id
    assert noop_when_branch_off.is_active is True

    # Case 2 (branch inactive): PATCH with SAME current `menu_item_id` + `is_active=False` -> allowed deactivation-only!
    deact_same_id_branch_off = await svc.update_partner_mapping(
        sess,  # type: ignore[arg-type]
        admin_a,
        m_name.id,
        PartnerMappingUpdateRequest(menu_item_id=mi_2.id, is_active=False),
    )
    assert deact_same_id_branch_off.menu_item_id == mi_2.id
    assert deact_same_id_branch_off.is_active is False
    upd_sqls = [sql for sql, _ in sess.executed_sql if sql.startswith("UPDATE partner_menu_item_mappings")]
    assert set(_extract_pmim_update_columns(upd_sqls[-1])) == {"is_active"}

    # Deactivation-only ALONE succeeds even when parent branch is inactive!
    deact_when_branch_off = await svc.update_partner_mapping(
        sess,  # type: ignore[arg-type]
        admin_a,
        m_name.id,
        PartnerMappingUpdateRequest(is_active=False),
    )
    assert deact_when_branch_off.is_active is False
    b_active.is_active = True

    # 8. Fail-closed `_is_mapping_scope_unique_violation()` complete matrix
    assert _is_mapping_scope_unique_violation(
        IntegrityError("INSERT", {}, _FakePgOrig("dup", sqlstate="23505", constraint_name="uq_pmim_scope_external_item_id"))
    ) is True
    assert _is_mapping_scope_unique_violation(
        IntegrityError("INSERT", {}, _FakePgOrig("dup", sqlstate="23505", constraint_name="uq_pmim_scope_normalized_name"))
    ) is True
    assert _is_mapping_scope_unique_violation(
        IntegrityError("INSERT", {}, _FakePgOrig('duplicate key "uq_pmim_scope_normalized_name"', sqlstate="23505", constraint_name=None))
    ) is True
    # Must return False for: other constraint, bare 23505, wrong SQLSTATE, missing SQLSTATE, orig=None
    for bad_exc in (
        IntegrityError("INSERT", {"raw": "uq_pmim_scope_external_item_id"}, _FakePgOrig("dup", sqlstate="23505", constraint_name="partner_menu_item_mappings_pkey")),
        IntegrityError("INSERT", {"raw": "uq_pmim_scope_external_item_id"}, _FakePgOrig("duplicate key value violates unique constraint", sqlstate="23505", constraint_name=None)),
        IntegrityError("INSERT", {}, _FakePgOrig("check", sqlstate="23514", constraint_name="uq_pmim_scope_external_item_id")),
        IntegrityError("INSERT", {}, _FakePgOrig("dup", sqlstate=None, constraint_name="uq_pmim_scope_external_item_id")),
        IntegrityError("INSERT", {}, _FakePgOrig('duplicate key "uq_pmim_scope_external_item_id"', sqlstate=None, constraint_name=None)),
        IntegrityError("INSERT", {}, None),  # type: ignore[arg-type]
    ):
        assert _is_mapping_scope_unique_violation(bad_exc) is False

    # Bare 23505 through service CREATE -> rollback + re-raises IntegrityError (NOT PartnerMappingConflictError)
    rb = sess.rollback_count
    sess.forced_write_orig = _FakePgOrig("duplicate key value violates unique constraint", sqlstate="23505", constraint_name=None)
    with pytest.raises(IntegrityError):
        await svc.create_partner_mapping(
            sess,  # type: ignore[arg-type]
            admin_a,
            PartnerMappingCreateRequest(
                integration_id=i_a.id,
                external_store_id="ST-OK",
                menu_item_id=mi_1.id,
                match_method="EXTERNAL_ID",
                external_item_id="UNSEEN-ITEM",
            ),
        )
    assert sess.rollback_count == rb + 1

    # UPDATE IntegrityError parity with CREATE:
    # (a) Bare 23505 on UPDATE -> rollback() + re-raises IntegrityError (NOT PartnerMappingConflictError)
    rb = sess.rollback_count
    sess.forced_write_orig = _FakePgOrig("duplicate key value violates unique constraint", sqlstate="23505", constraint_name=None)
    with pytest.raises(IntegrityError):
        await svc.update_partner_mapping(
            sess,  # type: ignore[arg-type]
            admin_a,
            m_ext.id,
            PartnerMappingUpdateRequest(menu_item_id=mi_1.id, is_active=True),
        )
    assert sess.rollback_count == rb + 1

    # (b) Foreign-key / non-23505 IntegrityError on UPDATE -> rollback() + re-raises IntegrityError
    rb = sess.rollback_count
    sess.forced_write_orig = _FakePgOrig("fk violation", sqlstate="23503", constraint_name="fk_pmim_menu_item")
    with pytest.raises(IntegrityError):
        await svc.update_partner_mapping(
            sess,  # type: ignore[arg-type]
            admin_a,
            m_ext.id,
            PartnerMappingUpdateRequest(menu_item_id=mi_1.id, is_active=True),
        )
    assert sess.rollback_count == rb + 1

    # (c) Proven scope-unique 23505 on UPDATE -> rollback() + PartnerMappingConflictError
    rb = sess.rollback_count
    sess.forced_write_orig = _FakePgOrig("dup", sqlstate="23505", constraint_name="uq_pmim_scope_external_item_id")
    with pytest.raises(PartnerMappingConflictError):
        await svc.update_partner_mapping(
            sess,  # type: ignore[arg-type]
            admin_a,
            m_ext.id,
            PartnerMappingUpdateRequest(is_active=True),
        )
    assert sess.rollback_count == rb + 1

    # Missing mapping / foreign menu_item -> 404 NotFound
    with pytest.raises(PartnerMappingNotFoundError):
        await svc.update_partner_mapping(sess, admin_a, uuid.uuid4(), PartnerMappingUpdateRequest(is_active=False))  # type: ignore[arg-type]
    with pytest.raises(PartnerMappingNotFoundError):
        await svc.update_partner_mapping(sess, admin_a, m_ext.id, PartnerMappingUpdateRequest(menu_item_id=uuid.uuid4()))  # type: ignore[arg-type]
    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 4. Full HTTP / ASGI RBAC, Option A Lifecycle & Zero Secrets Verification
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_bp2_d_http_asgi_rbac_branch_oracle_option_a_and_zero_secrets_offline():
    """
    Verifies all 4 P3-BP-2 HTTP endpoints end-to-end via FastAPI ASGI (`ZERO PostgreSQL`):
    - Unauthenticated -> `401` pre-DB.
    - `PLATFORM_SUPER_ADMIN` -> `403` on all 4 endpoints (RLS cleared, zero queries).
    - `BRANCH_SUPERVISOR` -> `200` on `GET /stores` & `GET /mappings` (assigned branches only;
      `403` on unassigned/foreign/random `branch_id`); `403` on `POST` & `PATCH` (RLS cleared).
    - `RESTAURANT_ADMIN` -> full Option A HTTP lifecycle (`201`, `200`, `409` duplicate &
      parent-ineligible, `422` immutable field edit, `404` foreign resource, `405` DELETE/PUT).
    - Confirms `/api/v1/catalog/unmapped-items` is NOT mounted (`404`).
    - Confirms ZERO secret sentinels, `adapter_name`, `source_configs`, or `tenant_id` in responses.
    """
    assert app_engine_proxy.is_initialized is False

    tid_a, tid_b = uuid.uuid4(), uuid.uuid4()
    admin_a_uid, sup_a_uid, sa_uid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    p_a = _FakePartner(id=uuid.uuid4(), code="mock_partner_a", name="Partner A")
    i_a = _FakeIntegration(id=uuid.uuid4(), tenant_id=tid_a, source_id=p_a.id, is_active=True)
    b_a1 = _FakeBranch(id=uuid.uuid4(), tenant_id=tid_a, code="A-01", name="Alpha Main", is_active=True)
    b_a2 = _FakeBranch(id=uuid.uuid4(), tenant_id=tid_a, code="A-02", name="Alpha North", is_active=True)
    s_a1 = _FakeStoreMapping(id=uuid.uuid4(), tenant_id=tid_a, branch_id=b_a1.id, integration_id=i_a.id, external_store_id="ST-A1", is_active=True)
    s_a2 = _FakeStoreMapping(id=uuid.uuid4(), tenant_id=tid_a, branch_id=b_a2.id, integration_id=i_a.id, external_store_id="ST-A2", is_active=True)
    mi_1 = _FakeMenuItem(id=uuid.uuid4(), tenant_id=tid_a, internal_sku="BRG-01", canonical_name_ar="برجر لحم")
    mi_2 = _FakeMenuItem(id=uuid.uuid4(), tenant_id=tid_a, internal_sku="SHW-01", canonical_name_ar="شاورما دجاج")

    users_by_id = {
        admin_a_uid: _FakeUser(id=admin_a_uid, tenant_id=tid_a, email="admin.a@ordura.example", full_name="Admin A", role="RESTAURANT_ADMIN"),
        sup_a_uid: _FakeUser(id=sup_a_uid, tenant_id=tid_a, email="sup.a@ordura.example", full_name="Sup A", role="BRANCH_SUPERVISOR", assigned_branch_ids=(b_a1.id,)),
        sa_uid: _FakeUser(id=sa_uid, tenant_id=None, email="sa@ordura.example", full_name="Super Admin", role="PLATFORM_SUPER_ADMIN"),
    }
    shared_mappings: dict[uuid.UUID, _FakePartnerItemMapping] = {}
    recorded_sessions: list[_PartnerMappingRLSFakeSession] = []

    async def _fake_get_db():
        sess = _PartnerMappingRLSFakeSession(
            users_by_id=users_by_id,
            partners_by_id={p_a.id: p_a},
            integrations_by_id={i_a.id: i_a},
            branches_by_id={b_a1.id: b_a1, b_a2.id: b_a2},
            stores_by_id={s_a1.id: s_a1, s_a2.id: s_a2},
            menu_items_by_id={mi_1.id: mi_1, mi_2.id: mi_2},
            mappings_store=shared_mappings,
        )
        recorded_sessions.append(sess)
        yield sess

    cfg = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        JWT_SECRET_KEY="bp2-isolated-custom-jwt-secret-key-2026-ordura-catalog-test!",
        CORS_ORIGINS=["http://localhost:5173"],
    )
    isolated_app = create_application(cfg)
    isolated_app.dependency_overrides[get_db] = _fake_get_db

    tok_admin = create_access_token(admin_a_uid, tid_a, "RESTAURANT_ADMIN", "admin.a@ordura.example", settings_obj=cfg)
    tok_sup = create_access_token(sup_a_uid, tid_a, "BRANCH_SUPERVISOR", "sup.a@ordura.example", settings_obj=cfg)
    tok_sa = create_access_token(sa_uid, None, "PLATFORM_SUPER_ADMIN", "sa@ordura.example", settings_obj=cfg)

    try:
        async with AsyncClient(transport=ASGITransport(app=isolated_app), base_url="http://testserver") as client:
            # 1. /unmapped-items MUST NOT exist (OAD-07 A1)
            r_unmapped = await client.get("/api/v1/catalog/unmapped-items", headers={"Authorization": f"Bearer {tok_admin}"})
            assert r_unmapped.status_code == 404

            # 2. Unauthenticated -> 401 before DB session
            s_before = len(recorded_sessions)
            assert (await client.get("/api/v1/catalog/stores")).status_code == 401
            assert (await client.get("/api/v1/catalog/mappings")).status_code == 401
            assert (await client.post("/api/v1/catalog/mappings", json={})).status_code == 401
            assert (await client.patch(f"/api/v1/catalog/mappings/{uuid.uuid4()}", json={"is_active": False})).status_code == 401
            assert len(recorded_sessions) == s_before

            # 3. PLATFORM_SUPER_ADMIN -> 403 on all 4 endpoints with RLS cleared
            for verb, path, body in (
                ("GET", "/api/v1/catalog/stores", None),
                ("GET", "/api/v1/catalog/mappings", None),
                ("POST", "/api/v1/catalog/mappings", {"integration_id": str(i_a.id), "external_store_id": "ST-A1", "menu_item_id": str(mi_1.id), "match_method": "EXTERNAL_ID", "external_item_id": "001"}),
                ("PATCH", f"/api/v1/catalog/mappings/{uuid.uuid4()}", {"is_active": False}),
            ):
                r_sa = await client.request(verb, path, json=body, headers={"Authorization": f"Bearer {tok_sa}"})
                assert r_sa.status_code == 403
                assert recorded_sessions[-1].current_settings.get(SETTING_PLATFORM_ADMIN) == "false"
                assert recorded_sessions[-1].current_settings.get(SETTING_TENANT_ID) == ""

            # 4. RESTAURANT_ADMIN lists stores -> sees both ST-A1 and ST-A2 with ZERO secrets
            r_stores = await client.get("/api/v1/catalog/stores", headers={"Authorization": f"Bearer {tok_admin}"})
            assert r_stores.status_code == 200
            stores_json = r_stores.json()
            assert len(stores_json) == 2
            for st in stores_json:
                assert set(st.keys()) == set(TrustedStoreDTO.model_fields.keys())
                assert set(st.keys()).isdisjoint(FORBIDDEN_SECRET_DTO_KEYS)
            for sentinel in ("SENTINEL_ADAPTER_NEVER_LEAK", "SENTINEL_DEV_SECRET_NEVER_LEAK", str(tid_a), str(tid_b)):
                assert sentinel not in r_stores.text

            # 5. Create mappings on ST-A1 (Branch 1) and ST-A2 (Branch 2)
            r_c1 = await client.post(
                "/api/v1/catalog/mappings",
                json={
                    "integration_id": str(i_a.id),
                    "external_store_id": "ST-A1",
                    "menu_item_id": str(mi_1.id),
                    "match_method": "EXTERNAL_ID",
                    "external_item_id": "0042-AbC",
                },
                headers={"Authorization": f"Bearer {tok_admin}"},
            )
            assert r_c1.status_code == 201
            m1 = r_c1.json()
            assert set(m1.keys()) == set(PartnerMappingDTO.model_fields.keys())
            assert m1["external_item_id"] == "0042-AbC"
            assert "SENTINEL_" not in r_c1.text and str(tid_a) not in r_c1.text

            r_c2 = await client.post(
                "/api/v1/catalog/mappings",
                json={
                    "integration_id": str(i_a.id),
                    "external_store_id": "ST-A2",
                    "menu_item_id": str(mi_2.id),
                    "match_method": "NORMALIZED_NAME",
                    "raw_item_name": "  شاورما   دجاج  ",
                },
                headers={"Authorization": f"Bearer {tok_admin}"},
            )
            assert r_c2.status_code == 201
            assert r_c2.json()["normalized_name_key"] == "شاورما دجاج"

            # Verify all GET /stores and GET /mappings query filters + pagination
            r_st_f = await client.get(
                f"/api/v1/catalog/stores?integration_id={i_a.id}&branch_id={b_a1.id}&is_active=true",
                headers={"Authorization": f"Bearer {tok_admin}"},
            )
            assert r_st_f.status_code == 200
            assert [s["external_store_id"] for s in r_st_f.json()] == ["ST-A1"]

            r_map_f = await client.get(
                f"/api/v1/catalog/mappings?integration_id={i_a.id}&external_store_id=ST-A2"
                f"&menu_item_id={mi_2.id}&match_method=NORMALIZED_NAME&is_active=true&page=1&page_size=1",
                headers={"Authorization": f"Bearer {tok_admin}"},
            )
            assert r_map_f.status_code == 200
            assert r_map_f.json()["total"] == 1
            assert r_map_f.json()["total_pages"] == 1
            assert r_map_f.json()["items"][0]["id"] == r_c2.json()["id"]

            r_map_page2 = await client.get(
                "/api/v1/catalog/mappings?page=2&page_size=1",
                headers={"Authorization": f"Bearer {tok_admin}"},
            )
            assert r_map_page2.status_code == 200
            assert r_map_page2.json()["total"] == 2
            assert r_map_page2.json()["total_pages"] == 2
            assert len(r_map_page2.json()["items"]) == 1

            r_map_oob = await client.get(
                "/api/v1/catalog/mappings?page=5&page_size=1",
                headers={"Authorization": f"Bearer {tok_admin}"},
            )
            assert r_map_oob.status_code == 200
            assert r_map_oob.json()["items"] == []
            assert r_map_oob.json()["total"] == 2

            # 6. BRANCH_SUPERVISOR: sees Branch 1 only; 403 on Branch 2 filter & POST/PATCH
            r_sup_stores = await client.get("/api/v1/catalog/stores", headers={"Authorization": f"Bearer {tok_sup}"})
            assert r_sup_stores.status_code == 200
            assert [s["external_store_id"] for s in r_sup_stores.json()] == ["ST-A1"]

            r_sup_maps = await client.get("/api/v1/catalog/mappings", headers={"Authorization": f"Bearer {tok_sup}"})
            assert r_sup_maps.status_code == 200
            assert r_sup_maps.json()["total"] == 1
            assert r_sup_maps.json()["items"][0]["id"] == m1["id"]

            assert (await client.get(f"/api/v1/catalog/stores?branch_id={b_a2.id}", headers={"Authorization": f"Bearer {tok_sup}"})).status_code == 403
            assert (await client.get(f"/api/v1/catalog/mappings?branch_id={b_a2.id}", headers={"Authorization": f"Bearer {tok_sup}"})).status_code == 403
            assert (await client.get(f"/api/v1/catalog/mappings?branch_id={uuid.uuid4()}", headers={"Authorization": f"Bearer {tok_sup}"})).status_code == 403

            r_sup_post = await client.post(
                "/api/v1/catalog/mappings",
                json={"integration_id": str(i_a.id), "external_store_id": "ST-A1", "menu_item_id": str(mi_1.id), "match_method": "EXTERNAL_ID", "external_item_id": "SUP-1"},
                headers={"Authorization": f"Bearer {tok_sup}"},
            )
            assert r_sup_post.status_code == 403
            assert recorded_sessions[-1].current_settings.get(SETTING_TENANT_ID) == ""

            r_sup_patch = await client.patch(
                f"/api/v1/catalog/mappings/{m1['id']}",
                json={"is_active": False},
                headers={"Authorization": f"Bearer {tok_sup}"},
            )
            assert r_sup_patch.status_code == 403
            assert recorded_sessions[-1].current_settings.get(SETTING_TENANT_ID) == ""

            # 7. Option A HTTP lifecycle + parent ineligibility + 422 + 405
            # Deactivate -> 200
            assert (await client.patch(f"/api/v1/catalog/mappings/{m1['id']}", json={"is_active": False}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 200
            # Duplicate create on inactive row -> 409
            assert (
                await client.post(
                    "/api/v1/catalog/mappings",
                    json={"integration_id": str(i_a.id), "external_store_id": "ST-A1", "menu_item_id": str(mi_2.id), "match_method": "EXTERNAL_ID", "external_item_id": "0042-AbC"},
                    headers={"Authorization": f"Bearer {tok_admin}"},
                )
            ).status_code == 409
            # In-place remap + reactivate -> 200
            r_remap = await client.patch(
                f"/api/v1/catalog/mappings/{m1['id']}",
                json={"menu_item_id": str(mi_2.id), "is_active": True},
                headers={"Authorization": f"Bearer {tok_admin}"},
            )
            assert r_remap.status_code == 200
            assert r_remap.json()["menu_item_id"] == str(mi_2.id)
            assert r_remap.json()["is_active"] is True

            # Disable store s_a1 (m1 currently has menu_item_id == mi_2.id, is_active == True):
            s_a1.is_active = False
            # 1) Same current menu_item_id alone -> 200 OK (no actual remap)
            r_same_store_off = await client.patch(
                f"/api/v1/catalog/mappings/{m1['id']}",
                json={"menu_item_id": str(mi_2.id)},
                headers={"Authorization": f"Bearer {tok_admin}"},
            )
            assert r_same_store_off.status_code == 200
            assert r_same_store_off.json()["menu_item_id"] == str(mi_2.id)
            assert r_same_store_off.json()["is_active"] is True
            # 2) Different menu_item_id alone or paired with is_active=False -> 409
            assert (await client.patch(f"/api/v1/catalog/mappings/{m1['id']}", json={"menu_item_id": str(mi_1.id)}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 409
            assert (await client.patch(f"/api/v1/catalog/mappings/{m1['id']}", json={"menu_item_id": str(mi_1.id), "is_active": False}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 409
            # 3) Same current menu_item_id + is_active=False -> 200 OK (deactivation-only!)
            r_same_deact_store_off = await client.patch(
                f"/api/v1/catalog/mappings/{m1['id']}",
                json={"menu_item_id": str(mi_2.id), "is_active": False},
                headers={"Authorization": f"Bearer {tok_admin}"},
            )
            assert r_same_deact_store_off.status_code == 200
            assert r_same_deact_store_off.json()["is_active"] is False
            assert r_same_deact_store_off.json()["menu_item_id"] == str(mi_2.id)
            # 4) Deactivation alone -> 200 OK; reactivation (alone or with same menu_item_id) -> 409
            assert (await client.patch(f"/api/v1/catalog/mappings/{m1['id']}", json={"is_active": False}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 200
            assert (await client.patch(f"/api/v1/catalog/mappings/{m1['id']}", json={"is_active": True}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 409
            assert (await client.patch(f"/api/v1/catalog/mappings/{m1['id']}", json={"menu_item_id": str(mi_2.id), "is_active": True}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 409

            # Re-enable store, reactivate m1, then disable parent branch b_a1:
            s_a1.is_active = True
            assert (await client.patch(f"/api/v1/catalog/mappings/{m1['id']}", json={"is_active": True}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 200
            b_a1.is_active = False
            assert (await client.patch(f"/api/v1/catalog/mappings/{m1['id']}", json={"menu_item_id": str(mi_2.id)}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 200
            assert (await client.patch(f"/api/v1/catalog/mappings/{m1['id']}", json={"menu_item_id": str(mi_1.id)}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 409
            assert (await client.patch(f"/api/v1/catalog/mappings/{m1['id']}", json={"menu_item_id": str(mi_1.id), "is_active": False}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 409
            r_same_deact_branch_off = await client.patch(
                f"/api/v1/catalog/mappings/{m1['id']}",
                json={"menu_item_id": str(mi_2.id), "is_active": False},
                headers={"Authorization": f"Bearer {tok_admin}"},
            )
            assert r_same_deact_branch_off.status_code == 200
            assert r_same_deact_branch_off.json()["is_active"] is False
            assert (await client.patch(f"/api/v1/catalog/mappings/{m1['id']}", json={"is_active": True}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 409
            assert (await client.patch(f"/api/v1/catalog/mappings/{m1['id']}", json={"menu_item_id": str(mi_2.id), "is_active": True}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 409
            b_a1.is_active = True

            # Attempt modifying immutable scope field -> 422
            assert (await client.patch(f"/api/v1/catalog/mappings/{m1['id']}", json={"external_store_id": "ST-A2"}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 422
            # DELETE / PUT rejected with 405
            assert (await client.delete(f"/api/v1/catalog/mappings/{m1['id']}", headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 405
            assert (await client.put(f"/api/v1/catalog/mappings/{m1['id']}", json={"is_active": False}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 405
            assert (await client.post("/api/v1/catalog/stores", json={}, headers={"Authorization": f"Bearer {tok_admin}"})).status_code == 405
    finally:
        isolated_app.dependency_overrides.clear()

    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 5. OpenAPI / Inventory Parity (`19`/`21`), No `/unmapped-items`, AST & Frozen Baselines
# =============================================================================


@pytest.mark.structural
def test_bp2_e_openapi_inventory_parity_no_unmapped_items_ast_purity_and_frozen_assets_offline():
    """
    Verifies P3-BP-2 OpenAPI parity, exclusion of `/unmapped-items` (`OAD-07 A1`),
    `OrderItemDTO` preservation (`OAD-05`), AST purity, 20 frozen baselines + plan `v1.0.3`,
    and exact `tests/conftest.py` registration.
    """
    assert app_engine_proxy.is_initialized is False

    assert validate_inventory_parity(app, doc_path=DEFAULT_API_CONTRACT_PATH) == []
    assert check_api_inventory_main(["--doc-path", str(DEFAULT_API_CONTRACT_PATH)]) == 0

    snapshot = extract_registered_routes(app)
    assert len(snapshot.operational_routes) == 2
    assert len(snapshot.functional_routes) == 84
    assert snapshot.openapi_total == 86
    assert len(snapshot.docs_utility_routes) == 4

    schema = app.openapi()
    paths = schema["paths"]
    components = schema["components"]["schemas"]

    # Exact catalog paths (ZERO /unmapped-items, ZERO DELETE, ZERO PUT on legacy items)
    catalog_paths = {p: set(paths[p].keys()) for p in paths if p.startswith("/api/v1/catalog")}
    assert catalog_paths == {
        "/api/v1/catalog/items": {"get", "post"},
        "/api/v1/catalog/items/{menu_item_id}": {"get", "patch"},
        "/api/v1/catalog/stores": {"get"},
        "/api/v1/catalog/mappings": {"get", "post"},
        "/api/v1/catalog/mappings/{mapping_id}": {"patch"},
        "/api/v1/catalog/mapping-health": {"get"},
        "/api/v1/catalog/unlinked-order-items": {"get"},
        "/api/v1/catalog/categories": {"get", "post"},
        "/api/v1/catalog/categories/{category_id}": {"patch"},
        "/api/v1/catalog/pricing": {"get"},
        "/api/v1/catalog/items/{menu_item_id}/pricing": {"get", "patch"},
        "/api/v1/catalog/items/{menu_item_id}/availability": {"patch"},
        "/api/v1/catalog/items/{menu_item_id}/partner-prices/{integration_id}": {"put"},
        "/api/v1/catalog/items/{menu_item_id}/apply-price/preview": {"post"},
        "/api/v1/catalog/items/{menu_item_id}/apply-price": {"post"},
        "/api/v1/catalog/audit-events": {"get"},
        "/api/v1/catalog/sync/events": {"get"},
        "/api/v1/catalog/sync/states": {"get"},
        "/api/v1/catalog/sync/circuit-breakers": {"get"},
        "/api/v1/catalog/sync/events/{event_id}/retry": {"post"},
        "/api/v1/catalog/sync/resync-item/{menu_item_id}": {"post"},
        "/api/v1/catalog/sync/reconcile": {"post"},
        "/api/v1/catalog/sync/reconcile/runs": {"get"},
    }
    assert "/api/v1/catalog/unmapped-items" not in paths

    # Zero client-supplied tenant_id or leaked `request` query params
    for p, methods in paths.items():
        if p.startswith("/api/v1/catalog"):
            for m, spec in methods.items():
                pnames = {pr["name"] for pr in spec.get("parameters", [])}
                assert "tenant_id" not in pnames
                assert "request" not in pnames

    # OpenAPI schema checks for TrustedStoreDTO, PartnerMappingDTO, Create & Update requests
    assert set(components["TrustedStoreDTO"]["properties"].keys()).isdisjoint(FORBIDDEN_SECRET_DTO_KEYS)
    assert set(components["PartnerMappingDTO"]["properties"].keys()).isdisjoint(FORBIDDEN_SECRET_DTO_KEYS)
    assert components["PartnerMappingCreateRequest"].get("additionalProperties") is False
    assert "normalized_name_key" not in components["PartnerMappingCreateRequest"]["properties"]

    pm_upd = components["PartnerMappingUpdateRequest"]
    assert pm_upd.get("required", []) == []
    assert pm_upd.get("additionalProperties") is False
    assert set(pm_upd["properties"].keys()) == {"menu_item_id", "is_active"}
    assert pm_upd["properties"]["menu_item_id"].get("type") == "string"
    assert "anyOf" not in pm_upd["properties"]["menu_item_id"]
    assert "default" not in pm_upd["properties"]["menu_item_id"]
    assert pm_upd["properties"]["is_active"].get("type") == "boolean"
    assert "anyOf" not in pm_upd["properties"]["is_active"]
    assert "default" not in pm_upd["properties"]["is_active"]

    # OAD-05: OrderItemDTO remains completely untouched
    assert "menu_item_id" not in OrderItemDTO.model_fields
    assert "menu_item_id" not in components["OrderItemDTO"]["properties"]

    # AST purity & layering across P3-BP-2 production modules
    forbidden_sql_re = re.compile(r"\bSET\s+(?:LOCAL\s+|SESSION\s+)?ROLE\b", re.IGNORECASE)
    bp2_prod_files = (
        REPO_ROOT / "backend" / "app" / "schemas" / "catalog.py",
        REPO_ROOT / "backend" / "app" / "services" / "partner_mapping_service.py",
        REPO_ROOT / "backend" / "app" / "api" / "v1" / "catalog.py",
    )
    for prod_path in bp2_prod_files:
        src = prod_path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(prod_path))
        assert [n for n in ast.walk(tree) if isinstance(n, ast.Assert)] == [], (
            f"Forbidden bare assert in {prod_path}"
        )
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
        if rel == "backend/app/services/partner_mapping_service.py":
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
            assert not any(
                isinstance(n, ast.ImportFrom)
                and n.module == "sqlalchemy"
                and any(alias.name == "delete" for alias in n.names)
                for n in ast.walk(tree)
            )
        elif rel == "backend/app/api/v1/catalog.py":
            assert "BackgroundTasks" not in src
            for forbidden in ("backend.app.adapters", "backend.app.workers", "backend.app.services.intake_service", "backend.app.services.order_management_service"):
                assert not any(m == forbidden or m.startswith(f"{forbidden}.") for m in imports)

    # All 20 permanently frozen baselines + approved plan v1.0.3 unchanged
    for rel_path, expected_sha in FROZEN_FILES_SHA256.items():
        full_path = REPO_ROOT / rel_path
        assert full_path.is_file()
        assert _sha256_upper(full_path) == expected_sha, f"Frozen baseline modified: {rel_path}"
    assert _sha256_upper(REPO_ROOT / APPROVED_PLAN_PATH) == APPROVED_PLAN_SHA256

    # Exact F-14 registration in tests/conftest.py
    bp2_rel = "tests/test_phase3_bp2_stores_and_mappings.py"
    assert bp2_rel in EXPLICIT_OFFLINE_TESTS_BY_PATH
    assert EXPLICIT_OFFLINE_TESTS_BY_PATH[bp2_rel] == frozenset(
        {
            "test_bp2_a_schemas_option_a_oad01_coupling_and_patch_openapi_nullability",
            "test_bp2_b_trusted_stores_and_mappings_rls_branch_isolation_and_anti_oracle_offline",
            "test_bp2_c_option_a_lifecycle_parent_eligibility_sql_grants_and_unique_classification_offline",
            "test_bp2_d_http_asgi_rbac_branch_oracle_option_a_and_zero_secrets_offline",
            "test_bp2_e_openapi_inventory_parity_no_unmapped_items_ast_purity_and_frozen_assets_offline",
        }
    )
    assert app_engine_proxy.is_initialized is False
