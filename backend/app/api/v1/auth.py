"""
ORDURA Authentication Endpoints (/api/v1/auth).
"""

from datetime import timedelta
from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import (
    get_current_active_user,
    get_db,
    log_security_event,
)
from backend.app.core.config import settings
from backend.app.core.rls import (
    set_auth_email_context,
    set_platform_admin_context,
    set_tenant_context,
    switch_to_app_role,
)
from backend.app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    verify_password,
)
from backend.app.models.user import User
from backend.app.models.user_branch_assignment import UserBranchAssignment
from backend.app.schemas.auth import (
    CurrentUserResponse,
    LoginRequest,
    RefreshTokenRequest,
    TokenResponse,
)

router = APIRouter()


@router.post(
    "/login",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate user and issue JWT token pair",
)
async def login(
    payload: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    """
    Authenticates a user via email and password using Argon2id.
    
    Resolves the Auth Login Deadlock by injecting `ordura.auth_email` into the session
    under the unprivileged `ordura_app` role.
    Logs all authentication attempts (SUCCESS / FAILURE) to `security_audit_logs`.
    """
    client_ip = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    normalized_email = payload.email.strip().lower()

    # Start transaction explicitly so we can commit audit logs on failures
    if not db.in_transaction():
        await db.begin()

    # Step 1: Switch to unprivileged role and inject auth_email context
    await switch_to_app_role(db)
    await set_auth_email_context(db, normalized_email, enforce_role=False)

    # Step 2: Query user matching the normalized email
    query = select(User).where(func.lower(User.email) == normalized_email)
    result = await db.execute(query)
    user = result.scalar_one_or_none()

    # Step 3: Handle unknown user
    if user is None:
        await log_security_event(
            db,
            actor_type="USER",
            actor_id=normalized_email,
            action="USER_LOGIN_FAILED",
            resource_type="AUTH",
            status="FAILURE",
            ip_address=client_ip,
            user_agent=user_agent,
            details={"reason": "User not found", "email": normalized_email},
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Step 4: Handle inactive account
    if not user.is_active:
        await log_security_event(
            db,
            tenant_id=user.tenant_id,
            actor_type="USER",
            actor_id=str(user.id),
            action="USER_LOGIN_FAILED",
            resource_type="AUTH",
            status="FAILURE",
            ip_address=client_ip,
            user_agent=user_agent,
            details={"reason": "Inactive account", "email": normalized_email},
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled",
        )

    # Step 5: Verify password hash with Argon2id
    if not verify_password(payload.password, user.hashed_password):
        await log_security_event(
            db,
            tenant_id=user.tenant_id,
            actor_type="USER",
            actor_id=str(user.id),
            action="USER_LOGIN_FAILED",
            resource_type="AUTH",
            status="FAILURE",
            ip_address=client_ip,
            user_agent=user_agent,
            details={"reason": "Password mismatch", "email": normalized_email},
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Step 6: Generate JWT access and refresh token pair
    access_token = create_access_token(
        subject=user.id,
        tenant_id=user.tenant_id,
        role=user.role,
        email=user.email,
    )
    refresh_token = create_refresh_token(
        subject=user.id,
        tenant_id=user.tenant_id,
        role=user.role,
        email=user.email,
    )

    # Step 7: Record audit trail of successful login
    await log_security_event(
        db,
        tenant_id=user.tenant_id,
        actor_type="USER",
        actor_id=str(user.id),
        action="USER_LOGIN_SUCCESS",
        resource_type="AUTH",
        resource_id=str(user.id),
        status="SUCCESS",
        ip_address=client_ip,
        user_agent=user_agent,
        details={"role": user.role},
    )
    await db.commit()

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        tenant_id=user.tenant_id,
    )


@router.post(
    "/refresh",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Renew access token using a valid refresh token",
)
async def refresh_token(
    payload: RefreshTokenRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    """Validates the refresh token and issues a new access/refresh token pair."""
    client_ip = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")

    try:
        token_data = decode_token(payload.refresh_token, expected_type="refresh")
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user_id_str = token_data.get("sub")
    role = token_data.get("role")
    tenant_id_str = token_data.get("tenant_id")

    if not user_id_str:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id = uuid.UUID(user_id_str)
    tenant_id = uuid.UUID(tenant_id_str) if tenant_id_str else None

    async with db.begin():
        await switch_to_app_role(db)
        if role == "PLATFORM_SUPER_ADMIN":
            await set_platform_admin_context(db, enforce_role=False)
        elif tenant_id is not None:
            await set_tenant_context(db, tenant_id, enforce_role=False)

        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User inactive or no longer exists",
                headers={"WWW-Authenticate": "Bearer"},
            )

        new_access_token = create_access_token(
            subject=user.id,
            tenant_id=user.tenant_id,
            role=user.role,
            email=user.email,
        )
        new_refresh_token = create_refresh_token(
            subject=user.id,
            tenant_id=user.tenant_id,
            role=user.role,
            email=user.email,
        )

        await log_security_event(
            db,
            tenant_id=user.tenant_id,
            actor_type="USER",
            actor_id=str(user.id),
            action="TOKEN_REFRESH",
            resource_type="AUTH",
            status="SUCCESS",
            ip_address=client_ip,
            user_agent=user_agent,
        )

        return TokenResponse(
            access_token=new_access_token,
            refresh_token=new_refresh_token,
            token_type="bearer",
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=user.role,
            tenant_id=user.tenant_id,
        )


@router.get(
    "/me",
    response_model=CurrentUserResponse,
    status_code=status.HTTP_200_OK,
    summary="Get authenticated user profile and assigned branches",
)
async def get_current_user_profile(
    current_user: User = Depends(get_current_active_user),
) -> CurrentUserResponse:
    """Returns the profile of the currently authenticated user with assigned branches."""
    assigned_branch_ids = getattr(current_user, "assigned_branch_ids", [])
    return CurrentUserResponse(
        id=current_user.id,
        email=current_user.email,
        full_name=current_user.full_name,
        role=current_user.role,
        tenant_id=current_user.tenant_id,
        is_active=current_user.is_active,
        assigned_branch_ids=assigned_branch_ids,
    )
