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
)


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
    """Verify composite FK, store ID reusability ban, and partial unique index on active branches."""
    table = Base.metadata.tables["branch_partner_mappings"]
    constraint_names = {c.name for c in table.constraints if c.name}
    index_names = {idx.name for idx in table.indexes}
    fk_constraints = {c.name: c for c in table.foreign_key_constraints}

    # Composite Foreign Key: (tenant_id, branch_id) -> (branches.tenant_id, branches.id)
    assert "fk_branch_partner_branch" in fk_constraints
    fk_branch = fk_constraints["fk_branch_partner_branch"]
    assert [col.name for col in fk_branch.columns] == ["tenant_id", "branch_id"]
    assert [elem.target_fullname for elem in fk_branch.elements] == [
        "branches.tenant_id",
        "branches.id",
    ]

    # Store ID Reusability Ban: UNIQUE(delivery_partner_id, external_store_id)
    assert "uq_branch_partner_external_store" in constraint_names

    # Duplicate branch-partner prevention
    assert "uq_branch_partner_branch_partner" in constraint_names

    # Single active branch mapping per tenant per delivery partner
    assert "uq_branch_partner_active_tenant" in index_names
    active_idx = next(idx for idx in table.indexes if idx.name == "uq_branch_partner_active_tenant")
    assert active_idx.unique is True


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

