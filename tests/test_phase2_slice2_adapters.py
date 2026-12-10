"""
ORDURA Phase 2 — Slice 2 Offline Unit, Determinism, PII & AST Purity Tests (`MP-1`, `T37`).

Covers all 14 testing requirements and approved architectural decisions for Slice 2:
- Decision 1: Timezone-neutral `SourceTimestampValue` preservation in BOTH Adapter A & B.
- Decision 2: Explicit per-adapter Allowlist PII protection (recursive, zero leaks into
  `source_extras` or canonical item fields).
- Decision 3: Adapter versions (`mock_partner_a` -> `1.0.0`, `mock_partner_b` -> `1.0.0`),
  zero `content_hash`, zero fallback fingerprint generation, zero canonical status mapping.
- A2 All-or-Nothing parsing semantics & exact `ParseError` reason codes
  (`PARSE_ERROR`, `MISSING_FIELD`, `UNSUPPORTED_EVENT`).
- Static AST verification (`MP-1`, `T37`) over every module under `backend/app/adapters/`.

Strictly 100% Offline: ZERO database connections, ZERO DSN env vars required.
"""

from __future__ import annotations

import ast
from decimal import Decimal
import json
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from pydantic import ValidationError

from backend.app.adapters import (
    DEFAULT_ADAPTER_REGISTRY,
    AdapterParseContext,
    AdapterRegistry,
    BasePartnerAdapter,
    MockPartnerAAdapter,
    MockPartnerBAdapter,
    create_default_adapter_registry,
)
from backend.app.adapters.base import extract_allowlisted_extras
from backend.app.core.exceptions import ParseError
from backend.app.schemas.ingestion import (
    CanonicalEvent,
    CanonicalItemOption,
    CanonicalOrderItem,
    SourceTimestampValue,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
ADAPTERS_DIR = REPO_ROOT / "backend" / "app" / "adapters"


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _partner_a_context() -> AdapterParseContext:
    return AdapterParseContext(source_code="mock_partner_a", adapter_name="mock_partner_a")


def _partner_b_context() -> AdapterParseContext:
    return AdapterParseContext(source_code="mock_partner_b", adapter_name="mock_partner_b")


def _sample_partner_a_order_upsert() -> dict[str, Any]:
    return {
        "envelope": {
            "event_id": "evt-a-0001",
            "event_type": "ORDER_CREATED",
            "occurred_at": "2026-12-07T11:30:00Z",
            "channel": "delivery_app",
            "schema_hint": "partner_a_v1",
            "locale": "ar-SA",
        },
        "merchant": {
            "store_id": "MOCK-A-STORE-101",
            "brand_tag": "ALPHA_BRAND",
            "platform_region": "CENTRAL",
        },
        "order": {
            "order_ref": "ORD-A-1001",
            "revision_seq": 1,
            "placed_at": "2026-12-07T11:29:45+00:00",
            "status": "ORDER_CREATED",
            "currency": "SAR",
            "totals": {
                "total": "95.500",
                "subtotal": "80.000",
                "discount": "5.000",
                "delivery_fee": "10.000",
                "tax": "10.500",
            },
            "lines": [
                {
                    "line_no": 1,
                    "external_item_id": "SKU-BURGER-01",
                    "item_name": "Classic Beef Burger",
                    "item_description": "Chargrilled patty with aged cheddar",
                    "unit_price": "35.000",
                    "quantity": 2,
                    "line_total": "70.000",
                    "modifiers": [
                        {"name": "Extra Cheddar", "price_delta": "5.000", "quantity": 1},
                        {"name": "Promo Discount", "price_delta": "-2.500", "quantity": 1},
                    ],
                },
                {
                    "line_no": 2,
                    "external_item_id": "SKU-FRIES-01",
                    "item_name": "Seasoned Fries",
                    "item_description": "Crispy crinkle cut",
                    "unit_price": "10.000",
                    "quantity": 1,
                    "line_total": "10.000",
                },
            ],
            "fulfillment_mode": "DELIVERY",
            "is_scheduled": False,
            "payment_method_category": "CARD",
            "platform_tags": ["PRIORITY_PACK", "NO_CUTLERY"],
            "partner_meta": {
                "dispatch_tier": "STANDARD",
                "kitchen_priority": 2,
            },
        },
    }


def _sample_partner_b_ticket_upsert() -> dict[str, Any]:
    return {
        "notice_kind": "TICKET_CREATE",
        "notice_id": "ntc-b-0001",
        "vendor_outlet_code": "MOCK-B-OUTLET-202",
        "ticket_no": "TKT-B-5001",
        "state_code": "10_NEW",
        "created_local_time": "2026-12-07T14:30:00",
        "last_modified_local_time": "2026-12-07T14:31:00",
        "currency_code": "SAR",
        "grand_total": "77.000",
        "items_subtotal": "62.000",
        "promo_discount": "0.000",
        "shipping_fee": "15.000",
        "vat_amount": "0.000",
        "basket": [
            {
                "pos": 1,
                "sku": "B-SHAWARMA-01",
                "title": "Chicken Shawarma Wrap",
                "desc": "Garlic sauce and pickles in flatbread",
                "unit_cost": "25.000",
                "qty": 2,
                "line_total": "50.000",
                "addons": [
                    {"label": "Extra Garlic", "extra_cost": "2.000", "count": 1},
                ],
            },
            {
                "pos": 2,
                "sku": "B-JUICE-01",
                "title": "Fresh Orange Juice",
                "desc": "Chilled 330ml bottle",
                "unit_cost": "12.000",
                "qty": 1,
                "line_total": "12.000",
            },
        ],
        "service_channel": "AGGREGATOR_B",
        "pos_terminal_type": "TABLET",
        "order_origin_code": "APP_IOS",
        "dispatch_meta": {
            "zone_tier": "METRO",
            "is_express": True,
        },
    }


# =============================================================================
# 1. Context Contract, Registry Fail-Closed & Adapter Versions (Decision 3)
# =============================================================================


@pytest.mark.structural
def test_slice2_context_and_registry_fail_closed_and_versions():
    """
    Verifies:
    - `AdapterParseContext` is frozen, forbids extra fields, and exposes ONLY
      `source_code` and `adapter_name` (no tenant/branch/timezone/source_configs/DB/secrets).
    - `AdapterRegistry` exposes `mock_partner_a` (`1.0.0`) and `mock_partner_b` (`1.0.0`)
      and fails closed with `ParseError(reason_code='UNSUPPORTED_EVENT')` on any unknown name.
    """
    assert set(AdapterParseContext.model_fields.keys()) == {"source_code", "adapter_name"}

    ctx = AdapterParseContext(source_code="  mock_partner_a  ", adapter_name="  mock_partner_a  ")
    assert ctx.source_code == "mock_partner_a"
    assert ctx.adapter_name == "mock_partner_a"

    with pytest.raises(ValidationError):
        ctx.source_code = "other"  # type: ignore[misc]

    for forbidden_field, forbidden_val in (
        ("declared_timezone", "Asia/Riyadh"),
        ("source_configs", {}),
        ("tenant_id", "00000000-0000-0000-0000-000000000001"),
        ("branch_id", "00000000-0000-0000-0000-000000000002"),
        ("db_session", object()),
        ("api_secret", "super-secret"),
    ):
        with pytest.raises(ValidationError):
            AdapterParseContext(
                source_code="mock_partner_a",
                adapter_name="mock_partner_a",
                **{forbidden_field: forbidden_val},
            )

    registry = create_default_adapter_registry()
    assert isinstance(registry, AdapterRegistry)
    assert registry.list_registered() == (
        ("mock_partner_a", "1.0.0"),
        ("mock_partner_b", "1.0.0"),
    )
    assert DEFAULT_ADAPTER_REGISTRY.list_registered() == registry.list_registered()

    adapter_a = registry.get("mock_partner_a")
    adapter_b = registry.get("mock_partner_b")
    assert isinstance(adapter_a, BasePartnerAdapter)
    assert isinstance(adapter_b, BasePartnerAdapter)
    assert isinstance(adapter_a, MockPartnerAAdapter)
    assert isinstance(adapter_b, MockPartnerBAdapter)
    assert adapter_a.adapter_name == "mock_partner_a"
    assert adapter_a.adapter_version == "1.0.0"
    assert adapter_b.adapter_name == "mock_partner_b"
    assert adapter_b.adapter_version == "1.0.0"
    assert registry.get_version("mock_partner_a") == "1.0.0"
    assert registry.get_version("mock_partner_b") == "1.0.0"
    assert registry.has("mock_partner_a") is True
    assert registry.has("mock_partner_b") is True

    # Fail-closed registry lookups: unknown, case mismatch, blank, whitespace, non-str
    for bad_name in ("", "   ", "MOCK_PARTNER_A", "partner_c", "talabat", None, 123):
        assert registry.has(bad_name) is False  # type: ignore[arg-type]
        with pytest.raises(ParseError) as exc_info:
            registry.get(bad_name)  # type: ignore[arg-type]
        assert exc_info.value.reason_code == "UNSUPPORTED_EVENT"
        with pytest.raises(ParseError) as ver_exc:
            registry.get_version(bad_name)  # type: ignore[arg-type]
        assert ver_exc.value.reason_code == "UNSUPPORTED_EVENT"

    # Duplicate adapter registration must also fail closed
    with pytest.raises(ValueError, match="Duplicate"):
        AdapterRegistry([MockPartnerAAdapter(), MockPartnerAAdapter()])

    # Context adapter_name mismatch must fail closed with PARSE_ERROR
    with pytest.raises(ParseError) as mismatch_exc:
        adapter_a.parse(_json_bytes(_sample_partner_a_order_upsert()), _partner_b_context())
    assert mismatch_exc.value.reason_code == "PARSE_ERROR"


# =============================================================================
# 2. Partner A Single Event Parsing (ORDER_UPSERT, Status-less UPSERT, STATUS_CHANGE)
# =============================================================================


@pytest.mark.structural
def test_slice2_partner_a_single_order_upsert_and_status_change():
    """
    Verifies Partner A nested format parsing for:
    - Full `ORDER_UPSERT` with `revision_seq`, `totals`, `lines`, `item_description`,
      `options`, `quantity: int`, and allowlisted `source_extras`.
    - Valid `ORDER_UPSERT` omitting `order.status` (`source_status_raw = None`, per Plan §10).
    - `STATUS_CHANGE` event including `cancelled_at` and `cancel_reason_raw`.
    """
    adapter = MockPartnerAAdapter()
    ctx = _partner_a_context()

    # 1. Full ORDER_UPSERT
    events = adapter.parse(_json_bytes(_sample_partner_a_order_upsert()), ctx)
    assert len(events) == 1
    ev = events[0]
    assert isinstance(ev, CanonicalEvent)
    assert ev.schema_version == 1
    assert ev.kind == "ORDER_UPSERT"
    assert ev.source_code == "mock_partner_a"
    assert ev.external_store_id == "MOCK-A-STORE-101"
    assert ev.external_order_id == "ORD-A-1001"
    assert ev.external_event_id == "evt-a-0001"
    assert ev.event_time == SourceTimestampValue(
        raw_value="2026-12-07T11:30:00Z", has_explicit_offset=True
    )
    assert ev.placed_at == SourceTimestampValue(
        raw_value="2026-12-07T11:29:45+00:00", has_explicit_offset=True
    )
    assert ev.source_status_raw == "ORDER_CREATED"
    assert ev.source_version == 1
    assert ev.source_updated_at is None
    assert ev.currency == "SAR"
    assert ev.total_amount == Decimal("95.500")
    assert ev.subtotal_amount == Decimal("80.000")
    assert ev.discount_total == Decimal("5.000")
    assert ev.delivery_fee == Decimal("10.000")
    assert ev.tax_total == Decimal("10.500")
    assert ev.has_quality_warning is False

    assert len(ev.items) == 2
    item1, item2 = ev.items
    assert isinstance(item1, CanonicalOrderItem)
    assert item1.line_no == 1
    assert item1.external_item_id == "SKU-BURGER-01"
    assert item1.item_name == "Classic Beef Burger"
    assert item1.item_description == "Chargrilled patty with aged cheddar"
    assert item1.unit_price == Decimal("35.000")
    assert item1.quantity == 2 and type(item1.quantity) is int
    assert item1.line_total == Decimal("70.000")
    assert item1.options == (
        CanonicalItemOption(name="Extra Cheddar", price_delta=Decimal("5.000"), quantity=1),
        CanonicalItemOption(name="Promo Discount", price_delta=Decimal("-2.500"), quantity=1),
    )
    assert item2.line_no == 2
    assert item2.item_description == "Crispy crinkle cut"
    assert item2.options is None

    # Option A — Assertion A: adapter helper produces JSON-compatible Python lists
    raw_order_extras = extract_allowlisted_extras(
        _sample_partner_a_order_upsert()["order"],
        {"platform_tags": "str_list"},
    )
    assert raw_order_extras is not None
    assert type(raw_order_extras["platform_tags"]) is list
    assert raw_order_extras["platform_tags"] == ["PRIORITY_PACK", "NO_CUTLERY"]

    # Option A — Assertion B: CanonicalEvent deeply freezes source_extras in memory (Slice 1 contract)
    assert ev.source_extras is not None
    assert isinstance(ev.source_extras, MappingProxyType)
    assert isinstance(ev.source_extras["partner_meta"], MappingProxyType)
    assert ev.source_extras["channel"] == "delivery_app"
    assert ev.source_extras["brand_tag"] == "ALPHA_BRAND"
    assert ev.source_extras["fulfillment_mode"] == "DELIVERY"
    assert ev.source_extras["is_scheduled"] is False
    assert type(ev.source_extras["platform_tags"]) is tuple
    assert ev.source_extras["platform_tags"] == ("PRIORITY_PACK", "NO_CUTLERY")
    assert ev.source_extras["partner_meta"]["dispatch_tier"] == "STANDARD"
    assert ev.source_extras["partner_meta"]["kitchen_priority"] == 2
    with pytest.raises(TypeError):
        ev.source_extras["channel"] = "mutated"  # type: ignore[index]
    with pytest.raises(TypeError):
        ev.source_extras["partner_meta"]["dispatch_tier"] = "mutated"  # type: ignore[index]

    # Option A — Assertion C: JSON serialization restores JSON-compatible Python lists
    dumped_json = ev.model_dump(mode="json")
    assert type(dumped_json["source_extras"]) is dict
    assert type(dumped_json["source_extras"]["platform_tags"]) is list
    assert dumped_json["source_extras"]["platform_tags"] == ["PRIORITY_PACK", "NO_CUTLERY"]

    # 2. Valid ORDER_UPSERT without status (`source_status_raw = None` per §10)
    statusless = _sample_partner_a_order_upsert()
    statusless["envelope"]["event_type"] = "ORDER_UPDATED"
    statusless["order"]["revision_seq"] = 2
    del statusless["order"]["status"]
    events_statusless = adapter.parse(_json_bytes(statusless), ctx)
    assert len(events_statusless) == 1
    assert events_statusless[0].kind == "ORDER_UPSERT"
    assert events_statusless[0].source_status_raw is None
    assert events_statusless[0].source_version == 2

    # 3. STATUS_CHANGE including cancellation fields
    status_payload = {
        "envelope": {
            "event_id": "evt-a-cancel-01",
            "event_type": "ORDER_STATUS_CHANGED",
            "occurred_at": "2026-12-07T11:45:00Z",
        },
        "merchant": {"store_id": "MOCK-A-STORE-101"},
        "order": {
            "order_ref": "ORD-A-1001",
            "status": "ORDER_CANCELLED",
            "cancelled_at": "2026-12-07T11:44:55Z",
            "cancel_reason": "STORE_OUT_OF_STOCK",
        },
    }
    cancel_events = adapter.parse(_json_bytes(status_payload), ctx)
    assert len(cancel_events) == 1
    cev = cancel_events[0]
    assert cev.kind == "STATUS_CHANGE"
    assert cev.source_status_raw == "ORDER_CANCELLED"
    assert cev.cancelled_at == SourceTimestampValue(
        raw_value="2026-12-07T11:44:55Z", has_explicit_offset=True
    )
    assert cev.cancel_reason_raw == "STORE_OUT_OF_STOCK"
    assert cev.items == ()
    assert cev.total_amount is None


# =============================================================================
# 3. Partner A Batch Ordering & A2 All-or-Nothing Semantics
# =============================================================================


@pytest.mark.structural
def test_slice2_partner_a_batch_ordering_and_a2_all_or_nothing():
    """
    Verifies:
    - Multi-event batch returns events in exact input ordinal sequence (`event_ordinal` 0..N-1).
    - `batch_id` is propagated to allowlisted `source_extras`.
    - A2 all-or-nothing: a single invalid event anywhere in the batch fails the ENTIRE batch
      with the exact `ParseError` classification and produces ZERO partial events.
    """
    adapter = MockPartnerAAdapter()
    ctx = _partner_a_context()

    ev0 = _sample_partner_a_order_upsert()
    ev1 = {
        "envelope": {
            "event_id": "evt-a-0002",
            "event_type": "ORDER_STATUS_CHANGED",
            "occurred_at": "2026-12-07T11:32:00Z",
        },
        "merchant": {"store_id": "MOCK-A-STORE-101"},
        "order": {"order_ref": "ORD-A-1001", "status": "STORE_ACCEPTED"},
    }
    ev2 = {
        "envelope": {
            "event_id": "evt-a-0003",
            "event_type": "ORDER_STATUS_CHANGED",
            "occurred_at": "2026-12-07T11:40:00Z",
        },
        "merchant": {"store_id": "MOCK-A-STORE-101"},
        "order": {"order_ref": "ORD-A-1001", "status": "KITCHEN_PREPARING"},
    }

    batch_payload = {"batch_id": "batch-a-2026-01", "events": [ev0, ev1, ev2]}
    results = adapter.parse(_json_bytes(batch_payload), ctx)
    assert len(results) == 3
    assert [e.external_event_id for e in results] == ["evt-a-0001", "evt-a-0002", "evt-a-0003"]
    assert [e.kind for e in results] == ["ORDER_UPSERT", "STATUS_CHANGE", "STATUS_CHANGE"]
    assert [e.source_status_raw for e in results] == [
        "ORDER_CREATED",
        "STORE_ACCEPTED",
        "KITCHEN_PREPARING",
    ]
    assert all(e.source_extras and e.source_extras["batch_id"] == "batch-a-2026-01" for e in results)

    # A2 All-or-Nothing: corrupt 2nd event -> entire batch fails (MISSING_FIELD)
    bad_ev1 = {
        "envelope": {
            "event_id": "evt-a-bad",
            "event_type": "ORDER_STATUS_CHANGED",
            "occurred_at": "2026-12-07T11:32:00Z",
        },
        "merchant": {"store_id": "MOCK-A-STORE-101"},
        "order": {"status": "STORE_ACCEPTED"},  # missing order_ref
    }
    with pytest.raises(ParseError) as exc_missing:
        adapter.parse(_json_bytes({"batch_id": "batch-fail-1", "events": [ev0, bad_ev1, ev2]}), ctx)
    assert exc_missing.value.reason_code == "MISSING_FIELD"

    # A2 All-or-Nothing: unsupported 3rd event -> entire batch fails (UNSUPPORTED_EVENT)
    unsupported_ev2 = {
        "envelope": {
            "event_id": "evt-a-gps",
            "event_type": "DRIVER_GPS_PING",
            "occurred_at": "2026-12-07T11:41:00Z",
        },
        "merchant": {"store_id": "MOCK-A-STORE-101"},
        "order": {"order_ref": "ORD-A-1001"},
    }
    with pytest.raises(ParseError) as exc_unsup:
        adapter.parse(_json_bytes({"events": [ev0, ev1, unsupported_ev2]}), ctx)
    assert exc_unsup.value.reason_code == "UNSUPPORTED_EVENT"

    # Empty batch or mixed top-level envelope+events rejected as PARSE_ERROR
    with pytest.raises(ParseError) as exc_empty:
        adapter.parse(_json_bytes({"events": []}), ctx)
    assert exc_empty.value.reason_code == "PARSE_ERROR"

    mixed = _sample_partner_a_order_upsert()
    mixed["events"] = [ev1]
    with pytest.raises(ParseError) as exc_mixed:
        adapter.parse(_json_bytes(mixed), ctx)
    assert exc_mixed.value.reason_code == "PARSE_ERROR"


# =============================================================================
# 4. Partner B Flat Format & Missing external_event_id (Zero Fingerprinting)
# =============================================================================


@pytest.mark.structural
def test_slice2_partner_b_flat_format_and_missing_external_event_id():
    """
    Verifies Partner B structurally different flat format:
    - Maps `vendor_outlet_code` -> `external_store_id`, `ticket_no` -> `external_order_id`.
    - Preserves `state_code` verbatim in `source_status_raw` without mapping.
    - Preserves missing `notice_id` as `external_event_id = None` (zero fingerprint generated).
    - Maps `last_modified_local_time` -> `source_updated_at` (or `None` when absent).
    - Supports flat `STATUS_CHANGE` (`TICKET_STATE`) including void/cancellation fields.
    """
    adapter = MockPartnerBAdapter()
    ctx = _partner_b_context()

    # 1. Flat ORDER_UPSERT with notice_id and last_modified_local_time
    events = adapter.parse(_json_bytes(_sample_partner_b_ticket_upsert()), ctx)
    assert len(events) == 1
    ev = events[0]
    assert ev.kind == "ORDER_UPSERT"
    assert ev.source_code == "mock_partner_b"
    assert ev.external_store_id == "MOCK-B-OUTLET-202"
    assert ev.external_order_id == "TKT-B-5001"
    assert ev.external_event_id == "ntc-b-0001"
    assert ev.source_status_raw == "10_NEW"
    assert ev.source_version is None
    assert ev.placed_at == SourceTimestampValue(
        raw_value="2026-12-07T14:30:00", has_explicit_offset=False
    )
    assert ev.source_updated_at == SourceTimestampValue(
        raw_value="2026-12-07T14:31:00", has_explicit_offset=False
    )
    assert ev.event_time == SourceTimestampValue(
        raw_value="2026-12-07T14:31:00", has_explicit_offset=False
    )
    assert ev.currency == "SAR"
    assert ev.total_amount == Decimal("77.000")
    assert ev.subtotal_amount == Decimal("62.000")
    assert ev.delivery_fee == Decimal("15.000")
    assert ev.has_quality_warning is False
    assert len(ev.items) == 2
    assert ev.items[0].item_name == "Chicken Shawarma Wrap"
    assert ev.items[0].item_description == "Garlic sauce and pickles in flatbread"
    assert ev.items[0].quantity == 2 and type(ev.items[0].quantity) is int
    assert ev.items[0].options == (
        CanonicalItemOption(name="Extra Garlic", price_delta=Decimal("2.000"), quantity=1),
    )

    # 2. Missing notice_id AND missing last_modified_local_time -> both strictly None
    no_id_payload = _sample_partner_b_ticket_upsert()
    del no_id_payload["notice_id"]
    del no_id_payload["last_modified_local_time"]
    ev_no_id = adapter.parse(_json_bytes(no_id_payload), ctx)[0]
    assert ev_no_id.external_event_id is None
    assert ev_no_id.source_updated_at is None
    assert ev_no_id.event_time == SourceTimestampValue(
        raw_value="2026-12-07T14:30:00", has_explicit_offset=False
    )

    # 3. Flat STATUS_CHANGE (`TICKET_STATE`) with explicit null notice_id and raw void code
    void_payload = {
        "notice_kind": "TICKET_STATE",
        "notice_id": None,
        "vendor_outlet_code": "MOCK-B-OUTLET-202",
        "ticket_no": "TKT-B-5001",
        "state_code": "99_VOIDED",
        "event_local_time": "2026-12-07T14:55:00",
        "voided_local_time": "2026-12-07T14:54:50",
        "void_reason": "KITCHEN_CLOSED",
    }
    ev_void = adapter.parse(_json_bytes(void_payload), ctx)[0]
    assert ev_void.kind == "STATUS_CHANGE"
    assert ev_void.external_event_id is None
    assert ev_void.source_status_raw == "99_VOIDED"
    assert ev_void.event_time == SourceTimestampValue(
        raw_value="2026-12-07T14:55:00", has_explicit_offset=False
    )
    assert ev_void.cancelled_at == SourceTimestampValue(
        raw_value="2026-12-07T14:54:50", has_explicit_offset=False
    )
    assert ev_void.cancel_reason_raw == "KITCHEN_CLOSED"
    assert ev_void.items == ()
    assert ev_void.source_extras is None


# =============================================================================
# 5. Partner B Calculated line_total & has_quality_warning = True
# =============================================================================


@pytest.mark.structural
def test_slice2_partner_b_calculated_line_total_and_quality_warning():
    """
    Verifies Partner B calculates missing `line_total` via exact Decimal arithmetic
    (`unit_price * quantity`), assigns 1-based `line_no` when `pos` is omitted, and sets
    `CanonicalEvent.has_quality_warning = True` ONLY when a line total was calculated.
    """
    adapter = MockPartnerBAdapter()
    ctx = _partner_b_context()

    payload = _sample_partner_b_ticket_upsert()
    payload["basket"] = [
        {
            "sku": "B-FALAFEL-01",
            "title": "Falafel Plate",
            "desc": "Served with tahini and pita",
            "unit_cost": "13.335",
            "qty": 3,
            # line_total intentionally omitted
            "addons": [{"label": "Tahini Dip", "extra_cost": "1.500", "count": 2}],
        },
        {
            "sku": "B-WATER-01",
            "title": "Sparkling Water",
            "desc": None,
            "unit_cost": "4.000",
            "qty": 2,
            "line_total": None,  # explicitly null -> also calculated
        },
    ]

    ev = adapter.parse(_json_bytes(payload), ctx)[0]
    assert ev.has_quality_warning is True
    assert len(ev.items) == 2

    first, second = ev.items
    assert first.line_no == 1
    assert first.item_description == "Served with tahini and pita"
    assert first.unit_price == Decimal("13.335")
    assert first.quantity == 3 and type(first.quantity) is int
    assert first.line_total == Decimal("40.005")
    assert first.options == (
        CanonicalItemOption(name="Tahini Dip", price_delta=Decimal("1.500"), quantity=2),
    )

    assert second.line_no == 2
    assert second.item_description is None
    assert second.line_total == Decimal("8.000")


# =============================================================================
# 6. Decimal Precision (parse_float=Decimal) & Invalid Numeric Rejection
# =============================================================================


@pytest.mark.structural
def test_slice2_decimal_precision_and_invalid_numeric_rejection():
    """
    Verifies:
    - JSON numeric literals (e.g. `19.995`, `0.3`) are decoded with `parse_float=Decimal`
      with zero IEEE-754 drift and quantized to `NUMERIC(14, 3)`.
    - `NaN`, `Infinity`, `-Infinity`, >3 fractional digits, negative prices, non-integer
      quantities (`1.5`, `2.0`), boolean quantities (`true`), and `0` quantity are rejected
      with `ParseError(reason_code='PARSE_ERROR')`.
    """
    adapter_a = MockPartnerAAdapter()
    adapter_b = MockPartnerBAdapter()

    # Raw JSON with unquoted JSON decimal numbers (not strings)
    raw_json_numbers = b"""
    {
      "envelope": {
        "event_id": "evt-dec-1",
        "event_type": "ORDER_CREATED",
        "occurred_at": "2026-12-07T11:30:00Z"
      },
      "merchant": {"store_id": "MOCK-A-STORE-101"},
      "order": {
        "order_ref": "ORD-DEC-1",
        "placed_at": "2026-12-07T11:29:50Z",
        "currency": "SAR",
        "totals": {"total": 19.995, "subtotal": 19.995, "tax": 0},
        "lines": [
          {
            "line_no": 1,
            "item_name": "Precision Dish",
            "unit_price": 6.665,
            "quantity": 3,
            "line_total": 19.995
          }
        ]
      }
    }
    """
    ev = adapter_a.parse(raw_json_numbers, _partner_a_context())[0]
    assert ev.total_amount == Decimal("19.995")
    assert ev.items[0].unit_price == Decimal("6.665")
    assert ev.items[0].line_total == Decimal("19.995")
    assert ev.tax_total == Decimal("0.000")

    # NaN / Infinity / -Infinity rejected in BOTH adapters
    for bad_const in (b"NaN", b"Infinity", b"-Infinity"):
        bad_a = raw_json_numbers.replace(b"19.995", bad_const, 1)
        with pytest.raises(ParseError) as exc_a:
            adapter_a.parse(bad_a, _partner_a_context())
        assert exc_a.value.reason_code == "PARSE_ERROR"

        bad_b = _json_bytes(_sample_partner_b_ticket_upsert()).replace(b'"77.000"', bad_const, 1)
        with pytest.raises(ParseError) as exc_b:
            adapter_b.parse(bad_b, _partner_b_context())
        assert exc_b.value.reason_code == "PARSE_ERROR"

    # >3 fractional digits rejected
    too_precise = _sample_partner_a_order_upsert()
    too_precise["order"]["totals"]["total"] = "10.1234"
    with pytest.raises(ParseError) as exc_scale:
        adapter_a.parse(_json_bytes(too_precise), _partner_a_context())
    assert exc_scale.value.reason_code == "PARSE_ERROR"

    # Negative amount rejected
    negative_total = _sample_partner_b_ticket_upsert()
    negative_total["grand_total"] = "-1.000"
    with pytest.raises(ParseError) as exc_neg:
        adapter_b.parse(_json_bytes(negative_total), _partner_b_context())
    assert exc_neg.value.reason_code == "PARSE_ERROR"

    # Non-integer / float / boolean / zero quantities rejected
    for bad_qty_json in (b"1.5", b"2.0", b"true", b"false", b"0", b"-1", b'"2"'):
        raw_bad_qty = _json_bytes(_sample_partner_a_order_upsert()).replace(
            b'"quantity": 2', b'"quantity": ' + bad_qty_json, 1
        )
        with pytest.raises(ParseError) as exc_qty:
            adapter_a.parse(raw_bad_qty, _partner_a_context())
        assert exc_qty.value.reason_code == "PARSE_ERROR"


# =============================================================================
# 7. Timestamp Neutrality — Explicit & Local Timestamps (Decision 1 & MP-1)
# =============================================================================


@pytest.mark.structural
def test_slice2_timestamps_explicit_and_local_neutrality_decision_1():
    """
    Verifies Decision 1 & MP-1:
    - Adapter A preserves explicit offset timestamps (`Z`, `+03:00`, `-05:00`) verbatim
      with `has_explicit_offset = True`.
    - Adapter A receiving a local timestamp WITHOUT an offset preserves it verbatim with
      `has_explicit_offset = False` (NEVER invents `Z` or any timezone; downstream T2
      Contract Validator rejects with `MISSING_DECLARED_TIMEZONE`).
    - Adapter B preserves local timestamps verbatim with `has_explicit_offset = False`
      (NEVER assumes `UTC` or `Asia/Riyadh`) and also preserves explicit offsets if sent.
    - Date-only or syntactically invalid timestamps raise `ParseError(reason_code='PARSE_ERROR')`.
    """
    adapter_a = MockPartnerAAdapter()
    adapter_b = MockPartnerBAdapter()

    # Partner A explicit offsets (+03:00 and Z) preserved verbatim
    explicit_a = _sample_partner_a_order_upsert()
    explicit_a["envelope"]["occurred_at"] = "2026-12-07T14:30:00+03:00"
    explicit_a["order"]["placed_at"] = "2026-12-07T06:29:45-05:00"
    ev_exp = adapter_a.parse(_json_bytes(explicit_a), _partner_a_context())[0]
    assert ev_exp.event_time.raw_value == "2026-12-07T14:30:00+03:00"
    assert ev_exp.event_time.has_explicit_offset is True
    assert ev_exp.placed_at == SourceTimestampValue(
        raw_value="2026-12-07T06:29:45-05:00", has_explicit_offset=True
    )

    # Partner A local timestamp without offset -> preserved unresolved (Decision 1)
    local_a = _sample_partner_a_order_upsert()
    local_a["envelope"]["occurred_at"] = "2026-12-07T14:30:00"
    local_a["order"]["placed_at"] = "2026-12-07T14:29:00"
    ev_local_a = adapter_a.parse(_json_bytes(local_a), _partner_a_context())[0]
    assert ev_local_a.event_time.raw_value == "2026-12-07T14:30:00"
    assert ev_local_a.event_time.has_explicit_offset is False
    assert ev_local_a.placed_at == SourceTimestampValue(
        raw_value="2026-12-07T14:29:00", has_explicit_offset=False
    )

    # Partner B local timestamps preserved verbatim without inventing UTC or Asia/Riyadh
    ev_local_b = adapter_b.parse(_json_bytes(_sample_partner_b_ticket_upsert()), _partner_b_context())[0]
    assert ev_local_b.placed_at == SourceTimestampValue(
        raw_value="2026-12-07T14:30:00", has_explicit_offset=False
    )
    assert ev_local_b.source_updated_at == SourceTimestampValue(
        raw_value="2026-12-07T14:31:00", has_explicit_offset=False
    )
    assert "+03:00" not in ev_local_b.placed_at.raw_value
    assert "Z" not in ev_local_b.placed_at.raw_value

    # Invalid / date-only timestamps rejected with PARSE_ERROR
    for bad_ts in ("2026-12-07", "not-a-date", "2026-02-30T10:00:00Z", 1733571000):
        bad_a = _sample_partner_a_order_upsert()
        bad_a["envelope"]["occurred_at"] = bad_ts
        with pytest.raises(ParseError) as exc_a:
            adapter_a.parse(_json_bytes(bad_a), _partner_a_context())
        assert exc_a.value.reason_code == "PARSE_ERROR"

        bad_b = _sample_partner_b_ticket_upsert()
        bad_b["created_local_time"] = bad_ts
        with pytest.raises(ParseError) as exc_b:
            adapter_b.parse(_json_bytes(bad_b), _partner_b_context())
        assert exc_b.value.reason_code == "PARSE_ERROR"


# =============================================================================
# 8. PII Allowlist & Recursive Stripping (Decision 2)
# =============================================================================


@pytest.mark.structural
def test_slice2_pii_allowlist_recursive_stripping_partner_a_and_b():
    """
    Verifies Decision 2:
    - Explicit per-adapter Allowlists strictly control `source_extras`.
    - Customer / buyer PII injected at top-level, inside nested metadata objects, inside
      unknown fields, and inside order line/modifier objects NEVER leaks into `source_extras`,
      canonical item fields, or serialized `CanonicalEvent` JSON.
    """
    pii_sentinels = [
        "Alice Synthetic Customer",
        "+966501112223",
        "alice.pii@example.invalid",
        "123 King Fahd Rd Apt 9",
        "Bob Buyer PII",
        "+966559998887",
        "bob.buyer@example.invalid",
        "456 Olaya Street Villa 4",
        "SECRET_EXTRA_UNLISTED",
    ]

    # --- Partner A with PII injected everywhere ---
    pa = _sample_partner_a_order_upsert()
    pa["customer"] = {
        "customer_name": "Alice Synthetic Customer",
        "customer_phone": "+966501112223",
        "email": "alice.pii@example.invalid",
        "customer_address": "123 King Fahd Rd Apt 9",
    }
    pa["email"] = "alice.pii@example.invalid"
    pa["buyer_name"] = "Bob Buyer PII"
    pa["buyer_phone"] = "+966559998887"
    pa["envelope"]["customer_phone"] = "+966501112223"
    pa["envelope"]["unlisted_field"] = "SECRET_EXTRA_UNLISTED"
    pa["merchant"]["customer_address"] = "123 King Fahd Rd Apt 9"
    pa["order"]["customer"] = {"name": "Alice Synthetic Customer"}
    pa["order"]["customer_name"] = "Alice Synthetic Customer"
    pa["order"]["buyer_email"] = "bob.buyer@example.invalid"
    pa["order"]["partner_meta"]["customer_phone"] = "+966501112223"
    pa["order"]["partner_meta"]["buyer_address"] = "456 Olaya Street Villa 4"
    pa["order"]["partner_meta"]["nested_customer"] = {
        "customer_name": "Alice Synthetic Customer",
        "email": "alice.pii@example.invalid",
    }
    pa["order"]["lines"][0]["customer_name"] = "Alice Synthetic Customer"
    pa["order"]["lines"][0]["customer_phone"] = "+966501112223"
    pa["order"]["lines"][0]["buyer_note"] = "456 Olaya Street Villa 4"
    pa["order"]["lines"][0]["modifiers"][0]["email"] = "alice.pii@example.invalid"

    ev_a = MockPartnerAAdapter().parse(_json_bytes(pa), _partner_a_context())[0]
    dumped_a = json.dumps(ev_a.model_dump(mode="json"), ensure_ascii=False)
    for sentinel in pii_sentinels:
        assert sentinel not in dumped_a, f"PII sentinel leaked in Partner A output: {sentinel!r}"
    assert ev_a.source_extras is not None
    assert set(ev_a.source_extras["partner_meta"].keys()) == {"dispatch_tier", "kitchen_priority"}
    assert "unlisted_field" not in ev_a.source_extras
    assert "customer" not in ev_a.source_extras
    assert ev_a.items[0].item_description == "Chargrilled patty with aged cheddar"

    # --- Partner B with PII injected everywhere ---
    pb = _sample_partner_b_ticket_upsert()
    pb["customer"] = {
        "customer_name": "Alice Synthetic Customer",
        "customer_phone": "+966501112223",
    }
    pb["customer_name"] = "Alice Synthetic Customer"
    pb["customer_phone"] = "+966501112223"
    pb["customer_address"] = "123 King Fahd Rd Apt 9"
    pb["email"] = "alice.pii@example.invalid"
    pb["buyer_name"] = "Bob Buyer PII"
    pb["buyer_phone"] = "+966559998887"
    pb["buyer_email"] = "bob.buyer@example.invalid"
    pb["buyer_address"] = "456 Olaya Street Villa 4"
    pb["unlisted_top_key"] = "SECRET_EXTRA_UNLISTED"
    pb["dispatch_meta"]["customer_phone"] = "+966501112223"
    pb["dispatch_meta"]["buyer_name"] = "Bob Buyer PII"
    pb["dispatch_meta"]["nested"] = {"email": "bob.buyer@example.invalid"}
    pb["basket"][0]["customer_phone"] = "+966501112223"
    pb["basket"][0]["buyer_address"] = "456 Olaya Street Villa 4"
    pb["basket"][0]["addons"][0]["customer_name"] = "Alice Synthetic Customer"

    ev_b = MockPartnerBAdapter().parse(_json_bytes(pb), _partner_b_context())[0]
    dumped_b = json.dumps(ev_b.model_dump(mode="json"), ensure_ascii=False)
    for sentinel in pii_sentinels:
        assert sentinel not in dumped_b, f"PII sentinel leaked in Partner B output: {sentinel!r}"
    assert ev_b.source_extras is not None
    assert set(ev_b.source_extras.keys()) == {
        "service_channel",
        "pos_terminal_type",
        "order_origin_code",
        "dispatch_meta",
    }
    assert set(ev_b.source_extras["dispatch_meta"].keys()) == {"zone_tier", "is_express"}
    assert ev_b.items[0].item_description == "Garlic sauce and pickles in flatbread"

    # Defense-in-depth check: even a misconfigured allowlist naming a PII key is blocked
    assert extract_allowlisted_extras(
        {
            "customer_phone": "+966501112223",
            "buyer_email": "bob.buyer@example.invalid",
            "channel": "delivery_app",
        },
        {
            "customer_phone": "str",
            "buyer_email": "str",
            "channel": "str",
        },
    ) == {"channel": "delivery_app"}


# =============================================================================
# 9. All Three ParseError Classifications (`PARSE_ERROR`, `MISSING_FIELD`, `UNSUPPORTED_EVENT`)
# =============================================================================


@pytest.mark.structural
def test_slice2_all_three_parse_error_classifications():
    """
    Verifies both adapters produce the exact classified `ParseError.reason_code` across:
    - `PARSE_ERROR` (corrupt UTF-8, invalid JSON, non-object JSON, duplicate `line_no`,
      invalid currency, wrong types).
    - `MISSING_FIELD` (missing envelope/merchant/order/flat required fields or line fields).
    - `UNSUPPORTED_EVENT` (unknown `event_type` in Partner A, unknown `notice_kind` in Partner B).
    """
    adapter_a = MockPartnerAAdapter()
    adapter_b = MockPartnerBAdapter()

    # --- PARSE_ERROR ---
    for bad_raw in (b"", b"\xff\xfe\xfd", b"{not valid json", b"[1, 2, 3]", b'"just-a-string"'):
        with pytest.raises(ParseError) as exc_a:
            adapter_a.parse(bad_raw, _partner_a_context())
        assert exc_a.value.reason_code == "PARSE_ERROR"

        with pytest.raises(ParseError) as exc_b:
            adapter_b.parse(bad_raw, _partner_b_context())
        assert exc_b.value.reason_code == "PARSE_ERROR"

    # Duplicate line_no -> PARSE_ERROR
    dup_lines_a = _sample_partner_a_order_upsert()
    dup_lines_a["order"]["lines"][1]["line_no"] = 1
    with pytest.raises(ParseError) as exc_dup:
        adapter_a.parse(_json_bytes(dup_lines_a), _partner_a_context())
    assert exc_dup.value.reason_code == "PARSE_ERROR"

    # Invalid ISO currency -> PARSE_ERROR
    bad_curr_b = _sample_partner_b_ticket_upsert()
    bad_curr_b["currency_code"] = "riyal"
    with pytest.raises(ParseError) as exc_curr:
        adapter_b.parse(_json_bytes(bad_curr_b), _partner_b_context())
    assert exc_curr.value.reason_code == "PARSE_ERROR"

    # --- MISSING_FIELD ---
    # Partner A missing merchant.store_id
    missing_store_a = _sample_partner_a_order_upsert()
    del missing_store_a["merchant"]["store_id"]
    with pytest.raises(ParseError) as exc_m1:
        adapter_a.parse(_json_bytes(missing_store_a), _partner_a_context())
    assert exc_m1.value.reason_code == "MISSING_FIELD"

    # Partner A missing order.totals.total on ORDER_UPSERT
    missing_total_a = _sample_partner_a_order_upsert()
    del missing_total_a["order"]["totals"]["total"]
    with pytest.raises(ParseError) as exc_m2:
        adapter_a.parse(_json_bytes(missing_total_a), _partner_a_context())
    assert exc_m2.value.reason_code == "MISSING_FIELD"

    # Partner A missing line_total on ORDER_UPSERT line
    missing_lt_a = _sample_partner_a_order_upsert()
    del missing_lt_a["order"]["lines"][0]["line_total"]
    with pytest.raises(ParseError) as exc_m3:
        adapter_a.parse(_json_bytes(missing_lt_a), _partner_a_context())
    assert exc_m3.value.reason_code == "MISSING_FIELD"

    # Partner B missing vendor_outlet_code
    missing_outlet_b = _sample_partner_b_ticket_upsert()
    del missing_outlet_b["vendor_outlet_code"]
    with pytest.raises(ParseError) as exc_m4:
        adapter_b.parse(_json_bytes(missing_outlet_b), _partner_b_context())
    assert exc_m4.value.reason_code == "MISSING_FIELD"

    # Partner B missing ticket_no
    missing_ticket_b = _sample_partner_b_ticket_upsert()
    missing_ticket_b["ticket_no"] = "   "
    with pytest.raises(ParseError) as exc_m5:
        adapter_b.parse(_json_bytes(missing_ticket_b), _partner_b_context())
    assert exc_m5.value.reason_code == "MISSING_FIELD"

    # Partner B missing basket item title
    missing_title_b = _sample_partner_b_ticket_upsert()
    del missing_title_b["basket"][0]["title"]
    with pytest.raises(ParseError) as exc_m6:
        adapter_b.parse(_json_bytes(missing_title_b), _partner_b_context())
    assert exc_m6.value.reason_code == "MISSING_FIELD"

    # --- UNSUPPORTED_EVENT ---
    unsup_a = _sample_partner_a_order_upsert()
    unsup_a["envelope"]["event_type"] = "MENU_CATALOG_UPDATED"
    with pytest.raises(ParseError) as exc_u1:
        adapter_a.parse(_json_bytes(unsup_a), _partner_a_context())
    assert exc_u1.value.reason_code == "UNSUPPORTED_EVENT"

    unsup_b = _sample_partner_b_ticket_upsert()
    unsup_b["notice_kind"] = "COURIER_LOCATION_TICK"
    with pytest.raises(ParseError) as exc_u2:
        adapter_b.parse(_json_bytes(unsup_b), _partner_b_context())
    assert exc_u2.value.reason_code == "UNSUPPORTED_EVENT"


# =============================================================================
# 10. Determinism — Identical Raw Bytes Produce Identical CanonicalEvents
# =============================================================================


@pytest.mark.structural
def test_slice2_determinism_identical_bytes_identical_canonical_events():
    """
    Verifies repeated parsing of identical bytes yields identical `CanonicalEvent` instances
    and byte-identical JSON dumps for Partner A (single & batch) and Partner B.
    """
    raw_a = _json_bytes(_sample_partner_a_order_upsert())
    raw_a_batch = _json_bytes(
        {
            "batch_id": "det-batch-1",
            "events": [
                _sample_partner_a_order_upsert(),
                {
                    "envelope": {
                        "event_id": "evt-det-2",
                        "event_type": "ORDER_STATUS_CHANGED",
                        "occurred_at": "2026-12-07T11:35:00Z",
                    },
                    "merchant": {"store_id": "MOCK-A-STORE-101"},
                    "order": {"order_ref": "ORD-A-1001", "status": "READY_FOR_COURIER"},
                },
            ],
        }
    )
    raw_b = _json_bytes(_sample_partner_b_ticket_upsert())

    adapter_a = MockPartnerAAdapter()
    adapter_b = MockPartnerBAdapter()
    ctx_a = _partner_a_context()
    ctx_b = _partner_b_context()

    for adapter, raw, ctx in (
        (adapter_a, raw_a, ctx_a),
        (adapter_a, raw_a_batch, ctx_a),
        (adapter_b, raw_b, ctx_b),
    ):
        first = adapter.parse(raw, ctx)
        first_json = [json.dumps(e.model_dump(mode="json"), sort_keys=True) for e in first]
        for _ in range(5):
            again = adapter.parse(raw, ctx)
            assert again == first
            again_json = [json.dumps(e.model_dump(mode="json"), sort_keys=True) for e in again]
            assert again_json == first_json


# =============================================================================
# 11. Decision 3 — No content_hash, No Fingerprints, No Canonical Status Mapping
# =============================================================================


@pytest.mark.structural
def test_slice2_no_content_hash_no_fingerprint_no_canonical_status_mapping():
    """
    Verifies Decision 3 boundaries:
    - Outputs contain NO `content_hash`, NO `branch_id`, NO `tenant_id`, NO `canonical_status`.
    - Arbitrary or partner-specific raw statuses pass through verbatim into `source_status_raw`
      without any translation to canonical statuses.
    - Missing `external_event_id` remains `None` (no synthetic fingerprint generated).
    """
    pa = _sample_partner_a_order_upsert()
    pa["order"]["status"] = "PARTNER_A_CUSTOM_RAW_STATE"
    ev_a = MockPartnerAAdapter().parse(_json_bytes(pa), _partner_a_context())[0]

    pb = _sample_partner_b_ticket_upsert()
    del pb["notice_id"]
    pb["state_code"] = "40_PACKED"
    ev_b = MockPartnerBAdapter().parse(_json_bytes(pb), _partner_b_context())[0]

    for ev, expected_raw in (
        (ev_a, "PARTNER_A_CUSTOM_RAW_STATE"),
        (ev_b, "40_PACKED"),
    ):
        assert ev.source_status_raw == expected_raw
        dumped = ev.model_dump(mode="json")
        for forbidden_key in (
            "content_hash",
            "content_hash_version",
            "branch_id",
            "tenant_id",
            "source_id",
            "integration_id",
            "canonical_status",
            "fingerprint",
            "fallback_fingerprint",
        ):
            assert forbidden_key not in dumped
            assert not hasattr(ev, forbidden_key)

    assert ev_b.external_event_id is None


# =============================================================================
# 12. MP-1 & T37 Static AST Purity Verification Across ALL Adapter Modules
# =============================================================================


@pytest.mark.structural
def test_slice2_mp1_t37_static_ast_purity_all_adapter_modules():
    """
    Static AST gate (`MP-1`, `T37`) over every Python module under `backend/app/adapters/`:
    - Verifies all 5 expected modules exist and are parsed.
    - Prohibits any import of DB, asyncpg, FastAPI, httpx, os, zoneinfo, time, datetime,
      uuid, random, hashlib, hmac, models, database, config, rls, or security modules.
    - Prohibits calls/references to clock, RNG, env, `source_configs`, `declared_timezone`,
      `content_hash`, `SET ROLE`, or canonical status mapping constants.
    """
    expected_files = {
        "__init__.py",
        "base.py",
        "registry.py",
        "partner_a.py",
        "partner_b.py",
    }
    py_files = sorted(ADAPTERS_DIR.glob("*.py"))
    actual_names = {p.name for p in py_files}
    assert expected_files.issubset(actual_names), (
        f"Missing expected adapter files: {expected_files - actual_names}"
    )

    forbidden_import_prefixes = (
        "sqlalchemy",
        "asyncpg",
        "psycopg",
        "psycopg2",
        "fastapi",
        "starlette",
        "httpx",
        "requests",
        "urllib",
        "http",
        "socket",
        "os",
        "sys",
        "subprocess",
        "pathlib",
        "zoneinfo",
        "pytz",
        "time",
        "datetime",
        "uuid",
        "random",
        "secrets",
        "hashlib",
        "hmac",
        "importlib",
        "backend.app.models",
        "backend.app.core.database",
        "backend.app.core.config",
        "backend.app.core.rls",
        "backend.app.core.security",
    )

    forbidden_attr_or_name = {
        "now",
        "utcnow",
        "today",
        "monotonic",
        "perf_counter",
        "uuid4",
        "uuid1",
        "environ",
        "getenv",
        "ZoneInfo",
        "source_configs",
        "declared_timezone",
        "content_hash",
        "compute_order_content_hash_v1",
        "CANONICAL_ORDER_STATUSES",
        "FINAL_ORDER_STATUSES",
        "__import__",
        "eval",
        "exec",
    }

    forbidden_string_literals = (
        "Asia/Riyadh",
        "SET ROLE",
        "SET LOCAL ROLE",
        "source_configs",
        "PENDING_CONFIRMATION",
        "OUT_FOR_DELIVERY",
    )

    violations: list[str] = []

    for py_file in py_files:
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    mod = alias.name
                    if any(mod == pref or mod.startswith(pref + ".") for pref in forbidden_import_prefixes):
                        violations.append(f"{py_file.name}:{node.lineno}: forbidden import '{mod}'")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if any(mod == pref or mod.startswith(pref + ".") for pref in forbidden_import_prefixes):
                    violations.append(f"{py_file.name}:{node.lineno}: forbidden from-import '{mod}'")
                for alias in node.names:
                    if alias.name in forbidden_attr_or_name:
                        violations.append(
                            f"{py_file.name}:{node.lineno}: forbidden imported symbol '{alias.name}'"
                        )
            elif isinstance(node, ast.Attribute):
                if node.attr in forbidden_attr_or_name:
                    violations.append(f"{py_file.name}:{node.lineno}: forbidden attribute '.{node.attr}'")
            elif isinstance(node, ast.Name):
                if node.id in forbidden_attr_or_name:
                    violations.append(f"{py_file.name}:{node.lineno}: forbidden identifier '{node.id}'")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                # Check non-docstring string literals for forbidden timezone/SQL/canonical mappings
                val_upper = node.value.upper()
                for bad_lit in forbidden_string_literals:
                    if bad_lit.upper() in val_upper:
                        # Allow pure docstrings ONLY if clearly explaining the prohibition?
                        # Stricter: disallow these literals anywhere in AST constants of adapters!
                        violations.append(
                            f"{py_file.name}:{node.lineno}: forbidden string literal containing {bad_lit!r}"
                        )

    assert violations == [], "MP-1 / T37 AST purity violations detected:\n" + "\n".join(violations)
