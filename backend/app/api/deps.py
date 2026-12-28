"""
ORDURA API Dependencies & RBAC Guards.

Provides:
1. Database session dependencies with automatic transaction & cleanup.
2. JWT Authentication & Token Validation via HTTPBearer.
3. RLS Context Injection based on authenticated user claims:
   - PLATFORM_SUPER_ADMIN -> set_platform_admin_context
   - RESTAURANT_ADMIN / BRANCH_SUPERVISOR -> set_tenant_context(tenant_id)
4. Role-Based Access Control (RBAC) dependencies.
5. Security Audit Logging helper (security_audit_logs).
"""

from dataclasses import dataclass
import json
from typing import AsyncGenerator, List, Optional, Sequence
import uuid

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import settings
from backend.app.core.database import AsyncSessionLocal
from backend.app.core.rate_limit import sanitize_ip_address, sanitize_user_agent
from backend.app.core.rls import (
    SETTING_PLATFORM_ADMIN,
    clear_rls_context,
    set_config_param,
    set_platform_admin_context,
    set_tenant_context,
    switch_to_app_role,
)
from backend.app.core.security import decode_token, stamp_matches
from backend.app.models.security_audit_log import SecurityAuditLog
from backend.app.models.user import User
from backend.app.models.user_branch_assignment import UserBranchAssignment
from backend.app.schemas.order import (
    TENANT_DASHBOARD_ALLOWED_ROLES,
    TenantDashboardPrincipal,
)

# Bearer token extractor (auto_error=False to provide custom HTTP 401 exceptions)
http_bearer = HTTPBearer(auto_error=False)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Provides an asynchronous database session for API endpoints."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def log_security_event(
    session: AsyncSession,
    *,
    actor_type: str,
    actor_id: str,
    action: str,
    resource_type: str,
    status: str,
    tenant_id: Optional[uuid.UUID] = None,
    resource_id: Optional[str] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    details: Optional[dict] = None,
) -> None:
    """
    Writes an append-only security audit log entry within the current transaction.
    Uses parameterized SQL without RETURNING to avoid triggering SELECT RLS policies
    when current_tenant_id is not yet set (such as unauthenticated login attempts).
    Sanitizes `ip_address` (strict IPv4/IPv6 or NULL) and `user_agent` (control-char
    stripped & truncated to 255 chars) as defense-in-depth before persistence.
    """
    safe_ip = sanitize_ip_address(ip_address)
    safe_ua = sanitize_user_agent(user_agent)
    await session.execute(
        text("""
            INSERT INTO security_audit_logs (
                tenant_id, actor_type, actor_id, ip_address, user_agent, action,
                resource_type, resource_id, status, details
            ) VALUES (
                :tenant_id, :actor_type, :actor_id, CAST(:ip_address AS inet), :user_agent, :action,
                :resource_type, :resource_id, :status, CAST(:details AS jsonb)
            )
        """),
        {
            "tenant_id": tenant_id,
            "actor_type": actor_type,
            "actor_id": str(actor_id),
            "ip_address": safe_ip,
            "user_agent": safe_ua,
            "action": action,
            "resource_type": resource_type,
            "resource_id": str(resource_id) if resource_id is not None else None,
            "status": status,
            "details": json.dumps(details or {}),
        },
    )


