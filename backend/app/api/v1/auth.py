"""
ORDURA Authentication Endpoints (`/api/v1/auth` — Pre-Phase 3 Gate, Slice 2).

Implements:
- `POST /api/v1/auth/login`:
  * Process-local bounded rate limiting (IP+email & IP), optional-when-absent Origin check,
    Argon2id offloaded to `asyncio.to_thread` with dummy hash timing equalization, generic
    non-enumerating `401` across unknown user / bad password / inactive account, server-side
    hashed session creation via `fn_auth_create_session`, and `HttpOnly` host-only Refresh Cookie.
- `POST /api/v1/auth/refresh`:
  * Cookie-only refresh transport (ZERO JSON refresh_token input or output), strict `Origin`
    validation against unified `CORS_ORIGINS`, mandatory server-validated `X-CSRF-Token`,
    process-local rate limiting (IP & IP+family_id; NEVER raw token), pre-tenant-context atomic
    rotation & Token Reuse Detection via `fn_auth_rotate_refresh_session` (supporting
    `PLATFORM_SUPER_ADMIN` with `tenant_id IS NULL`), DB-authoritative claim verification.
- `POST /api/v1/auth/logout`:
  * Strict `Origin` + `X-CSRF-Token` validation, session-family revocation via
    `fn_auth_revoke_session`, exact matching cookie deletion (`Path`, `SameSite`, `Secure`,
    `HttpOnly`, host-only), and safe idempotent repeated-logout handling.
- `POST` / `GET /api/v1/auth/password/reset-requests`:
  * Signed-out, non-enumerating request for a new password, and the list the responsible admin answers.
- `GET /api/v1/auth/me`:
  * Authenticated user profile and assigned branches under hardened `get_current_user`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional
import uuid
from pydantic import BaseModel, ConfigDict, SecretStr

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import (
    _KNOWN_USER_ROLES,
    get_current_active_user,
    get_db,
    log_security_event,
)
from backend.app.core.config import Settings, settings
from backend.app.core.exceptions import RateLimitExceededError
from backend.app.core.rate_limit import (
    BoundedProcessLocalRateLimiter,
    OriginValidationError,
    auth_rate_limiter,
    build_login_account_rate_limit_key,
    build_login_rate_limit_keys,
    build_refresh_rate_limit_keys,
    extract_client_ip,
    sanitize_user_agent,
    validate_request_origin,
)
from backend.app.core.refresh_replay import RefreshReplayWindow, get_refresh_replay_window
from backend.app.core.rls import (
    SETTING_PLATFORM_ADMIN,
    set_auth_email_context,
    set_config_param,
    set_tenant_context,
    switch_to_app_role,
)
from backend.app.core.security import (
    constant_time_equals,
    hash_password_async,
    password_stamp,
    stamp_matches,
    create_access_token,
    create_refresh_token,
    decode_token,
    generate_csrf_token,
    get_dummy_password_hash,
    hash_csrf_token,
    hash_refresh_jti,
    hash_refresh_token,
    verify_password_async,
)
from backend.app.models.security_audit_log import SecurityAuditLog
from backend.app.models.tenant import Tenant
from backend.app.models.user import User
from backend.app.schemas.auth import (
    CurrentUserResponse,
    LoginRequest,
    LogoutResponse,
    PasswordResetRequestCreate,
    PasswordResetRequestDTO,
    PasswordResetRequestReceipt,
    TokenResponse,
)
from backend.app.services.auth_session_service import (
    AuthSessionService,
    RotateRefreshResult,
    auth_session_service,
)

router = APIRouter()

_GENERIC_LOGIN_ERROR = "Invalid email or password"
_GENERIC_AUTH_ERROR = "Could not validate credentials"
_GENERIC_CSRF_ERROR = "CSRF validation failed"
_GENERIC_ORIGIN_ERROR = "Origin not allowed"
_MAX_CSRF_HEADER_LEN = 256


def get_auth_session_service() -> AuthSessionService:
    """FastAPI dependency returning the auth session gateway service (overridable in offline tests)."""
    return auth_session_service


def get_auth_rate_limiter() -> BoundedProcessLocalRateLimiter:
    """FastAPI dependency returning the process-local auth rate limiter (overridable in tests)."""
    return auth_rate_limiter


def _get_active_settings(request: Request) -> Settings:
    if getattr(request, "app", None) is not None:
        return getattr(request.app.state, "settings", settings)
    return settings


def _extract_request_metadata(
    request: Request,
    active_settings: Settings,
) -> tuple[Optional[str], Optional[str]]:
    peer_host = request.client.host if request.client else None
    client_ip = extract_client_ip(
        peer_host,
        x_forwarded_for=request.headers.get("x-forwarded-for"),
        trusted_proxy_networks=active_settings.trusted_proxy_networks,
    )
    user_agent = sanitize_user_agent(request.headers.get("user-agent"))
    return client_ip, user_agent


def _enforce_origin(
    request: Request,
    active_settings: Settings,
    *,
    required: bool,
) -> None:
    try:
        validate_request_origin(
            request.headers.get("origin"),
            allowed_origins=active_settings.cors_origins_list,
            required=required,
        )
    except OriginValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_GENERIC_ORIGIN_ERROR,
        ) from exc


def _validate_csrf_token_syntax(raw_val: Optional[str]) -> Optional[str]:
    if not isinstance(raw_val, str):
        return None
    cleaned = raw_val.strip()
    if (
        not cleaned
        or len(cleaned) > _MAX_CSRF_HEADER_LEN
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned)
    ):
        return None
    return cleaned


def _validate_double_submit_csrf(request: Request, active_settings: Settings) -> str:
    """
    Enforces the Double-Submit CSRF Cookie contract (`§4.2`, `§4.4`):
    1. `ordura_csrf_token` cookie MUST be present and syntactically valid.
    2. `X-CSRF-Token` header MUST be present and syntactically valid.
    3. Header and cookie MUST match via constant-time `hmac.compare_digest`.
    Fails closed with HTTP 403 on any missing or mismatched component (NEVER bypassable).
    """
    csrf_cookie = _validate_csrf_token_syntax(
        request.cookies.get(active_settings.AUTH_CSRF_COOKIE_NAME)
    )
    csrf_header = _validate_csrf_token_syntax(
        request.headers.get(active_settings.AUTH_CSRF_HEADER_NAME)
    )
    if csrf_cookie is None or csrf_header is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_GENERIC_CSRF_ERROR,
        )
    if not constant_time_equals(csrf_header, csrf_cookie):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_GENERIC_CSRF_ERROR,
        )
    return csrf_header


def _set_refresh_cookie(
    response: Response,
    *,
    refresh_token: str,
    expires_at: datetime,
    active_settings: Settings,
) -> None:
    remaining_seconds = int((expires_at - datetime.now(timezone.utc)).total_seconds())
    max_age = max(1, remaining_seconds)
    # Host-only HttpOnly cookie: `domain` is intentionally omitted (`§4.1`)
    response.set_cookie(
        key=active_settings.AUTH_REFRESH_COOKIE_NAME,
        value=refresh_token,
        max_age=max_age,
        path=active_settings.AUTH_REFRESH_COOKIE_PATH,
        httponly=True,
        secure=active_settings.effective_auth_cookie_secure,
        samesite=active_settings.AUTH_REFRESH_COOKIE_SAMESITE,
    )


def _set_csrf_cookie(
    response: Response,
    *,
    csrf_token: str,
    expires_at: datetime,
    active_settings: Settings,
) -> None:
    remaining_seconds = int((expires_at - datetime.now(timezone.utc)).total_seconds())
    max_age = max(1, remaining_seconds)
    # Host-only non-HttpOnly cookie at Path=/ so React SPA can read via document.cookie (`§4.2`)
    response.set_cookie(
        key=active_settings.AUTH_CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=max_age,
        path=active_settings.AUTH_CSRF_COOKIE_PATH,
        httponly=False,
        secure=active_settings.effective_auth_cookie_secure,
        samesite=active_settings.AUTH_REFRESH_COOKIE_SAMESITE,
    )


def _clear_refresh_cookie(response: Response, *, active_settings: Settings) -> None:
    # Exact matching attributes (`Path=/api/v1/auth`, `SameSite`, `Secure`, `HttpOnly`, host-only)
    response.delete_cookie(
        key=active_settings.AUTH_REFRESH_COOKIE_NAME,
        path=active_settings.AUTH_REFRESH_COOKIE_PATH,
        httponly=True,
        secure=active_settings.effective_auth_cookie_secure,
        samesite=active_settings.AUTH_REFRESH_COOKIE_SAMESITE,
    )


def _clear_csrf_cookie(response: Response, *, active_settings: Settings) -> None:
    # Exact matching attributes (`Path=/`, `SameSite`, `Secure`, `HttpOnly=False`, host-only)
    response.delete_cookie(
        key=active_settings.AUTH_CSRF_COOKIE_NAME,
        path=active_settings.AUTH_CSRF_COOKIE_PATH,
        httponly=False,
        secure=active_settings.effective_auth_cookie_secure,
        samesite=active_settings.AUTH_REFRESH_COOKIE_SAMESITE,
    )


def _parse_refresh_jwt_claims(
    token_data: dict[str, Any],
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, str, Optional[uuid.UUID], str]:
    """
    Strictly validates and parses refresh JWT claims without ever leaking `ValueError`/`TypeError`
    as HTTP 500 (`DEF-03`).
    Returns `(user_id, family_id, jti, role, tenant_id, email)`.
    """
    sub_raw = token_data.get("sub")
    fam_raw = token_data.get("fam")
    jti_raw = token_data.get("jti")
    role_raw = token_data.get("role")
    tenant_raw = token_data.get("tenant_id")
    email_raw = token_data.get("email")

    if (
        not isinstance(sub_raw, str)
        or not isinstance(fam_raw, str)
        or not isinstance(jti_raw, str)
        or not isinstance(role_raw, str)
        or role_raw not in _KNOWN_USER_ROLES
    ):
        raise ValueError("Invalid refresh token claims")

    user_id = uuid.UUID(sub_raw)
    family_id = uuid.UUID(fam_raw)
    jti = uuid.UUID(jti_raw)

    if tenant_raw is None:
        tenant_id = None
    elif isinstance(tenant_raw, str) and tenant_raw.strip():
        tenant_id = uuid.UUID(tenant_raw)
    else:
        raise ValueError("Invalid tenant_id claim")

    if role_raw == "PLATFORM_SUPER_ADMIN" and tenant_id is not None:
        raise ValueError("Inconsistent PLATFORM_SUPER_ADMIN tenant_id")
    if role_raw != "PLATFORM_SUPER_ADMIN" and tenant_id is None:
        raise ValueError("Missing tenant_id for tenant-scoped role")

    email = email_raw.strip().lower() if isinstance(email_raw, str) else ""
    return user_id, family_id, jti, role_raw, tenant_id, email


def _raise_rate_limited(exc: RateLimitExceededError) -> None:
    retry_after = max(1, int(exc.retry_after_seconds or 1))
    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Too many authentication requests. Please retry later.",
        headers={"Retry-After": str(retry_after)},
    ) from exc


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: SecretStr
    new_password: SecretStr
    target_email: str | None = None


def can_reset_password(actor: User, target: User) -> bool:
    if not target.is_active or target.tenant_id is None:
        return False
    if actor.role == "PLATFORM_SUPER_ADMIN" and actor.tenant_id is None:
        return target.role == "RESTAURANT_ADMIN"
    return (actor.role == "RESTAURANT_ADMIN" and target.role in ("CASHIER", "BRANCH_SUPERVISOR")
            and actor.tenant_id == target.tenant_id)


@router.post("/password")
async def change_password(
    body: PasswordChange,
    request: Request,
    actor: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
    limiter: BoundedProcessLocalRateLimiter = Depends(get_auth_rate_limiter),
) -> dict[str, bool]:
    cfg = _get_active_settings(request)
    _enforce_origin(request, cfg, required=False)
    ip, ua = _extract_request_metadata(request, cfg)
    current = body.current_password.get_secret_value()
    new = body.new_password.get_secret_value()
    if not 12 <= len(new.strip()) <= 128 or len(new) > 128 or len(current) > 1024:
        raise HTTPException(400, detail="Invalid password length.")
    try:
        limiter.check_and_record(
            f"password-change:{actor.id}", enabled=cfg.AUTH_RATE_LIMIT_ENABLED,
            max_requests=cfg.AUTH_LOGIN_RATE_LIMIT_MAX_REQUESTS,
            window_seconds=cfg.AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS,
            max_buckets_override=cfg.AUTH_RATE_LIMIT_MAX_BUCKETS,
        )
    except RateLimitExceededError as exc:
        _raise_rate_limited(exc)
    if not await verify_password_async(current, actor.hashed_password):
        raise HTTPException(403, detail="Password change denied.")
    if current == new:
        raise HTTPException(400, detail="Choose a different password.")
    target = actor
    if body.target_email is not None:
        if actor.role not in ("PLATFORM_SUPER_ADMIN", "RESTAURANT_ADMIN"):
            raise HTTPException(403, detail="Password change denied.")
        query = select(User).where(func.lower(User.email) == body.target_email.strip().lower())
        if actor.tenant_id is not None:
            query = query.where(User.tenant_id == actor.tenant_id)
        target = await db.scalar(query.with_for_update())
        if target is None or not can_reset_password(actor, target):
            raise HTTPException(403, detail="Password change denied.")
        if actor.tenant_id is None:
            await set_config_param(db, SETTING_PLATFORM_ADMIN, "false")
            await set_tenant_context(db, target.tenant_id, enforce_role=False)
    else:
        locked_hash = await db.scalar(select(User.hashed_password).where(User.id == actor.id).with_for_update())
        if locked_hash != actor.hashed_password:
            raise HTTPException(409, detail="Sign in again.")
    target.hashed_password = await hash_password_async(new)
    await db.flush()
    await log_security_event(
        db, tenant_id=target.tenant_id, actor_type="USER", actor_id=str(actor.id),
        action="PASSWORD_CHANGE" if target is actor else "PASSWORD_RESET",
        resource_type="user", resource_id=str(target.id), status="SUCCESS",
        ip_address=ip, user_agent=ua,
    )
    await db.commit()
    return {"changed": True}


_RESET_REQUESTED = "PASSWORD_RESET_REQUESTED"
_RESET_REQUEST_LIFETIME = timedelta(days=7)
# Whoever changed the password, had it changed, or remembered it and signed in no longer needs help.
_RESET_SETTLED = ("PASSWORD_CHANGE", "PASSWORD_RESET", "USER_LOGIN_SUCCESS")


@router.post("/password/reset-requests", response_model=PasswordResetRequestReceipt,
             status_code=status.HTTP_202_ACCEPTED,
             summary="Ask the person in charge of the account for a new password")
async def request_password_reset(
    body: PasswordResetRequestCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    limiter: BoundedProcessLocalRateLimiter = Depends(get_auth_rate_limiter),
) -> PasswordResetRequestReceipt:
    """
    Signed-out request. The answer is the same whether or not the account exists, and nothing about the
    account changes: the request is an audit event that `GET /password/reset-requests` shows to the
    restaurant admin (or to the platform team, for a restaurant admin), who sets the new password.
    """
    cfg = _get_active_settings(request)
    _enforce_origin(request, cfg, required=False)
    ip, ua = _extract_request_metadata(request, cfg)
    email = body.email.strip().lower()
    account_key, ip_key = build_login_rate_limit_keys(ip, email)
    try:
        for key, limit in ((account_key, cfg.AUTH_LOGIN_RATE_LIMIT_MAX_REQUESTS),
                           (ip_key, cfg.AUTH_LOGIN_IP_RATE_LIMIT_MAX_REQUESTS)):
            limiter.check_and_record(
                f"password-reset:{key}", enabled=cfg.AUTH_RATE_LIMIT_ENABLED, max_requests=limit,
                window_seconds=cfg.AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS,
                max_buckets_override=cfg.AUTH_RATE_LIMIT_MAX_BUCKETS,
            )
    except RateLimitExceededError as exc:
        _raise_rate_limited(exc)

    if not db.in_transaction():
        await db.begin()
    await switch_to_app_role(db)
    await set_auth_email_context(db, email, enforce_role=False)
    user = await db.scalar(select(User).where(func.lower(User.email) == email))
    known = user is not None and user.is_active and user.tenant_id is not None
    await log_security_event(
        db, tenant_id=user.tenant_id if known else None, actor_type="USER",
        actor_id=str(user.id) if known else email[:100],
        action=_RESET_REQUESTED, resource_type="user", resource_id=str(user.id) if known else None,
        status="SUCCESS" if known else "FAILURE", ip_address=ip, user_agent=ua,
    )
    await db.commit()
    return PasswordResetRequestReceipt()


@router.get("/password/reset-requests", response_model=list[PasswordResetRequestDTO],
            summary="Open password requests that the signed-in admin can answer")
async def list_password_reset_requests(
    actor: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> list[PasswordResetRequestDTO]:
    """Rows come through the caller's RLS context, then `can_reset_password` keeps the accounts they may answer."""
    if actor.role not in ("PLATFORM_SUPER_ADMIN", "RESTAURANT_ADMIN"):
        raise HTTPException(403, detail="Password change denied.")
    rows = await db.execute(
        select(SecurityAuditLog.action, SecurityAuditLog.actor_id, SecurityAuditLog.resource_id,
               func.max(SecurityAuditLog.created_at))
        .where(SecurityAuditLog.action.in_((_RESET_REQUESTED, *_RESET_SETTLED)),
               SecurityAuditLog.status == "SUCCESS",
               SecurityAuditLog.created_at >= datetime.now(timezone.utc) - _RESET_REQUEST_LIFETIME)
        .group_by(SecurityAuditLog.action, SecurityAuditLog.actor_id, SecurityAuditLog.resource_id))
    requested: dict[str, datetime] = {}
    settled: dict[str, datetime] = {}
    for action, actor_id, resource_id, at in rows:
        # A sign-in names the session as its resource, so the account is the actor.
        account = actor_id if action == "USER_LOGIN_SUCCESS" else resource_id
        latest = requested if action == _RESET_REQUESTED else settled
        latest[account] = max(at, latest.get(account, at))
    waiting = {uuid.UUID(a): at for a, at in requested.items() if a not in settled or settled[a] < at}
    if not waiting:
        return []
    people = await db.execute(
        select(User, Tenant.name).join(Tenant, Tenant.id == User.tenant_id).where(User.id.in_(waiting)))
    return sorted(
        (PasswordResetRequestDTO(user_id=user.id, full_name=user.full_name, email=user.email, role=user.role,
                                 restaurant_name=restaurant, requested_at=waiting[user.id])
         for user, restaurant in people if can_reset_password(actor, user)),
        key=lambda item: item.requested_at, reverse=True)


