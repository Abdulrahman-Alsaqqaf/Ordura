"""
ORDURA Intake Service — Pre-Auth, Readiness Gate, Rate Limiter, T1/T1r & Scoped Receipts
(Phase 2 — Slice 3).

Architectural Boundaries (`UD-P2-02`, `UD-P2-03`, `UD-P2-05`, `Pipeline A9 / T1 / T1r / IDM-5`):
- Strictly isolated from `backend.app.adapters`, `backend.app.workers`, and Order Management.
- Never invokes partner adapters, never interprets partner business semantics, and never
  replaces PostgreSQL's durable queue (`processing_jobs`) with in-memory background tasks.
- Never executes `SET ROLE` or `SET LOCAL ROLE`. All database access runs directly under
  the least-privilege `ordura_app` role with transaction-local `SET LOCAL` RLS context.
- Process-local rate limiting (`ProcessLocalRateLimiter`) is explicitly documented as a
  Single-Process MVP control (not a distributed multi-process limiter).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime
import hashlib
import hmac
import json
import math
import re
import threading
import time
from typing import Any, Callable, Mapping, Optional, Sequence, Tuple
import uuid

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, settings as default_settings
from backend.app.core.database import AsyncSessionLocal
from backend.app.core.exceptions import (
    ConfigurationError,
    IntakeAuthError,
    RateLimitExceededError,
    SourceConfigNotReadyError,
    TransientProcessingError,
)
from backend.app.core.rls import set_tenant_context, switch_to_app_role

# =============================================================================
# 1. Protocol Constants, Header Allowlists & Validation Bounds
# =============================================================================

DEV_AUTH_PROTOCOL_VERSION: str = "ORDURA-DEV-AUTH-v1"
IDM5_FINGERPRINT_VERSION: str = "ORDURA-IDM5-FINGERPRINT-v1"

HEADER_DEV_SENDER: str = "x-ordura-dev-sender"
HEADER_PROD_KEY_ID: str = "x-ordura-key-id"
HEADER_TIMESTAMP: str = "x-ordura-timestamp"
HEADER_DELIVERY_ID: str = "x-ordura-delivery-id"
HEADER_SIGNATURE: str = "x-ordura-signature"

REQUIRED_AUTH_HEADERS: frozenset[str] = frozenset(
    {
        HEADER_DEV_SENDER,
        HEADER_PROD_KEY_ID,
        HEADER_TIMESTAMP,
        HEADER_DELIVERY_ID,
        HEADER_SIGNATURE,
    }
)

# Explicit Allowlist for `raw_events.filtered_headers` (Section 3)
ALLOWED_FILTERED_HEADERS: frozenset[str] = frozenset(
    {
        "content-type",
        "content-length",
        "user-agent",
        "x-request-id",
        "x-ordura-delivery-id",
        "x-ordura-timestamp",
    }
)

# Security-critical headers whose duplication MUST fail closed (Section 2 & 3)
SECURITY_CRITICAL_HEADERS: frozenset[str] = frozenset(
    {
        HEADER_DEV_SENDER,
        HEADER_PROD_KEY_ID,
        HEADER_TIMESTAMP,
        HEADER_DELIVERY_ID,
        HEADER_SIGNATURE,
        "content-type",
        "content-length",
        "authorization",
        "cookie",
        "set-cookie",
        "proxy-authorization",
        "x-api-key",
    }
)

# Defense-in-depth substrings never allowed in `filtered_headers` keys
_FORBIDDEN_FILTERED_KEY_FRAGMENTS: tuple[str, ...] = (
    "signature",
    "dev-sender",
    "authorization",
    "cookie",
    "secret",
    "token",
    "api-key",
    "password",
)

MAX_HEADER_NAME_LENGTH: int = 128
MAX_HEADER_VALUE_LENGTH: int = 1024
MAX_DELIVERY_ID_LENGTH: int = 128
MAX_SENDER_ID_LENGTH: int = 100
MAX_SOURCE_CODE_LENGTH: int = 50

_LOWER_HEX_64_RE = re.compile(r"^[0-9a-f]{64}$")
_STRICT_INT_TS_RE = re.compile(r"^[0-9]{1,15}$")
_SOURCE_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,49}$")


# =============================================================================
# 2. Domain Data Structures & Response Schemas
# =============================================================================


class UnsupportedMediaTypeError(Exception):
    """Raised when `Content-Type` is not `application/json` (HTTP 415)."""

    def __init__(self, message: str = "Content-Type must be application/json.") -> None:
        self.reason_code = "UNSUPPORTED_MEDIA_TYPE"
        super().__init__(message)


class PayloadTooLargeError(Exception):
    """Raised when actual received request bytes exceed `INTAKE_MAX_PAYLOAD_BYTES` (HTTP 413)."""

    def __init__(self, max_bytes: int) -> None:
        self.reason_code = "PAYLOAD_TOO_LARGE"
        self.max_bytes = max_bytes
        super().__init__(f"Payload exceeds maximum allowed size of {max_bytes} bytes.")


class NonEmptyGetBodyError(Exception):
    """Raised when a GET receipt request carries any actual body bytes (HTTP 400)."""

    def __init__(self, message: str = "GET receipt requests must have an empty body.") -> None:
        self.reason_code = "GET_BODY_NOT_ALLOWED"
        super().__init__(message)


@dataclass(frozen=True)
class SenderBinding:
    """
    Trusted server-side integration binding with redacted key material.
    """

    sender_id: str
    tenant_id: uuid.UUID
    integration_id: uuid.UUID
    source_code: str
    dev_secret: str

    def __repr__(self) -> str:
        return (
            f"SenderBinding(sender_id={self.sender_id!r}, "
            f"tenant_id={str(self.tenant_id)!r}, "
            f"integration_id={str(self.integration_id)!r}, "
            f"source_code={self.source_code!r}, dev_secret='***REDACTED***')"
        )


DevMockSenderBinding = SenderBinding


@dataclass(frozen=True)
class VerifiedSenderIdentity:
    """Verified sender identity resolved after Pre-Auth HMAC + read-only DB check."""

    sender_id: str
    tenant_id: uuid.UUID
    integration_id: uuid.UUID
    source_id: uuid.UUID
    source_code: str
    delivery_id: str
    filtered_headers: Mapping[str, str]


@dataclass(frozen=True)
class IntakeIngestResult:
    """Structured result of `POST /api/v1/ingest/{source_code}` (T1 or T1r)."""

    http_status: int
    raw_event_id: uuid.UUID
    status: str
    reason_code: Optional[str] = None
    is_duplicate: bool = False

    def to_response_body(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "raw_event_id": str(self.raw_event_id),
            "status": self.status,
        }
        if self.reason_code is not None:
            body["reason_code"] = self.reason_code
        return body


class ReceiptResponse(BaseModel):
    """
    Strictly scoped receipt response for `GET /api/v1/ingest/events/{raw_event_id}`.

    Contains ONLY the 8 approved metadata & counter fields (`§13.1`).
    NEVER exposes `raw_payload`, `filtered_headers`, signatures, credentials, or DB metadata.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    raw_event_id: uuid.UUID
    derived_state: str
    final_reason: Optional[str]
    succeeded_jobs_count: int
    rejected_jobs_count: int
    cancelled_jobs_count: int
    received_at: datetime
    updated_at: datetime


