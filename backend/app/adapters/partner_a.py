"""
ORDURA Mock Partner A Adapter — Nested Rich Envelope Format (Slice 2 — MP-1).

Adapter Identity (Decision 3):
- `adapter_name`: `'mock_partner_a'`
- `adapter_version`: `'1.0.0'`

Responsibilities:
- Parses both single nested events (`envelope` / `merchant` / `order`) and multi-event
  batches (`events: [...]`) while preserving exact batch order (`event_ordinal` 0..N-1)
  and enforcing A2 all-or-nothing parsing.
- Preserves raw timestamps faithfully in `SourceTimestampValue` according to actual offset
  presence without inventing any timezone or UTC offset (Decision 1).
- Preserves partner status values verbatim in `source_status_raw` (no status mapping).
- Uses explicit per-section Allowlists for `source_extras` to guarantee recursive PII
  exclusion (Decision 2).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Mapping, Optional

from pydantic import ValidationError

from backend.app.adapters.base import (
    AdapterParseContext,
    BasePartnerAdapter,
    build_canonical_event_or_parse_error,
    decode_json_object_bytes,
    extract_allowlisted_extras,
    optional_description_str,
    optional_source_timestamp,
    optional_trimmed_str,
    parse_optional_decimal,
    parse_optional_int,
    parse_required_decimal,
    parse_required_int,
    require_list,
    require_mapping,
    require_nonempty_str,
    require_source_timestamp,
    validate_parse_context,
)
from backend.app.core.exceptions import ParseError
from backend.app.schemas.common import EventKind
from backend.app.schemas.ingestion import (
    CanonicalEvent,
    CanonicalItemOption,
    CanonicalOrderItem,
)

# Event type classification for Mock Partner A (event kind ONLY — NEVER status mapping)
_PARTNER_A_ORDER_UPSERT_TYPES: frozenset[str] = frozenset(
    {"ORDER_CREATED", "ORDER_UPDATED", "ORDER_UPSERT"}
)
_PARTNER_A_STATUS_CHANGE_TYPES: frozenset[str] = frozenset(
    {"ORDER_STATUS_CHANGED", "STATUS_CHANGED", "STATUS_CHANGE", "ORDER_CANCELLED"}
)

# Explicit non-PII Allowlists for `source_extras` (Decision 2)
_PARTNER_A_ENVELOPE_EXTRAS_ALLOWLIST: Mapping[str, Any] = {
    "channel": "str",
    "schema_hint": "str",
    "locale": "str",
}
_PARTNER_A_MERCHANT_EXTRAS_ALLOWLIST: Mapping[str, Any] = {
    "brand_tag": "str",
    "platform_region": "str",
}
_PARTNER_A_ORDER_EXTRAS_ALLOWLIST: Mapping[str, Any] = {
    "fulfillment_mode": "str",
    "is_scheduled": "bool",
    "payment_method_category": "str",
    "platform_tags": "str_list",
    "partner_meta": {
        "dispatch_tier": "str",
        "kitchen_priority": "int",
    },
}


class MockPartnerAAdapter(BasePartnerAdapter):
    """Pure, deterministic adapter for Mock Partner A's nested rich webhook format."""

    @property
    def adapter_name(self) -> str:
        return "mock_partner_a"

    @property
    def adapter_version(self) -> str:
        return "1.0.0"

    def parse(self, raw_bytes: bytes, context: AdapterParseContext) -> list[CanonicalEvent]:
        ctx = validate_parse_context(context, expected_adapter_name=self.adapter_name)
        payload = decode_json_object_bytes(raw_bytes)

        has_events = "events" in payload
        has_envelope = "envelope" in payload

        if has_events and has_envelope:
            raise ParseError(
                "Ambiguous Mock Partner A payload: cannot contain both 'events' batch and top-level 'envelope'.",
                reason_code="PARSE_ERROR",
            )

        if has_events:
            batch_id = optional_trimmed_str(payload, "batch_id", path="batch_id", max_length=128)
            raw_events = require_list(payload, "events", path="events")
            if len(raw_events) == 0:
                raise ParseError(
                    "Mock Partner A batch 'events' array must not be empty.",
                    reason_code="PARSE_ERROR",
                    details={"field": "events"},
                )

            # A2 All-or-Nothing: parse EVERY element before returning the list.
            parsed_batch: list[CanonicalEvent] = []
            for idx, item in enumerate(raw_events):
                if not isinstance(item, dict):
                    raise ParseError(
                        f"Batch entry 'events[{idx}]' must be a JSON object.",
                        reason_code="PARSE_ERROR",
                        details={"field": f"events[{idx}]"},
                    )
                parsed_batch.append(
                    self._parse_single_event(
                        item,
                        source_code=ctx.source_code,
                        prefix=f"events[{idx}].",
                        batch_id=batch_id,
                    )
                )
            return parsed_batch

        return [
            self._parse_single_event(
                payload,
                source_code=ctx.source_code,
                prefix="",
                batch_id=None,
            )
        ]

    def _parse_single_event(
        self,
        event_obj: Mapping[str, Any],
        *,
        source_code: str,
        prefix: str,
        batch_id: Optional[str],
    ) -> CanonicalEvent:
        envelope = require_mapping(event_obj, "envelope", path=f"{prefix}envelope")
        merchant = require_mapping(event_obj, "merchant", path=f"{prefix}merchant")
        order = require_mapping(event_obj, "order", path=f"{prefix}order")

        event_type = require_nonempty_str(
            envelope, "event_type", path=f"{prefix}envelope.event_type", max_length=64
        )
        kind = self._classify_event_kind(event_type, path=f"{prefix}envelope.event_type")

        external_event_id = optional_trimmed_str(
            envelope, "event_id", path=f"{prefix}envelope.event_id"
        )
        event_time = require_source_timestamp(
            envelope, "occurred_at", path=f"{prefix}envelope.occurred_at"
        )
        external_store_id = require_nonempty_str(
            merchant, "store_id", path=f"{prefix}merchant.store_id", max_length=150
        )
        external_order_id = require_nonempty_str(
            order, "order_ref", path=f"{prefix}order.order_ref", max_length=128
        )
        source_version = parse_optional_int(
            order, "revision_seq", path=f"{prefix}order.revision_seq", min_value=1
        )
        source_status_raw = optional_trimmed_str(
            order, "status", path=f"{prefix}order.status", blank_as_none=True
        )
        cancelled_at = optional_source_timestamp(
            order, "cancelled_at", path=f"{prefix}order.cancelled_at"
        )
        cancel_reason_raw = optional_trimmed_str(
            order, "cancel_reason", path=f"{prefix}order.cancel_reason", blank_as_none=True
        )

        # Order payload fields populated on ORDER_UPSERT
        placed_at = None
        currency = None
        total_amount = None
        subtotal_amount = None
        discount_total = None
        delivery_fee = None
        tax_total = None
        items: tuple[CanonicalOrderItem, ...] = ()

        if kind == "ORDER_UPSERT":
            placed_at = require_source_timestamp(
                order, "placed_at", path=f"{prefix}order.placed_at"
            )
            currency = require_nonempty_str(
                order, "currency", path=f"{prefix}order.currency", max_length=3
            )
            totals = require_mapping(order, "totals", path=f"{prefix}order.totals")
            total_amount = parse_required_decimal(
                totals, "total", path=f"{prefix}order.totals.total", allow_negative=False
            )
            subtotal_amount = parse_optional_decimal(
                totals, "subtotal", path=f"{prefix}order.totals.subtotal", allow_negative=False
            )
            discount_total = parse_optional_decimal(
                totals, "discount", path=f"{prefix}order.totals.discount", allow_negative=False
            )
            delivery_fee = parse_optional_decimal(
                totals,
                "delivery_fee",
                path=f"{prefix}order.totals.delivery_fee",
                allow_negative=False,
            )
            tax_total = parse_optional_decimal(
                totals, "tax", path=f"{prefix}order.totals.tax", allow_negative=False
            )
            raw_lines = require_list(order, "lines", path=f"{prefix}order.lines")
            items = self._parse_lines(raw_lines, prefix=f"{prefix}order.lines")

        source_extras = self._extract_allowlisted_extras(
            envelope=envelope,
            merchant=merchant,
            order=order,
            batch_id=batch_id,
        )

        return build_canonical_event_or_parse_error(
            schema_version=1,
            kind=kind,
            source_code=source_code,
            external_store_id=external_store_id,
            external_order_id=external_order_id,
            external_event_id=external_event_id,
            event_time=event_time,
            source_status_raw=source_status_raw,
            source_version=source_version,
            source_updated_at=None,
            placed_at=placed_at,
            currency=currency,
            total_amount=total_amount,
            subtotal_amount=subtotal_amount,
            discount_total=discount_total,
            delivery_fee=delivery_fee,
            tax_total=tax_total,
            items=items,
            cancelled_at=cancelled_at,
            cancel_reason_raw=cancel_reason_raw,
            has_quality_warning=False,
            source_extras=source_extras,
        )

    @staticmethod
    def _classify_event_kind(event_type: str, *, path: str) -> EventKind:
        if event_type in _PARTNER_A_ORDER_UPSERT_TYPES:
            return "ORDER_UPSERT"
        if event_type in _PARTNER_A_STATUS_CHANGE_TYPES:
            return "STATUS_CHANGE"
        raise ParseError(
            f"Unsupported Mock Partner A event_type '{event_type}'.",
            reason_code="UNSUPPORTED_EVENT",
            details={"field": path, "event_type": event_type},
        )

    @staticmethod
    def _parse_lines(
        raw_lines: list[Any],
        *,
        prefix: str,
    ) -> tuple[CanonicalOrderItem, ...]:
        parsed_items: list[CanonicalOrderItem] = []
        for idx, line in enumerate(raw_lines):
            line_path = f"{prefix}[{idx}]"
            if not isinstance(line, dict):
                raise ParseError(
                    f"Order line '{line_path}' must be a JSON object.",
                    reason_code="PARSE_ERROR",
                    details={"field": line_path},
                )

            line_no = parse_required_int(line, "line_no", path=f"{line_path}.line_no", min_value=1)
            external_item_id = optional_trimmed_str(
                line,
                "external_item_id",
                path=f"{line_path}.external_item_id",
                max_length=128,
            )
            item_name = require_nonempty_str(
                line, "item_name", path=f"{line_path}.item_name", max_length=255
            )
            item_description = optional_description_str(
                line, "item_description", path=f"{line_path}.item_description"
            )
            unit_price = parse_required_decimal(
                line, "unit_price", path=f"{line_path}.unit_price", allow_negative=False
            )
            quantity = parse_required_int(
                line, "quantity", path=f"{line_path}.quantity", min_value=1
            )
            line_total = parse_required_decimal(
                line, "line_total", path=f"{line_path}.line_total", allow_negative=False
            )
            options = MockPartnerAAdapter._parse_modifiers(line, line_path=line_path)

            try:
                parsed_items.append(
                    CanonicalOrderItem(
                        line_no=line_no,
                        external_item_id=external_item_id,
                        item_name=item_name,
                        item_description=item_description,
                        unit_price=unit_price,
                        quantity=quantity,
                        line_total=line_total,
                        options=options,
                    )
                )
            except (ValidationError, ValueError) as exc:
                raise ParseError(
                    f"Invalid canonical order item at '{line_path}': {exc}",
                    reason_code="PARSE_ERROR",
                    details={"field": line_path},
                ) from exc

        return tuple(parsed_items)

    @staticmethod
    def _parse_modifiers(
        line: Mapping[str, Any],
        *,
        line_path: str,
    ) -> Optional[tuple[CanonicalItemOption, ...]]:
        if "modifiers" not in line or line["modifiers"] is None:
            return None
        raw_mods = line["modifiers"]
        if not isinstance(raw_mods, list):
            raise ParseError(
                f"Field '{line_path}.modifiers' must be a JSON array.",
                reason_code="PARSE_ERROR",
                details={"field": f"{line_path}.modifiers"},
            )
        parsed_opts: list[CanonicalItemOption] = []
        for idx, mod in enumerate(raw_mods):
            mod_path = f"{line_path}.modifiers[{idx}]"
            if not isinstance(mod, dict):
                raise ParseError(
                    f"Modifier '{mod_path}' must be a JSON object.",
                    reason_code="PARSE_ERROR",
                    details={"field": mod_path},
                )
            name = require_nonempty_str(mod, "name", path=f"{mod_path}.name", max_length=255)
            price_delta = parse_optional_decimal(
                mod, "price_delta", path=f"{mod_path}.price_delta", allow_negative=True
            )
            if price_delta is None:
                price_delta = Decimal("0.000")
            quantity = parse_optional_int(
                mod, "quantity", path=f"{mod_path}.quantity", min_value=1
            )
            if quantity is None:
                quantity = 1
            try:
                parsed_opts.append(
                    CanonicalItemOption(
                        name=name,
                        price_delta=price_delta,
                        quantity=quantity,
                    )
                )
            except (ValidationError, ValueError) as exc:
                raise ParseError(
                    f"Invalid item modifier at '{mod_path}': {exc}",
                    reason_code="PARSE_ERROR",
                    details={"field": mod_path},
                ) from exc
        return tuple(parsed_opts)

    @staticmethod
    def _extract_allowlisted_extras(
        *,
        envelope: Mapping[str, Any],
        merchant: Mapping[str, Any],
        order: Mapping[str, Any],
        batch_id: Optional[str],
    ) -> Optional[dict[str, Any]]:
        extras: dict[str, Any] = {}
        if batch_id is not None:
            extras["batch_id"] = batch_id

        for section, spec in (
            (envelope, _PARTNER_A_ENVELOPE_EXTRAS_ALLOWLIST),
            (merchant, _PARTNER_A_MERCHANT_EXTRAS_ALLOWLIST),
            (order, _PARTNER_A_ORDER_EXTRAS_ALLOWLIST),
        ):
            allowed = extract_allowlisted_extras(section, spec)
            if allowed:
                extras.update(allowed)

        return extras if extras else None


__all__ = ["MockPartnerAAdapter"]
