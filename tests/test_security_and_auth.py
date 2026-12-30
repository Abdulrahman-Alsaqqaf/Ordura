"""
ORDURA Security & Authentication Integration Tests (Slice 1.4 aligned to Migration 003 / AC-DB-12).

Covers:
1. Security Core Unit Tests:
   - Argon2id password hashing and verification.
   - PyJWT access and refresh tokens (token claims, expiration, type enforcement).
   - Partner API key generation, HMAC-SHA256 with external Pepper & versioning.
2. Auth API Integration Tests (Direct `ordura_app` role over Migration 003):
   - POST /api/v1/auth/login: Restaurant Admin, Super Admin, case-insensitive email,
     wrong password, unknown email, inactive account.
   - Verification of `security_audit_logs` generation (SUCCESS / FAILURE) under tightened
     `audit_logs_insert_policy` and tenant-scoped RLS SELECT.
   - POST /api/v1/auth/refresh: token renewal, rejection of access tokens as refresh tokens.
   - GET /api/v1/auth/me: user profile with assigned branches for Branch Supervisor.
   - RBAC guard dependency tests (`require_roles`).
3. Append-Only & Guard Compliance (Decision 1-B):
   - NEVER disables triggers, NEVER uses `session_replication_role = 'replica'`, and NEVER runs
     `TRUNCATE TABLE security_audit_logs`.
   - Uses unique per-test identifiers (`uuid4`) so every test runs cleanly in isolation while
     preserving full immutability triggers (`trg_security_audit_logs_immutable` &
     `trg_prevent_immutable_truncate`); full `ordura_test` reinitialization resets committed
     append-only audit rows to 0 after the suite on isolated port 15432.
"""

from datetime import timedelta
import os
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import text

from backend.app.api.deps import require_roles
from backend.app.core.config import settings
from backend.app.core.database import AsyncSessionLocal
from backend.app.core.rate_limit import auth_rate_limiter
from backend.app.core.rls import (
    APP_ROLE_NAME,
    set_platform_admin_context,
    set_tenant_context,
)
from backend.app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    generate_partner_api_key,
    hash_partner_secret,
    hash_password,
    verify_partner_secret,
    verify_password,
)
from backend.app.main import app
from backend.app.models import (
    Branch,
    Tenant,
    User,
    UserBranchAssignment,
)
from tests.db_guard import (
    assert_destructive_ops_allowed,
    assert_safe_live_db,
    assert_safe_test_db_url,
    get_expected_isolated_port,
)


def _require_direct_app_for_auth() -> str:
    raw = (os.environ.get("APP_DATABASE_URL") or settings.APP_DATABASE_URL or "").strip()
    if not raw:
        pytest.skip("APP_DATABASE_URL not set; skipping direct ordura_app Auth API integration test.")
    url = settings.app_async_database_url
    assert_safe_test_db_url(
        url,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users={APP_ROLE_NAME},
    )
    return url


_AUTH_TEST_ORIGIN = "http://localhost:5173"


def _extract_set_cookie(response, cookie_name: str) -> str:
    headers = response.headers.get_list("set-cookie")
    for hdr in headers:
        if hdr.startswith(f"{cookie_name}="):
            return hdr
    raise AssertionError(f"Missing Set-Cookie header for {cookie_name!r}; got {headers!r}")


def _cookie_value(set_cookie_header: str) -> str:
    return set_cookie_header.split(";", 1)[0].split("=", 1)[1].strip().strip('"')


