"""
ORDURA Shared Canonical Types, Literals & Reusable Schema Helpers.

Aligned strictly with:
- `Canonical Order Model v1.1` (+ `v1.2` amendments in `Ingestion Pipeline v0.3.1.1 §16.1`)
- `Migration 002` physical `CHECK` constraints (`ck_orders_*`, `ck_jobs_*`, `ck_osh_*`, `ck_raw_events_*`)
- `ORDURA Phase 2 Execution Plan v1.7.0-draft` (Slice 1)

All monetary types use `decimal.Decimal` conforming to physical `NUMERIC(14, 3)` precision
(max 11 integer digits, max 3 fractional digits, finite, non-float).
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Generic, Literal, Optional, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

# =============================================================================
# 1. Canonical Domain Constants & Literals (Migration 002 CHECK Parity)
# =============================================================================

CANONICAL_ORDER_STATUSES: tuple[str, ...] = (
    "NEW",
    "PENDING_CONFIRMATION",
    "PREPARING",
    "READY",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "CANCELLED",
)

FINAL_ORDER_STATUSES: frozenset[str] = frozenset({"DELIVERED", "CANCELLED"})

CanonicalOrderStatus = Literal[
    "NEW",
    "PENDING_CONFIRMATION",
    "PREPARING",
    "READY",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "CANCELLED",
]

EventKind = Literal["ORDER_UPSERT", "STATUS_CHANGE"]
FreshnessMode = Literal["VERSION", "UPDATED_AT"]
StatusOrigin = Literal["SOURCE", "STAFF"]
DedupKeyType = Literal["EXTERNAL_EVENT_ID", "FALLBACK_FINGERPRINT"]
TransitionKind = Literal["NORMAL", "SKIPPED_STATES"]

IgnoredStatusReason = Literal[
    "TIME_ANOMALY",
    "SAME_STATUS",
    "ALREADY_FINAL",
    "CROSS_ORIGIN_FINAL_CONFLICT",
    "BACKWARD_TRANSITION",
    "OUT_OF_ORDER_EVENT",
]

JobType = Literal["PARSE_RAW", "APPLY_EVENT"]

JobState = Literal[
    "QUEUED",
    "RUNNING",
    "WAITING_FOR_ORDER",
    "SUCCEEDED",
    "REJECTED",
    "NEEDS_REVIEW",
    "CANCELLED",
]

# Exact 13 allowed values in `ck_jobs_last_outcome_values` (Migration 002)
JOB_LAST_OUTCOME_VALUES: frozenset[str] = frozenset(
    {
        "PARSE_SUCCEEDED",
        "CREATED",
        "UPDATED",
        "DUPLICATE_IGNORED",
        "STATUS_APPLIED",
        "STATUS_RECORDED_ONLY",
        "ORDER_NOT_FOUND",
        "REJECTED_PARSE",
        "REJECTED_INVALID",
        "REJECTED_CONFLICT",
        "NEEDS_REVIEW",
        "TRANSIENT_ERROR",
        "MANUALLY_CANCELLED",
    }
)

JobLastOutcome = Literal[
    "PARSE_SUCCEEDED",
    "CREATED",
    "UPDATED",
    "DUPLICATE_IGNORED",
    "STATUS_APPLIED",
    "STATUS_RECORDED_ONLY",
    "ORDER_NOT_FOUND",
    "REJECTED_PARSE",
    "REJECTED_INVALID",
    "REJECTED_CONFLICT",
    "NEEDS_REVIEW",
    "TRANSIENT_ERROR",
    "MANUALLY_CANCELLED",
]

# Exact 8 ApplyResult outcomes from `Ingestion Pipeline v0.3.1.1 §11.4`
APPLY_RESULT_OUTCOME_VALUES: frozenset[str] = frozenset(
    {
        "CREATED",
        "UPDATED",
        "DUPLICATE_IGNORED",
        "STATUS_APPLIED",
        "STATUS_RECORDED_ONLY",
        "ORDER_NOT_FOUND",
        "REJECTED_CONFLICT",
        "NEEDS_REVIEW",
    }
)

ApplyResultOutcome = Literal[
    "CREATED",
    "UPDATED",
    "DUPLICATE_IGNORED",
    "STATUS_APPLIED",
    "STATUS_RECORDED_ONLY",
    "ORDER_NOT_FOUND",
    "REJECTED_CONFLICT",
    "NEEDS_REVIEW",
]

RawEventDerivedState = Literal[
    "RECEIVED",
    "PARSED",
    "NEEDS_REVIEW",
    "SETTLED",
    "REJECTED",
]

AttemptOutcome = Literal[
    "SUCCEEDED",
    "REJECTED",
    "NEEDS_REVIEW",
    "WAITING",
    "TRANSIENT_ERROR",
    "LEASE_EXPIRED",
    "LEASE_LOST",
]

# Physical NUMERIC(14, 3) bounds: max 11 integer digits + 3 fractional digits
MONEY_QUANTIZE_UNIT: Decimal = Decimal("0.001")
MONEY_MAX_ABS: Decimal = Decimal("99999999999.999")
ISO_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


# =============================================================================
# 2. Strict Canonical Precision & Primitive Validators
# =============================================================================


def validate_strict_int(value: Any, *, field_name: str, min_value: int) -> int:
    """Validates a strict integer (rejecting `bool` and `float`) >= `min_value`."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{field_name}' must be an integer (bool and float are forbidden).")
    if value < min_value:
        raise ValueError(f"'{field_name}' must be >= {min_value}, got {value}.")
    return value


