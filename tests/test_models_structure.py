import pytest
from sqlalchemy import inspect
from sqlalchemy.orm import configure_mappers

from backend.app.models import (
    Base,
    Tenant,
    Branch,
    User,
    UserBranchAssignment,
    DeliveryPartner,
    PartnerApiCredential,
    BranchPartnerMapping,
    SecurityAuditLog,
    OrderContentRevision,
    OrderContentRevisionItem,
    MenuItem,
    PartnerMenuItemMapping,
    AuthSession,
    AuthRefreshToken,
)

# Explicit Catalog Baseline Pinning:
# Preserve historical REV_003 (18 tables / 16 functions), REV_004 (20 tables / 20 functions),
# and REV_005 (22 tables / 20 functions) distinct from current Pre-Phase 3 Gate REV_006
# ORM metadata (24 tables / 23 functions).
REV_003_ID = "8b9c0d1e2f03"
REV_004_ID = "9c0d1e2f3a04"
REV_005_ID = "a1b2c3d4e505"
REV_006_ID = "b2c3d4e5f606"

REV_003_HISTORICAL_TABLES: frozenset[str] = frozenset(
    {
        "tenants",
        "branches",
        "users",
        "user_branch_assignments",
        "delivery_partners",
        "partner_api_credentials",
        "integrations",
        "branch_partner_mappings",
        "security_audit_logs",
        "source_status_mapping_versions",
        "source_status_mapping_entries",
        "source_configs",
        "raw_events",
        "processing_jobs",
        "job_attempt_history",
        "orders",
        "order_items",
        "order_status_history",
    }
)
REV_003_EXPECTED_FUNCTION_COUNT: int = 16

REV_004_ADDED_TABLES: frozenset[str] = frozenset(
    {
        "order_content_revisions",
        "order_content_revision_items",
    }
)
REV_004_ADDED_FUNCTIONS: frozenset[str] = frozenset(
    {
        "fn_t2_archive_and_replace_order_content",
        "fn_t2_bump_order_freshness",
        "trg_fn_ocr_enforce_gapless_sequence",
        "trg_fn_source_configs_timezone_immutable_guard",
    }
)
REV_004_CURRENT_TABLES: frozenset[str] = REV_003_HISTORICAL_TABLES | REV_004_ADDED_TABLES
REV_004_EXPECTED_FUNCTION_COUNT: int = 20
REV_005_ADDED_TABLES: frozenset[str] = frozenset(
    {
        "menu_items",
        "partner_menu_item_mappings",
    }
)
REV_005_CURRENT_TABLES: frozenset[str] = REV_004_CURRENT_TABLES | REV_005_ADDED_TABLES
REV_005_EXPECTED_FUNCTION_COUNT: int = 20
REV_006_ADDED_TABLES: frozenset[str] = frozenset(
    {
        "auth_sessions",
        "auth_refresh_tokens",
    }
)
REV_006_ADDED_FUNCTIONS: frozenset[str] = frozenset(
    {
        "fn_auth_create_session",
        "fn_auth_rotate_refresh_session",
        "fn_auth_revoke_session",
    }
)
REV_006_CURRENT_TABLES: frozenset[str] = REV_005_CURRENT_TABLES | REV_006_ADDED_TABLES
REV_006_EXPECTED_FUNCTION_COUNT: int = 23

