"""
ORDURA Security Core Services.

Provides:
1. Argon2id Password Hashing & Verification (sync + non-blocking `asyncio.to_thread` wrappers
   and constant-work dummy hash for login timing equalization).
2. PyJWT Access & Refresh Token Creation, Decoding & Validation (with explicit algorithm
   allowlist enforcement, refresh family/JTI claims, and strict token type checking).
3. Domain-separated HMAC-SHA256 cryptographic digest helpers for refresh tokens, JTIs,
   and session-bound CSRF tokens (ZERO raw token persistence).
4. Partner API Key Generation & HMAC-SHA256 Verification with External Cryptographic Pepper (ADR-003).
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import hashlib
import hmac
import secrets
from typing import Any, Dict, Optional, Tuple, Union
import uuid

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
import jwt
from jwt.exceptions import ExpiredSignatureError, PyJWTError

from backend.app.core.config import (
    Settings,
    settings,
    validate_jwt_algorithm,
)

# Argon2id hasher configured per OWASP recommendations
_hasher = PasswordHasher(
    time_cost=2,
    memory_cost=65536,  # 64 MiB
    parallelism=1,
    hash_len=32,
    type=Type.ID,
)

_REFRESH_TOKEN_HASH_DOMAIN = b"ordura-auth-refresh-token-v1:"
_REFRESH_JTI_HASH_DOMAIN = b"ordura-auth-refresh-jti-v1:"
_CSRF_TOKEN_HASH_DOMAIN = b"ordura-auth-csrf-token-v1:"


# =============================================================================
# 1. Argon2id Password Hashing (Sync + Async Non-Blocking + Dummy Timing Hash)
# =============================================================================

def hash_password(plain_password: str) -> str:
    """Hashes a plaintext password using Argon2id."""
    return _hasher.hash(plain_password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verifies a plaintext password against an Argon2id hash."""
    try:
        return _hasher.verify(hashed_password, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


# Each Argon2id run takes 64 MiB. Two at a time keeps a burst of sign-ins inside a 512 MB server; others queue.
_password_threads = ThreadPoolExecutor(max_workers=2, thread_name_prefix="argon2")


async def hash_password_async(plain_password: str) -> str:
    """Runs CPU/memory-intensive Argon2id hashing off the asyncio event loop."""
    return await asyncio.get_running_loop().run_in_executor(_password_threads, hash_password, plain_password)


async def verify_password_async(plain_password: str, hashed_password: str) -> bool:
    """Runs CPU/memory-intensive Argon2id verification off the asyncio event loop."""
    return await asyncio.get_running_loop().run_in_executor(
        _password_threads, verify_password, plain_password, hashed_password
    )


@lru_cache(maxsize=1)
def get_dummy_password_hash() -> str:
    """
    Returns a cached valid Argon2id hash generated with identical cost parameters.

    Used on unknown-email login attempts so Argon2id executes constant work and
    reduces timing side channels that could enumerate account existence.
    """
    return hash_password("ordura-dummy-timing-equalization-sentinel-v1")


# =============================================================================
# 2. PyJWT Token Management (Explicit Algorithm Allowlist Enforced)
# =============================================================================

def password_stamp(password_hash: str) -> str:
    """Opaque credential version, invalidated by any password rehash."""
    return _domain_hmac_sha256(b"ordura-password-v1:", password_hash)


def stamp_matches(stamp: object, password_hash: str) -> bool:
    if stamp is None:
        return settings.ENVIRONMENT != "production"
    return isinstance(stamp, str) and constant_time_equals(stamp, password_stamp(password_hash))


def create_access_token(
    subject: Union[str, uuid.UUID],
    tenant_id: Optional[Union[str, uuid.UUID]],
    role: str,
    email: str,
    expires_delta: Optional[timedelta] = None,
    *,
    credential_version: Optional[str] = None,
    settings_obj: Optional[Settings] = None,
) -> str:
    """Generates a signed short-lived JWT access token for authenticated API sessions."""
    cfg = settings_obj if settings_obj is not None else settings
    algorithm = validate_jwt_algorithm(cfg.JWT_ALGORITHM)

    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=cfg.ACCESS_TOKEN_EXPIRE_MINUTES))

    payload: Dict[str, Any] = {
        "jti": str(uuid.uuid4()),
        "sub": str(subject),
        "tenant_id": str(tenant_id) if tenant_id is not None else None,
        "role": role,
        "email": email.strip().lower(),
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }

    if credential_version is not None:
        payload["cv"] = credential_version
    return jwt.encode(payload, cfg.JWT_SECRET_KEY, algorithm=algorithm)


def create_refresh_token(
    subject: Union[str, uuid.UUID],
    tenant_id: Optional[Union[str, uuid.UUID]],
    role: str,
    email: str,
    expires_delta: Optional[timedelta] = None,
    *,
    credential_version: Optional[str] = None,
    family_id: Optional[Union[str, uuid.UUID]] = None,
    jti: Optional[Union[str, uuid.UUID]] = None,
    settings_obj: Optional[Settings] = None,
) -> str:
    """
    Generates a signed JWT refresh token bound to a session family (`fam`) and unique `jti`.
    Transported strictly via `HttpOnly` Cookie — NEVER returned in JSON responses.
    """
    cfg = settings_obj if settings_obj is not None else settings
    algorithm = validate_jwt_algorithm(cfg.JWT_ALGORITHM)

    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(days=cfg.REFRESH_TOKEN_EXPIRE_DAYS))
    token_jti = str(jti) if jti is not None else str(uuid.uuid4())
    token_family = str(family_id) if family_id is not None else str(uuid.uuid4())

    payload: Dict[str, Any] = {
        "jti": token_jti,
        "fam": token_family,
        "sub": str(subject),
        "tenant_id": str(tenant_id) if tenant_id is not None else None,
        "role": role,
        "email": email.strip().lower(),
        "type": "refresh",
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }

    if credential_version is not None:
        payload["cv"] = credential_version
    return jwt.encode(payload, cfg.JWT_SECRET_KEY, algorithm=algorithm)


