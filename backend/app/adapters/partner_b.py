"""
ORDURA Mock Partner B Adapter — Flat Local-Time Ticket Format (Slice 2 — MP-1).

Adapter Identity (Decision 3):
- `adapter_name`: `'mock_partner_b'`
- `adapter_version`: `'1.0.0'`

Responsibilities:
- Parses Partner B's structurally distinct flat JSON payload (`vendor_outlet_code`,
  `ticket_no`, `state_code`, `created_local_time`, `last_modified_local_time`, `basket[]`).
- Preserves missing `notice_id` strictly as `external_event_id = None` (zero fingerprint
  generation inside adapters).
- Preserves raw partner state codes verbatim in `source_status_raw` without mapping.
- Preserves local timestamps verbatim in `SourceTimestampValue(..., has_explicit_offset=False)`
  without assuming any timezone or offset (Decision 1 & MP-1).
- Calculates missing `line_total` via exact Decimal arithmetic (`unit_price * quantity`)
  and raises `CanonicalEvent.has_quality_warning = True` when calculated.
- Uses an explicit top-level and nested Allowlist for `source_extras` to guarantee
  recursive PII exclusion (Decision 2).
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
    parse_decimal_value,
    parse_optional_decimal,
    parse_optional_int,
    parse_required_decimal,
    parse_required_int,
    require_list,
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
    SourceTimestampValue,
)

# Notice kind classification for Mock Partner B (event kind ONLY — NEVER status mapping)
_PARTNER_B_ORDER_UPSERT_KINDS: frozenset[str] = frozenset(
    {"TICKET_CREATE", "TICKET_UPDATE", "TICKET_UPSERT"}
)
_PARTNER_B_STATUS_CHANGE_KINDS: frozenset[str] = frozenset(
    {"TICKET_STATE", "TICKET_STATUS", "TICKET_VOID"}
)

# Explicit non-PII Allowlist for `source_extras` (Decision 2)
_PARTNER_B_EXTRAS_ALLOWLIST: Mapping[str, Any] = {
    "service_channel": "str",
    "pos_terminal_type": "str",
    "order_origin_code": "str",
    "dispatch_meta": {
        "zone_tier": "str",
        "is_express": "bool",
    },
}


class MockPartnerBAdapter(BasePartnerAdapter):
    """Pure, deterministic adapter for Mock Partner B's flat webhook format."""

    @property
    def adapter_name(self) -> str:
        return "mock_partner_b"

    @property
    def adapter_version(self) -> str:
        return "1.0.0"

    def parse(self, raw_bytes: bytes, context: AdapterParseContext) -> list[CanonicalEvent]:
        ctx = validate_parse_context(context, expected_adapter_name=self.adapter_name)
        payload = decode_json_object_bytes(raw_bytes)

        notice_kind = require_nonempty_str(
            payload, "notice_kind", path="notice_kind", max_length=64
        )
        kind = self._classify_notice_kind(notice_kind)

        # Preserve missing `notice_id` strictly as None — NEVER generate a fingerprint.
        external_event_id = optional_trimmed_str(payload, "notice_id", path="notice_id")

        external_store_id = require_nonempty_str(
            payload, "vendor_outlet_code", path="vendor_outlet_code", max_length=150
        )
        external_order_id = require_nonempty_str(
            payload, "ticket_no", path="ticket_no", max_length=128
        )
        source_status_raw = optional_trimmed_str(
            payload, "state_code", path="state_code", blank_as_none=True
        )

        # Freshness token: `last_modified_local_time` -> `source_updated_at` (or None when absent)
        source_updated_at = optional_source_timestamp(
            payload, "last_modified_local_time", path="last_modified_local_time"
        )
        explicit_event_time = optional_source_timestamp(
            payload, "event_local_time", path="event_local_time"
        )
        created_local_time = optional_source_timestamp(
            payload, "created_local_time", path="created_local_time"
        )
        cancelled_at = optional_source_timestamp(
            payload, "voided_local_time", path="voided_local_time"
        )
        cancel_reason_raw = optional_trimmed_str(
            payload, "void_reason", path="void_reason", blank_as_none=True
        )

        event_time = self._resolve_event_time(
            explicit_event_time=explicit_event_time,
            source_updated_at=source_updated_at,
            created_local_time=created_local_time,
        )

        placed_at: Optional[SourceTimestampValue] = None
        currency: Optional[str] = None
        total_amount: Optional[Decimal] = None
        subtotal_amount: Optional[Decimal] = None
        discount_total: Optional[Decimal] = None
        delivery_fee: Optional[Decimal] = None
        tax_total: Optional[Decimal] = None
        items: tuple[CanonicalOrderItem, ...] = ()
        has_quality_warning = False

        if kind == "ORDER_UPSERT":
            placed_at = require_source_timestamp(
                payload, "created_local_time", path="created_local_time"
            )
            currency = require_nonempty_str(
                payload, "currency_code", path="currency_code", max_length=3
            )
            total_amount = parse_required_decimal(
                payload, "grand_total", path="grand_total", allow_negative=False
            )
            subtotal_amount = parse_optional_decimal(
                payload, "items_subtotal", path="items_subtotal", allow_negative=False
            )
            discount_total = parse_optional_decimal(
                payload, "promo_discount", path="promo_discount", allow_negative=False
            )
            delivery_fee = parse_optional_decimal(
                payload, "shipping_fee", path="shipping_fee", allow_negative=False
            )
            tax_total = parse_optional_decimal(
                payload, "vat_amount", path="vat_amount", allow_negative=False
            )
            raw_basket = require_list(payload, "basket", path="basket")
            items, has_quality_warning = self._parse_basket(raw_basket)

        source_extras = extract_allowlisted_extras(payload, _PARTNER_B_EXTRAS_ALLOWLIST)

        event = build_canonical_event_or_parse_error(
            schema_version=1,
            kind=kind,
            source_code=ctx.source_code,
            external_store_id=external_store_id,
            external_order_id=external_order_id,
            external_event_id=external_event_id,
            event_time=event_time,
            source_status_raw=source_status_raw,
            source_version=None,
            source_updated_at=source_updated_at,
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
            has_quality_warning=has_quality_warning,
            source_extras=source_extras,
        )
        return [event]

    @staticmethod
    def _classify_notice_kind(notice_kind: str) -> EventKind:
        if notice_kind in _PARTNER_B_ORDER_UPSERT_KINDS:
            return "ORDER_UPSERT"
        if notice_kind in _PARTNER_B_STATUS_CHANGE_KINDS:
            return "STATUS_CHANGE"
        raise ParseError(
            f"Unsupported Mock Partner B notice_kind '{notice_kind}'.",
            reason_code="UNSUPPORTED_EVENT",
            details={"field": "notice_kind", "notice_kind": notice_kind},
        )

    @staticmethod
    def _resolve_event_time(
        *,
        explicit_event_time: Optional[SourceTimestampValue],
        source_updated_at: Optional[SourceTimestampValue],
        created_local_time: Optional[SourceTimestampValue],
    ) -> SourceTimestampValue:
        if explicit_event_time is not None:
            return explicit_event_time
        if source_updated_at is not None:
            return source_updated_at
        if created_local_time is not None:
            return created_local_time
        raise ParseError(
            "Missing required timestamp field ('event_local_time', "
            "'last_modified_local_time', or 'created_local_time').",
            reason_code="MISSING_FIELD",
            details={"field": "event_local_time"},
        )

    @staticmethod
    def _parse_basket(
        raw_basket: list[Any],
    ) -> tuple[tuple[CanonicalOrderItem, ...], bool]:
        parsed_items: list[CanonicalOrderItem] = []
        calculated_any_line_total = False

        for idx, entry in enumerate(raw_basket):
            item_path = f"basket[{idx}]"
            if not isinstance(entry, dict):
                raise ParseError(
                    f"Basket entry '{item_path}' must be a JSON object.",
                    reason_code="PARSE_ERROR",
                    details={"field": item_path},
                )

            pos = parse_optional_int(entry, "pos", path=f"{item_path}.pos", min_value=1)
            line_no = pos if pos is not None else (idx + 1)

            external_item_id = optional_trimmed_str(
                entry, "sku", path=f"{item_path}.sku", max_length=128
            )
            item_name = require_nonempty_str(
                entry, "title", path=f"{item_path}.title", max_length=255
            )
            item_description = optional_description_str(
                entry, "desc", path=f"{item_path}.desc"
            )
            unit_price = parse_required_decimal(
                entry, "unit_cost", path=f"{item_path}.unit_cost", allow_negative=False
            )
            quantity = parse_required_int(
                entry, "qty", path=f"{item_path}.qty", min_value=1
            )

            explicit_line_total = parse_optional_decimal(
                entry, "line_total", path=f"{item_path}.line_total", allow_negative=False
            )
            if explicit_line_total is not None:
                line_total = explicit_line_total
            else:
                calculated_any_line_total = True
                line_total = parse_decimal_value(
                    unit_price * Decimal(quantity),
                    field_name=f"{item_path}.line_total",
                    allow_negative=False,
                )

            options = MockPartnerBAdapter._parse_addons(entry, item_path=item_path)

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
                    f"Invalid canonical basket item at '{item_path}': {exc}",
                    reason_code="PARSE_ERROR",
                    details={"field": item_path},
                ) from exc

        return tuple(parsed_items), calculated_any_line_total

    @staticmethod
    def _parse_addons(
        entry: Mapping[str, Any],
        *,
        item_path: str,
    ) -> Optional[tuple[CanonicalItemOption, ...]]:
        if "addons" not in entry or entry["addons"] is None:
            return None
        raw_addons = entry["addons"]
        if not isinstance(raw_addons, list):
            raise ParseError(
                f"Field '{item_path}.addons' must be a JSON array.",
                reason_code="PARSE_ERROR",
                details={"field": f"{item_path}.addons"},
            )
        parsed_opts: list[CanonicalItemOption] = []
        for idx, addon in enumerate(raw_addons):
            addon_path = f"{item_path}.addons[{idx}]"
            if not isinstance(addon, dict):
                raise ParseError(
                    f"Addon '{addon_path}' must be a JSON object.",
                    reason_code="PARSE_ERROR",
                    details={"field": addon_path},
                )
            name = require_nonempty_str(
                addon, "label", path=f"{addon_path}.label", max_length=255
            )
            price_delta = parse_optional_decimal(
                addon, "extra_cost", path=f"{addon_path}.extra_cost", allow_negative=True
            )
            if price_delta is None:
                price_delta = Decimal("0.000")
            quantity = parse_optional_int(
                addon, "count", path=f"{addon_path}.count", min_value=1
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
                    f"Invalid basket addon at '{addon_path}': {exc}",
                    reason_code="PARSE_ERROR",
                    details={"field": addon_path},
                ) from exc
        return tuple(parsed_opts)


__all__ = ["MockPartnerBAdapter"]
