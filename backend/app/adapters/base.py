"""
ORDURA Partner Adapter Base Contract & Pure Parsing Utilities (Slice 2 — MP-1).

Design Guardrails:
- Pure, stateless, deterministic, and strictly timezone-neutral.
- Zero database, network, environment, filesystem, clock, RNG, or hashing dependencies.
- Enforces A2 all-or-nothing parsing with exact `ParseError` reason codes:
  `PARSE_ERROR`, `MISSING_FIELD`, and `UNSUPPORTED_EVENT`.
- Enforces explicit recursive Allowlist extraction for `source_extras` (Decision 2).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from decimal import Decimal
import json
import re
from typing import Any, Mapping, Optional

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from backend.app.core.exceptions import ParseError
from backend.app.schemas.common import (
    validate_nonempty_trimmed_str,
    validate_numeric_14_3,
    validate_strict_int,
)
from backend.app.schemas.ingestion import CanonicalEvent, SourceTimestampValue

# Trailing explicit ISO-8601 UTC offset pattern (`Z`/`z` or `±HH:MM[:SS[.ffffff]]`).
# Used solely to detect whether the source string ALREADY carries an offset —
# adapters NEVER invent, mutate, or assume any timezone or offset (Decision 1).
_EXPLICIT_OFFSET_SUFFIX_RE = re.compile(
    r"(?:[Zz]|[+-]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?)$"
)

# Defense-in-depth PII key markers blocked even against accidental misconfiguration.
_BLOCKED_PII_KEY_FRAGMENTS: tuple[str, ...] = (
    "customer",
    "buyer",
    "recipient",
    "phone",
    "mobile",
    "email",
    "address",
    "street",
    "full_name",
    "first_name",
    "last_name",
    "passport",
    "national_id",
    "iban",
    "card_",
)


class AdapterParseContext(BaseModel):
    """
    Immutable, minimal routing context passed to `BasePartnerAdapter.parse()`.

    Strictly limited to non-sensitive static metadata (`source_code`, `adapter_name`).
    Never carries tenant/branch identifiers, database handles, credentials, or
    source timezone configuration (`MP-1`).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_code: str
    adapter_name: str

    @field_validator("source_code", mode="before")
    @classmethod
    def _validate_source_code(cls, value: Any) -> str:
        return validate_nonempty_trimmed_str(value, field_name="source_code", max_length=50)

    @field_validator("adapter_name", mode="before")
    @classmethod
    def _validate_adapter_name(cls, value: Any) -> str:
        return validate_nonempty_trimmed_str(value, field_name="adapter_name", max_length=100)


class BasePartnerAdapter(ABC):
    """Abstract pure contract for delivery partner payload adapters (`MP-1`)."""

    @property
    @abstractmethod
    def adapter_name(self) -> str:
        """Stable registry identifier matching `delivery_partners.adapter_name`."""

    @property
    @abstractmethod
    def adapter_version(self) -> str:
        """Semantic version of this adapter implementation (e.g. `'1.0.0'`)."""

    @abstractmethod
    def parse(self, raw_bytes: bytes, context: AdapterParseContext) -> list[CanonicalEvent]:
        """
        Deterministically transforms `raw_bytes` into a list of `CanonicalEvent` objects.

        Enforces A2 all-or-nothing semantics: either all events in the payload are parsed
        successfully in deterministic order, or a classified `ParseError` is raised.
        """


def validate_parse_context(
    context: Any,
    *,
    expected_adapter_name: str,
) -> AdapterParseContext:
    """Validates `context` type and ensures `context.adapter_name` matches this adapter."""
    if not isinstance(context, AdapterParseContext):
        raise ParseError(
            "Invalid adapter parse context: expected AdapterParseContext.",
            reason_code="PARSE_ERROR",
        )
    if context.adapter_name != expected_adapter_name:
        raise ParseError(
            f"Adapter context mismatch: expected '{expected_adapter_name}', "
            f"got '{context.adapter_name}'.",
            reason_code="PARSE_ERROR",
        )
    return context


def _reject_non_finite_json_constant(token: str) -> Any:
    """Rejects non-standard JSON numeric constants (`NaN`, `Infinity`, `-Infinity`)."""
    raise ParseError(
        f"Non-finite JSON numeric constant '{token}' is not permitted.",
        reason_code="PARSE_ERROR",
    )


