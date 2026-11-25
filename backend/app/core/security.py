"""
ORDURA Security Core Services.

Provides:
1. Argon2id Password Hashing & Verification (phase1_schema_spec.md).
2. PyJWT Access & Refresh Token Creation, Decoding & Validation (with strict token type checking).
3. Partner API Key Generation & HMAC-SHA256 Verification with External Cryptographic Pepper (ADR-003).
"""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
from typing import Any, Dict, Optional, Tuple, Union
import uuid

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
import jwt
from jwt.exceptions import ExpiredSignatureError, InvalidTokenError, PyJWTError

from backend.app.core.config import settings

# Argon2id hasher configured per OWASP recommendations
_hasher = PasswordHasher(
    time_cost=2,
    memory_cost=65536,  # 64 MiB
    parallelism=1,
    hash_len=32,
    type=Type.ID,
)


# =============================================================================
# 1. Argon2id Password Hashing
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


# =============================================================================
# 2. PyJWT Token Management
# =============================================================================

def create_access_token(
    subject: Union[str, uuid.UUID],
    tenant_id: Optional[Union[str, uuid.UUID]],
    role: str,
    email: str,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Generates a signed JWT access token for authenticated API sessions."""
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))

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

    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(
    subject: Union[str, uuid.UUID],
    tenant_id: Optional[Union[str, uuid.UUID]],
    role: str,
    email: str,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Generates a long-lived signed JWT refresh token for session renewals."""
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS))

    payload: Dict[str, Any] = {
        "jti": str(uuid.uuid4()),
        "sub": str(subject),
        "tenant_id": str(tenant_id) if tenant_id is not None else None,
        "role": role,
        "email": email.strip().lower(),
        "type": "refresh",
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }

    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str, expected_type: Optional[str] = None) -> Dict[str, Any]:
    """
    Decodes and validates a JWT token signature and expiration.
    Optionally enforces matching the 'type' claim ('access' vs 'refresh').
    """
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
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
# 3. Partner API Key & External Pepper Security (ADR-003)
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
    assert len(key_prefix) <= 16, f"key_prefix '{key_prefix}' exceeds 16 chars column limit"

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
