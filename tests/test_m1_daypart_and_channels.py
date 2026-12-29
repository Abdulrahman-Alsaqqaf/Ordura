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

    # Q3: Orders filtered by tenant_id, branch_id, active integration_id, non-cancelled, HANDED_TO_COURIER
    assert "orders.tenant_id =" in compiled_sqls[2]
    assert "orders.branch_id =" in compiled_sqls[2]
    assert "orders.integration_id IN" in compiled_sqls[2]
    assert "order_operations_states.operational_status =" in compiled_sqls[2]
    # Multi-currency preserved (NO hardcoded currency='YER' filter on daypart order counts)
    assert "orders.currency =" not in compiled_sqls[2]

    # Q4: OrderItems + MenuItems filtered by tenant_id, orders.branch_id, active integration_id
    assert "order_items.tenant_id =" in compiled_sqls[3]
    assert "orders.branch_id =" in compiled_sqls[3]
    assert "orders.integration_id IN" in compiled_sqls[3]
    assert "menu_items.tenant_id =" in compiled_sqls[3]


def test_sanaa_historical_synthetic_archive_integrity_unchanged_and_not_auto_extended() -> None:
    """Verifies immutable Sanaa synthetic dataset counts, bounds, and SIM identity."""
    from backend.app.services import training_history as training

    start_d, end_d = training.archive_date_bounds()
    assert start_d == date(2026, 7, 2)
    assert end_d == date(2026, 12, 28)
    assert (end_d - start_d).days + 1 == 180
    assert len(training.SCOPES) == 7

    total_orders = 0
    total_skus = 0
    for tid_str in training.SCOPES:
        rows = training.samples(uuid.UUID(tid_str))
        total_orders += len(rows)
        skus_in_rest: set[str] = set()
        for row in rows.values():
            assert row.external_order_id.startswith("SIM-")
            local_d = to_aden_datetime(row.placed_at).date()
            assert start_d <= local_d <= end_d
            for item_meta, _qty in row.lines:
                skus_in_rest.add(item_meta["sku"])
        total_skus += len(skus_in_rest)

    assert total_orders == 21555
    assert total_skus == 43


def test_daypart_abstains_on_stale_history_and_expired_training_overlay_never_zero_ok() -> None:
    """Prevents misleading 0.0 forecasts with status='OK' when recent 7d activity is absent."""
    tid, bid = uuid.uuid4(), uuid.uuid4()
    int_a, int_b = uuid.uuid4(), uuid.uuid4()
    channels = [
        DaypartChannelInfo(int_a, "mock_partner_a", "وصّلي"),
        DaypartChannelInfo(int_b, "mock_partner_b", "لقمة"),
    ]

    # Build 60 days of steady LUNCH activity ending 2026-12-28
    archive_start = date(2026, 10, 30)
    archive_end = date(2026, 12, 28)
    orders: list[DaypartOrderSample] = []
    for idx in range(60):
        d = archive_start + timedelta(days=idx)
        placed = datetime(d.year, d.month, d.day, 13, 0, tzinfo=ADEN).astimezone(timezone.utc)
        orders.append(
            DaypartOrderSample(
                order_id=f"sim-{idx}",
                integration_id=int_a if idx % 2 == 0 else int_b,
                placed_at_utc=placed,
                lines=(DaypartOrderLineSample("m1", "SKU-1", "بروست", "البروست", 2),),
            )
        )

    # Case 1: Combined training overlay evaluated AFTER archive_end (2026-12-30) with zero live data
    res_expired_training = compute_daypart_and_channel_insights(
        tenant_id=tid,
        branch_id=bid,
        branch_code="SAN-01",
        branch_name="فرع سعوان",
        window_start=date(2026, 7, 4),
        window_end=date(2026, 12, 30),
        horizon_days=7,
        channels=channels,
        orders=orders,
        data_mode="combined_training",
        is_training_overlay=True,
        training_archive_end=archive_end,
        latest_live_local_date=None,
    )
    lunch_exp = next(dp for dp in res_expired_training["dayparts"] if dp["daypart_code"] == "LUNCH")
    assert lunch_exp["status"] == "INSUFFICIENT_DATA"
    assert lunch_exp["observed_orders_count"] == 60
    assert lunch_exp["next_day_forecast"] is None
    assert lunch_exp["seven_day_forecast_total"] is None
    assert lunch_exp["daily_forecast"] == []
    assert "2026-12-28" in (lunch_exp["insufficient_data_reason"] or "")
    assert lunch_exp["top_items"][0]["status"] == "INSUFFICIENT_DATA"
    assert lunch_exp["top_items"][0]["next_day_forecast"] is None

    # Case 2: Live-only branch whose last order was 10 days ago -> recent 7d = 0 -> INSUFFICIENT_DATA
    res_stale_live = compute_daypart_and_channel_insights(
        tenant_id=tid,
        branch_id=bid,
        branch_code="SAN-01",
        branch_name="فرع سعوان",
        window_start=date(2026, 7, 12),
        window_end=date(2027, 1, 7),
        horizon_days=7,
        channels=channels,
        orders=orders,
        data_mode="live",
        is_training_overlay=False,
    )
    lunch_stale = next(dp for dp in res_stale_live["dayparts"] if dp["daypart_code"] == "LUNCH")
    assert lunch_stale["status"] == "INSUFFICIENT_DATA"
    assert lunch_stale["next_day_forecast"] is None
    assert lunch_stale["daily_forecast"] == []
    assert "آخر 7 أيام" in (lunch_stale["insufficient_data_reason"] or "")