# =============================================================================
# 3. Unambiguous Length-Prefixed Canonical Encoding, HMAC & IDM-5 Fingerprint
# =============================================================================


def encode_length_prefixed_parts(parts: Sequence[bytes]) -> bytes:
    """
    Deterministic, unambiguous length-prefixed framing for binary-safe signing and hashing.

    Each part is encoded as `<byte_length_ascii>:<raw_bytes>\\n`.
    Because every component carries its exact byte length prefix, field boundaries can never
    collide even when values contain newlines, colons, UTF-8 sequences, or arbitrary bytes.
    """
    chunks: list[bytes] = []
    for part in parts:
        if not isinstance(part, (bytes, bytearray)):
            raise TypeError(f"Expected bytes component, got {type(part).__name__}.")
        raw = bytes(part)
        chunks.append(f"{len(raw)}:".encode("ascii"))
        chunks.append(raw)
        chunks.append(b"\n")
    return b"".join(chunks)


def build_dev_auth_signing_input(
    *,
    sender_id: str,
    method: str,
    request_target: str,
    timestamp: int,
    delivery_id: str,
    raw_body: bytes,
) -> bytes:
    """
    Constructs the canonical byte sequence signed under `ORDURA-DEV-AUTH-v1`.

    Binds:
    1. Protocol version (`ORDURA-DEV-AUTH-v1`)
    2. Sender ID
    3. Uppercase HTTP method (`POST` / `GET`)
    4. Exact request target (path, plus `?query` if present)
    5. Integer Unix timestamp (seconds)
    6. Delivery ID
    7. Exact raw request body bytes (`b""` for GET)
    """
    return encode_length_prefixed_parts(
        (
            DEV_AUTH_PROTOCOL_VERSION.encode("ascii"),
            sender_id.encode("utf-8"),
            method.strip().upper().encode("ascii"),
            request_target.encode("utf-8"),
            str(timestamp).encode("ascii"),
            delivery_id.encode("utf-8"),
            raw_body,
        )
    )


def compute_dev_auth_signature(
    *,
    dev_secret: str,
    sender_id: str,
    method: str,
    request_target: str,
    timestamp: int,
    delivery_id: str,
    raw_body: bytes,
) -> str:
    """
    Computes lowercase 64-hex HMAC-SHA256 signature under `ORDURA-DEV-AUTH-v1`.
    Shared as the single source of truth by the Intake server and Mock Partner A/B senders.
    """
    if not isinstance(dev_secret, str) or not dev_secret:
        raise ValueError("dev_secret must be a non-empty string.")
    canonical_input = build_dev_auth_signing_input(
        sender_id=sender_id,
        method=method,
        request_target=request_target,
        timestamp=timestamp,
        delivery_id=delivery_id,
        raw_body=raw_body,
    )
    return hmac.new(
        dev_secret.encode("utf-8"),
        canonical_input,
        hashlib.sha256,
    ).hexdigest()


def compute_signature_fingerprint(
    *,
    tenant_id: uuid.UUID,
    integration_id: uuid.UUID,
    source_id: uuid.UUID,
    delivery_id: str,
    raw_body: bytes,
) -> str:
    """
    Computes the deterministic 64-hex SHA-256 IDM-5 `signature_fingerprint` for POST intake.

    Strictly separated from HMAC authentication:
    - Binds `(tenant_id, integration_id, source_id, delivery_id, raw_body)`.
    - Deliberately EXCLUDES request timestamp, HMAC signature, and random values so a retry
      of the exact same delivery with a fresh timestamp & valid HMAC yields the exact same
      fingerprint while modified body bytes always yield a distinct fingerprint.
    """
    canonical_input = encode_length_prefixed_parts(
        (
            IDM5_FINGERPRINT_VERSION.encode("ascii"),
            str(tenant_id).encode("ascii"),
            str(integration_id).encode("ascii"),
            str(source_id).encode("ascii"),
            delivery_id.encode("utf-8"),
            raw_body,
        )
    )
    return hashlib.sha256(canonical_input).hexdigest()


# =============================================================================
# 4. Header Normalization, Duplicate Rejection & Explicit Allowlist Filtering
# =============================================================================


