"""
ORDURA Phase 2 Immutable Ingestion & Order-Processing Contracts (Slice 1).

Implements the strict, immutable (`frozen=True`) Pydantic v2 contract hierarchy
mandated by `ORDURA Phase 2 Execution Plan v1.7.0-draft` (Slice 1):
1. `SourceTimestampValue`       — Preserves raw source timestamp & explicit-offset flag (`MP-1`).
2. `CanonicalItemOption`        — Canonical item modifier `{name, price_delta, quantity}` (`v1.1 §4`).
3. `CanonicalOrderItem`         — Canonical order line item with `item_description`, `quantity: int`,
                                  and `NUMERIC(14, 3)` prices (NEVER `notes`).
4. `CanonicalEvent`             — Adapter output stored in `processing_jobs.canonical_event`.
                                  Contains NO `branch_id`, NO `canonical_status`, NO `content_hash`.
5. `SourceConfigSnapshot`       — Immutable snapshot of `public.source_configs` + active status
                                  mappings read consistently in `T2` (`MP-3`).
6. `NormalizedCanonicalEvent`   — Pure `Contract Validator` output with UTC-normalized timestamps.
                                  Contains NO `branch_id` and NO final `content_hash`.
7. `ResolvedEvent`              — Complete `T2` handoff to `Order Management` with trusted
                                  `(tenant_id, branch_id, source_id, integration_id)`, normalized
                                  UTC event, `SourceConfigSnapshot`, status mapping, and traceability.
8. `ApplyResult`                — Structured `Order Management` output preserving independent
                                  `Content Processing Path` and `Status Processing Path` outcomes,
                                  atomic `SAVEPOINT` rollback signal (`UD-P2-06 Option B`),
                                  `UD-P2-07 Option A` reasons, `I10` coupling, and strict
                                  compatibility with `Migration 002` (`ck_jobs_last_outcome_values`).

Pure Domain Functions (Zero DB, Zero Network, Zero Clock):
- `resolve_source_timestamp_to_utc(timestamp, declared_timezone)`
- `build_ordering_key(tenant_id, source_id, integration_id, external_order_id)`

Architectural Boundary Guardrail (`Pipeline §11.1`, `Canonical Order Model v1.1 §9`):
- Final `content_hash v1` is NEVER computed in this module or prior to `Branch Resolver`.
  Ownership of `compute_order_content_hash_v1` belongs exclusively to `Order Management` (Slice 5).
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import json
import re
from types import MappingProxyType
from typing import Any, Literal, Mapping, Optional, Union
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from backend.app.core.exceptions import ContractValidationError
from backend.app.schemas.common import (
    APPLY_RESULT_OUTCOME_VALUES,
    CANONICAL_ORDER_STATUSES,
    JOB_LAST_OUTCOME_VALUES,
    ApplyResultOutcome,
    CanonicalOrderStatus,
    EventKind,
    FreshnessMode,
    JobState,
    validate_iso_currency,
    validate_nonempty_trimmed_str,
    validate_nonempty_verbatim_str,
    validate_numeric_14_3,
    validate_strict_int,
    validate_strict_utc_datetime,
)

# Max JSONB size for `orders.source_extras` (`ck_orders_extras_obj_size`: 16384 bytes)
MAX_SOURCE_EXTRAS_BYTES: int = 16384
# Max physical length of `processing_jobs.ordering_key` (`VARCHAR(300)`)
MAX_ORDERING_KEY_LENGTH: int = 300
# ISO-8601 timestamp requires an explicit time separator ('T', 't', or single space) + HH:MM
_ISO_DATETIME_WITH_TIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(:\d{2}(\.\d{1,9})?)?([Zz]|[+-]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?)?$"
)

ContentPathOutcome = Literal[
    "CREATED",
    "UPDATED",
    "DUPLICATE_IGNORED",
    "NEEDS_REVIEW",
    "REJECTED_CONFLICT",
]

StatusPathOutcome = Literal[
    "NONE",
    "INITIAL_APPLIED",
    "STATUS_APPLIED",
    "STATUS_RECORDED_ONLY",
    "DUPLICATE_IGNORED",
    "ORDER_NOT_FOUND",
    "NEEDS_REVIEW",
    "NOT_EVALUATED",
]


def _thaw_json_value(value: Any, *, _seen: Optional[set[int]] = None) -> Any:
    """
    Recursively converts JSON-compatible structures (including immutable `MappingProxyType`
    and `tuple`) into fresh plain `dict` / `list` copies decoupled from caller references.
    """
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if _seen is None:
        _seen = set()
    obj_id = id(value)
    if obj_id in _seen:
        raise ValueError("'source_extras' must not contain circular references.")
    if isinstance(value, Mapping):
        _seen.add(obj_id)
        try:
            thawed_dict: dict[str, Any] = {}
            for k, v in value.items():
                if not isinstance(k, str):
                    raise ValueError("'source_extras' object keys must be strings.")
                thawed_dict[k] = _thaw_json_value(v, _seen=_seen)
            return thawed_dict
        finally:
            _seen.remove(obj_id)
    if isinstance(value, (list, tuple)):
        _seen.add(obj_id)
        try:
            return [_thaw_json_value(item, _seen=_seen) for item in value]
        finally:
            _seen.remove(obj_id)
    raise ValueError(
        f"'source_extras' contains non-JSON-compatible value of type '{type(value).__name__}'."
    )


def _freeze_json_value(value: Any) -> Any:
    """
    Recursively freezes JSON-compatible structures into deeply immutable containers:
    - `Mapping` -> `MappingProxyType` over a fresh private `dict`
    - `list` / `tuple` -> `tuple`
    - JSON primitives (`None`, `str`, `bool`, `int`, `float`) -> preserved verbatim.
    """
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, Mapping):
        frozen_dict: dict[str, Any] = {}
        for k, v in value.items():
            if not isinstance(k, str):
                raise ValueError("'source_extras' object keys must be strings.")
            frozen_dict[k] = _freeze_json_value(v)
        return MappingProxyType(frozen_dict)
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json_value(item) for item in value)
    raise ValueError(
        f"'source_extras' contains non-JSON-compatible value of type '{type(value).__name__}'."
    )


def _validate_source_extras_object(value: Any) -> Optional[dict[str, Any]]:
    """
    Validates `source_extras` against `ck_orders_extras_obj_size` (JSON object <= 16384 bytes)
    and returns a fresh deep copy detached from any mutable caller references.
    """
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ValueError("'source_extras' must be a JSON object (mapping) or None.")
    thawed = _thaw_json_value(value)
    try:
        encoded = json.dumps(
            thawed,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("'source_extras' must be JSON-serializable.") from exc
    if len(encoded) > MAX_SOURCE_EXTRAS_BYTES:
        raise ValueError(
            f"'source_extras' exceeds maximum size of {MAX_SOURCE_EXTRAS_BYTES} bytes."
        )
    return thawed


def _parse_iso_timestamp_strict(raw_value: str) -> datetime:
    """
    Parses an ISO-8601 timestamp with mandatory time component (rejects date-only strings).
    Uses a separate local trimmed copy for syntax parsing without mutating `raw_value`.
    Supports trailing `Z`/`z` and fractional seconds up to microseconds.
    """
    trimmed = raw_value.strip()
    if not _ISO_DATETIME_WITH_TIME_RE.match(trimmed):
        raise ValueError(
            f"Invalid ISO-8601 timestamp format (date + time required): {raw_value!r}"
        )
    normalized = trimmed[:-1] + "+00:00" if trimmed.endswith(("Z", "z")) else trimmed
    return datetime.fromisoformat(normalized)


# =============================================================================
# 1. SourceTimestampValue & Pure UTC Normalization / Ordering Key Helpers
# =============================================================================


class SourceTimestampValue(BaseModel):
    """
    Immutable representation of a source-provided timestamp before `T2` timezone resolution.

    Preserves the original `raw_value` faithfully alongside `has_explicit_offset`,
    enforcing strict agreement between syntax and flag without inventing any timezone (`MP-1`).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    raw_value: str
    has_explicit_offset: bool

    @field_validator("raw_value", mode="before")
    @classmethod
    def _validate_raw_value(cls, value: Any) -> str:
        return validate_nonempty_verbatim_str(value, field_name="raw_value", max_length=64)

    @field_validator("has_explicit_offset", mode="before")
    @classmethod
    def _validate_explicit_offset_bool(cls, value: Any) -> bool:
        if not isinstance(value, bool):
            raise ValueError("'has_explicit_offset' must be strictly a boolean.")
        return value

    @model_validator(mode="after")
    def _verify_syntax_and_offset_agreement(self) -> "SourceTimestampValue":
        try:
            parsed = _parse_iso_timestamp_strict(self.raw_value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc

        actual_has_offset = parsed.tzinfo is not None and parsed.utcoffset() is not None
        if actual_has_offset != self.has_explicit_offset:
            raise ValueError(
                f"Inconsistent SourceTimestampValue: raw_value={self.raw_value!r} "
                f"has_explicit_offset={actual_has_offset}, but flag was {self.has_explicit_offset}."
            )
        return self


def resolve_source_timestamp_to_utc(
    timestamp: SourceTimestampValue,
    declared_timezone: Optional[str],
) -> datetime:
    """
    Pure `T2` timestamp resolver converting a `SourceTimestampValue` to UTC `datetime`.

    Rules (`UD-P2-05 Approved Option A`, `Canonical Order Model v1.1 §8 & §10`):
    1. Explicit UTC offset (`has_explicit_offset == True`):
       - Normalizes directly to `timezone.utc`, regardless of whether `declared_timezone`
         is configured or `None`.
    2. Local / naive timestamp (`has_explicit_offset == False`):
       - Resolves EXCLUSIVELY using `declared_timezone` (`zoneinfo.ZoneInfo`).
       - If `declared_timezone` is `None` or blank: raises `ContractValidationError`
         (`reason_code='MISSING_DECLARED_TIMEZONE'`).
       - If `declared_timezone` is unknown/invalid IANA zone: raises `ContractValidationError`
         (`reason_code='INVALID_DECLARED_TIMEZONE'`).
       - Rejects nonexistent DST spring-forward gap times (`NONEXISTENT_LOCAL_TIMESTAMP`)
         and ambiguous DST fall-back overlap times (`AMBIGUOUS_LOCAL_TIMESTAMP`) with
         `ContractValidationError`.
    """
    if not isinstance(timestamp, SourceTimestampValue):
        raise ContractValidationError(
            "Expected a SourceTimestampValue instance.",
            reason_code="INVALID_TIMESTAMP",
        )

    try:
        parsed = _parse_iso_timestamp_strict(timestamp.raw_value)
    except ValueError as exc:
        raise ContractValidationError(
            f"Malformed source timestamp '{timestamp.raw_value}': {exc}",
            reason_code="INVALID_TIMESTAMP",
        ) from exc

    if timestamp.has_explicit_offset:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ContractValidationError(
                f"Timestamp '{timestamp.raw_value}' marked with explicit offset lacks tzinfo.",
                reason_code="INVALID_TIMESTAMP",
            )
        return parsed.astimezone(timezone.utc)

    # Local (naive) timestamp path: strictly requires a valid declared_timezone
    if parsed.tzinfo is not None:
        raise ContractValidationError(
            f"Timestamp '{timestamp.raw_value}' marked as local unexpectedly contains an offset.",
            reason_code="INVALID_TIMESTAMP",
        )

    if declared_timezone is None or not isinstance(declared_timezone, str) or not declared_timezone.strip():
        raise ContractValidationError(
            "Local timestamp cannot be resolved because source_configs.declared_timezone is NULL.",
            reason_code="MISSING_DECLARED_TIMEZONE",
        )

    tz_name = declared_timezone.strip()
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise ContractValidationError(
            f"Invalid IANA declared_timezone '{tz_name}'.",
            reason_code="INVALID_DECLARED_TIMEZONE",
        ) from exc

    dt_fold0 = parsed.replace(tzinfo=tz, fold=0)
    dt_fold1 = parsed.replace(tzinfo=tz, fold=1)
    utc0 = dt_fold0.astimezone(timezone.utc)
    utc1 = dt_fold1.astimezone(timezone.utc)

    # Nonexistent local time check (DST spring-forward gap): round-trip wall clock differs
    roundtrip0 = utc0.astimezone(tz).replace(tzinfo=None)
    roundtrip1 = utc1.astimezone(tz).replace(tzinfo=None)
    if roundtrip0 != parsed or roundtrip1 != parsed:
        raise ContractValidationError(
            f"Local timestamp '{timestamp.raw_value}' does not exist in timezone '{tz_name}' (DST gap).",
            reason_code="NONEXISTENT_LOCAL_TIMESTAMP",
        )

    # Ambiguous local time check (DST fall-back overlap): fold=0 and fold=1 yield distinct UTC instants
    if utc0 != utc1:
        raise ContractValidationError(
            f"Local timestamp '{timestamp.raw_value}' is ambiguous in timezone '{tz_name}' (DST overlap).",
            reason_code="AMBIGUOUS_LOCAL_TIMESTAMP",
        )

    return utc0


def build_ordering_key(
    tenant_id: Union[uuid.UUID, str],
    source_id: Union[uuid.UUID, str],
    integration_id: Union[uuid.UUID, str],
    external_order_id: str,
) -> str:
    """
    Constructs the deterministic `processing_jobs.ordering_key` from the canonical 4-part order key
    `(tenant_id, source_id, integration_id, external_order_id)` (`IDM-1`, `L1` advisory xact lock).

    Format: `<tenant_uuid>:<source_uuid>:<integration_uuid>:<external_order_id>`
    Max length: `36 + 1 + 36 + 1 + 36 + 1 + 128 = 239 <= 300` (`VARCHAR(300)`).
    """
    try:
        tid = str(tenant_id if isinstance(tenant_id, uuid.UUID) else uuid.UUID(str(tenant_id).strip()))
        sid = str(source_id if isinstance(source_id, uuid.UUID) else uuid.UUID(str(source_id).strip()))
        iid = str(
            integration_id
            if isinstance(integration_id, uuid.UUID)
            else uuid.UUID(str(integration_id).strip())
        )
    except (ValueError, AttributeError) as exc:
        raise ContractValidationError(
            "Invalid UUID component supplied to build_ordering_key.",
            reason_code="INVALID_CONTRACT",
        ) from exc

    try:
        ext_id = validate_nonempty_trimmed_str(
            external_order_id,
            field_name="external_order_id",
            max_length=128,
        )
    except ValueError as exc:
        raise ContractValidationError(
            str(exc),
            reason_code="INVALID_CONTRACT",
        ) from exc

    key = f"{tid}:{sid}:{iid}:{ext_id}"
    if len(key) > MAX_ORDERING_KEY_LENGTH:
        raise ContractValidationError(
            f"Constructed ordering_key exceeds maximum length {MAX_ORDERING_KEY_LENGTH}.",
            reason_code="INVALID_CONTRACT",
        )
    return key


# =============================================================================
# 2. Canonical Item & Option Contracts (`Canonical Order Model v1.1 §4`)
# =============================================================================


class CanonicalItemOption(BaseModel):
    """Immutable canonical order item modifier/option `{name, price_delta, quantity}` (`v1.1 §4`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    price_delta: Decimal = Decimal("0.000")
    quantity: int = 1

    @field_validator("name", mode="before")
    @classmethod
    def _validate_name(cls, value: Any) -> str:
        return validate_nonempty_trimmed_str(value, field_name="name", max_length=255)

    @field_validator("price_delta", mode="before")
    @classmethod
    def _validate_price_delta(cls, value: Any) -> Decimal:
        # Modifiers may carry 0.000, positive surcharges, or negative discount deltas
        return validate_numeric_14_3(value, field_name="price_delta", allow_negative=True)

    @field_validator("quantity", mode="before")
    @classmethod
    def _validate_quantity(cls, value: Any) -> int:
        return validate_strict_int(value, field_name="quantity", min_value=1)


class CanonicalOrderItem(BaseModel):
    """
    Immutable canonical order line item (`Canonical Order Model v1.1 §4`).

    Preserves `item_description` (NEVER replaced with `notes`), strict integer `quantity > 0`,
    and `Decimal` financial precision matching PostgreSQL `NUMERIC(14, 3)`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    line_no: int
    external_item_id: Optional[str] = None
    item_name: str
    item_description: Optional[str] = None
    unit_price: Decimal
    quantity: int
    line_total: Decimal
    options: Optional[tuple[CanonicalItemOption, ...]] = None

    @field_validator("line_no", mode="before")
    @classmethod
    def _validate_line_no(cls, value: Any) -> int:
        return validate_strict_int(value, field_name="line_no", min_value=1)

    @field_validator("external_item_id", mode="before")
    @classmethod
    def _validate_external_item_id(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        return validate_nonempty_trimmed_str(value, field_name="external_item_id", max_length=128)

    @field_validator("item_name", mode="before")
    @classmethod
    def _validate_item_name(cls, value: Any) -> str:
        return validate_nonempty_trimmed_str(value, field_name="item_name", max_length=255)

    @field_validator("item_description", mode="before")
    @classmethod
    def _validate_item_description(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("'item_description' must be a string or None.")
        if "\x00" in value:
            raise ValueError("'item_description' must not contain NUL bytes.")
        return value

    @field_validator("unit_price", mode="before")
    @classmethod
    def _validate_unit_price(cls, value: Any) -> Decimal:
        return validate_numeric_14_3(value, field_name="unit_price", allow_negative=False)

    @field_validator("quantity", mode="before")
    @classmethod
    def _validate_quantity(cls, value: Any) -> int:
        return validate_strict_int(value, field_name="quantity", min_value=1)

    @field_validator("line_total", mode="before")
    @classmethod
    def _validate_line_total(cls, value: Any) -> Decimal:
        return validate_numeric_14_3(value, field_name="line_total", allow_negative=False)

    @field_validator("options", mode="before")
    @classmethod
    def _validate_options(cls, value: Any) -> Optional[tuple[Any, ...]]:
        if value is None:
            return None
        if isinstance(value, (list, tuple)):
            return tuple(value)
        raise ValueError("'options' must be a sequence of CanonicalItemOption or None.")


# =============================================================================
# 3. CanonicalEvent (Adapter Output -> Stored in processing_jobs.canonical_event)
# =============================================================================


class CanonicalEvent(BaseModel):
    """
    Immutable, timezone-agnostic adapter output (`Pipeline §11.2`, `MP-1`).

    Strict Boundary Guarantees:
    - Carries `source_status_raw` ONLY — NEVER a canonical status.
    - Carries `SourceTimestampValue` fields — NEVER assumes a timezone.
    - Does NOT contain `branch_id`, `tenant_id`, `source_id`, `integration_id`, or `content_hash`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    schema_version: int = 1
    kind: EventKind
    source_code: str
    external_store_id: str
    external_order_id: str
    external_event_id: Optional[str] = None
    event_time: SourceTimestampValue
    source_status_raw: Optional[str] = None
    # Single freshness token (at most one non-null)
    source_version: Optional[int] = None
    source_updated_at: Optional[SourceTimestampValue] = None
    # Order payload fields (populated on ORDER_UPSERT)
    placed_at: Optional[SourceTimestampValue] = None
    currency: Optional[str] = None
    total_amount: Optional[Decimal] = None
    subtotal_amount: Optional[Decimal] = None
    discount_total: Optional[Decimal] = None
    delivery_fee: Optional[Decimal] = None
    tax_total: Optional[Decimal] = None
    items: tuple[CanonicalOrderItem, ...] = ()
    cancelled_at: Optional[SourceTimestampValue] = None
    cancel_reason_raw: Optional[str] = None
    has_quality_warning: bool = False
    source_extras: Optional[Mapping[str, Any]] = None

    @field_validator("schema_version", mode="before")
    @classmethod
    def _validate_schema_version(cls, value: Any) -> int:
        return validate_strict_int(value, field_name="schema_version", min_value=1)

    @field_validator("source_code", mode="before")
    @classmethod
    def _validate_source_code(cls, value: Any) -> str:
        return validate_nonempty_trimmed_str(value, field_name="source_code", max_length=50)

    @field_validator("external_store_id", mode="before")
    @classmethod
    def _validate_external_store_id(cls, value: Any) -> str:
        return validate_nonempty_trimmed_str(value, field_name="external_store_id", max_length=150)

    @field_validator("external_order_id", mode="before")
    @classmethod
    def _validate_external_order_id(cls, value: Any) -> str:
        return validate_nonempty_trimmed_str(value, field_name="external_order_id", max_length=128)

    @field_validator("external_event_id", mode="before")
    @classmethod
    def _validate_external_event_id(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        return validate_nonempty_trimmed_str(value, field_name="external_event_id")

    @field_validator("source_status_raw", mode="before")
    @classmethod
    def _validate_source_status_raw(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("'source_status_raw' must be a string or None.")
        cleaned = value.strip()
        return cleaned if cleaned else None

    @field_validator("source_version", mode="before")
    @classmethod
    def _validate_source_version(cls, value: Any) -> Optional[int]:
        if value is None:
            return None
        return validate_strict_int(value, field_name="source_version", min_value=1)

    @field_validator("currency", mode="before")
    @classmethod
    def _validate_currency(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        return validate_iso_currency(value, field_name="currency")

    @field_validator(
        "total_amount",
        "subtotal_amount",
        "discount_total",
        "delivery_fee",
        "tax_total",
        mode="before",
    )
    @classmethod
    def _validate_optional_money(cls, value: Any, info: Any) -> Optional[Decimal]:
        if value is None:
            return None
        return validate_numeric_14_3(value, field_name=str(info.field_name), allow_negative=False)

    @field_validator("items", mode="before")
    @classmethod
    def _validate_items_seq(cls, value: Any) -> tuple[Any, ...]:
        if value is None:
            return ()
        if isinstance(value, (list, tuple)):
            return tuple(value)
        raise ValueError("'items' must be a sequence of CanonicalOrderItem.")

    @field_validator("source_extras", mode="before")
    @classmethod
    def _validate_extras(cls, value: Any) -> Optional[dict[str, Any]]:
        return _validate_source_extras_object(value)

    @field_validator("source_extras", mode="after")
    @classmethod
    def _freeze_extras(cls, value: Optional[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
        if value is None:
            return None
        return _freeze_json_value(value)

    @field_serializer("source_extras")
    def _serialize_extras(self, value: Optional[Mapping[str, Any]]) -> Optional[dict[str, Any]]:
        if value is None:
            return None
        return _thaw_json_value(value)

    @model_validator(mode="after")
    def _validate_cross_field_invariants(self) -> "CanonicalEvent":
        if self.source_version is not None and self.source_updated_at is not None:
            raise ValueError(
                "At most one freshness token ('source_version' OR 'source_updated_at') may be set."
            )
        if self.items:
            line_nos = [item.line_no for item in self.items]
            if len(line_nos) != len(set(line_nos)):
                raise ValueError("Duplicate 'line_no' detected in CanonicalEvent.items.")
        return self


# =============================================================================
# 4. SourceConfigSnapshot (Single Consistent Query Snapshot in T2 — MP-3)
# =============================================================================


class SourceConfigSnapshot(BaseModel):
    """
    Immutable snapshot of `public.source_configs` plus active `source_status_mapping_entries`.

    Matches `ERD v0.1.6-draft §5.2 Table 15` and `Migration 002` literally:
    - Freshness fields: `freshness_mode`, `require_freshness_token`, `latest_snapshot_guaranteed`
      (per `UD-P2-07 Option A`, `require_freshness_token=False` and `latest_snapshot_guaranteed=True`
      never permit overwriting changed content on an existing order when incoming freshness token is NULL).
    - Timezone field: `declared_timezone` (immutable after first `Raw Event` per `UD-P2-05 Option A`).
    - Six clock-skew bounds (`v1.1 §10`, `ck_source_configs_skew_bounds`).
    - Active status mapping pointer & read-only `status_mappings` table (`MP-3`).
    """

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    source_id: uuid.UUID
    freshness_mode: FreshnessMode
    require_freshness_token: bool = False
    latest_snapshot_guaranteed: bool = False
    declared_timezone: Optional[str] = None
    # Six clock-skew bounds matching Migration 002 defaults & `ck_source_configs_skew_bounds`
    max_future_skew_seconds: int = 300
    max_past_placed_skew_seconds: int = 300
    late_arrival_warn_seconds: int = 86400
    skew_monitor_window_size: int = 50
    skew_alert_upper_ms: int = 600000
    skew_alert_lower_ms: int = -300000
    # Active status mapping snapshot (`MP-3`)
    active_mapping_version: Optional[int] = None
    status_mappings: Mapping[str, CanonicalOrderStatus] = Field(
        default_factory=lambda: MappingProxyType({})
    )

    @field_validator("declared_timezone", mode="before")
    @classmethod
    def _validate_declared_timezone(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        tz_name = validate_nonempty_trimmed_str(value, field_name="declared_timezone", max_length=64)
        try:
            ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
            raise ValueError(f"Unknown IANA timezone '{tz_name}' for declared_timezone.") from exc
        return tz_name

    @field_validator("active_mapping_version", mode="before")
    @classmethod
    def _validate_active_mapping_version(cls, value: Any) -> Optional[int]:
        if value is None:
            return None
        return validate_strict_int(value, field_name="active_mapping_version", min_value=1)

    @field_validator(
        "max_future_skew_seconds",
        "max_past_placed_skew_seconds",
        "late_arrival_warn_seconds",
        mode="before",
    )
    @classmethod
    def _validate_nonneg_skew_int(cls, value: Any, info: Any) -> int:
        return validate_strict_int(value, field_name=str(info.field_name), min_value=0)

    @field_validator("skew_monitor_window_size", mode="before")
    @classmethod
    def _validate_window_size(cls, value: Any) -> int:
        return validate_strict_int(value, field_name="skew_monitor_window_size", min_value=1)

    @field_validator("skew_alert_upper_ms", mode="before")
    @classmethod
    def _validate_upper_ms(cls, value: Any) -> int:
        return validate_strict_int(value, field_name="skew_alert_upper_ms", min_value=1)

    @field_validator("skew_alert_lower_ms", mode="before")
    @classmethod
    def _validate_lower_ms(cls, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("'skew_alert_lower_ms' must be an integer.")
        if value >= 0:
            raise ValueError(f"'skew_alert_lower_ms' must be < 0, got {value}.")
        return value

    @field_validator("status_mappings", mode="before")
    @classmethod
    def _validate_status_mappings(cls, value: Any) -> dict[str, CanonicalOrderStatus]:
        if value is None:
            return {}
        if not isinstance(value, Mapping):
            raise ValueError("'status_mappings' must be a mapping of source_status_raw -> canonical_status.")
        cleaned: dict[str, CanonicalOrderStatus] = {}
        allowed = set(CANONICAL_ORDER_STATUSES)
        for raw_key, canonical_val in value.items():
            key_str = validate_nonempty_trimmed_str(raw_key, field_name="status_mappings.key")
            if not isinstance(canonical_val, str) or canonical_val not in allowed:
                raise ValueError(
                    f"Invalid canonical status {canonical_val!r} for raw status {key_str!r}. "
                    f"Must be one of {CANONICAL_ORDER_STATUSES}."
                )
            cleaned[key_str] = canonical_val  # type: ignore[assignment]
        return cleaned

    @field_validator("status_mappings", mode="after")
    @classmethod
    def _freeze_status_mappings(
        cls, value: Mapping[str, CanonicalOrderStatus]
    ) -> Mapping[str, CanonicalOrderStatus]:
        if isinstance(value, MappingProxyType):
            return value
        return MappingProxyType(dict(value))

    @field_serializer("status_mappings")
    def _serialize_status_mappings(
        self, value: Mapping[str, CanonicalOrderStatus]
    ) -> dict[str, str]:
        return dict(value)

    @model_validator(mode="after")
    def _validate_mapping_version_coupling(self) -> "SourceConfigSnapshot":
        if self.active_mapping_version is None and len(self.status_mappings) > 0:
            raise ValueError(
                "'status_mappings' must be empty when 'active_mapping_version' is None."
            )
        return self


# =============================================================================
# 5. NormalizedCanonicalEvent (Contract Validator Output — UTC, NO branch_id / hash)
# =============================================================================


class NormalizedCanonicalEvent(BaseModel):
    """
    Immutable output of the pure `Contract Validator` in `T2` (`MP-5`).

    Strict Boundary Guarantees:
    - All timestamps (`event_time`, `placed_at`, `source_updated_at`, `cancelled_at`)
      are strictly normalized to timezone-aware `UTC datetime`.
    - Enforces `source_status_raw` presence for `STATUS_CHANGE` and order payload completeness
      for `ORDER_UPSERT`.
    - Does NOT contain `branch_id` and NEVER calculates or stores final `content_hash`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    schema_version: int = 1
    kind: EventKind
    source_code: str
    external_store_id: str
    external_order_id: str
    external_event_id: Optional[str] = None
    event_time: datetime
    source_status_raw: Optional[str] = None
    source_version: Optional[int] = None
    source_updated_at: Optional[datetime] = None
    placed_at: Optional[datetime] = None
    currency: Optional[str] = None
    total_amount: Optional[Decimal] = None
    subtotal_amount: Optional[Decimal] = None
    discount_total: Optional[Decimal] = None
    delivery_fee: Optional[Decimal] = None
    tax_total: Optional[Decimal] = None
    items: tuple[CanonicalOrderItem, ...] = ()
    cancelled_at: Optional[datetime] = None
    cancel_reason_raw: Optional[str] = None
    has_quality_warning: bool = False
    source_extras: Optional[Mapping[str, Any]] = None

    @field_validator("schema_version", mode="before")
    @classmethod
    def _validate_schema_version(cls, value: Any) -> int:
        return validate_strict_int(value, field_name="schema_version", min_value=1)

    @field_validator("source_code", mode="before")
    @classmethod
    def _validate_source_code(cls, value: Any) -> str:
        return validate_nonempty_trimmed_str(value, field_name="source_code", max_length=50)

    @field_validator("external_store_id", mode="before")
    @classmethod
    def _validate_external_store_id(cls, value: Any) -> str:
        return validate_nonempty_trimmed_str(value, field_name="external_store_id", max_length=150)

    @field_validator("external_order_id", mode="before")
    @classmethod
    def _validate_external_order_id(cls, value: Any) -> str:
        return validate_nonempty_trimmed_str(value, field_name="external_order_id", max_length=128)

    @field_validator("external_event_id", mode="before")
    @classmethod
    def _validate_external_event_id(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        return validate_nonempty_trimmed_str(value, field_name="external_event_id")

    @field_validator("event_time", mode="before")
    @classmethod
    def _validate_event_time(cls, value: Any) -> datetime:
        return validate_strict_utc_datetime(value, field_name="event_time")

    @field_validator("source_updated_at", "placed_at", "cancelled_at", mode="before")
    @classmethod
    def _validate_optional_utc(cls, value: Any, info: Any) -> Optional[datetime]:
        if value is None:
            return None
        return validate_strict_utc_datetime(value, field_name=str(info.field_name))

    @field_validator("source_status_raw", mode="before")
    @classmethod
    def _validate_source_status_raw(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("'source_status_raw' must be a string or None.")
        cleaned = value.strip()
        return cleaned if cleaned else None

    @field_validator("source_version", mode="before")
    @classmethod
    def _validate_source_version(cls, value: Any) -> Optional[int]:
        if value is None:
            return None
        return validate_strict_int(value, field_name="source_version", min_value=1)

    @field_validator("currency", mode="before")
    @classmethod
    def _validate_currency(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        return validate_iso_currency(value, field_name="currency")

    @field_validator(
        "total_amount",
        "subtotal_amount",
        "discount_total",
        "delivery_fee",
        "tax_total",
        mode="before",
    )
    @classmethod
    def _validate_optional_money(cls, value: Any, info: Any) -> Optional[Decimal]:
        if value is None:
            return None
        return validate_numeric_14_3(value, field_name=str(info.field_name), allow_negative=False)

    @field_validator("items", mode="before")
    @classmethod
    def _validate_items_seq(cls, value: Any) -> tuple[Any, ...]:
        if value is None:
            return ()
        if isinstance(value, (list, tuple)):
            return tuple(value)
        raise ValueError("'items' must be a sequence of CanonicalOrderItem.")

    @field_validator("source_extras", mode="before")
    @classmethod
    def _validate_extras(cls, value: Any) -> Optional[dict[str, Any]]:
        return _validate_source_extras_object(value)

    @field_validator("source_extras", mode="after")
    @classmethod
    def _freeze_extras(cls, value: Optional[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
        if value is None:
            return None
        return _freeze_json_value(value)

    @field_serializer("source_extras")
    def _serialize_extras(self, value: Optional[Mapping[str, Any]]) -> Optional[dict[str, Any]]:
        if value is None:
            return None
        return _thaw_json_value(value)

    @model_validator(mode="after")
    def _validate_kind_and_freshness_rules(self) -> "NormalizedCanonicalEvent":
        if self.source_version is not None and self.source_updated_at is not None:
            raise ValueError(
                "At most one freshness token ('source_version' OR 'source_updated_at') may be set."
            )

        if self.kind == "STATUS_CHANGE":
            if self.source_status_raw is None:
                raise ValueError(
                    "STATUS_CHANGE requires a non-empty 'source_status_raw' (MISSING_REQUIRED_STATUS)."
                )
        elif self.kind == "ORDER_UPSERT":
            if self.placed_at is None:
                raise ValueError("ORDER_UPSERT requires UTC 'placed_at'.")
            if self.currency is None:
                raise ValueError("ORDER_UPSERT requires ISO-4217 'currency'.")
            if self.total_amount is None:
                raise ValueError("ORDER_UPSERT requires 'total_amount'.")
            if len(self.items) < 1:
                raise ValueError("ORDER_UPSERT requires at least one CanonicalOrderItem.")
            line_nos = [item.line_no for item in self.items]
            if len(line_nos) != len(set(line_nos)):
                raise ValueError("Duplicate 'line_no' detected in NormalizedCanonicalEvent.items.")

        return self


# =============================================================================
# 6. ResolvedEvent (T2 Handoff After Branch Resolver & Status Mapper -> Order Mgmt)
# =============================================================================


class ResolvedEvent(BaseModel):
    """
    Immutable, fully resolved event delivered to `Order Management` inside `T2` (`Pipeline §11.2`).

    Carries the trusted identity context `(tenant_id, branch_id, source_id, integration_id)` and
    optional DB-authoritative `trusted_external_store_id` (populated from `bpm.external_store_id`
    upon successful `resolve_branch()`, kept optional for backward compatibility), normalized UTC
    event, consistent `SourceConfigSnapshot`, optional mapped canonical status with
    `mapping_version`, traceability references, and verified `ordering_key`.

    Note: Final `content_hash v1` is computed downstream by `Order Management` (Slice 5) after `L1`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: uuid.UUID
    branch_id: uuid.UUID
    source_id: uuid.UUID
    integration_id: uuid.UUID
    trusted_external_store_id: Optional[str] = None
    event: NormalizedCanonicalEvent
    source_config: SourceConfigSnapshot
    canonical_status: Optional[CanonicalOrderStatus] = None
    mapping_version: Optional[int] = None
    raw_event_id: uuid.UUID
    job_id: uuid.UUID
    event_ordinal: int
    received_at: datetime
    ordering_key: str

    @field_validator("trusted_external_store_id", mode="before")
    @classmethod
    def _validate_trusted_external_store_id(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("'trusted_external_store_id' must be a string or None.")
        if "\x00" in value:
            raise ValueError("'trusted_external_store_id' must not contain NUL bytes.")
        cleaned = value.strip()
        if not cleaned:
            return None
        return validate_nonempty_trimmed_str(
            cleaned,
            field_name="trusted_external_store_id",
            max_length=150,
        )

    @field_validator("mapping_version", mode="before")
    @classmethod
    def _validate_mapping_version(cls, value: Any) -> Optional[int]:
        if value is None:
            return None
        return validate_strict_int(value, field_name="mapping_version", min_value=1)

    @field_validator("event_ordinal", mode="before")
    @classmethod
    def _validate_event_ordinal(cls, value: Any) -> int:
        return validate_strict_int(value, field_name="event_ordinal", min_value=0)

    @field_validator("received_at", mode="before")
    @classmethod
    def _validate_received_at(cls, value: Any) -> datetime:
        return validate_strict_utc_datetime(value, field_name="received_at")

    @field_validator("ordering_key", mode="before")
    @classmethod
    def _validate_ordering_key_str(cls, value: Any) -> str:
        return validate_nonempty_trimmed_str(
            value, field_name="ordering_key", max_length=MAX_ORDERING_KEY_LENGTH
        )

    @model_validator(mode="after")
    def _validate_resolved_invariants(self) -> "ResolvedEvent":
        if self.source_config.source_id != self.source_id:
            raise ValueError(
                f"source_config.source_id ({self.source_config.source_id}) does not match "
                f"ResolvedEvent.source_id ({self.source_id})."
            )

        if (self.canonical_status is None) != (self.mapping_version is None):
            raise ValueError(
                "'canonical_status' and 'mapping_version' must either both be set or both be None."
            )

        if self.event.kind == "STATUS_CHANGE" and self.canonical_status is None:
            raise ValueError(
                "STATUS_CHANGE ResolvedEvent requires mapped 'canonical_status' and 'mapping_version'."
            )

        if self.event.source_status_raw is not None and self.canonical_status is None:
            raise ValueError(
                "ResolvedEvent with non-null 'source_status_raw' requires mapped 'canonical_status'."
            )

        if self.event.source_status_raw is None and self.canonical_status is not None:
            raise ValueError(
                "ResolvedEvent with NULL 'source_status_raw' must not carry a fabricated 'canonical_status'."
            )

        expected_key = build_ordering_key(
            self.tenant_id,
            self.source_id,
            self.integration_id,
            self.event.external_order_id,
        )
        if self.ordering_key != expected_key:
            raise ValueError(
                f"ResolvedEvent.ordering_key ({self.ordering_key!r}) does not match "
                f"canonical ordering key ({expected_key!r})."
            )

        return self


# =============================================================================
# 7. ApplyResult (Dual-Path Evaluation + Atomic Gate Output — UD-P2-06 B / UD-P2-07 A)
# =============================================================================


class ApplyResult(BaseModel):
    """
    Immutable outcome returned by `Order Management` (`Pipeline §11.4`, `UD-P2-06 Option B`,
    `UD-P2-07 Option A`).

    Preserves independent `Content Processing Path` and `Status Processing Path` outcomes
    alongside the resolved atomic job outcome compatible with `Migration 002`
    (`ck_jobs_last_outcome_values`).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    # Resolved atomic job outcome (strictly in Migration 002 `ck_jobs_last_outcome_values`)
    outcome: ApplyResultOutcome
    order_id: Optional[uuid.UUID] = None
    ignored_reason: Optional[str] = None
    warnings: tuple[str, ...] = ()
    review_required: bool = False
    review_reason: Optional[str] = None
    order_created: bool = False
    requires_order_core_rollback: bool = False

    # Independent Content Processing Path details
    content_outcome: Optional[ContentPathOutcome] = None
    content_reason: Optional[str] = None
    revision_no: Optional[int] = None

    # Independent Status Processing Path details
    status_outcome: Optional[StatusPathOutcome] = None
    status_reason: Optional[str] = None
    mapping_version_used: Optional[int] = None

    @field_validator("revision_no", "mapping_version_used", mode="before")
    @classmethod
    def _validate_optional_pos_int(cls, value: Any, info: Any) -> Optional[int]:
        if value is None:
            return None
        return validate_strict_int(value, field_name=str(info.field_name), min_value=1)

    @field_validator("warnings", mode="before")
    @classmethod
    def _validate_warnings(cls, value: Any) -> tuple[str, ...]:
        if value is None:
            return ()
        if isinstance(value, (list, tuple)):
            return tuple(
                validate_nonempty_trimmed_str(item, field_name="warnings[]")
                for item in value
            )
        raise ValueError("'warnings' must be a sequence of non-empty strings.")

    @field_validator(
        "ignored_reason",
        "review_reason",
        "content_reason",
        "status_reason",
        mode="before",
    )
    @classmethod
    def _validate_optional_reason(cls, value: Any, info: Any) -> Optional[str]:
        if value is None:
            return None
        return validate_nonempty_trimmed_str(value, field_name=str(info.field_name), max_length=64)

    @model_validator(mode="after")
    def _validate_outcome_and_atomic_gate_invariants(self) -> "ApplyResult":
        # 1. Strict compatibility with Migration 002 `ck_jobs_last_outcome_values`
        if self.outcome not in APPLY_RESULT_OUTCOME_VALUES or self.outcome not in JOB_LAST_OUTCOME_VALUES:
            raise ValueError(f"Unsupported ApplyResult.outcome: {self.outcome!r}")

        # 2. UD-P2-06 Option B atomic SAVEPOINT rollback coupling:
        #    ONLY `NEEDS_REVIEW` and `REJECTED_CONFLICT` trigger `ROLLBACK TO SAVEPOINT`.
        #    `STATUS_RECORDED_ONLY` is explicitly a SUCCEEDED outcome and MUST NOT trigger rollback.
        expected_rollback = self.outcome in {"NEEDS_REVIEW", "REJECTED_CONFLICT"}
        if self.requires_order_core_rollback != expected_rollback:
            raise ValueError(
                f"requires_order_core_rollback must be {expected_rollback} for outcome={self.outcome!r} "
                "(UD-P2-06 Option B)."
            )

        # 3. Review coupling (`NEEDS_REVIEW` requires explicit `review_required=True` and `review_reason`)
        if self.outcome == "NEEDS_REVIEW":
            if not self.review_required or not self.review_reason:
                raise ValueError(
                    "ApplyResult with outcome='NEEDS_REVIEW' requires review_required=True and non-empty review_reason."
                )
        else:
            if self.review_required:
                raise ValueError(
                    f"review_required=True is only valid when outcome='NEEDS_REVIEW', got outcome={self.outcome!r}."
                )
            if self.review_reason is not None:
                raise ValueError(
                    f"review_reason must be None when outcome={self.outcome!r}."
                )

        # 4. REJECTED_CONFLICT requires an explicit conflict reason
        if self.outcome == "REJECTED_CONFLICT":
            if self.ignored_reason is None and self.content_reason is None:
                raise ValueError(
                    "ApplyResult with outcome='REJECTED_CONFLICT' requires 'ignored_reason' or 'content_reason'."
                )

        # 5. CREATED & ORDER_NOT_FOUND coupling
        if self.order_created:
            if self.outcome != "CREATED" or self.order_id is None:
                raise ValueError(
                    "order_created=True requires outcome='CREATED' and a non-null order_id."
                )
        if self.outcome == "CREATED" and not self.order_created:
            raise ValueError("outcome='CREATED' requires order_created=True.")
        if self.outcome == "ORDER_NOT_FOUND":
            if self.order_id is not None or self.order_created:
                raise ValueError(
                    "outcome='ORDER_NOT_FOUND' must have order_id=None and order_created=False."
                )

        # 6. UD-P2-06 Option B cross-field consistency across Content & Status paths:
        #    - Priority order: REJECTED_CONFLICT > NEEDS_REVIEW > succeeded outcomes.
        #    - Any path ending in REJECTED_CONFLICT or NEEDS_REVIEW MUST trigger atomic rollback
        #      and can NEVER resolve to a partial SUCCEEDED outcome.
        #    - Independent valid Status outcomes on DUPLICATE_IGNORED / STALE_UPDATE content MUST
        #      NOT be silently dropped to DUPLICATE_IGNORED.
        if self.content_outcome == "REJECTED_CONFLICT":
            if self.outcome != "REJECTED_CONFLICT":
                raise ValueError(
                    "UD-P2-06 Option B violation: content_outcome='REJECTED_CONFLICT' dominates "
                    f"and must resolve to outcome='REJECTED_CONFLICT', got outcome={self.outcome!r}."
                )
        elif self.content_outcome == "NEEDS_REVIEW" or self.status_outcome == "NEEDS_REVIEW":
            if self.outcome != "NEEDS_REVIEW":
                raise ValueError(
                    "UD-P2-06 Option B violation: NEEDS_REVIEW on either path must resolve to "
                    f"outcome='NEEDS_REVIEW' with atomic SAVEPOINT rollback, got outcome={self.outcome!r}."
                )

        # 7. ORDER_NOT_FOUND cross-field consistency (`STATUS_CHANGE` only)
        if self.status_outcome == "ORDER_NOT_FOUND":
            if self.content_outcome is not None or self.outcome != "ORDER_NOT_FOUND":
                raise ValueError(
                    "status_outcome='ORDER_NOT_FOUND' requires content_outcome=None and "
                    f"outcome='ORDER_NOT_FOUND', got content_outcome={self.content_outcome!r}, "
                    f"outcome={self.outcome!r}."
                )
        if self.outcome == "ORDER_NOT_FOUND":
            if self.content_outcome is not None or self.status_outcome not in (None, "ORDER_NOT_FOUND"):
                raise ValueError(
                    "outcome='ORDER_NOT_FOUND' requires content_outcome=None and "
                    f"status_outcome in (None, 'ORDER_NOT_FOUND'), got "
                    f"content_outcome={self.content_outcome!r}, status_outcome={self.status_outcome!r}."
                )

        # 8. CREATED & Invariant I10 / Dual-path succeeded outcome coupling:
        #    - On rolled-back SAVEPOINT (`requires_order_core_rollback=True`), no revision persists.
        #    - On committed CREATED, outcome MUST be 'CREATED' (and vice versa).
        #    - On committed UPDATED content replacement, final outcome MUST be 'UPDATED'
        #      (never overridden by STATUS_APPLIED / STATUS_RECORDED_ONLY) and revision_no >= 1.
        #    - On DUPLICATE_IGNORED content (including STALE_UPDATE), an independent STATUS_APPLIED
        #      or STATUS_RECORDED_ONLY status path MUST surface in `outcome`.
        if self.requires_order_core_rollback:
            if self.revision_no is not None:
                raise ValueError(
                    "revision_no must be None when requires_order_core_rollback=True (SAVEPOINT rolled back)."
                )
        else:
            if self.content_outcome == "CREATED":
                if self.outcome != "CREATED":
                    raise ValueError(
                        f"Committed content_outcome='CREATED' must resolve to outcome='CREATED', "
                        f"got outcome={self.outcome!r}."
                    )
            if self.outcome == "CREATED" and self.content_outcome not in (None, "CREATED"):
                raise ValueError(
                    f"outcome='CREATED' cannot pair with content_outcome={self.content_outcome!r}."
                )

            if self.content_outcome == "UPDATED":
                if self.outcome != "UPDATED":
                    raise ValueError(
                        f"Invariant I10 violation: committed content_outcome='UPDATED' must resolve to "
                        f"outcome='UPDATED', got outcome={self.outcome!r}."
                    )
                if self.revision_no is None:
                    raise ValueError(
                        "Invariant I10 violation: committed content_outcome='UPDATED' requires revision_no >= 1."
                    )
            if self.outcome == "UPDATED":
                if self.content_outcome not in (None, "UPDATED"):
                    raise ValueError(
                        f"Invariant I10 violation: outcome='UPDATED' cannot pair with "
                        f"content_outcome={self.content_outcome!r}."
                    )
                if self.revision_no is None:
                    raise ValueError(
                        "Invariant I10 violation: outcome='UPDATED' requires revision_no >= 1."
                    )

            if self.content_outcome == "DUPLICATE_IGNORED":
                if self.status_outcome == "STATUS_APPLIED" and self.outcome != "STATUS_APPLIED":
                    raise ValueError(
                        "Dual-path violation: content_outcome='DUPLICATE_IGNORED' with "
                        f"status_outcome='STATUS_APPLIED' must resolve to outcome='STATUS_APPLIED', "
                        f"got outcome={self.outcome!r}."
                    )
                if self.status_outcome == "STATUS_RECORDED_ONLY" and self.outcome != "STATUS_RECORDED_ONLY":
                    raise ValueError(
                        "Dual-path violation: content_outcome='DUPLICATE_IGNORED' with "
                        "status_outcome='STATUS_RECORDED_ONLY' must resolve to "
                        f"outcome='STATUS_RECORDED_ONLY', got outcome={self.outcome!r}."
                    )
                if self.status_outcome in {"NONE", "DUPLICATE_IGNORED"} and self.outcome != "DUPLICATE_IGNORED":
                    raise ValueError(
                        "Dual-path violation: content_outcome='DUPLICATE_IGNORED' with "
                        f"status_outcome={self.status_outcome!r} must resolve to "
                        f"outcome='DUPLICATE_IGNORED', got outcome={self.outcome!r}."
                    )
            elif self.content_outcome is None:
                if self.status_outcome in {"STATUS_APPLIED", "STATUS_RECORDED_ONLY", "DUPLICATE_IGNORED"}:
                    if self.outcome != self.status_outcome:
                        raise ValueError(
                            f"Single-path STATUS_CHANGE violation: status_outcome={self.status_outcome!r} "
                            f"must match outcome, got outcome={self.outcome!r}."
                        )

        return self

    def to_job_state(self) -> JobState:
        """Maps `ApplyResult.outcome` strictly to a valid `processing_jobs.state` (`Migration 002`)."""
        if self.outcome in {
            "CREATED",
            "UPDATED",
            "DUPLICATE_IGNORED",
            "STATUS_APPLIED",
            "STATUS_RECORDED_ONLY",
        }:
            return "SUCCEEDED"
        if self.outcome == "ORDER_NOT_FOUND":
            return "WAITING_FOR_ORDER"
        if self.outcome == "REJECTED_CONFLICT":
            return "REJECTED"
        return "NEEDS_REVIEW"


__all__ = [
    "MAX_SOURCE_EXTRAS_BYTES",
    "MAX_ORDERING_KEY_LENGTH",
    "ContentPathOutcome",
    "StatusPathOutcome",
    "SourceTimestampValue",
    "CanonicalItemOption",
    "CanonicalOrderItem",
    "CanonicalEvent",
    "SourceConfigSnapshot",
    "NormalizedCanonicalEvent",
    "ResolvedEvent",
    "ApplyResult",
    "resolve_source_timestamp_to_utc",
    "build_ordering_key",
]