def decode_json_object_bytes(raw_bytes: bytes) -> dict[str, Any]:
    """
    Decodes strict UTF-8 JSON bytes into a top-level JSON object using `parse_float=Decimal`
    and rejecting `NaN`/`Infinity`/`-Infinity`.
    """
    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise ParseError(
            "Adapter input 'raw_bytes' must be bytes.",
            reason_code="PARSE_ERROR",
        )
    if len(raw_bytes) == 0:
        raise ParseError(
            "Adapter input 'raw_bytes' must not be empty.",
            reason_code="PARSE_ERROR",
        )
    try:
        decoded_text = bytes(raw_bytes).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ParseError(
            "Adapter input is not valid UTF-8.",
            reason_code="PARSE_ERROR",
        ) from exc

    try:
        parsed = json.loads(
            decoded_text,
            parse_float=Decimal,
            parse_constant=_reject_non_finite_json_constant,
        )
    except ParseError:
        raise
    except (ValueError, TypeError) as exc:
        raise ParseError(
            "Adapter input is not valid JSON.",
            reason_code="PARSE_ERROR",
        ) from exc

    if not isinstance(parsed, dict):
        raise ParseError(
            "Top-level adapter JSON payload must be a JSON object.",
            reason_code="PARSE_ERROR",
        )
    return parsed


def require_mapping(mapping: Mapping[str, Any], key: str, *, path: str) -> dict[str, Any]:
    """Extracts a required nested JSON object (`MISSING_FIELD` if absent, `PARSE_ERROR` if wrong type)."""
    if key not in mapping or mapping[key] is None:
        raise ParseError(
            f"Missing required object field '{path}'.",
            reason_code="MISSING_FIELD",
            details={"field": path},
        )
    value = mapping[key]
    if not isinstance(value, dict):
        raise ParseError(
            f"Field '{path}' must be a JSON object.",
            reason_code="PARSE_ERROR",
            details={"field": path},
        )
    return value


def require_list(mapping: Mapping[str, Any], key: str, *, path: str) -> list[Any]:
    """Extracts a required JSON array (`MISSING_FIELD` if absent, `PARSE_ERROR` if wrong type)."""
    if key not in mapping or mapping[key] is None:
        raise ParseError(
            f"Missing required array field '{path}'.",
            reason_code="MISSING_FIELD",
            details={"field": path},
        )
    value = mapping[key]
    if not isinstance(value, list):
        raise ParseError(
            f"Field '{path}' must be a JSON array.",
            reason_code="PARSE_ERROR",
            details={"field": path},
        )
    return value


def require_nonempty_str(
    mapping: Mapping[str, Any],
    key: str,
    *,
    path: str,
    max_length: Optional[int] = None,
) -> str:
    """Extracts a required non-empty trimmed string (`MISSING_FIELD` if missing/blank, `PARSE_ERROR` if bad type)."""
    if key not in mapping or mapping[key] is None:
        raise ParseError(
            f"Missing required string field '{path}'.",
            reason_code="MISSING_FIELD",
            details={"field": path},
        )
    raw = mapping[key]
    if not isinstance(raw, str):
        raise ParseError(
            f"Field '{path}' must be a string.",
            reason_code="PARSE_ERROR",
            details={"field": path},
        )
    if not raw.strip():
        raise ParseError(
            f"Missing required non-empty string field '{path}'.",
            reason_code="MISSING_FIELD",
            details={"field": path},
        )
    try:
        return validate_nonempty_trimmed_str(raw, field_name=path, max_length=max_length)
    except ValueError as exc:
        raise ParseError(str(exc), reason_code="PARSE_ERROR", details={"field": path}) from exc


def optional_trimmed_str(
    mapping: Mapping[str, Any],
    key: str,
    *,
    path: str,
    max_length: Optional[int] = None,
    blank_as_none: bool = False,
) -> Optional[str]:
    """Extracts an optional trimmed string, rejecting wrong types or NUL bytes as `PARSE_ERROR`."""
    if key not in mapping or mapping[key] is None:
        return None
    raw = mapping[key]
    if not isinstance(raw, str):
        raise ParseError(
            f"Field '{path}' must be a string or null.",
            reason_code="PARSE_ERROR",
            details={"field": path},
        )
    if "\x00" in raw:
        raise ParseError(
            f"Field '{path}' must not contain NUL bytes.",
            reason_code="PARSE_ERROR",
            details={"field": path},
        )
    cleaned = raw.strip()
    if not cleaned:
        if blank_as_none:
            return None
        raise ParseError(
            f"Field '{path}' must not be an empty string.",
            reason_code="PARSE_ERROR",
            details={"field": path},
        )
    if max_length is not None and len(cleaned) > max_length:
        raise ParseError(
            f"Field '{path}' exceeds maximum length of {max_length}.",
            reason_code="PARSE_ERROR",
            details={"field": path},
        )
    return cleaned