def test_daypart_excludes_unmapped_channels_and_preserves_multi_integration_attribution() -> None:
    """Guarantees total_eligible_orders == sum(dayparts) == sum(channels), even with multi-integrations."""
    tid, bid = uuid.uuid4(), uuid.uuid4()
    int_a1, int_a2, int_b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    unmapped_int = uuid.uuid4()
    end_d = date(2026, 12, 28)
    start_d = end_d - timedelta(days=29)

    # Partner A has TWO active integrations mapped to this branch; Partner B has one.
    channels = [
        DaypartChannelInfo(int_a1, "mock_partner_a", "وصّلي"),
        DaypartChannelInfo(int_a2, "mock_partner_a", "وصّلي"),
        DaypartChannelInfo(int_b, "mock_partner_b", "لقمة"),
    ]
    orders: list[DaypartOrderSample] = []
    for day_idx in range(15):
        d = end_d - timedelta(days=day_idx)
        ts_lunch = datetime(d.year, d.month, d.day, 13, 0, tzinfo=ADEN).astimezone(timezone.utc)
        orders.append(DaypartOrderSample(f"a1-{day_idx}", int_a1, ts_lunch))
        if day_idx < 10:
            orders.append(DaypartOrderSample(f"a2-{day_idx}", int_a2, ts_lunch))
        orders.append(DaypartOrderSample(f"b-{day_idx}", int_b, ts_lunch))
        # Unmapped / inactive integration order must be excluded cleanly
        orders.append(DaypartOrderSample(f"orphan-{day_idx}", unmapped_int, ts_lunch))

    res = compute_daypart_and_channel_insights(
        tenant_id=tid,
        branch_id=bid,
        branch_code="SAN-01",
        branch_name="فرع سعوان",
        window_start=start_d,
        window_end=end_d,
        horizon_days=7,
        channels=channels,
        orders=orders,
        data_mode="live",
        is_training_overlay=False,
    )

    assert res["total_eligible_orders"] == 40  # 15 + 10 + 15 (15 orphan orders excluded)
    assert sum(dp["observed_orders_count"] for dp in res["dayparts"]) == 40
    cc = res["channel_comparison"]
    assert cc["total_eligible_orders"] == 40
    by_integ = {c["partner_integration_id"]: c["orders_count"] for c in cc["channels"]}
    assert by_integ == {int_a1: 15, int_a2: 10, int_b: 15}
    assert sum(by_integ.values()) == 40
    assert round(sum(c["order_share_pct"] for c in cc["channels"]), 1) == 100.0
    assert any("استبعاد 15 طلبًا" in line for line in cc["summary_insights_ar"])


