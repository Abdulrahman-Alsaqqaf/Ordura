"""How today's orders compare with the forecast by this hour of the day. Pure Python, no database.

Expected so far = the forecast for the whole day x the share of a day's orders that usually arrive by this hour.
The share comes from recent days of the same kind, because orders move to the evening in Ramadan.

The limits below were chosen on the simulated year (seven restaurants, 170 days each, checked every half
hour): an alert about once a week per restaurant, and 80% of those days ended at least 20% away from their
forecast on the same side. After an alert the rest of the day followed the forecast (5% above or below it),
so the projection adds the remaining forecast to what has already arrived.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import math
from typing import Literal, Optional, Sequence

from backend.app.ml.contracts import DailyDemandSeries, DailySeriesPoint
from backend.app.ml.item_insights import forecast_daily_orders
from backend.app.ml.yemen_calendar import is_ramadan

HISTORY_DAYS = 180
SHAPE_DAYS = 56
MIN_SHAPE_DAYS = 14
# Random counts stray by about the square root of what is expected, so small numbers need a wider gap.
GAP_IN_ROOTS = 2.3
MIN_GAP_SHARE = 0.35
# A quiet hour is no news until several orders were due. A crowd shows earlier, once enough orders are in.
MIN_EXPECTED_TO_MISS = 6.0
MIN_EXPECTED_TO_EXCEED = 3.0
MIN_ORDERS_ABOVE = 8
# The curve is drawn from 6 in the morning. Orders after midnight are already inside its first point.
CURVE_START_HOUR = 6

PaceStatus = Literal["USUAL", "ABOVE", "BELOW"]


@dataclass(frozen=True)
class PlacedOrder:
    """An order by the local (`Asia/Aden`) day it was placed on and the hour, with minutes as a fraction."""

    day: date
    hour: float
    app: str


@dataclass(frozen=True)
class AppPace:
    app: str
    orders: int
    expected: float


@dataclass(frozen=True)
class CurvePoint:
    hour: float
    expected: float
    orders: Optional[int]


@dataclass(frozen=True)
class DayPace:
    day: date
    hour: float
    orders: int
    expected_so_far: float
    expected_total: float
    status: PaceStatus
    apps: tuple[AppPace, ...]
    curve: tuple[CurvePoint, ...]

    @property
    def projected_total(self) -> int:
        return round(self.orders + max(0.0, self.expected_total - self.expected_so_far))


def pace_status(orders: int, expected: float) -> PaceStatus:
    gap = abs(orders - expected)
    above = orders > expected
    if (
        expected < (MIN_EXPECTED_TO_EXCEED if above else MIN_EXPECTED_TO_MISS)
        or (above and orders < MIN_ORDERS_ABOVE)
        or gap < GAP_IN_ROOTS * math.sqrt(expected)
        or gap < MIN_GAP_SHARE * expected
    ):
        return "USUAL"
    return "ABOVE" if above else "BELOW"


def compute_day_pace(
    history: Sequence[PlacedOrder],
    today_orders: Sequence[PlacedOrder],
    *,
    today: date,
    hour: float,
    apps: Sequence[str],
) -> Optional[DayPace]:
    """
    `history` holds the complete days before `today`; anything outside the last 180 is ignored.
    Returns `None` when there is no reliable forecast or too few similar days.
    """
    first = today - timedelta(days=HISTORY_DAYS)
    past = [o for o in history if first <= o.day < today]
    counts = dict.fromkeys((first + timedelta(days=i) for i in range(HISTORY_DAYS)), 0)
    for order in past:
        counts[order.day] += 1
    forecast = forecast_daily_orders(
        DailyDemandSeries(
            series_key="day_pace", granularity="BRANCH_DAILY_ORDERS", tenant_id="", branch_id="", branch_code="",
            menu_item_id=None, internal_sku=None, canonical_name_ar=None, target_metric="order_count",
            points=tuple(
                DailySeriesPoint(local_date=d, value=n, order_count=n, item_quantity=0, sales_value_yer=0)
                for d, n in counts.items()
            ),
        ),
    )
    if forecast is None:
        return None
    total = float(forecast["days"][0]["expected"])

    alike = {
        d for d in counts if d >= today - timedelta(days=SHAPE_DAYS) and is_ramadan(d) == is_ramadan(today)
    }
    shape = [o for o in past if o.day in alike]
    if len(alike) < MIN_SHAPE_DAYS or not shape or total <= 0:
        return None

    def expected_by(at: float, app: Optional[str] = None) -> float:
        return total * sum(o.hour < at and app in (None, o.app) for o in shape) / len(shape)

    placed = [o for o in today_orders if o.day == today and o.hour <= hour]
    expected = expected_by(hour)
    return DayPace(
        day=today,
        hour=round(hour, 2),
        orders=len(placed),
        expected_so_far=round(expected, 1),
        expected_total=total,
        status=pace_status(len(placed), expected),
        apps=tuple(
            AppPace(app, sum(o.app == app for o in placed), round(expected_by(hour, app), 1)) for app in apps
        ),
        curve=tuple(
            CurvePoint(at, round(expected_by(at), 1), sum(o.hour < at for o in placed) if at <= hour else None)
            for at in range(CURVE_START_HOUR, 25)
        ),
    )


__all__ = ["AppPace", "CurvePoint", "DayPace", "PlacedOrder", "compute_day_pace", "pace_status"]
