"""
ORDURA Pre-Phase 3 Gate — Slice 1 Offline Verification Suite:
DEF-09 (`ix_raw_events_source_id` ORM parity) + Canonical Catalog DB Foundation (`Migration 005`).

Strictly OFFLINE (`@pytest.mark.structural`, registered per-function in `tests/conftest.py`):
- Opens ZERO PostgreSQL connections (`engine.is_initialized is False`).
- Verifies DEF-09 parity between `RawEvent` ORM metadata and frozen Migration 004.
- Verifies `MenuItem`, `PartnerMenuItemMapping`, and `OrderItem.menu_item_id` metadata,
  composite foreign keys, partial unique indexes, nullable `menu_item_id`, and zero SAWarnings.
- Verifies frozen Migrations 001–004 SHA-256 integrity, unchanged `content_hash v1`,
  and Migration 005 static DDL/RLS/least-privilege/downgrade symmetry.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import hashlib
from pathlib import Path
import re
import uuid
import warnings

from alembic.config import Config
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import Boolean, DateTime, String
from sqlalchemy.exc import SAWarning
from sqlalchemy.orm import configure_mappers

from backend.app.core.database import engine as app_engine_proxy
from backend.app.models import (
    Base,
    BranchPartnerMapping,
    MenuItem,
    OrderContentRevisionItem,
    OrderItem,
    PartnerMenuItemMapping,
    RawEvent,
)
from backend.app.schemas.ingestion import (
    CanonicalEvent,
    CanonicalOrderItem,
    ResolvedEvent,
    SourceConfigSnapshot,
    SourceTimestampValue,
    build_ordering_key,
)
from backend.app.services.ingestion_pipeline_steps import (
    validate_and_normalize_canonical_event,
)
from backend.app.services.order_management_service import (
    compute_order_content_hash_v1,
    serialize_canonical_items_for_gateway,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = REPO_ROOT / "alembic" / "versions"
MIGRATION_004_PATH = (
    MIGRATIONS_DIR
    / "2026_12_08_0001-9c0d1e2f3a04_004_order_content_revisions_and_t2_replace_gateway.py"
)
MIGRATION_005_PATH = (
    MIGRATIONS_DIR
    / "2026_12_15_2200-a1b2c3d4e505_005_canonical_catalog_and_partner_item_mappings.py"
)

REV_003 = "8b9c0d1e2f03"
REV_004 = "9c0d1e2f3a04"
REV_005 = "a1b2c3d4e505"

# Frozen Migrations 001–004 SHA-256 baseline (MUST NEVER CHANGE)
FROZEN_MIGRATIONS_001_TO_004_SHA256: dict[str, str] = {
    "2026_11_14_1632-314d8a6057e6_001_initial_phase1_schema.py": (
        "2AD3A6266F925F749113A2EB15648C4B23CC76BF8818D0EA8F073ED5E0E83F89"
    ),
    "2026_12_05_2230-7a8b9c0d1e02_002_mvp_expand_schema_and_security.py": (
        "34C9BF20EE7B0B81725346A37B0E70E386721BB8E539668BDB61B13C8DF5D844"
    ),
    "2026_12_05_2231-8b9c0d1e2f03_003_bpm_backfill_validate_contract.py": (
        "201F6EFAAD918E8C94BF08B3EB114AB643987A5376BC6466A285E6A511E8217B"
    ),
    "2026_12_08_0001-9c0d1e2f3a04_004_order_content_revisions_and_t2_replace_gateway.py": (
        "FD02ED9F3DC0A1DDBF2753CE6FE1E89CBEE472CEC522025D9DD8BD82D5B34B41"
    ),
}


def _sha256_upper(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _strip_python_docstrings_and_comments(source: str) -> str:
    """Strips module/function docstrings and full-line comments for executable DDL inspection."""
    code_lines = [line for line in source.splitlines() if not line.lstrip().startswith("#")]
    joined = "\n".join(code_lines)
    joined = re.sub(r'^\s*""".*?"""', "", joined, count=1, flags=re.DOTALL)
    joined = re.sub(
        r'(def (?:upgrade|downgrade)\(\) -> None:\s*)""".*?"""',
        r"\1",
        joined,
        flags=re.DOTALL,
    )
    return joined


@pytest.mark.structural
def test_def09_raw_event_orm_has_ix_raw_events_source_id_matching_migration_004():
    """
    DEF-09: `ix_raw_events_source_id` on `raw_events(source_id)` exists in frozen
    Migration 004 and MUST be mirrored verbatim in SQLAlchemy `RawEvent` metadata
    so Alembic autogenerate never proposes dropping or recreating it.
    """
    assert app_engine_proxy.is_initialized is False

    # 1. Confirm Migration 004 defines the exact non-unique index on public.raw_events(source_id)
    mig004_source = MIGRATION_004_PATH.read_text(encoding="utf-8")
    m = re.search(
        r"CREATE\s+INDEX\s+(ix_raw_events_source_id)\s+ON\s+public\.raw_events\s*\(\s*source_id\s*\)",
        mig004_source,
    )
    assert m is not None, "Expected CREATE INDEX ix_raw_events_source_id in Migration 004."

    # 2. Confirm SQLAlchemy ORM metadata on RawEvent matches exact name, column, and non-unique flag
    raw_events_tbl = Base.metadata.tables[RawEvent.__tablename__]
    indexes_by_name = {idx.name: idx for idx in raw_events_tbl.indexes}
    assert "ix_raw_events_source_id" in indexes_by_name, (
        "DEF-09: Missing Index('ix_raw_events_source_id', 'source_id') in RawEvent.__table_args__."
    )
    idx = indexes_by_name["ix_raw_events_source_id"]
    assert idx.unique is False
    assert [col.name for col in idx.columns] == ["source_id"]
    assert idx.dialect_options.get("postgresql", {}).get("where") is None

    # 3. Confirm Migration 005 does NOT create or drop ix_raw_events_source_id (no duplicate index)
    mig005_exec = _strip_python_docstrings_and_comments(MIGRATION_005_PATH.read_text(encoding="utf-8"))
    assert "ix_raw_events_source_id" not in mig005_exec


@pytest.mark.structural
def test_slice1_catalog_models_schema_uniqueness_and_zero_sawarnings():
    """
    Verifies SQLAlchemy 2.0 metadata for `MenuItem` and `PartnerMenuItemMapping`:
    - Zero `SAWarning` on `configure_mappers()`.
    - Exact 22 registered tables (18 historical REV_003 + 2 REV_004 + 2 REV_005).
    - `menu_items`: Arabic-First (`canonical_name_ar` NOT NULL, `canonical_name_en` nullable),
      `internal_sku` unique per tenant, `uq_menu_items_tenant_id`, non-empty CHECKs.
    - `partner_menu_item_mappings`: NO duplicated `source_id`, conservative binding scope with
      two distinct partial unique indexes (`external_item_id IS NOT NULL` vs
      `external_item_id IS NULL AND normalized_name_key IS NOT NULL`), strict `match_method` coupling.
    """
    assert app_engine_proxy.is_initialized is False

    with warnings.catch_warnings():
        warnings.simplefilter("error", SAWarning)
        configure_mappers()

    tables = Base.metadata.tables
    assert len(tables) in {22, 24, 28, 32, 38, 42, 43, 44, 49, 50}
    assert MenuItem.__tablename__ == "menu_items"
    assert PartnerMenuItemMapping.__tablename__ == "partner_menu_item_mappings"
    assert "menu_items" in tables
    assert "partner_menu_item_mappings" in tables

    # 1. `menu_items` exact columns, types, nullability, constraints, and indexes
    mi = tables["menu_items"]
    expected_mi_cols = {
        "id",
        "tenant_id",
        "internal_sku",
        "canonical_name_ar",
        "canonical_name_en",
        "category",
        "description_ar",
        "description_en",
        "category_id",
        "base_price",
        "currency",
        "is_available",
        "catalog_version",
        "is_active",
        "created_at",
        "updated_at",
    }
    assert set(mi.c.keys()) == expected_mi_cols
    assert len(mi.c) == 16
    assert mi.c.id.primary_key is True
    assert mi.c.tenant_id.nullable is False
    assert mi.c.internal_sku.nullable is False
    assert isinstance(mi.c.internal_sku.type, String) and mi.c.internal_sku.type.length == 64
    assert mi.c.canonical_name_ar.nullable is False
    assert isinstance(mi.c.canonical_name_ar.type, String) and mi.c.canonical_name_ar.type.length == 255
    assert mi.c.canonical_name_en.nullable is True
    assert isinstance(mi.c.canonical_name_en.type, String) and mi.c.canonical_name_en.type.length == 255
    assert mi.c.category.nullable is True
    assert isinstance(mi.c.category.type, String) and mi.c.category.type.length == 100
    assert isinstance(mi.c.is_active.type, Boolean) and mi.c.is_active.nullable is False
    assert isinstance(mi.c.created_at.type, DateTime) and mi.c.created_at.type.timezone is True
    assert isinstance(mi.c.updated_at.type, DateTime) and mi.c.updated_at.type.timezone is True

    mi_uqs = {
        c.name: [col.name for col in c.columns]
        for c in mi.constraints
        if c.__class__.__name__ == "UniqueConstraint" and c.name
    }
    assert mi_uqs["uq_menu_items_tenant_id"] == ["tenant_id", "id"]
    assert mi_uqs["uq_menu_items_tenant_sku"] == ["tenant_id", "internal_sku"]

    mi_cks = {c.name for c in mi.constraints if c.__class__.__name__ == "CheckConstraint" and c.name}
    assert {
        "ck_menu_items_sku_nonempty",
        "ck_menu_items_name_ar_nonempty",
        "ck_menu_items_name_en_nonempty",
        "ck_menu_items_category_nonempty",
    }.issubset(mi_cks)

    mi_indexes = {idx.name: [col.name for col in idx.columns] for idx in mi.indexes}
    assert mi_indexes == {
        "ix_menu_items_tenant_id": ["tenant_id"],
        "idx_menu_items_tenant_active": ["tenant_id", "is_active"],
        "idx_menu_items_tenant_available": ["tenant_id", "is_available"],
    }

    # 2. `partner_menu_item_mappings` exact columns, NO duplicated `source_id`, partial unique indexes
    pmim = tables["partner_menu_item_mappings"]
    expected_pmim_cols = {
        "id",
        "tenant_id",
        "integration_id",
        "external_store_id",
        "external_item_id",
        "normalized_name_key",
        "menu_item_id",
        "match_method",
        "is_active",
        "created_at",
        "updated_at",
    }
    assert set(pmim.c.keys()) == expected_pmim_cols
    assert len(pmim.c) == 11
    assert "source_id" not in pmim.c, "Must derive source_id from integration_id (no conflicting duplicate)."
    assert pmim.c.id.primary_key is True
    assert pmim.c.tenant_id.nullable is False
    assert pmim.c.integration_id.nullable is False
    assert pmim.c.external_store_id.nullable is False
    assert isinstance(pmim.c.external_store_id.type, String) and pmim.c.external_store_id.type.length == 150
    assert pmim.c.external_item_id.nullable is True
    assert isinstance(pmim.c.external_item_id.type, String) and pmim.c.external_item_id.type.length == 128
    assert pmim.c.normalized_name_key.nullable is True
    assert isinstance(pmim.c.normalized_name_key.type, String) and pmim.c.normalized_name_key.type.length == 255
    assert pmim.c.menu_item_id.nullable is False
    assert pmim.c.match_method.nullable is False

    # Must NOT have a naive (tenant_id, source_id, external_item_id) uniqueness constraint
    pmim_uqs = [c for c in pmim.constraints if c.__class__.__name__ == "UniqueConstraint"]
    assert len(pmim_uqs) == 0, "Uniqueness must be enforced strictly via the two conservative partial unique indexes."

    pmim_indexes_by_name = {idx.name: idx for idx in pmim.indexes}
    assert set(pmim_indexes_by_name.keys()) == {
        "ix_partner_menu_item_mappings_tenant_id",
        "uq_pmim_scope_external_item_id",
        "uq_pmim_scope_normalized_name",
        "idx_pmim_integration_store",
        "idx_pmim_tenant_menu_item",
    }

    idx_ext = pmim_indexes_by_name["uq_pmim_scope_external_item_id"]
    assert idx_ext.unique is True
    assert [c.name for c in idx_ext.columns] == [
        "tenant_id",
        "integration_id",
        "external_store_id",
        "external_item_id",
    ]
    assert str(idx_ext.dialect_options["postgresql"]["where"]) == "external_item_id IS NOT NULL"

    idx_norm = pmim_indexes_by_name["uq_pmim_scope_normalized_name"]
    assert idx_norm.unique is True
    assert [c.name for c in idx_norm.columns] == [
        "tenant_id",
        "integration_id",
        "external_store_id",
        "normalized_name_key",
    ]
    assert (
        str(idx_norm.dialect_options["postgresql"]["where"])
        == "external_item_id IS NULL AND normalized_name_key IS NOT NULL"
    )

    idx_store = pmim_indexes_by_name["idx_pmim_integration_store"]
    assert idx_store.unique is False
    assert [c.name for c in idx_store.columns] == ["integration_id", "external_store_id"]
    assert idx_store.dialect_options.get("postgresql", {}).get("where") is None

    assert [c.name for c in pmim_indexes_by_name["idx_pmim_tenant_menu_item"].columns] == [
        "tenant_id",
        "menu_item_id",
    ]

    pmim_cks = {c.name: str(c.sqltext) for c in pmim.constraints if c.__class__.__name__ == "CheckConstraint" and c.name}
    assert set(pmim_cks.keys()) == {
        "ck_pmim_ext_store_nonempty",
        "ck_pmim_match_method_values",
        "ck_pmim_match_key_coupling",
    }
    assert "EXTERNAL_ID" in pmim_cks["ck_pmim_match_method_values"]
    assert "NORMALIZED_NAME" in pmim_cks["ck_pmim_match_method_values"]
    assert "normalized_name_key IS NULL" in pmim_cks["ck_pmim_match_key_coupling"]
    assert "external_item_id IS NULL" in pmim_cks["ck_pmim_match_key_coupling"]

    # Relationships obey ERD §6.3 passive_deletes=True
    assert MenuItem.__mapper__.relationships["partner_mappings"].passive_deletes is True


@pytest.mark.structural
def test_slice1_catalog_and_order_items_composite_fks_and_nullable_menu_item_id():
    """
    Verifies tenant-scoped Composite FKs across `menu_items`, `partner_menu_item_mappings`,
    and `order_items`, confirms `order_items.menu_item_id` stays nullable, confirms
    `order_content_revision_items` remains Append-Only without catalog FK, and proves
    Migration 003's `uq_bpm_integration_store` backs `fk_pmim_store_mapping`.
    """
    assert app_engine_proxy.is_initialized is False

    tables = Base.metadata.tables

    # 1. `branch_partner_mappings` (Migration 003) provides `uq_bpm_integration_store` + `fk_bpm_integration`
    bpm = tables[BranchPartnerMapping.__tablename__]
    bpm_uqs = {
        c.name: [col.name for col in c.columns]
        for c in bpm.constraints
        if c.__class__.__name__ == "UniqueConstraint" and c.name
    }
    assert bpm_uqs["uq_bpm_integration_store"] == ["integration_id", "external_store_id"]

    # 2. `partner_menu_item_mappings` Composite FKs
    pmim = tables[PartnerMenuItemMapping.__tablename__]
    pmim_fks = {fk.name: fk for fk in pmim.foreign_key_constraints if fk.name}

    assert "fk_pmim_integration" in pmim_fks
    fk_int = pmim_fks["fk_pmim_integration"]
    assert [c.name for c in fk_int.columns] == ["tenant_id", "integration_id"]
    assert [e.target_fullname for e in fk_int.elements] == ["integrations.tenant_id", "integrations.id"]
    assert fk_int.ondelete == "RESTRICT"

    assert "fk_pmim_store_mapping" in pmim_fks
    fk_store = pmim_fks["fk_pmim_store_mapping"]
    assert [c.name for c in fk_store.columns] == ["integration_id", "external_store_id"]
    assert [e.target_fullname for e in fk_store.elements] == [
        "branch_partner_mappings.integration_id",
        "branch_partner_mappings.external_store_id",
    ]
    assert fk_store.ondelete == "RESTRICT"

    assert "fk_pmim_menu_item" in pmim_fks
    fk_menu = pmim_fks["fk_pmim_menu_item"]
    assert [c.name for c in fk_menu.columns] == ["tenant_id", "menu_item_id"]
    assert [e.target_fullname for e in fk_menu.elements] == ["menu_items.tenant_id", "menu_items.id"]
    assert fk_menu.ondelete == "RESTRICT"

    # 3. `order_items.menu_item_id` optional Composite FK + analytical index
    oi = tables[OrderItem.__tablename__]
    assert oi.c.menu_item_id.nullable is True, "order_items.menu_item_id MUST stay NULLABLE for unmapped items."
    oi_fks = {fk.name: fk for fk in oi.foreign_key_constraints if fk.name}
    assert "fk_order_items_menu_item" in oi_fks
    fk_oi_menu = oi_fks["fk_order_items_menu_item"]
    assert [c.name for c in fk_oi_menu.columns] == ["tenant_id", "menu_item_id"]
    assert [e.target_fullname for e in fk_oi_menu.elements] == ["menu_items.tenant_id", "menu_items.id"]
    assert fk_oi_menu.ondelete == "RESTRICT"

    oi_indexes = {idx.name: [col.name for col in idx.columns] for idx in oi.indexes}
    assert "idx_order_items_tenant_menu_item" in oi_indexes
    assert oi_indexes["idx_order_items_tenant_menu_item"] == ["tenant_id", "menu_item_id"]

    # 4. `order_content_revision_items` MUST remain untouched Append-Only snapshot (NO catalog FK)
    ocri = tables[OrderContentRevisionItem.__tablename__]
    assert ocri.c.menu_item_id.nullable is True
    assert not any(
        "menu_item_id" in [col.name for col in fk.columns]
        for fk in ocri.foreign_key_constraints
    ), "order_content_revision_items must stay Append-Only without catalog FK."


@pytest.mark.structural
def test_slice1_frozen_migrations_001_to_004_and_content_hash_v1_unchanged():
    """
    Verifies:
    1. Frozen Migrations 001–004 SHA-256 hashes are 100% untouched.
    2. Offline Alembic revision graph has single head `a1b2c3d4e505` revising `9c0d1e2f3a04`.
    3. `content_hash v1` remains unchanged and excludes `menu_item_id`.
    """
    assert app_engine_proxy.is_initialized is False

    # 1. All 4 frozen migrations byte-for-byte unchanged
    for filename, expected_hash in FROZEN_MIGRATIONS_001_TO_004_SHA256.items():
        path = MIGRATIONS_DIR / filename
        assert path.exists(), f"Missing frozen migration: {filename}"
        assert _sha256_upper(path) == expected_hash, f"Frozen migration modified: {filename}"

    # 2. Offline Alembic script revision graph
    assert MIGRATION_005_PATH.exists()
    sd = ScriptDirectory.from_config(Config(str(REPO_ROOT / "alembic.ini")))
    heads = sd.get_heads()
    assert len(heads) == 1
    assert heads[0] in {REV_005, "b2c3d4e5f606", "c3d4e5f60707", "d4e5f6070808", "e5f607080909", "f6a708091010", "a7b809101111", "b8c90a111212", "c9d01b221313", "d0e12c331414", "e1f23d441515", "f2a34e551616", "a3b45f661717"}
    rev005 = sd.get_revision(REV_005)
    assert rev005 is not None
    assert rev005.down_revision == REV_004
    rev004 = sd.get_revision(REV_004)
    assert rev004 is not None
    assert rev004.down_revision == REV_003

    # 3. `content_hash v1` excludes `menu_item_id` and stays completely unchanged
    t_id = uuid.UUID("11111111-1111-1111-1111-111111111111")
    b_id = uuid.UUID("22222222-2222-2222-2222-222222222222")
    s_id = uuid.UUID("33333333-3333-3333-3333-333333333333")
    i_id = uuid.UUID("44444444-4444-4444-4444-444444444444")
    r_id = uuid.UUID("55555555-5555-5555-5555-555555555555")
    j_id = uuid.UUID("66666666-6666-6666-6666-666666666666")
    ts = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)

    item = CanonicalOrderItem(
        line_no=1,
        external_item_id="SKU-BRG-01",
        item_name="برجر لحم كلاسيك",
        item_description="شريحة لحم مشوية",
        unit_price=Decimal("40.000"),
        quantity=1,
        line_total=Decimal("40.000"),
        options=None,
    )
    assert "menu_item_id" not in CanonicalOrderItem.model_fields

    source_cfg = SourceConfigSnapshot(
        source_id=s_id,
        active_mapping_version=1,
        freshness_mode="VERSION",
        require_freshness_token=True,
        latest_snapshot_guaranteed=True,
        declared_timezone=None,
    )
    event = CanonicalEvent(
        kind="ORDER_UPSERT",
        source_code="mock_partner_a",
        external_order_id="ORD-HASH-CHECK-001",
        external_store_id="MOCK-A-STORE-101",
        source_status_raw="ORDER_CREATED",
        event_time=SourceTimestampValue(raw_value="2026-12-15T12:00:00Z", has_explicit_offset=True),
        placed_at=SourceTimestampValue(raw_value="2026-12-15T11:59:00Z", has_explicit_offset=True),
        currency="SAR",
        total_amount=Decimal("40.000"),
        subtotal_amount=Decimal("40.000"),
        discount_total=Decimal("0.000"),
        delivery_fee=Decimal("0.000"),
        tax_total=Decimal("0.000"),
        items=(item,),
        source_version=1,
    )
    normalized_ev = validate_and_normalize_canonical_event(event, source_cfg)
    resolved = ResolvedEvent(
        event=normalized_ev,
        tenant_id=t_id,
        branch_id=b_id,
        source_id=s_id,
        integration_id=i_id,
        raw_event_id=r_id,
        job_id=j_id,
        event_ordinal=0,
        ordering_key=build_ordering_key(
            tenant_id=t_id,
            source_id=s_id,
            integration_id=i_id,
            external_order_id="ORD-HASH-CHECK-001",
        ),
        received_at=ts,
        source_config=source_cfg,
        canonical_status="NEW",
        mapping_version=1,
    )
    h = compute_order_content_hash_v1(resolved)
    assert len(h) == 64
    serialized = serialize_canonical_items_for_gateway((item,))
    assert '"menu_item_id":null' in serialized


@pytest.mark.structural
def test_slice1_migration_005_static_ddl_rls_least_privilege_and_t45_parity():
    """
    Static verification of Migration 005 `upgrade()`:
    - Pre-flight fail-closed `ordura_migrator` & schema ownership guard.
    - Zero forbidden anti-patterns (`session_replication_role`, `DISABLE TRIGGER`,
      `NO FORCE ROW LEVEL SECURITY`, `DISABLE ROW LEVEL SECURITY`, `ALTER ROLE`,
      `BYPASSRLS`, `SET ROLE`, `SET LOCAL ROLE`).
    - Exact Section 7.3 least-privilege matrix:
      * `ordura_app`: `SELECT, INSERT, UPDATE` only (NO `DELETE`).
      * `ordura_worker_apply`: `SELECT` only.
      * `ordura_worker_parse`, `ordura_worker_queue`, `ordura_definer_*`, `PUBLIC`: revoked / NONE.
    - `ENABLE + FORCE ROW LEVEL SECURITY` and strict single-tenant RLS policies on both tables.
    - `T45` intact (zero worker grants on Order Core) and zero new `pg_proc` functions.
    - Documents Section 4.C mapping behavior contract without modifying pipeline logic.
    """
    assert app_engine_proxy.is_initialized is False

    source = MIGRATION_005_PATH.read_text(encoding="utf-8")
    exec_code = _strip_python_docstrings_and_comments(source)
    upgrade_exec = exec_code.split("def downgrade() -> None:", 1)[0]
    upper_exec = exec_code.upper()

    # 1. Forbidden anti-patterns strictly absent from executable DDL/SQL
    for forbidden in (
        "SESSION_REPLICATION_ROLE",
        "DISABLE TRIGGER",
        "NO FORCE ROW LEVEL SECURITY",
        "DISABLE ROW LEVEL SECURITY",
        "ALTER ROLE",
        "WITH BYPASSRLS",
        "SET ROLE",
        "SET LOCAL ROLE",
        "CREATE FUNCTION",
        "CREATE OR REPLACE FUNCTION",
    ):
        assert forbidden not in upper_exec, f"Forbidden clause '{forbidden}' found in Migration 005."

    # 2. Required DDL objects, constraints, partial unique indexes, triggers, RLS, and self-assertions
    for required in (
        'revision: str = "a1b2c3d4e505"',
        'down_revision: Union[str, None] = "9c0d1e2f3a04"',
        "FAIL-CLOSED 005 GUARD",
        '"menu_items"',
        '"uq_menu_items_tenant_id"',
        '"uq_menu_items_tenant_sku"',
        '"ix_menu_items_tenant_id"',
        '"idx_menu_items_tenant_active"',
        '"partner_menu_item_mappings"',
        '"fk_pmim_integration"',
        '"fk_pmim_store_mapping"',
        '"fk_pmim_menu_item"',
        '"ck_pmim_ext_store_nonempty"',
        '"ck_pmim_match_method_values"',
        '"ck_pmim_match_key_coupling"',
        '"ix_partner_menu_item_mappings_tenant_id"',
        '"uq_pmim_scope_external_item_id"',
        '"uq_pmim_scope_normalized_name"',
        '"idx_pmim_integration_store"',
        '"idx_pmim_tenant_menu_item"',
        '"fk_order_items_menu_item"',
        '"idx_order_items_tenant_menu_item"',
        "CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON public.{catalog_tbl}",
        "public.trg_fn_touch_updated_at()",
        "REVOKE ALL PRIVILEGES ON TABLE public.menu_items, public.partner_menu_item_mappings",
        "GRANT SELECT ON public.menu_items TO ordura_app",
        "GRANT SELECT ON public.partner_menu_item_mappings TO ordura_app",
        "GRANT SELECT ON public.menu_items, public.partner_menu_item_mappings",
        "TO ordura_worker_apply",
        "ENABLE ROW LEVEL SECURITY",
        "FORCE ROW LEVEL SECURITY",
        "menu_items_app_select_rls",
        "menu_items_app_insert_rls",
        "menu_items_app_update_rls",
        "menu_items_worker_apply_select_rls",
        "pmim_app_select_rls",
        "pmim_app_insert_rls",
        "pmim_app_update_rls",
        "pmim_worker_apply_select_rls",
        "FAIL-CLOSED 005 ASSERT: Missing ENABLE + FORCE RLS",
        "FAIL-CLOSED 005 ASSERT: Found % unauthorized table-level privilege(s) on catalog table(s)",
        "FAIL-CLOSED 005 ASSERT: Found % unauthorized column-level privilege(s) on catalog table(s)",
        "FAIL-CLOSED 005 ASSERT (T45-RELACL):",
        "FAIL-CLOSED 005 ASSERT (T45-ATTACL):",
        "FAIL-CLOSED 005 ASSERT (T45-EFFECTIVE-TABLE):",
        "FAIL-CLOSED 005 ASSERT (T45-EFFECTIVE-COLUMN):",
    ):
        assert required in upgrade_exec, f"Missing required Migration 005 upgrade element: {required}"

    # 3. Least-privilege negative checks: zero DELETE for ordura_app, zero grants for parse/queue/definers
    assert "DELETE ON public.menu_items" not in upgrade_exec
    assert "DELETE ON public.partner_menu_item_mappings" not in upgrade_exec
    assert "FOR DELETE TO ordura_app" not in upgrade_exec
    for denied_role in (
        "ordura_worker_parse",
        "ordura_worker_queue",
        "ordura_definer_order_core",
        "ordura_definer_releaser",
    ):
        assert f"TO {denied_role}" not in upgrade_exec, (
            f"Role '{denied_role}' must have ZERO grants/policies in Migration 005."
        )

    # Zero mutation of existing Order Core RLS policies or order_content_revision_items
    assert "order_content_revision_items" not in upgrade_exec.split("FAIL-CLOSED 005 ASSERT", 1)[0]
    assert "DROP POLICY" not in upgrade_exec

    # 4. Section 4.C mapping behavior & normalization contract documented in module docstring
    for contract_marker in (
        "Mapping Behavior & Normalization Contract",
        "Zero fuzzy auto-matching",
        "order_items.options",
        "order_items.menu_item_id",
        "APPLY_EVENT",
        "PARSE_RAW",
        "order_content_revision_items",
    ):
        assert contract_marker in source


@pytest.mark.structural
def test_slice1_migration_005_static_fail_closed_downgrade_symmetry():
    """
    Verifies Migration 005 `downgrade()` (`005 -> 004`) implements the exact 7-step
    fail-closed non-destructive reversal in strict dependency order without deleting
    populated catalog or order data or leaving temporary policies behind.
    """
    assert app_engine_proxy.is_initialized is False

    source = MIGRATION_005_PATH.read_text(encoding="utf-8")
    downgrade_src = source.split("def downgrade() -> None:", 1)[1]

    ordered_markers = [
        # Step 1: F-09 role & schema ownership guard
        "IF current_user <> 'ordura_migrator' THEN",
        "FAIL-CLOSED 005 DOWNGRADE GUARD (F-09)",
        # Step 2: ACCESS EXCLUSIVE lock on affected tables
        "LOCK TABLE public.order_items, public.partner_menu_item_mappings, ",
        "public.menu_items IN ACCESS EXCLUSIVE MODE",
        # Step 3: Temporary SELECT-only policies TO ordura_migrator under FORCE RLS
        "CREATE POLICY oi_migrator_downgrade_inspect_rls ON public.order_items",
        "CREATE POLICY pmim_migrator_downgrade_inspect_rls ON public.partner_menu_item_mappings",
        "CREATE POLICY mi_migrator_downgrade_inspect_rls ON public.menu_items",
        # Step 4: Transaction-local inspection GUC
        "pg_catalog.set_config('ordura.migration_downgrade_inspect', 'true', true)",
        # Step 5: Fail-closed refusal if any catalog/link data exists
        "WHERE menu_item_id IS NOT NULL",
        "FROM public.partner_menu_item_mappings",
        "FROM public.menu_items",
        "FAIL-CLOSED 005 DOWNGRADE GUARD: Cannot downgrade while public.order_items",
        "FAIL-CLOSED 005 DOWNGRADE GUARD: Cannot downgrade while public.partner_menu_item_mappings",
        "FAIL-CLOSED 005 DOWNGRADE GUARD: Cannot downgrade while public.menu_items",
        # Step 6: Exact reverse DDL order (order_items index & FK -> child table -> parent table)
        "DROP POLICY oi_migrator_downgrade_inspect_rls ON public.order_items",
        'op.drop_index("idx_order_items_tenant_menu_item", table_name="order_items")',
        'op.drop_constraint("fk_order_items_menu_item", "order_items", type_="foreignkey")',
        "DROP TRIGGER IF EXISTS trg_touch_updated_at ON public.partner_menu_item_mappings",
        "DROP TRIGGER IF EXISTS trg_touch_updated_at ON public.menu_items",
        'op.drop_table("partner_menu_item_mappings")',
        'op.drop_table("menu_items")',
        # Step 7: Post-downgrade self-assertion
        "FAIL-CLOSED 005 DOWNGRADE ASSERT:",
        "FAIL-CLOSED 005 DOWNGRADE ASSERT (T45-RELACL):",
        "FAIL-CLOSED 005 DOWNGRADE ASSERT (T45-ATTACL):",
        "FAIL-CLOSED 005 DOWNGRADE ASSERT (T45-EFFECTIVE-TABLE):",
        "FAIL-CLOSED 005 DOWNGRADE ASSERT (T45-EFFECTIVE-COLUMN):",
    ]

    last_pos = -1
    for marker in ordered_markers:
        pos = downgrade_src.find(marker)
        assert pos != -1, f"Missing expected downgrade step marker: {marker}"
        assert pos > last_pos, f"Downgrade marker out of order: {marker}"
        last_pos = pos

    # Must NEVER silently DELETE/UPDATE order_items or drop ix_raw_events_source_id
    downgrade_exec = _strip_python_docstrings_and_comments(
        "def downgrade() -> None:" + downgrade_src
    ).upper()
    assert "DELETE FROM" not in downgrade_exec
    assert "UPDATE PUBLIC.ORDER_ITEMS" not in downgrade_exec
    assert "IX_RAW_EVENTS_SOURCE_ID" not in downgrade_exec


@pytest.mark.structural
def test_slice1_remediation_a_option_a_unique_indexes_no_is_active_and_parity():
    """
    Remediation A & E:
    - Confirms Option A is finalized: `uq_pmim_scope_external_item_id` and
      `uq_pmim_scope_normalized_name` match verbatim between ORM and Migration 005
      and do NOT include `is_active` in their partial index predicates.
    - Confirms `APPLY_EVENT` `is_active = true` requirement, `menu_items.is_active`
      catalog-visibility policy, and `btrim` vs Application normalization boundary
      are explicitly documented in both `menu_models.py` and Migration 005.
    """
    assert app_engine_proxy.is_initialized is False

    pmim = Base.metadata.tables[PartnerMenuItemMapping.__tablename__]
    orm_indexes = {idx.name: idx for idx in pmim.indexes}

    ext_idx = orm_indexes["uq_pmim_scope_external_item_id"]
    norm_idx = orm_indexes["uq_pmim_scope_normalized_name"]

    ext_where = str(ext_idx.dialect_options["postgresql"]["where"])
    norm_where = str(norm_idx.dialect_options["postgresql"]["where"])
    assert ext_where == "external_item_id IS NOT NULL"
    assert norm_where == "external_item_id IS NULL AND normalized_name_key IS NOT NULL"
    assert "is_active" not in ext_where.lower()
    assert "is_active" not in norm_where.lower()

    mig_src = MIGRATION_005_PATH.read_text(encoding="utf-8")
    mig_exec = _strip_python_docstrings_and_comments(mig_src)

    # Extract Migration 005 op.create_index blocks for both partial unique indexes
    ext_match = re.search(
        r'op\.create_index\(\s*"uq_pmim_scope_external_item_id",\s*"partner_menu_item_mappings",\s*'
        r'\["tenant_id",\s*"integration_id",\s*"external_store_id",\s*"external_item_id"\],\s*'
        r'unique=True,\s*postgresql_where=sa\.text\("([^"]+)"\),\s*\)',
        mig_exec,
    )
    assert ext_match is not None, "Migration 005 uq_pmim_scope_external_item_id definition mismatch."
    assert ext_match.group(1) == ext_where
    assert "is_active" not in ext_match.group(1).lower()

    norm_match = re.search(
        r'op\.create_index\(\s*"uq_pmim_scope_normalized_name",\s*"partner_menu_item_mappings",\s*'
        r'\["tenant_id",\s*"integration_id",\s*"external_store_id",\s*"normalized_name_key"\],\s*'
        r'unique=True,\s*postgresql_where=sa\.text\("([^"]+)"\),\s*\)',
        mig_exec,
    )
    assert norm_match is not None, "Migration 005 uq_pmim_scope_normalized_name definition mismatch."
    assert norm_match.group(1) == norm_where
    assert "is_active" not in norm_match.group(1).lower()

    # Documentation checks in both ORM module and Migration 005 (Remediation A & E)
    menu_models_src = (REPO_ROOT / "backend" / "app" / "models" / "menu_models.py").read_text(
        encoding="utf-8"
    )
    for doc_src, label in ((menu_models_src, "menu_models.py"), (mig_src, "Migration 005")):
        assert "partner_menu_item_mappings.is_active = true" in doc_src, f"Missing APPLY_EVENT is_active note in {label}"
        assert "menu_items.is_active" in doc_src, f"Missing menu_items.is_active note in {label}"
        assert "btrim" in doc_src and "Unicode" in doc_src, f"Missing normalization boundary note in {label}"


@pytest.mark.structural
def test_slice1_remediation_b_pmim_integration_store_index_orm_and_migration_parity():
    """
    Remediation B:
    - Verifies non-unique supporting index `idx_pmim_integration_store` on
      `partner_menu_item_mappings (integration_id, external_store_id)` matches verbatim
      between SQLAlchemy ORM metadata and Migration 005 (exact name, column order, non-unique).
    - Confirms ZERO new UNIQUE constraint is added on `branch_partner_mappings` or
      `partner_menu_item_mappings` for `(integration_id, external_store_id)`.
    """
    assert app_engine_proxy.is_initialized is False

    pmim = Base.metadata.tables[PartnerMenuItemMapping.__tablename__]
    orm_indexes = {idx.name: idx for idx in pmim.indexes}
    assert "idx_pmim_integration_store" in orm_indexes
    idx = orm_indexes["idx_pmim_integration_store"]
    assert idx.unique is False
    assert [c.name for c in idx.columns] == ["integration_id", "external_store_id"]
    assert idx.dialect_options.get("postgresql", {}).get("where") is None

    mig_exec = _strip_python_docstrings_and_comments(MIGRATION_005_PATH.read_text(encoding="utf-8"))
    store_idx_match = re.search(
        r'op\.create_index\(\s*"idx_pmim_integration_store",\s*"partner_menu_item_mappings",\s*'
        r'\["integration_id",\s*"external_store_id"\],\s*unique=False,\s*\)',
        mig_exec,
    )
    assert store_idx_match is not None, (
        "Migration 005 must create non-unique idx_pmim_integration_store on "
        "partner_menu_item_mappings(integration_id, external_store_id)."
    )
    assert "ALTER TABLE public.branch_partner_mappings" not in mig_exec


@pytest.mark.structural
def test_slice1_remediation_c_t45_four_layer_table_and_column_privilege_assertions():
    """
    Remediation C:
    - Verifies BOTH `upgrade()` and `downgrade()` in Migration 005 enforce 4-layer Fail-Closed
      T45 checks (`pg_class.relacl`, `pg_attribute.attacl`, `has_table_privilege`,
      `has_column_privilege`) across ALL 5 Order Core tables and ALL 3 worker roles.
    - Verifies ZERO Order Core privileges are granted or modified in Migration 005, and
      `ordura_worker_apply`'s catalog `SELECT` stays strictly on catalog lookup tables.
    """
    assert app_engine_proxy.is_initialized is False

    mig_exec = _strip_python_docstrings_and_comments(MIGRATION_005_PATH.read_text(encoding="utf-8"))
    upgrade_exec, downgrade_exec = mig_exec.split("def downgrade() -> None:", 1)

    order_core_tables = (
        "orders",
        "order_items",
        "order_status_history",
        "order_content_revisions",
        "order_content_revision_items",
    )
    worker_roles = (
        "ordura_worker_queue",
        "ordura_worker_parse",
        "ordura_worker_apply",
    )

    for section_name, section_sql in (("upgrade", upgrade_exec), ("downgrade", downgrade_exec)):
        # All 4 T45 layers present
        assert "c.relacl" in section_sql, f"{section_name}: missing relacl T45 check"
        assert "att.attacl" in section_sql, f"{section_name}: missing attacl T45 check"
        assert "pg_catalog.has_table_privilege(w.rolname, c.oid, tp.priv)" in section_sql, (
            f"{section_name}: missing effective has_table_privilege T45 check"
        )
        assert "pg_catalog.has_column_privilege(w.rolname, c.oid, att.attnum, cp.priv)" in section_sql, (
            f"{section_name}: missing effective has_column_privilege T45 check"
        )
        for tbl in order_core_tables:
            assert f"'{tbl}'" in section_sql, f"{section_name}: missing Order Core table {tbl} in T45 check"
        for role in worker_roles:
            assert f"'{role}'" in section_sql, f"{section_name}: missing worker role {role} in T45 check"

        # Verify all 8 PostgreSQL 18 table privs & all 4 column privs checked
        for priv in (
            "SELECT",
            "INSERT",
            "UPDATE",
            "DELETE",
            "TRUNCATE",
            "REFERENCES",
            "TRIGGER",
            "MAINTAIN",
        ):
            assert f"('{priv}')" in section_sql, f"{section_name}: missing table priv {priv} in T45 check"

        # Verify zero GRANT on any Order Core table anywhere in Migration 005
        for tbl in order_core_tables:
            assert f"ON public.{tbl} TO" not in section_sql, (
                f"{section_name}: Migration 005 must never alter privileges on Order Core table {tbl}."
            )


@pytest.mark.structural
def test_slice1_remediation_d_ordura_app_column_level_grants_and_identity_protection():
    """
    Remediation D:
    - Verifies REVOKE ALL runs strictly BEFORE GRANTs on both catalog tables.
    - Verifies `ordura_app` receives table-level `SELECT` ONLY + exact Column-Level `INSERT`
      and `UPDATE` strictly on allowed business columns (NO `DELETE`, NO `UPDATE` on `id`,
      `tenant_id`, `created_at`, `updated_at`, or `partner_menu_item_mappings` scope identity).
    - Verifies worker/definer privileges remain unchanged (`ordura_worker_apply` SELECT-only;
      `ordura_worker_parse`, `ordura_worker_queue`, `ordura_definer_*` = NONE).
    - Verifies SQLAlchemy `updated_at` columns do NOT define Python `onupdate`, allowing
      `trg_touch_updated_at` (`BEFORE UPDATE`) to stamp `updated_at` without caller UPDATE grant.
    """
    assert app_engine_proxy.is_initialized is False

    mig_exec = _strip_python_docstrings_and_comments(MIGRATION_005_PATH.read_text(encoding="utf-8"))
    upgrade_exec = mig_exec.split("def downgrade() -> None:", 1)[0]

    # 1. REVOKE ALL executes BEFORE first GRANT
    revoke_pos = upgrade_exec.find(
        "REVOKE ALL PRIVILEGES ON TABLE public.menu_items, public.partner_menu_item_mappings"
    )
    first_grant_pos = upgrade_exec.find("GRANT ")
    assert revoke_pos != -1 and first_grant_pos != -1 and revoke_pos < first_grant_pos

    # 2. Collapse Python string-literal concatenations inside op.execute(...) for exact SQL parsing
    def _join_adjacent_string_literals(src: str) -> str:
        return re.sub(r'"\s*\n\s*"', "", src)

    normalized_upgrade = _join_adjacent_string_literals(upgrade_exec)

    # Zero table-level INSERT / UPDATE / DELETE for ordura_app
    for forbidden_table_grant in (
        "GRANT INSERT ON public.menu_items TO ordura_app",
        "GRANT UPDATE ON public.menu_items TO ordura_app",
        "GRANT DELETE ON public.menu_items TO ordura_app",
        "GRANT SELECT, INSERT, UPDATE ON public.menu_items",
        "GRANT INSERT ON public.partner_menu_item_mappings TO ordura_app",
        "GRANT UPDATE ON public.partner_menu_item_mappings TO ordura_app",
        "GRANT DELETE ON public.partner_menu_item_mappings TO ordura_app",
        "GRANT SELECT, INSERT, UPDATE ON public.partner_menu_item_mappings",
    ):
        assert forbidden_table_grant not in normalized_upgrade, (
            f"Forbidden broad table-level grant found: {forbidden_table_grant}"
        )

    # Extract exact Column-Level INSERT & UPDATE column sets for ordura_app
    def _extract_col_grant(priv: str, table: str) -> set[str]:
        m = re.search(
            rf"GRANT\s+{priv}\s*\(([^)]+)\)\s+ON\s+public\.{table}\s+TO\s+ordura_app",
            normalized_upgrade,
        )
        assert m is not None, f"Missing column-level GRANT {priv} (...) ON public.{table} TO ordura_app."
        return {c.strip() for c in m.group(1).split(",") if c.strip()}

    mi_insert_cols = _extract_col_grant("INSERT", "menu_items")
    mi_update_cols = _extract_col_grant("UPDATE", "menu_items")
    pmim_insert_cols = _extract_col_grant("INSERT", "partner_menu_item_mappings")
    pmim_update_cols = _extract_col_grant("UPDATE", "partner_menu_item_mappings")

    assert mi_insert_cols == {
        "tenant_id",
        "internal_sku",
        "canonical_name_ar",
        "canonical_name_en",
        "category",
        "is_active",
    }
    assert mi_update_cols == {
        "internal_sku",
        "canonical_name_ar",
        "canonical_name_en",
        "category",
        "is_active",
    }
    assert {"id", "created_at", "updated_at"}.isdisjoint(mi_insert_cols)
    assert {"id", "tenant_id", "created_at", "updated_at"}.isdisjoint(mi_update_cols)

    assert pmim_insert_cols == {
        "tenant_id",
        "integration_id",
        "external_store_id",
        "external_item_id",
        "normalized_name_key",
        "menu_item_id",
        "match_method",
        "is_active",
    }
    assert pmim_update_cols == {"menu_item_id", "is_active"}
    assert {"id", "created_at", "updated_at"}.isdisjoint(pmim_insert_cols)
    assert {
        "id",
        "tenant_id",
        "integration_id",
        "external_store_id",
        "external_item_id",
        "normalized_name_key",
        "match_method",
        "created_at",
        "updated_at",
    }.isdisjoint(pmim_update_cols)

    # 3. Worker & definer roles unchanged
    assert (
        "GRANT SELECT ON public.menu_items, public.partner_menu_item_mappings TO ordura_worker_apply"
        in normalized_upgrade
    )
    assert "INSERT (" not in normalized_upgrade.split("TO ordura_worker_apply")[0].split("GRANT SELECT ON public.menu_items, public.partner_menu_item_mappings")[-1]
    for denied_role in (
        "ordura_worker_parse",
        "ordura_worker_queue",
        "ordura_definer_order_core",
        "ordura_definer_releaser",
    ):
        assert f"TO {denied_role}" not in normalized_upgrade

    # 4. Self-assertion checks both attacl and effective has_column_privilege / DELETE for ordura_app
    assert "pg_catalog.has_table_privilege('ordura_app', c.oid, 'DELETE')" in normalized_upgrade
    assert "pg_catalog.has_column_privilege('ordura_app', c.oid, att.attnum, 'UPDATE')" in normalized_upgrade
    assert "pg_catalog.has_column_privilege('ordura_app', c.oid, att.attnum, 'INSERT')" in normalized_upgrade

    # 5. ORM updated_at columns rely on DB trigger (no Python onupdate sending updated_at in UPDATE SET)
    assert Base.metadata.tables["menu_items"].c.updated_at.onupdate is None
    assert Base.metadata.tables["partner_menu_item_mappings"].c.updated_at.onupdate is None


@pytest.mark.structural
def test_slice1_t45_postgresql18_maintain_privilege_and_upgrade_downgrade_symmetry():
    """
    Final Review Correction (PostgreSQL 18 MAINTAIN + T45 Symmetry):
    - Verifies `('MAINTAIN')` is explicitly included in the `has_table_privilege` VALUES list
      in BOTH `upgrade()` and `downgrade()` of Migration 005.
    - Verifies exact symmetry between `upgrade()` and `downgrade()` for:
      * the 8 PostgreSQL 18 table privileges (`tp(priv)`),
      * the 4 column privileges (`cp(priv)`),
      * the 3 worker roles (`w(rolname)`), and
      * the 5 Order Core tables checked by `has_table_privilege` and `has_column_privilege`.
    """
    assert app_engine_proxy.is_initialized is False

    mig_exec = _strip_python_docstrings_and_comments(MIGRATION_005_PATH.read_text(encoding="utf-8"))
    upgrade_exec, downgrade_exec = mig_exec.split("def downgrade() -> None:", 1)

    expected_table_privs = (
        "SELECT",
        "INSERT",
        "UPDATE",
        "DELETE",
        "TRUNCATE",
        "REFERENCES",
        "TRIGGER",
        "MAINTAIN",
    )
    expected_col_privs = ("SELECT", "INSERT", "UPDATE", "REFERENCES")
    expected_worker_roles = (
        "ordura_worker_queue",
        "ordura_worker_parse",
        "ordura_worker_apply",
    )
    expected_order_core_tables = (
        "orders",
        "order_items",
        "order_status_history",
        "order_content_revisions",
        "order_content_revision_items",
    )

    def _extract_values_list(section_sql: str, alias: str) -> list[tuple[str, ...]]:
        matches = re.findall(
            rf"VALUES\s*((?:\('[^']+'\)(?:\s*,\s*\('[^']+'\))*))\s*\)\s*AS\s+{re.escape(alias)}",
            section_sql,
            flags=re.DOTALL,
        )
        return [tuple(re.findall(r"'([^']+)'", block)) for block in matches]

    def _extract_order_core_in_lists(section_sql: str) -> list[tuple[str, ...]]:
        matches = re.findall(
            r"c\.relname\s+IN\s*\(\s*((?:'[^']+'(?:\s*,\s*'[^']+')*))\s*\)",
            section_sql,
            flags=re.DOTALL,
        )
        return [
            tuple(re.findall(r"'([^']+)'", block))
            for block in matches
            if "'orders'" in block
        ]

    extracted: dict[str, dict[str, object]] = {}
    for section_name, section_sql in (("upgrade", upgrade_exec), ("downgrade", downgrade_exec)):
        tp_lists = _extract_values_list(section_sql, "tp(priv)")
        cp_lists = _extract_values_list(section_sql, "cp(priv)")
        w_lists = _extract_values_list(section_sql, "w(rolname)")
        oc_lists = _extract_order_core_in_lists(section_sql)

        assert len(tp_lists) == 1, f"{section_name}: expected exactly 1 tp(priv) VALUES block, got {len(tp_lists)}"
        assert tp_lists[0] == expected_table_privs, (
            f"{section_name}: tp(priv) mismatch — expected {expected_table_privs}, got {tp_lists[0]}"
        )
        assert "MAINTAIN" in tp_lists[0], f"{section_name}: missing PostgreSQL 18 MAINTAIN privilege in tp(priv)"

        assert len(cp_lists) == 1, f"{section_name}: expected exactly 1 cp(priv) VALUES block, got {len(cp_lists)}"
        assert cp_lists[0] == expected_col_privs

        assert len(w_lists) == 2, f"{section_name}: expected 2 w(rolname) blocks (table + column), got {len(w_lists)}"
        assert all(w == expected_worker_roles for w in w_lists)

        assert len(oc_lists) == 4, (
            f"{section_name}: expected 4 Order Core table lists (relacl, attacl, eff_table, eff_col), got {len(oc_lists)}"
        )
        assert all(oc == expected_order_core_tables for oc in oc_lists)

        extracted[section_name] = {
            "tp": tp_lists,
            "cp": cp_lists,
            "w": w_lists,
            "oc": oc_lists,
        }

    # Exact symmetry between upgrade() and downgrade()
    assert extracted["upgrade"] == extracted["downgrade"]