def optional_description_str(
    mapping: Mapping[str, Any],
    key: str,
    *,
    path: str,
) -> Optional[str]:
    """Extracts an optional item description string verbatim (without altering whitespace)."""
    if key not in mapping or mapping[key] is None:
        return None
    raw = mapping[key]
    if not isinstance(raw, str):
        raise ParseError(
            f"Field '{path}' must be a string or null.",
            reason_code="PARSE_ERROR",
            details={"field": path},
        )
    if "\x00" in raw:
        raise ParseError(
            f"Field '{path}' must not contain NUL bytes.",
            reason_code="PARSE_ERROR",
            details={"field": path},
        )
    return raw


def parse_required_decimal(
    mapping: Mapping[str, Any],
    key: str,
    *,
    path: str,
    allow_negative: bool = False,
) -> Decimal:
    """Extracts a required `NUMERIC(14, 3)` Decimal field (`MISSING_FIELD` if absent/null)."""
    if key not in mapping or mapping[key] is None:
        raise ParseError(
            f"Missing required monetary field '{path}'.",
            reason_code="MISSING_FIELD",
            details={"field": path},
        )
    return parse_decimal_value(mapping[key], field_name=path, allow_negative=allow_negative)


def parse_optional_decimal(
    mapping: Mapping[str, Any],
    key: str,
    *,
    path: str,
    allow_negative: bool = False,
) -> Optional[Decimal]:
    """Extracts an optional `NUMERIC(14, 3)` Decimal field."""
    if key not in mapping or mapping[key] is None:
        return None
    return parse_decimal_value(mapping[key], field_name=path, allow_negative=allow_negative)


def parse_decimal_value(
    value: Any,
    *,
    field_name: str,
    allow_negative: bool = False,
) -> Decimal:
    """Validates a single numeric value against `NUMERIC(14, 3)` without binary floats."""
    try:
        return validate_numeric_14_3(value, field_name=field_name, allow_negative=allow_negative)
    except ValueError as exc:
        raise ParseError(
            str(exc),
            reason_code="PARSE_ERROR",
            details={"field": field_name},
        ) from exc


def parse_required_int(
    mapping: Mapping[str, Any],
    key: str,
    *,
    path: str,
    min_value: int = 1,
) -> int:
    """Extracts a required strict integer (`MISSING_FIELD` if absent/null, `PARSE_ERROR` otherwise)."""
    if key not in mapping or mapping[key] is None:
        raise ParseError(
            f"Missing required integer field '{path}'.",
            reason_code="MISSING_FIELD",
            details={"field": path},
        )
    return parse_int_value(mapping[key], field_name=path, min_value=min_value)


def parse_optional_int(
    mapping: Mapping[str, Any],
    key: str,
    *,
    path: str,
    min_value: int = 1,
) -> Optional[int]:
    """Extracts an optional strict integer."""
    if key not in mapping or mapping[key] is None:
        return None
    return parse_int_value(mapping[key], field_name=path, min_value=min_value)


def parse_int_value(value: Any, *, field_name: str, min_value: int = 1) -> int:
    """Validates a strict integer (rejecting bool, float, Decimal, and string)."""
    try:
        return validate_strict_int(value, field_name=field_name, min_value=min_value)
    except ValueError as exc:
        raise ParseError(
            str(exc),
            reason_code="PARSE_ERROR",
            details={"field": field_name},
        ) from exc


def build_source_timestamp(raw_value: Any, *, field_name: str) -> SourceTimestampValue:
    """
    Constructs a timezone-neutral `SourceTimestampValue` preserving `raw_value` verbatim
    and setting `has_explicit_offset` strictly according to the actual input string (Decision 1).
    """
    if not isinstance(raw_value, str):
        raise ParseError(
            f"Timestamp field '{field_name}' must be an ISO-8601 string.",
            reason_code="PARSE_ERROR",
            details={"field": field_name},
        )
    trimmed = raw_value.strip()
    if not trimmed:
        raise ParseError(
            f"Timestamp field '{field_name}' must not be empty.",
            reason_code="PARSE_ERROR",
            details={"field": field_name},
        )
    has_explicit_offset = bool(_EXPLICIT_OFFSET_SUFFIX_RE.search(trimmed))
    try:
        return SourceTimestampValue(
            raw_value=raw_value,
            has_explicit_offset=has_explicit_offset,
        )
    except (ValidationError, ValueError) as exc:
        raise ParseError(
            f"Invalid ISO-8601 timestamp in '{field_name}': {raw_value!r}.",
            reason_code="PARSE_ERROR",
            details={"field": field_name},
        ) from exc


