"""Forecast and recommendation defects found in the AI review of 2026-12-31. No database, no network."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
from random import Random
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import uuid

import pytest

from backend.app.ml import yemen_calendar as cal
from backend.app.ml.contracts import DailyDemandSeries, DailySeriesPoint
from backend.app.ml.item_insights import forecast_daily_orders
from backend.app.ml.promo_recommender import evaluate_single_item_recommendation
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services import promo_intelligence_service as promo
from backend.app.services.action_feed_service import ActionFeedService
from backend.app.services.anomaly_detection_service import (
    detect_cancellation_spike,
    detect_partner_flow_stall,
    detect_silent_out_of_stock_signal,
    evaluate_statistical_anomaly,
)

ROOT = Path(__file__).resolve().parents[1]
ADEN = timezone(timedelta(hours=3))
TENANT, BRANCH, APP_A, APP_B, DISH, SIDE, PROMO = (uuid.UUID(int=n) for n in range(1, 8))
ADMIN = TenantDashboardPrincipal(
    user_id=uuid.UUID(int=9), tenant_id=TENANT, role="RESTAURANT_ADMIN", email="owner@ordura.example"
)


def _poisson(rng: Random, mean: float) -> int:
    limit, product, count = math.exp(-mean), rng.random(), 0
    while product > limit:
        product *= rng.random()
        count += 1
    return count


def _result(rows):
    return SimpleNamespace(all=lambda: rows)


# --- Forecast: the accuracy and the range shown to the owner hold on days that come later ---


def test_accuracy_and_range_shown_to_the_owner_hold_on_the_following_week():
    data = json.loads((ROOT / "backend/app/data/sanaa_operations.json").read_text("utf8"))
    first = date.fromisoformat(data["startDate"])
    error = actual = inside = days = claimed = weeks = 0
    for branch in data["branches"]:
        history = branch["history"]
        for end in range(180, len(history) - 7, 28):
            points = tuple(
                DailySeriesPoint(first + timedelta(days=i), history[i], history[i], 0, 0)
                for i in range(end - 180, end)
            )
            forecast = forecast_daily_orders(
                DailyDemandSeries("s", "BRANCH_DAILY_ORDERS", "t", "b", "b", None, None, None, "order_count", points)
            )
            claimed += forecast["wape"]
            weeks += 1
            for offset, day in enumerate(forecast["days"]):
                came = history[end + offset]
                error += abs(came - day["expected"])
                actual += came
                if not cal.is_eid(first + timedelta(days=end + offset)):
                    inside += day["low"] <= came <= day["high"]
                    days += 1
    assert abs(error / actual - claimed / weeks) < 0.04
    assert 0.75 <= inside / days <= 0.90


# --- Alerts: ordinary ups and downs are not a problem to report ---


def test_ordinary_days_of_a_steady_restaurant_rarely_raise_an_alert():
    rng = Random(7)
    alerts = sum(
        evaluate_statistical_anomaly(
            current_value=_poisson(rng, 20),
            baseline_values=[_poisson(rng, 20) for _ in range(8)],
            metric_label_ar="طلبات الفرع اليومية",
            counts=True,
        ).is_anomaly
        for _ in range(3000)
    )
    assert alerts / 3000 < 0.02


@pytest.mark.parametrize(("orders", "direction"), [(5, "DROP"), (45, "SPIKE")])
def test_a_really_unusual_day_still_raises_an_alert(orders, direction):
    check = evaluate_statistical_anomaly(
        current_value=orders, baseline_values=[18, 23, 20, 25, 17, 21, 19, 22], metric_label_ar="الطلبات", counts=True
    )
    assert check.is_anomaly and check.direction == direction


def _stall(usual: float):
    return detect_partner_flow_stall(
        branch_id=BRANCH, integration_id=APP_A, partner_name="وصّلي", window_label_ar="فترة الغداء",
        current_partner_orders=0, baseline_partner_counts=[usual] * 8, baseline_active_days=50,
        other_branch_orders_in_window=5,
    )


def test_a_quiet_app_is_called_stopped_only_when_several_orders_were_due():
    assert _stall(2) is None
    assert _stall(5) is not None


def test_a_dish_is_called_missing_only_when_several_were_due():
    def check(usual):
        return detect_silent_out_of_stock_signal(
            branch_id=BRANCH, menu_item_id=DISH, internal_sku="S", item_name_ar="فحسة", integration_id=APP_A,
            partner_name="وصّلي", daypart_label_ar="الغداء", is_best_seller=True, is_available=True, is_mapped=True,
            partner_daypart_orders=5, other_partner_item_qty=3, observed_item_qty_on_partner=0,
            baseline_item_qty_series=[usual] * 20,
        )

    assert check(2) is None
    assert check(5) is not None


def test_two_cancelled_orders_are_not_a_cancellation_spike():
    def check(total, cancelled):
        return detect_cancellation_spike(
            branch_id=BRANCH, integration_id=None, scope_label_ar="الفرع", current_total_orders=total,
            current_cancelled_orders=cancelled, baseline_cancel_rates=[0.05, 0.0, 0.06, 0.05, 0.03, 0.05, 0.04, 0.1],
        )

    assert check(10, 2) is None
    assert check(20, 8) is not None


async def _signals_at(hour: int, minute: int):
    """App A brings one order at 12:10 and five from 14:00. Today it has none, and app B has four."""
    now = datetime(2026, 12, 30, hour, minute, tzinfo=ADEN)
    rows = []

    def add(app, at):
        rows.append(SimpleNamespace(
            id=uuid.uuid4(), integration_id=app, placed_at=at.astimezone(timezone.utc),
            operational_status="HANDED_TO_COURIER", accepted_at=None,
        ))

    for back in range(1, 60):
        day = datetime(2026, 12, 30, tzinfo=ADEN) - timedelta(days=back)
        for at in ((12, 10), (14, 0), (14, 10), (14, 20), (14, 30), (14, 40)):
            add(APP_A, day.replace(hour=at[0], minute=at[1]))
    for at in range(4):
        add(APP_B, now.replace(hour=12, minute=at))

    async def execute(stmt, params=None):
        sql = str(stmt).lower()
        if "from integrations" in sql:
            return _result([SimpleNamespace(id=APP_A, name="وصّلي"), SimpleNamespace(id=APP_B, name="لقمة")])
        return _result(rows if "from orders" in sql else [])

    db = SimpleNamespace(execute=execute, scalars=AsyncMock(return_value=_result([])))
    signals, *_ = await ActionFeedService()._collect_order_and_ops_signals(
        db, tenant_id=TENANT, branch_id=BRANCH, now=now
    )
    return [s for s in signals if (s.payload_json or {}).get("indicator") == "PARTNER_FLOW_STALL"]


@pytest.mark.asyncio
async def test_stopped_app_is_compared_with_the_same_hours_and_not_the_whole_day():
    assert await _signals_at(12, 30) == []  # only one order is usual by now
    (late,) = await _signals_at(15, 0)
    assert late.payload_json["baseline_avg_orders"] == 6


@pytest.mark.asyncio
async def test_stopped_app_alert_keeps_its_answer_while_the_day_goes_on():
    (earlier,), (later,) = await _signals_at(14, 35), await _signals_at(15, 0)
    assert earlier.evidence_hash == later.evidence_hash


# --- Promotion advice ---


def _recommendation(action="PROMOTION_REVIEW", rule="R1_DECLINING_RECOVERY_PROMO", target=DISH, paired=None):
    return SimpleNamespace(
        action_type=action, target_menu_item_id=str(target), paired_menu_item_id=str(paired) if paired else None,
        rule_code=rule, priority_score=80.0, target_name_ar="فحسة", paired_name_ar="خبز ملوح" if paired else None,
        reason_ar="سبب", suggested_time_window="ALL_WEEK_14D", evidence_metrics={},
    )


class _Row(SimpleNamespace):
    """Hashable like a database row, because the analysis cache compares rows by hash."""

    def __hash__(self) -> int:
        return hash(tuple(vars(self).values()))


async def _advice(recommendation, *, available=(DISH, SIDE), guardrail="MARGIN_SAFE", currency="YER"):
    now = datetime(2026, 12, 30, 13, 0, tzinfo=ADEN)
    seen = SimpleNamespace(dataset=None, checked=None)

    def order(at):
        return _Row(
            id=uuid.uuid4(), source_id=APP_A, integration_id=APP_A, external_order_id=str(at), placed_at=at,
            status="DELIVERED", currency=currency, total_amount=1, subtotal_amount=1, discount_total=0,
            delivery_fee=0, tax_total=0, has_quality_warning=False, operational_status="HANDED_TO_COURIER",
        )

    async def execute(stmt):
        sql = str(stmt).lower()
        if "from integrations" in sql:
            return _result([_Row(id=APP_A, source_id=APP_A, code="mock_partner_a", name="وصّلي")])
        if "from order_items" in sql:
            return _result([])
        return _result([order(now - timedelta(days=1)), order(now - timedelta(hours=1))])

    menu = [
        SimpleNamespace(
            id=i, internal_sku=str(i), canonical_name_ar="صنف", canonical_name_en=None, category=None,
            is_active=True, is_available=i in available,
        )
        for i in (DISH, SIDE)
    ]
    db = SimpleNamespace(
        execute=execute,
        scalar=AsyncMock(return_value=SimpleNamespace(id=BRANCH, name="فرع", code="B", city="")),
        scalars=AsyncMock(return_value=_result(menu)),
    )

    def analyze(dataset):
        seen.dataset = dataset

    async def preview(_db, *, item_ids, **_):
        seen.checked = list(item_ids)
        capability = SimpleNamespace(source_name="وصّلي", capability_supported=True)
        return SimpleNamespace(guardrail_status=guardrail, partner_capabilities=[capability])

    service = promo.PromoIntelligenceService()
    with (
        patch.object(promo, "analyze_menu_intelligence", analyze),
        patch.object(
            promo, "generate_promo_recommendations", lambda _: SimpleNamespace(recommendations=[recommendation])
        ),
        patch.object(service, "preview_guardrail", preview),
    ):
        signals = await service.build_rules_first_promo_signals(
            db, principal=ADMIN, branch_id=BRANCH, now=now.astimezone(timezone.utc)
        )
    return signals, seen


@pytest.mark.asyncio
async def test_advice_learns_from_finished_days_only():
    _, seen = await _advice(_recommendation())
    assert seen.dataset.end_local_date == date(2026, 12, 29)
    assert (seen.dataset.end_local_date - seen.dataset.start_local_date).days == 179
    assert [o.local_date for o in seen.dataset.orders] == [date(2026, 12, 29)]


@pytest.mark.asyncio
async def test_advice_ignores_orders_in_another_currency():
    signals, seen = await _advice(_recommendation(), currency="SAR")
    assert signals == [] and seen.dataset is None


@pytest.mark.asyncio
async def test_no_discount_is_suggested_on_a_dish_that_is_switched_off():
    assert len((await _advice(_recommendation()))[0]) == 1
    assert (await _advice(_recommendation(), available=(SIDE,)))[0] == []
    bundle = _recommendation("BUNDLE_OFFER", "R2_COOCCURRENCE_BUNDLE_OFFER", paired=SIDE)
    assert (await _advice(bundle, available=(DISH,)))[0] == []


@pytest.mark.asyncio
async def test_profit_is_checked_for_both_dishes_of_a_bundle():
    bundle = _recommendation("BUNDLE_OFFER", "R2_COOCCURRENCE_BUNDLE_OFFER", paired=SIDE)
    (signal,), seen = await _advice(bundle)
    assert seen.checked == [DISH, SIDE]
    assert "فحسة" in signal.title_ar and "خبز ملوح" in signal.title_ar


@pytest.mark.asyncio
async def test_advice_to_show_a_dish_better_is_not_titled_as_an_offer():
    (signal,), _ = await _advice(_recommendation("VISIBILITY_CAMPAIGN", "R3A_HIGH_TICKET_NICHE_SPOTLIGHT"))
    assert "عرض" not in signal.title_ar and "خصم" not in signal.title_ar
    assert signal.target_route != "/catalog/promotions"


@pytest.mark.parametrize(("lift", "claims_weekend"), [(0.8, False), (1.6, True)])
def test_weekend_rise_is_claimed_only_when_the_numbers_show_it(lift, claims_weekend):
    card = SimpleNamespace(
        tenant_id="t", branch_id=None, branch_code=None, menu_item_id="m", internal_sku="S", canonical_name_ar="مندي",
        tags=("HIGH_VALUE_LOW_FREQ",), quadrant="HIGH_TICKET_NICHE", data_sufficient=True, weekend_lift_ratio=lift,
        reference_unit_price_yer=9000, total_quantity_sold=30, total_sales_value_yer=270000, avg_daily_demand=0.2,
        active_selling_days=25, total_calendar_days=180, recent_60d_vs_prior_60d_change_pct=0.0,
        recent_60d_vs_first_60d_change_pct=0.0, cancellation_rate=0.0, forecasted_7d_demand=None,
    )
    advice = evaluate_single_item_recommendation(card)
    assert ("ارتفاع ملحوظ" in advice.reason_ar) is claims_weekend
    assert (advice.suggested_time_window == "THU_FRI_WEEKEND_PEAK") is claims_weekend


# --- Effect of an offer against what was expected without it ---


async def _freeze(orders_and_lines, *, now, starts, ends):
    orders = [
        SimpleNamespace(id=i, placed_at=at, subtotal_amount=Decimal(1000), total_amount=Decimal(1000), delivery_fee=0)
        for i, (at, _) in enumerate(orders_and_lines)
    ]
    lines = [(i, DISH, qty, Decimal(1000 * qty)) for i, (_, qty) in enumerate(orders_and_lines) if qty]
    db = AsyncMock()
    db.add = lambda row: None
    db.scalar.side_effect = [
        SimpleNamespace(id=BRANCH), SimpleNamespace(id=PROMO, starts_at=starts, ends_at=ends), None,
    ]
    db.scalars.side_effect = [_result([DISH]), _result([APP_A])]
    db.execute.side_effect = [_result(orders), _result(lines)]
    return await promo.PromoIntelligenceService().freeze_promotion_baseline(
        db, principal=ADMIN, promotion_id=PROMO, branch_id=BRANCH, now=now
    )


@pytest.mark.asyncio
async def test_days_without_a_sale_of_the_dish_count_in_what_is_expected():
    start = datetime(2027, 1, 10, tzinfo=ADEN)
    # The branch sells every day, the dish only every second week: half a dish a day on average.
    history = [(start - timedelta(days=d, hours=-13), 1 if (d - 1) // 7 % 2 else 0) for d in range(1, 57)]
    snapshot = await _freeze(history, now=start, starts=start, ends=start + timedelta(days=7, minutes=-1))
    assert snapshot.baseline_units_expected == Decimal("3.500")


@pytest.mark.asyncio
async def test_the_unfinished_day_of_freezing_is_not_taken_as_a_full_day():
    now = datetime(2027, 1, 6, 9, 0, tzinfo=ADEN)
    history = [(now - timedelta(days=d, hours=-4), 4) for d in range(1, 57)] + [(now, 1)]
    start = datetime(2027, 1, 13, tzinfo=ADEN)  # the same weekday as the day of freezing
    snapshot = await _freeze(history, now=now, starts=start, ends=start + timedelta(hours=23, minutes=59))
    assert snapshot.baseline_units_expected == Decimal("4.000")


async def _impact(now, *, orders, starts=datetime(2027, 1, 10, tzinfo=ADEN), days=7):
    daily = [
        {"date_local": (starts.date() + timedelta(days=i)).isoformat(), "weekday": 0, "expected_orders": "4.000",
         "expected_revenue_yer": "4000.000", "expected_units": "4.000", "sample_days": 8}
        for i in range(days)
    ]
    ends = datetime.combine(starts.date() + timedelta(days=days), datetime.min.time(), ADEN) - timedelta(minutes=1)
    total = Decimal(4 * days)
    snapshot = SimpleNamespace(
        id=uuid.uuid4(), branch_id=BRANCH, promotion_id=PROMO, integration_id=None, menu_item_id=None,
        baseline_model="SeasonalNaive(7)", campaign_starts_at=starts, campaign_ends_at=ends, frozen_at=starts,
        baseline_orders_expected=total, baseline_revenue_yer_expected=total * 1000, baseline_units_expected=total,
        prior_weeks_reference_json={}, daily_baseline_json=daily, data_freshness_at=None, confidence_status="OK",
        notes=None,
    )
    db = AsyncMock()
    db.scalar.side_effect = [SimpleNamespace(title_ar="عرض", starts_at=starts, ends_at=ends), snapshot]
    db.scalars.side_effect = [_result([DISH]), _result([APP_A])]
    db.execute.side_effect = [
        _result([SimpleNamespace(id=i, subtotal_amount=1000, total_amount=1000, delivery_fee=0) for i in range(orders)]),
        _result([(i, 1, Decimal(1000)) for i in range(orders)]),
    ]
    return await promo.PromoIntelligenceService().get_promotion_impact(
        db, principal=ADMIN, promotion_id=PROMO, now=now
    )


@pytest.mark.asyncio
async def test_running_offer_is_compared_with_its_finished_days_only():
    # Two finished days with five orders each, against four expected a day.
    impact = await _impact(datetime(2027, 1, 12, 10, 0, tzinfo=ADEN), orders=10)
    assert impact.comparison_through_utc == datetime(2027, 1, 12, tzinfo=ADEN)
    assert impact.estimated_orders_uplift == Decimal("2.000")
    assert impact.estimated_orders_uplift_pct == Decimal("25.00")


@pytest.mark.asyncio
async def test_offer_has_no_effect_to_show_before_its_first_day_is_over():
    impact = await _impact(datetime(2027, 1, 10, 10, 0, tzinfo=ADEN), orders=0)
    assert impact.estimated_orders_uplift == 0
    assert impact.estimated_orders_uplift_pct is None


@pytest.mark.asyncio
async def test_finished_offer_is_compared_with_all_its_days():
    impact = await _impact(datetime(2027, 1, 20, tzinfo=ADEN), orders=35)
    assert impact.estimated_orders_uplift == Decimal("7.000")


@pytest.mark.asyncio
async def test_offer_that_starts_in_the_evening_is_not_compared_with_the_whole_day():
    impact = await _impact(datetime(2027, 1, 20, tzinfo=ADEN), orders=6, starts=datetime(2027, 1, 10, 12, tzinfo=ADEN), days=2)
    assert impact.estimated_orders_uplift == 0


# --- The accuracy report finishes on an ordinary computer ---


def test_accuracy_report_gives_each_process_one_thread():
    source = (ROOT / "scripts/report_sanaa_forecast_accuracy.py").read_text("utf8")
    assert source.index('"OMP_NUM_THREADS"') < source.index("from backend.app.ml")
