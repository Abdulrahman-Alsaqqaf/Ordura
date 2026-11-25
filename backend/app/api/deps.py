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

from typing import AsyncGenerator, List, Optional, Sequence
import uuid

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.database import AsyncSessionLocal
from backend.app.core.rls import (
    set_platform_admin_context,
    set_tenant_context,
    switch_to_app_role,
)
from backend.app.core.security import decode_token
from backend.app.models.security_audit_log import SecurityAuditLog
from backend.app.models.user import User
from backend.app.models.user_branch_assignment import UserBranchAssignment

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
    """
    import json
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
            "ip_address": ip_address,
            "user_agent": user_agent,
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
    Authenticates the request via Bearer JWT, sets the RLS context for the session,
    and returns the active User object with assigned branches attached.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if auth_header is None:
        raise credentials_exception

    token = auth_header.credentials
    try:
        payload = decode_token(token, expected_type="access")
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user_id_str = payload.get("sub")
    role = payload.get("role")
    tenant_id_str = payload.get("tenant_id")

    if not user_id_str or not role:
        raise credentials_exception

    try:
        user_id = uuid.UUID(user_id_str)
        tenant_id = uuid.UUID(tenant_id_str) if tenant_id_str else None
    except (ValueError, TypeError) as exc:
        raise credentials_exception from exc

    # Enforce RLS context on session based on user role
    await switch_to_app_role(db)
    if role == "PLATFORM_SUPER_ADMIN":
        await set_platform_admin_context(db, enforce_role=False)
    elif tenant_id is not None:
        await set_tenant_context(db, tenant_id, enforce_role=False)
    else:
        raise credentials_exception

    # Query user within active RLS context
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if user is None:
        raise credentials_exception

    # Fetch assigned branch IDs for supervisors or users
    assignments_res = await db.execute(
        select(UserBranchAssignment.branch_id).where(UserBranchAssignment.user_id == user_id)
    )
    assigned_branch_ids = [row[0] for row in assignments_res.fetchall()]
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
