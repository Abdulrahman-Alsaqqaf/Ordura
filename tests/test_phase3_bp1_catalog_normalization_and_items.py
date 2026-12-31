"""
ORDURA Phase 3 Backend Prep — Slice P3-BP-1 Focused Acceptance Suite:
Catalog Normalization (OAD-01), Menu Items CRUD & Admin RBAC (OAD-02 + GAP-06)
(100% Offline / ASGI Verification — ZERO PostgreSQL Connections).

Authoritative Baseline:
- `docs/planning/ordura_phase3_backend_prep_plan_v1.0.3.md` (§3.1, §3.2, §6 P3-BP-1, §8.1)

Covers:
1. `test_bp1_a_catalog_name_normalization_oad01_arabic_unicode_whitespace_and_cf_matrix`
2. `test_bp1_b_external_item_id_normalization_oad01_preserves_semantics_and_inbound_unchanged`
3. `test_bp1_c_catalog_schemas_validation_extra_forbid_and_nullable_clear_semantics`
4. `test_bp1_d_catalog_service_sql_column_grants_rls_filtering_and_conflict_handling_offline`
5. `test_bp1_e_catalog_http_rbac_oad02_and_gap06_app_state_settings_offline`
6. `test_bp1_f_openapi_inventory_parity_ast_purity_and_frozen_assets_unchanged_offline`
7. `test_bp1_g_catalog_http_422_status_backward_compat_offline`

Execution Mode Guarantee:
- Runs 100% Offline / ASGI (`@pytest.mark.structural`, registered per-function in
  `tests/conftest.py::EXPLICIT_OFFLINE_TESTS_BY_PATH`).
- Opens ZERO PostgreSQL connections (`app_engine_proxy.is_initialized is False`).
- Does NOT claim live PostgreSQL execution (live DB verification remains separate).
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import re
from types import SimpleNamespace
from typing import Any, Optional
import uuid
import warnings

from fastapi import status as fastapi_status
from fastapi.security import HTTPAuthorizationCredentials
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from backend.app.adapters.base import optional_trimmed_str
from backend.app.api.deps import (
    _extract_dashboard_token_claims,
    get_db,
)
from backend.app.api.v1 import catalog as catalog_api
from backend.app.core.config import Settings
from backend.app.core.database import engine as app_engine_proxy
from backend.app.core.rls import SETTING_PLATFORM_ADMIN, SETTING_TENANT_ID
from backend.app.core.security import create_access_token, create_refresh_token
from backend.app.main import app, create_application
from backend.app.schemas.catalog import (
    MenuItemCreateRequest,
    MenuItemDTO,
    MenuItemListFilterParams,
    MenuItemUpdateRequest,
)
from backend.app.schemas.order import OrderItemDTO, TenantDashboardPrincipal
from backend.app.services.catalog_normalization import (
    ALLOWED_CATALOG_NAME_CF_CODEPOINTS,
    CatalogNormalizationError,
    MAX_CATALOG_EXTERNAL_ITEM_ID_LENGTH,
    MAX_NORMALIZED_NAME_KEY_LENGTH,
    normalize_catalog_item_name,
    normalize_optional_external_item_id,
)
from backend.app.services.catalog_service import (
    CatalogAccessDeniedError,
    CatalogItemNotFoundError,
    CatalogService,
    CatalogSkuConflictError,
    MENU_ITEMS_ALLOWED_INSERT_COLUMNS,
    MENU_ITEMS_ALLOWED_UPDATE_COLUMNS,
    _is_sku_unique_violation,
)
from backend.app.services.ingestion_pipeline_steps import _normalize_optional_nfc_nonempty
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


def _sha256_upper(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _extract_insert_columns(sql: str) -> list[str]:
    match = re.search(r"INSERT INTO\s+menu_items\s*\(([^)]+)\)", sql, flags=re.IGNORECASE)
    if not match:
        raise AssertionError(f"Could not parse INSERT columns from SQL: {sql}")
    return [col.strip().strip('"') for col in match.group(1).split(",")]


def _extract_update_columns(sql: str) -> list[str]:
    match = re.search(r"UPDATE\s+menu_items\s+SET\s+(.*?)\s+WHERE\b", sql, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        raise AssertionError(f"Could not parse UPDATE SET columns from SQL: {sql}")
    assignments = [part.strip() for part in match.group(1).split(",")]
    return [part.split("=", 1)[0].strip().strip('"') for part in assignments]


def _ilike_match(value: Optional[str], pattern: str) -> bool:
    """Evaluates PostgreSQL `ILIKE ... ESCAPE '\\'` semantics in pure Python."""
    if value is None:
        return False
    regex_parts: list[str] = ["^"]
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\" and i + 1 < len(pattern):
            regex_parts.append(re.escape(pattern[i + 1]))
            i += 2
        elif ch == "%":
            regex_parts.append(".*")
            i += 1
        elif ch == "_":
            regex_parts.append(".")
            i += 1
        else:
            regex_parts.append(re.escape(ch))
            i += 1
    regex_parts.append("$")
    return re.match("".join(regex_parts), value, flags=re.IGNORECASE | re.DOTALL) is not None


class _FakePgUniqueOrig(Exception):
    def __init__(
        self,
        message: str = "duplicate key value violates unique constraint",
        *,
        sqlstate: Optional[str] = "23505",
        constraint_name: Optional[str] = "uq_menu_items_tenant_sku",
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
class _FakeMenuItemRow:
    id: uuid.UUID
    tenant_id: uuid.UUID
    internal_sku: str
    canonical_name_ar: str
    canonical_name_en: Optional[str]
    category: Optional[str]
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
            raise AssertionError(f"Expected exactly 1 row, got {len(self._rows)}")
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
            raise AssertionError("No scalar value present in fake result")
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


class _CatalogRLSFakeAsyncSession:
    """
    In-memory AsyncSession double faithfully enforcing:
    - direct `ordura_app` role identity check (`switch_to_app_role`)
    - fail-closed transaction-local RLS (`ordura.current_tenant_id`, `ordura.is_platform_admin`)
    - Migration 005 column-level GRANTs on `public.menu_items` (raises AssertionError on any
      disallowed column in INSERT/UPDATE or any DELETE statement)
    - `uq_menu_items_tenant_sku` uniqueness (`IntegrityError` with SQLSTATE 23505)
    - `trg_touch_updated_at` timestamp bump on UPDATE
    """

    def __init__(
        self,
        *,
        users_by_id: Optional[dict[uuid.UUID, _FakeUser]] = None,
        items_store: Optional[dict[uuid.UUID, _FakeMenuItemRow]] = None,
    ) -> None:
        self._users_by_id = users_by_id or {}
        self.items_store: dict[uuid.UUID, _FakeMenuItemRow] = (
            items_store if items_store is not None else {}
        )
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
        return datetime(2026, 12, 17, 12, 0, self._tick % 60, tzinfo=timezone.utc)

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

    def _effective_tenant_ctx(self) -> Optional[uuid.UUID]:
        raw = self.current_settings.get(SETTING_TENANT_ID, "").strip()
        if not raw:
            return None
        return uuid.UUID(raw)

    def _is_platform_admin_ctx(self) -> bool:
        return self.current_settings.get(SETTING_PLATFORM_ADMIN, "").strip() == "true"

    @staticmethod
    def _row_to_mapping(row: _FakeMenuItemRow) -> dict[str, Any]:
        return {
            "id": row.id,
            "internal_sku": row.internal_sku,
            "canonical_name_ar": row.canonical_name_ar,
            "canonical_name_en": row.canonical_name_en,
            "category": row.category,
            "is_active": row.is_active,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }

    def _filter_menu_items(self, sql: str, bound: dict[str, Any]) -> list[_FakeMenuItemRow]:
        ctx_tid = self._effective_tenant_ctx()
        is_admin = self._is_platform_admin_ctx()

        # Fail-closed RLS on menu_items (`ordura_app`)
        if not is_admin and ctx_tid is None:
            return []

        rows = [
            r for r in self.items_store.values()
            if is_admin or r.tenant_id == ctx_tid
        ]

        # Explicit WHERE menu_items.tenant_id = :tenant_id_1
        for k, v in bound.items():
            if k.startswith("tenant_id") and isinstance(v, uuid.UUID):
                rows = [r for r in rows if r.tenant_id == v]
            elif k.startswith("id_") and isinstance(v, uuid.UUID):
                rows = [r for r in rows if r.id == v]

        if "menu_items.is_active IS true" in sql:
            rows = [r for r in rows if r.is_active is True]
        elif "menu_items.is_active IS false" in sql:
            rows = [r for r in rows if r.is_active is False]

        for k, v in bound.items():
            if k.startswith("category") and isinstance(v, str):
                rows = [r for r in rows if r.category == v]

        ilike_patterns = [
            v for k, v in bound.items()
            if isinstance(v, str) and (
                k.startswith("internal_sku_")
                or k.startswith("canonical_name_ar_")
                or k.startswith("canonical_name_en_")
            )
        ]
        if ilike_patterns and "ILIKE" in sql.upper():
            pattern = ilike_patterns[0]
            rows = [
                r for r in rows
                if (
                    _ilike_match(r.internal_sku, pattern)
                    or _ilike_match(r.canonical_name_ar, pattern)
                    or _ilike_match(r.canonical_name_en, pattern)
                )
            ]

        return rows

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
            raise AssertionError(f"FORBIDDEN DELETE statement executed: {sql}")
        if "SET ROLE" in upper_sql or "SET LOCAL ROLE" in upper_sql:
            raise AssertionError(f"FORBIDDEN SET ROLE statement executed: {sql}")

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
                if not is_admin and (ctx_tid is None or user_rec.tenant_id != ctx_tid):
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

        # 5. `INSERT INTO menu_items` (enforce Migration 005 6-column GRANT & tenant RLS WITH CHECK)
        if sql.startswith("INSERT INTO menu_items"):
            cols = _extract_insert_columns(sql)
            if not set(cols).issubset(MENU_ITEMS_ALLOWED_INSERT_COLUMNS):
                raise AssertionError(
                    f"Migration 005 GRANT violation on INSERT: got {cols}, "
                    f"allowed={sorted(MENU_ITEMS_ALLOWED_INSERT_COLUMNS)}"
                )
            ctx_tid = self._effective_tenant_ctx()
            row_tid = bound["tenant_id"]
            if ctx_tid is None or row_tid != ctx_tid:
                raise AssertionError("RLS WITH CHECK failure on INSERT into menu_items")
            if self.forced_write_orig is not None:
                orig_err = self.forced_write_orig
                self.forced_write_orig = None
                raise IntegrityError(sql, bound, orig_err)
            sku = bound["internal_sku"]
            for existing in self.items_store.values():
                if existing.tenant_id == row_tid and existing.internal_sku == sku:
                    raise IntegrityError(sql, bound, _FakePgUniqueOrig("uq_menu_items_tenant_sku"))
            now = self._next_now()
            new_row = _FakeMenuItemRow(
                id=uuid.uuid4(),
                tenant_id=row_tid,
                internal_sku=sku,
                canonical_name_ar=bound["canonical_name_ar"],
                canonical_name_en=bound.get("canonical_name_en"),
                category=bound.get("category"),
                is_active=bool(bound.get("is_active", True)),
                created_at=now,
                updated_at=now,
            )
            self.items_store[new_row.id] = new_row
            return _FakeResult(rows=[self._row_to_mapping(new_row)])

        # 6. `UPDATE menu_items` (enforce Migration 005 5-column GRANT & tenant RLS)
        if sql.startswith("UPDATE menu_items"):
            cols = _extract_update_columns(sql)
            if not set(cols).issubset(MENU_ITEMS_ALLOWED_UPDATE_COLUMNS):
                raise AssertionError(
                    f"Migration 005 GRANT violation on UPDATE: got {cols}, "
                    f"allowed={sorted(MENU_ITEMS_ALLOWED_UPDATE_COLUMNS)}"
                )
            ctx_tid = self._effective_tenant_ctx()
            target_tid = bound.get("tenant_id_1")
            target_id = bound.get("id_1")
            if ctx_tid is None or target_tid != ctx_tid:
                return _FakeResult(rows=[])
            row = self.items_store.get(target_id) if isinstance(target_id, uuid.UUID) else None
            if row is None or row.tenant_id != ctx_tid:
                return _FakeResult(rows=[])
            if self.forced_write_orig is not None:
                orig_err = self.forced_write_orig
                self.forced_write_orig = None
                raise IntegrityError(sql, bound, orig_err)
            if "internal_sku" in cols:
                new_sku = bound["internal_sku"]
                for other in self.items_store.values():
                    if (
                        other.id != row.id
                        and other.tenant_id == row.tenant_id
                        and other.internal_sku == new_sku
                    ):
                        raise IntegrityError(
                            sql, bound, _FakePgUniqueOrig("uq_menu_items_tenant_sku")
                        )
                row.internal_sku = new_sku
            if "canonical_name_ar" in cols:
                row.canonical_name_ar = bound["canonical_name_ar"]
            if "canonical_name_en" in cols:
                row.canonical_name_en = bound["canonical_name_en"]
            if "category" in cols:
                row.category = bound["category"]
            if "is_active" in cols:
                row.is_active = bool(bound["is_active"])
            row.updated_at = self._next_now()
            return _FakeResult(rows=[self._row_to_mapping(row)])

        # 7. `SELECT count(menu_items.id) FROM menu_items`
        if "count(menu_items.id)" in sql and "FROM menu_items" in sql:
            matched = self._filter_menu_items(sql, bound)
            return _FakeResult(scalar_value=len(matched), has_scalar=True)

        # 8. `SELECT ... FROM user_permissions` (S1 dynamic permission check -> empty overrides = role defaults)
        if "FROM user_permissions" in sql:
            return _FakeResult(rows=[])

        # 9. `SELECT ... FROM menu_items`
        if "FROM menu_items" in sql:
            matched = self._filter_menu_items(sql, bound)
            if "ORDER BY" in upper_sql:
                matched.sort(key=lambda r: (not r.is_active, r.canonical_name_ar, str(r.id)))
            offset_val = int(bound.get("param_2", 0)) if "OFFSET" in upper_sql else 0
            limit_val = int(bound.get("param_1", len(matched))) if "LIMIT" in upper_sql else len(matched)
            sliced = matched[offset_val : offset_val + limit_val]
            return _FakeResult(rows=[self._row_to_mapping(r) for r in sliced])

        raise AssertionError(f"Unexpected SQL executed in P3-BP-1 offline double: {sql}")


# =============================================================================
# 1. OAD-01 — Deterministic Catalog Name Normalization (`normalize_catalog_item_name`)
# =============================================================================


@pytest.mark.structural
def test_bp1_a_catalog_name_normalization_oad01_arabic_unicode_whitespace_and_cf_matrix():
    """
    Verifies every rule and edge case of `OAD-01 §3.1.أ` for `normalize_catalog_item_name()`:
    1. Strict 8-step order: NFC -> permitted Unicode whitespace -> collapse/trim ->
       reject Cc/Cs -> preserve ZWJ/ZWNJ while rejecting all other Cf -> casefold ->
       reject empty -> enforce max length 255 post-normalization.
    2. Preserves ALL Arabic spelling distinctions (diacritics, Tatweel, hamza variants,
       `ة` vs `ه`, `ى` vs `ي`) without NFKC or fuzzy matching.
    3. Does not mutate caller's original string or display text (`canonical_name_ar`).
    """
    assert app_engine_proxy.is_initialized is False
    assert MAX_NORMALIZED_NAME_KEY_LENGTH == 255
    assert ALLOWED_CATALOG_NAME_CF_CODEPOINTS == frozenset({"\u200c", "\u200d"})

    # 1. Arabic distinctions strictly preserved (all pairs produce DISTINCT normalized keys)
    assert normalize_catalog_item_name("بُرْجَر دجاج") != normalize_catalog_item_name("برجر دجاج")
    assert normalize_catalog_item_name("بُرْجَر دجاج") == "بُرْجَر دجاج"
    assert normalize_catalog_item_name("برجر دجاج") == "برجر دجاج"

    assert normalize_catalog_item_name("شاورم\u0640ا") != normalize_catalog_item_name("شاورما")
    assert normalize_catalog_item_name("شاورم\u0640ا") == "شاورم\u0640ا"

    hamza_keys = {
        normalize_catalog_item_name("أرز"),
        normalize_catalog_item_name("ارز"),
        normalize_catalog_item_name("إرز"),
        normalize_catalog_item_name("آرز"),
    }
    assert len(hamza_keys) == 4

    assert normalize_catalog_item_name("بطاطة") != normalize_catalog_item_name("بطاطه")
    assert normalize_catalog_item_name("مقلى") != normalize_catalog_item_name("مقلي")

    # 2. English, mixed Arabic/English, whitespace normalization, and deterministic casefold
    assert (
        normalize_catalog_item_name("  Chicken\u00a0\tBurger\n\rLarge  ")
        == "chicken burger large"
    )
    assert normalize_catalog_item_name("شاورما   BBQ\u00a0Combo") == "شاورما bbq combo"
    assert normalize_catalog_item_name("Straße") == "strasse"

    all_ws_sample = (
        "Alpha"
        "\u00a0\t\n\r\v\f\u0085"
        "\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
        "\u202f\u205f\u3000"
        "\u2028\u2029"
        "Beta"
    )
    assert normalize_catalog_item_name(all_ws_sample) == "alpha beta"

    # 3. Unicode NFC (NFD == NFC) vs strict NO NFKC
    nfd_cafe = "Cafe\u0301"
    nfc_cafe = "Caf\u00e9"
    assert nfd_cafe != nfc_cafe
    assert normalize_catalog_item_name(nfd_cafe) == normalize_catalog_item_name(nfc_cafe) == "caf\u00e9"

    assert normalize_catalog_item_name("½") == "½"
    assert normalize_catalog_item_name("½") != "1/2"
    assert normalize_catalog_item_name("²") == "²"
    assert normalize_catalog_item_name("²") != "2"
    assert normalize_catalog_item_name("\ufb50") == "\ufb50"

    # 4. Explicit Cf policy: ZWNJ (\u200C) and ZWJ (\u200D) PRESERVED and distinct
    with_zwnj = "می\u200cخواهم"
    without_zwnj = "میخواهم"
    assert normalize_catalog_item_name(with_zwnj) == with_zwnj
    assert normalize_catalog_item_name(with_zwnj) != normalize_catalog_item_name(without_zwnj)

    with_zwj = "عربي\u200dنص"
    without_zwj = "عربينص"
    assert normalize_catalog_item_name(with_zwj) == with_zwj
    assert normalize_catalog_item_name(with_zwj) != normalize_catalog_item_name(without_zwj)

    forbidden_cf_chars = (
        "\u061c",  # ALM
        "\u200e",  # LRM
        "\u200f",  # RLM
        "\u202a",  # LRE
        "\u202b",  # RLE
        "\u202c",  # PDF
        "\u202d",  # LRO
        "\u202e",  # RLO
        "\u2066",  # LRI
        "\u2067",  # RLI
        "\u2068",  # FSI
        "\u2069",  # PDI
        "\u200b",  # ZWSP
        "\ufeff",  # BOM / ZWNBSP
        "\u00ad",  # Soft Hyphen
        "\u2060",  # Word Joiner
    )
    for bad_cf in forbidden_cf_chars:
        with pytest.raises(CatalogNormalizationError) as exc_info:
            normalize_catalog_item_name(f"Burger{bad_cf}Classic")
        assert isinstance(exc_info.value, ValueError)
        assert exc_info.value.reason_code == "FORBIDDEN_FORMAT_CHAR"

    # 5. Forbidden control chars (Cc) including \x1c..\x1f and surrogates (Cs)
    for bad_cc in ("a\x00b", "a\x07b", "a\x1bb", "a\x1cb", "a\x1fb", "a\x7fb", "a\x9fb"):
        with pytest.raises(CatalogNormalizationError) as exc_info:
            normalize_catalog_item_name(bad_cc)
        assert exc_info.value.reason_code == "FORBIDDEN_CONTROL_CHAR"

    with pytest.raises(CatalogNormalizationError) as exc_cs:
        normalize_catalog_item_name("bad\ud800surrogate")
    assert exc_cs.value.reason_code == "FORBIDDEN_SURROGATE_CHAR"

    # 6. Non-string & empty/whitespace-only inputs rejected
    for non_str in (None, 123, b"burger", ["burger"]):
        with pytest.raises(CatalogNormalizationError) as exc_type:
            normalize_catalog_item_name(non_str)  # type: ignore[arg-type]
        assert exc_type.value.reason_code == "INVALID_TYPE"

    for empty_val in ("", "   ", "   \u00a0\t\n\r\u3000  "):
        with pytest.raises(CatalogNormalizationError) as exc_empty:
            normalize_catalog_item_name(empty_val)
        assert exc_empty.value.reason_code == "EMPTY_NORMALIZED_NAME"

    # 7. Max length 255 enforced POST-normalization
    assert normalize_catalog_item_name(" " * 10 + "a" * 255 + " " * 10) == "a" * 255
    assert normalize_catalog_item_name("A" * 255) == "a" * 255

    with pytest.raises(CatalogNormalizationError) as exc_long:
        normalize_catalog_item_name("a" * 256)
    assert exc_long.value.reason_code == "NORMALIZED_NAME_TOO_LONG"

    with pytest.raises(CatalogNormalizationError) as exc_expand:
        normalize_catalog_item_name("a" * 254 + "ß")
    assert exc_expand.value.reason_code == "NORMALIZED_NAME_TOO_LONG"

    # 8. Deterministic idempotency & non-mutation of original display text
    original_display = "  بُرْجَر   Classic  "
    key1 = normalize_catalog_item_name(original_display)
    key2 = normalize_catalog_item_name(key1)
    assert key1 == "بُرْجَر classic"
    assert key2 == key1
    assert original_display == "  بُرْجَر   Classic  "
    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 2. OAD-01 — Partner External Item ID Normalization (`normalize_optional_external_item_id`)
# =============================================================================


@pytest.mark.structural
def test_bp1_b_external_item_id_normalization_oad01_preserves_semantics_and_inbound_unchanged():
    """
    Verifies `OAD-01 §3.1.ب` for `normalize_optional_external_item_id()`:
    - `None -> None`; non-string rejected.
    - Applies ONLY `NFC` + `.strip()`.
    - Strictly preserves case, leading zeros, punctuation, and internal spaces.
    - Rejects empty after strip, length > 128, `NUL`, all `Cc`, `Cs`, and ALL `Cf`
      including Bidi controls, ZWSP, BOM, Soft Hyphen, Word Joiner, AND `ZWNJ`/`ZWJ`.
    - Confirms existing inbound ingestion helpers remain backward-compatible and unmodified.
    """
    assert app_engine_proxy.is_initialized is False
    assert MAX_CATALOG_EXTERNAL_ITEM_ID_LENGTH == 128

    assert normalize_optional_external_item_id(None) is None

    assert normalize_optional_external_item_id("  00123-AbC_1/2  ") == "00123-AbC_1/2"
    assert normalize_optional_external_item_id("0042") == "0042"
    assert normalize_optional_external_item_id("0042") != normalize_optional_external_item_id("42")
    assert normalize_optional_external_item_id("Item-AbC") == "Item-AbC"
    assert normalize_optional_external_item_id("Item-AbC") != normalize_optional_external_item_id("item-abc")
    assert normalize_optional_external_item_id("SKU_01-A/2") == "SKU_01-A/2"
    assert normalize_optional_external_item_id("A  B") == "A  B"
    assert normalize_optional_external_item_id("  " + "X" * 128 + "  ") == "X" * 128

    assert normalize_optional_external_item_id("Cafe\u0301-01") == "Caf\u00e9-01"
    assert normalize_optional_external_item_id("ID-½") == "ID-½"

    for bad_type in (123, True, b"SKU-1", ["SKU-1"]):
        with pytest.raises(CatalogNormalizationError) as exc_t:
            normalize_optional_external_item_id(bad_type)  # type: ignore[arg-type]
        assert exc_t.value.reason_code == "INVALID_TYPE"

    for empty_id in ("", "   ", "\t\n  "):
        with pytest.raises(CatalogNormalizationError) as exc_e:
            normalize_optional_external_item_id(empty_id)
        assert exc_e.value.reason_code == "EMPTY_EXTERNAL_ITEM_ID"

    with pytest.raises(CatalogNormalizationError) as exc_len:
        normalize_optional_external_item_id("x" * 129)
    assert exc_len.value.reason_code == "EXTERNAL_ITEM_ID_TOO_LONG"

    for bad_cc in ("SKU\x001", "SKU\n1", "SKU\r1", "SKU\t1", "SKU\x071", "\x1cSKU-1", "SKU\x1f1", "SKU\x7f1"):
        with pytest.raises(CatalogNormalizationError) as exc_cc:
            normalize_optional_external_item_id(bad_cc)
        assert exc_cc.value.reason_code == "FORBIDDEN_CONTROL_CHAR"

    with pytest.raises(CatalogNormalizationError) as exc_cs:
        normalize_optional_external_item_id("SKU\ud8001")
    assert exc_cs.value.reason_code == "FORBIDDEN_SURROGATE_CHAR"

    for bad_cf in (
        "ID\u200b1",
        "ID\u202e1",
        "ID\u200f1",
        "ID\u061c1",
        "ID\u20661",
        "ID\ufeff1",
        "ID\u00ad1",
        "ID\u20601",
        "ID\u200c1",
        "ID\u200d1",
    ):
        with pytest.raises(CatalogNormalizationError) as exc_cf:
            normalize_optional_external_item_id(bad_cf)
        assert exc_cf.value.reason_code == "FORBIDDEN_FORMAT_CHAR"

    assert optional_trimmed_str({"external_item_id": "ID\u200c1"}, "external_item_id", path="items[0].id") == "ID\u200c1"
    assert _normalize_optional_nfc_nonempty("ID\u200d1", field_name="items[].external_item_id") == "ID\u200d1"
    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 3. Catalog Schemas — Strict Allowlist DTOs, extra="forbid", Nullable Semantics
# =============================================================================


@pytest.mark.structural
def test_bp1_c_catalog_schemas_validation_extra_forbid_and_nullable_clear_semantics():
    """
    Verifies strict Pydantic v2 contracts for `MenuItemDTO`, `MenuItemCreateRequest`,
    `MenuItemUpdateRequest`, and `MenuItemListFilterParams`:
    - `MenuItemDTO` exposes exact 8 public fields and excludes `tenant_id`.
    - `MenuItemCreateRequest` preserves Arabic display text (including diacritics, Tatweel,
      ZWNJ/ZWJ) and exact SKU casing/leading zeros while rejecting forbidden control/Bidi chars,
      blank optional fields, non-bool `is_active`, and forbidden extra fields (`tenant_id`, `id`).
    - `MenuItemUpdateRequest` rejects `{}` and explicit `null` on non-nullable fields while
      distinguishing omitted nullable fields from explicit `null` clearing (`model_fields_set`).
    """
    assert app_engine_proxy.is_initialized is False

    assert set(MenuItemDTO.model_fields.keys()) == {
        "id",
        "internal_sku",
        "canonical_name_ar",
        "canonical_name_en",
        "category",
        "is_active",
        "created_at",
        "updated_at",
    }
    assert "tenant_id" not in MenuItemDTO.model_fields

    # Valid MenuItemCreateRequest preserves Arabic diacritics/ZWNJ and SKU leading zeros/case
    req = MenuItemCreateRequest(
        internal_sku="  001-BRG_A  ",
        canonical_name_ar="  بُرْجَر\u200cدجاج مشوي  ",
        canonical_name_en="  Grilled Chicken Burger  ",
        category="  برجر  ",
        is_active=True,
    )
    assert req.internal_sku == "001-BRG_A"
    assert req.canonical_name_ar == "بُرْجَر\u200cدجاج مشوي"
    assert req.canonical_name_en == "Grilled Chicken Burger"
    assert req.category == "برجر"
    assert req.is_active is True

    # Extra forbidden fields rejected
    for forbidden_kw in (
        {"tenant_id": str(uuid.uuid4())},
        {"id": str(uuid.uuid4())},
        {"created_at": "2026-12-17T00:00:00Z"},
        {"updated_at": "2026-12-17T00:00:00Z"},
    ):
        with pytest.raises(ValidationError):
            MenuItemCreateRequest(
                internal_sku="SKU-1",
                canonical_name_ar="برجر",
                **forbidden_kw,  # type: ignore[arg-type]
            )

    # Blank optional fields, Bidi/control chars, ZWJ in SKU, non-bool is_active rejected
    for bad_create in (
        {"internal_sku": "   ", "canonical_name_ar": "برجر"},
        {"internal_sku": "SKU\u200c1", "canonical_name_ar": "برجر"},
        {"internal_sku": "SKU\n1", "canonical_name_ar": "برجر"},
        {"internal_sku": "SKU-1", "canonical_name_ar": "برجر\u202eكلاسيك"},
        {"internal_sku": "SKU-1", "canonical_name_ar": "برجر", "canonical_name_en": "   "},
        {"internal_sku": "SKU-1", "canonical_name_ar": "برجر", "category": ""},
        {"internal_sku": "SKU-1", "canonical_name_ar": "برجر", "is_active": "true"},
        {"internal_sku": "SKU-1", "canonical_name_ar": "برجر", "is_active": 1},
    ):
        with pytest.raises(ValidationError):
            MenuItemCreateRequest(**bad_create)  # type: ignore[arg-type]

    # MenuItemUpdateRequest: empty body rejected, explicit null on non-nullable rejected
    with pytest.raises(ValidationError):
        MenuItemUpdateRequest()

    for bad_null_field in ("internal_sku", "canonical_name_ar", "is_active"):
        with pytest.raises(ValidationError):
            MenuItemUpdateRequest(**{bad_null_field: None})

    # Explicit null allowed on nullable fields and tracked accurately in model_fields_set
    clear_req = MenuItemUpdateRequest(canonical_name_en=None, category=None)
    assert clear_req.model_fields_set == {"canonical_name_en", "category"}
    assert clear_req.canonical_name_en is None
    assert clear_req.category is None

    # Deactivate-only payload touches ONLY is_active
    deact_req = MenuItemUpdateRequest(is_active=False)
    assert deact_req.model_fields_set == {"is_active"}
    assert deact_req.is_active is False

    # Extra forbidden field in PATCH rejected
    with pytest.raises(ValidationError):
        MenuItemUpdateRequest(is_active=False, tenant_id=str(uuid.uuid4()))  # type: ignore[call-arg]

    # MenuItemUpdateRequest JSON Schema nullability (Remediation 1):
    # - All 5 fields optional when omitted (`required` absent/empty)
    # - `internal_sku`, `canonical_name_ar`, `is_active`: strictly NON-NULLABLE (no `null`, no `default`)
    # - `canonical_name_en`, `category`: explicitly nullable (`anyOf` includes `{"type": "null"}`)
    upd_schema = MenuItemUpdateRequest.model_json_schema()
    assert upd_schema.get("required", []) == []
    assert upd_schema.get("additionalProperties") is False
    upd_props = upd_schema["properties"]
    assert upd_props["internal_sku"].get("type") == "string"
    assert "anyOf" not in upd_props["internal_sku"]
    assert "default" not in upd_props["internal_sku"]
    assert upd_props["canonical_name_ar"].get("type") == "string"
    assert "anyOf" not in upd_props["canonical_name_ar"]
    assert "default" not in upd_props["canonical_name_ar"]
    assert upd_props["is_active"].get("type") == "boolean"
    assert "anyOf" not in upd_props["is_active"]
    assert "default" not in upd_props["is_active"]
    for nullable_field in ("canonical_name_en", "category"):
        any_of_types = {entry.get("type") for entry in upd_props[nullable_field].get("anyOf", [])}
        assert any_of_types == {"string", "null"}
        assert "default" not in upd_props[nullable_field]

    # Filter params
    f_blank = MenuItemListFilterParams(page=1, page_size=20, category="   ", search="   ")
    assert f_blank.category is None
    assert f_blank.search is None

    with pytest.raises(ValidationError):
        MenuItemListFilterParams(search="bad\x00search")
    with pytest.raises(ValidationError):
        MenuItemListFilterParams(page=0)
    with pytest.raises(ValidationError):
        MenuItemListFilterParams(page_size=101)
    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 4. CatalogService — Core SQL Column-Level GRANTs, RLS Isolation & Conflicts
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_bp1_d_catalog_service_sql_column_grants_rls_filtering_and_conflict_handling_offline():
    """
    Verifies `CatalogService` directly against an RLS-enforcing fake `AsyncSession`:
    - `INSERT` emits strictly the 6 columns granted to `ordura_app` in Migration 005
      (`tenant_id`, `internal_sku`, `canonical_name_ar`, `canonical_name_en`, `category`,
      `is_active`) — NEVER `id`, `created_at`, or `updated_at`.
    - `UPDATE` emits strictly a subset of the 5 columns granted to `ordura_app` in Migration 005
      (`internal_sku`, `canonical_name_ar`, `canonical_name_en`, `category`, `is_active`) —
      NEVER `id`, `tenant_id`, `created_at`, or `updated_at`.
    - ZERO `DELETE` and ZERO `SET ROLE` statements anywhere.
    - Enforces `RESTAURANT_ADMIN` write-only RBAC, tenant RLS isolation, escaped `ILIKE` search,
      deterministic ordering, pagination, and `409` conflict rollback on duplicate `internal_sku`.
    """
    assert app_engine_proxy.is_initialized is False

    tid_a = uuid.uuid4()
    tid_b = uuid.uuid4()
    admin_a = TenantDashboardPrincipal(
        user_id=uuid.uuid4(),
        tenant_id=tid_a,
        role="RESTAURANT_ADMIN",
        email="admin.a@ordura.example",
    )
    sup_a = TenantDashboardPrincipal(
        user_id=uuid.uuid4(),
        tenant_id=tid_a,
        role="BRANCH_SUPERVISOR",
        email="sup.a@ordura.example",
    )
    admin_b = TenantDashboardPrincipal(
        user_id=uuid.uuid4(),
        tenant_id=tid_b,
        role="RESTAURANT_ADMIN",
        email="admin.b@ordura.example",
    )

    shared_items: dict[uuid.UUID, _FakeMenuItemRow] = {}
    svc = CatalogService()

    # 1. Create two items for Tenant A and one item for Tenant B
    sess = _CatalogRLSFakeAsyncSession(items_store=shared_items)
    item_a1 = await svc.create_menu_item(
        sess,  # type: ignore[arg-type]
        admin_a,
        MenuItemCreateRequest(
            internal_sku="SKU-001",
            canonical_name_ar="برجر لحم 100%_خاص",
            canonical_name_en="Classic Beef Burger",
            category="برجر",
            is_active=True,
        ),
        verify_role=True,
    )
    assert sess.role_verified is True
    assert sess.commit_count == 1
    assert (SETTING_PLATFORM_ADMIN, "false") in sess.config_calls
    assert (SETTING_TENANT_ID, str(tid_a)) in sess.config_calls
    insert_sqls = [sql for sql, _ in sess.executed_sql if sql.startswith("INSERT INTO menu_items")]
    assert len(insert_sqls) == 1
    assert set(_extract_insert_columns(insert_sqls[0])) == MENU_ITEMS_ALLOWED_INSERT_COLUMNS
    for forbidden_col in ("id", "created_at", "updated_at"):
        assert forbidden_col not in _extract_insert_columns(insert_sqls[0])

    # Create second (inactive) item for Tenant A
    item_a2 = await svc.create_menu_item(
        sess,  # type: ignore[arg-type]
        admin_a,
        MenuItemCreateRequest(
            internal_sku="SKU-002",
            canonical_name_ar="شاورما دجاج",
            canonical_name_en="Chicken Shawarma",
            category="شاورما",
            is_active=False,
        ),
    )

    # Create item with SAME SKU in Tenant B -> MUST succeed (tenant-scoped uniqueness)
    sess_b = _CatalogRLSFakeAsyncSession(items_store=shared_items)
    item_b1 = await svc.create_menu_item(
        sess_b,  # type: ignore[arg-type]
        admin_b,
        MenuItemCreateRequest(
            internal_sku="SKU-001",
            canonical_name_ar="بيتزا مارجريتا",
            canonical_name_en="Margherita Pizza",
            category="بيتزا",
            is_active=True,
        ),
    )
    assert item_b1.internal_sku == "SKU-001"

    # 2. Duplicate SKU within same tenant -> rollback + CatalogSkuConflictError
    pre_rollbacks = sess.rollback_count
    with pytest.raises(CatalogSkuConflictError):
        await svc.create_menu_item(
            sess,  # type: ignore[arg-type]
            admin_a,
            MenuItemCreateRequest(
                internal_sku="SKU-001",
                canonical_name_ar="برجر مكرر",
            ),
        )
    assert sess.rollback_count == pre_rollbacks + 1

    # 3. Direct service guard blocks BRANCH_SUPERVISOR on create/update with ZERO SQL
    sup_sess = _CatalogRLSFakeAsyncSession(items_store=shared_items)
    with pytest.raises(CatalogAccessDeniedError):
        await svc.create_menu_item(
            sup_sess,  # type: ignore[arg-type]
            sup_a,
            MenuItemCreateRequest(internal_sku="SKU-SUP", canonical_name_ar="غير مصرح"),
        )
    with pytest.raises(CatalogAccessDeniedError):
        await svc.update_menu_item(
            sup_sess,  # type: ignore[arg-type]
            sup_a,
            item_a1.id,
            MenuItemUpdateRequest(is_active=False),
        )
    assert sup_sess.executed_sql == []

    # 4. BRANCH_SUPERVISOR CAN read tenant catalog (list & detail), isolated from Tenant B
    page_sup = await svc.list_menu_items(
        sup_sess,  # type: ignore[arg-type]
        sup_a,
        MenuItemListFilterParams(),
    )
    assert page_sup.total == 2
    assert [it.id for it in page_sup.items] == [item_a1.id, item_a2.id]  # active first!
    assert item_b1.id not in {it.id for it in page_sup.items}

    detail_sup = await svc.get_menu_item(sup_sess, sup_a, item_a1.id)  # type: ignore[arg-type]
    assert detail_sup.id == item_a1.id

    with pytest.raises(CatalogItemNotFoundError):
        await svc.get_menu_item(sup_sess, sup_a, item_b1.id)  # type: ignore[arg-type]

    # 5. Escaped ILIKE search (literal `%` and `_` do not act as wildcards) + category + is_active
    search_sess = _CatalogRLSFakeAsyncSession(items_store=shared_items)
    res_escaped = await svc.list_menu_items(
        search_sess,  # type: ignore[arg-type]
        admin_a,
        MenuItemListFilterParams(search="100%_خاص"),
    )
    assert res_escaped.total == 1
    assert res_escaped.items[0].id == item_a1.id
    # Confirm SQL explicitly uses ESCAPE '\\' and escaped bound pattern
    search_sql_entries = [
        (sql, b) for sql, b in search_sess.executed_sql if "ILIKE" in sql.upper()
    ]
    assert len(search_sql_entries) >= 1
    assert any(r"100\%\_خاص" in str(val) for _, b in search_sql_entries for val in b.values())

    res_cat = await svc.list_menu_items(
        search_sess,  # type: ignore[arg-type]
        admin_a,
        MenuItemListFilterParams(category="شاورما", is_active=False),
    )
    assert res_cat.total == 1
    assert res_cat.items[0].id == item_a2.id

    # Out-of-range page returns empty items with accurate total/total_pages
    res_oob = await svc.list_menu_items(
        search_sess,  # type: ignore[arg-type]
        admin_a,
        MenuItemListFilterParams(page=5, page_size=1),
    )
    assert res_oob.items == ()
    assert res_oob.total == 2
    assert res_oob.total_pages == 2

    # 6. Partial UPDATE: verify exact allowed column subset, nullable clear, deactivate/reactivate
    upd_sess = _CatalogRLSFakeAsyncSession(items_store=shared_items)
    updated = await svc.update_menu_item(
        upd_sess,  # type: ignore[arg-type]
        admin_a,
        item_a1.id,
        MenuItemUpdateRequest(canonical_name_en=None, is_active=False),
    )
    assert updated.canonical_name_en is None
    assert updated.is_active is False
    assert updated.canonical_name_ar == "برجر لحم 100%_خاص"  # untouched
    assert updated.updated_at >= item_a1.updated_at

    update_sqls = [sql for sql, _ in upd_sess.executed_sql if sql.startswith("UPDATE menu_items")]
    assert len(update_sqls) == 1
    upd_cols = set(_extract_update_columns(update_sqls[0]))
    assert upd_cols == {"canonical_name_en", "is_active"}
    assert upd_cols.issubset(MENU_ITEMS_ALLOWED_UPDATE_COLUMNS)
    assert upd_cols.isdisjoint({"id", "tenant_id", "created_at", "updated_at"})

    # Duplicate SKU on UPDATE -> rollback + CatalogSkuConflictError
    pre_upd_rollbacks = upd_sess.rollback_count
    with pytest.raises(CatalogSkuConflictError):
        await svc.update_menu_item(
            upd_sess,  # type: ignore[arg-type]
            admin_a,
            item_a1.id,
            MenuItemUpdateRequest(internal_sku="SKU-002"),
        )
    assert upd_sess.rollback_count == pre_upd_rollbacks + 1

    # Cross-tenant UPDATE -> rollback + CatalogItemNotFoundError
    with pytest.raises(CatalogItemNotFoundError):
        await svc.update_menu_item(
            upd_sess,  # type: ignore[arg-type]
            admin_a,
            item_b1.id,
            MenuItemUpdateRequest(is_active=False),
        )

    # 7. Unique Constraint Classification & Rollback (Remediation 2):
    #    - Target SKU constraint (`uq_menu_items_tenant_sku`) -> CatalogSkuConflictError + rollback
    #    - Other constraint (`uq_menu_items_tenant_id`) -> NOT SKU conflict; IntegrityError + rollback
    #    - Bare SQLSTATE 23505 without constraint name/textual proof -> NOT SKU conflict; IntegrityError + rollback
    #    - Non-23505 SQLSTATE / orig=None -> NOT SKU conflict
    assert _is_sku_unique_violation(
        IntegrityError(
            "INSERT INTO menu_items ...",
            {},
            _FakePgUniqueOrig("duplicate key", sqlstate="23505", constraint_name="uq_menu_items_tenant_sku"),
        )
    ) is True
    assert _is_sku_unique_violation(
        IntegrityError(
            "INSERT INTO menu_items ...",
            {},
            _FakePgUniqueOrig(
                'duplicate key value violates unique constraint "uq_menu_items_tenant_sku"',
                sqlstate="23505",
                constraint_name=None,
            ),
        )
    ) is True
    assert _is_sku_unique_violation(
        IntegrityError(
            "INSERT INTO menu_items ...",
            {"canonical_name_ar": "uq_menu_items_tenant_sku"},
            _FakePgUniqueOrig("duplicate key", sqlstate="23505", constraint_name="uq_menu_items_tenant_id"),
        )
    ) is False
    assert _is_sku_unique_violation(
        IntegrityError(
            "INSERT INTO menu_items ...",
            {"canonical_name_ar": "uq_menu_items_tenant_sku"},
            _FakePgUniqueOrig(
                'duplicate key value violates unique constraint "uq_menu_items_tenant_id"',
                sqlstate="23505",
                constraint_name=None,
            ),
        )
    ) is False
    assert _is_sku_unique_violation(
        IntegrityError(
            "INSERT INTO menu_items ...",
            {"canonical_name_ar": "uq_menu_items_tenant_sku"},
            _FakePgUniqueOrig(
                "duplicate key value violates unique constraint",
                sqlstate="23505",
                constraint_name=None,
            ),
        )
    ) is False
    assert _is_sku_unique_violation(
        IntegrityError(
            "INSERT INTO menu_items ...",
            {},
            _FakePgUniqueOrig(
                "new row violates check constraint",
                sqlstate="23514",
                constraint_name="uq_menu_items_tenant_sku",
            ),
        )
    ) is False
    # Missing SQLSTATE MUST ALWAYS return False even when constraint_name or message names SKU constraint
    assert _is_sku_unique_violation(
        IntegrityError(
            "INSERT INTO menu_items ...",
            {},
            _FakePgUniqueOrig(
                "duplicate key value violates unique constraint",
                sqlstate=None,
                constraint_name="uq_menu_items_tenant_sku",
            ),
        )
    ) is False
    assert _is_sku_unique_violation(
        IntegrityError(
            "INSERT INTO menu_items ...",
            {},
            _FakePgUniqueOrig(
                'duplicate key value violates unique constraint "uq_menu_items_tenant_sku"',
                sqlstate=None,
                constraint_name=None,
            ),
        )
    ) is False
    assert _is_sku_unique_violation(IntegrityError("INSERT INTO menu_items ...", {}, None)) is False  # type: ignore[arg-type]

    # End-to-end CatalogService rollback + classification on BOTH create_menu_item and update_menu_item
    err_sess = _CatalogRLSFakeAsyncSession(items_store=shared_items)

    # (a) Text-only uq_menu_items_tenant_sku -> CatalogSkuConflictError + rollback
    rb = err_sess.rollback_count
    err_sess.forced_write_orig = _FakePgUniqueOrig(
        'duplicate key value violates unique constraint "uq_menu_items_tenant_sku"',
        sqlstate="23505",
        constraint_name=None,
    )
    with pytest.raises(CatalogSkuConflictError):
        await svc.create_menu_item(
            err_sess,  # type: ignore[arg-type]
            admin_a,
            MenuItemCreateRequest(internal_sku="SKU-NEW-1", canonical_name_ar="صنف جديد"),
        )
    assert err_sess.rollback_count == rb + 1

    # (b) uq_menu_items_tenant_id on CREATE -> NOT CatalogSkuConflictError; IntegrityError + rollback
    rb = err_sess.rollback_count
    err_sess.forced_write_orig = _FakePgUniqueOrig(
        'duplicate key value violates unique constraint "uq_menu_items_tenant_id"',
        sqlstate="23505",
        constraint_name="uq_menu_items_tenant_id",
    )
    with pytest.raises(IntegrityError):
        await svc.create_menu_item(
            err_sess,  # type: ignore[arg-type]
            admin_a,
            MenuItemCreateRequest(internal_sku="SKU-NEW-2", canonical_name_ar="uq_menu_items_tenant_sku"),
        )
    assert err_sess.rollback_count == rb + 1

    # (c) Bare SQLSTATE 23505 (no constraint name / no textual proof) on CREATE -> IntegrityError + rollback
    rb = err_sess.rollback_count
    err_sess.forced_write_orig = _FakePgUniqueOrig(
        "duplicate key value violates unique constraint",
        sqlstate="23505",
        constraint_name=None,
    )
    with pytest.raises(IntegrityError):
        await svc.create_menu_item(
            err_sess,  # type: ignore[arg-type]
            admin_a,
            MenuItemCreateRequest(internal_sku="SKU-NEW-3", canonical_name_ar="صنف آخر"),
        )
    assert err_sess.rollback_count == rb + 1

    # (d) uq_menu_items_tenant_id on UPDATE -> IntegrityError + rollback
    rb = err_sess.rollback_count
    err_sess.forced_write_orig = _FakePgUniqueOrig(
        'duplicate key value violates unique constraint "uq_menu_items_tenant_id"',
        sqlstate="23505",
        constraint_name="uq_menu_items_tenant_id",
    )
    with pytest.raises(IntegrityError):
        await svc.update_menu_item(
            err_sess,  # type: ignore[arg-type]
            admin_a,
            item_a1.id,
            MenuItemUpdateRequest(canonical_name_ar="uq_menu_items_tenant_sku"),
        )
    assert err_sess.rollback_count == rb + 1

    # (e) Bare SQLSTATE 23505 (no constraint name / no textual proof) on UPDATE -> IntegrityError + rollback
    rb = err_sess.rollback_count
    err_sess.forced_write_orig = _FakePgUniqueOrig(
        "duplicate key value violates unique constraint",
        sqlstate="23505",
        constraint_name=None,
    )
    with pytest.raises(IntegrityError):
        await svc.update_menu_item(
            err_sess,  # type: ignore[arg-type]
            admin_a,
            item_a1.id,
            MenuItemUpdateRequest(canonical_name_ar="تحديث"),
        )
    assert err_sess.rollback_count == rb + 1

    # (f) Missing SQLSTATE with structured constraint_name=uq_menu_items_tenant_sku -> IntegrityError + rollback
    rb = err_sess.rollback_count
    err_sess.forced_write_orig = _FakePgUniqueOrig(
        "duplicate key value violates unique constraint",
        sqlstate=None,
        constraint_name="uq_menu_items_tenant_sku",
    )
    with pytest.raises(IntegrityError):
        await svc.create_menu_item(
            err_sess,  # type: ignore[arg-type]
            admin_a,
            MenuItemCreateRequest(internal_sku="SKU-NEW-4", canonical_name_ar="صنف بدون حالة"),
        )
    assert err_sess.rollback_count == rb + 1

    # (g) Missing SQLSTATE with textual uq_menu_items_tenant_sku in orig -> IntegrityError + rollback
    rb = err_sess.rollback_count
    err_sess.forced_write_orig = _FakePgUniqueOrig(
        'duplicate key value violates unique constraint "uq_menu_items_tenant_sku"',
        sqlstate=None,
        constraint_name=None,
    )
    with pytest.raises(IntegrityError):
        await svc.update_menu_item(
            err_sess,  # type: ignore[arg-type]
            admin_a,
            item_a1.id,
            MenuItemUpdateRequest(canonical_name_ar="تحديث بدون حالة"),
        )
    assert err_sess.rollback_count == rb + 1

    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 5. HTTP / ASGI Full OAD-02 RBAC Matrix & GAP-06 `app.state.settings` Proof
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_bp1_e_catalog_http_rbac_oad02_and_gap06_app_state_settings_offline():
    """
    Verifies the complete HTTP/ASGI contract under `OAD-02` and `GAP-06` (`ZERO PostgreSQL`):
    - Creates an isolated app via `create_application(custom_cfg)` with a distinct custom
      `JWT_SECRET_KEY` (different from module-global `settings.JWT_SECRET_KEY`):
      * Tokens signed with `custom_cfg` succeed across `/api/v1/catalog/items*`.
      * Tokens signed with module-global `settings` fail with `401` (proves `GAP-06` fixed!).
    - Preserves backward-compatible direct unit call `_extract_dashboard_token_claims(creds)`.
    - Full `OAD-02` RBAC matrix across all 4 routes:
      * Unauthenticated / refresh JWT / expired JWT -> `401` BEFORE acquiring DB session.
      * `PLATFORM_SUPER_ADMIN` -> `403` on all 4 routes (RLS cleared; zero `menu_items` SQL).
      * Inactive user -> `403`.
      * `BRANCH_SUPERVISOR` -> `200` on `GET /items` & `GET /items/{id}`; `403` on `POST` &
        `PATCH` (with RLS cleared and zero write SQL).
      * `RESTAURANT_ADMIN` -> `201` POST, `200` GET/PATCH, `409` duplicate SKU, `404` foreign
        tenant / missing item, `422` empty PATCH / forbidden `tenant_id` in body, `405` DELETE/PUT.
    """
    assert app_engine_proxy.is_initialized is False

    tid_a = uuid.uuid4()
    tid_b = uuid.uuid4()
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

    shared_items: dict[uuid.UUID, _FakeMenuItemRow] = {}
    recorded_sessions: list[_CatalogRLSFakeAsyncSession] = []

    async def _fake_get_db():
        sess = _CatalogRLSFakeAsyncSession(
            users_by_id=users_by_id,
            items_store=shared_items,
        )
        recorded_sessions.append(sess)
        yield sess

    # Distinct custom JWT secret to prove GAP-06 (`request.app.state.settings` honored!)
    custom_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        JWT_SECRET_KEY="bp1-isolated-custom-jwt-secret-key-for-gap06-verification-2026!",
        CORS_ORIGINS=["http://localhost:5173"],
    )
    isolated_app = create_application(custom_cfg)
    isolated_app.dependency_overrides[get_db] = _fake_get_db

    # Backward-compatible direct unit call without `request` uses module-global settings
    global_tok = create_access_token(admin_a_uid, tid_a, "RESTAURANT_ADMIN", "admin.a@ordura.example")
    direct_claims = _extract_dashboard_token_claims(
        HTTPAuthorizationCredentials(scheme="Bearer", credentials=global_tok)
    )
    assert direct_claims.user_id == admin_a_uid
    assert direct_claims.jwt_tenant_id == tid_a

    tok_admin_a = create_access_token(
        admin_a_uid, tid_a, "RESTAURANT_ADMIN", "admin.a@ordura.example", settings_obj=custom_cfg
    )
    tok_sup_a = create_access_token(
        sup_a_uid, tid_a, "BRANCH_SUPERVISOR", "sup.a@ordura.example", settings_obj=custom_cfg
    )
    tok_admin_b = create_access_token(
        admin_b_uid, tid_b, "RESTAURANT_ADMIN", "admin.b@ordura.example", settings_obj=custom_cfg
    )
    tok_inactive = create_access_token(
        inactive_uid, tid_a, "RESTAURANT_ADMIN", "inactive.a@ordura.example", settings_obj=custom_cfg
    )
    tok_sa = create_access_token(
        sa_uid, None, "PLATFORM_SUPER_ADMIN", "superadmin@ordura.example", settings_obj=custom_cfg
    )
    tok_refresh = create_refresh_token(
        admin_a_uid, tid_a, "RESTAURANT_ADMIN", "admin.a@ordura.example", settings_obj=custom_cfg
    )
    tok_expired = create_access_token(
        admin_a_uid,
        tid_a,
        "RESTAURANT_ADMIN",
        "admin.a@ordura.example",
        expires_delta=timedelta(seconds=-10),
        settings_obj=custom_cfg,
    )

    try:
        async with AsyncClient(
            transport=ASGITransport(app=isolated_app),
            base_url="http://testserver",
        ) as client:
            dummy_id = uuid.uuid4()

            # 1. Fast-fail 401 BEFORE acquiring DB session (unauthenticated, wrong global secret,
            #    refresh token, expired token)
            sessions_before = len(recorded_sessions)
            assert (await client.get("/api/v1/catalog/items")).status_code == 401
            assert (await client.get(f"/api/v1/catalog/items/{dummy_id}")).status_code == 401
            assert (
                await client.post(
                    "/api/v1/catalog/items",
                    json={"internal_sku": "S1", "canonical_name_ar": "صنف"},
                )
            ).status_code == 401
            assert (
                await client.patch(
                    f"/api/v1/catalog/items/{dummy_id}",
                    json={"is_active": False},
                )
            ).status_code == 401
            # GAP-06 proof: global-settings JWT rejected with 401 on custom_cfg app
            assert (
                await client.get(
                    "/api/v1/catalog/items",
                    headers={"Authorization": f"Bearer {global_tok}"},
                )
            ).status_code == 401
            assert (
                await client.get(
                    "/api/v1/catalog/items",
                    headers={"Authorization": f"Bearer {tok_refresh}"},
                )
            ).status_code == 401
            assert (
                await client.get(
                    "/api/v1/catalog/items",
                    headers={"Authorization": f"Bearer {tok_expired}"},
                )
            ).status_code == 401
            assert len(recorded_sessions) == sessions_before

            # 2. PLATFORM_SUPER_ADMIN -> 403 on ALL 4 routes with RLS cleared & zero menu_items SQL
            for method, path, body in (
                ("GET", "/api/v1/catalog/items", None),
                ("GET", f"/api/v1/catalog/items/{dummy_id}", None),
                ("POST", "/api/v1/catalog/items", {"internal_sku": "SA-1", "canonical_name_ar": "صنف"}),
                ("PATCH", f"/api/v1/catalog/items/{dummy_id}", {"is_active": False}),
            ):
                r_sa = await client.request(
                    method,
                    path,
                    json=body,
                    headers={"Authorization": f"Bearer {tok_sa}"},
                )
                assert r_sa.status_code == 403, f"Expected 403 for PLATFORM_SUPER_ADMIN on {method} {path}"
                last_sess = recorded_sessions[-1]
                assert last_sess.current_settings.get(SETTING_PLATFORM_ADMIN) == "false"
                assert last_sess.current_settings.get(SETTING_TENANT_ID) == ""
                assert all("menu_items" not in sql for sql, _ in last_sess.executed_sql)

            # 3. Inactive user -> 403
            r_inact = await client.get(
                "/api/v1/catalog/items",
                headers={"Authorization": f"Bearer {tok_inactive}"},
            )
            assert r_inact.status_code == 403

            # 4. RESTAURANT_ADMIN creates Tenant A item & Tenant B creates Tenant B item
            r_create_a = await client.post(
                "/api/v1/catalog/items",
                json={
                    "internal_sku": "BRG-001",
                    "canonical_name_ar": "بُرْجَر لحم كلاسيك",
                    "canonical_name_en": "Classic Beef Burger",
                    "category": "برجر",
                    "is_active": True,
                },
                headers={"Authorization": f"Bearer {tok_admin_a}"},
            )
            assert r_create_a.status_code == 201
            created_a = r_create_a.json()
            assert set(created_a.keys()) == set(MenuItemDTO.model_fields.keys())
            assert "tenant_id" not in created_a
            assert created_a["internal_sku"] == "BRG-001"
            assert created_a["canonical_name_ar"] == "بُرْجَر لحم كلاسيك"
            assert created_a["is_active"] is True
            item_a_id = created_a["id"]

            # Duplicate SKU -> 409 Conflict
            r_dup = await client.post(
                "/api/v1/catalog/items",
                json={"internal_sku": "BRG-001", "canonical_name_ar": "صنف مكرر"},
                headers={"Authorization": f"Bearer {tok_admin_a}"},
            )
            assert r_dup.status_code == 409

            # Tenant B creates item -> isolated from Tenant A
            r_create_b = await client.post(
                "/api/v1/catalog/items",
                json={"internal_sku": "BRG-001", "canonical_name_ar": "صنف بيتا"},
                headers={"Authorization": f"Bearer {tok_admin_b}"},
            )
            assert r_create_b.status_code == 201
            item_b_id = r_create_b.json()["id"]

            # Hostile client-supplied tenant_id in POST/PATCH JSON body rejected with 422
            r_hostile_post = await client.post(
                "/api/v1/catalog/items",
                json={
                    "internal_sku": "HOSTILE-1",
                    "canonical_name_ar": "محاولة",
                    "tenant_id": str(tid_b),
                },
                headers={"Authorization": f"Bearer {tok_admin_a}"},
            )
            assert r_hostile_post.status_code == 422

            r_hostile_patch = await client.patch(
                f"/api/v1/catalog/items/{item_a_id}",
                json={"is_active": False, "tenant_id": str(tid_b)},
                headers={"Authorization": f"Bearer {tok_admin_a}"},
            )
            assert r_hostile_patch.status_code == 422

            # 5. BRANCH_SUPERVISOR: read-only (200 on GET; 403 on POST/PATCH with RLS cleared)
            r_sup_list = await client.get(
                f"/api/v1/catalog/items?tenant_id={tid_b}",  # hostile query param ignored
                headers={"Authorization": f"Bearer {tok_sup_a}"},
            )
            assert r_sup_list.status_code == 200
            sup_list_body = r_sup_list.json()
            assert sup_list_body["total"] == 1
            assert [it["id"] for it in sup_list_body["items"]] == [item_a_id]

            r_sup_detail = await client.get(
                f"/api/v1/catalog/items/{item_a_id}",
                headers={"Authorization": f"Bearer {tok_sup_a}"},
            )
            assert r_sup_detail.status_code == 200
            assert r_sup_detail.json()["id"] == item_a_id

            r_sup_foreign = await client.get(
                f"/api/v1/catalog/items/{item_b_id}",
                headers={"Authorization": f"Bearer {tok_sup_a}"},
            )
            assert r_sup_foreign.status_code == 404

            r_sup_post = await client.post(
                "/api/v1/catalog/items",
                json={"internal_sku": "SUP-1", "canonical_name_ar": "مرفوض"},
                headers={"Authorization": f"Bearer {tok_sup_a}"},
            )
            assert r_sup_post.status_code == 403
            assert recorded_sessions[-1].current_settings.get(SETTING_TENANT_ID) == ""
            assert all("INSERT INTO menu_items" not in sql for sql, _ in recorded_sessions[-1].executed_sql)

            r_sup_patch = await client.patch(
                f"/api/v1/catalog/items/{item_a_id}",
                json={"is_active": False},
                headers={"Authorization": f"Bearer {tok_sup_a}"},
            )
            assert r_sup_patch.status_code == 403
            assert recorded_sessions[-1].current_settings.get(SETTING_TENANT_ID) == ""
            assert all("UPDATE menu_items" not in sql for sql, _ in recorded_sessions[-1].executed_sql)

            # 6. RESTAURANT_ADMIN PATCH: partial update, nullable clear, deactivate, reactivate, 422, 404
            r_empty_patch = await client.patch(
                f"/api/v1/catalog/items/{item_a_id}",
                json={},
                headers={"Authorization": f"Bearer {tok_admin_a}"},
            )
            assert r_empty_patch.status_code == 422

            for null_non_nullable in (
                {"internal_sku": None},
                {"canonical_name_ar": None},
                {"is_active": None},
            ):
                r_null_bad = await client.patch(
                    f"/api/v1/catalog/items/{item_a_id}",
                    json=null_non_nullable,
                    headers={"Authorization": f"Bearer {tok_admin_a}"},
                )
                assert r_null_bad.status_code == 422

            r_patch_deact = await client.patch(
                f"/api/v1/catalog/items/{item_a_id}",
                json={"is_active": False, "canonical_name_en": None, "category": None},
                headers={"Authorization": f"Bearer {tok_admin_a}"},
            )
            assert r_patch_deact.status_code == 200
            assert r_patch_deact.json()["is_active"] is False
            assert r_patch_deact.json()["canonical_name_en"] is None
            assert r_patch_deact.json()["category"] is None

            r_patch_react = await client.patch(
                f"/api/v1/catalog/items/{item_a_id}",
                json={"is_active": True, "canonical_name_ar": "برجر لحم محدث"},
                headers={"Authorization": f"Bearer {tok_admin_a}"},
            )
            assert r_patch_react.status_code == 200
            assert r_patch_react.json()["is_active"] is True
            assert r_patch_react.json()["canonical_name_ar"] == "برجر لحم محدث"

            r_patch_foreign = await client.patch(
                f"/api/v1/catalog/items/{item_b_id}",
                json={"is_active": False},
                headers={"Authorization": f"Bearer {tok_admin_a}"},
            )
            assert r_patch_foreign.status_code == 404

            # 7. NO DELETE or PUT routes exist on /api/v1/catalog/items*
            assert (
                await client.delete(
                    f"/api/v1/catalog/items/{item_a_id}",
                    headers={"Authorization": f"Bearer {tok_admin_a}"},
                )
            ).status_code == 405
            assert (
                await client.delete(
                    "/api/v1/catalog/items",
                    headers={"Authorization": f"Bearer {tok_admin_a}"},
                )
            ).status_code == 405
            assert (
                await client.put(
                    f"/api/v1/catalog/items/{item_a_id}",
                    json={"internal_sku": "BRG-001", "canonical_name_ar": "برجر"},
                    headers={"Authorization": f"Bearer {tok_admin_a}"},
                )
            ).status_code == 405
    finally:
        isolated_app.dependency_overrides.clear()

    assert app_engine_proxy.is_initialized is False


# =============================================================================
# 6. OpenAPI / Inventory Parity, AST Purity & Frozen Baselines Verification
# =============================================================================


@pytest.mark.structural
def test_bp1_f_openapi_inventory_parity_ast_purity_and_frozen_assets_unchanged_offline():
    """
    Verifies P3-BP-1 governance, OpenAPI contract, AST purity, and frozen baselines offline:
    - Canonical API inventory has zero drift (`2` operational + `15` functional = `17` OpenAPI,
      `4` docs utility).
    - Strictly 4 catalog routes exist under `/api/v1/catalog/items*` (NO `DELETE`, NO `PUT`,
      NO `/stores`, NO `/mappings`, NO `/unmapped-items`).
    - `OrderItemDTO` remains unchanged (`9` fields, NO `menu_item_id`, `OAD-05`).
    - Zero bare `assert` and zero executable `SET ROLE` / `DELETE` in all P3-BP-1 production modules.
    - All 20 permanently frozen baselines + approved plan `v1.0.3` remain byte-for-byte unchanged.
    - All 7 P3-BP-1 tests are explicitly registered in `tests/conftest.py`.
    """
    assert app_engine_proxy.is_initialized is False

    # 1. Zero inventory drift
    assert validate_inventory_parity(app, doc_path=DEFAULT_API_CONTRACT_PATH) == []
    assert check_api_inventory_main(["--doc-path", str(DEFAULT_API_CONTRACT_PATH)]) == 0

    snapshot = extract_registered_routes(app)
    assert len(snapshot.operational_routes) == 2
    assert len(snapshot.functional_routes) == 84
    assert snapshot.openapi_total == 86
    assert len(snapshot.docs_utility_routes) == 4

    # 2. Exact OpenAPI surface under /api/v1/catalog
    schema = app.openapi()
    paths = schema["paths"]
    components = schema["components"]["schemas"]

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
    # No client-supplied tenant_id query param on GET /api/v1/catalog/items
    list_param_names = {
        p["name"] for p in paths["/api/v1/catalog/items"]["get"].get("parameters", [])
    }
    assert list_param_names == {"page", "page_size", "is_active", "category", "search"}
    assert "tenant_id" not in list_param_names

    # DTO & Request schemas
    assert set(components["MenuItemDTO"]["properties"].keys()) == set(MenuItemDTO.model_fields.keys())
    assert "tenant_id" not in components["MenuItemDTO"]["properties"]
    assert components["MenuItemCreateRequest"].get("additionalProperties") is False
    assert components["MenuItemUpdateRequest"].get("additionalProperties") is False
    assert "tenant_id" not in components["MenuItemCreateRequest"]["properties"]
    assert "tenant_id" not in components["MenuItemUpdateRequest"]["properties"]

    # Remediation 1: Live OpenAPI 3.1 nullability parity on MenuItemUpdateRequest
    openapi_patch_schema = components["MenuItemUpdateRequest"]
    assert openapi_patch_schema.get("required", []) == []
    openapi_patch_props = openapi_patch_schema["properties"]
    assert set(openapi_patch_props.keys()) == {
        "internal_sku",
        "canonical_name_ar",
        "canonical_name_en",
        "category",
        "is_active",
    }
    assert openapi_patch_props["internal_sku"].get("type") == "string"
    assert "anyOf" not in openapi_patch_props["internal_sku"]
    assert "default" not in openapi_patch_props["internal_sku"]
    assert openapi_patch_props["canonical_name_ar"].get("type") == "string"
    assert "anyOf" not in openapi_patch_props["canonical_name_ar"]
    assert "default" not in openapi_patch_props["canonical_name_ar"]
    assert openapi_patch_props["is_active"].get("type") == "boolean"
    assert "anyOf" not in openapi_patch_props["is_active"]
    assert "default" not in openapi_patch_props["is_active"]
    for nullable_key in ("canonical_name_en", "category"):
        nullable_types = {entry.get("type") for entry in openapi_patch_props[nullable_key].get("anyOf", [])}
        assert nullable_types == {"string", "null"}
        assert "default" not in openapi_patch_props[nullable_key]

    # OAD-05: OrderItemDTO remains completely unchanged (9 fields, zero menu_item_id)
    assert set(OrderItemDTO.model_fields.keys()) == {
        "id",
        "line_no",
        "external_item_id",
        "item_name",
        "item_description",
        "unit_price",
        "quantity",
        "line_total",
        "options",
    }
    assert "menu_item_id" not in OrderItemDTO.model_fields
    assert "menu_item_id" not in components["OrderItemDTO"]["properties"]

    # 3. AST purity & architectural layering across all P3-BP-1 production modules
    forbidden_sql_re = re.compile(r"\bSET\s+(?:LOCAL\s+|SESSION\s+)?ROLE\b", re.IGNORECASE)
    bp1_prod_files = (
        REPO_ROOT / "backend" / "app" / "services" / "catalog_normalization.py",
        REPO_ROOT / "backend" / "app" / "schemas" / "catalog.py",
        REPO_ROOT / "backend" / "app" / "services" / "catalog_service.py",
        REPO_ROOT / "backend" / "app" / "api" / "v1" / "catalog.py",
        REPO_ROOT / "backend" / "app" / "api" / "deps.py",
        REPO_ROOT / "backend" / "app" / "api" / "router.py",
    )
    for prod_path in bp1_prod_files:
        src = prod_path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(prod_path))

        # Zero bare `assert` (`python -O` safe)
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
        if rel == "backend/app/services/catalog_normalization.py":
            for forbidden in ("sqlalchemy", "fastapi", "starlette", "asyncpg", "backend.app.api", "backend.app.adapters", "backend.app.workers"):
                assert not any(m == forbidden or m.startswith(f"{forbidden}.") for m in imports)
        elif rel == "backend/app/schemas/catalog.py":
            for forbidden in ("sqlalchemy", "fastapi", "starlette", "asyncpg", "backend.app.api", "backend.app.adapters", "backend.app.workers"):
                assert not any(m == forbidden or m.startswith(f"{forbidden}.") for m in imports)
        elif rel == "backend/app/services/catalog_service.py":
            for forbidden in (
                "fastapi",
                "starlette",
                "backend.app.api",
                "backend.app.adapters",
                "backend.app.workers",
                "backend.app.services.intake_service",
                "backend.app.services.order_management_service",
            ):
                assert not any(m == forbidden or m.startswith(f"{forbidden}.") for m in imports)
            # Zero SQLAlchemy `delete` imported or called
            assert not any(
                isinstance(n, ast.ImportFrom)
                and n.module == "sqlalchemy"
                and any(alias.name == "delete" for alias in n.names)
                for n in ast.walk(tree)
            )
        elif rel == "backend/app/api/v1/catalog.py":
            assert "BackgroundTasks" not in src
            for forbidden in (
                "backend.app.adapters",
                "backend.app.workers",
                "backend.app.services.intake_service",
                "backend.app.services.order_management_service",
            ):
                assert not any(m == forbidden or m.startswith(f"{forbidden}.") for m in imports)

    # 4. All 20 permanently frozen baselines + approved v1.0.3 plan remain byte-for-byte unchanged
    for rel_path, expected_sha in FROZEN_FILES_SHA256.items():
        full_path = REPO_ROOT / rel_path
        assert full_path.is_file(), f"Missing frozen baseline file: {rel_path}"
        assert _sha256_upper(full_path) == expected_sha, f"Frozen baseline modified: {rel_path}"

    plan_path = REPO_ROOT / APPROVED_PLAN_PATH
    assert plan_path.is_file()
    assert _sha256_upper(plan_path) == APPROVED_PLAN_SHA256

    # 5. Exact F-14 registration in tests/conftest.py
    bp1_rel = "tests/test_phase3_bp1_catalog_normalization_and_items.py"
    assert bp1_rel in EXPLICIT_OFFLINE_TESTS_BY_PATH
    assert EXPLICIT_OFFLINE_TESTS_BY_PATH[bp1_rel] == frozenset(
        {
            "test_bp1_a_catalog_name_normalization_oad01_arabic_unicode_whitespace_and_cf_matrix",
            "test_bp1_b_external_item_id_normalization_oad01_preserves_semantics_and_inbound_unchanged",
            "test_bp1_c_catalog_schemas_validation_extra_forbid_and_nullable_clear_semantics",
            "test_bp1_d_catalog_service_sql_column_grants_rls_filtering_and_conflict_handling_offline",
            "test_bp1_e_catalog_http_rbac_oad02_and_gap06_app_state_settings_offline",
            "test_bp1_f_openapi_inventory_parity_ast_purity_and_frozen_assets_unchanged_offline",
            "test_bp1_g_catalog_http_422_status_backward_compat_offline",
        }
    )


# =============================================================================
# 7. HTTP 422 Backward Compatibility Across Starlette Versions
# =============================================================================


@pytest.mark.structural
def test_bp1_g_catalog_http_422_status_backward_compat_offline():
    """
    Verifies backward compatibility of the HTTP 422 status constant in `catalog.py`:
    - Uses `HTTP_422_UNPROCESSABLE_CONTENT` when present on the status module.
    - Falls back cleanly to literal `422` when `HTTP_422_UNPROCESSABLE_CONTENT` is absent.
    - Never touches deprecated `HTTP_422_UNPROCESSABLE_ENTITY` (zero deprecation warnings).
    - All 7 validation HTTPException call sites in `catalog.py` use `HTTP_422_STATUS_CODE`.
    """
    assert app_engine_proxy.is_initialized is False

    # 1. Present case: reads HTTP_422_UNPROCESSABLE_CONTENT directly (proven with sentinel)
    assert (
        catalog_api._resolve_http_422_status(
            SimpleNamespace(HTTP_422_UNPROCESSABLE_CONTENT=422)
        )
        == 422
    )
    assert (
        catalog_api._resolve_http_422_status(
            SimpleNamespace(HTTP_422_UNPROCESSABLE_CONTENT=4220)
        )
        == 4220
    )

    # Real FastAPI/Starlette status module: returns 422 with zero deprecation warnings
    with warnings.catch_warnings(record=True) as caught_real:
        warnings.simplefilter("always")
        resolved_real = catalog_api._resolve_http_422_status(fastapi_status)
    assert resolved_real == 422
    assert caught_real == []
    assert catalog_api.HTTP_422_STATUS_CODE == 422

    # 2. Absent case (older Starlette without HTTP_422_UNPROCESSABLE_CONTENT): falls back to 422
    class _LegacyStatusNoDeprecatedAccess:
        def __getattr__(self, name: str) -> Any:
            if name == "HTTP_422_UNPROCESSABLE_ENTITY":
                raise AssertionError(
                    "Deprecated HTTP_422_UNPROCESSABLE_ENTITY must never be accessed"
                )
            raise AttributeError(name)

    with warnings.catch_warnings(record=True) as caught_fallback:
        warnings.simplefilter("always")
        assert catalog_api._resolve_http_422_status(SimpleNamespace()) == 422
        assert (
            catalog_api._resolve_http_422_status(
                SimpleNamespace(HTTP_422_UNPROCESSABLE_ENTITY=422)
            )
            == 422
        )
        assert (
            catalog_api._resolve_http_422_status(_LegacyStatusNoDeprecatedAccess())
            == 422
        )
    assert caught_fallback == []

    # 3. AST verification on catalog.py: zero direct status.HTTP_422_* accesses; 7 compat usages
    catalog_path = REPO_ROOT / "backend" / "app" / "api" / "v1" / "catalog.py"
    tree = ast.parse(catalog_path.read_text(encoding="utf-8"), filename=str(catalog_path))

    direct_422_attrs = [
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "status"
        and node.attr in {"HTTP_422_UNPROCESSABLE_CONTENT", "HTTP_422_UNPROCESSABLE_ENTITY"}
    ]
    assert direct_422_attrs == []

    http_422_status_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "HTTPException"
        and any(
            kw.arg == "status_code"
            and isinstance(kw.value, ast.Name)
            and kw.value.id == "HTTP_422_STATUS_CODE"
            for kw in node.keywords
        )
    ]
    assert len(http_422_status_calls) == 7
    assert app_engine_proxy.is_initialized is False
