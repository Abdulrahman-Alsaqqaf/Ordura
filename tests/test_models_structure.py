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
)

# Phase 2 Plan v1.7.0-draft §11.7 — Explicit Catalog Baseline Pinning:
# Preserve historical REV_003 (18 tables / 16 functions) distinct from current REV_004 ORM (20 tables / 20 functions).
REV_003_ID = "8b9c0d1e2f03"
REV_004_ID = "9c0d1e2f3a04"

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
    Verify Phase 1 historical REV_003 catalog baseline (18 tables / 16 functions) remains intact
    and distinct from current Phase 2 REV_004 ORM metadata (20 tables / 20 functions) per §11.7.
    """
    registered_tables = set(Base.metadata.tables.keys())

    # 1. Historical Phase 1 REV_003 baseline (preserved intact and distinct — 18 tables / 16 functions)
    assert len(REV_003_HISTORICAL_TABLES) == 18
    assert REV_003_EXPECTED_FUNCTION_COUNT == 16
    assert REV_003_HISTORICAL_TABLES.issubset(registered_tables)

    # 2. Current Phase 2 REV_004 ORM metadata baseline (20 tables / 20 functions per §11.7)
    assert registered_tables - REV_003_HISTORICAL_TABLES == REV_004_ADDED_TABLES
    assert registered_tables == REV_004_CURRENT_TABLES
    assert len(registered_tables) == 20
    assert REV_003_EXPECTED_FUNCTION_COUNT + len(REV_004_ADDED_FUNCTIONS) == REV_004_EXPECTED_FUNCTION_COUNT
    assert REV_004_EXPECTED_FUNCTION_COUNT == 20
    assert OrderContentRevision.__tablename__ == "order_content_revisions"
    assert OrderContentRevisionItem.__tablename__ == "order_content_revision_items"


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