def parse_and_filter_request_headers(
    raw_headers: Sequence[Tuple[Any, Any]],
) -> tuple[dict[str, str], dict[str, str]]:
    """
    Parses raw HTTP header pairs `(name, value)` with fail-closed security rules:
    1. Decodes/normalizes header names to lowercase and enforces length/control-char bounds.
    2. Rejects ANY duplicate security-critical header (`SECURITY_CRITICAL_HEADERS`).
    3. Extracts `auth_headers` (the 4 `X-Ordura-*` authentication headers).
    4. Builds `filtered_headers` strictly via `ALLOWED_FILTERED_HEADERS` Allowlist only
       (NEVER persists `x-ordura-signature`, `x-ordura-dev-sender`, `authorization`,
       `cookie`, `set-cookie`, or any unapproved header).
    """
    seen_counts: dict[str, int] = {}
    normalized_all: dict[str, str] = {}

    for raw_name, raw_val in raw_headers:
        try:
            name_str = (
                raw_name.decode("latin-1")
                if isinstance(raw_name, (bytes, bytearray))
                else str(raw_name)
            )
            val_str = (
                raw_val.decode("latin-1")
                if isinstance(raw_val, (bytes, bytearray))
                else str(raw_val)
            )
        except Exception as exc:
            raise IntakeAuthError("Malformed HTTP header encoding.") from exc

        if "\x00" in name_str or "\r" in name_str or "\n" in name_str:
            raise IntakeAuthError("Invalid control character in HTTP header name.")
        if "\x00" in val_str or "\r" in val_str or "\n" in val_str:
            raise IntakeAuthError("Invalid control character in HTTP header value.")

        lower_name = name_str.strip().lower()
        if not lower_name or len(lower_name) > MAX_HEADER_NAME_LENGTH:
            raise IntakeAuthError("Invalid HTTP header name length.")

        trimmed_val = val_str.strip()
        if len(trimmed_val) > MAX_HEADER_VALUE_LENGTH:
            if lower_name in SECURITY_CRITICAL_HEADERS or lower_name in ALLOWED_FILTERED_HEADERS:
                raise IntakeAuthError("HTTP header value exceeds maximum allowed length.")
            # Unapproved oversized headers are ignored (never persisted)
            continue

        seen_counts[lower_name] = seen_counts.get(lower_name, 0) + 1
        if lower_name in SECURITY_CRITICAL_HEADERS and seen_counts[lower_name] > 1:
            raise IntakeAuthError("Ambiguous duplicate security-critical HTTP header.")

        # For non-security allowlisted headers (e.g. repeated user-agent), keep first deterministically
        if lower_name not in normalized_all:
            normalized_all[lower_name] = trimmed_val

    auth_headers: dict[str, str] = {}
    for h_name in REQUIRED_AUTH_HEADERS:
        val = normalized_all.get(h_name)
        if val is not None:
            auth_headers[h_name] = val

    filtered_headers: dict[str, str] = {}
    for h_name in sorted(ALLOWED_FILTERED_HEADERS):
        if any(frag in h_name for frag in _FORBIDDEN_FILTERED_KEY_FRAGMENTS):
            continue
        if h_name in normalized_all and normalized_all[h_name] != "":
            filtered_headers[h_name] = normalized_all[h_name]

    return auth_headers, filtered_headers


def validate_json_content_type(content_type_header: Optional[str]) -> None:
    """Validates `Content-Type` media type is strictly `application/json` (else HTTP 415)."""
    if not content_type_header or not isinstance(content_type_header, str):
        raise UnsupportedMediaTypeError("Missing Content-Type header; expected application/json.")
    media_type = content_type_header.split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise UnsupportedMediaTypeError(
            f"Unsupported Content-Type '{media_type}'; expected application/json."
        )


# =============================================================================
# 5. Strict UTF-8, Incremental JSON Depth Scanner & Syntax Validator
# =============================================================================