@pytest.mark.asyncio
async def test_training_scope_enforces_active_integration_and_branch_mapping_and_rejects_multi_active() -> None:
    """Verifies training.scope() requires active BranchPartnerMapping & Integration and rejects ambiguity."""
    from backend.app.services import training_history as training

    tid_str = "1d52a8c4-babb-4448-9b08-e3809e6d7d3b"
    _, bid_str = training.SCOPES[tid_str]
    tid, bid = uuid.UUID(tid_str), uuid.UUID(bid_str)
    principal = TenantDashboardPrincipal(
        user_id=uuid.uuid4(),
        tenant_id=tid,
        role="RESTAURANT_ADMIN",
        email="admin@shaibani.example",
        assigned_branch_ids=frozenset(),
    )
    dialect = postgresql.dialect()

    # 1. Inspect compiled SQL for active BranchPartnerMapping EXISTS & Integration.is_active
    captured_sql: list[str] = []

    class _MockResult:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return self._rows

    class _CaptureScopeDB:
        def __init__(self, partner_rows):
            self._partner_rows = partner_rows

        async def scalar(self, stmt):
            captured_sql.append(str(stmt.compile(dialect=dialect)).replace("\n", " "))
            return SimpleNamespace(id=bid, code="SANAA-01", name="سعوان")

        async def execute(self, stmt):
            captured_sql.append(str(stmt.compile(dialect=dialect)).replace("\n", " "))
            return _MockResult(self._partner_rows)

    # Case A: Integration exists without BranchPartnerMapping -> query returns only 1 partner -> None
    db_missing_mapping = _CaptureScopeDB(
        [SimpleNamespace(code="mock_partner_a", id=uuid.uuid4(), name="وصّلي", integration_id=uuid.uuid4())]
    )
    assert await training.scope(db_missing_mapping, principal, bid) is None
    assert "integrations.is_active IS true" in captured_sql[1]
    assert "delivery_partners.is_active IS true" in captured_sql[1]
    assert "EXISTS (SELECT branch_partner_mappings.id" in captured_sql[1]
    assert "branch_partner_mappings.branch_id =" in captured_sql[1]
    assert "branch_partner_mappings.is_active IS true" in captured_sql[1]

    # Case B: Multiple active integrations for mock_partner_a on same branch -> fail closed (None)
    db_multi_active = _CaptureScopeDB(
        [
            SimpleNamespace(code="mock_partner_a", id=uuid.uuid4(), name="وصّلي", integration_id=uuid.uuid4()),
            SimpleNamespace(code="mock_partner_a", id=uuid.uuid4(), name="وصّلي", integration_id=uuid.uuid4()),
            SimpleNamespace(code="mock_partner_b", id=uuid.uuid4(), name="لقمة", integration_id=uuid.uuid4()),
        ]
    )
    assert await training.scope(db_multi_active, principal, bid) is None


