"""Offline tests for the payout history of the simulated operation and the cashier queue row."""
import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from backend.app.schemas.settlement import SettlementPaymentDTO
from backend.app.services import training_history
from backend.app.services.order_ops_service import OrderOpsService, _queue_item
from backend.app.services.settlement_history import settlement_cycles


def _row(day: str, total: int, code: str = "mock_partner_a"):
    return SimpleNamespace(source_code=code, total_amount=total,
                           placed_at=datetime.fromisoformat(f"{day}T20:30:00+00:00"))


def test_cycles_follow_the_agreement_and_exclude_courier_fee():
    rows = [
        _row("2026-12-10", 1550),
        # 20:30 UTC is 23:30 in Sana'a, so this order is still on day 15 and in the first cycle.
        _row("2026-12-15", 2550),
        _row("2026-12-16", 3550),
        _row("2026-12-16", 9999, code="mock_partner_b"),
    ]
    newest, oldest = settlement_cycles(
        rows, source_code="mock_partner_a", rate=Decimal("12.50"), day=0, today=date(2026, 12, 30))

    assert (oldest["ends_on"], oldest["orders_count"], oldest["is_paid"]) == (date(2026, 12, 15), 2, True)
    assert (oldest["gross_amount"], oldest["commission_amount"], oldest["net_amount"]) == (3000, 375, 2625)
    assert (newest["ends_on"], newest["net_amount"], newest["is_paid"]) == (date(2026, 12, 31), 2625, False)


@pytest.mark.parametrize("tenant", training_history.SCOPES)
def test_every_restaurant_has_cycles_that_cover_all_its_orders(tenant):
    rows = training_history.samples(UUID(tenant)).values()
    today = training_history.yemen_today()
    counted = 0
    for code in training_history.CODES:
        cycles = settlement_cycles(rows, source_code=code, rate=Decimal("10"), day=0, today=today)
        assert len(cycles) >= 11
        assert all(cycle["net_amount"] > 0 for cycle in cycles)
        # Only the cycle that is still open waits for payment.
        assert [cycle["is_paid"] for cycle in cycles[1:]] == [True] * (len(cycles) - 1)
        counted += sum(cycle["orders_count"] for cycle in cycles)
    assert counted == len(rows)


def test_queue_item_carries_app_value_and_lines():
    now = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)
    order = SimpleNamespace(external_order_id="WSL-1", placed_at=now, currency="YER", status="NEW",
                            total_amount=Decimal("4550"), delivery_fee=Decimal("550"))
    state = SimpleNamespace(
        order_id=uuid4(), branch_id=uuid4(), operational_status="PENDING_RESTAURANT", version=1,
        accept_deadline_at=now - timedelta(minutes=2), accepted_at=None, preparing_started_at=None,
        ready_at=None, handed_to_courier_at=None, rejected_at=None, cancelled_exception_at=None,
        reason=None, last_actor_user_id=None, updated_at=now)
    item = _queue_item(state, order, SimpleNamespace(code="mock_partner_a", name="تطبيق وصّلي"),
                       [("شاورما", 2), ("بيبسي", 1)], now_utc=now).model_dump(mode="json")

    assert item["source_name"] == "تطبيق وصّلي"
    assert (item["total_amount"], item["delivery_fee"]) == ("4550.000", "550.000")
    assert item["lines"] == [{"item_name": "شاورما", "quantity": 2}, {"item_name": "بيبسي", "quantity": 1}]
    assert item["is_acceptance_overdue"] and item["overdue_seconds"] == 120
    assert item["cancelled_by_partner"] is False

    # Nobody is late with an order that the app cancelled.
    order.status = "CANCELLED"
    withdrawn = _queue_item(state, order, SimpleNamespace(code="mock_partner_a", name="تطبيق وصّلي"), [], now_utc=now)
    assert withdrawn.cancelled_by_partner is True
    assert (withdrawn.is_acceptance_overdue, withdrawn.overdue_seconds) == (False, 0)


@pytest.mark.parametrize(("stage", "where", "order_by"), [
    ("active", "NOT (order_operations_states.operational_status IN", "accept_deadline_at ASC"),
    ("finished", "AND (order_operations_states.operational_status IN", "updated_at DESC"),
])
def test_queue_stage_keeps_finished_orders_out_of_the_working_list(monkeypatch, stage, where, order_by):
    statements: list[str] = []

    class Db:
        async def execute(self, stmt):
            statements.append(str(stmt))
            return SimpleNamespace(scalar=lambda: 0, all=lambda: [])

    service = OrderOpsService()
    monkeypatch.setattr(service, "enroll_missing_orders", AsyncMock(return_value=0))
    asyncio.run(service.list_queue(
        Db(), tenant_id=uuid4(), role="RESTAURANT_ADMIN", assigned_branch_ids=[], sla_seconds=300, stage=stage))

    count, rows = statements
    assert where in count
    # An order the partner cancelled before acceptance is finished, not new.
    assert "OR order_operations_states.operational_status = " in count and "orders.status = " in count
    assert order_by in rows


def test_simulation_and_check_markers_never_reach_the_statement() -> None:
    now = datetime(2026, 12, 29, tzinfo=timezone.utc)

    def shown(reference: str, note: str) -> tuple:
        payment = SettlementPaymentDTO(
            id=uuid4(), amount=Decimal("990"), currency="YER", payment_reference=reference,
            notes=note, recorded_by_user_id=uuid4(), paid_at=now, created_at=now)
        return payment.payment_reference, payment.notes

    assert shown("TRAINING-SFR-2026-1015-0", "تدريب القلعة فقط، عمولة محاكاة 10%، دون تحويل أموال") == (None, None)
    assert shown("TRF-77", "qaadbfe64f3eea") == ("TRF-77", None)
    assert shown("TRF-78", "حوالة عن تدريب الموظفين") == ("TRF-78", "حوالة عن تدريب الموظفين")