async def get_current_user(
    request: Request,
    auth_header: Optional[HTTPAuthorizationCredentials] = Depends(http_bearer),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    Authenticates the request via Bearer JWT, verifies DB-authoritative `role` and
    NULL-safe `tenant_id` parity against `public.users`, sets the RLS context for the
    session, and returns the User object with assigned branches attached (`DEF-03`).
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if auth_header is None:
        raise credentials_exception

    active_settings = (
        getattr(request.app.state, "settings", settings)
        if getattr(request, "app", None) is not None
        else settings
    )

    token = auth_header.credentials
    try:
        payload = decode_token(token, expected_type="access", settings_obj=active_settings)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user_id_raw = payload.get("sub")
    role = payload.get("role")
    tenant_id_raw = payload.get("tenant_id")

    if (
        not isinstance(user_id_raw, str)
        or not user_id_raw.strip()
        or not isinstance(role, str)
        or role not in _KNOWN_USER_ROLES
    ):
        raise credentials_exception

    try:
        user_id = uuid.UUID(user_id_raw)
        if tenant_id_raw is None:
            tenant_id = None
        elif isinstance(tenant_id_raw, str) and tenant_id_raw.strip():
            tenant_id = uuid.UUID(tenant_id_raw)
        else:
            raise credentials_exception
    except (ValueError, TypeError, AttributeError) as exc:
        raise credentials_exception from exc

    # Structural claim validation before touching PostgreSQL
    if role == "PLATFORM_SUPER_ADMIN" and tenant_id is not None:
        raise credentials_exception
    if role != "PLATFORM_SUPER_ADMIN" and tenant_id is None:
        raise credentials_exception

    if not db.in_transaction():
        await db.begin()

    # Enforce RLS context on session based on validated token claims
    await switch_to_app_role(db)
    if role == "PLATFORM_SUPER_ADMIN":
        await set_platform_admin_context(db, enforce_role=False)
        user_query = select(User).where(User.id == user_id, User.tenant_id.is_(None))
    else:
        await set_config_param(db, SETTING_PLATFORM_ADMIN, "false")
        await set_tenant_context(db, tenant_id, enforce_role=False)
        user_query = select(User).where(User.id == user_id, User.tenant_id == tenant_id)

    # Query user within active RLS context and verify DB-authoritative role & NULL-safe tenant_id
    result = await db.execute(user_query)
    user = result.scalar_one_or_none()

    if user is None:
        await clear_rls_context(db)
        raise credentials_exception

    if user.role != role or user.tenant_id != tenant_id or not stamp_matches(payload.get("cv"), getattr(user, "hashed_password", "")):
        await clear_rls_context(db)
        raise credentials_exception

    if (user.role == "PLATFORM_SUPER_ADMIN" and user.tenant_id is not None) or (
        user.role != "PLATFORM_SUPER_ADMIN" and user.tenant_id is None
    ):
        await clear_rls_context(db)
        raise credentials_exception

    # Fetch assigned branch IDs strictly for tenant-scoped users
    if user.tenant_id is not None:
        assignments_res = await db.execute(
            select(UserBranchAssignment.branch_id).where(
                UserBranchAssignment.tenant_id == user.tenant_id,
                UserBranchAssignment.user_id == user.id,
            )
        )
        assigned_branch_ids = [row[0] for row in assignments_res.fetchall()]
    else:
        assigned_branch_ids = []
    setattr(user, "assigned_branch_ids", assigned_branch_ids)

    return user


async def get_current_active_user(
    current_user: User = Depends(get_current_user),
) -> User:
    """Ensures the authenticated user account is active."""
    if not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive user account",
        )
    return current_user


def require_roles(*allowed_roles: str):
    """
    Role-Based Access Control (RBAC) dependency factory.
    Example:
        @router.get("/admin", dependencies=[Depends(require_roles("PLATFORM_SUPER_ADMIN"))])
    """
    async def role_checker(
        current_user: User = Depends(get_current_active_user),
    ) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Operation not permitted. Required role: {', '.join(allowed_roles)}",
            )
        return current_user

    return role_checker


# =============================================================================
# Tenant Restaurant Dashboard Read API Guard (`UD-P2-04 Option A`, `S6-D5`)
# =============================================================================

_KNOWN_USER_ROLES: frozenset[str] = frozenset(
    {
        "PLATFORM_SUPER_ADMIN",
        "RESTAURANT_ADMIN",
        "BRANCH_SUPERVISOR",
        "CASHIER",
    }
)


@dataclass(frozen=True)
class _ValidatedDashboardTokenClaims:
    user_id: uuid.UUID
    jwt_role: str
    jwt_tenant_id: Optional[uuid.UUID]
    credential_version: Optional[str] = None