def require_source_timestamp(
    mapping: Mapping[str, Any],
    key: str,
    *,
    path: str,
) -> SourceTimestampValue:
    """Extracts a required timestamp as `SourceTimestampValue` (`MISSING_FIELD` if absent/null)."""
    if key not in mapping or mapping[key] is None:
        raise ParseError(
            f"Missing required timestamp field '{path}'.",
            reason_code="MISSING_FIELD",
            details={"field": path},
        )
    return build_source_timestamp(mapping[key], field_name=path)


def optional_source_timestamp(
    mapping: Mapping[str, Any],
    key: str,
    *,
    path: str,
) -> Optional[SourceTimestampValue]:
    """Extracts an optional timestamp as `SourceTimestampValue`."""
    if key not in mapping or mapping[key] is None:
        return None
    return build_source_timestamp(mapping[key], field_name=path)


def _is_blocked_pii_key(key: str) -> bool:
    """Defense-in-depth check ensuring PII-named keys can never be emitted via extras."""
    lowered = key.lower()
    return any(fragment in lowered for fragment in _BLOCKED_PII_KEY_FRAGMENTS)


def extract_allowlisted_extras(
    source_mapping: Mapping[str, Any],
    allowlist_spec: Mapping[str, Any],
) -> Optional[dict[str, Any]]:
    """
    Recursively extracts ONLY explicitly allowlisted non-PII fields from `source_mapping`
    according to `allowlist_spec` (Decision 2).

    Supported leaf specs:
    - `'str'`      : non-empty string without NUL bytes
    - `'bool'`     : strict `bool`
    - `'int'`      : strict `int` (excluding `bool`)
    - `'str_list'` : list of non-empty strings without NUL bytes
    - nested `Mapping[str, Any]` : recursive allowlist for nested JSON objects

    Any key absent from `allowlist_spec`, any PII-named key, or any value of an unexpected
    type (such as a nested object injected into a primitive slot) is silently excluded.
    Returns `None` when no allowlisted fields are present.
    """
    if not isinstance(source_mapping, Mapping):
        return None

    result: dict[str, Any] = {}
    for key, spec in allowlist_spec.items():
        if _is_blocked_pii_key(key):
            continue
        if key not in source_mapping:
            continue
        raw_val = source_mapping[key]
        if raw_val is None:
            continue

        if spec == "str":
            if isinstance(raw_val, str) and "\x00" not in raw_val:
                cleaned = raw_val.strip()
                if cleaned:
                    result[key] = cleaned
        elif spec == "bool":
            if isinstance(raw_val, bool):
                result[key] = raw_val
        elif spec == "int":
            if isinstance(raw_val, int) and not isinstance(raw_val, bool):
                result[key] = raw_val
        elif spec == "str_list":
            if isinstance(raw_val, list):
                clean_items = [
                    item.strip()
                    for item in raw_val
                    if isinstance(item, str) and "\x00" not in item and item.strip()
                ]
                if clean_items:
                    result[key] = clean_items
        elif isinstance(spec, Mapping):
            if isinstance(raw_val, Mapping):
                nested = extract_allowlisted_extras(raw_val, spec)
                if nested:
                    result[key] = nested

    return result if result else None


def build_canonical_event_or_parse_error(**kwargs: Any) -> CanonicalEvent:
    """Constructs a `CanonicalEvent`, translating any Pydantic `ValidationError` to `PARSE_ERROR`."""
    try:
        return CanonicalEvent(**kwargs)
    except (ValidationError, ValueError) as exc:
        raise ParseError(
            f"CanonicalEvent contract validation failed during adapter parsing: {exc}",
            reason_code="PARSE_ERROR",
        ) from exc


__all__ = [
    "AdapterParseContext",
    "BasePartnerAdapter",
    "validate_parse_context",
    "decode_json_object_bytes",
    "require_mapping",
    "require_list",
    "require_nonempty_str",
    "optional_trimmed_str",
    "optional_description_str",
    "parse_required_decimal",
    "parse_optional_decimal",
    "parse_decimal_value",
    "parse_required_int",
    "parse_optional_int",
    "parse_int_value",
    "build_source_timestamp",
    "require_source_timestamp",
    "optional_source_timestamp",
    "extract_allowlisted_extras",
    "build_canonical_event_or_parse_error",
]
