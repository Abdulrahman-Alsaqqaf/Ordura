"""
ORDURA Multi-Tenant Row-Level Security (RLS) & Physical Constraint Integration Tests.

Verifies:
1. Role Verification: Session switches locally to `ordura_app` (NOSUPERUSER, NOBYPASSRLS).
2. Fail-Closed Enforcement: 0 rows returned across all 6 isolated tables without context.
3. Cross-Tenant Isolation: Tenant A sees only own data; cannot view, modify, or insert Tenant B data.
4. Platform Super Admin Access: `ordura.is_platform_admin = 'true'` grants cross-tenant visibility.
5. Composite FK Guardrail: Assigning user from Tenant A to branch of Tenant B is blocked.
6. Auth Email Deadlock Resolution: `ordura.auth_email` resolves specific user by email (case-insensitive).
7. Partner Webhook Mapping & Store Rules:
   - `ordura.current_partner_id` restricts branch partner mappings to calling partner.
   - Single active branch mapping per restaurant per delivery partner (`uq_branch_partner_active_tenant`).
   - Store ID reusability ban (`uq_branch_partner_external_store`).
8. Security Audit Logs Immutability:
   - Append-only INSERT succeeds under `ordura_app`.
   - Read access is tenant-isolated.
   - UPDATE and DELETE are blocked by `trg_security_audit_logs_immutable`.

Guarantees 100% transactional rollback so database remains completely empty (0 rows).
"""

from dataclasses import dataclass
import uuid
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.core.config import settings
from backend.app.core.rls import (
    APP_ROLE_NAME,
    clear_rls_context,
    set_auth_email_context,
    set_partner_context,
    set_platform_admin_context,
    set_tenant_context,
    switch_to_app_role,
)
from backend.app.models import (
    Branch,
    BranchPartnerMapping,
    DeliveryPartner,
    SecurityAuditLog,
    Tenant,
    User,
    UserBranchAssignment,
)
from tests.db_guard import (
    assert_safe_live_db,
    assert_safe_test_db_url,
    get_allowed_functional_effective_users,
    get_allowed_functional_session_users,
    get_expected_isolated_port,
)


@dataclass
class RlsTestData:
    tenant_a_id: uuid.UUID
    tenant_b_id: uuid.UUID
    branch_a_id: uuid.UUID
    branch_a2_id: uuid.UUID
    branch_b_id: uuid.UUID
    user_a_id: uuid.UUID
    user_b_id: uuid.UUID
    partner_1_id: uuid.UUID
    partner_2_id: uuid.UUID