def decode_token(
    token: str,
    expected_type: Optional[str] = None,
    *,
    settings_obj: Optional[Settings] = None,
    verify_exp: bool = True,
) -> Dict[str, Any]:
    """
    Decodes and validates a JWT token signature, explicit allowlisted algorithm,
    and expiration. Optionally enforces matching the 'type' claim ('access' vs 'refresh').
    """
    if not isinstance(token, str) or not token.strip():
        raise ValueError("Invalid token")

    cfg = settings_obj if settings_obj is not None else settings
    algorithm = validate_jwt_algorithm(cfg.JWT_ALGORITHM)

    try:
        header = jwt.get_unverified_header(token)
        header_alg = header.get("alg")
        if not isinstance(header_alg, str) or header_alg != algorithm:
            raise ValueError("Invalid token")
        payload = jwt.decode(
            token,
            cfg.JWT_SECRET_KEY,
            algorithms=[algorithm],
            options={"verify_exp": verify_exp, "require": ["sub", "type", "iat", "exp"]},
        )
    except ExpiredSignatureError as exc:
        raise ValueError("Token has expired") from exc
    except PyJWTError as exc:
        raise ValueError("Invalid token") from exc

    if expected_type is not None:
        token_type = payload.get("type")
        if token_type != expected_type:
            raise ValueError(
                f"Invalid token type: expected '{expected_type}', got '{token_type}'"
            )

    return payload


# =============================================================================
# 3. Cryptographic Hashing for Refresh Tokens, JTIs & Session-Bound CSRF Tokens
# =============================================================================

def _domain_hmac_sha256(
    domain_prefix: bytes,
    raw_value: str,
    *,
    secret_key: Optional[str] = None,
) -> str:
    key = (secret_key if secret_key is not None else settings.SECRET_KEY).encode("utf-8")
    return hmac.new(
        key,
        domain_prefix + raw_value.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def hash_refresh_token(raw_refresh_token: str, *, secret_key: Optional[str] = None) -> str:
    """Computes a 64-hex domain-separated HMAC-SHA256 digest for a refresh token (never store raw)."""
    return _domain_hmac_sha256(_REFRESH_TOKEN_HASH_DOMAIN, raw_refresh_token, secret_key=secret_key)


def hash_refresh_jti(jti: Union[str, uuid.UUID], *, secret_key: Optional[str] = None) -> str:
    """Computes a 64-hex domain-separated HMAC-SHA256 digest for a refresh token JTI."""
    return _domain_hmac_sha256(_REFRESH_JTI_HASH_DOMAIN, str(jti), secret_key=secret_key)


def generate_csrf_token() -> str:
    """Generates a 256-bit CSPRNG URL-safe CSRF token bound to a server-side session."""
    return secrets.token_urlsafe(32)


def hash_csrf_token(raw_csrf_token: str, *, secret_key: Optional[str] = None) -> str:
    """Computes a 64-hex domain-separated HMAC-SHA256 digest for a session-bound CSRF token."""
    return _domain_hmac_sha256(_CSRF_TOKEN_HASH_DOMAIN, raw_csrf_token, secret_key=secret_key)


def constant_time_equals(a: str, b: str) -> bool:
    """Compares two strings in constant time."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


# =============================================================================
# 4. Partner API Key & External Pepper Security (ADR-003)
# =============================================================================

def generate_partner_api_key(environment: str = "live") -> Tuple[str, str, str]:
    """
    Generates a high-entropy Partner API key with a structured prefix.
    Returns:
        tuple (full_key, key_prefix, secret_part)
        where key_prefix <= 16 characters (matches partner_api_credentials.key_prefix VARCHAR(16))
    """
    env_code = "live" if environment == "live" else "test"
    # Format: ord_<env>_<6-hex> e.g. ord_live_a1b2c3 (15 chars <= 16 chars)
    prefix_random = secrets.token_hex(3)
    key_prefix = f"ord_{env_code}_{prefix_random}"
    if len(key_prefix) > 16:
        raise ValueError(f"key_prefix '{key_prefix}' exceeds 16 chars column limit")

    # 32 bytes of secure random entropy (43 URL-safe chars)
    secret_part = secrets.token_urlsafe(32)
    full_key = f"{key_prefix}.{secret_part}"

    return full_key, key_prefix, secret_part


def hash_partner_secret(secret: str, pepper: str) -> str:
    """
    Computes HMAC-SHA256 hex digest of the partner secret using external Pepper.
    """
    return hmac.new(
        pepper.encode("utf-8"),
        secret.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_partner_secret(secret: str, hashed_secret: str, pepper: str) -> bool:
    """
    Verifies a partner secret against its HMAC-SHA256 hash using constant-time comparison.
    """
    computed = hash_partner_secret(secret, pepper)
    return hmac.compare_digest(computed, hashed_secret)