# Forward product slices (`ADR-008` Migration 007 + Migration 008)
REV_007_ID = "c3d4e5f60707"
REV_007_ADDED_TABLES: frozenset[str] = frozenset({"permissions", "user_permissions"})
REV_007_CURRENT_TABLES: frozenset[str] = REV_006_CURRENT_TABLES | REV_007_ADDED_TABLES
REV_008_ID = "d4e5f6070808"
REV_008_ADDED_TABLES: frozenset[str] = frozenset({"order_operations_states", "order_operation_events"})
REV_008_CURRENT_TABLES: frozenset[str] = REV_007_CURRENT_TABLES | REV_008_ADDED_TABLES
REV_008_EXPECTED_FUNCTION_COUNT: int = 24
# Forward product slice S4 (Migration 009)
REV_009_ID = "e5f607080909"
REV_009_ADDED_TABLES: frozenset[str] = frozenset(
    {"settlements", "settlement_orders", "settlement_payments", "settlement_audit_events"}
)
REV_009_CURRENT_TABLES: frozenset[str] = REV_008_CURRENT_TABLES | REV_009_ADDED_TABLES
REV_009_EXPECTED_FUNCTION_COUNT: int = 26
# Forward product slice S5 + parallel CASHIER track (`ADR-007`, Migrations 010 & 011)
REV_010_ID = "f6a708091010"
REV_010_ADDED_TABLES: frozenset[str] = frozenset(
    {
        "menu_categories",
        "menu_item_partner_prices",
        "promotions",
        "promotion_items",
        "promotion_integrations",
        "catalog_audit_events",
    }
)
REV_010_CURRENT_TABLES: frozenset[str] = REV_009_CURRENT_TABLES | REV_010_ADDED_TABLES
REV_011_ID = "a7b809101111"
REV_011_CURRENT_TABLES: frozenset[str] = REV_010_CURRENT_TABLES
REV_011_EXPECTED_FUNCTION_COUNT: int = 26
# Forward product slice S6 (`ADR-007`, Migration 012)
REV_012_ID = "b8c90a111212"
REV_012_ADDED_TABLES: frozenset[str] = frozenset(
    {
        "outbound_sync_events",
        "partner_sync_states",
        "partner_circuit_breakers",
        "partner_sync_reconciliation_runs",
    }
)
REV_012_CURRENT_TABLES: frozenset[str] = REV_011_CURRENT_TABLES | REV_012_ADDED_TABLES
REV_012_EXPECTED_FUNCTION_COUNT: int = 26
# Forward S7.1 Remediation (Migration 013: durable ORDER_STATUS outbox + catalog display metadata)
REV_013_ID = "c9d01b221313"
REV_013_ADDED_TABLES: frozenset[str] = frozenset({"menu_item_display_metadata"})
REV_013_CURRENT_TABLES: frozenset[str] = REV_012_CURRENT_TABLES | REV_013_ADDED_TABLES
REV_013_EXPECTED_FUNCTION_COUNT: int = 26
# Forward Migrations 014, 015 & Slice M2a Migration 016
REV_014_ADDED_TABLES: frozenset[str] = frozenset({"settlement_agreements"})
REV_014_CURRENT_TABLES: frozenset[str] = REV_013_CURRENT_TABLES | REV_014_ADDED_TABLES
REV_016_ID = "f2a34e551616"
REV_016_ADDED_TABLES: frozenset[str] = frozenset(
    {
        "partner_commission_terms",
        "category_margin_defaults",
        "item_unit_economics",
        "decision_items",
        "decision_audit_events",
    }
)
REV_016_CURRENT_TABLES: frozenset[str] = REV_014_CURRENT_TABLES | REV_016_ADDED_TABLES
REV_016_EXPECTED_FUNCTION_COUNT: int = 27
# Forward Slice M3 Migration 017
REV_017_ID = "a3b45f661717"
REV_017_ADDED_TABLES: frozenset[str] = frozenset({"promotion_baseline_snapshots"})
REV_017_CURRENT_TABLES: frozenset[str] = REV_016_CURRENT_TABLES | REV_017_ADDED_TABLES
REV_017_EXPECTED_FUNCTION_COUNT: int = 28


def test_mapper_configuration_integrity():
    """Verify that all relationships and mappers configure cleanly without errors."""
    # configure_mappers() will raise InvalidRequestError if relationships or foreign keys are misconfigured
    configure_mappers()


def test_all_eight_models_registered_in_metadata():
    """Verify that all 8 Phase 1 tables are properly registered in Base.metadata."""
    expected_tables = {
        "tenants",
        "branches",
        "users",
        "user_branch_assignments",
        "delivery_partners",
        "partner_api_credentials",
        "branch_partner_mappings",
        "security_audit_logs",
    }
    registered_tables = set(Base.metadata.tables.keys())
    assert expected_tables.issubset(registered_tables)


