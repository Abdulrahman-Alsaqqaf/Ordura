"""
ORDURA Order Management Domain Service (Phase 2 — Slice 5).

Exclusive owner of:
- Pure `compute_order_content_hash_v1(resolved_event)` (`Canonical Order Model v1.1 §9`,
  `Pipeline §11.1`, `content_hash_version = 1`, `S5-D5`).
- Pure `compute_fallback_status_fingerprint(...)` (`S5-D3` — trusted order identity +
  `canonical_status` + UTC millisecond `event_time`; NO `event.kind` or `source_status_raw`).
- Exact 3-decimal arithmetic quality warning checks (`v1.1 §8`, `S5-D4`, zero invented tolerance).
- Clock-skew `TIME_ANOMALY` and `LATE_ARRIVAL` checks (`v1.1 §10`, `S5-D4`).
- Complete `Freshness Token` Decision Tree (`Steps 0..7`, `v1.1 §7 & §10`, `UD-P2-07 Approved Option A`,
  dedicated `stored = NULL` branch before `<`/`>` comparison, zero comparisons against `NULL` or
  `placed_at`/`received_at`).
- Strict 6-check 7-State Machine (`v1.1 §6`, `Pipeline §11.4`).
- Independent Dual-Path `ORDER_UPSERT` evaluation & atomic `ApplyResult` synthesis
  (`UD-P2-06 Approved Option B`, `I10` preservation, `Migration 002` `ck_jobs_last_outcome_values`).

Architectural & Security Guardrails (`T45`, `T37`, `UD-P2-06 Option B`):
- NEVER executes `commit()` or `rollback()` (outer `T2` & `SAVEPOINT` belong strictly to
  `apply_event_processor.py`).
- NEVER reads or writes `raw_events`, `processing_jobs`, `job_attempt_history`, `integrations`,
  or `source_configs` via SQL.
- NEVER accesses any of the 5 `Order Core` tables directly; communicates EXCLUSIVELY through
  the 5 `SECURITY DEFINER` gateway functions `public.fn_t2_*` (`T45`).
- NEVER executes `SET ROLE`, `SET LOCAL ROLE`, `SELECT *`, or Python `assert` (`F-16`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from typing import Any, Literal, Mapping, Optional, Protocol, Sequence, Tuple, Union
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.exceptions import TransientProcessingError
from backend.app.schemas.common import (
    FINAL_ORDER_STATUSES,
    MONEY_QUANTIZE_UNIT,
    CanonicalOrderStatus,
    DedupKeyType,
    FreshnessMode,
    IgnoredStatusReason,
    StatusOrigin,
    TransitionKind,
)
from backend.app.schemas.ingestion import (
    ApplyResult,
    CanonicalOrderItem,
    ContentPathOutcome,
    NormalizedCanonicalEvent,
    ResolvedEvent,
    SourceConfigSnapshot,
    StatusPathOutcome,
)

# =============================================================================
# 1. Domain Constants & Immutable Control/Decision Value Objects
# =============================================================================

# Forward linear progression ranks for non-CANCELLED canonical statuses (`v1.1 §6`)
LINEAR_STATUS_RANK: dict[str, int] = {
    "NEW": 0,
    "PENDING_CONFIRMATION": 1,
    "PREPARING": 2,
    "READY": 3,
    "OUT_FOR_DELIVERY": 4,
    "DELIVERED": 5,
}

ContentAction = Literal[
    "DUPLICATE_IGNORED",
    "SAFE_BUMP",
    "ARCHIVE_AND_REPLACE",
    "NEEDS_REVIEW",
    "REJECTED_CONFLICT",
]

StatusAction = Literal[
    "APPLY",
    "RECORD_ONLY",
    "NEEDS_REVIEW",
]


@dataclass(frozen=True)
class OrderControlEnvelope:
    """
    14-column non-commercial order control envelope returned by
    `public.fn_t2_get_order_control_envelope(...)` under `L2 FOR UPDATE` (`Migration 004`, `T45`).
    """

    order_id: uuid.UUID
    branch_id: uuid.UUID
    placed_at: datetime
    currency: str
    status: CanonicalOrderStatus
    status_event_time: datetime
    status_received_at: datetime
    status_origin: StatusOrigin
    status_conflict: bool
    content_hash: str
    has_quality_warning: bool
    source_version: Optional[int]
    source_updated_at: Optional[datetime]
    current_revision_count: int


@dataclass(frozen=True)
class ContentPathDecision:
    """Pure output of the Freshness Token Decision Tree (`Steps 0..7`) for an existing order."""

    action: ContentAction
    content_outcome: ContentPathOutcome
    content_reason: Optional[str] = None
    step_code: str = ""


@dataclass(frozen=True)
class StatusTransitionDecision:
    """Pure output of the 6-check 7-State Machine evaluator (`v1.1 §6`)."""

    action: StatusAction
    applied: bool = False
    transition_kind: Optional[TransitionKind] = None
    ignored_reason: Optional[IgnoredStatusReason] = None
    review_reason: Optional[str] = None
    status_conflict: bool = False


# =============================================================================
# 2. Pure Canonical Serialization, Hashing & Domain Evaluators (`T37`)
# =============================================================================


def format_utc_ms_iso(dt: datetime) -> str:
    """
    Formats a timezone-aware `datetime` strictly as UTC ISO-8601 with exact millisecond precision:
    `YYYY-MM-DDTHH:MM:SS.sssZ` (`Canonical Order Model v1.1 §9`).
    """
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware UTC before canonical formatting.")
    utc_dt = dt.astimezone(timezone.utc)
    ms = utc_dt.microsecond // 1000
    return f"{utc_dt.strftime('%Y-%m-%dT%H:%M:%S')}.{ms:03d}Z"


def format_decimal_3dp(value: Optional[Decimal]) -> Optional[str]:
    """Formats a `Decimal` strictly to 3 fractional digits (`NUMERIC(14, 3)`), or returns `None`."""
    if value is None:
        return None
    quantized = value.quantize(MONEY_QUANTIZE_UNIT)
    if quantized == Decimal("0.000"):
        quantized = Decimal("0.000")
    return f"{quantized:.3f}"


def _serialize_options_for_canonical_json(
    options: Optional[tuple[Any, ...]],
) -> Optional[list[dict[str, Any]]]:
    """
    Serializes item options preserving exact `S5-D5` semantics:
    - `None` -> JSON `null`
    - `()` -> JSON `[]`
    - non-empty tuple -> JSON array preserving exact incoming element order (NO sorting).
    """
    if options is None:
        return None
    return [
        {
            "name": opt.name,
            "price_delta": format_decimal_3dp(opt.price_delta),
            "quantity": int(opt.quantity),
        }
        for opt in options
    ]


def compute_order_content_hash_v1(resolved_event: ResolvedEvent) -> str:
    """
    Pure `Order Management` canonical `content_hash v1` function (`Canonical Order Model v1.1 §9`,
    `Ingestion Pipeline v0.3.1.1 §11.1`, `content_hash_version = 1`, `S5-D5`).

    100% pure (`T37`): ZERO SQL, ZERO DB session, ZERO network, ZERO env reads, ZERO clock.
    Must be invoked ONLY after `Contract Validator` (UTC + single-pass NFC/trim) and
    `Branch Resolver` (`branch_id`) have assembled the complete `ResolvedEvent`.

    Included fields (EXACT v1 contract):
    - 7 identity / immutable fields: `tenant_id`, `branch_id`, `source_id`, `integration_id`,
      `external_order_id`, `placed_at` (UTC ms ISO-8601), `currency`.
    - 5 financial fields: `total_amount`, `subtotal_amount`, `discount_total`, `delivery_fee`,
      `tax_total` (exact 3-decimal strings or `null`).
    - `items` sorted by `line_no ASC`: `line_no`, `external_item_id`, `item_name`,
      `item_description` (`None` != `""` preserved verbatim from normalized item), `unit_price`,
      `quantity`, `line_total`, `options` (`None` -> `null`, `()` -> `[]`, order preserved).

    Excluded fields: all status/cancellation fields, freshness tokens, `event_time`,
    `external_event_id`, `received_at`, `menu_item_id`, `source_extras`, system-generated fields,
    and `raw_payload`.
    """
    if not isinstance(resolved_event, ResolvedEvent):
        raise ValueError(f"Expected ResolvedEvent, got {type(resolved_event).__name__}.")

    ev = resolved_event.event
    if ev.kind != "ORDER_UPSERT":
        raise ValueError(
            f"compute_order_content_hash_v1 applies only to ORDER_UPSERT, got kind={ev.kind!r}."
        )
    if ev.placed_at is None or ev.currency is None or ev.total_amount is None or not ev.items:
        raise ValueError("ORDER_UPSERT ResolvedEvent is missing required canonical content fields.")

    canonical_items = [
        {
            "line_no": int(item.line_no),
            "external_item_id": item.external_item_id,
            "item_name": item.item_name,
            "item_description": item.item_description,
            "unit_price": format_decimal_3dp(item.unit_price),
            "quantity": int(item.quantity),
            "line_total": format_decimal_3dp(item.line_total),
            "options": _serialize_options_for_canonical_json(item.options),
        }
        for item in sorted(ev.items, key=lambda i: i.line_no)
    ]

    canonical_payload = {
        "tenant_id": str(resolved_event.tenant_id),
        "branch_id": str(resolved_event.branch_id),
        "source_id": str(resolved_event.source_id),
        "integration_id": str(resolved_event.integration_id),
        "external_order_id": ev.external_order_id,
        "placed_at": format_utc_ms_iso(ev.placed_at),
        "currency": ev.currency,
        "total_amount": format_decimal_3dp(ev.total_amount),
        "subtotal_amount": format_decimal_3dp(ev.subtotal_amount),
        "discount_total": format_decimal_3dp(ev.discount_total),
        "delivery_fee": format_decimal_3dp(ev.delivery_fee),
        "tax_total": format_decimal_3dp(ev.tax_total),
        "items": canonical_items,
    }

    encoded = json.dumps(
        canonical_payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_fallback_status_fingerprint(
    *,
    tenant_id: uuid.UUID,
    source_id: uuid.UUID,
    integration_id: uuid.UUID,
    external_order_id: str,
    canonical_status: CanonicalOrderStatus,
    event_time: datetime,
) -> str:
    """
    Pure deterministic `FALLBACK_FINGERPRINT` (`dedup_key`) generator (`S5-D3`, `v1.1 §6`).

    Computes lowercase 64-char hex `SHA-256` over compact key-sorted JSON containing ONLY:
    - Trusted order identity: `(tenant_id, source_id, integration_id, external_order_id)`
    - Canonical status: `canonical_status`
    - Normalized UTC millisecond event timestamp: `event_time`

    Strictly excludes `event.kind` and `source_status_raw` (`S5-D3`).
    """
    payload = {
        "tenant_id": str(tenant_id),
        "source_id": str(source_id),
        "integration_id": str(integration_id),
        "external_order_id": external_order_id,
        "canonical_status": canonical_status,
        "event_time": format_utc_ms_iso(event_time),
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def resolve_status_dedup_key(
    resolved_event: ResolvedEvent,
    *,
    target_status: CanonicalOrderStatus,
) -> Tuple[str, DedupKeyType, Optional[str]]:
    """
    Resolves `(dedup_key, dedup_key_type, external_event_id)` strictly satisfying
    `Migration 002` `ck_osh_ext_event_id_coupling` and `S5-D3`.
    """
    ext_event_id = resolved_event.event.external_event_id
    if ext_event_id is not None:
        return (ext_event_id, "EXTERNAL_EVENT_ID", ext_event_id)

    fingerprint = compute_fallback_status_fingerprint(
        tenant_id=resolved_event.tenant_id,
        source_id=resolved_event.source_id,
        integration_id=resolved_event.integration_id,
        external_order_id=resolved_event.event.external_order_id,
        canonical_status=target_status,
        event_time=resolved_event.event.event_time,
    )
    return (fingerprint, "FALLBACK_FINGERPRINT", None)


def _format_optional_menu_item_id(
    resolved_menu_item_ids: Optional[Mapping[int, Optional[uuid.UUID]]],
    line_no: int,
) -> Optional[str]:
    if resolved_menu_item_ids is None:
        return None
    menu_item_id = resolved_menu_item_ids.get(int(line_no))
    if menu_item_id is None:
        return None
    if isinstance(menu_item_id, uuid.UUID):
        return str(menu_item_id)
    return str(uuid.UUID(str(menu_item_id)))


def serialize_canonical_items_for_gateway(
    items: Sequence[CanonicalOrderItem],
    *,
    resolved_menu_item_ids: Optional[Mapping[int, Optional[uuid.UUID]]] = None,
) -> str:
    """
    Serializes normalized `CanonicalOrderItem` records into the JSON array expected by
    `public.fn_t2_insert_new_order` and `public.fn_t2_archive_and_replace_order_content`.

    Preserves exact `S5-D5` values (`item_description` `None` vs `""`, `options` `None` vs `[]`
    in incoming order), 3-decimal `NUMERIC(14, 3)` strings, and optional resolved canonical
    `menu_item_id` values (`P3-BP-3`, serialized as UUID string or JSON `null`).
    """
    payload = [
        {
            "line_no": int(item.line_no),
            "external_item_id": item.external_item_id,
            "item_name": item.item_name,
            "item_description": item.item_description,
            "unit_price": format_decimal_3dp(item.unit_price),
            "quantity": int(item.quantity),
            "line_total": format_decimal_3dp(item.line_total),
            "options": _serialize_options_for_canonical_json(item.options),
            "menu_item_id": _format_optional_menu_item_id(
                resolved_menu_item_ids,
                int(item.line_no),
            ),
        }
        for item in sorted(items, key=lambda i: i.line_no)
    ]
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def serialize_source_extras_for_gateway(
    source_extras: Optional[Any],
) -> Optional[str]:
    """Serializes immutable `source_extras` mapping to JSON object string or `None`."""
    if source_extras is None:
        return None
    if isinstance(source_extras, dict):
        plain = source_extras
    else:
        plain = _thaw_mapping_recursively(source_extras)
    return json.dumps(plain, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _thaw_mapping_recursively(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if hasattr(value, "items"):
        return {str(k): _thaw_mapping_recursively(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw_mapping_recursively(item) for item in value]
    raise ValueError(f"Unsupported value type in source_extras: {type(value).__name__}")


def evaluate_arithmetic_quality_warnings(event: NormalizedCanonicalEvent) -> tuple[str, ...]:
    """
    Pure exact 3-decimal arithmetic consistency check (`Canonical Order Model v1.1 §8`, `S5-D4`).

    - Uses exact `Decimal` comparison at 3 fractional digits with ZERO invented tolerance.
    - Records the exact signed difference in warning strings without mutating any monetary value.
    """
    if event.kind != "ORDER_UPSERT":
        return ()

    warnings: list[str] = []

    # 1. sum(items.line_total) vs subtotal_amount (when subtotal_amount is present)
    if event.subtotal_amount is not None:
        items_sum = sum(
            (item.line_total.quantize(MONEY_QUANTIZE_UNIT) for item in event.items),
            Decimal("0.000"),
        ).quantize(MONEY_QUANTIZE_UNIT)
        subtotal_q = event.subtotal_amount.quantize(MONEY_QUANTIZE_UNIT)
        if items_sum != subtotal_q:
            diff = (items_sum - subtotal_q).quantize(MONEY_QUANTIZE_UNIT)
            warnings.append(f"SUBTOTAL_MISMATCH:diff={diff:.3f}")

    # 2. total_amount vs subtotal - discount + delivery_fee + tax (when all components present)
    if (
        event.total_amount is not None
        and event.subtotal_amount is not None
        and event.discount_total is not None
        and event.delivery_fee is not None
        and event.tax_total is not None
    ):
        expected_total = (
            event.subtotal_amount
            - event.discount_total
            + event.delivery_fee
            + event.tax_total
        ).quantize(MONEY_QUANTIZE_UNIT)
        total_q = event.total_amount.quantize(MONEY_QUANTIZE_UNIT)
        if total_q != expected_total:
            diff = (total_q - expected_total).quantize(MONEY_QUANTIZE_UNIT)
            warnings.append(f"TOTAL_AMOUNT_MISMATCH:diff={diff:.3f}")

    return tuple(warnings)


def is_time_anomaly(
    event_time: datetime,
    *,
    received_at: datetime,
    placed_at: datetime,
    config: SourceConfigSnapshot,
) -> bool:
    """
    Evaluates `TIME_ANOMALY` (`Canonical Order Model v1.1 §10`):
    - `event_time > received_at + max_future_skew_seconds`
    - OR `event_time < placed_at - max_past_placed_skew_seconds`.
    """
    ev_utc = event_time.astimezone(timezone.utc)
    rec_utc = received_at.astimezone(timezone.utc)
    placed_utc = placed_at.astimezone(timezone.utc)
    future_bound = rec_utc + timedelta(seconds=config.max_future_skew_seconds)
    past_bound = placed_utc - timedelta(seconds=config.max_past_placed_skew_seconds)
    return ev_utc > future_bound or ev_utc < past_bound


def is_late_arrival(
    event_time: datetime,
    *,
    received_at: datetime,
    config: SourceConfigSnapshot,
) -> bool:
    """Evaluates non-blocking `LATE_ARRIVAL` warning (`Canonical Order Model v1.1 §10`)."""
    ev_utc = event_time.astimezone(timezone.utc)
    rec_utc = received_at.astimezone(timezone.utc)
    return (rec_utc - ev_utc) > timedelta(seconds=config.late_arrival_warn_seconds)


def _extract_freshness_token(
    source_version: Optional[int],
    source_updated_at: Optional[datetime],
) -> Tuple[Optional[FreshnessMode], Optional[Union[int, datetime]]]:
    """
    Extracts `(token_kind, token_value)` from `(source_version, source_updated_at)`
    while rejecting simultaneous presence fail-closed.
    """
    if source_version is not None and source_updated_at is not None:
        raise ValueError("Freshness token invariant violation: both VERSION and UPDATED_AT are set.")
    if source_version is not None:
        return ("VERSION", int(source_version))
    if source_updated_at is not None:
        return ("UPDATED_AT", source_updated_at.astimezone(timezone.utc))
    return (None, None)


def evaluate_existing_order_content_decision(
    *,
    resolved_event: ResolvedEvent,
    incoming_content_hash: str,
    envelope: OrderControlEnvelope,
) -> ContentPathDecision:
    """
    Pure, deterministic `Freshness Token` Decision Tree (`Steps 0..7`) for an existing order
    in `Content Processing Path` (`Canonical Order Model v1.1 §7 & §10`, `UD-P2-07 Approved Option A`,
    `Plan v1.7.0-draft §7 Slice 5`).

    Null-Safe & Type-Safe Comparison Guardrails:
    - NEVER executes `<`, `<=`, `>`, or `>=` when either `incoming_value` or `stored_value` is `None`.
    - NEVER compares `VERSION` against `UPDATED_AT`.
    - NEVER compares any freshness token against `placed_at` or uses `received_at` as a fallback.
    """
    ev = resolved_event.event
    config = resolved_event.source_config
    mode: FreshnessMode = config.freshness_mode

    incoming_kind, incoming_value = _extract_freshness_token(
        ev.source_version,
        ev.source_updated_at,
    )
    stored_kind, stored_value = _extract_freshness_token(
        envelope.source_version,
        envelope.source_updated_at,
    )

    # -------------------------------------------------------------------------
    # Immutable Identity Field Guard (`v1.1 §7 #2`, `T35`, `R1` Remediation)
    # Must execute BEFORE Step 0 (`DUPLICATE_IGNORED`): `content_hash v1` uses
    # millisecond precision (`YYYY-MM-DDTHH:MM:SS.sssZ`), whereas persisted UTC
    # `placed_at` preserves microsecond precision (`TIMESTAMPTZ`). Verifying
    # exact `(branch_id, placed_at UTC, currency)` first guarantees sub-ms
    # `placed_at` drift can NEVER bypass `IMMUTABLE_FIELD_CONFLICT` or allow
    # `Safe Bump` / status writes under `UD-P2-06 Option B`.
    # -------------------------------------------------------------------------
    incoming_placed_utc = ev.placed_at.astimezone(timezone.utc) if ev.placed_at is not None else None
    stored_placed_utc = envelope.placed_at.astimezone(timezone.utc)
    if (
        resolved_event.branch_id != envelope.branch_id
        or incoming_placed_utc != stored_placed_utc
        or (ev.currency or "").strip() != envelope.currency.strip()
    ):
        return ContentPathDecision(
            action="REJECTED_CONFLICT",
            content_outcome="REJECTED_CONFLICT",
            content_reason="IMMUTABLE_FIELD_CONFLICT",
            step_code="STEP_1",
        )

    # -------------------------------------------------------------------------
    # Step 0 — Exact content_hash v1 match (`v1.1 §7 #1`; NOT restricted by UD-P2-07)
    # -------------------------------------------------------------------------
    if incoming_content_hash == envelope.content_hash:
        should_bump = False
        if (
            envelope.status not in FINAL_ORDER_STATUSES
            and incoming_kind == mode
            and incoming_value is not None
        ):
            if stored_kind is None or stored_value is None:
                # Null-safe bump: stored is NULL -> bump without any `<` or `>` comparison against NULL
                should_bump = True
            elif stored_kind == mode:
                if mode == "VERSION" and isinstance(incoming_value, int) and isinstance(stored_value, int):
                    should_bump = incoming_value > stored_value
                elif (
                    mode == "UPDATED_AT"
                    and isinstance(incoming_value, datetime)
                    and isinstance(stored_value, datetime)
                ):
                    should_bump = incoming_value > stored_value

        return ContentPathDecision(
            action="SAFE_BUMP" if should_bump else "DUPLICATE_IGNORED",
            content_outcome="DUPLICATE_IGNORED",
            content_reason="CONTENT_HASH_MATCH",
            step_code="STEP_0",
        )

    # -------------------------------------------------------------------------
    # Step 2 — Final order modification (`v1.1 §7 #3`)
    # -------------------------------------------------------------------------
    if envelope.status in FINAL_ORDER_STATUSES:
        return ContentPathDecision(
            action="REJECTED_CONFLICT",
            content_outcome="REJECTED_CONFLICT",
            content_reason="FINAL_ORDER_MODIFIED",
            step_code="STEP_2",
        )

    # -------------------------------------------------------------------------
    # Step 3 — Missing incoming freshness token on changed content
    # (`v1.1 §7 #4` + `UD-P2-07 Approved Option A` — UNCONDITIONAL fail-closed)
    # -------------------------------------------------------------------------
    if incoming_kind is None or incoming_value is None:
        return ContentPathDecision(
            action="NEEDS_REVIEW",
            content_outcome="NEEDS_REVIEW",
            content_reason="MISSING_FRESHNESS_TOKEN",
            step_code="STEP_3",
        )

    # -------------------------------------------------------------------------
    # Step 4 — Freshness token kind vs source_configs.freshness_mode (`v1.1 §7 #5`)
    # -------------------------------------------------------------------------
    if incoming_kind != mode:
        return ContentPathDecision(
            action="NEEDS_REVIEW",
            content_outcome="NEEDS_REVIEW",
            content_reason="FRESHNESS_MODE_MISMATCH",
            step_code="STEP_4A",
        )
    if stored_kind is not None and stored_kind != mode:
        return ContentPathDecision(
            action="NEEDS_REVIEW",
            content_outcome="NEEDS_REVIEW",
            content_reason="FRESHNESS_MODE_MISMATCH",
            step_code="STEP_4B",
        )

    # -------------------------------------------------------------------------
    # Step 5 — Dedicated branch for `stored_token IS NULL` with valid incoming token
    # (`v1.1 §7 #6 & #7` — strictly BEFORE any `<` or `>` comparison)
    # -------------------------------------------------------------------------
    if stored_kind is None or stored_value is None:
        if not config.latest_snapshot_guaranteed:
            return ContentPathDecision(
                action="NEEDS_REVIEW",
                content_outcome="NEEDS_REVIEW",
                content_reason="UNSAFE_SNAPSHOT_REPLACEMENT",
                step_code="STEP_5A",
            )
        # Step 5B -> proceed to Step 7 TIME_ANOMALY guard without any NULL comparison
        if is_time_anomaly(
            ev.event_time,
            received_at=resolved_event.received_at,
            placed_at=envelope.placed_at,
            config=config,
        ):
            return ContentPathDecision(
                action="NEEDS_REVIEW",
                content_outcome="NEEDS_REVIEW",
                content_reason="TIME_ANOMALY",
                step_code="STEP_7_FROM_5B",
            )
        return ContentPathDecision(
            action="ARCHIVE_AND_REPLACE",
            content_outcome="UPDATED",
            content_reason=None,
            step_code="STEP_5B_TO_7",
        )

    # -------------------------------------------------------------------------
    # Step 6 — Same-type non-NULL freshness comparison (`v1.1 §7 #8, #9, #10`)
    # -------------------------------------------------------------------------
    if mode == "VERSION":
        if not isinstance(incoming_value, int) or not isinstance(stored_value, int):
            return ContentPathDecision(
                action="NEEDS_REVIEW",
                content_outcome="NEEDS_REVIEW",
                content_reason="FRESHNESS_MODE_MISMATCH",
                step_code="STEP_6_TYPE_GUARD",
            )
        is_older = incoming_value < stored_value
        is_equal = incoming_value == stored_value
    else:
        if not isinstance(incoming_value, datetime) or not isinstance(stored_value, datetime):
            return ContentPathDecision(
                action="NEEDS_REVIEW",
                content_outcome="NEEDS_REVIEW",
                content_reason="FRESHNESS_MODE_MISMATCH",
                step_code="STEP_6_TYPE_GUARD",
            )
        is_older = incoming_value < stored_value
        is_equal = incoming_value == stored_value

    if is_older:
        return ContentPathDecision(
            action="DUPLICATE_IGNORED",
            content_outcome="DUPLICATE_IGNORED",
            content_reason="STALE_UPDATE",
            step_code="STEP_6A",
        )
    if is_equal:
        return ContentPathDecision(
            action="NEEDS_REVIEW",
            content_outcome="NEEDS_REVIEW",
            content_reason="FRESHNESS_TIE_CONFLICT",
            step_code="STEP_6B",
        )

    # -------------------------------------------------------------------------
    # Step 7 — Content `TIME_ANOMALY` guard (`v1.1 §10`) before Archive & Replace (`6C`)
    # -------------------------------------------------------------------------
    if is_time_anomaly(
        ev.event_time,
        received_at=resolved_event.received_at,
        placed_at=envelope.placed_at,
        config=config,
    ):
        return ContentPathDecision(
            action="NEEDS_REVIEW",
            content_outcome="NEEDS_REVIEW",
            content_reason="TIME_ANOMALY",
            step_code="STEP_7_FROM_6C",
        )

    return ContentPathDecision(
        action="ARCHIVE_AND_REPLACE",
        content_outcome="UPDATED",
        content_reason=None,
        step_code="STEP_6C_TO_7",
    )


def evaluate_status_transition(
    *,
    target_status: CanonicalOrderStatus,
    event_time: datetime,
    received_at: datetime,
    envelope: OrderControlEnvelope,
    config: SourceConfigSnapshot,
) -> StatusTransitionDecision:
    """
    Pure 7-State Machine evaluator strictly following the 6-check order in
    `Canonical Order Model v1.1 §6` and `Ingestion Pipeline v0.3.1.1 §11.4`:

    1. `TIME_ANOMALY` -> `STATUS_RECORDED_ONLY` (`applied=False, ignored_reason='TIME_ANOMALY'`)
    2. `SAME_STATUS` -> `STATUS_RECORDED_ONLY` (`applied=False, ignored_reason='SAME_STATUS'`)
    3. `ALREADY_FINAL` -> `STATUS_RECORDED_ONLY` (`ALREADY_FINAL`, or `CROSS_ORIGIN_FINAL_CONFLICT`
       with `status_conflict=True` when opposing final status arrives from `SOURCE` over `STAFF`)
    4. `BACKWARD_TRANSITION` -> `STATUS_RECORDED_ONLY` (`applied=False, ignored_reason='BACKWARD_TRANSITION'`)
    5. `OUT_OF_ORDER_EVENT` (`event_time < envelope.status_event_time`):
       - `CANCELLED` -> `NEEDS_REVIEW / OUT_OF_ORDER_EVENT` (triggers `ROLLBACK TO SAVEPOINT`)
       - non-`CANCELLED` -> `STATUS_RECORDED_ONLY` (`applied=False, ignored_reason='OUT_OF_ORDER_EVENT'`)
    6. `NORMAL` or `SKIPPED_STATES` -> `APPLY` (`applied=True`).
    """
    # Check 1: TIME_ANOMALY
    if is_time_anomaly(
        event_time,
        received_at=received_at,
        placed_at=envelope.placed_at,
        config=config,
    ):
        return StatusTransitionDecision(
            action="RECORD_ONLY",
            applied=False,
            transition_kind=None,
            ignored_reason="TIME_ANOMALY",
        )

    # Check 2: SAME_STATUS (strictly precedes ALREADY_FINAL)
    if target_status == envelope.status:
        return StatusTransitionDecision(
            action="RECORD_ONLY",
            applied=False,
            transition_kind=None,
            ignored_reason="SAME_STATUS",
        )

    # Check 3: ALREADY_FINAL (or CROSS_ORIGIN_FINAL_CONFLICT when STAFF vs SOURCE opposing final)
    if envelope.status in FINAL_ORDER_STATUSES:
        if envelope.status_origin == "STAFF" and target_status in FINAL_ORDER_STATUSES:
            return StatusTransitionDecision(
                action="RECORD_ONLY",
                applied=False,
                transition_kind=None,
                ignored_reason="CROSS_ORIGIN_FINAL_CONFLICT",
                status_conflict=True,
            )
        return StatusTransitionDecision(
            action="RECORD_ONLY",
            applied=False,
            transition_kind=None,
            ignored_reason="ALREADY_FINAL",
        )

    # Check 4: BACKWARD_TRANSITION (non-CANCELLED moving to lower linear rank)
    current_rank = LINEAR_STATUS_RANK[envelope.status]
    if target_status != "CANCELLED":
        target_rank = LINEAR_STATUS_RANK[target_status]
        if target_rank < current_rank:
            return StatusTransitionDecision(
                action="RECORD_ONLY",
                applied=False,
                transition_kind=None,
                ignored_reason="BACKWARD_TRANSITION",
            )

    # Check 5: OUT_OF_ORDER_EVENT (`event_time < envelope.status_event_time`)
    ev_utc = event_time.astimezone(timezone.utc)
    stored_status_utc = envelope.status_event_time.astimezone(timezone.utc)
    if ev_utc < stored_status_utc:
        if target_status == "CANCELLED":
            return StatusTransitionDecision(
                action="NEEDS_REVIEW",
                applied=False,
                transition_kind=None,
                ignored_reason=None,
                review_reason="OUT_OF_ORDER_EVENT",
            )
        return StatusTransitionDecision(
            action="RECORD_ONLY",
            applied=False,
            transition_kind=None,
            ignored_reason="OUT_OF_ORDER_EVENT",
        )

    # Check 6: NORMAL or SKIPPED_STATES
    if target_status == "CANCELLED":
        return StatusTransitionDecision(
            action="APPLY",
            applied=True,
            transition_kind="NORMAL",
            ignored_reason=None,
        )

    target_rank = LINEAR_STATUS_RANK[target_status]
    if target_rank == current_rank + 1:
        return StatusTransitionDecision(
            action="APPLY",
            applied=True,
            transition_kind="NORMAL",
            ignored_reason=None,
        )
    return StatusTransitionDecision(
        action="APPLY",
        applied=True,
        transition_kind="SKIPPED_STATES",
        ignored_reason=None,
    )


def synthesize_dual_path_apply_result(
    *,
    order_id: uuid.UUID,
    content_outcome: ContentPathOutcome,
    content_reason: Optional[str],
    revision_no: Optional[int],
    status_outcome: StatusPathOutcome,
    status_reason: Optional[str],
    mapping_version_used: Optional[int],
    warnings: Sequence[str] = (),
) -> ApplyResult:
    """
    Pure `UD-P2-06 Approved Option B` Dual-Path outcome synthesizer for existing-order
    `ORDER_UPSERT` events (`Plan v1.7.0-draft §7 Slice 5`).

    Priority & Atomic Persistence Rules:
    1. `REJECTED_CONFLICT` dominates (`requires_order_core_rollback=True`, `revision_no=None`).
    2. `NEEDS_REVIEW` on EITHER path triggers atomic rollback (`requires_order_core_rollback=True`,
       `revision_no=None`); when both paths need review, Content Path reason takes precedence.
    3. When BOTH paths succeed (`STATUS_RECORDED_ONLY` is a SUCCEEDED outcome — NEVER rollback):
       - `content_outcome == 'UPDATED'` -> `outcome = 'UPDATED'` (`I10` coupling!), carrying
         `ignored_reason = status_reason` if `status_outcome == 'STATUS_RECORDED_ONLY'`.
       - `content_outcome == 'DUPLICATE_IGNORED'`:
         * `status_outcome == 'STATUS_APPLIED'` -> `outcome = 'STATUS_APPLIED'`.
         * `status_outcome == 'STATUS_RECORDED_ONLY'` -> `outcome = 'STATUS_RECORDED_ONLY'`.
         * `status_outcome in {'NONE', 'DUPLICATE_IGNORED'}` -> `outcome = 'DUPLICATE_IGNORED'`
           with `ignored_reason = 'STALE_UPDATE'` ONLY when `content_reason == 'STALE_UPDATE'`.
    """
    warnings_tuple = tuple(warnings)

    # 1. REJECTED_CONFLICT dominates over NEEDS_REVIEW and succeeded outcomes
    if content_outcome == "REJECTED_CONFLICT":
        return ApplyResult(
            outcome="REJECTED_CONFLICT",
            order_id=order_id,
            ignored_reason=content_reason,
            warnings=warnings_tuple,
            review_required=False,
            review_reason=None,
            order_created=False,
            requires_order_core_rollback=True,
            content_outcome=content_outcome,
            content_reason=content_reason,
            revision_no=None,
            status_outcome=status_outcome,
            status_reason=status_reason,
            mapping_version_used=mapping_version_used,
        )

    # 2. NEEDS_REVIEW on either path triggers atomic SAVEPOINT rollback
    if content_outcome == "NEEDS_REVIEW" or status_outcome == "NEEDS_REVIEW":
        chosen_review_reason = (
            content_reason if content_outcome == "NEEDS_REVIEW" else status_reason
        )
        return ApplyResult(
            outcome="NEEDS_REVIEW",
            order_id=order_id,
            ignored_reason=None,
            warnings=warnings_tuple,
            review_required=True,
            review_reason=chosen_review_reason,
            order_created=False,
            requires_order_core_rollback=True,
            content_outcome=content_outcome,
            content_reason=content_reason,
            revision_no=None,
            status_outcome=status_outcome,
            status_reason=status_reason,
            mapping_version_used=mapping_version_used,
        )

    # 3. Both paths succeeded -> RELEASE SAVEPOINT (`requires_order_core_rollback=False`)
    if content_outcome == "UPDATED":
        return ApplyResult(
            outcome="UPDATED",
            order_id=order_id,
            ignored_reason=status_reason if status_outcome == "STATUS_RECORDED_ONLY" else None,
            warnings=warnings_tuple,
            review_required=False,
            review_reason=None,
            order_created=False,
            requires_order_core_rollback=False,
            content_outcome=content_outcome,
            content_reason=content_reason,
            revision_no=revision_no,
            status_outcome=status_outcome,
            status_reason=status_reason,
            mapping_version_used=mapping_version_used,
        )

    # content_outcome == "DUPLICATE_IGNORED" (CONTENT_HASH_MATCH or STALE_UPDATE)
    if status_outcome == "STATUS_APPLIED":
        return ApplyResult(
            outcome="STATUS_APPLIED",
            order_id=order_id,
            ignored_reason=None,
            warnings=warnings_tuple,
            review_required=False,
            review_reason=None,
            order_created=False,
            requires_order_core_rollback=False,
            content_outcome=content_outcome,
            content_reason=content_reason,
            revision_no=None,
            status_outcome=status_outcome,
            status_reason=status_reason,
            mapping_version_used=mapping_version_used,
        )

    if status_outcome == "STATUS_RECORDED_ONLY":
        return ApplyResult(
            outcome="STATUS_RECORDED_ONLY",
            order_id=order_id,
            ignored_reason=status_reason,
            warnings=warnings_tuple,
            review_required=False,
            review_reason=None,
            order_created=False,
            requires_order_core_rollback=False,
            content_outcome=content_outcome,
            content_reason=content_reason,
            revision_no=None,
            status_outcome=status_outcome,
            status_reason=status_reason,
            mapping_version_used=mapping_version_used,
        )

    return ApplyResult(
        outcome="DUPLICATE_IGNORED",
        order_id=order_id,
        ignored_reason="STALE_UPDATE" if content_reason == "STALE_UPDATE" else None,
        warnings=warnings_tuple,
        review_required=False,
        review_reason=None,
        order_created=False,
        requires_order_core_rollback=False,
        content_outcome=content_outcome,
        content_reason=content_reason,
        revision_no=None,
        status_outcome=status_outcome,
        status_reason=status_reason,
        mapping_version_used=mapping_version_used,
    )


# =============================================================================
# 3. Narrow `T2` SECURITY DEFINER Gateway Abstraction (`T45` — ZERO Direct Table Access)
# =============================================================================


class OrderCoreGateway(Protocol):
    """Narrow protocol wrapping the 5 `public.fn_t2_*` `SECURITY DEFINER` gateways (`T45`)."""

    async def get_order_control_envelope(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        source_id: uuid.UUID,
        integration_id: uuid.UUID,
        external_order_id: str,
    ) -> Optional[OrderControlEnvelope]: ...

    async def insert_new_order(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        branch_id: uuid.UUID,
        source_id: uuid.UUID,
        integration_id: uuid.UUID,
        external_order_id: str,
        placed_at: datetime,
        status: CanonicalOrderStatus,
        source_status_raw: Optional[str],
        status_event_time: datetime,
        status_received_at: datetime,
        currency: str,
        total_amount: Decimal,
        content_hash: str,
        has_quality_warning: bool,
        items_json: str,
        dedup_key: str,
        dedup_key_type: DedupKeyType,
        external_event_id: Optional[str],
        mapping_version: Optional[int],
        raw_event_id: uuid.UUID,
        job_id: uuid.UUID,
        source_version: Optional[int],
        source_updated_at: Optional[datetime],
        subtotal_amount: Optional[Decimal],
        discount_total: Optional[Decimal],
        delivery_fee: Optional[Decimal],
        tax_total: Optional[Decimal],
        cancelled_at: Optional[datetime],
        cancel_reason_raw: Optional[str],
        source_extras_json: Optional[str],
    ) -> Tuple[bool, uuid.UUID]: ...

    async def record_status_event(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        status: CanonicalOrderStatus,
        previous_status: CanonicalOrderStatus,
        source_status_raw: str,
        mapping_version: int,
        external_event_id: Optional[str],
        dedup_key: str,
        dedup_key_type: DedupKeyType,
        event_time: datetime,
        received_at: datetime,
        applied: bool,
        transition_kind: Optional[TransitionKind],
        ignored_reason: Optional[IgnoredStatusReason],
        raw_event_id: uuid.UUID,
        job_id: uuid.UUID,
        status_conflict: bool,
        cancelled_at: Optional[datetime],
        cancel_reason_raw: Optional[str],
    ) -> bool: ...

    async def bump_order_freshness(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        expected_content_hash: str,
        expected_source_version: Optional[int],
        expected_source_updated_at: Optional[datetime],
        new_source_version: Optional[int],
        new_source_updated_at: Optional[datetime],
    ) -> bool: ...

    async def archive_and_replace_order_content(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        expected_branch_id: uuid.UUID,
        expected_placed_at: datetime,
        expected_currency: str,
        expected_content_hash: str,
        expected_source_version: Optional[int],
        expected_source_updated_at: Optional[datetime],
        expected_revision_count: int,
        total_amount: Decimal,
        content_hash: str,
        has_quality_warning: bool,
        items_json: str,
        raw_event_id: uuid.UUID,
        job_id: uuid.UUID,
        new_source_version: Optional[int],
        new_source_updated_at: Optional[datetime],
        subtotal_amount: Optional[Decimal],
        discount_total: Optional[Decimal],
        delivery_fee: Optional[Decimal],
        tax_total: Optional[Decimal],
        source_extras_json: Optional[str],
    ) -> Tuple[bool, Optional[int]]: ...


# Explicit parameterized SQL calls EXCLUSIVELY to the 5 `public.fn_t2_*` gateways (`T45`)
_FN_T2_GET_ENVELOPE_SQL = text(
    """
    SELECT
        order_id,
        branch_id,
        placed_at,
        currency,
        status,
        status_event_time,
        status_received_at,
        status_origin,
        status_conflict,
        content_hash,
        has_quality_warning,
        source_version,
        source_updated_at,
        current_revision_count
    FROM public.fn_t2_get_order_control_envelope(
        CAST(:p_tenant_id AS uuid),
        CAST(:p_source_id AS uuid),
        CAST(:p_integration_id AS uuid),
        CAST(:p_external_order_id AS text)
    )
    """
)

_FN_T2_INSERT_NEW_ORDER_SQL = text(
    """
    SELECT inserted, order_id
    FROM public.fn_t2_insert_new_order(
        CAST(:p_tenant_id AS uuid),
        CAST(:p_branch_id AS uuid),
        CAST(:p_source_id AS uuid),
        CAST(:p_integration_id AS uuid),
        CAST(:p_external_order_id AS text),
        CAST(:p_placed_at AS timestamptz),
        CAST(:p_status AS text),
        CAST(:p_source_status_raw AS text),
        CAST(:p_status_event_time AS timestamptz),
        CAST(:p_status_received_at AS timestamptz),
        CAST(:p_currency AS text),
        CAST(:p_total_amount AS numeric),
        CAST(:p_content_hash AS char(64)),
        CAST(:p_has_quality_warning AS boolean),
        CAST(:p_items AS jsonb),
        CAST(:p_dedup_key AS text),
        CAST(:p_dedup_key_type AS text),
        CAST(:p_external_event_id AS text),
        CAST(:p_mapping_version AS integer),
        CAST(:p_raw_event_id AS uuid),
        CAST(:p_job_id AS uuid),
        CAST(:p_source_version AS bigint),
        CAST(:p_source_updated_at AS timestamptz),
        CAST(:p_subtotal_amount AS numeric),
        CAST(:p_discount_total AS numeric),
        CAST(:p_delivery_fee AS numeric),
        CAST(:p_tax_total AS numeric),
        CAST(:p_cancelled_at AS timestamptz),
        CAST(:p_cancel_reason_raw AS text),
        CAST(:p_source_extras AS jsonb)
    )
    """
)

_FN_T2_RECORD_STATUS_EVENT_SQL = text(
    """
    SELECT public.fn_t2_record_status_event(
        CAST(:p_tenant_id AS uuid),
        CAST(:p_order_id AS uuid),
        CAST(:p_status AS text),
        CAST(:p_previous_status AS text),
        CAST(:p_source_status_raw AS text),
        CAST(:p_mapping_version AS integer),
        CAST(:p_external_event_id AS text),
        CAST(:p_dedup_key AS text),
        CAST(:p_dedup_key_type AS text),
        CAST(:p_event_time AS timestamptz),
        CAST(:p_received_at AS timestamptz),
        CAST(:p_applied AS boolean),
        CAST(:p_transition_kind AS text),
        CAST(:p_ignored_reason AS text),
        CAST(:p_raw_event_id AS uuid),
        CAST(:p_job_id AS uuid),
        CAST(:p_status_conflict AS boolean),
        CAST(:p_cancelled_at AS timestamptz),
        CAST(:p_cancel_reason_raw AS text)
    )
    """
)

_FN_T2_BUMP_FRESHNESS_SQL = text(
    """
    SELECT public.fn_t2_bump_order_freshness(
        CAST(:p_tenant_id AS uuid),
        CAST(:p_order_id AS uuid),
        CAST(:p_expected_content_hash AS char(64)),
        CAST(:p_expected_source_version AS bigint),
        CAST(:p_expected_source_updated_at AS timestamptz),
        CAST(:p_new_source_version AS bigint),
        CAST(:p_new_source_updated_at AS timestamptz)
    )
    """
)

_FN_T2_ARCHIVE_REPLACE_SQL = text(
    """
    SELECT replaced, revision_no
    FROM public.fn_t2_archive_and_replace_order_content(
        CAST(:p_tenant_id AS uuid),
        CAST(:p_order_id AS uuid),
        CAST(:p_expected_branch_id AS uuid),
        CAST(:p_expected_placed_at AS timestamptz),
        CAST(:p_expected_currency AS text),
        CAST(:p_expected_content_hash AS char(64)),
        CAST(:p_expected_source_version AS bigint),
        CAST(:p_expected_source_updated_at AS timestamptz),
        CAST(:p_expected_revision_count AS integer),
        CAST(:p_total_amount AS numeric),
        CAST(:p_content_hash AS char(64)),
        CAST(:p_has_quality_warning AS boolean),
        CAST(:p_items AS jsonb),
        CAST(:p_raw_event_id AS uuid),
        CAST(:p_job_id AS uuid),
        CAST(:p_new_source_version AS bigint),
        CAST(:p_new_source_updated_at AS timestamptz),
        CAST(:p_subtotal_amount AS numeric),
        CAST(:p_discount_total AS numeric),
        CAST(:p_delivery_fee AS numeric),
        CAST(:p_tax_total AS numeric),
        CAST(:p_source_extras AS jsonb)
    )
    """
)


class SqlOrderCoreGateway:
    """Default SQLAlchemy Core implementation invoking `public.fn_t2_*` strictly (`T45`)."""

    async def get_order_control_envelope(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        source_id: uuid.UUID,
        integration_id: uuid.UUID,
        external_order_id: str,
    ) -> Optional[OrderControlEnvelope]:
        row = (
            await session.execute(
                _FN_T2_GET_ENVELOPE_SQL,
                {
                    "p_tenant_id": tenant_id,
                    "p_source_id": source_id,
                    "p_integration_id": integration_id,
                    "p_external_order_id": external_order_id,
                },
            )
        ).mappings().first()
        if row is None:
            return None
        return OrderControlEnvelope(
            order_id=uuid.UUID(str(row["order_id"])),
            branch_id=uuid.UUID(str(row["branch_id"])),
            placed_at=row["placed_at"].astimezone(timezone.utc),
            currency=str(row["currency"]).strip(),
            status=row["status"],
            status_event_time=row["status_event_time"].astimezone(timezone.utc),
            status_received_at=row["status_received_at"].astimezone(timezone.utc),
            status_origin=row["status_origin"],
            status_conflict=bool(row["status_conflict"]),
            content_hash=str(row["content_hash"]).strip(),
            has_quality_warning=bool(row["has_quality_warning"]),
            source_version=(
                int(row["source_version"]) if row["source_version"] is not None else None
            ),
            source_updated_at=(
                row["source_updated_at"].astimezone(timezone.utc)
                if row["source_updated_at"] is not None
                else None
            ),
            current_revision_count=int(row["current_revision_count"]),
        )

    async def insert_new_order(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        branch_id: uuid.UUID,
        source_id: uuid.UUID,
        integration_id: uuid.UUID,
        external_order_id: str,
        placed_at: datetime,
        status: CanonicalOrderStatus,
        source_status_raw: Optional[str],
        status_event_time: datetime,
        status_received_at: datetime,
        currency: str,
        total_amount: Decimal,
        content_hash: str,
        has_quality_warning: bool,
        items_json: str,
        dedup_key: str,
        dedup_key_type: DedupKeyType,
        external_event_id: Optional[str],
        mapping_version: Optional[int],
        raw_event_id: uuid.UUID,
        job_id: uuid.UUID,
        source_version: Optional[int],
        source_updated_at: Optional[datetime],
        subtotal_amount: Optional[Decimal],
        discount_total: Optional[Decimal],
        delivery_fee: Optional[Decimal],
        tax_total: Optional[Decimal],
        cancelled_at: Optional[datetime],
        cancel_reason_raw: Optional[str],
        source_extras_json: Optional[str],
    ) -> Tuple[bool, uuid.UUID]:
        row = (
            await session.execute(
                _FN_T2_INSERT_NEW_ORDER_SQL,
                {
                    "p_tenant_id": tenant_id,
                    "p_branch_id": branch_id,
                    "p_source_id": source_id,
                    "p_integration_id": integration_id,
                    "p_external_order_id": external_order_id,
                    "p_placed_at": placed_at,
                    "p_status": status,
                    "p_source_status_raw": source_status_raw,
                    "p_status_event_time": status_event_time,
                    "p_status_received_at": status_received_at,
                    "p_currency": currency,
                    "p_total_amount": total_amount,
                    "p_content_hash": content_hash,
                    "p_has_quality_warning": has_quality_warning,
                    "p_items": items_json,
                    "p_dedup_key": dedup_key,
                    "p_dedup_key_type": dedup_key_type,
                    "p_external_event_id": external_event_id,
                    "p_mapping_version": mapping_version,
                    "p_raw_event_id": raw_event_id,
                    "p_job_id": job_id,
                    "p_source_version": source_version,
                    "p_source_updated_at": source_updated_at,
                    "p_subtotal_amount": subtotal_amount,
                    "p_discount_total": discount_total,
                    "p_delivery_fee": delivery_fee,
                    "p_tax_total": tax_total,
                    "p_cancelled_at": cancelled_at,
                    "p_cancel_reason_raw": cancel_reason_raw,
                    "p_source_extras": source_extras_json,
                },
            )
        ).mappings().one()
        return (bool(row["inserted"]), uuid.UUID(str(row["order_id"])))

    async def record_status_event(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        status: CanonicalOrderStatus,
        previous_status: CanonicalOrderStatus,
        source_status_raw: str,
        mapping_version: int,
        external_event_id: Optional[str],
        dedup_key: str,
        dedup_key_type: DedupKeyType,
        event_time: datetime,
        received_at: datetime,
        applied: bool,
        transition_kind: Optional[TransitionKind],
        ignored_reason: Optional[IgnoredStatusReason],
        raw_event_id: uuid.UUID,
        job_id: uuid.UUID,
        status_conflict: bool,
        cancelled_at: Optional[datetime],
        cancel_reason_raw: Optional[str],
    ) -> bool:
        recorded = (
            await session.execute(
                _FN_T2_RECORD_STATUS_EVENT_SQL,
                {
                    "p_tenant_id": tenant_id,
                    "p_order_id": order_id,
                    "p_status": status,
                    "p_previous_status": previous_status,
                    "p_source_status_raw": source_status_raw,
                    "p_mapping_version": mapping_version,
                    "p_external_event_id": external_event_id,
                    "p_dedup_key": dedup_key,
                    "p_dedup_key_type": dedup_key_type,
                    "p_event_time": event_time,
                    "p_received_at": received_at,
                    "p_applied": applied,
                    "p_transition_kind": transition_kind,
                    "p_ignored_reason": ignored_reason,
                    "p_raw_event_id": raw_event_id,
                    "p_job_id": job_id,
                    "p_status_conflict": status_conflict,
                    "p_cancelled_at": cancelled_at,
                    "p_cancel_reason_raw": cancel_reason_raw,
                },
            )
        ).scalar_one()
        return bool(recorded)

    async def bump_order_freshness(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        expected_content_hash: str,
        expected_source_version: Optional[int],
        expected_source_updated_at: Optional[datetime],
        new_source_version: Optional[int],
        new_source_updated_at: Optional[datetime],
    ) -> bool:
        bumped = (
            await session.execute(
                _FN_T2_BUMP_FRESHNESS_SQL,
                {
                    "p_tenant_id": tenant_id,
                    "p_order_id": order_id,
                    "p_expected_content_hash": expected_content_hash,
                    "p_expected_source_version": expected_source_version,
                    "p_expected_source_updated_at": expected_source_updated_at,
                    "p_new_source_version": new_source_version,
                    "p_new_source_updated_at": new_source_updated_at,
                },
            )
        ).scalar_one()
        return bool(bumped)

    async def archive_and_replace_order_content(
        self,
        session: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        expected_branch_id: uuid.UUID,
        expected_placed_at: datetime,
        expected_currency: str,
        expected_content_hash: str,
        expected_source_version: Optional[int],
        expected_source_updated_at: Optional[datetime],
        expected_revision_count: int,
        total_amount: Decimal,
        content_hash: str,
        has_quality_warning: bool,
        items_json: str,
        raw_event_id: uuid.UUID,
        job_id: uuid.UUID,
        new_source_version: Optional[int],
        new_source_updated_at: Optional[datetime],
        subtotal_amount: Optional[Decimal],
        discount_total: Optional[Decimal],
        delivery_fee: Optional[Decimal],
        tax_total: Optional[Decimal],
        source_extras_json: Optional[str],
    ) -> Tuple[bool, Optional[int]]:
        row = (
            await session.execute(
                _FN_T2_ARCHIVE_REPLACE_SQL,
                {
                    "p_tenant_id": tenant_id,
                    "p_order_id": order_id,
                    "p_expected_branch_id": expected_branch_id,
                    "p_expected_placed_at": expected_placed_at,
                    "p_expected_currency": expected_currency,
                    "p_expected_content_hash": expected_content_hash,
                    "p_expected_source_version": expected_source_version,
                    "p_expected_source_updated_at": expected_source_updated_at,
                    "p_expected_revision_count": expected_revision_count,
                    "p_total_amount": total_amount,
                    "p_content_hash": content_hash,
                    "p_has_quality_warning": has_quality_warning,
                    "p_items": items_json,
                    "p_raw_event_id": raw_event_id,
                    "p_job_id": job_id,
                    "p_new_source_version": new_source_version,
                    "p_new_source_updated_at": new_source_updated_at,
                    "p_subtotal_amount": subtotal_amount,
                    "p_discount_total": discount_total,
                    "p_delivery_fee": delivery_fee,
                    "p_tax_total": tax_total,
                    "p_source_extras": source_extras_json,
                },
            )
        ).mappings().one()
        rev_raw = row["revision_no"]
        return (bool(row["replaced"]), int(rev_raw) if rev_raw is not None else None)


DEFAULT_ORDER_CORE_GATEWAY = SqlOrderCoreGateway()


# =============================================================================
# 4. Main `Order Management` Entrypoint (`apply_event` inside `T2 SAVEPOINT`)
# =============================================================================


async def apply_event(
    session: AsyncSession,
    resolved_event: ResolvedEvent,
    *,
    precomputed_content_hash: Optional[str] = None,
    resolved_menu_item_ids: Optional[Mapping[int, Optional[uuid.UUID]]] = None,
    gateway: OrderCoreGateway = DEFAULT_ORDER_CORE_GATEWAY,
) -> ApplyResult:
    """
    Executes `Order Management` domain logic strictly inside the caller's active `T2 SAVEPOINT`
    (with `L1` advisory xact lock and `SET LOCAL ordura.current_tenant_id` already active).

    Guarantees:
    - NEVER calls `session.commit()` or `session.rollback()`.
    - Communicates with `Order Core` EXCLUSIVELY through `gateway` (`public.fn_t2_*`, `T45`).
    - Returns immutable `ApplyResult` whose `requires_order_core_rollback` flag instructs
      `apply_event_processor` to execute `RELEASE SAVEPOINT` vs `ROLLBACK TO SAVEPOINT`
      (`UD-P2-06 Approved Option B`).
    """
    ev = resolved_event.event
    config = resolved_event.source_config
    warnings: list[str] = []

    if is_late_arrival(ev.event_time, received_at=resolved_event.received_at, config=config):
        warnings.append("LATE_ARRIVAL")

    envelope = await gateway.get_order_control_envelope(
        session,
        tenant_id=resolved_event.tenant_id,
        source_id=resolved_event.source_id,
        integration_id=resolved_event.integration_id,
        external_order_id=ev.external_order_id,
    )

    # =========================================================================
    # Branch A — `STATUS_CHANGE`
    # =========================================================================
    if ev.kind == "STATUS_CHANGE":
        if envelope is None:
            return ApplyResult(
                outcome="ORDER_NOT_FOUND",
                order_id=None,
                ignored_reason=None,
                warnings=tuple(warnings),
                review_required=False,
                review_reason=None,
                order_created=False,
                requires_order_core_rollback=False,
                content_outcome=None,
                content_reason=None,
                revision_no=None,
                status_outcome="ORDER_NOT_FOUND",
                status_reason=None,
                mapping_version_used=resolved_event.mapping_version,
            )

        target_status = resolved_event.canonical_status
        mapping_ver = resolved_event.mapping_version
        raw_status = ev.source_status_raw
        if target_status is None or mapping_ver is None or raw_status is None:
            raise ValueError(
                "STATUS_CHANGE ResolvedEvent must carry mapped canonical_status, mapping_version, and source_status_raw."
            )

        decision = evaluate_status_transition(
            target_status=target_status,
            event_time=ev.event_time,
            received_at=resolved_event.received_at,
            envelope=envelope,
            config=config,
        )
        if decision.action == "NEEDS_REVIEW":
            return ApplyResult(
                outcome="NEEDS_REVIEW",
                order_id=envelope.order_id,
                ignored_reason=None,
                warnings=tuple(warnings),
                review_required=True,
                review_reason=decision.review_reason,
                order_created=False,
                requires_order_core_rollback=True,
                content_outcome=None,
                content_reason=None,
                revision_no=None,
                status_outcome="NEEDS_REVIEW",
                status_reason=decision.review_reason,
                mapping_version_used=mapping_ver,
            )

        dedup_key, dedup_key_type, ext_event_id = resolve_status_dedup_key(
            resolved_event,
            target_status=target_status,
        )
        cancelled_at_param = (
            (ev.cancelled_at or ev.event_time)
            if decision.applied and target_status == "CANCELLED"
            else None
        )
        cancel_reason_param = (
            ev.cancel_reason_raw
            if decision.applied and target_status == "CANCELLED"
            else None
        )
        recorded = await gateway.record_status_event(
            session,
            tenant_id=resolved_event.tenant_id,
            order_id=envelope.order_id,
            status=target_status,
            previous_status=envelope.status,
            source_status_raw=raw_status,
            mapping_version=mapping_ver,
            external_event_id=ext_event_id,
            dedup_key=dedup_key,
            dedup_key_type=dedup_key_type,
            event_time=ev.event_time,
            received_at=resolved_event.received_at,
            applied=decision.applied,
            transition_kind=decision.transition_kind,
            ignored_reason=decision.ignored_reason,
            raw_event_id=resolved_event.raw_event_id,
            job_id=resolved_event.job_id,
            status_conflict=decision.status_conflict,
            cancelled_at=cancelled_at_param,
            cancel_reason_raw=cancel_reason_param,
        )

        if not recorded:
            return ApplyResult(
                outcome="DUPLICATE_IGNORED",
                order_id=envelope.order_id,
                ignored_reason=None,
                warnings=tuple(warnings),
                review_required=False,
                review_reason=None,
                order_created=False,
                requires_order_core_rollback=False,
                content_outcome=None,
                content_reason=None,
                revision_no=None,
                status_outcome="DUPLICATE_IGNORED",
                status_reason=None,
                mapping_version_used=mapping_ver,
            )

        if decision.applied:
            if decision.transition_kind == "SKIPPED_STATES":
                warnings.append("SKIPPED_STATES")
            return ApplyResult(
                outcome="STATUS_APPLIED",
                order_id=envelope.order_id,
                ignored_reason=None,
                warnings=tuple(warnings),
                review_required=False,
                review_reason=None,
                order_created=False,
                requires_order_core_rollback=False,
                content_outcome=None,
                content_reason=None,
                revision_no=None,
                status_outcome="STATUS_APPLIED",
                status_reason=None,
                mapping_version_used=mapping_ver,
            )

        return ApplyResult(
            outcome="STATUS_RECORDED_ONLY",
            order_id=envelope.order_id,
            ignored_reason=decision.ignored_reason,
            warnings=tuple(warnings),
            review_required=False,
            review_reason=None,
            order_created=False,
            requires_order_core_rollback=False,
            content_outcome=None,
            content_reason=None,
            revision_no=None,
            status_outcome="STATUS_RECORDED_ONLY",
            status_reason=decision.ignored_reason,
            mapping_version_used=mapping_ver,
        )

    # =========================================================================
    # Branch B — `ORDER_UPSERT`
    # =========================================================================
    incoming_hash = (
        precomputed_content_hash
        if precomputed_content_hash is not None
        else compute_order_content_hash_v1(resolved_event)
    )
    arith_warnings = evaluate_arithmetic_quality_warnings(ev)
    warnings.extend(arith_warnings)
    effective_quality_warning = bool(ev.has_quality_warning or len(arith_warnings) > 0)

    # -------------------------------------------------------------------------
    # Branch B.1 — New Order Creation (`envelope is None`, `v1.1 §3, §6, §7 #5, §10`)
    # -------------------------------------------------------------------------
    if envelope is None:
        incoming_kind, _ = _extract_freshness_token(ev.source_version, ev.source_updated_at)
        if incoming_kind is not None and incoming_kind != config.freshness_mode:
            return ApplyResult(
                outcome="NEEDS_REVIEW",
                order_id=None,
                ignored_reason=None,
                warnings=tuple(warnings),
                review_required=True,
                review_reason="FRESHNESS_MODE_MISMATCH",
                order_created=False,
                requires_order_core_rollback=True,
                content_outcome="NEEDS_REVIEW",
                content_reason="FRESHNESS_MODE_MISMATCH",
                revision_no=None,
                status_outcome="NOT_EVALUATED",
                status_reason=None,
                mapping_version_used=resolved_event.mapping_version,
            )

        if ev.placed_at is None or ev.currency is None or ev.total_amount is None:
            raise ValueError("ORDER_UPSERT creation requires placed_at, currency, and total_amount.")

        if is_time_anomaly(
            ev.event_time,
            received_at=resolved_event.received_at,
            placed_at=ev.placed_at,
            config=config,
        ):
            return ApplyResult(
                outcome="NEEDS_REVIEW",
                order_id=None,
                ignored_reason=None,
                warnings=tuple(warnings),
                review_required=True,
                review_reason="TIME_ANOMALY",
                order_created=False,
                requires_order_core_rollback=True,
                content_outcome="NEEDS_REVIEW",
                content_reason="TIME_ANOMALY",
                revision_no=None,
                status_outcome="NOT_EVALUATED",
                status_reason=None,
                mapping_version_used=resolved_event.mapping_version,
            )

        initial_status: CanonicalOrderStatus = (
            resolved_event.canonical_status
            if resolved_event.canonical_status is not None
            else "NEW"
        )
        dedup_key, dedup_key_type, ext_event_id = resolve_status_dedup_key(
            resolved_event,
            target_status=initial_status,
        )
        items_json = serialize_canonical_items_for_gateway(
            ev.items,
            resolved_menu_item_ids=resolved_menu_item_ids,
        )
        extras_json = serialize_source_extras_for_gateway(ev.source_extras)
        cancelled_at_param = (
            (ev.cancelled_at or ev.event_time) if initial_status == "CANCELLED" else None
        )
        cancel_reason_param = ev.cancel_reason_raw if initial_status == "CANCELLED" else None

        inserted, created_order_id = await gateway.insert_new_order(
            session,
            tenant_id=resolved_event.tenant_id,
            branch_id=resolved_event.branch_id,
            source_id=resolved_event.source_id,
            integration_id=resolved_event.integration_id,
            external_order_id=ev.external_order_id,
            placed_at=ev.placed_at,
            status=initial_status,
            source_status_raw=ev.source_status_raw,
            status_event_time=ev.event_time,
            status_received_at=resolved_event.received_at,
            currency=ev.currency,
            total_amount=ev.total_amount,
            content_hash=incoming_hash,
            has_quality_warning=effective_quality_warning,
            items_json=items_json,
            dedup_key=dedup_key,
            dedup_key_type=dedup_key_type,
            external_event_id=ext_event_id,
            mapping_version=resolved_event.mapping_version,
            raw_event_id=resolved_event.raw_event_id,
            job_id=resolved_event.job_id,
            source_version=ev.source_version,
            source_updated_at=ev.source_updated_at,
            subtotal_amount=ev.subtotal_amount,
            discount_total=ev.discount_total,
            delivery_fee=ev.delivery_fee,
            tax_total=ev.tax_total,
            cancelled_at=cancelled_at_param,
            cancel_reason_raw=cancel_reason_param,
            source_extras_json=extras_json,
        )
        if not inserted:
            raise TransientProcessingError(
                f"Unexpected concurrent insert conflict for order key {resolved_event.ordering_key!r} under L1.",
                reason_code="CONCURRENT_ORDER_INSERT_CONFLICT",
                details={"order_id": str(created_order_id)},
            )

        return ApplyResult(
            outcome="CREATED",
            order_id=created_order_id,
            ignored_reason=None,
            warnings=tuple(warnings),
            review_required=False,
            review_reason=None,
            order_created=True,
            requires_order_core_rollback=False,
            content_outcome="CREATED",
            content_reason=None,
            revision_no=None,
            status_outcome="INITIAL_APPLIED",
            status_reason=None,
            mapping_version_used=resolved_event.mapping_version,
        )

    # -------------------------------------------------------------------------
    # Branch B.2 — Existing Order Dual-Path Evaluation (`UD-P2-06 Option B` & `UD-P2-07 Option A`)
    # -------------------------------------------------------------------------

    # Path A — Content Processing Path (Freshness Decision Tree Steps 0..7)
    content_decision = evaluate_existing_order_content_decision(
        resolved_event=resolved_event,
        incoming_content_hash=incoming_hash,
        envelope=envelope,
    )
    revision_no: Optional[int] = None

    if content_decision.action == "SAFE_BUMP":
        await gateway.bump_order_freshness(
            session,
            tenant_id=resolved_event.tenant_id,
            order_id=envelope.order_id,
            expected_content_hash=envelope.content_hash,
            expected_source_version=envelope.source_version,
            expected_source_updated_at=envelope.source_updated_at,
            new_source_version=ev.source_version,
            new_source_updated_at=ev.source_updated_at,
        )
    elif content_decision.action == "ARCHIVE_AND_REPLACE":
        if ev.placed_at is None or ev.currency is None or ev.total_amount is None:
            raise ValueError("ORDER_UPSERT replacement requires placed_at, currency, and total_amount.")
        items_json = serialize_canonical_items_for_gateway(
            ev.items,
            resolved_menu_item_ids=resolved_menu_item_ids,
        )
        extras_json = serialize_source_extras_for_gateway(ev.source_extras)
        replaced, rev_no = await gateway.archive_and_replace_order_content(
            session,
            tenant_id=resolved_event.tenant_id,
            order_id=envelope.order_id,
            expected_branch_id=resolved_event.branch_id,
            expected_placed_at=ev.placed_at,
            expected_currency=ev.currency,
            expected_content_hash=envelope.content_hash,
            expected_source_version=envelope.source_version,
            expected_source_updated_at=envelope.source_updated_at,
            expected_revision_count=envelope.current_revision_count,
            total_amount=ev.total_amount,
            content_hash=incoming_hash,
            has_quality_warning=effective_quality_warning,
            items_json=items_json,
            raw_event_id=resolved_event.raw_event_id,
            job_id=resolved_event.job_id,
            new_source_version=ev.source_version,
            new_source_updated_at=ev.source_updated_at,
            subtotal_amount=ev.subtotal_amount,
            discount_total=ev.discount_total,
            delivery_fee=ev.delivery_fee,
            tax_total=ev.tax_total,
            source_extras_json=extras_json,
        )
        if not replaced or rev_no is None:
            raise TransientProcessingError(
                f"Optimistic IDM-3 replace conflict for order_id={envelope.order_id} under L1/L2.",
                reason_code="OPTIMISTIC_REPLACE_CONFLICT",
                details={"order_id": str(envelope.order_id)},
            )
        revision_no = rev_no

    # Path B — Independent Status Processing Path (NEVER skipped due to content hash match or stale content)
    status_outcome: StatusPathOutcome
    status_reason: Optional[str] = None

    if ev.source_status_raw is None:
        status_outcome = "NONE"
    else:
        target_status = resolved_event.canonical_status
        mapping_ver = resolved_event.mapping_version
        if target_status is None or mapping_ver is None:
            raise ValueError(
                "ORDER_UPSERT ResolvedEvent with source_status_raw requires canonical_status and mapping_version."
            )

        status_decision = evaluate_status_transition(
            target_status=target_status,
            event_time=ev.event_time,
            received_at=resolved_event.received_at,
            envelope=envelope,
            config=config,
        )
        if status_decision.action == "NEEDS_REVIEW":
            status_outcome = "NEEDS_REVIEW"
            status_reason = status_decision.review_reason
        else:
            dedup_key, dedup_key_type, ext_event_id = resolve_status_dedup_key(
                resolved_event,
                target_status=target_status,
            )
            cancelled_at_param = (
                (ev.cancelled_at or ev.event_time)
                if status_decision.applied and target_status == "CANCELLED"
                else None
            )
            cancel_reason_param = (
                ev.cancel_reason_raw
                if status_decision.applied and target_status == "CANCELLED"
                else None
            )
            recorded = await gateway.record_status_event(
                session,
                tenant_id=resolved_event.tenant_id,
                order_id=envelope.order_id,
                status=target_status,
                previous_status=envelope.status,
                source_status_raw=ev.source_status_raw,
                mapping_version=mapping_ver,
                external_event_id=ext_event_id,
                dedup_key=dedup_key,
                dedup_key_type=dedup_key_type,
                event_time=ev.event_time,
                received_at=resolved_event.received_at,
                applied=status_decision.applied,
                transition_kind=status_decision.transition_kind,
                ignored_reason=status_decision.ignored_reason,
                raw_event_id=resolved_event.raw_event_id,
                job_id=resolved_event.job_id,
                status_conflict=status_decision.status_conflict,
                cancelled_at=cancelled_at_param,
                cancel_reason_raw=cancel_reason_param,
            )
            if not recorded:
                status_outcome = "DUPLICATE_IGNORED"
                status_reason = None
            elif status_decision.applied:
                if status_decision.transition_kind == "SKIPPED_STATES":
                    warnings.append("SKIPPED_STATES")
                status_outcome = "STATUS_APPLIED"
                status_reason = None
            else:
                status_outcome = "STATUS_RECORDED_ONLY"
                status_reason = status_decision.ignored_reason

    # Atomic Gate Synthesis (`UD-P2-06 Approved Option B`)
    return synthesize_dual_path_apply_result(
        order_id=envelope.order_id,
        content_outcome=content_decision.content_outcome,
        content_reason=content_decision.content_reason,
        revision_no=revision_no,
        status_outcome=status_outcome,
        status_reason=status_reason,
        mapping_version_used=resolved_event.mapping_version,
        warnings=warnings,
    )


__all__ = [
    "LINEAR_STATUS_RANK",
    "ContentAction",
    "StatusAction",
    "OrderControlEnvelope",
    "ContentPathDecision",
    "StatusTransitionDecision",
    "OrderCoreGateway",
    "SqlOrderCoreGateway",
    "DEFAULT_ORDER_CORE_GATEWAY",
    "format_utc_ms_iso",
    "format_decimal_3dp",
    "compute_order_content_hash_v1",
    "compute_fallback_status_fingerprint",
    "resolve_status_dedup_key",
    "serialize_canonical_items_for_gateway",
    "serialize_source_extras_for_gateway",
    "evaluate_arithmetic_quality_warnings",
    "is_time_anomaly",
    "is_late_arrival",
    "evaluate_existing_order_content_decision",
    "evaluate_status_transition",
    "synthesize_dual_path_apply_result",
    "apply_event",
]
