"""
Pure Standard-Library Menu Intelligence v1 Engine (`WS-4B`).

Computes strictly single-tenant (and per-branch) menu performance profiles from
`REV_006` order snapshots without ANY cost or profit-margin assumptions:
- Volume, sales value (`YER` whole integers), average daily demand, order frequency,
  demand variability (`CV`), Yemeni weekend lift ratio (Thu/Fri vs Sat–Wed), peak weekday,
  60-day & 30-day momentum, 7-day demand forecast integration, cancellation rate, and
  unmapped item rate.
- Multi-label item tagging (`BEST_SELLER`, `GROWING`, `DECLINING`, `PERIODIC_WEEKEND`,
  `LOW_DEMAND`, `HIGH_VALUE_LOW_FREQ`, `INSUFFICIENT_DATA`) guarded by minimum volume &
  statistical Poisson Z-score thresholds so low-volume noise (`31 -> 46`) is NEVER falsely
  tagged `GROWING` and normal variance (`-10%`) is NEVER falsely tagged `DECLINING`.
- Volume x Revenue Quadrant Matrix (`STAR`, `TRAFFIC_DRIVER`, `HIGH_TICKET_NICHE`,
  `UNDERPERFORMER`, `INSUFFICIENT_DATA`).
- Within-tenant Basket Co-occurrence Analysis (`support`, `confidence`, `lift`).

Strict Guardrails:
- 100% Python standard library ONLY and zero bare `assert` statements.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
import math
import statistics
from typing import Mapping, Sequence

from backend.app.ml.contracts import (
    PROFIT_MARGIN_DISCLAIMER,
    BasketCoOccurrencePair,
    MenuIntelligenceReport,
    MenuItemIntelligenceCard,
    OrderRecord,
    SeriesForecast,
    TenantAnalyticsDataset,
)
from backend.app.ml.features import (
    ARABIC_WEEKDAY_NAMES,
    build_date_range,
    is_yemen_weekend,
)

# Calibrated data-sufficiency & statistical significance guards
MIN_HISTORY_CALENDAR_DAYS: int = 14
MIN_ACTIVE_SELLING_DAYS: int = 14
MIN_TOTAL_QTY_SUFFICIENT: int = 15

# Trend guards prevent Poisson noise on sparse items & normal variance on steady items
MIN_TREND_BASELINE_QTY_TENANT: int = 80
MIN_TREND_BASELINE_QTY_BRANCH: int = 40
MIN_TREND_ABS_DELTA_TENANT: int = 40
MIN_TREND_ABS_DELTA_BRANCH: int = 20
MIN_TREND_Z_SCORE: float = 2.5

GROWING_PRIOR_60D_THRESHOLD_PCT: float = 15.0
GROWING_FIRST_60D_THRESHOLD_PCT: float = 25.0
DECLINING_PRIOR_60D_THRESHOLD_PCT: float = -22.0
DECLINING_FIRST_60D_THRESHOLD_PCT: float = -25.0

PERIODIC_WEEKEND_LIFT_THRESHOLD: float = 2.8
BEST_SELLER_MEDIAN_QTY_MULTIPLIER: float = 1.25
LOW_DEMAND_MEDIAN_QTY_MULTIPLIER: float = 0.25
LOW_DEMAND_MIN_ZERO_DAY_RATIO: float = 0.45
HIGH_VALUE_MEDIAN_PRICE_MULTIPLIER: float = 1.80
HIGH_VALUE_MAX_QTY_MULTIPLIER: float = 0.35


def _pct_change(current: int, baseline: int) -> float | None:
    if baseline <= 0:
        return None
    return round(((current - baseline) / float(baseline)) * 100.0, 2)


def _poisson_two_window_z(recent_qty: int, baseline_qty: int) -> float:
    denom = math.sqrt(max(1.0, float(recent_qty + baseline_qty)))
    return (recent_qty - baseline_qty) / denom


def _compute_item_cards_for_scope(
    *,
    dataset: TenantAnalyticsDataset,
    orders_in_scope: Sequence[OrderRecord],
    branch_id: str | None,
    branch_code: str | None,
    forecast_7d_by_item: Mapping[str, float | None],
    is_branch_scope: bool,
) -> tuple[MenuItemIntelligenceCard, ...]:
    calendar_days = build_date_range(dataset.start_local_date, dataset.end_local_date)
    total_cal_days = len(calendar_days)
    end_d = dataset.end_local_date

    # Rolling calendar windows anchored at dataset end_local_date
    recent_60_start = end_d - timedelta(days=59)
    prior_60_start = end_d - timedelta(days=119)
    prior_60_end = end_d - timedelta(days=60)
    first_60_end = dataset.start_local_date + timedelta(days=59)

    recent_30_start = end_d - timedelta(days=29)
    prior_30_start = end_d - timedelta(days=59)
    prior_30_end = end_d - timedelta(days=30)

    weekend_days_count = sum(1 for d in calendar_days if is_yemen_weekend(d))
    weekday_days_count = total_cal_days - weekend_days_count

    valid_orders = [o for o in orders_in_scope if o.is_valid_demand]
    total_valid_orders = len(valid_orders)

    # Aggregate per menu_item_id across valid & cancelled orders
    daily_qty_by_item: dict[str, dict[date, int]] = defaultdict(lambda: defaultdict(int))
    total_qty_by_item: dict[str, int] = defaultdict(int)
    total_sales_by_item: dict[str, int] = defaultdict(int)
    valid_orders_with_item: dict[str, int] = defaultdict(int)
    cancelled_orders_with_item: dict[str, int] = defaultdict(int)
    unit_prices_by_item: dict[str, list[int]] = defaultdict(list)

    for order in orders_in_scope:
        seen_in_order: set[str] = set()
        for item in order.items:
            mid = item.menu_item_id
            if mid is None:
                continue
            unit_prices_by_item[mid].append(item.unit_price_yer)
            if order.is_cancelled:
                if mid not in seen_in_order:
                    cancelled_orders_with_item[mid] += 1
                    seen_in_order.add(mid)
                continue
            if not order.is_valid_demand:
                continue
            daily_qty_by_item[mid][order.local_date] += item.quantity
            total_qty_by_item[mid] += item.quantity
            total_sales_by_item[mid] += item.line_total_yer
            if mid not in seen_in_order:
                valid_orders_with_item[mid] += 1
                seen_in_order.add(mid)

    # First pass: compute raw metrics & identify data-sufficient population medians
    raw_profiles: list[dict[str, object]] = []
    sorted_menu_items = sorted(
        dataset.menu_items.values(), key=lambda m: (m.internal_sku, m.menu_item_id)
    )

    for m_item in sorted_menu_items:
        mid = m_item.menu_item_id
        d_map = daily_qty_by_item.get(mid, {})
        daily_series_vals = [d_map.get(day, 0) for day in calendar_days]
        total_qty = total_qty_by_item.get(mid, 0)
        total_sales = total_sales_by_item.get(mid, 0)
        active_days = sum(1 for v in daily_series_vals if v > 0)

        avg_daily = total_qty / float(total_cal_days) if total_cal_days > 0 else 0.0
        if avg_daily > 0.0 and total_cal_days > 1:
            std_daily = statistics.pstdev(daily_series_vals)
            cv = std_daily / avg_daily
        else:
            cv = 0.0

        # Window totals
        first_60_qty = sum(
            d_map.get(day, 0) for day in calendar_days if day <= first_60_end
        )
        prior_60_qty = sum(
            d_map.get(day, 0) for day in calendar_days if prior_60_start <= day <= prior_60_end
        )
        recent_60_qty = sum(
            d_map.get(day, 0) for day in calendar_days if day >= recent_60_start
        )
        prior_30_qty = sum(
            d_map.get(day, 0) for day in calendar_days if prior_30_start <= day <= prior_30_end
        )
        recent_30_qty = sum(
            d_map.get(day, 0) for day in calendar_days if day >= recent_30_start
        )

        # Weekend lift (Thu/Fri avg daily qty / Sat–Wed avg daily qty)
        wknd_qty = sum(d_map.get(day, 0) for day in calendar_days if is_yemen_weekend(day))
        wkdy_qty = total_qty - wknd_qty
        wknd_avg = (wknd_qty / float(weekend_days_count)) if weekend_days_count > 0 else 0.0
        wkdy_avg = (wkdy_qty / float(weekday_days_count)) if weekday_days_count > 0 else 0.0
        weekend_lift = (wknd_avg / wkdy_avg) if wkdy_avg > 0.0 else (wknd_avg if wknd_avg > 0.0 else 1.0)

        # Peak day of week (mean daily quantity per weekday)
        wd_totals = [0] * 7
        wd_counts = [0] * 7
        for day in calendar_days:
            wd = day.weekday()
            wd_totals[wd] += d_map.get(day, 0)
            wd_counts[wd] += 1
        if total_qty > 0:
            peak_wd = max(
                range(7),
                key=lambda w: (wd_totals[w] / float(wd_counts[w]) if wd_counts[w] > 0 else 0.0, -w),
            )
            peak_wd_name = ARABIC_WEEKDAY_NAMES[peak_wd]
        else:
            peak_wd = None
            peak_wd_name = None

        v_ord_cnt = valid_orders_with_item.get(mid, 0)
        c_ord_cnt = cancelled_orders_with_item.get(mid, 0)
        all_ord_with_item = v_ord_cnt + c_ord_cnt
        order_freq = (v_ord_cnt / float(total_valid_orders)) if total_valid_orders > 0 else 0.0
        cancel_rate = (c_ord_cnt / float(all_ord_with_item)) if all_ord_with_item > 0 else 0.0

        prices = unit_prices_by_item.get(mid, [])
        ref_price = int(round(statistics.median(prices))) if prices else 0

        data_sufficient = (
            total_cal_days >= MIN_HISTORY_CALENDAR_DAYS
            and active_days >= MIN_ACTIVE_SELLING_DAYS
            and total_qty >= MIN_TOTAL_QTY_SUFFICIENT
        )

        raw_profiles.append(
            {
                "menu_item": m_item,
                "ref_price": ref_price,
                "total_qty": total_qty,
                "total_sales": total_sales,
                "avg_daily": avg_daily,
                "order_freq": order_freq,
                "active_days": active_days,
                "first_60_qty": first_60_qty,
                "prior_60_qty": prior_60_qty,
                "recent_60_qty": recent_60_qty,
                "prior_30_qty": prior_30_qty,
                "recent_30_qty": recent_30_qty,
                "cv": cv,
                "weekend_lift": weekend_lift,
                "peak_wd": peak_wd,
                "peak_wd_name": peak_wd_name,
                "cancel_rate": cancel_rate,
                "data_sufficient": data_sufficient,
            }
        )

    # Compute tenant/branch population medians strictly across data-sufficient items
    suff_profiles = [p for p in raw_profiles if bool(p["data_sufficient"])]
    median_qty = (
        float(statistics.median(int(p["total_qty"]) for p in suff_profiles))
        if suff_profiles
        else 0.0
    )
    median_sales = (
        float(statistics.median(int(p["total_sales"]) for p in suff_profiles))
        if suff_profiles
        else 0.0
    )
    suff_prices = [int(p["ref_price"]) for p in suff_profiles if int(p["ref_price"]) > 0]
    median_price = float(statistics.median(suff_prices)) if suff_prices else 0.0

    min_trend_base = MIN_TREND_BASELINE_QTY_BRANCH if is_branch_scope else MIN_TREND_BASELINE_QTY_TENANT
    min_trend_delta = MIN_TREND_ABS_DELTA_BRANCH if is_branch_scope else MIN_TREND_ABS_DELTA_TENANT

    cards_out: list[MenuItemIntelligenceCard] = []
    for prof in raw_profiles:
        m_item = prof["menu_item"]
        mid = m_item.menu_item_id  # type: ignore[attr-defined]
        total_qty = int(prof["total_qty"])  # type: ignore[arg-type]
        total_sales = int(prof["total_sales"])  # type: ignore[arg-type]
        ref_price = int(prof["ref_price"])  # type: ignore[arg-type]
        active_days = int(prof["active_days"])  # type: ignore[arg-type]
        first_60 = int(prof["first_60_qty"])  # type: ignore[arg-type]
        prior_60 = int(prof["prior_60_qty"])  # type: ignore[arg-type]
        recent_60 = int(prof["recent_60_qty"])  # type: ignore[arg-type]
        prior_30 = int(prof["prior_30_qty"])  # type: ignore[arg-type]
        recent_30 = int(prof["recent_30_qty"])  # type: ignore[arg-type]
        weekend_lift = float(prof["weekend_lift"])  # type: ignore[arg-type]
        data_sufficient = bool(prof["data_sufficient"])

        chg_60_prior = _pct_change(recent_60, prior_60) if total_cal_days >= 120 else None
        chg_60_first = _pct_change(recent_60, first_60) if total_cal_days >= 120 else None
        chg_30 = _pct_change(recent_30, prior_30) if total_cal_days >= 60 else None

        if not data_sufficient:
            tags_tuple: tuple[str, ...] = ("INSUFFICIENT_DATA",)
            quadrant = "INSUFFICIENT_DATA"
        else:
            tags: list[str] = []

            # 1. BEST_SELLER (volume anchor)
            if median_qty > 0.0 and total_qty >= BEST_SELLER_MEDIAN_QTY_MULTIPLIER * median_qty:
                tags.append("BEST_SELLER")

            # 2. Trend Tags (GROWING / DECLINING) guarded by min volume + absolute delta + Poisson Z
            has_60d_windows = total_cal_days >= 120 and prior_60 >= min_trend_base and first_60 >= min_trend_base
            if has_60d_windows and chg_60_prior is not None and chg_60_first is not None:
                z_prior = _poisson_two_window_z(recent_60, prior_60)
                z_first = _poisson_two_window_z(recent_60, first_60)
                abs_delta_prior = abs(recent_60 - prior_60)
                if (
                    chg_60_prior >= GROWING_PRIOR_60D_THRESHOLD_PCT
                    and chg_60_first >= GROWING_FIRST_60D_THRESHOLD_PCT
                    and abs_delta_prior >= min_trend_delta
                    and z_prior >= MIN_TREND_Z_SCORE
                    and z_first >= MIN_TREND_Z_SCORE
                ):
                    tags.append("GROWING")
                elif (
                    chg_60_prior <= DECLINING_PRIOR_60D_THRESHOLD_PCT
                    and chg_60_first <= DECLINING_FIRST_60D_THRESHOLD_PCT
                    and abs_delta_prior >= min_trend_delta
                    and z_prior <= -MIN_TREND_Z_SCORE
                    and z_first <= -MIN_TREND_Z_SCORE
                ):
                    tags.append("DECLINING")

            # 3. PERIODIC_WEEKEND (strong Thu/Fri weekend spike well above general weekend lift)
            if weekend_lift >= PERIODIC_WEEKEND_LIFT_THRESHOLD and total_qty >= min_trend_base:
                tags.append("PERIODIC_WEEKEND")

            # 4. HIGH_VALUE_LOW_FREQ (high ticket, low volume frequency)
            is_high_value_low_freq = (
                median_price > 0.0
                and median_qty > 0.0
                and ref_price >= HIGH_VALUE_MEDIAN_PRICE_MULTIPLIER * median_price
                and total_qty <= HIGH_VALUE_MAX_QTY_MULTIPLIER * median_qty
            )
            if is_high_value_low_freq:
                tags.append("HIGH_VALUE_LOW_FREQ")

            # 5. LOW_DEMAND (intermittent demand with frequent true zero-order days)
            zero_day_ratio = 1.0 - (active_days / float(total_cal_days))
            if (
                not is_high_value_low_freq
                and median_qty > 0.0
                and total_qty <= LOW_DEMAND_MEDIAN_QTY_MULTIPLIER * median_qty
                and zero_day_ratio >= LOW_DEMAND_MIN_ZERO_DAY_RATIO
            ):
                tags.append("LOW_DEMAND")

            tags_tuple = tuple(tags)

            # Volume x Revenue Quadrant Matrix (explicitly sales value, zero cost/margin assumptions)
            high_vol = total_qty >= median_qty
            high_rev = total_sales >= median_sales
            if high_vol and high_rev:
                quadrant = "STAR"
            elif high_vol and not high_rev:
                quadrant = "TRAFFIC_DRIVER"
            elif not high_vol and high_rev:
                quadrant = "HIGH_TICKET_NICHE"
            else:
                quadrant = "UNDERPERFORMER"

        cards_out.append(
            MenuItemIntelligenceCard(
                tenant_id=dataset.tenant_id,
                branch_id=branch_id,
                branch_code=branch_code,
                menu_item_id=mid,
                internal_sku=m_item.internal_sku,  # type: ignore[attr-defined]
                canonical_name_ar=m_item.canonical_name_ar,  # type: ignore[attr-defined]
                canonical_name_en=m_item.canonical_name_en,  # type: ignore[attr-defined]
                category=m_item.category,  # type: ignore[attr-defined]
                reference_unit_price_yer=ref_price,
                total_quantity_sold=total_qty,
                total_sales_value_yer=total_sales,
                avg_daily_demand=round(float(prof["avg_daily"]), 4),  # type: ignore[arg-type]
                order_frequency=round(float(prof["order_freq"]), 6),  # type: ignore[arg-type]
                active_selling_days=active_days,
                total_calendar_days=total_cal_days,
                first_60d_quantity=first_60,
                prior_60d_quantity=prior_60,
                recent_60d_quantity=recent_60,
                recent_60d_vs_prior_60d_change_pct=chg_60_prior,
                recent_60d_vs_first_60d_change_pct=chg_60_first,
                prior_30d_quantity=prior_30,
                recent_30d_quantity=recent_30,
                momentum_30d_change_pct=chg_30,
                forecasted_7d_demand=forecast_7d_by_item.get(mid),
                demand_variability_cv=round(float(prof["cv"]), 4),  # type: ignore[arg-type]
                weekend_lift_ratio=round(weekend_lift, 4),
                peak_day_of_week=prof["peak_wd"],  # type: ignore[arg-type]
                peak_day_name_ar=prof["peak_wd_name"],  # type: ignore[arg-type]
                cancellation_rate=round(float(prof["cancel_rate"]), 6),  # type: ignore[arg-type]
                data_sufficient=data_sufficient,
                tags=tags_tuple,
                quadrant=quadrant,
                profit_margin_disclaimer=PROFIT_MARGIN_DISCLAIMER,
            )
        )

    return tuple(cards_out)


def compute_basket_co_occurrence(
    dataset: TenantAnalyticsDataset,
    *,
    branch_id: str | None = None,
    min_pair_orders: int = 20,
    min_confidence: float = 0.25,
    min_lift: float = 1.15,
) -> tuple[BasketCoOccurrencePair, ...]:
    """
    Computes directed basket co-occurrence (`anchor -> companion`) strictly within a single
    tenant's eligible demand orders, returning `(support, confidence, lift)`.
    """
    valid_orders = [
        o
        for o in dataset.orders
        if o.is_valid_demand and (branch_id is None or o.branch_id == branch_id)
    ]
    total_valid = len(valid_orders)
    if total_valid == 0:
        return ()

    item_order_counts: dict[str, int] = defaultdict(int)
    pair_order_counts: dict[tuple[str, str], int] = defaultdict(int)

    for order in valid_orders:
        canonical_ids = sorted({it.menu_item_id for it in order.items if it.menu_item_id is not None})
        for mid in canonical_ids:
            item_order_counts[mid] += 1
        if len(canonical_ids) < 2:
            continue
        for i in range(len(canonical_ids)):
            for j in range(len(canonical_ids)):
                if i == j:
                    continue
                pair_order_counts[(canonical_ids[i], canonical_ids[j])] += 1

    pairs_out: list[BasketCoOccurrencePair] = []
    for (anchor_id, comp_id), co_cnt in pair_order_counts.items():
        if co_cnt < min_pair_orders:
            continue
        anchor_cnt = item_order_counts[anchor_id]
        comp_cnt = item_order_counts[comp_id]
        support = co_cnt / float(total_valid)
        confidence = co_cnt / float(anchor_cnt)
        base_comp_prob = comp_cnt / float(total_valid)
        lift = confidence / base_comp_prob if base_comp_prob > 0.0 else 0.0

        if confidence < min_confidence or lift < min_lift:
            continue

        anchor_meta = dataset.menu_items[anchor_id]
        comp_meta = dataset.menu_items[comp_id]
        pairs_out.append(
            BasketCoOccurrencePair(
                tenant_id=dataset.tenant_id,
                branch_id=branch_id,
                anchor_menu_item_id=anchor_id,
                anchor_sku=anchor_meta.internal_sku,
                anchor_name_ar=anchor_meta.canonical_name_ar,
                companion_menu_item_id=comp_id,
                companion_sku=comp_meta.internal_sku,
                companion_name_ar=comp_meta.canonical_name_ar,
                co_occurrence_orders=co_cnt,
                anchor_orders=anchor_cnt,
                companion_orders=comp_cnt,
                total_valid_orders=total_valid,
                support=round(support, 6),
                confidence=round(confidence, 6),
                lift=round(lift, 4),
            )
        )

    pairs_out.sort(
        key=lambda p: (-p.lift, -p.confidence, -p.co_occurrence_orders, p.anchor_sku, p.companion_sku)
    )
    return tuple(pairs_out)


def analyze_menu_intelligence(
    dataset: TenantAnalyticsDataset,
    *,
    branch_item_forecasts: Sequence[SeriesForecast] = (),
) -> MenuIntelligenceReport:
    """
    Runs complete Menu Intelligence v1 analysis strictly scoped to `dataset.tenant_id`,
    aggregating 7-day forecasted demand from `branch_item_forecasts` when provided.
    """
    for fc in branch_item_forecasts:
        if fc.tenant_id != dataset.tenant_id:
            raise ValueError(
                f"Cross-tenant forecast {fc.series_key} cannot be merged into tenant {dataset.tenant_id}."
            )

    # Index 7-day forecasted demand per (branch_id, menu_item_id) and tenant-level total per menu_item_id
    branch_item_f7: dict[tuple[str, str], float | None] = {}
    tenant_item_f7_sum: dict[str, float] = defaultdict(float)
    tenant_item_f7_has_ok: dict[str, bool] = defaultdict(bool)

    for fc in branch_item_forecasts:
        if fc.menu_item_id is None:
            continue
        if fc.status == "OK" and fc.forecast_total is not None:
            val_7d = round(fc.forecast_daily_avg * 7.0, 4) if fc.forecast_daily_avg is not None else fc.forecast_total
            branch_item_f7[(fc.branch_id, fc.menu_item_id)] = val_7d
            tenant_item_f7_sum[fc.menu_item_id] += val_7d
            tenant_item_f7_has_ok[fc.menu_item_id] = True
        else:
            branch_item_f7[(fc.branch_id, fc.menu_item_id)] = None

    tenant_f7_map: dict[str, float | None] = {
        mid: (round(tenant_item_f7_sum[mid], 4) if tenant_item_f7_has_ok.get(mid, False) else None)
        for mid in dataset.menu_items
    }

    # Tenant-level cards
    tenant_cards = _compute_item_cards_for_scope(
        dataset=dataset,
        orders_in_scope=dataset.orders,
        branch_id=None,
        branch_code=None,
        forecast_7d_by_item=tenant_f7_map,
        is_branch_scope=False,
    )

    # Per-branch cards
    branch_cards_all: list[MenuItemIntelligenceCard] = []
    sorted_branches = sorted(dataset.branches.values(), key=lambda b: (b.code, b.branch_id))
    for branch in sorted_branches:
        b_orders = [o for o in dataset.orders if o.branch_id == branch.branch_id]
        b_f7_map = {
            mid: branch_item_f7.get((branch.branch_id, mid))
            for mid in dataset.menu_items
        }
        b_cards = _compute_item_cards_for_scope(
            dataset=dataset,
            orders_in_scope=b_orders,
            branch_id=branch.branch_id,
            branch_code=branch.code,
            forecast_7d_by_item=b_f7_map,
            is_branch_scope=True,
        )
        branch_cards_all.extend(b_cards)

    co_pairs = compute_basket_co_occurrence(dataset)

    valid_cnt = len(dataset.valid_demand_orders)
    canc_cnt = len(dataset.cancelled_orders)
    total_ord = len(dataset.orders)
    overall_canc_rate = (canc_cnt / float(total_ord)) if total_ord > 0 else 0.0

    return MenuIntelligenceReport(
        tenant_id=dataset.tenant_id,
        tenant_name=dataset.tenant_name,
        branch_ids_filter=dataset.branch_ids_filter,
        start_local_date=dataset.start_local_date,
        end_local_date=dataset.end_local_date,
        total_valid_orders=valid_cnt,
        total_cancelled_orders=canc_cnt,
        overall_cancellation_rate=round(overall_canc_rate, 6),
        total_order_item_rows=dataset.total_order_item_rows,
        unmapped_item_count=dataset.unmapped_order_item_rows,
        unmapped_item_rate=round(dataset.unmapped_item_rate, 6),
        item_cards=tenant_cards,
        branch_item_cards=tuple(branch_cards_all),
        co_occurrence_pairs=co_pairs,
        profit_margin_disclaimer=PROFIT_MARGIN_DISCLAIMER,
    )


__all__ = [
    "analyze_menu_intelligence",
    "compute_basket_co_occurrence",
]