@router.post(
    "/login",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate user, create server-side session, and set HttpOnly refresh cookie",
    responses={
        401: {"description": "Unknown email, wrong password or inactive account; the three are not told apart."},
        403: {"description": "`Origin` header is present and not allowed."},
        429: {"description": "Too many attempts for the address, or for the account from all addresses. See `Retry-After`."},
    },
)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    session_svc: AuthSessionService = Depends(get_auth_session_service),
    limiter: BoundedProcessLocalRateLimiter = Depends(get_auth_rate_limiter),
) -> TokenResponse:
    """
    Authenticates a user via email and password using non-blocking Argon2id (`asyncio.to_thread`).

    Security controls (`DEF-02`, `DEF-03`, `Decision Freeze §3`):
    - Enforces `Origin` allowlist when an `Origin` header is present.
    - Enforces process-local bounded rate limiting (HTTP `429` + `Retry-After`).
    - Runs Argon2id verification against a cached dummy hash when user is absent and checks
      `is_active` strictly AFTER password verification, returning identical generic `401`
      across unknown email, wrong password, and inactive account.
    - Persists only hashed refresh token / JTI / CSRF token via `fn_auth_create_session` and
      delivers the refresh token strictly inside an `HttpOnly` host-only cookie (never JSON).
    """
    active_settings = _get_active_settings(request)
    client_ip, user_agent = _extract_request_metadata(request, active_settings)
    normalized_email = payload.email.strip().lower()

    # Step 1: Validate Origin when sent by browser clients
    _enforce_origin(request, active_settings, required=False)

    # Step 2: Process-local bounded rate limiting (IP+email & IP)
    ip_email_key, ip_key = build_login_rate_limit_keys(client_ip, normalized_email)
    try:
        limiter.check_and_record(
            ip_email_key,
            enabled=active_settings.AUTH_RATE_LIMIT_ENABLED,
            max_requests=active_settings.AUTH_LOGIN_RATE_LIMIT_MAX_REQUESTS,
            window_seconds=active_settings.AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS,
            max_buckets_override=active_settings.AUTH_RATE_LIMIT_MAX_BUCKETS,
        )
        limiter.check_and_record(
            ip_key,
            enabled=active_settings.AUTH_RATE_LIMIT_ENABLED,
            max_requests=active_settings.AUTH_LOGIN_IP_RATE_LIMIT_MAX_REQUESTS,
            window_seconds=active_settings.AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS,
            max_buckets_override=active_settings.AUTH_RATE_LIMIT_MAX_BUCKETS,
        )
        limiter.check_and_record(
            build_login_account_rate_limit_key(normalized_email),
            enabled=active_settings.AUTH_RATE_LIMIT_ENABLED,
            max_requests=active_settings.AUTH_LOGIN_ACCOUNT_RATE_LIMIT_MAX_REQUESTS,
            window_seconds=active_settings.AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS,
            max_buckets_override=active_settings.AUTH_RATE_LIMIT_MAX_BUCKETS,
        )
    except RateLimitExceededError as exc:
        _raise_rate_limited(exc)

    async def load_account() -> Optional[User]:
        if not db.in_transaction():
            await db.begin()
        await switch_to_app_role(db)
        await set_auth_email_context(db, normalized_email, enforce_role=False)
        query = select(User).where(func.lower(User.email) == normalized_email)
        result = await db.execute(query.execution_options(populate_existing=True))
        return result.scalar_one_or_none()

    # Step 3: Verify direct ordura_app role and resolve user via auth_email RLS
    user = await load_account()

    # Step 4: Always execute Argon2id off the asyncio event loop (dummy hash if user is None).
    # The commit gives the pooled connection back first: production has four, and a queue of
    # sign-ins must not keep them from everyone else.
    candidate_hash = user.hashed_password if user is not None else get_dummy_password_hash()
    await db.commit()
    password_valid = await verify_password_async(payload.password, candidate_hash)

    # The account may have changed meanwhile, so the decision uses a fresh copy.
    user = await load_account()
    password_valid = password_valid and user is not None and user.hashed_password == candidate_hash

    # Step 5: Generic non-enumerating 401 for missing user, wrong password, OR inactive account
    if user is None or not password_valid or not user.is_active:
        if user is None:
            internal_reason = "USER_NOT_FOUND"
            audit_tenant_id = None
            audit_actor_id = normalized_email
        elif not password_valid:
            internal_reason = "PASSWORD_MISMATCH"
            audit_tenant_id = user.tenant_id
            audit_actor_id = str(user.id)
        else:
            internal_reason = "INACTIVE_ACCOUNT"
            audit_tenant_id = user.tenant_id
            audit_actor_id = str(user.id)

        await log_security_event(
            db,
            tenant_id=audit_tenant_id,
            actor_type="USER",
            actor_id=audit_actor_id,
            action="USER_LOGIN_FAILED",
            resource_type="AUTH",
            status="FAILURE",
            ip_address=client_ip,
            user_agent=user_agent,
            details={"reason": internal_reason},
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_GENERIC_LOGIN_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Step 6: Mint short-lived access token, family-bound refresh JWT, and session-bound CSRF token
    now = datetime.now(timezone.utc)
    refresh_expires_at = now + timedelta(days=active_settings.REFRESH_TOKEN_EXPIRE_DAYS)
    family_id = uuid.uuid4()
    refresh_jti = uuid.uuid4()
    csrf_token = generate_csrf_token()

    access_token = create_access_token(
        subject=user.id,
        credential_version=password_stamp(user.hashed_password),
        tenant_id=user.tenant_id,
        role=user.role,
        email=user.email,
        settings_obj=active_settings,
    )
    refresh_token = create_refresh_token(
        subject=user.id,
        credential_version=password_stamp(user.hashed_password),
        tenant_id=user.tenant_id,
        role=user.role,
        email=user.email,
        expires_delta=timedelta(days=active_settings.REFRESH_TOKEN_EXPIRE_DAYS),
        family_id=family_id,
        jti=refresh_jti,
        settings_obj=active_settings,
    )

    # Step 7: Persist hashed session & initial refresh token via narrow SECURITY DEFINER gateway
    created_session = await session_svc.create_session(
        db,
        family_id=family_id,
        user_id=user.id,
        tenant_id=user.tenant_id,
        csrf_token_hash=hash_csrf_token(csrf_token, secret_key=active_settings.SECRET_KEY),
        jti_hash=hash_refresh_jti(refresh_jti, secret_key=active_settings.SECRET_KEY),
        token_hash=hash_refresh_token(refresh_token, secret_key=active_settings.SECRET_KEY),
        expires_at=refresh_expires_at,
        ip_address=client_ip,
        user_agent=user_agent,
    )

    # Step 8: Record audit trail (ZERO raw tokens or CSRF tokens logged)
    await log_security_event(
        db,
        tenant_id=user.tenant_id,
        actor_type="USER",
        actor_id=str(user.id),
        action="USER_LOGIN_SUCCESS",
        resource_type="AUTH",
        resource_id=str(created_session.session_id),
        status="SUCCESS",
        ip_address=client_ip,
        user_agent=user_agent,
        details={"role": user.role, "family_id": str(family_id)},
    )
    await db.commit()

    # Step 9: Transport refresh token in HttpOnly cookie & CSRF token in Double-Submit cookie (never JSON)
    _set_refresh_cookie(
        response,
        refresh_token=refresh_token,
        expires_at=created_session.expires_at,
        active_settings=active_settings,
    )
    _set_csrf_cookie(
        response,
        csrf_token=csrf_token,
        expires_at=created_session.expires_at,
        active_settings=active_settings,
    )

    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=active_settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        tenant_id=user.tenant_id,
    )


