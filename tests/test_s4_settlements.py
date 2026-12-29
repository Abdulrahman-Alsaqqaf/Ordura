"""
Focused offline unit tests for Slice S4 (Periodic Partner Settlements).
Zero PostgreSQL required — validates pure Decimal arithmetic, overpayment blocking,
partial/full payment transitions, permission extensions, and ledger invariants.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from backend.app.models.permission_models import (
    ALL_PERMISSION_KEYS,
    INITIAL_PERMISSION_KEYS,
    SETTLEMENT_MUTATION_PERMISSION_KEYS,
)
from backend.app.services.settlement_service import (
    SettlementConflictError,
    SettlementValidationError,
    compute_payment_outcome,
    compute_settlement_totals,
    restaurant_sales,
)

pytestmark = pytest.mark.structural


def test_s4_permission_keys_extend_s1_without_breaking_initial_eleven():
    assert len(INITIAL_PERMISSION_KEYS) == 11
    assert SETTLEMENT_MUTATION_PERMISSION_KEYS == frozenset(
        {"settlements.create", "settlements.approve", "settlements.record_payment"}
    )
    assert len(ALL_PERMISSION_KEYS) == 14
    assert "settlements.read" in INITIAL_PERMISSION_KEYS


def test_s4_decimal_totals_exact_no_float_drift():
    from datetime import datetime
    from backend.app.services.settlement_automation import ADEN, commission, next_close
    start = datetime(2028, 2, 1, tzinfo=ADEN)
    assert next_close(start, 31) == datetime(2028, 3, 1, tzinfo=ADEN)
    assert next_close(start, 0).day == 16
    assert next_close(next_close(start, 0), 0) == next_close(start, 31)
    assert next_close(start.replace(day=25), 10) == datetime(2028, 3, 11, tzinfo=ADEN)
    assert commission([Decimal("0.005")] * 2, Decimal("10")) == Decimal("0.002")

    from backend.app.models.order_models import Order

    order = Order(total_amount=Decimal("2050.000"), delivery_fee=Decimal("550.000"))
    assert restaurant_sales(order) == Decimal("1500.000")

    # The same settled order must have identical branch sales even with multiple lines.
    from dataclasses import replace
    from backend.app.ml.contracts import BranchRecord, OrderItemRecord, OrderRecord, TenantAnalyticsDataset
    from backend.app.ml.features import build_branch_daily_series
    line = OrderItemRecord("l1", "t", "o", 1, None, "item", 500, 1, 500, None)
    sale = OrderRecord("o", "t", "b", "s", "i", "ref", start, start.date(), "DELIVERED",
                       "YER", 2050, 1500, 0, 550, 0, False,
                       (line, replace(line, item_id="l2", line_no=2, quantity=2, line_total_yer=1000)))
    data = TenantAnalyticsDataset("t", "test", "example", ("b",), start.date(), start.date(),
                                 {"b": BranchRecord("b", "t", "name", "code", "city", True)},
                                 {}, {}, (sale,))
    point = build_branch_daily_series(data)[0].points[0]
    assert point.order_count == 1 and point.item_quantity == 3
    assert point.sales_value_yer == restaurant_sales(order)
    with pytest.raises(ValueError, match="Duplicate order"):
        replace(data, orders=(sale, sale))
    with pytest.raises(ValueError, match="Duplicate order line"):
        replace(data, orders=(replace(sale, items=(line, line)),))
    other = replace(sale, order_id="other", integration_id="other", items=())
    assert len(replace(data, orders=(sale, other)).orders) == 2

    order.delivery_fee = None
    assert restaurant_sales(order) == Decimal("2050.000")
    order.delivery_fee = Decimal("2051.000")
    with pytest.raises(SettlementValidationError):
        restaurant_sales(order)

    # Classic IEEE-754 float trap: 0.1 + 0.2 != 0.3 in binary float
    totals = compute_settlement_totals(
        order_totals=[Decimal("10.100"), Decimal("20.200"), Decimal("0.005")],
        partner_deductions_amount=Decimal("2.305"),
        manual_adjustment_amount=Decimal("1.000"),
    )
    assert totals.gross_sales_amount == Decimal("30.305")
    assert totals.due_amount == Decimal("29.000")
    assert totals.paid_amount == Decimal("0.000")
    assert totals.remaining_amount == Decimal("29.000")
    assert totals.difference_amount == Decimal("-1.305")


def test_s4_negative_due_and_precision_gt_3_rejected():
    with pytest.raises(SettlementValidationError):
        compute_settlement_totals(
            order_totals=[Decimal("10.000")],
            partner_deductions_amount=Decimal("15.000"),
        )
    with pytest.raises(SettlementValidationError):
        compute_settlement_totals(order_totals=[Decimal("10.1234")])
    with pytest.raises(SettlementValidationError):
        compute_settlement_totals(
            order_totals=[Decimal("10.000")],
            partner_deductions_amount=Decimal("-1.000"),
        )


def test_s4_partial_full_and_overpayment_transitions():
    paid1, rem1, st1 = compute_payment_outcome(
        current_status="APPROVED",
        due_amount=Decimal("100.000"),
        paid_amount=Decimal("0.000"),
        payment_amount=Decimal("40.250"),
    )
    assert (paid1, rem1, st1) == (Decimal("40.250"), Decimal("59.750"), "PARTIALLY_PAID")

    paid2, rem2, st2 = compute_payment_outcome(
        current_status=st1,
        due_amount=Decimal("100.000"),
        paid_amount=paid1,
        payment_amount=Decimal("59.750"),
    )
    assert (paid2, rem2, st2) == (Decimal("100.000"), Decimal("0.000"), "SETTLED")

    # Overpayment strictly blocked
    with pytest.raises(SettlementConflictError, match="overpayment"):
        compute_payment_outcome(
            current_status="PARTIALLY_PAID",
            due_amount=Decimal("100.000"),
            paid_amount=Decimal("40.250"),
            payment_amount=Decimal("60.000"),
        )

    # Cannot pay DRAFT or CANCELLED or SETTLED
    for bad_status in ("DRAFT", "CANCELLED", "SETTLED"):
        with pytest.raises(SettlementConflictError):
            compute_payment_outcome(
                current_status=bad_status,
                due_amount=Decimal("100.000"),
                paid_amount=Decimal("0.000"),
                payment_amount=Decimal("10.000"),
            )

    # Zero or negative payment rejected
    with pytest.raises(SettlementValidationError):
        compute_payment_outcome(
            current_status="APPROVED",
            due_amount=Decimal("100.000"),
            paid_amount=Decimal("0.000"),
            payment_amount=Decimal("0.000"),
        )