def _assert_login_auth_cookies(response) -> tuple[str, str]:
    """Asserts Slice 2 Double-Submit CSRF + HttpOnly Refresh Cookie attributes and returns both values."""
    ref_hdr = _extract_set_cookie(response, settings.AUTH_REFRESH_COOKIE_NAME)
    ref_low = ref_hdr.lower()
    assert "httponly" in ref_low
    assert f"path={settings.AUTH_REFRESH_COOKIE_PATH.lower()}" in ref_low
    assert "samesite=lax" in ref_low
    assert "domain=" not in ref_low
    assert "max-age=" in ref_low

    csrf_hdr = _extract_set_cookie(response, settings.AUTH_CSRF_COOKIE_NAME)
    csrf_low = csrf_hdr.lower()
    assert "httponly" not in csrf_low
    assert f"path={settings.AUTH_CSRF_COOKIE_PATH.lower()}" in csrf_low
    assert "samesite=lax" in csrf_low
    assert "domain=" not in csrf_low
    assert "max-age=" in csrf_low

    return _cookie_value(ref_hdr), _cookie_value(csrf_hdr)


# =============================================================================
# PART 1: Security Core Unit Tests
# =============================================================================

def test_argon2id_password_hashing():
    """Verify Argon2id password hashing parameters and verification behavior."""
    plain = "SuperSecurePassword123!"
    hashed = hash_password(plain)

    # Must start with argon2id algorithm identifier
    assert hashed.startswith("$argon2id$")
    assert verify_password(plain, hashed) is True
    assert verify_password("WrongPassword123!", hashed) is False
    assert verify_password(plain, "malformed_hash") is False
    from backend.app.core.security import password_stamp, stamp_matches
    from backend.app.api.v1.auth import can_reset_password
    from backend.app.models.user import User

    stamp = password_stamp(hashed)
    assert stamp_matches(stamp, hashed)
    assert not stamp_matches(stamp, hash_password(plain))
    restaurant = uuid.uuid4()
    manager = User(role="RESTAURANT_ADMIN", tenant_id=restaurant, is_active=True)
    cashier = User(role="CASHIER", tenant_id=restaurant, is_active=True)
    platform = User(role="PLATFORM_SUPER_ADMIN", tenant_id=None, is_active=True)
    supervisor = User(role="BRANCH_SUPERVISOR", tenant_id=restaurant, is_active=True)
    assert can_reset_password(manager, cashier)
    assert can_reset_password(manager, supervisor)
    assert not can_reset_password(supervisor, cashier)
    assert not can_reset_password(platform, supervisor)
    assert can_reset_password(platform, manager)
    assert not can_reset_password(cashier, manager)
    assert not can_reset_password(manager, manager)
    assert not can_reset_password(platform, cashier)
    cashier.tenant_id = uuid.uuid4()
    assert not can_reset_password(manager, cashier)
    manager.is_active = False
    assert not can_reset_password(platform, manager)


def test_jwt_access_and_refresh_token_lifecycle():
    """Verify PyJWT token generation, claims, and strict type separation."""
    user_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    email = "admin@example.com"
    role = "RESTAURANT_ADMIN"

    # 1. Access Token
    access_token = create_access_token(
        subject=user_id,
        tenant_id=tenant_id,
        role=role,
        email=email,
    )
    access_payload = decode_token(access_token, expected_type="access")
    assert access_payload["sub"] == str(user_id)
    assert access_payload["tenant_id"] == str(tenant_id)
    assert access_payload["role"] == role
    assert access_payload["email"] == email
    assert access_payload["type"] == "access"

    # Enforce type: access token cannot be used as refresh token
    with pytest.raises(ValueError, match="Invalid token type"):
        decode_token(access_token, expected_type="refresh")

    # 2. Refresh Token
    refresh_token = create_refresh_token(
        subject=user_id,
        tenant_id=tenant_id,
        role=role,
        email=email,
    )
    refresh_payload = decode_token(refresh_token, expected_type="refresh")
    assert refresh_payload["type"] == "refresh"

    # Refresh token cannot be used as access token
    with pytest.raises(ValueError, match="Invalid token type"):
        decode_token(refresh_token, expected_type="access")

    # 3. Expired token
    expired_token = create_access_token(
        subject=user_id,
        tenant_id=tenant_id,
        role=role,
        email=email,
        expires_delta=timedelta(seconds=-10),
    )
    with pytest.raises(ValueError, match="Token has expired"):
        decode_token(expired_token)

    # 4. Tampered token
    tampered = access_token[:-5] + "XXXXX"
    with pytest.raises(ValueError, match="Invalid token"):
        decode_token(tampered)