def validate_numeric_14_3(
    value: Any,
    *,
    field_name: str,
    allow_negative: bool = False,
) -> Decimal:
    """
    Validates a canonical financial amount against PostgreSQL `NUMERIC(14, 3)`.

    Rules:
    - Rejects `bool` and binary `float` to prevent IEEE-754 financial rounding drift.
    - Accepts `Decimal`, `int`, or decimal string (`str`).
    - Rejects `NaN`, `Infinity`, and `-Infinity`.
    - Rejects values with more than 3 fractional digits or magnitude exceeding `99999999999.999`.
    - Rejects negative values unless `allow_negative=True`.
    - Quantizes output to exact 3 decimal places (`Decimal('0.001')`).
    """
    if isinstance(value, bool) or isinstance(value, float):
        raise ValueError(
            f"'{field_name}' must be a Decimal, int, or decimal string (float/bool forbidden)."
        )
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            raise ValueError(f"'{field_name}' cannot be an empty string.")
        try:
            dec = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"'{field_name}' is not a valid decimal value.") from exc
    else:
        raise ValueError(f"'{field_name}' has unsupported type {type(value).__name__}.")

    if not dec.is_finite():
        raise ValueError(f"'{field_name}' must be finite (NaN/Infinity forbidden).")

    if not allow_negative and dec < Decimal("0"):
        raise ValueError(f"'{field_name}' must be >= 0, got {dec}.")

    if abs(dec) > MONEY_MAX_ABS:
        raise ValueError(
            f"'{field_name}' exceeds NUMERIC(14, 3) maximum magnitude ({MONEY_MAX_ABS})."
        )

    # Check fractional scale <= 3 without silent truncation
    normalized = dec.normalize()
    exponent = normalized.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -3:
        raise ValueError(
            f"'{field_name}' exceeds NUMERIC(14, 3) precision of at most 3 fractional digits."
        )

    quantized = dec.quantize(MONEY_QUANTIZE_UNIT)
    # Canonicalize `-0.000` to `0.000`
    if quantized == Decimal("0.000"):
        quantized = Decimal("0.000")
    return quantized


