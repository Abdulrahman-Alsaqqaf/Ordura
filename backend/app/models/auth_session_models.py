"""
Authentication Session & Refresh Token Rotation Models (Pre-Phase 3 Gate — Slice 2, Migration 006).

Implements the server-side refresh session family store approved in
`ORDURA_Decision_Freeze_Pre_Phase_3_v1.0.md §3` and Slice 2 specifications:

1. `auth_sessions` (13 physical columns):
   - Represents one authenticated login session / refresh token family (`family_id`).
   - Binds strictly to `user_id` (`users.id ON DELETE RESTRICT`); `tenant_id` is EXPLICITLY
     NULLABLE (`tenants.id ON DELETE RESTRICT`) to support `PLATFORM_SUPER_ADMIN` (`tenant_id IS NULL`)
     as well as tenant-scoped users (`RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`).
   - Stores ONLY the domain-separated HMAC-SHA256 hex digest `csrf_token_hash` (CHAR(64)) —
     NEVER any raw CSRF token or raw refresh token.
   - Exposes `uq_auth_sessions_id_family_user UNIQUE (id, family_id, user_id)` so every refresh
     token row is structurally bound to the exact session, family, and user.

2. `auth_refresh_tokens` (13 physical columns):
   - Stores ONLY cryptographic hashes (`jti_hash`, `token_hash`, both CHAR(64) lowercase hex) —
     NEVER any raw refresh JWT or raw JTI.
   - Tracks token lifecycle (`ACTIVE` -> `CONSUMED` -> linked via `replaced_by_token_id`, or
     `REVOKED`) so replaying a previously `CONSUMED` validly-signed refresh token triggers atomic
     family-wide revocation (`Token Reuse Detection`).
   - Enforces at most ONE active refresh token per family via PostgreSQL partial unique index
     `uq_art_active_per_family UNIQUE (family_id) WHERE status = 'ACTIVE'`.

3. Security & Pre-Tenant-Context Access Model (Migration 006):
   - Both tables enforce `ENABLE + FORCE ROW LEVEL SECURITY` with `REVOKE ALL` (ZERO direct table
     privileges) for `ordura_app`, all 3 worker roles, Order Core / Releaser definers, and `PUBLIC`.
   - Application access happens exclusively through 3 narrow `SECURITY DEFINER` gateway functions
     owned by dedicated non-login role `ordura_definer_auth` (`NOLOGIN`, `NOBYPASSRLS`, pinned
     `SET search_path = pg_catalog, public, pg_temp`, `EXECUTE` granted strictly to `ordura_app`)
     backed by row-scoped `TO ordura_definer_auth` RLS policies, allowing pre-tenant-context
     `/api/v1/auth/refresh` and `/api/v1/auth/logout` for both `PLATFORM_SUPER_ADMIN`
     (`tenant_id IS NULL`) and tenant users without `BYPASSRLS` or weakening RLS / `T45`.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, List, Optional
import uuid

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import INET, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.tenant import Tenant
    from backend.app.models.user import User


AUTH_SESSION_STATUS_SQL_TUPLE = "('ACTIVE', 'REVOKED')"
AUTH_REFRESH_TOKEN_STATUS_SQL_TUPLE = "('ACTIVE', 'CONSUMED', 'REVOKED')"


class AuthSession(Base):
    """
    Server-side authenticated session family (`auth_sessions`, 13 physical columns).

    - `tenant_id` is explicitly NULLABLE to support `PLATFORM_SUPER_ADMIN` (`tenant_id IS NULL`).
    - Protected by `ENABLE + FORCE ROW LEVEL SECURITY` with ZERO direct grants to `ordura_app`
      or worker roles; accessed strictly via `fn_auth_create_session`,
      `fn_auth_rotate_refresh_session`, and `fn_auth_revoke_session`.
    """

    __tablename__ = "auth_sessions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    family_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    tenant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        comment="NULL for PLATFORM_SUPER_ADMIN; populated for tenant-scoped users",
    )
    csrf_token_hash: Mapped[str] = mapped_column(
        CHAR(64),
        nullable=False,
        comment="HMAC-SHA256 hex digest of session-bound CSRF token (never raw token)",
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'ACTIVE'"),
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    revoked_reason: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
    )
    ip_address: Mapped[Optional[str]] = mapped_column(
        INET,
        nullable=True,
    )
    user_agent: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_auth_sessions_user",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_auth_sessions_tenant",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("family_id", name="uq_auth_sessions_family_id"),
        UniqueConstraint("id", "family_id", "user_id", name="uq_auth_sessions_id_family_user"),
        CheckConstraint(
            f"status IN {AUTH_SESSION_STATUS_SQL_TUPLE}",
            name="ck_auth_sessions_status",
        ),
        CheckConstraint(
            "(status = 'ACTIVE' AND revoked_at IS NULL AND revoked_reason IS NULL) "
            "OR (status = 'REVOKED' AND revoked_at IS NOT NULL "
            "AND revoked_reason IS NOT NULL AND btrim(revoked_reason) <> '')",
            name="ck_auth_sessions_revocation",
        ),
        CheckConstraint(
            "csrf_token_hash ~ '^[0-9a-f]{64}$'",
            name="ck_auth_sessions_csrf_hash_hex",
        ),
        CheckConstraint(
            "expires_at > created_at",
            name="ck_auth_sessions_expiry_order",
        ),
        Index("ix_auth_sessions_tenant_id", "tenant_id"),
        Index("idx_auth_sessions_user_status", "user_id", "status"),
        Index(
            "idx_auth_sessions_active_expires",
            "expires_at",
            postgresql_where=text("status = 'ACTIVE'"),
        ),
    )

    # Relationships (passive_deletes=True matches DB ON DELETE RESTRICT)
    user: Mapped["User"] = relationship("User", passive_deletes=True)
    tenant: Mapped[Optional["Tenant"]] = relationship("Tenant", passive_deletes=True)
    refresh_tokens: Mapped[List["AuthRefreshToken"]] = relationship(
        "AuthRefreshToken",
        back_populates="session",
        foreign_keys="[AuthRefreshToken.session_id, AuthRefreshToken.family_id, AuthRefreshToken.user_id]",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return (
            f"<AuthSession(id={self.id}, family_id={self.family_id}, "
            f"user_id={self.user_id}, status='{self.status}')>"
        )


class AuthRefreshToken(Base):
    """
    Hashed refresh token version record (`auth_refresh_tokens`, 13 physical columns).

    - Stores ONLY `jti_hash` and `token_hash` (HMAC-SHA256 lowercase 64-hex digests; ZERO raw tokens).
    - Enforces at most ONE `ACTIVE` refresh token per family via `uq_art_active_per_family`.
    - Retains `CONSUMED` rows so replay of an already-rotated token triggers family revocation.
    """

    __tablename__ = "auth_refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    family_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    tenant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        comment="NULL for PLATFORM_SUPER_ADMIN; mirrors auth_sessions.tenant_id",
    )
    jti_hash: Mapped[str] = mapped_column(
        CHAR(64),
        nullable=False,
        comment="HMAC-SHA256 hex digest of refresh JWT jti (never raw jti)",
    )
    token_hash: Mapped[str] = mapped_column(
        CHAR(64),
        nullable=False,
        comment="HMAC-SHA256 hex digest of refresh JWT string (never raw token)",
    )
    replaced_by_token_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'ACTIVE'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    consumed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "family_id", "user_id"],
            ["auth_sessions.id", "auth_sessions.family_id", "auth_sessions.user_id"],
            name="fk_art_session_family_user",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_art_tenant",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["replaced_by_token_id"],
            ["auth_refresh_tokens.id"],
            name="fk_art_replaced_by",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("jti_hash", name="uq_art_jti_hash"),
        UniqueConstraint("token_hash", name="uq_art_token_hash"),
        CheckConstraint(
            f"status IN {AUTH_REFRESH_TOKEN_STATUS_SQL_TUPLE}",
            name="ck_art_status",
        ),
        CheckConstraint(
            "(status = 'ACTIVE' AND consumed_at IS NULL AND revoked_at IS NULL "
            "AND replaced_by_token_id IS NULL) "
            "OR (status = 'CONSUMED' AND consumed_at IS NOT NULL AND revoked_at IS NULL) "
            "OR (status = 'REVOKED' AND revoked_at IS NOT NULL)",
            name="ck_art_lifecycle_state",
        ),
        CheckConstraint(
            "jti_hash ~ '^[0-9a-f]{64}$'",
            name="ck_art_jti_hash_hex",
        ),
        CheckConstraint(
            "token_hash ~ '^[0-9a-f]{64}$'",
            name="ck_art_token_hash_hex",
        ),
        CheckConstraint(
            "expires_at > created_at",
            name="ck_art_expiry_order",
        ),
        CheckConstraint(
            "replaced_by_token_id IS NULL OR replaced_by_token_id <> id",
            name="ck_art_no_self_replace",
        ),
        # Guarantees at most ONE active refresh token per session family structurally
        Index(
            "uq_art_active_per_family",
            "family_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
        Index("idx_art_session_status", "session_id", "status"),
    )

    session: Mapped["AuthSession"] = relationship(
        "AuthSession",
        back_populates="refresh_tokens",
        foreign_keys=[session_id, family_id, user_id],
        passive_deletes=True,
    )
    replaced_by: Mapped[Optional["AuthRefreshToken"]] = relationship(
        "AuthRefreshToken",
        remote_side=[id],
        foreign_keys=[replaced_by_token_id],
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return (
            f"<AuthRefreshToken(id={self.id}, family_id={self.family_id}, "
            f"status='{self.status}')>"
        )