def test_partner_api_key_hmac_and_pepper():
    """Verify ADR-003 partner key generation, HMAC-SHA256 hashing and pepper verification."""
    full_key, prefix, secret = generate_partner_api_key(environment="live")

    # Prefix length constraint (VARCHAR(16))
    assert len(prefix) <= 16
    assert prefix.startswith("ord_live_")
    assert full_key == f"{prefix}.{secret}"

    pepper_v1 = settings.get_partner_pepper(version=1)
    hashed_secret = hash_partner_secret(secret, pepper_v1)
    assert len(hashed_secret) == 64  # SHA256 hex string

    # Verification
    assert verify_partner_secret(secret, hashed_secret, pepper_v1) is True
    assert verify_partner_secret("wrong_secret", hashed_secret, pepper_v1) is False
    assert verify_partner_secret(secret, hashed_secret, "wrong_pepper_key") is False


# =============================================================================
# PART 2: Database Fixture for API Tests (Direct `ordura_app`, Decision 1-B)
# =============================================================================

@pytest.fixture
async def auth_test_context():
    """
    Seeds isolated `ordura_test` with uniquely tagged tenant, branch, and users directly as
    `ordura_app` under `ordura.is_platform_admin = 'true'`.
    Enforces destructive-ops fail-closed guard BEFORE the first INSERT so no partial data can
    ever be written if destructive test ops are disabled.
    Respects `security_audit_logs` immutability triggers (`Decision 1-B`): NEVER runs TRUNCATE
    and NEVER sets `session_replication_role = 'replica'`.
    """
    expected_port = get_expected_isolated_port()
    _require_direct_app_for_auth()
    auth_rate_limiter.reset()

    tag = uuid.uuid4().hex[:8]
    t_id = uuid.uuid4()
    b_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    super_admin_id = uuid.uuid4()
    supervisor_id = uuid.uuid4()
    inactive_id = uuid.uuid4()

    admin_email = f"admin-{tag}@test-corp.com"
    super_admin_email = f"superadmin-{tag}@ordura.platform"
    supervisor_email = f"supervisor-{tag}@test-corp.com"
    inactive_email = f"inactive-{tag}@test-corp.com"

    password_plain = "Password123!"
    password_hash = hash_password(password_plain)

    async with AsyncSessionLocal() as session:
        async with session.begin():
            # Fail closed BEFORE the first INSERT: guarantees zero partial writes when disabled
            await assert_destructive_ops_allowed(
                session,
                scope="functional",
                expected_port=expected_port,
                allowed_users={APP_ROLE_NAME},
                allowed_current_users={APP_ROLE_NAME},
                operation="auth_test_context committed seed lifecycle (Decision 1-B)",
            )
            await set_platform_admin_context(session)

            # 1. Tenant
            tenant = Tenant(
                id=t_id,
                name=f"Test Restaurant Corp {tag}",
                slug=f"test-restaurant-corp-{tag}",
            )
            session.add(tenant)

            # 2. Branch
            branch = Branch(
                id=b_id,
                tenant_id=t_id,
                name="Downtown Branch",
                code=f"DT-{tag[:4].upper()}",
                city="Riyadh",
            )
            session.add(branch)

            # 3. Restaurant Admin
            admin_user = User(
                id=admin_id,
                tenant_id=t_id,
                email=admin_email,
                hashed_password=password_hash,
                full_name="Restaurant Admin",
                role="RESTAURANT_ADMIN",
                is_active=True,
            )
            # 4. Platform Super Admin (tenant_id is None)
            super_admin = User(
                id=super_admin_id,
                tenant_id=None,
                email=super_admin_email,
                hashed_password=password_hash,
                full_name="Platform Super Admin",
                role="PLATFORM_SUPER_ADMIN",
                is_active=True,
            )
            # 5. Branch Supervisor
            supervisor_user = User(
                id=supervisor_id,
                tenant_id=t_id,
                email=supervisor_email,
                hashed_password=password_hash,
                full_name="Branch Supervisor",
                role="BRANCH_SUPERVISOR",
                is_active=True,
            )
            # 6. Inactive User
            inactive_user = User(
                id=inactive_id,
                tenant_id=t_id,
                email=inactive_email,
                hashed_password=password_hash,
                full_name="Disabled User",
                role="RESTAURANT_ADMIN",
                is_active=False,
            )
            session.add_all([admin_user, super_admin, supervisor_user, inactive_user])
            await session.flush()

            # 7. Assign supervisor to branch
            assignment = UserBranchAssignment(tenant_id=t_id, user_id=supervisor_id, branch_id=b_id)
            session.add(assignment)

    ctx = {
        "tenant_id": t_id,
        "branch_id": b_id,
        "admin_id": admin_id,
        "admin_email": admin_email,
        "super_admin_id": super_admin_id,
        "super_admin_email": super_admin_email,
        "supervisor_id": supervisor_id,
        "supervisor_email": supervisor_email,
        "inactive_id": inactive_id,
        "inactive_email": inactive_email,
        "password": password_plain,
    }
    yield ctx