async def _account_still_matches(
    db: AsyncSession, rotation: RotateRefreshResult, credential_version: Optional[str]
) -> bool:
    """Checks the stored account behind a refresh: active, same role and tenant, same password."""
    await set_auth_email_context(db, rotation.email, enforce_role=False)
    result = await db.execute(select(User).where(User.id == rotation.user_id))
    stored = result.scalar_one_or_none()
    return (
        stored is not None
        and stored.is_active
        and stored.role == rotation.role
        and stored.tenant_id == rotation.tenant_id
        and stamp_matches(credential_version, stored.hashed_password)
    )


@router.post(
    "/refresh",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Rotate HttpOnly refresh cookie atomically and issue a new access token",
)
async def refresh_token(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    session_svc: AuthSessionService = Depends(get_auth_session_service),
    limiter: BoundedProcessLocalRateLimiter = Depends(get_auth_rate_limiter),
    replay_window: RefreshReplayWindow = Depends(get_refresh_replay_window),
) -> TokenResponse:
    """
    Atomically rotates the `HttpOnly` refresh cookie and issues a fresh short-lived access token.

    Security controls (`DEF-02`, `DEF-03`, `§4.4`, `§6`):
    - Rejects missing/disallowed `Origin`, missing/mismatched `ordura_csrf_token` cookie or
      `X-CSRF-Token` header, or missing `ordura_refresh_token` cookie with HTTP `403`.
    - Handles malformed UUIDs and missing/invalid JWT claims safely as `401` (ZERO `500`s).
    - Executes pre-tenant-context atomic rotation and Token Reuse Detection via
      `fn_auth_rotate_refresh_session` (`FOR UPDATE` family lock), supporting both
      `PLATFORM_SUPER_ADMIN` (`tenant_id IS NULL`) and tenant users without `BYPASSRLS`.
    - Explicitly commits revocation transactions (e.g. `TOKEN_REUSE_DETECTED`) strictly BEFORE
      raising generic `HTTPException(401)` so revocation is durable across independent connections.
    - Rotates ONLY `ordura_refresh_token`; keeps `ordura_csrf_token` unchanged for the session.
    """
    active_settings = _get_active_settings(request)
    client_ip, user_agent = _extract_request_metadata(request, active_settings)

    # Step 1: Mandatory Origin, Double-Submit CSRF (cookie == header), and Refresh Cookie presence (`403`)
    _enforce_origin(request, active_settings, required=True)
    csrf_value = _validate_double_submit_csrf(request, active_settings)

    raw_refresh_cookie = request.cookies.get(active_settings.AUTH_REFRESH_COOKIE_NAME)
    if not raw_refresh_cookie or not raw_refresh_cookie.strip():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_GENERIC_CSRF_ERROR,
        )

    # Step 2: Process-local IP rate limit BEFORE JWT verification
    ip_key, _ = build_refresh_rate_limit_keys(client_ip, None)
    try:
        limiter.check_and_record(
            ip_key,
            enabled=active_settings.AUTH_RATE_LIMIT_ENABLED,
            max_requests=active_settings.AUTH_REFRESH_RATE_LIMIT_MAX_REQUESTS,
            window_seconds=active_settings.AUTH_REFRESH_RATE_LIMIT_WINDOW_SECONDS,
            max_buckets_override=active_settings.AUTH_RATE_LIMIT_MAX_BUCKETS,
        )
    except RateLimitExceededError as exc:
        _raise_rate_limited(exc)

    # Step 3: Decode & validate JWT + UUID claims safely (ZERO 500)
    try:
        token_data = decode_token(
            raw_refresh_cookie,
            expected_type="refresh",
            settings_obj=active_settings,
        )
        user_id, family_id, presented_jti, jwt_role, jwt_tenant_id, jwt_email = (
            _parse_refresh_jwt_claims(token_data)
        )
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_GENERIC_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    # Step 4: Secondary rate-limit bucket keyed by (client_ip, family_id) — NEVER raw token
    _, family_key = build_refresh_rate_limit_keys(client_ip, family_id)
    if family_key is not None:
        try:
            limiter.check_and_record(
                family_key,
                enabled=active_settings.AUTH_RATE_LIMIT_ENABLED,
                max_requests=active_settings.AUTH_REFRESH_FAMILY_RATE_LIMIT_MAX_REQUESTS,
                window_seconds=active_settings.AUTH_REFRESH_RATE_LIMIT_WINDOW_SECONDS,
                max_buckets_override=active_settings.AUTH_RATE_LIMIT_MAX_BUCKETS,
            )
        except RateLimitExceededError as exc:
            _raise_rate_limited(exc)

    # Step 5: Prepare candidate rotated refresh JWT & digests (sent to client ONLY if ROTATED)
    now = datetime.now(timezone.utc)
    candidate_expires_at = now + timedelta(days=active_settings.REFRESH_TOKEN_EXPIRE_DAYS)
    new_jti = uuid.uuid4()
    new_refresh_token = create_refresh_token(
        subject=user_id,
        tenant_id=jwt_tenant_id,
        role=jwt_role,
        email=jwt_email,
        credential_version=token_data.get('cv'),
        expires_delta=timedelta(days=active_settings.REFRESH_TOKEN_EXPIRE_DAYS),
        family_id=family_id,
        jti=new_jti,
        settings_obj=active_settings,
    )

    presented_token_hash = hash_refresh_token(
        raw_refresh_cookie, secret_key=active_settings.SECRET_KEY
    )
    presented_csrf_hash = hash_csrf_token(csrf_value, secret_key=active_settings.SECRET_KEY)
    new_token_hash = hash_refresh_token(new_refresh_token, secret_key=active_settings.SECRET_KEY)
    replay_binding = f"{client_ip}|{user_agent}|{presented_csrf_hash}"

    async def finish_refresh(
        rotation: RotateRefreshResult, issued_refresh_token: str, *, replayed: bool
    ) -> TokenResponse:
        new_access_token = create_access_token(
            subject=rotation.user_id,
            credential_version=token_data.get('cv'),
            tenant_id=rotation.tenant_id,
            role=rotation.role,
            email=rotation.email,
            settings_obj=active_settings,
        )

        if rotation.tenant_id is not None:
            await set_tenant_context(db, rotation.tenant_id, enforce_role=False)

        await log_security_event(
            db,
            tenant_id=rotation.tenant_id,
            actor_type="USER",
            actor_id=str(rotation.user_id),
            action="TOKEN_REFRESH",
            resource_type="AUTH",
            resource_id=str(rotation.session_id) if rotation.session_id is not None else None,
            status="SUCCESS",
            ip_address=client_ip,
            user_agent=user_agent,
            details={"role": rotation.role, "family_id": str(family_id)}
            | ({"replayed": True} if replayed else {}),
        )
        await db.commit()

        # Step 8: Rotate ONLY HttpOnly Refresh Cookie; keep existing CSRF cookie unchanged (`§4.4`)
        _set_refresh_cookie(
            response,
            refresh_token=issued_refresh_token,
            expires_at=rotation.expires_at,
            active_settings=active_settings,
        )

        return TokenResponse(
            access_token=new_access_token,
            token_type="bearer",
            expires_in=active_settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            user_id=rotation.user_id,
            email=rotation.email,
            full_name=rotation.full_name,
            role=rotation.role,
            tenant_id=rotation.tenant_id,
        )

    async with replay_window.family_lock(family_id):
        # Step 6: Execute pre-tenant-context atomic rotation via narrow SECURITY DEFINER gateway
        if not db.in_transaction():
            await db.begin()

        await switch_to_app_role(db)

        # Same browser resending a just-consumed token (aborted reload, several tabs) receives the
        # same successor. Any other reuse reaches the database rule and revokes the family.
        replayed = replay_window.find(family_id, presented_token_hash, binding=replay_binding)
        if replayed is not None:
            replayed_rotation, replayed_token = replayed
            if await _account_still_matches(db, replayed_rotation, token_data.get("cv")):
                return await finish_refresh(replayed_rotation, replayed_token, replayed=True)
            # The account changed inside the window: let the database rule revoke the family.
            replay_window.forget_family(family_id)

        rotation = await session_svc.rotate_refresh_session(
            db,
            family_id=family_id,
            expected_user_id=user_id,
            expected_role=jwt_role,
            expected_tenant_id=jwt_tenant_id,
            presented_jti_hash=hash_refresh_jti(presented_jti, secret_key=active_settings.SECRET_KEY),
            presented_token_hash=presented_token_hash,
            presented_csrf_hash=presented_csrf_hash,
            new_jti_hash=hash_refresh_jti(new_jti, secret_key=active_settings.SECRET_KEY),
            new_token_hash=new_token_hash,
            new_expires_at=candidate_expires_at,
            ip_address=client_ip,
            user_agent=user_agent,
        )

        if rotation.outcome == "CSRF_MISMATCH":
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=_GENERIC_CSRF_ERROR,
            )

        if not rotation.is_rotated:
            replay_window.forget_family(family_id)
            # Commit Before 401 (`§6`): audit and commit any atomic family revocation
            # (TOKEN_REUSE_DETECTED, USER_INACTIVE, CLAIM_DRIFT, SESSION_EXPIRED) strictly BEFORE
            # raising HTTPException(401) so revocation is never rolled back.
            if rotation.tenant_id is not None:
                await set_tenant_context(db, rotation.tenant_id, enforce_role=False)

            audit_action = (
                "TOKEN_REUSE_DETECTED"
                if rotation.is_reuse_detected
                else "TOKEN_REFRESH_FAILED"
            )
            await log_security_event(
                db,
                tenant_id=rotation.tenant_id,
                actor_type="USER",
                actor_id=str(rotation.user_id or user_id),
                action=audit_action,
                resource_type="AUTH",
                resource_id=str(rotation.session_id) if rotation.session_id is not None else None,
                status="FAILURE",
                ip_address=client_ip,
                user_agent=user_agent,
                details={"outcome": rotation.outcome, "family_id": str(family_id)},
            )
            await db.commit()
            # Never leak internal rejection reason (reuse vs revoked vs drift vs missing) to caller
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=_GENERIC_AUTH_ERROR,
                headers={"WWW-Authenticate": "Bearer"},
            )

        # Step 7: Authoritative DB user claims returned from gateway -> mint new short-lived access JWT
        if (
            rotation.user_id is None
            or rotation.role is None
            or rotation.email is None
            or rotation.full_name is None
            or rotation.expires_at is None
        ):
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=_GENERIC_AUTH_ERROR,
                headers={"WWW-Authenticate": "Bearer"},
            )

        if token_data.get("cv") is not None or active_settings.ENVIRONMENT == "production":
            if not await _account_still_matches(db, rotation, token_data.get("cv")):
                await db.rollback()
                raise HTTPException(401, detail=_GENERIC_AUTH_ERROR)

        result = await finish_refresh(rotation, new_refresh_token, replayed=False)
        replay_window.remember(
            family_id,
            presented_token_hash,
            new_token_hash,
            binding=replay_binding,
            value=(rotation, new_refresh_token),
            window_seconds=active_settings.AUTH_REFRESH_REPLAY_WINDOW_SECONDS,
        )
        return result


