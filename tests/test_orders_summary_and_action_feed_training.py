"""Offline unit & route tests for `GET /api/v1/orders/summary` and unified `include_training` in `action_feed`."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import uuid

os.environ.setdefault("ENVIRONMENT", "testing")

from fastapi.testclient import TestClient
import pytest

from backend.app.api.deps import get_db, require_tenant_dashboard_user
from backend.app.api.v1.orders import get_order_query_service
from backend.app.main import app as fastapi_app
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.action_feed_service import ActionFeedService
from backend.app.services.order_query_service import (
    BranchAccessDeniedError,
    OrderQueryService,
)

TENANT_ID = uuid.UUID("1d52a8c4-babb-4448-9b08-e3809e6d7d3b")
BRANCH_ID = uuid.UUID("17a07cc0-2bf1-4758-bf68-e5912b2a8958")
OTHER_BRANCH_ID = uuid.uuid4()
USER_ID = uuid.uuid4()
INT_A = uuid.uuid4()


class _FakeResult:
    def __init__(self, *, scalar=None, one_row=None, rows=None):
        self._scalar = scalar
        self._one_row = one_row
        self._rows = rows or []

    def scalar_one_or_none(self):
        return self._scalar

    def scalar_one(self):
        return self._scalar

    def mappings(self):
        return self

    def one(self):
        return self._one_row

    def one_or_none(self):
        return self._one_row

    def all(self):
        return self._rows


class _FakeSummaryDB:
    """Returns canned SQL responses for the 4 queries in `OrderQueryService.get_order_summary`."""

    def __init__(self, *, branch_exists: bool = True, period_rows=None, first_order_at=None):
        self.first_order_at = first_order_at
        self.branch_exists = branch_exists
        self.period_rows = period_rows or []
        self.executed: list[str] = []

    async def execute(self, stmt, params=None):
        sql = str(stmt).lower()
        self.executed.append(sql)
        if "set_config" in sql or "select 1" in sql:
            return _FakeResult(scalar=1)
        if "from branches" in sql and "group by" not in sql:
            return _FakeResult(scalar=BRANCH_ID if self.branch_exists else None)
        if "active_orders_count" in sql:
            return _FakeResult(
                one_row={
                    "total_orders": 65,
                    "active_orders_count": 7,
                    "attention_count": 2,
                    "first_order_at": self.first_order_at,
                }
            )
        if "orders.placed_at" in sql:
            return _FakeResult(rows=self.period_rows)
        return _FakeResult(rows=[])


@pytest.mark.asyncio
async def test_get_order_summary_aggregates_all_rows_and_respects_days_window():
    now_utc = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    period_rows = [
        {
            "placed_at": now_utc - timedelta(hours=1),
            "status": "DELIVERED",
            "currency": "YER",
            "total_amount": Decimal("4550.000"),
            "delivery_fee": Decimal("550.000"),
            "source_code": "mock_partner_a",
            "source_name": "وصّلي",
        },
        {
            "placed_at": now_utc - timedelta(hours=2),
            "status": "CANCELLED",
            "currency": "YER",
            "total_amount": Decimal("2550.000"),
            "delivery_fee": Decimal("550.000"),
            "source_code": "mock_partner_b",
            "source_name": "لقمة",
        },
        {
            "placed_at": now_utc - timedelta(days=3),
            "status": "DELIVERED",
            "currency": "YER",
            "total_amount": Decimal("6550.000"),
            "delivery_fee": Decimal("550.000"),
            "source_code": "mock_partner_a",
            "source_name": "وصّلي",
        },
    ]
    db = _FakeSummaryDB(period_rows=period_rows)
    principal = TenantDashboardPrincipal(
        user_id=USER_ID,
        tenant_id=TENANT_ID,
        role="RESTAURANT_ADMIN",
        email="admin@example.com",
    )

    service = OrderQueryService()
    with patch(
        "backend.app.services.order_query_service._ensure_tenant_read_context",
        new=AsyncMock(),
    ):
        stats = await service.get_order_summary(
            db, principal, branch_id=BRANCH_ID, days=7, include_training=False, now=now_utc
        )

    assert stats.total_orders == 65
    assert stats.active_orders_count == 7
    assert stats.attention_count == 2
    assert stats.today_orders_count == 2
    # Cancelled order excluded from revenue, delivery_fee deducted from restaurant revenue
    assert stats.today_revenue_yer == Decimal("4000.000")
    assert stats.period_orders_count == 3
    assert stats.period_revenue_yer == Decimal("10000.000")
    # Breakdowns describe the selected period (3 orders), not the all-time total (65).
    assert stats.status_counts == {"DELIVERED": 2, "CANCELLED": 1}
    assert [(p.source_code, p.order_count, p.share_pct) for p in stats.partner_counts] == [
        ("mock_partner_a", 2, 66.7),
        ("mock_partner_b", 1, 33.3),
    ]
    assert sum(p.order_count for p in stats.partner_counts) == stats.period_orders_count
    assert len(stats.trend_series) == 7
    # Every company carries its own line, and together they make the whole one.
    lines = [p.trend_series for p in stats.partner_counts]
    assert [[pt.orders_count for pt in line] for line in lines] == [[0, 0, 0, 1, 0, 0, 1], [0, 0, 0, 0, 0, 0, 1]]
    assert [sum(pt.orders_count for pt in day) for day in zip(*lines)] == [
        pt.orders_count for pt in stats.trend_series
    ]
    assert stats.data_mode == "live"


@pytest.mark.asyncio
@pytest.mark.parametrize("first_order_days_ago, expected", [(40, (1, Decimal("4000.000"))), (9, (None, None))])
async def test_get_order_summary_compares_with_the_same_stretch_before(first_order_days_ago, expected):
    now_utc = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)

    def row(placed_at):
        return {
            "placed_at": placed_at, "status": "DELIVERED", "currency": "YER",
            "total_amount": Decimal("4550.000"), "delivery_fee": Decimal("550.000"),
            "source_code": "mock_partner_a", "source_name": "وصّلي",
        }

    db = _FakeSummaryDB(
        period_rows=[
            row(now_utc - timedelta(hours=1)),
            row(now_utc - timedelta(days=7, hours=1)),
            # A week ago but later in the day than now: today has not reached that hour yet.
            row(now_utc - timedelta(days=7) + timedelta(hours=2)),
        ],
        first_order_at=now_utc - timedelta(days=first_order_days_ago),
    )
    principal = TenantDashboardPrincipal(
        user_id=USER_ID, tenant_id=TENANT_ID, role="RESTAURANT_ADMIN", email="admin@example.com"
    )
    with patch("backend.app.services.order_query_service._ensure_tenant_read_context", new=AsyncMock()):
        stats = await OrderQueryService().get_order_summary(db, principal, branch_id=BRANCH_ID, days=7, now=now_utc)

    assert (stats.previous_orders_count, stats.previous_revenue_yer) == expected
    assert stats.period_orders_count == 1
    assert [p.revenue_yer for p in stats.partner_counts] == [Decimal("4000.000")]


@pytest.mark.asyncio
async def test_get_order_summary_zero_branch_supervisor_and_unassigned_403():
    db = _FakeSummaryDB()
    service = OrderQueryService()
    zero_sup = TenantDashboardPrincipal(
        user_id=USER_ID,
        tenant_id=TENANT_ID,
        role="BRANCH_SUPERVISOR",
        email="sup@example.com",
        assigned_branch_ids=frozenset(),
    )
    with patch(
        "backend.app.services.order_query_service._ensure_tenant_read_context",
        new=AsyncMock(),
    ):
        empty = await service.get_order_summary(db, zero_sup, days=1)
        assert empty.total_orders == 0
        assert len(empty.trend_series) == 24

        with pytest.raises(BranchAccessDeniedError):
            await service.get_order_summary(db, zero_sup, branch_id=OTHER_BRANCH_ID, days=7)


@pytest.mark.asyncio
async def test_get_order_summary_merges_training_for_eligible_admin_only():
    now_utc = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    db = _FakeSummaryDB()
    principal = TenantDashboardPrincipal(
        user_id=USER_ID,
        tenant_id=TENANT_ID,
        role="RESTAURANT_ADMIN",
        email="admin@example.com",
    )
    fake_partner_a = SimpleNamespace(name="وصّلي", code="mock_partner_a", id=uuid.uuid4(), integration_id=INT_A)
    fake_partner_b = SimpleNamespace(name="لقمة", code="mock_partner_b", id=uuid.uuid4(), integration_id=uuid.uuid4())
    fake_sample = SimpleNamespace(
        id=uuid.uuid4(),
        source_code="mock_partner_a",
        placed_at=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 28, 12, 35, tzinfo=timezone.utc),
        total_amount=5550,
    )
    # Outside the 30-day window: counts toward the all-time total only.
    old_sample = SimpleNamespace(
        id=uuid.uuid4(),
        source_code="mock_partner_b",
        placed_at=datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 28, 12, 35, tzinfo=timezone.utc),
        total_amount=5550,
    )
    service = OrderQueryService()
    with (
        patch("backend.app.services.order_query_service._ensure_tenant_read_context", new=AsyncMock()),
        patch(
            "backend.app.services.order_query_service.training.scope",
            new=AsyncMock(return_value=(SimpleNamespace(id=BRANCH_ID), {"mock_partner_a": fake_partner_a, "mock_partner_b": fake_partner_b})),
        ),
        patch(
            "backend.app.services.order_query_service.training.visible_samples",
            return_value={fake_sample.id: fake_sample, old_sample.id: old_sample},
        ),
    ):
        stats = await service.get_order_summary(
            db, principal, branch_id=BRANCH_ID, days=30, include_training=True, now=now_utc
        )

    assert stats.data_mode == "combined_training"
    assert stats.total_orders == 67
    assert stats.status_counts == {"DELIVERED": 1}
    assert [(p.source_code, p.order_count) for p in stats.partner_counts] == [("mock_partner_a", 1)]
    assert stats.period_orders_count == 1
    assert stats.period_revenue_yer == Decimal("5000.000")


def test_orders_summary_http_route_not_shadowed_and_validates_days():
    mock_service = AsyncMock()
    mock_service.get_order_summary.return_value = {
        "total_orders": 4218,
        "active_orders_count": 3,
        "attention_count": 0,
        "today_orders_count": 12,
        "today_revenue_yer": "48000.000",
        "period_orders_count": 620,
        "period_revenue_yer": "2480000.000",
        "days": 30,
        "timezone": "Asia/Aden",
        "status_counts": {"DELIVERED": 4215, "PREPARING": 3},
        "partner_counts": [
            {"source_code": "mock_partner_a", "source_name": "وصّلي", "order_count": 2500, "share_pct": 59.3},
            {"source_code": "mock_partner_b", "source_name": "لقمة", "order_count": 1718, "share_pct": 40.7},
        ],
        "trend_series": [],
        "data_mode": "combined_training",
    }
    principal = TenantDashboardPrincipal(
        user_id=USER_ID,
        tenant_id=TENANT_ID,
        role="RESTAURANT_ADMIN",
        email="admin@example.com",
    )

    async def _fake_db():
        yield _FakeSummaryDB()

    fastapi_app.dependency_overrides[get_db] = _fake_db
    fastapi_app.dependency_overrides[require_tenant_dashboard_user] = lambda: principal
    fastapi_app.dependency_overrides[get_order_query_service] = lambda: mock_service
    try:
        client = TestClient(fastapi_app)
        res = client.get("/api/v1/orders/summary?days=30&include_training=true")
        assert res.status_code == 200, res.text
        assert res.json()["total_orders"] == 4218
        assert res.json()["partner_counts"][0]["order_count"] == 2500

        bad = client.get("/api/v1/orders/summary?days=0")
        assert bad.status_code == 422
    finally:
        fastapi_app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_action_feed_forwards_include_training_to_order_signals():
    service = ActionFeedService()
    principal = TenantDashboardPrincipal(
        user_id=USER_ID,
        tenant_id=TENANT_ID,
        role="RESTAURANT_ADMIN",
        email="admin@example.com",
    )
    captured = {}

    async def _capture_collect(db, **kwargs):
        captured.update(kwargs)
        raise RuntimeError("SENTINEL_STOP_AFTER_CAPTURE")

    fake_branch = SimpleNamespace(id=BRANCH_ID, name="فرع سعوان")
    with (
        patch.object(service, "_assert_branch_access", new=AsyncMock(return_value=fake_branch)),
        patch.object(service, "_collect_order_and_ops_signals", new=_capture_collect),
    ):
        with pytest.raises(RuntimeError, match="SENTINEL_STOP_AFTER_CAPTURE"):
            await service.get_action_feed(
                _FakeSummaryDB(),
                principal=principal,
                branch_id=BRANCH_ID,
                include_training=True,
            )

    assert captured["include_training"] is True
    assert captured["principal"] == principal
    assert captured["tenant_id"] == TENANT_ID
    assert captured["branch_id"] == BRANCH_ID


@pytest.mark.asyncio
async def test_collect_order_and_ops_signals_includes_training_without_overlap():
    service = ActionFeedService()
    principal = TenantDashboardPrincipal(
        user_id=USER_ID,
        tenant_id=TENANT_ID,
        role="RESTAURANT_ADMIN",
        email="admin@example.com",
    )
    now_utc = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    fake_partner_a = SimpleNamespace(name="وصّلي", code="mock_partner_a", id=uuid.uuid4(), integration_id=INT_A)
    fake_partner_b = SimpleNamespace(name="لقمة", code="mock_partner_b", id=uuid.uuid4(), integration_id=uuid.uuid4())
    fake_sample = SimpleNamespace(
        id=uuid.uuid4(),
        source_code="mock_partner_a",
        placed_at=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 28, 12, 35, tzinfo=timezone.utc),
        total_amount=5550,
    )

    class _SignalsDB:
        def __init__(self):
            self.step = 0

        async def scalars(self, stmt, params=None):
            return _FakeResult(rows=[])

        async def execute(self, stmt, params=None):
            sql = str(stmt).lower()
            if "from integrations" in sql:
                return _FakeResult(rows=[SimpleNamespace(id=INT_A, name="وصّلي")])
            if "from orders" in sql:
                # One live row INSIDE archive interval (must be excluded when overlay active)
                return _FakeResult(
                    rows=[
                        SimpleNamespace(
                            id=uuid.uuid4(),
                            integration_id=INT_A,
                            placed_at=datetime(2026, 12, 28, 11, 0, tzinfo=timezone.utc),
                            operational_status="HANDED_TO_COURIER",
                            accepted_at=None,
                        )
                    ]
                )
            return _FakeResult(rows=[])

    with (
        patch(
            "backend.app.services.action_feed_service.training.scope",
            new=AsyncMock(
                return_value=(
                    SimpleNamespace(id=BRANCH_ID),
                    {"mock_partner_a": fake_partner_a, "mock_partner_b": fake_partner_b},
                )
            ),
        ),
        patch(
            "backend.app.services.action_feed_service.training.samples",
            return_value={fake_sample.id: fake_sample},
        ),
    ):
        _signals, yesterday_orders, _baseline, freshness = await service._collect_order_and_ops_signals(
            _SignalsDB(),
            tenant_id=TENANT_ID,
            branch_id=BRANCH_ID,
            now=now_utc,
            principal=principal,
            include_training=True,
        )

    assert yesterday_orders == 0
    assert freshness == datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)


def test_today_orders_appear_as_they_are_placed_and_advance_with_the_clock(monkeypatch):
    from backend.app.services import training_history as training

    clock = {"now": datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)}
    monkeypatch.setattr(training, "yemen_today", lambda: training.to_yemen_local_date(clock["now"]))
    monkeypatch.setattr(training, "utc_now", lambda: clock["now"])
    complete = training.samples(TENANT_ID)
    today = [r for k, r in training.visible_samples(TENANT_ID).items() if k not in complete]
    assert today and all(r.placed_at <= clock["now"] for r in today)
    assert {training.to_yemen_local_date(r.placed_at) for r in today} == {clock["now"].date()}

    row = today[-1]
    clock["now"] = row.placed_at + (row.updated_at - row.placed_at) / 2
    assert training.status_of(row) == "READY"
    states = [e.status for e in training.history(row)]
    assert states == ["NEW", "PENDING_CONFIRMATION", "PREPARING", "READY"]
    clock["now"] = row.updated_at
    assert training.status_of(row) == "DELIVERED" and len(training.history(row)) == 6

    # On the next day the same orders join the complete days, unchanged.
    clock["now"] = datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    assert all(training.samples(TENANT_ID)[r.id] == r for r in today)


def test_today_orders_stop_with_the_data_file(monkeypatch):
    from datetime import date

    from backend.app.services import training_history as training

    for day in (date(2027, 7, 1), date(2027, 9, 1)):
        monkeypatch.setattr(training, "yemen_today", lambda day=day: day)
        assert training.visible_samples(TENANT_ID) == training.samples(TENANT_ID)