async def test_auth_fixture_guard_failure_leaves_zero_partial_rows(monkeypatch):
    """
    Proves live against isolated PostgreSQL (`ordura_app`) that when DB Guard rejects
    destructive ops (`ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS` unset), `auth_test_context` fails
    BEFORE the first INSERT and adds 0 rows across all domain tables.
    """
    expected_port = get_expected_isolated_port()
    _require_direct_app_for_auth()
    auth_rate_limiter.reset()

    async def _count_all_tables() -> dict[str, int]:
        tables = ("tenants", "branches", "users", "user_branch_assignments", "security_audit_logs")
        counts: dict[str, int] = {}
        async with AsyncSessionLocal() as session:
            async with session.begin():
                await assert_safe_live_db(
                    session,
                    scope="functional",
                    expected_port=expected_port,
                    allowed_users={APP_ROLE_NAME},
                    allowed_current_users={APP_ROLE_NAME},
                )
                await set_platform_admin_context(session)
                for tbl in tables:
                    res = await session.execute(text(f"SELECT COUNT(*) FROM public.{tbl}"))
                    counts[tbl] = int(res.scalar_one())
        return counts

    before = await _count_all_tables()

    monkeypatch.delenv("ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS", raising=False)
    gen = auth_test_context.__wrapped__()
    with pytest.raises(RuntimeError, match="DISABLED by default"):
        await gen.__anext__()

    after = await _count_all_tables()
    assert after == before, f"Guard failure leaked partial rows: before={before}, after={after}"


# =============================================================================
# PART 3: Auth API Endpoints Integration Tests (Direct `ordura_app`)
# =============================================================================

async def test_api_login_restaurant_admin_success(auth_test_context):
    """Test successful login for restaurant admin, Slice 2 cookies, and tenant-scoped audit logs."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/auth/login",
            json={
                "email": auth_test_context["admin_email"],
                "password": auth_test_context["password"],
            },
            headers={"Origin": _AUTH_TEST_ORIGIN},
        )
    assert response.status_code == 200
    data = response.json()
    assert "access_token" in data
    assert "refresh_token" not in data
    assert "csrf_token" not in data
    assert data["token_type"] == "bearer"
    assert data["role"] == "RESTAURANT_ADMIN"
    assert data["tenant_id"] == str(auth_test_context["tenant_id"])
    refresh_val, csrf_val = _assert_login_auth_cookies(response)
    assert len(refresh_val) > 20
    assert len(csrf_val) >= 32

    # Verify audit log recorded and readable strictly under tenant RLS context via direct ordura_app
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await set_tenant_context(session, auth_test_context["tenant_id"])
            res = await session.execute(
                text("SELECT action, status FROM security_audit_logs WHERE actor_id = :aid"),
                {"aid": str(auth_test_context["admin_id"])},
            )
            logs = res.fetchall()
            assert len(logs) >= 1
            assert logs[-1][0] == "USER_LOGIN_SUCCESS"
            assert logs[-1][1] == "SUCCESS"


async def test_api_login_super_admin_success(auth_test_context):
    """Test successful login for platform super admin (tenant_id is None) and Slice 2 cookies."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/auth/login",
            json={
                "email": auth_test_context["super_admin_email"],
                "password": auth_test_context["password"],
            },
            headers={"Origin": _AUTH_TEST_ORIGIN},
        )
    assert response.status_code == 200
    data = response.json()
    assert "refresh_token" not in data
    assert "csrf_token" not in data
    assert data["role"] == "PLATFORM_SUPER_ADMIN"
    assert data["tenant_id"] is None
    _assert_login_auth_cookies(response)