@router.post(
    "/logout",
    response_model=LogoutResponse,
    status_code=status.HTTP_200_OK,
    summary="Revoke current refresh session family and clear auth cookies",
)
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    session_svc: AuthSessionService = Depends(get_auth_session_service),
    replay_window: RefreshReplayWindow = Depends(get_refresh_replay_window),
) -> LogoutResponse:
    """
    Revokes the current session family via `fn_auth_revoke_session` and clears BOTH
    `ordura_refresh_token` (`Path=/api/v1/auth`, `HttpOnly=True`) and `ordura_csrf_token`
    (`Path=/`, `HttpOnly=False`) with exact matching host-only attributes (`§4.5`, `§14.2`).

    Idempotency & Security Contract (`§14.2`):
    - Missing or disallowed `Origin` -> HTTP `403` ALWAYS.
    - When `ordura_refresh_token` cookie IS present -> `ordura_csrf_token` cookie, `X-CSRF-Token`
      header, and DB `csrf_token_hash` MUST all match (else `403`); already-revoked sessions
      still clear both cookies and return `200` idempotently.
    - When `ordura_refresh_token` cookie is absent (repeated logout after cookies were cleared)
      with a valid `Origin` -> clears both cookies defensively and returns safe `200`.
    """
    active_settings = _get_active_settings(request)
    client_ip, user_agent = _extract_request_metadata(request, active_settings)

    # Step 1: Mandatory Origin validation (always 403 on missing/disallowed Origin)
    _enforce_origin(request, active_settings, required=True)

    # Step 2: Check refresh cookie — absent cookie with valid Origin is safely idempotent (`§14.2`)
    raw_refresh_cookie = request.cookies.get(active_settings.AUTH_REFRESH_COOKIE_NAME)
    if not raw_refresh_cookie or not raw_refresh_cookie.strip():
        _clear_refresh_cookie(response, active_settings=active_settings)
        _clear_csrf_cookie(response, active_settings=active_settings)
        return LogoutResponse(status="logged_out")

    # Step 3: Refresh cookie IS present -> mandatory Double-Submit CSRF verification (`403`)
    csrf_value = _validate_double_submit_csrf(request, active_settings)

    # Verify JWT signature/algorithm strictly (allow expired refresh JWT during logout revocation)
    try:
        token_data = decode_token(
            raw_refresh_cookie,
            expected_type="refresh",
            settings_obj=active_settings,
            verify_exp=False,
        )
        user_id, family_id, presented_jti, _, _, _ = _parse_refresh_jwt_claims(token_data)
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_GENERIC_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    if not db.in_transaction():
        await db.begin()

    await switch_to_app_role(db)

    revocation = await session_svc.revoke_session(
        db,
        family_id=family_id,
        expected_user_id=user_id,
        presented_jti_hash=hash_refresh_jti(presented_jti, secret_key=active_settings.SECRET_KEY),
        presented_token_hash=hash_refresh_token(
            raw_refresh_cookie, secret_key=active_settings.SECRET_KEY
        ),
        presented_csrf_hash=hash_csrf_token(csrf_value, secret_key=active_settings.SECRET_KEY),
        reason="LOGOUT",
    )

    if revocation.outcome == "CSRF_MISMATCH":
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_GENERIC_CSRF_ERROR,
        )

    if revocation.outcome == "INVALID_TOKEN":
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_GENERIC_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if revocation.outcome == "REVOKED":
        if revocation.tenant_id is not None:
            await set_tenant_context(db, revocation.tenant_id, enforce_role=False)
        await log_security_event(
            db,
            tenant_id=revocation.tenant_id,
            actor_type="USER",
            actor_id=str(revocation.user_id or user_id),
            action="USER_LOGOUT",
            resource_type="AUTH",
            resource_id=str(revocation.session_id) if revocation.session_id is not None else None,
            status="SUCCESS",
            ip_address=client_ip,
            user_agent=user_agent,
            details={"family_id": str(family_id)},
        )

    await db.commit()
    replay_window.forget_family(family_id)
    _clear_refresh_cookie(response, active_settings=active_settings)
    _clear_csrf_cookie(response, active_settings=active_settings)
    return LogoutResponse(status="logged_out")