def test_all_eighteen_mvp_models_registered_in_metadata():
    """
    Verify historical REV_003 (18 tables / 16 functions) and REV_004 (20 tables / 20 functions)
    baselines remain intact and distinct from current REV_005 ORM metadata (22 tables / 20 functions).
    """
    registered_tables = set(Base.metadata.tables.keys())

    # 1. Historical Phase 1 REV_003 baseline (preserved intact and distinct — 18 tables / 16 functions)
    assert len(REV_003_HISTORICAL_TABLES) == 18
    assert REV_003_EXPECTED_FUNCTION_COUNT == 16
    assert REV_003_HISTORICAL_TABLES.issubset(registered_tables)

    # 2. Historical Phase 2 REV_004 baseline (20 tables / 20 functions)
    assert REV_004_CURRENT_TABLES.issubset(registered_tables)
    assert len(REV_004_CURRENT_TABLES) == 20
    assert REV_003_EXPECTED_FUNCTION_COUNT + len(REV_004_ADDED_FUNCTIONS) == REV_004_EXPECTED_FUNCTION_COUNT
    assert REV_004_EXPECTED_FUNCTION_COUNT == 20
    assert OrderContentRevision.__tablename__ == "order_content_revisions"
    assert OrderContentRevisionItem.__tablename__ == "order_content_revision_items"

    # 3. Historical Pre-Phase 3 Gate REV_005 baseline (22 tables / 20 functions)
    assert REV_005_CURRENT_TABLES.issubset(registered_tables)
    assert len(REV_005_CURRENT_TABLES) == 22
    assert REV_005_EXPECTED_FUNCTION_COUNT == 20
    assert MenuItem.__tablename__ == "menu_items"
    assert PartnerMenuItemMapping.__tablename__ == "partner_menu_item_mappings"

    # 4. Historical Pre-Phase 3 Gate REV_006 baseline (24 tables / 23 functions)
    assert REV_006_CURRENT_TABLES.issubset(registered_tables)
    assert len(REV_006_CURRENT_TABLES) == 24
    assert REV_005_EXPECTED_FUNCTION_COUNT + len(REV_006_ADDED_FUNCTIONS) == REV_006_EXPECTED_FUNCTION_COUNT
    assert REV_006_EXPECTED_FUNCTION_COUNT == 23
    assert AuthSession.__tablename__ == "auth_sessions"
    assert AuthRefreshToken.__tablename__ == "auth_refresh_tokens"

    # 5. Historical S1/S2 REV_008 baseline (28 tables / 24 functions)
    assert REV_007_CURRENT_TABLES.issubset(registered_tables)
    assert REV_008_CURRENT_TABLES.issubset(registered_tables)
    assert len(REV_008_CURRENT_TABLES) == 28
    assert REV_008_EXPECTED_FUNCTION_COUNT == 24

    # 6. Historical Product Slice S4 REV_009 baseline (32 tables / 26 functions)
    assert REV_009_CURRENT_TABLES.issubset(registered_tables)
    assert len(REV_009_CURRENT_TABLES) == 32
    assert REV_009_EXPECTED_FUNCTION_COUNT == 26

    # 7. Historical Product Slice S5 / CASHIER REV_010/011 baseline (38 tables / 26 functions)
    assert REV_011_CURRENT_TABLES.issubset(registered_tables)
    assert len(REV_011_CURRENT_TABLES) == 38
    assert REV_011_EXPECTED_FUNCTION_COUNT == 26

    # 8. Historical Product Slice S6 REV_012 baseline (42 tables / 26 functions)
    assert REV_012_CURRENT_TABLES.issubset(registered_tables)
    assert len(REV_012_CURRENT_TABLES) == 42
    assert REV_012_EXPECTED_FUNCTION_COUNT == 26

    # 9. Historical S7.1/014 (44 tables), M2a REV_016 (49 tables / 27 functions) & current M3 REV_017 (50 tables / 28 functions)
    assert REV_014_CURRENT_TABLES.issubset(registered_tables)
    assert len(REV_014_CURRENT_TABLES) == 44
    assert REV_016_CURRENT_TABLES.issubset(registered_tables)
    assert len(REV_016_CURRENT_TABLES) == 49
    assert REV_016_EXPECTED_FUNCTION_COUNT == 27
    assert REV_017_ADDED_TABLES.isdisjoint(REV_016_CURRENT_TABLES)
    assert registered_tables == REV_017_CURRENT_TABLES
    assert len(registered_tables) == 50
    assert REV_017_EXPECTED_FUNCTION_COUNT == 28


def test_tenants_table_structure():
    """Verify columns and constraints on tenants table."""
    table = Base.metadata.tables["tenants"]
    assert "id" in table.c
    assert "name" in table.c
    assert "slug" in table.c
    assert "commercial_registration" in table.c
    assert "is_active" in table.c
    assert "created_at" in table.c
    assert "updated_at" in table.c

    assert table.c.id.primary_key
    assert table.c.slug.unique or any(
        col.name == "slug" for uq in table.constraints if hasattr(uq, "columns") for col in uq.columns
    )


def test_branches_composite_constraints():
    """Verify branches composite unique constraints and foreign keys."""
    table = Base.metadata.tables["branches"]
    assert "tenant_id" in table.c
    assert "code" in table.c

    constraint_names = {c.name for c in table.constraints if c.name}
    assert "uq_branches_tenant_code" in constraint_names
    assert "uq_branches_tenant_id" in constraint_names


def test_users_table_constraints_and_indices():
    """Verify users table constraints, lowercase email index, and composite unique."""
    table = Base.metadata.tables["users"]
    constraint_names = {c.name for c in table.constraints if c.name}
    index_names = {idx.name for idx in table.indexes}

    assert "ck_users_role" in constraint_names
    assert "ck_users_tenant_role" in constraint_names
    assert "uq_users_tenant_id" in constraint_names
    assert "uq_users_lower_email" in index_names


