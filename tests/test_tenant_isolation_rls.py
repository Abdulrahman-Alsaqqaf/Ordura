"""
ORDURA Multi-Tenant Row-Level Security (RLS) & Physical Constraint Integration Tests (AC-DB-12).

Executes directly under the dedicated least-privilege `ordura_app` PostgreSQL role
(`APP_DATABASE_URL`, NOSUPERUSER, NOBYPASSRLS, NOINHERIT — zero `SET ROLE` from `postgres`)
over the post-Migration 003 Contract schema on isolated PostgreSQL (`port=15432`, `ordura_test`).

Verifies:
1. Direct Role Verification: Session connects directly as `ordura_app` (NOSUPERUSER, NOBYPASSRLS, NOINHERIT).
2. Fail-Closed Enforcement: 0 rows returned across tenant-isolated tables without context.
3. Cross-Tenant Isolation: Tenant A sees only own data; cannot view, modify, or insert Tenant B data.
4. Platform Super Admin Access: `ordura.is_platform_admin = 'true'` grants cross-tenant visibility.
5. Composite Foreign Key Guardrail: Assigning user from Tenant A to branch of Tenant B is blocked.
6. Auth Email Deadlock Resolution: `ordura.auth_email` resolves specific user by email (case-insensitive).
7. Integration-Scoped Branch Mapping & Store Rules (Post-Migration 003 Contract):
   - Legacy `ordura.current_partner_id` alone yields 0 rows (removed in Migration 003).
   - Tenant-scoped RLS isolation (`ordura.current_tenant_id`) governs `branch_partner_mappings`.
   - Composite FK `fk_bpm_integration` blocks cross-tenant integration references.
   - Store ID reusability ban (`uq_bpm_integration_store`) persists permanently after deactivation.
   - Non-empty store ID check (`ck_bpm_ext_store_nonempty`) blocks blank strings.
   - `OD-02` remains open (multiple active branches under the same integration permitted).
8. Security Audit Logs Tenant RLS & App GRANT Layer (Independent of `ORDURA_BOOTSTRAP_ADMIN_URL`):
   - Append-only INSERT and strict tenant-isolated SELECT succeed under direct `ordura_app`.
   - `ordura_app` is denied `UPDATE`, `DELETE`, and `TRUNCATE` at the PostgreSQL GRANT layer (`42501`).
9. Security Audit Logs Immutability Triggers (Standalone Superuser `postgres` Defense-in-Depth):
   - Connects directly as `postgres` (via mandatory `ORDURA_BOOTSTRAP_ADMIN_URL`, fail-closed — no silent bypass)
     in a rolled-back transaction so RLS and GRANT limits are bypassed.
   - Proves `trg_security_audit_logs_immutable` blocks `UPDATE` and `DELETE` and
     `trg_prevent_immutable_truncate` blocks `TRUNCATE` even for superuser `postgres`.

Guarantees 100% transactional rollback so `ordura_test` remains completely empty (0 rows).
"""