@router.get(
    "/me",
    response_model=CurrentUserResponse,
    status_code=status.HTTP_200_OK,
    summary="Get authenticated user profile, tenant name, and assigned branches",
)
async def get_current_user_profile(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> CurrentUserResponse:
    """
    Returns the profile of the currently authenticated user with assigned branches
    and, for tenant-scoped identities, the display name of their authorized tenant.

    Security & Isolation (`Pre-Phase 3 Gate — Slice 4`):
    - Resolves `tenant_name` strictly from DB-verified `current_user.tenant_id` under
      direct `ordura_app` transaction-local single-tenant RLS (`ordura.is_platform_admin = 'false'`
      and `ordura.current_tenant_id = str(current_user.tenant_id)`).
    - NEVER accepts a client-supplied `tenant_id` and NEVER bypasses RLS.
    - For `PLATFORM_SUPER_ADMIN` (`tenant_id IS NULL`), returns explicit `tenant_name: null`
      without querying `public.tenants`.
    """
    assigned_branch_ids = getattr(current_user, "assigned_branch_ids", [])
    tenant_name: Optional[str] = None

    if current_user.role != "PLATFORM_SUPER_ADMIN" and current_user.tenant_id is not None:
        if not db.in_transaction():
            await db.begin()
        await set_config_param(db, SETTING_PLATFORM_ADMIN, "false")
        await set_tenant_context(db, current_user.tenant_id, enforce_role=False)
        tenant_res = await db.execute(
            select(Tenant.name).where(Tenant.id == current_user.tenant_id)
        )
        tenant_name = tenant_res.scalar_one_or_none()

    return CurrentUserResponse(
        id=current_user.id,
        email=current_user.email,
        full_name=current_user.full_name,
        role=current_user.role,
        tenant_id=current_user.tenant_id,
        tenant_name=tenant_name,
        is_active=current_user.is_active,
        assigned_branch_ids=assigned_branch_ids,
    )
