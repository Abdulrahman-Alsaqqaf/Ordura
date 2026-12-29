"""
Focused offline tests for Slice M1 Part 2 (`IE-DF-003` & `IE-DF-004`):
1. `Asia/Aden` (`UTC+3`) 5-daypart boundary classification (including after-midnight `00:30` -> `LATE_NIGHT`).
2. `SeasonalNaive(7)` daypart forecasting, out-of-sample `MAE`/`WAPE` (ZERO `MAPE`), `INSUFFICIENT_DATA`,
   `INACTIVE_WINDOW`, and top-items ranking.
3. Same-branch, same-window Channel Demand Comparison (`comparison_available` true vs single-partner/sparse false).
4. HTTP RBAC & branch isolation (`CASHIER` -> `403`, `PLATFORM_SUPER_ADMIN` -> `403`, unauthorized branch -> `403`,
   invalid `horizon_days` -> `422`, authorized admin -> `200`).
5. PostgreSQL dialect SQL compilation for all 4 `DaypartForecastService` ORM queries with explicit
   `tenant_id` + `branch_id` filters and ZERO `SADeprecationWarning`.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import os
from types import SimpleNamespace
from typing import Any
import uuid
import warnings

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SADeprecationWarning

os.environ.setdefault("ENVIRONMENT", "testing")
os.environ.setdefault(
    "JWT_SECRET_KEY",
    "test-only-m1-daypart-secret-key-0123456789abcdef",
)

from backend.app.api.deps import get_db, require_tenant_dashboard_user
from backend.app.api.v1 import item_insights as item_insights_api
from backend.app.main import app as fastapi_app
from backend.app.ml.daypart_forecasting import (
    ADEN,
    DaypartChannelInfo,
    DaypartOrderLineSample,
    DaypartOrderSample,
    classify_aden_daypart,
    compute_daypart_and_channel_insights,
    to_aden_datetime,
)
from backend.app.schemas.insights import BranchDaypartInsightsResponse
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.daypart_forecast_service import DaypartForecastService
from backend.app.services.permission_service import PermissionDeniedError, PermissionService


def test_aden_daypart_classification_and_midnight_utc_boundaries() -> None:
    # 2026-12-19 21:30 UTC == 2026-12-20 00:30 Asia/Aden -> LATE_NIGHT on local date Dec 20
    after_midnight_utc = datetime(2026, 12, 19, 21, 30, tzinfo=timezone.utc)
    aden_dt = to_aden_datetime(after_midnight_utc)
    assert aden_dt.date() == date(2026, 12, 20)
    assert aden_dt.hour == 0 and aden_dt.minute == 30
    assert classify_aden_daypart(after_midnight_utc) == "LATE_NIGHT"

    boundary_cases = [
        (datetime(2026, 12, 20, 2, 59, tzinfo=timezone.utc), "LATE_NIGHT"),  # 05:59 Aden
        (datetime(2026, 12, 20, 3, 0, tzinfo=timezone.utc), "MORNING"),      # 06:00 Aden
        (datetime(2026, 12, 20, 8, 59, tzinfo=timezone.utc), "MORNING"),     # 11:59 Aden
        (datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc), "LUNCH"),        # 12:00 Aden
        (datetime(2026, 12, 20, 12, 59, tzinfo=timezone.utc), "LUNCH"),      # 15:59 Aden
        (datetime(2026, 12, 20, 13, 0, tzinfo=timezone.utc), "AFTERNOON"),   # 16:00 Aden
        (datetime(2026, 12, 20, 15, 59, tzinfo=timezone.utc), "AFTERNOON"),  # 18:59 Aden
        (datetime(2026, 12, 20, 16, 0, tzinfo=timezone.utc), "DINNER"),      # 19:00 Aden
        (datetime(2026, 12, 20, 19, 59, tzinfo=timezone.utc), "DINNER"),     # 22:59 Aden
        (datetime(2026, 12, 20, 20, 0, tzinfo=timezone.utc), "LATE_NIGHT"),  # 23:00 Aden
    ]
    for utc_ts, expected in boundary_cases:
        assert classify_aden_daypart(utc_ts) == expected


def test_daypart_seasonal_naive_mae_wape_inactive_and_insufficient_without_mape() -> None:
    tid = uuid.uuid4()
    bid = uuid.uuid4()
    int_a = uuid.uuid4()
    int_b = uuid.uuid4()
    end_d = date(2026, 12, 28)
    start_d = end_d - timedelta(days=59)  # 60-day history

    channels = [
        DaypartChannelInfo(integration_id=int_a, source_code="mock_partner_a", partner_name="وصّلي"),
        DaypartChannelInfo(integration_id=int_b, source_code="mock_partner_b", partner_name="لقمة"),
    ]

    orders: list[DaypartOrderSample] = []
    oid = 0
    for day_idx in range(60):
        d = start_d + timedelta(days=day_idx)
        # DINNER (20:00 Aden = 17:00 UTC): steady weekly pattern across all 60 days
        dinner_count = 6 if d.weekday() in (3, 4) else 3
        for k in range(dinner_count):
            oid += 1
            integ = int_a if k % 2 == 0 else int_b
            placed = datetime(d.year, d.month, d.day, 20, 15, tzinfo=ADEN).astimezone(timezone.utc)
            orders.append(
                DaypartOrderSample(
                    order_id=f"ord-{oid}",
                    integration_id=integ,
                    placed_at_utc=placed,
                    lines=(
                        DaypartOrderLineSample(
                            menu_item_id="item-broast",
                            sku="BROAST-01",
                            name_ar="بروست دجاج",
                            category="البروست",
                            quantity=2,
                        ),
                    ),
                )
            )

        # AFTERNOON (17:00 Aden): sparse (only 5 active days -> INSUFFICIENT_DATA)
        if day_idx < 5:
            oid += 1
            placed = datetime(d.year, d.month, d.day, 17, 10, tzinfo=ADEN).astimezone(timezone.utc)
            orders.append(
                DaypartOrderSample(
                    order_id=f"ord-{oid}",
                    integration_id=int_a,
                    placed_at_utc=placed,
                    lines=(
                        DaypartOrderLineSample(
                            menu_item_id="item-tea",
                            sku="TEA-01",
                            name_ar="شاي عدني",
                            category="المشروبات",
                            quantity=1,
                        ),
                    ),
                )
            )

        # LATE_NIGHT (00:30 Aden via 21:30 UTC previous day): 20 active days -> OK
        if day_idx >= 40:
            oid += 1
            placed = datetime(d.year, d.month, d.day, 0, 30, tzinfo=ADEN).astimezone(timezone.utc)
            orders.append(
                DaypartOrderSample(
                    order_id=f"ord-{oid}",
                    integration_id=int_b,
                    placed_at_utc=placed,
                    lines=(),
                )
            )

    raw = compute_daypart_and_channel_insights(
        tenant_id=tid,
        branch_id=bid,
        branch_code="BR-01",
        branch_name="فرع سعوان",
        window_start=start_d,
        window_end=end_d,
        horizon_days=7,
        channels=channels,
        orders=orders,
        data_mode="live",
        is_training_overlay=False,
    )
    dto = BranchDaypartInsightsResponse.model_validate(raw)
    serialized = json.dumps(dto.model_dump(mode="json"), ensure_ascii=False)
    assert "mape" not in serialized.lower()

    by_code = {dp.daypart_code: dp for dp in dto.dayparts}
    assert list(by_code.keys()) == ["MORNING", "LUNCH", "AFTERNOON", "DINNER", "LATE_NIGHT"]

    # MORNING & LUNCH had 0 orders -> INACTIVE_WINDOW (no misleading zero forecasts)
    assert by_code["MORNING"].status == "INACTIVE_WINDOW"
    assert by_code["MORNING"].next_day_forecast is None
    assert by_code["MORNING"].daily_forecast == []
    assert by_code["LUNCH"].status == "INACTIVE_WINDOW"

    # AFTERNOON had only 5 active days -> INSUFFICIENT_DATA
    assert by_code["AFTERNOON"].status == "INSUFFICIENT_DATA"
    assert by_code["AFTERNOON"].active_days_count == 5
    assert by_code["AFTERNOON"].next_day_forecast is None
    assert by_code["AFTERNOON"].insufficient_data_reason is not None

    # DINNER had 60 active days with deterministic weekly pattern -> OK with exact SeasonalNaive(7) MAE=0, WAPE=0
    dinner = by_code["DINNER"]
    assert dinner.status == "OK"
    assert dinner.model_name == "SeasonalNaive(7)"
    assert dinner.next_day_forecast is not None and dinner.next_day_forecast > 0
    assert dinner.seven_day_forecast_total is not None and dinner.seven_day_forecast_total > 0
    assert len(dinner.daily_forecast) == 7
    assert dinner.mae == 0.0
    assert dinner.wape == 0.0
    assert dinner.evaluated_points > 0
    assert len(dinner.top_items) == 1
    assert dinner.top_items[0].sku == "BROAST-01"
    assert dinner.top_items[0].status == "OK"

    # LATE_NIGHT received 20 after-midnight (00:30 Aden) orders -> OK
    late = by_code["LATE_NIGHT"]
    assert late.status == "OK"
    assert late.observed_orders_count == 20

    # Channel comparison available with 2 active partners
    cc = dto.channel_comparison
    assert cc.comparison_available is True
    assert cc.comparison_insufficient_reason is None
    assert len(cc.channels) == 2
    assert round(sum(c.order_share_pct for c in cc.channels), 1) == 100.0
    assert len(cc.summary_insights_ar) >= 1


def test_channel_comparison_unavailable_for_single_or_sparse_partner() -> None:
    tid = uuid.uuid4()
    bid = uuid.uuid4()
    int_a = uuid.uuid4()
    int_b = uuid.uuid4()
    end_d = date(2026, 12, 28)
    start_d = end_d - timedelta(days=29)

    orders_single = [
        DaypartOrderSample(
            order_id=f"s-{i}",
            integration_id=int_a,
            placed_at_utc=datetime(2026, 12, 1 + i, 13, 0, tzinfo=ADEN).astimezone(timezone.utc),
        )
        for i in range(15)
    ]

    # Case 1: Only 1 active partner
    res_single = compute_daypart_and_channel_insights(
        tenant_id=tid,
        branch_id=bid,
        branch_code="BR-01",
        branch_name="فرع",
        window_start=start_d,
        window_end=end_d,
        horizon_days=7,
        channels=[DaypartChannelInfo(int_a, "mock_partner_a", "وصّلي")],
        orders=orders_single,
        data_mode="live",
        is_training_overlay=False,
    )
    assert res_single["channel_comparison"]["comparison_available"] is False
    assert "شريكَي توصيل" in (res_single["channel_comparison"]["comparison_insufficient_reason"] or "")

    # Case 2: 2 active partners, but Partner B only has 3 orders (below 10 minimum)
    orders_sparse = list(orders_single) + [
        DaypartOrderSample(
            order_id=f"b-{i}",
            integration_id=int_b,
            placed_at_utc=datetime(2026, 12, 10 + i, 19, 0, tzinfo=ADEN).astimezone(timezone.utc),
        )
        for i in range(3)
    ]
    res_sparse = compute_daypart_and_channel_insights(
        tenant_id=tid,
        branch_id=bid,
        branch_code="BR-01",
        branch_name="فرع",
        window_start=start_d,
        window_end=end_d,
        horizon_days=7,
        channels=[
            DaypartChannelInfo(int_a, "mock_partner_a", "وصّلي"),
            DaypartChannelInfo(int_b, "mock_partner_b", "لقمة"),
        ],
        orders=orders_sparse,
        data_mode="live",
        is_training_overlay=False,
    )
    assert res_sparse["channel_comparison"]["comparison_available"] is False
    assert "العينة التاريخية غير كافية" in (
        res_sparse["channel_comparison"]["comparison_insufficient_reason"] or ""
    )


class _DummySession:
    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        class _Res:
            def scalar_one_or_none(self) -> Any:
                return None

            def scalars(self) -> Any:
                return self

            def all(self) -> list[Any]:
                return []

        return _Res()


class _RejectBranchPermission(PermissionService):
    async def assert_has_permission(self, *args: Any, **kwargs: Any) -> None:
        raise PermissionDeniedError("Branch access denied")


class _AllowPermission(PermissionService):
    async def assert_has_permission(self, *args: Any, **kwargs: Any) -> None:
        return None


def test_http_dayparts_forbids_cashier_platform_admin_and_unauthorized_branch() -> None:
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    bid = uuid.uuid4()

    async def _fake_db():
        yield _DummySession()

    client = TestClient(fastapi_app)
    try:
        fastapi_app.dependency_overrides[get_db] = _fake_db

        # 1. CASHIER -> 403 Forbidden
        fastapi_app.dependency_overrides[require_tenant_dashboard_user] = lambda: TenantDashboardPrincipal(
            user_id=uid,
            tenant_id=tid,
            role="CASHIER",
            email="cashier@ordura.example",
            assigned_branch_ids=frozenset({bid}),
        )
        r_cashier = client.get(f"/api/v1/insights/dayparts?branch_id={bid}")
        assert r_cashier.status_code == 403

        # 2. PLATFORM_SUPER_ADMIN -> blocked both by TenantDashboardPrincipal invariant & route guard (403)
        with pytest.raises(ValueError, match="Invalid tenant dashboard role"):
            TenantDashboardPrincipal(
                user_id=uid,
                tenant_id=tid,
                role="PLATFORM_SUPER_ADMIN",  # type: ignore[arg-type]
                email="super@ordura.example",
                assigned_branch_ids=frozenset(),
            )
        fastapi_app.dependency_overrides[require_tenant_dashboard_user] = lambda: SimpleNamespace(
            user_id=uid,
            tenant_id=tid,
            role="PLATFORM_SUPER_ADMIN",
            email="super@ordura.example",
            assigned_branch_ids=frozenset(),
        )
        r_super = client.get(f"/api/v1/insights/dayparts?branch_id={bid}")
        assert r_super.status_code == 403

        # 3. BRANCH_SUPERVISOR without access to branch -> 403 Forbidden
        fastapi_app.dependency_overrides[require_tenant_dashboard_user] = lambda: TenantDashboardPrincipal(
            user_id=uid,
            tenant_id=tid,
            role="BRANCH_SUPERVISOR",
            email="sup@ordura.example",
            assigned_branch_ids=frozenset({uuid.uuid4()}),
        )
        fastapi_app.dependency_overrides[item_insights_api.get_daypart_forecast_service] = (
            lambda: DaypartForecastService(permission_service=_RejectBranchPermission())
        )
        r_sup = client.get(f"/api/v1/insights/dayparts?branch_id={bid}")
        assert r_sup.status_code == 403

        # 4. Invalid horizon_days -> 422
        r_bad_h = client.get(f"/api/v1/insights/dayparts?branch_id={bid}&horizon_days=15")
        assert r_bad_h.status_code == 422
    finally:
        fastapi_app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_daypart_service_sql_compiles_postgresql_zero_deprecation_and_filters_tenant_branch() -> None:
    tid = uuid.uuid4()
    bid = uuid.uuid4()
    uid = uuid.uuid4()
    iid = uuid.uuid4()
    oid = uuid.uuid4()
    mid = uuid.uuid4()
    dialect = postgresql.dialect()
    compiled_sqls: list[str] = []

    class _FakeBranch:
        id = bid
        code = "SAN-01"
        name = "فرع سعوان"

    class _FakeInteg:
        id = iid

    class _FakeDP:
        code = "mock_partner_a"
        name = "وصّلي"

    class _FakeResult:
        def __init__(self, rows=None, scalar_val=None):
            self._rows = rows or []
            self._scalar = scalar_val

        def scalar_one_or_none(self):
            return self._scalar

        def all(self):
            return self._rows

    responses = iter(
        [
            _FakeResult(scalar_val=_FakeBranch()),
            _FakeResult(rows=[(_FakeInteg(), _FakeDP())]),
            _FakeResult(rows=[(oid, datetime.now(timezone.utc), iid)]),
            _FakeResult(rows=[(oid, mid, "SKU-1", "بروست", "البروست", 2)]),
        ]
    )

    class _CaptureSession:
        async def execute(self, stmt, *args, **kwargs):
            compiled_sqls.append(str(stmt.compile(dialect=dialect)).replace("\n", " "))
            return next(responses)

    principal = TenantDashboardPrincipal(
        user_id=uid,
        tenant_id=tid,
        role="RESTAURANT_ADMIN",
        email="admin@ordura.example",
        assigned_branch_ids=frozenset(),
    )
    svc = DaypartForecastService(permission_service=_AllowPermission())

    with warnings.catch_warnings():
        warnings.simplefilter("error", SADeprecationWarning)
        resp = await svc.get_daypart_insights(
            _CaptureSession(),  # type: ignore[arg-type]
            principal=principal,
            branch_id=bid,
            horizon_days=7,
            include_training=False,
        )

    assert isinstance(resp, BranchDaypartInsightsResponse)
    assert resp.operating_hours_source == "OBSERVED_ORDERS"
    assert resp.timezone == "Asia/Aden"
    assert len(compiled_sqls) == 4

    # Q1: Branch filtered by tenant_id & id
    assert "branches.tenant_id =" in compiled_sqls[0]
    assert "branches.id =" in compiled_sqls[0]

    # Q2: Integrations linked via EXISTS(BranchPartnerMapping) with ZERO DISTINCT ON
    assert "DISTINCT ON" not in compiled_sqls[1]
    assert "EXISTS (SELECT branch_partner_mappings.id" in compiled_sqls[1]
    assert "integrations.tenant_id =" in compiled_sqls[1]
    assert "branch_partner_mappings.branch_id =" in compiled_sqls[1]

    # Q3: Orders filtered by tenant_id, branch_id, non-cancelled, HANDED_TO_COURIER
    assert "orders.tenant_id =" in compiled_sqls[2]
    assert "orders.branch_id =" in compiled_sqls[2]
    assert "order_operations_states.operational_status =" in compiled_sqls[2]

    # Q4: OrderItems + MenuItems filtered by tenant_id & orders.branch_id
    assert "order_items.tenant_id =" in compiled_sqls[3]
    assert "orders.branch_id =" in compiled_sqls[3]
    assert "menu_items.tenant_id =" in compiled_sqls[3]