from dataclasses import dataclass
import os
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.core.config import normalize_async_database_url, settings
from backend.app.core.rls import (
    APP_ROLE_NAME,
    assert_non_superuser_role,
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
    Integration,
    JobAttemptHistory,
    Order,
    OrderItem,
    OrderStatusHistory,
    ProcessingJob,
    RawEvent,
    SecurityAuditLog,
    Tenant,
    User,
    UserBranchAssignment,
)
from tests.db_guard import (
    assert_safe_live_db,
    assert_safe_test_db_url,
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
    integration_a1_id: uuid.UUID
    integration_b2_id: uuid.UUID


def _require_direct_app_url() -> str:
    raw = (os.environ.get("APP_DATABASE_URL") or settings.APP_DATABASE_URL or "").strip()
    if not raw:
        pytest.skip("APP_DATABASE_URL not set; skipping direct ordura_app RLS integration test.")
    url = normalize_async_database_url(raw)
    assert_safe_test_db_url(
        url,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users={APP_ROLE_NAME},
    )
    return url


@pytest.fixture
async def rls_session():
    """
    Transactional fixture yielding an AsyncSession connected directly as `ordura_app`
    with NullPool. Rolls back unconditionally on completion, leaving 0 rows.
    """
    expected_port = get_expected_isolated_port()
    app_url = _require_direct_app_url()
    engine = create_async_engine(app_url, poolclass=NullPool)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        async with session.begin():
            await assert_safe_live_db(
                session,
                scope="functional",
                expected_port=expected_port,
                allowed_users={APP_ROLE_NAME},
                allowed_current_users={APP_ROLE_NAME},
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
    Seeds test fixtures directly as `ordura_app` under `ordura.is_platform_admin = 'true'`
    within the rolled-back transaction, then resets RLS context to fail-closed before yielding.
    """
    await set_platform_admin_context(rls_session)

    tag = uuid.uuid4().hex[:8]
    t_a_id = uuid.uuid4()
    t_b_id = uuid.uuid4()
    b_a_id = uuid.uuid4()
    b_a2_id = uuid.uuid4()
    b_b_id = uuid.uuid4()
    u_a_id = uuid.uuid4()
    u_b_id = uuid.uuid4()
    p_1_id = uuid.uuid4()
    p_2_id = uuid.uuid4()
    int_a1_id = uuid.uuid4()
    int_b2_id = uuid.uuid4()

    # 1. Delivery Partners (platform catalog)
    p1 = DeliveryPartner(
        id=p_1_id,
        name=f"HungerStation {tag}",
        code=f"HUNGERSTATION_TEST_{tag}",
        adapter_name="mock_partner_a",
    )
    p2 = DeliveryPartner(
        id=p_2_id,
        name=f"Jahez {tag}",
        code=f"JAHEZ_TEST_{tag}",
        adapter_name="mock_partner_b",
    )
    rls_session.add_all([p1, p2])

    # 2. Tenants (isolated)
    t_a = Tenant(id=t_a_id, name=f"Al Baik Restaurant {tag}", slug=f"al-baik-test-{tag}")
    t_b = Tenant(id=t_b_id, name=f"Shawarma House {tag}", slug=f"shawarma-house-test-{tag}")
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
        email=f"user.a.{tag}@ordura-test.com",
        hashed_password="hashed_secret_a",
        full_name="User Al Baik",
        role="RESTAURANT_ADMIN",
    )
    u_b = User(
        id=u_b_id,
        tenant_id=t_b_id,
        email=f"user.b.{tag}@ordura-test.com",
        hashed_password="hashed_secret_b",
        full_name="User Shawarma House",
        role="RESTAURANT_ADMIN",
    )
    rls_session.add_all([u_a, u_b])

    # 5. Integrations (isolated; tenant + source)
    int_a1 = Integration(id=int_a1_id, tenant_id=t_a_id, source_id=p_1_id, is_active=True)
    int_b2 = Integration(id=int_b2_id, tenant_id=t_b_id, source_id=p_2_id, is_active=True)
    rls_session.add_all([int_a1, int_b2])

    await rls_session.flush()

    # 6. User Branch Assignments (isolated, composite FK protected)
    uba_a = UserBranchAssignment(tenant_id=t_a_id, user_id=u_a_id, branch_id=b_a_id)
    uba_b = UserBranchAssignment(tenant_id=t_b_id, user_id=u_b_id, branch_id=b_b_id)
    rls_session.add_all([uba_a, uba_b])

    # 7. Branch Partner Mappings (post-Migration 003 Contract: integration_id NOT NULL)
    bpm_a = BranchPartnerMapping(
        tenant_id=t_a_id,
        branch_id=b_a_id,
        integration_id=int_a1_id,
        external_store_id=f"EXT-STORE-A-P1-{tag}",
        is_active=True,
    )
    bpm_b = BranchPartnerMapping(
        tenant_id=t_b_id,
        branch_id=b_b_id,
        integration_id=int_b2_id,
        external_store_id=f"EXT-STORE-B-P2-{tag}",
        is_active=True,
    )
    rls_session.add_all([bpm_a, bpm_b])

    # 8. Security Audit Logs (isolated, append-only)
    log_a = SecurityAuditLog(
        tenant_id=t_a_id,
        actor_type="USER",
        actor_id=str(u_a_id),
        resource_type="INTEGRATION",
        action="INTEGRATION_CREATED",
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
    await clear_rls_context(rls_session)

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
        integration_a1_id=int_a1_id,
        integration_b2_id=int_b2_id,
    )


# =============================================================================
# SCENARIO 1: Direct Least-Privilege Role Verification
# =============================================================================
async def test_01_role_verification(rls_session: AsyncSession):
    """
    Verify direct connection as `ordura_app` (NOSUPERUSER, NOBYPASSRLS, NOINHERIT)
    without `SET LOCAL ROLE` from `postgres`, and verify db_guard rejects wrong allowlists.
    """
    session_user, current_user = (
        await rls_session.execute(text("SELECT session_user, current_user"))
    ).one()
    assert session_user == APP_ROLE_NAME
    assert current_user == APP_ROLE_NAME

    role_verified = await assert_non_superuser_role(rls_session, expected_role=APP_ROLE_NAME)
    assert role_verified == APP_ROLE_NAME

    # switch_to_app_role succeeds directly without switching from postgres
    await switch_to_app_role(rls_session)
    assert (await rls_session.execute(text("SELECT current_user"))).scalar_one() == APP_ROLE_NAME

    # Verify live guard enforces exact session_user and current_user allowlists
    expected_port = get_expected_isolated_port()
    identity = await assert_safe_live_db(
        rls_session,
        scope="functional",
        expected_port=expected_port,
        allowed_users={APP_ROLE_NAME},
        allowed_current_users={APP_ROLE_NAME},
    )
    assert identity.session_user == APP_ROLE_NAME
    assert identity.current_user == APP_ROLE_NAME
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        await assert_safe_live_db(
            rls_session,
            scope="functional",
            expected_port=expected_port,
            allowed_users={APP_ROLE_NAME},
            allowed_current_users={"postgres"},
        )

    # Verify ordura_app role attributes
    res = await rls_session.execute(
        text("SELECT rolsuper, rolbypassrls, rolinherit FROM pg_catalog.pg_roles WHERE rolname = :role"),
        {"role": APP_ROLE_NAME},
    )
    rolsuper, rolbypassrls, rolinherit = res.one()
    assert rolsuper is False
    assert rolbypassrls is False
    assert rolinherit is False


# =============================================================================
# SCENARIO 2: Fail-Closed Enforcement Across Tenant-Isolated Tables
# =============================================================================
async def test_02_fail_closed_enforcement(rls_session: AsyncSession, seed_data: RlsTestData):
    """
    Verify that when querying as `ordura_app` without setting any context,
    all tenant-isolated tables return exactly 0 rows (Fail-Closed guarantee).
    """
    await clear_rls_context(rls_session)

    for model_cls in (
        Tenant,
        Branch,
        User,
        UserBranchAssignment,
        Integration,
        BranchPartnerMapping,
        SecurityAuditLog,
        RawEvent,
        ProcessingJob,
        JobAttemptHistory,
        Order,
        OrderItem,
        OrderStatusHistory,
    ):
        rows = (await rls_session.execute(select(model_cls))).scalars().all()
        assert len(rows) == 0, f"Fail-closed violation on {model_cls.__tablename__}: got {len(rows)} rows"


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

    # Tenant A sees only its own integrations
    integrations = (await rls_session.execute(select(Integration))).scalars().all()
    assert [i.id for i in integrations] == [seed_data.integration_a1_id]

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
                text(
                    """
                    INSERT INTO branches (id, tenant_id, name, code, city)
                    VALUES (:id, :tid, 'Cross-Tenant Branch', 'XT-99', 'Riyadh')
                    """
                ),
                {"id": uuid.uuid4(), "tid": seed_data.tenant_b_id},
            )
    assert "violates row-level security policy" in str(exc_info.value).lower()


# =============================================================================
# SCENARIO 4: Platform Super Admin Access
# =============================================================================
async def test_04_platform_super_admin_access(rls_session: AsyncSession, seed_data: RlsTestData):
    """
    Verify that when `ordura.is_platform_admin = 'true'`, all tenants, branches,
    users, integrations, and mappings are visible across isolation boundaries.
    """
    await set_platform_admin_context(rls_session)

    tenants = (await rls_session.execute(select(Tenant))).scalars().all()
    tenant_ids = {t.id for t in tenants}
    assert {seed_data.tenant_a_id, seed_data.tenant_b_id}.issubset(tenant_ids)

    branches = (await rls_session.execute(select(Branch))).scalars().all()
    assert {seed_data.branch_a_id, seed_data.branch_a2_id, seed_data.branch_b_id}.issubset(
        {b.id for b in branches}
    )

    users = (await rls_session.execute(select(User))).scalars().all()
    assert {seed_data.user_a_id, seed_data.user_b_id}.issubset({u.id for u in users})

    integrations = (await rls_session.execute(select(Integration))).scalars().all()
    assert {seed_data.integration_a1_id, seed_data.integration_b2_id}.issubset(
        {i.id for i in integrations}
    )


# =============================================================================
# SCENARIO 5: Composite Foreign Key Guardrail
# =============================================================================
async def test_05_composite_foreign_key_guardrail(rls_session: AsyncSession, seed_data: RlsTestData):
    """
    Verify that attempting to associate User A (Tenant A) with Branch B (Tenant B)
    is structurally blocked by composite foreign keys (tenant_id, user_id) and
    (tenant_id, branch_id) even under platform admin RLS context.
    """
    await set_platform_admin_context(rls_session)

    # Attempt 1: Using Tenant A's ID with Branch B
    with pytest.raises(IntegrityError) as exc_info_1:
        async with rls_session.begin_nested():
            await rls_session.execute(
                text(
                    """
                    INSERT INTO user_branch_assignments (tenant_id, user_id, branch_id)
                    VALUES (:tid, :uid, :bid)
                    """
                ),
                {"tid": seed_data.tenant_a_id, "uid": seed_data.user_a_id, "bid": seed_data.branch_b_id},
            )
    assert "fk_user_branch_branch" in str(exc_info_1.value)

    # Attempt 2: Using Tenant B's ID with User A
    with pytest.raises(IntegrityError) as exc_info_2:
        async with rls_session.begin_nested():
            await rls_session.execute(
                text(
                    """
                    INSERT INTO user_branch_assignments (tenant_id, user_id, branch_id)
                    VALUES (:tid, :uid, :bid)
                    """
                ),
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
    # Look up the seeded User A email under platform admin first, then clear context
    await set_platform_admin_context(rls_session)
    user_a_email = (
        await rls_session.execute(select(User.email).where(User.id == seed_data.user_a_id))
    ).scalar_one()

    # Case 1: Exact match
    await clear_rls_context(rls_session)
    await set_auth_email_context(rls_session, user_a_email, enforce_role=False)

    users = (await rls_session.execute(select(User))).scalars().all()
    assert len(users) == 1
    assert users[0].id == seed_data.user_a_id
    assert users[0].email == user_a_email

    # Case 2: Case-insensitive match (Upper case input in auth_email)
    await clear_rls_context(rls_session)
    await set_auth_email_context(rls_session, user_a_email.upper(), enforce_role=False)

    users_ci = (await rls_session.execute(select(User))).scalars().all()
    assert len(users_ci) == 1
    assert users_ci[0].id == seed_data.user_a_id

    # Case 3: Non-existent email yields 0 rows
    await clear_rls_context(rls_session)
    await set_auth_email_context(rls_session, "nonexistent@example.com", enforce_role=False)
    users_none = (await rls_session.execute(select(User))).scalars().all()
    assert len(users_none) == 0


# =============================================================================
# SCENARIO 7: Post-Migration 003 Integration-Scoped Branch Mappings & Store Rules
# =============================================================================
async def test_07_partner_webhook_mapping_and_store_rules(rls_session: AsyncSession, seed_data: RlsTestData):
    """
    Verify post-Migration 003 Contract rules on `branch_partner_mappings`:
    1. Legacy `ordura.current_partner_id` alone grants 0 visibility (removed in 003).
    2. Tenant-scoped RLS (`ordura.current_tenant_id`) isolates mappings strictly per tenant.
    3. Composite FK `fk_bpm_integration` blocks linking a branch to another tenant's integration.
    4. Permanent store ID reusability ban within an integration (`uq_bpm_integration_store`).
    5. Blank store ID rejected (`ck_bpm_ext_store_nonempty`).
    6. `OD-02` remains open (two active branches under the same integration with distinct store IDs succeed).
    """
    # 7.1 Legacy partner context alone yields 0 rows (fail-closed after Migration 003)
    await clear_rls_context(rls_session)
    await set_partner_context(rls_session, seed_data.partner_1_id, enforce_role=False)
    legacy_mappings = (await rls_session.execute(select(BranchPartnerMapping))).scalars().all()
    assert len(legacy_mappings) == 0

    # 7.2 Tenant A context sees strictly Tenant A's mapping
    await clear_rls_context(rls_session)
    await set_tenant_context(rls_session, seed_data.tenant_a_id)
    mappings = (await rls_session.execute(select(BranchPartnerMapping))).scalars().all()
    assert len(mappings) == 1
    assert mappings[0].integration_id == seed_data.integration_a1_id
    orig_store_id = mappings[0].external_store_id

    # 7.3 Composite FK `fk_bpm_integration` blocks cross-tenant integration_id
    with pytest.raises(IntegrityError) as exc_fk:
        async with rls_session.begin_nested():
            await rls_session.execute(
                text(
                    """
                    INSERT INTO branch_partner_mappings
                        (tenant_id, branch_id, integration_id, external_store_id, is_active)
                    VALUES (:tid, :bid, :iid, 'CROSS-TENANT-STORE', true)
                    """
                ),
                {
                    "tid": seed_data.tenant_a_id,
                    "bid": seed_data.branch_a2_id,
                    "iid": seed_data.integration_b2_id,
                },
            )
    assert "fk_bpm_integration" in str(exc_fk.value)

    # 7.4 OD-02 open: 2nd active branch under the SAME integration with distinct external_store_id succeeds
    await rls_session.execute(
        text(
            """
            INSERT INTO branch_partner_mappings
                (tenant_id, branch_id, integration_id, external_store_id, is_active)
            VALUES (:tid, :bid, :iid, :store_id, true)
            """
        ),
        {
            "tid": seed_data.tenant_a_id,
            "bid": seed_data.branch_a2_id,
            "iid": seed_data.integration_a1_id,
            "store_id": f"{orig_store_id}-B2",
        },
    )
    active_mappings = (await rls_session.execute(select(BranchPartnerMapping))).scalars().all()
    assert len(active_mappings) == 2

    # 7.5 Blank external_store_id rejected by `ck_bpm_ext_store_nonempty`
    with pytest.raises(IntegrityError) as exc_blank:
        async with rls_session.begin_nested():
            await rls_session.execute(
                text(
                    """
                    INSERT INTO branch_partner_mappings
                        (tenant_id, branch_id, integration_id, external_store_id, is_active)
                    VALUES (:tid, :bid, :iid, '   ', true)
                    """
                ),
                {
                    "tid": seed_data.tenant_a_id,
                    "bid": seed_data.branch_a2_id,
                    "iid": seed_data.integration_a1_id,
                },
            )
    assert "ck_bpm_ext_store_nonempty" in str(exc_blank.value)

    # 7.6 Store ID reusability ban (`uq_bpm_integration_store`): persists even after deactivation
    await rls_session.execute(
        text("UPDATE branch_partner_mappings SET is_active = false WHERE external_store_id = :sid"),
        {"sid": orig_store_id},
    )
    with pytest.raises(IntegrityError) as exc_reuse:
        async with rls_session.begin_nested():
            await rls_session.execute(
                text(
                    """
                    INSERT INTO branch_partner_mappings
                        (tenant_id, branch_id, integration_id, external_store_id, is_active)
                    VALUES (:tid, :bid, :iid, :sid, true)
                    """
                ),
                {
                    "tid": seed_data.tenant_a_id,
                    "bid": seed_data.branch_a2_id,
                    "iid": seed_data.integration_a1_id,
                    "sid": orig_store_id,
                },
            )
    assert "uq_bpm_integration_store" in str(exc_reuse.value)


# =============================================================================
# SCENARIO 8: Security Audit Logs Tenant RLS & App GRANT Layer (Independent of Admin URL)
# =============================================================================
async def test_08_security_audit_logs_tenant_rls_and_app_grants(
    rls_session: AsyncSession, seed_data: RlsTestData
):
    """
    Verify security audit log tenant isolation and least-privilege GRANT enforcement
    strictly under direct `ordura_app` (completely independent of `ORDURA_BOOTSTRAP_ADMIN_URL`):
    1. Append-only INSERT succeeds under direct `ordura_app` within Tenant A context.
    2. SELECT enforces strict fail-closed and tenant-isolated RLS (Tenant A vs Tenant B vs empty).
    3. `ordura_app` is denied UPDATE, DELETE, and TRUNCATE at the PostgreSQL GRANT layer (`42501`).
    """
    # 8.1 Append-only INSERT under direct ordura_app
    await set_tenant_context(rls_session, seed_data.tenant_a_id)
    new_log_id = uuid.uuid4()
    await rls_session.execute(
        text(
            """
            INSERT INTO security_audit_logs
                (id, tenant_id, actor_type, actor_id, resource_type, action, status)
            VALUES (:id, :tid, 'USER', 'admin_a', 'USER', 'PASSWORD_RESET', 'SUCCESS')
            """
        ),
        {"id": new_log_id, "tid": seed_data.tenant_a_id},
    )

    # 8.2 Tenant isolation on SELECT (Tenant A, Tenant B, and empty context -> 0 rows)
    logs_a = (await rls_session.execute(select(SecurityAuditLog))).scalars().all()
    assert len(logs_a) == 2
    assert all(log.tenant_id == seed_data.tenant_a_id for log in logs_a)

    await set_tenant_context(rls_session, seed_data.tenant_b_id)
    logs_b = (await rls_session.execute(select(SecurityAuditLog))).scalars().all()
    assert len(logs_b) == 1
    assert logs_b[0].tenant_id == seed_data.tenant_b_id

    await clear_rls_context(rls_session)
    logs_empty = (await rls_session.execute(select(SecurityAuditLog))).scalars().all()
    assert len(logs_empty) == 0

    # 8.3 Least-Privilege GRANT Layer (Migration 002): ordura_app has SELECT & INSERT ONLY
    await set_tenant_context(rls_session, seed_data.tenant_a_id)
    for forbidden_sql, params in (
        ("UPDATE security_audit_logs SET action = 'TAMPERED' WHERE id = :id", {"id": new_log_id}),
        ("DELETE FROM security_audit_logs WHERE id = :id", {"id": new_log_id}),
        ("TRUNCATE TABLE security_audit_logs", {}),
    ):
        with pytest.raises(ProgrammingError) as exc_priv:
            async with rls_session.begin_nested():
                await rls_session.execute(text(forbidden_sql), params)
        assert "permission denied" in str(exc_priv.value).lower()


# =============================================================================
# SCENARIO 9: Security Audit Logs Immutability Triggers (Standalone `postgres` Superuser Test)
# =============================================================================
async def test_09_security_audit_logs_immutability_triggers():
    """
    Standalone trigger-layer defense-in-depth verification for `security_audit_logs`.

    Connects directly as PostgreSQL superuser `postgres` (via mandatory environment variable
    `ORDURA_BOOTSTRAP_ADMIN_URL`) in a rolled-back transaction so RLS and GRANT boundaries
    are bypassed and database triggers are tested directly:
    1. `trg_security_audit_logs_immutable` blocks `UPDATE` and `DELETE` even for superuser `postgres`.
    2. `trg_prevent_immutable_truncate` blocks `TRUNCATE` even for superuser `postgres`.

    Fail-closed guarantee: If `ORDURA_BOOTSTRAP_ADMIN_URL` is missing or blank, this test
    explicitly FAILS rather than silently bypassing trigger verification.
    """
    admin_raw = os.environ.get("ORDURA_BOOTSTRAP_ADMIN_URL", "").strip()
    if not admin_raw:
        pytest.fail(
            "MANDATORY ENV MISSING: ORDURA_BOOTSTRAP_ADMIN_URL is required for "
            "test_09_security_audit_logs_immutability_triggers (silent bypass is forbidden)."
        )

    admin_url = normalize_async_database_url(admin_raw)
    expected_port = get_expected_isolated_port()
    assert_safe_test_db_url(
        admin_url,
        scope="functional",
        expected_port=expected_port,
        allowed_users={"postgres"},
    )
    admin_engine = create_async_engine(admin_url, poolclass=NullPool)
    admin_sf = async_sessionmaker(bind=admin_engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with admin_sf() as admin_session:
            async with admin_session.begin():
                await assert_safe_live_db(
                    admin_session,
                    scope="functional",
                    expected_port=expected_port,
                    allowed_users={"postgres"},
                    allowed_current_users={"postgres"},
                )
                probe_log_id = uuid.uuid4()
                await admin_session.execute(
                    text(
                        """
                        INSERT INTO security_audit_logs
                            (id, tenant_id, actor_type, actor_id, resource_type, action, status)
                        VALUES (:id, NULL, 'SYSTEM', 'trigger_probe', 'AUTH', 'PROBE', 'SUCCESS')
                        """
                    ),
                    {"id": probe_log_id},
                )

                with pytest.raises(DBAPIError) as exc_upd:
                    async with admin_session.begin_nested():
                        await admin_session.execute(
                            text("UPDATE security_audit_logs SET action = 'TAMPERED' WHERE id = :id"),
                            {"id": probe_log_id},
                        )
                assert "immutable and cannot be updated or deleted" in str(exc_upd.value).lower()

                with pytest.raises(DBAPIError) as exc_del:
                    async with admin_session.begin_nested():
                        await admin_session.execute(
                            text("DELETE FROM security_audit_logs WHERE id = :id"),
                            {"id": probe_log_id},
                        )
                assert "immutable and cannot be updated or deleted" in str(exc_del.value).lower()

                with pytest.raises(DBAPIError) as exc_trunc:
                    async with admin_session.begin_nested():
                        await admin_session.execute(text("TRUNCATE TABLE security_audit_logs"))
                assert "cannot be truncated" in str(exc_trunc.value).lower()

                await admin_session.rollback()
    finally:
        await admin_engine.dispose()
