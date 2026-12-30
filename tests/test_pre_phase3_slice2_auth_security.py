"""
ORDURA Pre-Phase 3 Gate — Slice 2 Focused Acceptance Suite:
Auth & Security Stabilization (`DEF-01 / MR-03`, `DEF-02`, `DEF-03`, Refresh Cookie &
Atomic Rotation, Token Reuse Detection, `PLATFORM_SUPER_ADMIN` Pre-Tenant-Context,
Origin + CSRF + Logout, and `Migration 006` Structural Verification).

Structure:
- Part A — 7 Focused Offline Acceptance Tests (`@pytest.mark.structural`, registered
  per-function in `tests/conftest.py`, Categories A–G):
  * Opens ZERO PostgreSQL connections (`app_engine_proxy.is_initialized is False`).
  * Exercises the real FastAPI ASGI HTTP layer (`httpx.AsyncClient(ASGITransport)`),
    real Argon2id off-loop verification, real PyJWT signing/decoding, real CORSMiddleware,
    and an atomic in-memory transactional double mirroring Migration 006's `FOR UPDATE`
    session-family lock and partial-unique active-token invariant.
  * Explicitly does NOT claim live PostgreSQL execution of RLS policies, `SECURITY DEFINER`
    grants, or `alembic upgrade/downgrade` (those belong strictly to Part B).

- Part B — 2 Live/Deferred PostgreSQL Integration Tests (`@pytest.mark.db_integration`,
  registered in `PER_TEST_REQUIRED_DSNS` in `tests/conftest.py`):
  * Prepared for separately authorized live verification on isolated PostgreSQL 18.4
    (`127.0.0.1:15432 / ordura_test`). NEVER executed during offline Slice 2 verification.
"""

from __future__ import annotations

import ast
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import re
from typing import Any, Optional
import uuid
import warnings

from alembic.config import Config
from alembic.script import ScriptDirectory
from httpx import ASGITransport, AsyncClient
import jwt
import pytest
from sqlalchemy import CHAR, DateTime, String
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SAWarning
from sqlalchemy.orm import configure_mappers

from backend.app.api.deps import get_db
from backend.app.api.v1.auth import (
    get_auth_rate_limiter,
    get_auth_session_service,
)
from backend.app.core.config import (
    ALLOWED_JWT_ALGORITHMS,
    Settings,
    normalize_cors_origin,
    parse_cors_origins,
    settings,
    validate_jwt_algorithm,
    validate_production_fail_closed,
)
from backend.app.core.database import AsyncSessionLocal, engine as app_engine_proxy
from backend.app.core.exceptions import ConfigurationError, RateLimitExceededError
from backend.app.core.rate_limit import (
    BoundedProcessLocalRateLimiter,
    auth_rate_limiter,
    extract_client_ip,
    sanitize_ip_address,
    sanitize_user_agent,
)
from backend.app.core.refresh_replay import RefreshReplayWindow, get_refresh_replay_window
from backend.app.core.rls import (
    APP_ROLE_NAME,
    SETTING_PLATFORM_ADMIN,
    SETTING_TENANT_ID,
    set_platform_admin_context,
    set_tenant_context,
)
from backend.app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_dummy_password_hash,
    hash_password,
    hash_refresh_jti,
    verify_password_async,
)
from backend.app.main import app, create_application
from backend.app.models import (
    AuthRefreshToken,
    AuthSession,
    Base,
    Branch,
    Tenant,
    User,
)
from backend.app.schemas.auth import LogoutResponse, TokenResponse
from backend.app.services.auth_session_service import (
    AuthSessionService,
    CreatedAuthSession,
    RevokeSessionResult,
    RotateRefreshResult,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = REPO_ROOT / "alembic" / "versions"
MIGRATION_006_PATH = (
    MIGRATIONS_DIR
    / "2026_12_16_1930-b2c3d4e5f606_006_auth_sessions_and_refresh_rotation.py"
)

REV_005 = "a1b2c3d4e505"
REV_006 = "b2c3d4e5f606"

# Frozen Migrations 001–005 SHA-256 baseline (MUST NEVER CHANGE IN SLICE 2)
FROZEN_MIGRATIONS_001_TO_005_SHA256: dict[str, str] = {
    "2026_11_14_1632-314d8a6057e6_001_initial_phase1_schema.py": (
        "2AD3A6266F925F749113A2EB15648C4B23CC76BF8818D0EA8F073ED5E0E83F89"
    ),
    "2026_12_05_2230-7a8b9c0d1e02_002_mvp_expand_schema_and_security.py": (
        "34C9BF20EE7B0B81725346A37B0E70E386721BB8E539668BDB61B13C8DF5D844"
    ),
    "2026_12_05_2231-8b9c0d1e2f03_003_bpm_backfill_validate_contract.py": (
        "201F6EFAAD918E8C94BF08B3EB114AB643987A5376BC6466A285E6A511E8217B"
    ),
    "2026_12_08_0001-9c0d1e2f3a04_004_order_content_revisions_and_t2_replace_gateway.py": (
        "FD02ED9F3DC0A1DDBF2753CE6FE1E89CBEE472CEC522025D9DD8BD82D5B34B41"
    ),
    "2026_12_15_2200-a1b2c3d4e505_005_canonical_catalog_and_partner_item_mappings.py": (
        "16FD0358E6157AA769BB16D8A1FCDF735C0E2F5B4E291C28E30F7F5F7B4A4285"
    ),
}

ALLOWED_TEST_ORIGIN = "http://localhost:5173"
DISALLOWED_TEST_ORIGIN = "https://evil.example.net"
STRONG_PROD_APP_KEY = "SyntheticProdAppKey!9f8e7d6c5b4a3210fedcba987654"
STRONG_PROD_JWT_KEY = "SyntheticProdJwtKey!1a2b3c4d5e6f7890abcdef123456"
STRONG_PROD_PEPPER = "SyntheticProdPepKey!0192837465abcfed0987654321ab"


def _sha256_upper(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _strip_python_docstrings_and_comments(source: str) -> str:
    code_lines = [line for line in source.splitlines() if not line.lstrip().startswith("#")]
    joined = "\n".join(code_lines)
    joined = re.sub(r'^\s*""".*?"""', "", joined, count=1, flags=re.DOTALL)
    joined = re.sub(
        r'(def (?:upgrade|downgrade)\(\) -> None:\s*)""".*?"""',
        r"\1",
        joined,
        flags=re.DOTALL,
    )
    return joined


def _make_valid_prod_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "_env_file": None,
        "ENVIRONMENT": "production",
        "DEBUG": False,
        "ALLOW_DEV_MOCK_PARTNER_AUTH": False,
        "DEV_MOCK_PARTNER_CREDENTIALS_JSON": "",
        "SECRET_KEY": STRONG_PROD_APP_KEY,
        "JWT_SECRET_KEY": STRONG_PROD_JWT_KEY,
        "JWT_ALGORITHM": "HS256",
        "PARTNER_KEY_PEPPER_V1": STRONG_PROD_PEPPER,
        "CORS_ORIGINS": ["https://app.ordura.example"],
    }
    base.update(overrides)
    return Settings(**base)


# =============================================================================
# Offline In-Memory Doubles (ZERO PostgreSQL — Mirrors Migration 006 Contracts)
# =============================================================================


@dataclass
class _FakeUserRecord:
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    email: str
    hashed_password: str
    full_name: str
    role: str
    is_active: bool = True
    assigned_branch_ids: tuple[uuid.UUID, ...] = ()


class _FakeResult:
    def __init__(
        self,
        *,
        scalar_value: Any = None,
        has_scalar: bool = False,
        rows: Optional[list[dict[str, Any]]] = None,
        tuples: Optional[list[tuple[Any, ...]]] = None,
    ) -> None:
        self._scalar_value = scalar_value
        self._has_scalar = has_scalar
        self._rows = rows or []
        self._tuples = tuples or []

    def scalar_one_or_none(self) -> Any:
        if self._has_scalar:
            return self._scalar_value
        return None

    def mappings(self) -> "_FakeResult":
        return self

    def one(self) -> dict[str, Any]:
        return self._rows[0]

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._tuples)


class _FakeAuthAsyncSession:
    """In-memory AsyncSession double recording RLS GUCs, SQL, audit writes, and commits."""

    def __init__(
        self,
        users_by_id: dict[uuid.UUID, _FakeUserRecord],
        *,
        audit_logs: Optional[list[dict[str, Any]]] = None,
        tenants_by_id: Optional[dict[uuid.UUID, str]] = None,
    ) -> None:
        self._users_by_id = users_by_id
        self._tenants_by_id: dict[uuid.UUID, str] = dict(tenants_by_id or {})
        self.audit_logs: list[dict[str, Any]] = audit_logs if audit_logs is not None else []
        self._in_tx = False
        self.committed = 0
        self.rolled_back = 0
        self.config_calls: list[tuple[str, str]] = []
        self.current_settings: dict[str, str] = {}
        self.executed_sql: list[tuple[str, dict[str, Any]]] = []

    def in_transaction(self) -> bool:
        return self._in_tx

    async def begin(self) -> None:
        self._in_tx = True

    async def commit(self) -> None:
        self.committed += 1
        self._in_tx = False

    async def rollback(self) -> None:
        self.rolled_back += 1
        self._in_tx = False

    async def close(self) -> None:
        self._in_tx = False

    async def execute(self, statement: Any, params: Optional[dict[str, Any]] = None) -> _FakeResult:
        compiled = statement.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": False},
        )
        sql = str(compiled)
        bound = dict(params or {})
        if not bound and hasattr(compiled, "params"):
            bound = dict(compiled.params)
        self.executed_sql.append((sql, bound))

        if "FROM pg_catalog.pg_roles sr" in sql:
            return _FakeResult(
                rows=[
                    {
                        "session_role": "ordura_app",
                        "current_role": "ordura_app",
                        "session_rolsuper": False,
                        "session_rolbypassrls": False,
                        "current_rolsuper": False,
                        "current_rolbypassrls": False,
                    }
                ]
            )

        if "pg_catalog.set_config" in sql:
            name = str(bound["name"])
            val = str(bound["val"])
            self.config_calls.append((name, val))
            self.current_settings[name] = val
            return _FakeResult(scalar_value=val, has_scalar=True)

        if "INSERT INTO security_audit_logs" in sql:
            self.audit_logs.append(dict(bound))
            return _FakeResult()

        if "FROM users" in sql:
            # Support login lookup by lower(email) OR get_current_user lookup by id
            auth_email = self.current_settings.get("ordura.auth_email", "").strip().lower()
            if "lower(users.email)" in sql.lower():
                target_email = auth_email
                for v in bound.values():
                    if isinstance(v, str) and "@" in v:
                        target_email = v.strip().lower()
                matched = next(
                    (u for u in self._users_by_id.values() if u.email.lower() == target_email),
                    None,
                )
                return _FakeResult(scalar_value=matched, has_scalar=True)

            target_uid = next((v for v in bound.values() if isinstance(v, uuid.UUID)), None)
            user_rec = self._users_by_id.get(target_uid) if target_uid else None
            if user_rec is not None:
                # Honor SQL `users.tenant_id IS NULL` vs `users.tenant_id = :tenant_id`
                if "users.tenant_id IS NULL" in sql and user_rec.tenant_id is not None:
                    user_rec = None
                elif "users.tenant_id =" in sql:
                    uuid_vals = [v for v in bound.values() if isinstance(v, uuid.UUID)]
                    if len(uuid_vals) >= 2 and user_rec.tenant_id != uuid_vals[1]:
                        user_rec = None
            return _FakeResult(scalar_value=user_rec, has_scalar=True)

        if "FROM user_branch_assignments" in sql:
            target_uid = next(
                (v for v in reversed(list(bound.values())) if isinstance(v, uuid.UUID)),
                None,
            )
            user_rec = self._users_by_id.get(target_uid) if target_uid else None
            tuples = [(bid,) for bid in (user_rec.assigned_branch_ids if user_rec else ())]
            return _FakeResult(tuples=tuples)

        if "FROM tenants" in sql:
            target_tid = next((v for v in bound.values() if isinstance(v, uuid.UUID)), None)
            ctx_tid = self.current_settings.get(SETTING_TENANT_ID, "").strip()
            is_admin = self.current_settings.get(SETTING_PLATFORM_ADMIN, "").strip() == "true"
            if target_tid is None:
                return _FakeResult(scalar_value=None, has_scalar=True)
            if not is_admin and ctx_tid != str(target_tid):
                return _FakeResult(scalar_value=None, has_scalar=True)
            return _FakeResult(scalar_value=self._tenants_by_id.get(target_tid), has_scalar=True)

        raise AssertionError(f"Unexpected SQL executed in offline auth double: {sql}")