def _reject_non_finite_json_constant(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant '{token}' is rejected.")


def check_json_nesting_depth(decoded_text: str, *, max_depth: int = 64) -> bool:
    """
    Incremental single-pass JSON container depth scanner.

    Checks `{` / `[` nesting depth WITHOUT building a nested Python AST first,
    preventing stack exhaustion / `RecursionError` on hostile deeply nested inputs.
    Ignores brackets inside JSON string literals (respecting `\\` escapes).
    Returns `True` iff nesting depth never exceeds `max_depth` and stays balanced (`>= 0`).
    """
    if max_depth < 1:
        return False

    depth = 0
    in_string = False
    escaped = False

    for ch in decoded_text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue

        if ch == '"':
            in_string = True
        elif ch == "{" or ch == "[":
            depth += 1
            if depth > max_depth:
                return False
        elif ch == "}" or ch == "]":
            depth -= 1
            if depth < 0:
                return False

    return not in_string and depth == 0


def validate_raw_json_payload(
    raw_bytes: bytes,
    *,
    max_depth: int = 64,
) -> tuple[bool, Optional[str]]:
    """
    Validates raw webhook bytes syntactically ONLY (no adapter invocation, no business semantics):
    1. Strict UTF-8 decoding.
    2. Incremental nesting depth check (`<= max_depth`, default 64; 65 rejected).
    3. Strict RFC-8259 JSON syntax validation (rejecting `NaN`, `Infinity`, `-Infinity`).

    Returns `(True, None)` for `T1` or `(False, 'MALFORMED_JSON')` for `T1r`.
    """
    if not isinstance(raw_bytes, (bytes, bytearray)) or len(raw_bytes) == 0:
        return False, "MALFORMED_JSON"

    try:
        decoded_text = bytes(raw_bytes).decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return False, "MALFORMED_JSON"

    if not decoded_text.strip():
        return False, "MALFORMED_JSON"

    if not check_json_nesting_depth(decoded_text, max_depth=max_depth):
        return False, "MALFORMED_JSON"

    try:
        json.loads(decoded_text, parse_constant=_reject_non_finite_json_constant)
    except (ValueError, TypeError, RecursionError):
        return False, "MALFORMED_JSON"

    return True, None


# =============================================================================
# 6. Dev-Only Credential Loader & HMAC Authenticator (`UD-P2-02`)
# =============================================================================


def load_dev_mock_credentials(settings_obj: Settings) -> dict[str, DevMockSenderBinding]:
    """
    Loads trusted dev-only mock partner credentials from `DEV_MOCK_PARTNER_CREDENTIALS_JSON`.

    Fail-Closed Guarantees:
    - Calls `settings_obj.is_dev_mock_partner_auth_enabled()`, which enforces
      `Production Fail-Closed` (`ConfigurationError` in `production` if configured)
      and rejects disabled mock auth.
    - Rejects malformed JSON, missing fields, invalid UUIDs, invalid `source_code`,
      or empty `dev_secret` without echoing secret values in error messages.
    """
    try:
        enabled = settings_obj.is_dev_mock_partner_auth_enabled()
    except ConfigurationError as exc:
        raise IntakeAuthError("Mock partner authentication is prohibited in this environment.") from exc

    if not enabled:
        raise IntakeAuthError("Mock partner authentication is disabled.")

    raw_json = (settings_obj.DEV_MOCK_PARTNER_CREDENTIALS_JSON or "").strip()
    if not raw_json:
        raise IntakeAuthError("Mock partner credentials are not configured.")

    try:
        parsed = json.loads(raw_json)
    except (ValueError, TypeError) as exc:
        raise IntakeAuthError("Mock partner credentials configuration is invalid.") from exc

    bindings: dict[str, DevMockSenderBinding] = {}

    if isinstance(parsed, dict):
        items_iter: Sequence[tuple[str, Any]] = list(parsed.items())
    elif isinstance(parsed, list):
        items_iter = []
        for entry in parsed:
            if not isinstance(entry, dict) or not isinstance(entry.get("sender_id"), str):
                raise IntakeAuthError("Mock partner credentials list entry is invalid.")
            sid = entry["sender_id"].strip()
            if sid in {k for k, _ in items_iter}:
                raise IntakeAuthError("Duplicate sender_id in mock partner credentials.")
            items_iter.append((sid, entry))
    else:
        raise IntakeAuthError("Mock partner credentials must be a JSON object or array.")

    for raw_sender_id, cfg in items_iter:
        if not isinstance(raw_sender_id, str) or not isinstance(cfg, dict):
            raise IntakeAuthError("Invalid sender credential entry.")
        sender_id = raw_sender_id.strip()
        if not sender_id or len(sender_id) > MAX_SENDER_ID_LENGTH:
            raise IntakeAuthError("Invalid sender_id in mock credentials.")

        try:
            tenant_id = uuid.UUID(str(cfg["tenant_id"]).strip())
            integration_id = uuid.UUID(str(cfg["integration_id"]).strip())
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            raise IntakeAuthError("Invalid tenant_id or integration_id in mock credentials.") from exc

        raw_source_code = cfg.get("source_code")
        if not isinstance(raw_source_code, str):
            raise IntakeAuthError("Invalid source_code in mock credentials.")
        source_code = raw_source_code.strip()
        if not _SOURCE_CODE_RE.match(source_code):
            raise IntakeAuthError("Invalid source_code format in mock credentials.")

        dev_secret = cfg.get("dev_secret")
        if not isinstance(dev_secret, str) or not dev_secret.strip():
            raise IntakeAuthError("Missing or empty dev_secret in mock credentials.")

        bindings[sender_id] = DevMockSenderBinding(
            sender_id=sender_id,
            tenant_id=tenant_id,
            integration_id=integration_id,
            source_code=source_code,
            dev_secret=dev_secret,
        )

    if not bindings:
        raise IntakeAuthError("No mock partner credentials configured.")
    return bindings


def verify_dev_mock_request(
    *,
    settings_obj: Settings,
    method: str,
    request_target: str,
    raw_headers: Sequence[Tuple[Any, Any]],
    raw_body: bytes,
    expected_source_code: Optional[str] = None,
    now_epoch_fn: Callable[[], float] = time.time,
) -> tuple[DevMockSenderBinding, str, dict[str, str]]:
    """
    Verifies a signed dev-only mock partner HTTP request (`POST` or `GET`) fail-closed:
    1. Checks environment & Production Fail-Closed guard + loads trusted bindings.
    2. Parses & filters headers, rejecting duplicate/malformed security-critical headers.
    3. Validates required 4 headers (`X-Ordura-Dev-Sender`, `X-Ordura-Timestamp`,
       `X-Ordura-Delivery-Id`, `X-Ordura-Signature`).
    4. Validates timestamp within `±INTAKE_TIMESTAMP_SKEW_WINDOW_SECONDS` (300s).
    5. Validates `binding.source_code == expected_source_code` when `expected_source_code`
       is supplied (POST `/api/v1/ingest/{source_code}`).
    6. Verifies lowercase 64-hex HMAC-SHA256 using `hmac.compare_digest`.

    Returns `(trusted_binding, delivery_id, filtered_headers)`.
    Never leaks secrets, signatures, or internal failure details in raised exceptions.
    """
    bindings = load_dev_mock_credentials(settings_obj)
    auth_headers, filtered_headers = parse_and_filter_request_headers(raw_headers)

    sender_id = auth_headers.get(HEADER_DEV_SENDER, "").strip()
    ts_raw = auth_headers.get(HEADER_TIMESTAMP, "").strip()
    delivery_id = auth_headers.get(HEADER_DELIVERY_ID, "").strip()
    signature_provided = auth_headers.get(HEADER_SIGNATURE, "").strip()

    if not sender_id or not ts_raw or not delivery_id or not signature_provided:
        raise IntakeAuthError("Missing required authentication headers.")

    if len(sender_id) > MAX_SENDER_ID_LENGTH or len(delivery_id) > MAX_DELIVERY_ID_LENGTH:
        raise IntakeAuthError("Authentication header value exceeds allowed length.")

    if not _STRICT_INT_TS_RE.match(ts_raw):
        raise IntakeAuthError("Malformed authentication timestamp.")
    ts_int = int(ts_raw)

    if not _LOWER_HEX_64_RE.match(signature_provided):
        raise IntakeAuthError("Malformed authentication signature.")

    now_epoch = now_epoch_fn()
    max_skew = settings_obj.INTAKE_TIMESTAMP_SKEW_WINDOW_SECONDS
    if abs(now_epoch - ts_int) > max_skew:
        raise IntakeAuthError("Authentication timestamp outside permitted window.")

    binding = bindings.get(sender_id)
    if binding is None:
        raise IntakeAuthError("Authentication failed.")

    if expected_source_code is not None:
        normalized_path_source = expected_source_code.strip()
        if not normalized_path_source or binding.source_code != normalized_path_source:
            raise IntakeAuthError("Authentication failed.")

    expected_signature = compute_dev_auth_signature(
        dev_secret=binding.dev_secret,
        sender_id=binding.sender_id,
        method=method,
        request_target=request_target,
        timestamp=ts_int,
        delivery_id=delivery_id,
        raw_body=raw_body,
    )
    if not hmac.compare_digest(signature_provided, expected_signature):
        raise IntakeAuthError("Authentication failed.")

    return binding, delivery_id, filtered_headers


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("Duplicate webhook configuration field.")
        result[name] = value
    return result


def verify_production_request(
    *,
    settings_obj: Settings,
    method: str,
    request_target: str,
    raw_headers: Sequence[Tuple[Any, Any]],
    raw_body: bytes,
    expected_source_code: Optional[str],
    now_epoch_fn: Callable[[], float] = time.time,
) -> tuple[SenderBinding, str, dict[str, str]]:
    """Verify ORDURA-WEBHOOK-v1 before performing any SQL."""
    if settings_obj.ENVIRONMENT != "production" or settings_obj.ALLOW_DEV_MOCK_PARTNER_AUTH:
        raise IntakeAuthError("Authentication failed.")
    headers, filtered = parse_and_filter_request_headers(raw_headers)
    key_id = headers.get(HEADER_PROD_KEY_ID, "")
    timestamp = headers.get(HEADER_TIMESTAMP, "")
    delivery_id = headers.get(HEADER_DELIVERY_ID, "")
    signature = headers.get(HEADER_SIGNATURE, "")
    if (
        (method != "POST" and method != "GET")
        or (method == "POST" and expected_source_code is None)
        or (method == "GET" and (expected_source_code is not None or raw_body))
        or HEADER_DEV_SENDER in headers
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", key_id)
        or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", delivery_id)
        or not re.fullmatch(r"[1-9][0-9]{0,14}", timestamp)
        or not _LOWER_HEX_64_RE.fullmatch(signature)
        or abs(now_epoch_fn() - int(timestamp)) > settings_obj.INTAKE_TIMESTAMP_SKEW_WINDOW_SECONDS
    ):
        raise IntakeAuthError("Authentication failed.")

    try:
        keys = json.loads(settings_obj.INTAKE_PRODUCTION_KEYS_JSON, object_pairs_hook=_unique_json_object)
        entry = keys[key_id]
        secret = entry["secret"]
        tenant_id = uuid.UUID(entry["tenant_id"])
        integration_id = uuid.UUID(entry["integration_id"])
        source_code = entry["source_code"]
        if (
            not isinstance(secret, str)
            or not re.fullmatch(r"[a-f0-9]{64}", secret)
            or (expected_source_code is not None and source_code != expected_source_code)
            or not _SOURCE_CODE_RE.fullmatch(source_code)
            or any(other_id != key_id and other["secret"] == secret for other_id, other in keys.items())
        ):
            raise ValueError("Invalid webhook binding.")
    except (ValueError, KeyError, TypeError, AttributeError):
        raise IntakeAuthError("Authentication failed.") from None

    signing_input = encode_length_prefixed_parts((
        b"ORDURA-WEBHOOK-v1",
        key_id.encode("ascii"),
        method.encode("ascii"),
        request_target.encode("ascii"),
        timestamp.encode("ascii"),
        delivery_id.encode("ascii"),
        raw_body,
    ))
    expected = hmac.new(bytes.fromhex(secret), signing_input, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise IntakeAuthError("Authentication failed.")
    return SenderBinding(key_id, tenant_id, integration_id, source_code, secret), delivery_id, filtered


# =============================================================================
# 7. Process-Local Rate Limiter (`Pipeline A9` — Single-Process MVP Control)
# =============================================================================


class ProcessLocalRateLimiter:
    """
    In-memory sliding-window rate limiter keyed by authenticated `integration_id`.

    Explicit Scope Notice (`Pipeline A9`):
    This is a **Single-Process MVP Control** (no Redis / distributed state in MVP).
    Effective throughput scales with process count if deployed across multiple workers.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._windows: dict[uuid.UUID, deque[float]] = {}

    def check_and_record(
        self,
        integration_id: uuid.UUID,
        *,
        enabled: bool,
        max_requests: int,
        window_seconds: int,
    ) -> None:
        """
        Checks and records a request for `integration_id`.
        Raises `RateLimitExceededError(retry_after_seconds=...)` when the window is full
        (ZERO database writes occur on rejection).
        """
        if not enabled:
            return
        if max_requests < 1 or window_seconds < 1:
            raise ConfigurationError(
                "Invalid rate limiter configuration (max_requests and window_seconds must be >= 1)."
            )

        now = self._clock()
        cutoff = now - float(window_seconds)

        with self._lock:
            bucket = self._windows.get(integration_id)
            if bucket is None:
                bucket = deque()
                self._windows[integration_id] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= max_requests:
                oldest = bucket[0]
                retry_after = max(1, int(math.ceil((oldest + float(window_seconds)) - now)))
                raise RateLimitExceededError(
                    "Process-local intake rate limit exceeded.",
                    retry_after_seconds=retry_after,
                )

            bucket.append(now)

    def reset(self) -> None:
        """Clears all process-local rate limit buckets (intended for isolated tests)."""
        with self._lock:
            self._windows.clear()


# Module-level process-local limiter instance for single-process MVP API server
process_local_rate_limiter = ProcessLocalRateLimiter()


# =============================================================================
# 8. Intake Service Orchestrator (Pre-Auth -> Rate Limit -> T1 / T1r / Receipt)
# =============================================================================

_PRE_AUTH_SQL = text(
    """
    SELECT
        i.id AS integration_id,
        i.tenant_id AS tenant_id,
        i.source_id AS source_id,
        i.is_active AS integration_active,
        dp.code AS source_code,
        dp.is_active AS partner_active,
        sc.id AS source_config_id
    FROM public.integrations i
    JOIN public.delivery_partners dp ON dp.id = i.source_id
    LEFT JOIN public.source_configs sc ON sc.source_id = dp.id
    WHERE i.id = :integration_id
      AND i.tenant_id = :tenant_id
    """
)

_INSERT_RAW_EVENT_SQL = text(
    """
    INSERT INTO public.raw_events (
        tenant_id,
        source_id,
        integration_id,
        raw_payload,
        payload_sha256,
        payload_size_bytes,
        filtered_headers,
        signature_fingerprint,
        derived_state,
        final_reason,
        succeeded_jobs_count,
        rejected_jobs_count,
        cancelled_jobs_count
    ) VALUES (
        :tenant_id,
        :source_id,
        :integration_id,
        :raw_payload,
        :payload_sha256,
        :payload_size_bytes,
        CAST(:filtered_headers AS jsonb),
        :signature_fingerprint,
        :derived_state,
        :final_reason,
        0,
        :rejected_jobs_count,
        0
    )
    ON CONFLICT (integration_id, signature_fingerprint) DO NOTHING
    RETURNING id
    """
)

_INSERT_T1_JOB_SQL = text(
    """
    INSERT INTO public.processing_jobs (
        tenant_id,
        source_id,
        integration_id,
        raw_event_id,
        job_type,
        state
    ) VALUES (
        :tenant_id,
        :source_id,
        :integration_id,
        :raw_event_id,
        'PARSE_RAW',
        'QUEUED'
    )
    """
)

_INSERT_T1R_JOB_SQL = text(
    """
    INSERT INTO public.processing_jobs (
        tenant_id,
        source_id,
        integration_id,
        raw_event_id,
        job_type,
        state,
        reason_code,
        last_outcome,
        terminal_at
    ) VALUES (
        :tenant_id,
        :source_id,
        :integration_id,
        :raw_event_id,
        'PARSE_RAW',
        'REJECTED',
        'MALFORMED_JSON',
        'REJECTED_PARSE',
        clock_timestamp()
    )
    """
)

_SELECT_DUPLICATE_RAW_EVENT_SQL = text(
    """
    SELECT id, derived_state, final_reason
    FROM public.raw_events
    WHERE tenant_id = :tenant_id
      AND integration_id = :integration_id
      AND signature_fingerprint = :signature_fingerprint
    """
)

_SELECT_SCOPED_RECEIPT_SQL = text(
    """
    SELECT
        id AS raw_event_id,
        derived_state,
        final_reason,
        succeeded_jobs_count,
        rejected_jobs_count,
        cancelled_jobs_count,
        received_at,
        updated_at
    FROM public.raw_events
    WHERE id = :raw_event_id
      AND tenant_id = :tenant_id
      AND integration_id = :integration_id
    """
)


class IntakeService:
    """
    Transactional Intake & Receipt Service (`ordura_app`, RLS Fail-Closed).

    Strictly separates:
    1. `Pre-Auth` read-only transaction (opened & CLOSED completely before T1/T1r).
    2. Process-local rate limit check (`A9`, zero DB writes on rejection).
    3. Atomic `T1` (valid JSON -> `RECEIVED` + `QUEUED` job -> 202) or `T1r`
       (invalid UTF-8/JSON/depth > 64 -> `REJECTED / MALFORMED_JSON` + terminal
       `REJECTED` job -> 400), with `IDM-5` deduplication and rollback on DB error (`503`).
    4. Authenticated, tenant- & integration-scoped `GET` receipt lookup.
    """

    def __init__(
        self,
        *,
        session_factory: Callable[[], Any] = AsyncSessionLocal,
        settings_provider: Callable[[], Settings] = lambda: default_settings,
        rate_limiter: ProcessLocalRateLimiter = process_local_rate_limiter,
        now_epoch_fn: Callable[[], float] = time.time,
    ) -> None:
        self._session_factory = session_factory
        self._settings_provider = settings_provider
        self._rate_limiter = rate_limiter
        self._now_epoch_fn = now_epoch_fn

    @property
    def max_payload_bytes(self) -> int:
        """Returns the configured maximum raw webhook payload size in bytes."""
        return self._settings_provider().INTAKE_MAX_PAYLOAD_BYTES

    async def _run_pre_auth_readonly(
        self,
        *,
        binding: DevMockSenderBinding,
        delivery_id: str,
        filtered_headers: dict[str, str],
        require_source_config: bool,
    ) -> VerifiedSenderIdentity:
        """
        Executes Step 3 & Step 4 of `Pre-Auth` in an isolated READ ONLY transaction
        that closes completely BEFORE returning to the caller.
        """
        row: Any = None
        try:
            async with self._session_factory() as pre_auth_session:
                async with pre_auth_session.begin():
                    await pre_auth_session.execute(text("SET TRANSACTION READ ONLY"))
                    await switch_to_app_role(pre_auth_session)
                    await set_tenant_context(
                        pre_auth_session,
                        binding.tenant_id,
                        enforce_role=False,
                    )
                    res = await pre_auth_session.execute(
                        _PRE_AUTH_SQL,
                        {
                            "integration_id": binding.integration_id,
                            "tenant_id": binding.tenant_id,
                        },
                    )
                    row = res.mappings().one_or_none()
        except (IntakeAuthError, SourceConfigNotReadyError):
            raise
        except SQLAlchemyError as exc:
            raise TransientProcessingError(
                "Pre-Auth database lookup temporarily unavailable.",
                reason_code="DB_TRANSIENT_ERROR",
            ) from exc

        # Pre-Auth session & read-only transaction are now COMPLETELY CLOSED.
        if row is None:
            raise IntakeAuthError("Authentication failed.")

        if not bool(row["integration_active"]) or not bool(row["partner_active"]):
            raise IntakeAuthError("Authentication failed.")

        if str(row["source_code"]) != binding.source_code:
            raise IntakeAuthError("Authentication failed.")

        if require_source_config and row["source_config_id"] is None:
            raise SourceConfigNotReadyError(
                "Source configuration is not ready for intake.",
                reason_code="SOURCE_CONFIG_NOT_READY",
            )

        return VerifiedSenderIdentity(
            sender_id=binding.sender_id,
            tenant_id=uuid.UUID(str(row["tenant_id"])),
            integration_id=uuid.UUID(str(row["integration_id"])),
            source_id=uuid.UUID(str(row["source_id"])),
            source_code=str(row["source_code"]),
            delivery_id=delivery_id,
            filtered_headers=filtered_headers,
        )

    async def ingest_webhook(
        self,
        *,
        source_code: str,
        request_target: str,
        content_type: Optional[str],
        raw_headers: Sequence[Tuple[Any, Any]],
        raw_bytes: bytes,
    ) -> IntakeIngestResult:
        """
        Full `POST /api/v1/ingest/{source_code}` flow:
        1. Content-Type (`415`) & actual raw byte size cap (`413`).
        2. Dev-Auth HMAC & source_code binding (`401`).
        3. Isolated READ ONLY `Pre-Auth` transaction verifying active Integration/Partner
           (`401`) and `source_configs` readiness (`503 SOURCE_CONFIG_NOT_READY`) — closed
           completely before proceeding.
        4. Process-local rate limit (`429`, 0 DB writes).
        5. Syntactic-only UTF-8 / JSON / depth (`<= 64`) check.
        6. Separate atomic `T1` (202) or `T1r` (400) transaction with `IDM-5` deduplication
           and full rollback (`503`, `I1 = 0`) on persistence failure.
        """
        cfg = self._settings_provider()

        # 1. Pre-DB transport & size guards (0 DB writes)
        validate_json_content_type(content_type)
        if len(raw_bytes) > cfg.INTAKE_MAX_PAYLOAD_BYTES:
            raise PayloadTooLargeError(cfg.INTAKE_MAX_PAYLOAD_BYTES)

        # 2. Signed request & credential verification
        verifier = verify_production_request if cfg.ENVIRONMENT == "production" else verify_dev_mock_request
        binding, delivery_id, filtered_headers = verifier(
            settings_obj=cfg,
            method="POST",
            request_target=request_target,
            raw_headers=raw_headers,
            raw_body=raw_bytes,
            expected_source_code=source_code,
            now_epoch_fn=self._now_epoch_fn,
        )

        # 3. Isolated READ ONLY Pre-Auth transaction (closed completely before T1/T1r)
        verified = await self._run_pre_auth_readonly(
            binding=binding,
            delivery_id=delivery_id,
            filtered_headers=filtered_headers,
            require_source_config=True,
        )

        # 4. Process-local rate limiting (Pipeline A9 — after Pre-Auth, before T1/T1r, 0 writes)
        self._rate_limiter.check_and_record(
            verified.integration_id,
            enabled=cfg.INTAKE_RATE_LIMIT_ENABLED,
            max_requests=cfg.INTAKE_RATE_LIMIT_MAX_REQUESTS,
            window_seconds=cfg.INTAKE_RATE_LIMIT_WINDOW_SECONDS,
        )

        # 5. Pure syntactic JSON validation (no adapters, no semantic interpretation)
        is_valid_json, malformed_reason = validate_raw_json_payload(
            raw_bytes,
            max_depth=cfg.INTAKE_MAX_JSON_DEPTH,
        )

        # 6. Deterministic payload digest & IDM-5 fingerprint (separated from HMAC/timestamp)
        payload_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        payload_size_bytes = len(raw_bytes)
        signature_fingerprint = compute_signature_fingerprint(
            tenant_id=verified.tenant_id,
            integration_id=verified.integration_id,
            source_id=verified.source_id,
            delivery_id=verified.delivery_id,
            raw_body=raw_bytes,
        )
        filtered_headers_json = json.dumps(
            dict(verified.filtered_headers),
            ensure_ascii=False,
            separators=(",", ":"),
        )

        derived_state = "RECEIVED" if is_valid_json else "REJECTED"
        final_reason = None if is_valid_json else (malformed_reason or "MALFORMED_JSON")
        rejected_jobs_count = 0 if is_valid_json else 1

        # 7. Brand-new atomic T1 or T1r transaction
        try:
            async with self._session_factory() as write_session:
                async with write_session.begin():
                    await switch_to_app_role(write_session)
                    await set_tenant_context(
                        write_session,
                        verified.tenant_id,
                        enforce_role=False,
                    )

                    insert_res = await write_session.execute(
                        _INSERT_RAW_EVENT_SQL,
                        {
                            "tenant_id": verified.tenant_id,
                            "source_id": verified.source_id,
                            "integration_id": verified.integration_id,
                            "raw_payload": raw_bytes,
                            "payload_sha256": payload_sha256,
                            "payload_size_bytes": payload_size_bytes,
                            "filtered_headers": filtered_headers_json,
                            "signature_fingerprint": signature_fingerprint,
                            "derived_state": derived_state,
                            "final_reason": final_reason,
                            "rejected_jobs_count": rejected_jobs_count,
                        },
                    )
                    inserted_row = insert_res.mappings().one_or_none()

                    if inserted_row is not None:
                        raw_event_id = uuid.UUID(str(inserted_row["id"]))
                        job_sql = _INSERT_T1_JOB_SQL if is_valid_json else _INSERT_T1R_JOB_SQL
                        await write_session.execute(
                            job_sql,
                            {
                                "tenant_id": verified.tenant_id,
                                "source_id": verified.source_id,
                                "integration_id": verified.integration_id,
                                "raw_event_id": raw_event_id,
                            },
                        )
                        if is_valid_json:
                            return IntakeIngestResult(
                                http_status=202,
                                raw_event_id=raw_event_id,
                                status="ACCEPTED",
                                reason_code=None,
                                is_duplicate=False,
                            )
                        return IntakeIngestResult(
                            http_status=400,
                            raw_event_id=raw_event_id,
                            status="REJECTED",
                            reason_code="MALFORMED_JSON",
                            is_duplicate=False,
                        )

                    # IDM-5 conflict: zero new raw_events or processing_jobs inserted
                    existing_res = await write_session.execute(
                        _SELECT_DUPLICATE_RAW_EVENT_SQL,
                        {
                            "tenant_id": verified.tenant_id,
                            "integration_id": verified.integration_id,
                            "signature_fingerprint": signature_fingerprint,
                        },
                    )
                    existing = existing_res.mappings().one_or_none()
                    if existing is None:
                        raise TransientProcessingError(
                            "Duplicate raw event conflict could not be resolved consistently.",
                            reason_code="DB_TRANSIENT_ERROR",
                        )

                    existing_id = uuid.UUID(str(existing["id"]))
                    if (
                        existing["derived_state"] == "REJECTED"
                        and existing["final_reason"] == "MALFORMED_JSON"
                    ):
                        return IntakeIngestResult(
                            http_status=400,
                            raw_event_id=existing_id,
                            status="REJECTED",
                            reason_code="MALFORMED_JSON",
                            is_duplicate=True,
                        )
                    return IntakeIngestResult(
                        http_status=202,
                        raw_event_id=existing_id,
                        status="ACCEPTED",
                        reason_code=None,
                        is_duplicate=True,
                    )
        except TransientProcessingError:
            raise
        except SQLAlchemyError as exc:
            raise TransientProcessingError(
                "Intake persistence failed; transaction rolled back.",
                reason_code="DB_TRANSIENT_ERROR",
            ) from exc

    async def get_receipt(
        self,
        *,
        raw_event_id: uuid.UUID,
        request_target: str,
        raw_headers: Sequence[Tuple[Any, Any]],
        raw_body: bytes = b"",
    ) -> Optional[ReceiptResponse]:
        """
        Authenticated, tenant- and integration-scoped `GET /api/v1/ingest/events/{raw_event_id}`.

        - Enforces strictly empty request body (`raw_body == b""`) BEFORE authentication or DB access.
        - Verifies HMAC over `GET` + exact raw request target + empty body `b""`.
        - NEVER generates a raw-event fingerprint.
        - Queries inside a `READ ONLY` transaction under `SET LOCAL ordura.current_tenant_id`
          enforcing ALL THREE predicates (`id`, `tenant_id`, `integration_id`).
        - Returns `None` (mapped to HTTP `404`) for unknown, Cross-Tenant, or Cross-Integration IDs.
        """
        if not isinstance(raw_body, (bytes, bytearray)) or len(raw_body) != 0:
            raise NonEmptyGetBodyError("GET receipt requests must have an empty body.")

        cfg = self._settings_provider()

        verifier = verify_production_request if cfg.ENVIRONMENT == "production" else verify_dev_mock_request
        binding, delivery_id, filtered_headers = verifier(
            settings_obj=cfg,
            method="GET",
            request_target=request_target,
            raw_headers=raw_headers,
            raw_body=b"",
            expected_source_code=None,
            now_epoch_fn=self._now_epoch_fn,
        )

        # Verify active integration & partner in read-only Pre-Auth (401 on inactive/invalid)
        verified = await self._run_pre_auth_readonly(
            binding=binding,
            delivery_id=delivery_id,
            filtered_headers=filtered_headers,
            require_source_config=False,
        )

        try:
            async with self._session_factory() as read_session:
                async with read_session.begin():
                    await read_session.execute(text("SET TRANSACTION READ ONLY"))
                    await switch_to_app_role(read_session)
                    await set_tenant_context(
                        read_session,
                        verified.tenant_id,
                        enforce_role=False,
                    )
                    res = await read_session.execute(
                        _SELECT_SCOPED_RECEIPT_SQL,
                        {
                            "raw_event_id": raw_event_id,
                            "tenant_id": verified.tenant_id,
                            "integration_id": verified.integration_id,
                        },
                    )
                    row = res.mappings().one_or_none()
        except SQLAlchemyError as exc:
            raise TransientProcessingError(
                "Receipt lookup temporarily unavailable.",
                reason_code="DB_TRANSIENT_ERROR",
            ) from exc

        if row is None:
            return None

        return ReceiptResponse(
            raw_event_id=uuid.UUID(str(row["raw_event_id"])),
            derived_state=str(row["derived_state"]),
            final_reason=row["final_reason"],
            succeeded_jobs_count=int(row["succeeded_jobs_count"]),
            rejected_jobs_count=int(row["rejected_jobs_count"]),
            cancelled_jobs_count=int(row["cancelled_jobs_count"]),
            received_at=row["received_at"],
            updated_at=row["updated_at"],
        )


default_intake_service = IntakeService()

__all__ = [
    "DEV_AUTH_PROTOCOL_VERSION",
    "IDM5_FINGERPRINT_VERSION",
    "HEADER_DEV_SENDER",
    "HEADER_TIMESTAMP",
    "HEADER_DELIVERY_ID",
    "HEADER_SIGNATURE",
    "REQUIRED_AUTH_HEADERS",
    "ALLOWED_FILTERED_HEADERS",
    "SECURITY_CRITICAL_HEADERS",
    "UnsupportedMediaTypeError",
    "PayloadTooLargeError",
    "NonEmptyGetBodyError",
    "DevMockSenderBinding",
    "VerifiedSenderIdentity",
    "IntakeIngestResult",
    "ReceiptResponse",
    "encode_length_prefixed_parts",
    "build_dev_auth_signing_input",
    "compute_dev_auth_signature",
    "compute_signature_fingerprint",
    "parse_and_filter_request_headers",
    "validate_json_content_type",
    "check_json_nesting_depth",
    "validate_raw_json_payload",
    "load_dev_mock_credentials",
    "verify_dev_mock_request",
    "ProcessLocalRateLimiter",
    "process_local_rate_limiter",
    "IntakeService",
    "default_intake_service",
]