async def test_api_login_case_insensitive_email(auth_test_context):
    """Test that email normalization allows login with mixed/upper-case email."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/auth/login",
            json={
                "email": auth_test_context["admin_email"].upper(),
                "password": auth_test_context["password"],
            },
            headers={"Origin": _AUTH_TEST_ORIGIN},
        )
    assert response.status_code == 200
    data = response.json()
    assert "refresh_token" not in data
    assert "csrf_token" not in data
    _assert_login_auth_cookies(response)


async def test_api_login_wrong_password(auth_test_context):
    """Test login failure on incorrect password and verify tenant-scoped audit log."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/auth/login",
            json={
                "email": auth_test_context["admin_email"],
                "password": "WrongPassword999!",
            },
        )
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid email or password"}

    # Verify audit log failure under tenant RLS context
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await set_tenant_context(session, auth_test_context["tenant_id"])
            res = await session.execute(
                text(
                    "SELECT action, status FROM security_audit_logs "
                    "WHERE actor_id = :aid AND status = 'FAILURE'"
                ),
                {"aid": str(auth_test_context["admin_id"])},
            )
            assert len(res.fetchall()) >= 1


async def test_api_login_unknown_email(auth_test_context):
    """Test login failure on non-existent email returns generic non-enumerating 401."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/auth/login",
            json={
                "email": f"ghost-{uuid.uuid4().hex[:6]}@nonexistent-domain.com",
                "password": "SomePassword123!",
            },
        )
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid email or password"}


async def test_api_login_inactive_account(auth_test_context):
    """Test deactivated accounts return the exact same generic HTTP 401 (anti-enumeration DEF-03)."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/auth/login",
            json={
                "email": auth_test_context["inactive_email"],
                "password": auth_test_context["password"],
            },
        )
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid email or password"}