class _InMemoryAtomicAuthSessionService(AuthSessionService):
    """
    In-memory transactional double faithfully modeling Migration 006's 3 `SECURITY DEFINER`
    gateway functions, `FOR UPDATE` family locking (`asyncio.Lock`), partial-unique active
    token constraint, Token Reuse Detection, NULL-safe `PLATFORM_SUPER_ADMIN` user lookup,
    and zero raw token storage.
    """

    def __init__(
        self,
        users_by_id: dict[uuid.UUID, _FakeUserRecord],
        *,
        clock: Optional[Any] = None,
        yield_inside_lock: bool = False,
    ) -> None:
        self._users_by_id = users_by_id
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._yield_inside_lock = yield_inside_lock
        self._family_locks: dict[uuid.UUID, asyncio.Lock] = {}
        self.sessions_by_family: dict[uuid.UUID, dict[str, Any]] = {}
        self.tokens_by_id: dict[uuid.UUID, dict[str, Any]] = {}
        self.rotate_pre_tenant_context_snapshots: list[dict[str, str]] = []

    def _lock_for(self, family_id: uuid.UUID) -> asyncio.Lock:
        lock = self._family_locks.get(family_id)
        if lock is None:
            lock = asyncio.Lock()
            self._family_locks[family_id] = lock
        return lock

    def _assert_at_most_one_active_per_family(self, family_id: uuid.UUID) -> None:
        active_count = sum(
            1
            for tok in self.tokens_by_id.values()
            if tok["family_id"] == family_id and tok["status"] == "ACTIVE"
        )
        assert active_count <= 1, (
            f"uq_art_active_per_family violated: {active_count} ACTIVE tokens in family {family_id}"
        )

    async def create_session(
        self,
        db: Any,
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
        # Assert only 64-hex digests are passed (ZERO raw tokens)
        hex64 = re.compile(r"^[0-9a-f]{64}$")
        assert hex64.match(csrf_token_hash)
        assert hex64.match(jti_hash)
        assert hex64.match(token_hash)

        user = self._users_by_id.get(user_id)
        if user is None or not user.is_active or user.tenant_id != tenant_id:
            raise RuntimeError("Unauthorized session creation target user")

        session_id = uuid.uuid4()
        token_id = uuid.uuid4()
        now = self._clock()
        self.sessions_by_family[family_id] = {
            "id": session_id,
            "family_id": family_id,
            "user_id": user_id,
            "tenant_id": tenant_id,
            "csrf_token_hash": csrf_token_hash,
            "status": "ACTIVE",
            "revoked_at": None,
            "revoked_reason": None,
            "ip_address": ip_address,
            "user_agent": user_agent,
            "created_at": now,
            "expires_at": expires_at,
        }
        self.tokens_by_id[token_id] = {
            "id": token_id,
            "session_id": session_id,
            "family_id": family_id,
            "user_id": user_id,
            "tenant_id": tenant_id,
            "jti_hash": jti_hash,
            "token_hash": token_hash,
            "replaced_by_token_id": None,
            "status": "ACTIVE",
            "created_at": now,
            "expires_at": expires_at,
            "consumed_at": None,
            "revoked_at": None,
        }
        self._assert_at_most_one_active_per_family(family_id)
        return CreatedAuthSession(session_id=session_id, token_id=token_id, expires_at=expires_at)

    async def rotate_refresh_session(
        self,
        db: Any,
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
        # Capture RLS GUC state BEFORE rotation to prove pre-tenant-context safety
        self.rotate_pre_tenant_context_snapshots.append(dict(getattr(db, "current_settings", {})))

        async with self._lock_for(family_id):
            if self._yield_inside_lock:
                await asyncio.sleep(0.01)

            now = self._clock()
            sess = self.sessions_by_family.get(family_id)
            if sess is None or sess["user_id"] != expected_user_id:
                return RotateRefreshResult(outcome="INVALID_SESSION")

            tok = next(
                (
                    t
                    for t in self.tokens_by_id.values()
                    if t["session_id"] == sess["id"]
                    and t["family_id"] == family_id
                    and t["jti_hash"] == presented_jti_hash
                    and t["token_hash"] == presented_token_hash
                ),
                None,
            )
            if tok is None:
                return RotateRefreshResult(
                    outcome="INVALID_TOKEN",
                    session_id=sess["id"],
                    user_id=sess["user_id"],
                    tenant_id=sess["tenant_id"],
                )

            if sess["csrf_token_hash"] != presented_csrf_hash:
                return RotateRefreshResult(
                    outcome="CSRF_MISMATCH",
                    session_id=sess["id"],
                    user_id=sess["user_id"],
                    tenant_id=sess["tenant_id"],
                )

            if tok["status"] == "CONSUMED":
                if sess["status"] == "ACTIVE":
                    sess["status"] = "REVOKED"
                    sess["revoked_at"] = now
                    sess["revoked_reason"] = "TOKEN_REUSE_DETECTED"
                for t in self.tokens_by_id.values():
                    if t["session_id"] == sess["id"] and t["status"] == "ACTIVE":
                        t["status"] = "REVOKED"
                        t["revoked_at"] = now
                self._assert_at_most_one_active_per_family(family_id)
                return RotateRefreshResult(
                    outcome="TOKEN_REUSE_DETECTED",
                    session_id=sess["id"],
                    user_id=sess["user_id"],
                    tenant_id=sess["tenant_id"],
                )

            if sess["status"] != "ACTIVE" or tok["status"] != "ACTIVE":
                return RotateRefreshResult(
                    outcome="SESSION_REVOKED",
                    session_id=sess["id"],
                    user_id=sess["user_id"],
                    tenant_id=sess["tenant_id"],
                )

            if sess["expires_at"] <= now or tok["expires_at"] <= now:
                sess["status"] = "REVOKED"
                sess["revoked_at"] = now
                sess["revoked_reason"] = "EXPIRED"
                tok["status"] = "REVOKED"
                tok["revoked_at"] = now
                return RotateRefreshResult(
                    outcome="SESSION_EXPIRED",
                    session_id=sess["id"],
                    user_id=sess["user_id"],
                    tenant_id=sess["tenant_id"],
                )

            user = self._users_by_id.get(sess["user_id"])
            if user is None or not user.is_active:
                sess["status"] = "REVOKED"
                sess["revoked_at"] = now
                sess["revoked_reason"] = "USER_INACTIVE"
                tok["status"] = "REVOKED"
                tok["revoked_at"] = now
                return RotateRefreshResult(
                    outcome="USER_INACTIVE",
                    session_id=sess["id"],
                    user_id=sess["user_id"],
                    tenant_id=sess["tenant_id"],
                )

            if (
                user.role != expected_role
                or user.tenant_id != expected_tenant_id
                or user.tenant_id != sess["tenant_id"]
            ):
                sess["status"] = "REVOKED"
                sess["revoked_at"] = now
                sess["revoked_reason"] = "CLAIM_DRIFT"
                tok["status"] = "REVOKED"
                tok["revoked_at"] = now
                return RotateRefreshResult(
                    outcome="CLAIM_DRIFT",
                    session_id=sess["id"],
                    user_id=user.id,
                    tenant_id=user.tenant_id,
                    email=user.email,
                    full_name=user.full_name,
                    role=user.role,
                )

            effective_expires = min(new_expires_at, sess["expires_at"])
            tok["status"] = "CONSUMED"
            tok["consumed_at"] = now

            new_tok_id = uuid.uuid4()
            self.tokens_by_id[new_tok_id] = {
                "id": new_tok_id,
                "session_id": sess["id"],
                "family_id": family_id,
                "user_id": user.id,
                "tenant_id": user.tenant_id,
                "jti_hash": new_jti_hash,
                "token_hash": new_token_hash,
                "replaced_by_token_id": None,
                "status": "ACTIVE",
                "created_at": now,
                "expires_at": effective_expires,
                "consumed_at": None,
                "revoked_at": None,
            }
            tok["replaced_by_token_id"] = new_tok_id
            if ip_address is not None:
                sess["ip_address"] = ip_address
            if user_agent is not None:
                sess["user_agent"] = user_agent

            self._assert_at_most_one_active_per_family(family_id)
            return RotateRefreshResult(
                outcome="ROTATED",
                session_id=sess["id"],
                token_id=new_tok_id,
                user_id=user.id,
                tenant_id=user.tenant_id,
                email=user.email,
                full_name=user.full_name,
                role=user.role,
                expires_at=effective_expires,
            )

    async def revoke_session(
        self,
        db: Any,
        *,
        family_id: uuid.UUID,
        expected_user_id: uuid.UUID,
        presented_jti_hash: str,
        presented_token_hash: str,
        presented_csrf_hash: str,
        reason: str = "LOGOUT",
    ) -> RevokeSessionResult:
        async with self._lock_for(family_id):
            now = self._clock()
            sess = self.sessions_by_family.get(family_id)
            if sess is None or sess["user_id"] != expected_user_id:
                return RevokeSessionResult(outcome="NOT_FOUND")

            tok_exists = any(
                t["session_id"] == sess["id"]
                and t["family_id"] == family_id
                and t["jti_hash"] == presented_jti_hash
                and t["token_hash"] == presented_token_hash
                for t in self.tokens_by_id.values()
            )
            if not tok_exists:
                return RevokeSessionResult(
                    outcome="INVALID_TOKEN",
                    session_id=sess["id"],
                    user_id=sess["user_id"],
                    tenant_id=sess["tenant_id"],
                )

            if sess["csrf_token_hash"] != presented_csrf_hash:
                return RevokeSessionResult(
                    outcome="CSRF_MISMATCH",
                    session_id=sess["id"],
                    user_id=sess["user_id"],
                    tenant_id=sess["tenant_id"],
                )

            if sess["status"] == "REVOKED":
                return RevokeSessionResult(
                    outcome="ALREADY_REVOKED",
                    session_id=sess["id"],
                    user_id=sess["user_id"],
                    tenant_id=sess["tenant_id"],
                )

            sess["status"] = "REVOKED"
            sess["revoked_at"] = now
            sess["revoked_reason"] = reason
            for t in self.tokens_by_id.values():
                if t["session_id"] == sess["id"] and t["status"] == "ACTIVE":
                    t["status"] = "REVOKED"
                    t["revoked_at"] = now
            self._assert_at_most_one_active_per_family(family_id)
            return RevokeSessionResult(
                outcome="REVOKED",
                session_id=sess["id"],
                user_id=sess["user_id"],
                tenant_id=sess["tenant_id"],
            )


def _extract_set_cookie_header(response: Any, cookie_name: str = "ordura_refresh_token") -> str:
    headers = response.headers.get_list("set-cookie")
    for h in headers:
        if h.startswith(f"{cookie_name}="):
            return h
    raise AssertionError(f"Missing Set-Cookie header for {cookie_name!r}; got {headers!r}")


def _has_set_cookie_header(response: Any, cookie_name: str) -> bool:
    return any(h.startswith(f"{cookie_name}=") for h in response.headers.get_list("set-cookie"))


def _extract_cookie_value(set_cookie_header: str) -> str:
    first_part = set_cookie_header.split(";", 1)[0]
    return first_part.split("=", 1)[1].strip().strip('"')


def _build_cookie_header(
    *,
    refresh_token: Optional[str] = None,
    csrf_token: Optional[str] = None,
    cfg: Settings = settings,
) -> str:
    parts: list[str] = []
    if refresh_token is not None:
        parts.append(f"{cfg.AUTH_REFRESH_COOKIE_NAME}={refresh_token}")
    if csrf_token is not None:
        parts.append(f"{cfg.AUTH_CSRF_COOKIE_NAME}={csrf_token}")
    return "; ".join(parts)


def _assert_double_submit_cookies(
    response: Any,
    *,
    cfg: Settings,
    expect_secure: bool,
) -> tuple[str, str]:
    """Asserts both `ordura_refresh_token` and `ordura_csrf_token` Set-Cookie contracts."""
    ref_hdr = _extract_set_cookie_header(response, cfg.AUTH_REFRESH_COOKIE_NAME)
    ref_low = ref_hdr.lower()
    assert "httponly" in ref_low
    assert f"path={cfg.AUTH_REFRESH_COOKIE_PATH.lower()}" in ref_low
    assert "samesite=lax" in ref_low
    assert "domain=" not in ref_low
    assert "max-age=" in ref_low
    if expect_secure:
        assert "secure" in ref_low

    csrf_hdr = _extract_set_cookie_header(response, cfg.AUTH_CSRF_COOKIE_NAME)
    csrf_low = csrf_hdr.lower()
    assert "httponly" not in csrf_low, "CSRF cookie MUST be JS-readable (HttpOnly=False)"
    assert f"path={cfg.AUTH_CSRF_COOKIE_PATH.lower()}" in csrf_low
    assert "samesite=lax" in csrf_low
    assert "domain=" not in csrf_low
    assert "max-age=" in csrf_low
    if expect_secure:
        assert "secure" in csrf_low

    return _extract_cookie_value(ref_hdr), _extract_cookie_value(csrf_hdr)


# =============================================================================
# PART A — OFFLINE ACCEPTANCE TESTS (Categories A–G, ZERO PostgreSQL)
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice2_a_production_config_secrets_jwt_alg_and_cors_fail_closed():
    """
    Category A (DEF-01 / MR-03 & DEF-02):
    - Production rejects DEBUG=True, default/short/placeholder/low-entropy secrets (never
      leaking secret values), empty/HTTP/localhost/wildcard CORS_ORIGINS, and Secure=False.
    - All environments reject disallowed JWT algorithms ('none', 'RS256', etc.) and '*' CORS.
    - CORSMiddleware allows ONLY configured explicit origins with credentials and denies others.
    """
    assert app_engine_proxy.is_initialized is False

    # 1. Valid production settings succeed
    prod_ok = _make_valid_prod_settings()
    validate_production_fail_closed(prod_ok)
    assert prod_ok.effective_auth_cookie_secure is True
    assert prod_ok.cors_origins_list == ["https://app.ordura.example"]

    # 2. Production with DEBUG=True -> rejected
    with pytest.raises(ConfigurationError) as exc_dbg:
        _make_valid_prod_settings(DEBUG=True)
    assert exc_dbg.value.reason_code == "PRODUCTION_DEBUG_FORBIDDEN"

    # 3. Production default, short, low-entropy, or REPLACE_WITH_* placeholder secrets rejected
    #    WITHOUT leaking the secret value in the exception message
    sentinel_placeholder = "REPLACE_WITH_SENTINEL_SECRET_VALUE_XYZ1234567890"
    sentinel_short = "short-sentinel-99"
    for field_name in ("SECRET_KEY", "JWT_SECRET_KEY", "PARTNER_KEY_PEPPER_V1"):
        for bad_val in (
            "",
            sentinel_short,
            sentinel_placeholder,
            "a" * 48,
            "insecure-dev-jwt-secret-key-change-in-production",
        ):
            with pytest.raises(ConfigurationError) as exc_sec:
                _make_valid_prod_settings(**{field_name: bad_val})
            assert field_name in str(exc_sec.value)
            if bad_val:
                assert bad_val not in str(exc_sec.value)

    # 4. Disallowed JWT algorithms rejected across ALL environments
    assert ALLOWED_JWT_ALGORITHMS == frozenset({"HS256", "HS384", "HS512"})
    for bad_alg in ("none", "NONE", "RS256", "ES256", "HS1", ""):
        with pytest.raises(ConfigurationError) as exc_alg:
            validate_jwt_algorithm(bad_alg)
        assert exc_alg.value.reason_code == "INVALID_JWT_ALGORITHM"
        with pytest.raises(ConfigurationError):
            Settings(_env_file=None, ENVIRONMENT="testing", JWT_ALGORITHM=bad_alg)

    # Unsigned 'none' JWT token rejected by decode_token
    unsigned_jwt = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "type": "access",
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()),
        },
        "",
        algorithm="none",
    )
    with pytest.raises(ValueError, match="Invalid token"):
        decode_token(unsigned_jwt, expected_type="access")

    # 5. Wildcard CORS rejected in ALL environments; production rejects empty/http/localhost
    for bad_cors in ("*", ["*"], "https://app.ordura.example,*", "https://*.ordura.example", "null"):
        with pytest.raises(ConfigurationError):
            parse_cors_origins(bad_cors)
        with pytest.raises(ConfigurationError):
            Settings(_env_file=None, ENVIRONMENT="development", CORS_ORIGINS=bad_cors)

    with pytest.raises(ConfigurationError) as exc_empty:
        _make_valid_prod_settings(CORS_ORIGINS="")
    assert exc_empty.value.reason_code == "PRODUCTION_CORS_EMPTY"

    with pytest.raises(ConfigurationError) as exc_http:
        _make_valid_prod_settings(CORS_ORIGINS=["http://app.ordura.example"])
    assert exc_http.value.reason_code == "PRODUCTION_CORS_INSECURE_SCHEME"

    with pytest.raises(ConfigurationError) as exc_local:
        _make_valid_prod_settings(CORS_ORIGINS=["https://localhost:5173"])
    assert exc_local.value.reason_code == "PRODUCTION_CORS_LOCAL_ORIGIN_FORBIDDEN"

    with pytest.raises(ConfigurationError) as exc_cookie:
        _make_valid_prod_settings(AUTH_REFRESH_COOKIE_SECURE=False)
    assert exc_cookie.value.reason_code == "PRODUCTION_INSECURE_COOKIE_FORBIDDEN"

    # Explicit origin parsing supports comma-separated, JSON array, and trailing-slash normalization
    assert parse_cors_origins("https://App.Ordura.Example/, https://admin.ordura.example") == [
        "https://app.ordura.example",
        "https://admin.ordura.example",
    ]
    assert normalize_cors_origin("http://localhost:5173/") == "http://localhost:5173"

    # 6. CORSMiddleware allows ONLY configured origin with credentials; denies unknown origin
    prod_app = create_application(prod_ok)
    async with AsyncClient(transport=ASGITransport(app=prod_app), base_url="https://api.ordura.example") as client:
        r_ok = await client.options(
            "/api/v1/auth/refresh",
            headers={
                "Origin": "https://app.ordura.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-CSRF-Token",
            },
        )
        assert r_ok.status_code == 200
        assert r_ok.headers.get("access-control-allow-origin") == "https://app.ordura.example"
        assert r_ok.headers.get("access-control-allow-credentials") == "true"

        r_bad = await client.options(
            "/api/v1/auth/refresh",
            headers={
                "Origin": DISALLOWED_TEST_ORIGIN,
                "Access-Control-Request-Method": "POST",
            },
        )
        assert r_bad.headers.get("access-control-allow-origin") is None
        assert r_bad.headers.get("access-control-allow-origin") != "*"

    assert app_engine_proxy.is_initialized is False


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice2_b_login_argon2id_nonblocking_enumeration_ratelimit_and_sanitization(
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Category B (DEF-03 Login Hardening):
    - Successful login via real /api/v1/auth/login with valid EmailStr.
    - Identical generic 401 across unknown email, wrong password, and inactive account.
    - Proves Argon2id runs via asyncio.to_thread (non-blocking event loop), runs dummy hash
      on unknown user, and runs BEFORE checking is_active.
    - Rate limiter enforces 429 + Retry-After and bounds bucket memory growth.
    - Invalid IP / spoofed XFF sanitized safely; control chars & >255-char User-Agent sanitized.
    """
    assert app_engine_proxy.is_initialized is False
    tid = uuid.uuid4()
    active_uid = uuid.uuid4()
    inactive_uid = uuid.uuid4()
    pw_plain = "ValidUserPass!2026"
    pw_hash = hash_password(pw_plain)

    users = {
        active_uid: _FakeUserRecord(
            id=active_uid,
            tenant_id=tid,
            email="admin@restaurant-alpha.example",
            hashed_password=pw_hash,
            full_name="Alpha Admin",
            role="RESTAURANT_ADMIN",
            is_active=True,
        ),
        inactive_uid: _FakeUserRecord(
            id=inactive_uid,
            tenant_id=tid,
            email="disabled@restaurant-alpha.example",
            hashed_password=pw_hash,
            full_name="Disabled Admin",
            role="RESTAURANT_ADMIN",
            is_active=False,
        ),
    }
    audit_logs: list[dict[str, Any]] = []
    session_svc = _InMemoryAtomicAuthSessionService(users)
    limiter = BoundedProcessLocalRateLimiter(max_buckets=3, sweep_interval=2)

    async def _fake_get_db():
        yield _FakeAuthAsyncSession(users, audit_logs=audit_logs)

    # Spy on verify_password_async to verify dummy hash & pre-is_active password verification
    verify_calls: list[tuple[str, bool]] = []
    orig_verify_async = verify_password_async

    async def _spy_verify_async(plain: str, hashed: str) -> bool:
        verify_calls.append((hashed, hashed == get_dummy_password_hash()))
        return await orig_verify_async(plain, hashed)

    monkeypatch.setattr("backend.app.api.v1.auth.verify_password_async", _spy_verify_async)

    test_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        DEBUG=True,
        CORS_ORIGINS=[ALLOWED_TEST_ORIGIN],
        AUTH_LOGIN_RATE_LIMIT_MAX_REQUESTS=5,
        AUTH_LOGIN_IP_RATE_LIMIT_MAX_REQUESTS=10,
        AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS=60,
    )
    test_app = create_application(test_cfg)
    test_app.dependency_overrides[get_db] = _fake_get_db
    test_app.dependency_overrides[get_auth_session_service] = lambda: session_svc
    test_app.dependency_overrides[get_auth_rate_limiter] = lambda: limiter

    try:
        # 1. Prove Argon2id offloads via asyncio.to_thread and does NOT block the event loop
        ticks = 0

        async def _ticker() -> None:
            nonlocal ticks
            for _ in range(5):
                ticks += 1
                await asyncio.sleep(0.002)

        ticker_task = asyncio.create_task(_ticker())
        ok_verify = await orig_verify_async(pw_plain, pw_hash)
        await ticker_task
        assert ok_verify is True
        assert ticks == 5

        async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://testserver") as client:
            # 2. Valid login with oversized/control-char User-Agent + spoofed X-Forwarded-For
            hostile_ua = "Mozilla/5.0\r\nEvil-Header: injected\x00" + ("A" * 400)
            r_ok = await client.post(
                "/api/v1/auth/login",
                json={"email": "ADMIN@restaurant-alpha.example", "password": pw_plain},
                headers={
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "User-Agent": hostile_ua,
                    "X-Forwarded-For": "203.0.113.99",
                },
            )
            assert r_ok.status_code == 200
            body = r_ok.json()
            assert "access_token" in body
            assert "refresh_token" not in body  # NEVER return refresh_token in JSON
            assert "csrf_token" not in body  # NEVER return csrf_token in JSON (§4.3)
            assert body["role"] == "RESTAURANT_ADMIN"
            assert body["tenant_id"] == str(tid)

            refresh_val, csrf_val = _assert_double_submit_cookies(
                r_ok, cfg=test_cfg, expect_secure=False
            )
            assert len(refresh_val) > 20
            assert len(csrf_val) >= 32

            # Verify sanitized User-Agent (<=255, zero control chars) & untrusted XFF ignored
            assert len(audit_logs) == 1
            saved_ua = audit_logs[-1]["user_agent"]
            assert saved_ua is not None
            assert len(saved_ua) <= 255
            assert "\r" not in saved_ua and "\n" not in saved_ua and "\x00" not in saved_ua
            assert audit_logs[-1]["ip_address"] != "203.0.113.99"  # Untrusted XFF ignored

            # 3. Unknown user, wrong password, and inactive account -> IDENTICAL 401 response
            verify_calls.clear()
            r_unknown = await client.post(
                "/api/v1/auth/login",
                json={"email": "ghost@restaurant-alpha.example", "password": pw_plain},
            )
            r_wrong_pw = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@restaurant-alpha.example", "password": "WrongPassword!999"},
            )
            r_inactive_good_pw = await client.post(
                "/api/v1/auth/login",
                json={"email": "disabled@restaurant-alpha.example", "password": pw_plain},
            )
            r_inactive_bad_pw = await client.post(
                "/api/v1/auth/login",
                json={"email": "disabled@restaurant-alpha.example", "password": "WrongPassword!999"},
            )

            for resp in (r_unknown, r_wrong_pw, r_inactive_good_pw, r_inactive_bad_pw):
                assert resp.status_code == 401
                assert resp.json() == {"detail": "Invalid email or password"}

            # Confirm dummy hash was used for unknown user and Argon2id ran for ALL 4 attempts
            assert len(verify_calls) == 4
            assert verify_calls[0][1] is True, "Unknown email MUST run Argon2id dummy hash"
            assert verify_calls[2][1] is False, "Inactive account MUST verify password BEFORE status check"

            # 4. Rate Limiting returns 429 + Retry-After on login flood
            limiter.reset()
            for i in range(5):
                r = await client.post(
                    "/api/v1/auth/login",
                    json={"email": "burst@restaurant-alpha.example", "password": "bad"},
                )
                assert r.status_code == 401, f"Attempt {i + 1} should not yet be rate-limited"

            r_429 = await client.post(
                "/api/v1/auth/login",
                json={"email": "burst@restaurant-alpha.example", "password": "bad"},
            )
            assert r_429.status_code == 429
            assert int(r_429.headers["Retry-After"]) >= 1
    finally:
        test_app.dependency_overrides.clear()

    # 5. Bounded memory growth & expired sweep in BoundedProcessLocalRateLimiter
    now_clock = [1000.0]
    bounded = BoundedProcessLocalRateLimiter(max_buckets=3, sweep_interval=100, clock=lambda: now_clock[0])
    for idx in range(10):
        bounded.check_and_record(f"k-{idx}", max_requests=5, window_seconds=10)
    assert bounded.bucket_count <= 3
    now_clock[0] += 15.0
    assert bounded.sweep_now() == 0

    # 6. IP / XFF / User-Agent sanitization edge cases
    assert sanitize_ip_address("not-an-ip") is None
    assert sanitize_ip_address("198.51.100.10\r\n") is None
    assert sanitize_ip_address("198.51.100.10") == "198.51.100.10"
    assert sanitize_ip_address("2001:0db8::1") == "2001:db8::1"
    # Untrusted peer -> ignore XFF
    assert extract_client_ip("198.51.100.5", "203.0.113.7", ()) == "198.51.100.5"
    # Trusted proxy peer -> resolve rightmost untrusted client IP
    trusted = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        TRUSTED_PROXY_IPS=["10.0.0.0/8"],
    ).trusted_proxy_networks
    assert extract_client_ip("10.0.0.5", "198.51.100.42, 10.0.0.2", trusted) == "198.51.100.42"
    # Malformed peer -> None (never breaks INET cast)
    assert extract_client_ip("testclient", "203.0.113.7", trusted) is None
    # Oversized UA with control chars
    sanitized_ua = sanitize_user_agent("Agent\x00\x1f\r\n" + ("X" * 300))
    assert sanitized_ua is not None and len(sanitized_ua) == 255
    assert "\x00" not in sanitized_ua and "\r" not in sanitized_ua
    assert app_engine_proxy.is_initialized is False


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice2_c_jwt_and_get_current_user_drift_null_and_malformed_claims_no_500():
    """
    Category C (DEF-03 JWT & `get_current_user` + `/refresh` zero-500):
    - Valid JWT with matching DB role & tenant_id succeeds.
    - Stale JWT after DB role change -> 401 (and RLS context cleared).
    - Stale JWT with mismatched tenant_id -> 401 (and RLS context cleared).
    - PLATFORM_SUPER_ADMIN with tenant_id IS NULL works cleanly (and non-null tenant_id rejected).
    - Malformed UUID / missing claims in /auth/me AND /auth/refresh return 401, NEVER 500.
    """
    assert app_engine_proxy.is_initialized is False
    tid_a = uuid.uuid4()
    tid_b = uuid.uuid4()
    bid_1 = uuid.uuid4()
    admin_uid = uuid.uuid4()
    sa_uid = uuid.uuid4()

    users = {
        admin_uid: _FakeUserRecord(
            id=admin_uid,
            tenant_id=tid_a,
            email="admin@alpha.example",
            hashed_password="unused",
            full_name="Alpha Admin",
            role="RESTAURANT_ADMIN",
            is_active=True,
            assigned_branch_ids=(bid_1,),
        ),
        sa_uid: _FakeUserRecord(
            id=sa_uid,
            tenant_id=None,
            email="superadmin@ordura.example",
            hashed_password="unused",
            full_name="Platform Super Admin",
            role="PLATFORM_SUPER_ADMIN",
            is_active=True,
        ),
    }

    tenants_by_id = {tid_a: "Restaurant Alpha", tid_b: "Restaurant Beta"}
    last_sessions: list[_FakeAuthAsyncSession] = []

    async def _fake_get_db():
        sess = _FakeAuthAsyncSession(users, tenants_by_id=tenants_by_id)
        last_sessions.append(sess)
        yield sess

    test_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        CORS_ORIGINS=[ALLOWED_TEST_ORIGIN],
    )
    test_app = create_application(test_cfg)
    test_app.dependency_overrides[get_db] = _fake_get_db
    test_app.dependency_overrides[get_auth_session_service] = lambda: _InMemoryAtomicAuthSessionService(users)
    test_app.dependency_overrides[get_auth_rate_limiter] = lambda: BoundedProcessLocalRateLimiter()

    try:
        async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://testserver") as client:
            # 1. Valid tenant user JWT with matching role & tenant_id -> 200
            valid_tok = create_access_token(
                admin_uid, tid_a, "RESTAURANT_ADMIN", "admin@alpha.example", settings_obj=test_cfg
            )
            r_ok = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {valid_tok}"})
            assert r_ok.status_code == 200
            assert r_ok.json()["role"] == "RESTAURANT_ADMIN"
            assert r_ok.json()["tenant_id"] == str(tid_a)
            assert r_ok.json()["tenant_name"] == "Restaurant Alpha"
            assert r_ok.json()["assigned_branch_ids"] == [str(bid_1)]

            # 2. Stale JWT after DB role changed to BRANCH_SUPERVISOR -> 401 + RLS cleared
            users[admin_uid].role = "BRANCH_SUPERVISOR"
            r_role_drift = await client.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {valid_tok}"}
            )
            assert r_role_drift.status_code == 401
            assert last_sessions[-1].current_settings.get(SETTING_TENANT_ID) == ""
            users[admin_uid].role = "RESTAURANT_ADMIN"

            # 3. Mismatched tenant_id in JWT -> 401 + RLS cleared
            wrong_tenant_tok = create_access_token(
                admin_uid, tid_b, "RESTAURANT_ADMIN", "admin@alpha.example", settings_obj=test_cfg
            )
            r_tid_drift = await client.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {wrong_tenant_tok}"}
            )
            assert r_tid_drift.status_code == 401
            assert last_sessions[-1].current_settings.get(SETTING_TENANT_ID) == ""

            # 4. Valid PLATFORM_SUPER_ADMIN with tenant_id IS NULL -> 200
            sa_tok = create_access_token(
                sa_uid, None, "PLATFORM_SUPER_ADMIN", "superadmin@ordura.example", settings_obj=test_cfg
            )
            r_sa = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {sa_tok}"})
            assert r_sa.status_code == 200
            assert r_sa.json()["role"] == "PLATFORM_SUPER_ADMIN"
            assert r_sa.json()["tenant_id"] is None
            assert r_sa.json()["tenant_name"] is None

            # PLATFORM_SUPER_ADMIN JWT smuggling a non-null tenant_id -> 401
            sa_bad_tid = create_access_token(
                sa_uid, tid_a, "PLATFORM_SUPER_ADMIN", "superadmin@ordura.example", settings_obj=test_cfg
            )
            r_sa_bad = await client.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {sa_bad_tid}"}
            )
            assert r_sa_bad.status_code == 401

            # 5. Malformed UUIDs & missing claims in /auth/me AND /auth/refresh -> 401 (NEVER 500)
            now_ts = int(datetime.now(timezone.utc).timestamp())
            exp_ts = now_ts + 600
            malformed_access_payloads = [
                {"sub": "not-a-uuid", "role": "RESTAURANT_ADMIN", "tenant_id": str(tid_a), "type": "access", "iat": now_ts, "exp": exp_ts},
                {"sub": str(admin_uid), "role": "RESTAURANT_ADMIN", "tenant_id": "bad-tenant-uuid", "type": "access", "iat": now_ts, "exp": exp_ts},
                {"sub": str(admin_uid), "role": "UNKNOWN_ROLE", "tenant_id": str(tid_a), "type": "access", "iat": now_ts, "exp": exp_ts},
                {"sub": str(admin_uid), "type": "access", "iat": now_ts, "exp": exp_ts},
            ]
            for raw_payload in malformed_access_payloads:
                bad_jwt = jwt.encode(raw_payload, test_cfg.JWT_SECRET_KEY, algorithm=test_cfg.JWT_ALGORITHM)
                r = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bad_jwt}"})
                assert r.status_code == 401, f"Expected 401 (never 500) for {raw_payload}, got {r.status_code}"

            malformed_refresh_payloads = [
                {"sub": "not-a-uuid", "fam": str(uuid.uuid4()), "jti": str(uuid.uuid4()), "role": "RESTAURANT_ADMIN", "tenant_id": str(tid_a), "type": "refresh", "iat": now_ts, "exp": exp_ts},
                {"sub": str(admin_uid), "fam": "not-a-uuid", "jti": str(uuid.uuid4()), "role": "RESTAURANT_ADMIN", "tenant_id": str(tid_a), "type": "refresh", "iat": now_ts, "exp": exp_ts},
                {"sub": str(admin_uid), "fam": str(uuid.uuid4()), "jti": "not-a-uuid", "role": "RESTAURANT_ADMIN", "tenant_id": str(tid_a), "type": "refresh", "iat": now_ts, "exp": exp_ts},
                {"sub": str(admin_uid), "fam": str(uuid.uuid4()), "jti": str(uuid.uuid4()), "role": "RESTAURANT_ADMIN", "tenant_id": "not-a-uuid", "type": "refresh", "iat": now_ts, "exp": exp_ts},
                {"sub": str(admin_uid), "role": "RESTAURANT_ADMIN", "tenant_id": str(tid_a), "type": "refresh", "iat": now_ts, "exp": exp_ts},  # missing fam/jti
            ]
            for raw_payload in malformed_refresh_payloads:
                bad_ref = jwt.encode(raw_payload, test_cfg.JWT_SECRET_KEY, algorithm=test_cfg.JWT_ALGORITHM)
                r = await client.post(
                    "/api/v1/auth/refresh",
                    headers={
                        "Origin": ALLOWED_TEST_ORIGIN,
                        "X-CSRF-Token": "valid-csrf-placeholder",
                        "Cookie": _build_cookie_header(
                            refresh_token=bad_ref,
                            csrf_token="valid-csrf-placeholder",
                            cfg=test_cfg,
                        ),
                    },
                )
                assert r.status_code == 401, f"Expected 401 (never 500) for {raw_payload}, got {r.status_code}"
    finally:
        test_app.dependency_overrides.clear()

    assert app_engine_proxy.is_initialized is False


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice2_d_refresh_rotation_replay_revocation_concurrency_cookie_and_no_raw_storage():
    """
    Category D (Atomic Refresh Rotation, Reuse Detection, Concurrency, Cookie & Zero Raw Storage):
    - Valid refresh succeeds once, updates HttpOnly cookie, omits refresh_token from JSON.
    - Replaying consumed refresh token returns generic 401 AND revokes the entire session family.
    - Subsequent use of the previously rotated newer token also fails 401 (family revoked).
    - Two concurrent refresh requests with the same token never produce two active tokens.
    - Expired session / expired refresh token rejected 401.
    - Production cookie sets Secure=True, HttpOnly, SameSite=lax, Path=/api/v1/auth, host-only.
    - ZERO raw refresh token, raw JTI, or raw CSRF token stored in session/token tables.
    """
    assert app_engine_proxy.is_initialized is False
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    pw_plain = "RotatePass!2026"
    users = {
        uid: _FakeUserRecord(
            id=uid,
            tenant_id=tid,
            email="rotate@restaurant-alpha.example",
            hashed_password=hash_password(pw_plain),
            full_name="Rotate Admin",
            role="RESTAURANT_ADMIN",
            is_active=True,
        )
    }

    now_box = [datetime.now(timezone.utc)]
    session_svc = _InMemoryAtomicAuthSessionService(
        users, clock=lambda: now_box[0], yield_inside_lock=True
    )
    limiter = BoundedProcessLocalRateLimiter()
    db_sessions: list[_FakeAuthAsyncSession] = []

    async def _fake_get_db():
        sess = _FakeAuthAsyncSession(users)
        db_sessions.append(sess)
        yield sess

    # Window 0 checks the database rule itself; test_auth_refresh_replay_window.py covers the window.
    prod_cfg = _make_valid_prod_settings(
        CORS_ORIGINS=["https://app.ordura.example"], AUTH_REFRESH_REPLAY_WINDOW_SECONDS=0
    )
    prod_app = create_application(prod_cfg)
    prod_app.dependency_overrides[get_db] = _fake_get_db
    prod_app.dependency_overrides[get_auth_session_service] = lambda: session_svc
    prod_app.dependency_overrides[get_auth_rate_limiter] = lambda: limiter

    try:
        async with AsyncClient(
            transport=ASGITransport(app=prod_app),
            base_url="https://api.ordura.example",
        ) as client:
            # 1. Login -> verify BOTH Secure host-only cookies (Refresh HttpOnly at /api/v1/auth;
            #    CSRF JS-readable at /) and ZERO raw tokens in JSON (§4.1–§4.3)
            r_login = await client.post(
                "/api/v1/auth/login",
                json={"email": "rotate@restaurant-alpha.example", "password": pw_plain},
                headers={"Origin": "https://app.ordura.example"},
            )
            assert r_login.status_code == 200
            login_json = r_login.json()
            assert "refresh_token" not in login_json
            assert "csrf_token" not in login_json
            refresh_1, csrf_token = _assert_double_submit_cookies(
                r_login, cfg=prod_cfg, expect_secure=True
            )
            client.cookies.clear()

            # Verify ZERO raw refresh token, raw JTI, or raw CSRF stored in DB state
            dec_1 = decode_token(refresh_1, expected_type="refresh", settings_obj=prod_cfg)
            serialized_store = repr(session_svc.sessions_by_family) + repr(session_svc.tokens_by_id)
            assert refresh_1 not in serialized_store
            assert dec_1["jti"] not in serialized_store
            assert csrf_token not in serialized_store

            # 2. First refresh (simulating F5 reload recovering csrf_token from ordura_csrf_token
            #    cookie) succeeds -> rotates ONLY ordura_refresh_token, leaves ordura_csrf_token unchanged
            r_ref_1 = await client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Origin": "https://app.ordura.example",
                    "X-CSRF-Token": csrf_token,
                    "Cookie": _build_cookie_header(
                        refresh_token=refresh_1, csrf_token=csrf_token, cfg=prod_cfg
                    ),
                },
            )
            assert r_ref_1.status_code == 200
            ref1_json = r_ref_1.json()
            assert "refresh_token" not in ref1_json
            assert "csrf_token" not in ref1_json
            assert ref1_json["access_token"] != login_json["access_token"]
            cookie_hdr_2 = _extract_set_cookie_header(r_ref_1, prod_cfg.AUTH_REFRESH_COOKIE_NAME)
            refresh_2 = _extract_cookie_value(cookie_hdr_2)
            assert not _has_set_cookie_header(r_ref_1, prod_cfg.AUTH_CSRF_COOKIE_NAME), (
                "ordura_csrf_token must remain stable across refresh rotations (§4.4)"
            )
            client.cookies.clear()
            assert refresh_2 != refresh_1
            assert refresh_2 not in repr(session_svc.tokens_by_id)

            # 3. Replay old consumed refresh_1 -> COMMIT BEFORE 401 (§6) + ENTIRE FAMILY REVOKED
            r_replay = await client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Origin": "https://app.ordura.example",
                    "X-CSRF-Token": csrf_token,
                    "Cookie": _build_cookie_header(
                        refresh_token=refresh_1, csrf_token=csrf_token, cfg=prod_cfg
                    ),
                },
            )
            assert r_replay.status_code == 401
            assert r_replay.json() == {"detail": "Could not validate credentials"}
            assert db_sessions[-1].committed == 1, "Revocation MUST commit strictly before HTTP 401 (§6)"
            assert db_sessions[-1].rolled_back == 0
            fam_id = uuid.UUID(dec_1["fam"])
            assert session_svc.sessions_by_family[fam_id]["status"] == "REVOKED"
            assert session_svc.sessions_by_family[fam_id]["revoked_reason"] == "TOKEN_REUSE_DETECTED"

            # 4. Newer rotated refresh_2 is now ALSO rejected because the family was revoked
            r_after_revoke = await client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Origin": "https://app.ordura.example",
                    "X-CSRF-Token": csrf_token,
                    "Cookie": _build_cookie_header(
                        refresh_token=refresh_2, csrf_token=csrf_token, cfg=prod_cfg
                    ),
                },
            )
            assert r_after_revoke.status_code == 401

            # 5. Concurrent refresh race on a fresh login -> at most 1 succeeds, NEVER 2 active tokens
            r_login_2 = await client.post(
                "/api/v1/auth/login",
                json={"email": "rotate@restaurant-alpha.example", "password": pw_plain},
                headers={"Origin": "https://app.ordura.example"},
            )
            assert r_login_2.status_code == 200
            conc_refresh, csrf_2 = _assert_double_submit_cookies(
                r_login_2, cfg=prod_cfg, expect_secure=True
            )
            client.cookies.clear()
            conc_fam = uuid.UUID(decode_token(conc_refresh, expected_type="refresh", settings_obj=prod_cfg)["fam"])

            resp_a, resp_b = await asyncio.gather(
                client.post(
                    "/api/v1/auth/refresh",
                    headers={
                        "Origin": "https://app.ordura.example",
                        "X-CSRF-Token": csrf_2,
                        "Cookie": _build_cookie_header(
                            refresh_token=conc_refresh, csrf_token=csrf_2, cfg=prod_cfg
                        ),
                    },
                ),
                client.post(
                    "/api/v1/auth/refresh",
                    headers={
                        "Origin": "https://app.ordura.example",
                        "X-CSRF-Token": csrf_2,
                        "Cookie": _build_cookie_header(
                            refresh_token=conc_refresh, csrf_token=csrf_2, cfg=prod_cfg
                        ),
                    },
                ),
            )
            statuses = sorted([resp_a.status_code, resp_b.status_code])
            assert statuses == [200, 401], f"Concurrent refresh must yield [200, 401], got {statuses}"
            active_tokens_in_conc_fam = [
                t for t in session_svc.tokens_by_id.values()
                if t["family_id"] == conc_fam and t["status"] == "ACTIVE"
            ]
            assert len(active_tokens_in_conc_fam) <= 1

            # 6. Expired session rejected 401
            r_login_3 = await client.post(
                "/api/v1/auth/login",
                json={"email": "rotate@restaurant-alpha.example", "password": pw_plain},
                headers={"Origin": "https://app.ordura.example"},
            )
            exp_refresh, csrf_3 = _assert_double_submit_cookies(
                r_login_3, cfg=prod_cfg, expect_secure=True
            )
            client.cookies.clear()
            # Advance DB session clock past expiry (while JWT itself hasn't expired yet)
            now_box[0] = now_box[0] + timedelta(days=prod_cfg.REFRESH_TOKEN_EXPIRE_DAYS + 1)
            r_exp = await client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Origin": "https://app.ordura.example",
                    "X-CSRF-Token": csrf_3,
                    "Cookie": _build_cookie_header(
                        refresh_token=exp_refresh, csrf_token=csrf_3, cfg=prod_cfg
                    ),
                },
            )
            assert r_exp.status_code == 401
    finally:
        prod_app.dependency_overrides.clear()

    assert app_engine_proxy.is_initialized is False


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice2_e_platform_super_admin_login_refresh_before_tenant_context_and_rls_t45():
    """
    Category E (`PLATFORM_SUPER_ADMIN` Mandatory Acceptance Gate & RLS / T45):
    - Real HTTP login for `PLATFORM_SUPER_ADMIN` with `tenant_id IS NULL`.
    - Real HTTP refresh succeeds BEFORE `ordura.current_tenant_id` or `ordura.is_platform_admin`
      is ever set (asserted via recorded GUC snapshot right at gateway entry), preserving
      `tenant_id IS NULL` throughout rotation.
    - Cross-user session hijacking attempt (swapped `sub` / foreign `family_id`) rejected 401.
    - Static proof of narrow `SECURITY DEFINER` gateway grants (`ordura_app` only, zero `PUBLIC`,
      zero workers, zero direct table access, zero `BYPASSRLS`, 4-layer `T45` intact).
    """
    assert app_engine_proxy.is_initialized is False
    sa_uid = uuid.uuid4()
    other_uid = uuid.uuid4()
    other_tid = uuid.uuid4()
    pw_plain = "SuperAdminPass!2026"
    pw_hash = hash_password(pw_plain)

    users = {
        sa_uid: _FakeUserRecord(
            id=sa_uid,
            tenant_id=None,
            email="superadmin@ordura.example",
            hashed_password=pw_hash,
            full_name="ORDURA Platform Super Admin",
            role="PLATFORM_SUPER_ADMIN",
            is_active=True,
        ),
        other_uid: _FakeUserRecord(
            id=other_uid,
            tenant_id=other_tid,
            email="other@tenant-b.example",
            hashed_password=pw_hash,
            full_name="Tenant B Admin",
            role="RESTAURANT_ADMIN",
            is_active=True,
        ),
    }
    session_svc = _InMemoryAtomicAuthSessionService(users)
    limiter = BoundedProcessLocalRateLimiter()

    async def _fake_get_db():
        yield _FakeAuthAsyncSession(users)

    test_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        CORS_ORIGINS=[ALLOWED_TEST_ORIGIN],
    )
    test_app = create_application(test_cfg)
    test_app.dependency_overrides[get_db] = _fake_get_db
    test_app.dependency_overrides[get_auth_session_service] = lambda: session_svc
    test_app.dependency_overrides[get_auth_rate_limiter] = lambda: limiter

    try:
        async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://testserver") as client:
            # 1. PLATFORM_SUPER_ADMIN real Login (tenant_id IS NULL)
            r_login = await client.post(
                "/api/v1/auth/login",
                json={"email": "superadmin@ordura.example", "password": pw_plain},
                headers={"Origin": ALLOWED_TEST_ORIGIN},
            )
            assert r_login.status_code == 200
            login_body = r_login.json()
            assert login_body["role"] == "PLATFORM_SUPER_ADMIN"
            assert login_body["tenant_id"] is None
            assert "refresh_token" not in login_body
            assert "csrf_token" not in login_body
            sa_refresh_1, sa_csrf = _assert_double_submit_cookies(
                r_login, cfg=test_cfg, expect_secure=False
            )
            client.cookies.clear()

            # 2. PLATFORM_SUPER_ADMIN Refresh BEFORE Tenant Context is set
            r_ref = await client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": sa_csrf,
                    "Cookie": _build_cookie_header(
                        refresh_token=sa_refresh_1, csrf_token=sa_csrf, cfg=test_cfg
                    ),
                },
            )
            assert r_ref.status_code == 200
            ref_body = r_ref.json()
            assert ref_body["role"] == "PLATFORM_SUPER_ADMIN"
            assert ref_body["tenant_id"] is None
            assert ref_body["access_token"] != login_body["access_token"]
            assert "refresh_token" not in ref_body
            assert "csrf_token" not in ref_body
            sa_refresh_2 = _extract_cookie_value(
                _extract_set_cookie_header(r_ref, test_cfg.AUTH_REFRESH_COOKIE_NAME)
            )
            assert not _has_set_cookie_header(r_ref, test_cfg.AUTH_CSRF_COOKIE_NAME)
            client.cookies.clear()
            assert sa_refresh_2 != sa_refresh_1

            # Prove ZERO tenant_id or is_platform_admin GUC was set prior to gateway invocation
            assert len(session_svc.rotate_pre_tenant_context_snapshots) == 1
            pre_ctx = session_svc.rotate_pre_tenant_context_snapshots[0]
            assert pre_ctx.get(SETTING_TENANT_ID) in {None, ""}
            assert pre_ctx.get(SETTING_PLATFORM_ADMIN) in {None, "", "false"}

            # 3. Cross-user attempt: another user trying to use SA's family_id -> 401
            sa_fam = uuid.UUID(
                decode_token(sa_refresh_2, expected_type="refresh", settings_obj=test_cfg)["fam"]
            )
            forged_other_user_tok = create_refresh_token(
                subject=other_uid,
                tenant_id=other_tid,
                role="RESTAURANT_ADMIN",
                email="other@tenant-b.example",
                family_id=sa_fam,
                settings_obj=test_cfg,
            )
            r_cross = await client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": sa_csrf,
                    "Cookie": _build_cookie_header(
                        refresh_token=forged_other_user_tok, csrf_token=sa_csrf, cfg=test_cfg
                    ),
                },
            )
            assert r_cross.status_code == 401
    finally:
        test_app.dependency_overrides.clear()

    # 4. Migration 006 static security gateway (`ordura_definer_auth`) & T45 verification
    mig006_exec = _strip_python_docstrings_and_comments(MIGRATION_006_PATH.read_text(encoding="utf-8"))
    for req in (
        "'ordura_definer_auth'",
        'for auth_tbl in ("auth_sessions", "auth_refresh_tokens"):',
        "ALTER TABLE public.{auth_tbl} ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE public.{auth_tbl} FORCE ROW LEVEL SECURITY",
        "REVOKE ALL PRIVILEGES ON TABLE public.auth_sessions, public.auth_refresh_tokens",
        "GRANT SELECT ON TABLE public.users TO ordura_definer_auth",
        "GRANT SELECT, INSERT, UPDATE ON TABLE public.auth_sessions, public.auth_refresh_tokens",
        "TO ordura_definer_auth",
        "GRANT CREATE ON SCHEMA public TO ordura_definer_auth",
        "SET LOCAL ROLE ordura_definer_auth",
        "RESET ROLE",
        "REVOKE CREATE ON SCHEMA public FROM ordura_definer_auth",
        "SECURITY DEFINER",
        "SET search_path = pg_catalog, public, pg_temp",
        "GRANT EXECUTE ON FUNCTION {func_sig} TO ordura_app",
        "users_auth_gw_select_rls",
        "T45-RELACL",
        "T45-ATTACL",
        "T45-EFFECTIVE-TABLE",
        "T45-EFFECTIVE-COLUMN",
        "('MAINTAIN')",
    ):
        assert req in mig006_exec, f"Missing expected Migration 006 security clause: {req!r}"

    upgrade_only_exec, _ = mig006_exec.split("def downgrade() -> None:", 1)
    assert "TO ordura_migrator" not in upgrade_only_exec, (
        "All permanent auth gateway RLS policies in upgrade() MUST target ordura_definer_auth, never ordura_migrator"
    )
    assert "ENABLE ROW LEVEL SECURITY" in mig006_exec
    assert "FORCE ROW LEVEL SECURITY" in mig006_exec
    assert "BYPASSRLS" not in mig006_exec.upper().replace("ROLBYPASSRLS", "")
    assert "GRANT SELECT ON PUBLIC.AUTH_SESSIONS" not in mig006_exec.upper()
    assert "GRANT ALL ON TABLE PUBLIC.AUTH_SESSIONS" not in mig006_exec.upper()
    assert app_engine_proxy.is_initialized is False


@pytest.mark.structural
@pytest.mark.asyncio
async def test_slice2_f_origin_csrf_and_logout_idempotency():
    """
    Category F (Origin, CSRF & `POST /api/v1/auth/logout`):
    - Refresh accepts allowed Origin + valid CSRF.
    - Refresh rejects missing/disallowed/'null' Origin (403) and missing/wrong CSRF (403).
    - Login rejects disallowed Origin (403).
    - Logout rejects disallowed Origin (403) and missing/wrong CSRF (403) without revoking session.
    - Valid logout revokes session family, clears Refresh Cookie with exact matching attributes,
      handles repeated logout safely (200), and invalidates previous refresh token (401).
    """
    assert app_engine_proxy.is_initialized is False
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    pw_plain = "CsrfLogoutPass!2026"
    users = {
        uid: _FakeUserRecord(
            id=uid,
            tenant_id=tid,
            email="csrf@restaurant-alpha.example",
            hashed_password=hash_password(pw_plain),
            full_name="CSRF Admin",
            role="RESTAURANT_ADMIN",
            is_active=True,
        )
    }
    session_svc = _InMemoryAtomicAuthSessionService(users)
    limiter = BoundedProcessLocalRateLimiter()

    async def _fake_get_db():
        yield _FakeAuthAsyncSession(users)

    test_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        CORS_ORIGINS=[ALLOWED_TEST_ORIGIN],
    )
    test_app = create_application(test_cfg)
    test_app.dependency_overrides[get_db] = _fake_get_db
    test_app.dependency_overrides[get_auth_session_service] = lambda: session_svc
    test_app.dependency_overrides[get_auth_rate_limiter] = lambda: limiter

    try:
        async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://testserver") as client:
            # 1. Login with disallowed Origin -> 403
            r_login_bad_origin = await client.post(
                "/api/v1/auth/login",
                json={"email": "csrf@restaurant-alpha.example", "password": pw_plain},
                headers={"Origin": DISALLOWED_TEST_ORIGIN},
            )
            assert r_login_bad_origin.status_code == 403

            # 2. Valid login -> Double-Submit CSRF cookie (Path=/, HttpOnly=False) + Refresh cookie
            r_login = await client.post(
                "/api/v1/auth/login",
                json={"email": "csrf@restaurant-alpha.example", "password": pw_plain},
                headers={"Origin": ALLOWED_TEST_ORIGIN},
            )
            assert r_login.status_code == 200
            assert "csrf_token" not in r_login.json()
            assert "refresh_token" not in r_login.json()
            ref_1, csrf_tok = _assert_double_submit_cookies(
                r_login, cfg=test_cfg, expect_secure=False
            )
            client.cookies.clear()

            # 3. Refresh with missing / disallowed / 'null' Origin -> 403
            for bad_origin_hdrs in (
                {"X-CSRF-Token": csrf_tok},
                {"Origin": DISALLOWED_TEST_ORIGIN, "X-CSRF-Token": csrf_tok},
                {"Origin": "null", "X-CSRF-Token": csrf_tok},
            ):
                r = await client.post(
                    "/api/v1/auth/refresh",
                    headers={
                        **bad_origin_hdrs,
                        "Cookie": _build_cookie_header(
                            refresh_token=ref_1, csrf_token=csrf_tok, cfg=test_cfg
                        ),
                    },
                )
                assert r.status_code == 403

            # 4. Refresh with missing/blank/wrong CSRF header, missing CSRF cookie, mismatched
            #    header vs cookie, wrong DB hash, or missing refresh cookie -> 403
            for bad_req_hdrs in (
                {
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "Cookie": _build_cookie_header(refresh_token=ref_1, csrf_token=csrf_tok, cfg=test_cfg),
                },
                {
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": "   ",
                    "Cookie": _build_cookie_header(refresh_token=ref_1, csrf_token=csrf_tok, cfg=test_cfg),
                },
                {
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": csrf_tok,
                    "Cookie": _build_cookie_header(refresh_token=ref_1, cfg=test_cfg),  # missing CSRF cookie
                },
                {
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": "wrong-csrf-header",
                    "Cookie": _build_cookie_header(refresh_token=ref_1, csrf_token=csrf_tok, cfg=test_cfg),
                },
                {
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": "forged-equal-csrf-value",
                    "Cookie": _build_cookie_header(
                        refresh_token=ref_1, csrf_token="forged-equal-csrf-value", cfg=test_cfg
                    ),  # header==cookie but fails DB csrf_token_hash check
                },
                {
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": csrf_tok,
                    "Cookie": _build_cookie_header(csrf_token=csrf_tok, cfg=test_cfg),  # missing refresh cookie
                },
            ):
                r = await client.post("/api/v1/auth/refresh", headers=bad_req_hdrs)
                assert r.status_code == 403

            # 5. Refresh with allowed Origin + valid Double-Submit CSRF -> 200 (rotates ref_1 -> ref_2;
            #    keeps ordura_csrf_token stable across F5 reloads)
            r_ref_ok = await client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": csrf_tok,
                    "Cookie": _build_cookie_header(
                        refresh_token=ref_1, csrf_token=csrf_tok, cfg=test_cfg
                    ),
                },
            )
            assert r_ref_ok.status_code == 200
            ref_2 = _extract_cookie_value(
                _extract_set_cookie_header(r_ref_ok, test_cfg.AUTH_REFRESH_COOKIE_NAME)
            )
            assert not _has_set_cookie_header(r_ref_ok, test_cfg.AUTH_CSRF_COOKIE_NAME)
            client.cookies.clear()

            # 6. Logout with missing/disallowed Origin or wrong/missing CSRF -> 403 (session stays ACTIVE)
            for bad_logout_hdrs in (
                {
                    "X-CSRF-Token": csrf_tok,
                    "Cookie": _build_cookie_header(refresh_token=ref_2, csrf_token=csrf_tok, cfg=test_cfg),
                },
                {
                    "Origin": DISALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": csrf_tok,
                    "Cookie": _build_cookie_header(refresh_token=ref_2, csrf_token=csrf_tok, cfg=test_cfg),
                },
                {
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": "wrong-csrf",
                    "Cookie": _build_cookie_header(refresh_token=ref_2, csrf_token=csrf_tok, cfg=test_cfg),
                },
                {
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": csrf_tok,
                    "Cookie": _build_cookie_header(refresh_token=ref_2, cfg=test_cfg),  # missing CSRF cookie
                },
                {
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": "forged-equal-csrf",
                    "Cookie": _build_cookie_header(
                        refresh_token=ref_2, csrf_token="forged-equal-csrf", cfg=test_cfg
                    ),  # DB hash mismatch
                },
                {
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "Cookie": _build_cookie_header(refresh_token=ref_2, csrf_token=csrf_tok, cfg=test_cfg),
                },
            ):
                assert (await client.post("/api/v1/auth/logout", headers=bad_logout_hdrs)).status_code == 403

            # 7. Valid Logout -> 200, revokes family, clears BOTH cookies with exact matching attributes
            r_logout = await client.post(
                "/api/v1/auth/logout",
                headers={
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": csrf_tok,
                    "Cookie": _build_cookie_header(
                        refresh_token=ref_2, csrf_token=csrf_tok, cfg=test_cfg
                    ),
                },
            )
            assert r_logout.status_code == 200
            assert r_logout.json() == {"status": "logged_out"}

            del_ref = _extract_set_cookie_header(r_logout, test_cfg.AUTH_REFRESH_COOKIE_NAME).lower()
            assert "max-age=0" in del_ref
            assert "path=/api/v1/auth" in del_ref
            assert "httponly" in del_ref
            assert "samesite=lax" in del_ref
            assert "domain=" not in del_ref

            del_csrf = _extract_set_cookie_header(r_logout, test_cfg.AUTH_CSRF_COOKIE_NAME).lower()
            assert "max-age=0" in del_csrf
            assert "path=/" in del_csrf
            assert "httponly" not in del_csrf
            assert "samesite=lax" in del_csrf
            assert "domain=" not in del_csrf

            # 8. Repeated logout (with revoked cookie + CSRF AND without cookie + valid Origin) -> safe 200 (§14.2)
            r_logout_again_with_cookie = await client.post(
                "/api/v1/auth/logout",
                headers={
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": csrf_tok,
                    "Cookie": _build_cookie_header(
                        refresh_token=ref_2, csrf_token=csrf_tok, cfg=test_cfg
                    ),
                },
            )
            assert r_logout_again_with_cookie.status_code == 200
            assert r_logout_again_with_cookie.json() == {"status": "logged_out"}

            client.cookies.clear()
            r_logout_again_no_cookie = await client.post(
                "/api/v1/auth/logout",
                headers={"Origin": ALLOWED_TEST_ORIGIN},
            )
            assert r_logout_again_no_cookie.status_code == 200
            assert r_logout_again_no_cookie.json() == {"status": "logged_out"}
            assert "max-age=0" in _extract_set_cookie_header(
                r_logout_again_no_cookie, test_cfg.AUTH_REFRESH_COOKIE_NAME
            ).lower()
            assert "max-age=0" in _extract_set_cookie_header(
                r_logout_again_no_cookie, test_cfg.AUTH_CSRF_COOKIE_NAME
            ).lower()

            # Missing Origin on absent-cookie logout MUST still fail 403 (§14.2)
            assert (await client.post("/api/v1/auth/logout")).status_code == 403

            # 9. Previous refresh token is permanently invalid after logout -> 401
            r_ref_after_logout = await client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": csrf_tok,
                    "Cookie": _build_cookie_header(
                        refresh_token=ref_2, csrf_token=csrf_tok, cfg=test_cfg
                    ),
                },
            )
            assert r_ref_after_logout.status_code == 401
    finally:
        test_app.dependency_overrides.clear()

    assert app_engine_proxy.is_initialized is False


@pytest.mark.structural
def test_slice2_g_migration_006_static_orm_parity_and_frozen_001_to_005_untouched():
    """
    Category G (Migration 006 Structural Verification & Frozen Migrations 001–005 Integrity):
    - Unique revision ID `b2c3d4e5f606` with `down_revision == 'a1b2c3d4e505'` (Migration 005).
    - Migrations 001–005 SHA-256 byte-for-byte untouched.
    - ORM metadata (`AuthSession`, `AuthRefreshToken`) configures with zero SAWarnings and
      matches Migration 006 tables, columns, nullable `tenant_id`, composite FK, partial unique
      index `uq_art_active_per_family`, and zero raw token columns.
    - Migration 006 `upgrade()` & `downgrade()` enforce fail-closed guards, 4-layer T45
      (incl. PG 18 `MAINTAIN`), zero `SET ROLE`/`BYPASSRLS`/`DISABLE ROW LEVEL SECURITY`.
    - OpenAPI schema confirms `/api/v1/auth/logout` registered, `refresh_token` absent from
      `TokenResponse`, and `/api/v1/auth/refresh` has no JSON request body.
    """
    assert app_engine_proxy.is_initialized is False

    # 1. Migrations 001–005 strictly byte-for-byte unchanged
    for filename, expected_hash in FROZEN_MIGRATIONS_001_TO_005_SHA256.items():
        path = MIGRATIONS_DIR / filename
        assert path.exists(), f"Missing frozen migration: {filename}"
        assert _sha256_upper(path) == expected_hash, f"Frozen migration modified: {filename}"

    # 2. Alembic revision chain & unique revision IDs
    assert MIGRATION_006_PATH.exists()
    sd = ScriptDirectory.from_config(Config(str(REPO_ROOT / "alembic.ini")))
    all_revs = list(sd.walk_revisions())
    rev_ids = [r.revision for r in all_revs]
    assert len(rev_ids) == len(set(rev_ids)), "Duplicate Alembic revision ID detected."
    heads = sd.get_heads()
    assert len(heads) == 1 and heads[0] in {REV_006, "c3d4e5f60707", "d4e5f6070808", "e5f607080909", "f6a708091010", "a7b809101111", "b8c90a111212", "c9d01b221313", "d0e12c331414", "e1f23d441515", "f2a34e551616", "a3b45f661717"}
    rev006 = sd.get_revision(REV_006)
    assert rev006 is not None
    assert rev006.down_revision == REV_005

    # 3. SQLAlchemy ORM metadata & zero SAWarnings
    with warnings.catch_warnings():
        warnings.simplefilter("error", SAWarning)
        configure_mappers()

    tables = Base.metadata.tables
    assert len(tables) in {24, 28, 32, 38, 42, 43, 44, 49, 50}
    assert AuthSession.__tablename__ == "auth_sessions"
    assert AuthRefreshToken.__tablename__ == "auth_refresh_tokens"

    sess_tbl = tables["auth_sessions"]
    assert set(sess_tbl.c.keys()) == {
        "id",
        "family_id",
        "user_id",
        "tenant_id",
        "csrf_token_hash",
        "status",
        "revoked_at",
        "revoked_reason",
        "ip_address",
        "user_agent",
        "created_at",
        "updated_at",
        "expires_at",
    }
    assert sess_tbl.c.tenant_id.nullable is True, "auth_sessions.tenant_id MUST allow NULL for PLATFORM_SUPER_ADMIN"
    assert isinstance(sess_tbl.c.csrf_token_hash.type, CHAR) and sess_tbl.c.csrf_token_hash.type.length == 64
    assert isinstance(sess_tbl.c.user_agent.type, String) and sess_tbl.c.user_agent.type.length == 255
    assert isinstance(sess_tbl.c.created_at.type, DateTime) and sess_tbl.c.created_at.type.timezone is True
    assert "refresh_token" not in sess_tbl.c and "csrf_token" not in sess_tbl.c

    tok_tbl = tables["auth_refresh_tokens"]
    assert set(tok_tbl.c.keys()) == {
        "id",
        "session_id",
        "family_id",
        "user_id",
        "tenant_id",
        "jti_hash",
        "token_hash",
        "replaced_by_token_id",
        "status",
        "created_at",
        "expires_at",
        "consumed_at",
        "revoked_at",
    }
    assert tok_tbl.c.tenant_id.nullable is True, "auth_refresh_tokens.tenant_id MUST allow NULL for PLATFORM_SUPER_ADMIN"
    assert isinstance(tok_tbl.c.jti_hash.type, CHAR) and tok_tbl.c.jti_hash.type.length == 64
    assert isinstance(tok_tbl.c.token_hash.type, CHAR) and tok_tbl.c.token_hash.type.length == 64
    assert "refresh_token" not in tok_tbl.c and "raw_token" not in tok_tbl.c and "jti" not in tok_tbl.c

    # Composite FK `(session_id, family_id, user_id) -> auth_sessions(id, family_id, user_id)`
    tok_fks = {fk.name: fk for fk in tok_tbl.foreign_key_constraints if fk.name}
    assert "fk_art_session_family_user" in tok_fks
    fk_sfu = tok_fks["fk_art_session_family_user"]
    assert [c.name for c in fk_sfu.columns] == ["session_id", "family_id", "user_id"]
    assert [e.target_fullname for e in fk_sfu.elements] == [
        "auth_sessions.id",
        "auth_sessions.family_id",
        "auth_sessions.user_id",
    ]
    assert fk_sfu.ondelete == "RESTRICT"

    # Partial unique index enforcing max 1 ACTIVE token per family
    tok_indexes = {idx.name: idx for idx in tok_tbl.indexes}
    assert "uq_art_active_per_family" in tok_indexes
    uq_active = tok_indexes["uq_art_active_per_family"]
    assert uq_active.unique is True
    assert [c.name for c in uq_active.columns] == ["family_id"]
    where_clause = str(uq_active.dialect_options["postgresql"]["where"])
    assert where_clause == "status = 'ACTIVE'"

    # 4. Migration 006 static DDL / upgrade & downgrade symmetry / zero forbidden patterns
    mig_src = MIGRATION_006_PATH.read_text(encoding="utf-8")
    exec_code = _strip_python_docstrings_and_comments(mig_src)
    upgrade_code, downgrade_code = exec_code.split("def downgrade() -> None:", 1)

    for forbidden in (
        "SESSION_REPLICATION_ROLE",
        "DISABLE TRIGGER",
        "NO FORCE ROW LEVEL SECURITY",
        "DISABLE ROW LEVEL SECURITY",
        "ALTER ROLE",
        "WITH BYPASSRLS",
        "DROP ROLE",
        "CREATE ROLE",
    ):
        assert forbidden not in exec_code.upper(), f"Forbidden clause {forbidden!r} in Migration 006"

    # Temporary role elevation inside Migration 006 DDL is strictly limited to `ordura_definer_auth`
    # and MUST always be paired with `RESET ROLE` and `REVOKE CREATE ON SCHEMA public`.
    set_role_matches = re.findall(r"\bSET\s+(?:LOCAL\s+)?ROLE\s+([a-zA-Z0-9_]+)", exec_code, flags=re.IGNORECASE)
    assert set_role_matches and all(r == "ordura_definer_auth" for r in set_role_matches), (
        f"Unexpected SET ROLE target(s) in Migration 006: {set_role_matches!r}"
    )
    assert exec_code.count("RESET ROLE") >= len(set_role_matches)
    assert "REVOKE CREATE ON SCHEMA public FROM ordura_definer_auth" in upgrade_code

    for required_up in (
        'revision: str = "b2c3d4e5f606"',
        'down_revision: Union[str, None] = "a1b2c3d4e505"',
        "FAIL-CLOSED 006 GUARD",
        "ordura_definer_auth",
        "uq_art_active_per_family",
        "TOKEN_REUSE_DETECTED",
        "FOR UPDATE",
        "IS DISTINCT FROM",
        "fn_auth_create_session",
        "fn_auth_rotate_refresh_session",
        "fn_auth_revoke_session",
        "('MAINTAIN')",
        "T45-EFFECTIVE-TABLE",
        "T45-EFFECTIVE-COLUMN",
    ):
        assert required_up in upgrade_code, f"Missing {required_up!r} in Migration 006 upgrade()"

    for required_down in (
        "FAIL-CLOSED 006 DOWNGRADE GUARD (F-09)",
        "IN ACCESS EXCLUSIVE MODE",
        "Refusing destructive data loss",
        "SET LOCAL ROLE ordura_definer_auth",
        "DROP FUNCTION IF EXISTS public.fn_auth_revoke_session",
        "DROP FUNCTION IF EXISTS public.fn_auth_rotate_refresh_session",
        "DROP FUNCTION IF EXISTS public.fn_auth_create_session",
        "RESET ROLE",
        "DROP POLICY IF EXISTS users_auth_gw_select_rls ON public.users",
        "REVOKE ALL PRIVILEGES ON TABLE public.users FROM ordura_definer_auth",
        "('MAINTAIN')",
        "T45-EFFECTIVE-TABLE",
        "T45-EFFECTIVE-COLUMN",
    ):
        assert required_down in downgrade_code, f"Missing {required_down!r} in Migration 006 downgrade()"

    # 5. AST purity check on Slice 2 production modules (ZERO SET ROLE, ZERO bare assert)
    forbidden_sql_re = re.compile(r"\bSET\s+(?:LOCAL\s+|SESSION\s+)?ROLE\b", re.IGNORECASE)
    for prod_path in (
        REPO_ROOT / "backend" / "app" / "core" / "config.py",
        REPO_ROOT / "backend" / "app" / "core" / "security.py",
        REPO_ROOT / "backend" / "app" / "core" / "rate_limit.py",
        REPO_ROOT / "backend" / "app" / "services" / "auth_session_service.py",
        REPO_ROOT / "backend" / "app" / "api" / "deps.py",
        REPO_ROOT / "backend" / "app" / "api" / "v1" / "auth.py",
        REPO_ROOT / "backend" / "app" / "models" / "auth_session_models.py",
    ):
        src = prod_path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(prod_path))
        assert [n for n in ast.walk(tree) if isinstance(n, ast.Assert)] == [], (
            f"Forbidden bare assert in {prod_path}"
        )
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if forbidden_sql_re.search(node.value):
                    is_doc = any(
                        isinstance(p, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                        and p.body
                        and isinstance(p.body[0], ast.Expr)
                        and p.body[0].value is node
                        for p in ast.walk(tree)
                    )
                    assert is_doc, f"Forbidden SET ROLE SQL literal in {prod_path}"

    # 6. OpenAPI contract check: refresh_token & csrf_token removed from JSON; /logout present; /refresh has no body
    schema = app.openapi()
    paths = schema["paths"]
    assert "/api/v1/auth/login" in paths and "post" in paths["/api/v1/auth/login"]
    assert "/api/v1/auth/refresh" in paths and "post" in paths["/api/v1/auth/refresh"]
    assert "/api/v1/auth/logout" in paths and "post" in paths["/api/v1/auth/logout"]
    assert "/api/v1/auth/me" in paths and "get" in paths["/api/v1/auth/me"]
    assert "requestBody" not in paths["/api/v1/auth/refresh"]["post"]

    token_props = set(schema["components"]["schemas"]["TokenResponse"]["properties"].keys())
    assert token_props == set(TokenResponse.model_fields.keys())
    assert "refresh_token" not in token_props
    assert "csrf_token" not in token_props
    assert "LogoutResponse" in schema["components"]["schemas"]
    assert set(schema["components"]["schemas"]["LogoutResponse"]["properties"].keys()) == set(
        LogoutResponse.model_fields.keys()
    )
    assert app_engine_proxy.is_initialized is False


# =============================================================================
# PART B — LIVE POSTGRESQL 18.4 INTEGRATION TESTS (Isolated 127.0.0.1:15432 / ordura_test)
# (Registered in `PER_TEST_REQUIRED_DSNS`; NEVER executed offline without explicit
#  Live Verification authorization against isolated `127.0.0.1:15432 / ordura_test`)
# =============================================================================


def _is_pg_insufficient_privilege(exc: BaseException) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(exc, "sqlstate", None)
    if sqlstate == "42501":
        return True
    return "permission denied" in str(exc).lower()


async def _cleanup_slice2_auth_families_scoped(
    alembic_url: str,
    family_ids: list[uuid.UUID],
) -> None:
    """
    Removes ONLY the explicitly listed test session families from `auth_refresh_tokens` and
    `auth_sessions` inside a single atomic `ordura_migrator` transaction using row-scoped
    temporary RLS policies that are created and dropped within the exact same transaction.
    NEVER uses `TRUNCATE CASCADE`, NEVER disables RLS/triggers, and leaves zero temp policies.
    """
    if not family_ids:
        return
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    csv_fams = ",".join(str(f) for f in family_ids)
    fam_strs = [str(f) for f in family_ids]
    pred = (
        "family_id = ANY(string_to_array("
        "NULLIF(pg_catalog.current_setting('ordura.slice2_test_cleanup_fams', true), ''), ','"
        ")::uuid[])"
    )
    eng = create_async_engine(alembic_url, poolclass=NullPool)
    try:
        async with eng.begin() as conn:
            await conn.execute(
                text("SELECT pg_catalog.set_config('ordura.slice2_test_cleanup_fams', :csv, true)"),
                {"csv": csv_fams},
            )
            await conn.execute(
                text(
                    f"CREATE POLICY _tmp_slice2_art_sel ON public.auth_refresh_tokens "
                    f"FOR SELECT TO ordura_migrator USING ({pred})"
                )
            )
            await conn.execute(
                text(
                    f"CREATE POLICY _tmp_slice2_art_upd ON public.auth_refresh_tokens "
                    f"FOR UPDATE TO ordura_migrator USING ({pred}) WITH CHECK ({pred})"
                )
            )
            await conn.execute(
                text(
                    f"CREATE POLICY _tmp_slice2_art_del ON public.auth_refresh_tokens "
                    f"FOR DELETE TO ordura_migrator USING ({pred})"
                )
            )
            await conn.execute(
                text(
                    f"CREATE POLICY _tmp_slice2_as_sel ON public.auth_sessions "
                    f"FOR SELECT TO ordura_migrator USING ({pred})"
                )
            )
            await conn.execute(
                text(
                    f"CREATE POLICY _tmp_slice2_as_del ON public.auth_sessions "
                    f"FOR DELETE TO ordura_migrator USING ({pred})"
                )
            )
            await conn.execute(
                text(
                    "UPDATE public.auth_refresh_tokens "
                    "SET replaced_by_token_id = NULL "
                    "WHERE family_id = ANY(CAST(:fams AS uuid[]))"
                ),
                {"fams": fam_strs},
            )
            await conn.execute(
                text(
                    "DELETE FROM public.auth_refresh_tokens "
                    "WHERE family_id = ANY(CAST(:fams AS uuid[]))"
                ),
                {"fams": fam_strs},
            )
            await conn.execute(
                text(
                    "DELETE FROM public.auth_sessions "
                    "WHERE family_id = ANY(CAST(:fams AS uuid[]))"
                ),
                {"fams": fam_strs},
            )
            await conn.execute(text("DROP POLICY _tmp_slice2_art_sel ON public.auth_refresh_tokens"))
            await conn.execute(text("DROP POLICY _tmp_slice2_art_upd ON public.auth_refresh_tokens"))
            await conn.execute(text("DROP POLICY _tmp_slice2_art_del ON public.auth_refresh_tokens"))
            await conn.execute(text("DROP POLICY _tmp_slice2_as_sel ON public.auth_sessions"))
            await conn.execute(text("DROP POLICY _tmp_slice2_as_del ON public.auth_sessions"))
            await conn.execute(
                text("SELECT pg_catalog.set_config('ordura.slice2_test_cleanup_fams', '', true)")
            )
            leftover = int(
                (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM pg_catalog.pg_policies "
                            "WHERE schemaname = 'public' AND policyname LIKE '_tmp_slice2_%'"
                        )
                    )
                ).scalar_one()
            )
            assert leftover == 0, f"Temporary cleanup policies leaked: {leftover}"
    finally:
        await eng.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice2_migration_006_rls_gateway_t45_and_downgrade_on_isolated_pg_15432():
    """
    LIVE PostgreSQL 18.4 Verification (`127.0.0.1:15432 / ordura_test` at `REV_006`):
    - Verifies `ordura_definer_auth` role attributes (`NOLOGIN/NOSUPERUSER/NOBYPASSRLS/NOINHERIT`),
      exact sole membership (`ordura_migrator` SET-only), zero `CREATE ON SCHEMA public`.
    - Verifies all 3 `fn_auth_*` functions (`SECURITY DEFINER`, `proowner='ordura_definer_auth'`,
      `search_path=pg_catalog, public, pg_temp`, `EXECUTE` strictly `ordura_app`, zero `PUBLIC`/workers).
    - Verifies `ENABLE + FORCE RLS`, all 7 auth policies targeting `ordura_definer_auth`, and
      fail-closed RLS when `ordura_definer_auth` queries without gateway GUCs.
    - Proves live SQLSTATE `42501` denials for `ordura_app` (direct DML on session tables + `SET ROLE`)
      and all 3 workers (`auth_sessions`, `auth_refresh_tokens`, `fn_auth_*`, `SET ROLE`, and all 5
      Order Core tables), plus 4-layer T45 catalog proof including PG 18 `MAINTAIN`.
    - Proves gateway GUC cleanup (`ordura.auth_gw_*` empty after both normal and exception paths).
    - Leaves ZERO persisted rows in `ordura_test`.
    """
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from tests.conftest import (
        require_test_alembic_database_url,
        require_test_app_database_url,
        require_test_worker_database_url,
    )
    from tests.db_guard import assert_safe_live_db, get_expected_isolated_port

    expected_port = get_expected_isolated_port()
    alembic_url = require_test_alembic_database_url()
    app_url = require_test_app_database_url()
    worker_urls = {
        "ordura_worker_queue": require_test_worker_database_url(
            "WORKER_QUEUE_DATABASE_URL", "ordura_worker_queue"
        ),
        "ordura_worker_parse": require_test_worker_database_url(
            "WORKER_PARSE_DATABASE_URL", "ordura_worker_parse"
        ),
        "ordura_worker_apply": require_test_worker_database_url(
            "WORKER_APPLY_DATABASE_URL", "ordura_worker_apply"
        ),
    }

    # 1. Catalog, role, function ownership, RLS policy, and 4-layer T45 assertions as ordura_migrator
    mig_eng = create_async_engine(alembic_url, poolclass=NullPool)
    try:
        async with mig_eng.connect() as conn:
            await assert_safe_live_db(
                conn,
                scope="functional",
                expected_port=expected_port,
                allowed_users={"ordura_migrator"},
                allowed_current_users={"ordura_migrator"},
            )
            rev = (await conn.execute(text("SELECT version_num FROM public.alembic_version"))).scalar_one()
            assert rev == REV_006

            # Role attributes for ordura_definer_auth
            role_row = (
                await conn.execute(
                    text(
                        "SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, "
                        "rolbypassrls, rolinherit, rolreplication "
                        "FROM pg_catalog.pg_roles WHERE rolname = 'ordura_definer_auth'"
                    )
                )
            ).mappings().one()
            assert role_row["rolcanlogin"] is False
            assert role_row["rolsuper"] is False
            assert role_row["rolcreatedb"] is False
            assert role_row["rolcreaterole"] is False
            assert role_row["rolbypassrls"] is False
            assert role_row["rolinherit"] is False
            assert role_row["rolreplication"] is False

            # Exact sole membership: ordura_migrator with INHERIT FALSE, SET TRUE, ADMIN FALSE
            members = (
                await conn.execute(
                    text(
                        "SELECT r.rolname AS role_name, m.rolname AS member_name, "
                        "am.inherit_option, am.set_option, am.admin_option "
                        "FROM pg_catalog.pg_auth_members am "
                        "JOIN pg_catalog.pg_roles r ON r.oid = am.roleid "
                        "JOIN pg_catalog.pg_roles m ON m.oid = am.member "
                        "WHERE r.rolname = 'ordura_definer_auth' OR m.rolname = 'ordura_definer_auth'"
                    )
                )
            ).mappings().all()
            assert len(members) == 1
            assert members[0]["role_name"] == "ordura_definer_auth"
            assert members[0]["member_name"] == "ordura_migrator"
            assert members[0]["inherit_option"] is False
            assert members[0]["set_option"] is True
            assert members[0]["admin_option"] is False

            # Zero lingering CREATE ON SCHEMA public or CREATE ON DATABASE
            assert (
                await conn.execute(
                    text("SELECT pg_catalog.has_schema_privilege('ordura_definer_auth', 'public', 'CREATE')")
                )
            ).scalar_one() is False
            assert (
                await conn.execute(
                    text("SELECT pg_catalog.has_database_privilege('ordura_definer_auth', current_database(), 'CREATE')")
                )
            ).scalar_one() is False

            # Tables owned by ordura_migrator + ENABLE & FORCE RLS
            tbl_rows = (
                await conn.execute(
                    text(
                        "SELECT c.relname, pg_catalog.pg_get_userbyid(c.relowner) AS owner_name, "
                        "c.relrowsecurity, c.relforcerowsecurity "
                        "FROM pg_catalog.pg_class c "
                        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = 'public' "
                        "AND c.relname IN ('auth_sessions', 'auth_refresh_tokens', 'users')"
                    )
                )
            ).mappings().all()
            tbl_map = {r["relname"]: r for r in tbl_rows}
            for tname in ("auth_sessions", "auth_refresh_tokens", "users"):
                assert tbl_map[tname]["owner_name"] == "ordura_migrator"
                assert tbl_map[tname]["relrowsecurity"] is True
                assert tbl_map[tname]["relforcerowsecurity"] is True

            # Exact 3 SECURITY DEFINER functions owned by ordura_definer_auth with pinned search_path
            fn_rows = (
                await conn.execute(
                    text(
                        "SELECT p.oid, p.proname, p.prosecdef, "
                        "pg_catalog.pg_get_userbyid(p.proowner) AS owner_name, p.proconfig, "
                        "pg_catalog.has_function_privilege('ordura_app', p.oid, 'EXECUTE') AS app_exec, "
                        "pg_catalog.has_function_privilege('ordura_app', p.oid, 'EXECUTE WITH GRANT OPTION') AS app_grant_opt, "
                        "pg_catalog.has_function_privilege('public', p.oid, 'EXECUTE') AS pub_exec, "
                        "pg_catalog.has_function_privilege('ordura_worker_queue', p.oid, 'EXECUTE') AS wq_exec, "
                        "pg_catalog.has_function_privilege('ordura_worker_parse', p.oid, 'EXECUTE') AS wp_exec, "
                        "pg_catalog.has_function_privilege('ordura_worker_apply', p.oid, 'EXECUTE') AS wa_exec "
                        "FROM pg_catalog.pg_proc p "
                        "JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'public' "
                        "AND p.proname IN ('fn_auth_create_session', 'fn_auth_rotate_refresh_session', 'fn_auth_revoke_session')"
                    )
                )
            ).mappings().all()
            assert {r["proname"] for r in fn_rows} == {
                "fn_auth_create_session",
                "fn_auth_rotate_refresh_session",
                "fn_auth_revoke_session",
            }
            for fn in fn_rows:
                assert fn["prosecdef"] is True
                assert fn["owner_name"] == "ordura_definer_auth"
                assert fn["proconfig"] is not None
                assert "search_path=pg_catalog, public, pg_temp" in fn["proconfig"]
                assert fn["app_exec"] is True
                assert fn["app_grant_opt"] is False
                assert fn["pub_exec"] is False
                assert fn["wq_exec"] is False
                assert fn["wp_exec"] is False
                assert fn["wa_exec"] is False

            # Exact 7 auth gateway RLS policies targeting strictly ordura_definer_auth
            pol_rows = (
                await conn.execute(
                    text(
                        "SELECT tablename, policyname, roles::text[] AS pol_roles "
                        "FROM pg_catalog.pg_policies "
                        "WHERE schemaname = 'public' "
                        "AND (tablename IN ('auth_sessions', 'auth_refresh_tokens') "
                        "     OR policyname = 'users_auth_gw_select_rls')"
                    )
                )
            ).mappings().all()
            assert {r["policyname"] for r in pol_rows} == {
                "users_auth_gw_select_rls",
                "auth_sessions_gw_select_rls",
                "auth_sessions_gw_insert_rls",
                "auth_sessions_gw_update_rls",
                "auth_refresh_tokens_gw_select_rls",
                "auth_refresh_tokens_gw_insert_rls",
                "auth_refresh_tokens_gw_update_rls",
            }
            for pol in pol_rows:
                assert list(pol["pol_roles"]) == ["ordura_definer_auth"], f"Policy drift: {pol}"

            # 4-layer T45 effective privilege check (including PG 18 MAINTAIN)
            t45_tbl_leaks = int(
                (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM unnest(ARRAY["
                            "'ordura_worker_queue','ordura_worker_parse','ordura_worker_apply']) r(rn) "
                            "CROSS JOIN unnest(ARRAY["
                            "'orders','order_items','order_status_history',"
                            "'order_content_revisions','order_content_revision_items']) t(tn) "
                            "CROSS JOIN unnest(ARRAY["
                            "'SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER','MAINTAIN']) p(pr) "
                            "WHERE pg_catalog.has_table_privilege(r.rn, 'public.' || t.tn, p.pr)"
                        )
                    )
                ).scalar_one()
            )
            assert t45_tbl_leaks == 0

            t45_col_leaks = int(
                (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM pg_catalog.pg_class c "
                            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
                            "JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid "
                            "CROSS JOIN unnest(ARRAY["
                            "'ordura_worker_queue','ordura_worker_parse','ordura_worker_apply']) r(rn) "
                            "CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','REFERENCES']) p(pr) "
                            "WHERE n.nspname = 'public' "
                            "AND c.relname IN ('orders','order_items','order_status_history',"
                            "'order_content_revisions','order_content_revision_items') "
                            "AND a.attnum > 0 AND NOT a.attisdropped "
                            "AND pg_catalog.has_column_privilege(r.rn, c.oid, a.attnum, p.pr)"
                        )
                    )
                ).scalar_one()
            )
            assert t45_col_leaks == 0

            # Fail-closed RLS test as ordura_definer_auth WITHOUT gateway GUCs (rolled back)
            await conn.execute(text("SET LOCAL ROLE ordura_definer_auth"))
            assert (await conn.execute(text("SELECT current_user::text"))).scalar_one() == "ordura_definer_auth"
            assert int((await conn.execute(text("SELECT COUNT(*) FROM public.users"))).scalar_one()) == 0
            assert int((await conn.execute(text("SELECT COUNT(*) FROM public.auth_sessions"))).scalar_one()) == 0
            assert int((await conn.execute(text("SELECT COUNT(*) FROM public.auth_refresh_tokens"))).scalar_one()) == 0
            await conn.execute(text("RESET ROLE"))
            await conn.rollback()
    finally:
        await mig_eng.dispose()

    # 2. Live ordura_app denials (direct DML + SET ROLE) & GUC cleanup on normal + exception paths
    app_eng = create_async_engine(app_url, poolclass=NullPool)
    try:
        async with app_eng.connect() as conn:
            for stmt in (
                "SELECT 1 FROM public.auth_sessions LIMIT 1",
                "SELECT 1 FROM public.auth_refresh_tokens LIMIT 1",
                "DELETE FROM public.auth_sessions",
                "DELETE FROM public.auth_refresh_tokens",
                "UPDATE public.auth_sessions SET status = 'REVOKED'",
                "UPDATE public.auth_refresh_tokens SET status = 'REVOKED'",
                "INSERT INTO public.auth_sessions (family_id, user_id, csrf_token_hash, expires_at) "
                "VALUES (gen_random_uuid(), gen_random_uuid(), repeat('a', 64), now() + interval '1 day')",
                "SET ROLE ordura_definer_auth",
            ):
                with pytest.raises(DBAPIError) as exc_info:
                    await conn.execute(text(stmt))
                assert _is_pg_insufficient_privilege(exc_info.value), (
                    f"Expected 42501 for ordura_app executing {stmt!r}, got {exc_info.value}"
                )
                await conn.rollback()

            # GUC cleanup on normal gateway call (INVALID_SESSION)
            dummy_hex = "a" * 64
            row_norm = (
                await conn.execute(
                    text(
                        "SELECT out_outcome FROM public.fn_auth_rotate_refresh_session("
                        "CAST(:fam AS uuid), CAST(:uid AS uuid), 'RESTAURANT_ADMIN', CAST(:tid AS uuid), "
                        ":h, :h, :h, :h, :h, now() + interval '1 day', NULL, NULL)"
                    ),
                    {"fam": str(uuid.uuid4()), "uid": str(uuid.uuid4()), "tid": str(uuid.uuid4()), "h": dummy_hex},
                )
            ).one()
            assert row_norm[0] == "INVALID_SESSION"
            for guc in ("ordura.auth_gw_op", "ordura.auth_gw_family_id", "ordura.auth_gw_user_id"):
                val = (
                    await conn.execute(text("SELECT pg_catalog.current_setting(:g, true)"), {"g": guc})
                ).scalar_one()
                assert val in (None, ""), f"GUC {guc} leaked after normal call: {val!r}"
            await conn.rollback()

            # GUC cleanup on gateway EXCEPTION path (nonexistent user -> RAISE EXCEPTION)
            async with conn.begin():
                try:
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "SELECT * FROM public.fn_auth_create_session("
                                "CAST(:fam AS uuid), CAST(:uid AS uuid), NULL, :h, :h, :h, "
                                "now() + interval '1 day', NULL, NULL)"
                            ),
                            {"fam": str(uuid.uuid4()), "uid": str(uuid.uuid4()), "h": dummy_hex},
                        )
                    raise AssertionError("Expected fn_auth_create_session to fail for nonexistent user")
                except DBAPIError as exc_err:
                    assert "Unauthorized session creation target user" in str(exc_err)
                for guc in ("ordura.auth_gw_op", "ordura.auth_gw_family_id", "ordura.auth_gw_user_id"):
                    val = (
                        await conn.execute(text("SELECT pg_catalog.current_setting(:g, true)"), {"g": guc})
                    ).scalar_one()
                    assert val in (None, ""), f"GUC {guc} leaked after exception path: {val!r}"
    finally:
        await app_eng.dispose()

    # 3. Live worker denials (auth tables, fn_auth_* EXECUTE, SET ROLE, and all 5 Order Core tables)
    dummy_hex = "b" * 64
    for worker_role, worker_url in worker_urls.items():
        w_eng = create_async_engine(worker_url, poolclass=NullPool)
        try:
            async with w_eng.connect() as conn:
                for stmt in (
                    "SELECT 1 FROM public.auth_sessions LIMIT 1",
                    "SELECT 1 FROM public.auth_refresh_tokens LIMIT 1",
                    f"SELECT * FROM public.fn_auth_revoke_session("
                    f"'{uuid.uuid4()}'::uuid, '{uuid.uuid4()}'::uuid, '{dummy_hex}', '{dummy_hex}', '{dummy_hex}', 'LOGOUT')",
                    "SET ROLE ordura_definer_auth",
                    "SELECT 1 FROM public.orders LIMIT 1",
                    "SELECT 1 FROM public.order_items LIMIT 1",
                    "SELECT 1 FROM public.order_status_history LIMIT 1",
                    "SELECT 1 FROM public.order_content_revisions LIMIT 1",
                    "SELECT 1 FROM public.order_content_revision_items LIMIT 1",
                ):
                    with pytest.raises(DBAPIError) as exc_info:
                        await conn.execute(text(stmt))
                    assert _is_pg_insufficient_privilege(exc_info.value), (
                        f"Expected 42501 for {worker_role} executing {stmt!r}, got {exc_info.value}"
                    )
                    await conn.rollback()
        finally:
            await w_eng.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice2_platform_super_admin_and_tenant_rotation_reuse_logout_e2e():
    """
    LIVE End-to-End PostgreSQL 18.4 Verification (`127.0.0.1:15432 / ordura_test`):
    - `PLATFORM_SUPER_ADMIN` (`tenant_id IS NULL`): Login -> Double-Submit CSRF + Refresh cookies ->
      F5 reload simulation -> pre-tenant-context Refresh keeping `tenant_id IS NULL` & stable CSRF ->
      Logout clearing both cookies + idempotent repeat.
    - Tenant user (`RESTAURANT_ADMIN`): Login -> cross-user/cross-tenant hijack rejection ->
      true concurrent `SELECT ... FOR UPDATE` Refresh race on PG 18.4 (`[200, 401]`, <= 1 active token).
    - MANDATORY `Commit Before 401` (§6): replays consumed refresh token -> receives generic `401` ->
      opens a completely independent 2nd PostgreSQL connection (`ordura_migrator` + `SET LOCAL ROLE
      ordura_definer_auth` + gateway GUCs under `FORCE RLS`, ZERO `BYPASSRLS`, ZERO superuser) ->
      proves `auth_sessions.status = 'REVOKED'`, `revoked_reason = 'TOKEN_REUSE_DETECTED'`,
      0 `ACTIVE` tokens in family, replayed token still `CONSUMED`, and ZERO raw tokens stored!
    - Cleans up ALL test session/token rows it created via scoped temporary RLS policies in `finally:`.
    """
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from tests.conftest import require_test_alembic_database_url, require_test_app_database_url
    from tests.db_guard import assert_destructive_ops_allowed, get_expected_isolated_port

    expected_port = get_expected_isolated_port()
    require_test_app_database_url()
    alembic_url = require_test_alembic_database_url()
    auth_rate_limiter.reset()
    # An empty window checks the database rule itself (replays always revoke the family).
    app.dependency_overrides[get_refresh_replay_window] = lambda: RefreshReplayWindow(max_entries=0)

    tag = uuid.uuid4().hex[:8]
    tid_a = uuid.uuid4()
    tid_b = uuid.uuid4()
    sa_uid = uuid.uuid4()
    admin_a_uid = uuid.uuid4()
    admin_b_uid = uuid.uuid4()
    inactive_a_uid = uuid.uuid4()

    pw_plain = "Slice2LivePass!2026"
    pw_hash = hash_password(pw_plain)

    sa_email = f"s2-superadmin-{tag}@ordura.platform"
    admin_a_email = f"s2-admin-a-{tag}@tenant-a.example"
    admin_b_email = f"s2-admin-b-{tag}@tenant-b.example"
    inactive_a_email = f"s2-inactive-a-{tag}@tenant-a.example"

    created_families: list[uuid.UUID] = []

    # Seed isolated synthetic users strictly under direct `ordura_app` + destructive guard
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await assert_destructive_ops_allowed(
                session,
                scope="functional",
                expected_port=expected_port,
                allowed_users={APP_ROLE_NAME},
                allowed_current_users={APP_ROLE_NAME},
                operation="Slice 2 E2E live auth verification fixtures",
            )
            await set_platform_admin_context(session)
            session.add_all(
                [
                    Tenant(id=tid_a, name=f"Slice2 Tenant A {tag}", slug=f"s2-tenant-a-{tag}"),
                    Tenant(id=tid_b, name=f"Slice2 Tenant B {tag}", slug=f"s2-tenant-b-{tag}"),
                    Branch(id=uuid.uuid4(), tenant_id=tid_a, name="Branch A1", code=f"A1-{tag[:4].upper()}", city="Riyadh"),
                    User(
                        id=sa_uid,
                        tenant_id=None,
                        email=sa_email,
                        hashed_password=pw_hash,
                        full_name="Slice2 Super Admin",
                        role="PLATFORM_SUPER_ADMIN",
                        is_active=True,
                    ),
                    User(
                        id=admin_a_uid,
                        tenant_id=tid_a,
                        email=admin_a_email,
                        hashed_password=pw_hash,
                        full_name="Slice2 Tenant A Admin",
                        role="RESTAURANT_ADMIN",
                        is_active=True,
                    ),
                    User(
                        id=admin_b_uid,
                        tenant_id=tid_b,
                        email=admin_b_email,
                        hashed_password=pw_hash,
                        full_name="Slice2 Tenant B Admin",
                        role="RESTAURANT_ADMIN",
                        is_active=True,
                    ),
                    User(
                        id=inactive_a_uid,
                        tenant_id=tid_a,
                        email=inactive_a_email,
                        hashed_password=pw_hash,
                        full_name="Slice2 Inactive Admin",
                        role="RESTAURANT_ADMIN",
                        is_active=False,
                    ),
                ]
            )

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # -----------------------------------------------------------------
            # Flow 1: PLATFORM_SUPER_ADMIN (tenant_id IS NULL) Login -> F5 Refresh -> Logout
            # -----------------------------------------------------------------
            r_sa_login = await client.post(
                "/api/v1/auth/login",
                json={"email": sa_email, "password": pw_plain},
                headers={"Origin": ALLOWED_TEST_ORIGIN},
            )
            assert r_sa_login.status_code == 200
            sa_login_json = r_sa_login.json()
            assert sa_login_json["role"] == "PLATFORM_SUPER_ADMIN"
            assert sa_login_json["tenant_id"] is None
            assert "refresh_token" not in sa_login_json
            assert "csrf_token" not in sa_login_json
            sa_ref_1, sa_csrf = _assert_double_submit_cookies(
                r_sa_login, cfg=settings, expect_secure=False
            )
            sa_fam = uuid.UUID(decode_token(sa_ref_1, expected_type="refresh")["fam"])
            created_families.append(sa_fam)
            client.cookies.clear()

            # F5 reload simulation: discard access_token, read ordura_csrf_token cookie -> /refresh
            r_sa_ref = await client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": sa_csrf,
                    "Cookie": _build_cookie_header(refresh_token=sa_ref_1, csrf_token=sa_csrf),
                },
            )
            assert r_sa_ref.status_code == 200
            sa_ref_json = r_sa_ref.json()
            assert sa_ref_json["role"] == "PLATFORM_SUPER_ADMIN"
            assert sa_ref_json["tenant_id"] is None
            assert sa_ref_json["access_token"] != sa_login_json["access_token"]
            assert "refresh_token" not in sa_ref_json
            assert "csrf_token" not in sa_ref_json
            sa_ref_2 = _extract_cookie_value(
                _extract_set_cookie_header(r_sa_ref, settings.AUTH_REFRESH_COOKIE_NAME)
            )
            assert sa_ref_2 != sa_ref_1
            assert not _has_set_cookie_header(r_sa_ref, settings.AUTH_CSRF_COOKIE_NAME)
            client.cookies.clear()

            # Confirm rotated access token authenticates /me cleanly with tenant_id IS NULL
            r_sa_me = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {sa_ref_json['access_token']}"},
            )
            assert r_sa_me.status_code == 200
            assert r_sa_me.json()["role"] == "PLATFORM_SUPER_ADMIN"
            assert r_sa_me.json()["tenant_id"] is None

            # Logout clears BOTH cookies and revokes session family
            r_sa_logout = await client.post(
                "/api/v1/auth/logout",
                headers={
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": sa_csrf,
                    "Cookie": _build_cookie_header(refresh_token=sa_ref_2, csrf_token=sa_csrf),
                },
            )
            assert r_sa_logout.status_code == 200
            assert r_sa_logout.json() == {"status": "logged_out"}
            assert "max-age=0" in _extract_set_cookie_header(
                r_sa_logout, settings.AUTH_REFRESH_COOKIE_NAME
            ).lower()
            assert "max-age=0" in _extract_set_cookie_header(
                r_sa_logout, settings.AUTH_CSRF_COOKIE_NAME
            ).lower()

            # Post-logout refresh fails 401; repeated logout succeeds 200 idempotently
            assert (
                await client.post(
                    "/api/v1/auth/refresh",
                    headers={
                        "Origin": ALLOWED_TEST_ORIGIN,
                        "X-CSRF-Token": sa_csrf,
                        "Cookie": _build_cookie_header(refresh_token=sa_ref_2, csrf_token=sa_csrf),
                    },
                )
            ).status_code == 401
            assert (
                await client.post("/api/v1/auth/logout", headers={"Origin": ALLOWED_TEST_ORIGIN})
            ).status_code == 200

            # -----------------------------------------------------------------
            # Flow 2: Tenant User + Cross-Tenant Rejection + True PG 18.4 Concurrent Race
            # -----------------------------------------------------------------
            r_conc_login = await client.post(
                "/api/v1/auth/login",
                json={"email": admin_a_email, "password": pw_plain},
                headers={"Origin": ALLOWED_TEST_ORIGIN},
            )
            assert r_conc_login.status_code == 200
            conc_ref_1, conc_csrf = _assert_double_submit_cookies(
                r_conc_login, cfg=settings, expect_secure=False
            )
            conc_fam = uuid.UUID(decode_token(conc_ref_1, expected_type="refresh")["fam"])
            created_families.append(conc_fam)
            client.cookies.clear()

            # Cross-tenant / cross-user forgery using Tenant B user with Tenant A's family_id -> 401
            forged_b_tok = create_refresh_token(
                subject=admin_b_uid,
                tenant_id=tid_b,
                role="RESTAURANT_ADMIN",
                email=admin_b_email,
                family_id=conc_fam,
            )
            r_cross = await client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": conc_csrf,
                    "Cookie": _build_cookie_header(refresh_token=forged_b_tok, csrf_token=conc_csrf),
                },
            )
            assert r_cross.status_code == 401

            # True live concurrent PostgreSQL 18.4 refresh race (`SELECT ... FOR UPDATE`)
            conc_hdrs = {
                "Origin": ALLOWED_TEST_ORIGIN,
                "X-CSRF-Token": conc_csrf,
                "Cookie": _build_cookie_header(refresh_token=conc_ref_1, csrf_token=conc_csrf),
            }
            race_a, race_b = await asyncio.gather(
                client.post("/api/v1/auth/refresh", headers=conc_hdrs),
                client.post("/api/v1/auth/refresh", headers=conc_hdrs),
            )
            assert sorted([race_a.status_code, race_b.status_code]) == [200, 401], (
                f"Live PG 18.4 concurrent refresh must yield [200, 401], got "
                f"{[race_a.status_code, race_b.status_code]}"
            )

            # -----------------------------------------------------------------
            # Flow 3: MANDATORY Commit Before 401 on TOKEN_REUSE_DETECTED (§6)
            # -----------------------------------------------------------------
            r_reuse_login = await client.post(
                "/api/v1/auth/login",
                json={"email": admin_a_email, "password": pw_plain},
                headers={"Origin": ALLOWED_TEST_ORIGIN},
            )
            assert r_reuse_login.status_code == 200
            reuse_ref_1, reuse_csrf = _assert_double_submit_cookies(
                r_reuse_login, cfg=settings, expect_secure=False
            )
            dec_reuse_1 = decode_token(reuse_ref_1, expected_type="refresh")
            reuse_fam = uuid.UUID(dec_reuse_1["fam"])
            reuse_jti_1 = uuid.UUID(dec_reuse_1["jti"])
            created_families.append(reuse_fam)
            client.cookies.clear()

            # Step 3a: Valid rotation (reuse_ref_1 -> CONSUMED; reuse_ref_2 -> ACTIVE)
            r_rot = await client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": reuse_csrf,
                    "Cookie": _build_cookie_header(refresh_token=reuse_ref_1, csrf_token=reuse_csrf),
                },
            )
            assert r_rot.status_code == 200
            reuse_ref_2 = _extract_cookie_value(
                _extract_set_cookie_header(r_rot, settings.AUTH_REFRESH_COOKIE_NAME)
            )
            reuse_jti_2 = uuid.UUID(decode_token(reuse_ref_2, expected_type="refresh")["jti"])
            client.cookies.clear()

            # Step 3b: Replay consumed reuse_ref_1 -> generic 401 (MUST commit revocation BEFORE 401!)
            r_replay = await client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": reuse_csrf,
                    "Cookie": _build_cookie_header(refresh_token=reuse_ref_1, csrf_token=reuse_csrf),
                },
            )
            assert r_replay.status_code == 401
            assert r_replay.json() == {"detail": "Could not validate credentials"}

            # Step 3c: INDEPENDENT 2ND POSTGRESQL CONNECTION (after 401 response, under FORCE RLS,
            #          NO BYPASSRLS, NO SUPERUSER — strictly `ordura_migrator` + `SET LOCAL ROLE
            #          ordura_definer_auth` + family-scoped gateway GUCs)
            verifier_eng = create_async_engine(alembic_url, poolclass=NullPool)
            try:
                async with verifier_eng.connect() as vconn:
                    await vconn.execute(text("SET LOCAL ROLE ordura_definer_auth"))
                    vrole = (
                        await vconn.execute(
                            text(
                                "SELECT current_user::text AS cu, rolsuper, rolbypassrls "
                                "FROM pg_catalog.pg_roles WHERE rolname = current_user"
                            )
                        )
                    ).mappings().one()
                    assert vrole["cu"] == "ordura_definer_auth"
                    assert vrole["rolsuper"] is False
                    assert vrole["rolbypassrls"] is False

                    # Verify concurrent-race family has <= 1 ACTIVE token
                    await vconn.execute(
                        text("SELECT pg_catalog.set_config('ordura.auth_gw_op', 'rotate', true)")
                    )
                    await vconn.execute(
                        text("SELECT pg_catalog.set_config('ordura.auth_gw_family_id', :f, true)"),
                        {"f": str(conc_fam)},
                    )
                    conc_active = int(
                        (
                            await vconn.execute(
                                text(
                                    "SELECT COUNT(*) FROM public.auth_refresh_tokens "
                                    "WHERE family_id = CAST(:f AS uuid) AND status = 'ACTIVE'"
                                ),
                                {"f": str(conc_fam)},
                            )
                        ).scalar_one()
                    )
                    assert conc_active <= 1

                    # Verify Commit-Before-401 family state durably committed in PostgreSQL!
                    await vconn.execute(
                        text("SELECT pg_catalog.set_config('ordura.auth_gw_family_id', :f, true)"),
                        {"f": str(reuse_fam)},
                    )
                    sess_row = (
                        await vconn.execute(
                            text(
                                "SELECT id, family_id, user_id, tenant_id, csrf_token_hash, "
                                "status, revoked_at, revoked_reason "
                                "FROM public.auth_sessions WHERE family_id = CAST(:f AS uuid)"
                            ),
                            {"f": str(reuse_fam)},
                        )
                    ).mappings().one()
                    assert sess_row["status"] == "REVOKED"
                    assert sess_row["revoked_reason"] == "TOKEN_REUSE_DETECTED"
                    assert sess_row["revoked_at"] is not None
                    assert sess_row["csrf_token_hash"] != reuse_csrf
                    assert len(sess_row["csrf_token_hash"]) == 64

                    tok_rows = (
                        await vconn.execute(
                            text(
                                "SELECT jti_hash, token_hash, status, consumed_at, revoked_at "
                                "FROM public.auth_refresh_tokens WHERE family_id = CAST(:f AS uuid)"
                            ),
                            {"f": str(reuse_fam)},
                        )
                    ).mappings().all()
                    assert len(tok_rows) == 2
                    assert sum(1 for t in tok_rows if t["status"] == "ACTIVE") == 0

                    h_jti_1 = hash_refresh_jti(reuse_jti_1, secret_key=settings.SECRET_KEY)
                    h_jti_2 = hash_refresh_jti(reuse_jti_2, secret_key=settings.SECRET_KEY)
                    by_jti = {t["jti_hash"]: t for t in tok_rows}
                    assert by_jti[h_jti_1]["status"] == "CONSUMED"
                    assert by_jti[h_jti_1]["consumed_at"] is not None
                    assert by_jti[h_jti_2]["status"] == "REVOKED"
                    assert by_jti[h_jti_2]["revoked_at"] is not None

                    # Zero raw secrets stored anywhere in DB rows
                    row_dump = repr(dict(sess_row)) + repr([dict(t) for t in tok_rows])
                    for raw_secret in (reuse_ref_1, reuse_ref_2, reuse_csrf, str(reuse_jti_1), str(reuse_jti_2)):
                        assert raw_secret not in row_dump

                    await vconn.execute(text("RESET ROLE"))
                    await vconn.rollback()
            finally:
                await verifier_eng.dispose()

            # Step 3d: Confirm rotated reuse_ref_2 is now ALSO rejected 401
            r_post_reuse = await client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Origin": ALLOWED_TEST_ORIGIN,
                    "X-CSRF-Token": reuse_csrf,
                    "Cookie": _build_cookie_header(refresh_token=reuse_ref_2, csrf_token=reuse_csrf),
                },
            )
            assert r_post_reuse.status_code == 401

            # Step 3e: Confirm TOKEN_REUSE_DETECTED audit log recorded under tenant RLS
            async with AsyncSessionLocal() as audit_sess:
                async with audit_sess.begin():
                    await set_tenant_context(audit_sess, tid_a)
                    audit_rows = (
                        await audit_sess.execute(
                            text(
                                "SELECT action, status, details::text FROM public.security_audit_logs "
                                "WHERE actor_id = :aid AND action = 'TOKEN_REUSE_DETECTED'"
                            ),
                            {"aid": str(admin_a_uid)},
                        )
                    ).fetchall()
                    assert len(audit_rows) >= 1
                    assert audit_rows[-1][1] == "FAILURE"
                    assert reuse_ref_1 not in audit_rows[-1][2]
                    assert reuse_csrf not in audit_rows[-1][2]

            # -----------------------------------------------------------------
            # Flow 4: Unified anti-enumeration 401 (inactive == wrong password == unknown email)
            # -----------------------------------------------------------------
            for bad_payload in (
                {"email": inactive_a_email, "password": pw_plain},
                {"email": admin_a_email, "password": "WrongPassword!999"},
                {"email": f"ghost-{tag}@nonexistent.example", "password": pw_plain},
            ):
                r_bad = await client.post("/api/v1/auth/login", json=bad_payload)
                assert r_bad.status_code == 401
                assert r_bad.json() == {"detail": "Invalid email or password"}
    finally:
        app.dependency_overrides.pop(get_refresh_replay_window, None)
        await _cleanup_slice2_auth_families_scoped(alembic_url, created_families)