@pytest.fixture
async def rls_session():
    """
    Transactional fixture yielding an AsyncSession with NullPool.
    Guarantees event loop isolation per test and rolls back upon completion,
    leaving the database with 0 rows.
    """
    expected_port = get_expected_isolated_port()
    allowed_session_users = get_allowed_functional_session_users()
    allowed_current_users = get_allowed_functional_effective_users()
    assert_safe_test_db_url(
        settings.async_database_url,
        scope="functional",
        expected_port=expected_port,
        allowed_users=allowed_session_users,
    )
    engine = create_async_engine(settings.async_database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        async with session.begin():
            await assert_safe_live_db(
                session,
                scope="functional",
                expected_port=expected_port,
                allowed_users=allowed_session_users,
                allowed_current_users=allowed_current_users,
            )
            try:
                yield session
            finally:
                if session.in_transaction():
                    await session.rollback()
    await engine.dispose()


@pytest.fixture
async def seed_data(rls_session: AsyncSession) -> RlsTestData:
    """
    Seeds test fixtures across all Phase 1 domain tables using superuser privileges
    before switching to `ordura_app` in specific test assertions.
    """
    t_a_id = uuid.uuid4()
    t_b_id = uuid.uuid4()
    b_a_id = uuid.uuid4()
    b_a2_id = uuid.uuid4()
    b_b_id = uuid.uuid4()
    u_a_id = uuid.uuid4()
    u_b_id = uuid.uuid4()
    p_1_id = uuid.uuid4()
    p_2_id = uuid.uuid4()

    # 1. Delivery Partners (platform catalog, unisolated)
    p1 = DeliveryPartner(id=p_1_id, name="HungerStation", code="HUNGERSTATION_TEST", adapter_name="hungerstation")
    p2 = DeliveryPartner(id=p_2_id, name="Jahez", code="JAHEZ_TEST", adapter_name="jahez")
    rls_session.add_all([p1, p2])

    # 2. Tenants (isolated)
    t_a = Tenant(id=t_a_id, name="Al Baik Restaurant", slug="al-baik-test")
    t_b = Tenant(id=t_b_id, name="Shawarma House", slug="shawarma-house-test")
    rls_session.add_all([t_a, t_b])

    # 3. Branches (isolated)
    b_a = Branch(id=b_a_id, tenant_id=t_a_id, name="Al Baik Main", code="AB-01", city="Riyadh")
    b_a2 = Branch(id=b_a2_id, tenant_id=t_a_id, name="Al Baik Airport", code="AB-02", city="Jeddah")
    b_b = Branch(id=b_b_id, tenant_id=t_b_id, name="Shawarma House Olaya", code="SH-01", city="Riyadh")
    rls_session.add_all([b_a, b_a2, b_b])

    # 4. Users (isolated)
    u_a = User(
        id=u_a_id,
        tenant_id=t_a_id,
        email="user.a@ordura-test.com",
        hashed_password="hashed_secret_a",
        full_name="User Al Baik",
        role="RESTAURANT_ADMIN",
    )
    u_b = User(
        id=u_b_id,
        tenant_id=t_b_id,
        email="user.b@ordura-test.com",
        hashed_password="hashed_secret_b",
        full_name="User Shawarma House",
        role="RESTAURANT_ADMIN",
    )
    rls_session.add_all([u_a, u_b])

    # 5. User Branch Assignments (isolated, composite FK protected)
    uba_a = UserBranchAssignment(tenant_id=t_a_id, user_id=u_a_id, branch_id=b_a_id)
    uba_b = UserBranchAssignment(tenant_id=t_b_id, user_id=u_b_id, branch_id=b_b_id)
    rls_session.add_all([uba_a, uba_b])

    # 6. Branch Partner Mappings (isolated, external store constraints)
    bpm_a = BranchPartnerMapping(
        tenant_id=t_a_id,
        branch_id=b_a_id,
        delivery_partner_id=p_1_id,
        external_store_id="EXT-STORE-A-P1",
        is_active=True,
    )
    bpm_b = BranchPartnerMapping(
        tenant_id=t_b_id,
        branch_id=b_b_id,
        delivery_partner_id=p_2_id,
        external_store_id="EXT-STORE-B-P2",
        is_active=True,
    )
    rls_session.add_all([bpm_a, bpm_b])

    # 7. Security Audit Logs (isolated, append-only)
    log_a = SecurityAuditLog(
        tenant_id=t_a_id,
        actor_type="USER",
        actor_id=str(u_a_id),
        resource_type="PARTNER_API_KEY",
        action="KEY_GENERATION",
        status="SUCCESS",
    )
    log_b = SecurityAuditLog(
        tenant_id=t_b_id,
        actor_type="USER",
        actor_id=str(u_b_id),
        resource_type="USER",
        action="ROLE_MODIFIED",
        status="SUCCESS",
    )
    rls_session.add_all([log_a, log_b])

    await rls_session.flush()

    return RlsTestData(
        tenant_a_id=t_a_id,
        tenant_b_id=t_b_id,
        branch_a_id=b_a_id,
        branch_a2_id=b_a2_id,
        branch_b_id=b_b_id,
        user_a_id=u_a_id,
        user_b_id=u_b_id,
        partner_1_id=p_1_id,
        partner_2_id=p_2_id,
    )


# =============================================================================
# SCENARIO 1: Role Verification (Least Privilege)
# =============================================================================
async def test_01_role_verification(rls_session: AsyncSession):
    """
    Verify that `switch_to_app_role` successfully switches the transaction-local
    role to `ordura_app`, and that `ordura_app` has NOSUPERUSER and NOBYPASSRLS.
    """
    # Initially running under postgres
    user_before = (await rls_session.execute(text("SELECT current_user"))).scalar()
    assert user_before == "postgres"

    # Switch to ordura_app
    await switch_to_app_role(rls_session)
    user_after = (await rls_session.execute(text("SELECT current_user"))).scalar()
    assert user_after == APP_ROLE_NAME

    # Verify live guard strictly distinguishes session_user (opener) vs current_user (effective executor)
    expected_port = get_expected_isolated_port()
    allowed_session_users = get_allowed_functional_session_users()
    switched_identity = await assert_safe_live_db(
        rls_session,
        scope="functional",
        expected_port=expected_port,
        allowed_users=allowed_session_users,
        allowed_current_users={APP_ROLE_NAME},
    )
    assert switched_identity.session_user in allowed_session_users
    assert switched_identity.current_user == APP_ROLE_NAME
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        await assert_safe_live_db(
            rls_session,
            scope="functional",
            expected_port=expected_port,
            allowed_users=allowed_session_users,
            allowed_current_users=allowed_session_users,
        )

    # Verify ordura_app role attributes
    res = await rls_session.execute(
        text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = :role"),
        {"role": APP_ROLE_NAME},
    )
    rolsuper, rolbypassrls = res.fetchone()
    assert rolsuper is False
    assert rolbypassrls is False


# =============================================================================
# SCENARIO 2: Fail-Closed Enforcement
# =============================================================================
async def test_02_fail_closed_enforcement(rls_session: AsyncSession, seed_data: RlsTestData):
    """
    Verify that when querying as `ordura_app` without setting any context,
    all 6 isolated tables return exactly 0 rows (Fail-Closed guarantee).
    """
    await switch_to_app_role(rls_session)
    await clear_rls_context(rls_session)

    # 1. tenants
    tenants = (await rls_session.execute(select(Tenant))).scalars().all()
    assert len(tenants) == 0

    # 2. branches
    branches = (await rls_session.execute(select(Branch))).scalars().all()
    assert len(branches) == 0

    # 3. users
    users = (await rls_session.execute(select(User))).scalars().all()
    assert len(users) == 0

    # 4. user_branch_assignments
    ubas = (await rls_session.execute(select(UserBranchAssignment))).scalars().all()
    assert len(ubas) == 0

    # 5. branch_partner_mappings
    bpms = (await rls_session.execute(select(BranchPartnerMapping))).scalars().all()
    assert len(bpms) == 0

    # 6. security_audit_logs
    logs = (await rls_session.execute(select(SecurityAuditLog))).scalars().all()
    assert len(logs) == 0


# =============================================================================
# SCENARIO 3: Cross-Tenant Isolation
# =============================================================================
async def test_03_cross_tenant_isolation(rls_session: AsyncSession, seed_data: RlsTestData):
    """
    Verify that Tenant A sees only its own data, cannot see or modify Tenant B data,
    and attempting to insert data for Tenant B under Tenant A context violates RLS.
    """
    await set_tenant_context(rls_session, seed_data.tenant_a_id)

    # Tenant A sees only Tenant A
    tenants = (await rls_session.execute(select(Tenant))).scalars().all()
    assert len(tenants) == 1
    assert tenants[0].id == seed_data.tenant_a_id

    # Tenant A sees only its own branches (AB-01, AB-02)
    branches = (await rls_session.execute(select(Branch))).scalars().all()
    assert len(branches) == 2
    branch_ids = {b.id for b in branches}
    assert branch_ids == {seed_data.branch_a_id, seed_data.branch_a2_id}
    assert seed_data.branch_b_id not in branch_ids

    # Tenant A attempting to UPDATE Tenant B's branch affects 0 rows
    update_res = await rls_session.execute(
        text("UPDATE branches SET name = 'Hacked' WHERE id = :bid"),
        {"bid": seed_data.branch_b_id},
    )
    assert update_res.rowcount == 0

    # Tenant A attempting to INSERT a branch for Tenant B fails with RLS check violation
    with pytest.raises(ProgrammingError) as exc_info:
        async with rls_session.begin_nested():
            await rls_session.execute(
                text("""
                    INSERT INTO branches (id, tenant_id, name, code, city)
                    VALUES (:id, :tid, 'Cross-Tenant Branch', 'XT-99', 'Riyadh')
                """),
                {"id": uuid.uuid4(), "tid": seed_data.tenant_b_id},
            )
    assert "violates row-level security policy" in str(exc_info.value).lower()


# =============================================================================
# SCENARIO 4: Platform Super Admin Access
# =============================================================================
async def test_04_platform_super_admin_access(rls_session: AsyncSession, seed_data: RlsTestData):
    """
    Verify that when `ordura.is_platform_admin = 'true'`, all tenants and branches
    are visible across isolation boundaries.
    """
    await set_platform_admin_context(rls_session)

    tenants = (await rls_session.execute(select(Tenant))).scalars().all()
    assert len(tenants) == 2
    tenant_ids = {t.id for t in tenants}
    assert seed_data.tenant_a_id in tenant_ids
    assert seed_data.tenant_b_id in tenant_ids

    branches = (await rls_session.execute(select(Branch))).scalars().all()
    assert len(branches) == 3

    users = (await rls_session.execute(select(User))).scalars().all()
    assert len(users) == 2


# =============================================================================
# SCENARIO 5: Composite Foreign Key Guardrail
# =============================================================================
async def test_05_composite_foreign_key_guardrail(rls_session: AsyncSession, seed_data: RlsTestData):
    """
    Verify that attempting to associate User A (Tenant A) with Branch B (Tenant B)
    is structurally blocked by composite foreign keys (tenant_id, user_id) and
    (tenant_id, branch_id).
    """
    # Attempt 1: Using Tenant A's ID with Branch B
    with pytest.raises(IntegrityError) as exc_info_1:
        async with rls_session.begin_nested():
            await rls_session.execute(
                text("""
                    INSERT INTO user_branch_assignments (tenant_id, user_id, branch_id)
                    VALUES (:tid, :uid, :bid)
                """),
                {"tid": seed_data.tenant_a_id, "uid": seed_data.user_a_id, "bid": seed_data.branch_b_id},
            )
    assert "fk_user_branch_branch" in str(exc_info_1.value)

    # Attempt 2: Using Tenant B's ID with User A
    with pytest.raises(IntegrityError) as exc_info_2:
        async with rls_session.begin_nested():
            await rls_session.execute(
                text("""
                    INSERT INTO user_branch_assignments (tenant_id, user_id, branch_id)
                    VALUES (:tid, :uid, :bid)
                """),
                {"tid": seed_data.tenant_b_id, "uid": seed_data.user_a_id, "bid": seed_data.branch_b_id},
            )
    assert "fk_user_branch_user" in str(exc_info_2.value)


# =============================================================================
# SCENARIO 6: Auth Email Deadlock Resolution
# =============================================================================
async def test_06_auth_email_deadlock_resolution(rls_session: AsyncSession, seed_data: RlsTestData):
    """
    Verify that setting `ordura.auth_email` resolves the Auth Login Deadlock on `users`.
    Allows fetching the user by email before tenant_id or role is known, while
    keeping all other users invisible.
    """
    # Case 1: Exact match
    await switch_to_app_role(rls_session)
    await clear_rls_context(rls_session)
    await set_auth_email_context(rls_session, "user.a@ordura-test.com", enforce_role=False)

    users = (await rls_session.execute(select(User))).scalars().all()
    assert len(users) == 1
    assert users[0].id == seed_data.user_a_id
    assert users[0].email == "user.a@ordura-test.com"

    # Case 2: Case-insensitive match (Upper case input in auth_email)
    await clear_rls_context(rls_session)
    await set_auth_email_context(rls_session, "USER.A@ORDURA-TEST.COM", enforce_role=False)

    users_ci = (await rls_session.execute(select(User))).scalars().all()
    assert len(users_ci) == 1
    assert users_ci[0].id == seed_data.user_a_id

    # Case 3: Non-existent email yields 0 rows
    await clear_rls_context(rls_session)
    await set_auth_email_context(rls_session, "nonexistent@example.com", enforce_role=False)
    users_none = (await rls_session.execute(select(User))).scalars().all()
    assert len(users_none) == 0


# =============================================================================
# SCENARIO 7: Partner Webhook Mapping & Store Rules
# =============================================================================
async def test_07_partner_webhook_mapping_and_store_rules(rls_session: AsyncSession, seed_data: RlsTestData):
    """
    Verify partner webhook lookup context, the MVP single active branch mapping rule,
    and the permanent store ID reusability ban.
    """
    # 7.1 Partner context lookup (Webhooks resolve external stores for calling partner)
    await switch_to_app_role(rls_session)
    await clear_rls_context(rls_session)
    await set_partner_context(rls_session, seed_data.partner_1_id, enforce_role=False)

    mappings = (await rls_session.execute(select(BranchPartnerMapping))).scalars().all()
    assert len(mappings) == 1
    assert mappings[0].delivery_partner_id == seed_data.partner_1_id
    assert mappings[0].external_store_id == "EXT-STORE-A-P1"

    # 7.2 Single active branch mapping rule (uq_branch_partner_active_tenant)
    # Restaurant admin (Tenant A) manages branch mappings
    await set_tenant_context(rls_session, seed_data.tenant_a_id)

    # Attempting to add a 2nd active mapping for Tenant A + Partner 1 fails
    with pytest.raises(IntegrityError) as exc_info_active:
        async with rls_session.begin_nested():
            await rls_session.execute(
                text("""
                    INSERT INTO branch_partner_mappings 
                    (tenant_id, branch_id, delivery_partner_id, external_store_id, is_active)
                    VALUES (:tid, :bid, :pid, 'EXT-STORE-A2-P1', true)
                """),
                {
                    "tid": seed_data.tenant_a_id,
                    "bid": seed_data.branch_a2_id,
                    "pid": seed_data.partner_1_id,
                },
            )
    assert "uq_branch_partner_active_tenant" in str(exc_info_active.value)

    # 7.3 Store ID reusability ban (uq_branch_partner_external_store)
    # Deactivate the original mapping
    await rls_session.execute(
        text("UPDATE branch_partner_mappings SET is_active = false WHERE external_store_id = 'EXT-STORE-A-P1'")
    )

    # Attempting to reuse EXT-STORE-A-P1 for Branch A2 fails permanently
    with pytest.raises(IntegrityError) as exc_info_reuse:
        async with rls_session.begin_nested():
            await rls_session.execute(
                text("""
                    INSERT INTO branch_partner_mappings 
                    (tenant_id, branch_id, delivery_partner_id, external_store_id, is_active)
                    VALUES (:tid, :bid, :pid, 'EXT-STORE-A-P1', true)
                """),
                {
                    "tid": seed_data.tenant_a_id,
                    "bid": seed_data.branch_a2_id,
                    "pid": seed_data.partner_1_id,
                },
            )
    assert "uq_branch_partner_external_store" in str(exc_info_reuse.value)


# =============================================================================
# SCENARIO 8: Security Audit Logs Immutability
# =============================================================================
async def test_08_security_audit_logs_immutability(rls_session: AsyncSession, seed_data: RlsTestData):
    """
    Verify that security audit logs:
    1. Accept append-only INSERT under ordura_app role.
    2. Enforce tenant isolation on SELECT.
    3. Block UPDATE and DELETE at the database trigger layer.
    """
    # 8.1 Append-only INSERT under ordura_app
    await set_tenant_context(rls_session, seed_data.tenant_a_id)
    new_log_id = uuid.uuid4()
    await rls_session.execute(
        text("""
            INSERT INTO security_audit_logs 
            (id, tenant_id, actor_type, actor_id, resource_type, action, status)
            VALUES (:id, :tid, 'USER', 'admin_a', 'USER', 'PASSWORD_RESET', 'SUCCESS')
        """),
        {"id": new_log_id, "tid": seed_data.tenant_a_id},
    )

    # 8.2 Tenant isolation on SELECT
    logs_a = (await rls_session.execute(select(SecurityAuditLog))).scalars().all()
    assert len(logs_a) == 2
    for l in logs_a:
        assert l.tenant_id == seed_data.tenant_a_id

    # Switch to Tenant B context
    await set_tenant_context(rls_session, seed_data.tenant_b_id)
    logs_b = (await rls_session.execute(select(SecurityAuditLog))).scalars().all()
    assert len(logs_b) == 1
    assert logs_b[0].tenant_id == seed_data.tenant_b_id

    # 8.3 Application Layer Protection (RLS): ordura_app has no UPDATE or DELETE policy -> 0 rows affected
    update_res = await rls_session.execute(
        text("UPDATE security_audit_logs SET action = 'TAMPERED' WHERE id = :id"),
        {"id": new_log_id},
    )
    assert update_res.rowcount == 0

    delete_res = await rls_session.execute(
        text("DELETE FROM security_audit_logs WHERE id = :id"),
        {"id": new_log_id},
    )
    assert delete_res.rowcount == 0

    # 8.4 Database Trigger Layer Protection (Defense-in-Depth):
    # Even if a superuser/privileged user (bypassing RLS) attempts UPDATE or DELETE, the trigger strictly blocks it
    await rls_session.execute(text("RESET ROLE"))  # Revert to superuser to test trigger directly

    with pytest.raises(DBAPIError) as exc_info_update:
        async with rls_session.begin_nested():
            await rls_session.execute(
                text("UPDATE security_audit_logs SET action = 'TAMPERED' WHERE id = :id"),
                {"id": new_log_id},
            )
    assert "immutable and cannot be updated or deleted" in str(exc_info_update.value).lower()

    with pytest.raises(DBAPIError) as exc_info_delete:
        async with rls_session.begin_nested():
            await rls_session.execute(
                text("DELETE FROM security_audit_logs WHERE id = :id"),
                {"id": new_log_id},
            )
    assert "immutable and cannot be updated or deleted" in str(exc_info_delete.value).lower()