def _extract_dashboard_token_claims(
    auth_header: Optional[HTTPAuthorizationCredentials] = Depends(http_bearer),
    request: Request = None,  # type: ignore[assignment]
) -> _ValidatedDashboardTokenClaims:
    """
    Validates Bearer access JWT BEFORE acquiring any database session so unauthenticated
    or malformed/expired token requests fail fast with HTTP 401 without touching PostgreSQL.

    Resolves active settings from `request.app.state.settings` when invoked via FastAPI DI
    (falling back to module-global `settings` for direct unit calls — `GAP-06`).
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if auth_header is None:
        raise credentials_exception

    active_settings = (
        getattr(request.app.state, "settings", settings)
        if request is not None and getattr(request, "app", None) is not None
        else settings
    )

    try:
        payload = decode_token(
            auth_header.credentials,
            expected_type="access",
            settings_obj=active_settings,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user_id_str = payload.get("sub")
    jwt_role = payload.get("role")
    tenant_id_str = payload.get("tenant_id")

    if not user_id_str or not isinstance(jwt_role, str) or jwt_role not in _KNOWN_USER_ROLES:
        raise credentials_exception

    try:
        user_id = uuid.UUID(str(user_id_str))
        jwt_tenant_id = uuid.UUID(str(tenant_id_str)) if tenant_id_str is not None else None
    except (ValueError, TypeError) as exc:
        raise credentials_exception from exc

    # Structural claim consistency before DB lookup
    if jwt_role == "PLATFORM_SUPER_ADMIN" and jwt_tenant_id is not None:
        raise credentials_exception
    if jwt_role in TENANT_DASHBOARD_ALLOWED_ROLES and jwt_tenant_id is None:
        raise credentials_exception

    return _ValidatedDashboardTokenClaims(
        user_id=user_id,
        jwt_role=jwt_role,
        jwt_tenant_id=jwt_tenant_id,
        credential_version=payload.get('cv'),
    )


async def require_tenant_dashboard_user(
    token_claims: _ValidatedDashboardTokenClaims = Depends(_extract_dashboard_token_claims),
    db: AsyncSession = Depends(get_db),
) -> TenantDashboardPrincipal:
    """
    Dedicated fail-closed authentication, RBAC, and RLS guard for the 4 Restaurant Dashboard
    Read APIs (`GET /api/v1/branches`, `GET /api/v1/orders`, `GET /api/v1/orders/{order_id}`,
    `GET /api/v1/orders/{order_id}/history`) (`UD-P2-04 Approved Option A`, `S6-D5`).

    Guarantees:
    1. Does NOT alter `get_current_user`, `get_current_active_user`, or `require_roles`.
    2. Verifies direct `ordura_app` session identity (`switch_to_app_role` — ZERO `SET ROLE`).
    3. Relies strictly on DB-verified `user.is_active`, `user.role`, `user.tenant_id`, and
       `user_branch_assignments` (never trusts stale JWT role/tenant claims alone).
    4. Enforces strict `tenant_id` consistency between JWT and PostgreSQL `users` (`401` on drift).
    5. Restricts access exclusively to `RESTAURANT_ADMIN` and `BRANCH_SUPERVISOR`;
       rejects `PLATFORM_SUPER_ADMIN` with HTTP `403 Forbidden`.
    6. Injects transaction-local `ordura.is_platform_admin = 'false'` and
       `ordura.current_tenant_id = str(user.tenant_id)` before dashboard read queries.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if not db.in_transaction():
        await db.begin()
    await switch_to_app_role(db)

    # Case 1: PLATFORM_SUPER_ADMIN JWT -> verify DB identity, immediately clear RLS context,
    # and reject with 403 Forbidden (`UD-P2-04 Option A`).
    if token_claims.jwt_role == "PLATFORM_SUPER_ADMIN":
        try:
            await set_platform_admin_context(db, enforce_role=False)
            res = await db.execute(select(User).where(User.id == token_claims.user_id))
            user = res.scalar_one_or_none()
        finally:
            await clear_rls_context(db)

        if user is None:
            raise credentials_exception
        if user.tenant_id != token_claims.jwt_tenant_id:
            raise credentials_exception
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Inactive user account",
            )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Operation not permitted for PLATFORM_SUPER_ADMIN. "
                "Required role: RESTAURANT_ADMIN, BRANCH_SUPERVISOR."
            ),
        )

    # Case 2: Tenant-scoped JWT -> lock down transaction-local single-tenant RLS first
    if token_claims.jwt_tenant_id is None:
        raise credentials_exception

    await set_config_param(db, SETTING_PLATFORM_ADMIN, "false")
    await set_tenant_context(db, token_claims.jwt_tenant_id, enforce_role=False)

    res = await db.execute(select(User).where(User.id == token_claims.user_id))
    user = res.scalar_one_or_none()
    if user is None:
        await clear_rls_context(db)
        raise credentials_exception

    # Enforce strict tenant_id consistency between JWT claim and DB user row (`S6-D5`)
    if (user.tenant_id is None or user.tenant_id != token_claims.jwt_tenant_id
            or not stamp_matches(token_claims.credential_version, getattr(user, "hashed_password", ""))):
        await clear_rls_context(db)
        raise credentials_exception

    # DB-authoritative active account check
    if not user.is_active:
        await clear_rls_context(db)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive user account",
        )

    # DB-authoritative role check (overrides any stale JWT role claim)
    if user.role not in TENANT_DASHBOARD_ALLOWED_ROLES:
        await clear_rls_context(db)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operation not permitted. Required role: RESTAURANT_ADMIN, BRANCH_SUPERVISOR.",
        )

    # Re-affirm transaction-local single-tenant RLS from DB-authoritative tenant_id
    await set_config_param(db, SETTING_PLATFORM_ADMIN, "false")
    await set_tenant_context(db, user.tenant_id, enforce_role=False)

    # Load DB-authoritative assigned branch IDs under active tenant RLS
    assignments_res = await db.execute(
        select(UserBranchAssignment.branch_id).where(
            UserBranchAssignment.tenant_id == user.tenant_id,
            UserBranchAssignment.user_id == user.id,
        )
    )
    assigned_branch_ids = frozenset(row[0] for row in assignments_res.fetchall())

    return TenantDashboardPrincipal(
        user_id=user.id,
        tenant_id=user.tenant_id,
        role=user.role,  # type: ignore[arg-type]
        email=user.email,
        assigned_branch_ids=assigned_branch_ids,
    )