def validate_nonempty_trimmed_str(
    value: Any,
    *,
    field_name: str,
    max_length: Optional[int] = None,
) -> str:
    """Validates a non-empty string after trimming surrounding whitespace."""
    if not isinstance(value, str):
        raise ValueError(f"'{field_name}' must be a string.")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"'{field_name}' must be non-empty.")
    if "\x00" in cleaned:
        raise ValueError(f"'{field_name}' must not contain NUL bytes.")
    if max_length is not None and len(cleaned) > max_length:
        raise ValueError(
            f"'{field_name}' exceeds maximum length of {max_length} characters."
        )
    return cleaned


def validate_nonempty_verbatim_str(
    value: Any,
    *,
    field_name: str,
    max_length: Optional[int] = None,
) -> str:
    """
    Validates a non-empty string while preserving the exact original text verbatim
    (including leading and trailing whitespace). Rejects empty or whitespace-only
    strings and NUL bytes.
    """
    if not isinstance(value, str):
        raise ValueError(f"'{field_name}' must be a string.")
    if "\x00" in value:
        raise ValueError(f"'{field_name}' must not contain NUL bytes.")
    if not value.strip():
        raise ValueError(f"'{field_name}' must not be empty or whitespace-only.")
    if max_length is not None and len(value) > max_length:
        raise ValueError(
            f"'{field_name}' exceeds maximum length of {max_length} characters."
        )
    return value


def validate_iso_currency(value: Any, *, field_name: str = "currency") -> str:
    """Validates strict uppercase 3-letter ISO-4217 currency code (`ck_orders_currency_iso`)."""
    cleaned = validate_nonempty_trimmed_str(value, field_name=field_name, max_length=3)
    if not ISO_CURRENCY_RE.match(cleaned):
        raise ValueError(
            f"'{field_name}' must match uppercase ISO-4217 pattern '^[A-Z]{{3}}$', got {value!r}."
        )
    return cleaned


def validate_strict_utc_datetime(value: Any, *, field_name: str) -> datetime:
    """
    Validates a timezone-aware `datetime` normalized strictly to `UTC` (`offset == 0`).
    Rejects naive datetimes to prevent implicit local-timezone assumptions.
    """
    if not isinstance(value, datetime):
        raise ValueError(f"'{field_name}' must be a datetime instance.")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(
            f"'{field_name}' must be timezone-aware UTC (naive datetime is forbidden)."
        )
    return value.astimezone(timezone.utc)


# =============================================================================
# 3. Shared Immutable Response Wrappers
# =============================================================================

T = TypeVar("T")


class ErrorDetail(BaseModel):
    """Structured non-sensitive error/status detail payload."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: str = Field(..., min_length=1)
    reason_code: str = Field(..., min_length=1)
    message: Optional[str] = None


class PaginatedResponse(BaseModel, Generic[T]):
    """Generic immutable paginated list container for Read APIs."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    items: tuple[T, ...]
    total: int = Field(..., ge=0)
    page: int = Field(..., ge=1)
    page_size: int = Field(..., ge=1, le=100)
    total_pages: int = Field(..., ge=0)

    @field_validator("total_pages")
    @classmethod
    def _validate_total_pages_nonneg(cls, v: int) -> int:
        if v < 0:
            raise ValueError("total_pages must be >= 0")
        return v


__all__ = [
    "CANONICAL_ORDER_STATUSES",
    "FINAL_ORDER_STATUSES",
    "CanonicalOrderStatus",
    "EventKind",
    "FreshnessMode",
    "StatusOrigin",
    "DedupKeyType",
    "TransitionKind",
    "IgnoredStatusReason",
    "JobType",
    "JobState",
    "JOB_LAST_OUTCOME_VALUES",
    "JobLastOutcome",
    "APPLY_RESULT_OUTCOME_VALUES",
    "ApplyResultOutcome",
    "RawEventDerivedState",
    "AttemptOutcome",
    "MONEY_QUANTIZE_UNIT",
    "MONEY_MAX_ABS",
    "validate_strict_int",
    "validate_numeric_14_3",
    "validate_nonempty_trimmed_str",
    "validate_nonempty_verbatim_str",
    "validate_iso_currency",
    "validate_strict_utc_datetime",
    "ErrorDetail",
    "PaginatedResponse",
]
