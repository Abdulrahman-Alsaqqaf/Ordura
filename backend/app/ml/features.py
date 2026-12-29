"""
Daily Time-Series Construction & Strictly Past-Only Feature Engineering (`WS-4B`).

Builds continuous daily time series (`Asia/Aden` local calendar dates) with explicit
zero-filling for true zero-demand days inside the observed active date range (never
fabricating future dates) at two granularities:
1. Branch-level daily order count & daily item quantity (`tenant_id + branch_id + local_date`)
2. Branch x Canonical Menu Item daily quantity (`tenant_id + branch_id + menu_item_id + local_date`)

Zero Future Data Leakage Guarantee:
- Every lag (`lag_1`, `lag_7`, `lag_14`, `lag_28`) and rolling statistic (`rolling_mean_7`,
  `rolling_mean_28`, `rolling_std_7`) for `target_date` is computed EXCLUSIVELY from dates
  strictly earlier than `target_date` (`d < target_date`).

Strict Guardrails:
- 100% Python standard library ONLY (zero `pandas`, `numpy`, `scikit-learn`, `FastAPI`,
  `SQLAlchemy`, or `Pydantic`).
- Zero bare `assert` statements.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
import math
from typing import Mapping, Sequence

from backend.app.ml.contracts import (
    DailyDemandSeries,
    DailySeriesPoint,
    FeatureRow,
    TenantAnalyticsDataset,
)

# Python date.weekday(): Monday=0 .. Thursday=3, Friday=4, Saturday=5, Sunday=6
YEMEN_WEEKEND_WEEKDAYS: frozenset[int] = frozenset({3, 4})

ARABIC_WEEKDAY_NAMES: dict[int, str] = {
    0: "الإثنين",
    1: "الثلاثاء",
    2: "الأربعاء",
    3: "الخميس",
    4: "الجمعة",
    5: "السبت",
    6: "الأحد",
}


def is_yemen_weekend(day: date) -> bool:
    """Returns True for Yemeni weekend days (Thursday=3, Friday=4)."""
    return day.weekday() in YEMEN_WEEKEND_WEEKDAYS


def build_date_range(start_date: date, end_date: date) -> tuple[date, ...]:
    """Builds an inclusive contiguous sequence of calendar dates `[start_date..end_date]`."""
    if end_date < start_date:
        raise ValueError(f"end_date ({end_date}) precedes start_date ({start_date}).")
    span = (end_date - start_date).days + 1
    return tuple(start_date + timedelta(days=offset) for offset in range(span))


def build_branch_daily_series(
    dataset: TenantAnalyticsDataset,
    *,
    target_metric: str = "order_count",
) -> tuple[DailyDemandSeries, ...]:
    """
    Aggregates strictly single-tenant eligible demand into continuous
    daily branch-level series with explicit zero-filling on true zero-demand days.

    `target_metric`:
    - `'order_count'` -> granularity `'BRANCH_DAILY_ORDERS'`
    - `'item_quantity'` -> granularity `'BRANCH_DAILY_QUANTITY'`
    """
    if target_metric == "order_count":
        granularity = "BRANCH_DAILY_ORDERS"
    elif target_metric == "item_quantity":
        granularity = "BRANCH_DAILY_QUANTITY"
    else:
        raise ValueError(
            f"Unsupported branch target_metric: {target_metric!r}. "
            "Expected 'order_count' or 'item_quantity'."
        )

    calendar_days = build_date_range(dataset.start_local_date, dataset.end_local_date)

    valid_orders_by_bd: dict[tuple[str, date], int] = defaultdict(int)
    valid_qty_by_bd: dict[tuple[str, date], int] = defaultdict(int)
    valid_sales_by_bd: dict[tuple[str, date], int] = defaultdict(int)
    cancelled_by_bd: dict[tuple[str, date], int] = defaultdict(int)

    for order in dataset.orders:
        key = (order.branch_id, order.local_date)
        if order.is_cancelled:
            cancelled_by_bd[key] += 1
            continue
        if not order.is_valid_demand:
            continue
        valid_orders_by_bd[key] += 1
        valid_qty_by_bd[key] += order.total_item_quantity
        if order.delivery_fee_yer > order.total_amount_yer:
            raise ValueError("Delivery fee exceeds order total")
        valid_sales_by_bd[key] += order.total_amount_yer - order.delivery_fee_yer

    series_out: list[DailyDemandSeries] = []
    sorted_branches = sorted(dataset.branches.values(), key=lambda b: (b.code, b.branch_id))
    for branch in sorted_branches:
        pts: list[DailySeriesPoint] = []
        for day in calendar_days:
            key = (branch.branch_id, day)
            o_cnt = valid_orders_by_bd.get(key, 0)
            q_cnt = valid_qty_by_bd.get(key, 0)
            s_val = valid_sales_by_bd.get(key, 0)
            c_cnt = cancelled_by_bd.get(key, 0)
            target_val = o_cnt if target_metric == "order_count" else q_cnt
            pts.append(
                DailySeriesPoint(
                    local_date=day,
                    value=target_val,
                    order_count=o_cnt,
                    item_quantity=q_cnt,
                    sales_value_yer=s_val,
                    cancelled_order_count=c_cnt,
                )
            )
        series_out.append(
            DailyDemandSeries(
                series_key=f"{dataset.tenant_id}::{branch.branch_id}::{target_metric}",
                granularity=granularity,
                tenant_id=dataset.tenant_id,
                branch_id=branch.branch_id,
                branch_code=branch.code,
                menu_item_id=None,
                internal_sku=None,
                canonical_name_ar=None,
                target_metric=target_metric,
                points=tuple(pts),
            )
        )
    return tuple(series_out)


def build_branch_item_daily_series(
    dataset: TenantAnalyticsDataset,
) -> tuple[DailyDemandSeries, ...]:
    """
    Aggregates strictly single-tenant eligible demand into continuous
    daily `Branch x Canonical Menu Item` quantity series with explicit zero-filling.

    Unmapped items (`menu_item_id is None`) are intentionally excluded from canonical item
    series (and tracked separately via `dataset.unmapped_item_rate`).
    """
    calendar_days = build_date_range(dataset.start_local_date, dataset.end_local_date)

    item_orders_by_key: dict[tuple[str, str, date], int] = defaultdict(int)
    item_qty_by_key: dict[tuple[str, str, date], int] = defaultdict(int)
    item_sales_by_key: dict[tuple[str, str, date], int] = defaultdict(int)
    item_cancelled_by_key: dict[tuple[str, str, date], int] = defaultdict(int)

    for order in dataset.orders:
        seen_items_in_order: set[str] = set()
        for item in order.items:
            mid = item.menu_item_id
            if mid is None:
                continue
            key = (order.branch_id, mid, order.local_date)
            if order.is_cancelled:
                if mid not in seen_items_in_order:
                    item_cancelled_by_key[key] += 1
                    seen_items_in_order.add(mid)
                continue
            if not order.is_valid_demand:
                continue
            item_qty_by_key[key] += item.quantity
            item_sales_by_key[key] += item.line_total_yer
            if mid not in seen_items_in_order:
                item_orders_by_key[key] += 1
                seen_items_in_order.add(mid)

    series_out: list[DailyDemandSeries] = []
    sorted_branches = sorted(dataset.branches.values(), key=lambda b: (b.code, b.branch_id))
    sorted_items = sorted(dataset.menu_items.values(), key=lambda m: (m.internal_sku, m.menu_item_id))

    for branch in sorted_branches:
        for menu_item in sorted_items:
            pts: list[DailySeriesPoint] = []
            for day in calendar_days:
                key = (branch.branch_id, menu_item.menu_item_id, day)
                qty = item_qty_by_key.get(key, 0)
                pts.append(
                    DailySeriesPoint(
                        local_date=day,
                        value=qty,
                        order_count=item_orders_by_key.get(key, 0),
                        item_quantity=qty,
                        sales_value_yer=item_sales_by_key.get(key, 0),
                        cancelled_order_count=item_cancelled_by_key.get(key, 0),
                    )
                )
            series_out.append(
                DailyDemandSeries(
                    series_key=f"{dataset.tenant_id}::{branch.branch_id}::{menu_item.menu_item_id}",
                    granularity="BRANCH_ITEM_DAILY_QUANTITY",
                    tenant_id=dataset.tenant_id,
                    branch_id=branch.branch_id,
                    branch_code=branch.code,
                    menu_item_id=menu_item.menu_item_id,
                    internal_sku=menu_item.internal_sku,
                    canonical_name_ar=menu_item.canonical_name_ar,
                    target_metric="item_quantity",
                    points=tuple(pts),
                )
            )
    return tuple(series_out)


def slice_series_by_date(
    series: DailyDemandSeries,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> DailyDemandSeries:
    """Returns a strictly bounded sub-series within `[start_date, end_date]` inclusive."""
    filtered = tuple(
        p
        for p in series.points
        if (start_date is None or p.local_date >= start_date)
        and (end_date is None or p.local_date <= end_date)
    )
    return DailyDemandSeries(
        series_key=series.series_key,
        granularity=series.granularity,
        tenant_id=series.tenant_id,
        branch_id=series.branch_id,
        branch_code=series.branch_code,
        menu_item_id=series.menu_item_id,
        internal_sku=series.internal_sku,
        canonical_name_ar=series.canonical_name_ar,
        target_metric=series.target_metric,
        points=filtered,
    )


def extract_past_only_feature_row(
    *,
    series_key: str,
    tenant_id: str,
    branch_id: str,
    menu_item_id: str | None,
    target_date: date,
    history_by_date: Mapping[date, float],
    target_value: float | None = None,
) -> FeatureRow:
    """
    Constructs a strictly past-only `FeatureRow` for `target_date`.

    Every lookup strictly uses `target_date - timedelta(days=k)` with `k >= 1`
    so future observations (`d >= target_date`) can NEVER enter feature values.
    """

    def _past_val(days_back: int) -> float:
        if days_back < 1:
            raise ValueError(f"Feature lag must be strictly positive (>= 1), got {days_back}.")
        lookup_day = target_date - timedelta(days=days_back)
        if lookup_day >= target_date:
            raise RuntimeError("Future data leakage guard triggered.")
        return float(history_by_date.get(lookup_day, 0.0))

    lag_1 = _past_val(1)
    lag_7 = _past_val(7)
    lag_14 = _past_val(14)
    lag_28 = _past_val(28)

    win_7 = [_past_val(k) for k in range(1, 8)]
    win_28 = [_past_val(k) for k in range(1, 29)]

    mean_7 = sum(win_7) / 7.0
    mean_28 = sum(win_28) / 28.0
    var_7 = sum((x - mean_7) ** 2 for x in win_7) / 7.0
    std_7 = math.sqrt(var_7)

    return FeatureRow(
        series_key=series_key,
        tenant_id=tenant_id,
        branch_id=branch_id,
        menu_item_id=menu_item_id,
        target_date=target_date,
        day_of_week=target_date.weekday(),
        is_yemen_weekend=1 if is_yemen_weekend(target_date) else 0,
        month=target_date.month,
        day_of_month=target_date.day,
        lag_1=lag_1,
        lag_7=lag_7,
        lag_14=lag_14,
        lag_28=lag_28,
        rolling_mean_7=mean_7,
        rolling_mean_28=mean_28,
        rolling_std_7=std_7,
        target_value=target_value,
    )


def build_supervised_feature_rows(
    series_list: Sequence[DailyDemandSeries],
    *,
    min_warmup_days: int = 28,
) -> tuple[FeatureRow, ...]:
    """
    Builds supervised training rows across a single tenant's series, skipping the initial
    `min_warmup_days` days so all lags (`lag_1..lag_28`) and rolling windows (`7d`, `28d`)
    are backed strictly by real past observations (`Zero Future Data Leakage`).
    """
    if min_warmup_days < 1:
        raise ValueError("min_warmup_days must be >= 1.")

    tenant_ids = {s.tenant_id for s in series_list}
    if len(tenant_ids) > 1:
        raise ValueError(
            f"Multi-tenant mixing forbidden in build_supervised_feature_rows: {sorted(tenant_ids)}"
        )

    rows: list[FeatureRow] = []
    for series in series_list:
        if len(series.points) <= min_warmup_days:
            continue
        history_by_date: dict[date, float] = {}
        for idx, pt in enumerate(series.points):
            if idx >= min_warmup_days:
                # `history_by_date` contains ONLY dates `< pt.local_date` at this point.
                rows.append(
                    extract_past_only_feature_row(
                        series_key=series.series_key,
                        tenant_id=series.tenant_id,
                        branch_id=series.branch_id,
                        menu_item_id=series.menu_item_id,
                        target_date=pt.local_date,
                        history_by_date=history_by_date,
                        target_value=float(pt.value),
                    )
                )
            history_by_date[pt.local_date] = float(pt.value)
    return tuple(rows)


__all__ = [
    "ARABIC_WEEKDAY_NAMES",
    "YEMEN_WEEKEND_WEEKDAYS",
    "build_branch_daily_series",
    "build_branch_item_daily_series",
    "build_date_range",
    "build_supervised_feature_rows",
    "extract_past_only_feature_row",
    "is_yemen_weekend",
    "slice_series_by_date",
]