async def test_api_token_refresh_flow(auth_test_context):
    """Test Cookie-only + Double-Submit CSRF refresh rotation, F5 survival, and rejection cases."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Login to establish HttpOnly refresh cookie + JS-readable CSRF cookie (zero JSON secrets)
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={
                "email": auth_test_context["admin_email"],
                "password": auth_test_context["password"],
            },
            headers={"Origin": _AUTH_TEST_ORIGIN},
        )
        assert login_resp.status_code == 200
        tokens = login_resp.json()
        assert "refresh_token" not in tokens
        assert "csrf_token" not in tokens
        access_token = tokens["access_token"]
        refresh_1, csrf_1 = _assert_login_auth_cookies(login_resp)
        client.cookies.clear()

        # 2. Reject missing Origin, disallowed Origin, missing CSRF header/cookie, or JSON-only payload (403)
        for bad_hdrs in (
            {
                "X-CSRF-Token": csrf_1,
                "Cookie": f"{settings.AUTH_REFRESH_COOKIE_NAME}={refresh_1}; {settings.AUTH_CSRF_COOKIE_NAME}={csrf_1}",
            },
            {
                "Origin": "https://evil.example.net",
                "X-CSRF-Token": csrf_1,
                "Cookie": f"{settings.AUTH_REFRESH_COOKIE_NAME}={refresh_1}; {settings.AUTH_CSRF_COOKIE_NAME}={csrf_1}",
            },
            {
                "Origin": _AUTH_TEST_ORIGIN,
                "Cookie": f"{settings.AUTH_REFRESH_COOKIE_NAME}={refresh_1}; {settings.AUTH_CSRF_COOKIE_NAME}={csrf_1}",
            },
            {
                "Origin": _AUTH_TEST_ORIGIN,
                "X-CSRF-Token": csrf_1,
                "Cookie": f"{settings.AUTH_REFRESH_COOKIE_NAME}={refresh_1}",
            },
            {
                "Origin": _AUTH_TEST_ORIGIN,
                "X-CSRF-Token": "wrong-csrf-token",
                "Cookie": f"{settings.AUTH_REFRESH_COOKIE_NAME}={refresh_1}; {settings.AUTH_CSRF_COOKIE_NAME}={csrf_1}",
            },
        ):
            r_bad = await client.post("/api/v1/auth/refresh", headers=bad_hdrs)
            assert r_bad.status_code == 403

        r_json_only = await client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": refresh_1},
            headers={"Origin": _AUTH_TEST_ORIGIN},
        )
        assert r_json_only.status_code == 403

        # 3. Simulate F5 reload: drop in-memory access_token, recover csrf_1 from ordura_csrf_token cookie
        refresh_resp = await client.post(
            "/api/v1/auth/refresh",
            headers={
                "Origin": _AUTH_TEST_ORIGIN,
                "X-CSRF-Token": csrf_1,
                "Cookie": (
                    f"{settings.AUTH_REFRESH_COOKIE_NAME}={refresh_1}; "
                    f"{settings.AUTH_CSRF_COOKIE_NAME}={csrf_1}"
                ),
            },
        )
        assert refresh_resp.status_code == 200
        new_tokens = refresh_resp.json()
        assert "access_token" in new_tokens
        assert "refresh_token" not in new_tokens
        assert "csrf_token" not in new_tokens
        assert new_tokens["access_token"] != access_token

        # Verify refresh cookie rotated while CSRF cookie stays stable across rotation
        ref2_hdr = _extract_set_cookie(refresh_resp, settings.AUTH_REFRESH_COOKIE_NAME)
        refresh_2 = _cookie_value(ref2_hdr)
        assert refresh_2 != refresh_1
        csrf_set_headers = [
            h
            for h in refresh_resp.headers.get_list("set-cookie")
            if h.startswith(f"{settings.AUTH_CSRF_COOKIE_NAME}=")
        ]
        assert csrf_set_headers == [], "CSRF cookie must remain unchanged across refresh rotations"
        client.cookies.clear()

        # 4. Second refresh using the SAME csrf_1 cookie/header and rotated refresh_2 succeeds
        refresh_resp_2 = await client.post(
            "/api/v1/auth/refresh",
            headers={
                "Origin": _AUTH_TEST_ORIGIN,
                "X-CSRF-Token": csrf_1,
                "Cookie": (
                    f"{settings.AUTH_REFRESH_COOKIE_NAME}={refresh_2}; "
                    f"{settings.AUTH_CSRF_COOKIE_NAME}={csrf_1}"
                ),
            },
        )
        assert refresh_resp_2.status_code == 200
        client.cookies.clear()

        # 5. Reject access token supplied in refresh cookie -> 401
        bad_refresh = await client.post(
            "/api/v1/auth/refresh",
            headers={
                "Origin": _AUTH_TEST_ORIGIN,
                "X-CSRF-Token": csrf_1,
                "Cookie": (
                    f"{settings.AUTH_REFRESH_COOKIE_NAME}={access_token}; "
                    f"{settings.AUTH_CSRF_COOKIE_NAME}={csrf_1}"
                ),
            },
        )
        assert bad_refresh.status_code == 401


async def test_api_logout_flow(auth_test_context):
    """Test POST /api/v1/auth/logout CSRF enforcement, family revocation, cookie clearing, and idempotency."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={
                "email": auth_test_context["admin_email"],
                "password": auth_test_context["password"],
            },
            headers={"Origin": _AUTH_TEST_ORIGIN},
        )
        assert login_resp.status_code == 200
        refresh_1, csrf_1 = _assert_login_auth_cookies(login_resp)
        client.cookies.clear()

        # 1. Reject bad Origin or mismatched/missing CSRF -> 403 (session remains active)
        assert (
            await client.post(
                "/api/v1/auth/logout",
                headers={
                    "Origin": "https://evil.example.net",
                    "X-CSRF-Token": csrf_1,
                    "Cookie": (
                        f"{settings.AUTH_REFRESH_COOKIE_NAME}={refresh_1}; "
                        f"{settings.AUTH_CSRF_COOKIE_NAME}={csrf_1}"
                    ),
                },
            )
        ).status_code == 403
        assert (
            await client.post(
                "/api/v1/auth/logout",
                headers={
                    "Origin": _AUTH_TEST_ORIGIN,
                    "X-CSRF-Token": "wrong-csrf-token",
                    "Cookie": (
                        f"{settings.AUTH_REFRESH_COOKIE_NAME}={refresh_1}; "
                        f"{settings.AUTH_CSRF_COOKIE_NAME}={csrf_1}"
                    ),
                },
            )
        ).status_code == 403

        # 2. Valid logout revokes family and clears BOTH cookies at their exact paths
        r_logout = await client.post(
            "/api/v1/auth/logout",
            headers={
                "Origin": _AUTH_TEST_ORIGIN,
                "X-CSRF-Token": csrf_1,
                "Cookie": (
                    f"{settings.AUTH_REFRESH_COOKIE_NAME}={refresh_1}; "
                    f"{settings.AUTH_CSRF_COOKIE_NAME}={csrf_1}"
                ),
            },
        )
        assert r_logout.status_code == 200
        assert r_logout.json() == {"status": "logged_out"}

        del_ref = _extract_set_cookie(r_logout, settings.AUTH_REFRESH_COOKIE_NAME).lower()
        assert "max-age=0" in del_ref
        assert f"path={settings.AUTH_REFRESH_COOKIE_PATH.lower()}" in del_ref
        assert "httponly" in del_ref
        assert "domain=" not in del_ref

        del_csrf = _extract_set_cookie(r_logout, settings.AUTH_CSRF_COOKIE_NAME).lower()
        assert "max-age=0" in del_csrf
        assert f"path={settings.AUTH_CSRF_COOKIE_PATH.lower()}" in del_csrf
        assert "httponly" not in del_csrf
        assert "domain=" not in del_csrf

        # 3. Repeated logout (with revoked cookie AND without cookie) -> safe idempotent 200
        r_repeat_with_cookie = await client.post(
            "/api/v1/auth/logout",
            headers={
                "Origin": _AUTH_TEST_ORIGIN,
                "X-CSRF-Token": csrf_1,
                "Cookie": (
                    f"{settings.AUTH_REFRESH_COOKIE_NAME}={refresh_1}; "
                    f"{settings.AUTH_CSRF_COOKIE_NAME}={csrf_1}"
                ),
            },
        )
        assert r_repeat_with_cookie.status_code == 200
        assert r_repeat_with_cookie.json() == {"status": "logged_out"}

        r_repeat_no_cookie = await client.post(
            "/api/v1/auth/logout",
            headers={"Origin": _AUTH_TEST_ORIGIN},
        )
        assert r_repeat_no_cookie.status_code == 200
        assert r_repeat_no_cookie.json() == {"status": "logged_out"}

        # 4. Refreshing with the revoked token now fails with 401
        r_post_logout = await client.post(
            "/api/v1/auth/refresh",
            headers={
                "Origin": _AUTH_TEST_ORIGIN,
                "X-CSRF-Token": csrf_1,
                "Cookie": (
                    f"{settings.AUTH_REFRESH_COOKIE_NAME}={refresh_1}; "
                    f"{settings.AUTH_CSRF_COOKIE_NAME}={csrf_1}"
                ),
            },
        )
        assert r_post_logout.status_code == 401