async def require_restaurant_admin_user(
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
) -> TenantDashboardPrincipal:
    """
    Fail-closed RBAC guard for tenant catalog write operations (`OAD-02`).

    Composes directly on `require_tenant_dashboard_user` without duplicating JWT
    verification or bypassing `ordura_app` role checks, DB-authoritative `is_active` /
    `role` / `tenant_id` verification, `PLATFORM_SUPER_ADMIN` 403 rejection, or
    single-tenant transaction-local RLS. Permits strictly `RESTAURANT_ADMIN`; rejects
    `BRANCH_SUPERVISOR` with HTTP `403 Forbidden` after clearing RLS context.
    """
    if principal.role != "RESTAURANT_ADMIN":
        await clear_rls_context(db)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operation not permitted. Required role: RESTAURANT_ADMIN.",
        )
    return principal


def require_permission(permission_key: str):
    """
    Dynamic permission dependency factory (`ADR-008`, Slice S1).

    Composes directly on `require_tenant_dashboard_user`, enforcing DB-authoritative
    `user_permissions` + `user_branch_assignments` under direct `ordura_app` `FORCE RLS`.
    """
    from backend.app.services.permission_service import (
        PermissionDeniedError,
        default_permission_service,
    )

    async def _permission_checker(
        principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
        db: AsyncSession = Depends(get_db),
    ) -> TenantDashboardPrincipal:
        try:
            await default_permission_service.assert_has_permission(
                db,
                tenant_id=principal.tenant_id,
                user_id=principal.user_id,
                role=principal.role,
                assigned_branch_ids=principal.assigned_branch_ids,
                permission_key=permission_key,
            )
        except PermissionDeniedError as exc:
            await clear_rls_context(db)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc
        return principal

    return _permission_checker
