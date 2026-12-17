"""
ORDURA Auth Session Gateway Service (Pre-Phase 3 Gate — Slice 2, Migration 006).

Executes server-side session creation, atomic refresh token rotation (with Token Reuse
Detection), and idempotent session-family revocation exclusively through Migration 006's
3 narrow `SECURITY DEFINER` gateway functions:
- `public.fn_auth_create_session(...)`
- `public.fn_auth_rotate_refresh_session(...)`
- `public.fn_auth_revoke_session(...)`

Security Boundaries:
- Strictly HTTP-independent (zero `fastapi` or `starlette` imports).
- ZERO `SET ROLE` / `SET LOCAL ROLE` statements.
- ZERO raw refresh token or raw CSRF token parameters sent to PostgreSQL (only 64-hex
  domain-separated HMAC-SHA256 digests).
- Supports `PLATFORM_SUPER_ADMIN` (`tenant_id IS NULL`) BEFORE `ordura.current_tenant_id`
  is set, without `BYPASSRLS`, without weakening `FORCE ROW LEVEL SECURITY`, and without
  touching Order Core or `T45`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class CreatedAuthSession:
    """Result returned by `fn_auth_create_session`."""

    session_id: uuid.UUID
    token_id: uuid.UUID
    expires_at: datetime


@dataclass(frozen=True)
class RotateRefreshResult:
    """Authoritative result returned by `fn_auth_rotate_refresh_session`."""

    outcome: str
    session_id: Optional[uuid.UUID] = None
    token_id: Optional[uuid.UUID] = None
    user_id: Optional[uuid.UUID] = None
    tenant_id: Optional[uuid.UUID] = None
    email: Optional[str] = None
    full_name: Optional[str] = None
    role: Optional[str] = None
    expires_at: Optional[datetime] = None

    @property
    def is_rotated(self) -> bool:
        return self.outcome == "ROTATED"

    @property
    def is_reuse_detected(self) -> bool:
        """True when a previously CONSUMED refresh token triggered atomic family revocation."""
        return self.outcome == "TOKEN_REUSE_DETECTED"

    @property
    def requires_revocation_commit(self) -> bool:
        """True when DB mutations (revocation) MUST be committed BEFORE raising HTTP 401."""
        return self.outcome in {
            "TOKEN_REUSE_DETECTED",
            "USER_INACTIVE",
            "CLAIM_DRIFT",
            "SESSION_EXPIRED",
        }


@dataclass(frozen=True)
class RevokeSessionResult:
    """Result returned by `fn_auth_revoke_session`."""

    outcome: str
    session_id: Optional[uuid.UUID] = None
    user_id: Optional[uuid.UUID] = None
    tenant_id: Optional[uuid.UUID] = None


_CREATE_SESSION_SQL = text(
    """
    SELECT out_session_id, out_token_id, out_expires_at
    FROM public.fn_auth_create_session(
        CAST(:family_id AS uuid),
        CAST(:user_id AS uuid),
        CAST(:tenant_id AS uuid),
        CAST(:csrf_token_hash AS character(64)),
        CAST(:jti_hash AS character(64)),
        CAST(:token_hash AS character(64)),
        CAST(:expires_at AS timestamp with time zone),
        CAST(:ip_address AS inet),
        CAST(:user_agent AS character varying(255))
    )
    """
)

_ROTATE_REFRESH_SESSION_SQL = text(
    """
    SELECT
        out_outcome,
        out_session_id,
        out_token_id,
        out_user_id,
        out_tenant_id,
        out_email,
        out_full_name,
        out_role,
        out_expires_at
    FROM public.fn_auth_rotate_refresh_session(
        CAST(:family_id AS uuid),
        CAST(:expected_user_id AS uuid),
        CAST(:expected_role AS text),
        CAST(:expected_tenant_id AS uuid),
        CAST(:presented_jti_hash AS character(64)),
        CAST(:presented_token_hash AS character(64)),
        CAST(:presented_csrf_hash AS character(64)),
        CAST(:new_jti_hash AS character(64)),
        CAST(:new_token_hash AS character(64)),
        CAST(:new_expires_at AS timestamp with time zone),
        CAST(:ip_address AS inet),
        CAST(:user_agent AS character varying(255))
    )
    """
)

_REVOKE_SESSION_SQL = text(
    """
    SELECT
        out_outcome,
        out_session_id,
        out_user_id,
        out_tenant_id
    FROM public.fn_auth_revoke_session(
        CAST(:family_id AS uuid),
        CAST(:expected_user_id AS uuid),
        CAST(:presented_jti_hash AS character(64)),
        CAST(:presented_token_hash AS character(64)),
        CAST(:presented_csrf_hash AS character(64)),
        CAST(:reason AS character varying(64))
    )
    """
)


class AuthSessionService:
    """Thin DB gateway client wrapping Migration 006's narrow auth session functions."""

    async def create_session(
        self,
        db: AsyncSession,
        *,
        family_id: uuid.UUID,
        user_id: uuid.UUID,
        tenant_id: Optional[uuid.UUID],
        csrf_token_hash: str,
        jti_hash: str,
        token_hash: str,
        expires_at: datetime,
        ip_address: Optional[str],
        user_agent: Optional[str],
    ) -> CreatedAuthSession:
        res = await db.execute(
            _CREATE_SESSION_SQL,
            {
                "family_id": family_id,
                "user_id": user_id,
                "tenant_id": tenant_id,
                "csrf_token_hash": csrf_token_hash,
                "jti_hash": jti_hash,
                "token_hash": token_hash,
                "expires_at": expires_at,
                "ip_address": ip_address,
                "user_agent": user_agent,
            },
        )
        row = res.mappings().one()
        return CreatedAuthSession(
            session_id=row["out_session_id"],
            token_id=row["out_token_id"],
            expires_at=row["out_expires_at"],
        )

    async def rotate_refresh_session(
        self,
        db: AsyncSession,
        *,
        family_id: uuid.UUID,
        expected_user_id: uuid.UUID,
        expected_role: str,
        expected_tenant_id: Optional[uuid.UUID],
        presented_jti_hash: str,
        presented_token_hash: str,
        presented_csrf_hash: str,
        new_jti_hash: str,
        new_token_hash: str,
        new_expires_at: datetime,
        ip_address: Optional[str],
        user_agent: Optional[str],
    ) -> RotateRefreshResult:
        res = await db.execute(
            _ROTATE_REFRESH_SESSION_SQL,
            {
                "family_id": family_id,
                "expected_user_id": expected_user_id,
                "expected_role": expected_role,
                "expected_tenant_id": expected_tenant_id,
                "presented_jti_hash": presented_jti_hash,
                "presented_token_hash": presented_token_hash,
                "presented_csrf_hash": presented_csrf_hash,
                "new_jti_hash": new_jti_hash,
                "new_token_hash": new_token_hash,
                "new_expires_at": new_expires_at,
                "ip_address": ip_address,
                "user_agent": user_agent,
            },
        )
        row = res.mappings().one()
        return RotateRefreshResult(
            outcome=str(row["out_outcome"]),
            session_id=row["out_session_id"],
            token_id=row["out_token_id"],
            user_id=row["out_user_id"],
            tenant_id=row["out_tenant_id"],
            email=row["out_email"],
            full_name=row["out_full_name"],
            role=row["out_role"],
            expires_at=row["out_expires_at"],
        )

    async def revoke_session(
        self,
        db: AsyncSession,
        *,
        family_id: uuid.UUID,
        expected_user_id: uuid.UUID,
        presented_jti_hash: str,
        presented_token_hash: str,
        presented_csrf_hash: str,
        reason: str = "LOGOUT",
    ) -> RevokeSessionResult:
        res = await db.execute(
            _REVOKE_SESSION_SQL,
            {
                "family_id": family_id,
                "expected_user_id": expected_user_id,
                "presented_jti_hash": presented_jti_hash,
                "presented_token_hash": presented_token_hash,
                "presented_csrf_hash": presented_csrf_hash,
                "reason": reason,
            },
        )
        row = res.mappings().one()
        return RevokeSessionResult(
            outcome=str(row["out_outcome"]),
            session_id=row["out_session_id"],
            user_id=row["out_user_id"],
            tenant_id=row["out_tenant_id"],
        )


auth_session_service = AuthSessionService()