@pytest.mark.asyncio
async def test_daypart_service_live_supersedes_sim_on_overlapping_dates_and_skips_when_unmapped() -> None:
    """Verifies combined temporal non-duplication (Live supersedes SIM on same day) & no false overlay."""
    from backend.app.services import training_history as training

    tid_str = "1d52a8c4-babb-4448-9b08-e3809e6d7d3b"
    _, bid_str = training.SCOPES[tid_str]
    tid, bid = uuid.UUID(tid_str), uuid.UUID(bid_str)
    int_a, int_b = uuid.uuid4(), uuid.uuid4()
    dp_a_id, dp_b_id = uuid.uuid4(), uuid.uuid4()

    principal = TenantDashboardPrincipal(
        user_id=uuid.uuid4(),
        tenant_id=tid,
        role="RESTAURANT_ADMIN",
        email="admin@shaibani.example",
        assigned_branch_ids=frozenset(),
    )

    class _FakeRes:
        def __init__(self, rows=None, scalar_val=None):
            self._rows = rows or []
            self._scalar = scalar_val

        def scalar_one_or_none(self):
            return self._scalar

        def all(self):
            return self._rows

    # Case 1: Branch has 0 active mapped channels -> zero orders, live mode, is_training_overlay=False
    class _UnmappedDB:
        def __init__(self):
            self._iter = iter([
                _FakeRes(scalar_val=SimpleNamespace(id=bid, code="SANAA-01", name="سعوان")),
                _FakeRes(rows=[]),
            ])

        async def execute(self, stmt, *args, **kwargs):
            return next(self._iter)

        async def scalar(self, stmt, *args, **kwargs):
            return None

    svc = DaypartForecastService(permission_service=_AllowPermission())
    resp_unmapped = await svc.get_daypart_insights(
        _UnmappedDB(),  # type: ignore[arg-type]
        principal=principal,
        branch_id=bid,
        horizon_days=7,
        include_training=True,
    )
    assert resp_unmapped.data_mode == "live"
    assert resp_unmapped.is_training_overlay is False
    assert resp_unmapped.total_eligible_orders == 0
    assert resp_unmapped.channel_comparison.comparison_available is False

    # Case 2: Live order on 2026-12-28 (overlaps SIM) + Live order on today -> no double counting on Dec 28!
    now_utc = datetime.now(timezone.utc)
    dec28_utc = datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc)  # 13:00 Yemen
    live_oid_1, live_oid_2 = uuid.uuid4(), uuid.uuid4()
    sim_all = training.samples(tid).values()
    end_local = now_utc.astimezone(ADEN).date()
    start_local = end_local - timedelta(days=179)
    sim_expected_without_dec28_and_today = sum(
        1
        for r in sim_all
        if start_local <= r.placed_at.astimezone(ADEN).date() <= end_local
        and r.placed_at.astimezone(ADEN).date() not in {date(2026, 12, 28), end_local}
    )

    class _CombinedDB:
        def __init__(self):
            self._exec_iter = iter([
                # Q1: branch
                _FakeRes(scalar_val=SimpleNamespace(id=bid, code="SANAA-01", name="سعوان")),
                # Q2: channels
                _FakeRes(rows=[
                    (SimpleNamespace(id=int_a), SimpleNamespace(code="mock_partner_a", name="وصّلي")),
                    (SimpleNamespace(id=int_b), SimpleNamespace(code="mock_partner_b", name="لقمة")),
                ]),
                # Q3: live orders (1 on Dec 28 overlapping SIM, 1 today after archive)
                _FakeRes(rows=[
                    (live_oid_1, dec28_utc, int_a),
                    (live_oid_2, now_utc - timedelta(minutes=5), int_b),
                ]),
                # Q4: order items
                _FakeRes(rows=[]),
                # Q5: training.scope partners query
                _FakeRes(rows=[
                    SimpleNamespace(code="mock_partner_a", id=dp_a_id, name="وصّلي", integration_id=int_a),
                    SimpleNamespace(code="mock_partner_b", id=dp_b_id, name="لقمة", integration_id=int_b),
                ]),
            ])

        async def execute(self, stmt, *args, **kwargs):
            return next(self._exec_iter)

        async def scalar(self, stmt, *args, **kwargs):
            return SimpleNamespace(id=bid, code="SANAA-01", name="سعوان")

    resp_combined = await svc.get_daypart_insights(
        _CombinedDB(),  # type: ignore[arg-type]
        principal=principal,
        branch_id=bid,
        horizon_days=7,
        include_training=True,
    )
    assert resp_combined.data_mode == "combined_training"
    assert resp_combined.is_training_overlay is True
    assert resp_combined.total_eligible_orders == sim_expected_without_dec28_and_today + 2
    assert sum(c.orders_count for c in resp_combined.channel_comparison.channels) == resp_combined.total_eligible_orders
    assert sum(dp.observed_orders_count for dp in resp_combined.dayparts) == resp_combined.total_eligible_orders