async def test_api_get_current_user_profile(auth_test_context):
    """Test GET /api/v1/auth/me profile retrieval with supervisor branch assignments."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Login as branch supervisor
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={
                "email": auth_test_context["supervisor_email"],
                "password": auth_test_context["password"],
            },
        )
        token = login_resp.json()["access_token"]

        # Request /me
        me_resp = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert me_resp.status_code == 200
        data = me_resp.json()
        assert data["email"] == auth_test_context["supervisor_email"]
        assert data["role"] == "BRANCH_SUPERVISOR"
        # Verify assigned branch is listed
        assert str(auth_test_context["branch_id"]) in data["assigned_branch_ids"]

        # Request /me with no token -> 401
        unauthorized_resp = await client.get("/api/v1/auth/me")
        assert unauthorized_resp.status_code == 401


async def test_rbac_guard_role_enforcement(auth_test_context):
    """Test RBAC role guard (require_roles) blocking unauthorized roles with HTTP 403."""
    from fastapi import Depends

    test_rbac_app = app
    if not any(getattr(r, "path", None) == "/api/v1/test-admin-only" for r in test_rbac_app.routes):
        @test_rbac_app.get(
            "/api/v1/test-admin-only",
            dependencies=[Depends(require_roles("PLATFORM_SUPER_ADMIN"))],
        )
        async def admin_only_route():
            return {"status": "ok"}

        @test_rbac_app.get(
            "/api/v1/test-restaurant-admin-only",
            dependencies=[Depends(require_roles("RESTAURANT_ADMIN"))],
        )
        async def restaurant_admin_only_route():
            return {"status": "ok"}

    transport = ASGITransport(app=test_rbac_app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Login as Super Admin
        sa_resp = await client.post(
            "/api/v1/auth/login",
            json={
                "email": auth_test_context["super_admin_email"],
                "password": auth_test_context["password"],
            },
        )
        sa_token = sa_resp.json()["access_token"]

        # 2. Login as Restaurant Admin
        ra_resp = await client.post(
            "/api/v1/auth/login",
            json={
                "email": auth_test_context["admin_email"],
                "password": auth_test_context["password"],
            },
        )
        ra_token = ra_resp.json()["access_token"]

        # 3. Login as Branch Supervisor
        bs_resp = await client.post(
            "/api/v1/auth/login",
            json={
                "email": auth_test_context["supervisor_email"],
                "password": auth_test_context["password"],
            },
        )
        bs_token = bs_resp.json()["access_token"]

        # Super admin accesses /api/v1/test-admin-only -> 200
        resp = await client.get(
            "/api/v1/test-admin-only",
            headers={"Authorization": f"Bearer {sa_token}"},
        )
        assert resp.status_code == 200

        # Restaurant admin blocked from /api/v1/test-admin-only -> 403
        resp = await client.get(
            "/api/v1/test-admin-only",
            headers={"Authorization": f"Bearer {ra_token}"},
        )
        assert resp.status_code == 403
        assert "Operation not permitted" in resp.json()["detail"]

        # Restaurant admin accesses /api/v1/test-restaurant-admin-only -> 200
        resp = await client.get(
            "/api/v1/test-restaurant-admin-only",
            headers={"Authorization": f"Bearer {ra_token}"},
        )
        assert resp.status_code == 200

        # Branch supervisor blocked from /api/v1/test-restaurant-admin-only -> 403
        resp = await client.get(
            "/api/v1/test-restaurant-admin-only",
            headers={"Authorization": f"Bearer {bs_token}"},
        )
        assert resp.status_code == 403
        assert "Operation not permitted" in resp.json()["detail"]