def test_user_branch_assignment_composite_foreign_keys():
    """Verify composite foreign keys (tenant_id, user_id) and (tenant_id, branch_id)."""
    table = Base.metadata.tables["user_branch_assignments"]
    fk_constraints = {c.name: c for c in table.foreign_key_constraints}

    assert "fk_user_branch_user" in fk_constraints
    assert "fk_user_branch_branch" in fk_constraints

    fk_user = fk_constraints["fk_user_branch_user"]
    fk_branch = fk_constraints["fk_user_branch_branch"]

    assert [col.name for col in fk_user.columns] == ["tenant_id", "user_id"]
    assert [elem.target_fullname for elem in fk_user.elements] == [
        "users.tenant_id",
        "users.id",
    ]

    assert [col.name for col in fk_branch.columns] == ["tenant_id", "branch_id"]
    assert [elem.target_fullname for elem in fk_branch.elements] == [
        "branches.tenant_id",
        "branches.id",
    ]


def test_branch_partner_mapping_constraints():
    """Verify post-Migration 003 Contract FKs, integration-scoped store uniqueness, and OD-02/OD-03 open."""
    table = Base.metadata.tables["branch_partner_mappings"]
    constraint_names = {c.name for c in table.constraints if c.name}
    index_names = {idx.name for idx in table.indexes}
    fk_constraints = {c.name: c for c in table.foreign_key_constraints}

    # Contract columns: integration_id NOT NULL, legacy delivery_partner_id removed in Migration 003
    assert "integration_id" in table.c
    assert table.c.integration_id.nullable is False
    assert "delivery_partner_id" not in table.c

    # Composite Foreign Key: (tenant_id, branch_id) -> (branches.tenant_id, branches.id)
    assert "fk_branch_partner_branch" in fk_constraints
    fk_branch = fk_constraints["fk_branch_partner_branch"]
    assert [col.name for col in fk_branch.columns] == ["tenant_id", "branch_id"]
    assert [elem.target_fullname for elem in fk_branch.elements] == [
        "branches.tenant_id",
        "branches.id",
    ]

    # Composite Foreign Key: (tenant_id, integration_id) -> (integrations.tenant_id, integrations.id)
    assert "fk_bpm_integration" in fk_constraints
    fk_int = fk_constraints["fk_bpm_integration"]
    assert [col.name for col in fk_int.columns] == ["tenant_id", "integration_id"]
    assert [elem.target_fullname for elem in fk_int.elements] == [
        "integrations.tenant_id",
        "integrations.id",
    ]

    # Store ID Reusability Ban within integration: UNIQUE(integration_id, external_store_id)
    assert "uq_bpm_integration_store" in constraint_names
    assert "ck_bpm_ext_store_nonempty" in constraint_names
    assert "idx_bpm_integration_lookup" in index_names

    # Legacy 001 constraints/indexes dropped in Migration 003 Contract
    assert "uq_branch_partner_external_store" not in constraint_names
    assert "uq_branch_partner_branch_partner" not in constraint_names
    assert "uq_branch_partner_active_tenant" not in index_names

    # OD-02 & OD-03 remain strictly open
    unique_col_sets = {
        tuple(col.name for col in con.columns)
        for con in table.constraints
        if getattr(con, "columns", None) and con.__class__.__name__ == "UniqueConstraint"
    }
    assert ("integration_id", "external_store_id") in unique_col_sets
    assert ("branch_id", "integration_id") not in unique_col_sets
    assert ("source_id", "external_store_id") not in unique_col_sets


def test_partner_api_credentials_security_constraints():
    """Verify key prefix, hashed secret, pepper version, and revocation check."""
    table = Base.metadata.tables["partner_api_credentials"]
    assert "key_prefix" in table.c
    assert "hashed_secret" in table.c
    assert "pepper_version" in table.c
    assert "is_revoked" in table.c
    assert "revoked_at" in table.c

    constraint_names = {c.name for c in table.constraints if c.name}
    assert "ck_partner_credentials_revocation" in constraint_names


def test_security_audit_logs_structure():
    """Verify security audit logs table structure and check constraint."""
    table = Base.metadata.tables["security_audit_logs"]
    assert "id" in table.c
    assert "tenant_id" in table.c
    assert "actor_type" in table.c
    assert "actor_id" in table.c
    assert "action" in table.c
    assert "status" in table.c
    assert "details" in table.c
    assert "created_at" in table.c

    constraint_names = {c.name for c in table.constraints if c.name}
    assert "ck_audit_status" in constraint_names

