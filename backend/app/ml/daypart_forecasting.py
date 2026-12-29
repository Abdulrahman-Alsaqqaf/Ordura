"""
Daypart Demand Forecasting & Channel Demand Comparison Engine (`IE-DF-003` & `IE-DF-004`).

Architectural & Statistical Guardrails:
- Pure Python standard library + direct reuse of `WS-4B` contracts, `SeasonalNaive(7)`,
  and `compute_forecast_metrics` (`MAE` / `WAPE` strictly — NEVER `MAPE`).
- NEVER modifies `evaluation.py`, `forecasting.py`, `menu_intelligence.py`, or `promo_recommender.py`.
- All timestamps are normalized to `Asia/Aden` (`UTC+3`) before daypart assignment:
  * `MORNING`    (`06:00–11:59`)
  * `LUNCH`      (`12:00–15:59`)
  * `AFTERNOON`  (`16:00–18:59`)
  * `DINNER`     (`19:00–22:59`)
  * `LATE_NIGHT` (`23:00–05:59`)
- Inactive windows (`0` observed eligible orders across the branch history) are explicitly
  marked `INACTIVE_WINDOW` instead of producing misleading zero forecasts.
- Sparse active windows (`< 14` active days or `< 14` history days) explicitly emit
  `INSUFFICIENT_DATA` with a clear Arabic explanation.
- Strictly past-only out-of-sample evaluation (zero future leakage).
- Zero bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping, Optional, Sequence
import uuid

from backend.app.ml.contracts import (
    DailyDemandSeries,
    DailySeriesPoint,
    MetricSummary,
)
from backend.app.ml.evaluation import (
    EXPANDING_ROLLING_ORIGIN_FOLDS,
    compute_forecast_metrics,
)
from backend.app.ml.features import slice_series_by_date
from backend.app.ml.forecasting import (
    BASELINE_MODEL_SEASONAL_NAIVE_7,
    forecast_series_baseline,
)

YEMEN_TIMEZONE = timezone(timedelta(hours=3))
# Backward-compatible alias (IANA timezone remains `Asia/Aden`).
ADEN = YEMEN_TIMEZONE

MIN_DAYPART_HISTORY_DAYS: int = 14
MIN_DAYPART_ACTIVE_DAYS: int = 14
MIN_RECENT_WINDOW_DAYS: int = 7
MIN_CHANNEL_ORDERS_FOR_COMPARISON: int = 10
MIN_CHANNEL_ACTIVE_DAYS_FOR_COMPARISON: int = 5
TOP_ITEMS_PER_DAYPART: int = 5


@dataclass(frozen=True)
class DaypartSpec:
    code: str
    label_ar: str
    start_hour_local: int
    end_hour_local: int
    window_label_local: str


DAYPART_SPECS: tuple[DaypartSpec, ...] = (
    DaypartSpec("MORNING", "الصباح", 6, 11, "06:00–11:59"),
    DaypartSpec("LUNCH", "الغداء", 12, 15, "12:00–15:59"),
    DaypartSpec("AFTERNOON", "العصر", 16, 18, "16:00–18:59"),
    DaypartSpec("DINNER", "العشاء", 19, 22, "19:00–22:59"),
    DaypartSpec("LATE_NIGHT", "آخر الليل", 23, 5, "23:00–05:59"),
)

DAYPART_SPEC_BY_CODE: Mapping[str, DaypartSpec] = {spec.code: spec for spec in DAYPART_SPECS}


@dataclass(frozen=True)
class DaypartChannelInfo:
    integration_id: uuid.UUID
    source_code: str
    partner_name: str


@dataclass(frozen=True)
class DaypartOrderLineSample:
    menu_item_id: str
    sku: str
    name_ar: str
    category: Optional[str]
    quantity: int


@dataclass(frozen=True)
class DaypartOrderSample:
    order_id: str
    integration_id: uuid.UUID
    placed_at_utc: datetime
    lines: tuple[DaypartOrderLineSample, ...] = ()


def to_yemen_datetime(dt: datetime) -> datetime:
    """Normalizes aware or naive-UTC timestamps strictly into Yemen time (`Asia/Aden`, `UTC+3`)."""
    utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return utc_dt.astimezone(YEMEN_TIMEZONE)


def classify_yemen_daypart(dt: datetime) -> str:
    """Classifies a timestamp into one of the 5 standard Yemen (`Asia/Aden`) operational dayparts."""
    hour = to_yemen_datetime(dt).hour
    if 6 <= hour <= 11:
        return "MORNING"
    if 12 <= hour <= 15:
        return "LUNCH"
    if 16 <= hour <= 18:
        return "AFTERNOON"
    if 19 <= hour <= 22:
        return "DINNER"
    return "LATE_NIGHT"


# Backward-compatible aliases retained for existing callers/tests.
to_aden_datetime = to_yemen_datetime
classify_aden_daypart = classify_yemen_daypart


def _format_utc_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _classify_confidence(metrics: Optional[MetricSummary]) -> str:
    if metrics is None or metrics.evaluated_points <= 0 or metrics.total_actual <= 0.0:
        return "INSUFFICIENT_DATA"
    if metrics.wape <= 0.25 and metrics.evaluated_points >= 60:
        return "HIGH"
    if metrics.wape <= 0.45 and metrics.evaluated_points >= 21:
        return "MEDIUM"
    return "LOW"


def _build_daily_series(
    *,
    series_key: str,
    granularity: str,
    tenant_id: str,
    branch_id: str,
    branch_code: str,
    window_start: date,
    window_end: date,
    counts_by_date: Mapping[date, int],
    menu_item_id: Optional[str] = None,
    internal_sku: Optional[str] = None,
    canonical_name_ar: Optional[str] = None,
) -> DailyDemandSeries:
    total_days = (window_end - window_start).days + 1
    points = tuple(
        DailySeriesPoint(
            local_date=window_start + timedelta(days=offset),
            value=counts_by_date.get(window_start + timedelta(days=offset), 0),
            order_count=counts_by_date.get(window_start + timedelta(days=offset), 0),
            item_quantity=counts_by_date.get(window_start + timedelta(days=offset), 0),
            sales_value_yer=0,
        )
        for offset in range(total_days)
    )
    return DailyDemandSeries(
        series_key=series_key,
        granularity=granularity,
        tenant_id=tenant_id,
        branch_id=branch_id,
        branch_code=branch_code,
        menu_item_id=menu_item_id,
        internal_sku=internal_sku,
        canonical_name_ar=canonical_name_ar,
        target_metric="ORDER_COUNT" if menu_item_id is None else "ITEM_QUANTITY",
        points=points,
    )


def _evaluate_seasonal_naive_out_of_sample(series: DailyDemandSeries) -> Optional[MetricSummary]:
    """
    Strictly past-only out-of-sample `SeasonalNaive(7)` evaluation returning `MAE` and `WAPE`
    (NEVER `MAPE`, ZERO future leakage).
    - For full 180-day spans, uses the exact 3 expanding folds from `evaluation.py`.
    - For shorter spans (`21..179` days), uses non-overlapping 7-day rolling-origin folds
      starting after a minimum 14-day training prefix.
    """
    span = series.history_span_days
    if span < 21 or series.active_demand_days < MIN_DAYPART_ACTIVE_DAYS:
        return None

    window_start = series.points[0].local_date
    actuals: list[float] = []
    preds: list[float] = []

    if span >= 180:
        folds: list[tuple[int, int, int]] = [
            (train_end, test_start, test_end)
            for _fid, train_end, test_start, test_end in EXPANDING_ROLLING_ORIGIN_FOLDS
        ]
    else:
        # Rolling 7-day folds strictly after a >=14-day training prefix
        folds = []
        test_start = max(15, span - 27)
        while test_start <= span:
            test_end = min(span, test_start + 6)
            folds.append((test_start - 1, test_start, test_end))
            test_start = test_end + 1

    for train_end_day, test_start_day, test_end_day in folds:
        train_end_date = window_start + timedelta(days=train_end_day - 1)
        test_start_date = window_start + timedelta(days=test_start_day - 1)
        test_end_date = window_start + timedelta(days=test_end_day - 1)
        horizon = test_end_day - test_start_day + 1
        if horizon <= 0:
            continue

        train_s = slice_series_by_date(series, start_date=window_start, end_date=train_end_date)
        test_s = slice_series_by_date(series, start_date=test_start_date, end_date=test_end_date)
        fc = forecast_series_baseline(
            train_s,
            model_name=BASELINE_MODEL_SEASONAL_NAIVE_7,
            horizon_days=horizon,
            min_history_days=14,
            min_active_days=1,
        )
        if fc.status != "OK":
            continue

        actual_by_date = {pt.local_date: float(pt.value) for pt in test_s.points}
        for fpt in fc.points:
            if fpt.forecast_date in actual_by_date:
                actuals.append(actual_by_date[fpt.forecast_date])
                preds.append(float(fpt.predicted_value))

    if not actuals:
        return None
    summary = compute_forecast_metrics(actuals, preds)
    if summary.evaluated_points <= 0 or summary.total_actual <= 0.0:
        return None
    return summary


def compute_daypart_and_channel_insights(
    *,
    tenant_id: uuid.UUID,
    branch_id: uuid.UUID,
    branch_code: str,
    branch_name: str,
    window_start: date,
    window_end: date,
    horizon_days: int,
    channels: Sequence[DaypartChannelInfo],
    orders: Sequence[DaypartOrderSample],
    data_mode: str,
    is_training_overlay: bool,
    now_utc: Optional[datetime] = None,
    training_archive_end: Optional[date] = None,
    latest_live_local_date: Optional[date] = None,
) -> dict[str, Any]:
    """Pure deterministic Daypart Forecasting & Channel Comparison calculator (zero DB I/O)."""
    ts = now_utc or datetime.now(timezone.utc)
    span_days = (window_end - window_start).days + 1
    tenant_str = str(tenant_id)
    branch_str = str(branch_id)
    eval_horizon = max(horizon_days, 7)

    # Active branch-mapped integration IDs: orders outside active channels are excluded so
    # total_eligible_orders, daypart totals, and channel comparison totals remain 100% consistent.
    active_channel_ids: frozenset[uuid.UUID] = frozenset(ch.integration_id for ch in channels)

    # 1. Partition eligible orders strictly in Yemen time (`Asia/Aden`) into dayparts, items, and channels
    daypart_order_counts: dict[str, dict[date, int]] = {s.code: defaultdict(int) for s in DAYPART_SPECS}
    daypart_totals: dict[str, int] = {s.code: 0 for s in DAYPART_SPECS}
    daypart_latest_utc: dict[str, Optional[datetime]] = {s.code: None for s in DAYPART_SPECS}

    # daypart -> menu_item_id -> date -> qty
    daypart_item_daily: dict[str, dict[str, dict[date, int]]] = {
        s.code: defaultdict(lambda: defaultdict(int)) for s in DAYPART_SPECS
    }
    item_meta: dict[str, tuple[str, str, Optional[str]]] = {}

    # channel_id -> total / dates / per-daypart counts
    channel_order_counts: dict[uuid.UUID, int] = defaultdict(int)
    channel_active_dates: dict[uuid.UUID, set[date]] = defaultdict(set)
    channel_daypart_counts: dict[uuid.UUID, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    branch_latest_utc: Optional[datetime] = None
    in_window_orders = 0
    excluded_unmapped_orders = 0
    seen_order_ids: set[str] = set()

    for ord_sample in orders:
        if ord_sample.order_id in seen_order_ids:
            continue
        local_dt = to_yemen_datetime(ord_sample.placed_at_utc)
        local_d = local_dt.date()
        if not (window_start <= local_d <= window_end):
            continue
        if ord_sample.integration_id not in active_channel_ids:
            excluded_unmapped_orders += 1
            continue

        seen_order_ids.add(ord_sample.order_id)
        in_window_orders += 1
        utc_dt = (
            ord_sample.placed_at_utc.astimezone(timezone.utc)
            if ord_sample.placed_at_utc.tzinfo is not None
            else ord_sample.placed_at_utc.replace(tzinfo=timezone.utc)
        )
        if branch_latest_utc is None or utc_dt > branch_latest_utc:
            branch_latest_utc = utc_dt

        dp_code = classify_yemen_daypart(local_dt)
        daypart_order_counts[dp_code][local_d] += 1
        daypart_totals[dp_code] += 1
        prev_dp_ts = daypart_latest_utc[dp_code]
        if prev_dp_ts is None or utc_dt > prev_dp_ts:
            daypart_latest_utc[dp_code] = utc_dt

        channel_order_counts[ord_sample.integration_id] += 1
        channel_active_dates[ord_sample.integration_id].add(local_d)
        channel_daypart_counts[ord_sample.integration_id][dp_code] += 1

        for line in ord_sample.lines:
            if line.quantity <= 0:
                continue
            daypart_item_daily[dp_code][line.menu_item_id][local_d] += line.quantity
            item_meta.setdefault(line.menu_item_id, (line.sku, line.name_ar, line.category))

    # Detect expired static synthetic history with zero live operational orders after archive end.
    stale_training_archive = bool(
        is_training_overlay
        and training_archive_end is not None
        and window_end > training_archive_end
        and (latest_live_local_date is None or latest_live_local_date <= training_archive_end)
    )
    stale_training_reason = (
        f"انتهت نافذة السجل التاريخي الاصطناعي في {training_archive_end.isoformat()} ولا توجد طلبات "
        "تشغيلية حية حديثة بعدها؛ يمتنع النموذج عن إصدار توقع غير موثوق أو صفري مضلل حتى تتوفر "
        "بيانات تشغيلية حديثة."
        if stale_training_archive and training_archive_end is not None
        else None
    )

    # 2. Compute per-daypart SeasonalNaive(7) forecasts, MAE/WAPE, and top items
    dayparts_payload: list[dict[str, Any]] = []
    for spec in DAYPART_SPECS:
        dp_total = daypart_totals[spec.code]
        share_pct = round((dp_total / in_window_orders) * 100.0, 2) if in_window_orders > 0 else 0.0
        dp_freshness = _format_utc_iso(daypart_latest_utc[spec.code])

        if dp_total == 0:
            dayparts_payload.append(
                {
                    "daypart_code": spec.code,
                    "label_ar": spec.label_ar,
                    "start_hour_local": spec.start_hour_local,
                    "end_hour_local": spec.end_hour_local,
                    "window_label_local": spec.window_label_local,
                    "status": "INACTIVE_WINDOW",
                    "model_name": BASELINE_MODEL_SEASONAL_NAIVE_7,
                    "observed_orders_count": 0,
                    "observed_order_share_pct": 0.0,
                    "active_days_count": 0,
                    "next_day_forecast": None,
                    "seven_day_forecast_total": None,
                    "horizon_forecast_total": None,
                    "mae": None,
                    "wape": None,
                    "evaluated_points": 0,
                    "confidence_level": "INSUFFICIENT_DATA",
                    "insufficient_data_reason": (
                        "فترة غير نشطة — لم يستقبل الفرع طلبات مؤهلة خلال هذه الفترة في نافذة التحليل."
                    ),
                    "data_freshness_at": None,
                    "daily_forecast": [],
                    "top_items": [],
                }
            )
            continue

        dp_series = _build_daily_series(
            series_key=f"{branch_str}:{spec.code}",
            granularity="BRANCH_DAILY_ORDERS",
            tenant_id=tenant_str,
            branch_id=branch_str,
            branch_code=branch_code,
            window_start=window_start,
            window_end=window_end,
            counts_by_date=daypart_order_counts[spec.code],
        )
        dp_fc = forecast_series_baseline(
            dp_series,
            model_name=BASELINE_MODEL_SEASONAL_NAIVE_7,
            horizon_days=eval_horizon,
            min_history_days=MIN_DAYPART_HISTORY_DAYS,
            min_active_days=MIN_DAYPART_ACTIVE_DAYS,
        )

        # Top items within this active daypart
        item_candidates: list[dict[str, Any]] = []
        for mid, daily_map in daypart_item_daily[spec.code].items():
            sku, name_ar, category = item_meta[mid]
            obs_qty = sum(daily_map.values())
            item_series = _build_daily_series(
                series_key=f"{branch_str}:{spec.code}:{mid}",
                granularity="BRANCH_ITEM_DAILY_QUANTITY",
                tenant_id=tenant_str,
                branch_id=branch_str,
                branch_code=branch_code,
                window_start=window_start,
                window_end=window_end,
                counts_by_date=daily_map,
                menu_item_id=mid,
                internal_sku=sku,
                canonical_name_ar=name_ar,
            )
            item_fc = forecast_series_baseline(
                item_series,
                model_name=BASELINE_MODEL_SEASONAL_NAIVE_7,
                horizon_days=eval_horizon,
                min_history_days=MIN_DAYPART_HISTORY_DAYS,
                min_active_days=MIN_DAYPART_ACTIVE_DAYS,
            )
            item_recent_7 = sum(p.value for p in item_series.points[-MIN_RECENT_WINDOW_DAYS:])
            item_last_day = max(daily_map.keys()) if daily_map else None
            if item_fc.status == "OK" and not stale_training_archive and item_recent_7 > 0:
                item_eval = _evaluate_seasonal_naive_out_of_sample(item_series)
                pts = item_fc.points
                item_candidates.append(
                    {
                        "sku": sku,
                        "name": name_ar,
                        "category": category,
                        "observed_quantity": obs_qty,
                        "active_days": item_series.active_demand_days,
                        "status": "OK",
                        "next_day_forecast": round(pts[0].predicted_value, 2),
                        "seven_day_forecast_total": round(sum(p.predicted_value for p in pts[:7]), 2),
                        "horizon_forecast_total": round(
                            sum(p.predicted_value for p in pts[:horizon_days]), 2
                        ),
                        "mae": round(item_eval.mae, 4) if item_eval else None,
                        "wape": round(item_eval.wape, 4) if item_eval else None,
                        "insufficient_data_reason": None,
                    }
                )
            else:
                if stale_training_archive and stale_training_reason is not None:
                    item_reason = stale_training_reason
                elif item_fc.status == "OK" and item_recent_7 == 0:
                    last_str = item_last_day.isoformat() if item_last_day else "غير معروف"
                    item_reason = (
                        f"لا توجد مبيعات حديثة للصنف في فترة {spec.label_ar} خلال آخر "
                        f"{MIN_RECENT_WINDOW_DAYS} أيام (آخر نشاط {last_str})."
                    )
                else:
                    item_reason = (
                        f"سجل الصنف في فترة {spec.label_ar} يحتوي {item_series.active_demand_days} "
                        f"أيام نشاط فقط (الحد الأدنى {MIN_DAYPART_ACTIVE_DAYS} يومًا)."
                    )
                item_candidates.append(
                    {
                        "sku": sku,
                        "name": name_ar,
                        "category": category,
                        "observed_quantity": obs_qty,
                        "active_days": item_series.active_demand_days,
                        "status": "INSUFFICIENT_DATA",
                        "next_day_forecast": None,
                        "seven_day_forecast_total": None,
                        "horizon_forecast_total": None,
                        "mae": None,
                        "wape": None,
                        "insufficient_data_reason": item_reason,
                    }
                )

        item_candidates.sort(
            key=lambda x: (
                x["horizon_forecast_total"] if x["horizon_forecast_total"] is not None else -1.0,
                x["observed_quantity"],
                x["sku"],
            ),
            reverse=True,
        )
        top_items = item_candidates[:TOP_ITEMS_PER_DAYPART]

        dp_recent_7 = sum(p.value for p in dp_series.points[-MIN_RECENT_WINDOW_DAYS:])
        dp_last_day = max(daypart_order_counts[spec.code].keys())

        if dp_fc.status != "OK" or stale_training_archive or dp_recent_7 == 0:
            if stale_training_archive and stale_training_reason is not None:
                dp_reason = stale_training_reason
            elif dp_fc.status == "OK" and dp_recent_7 == 0:
                dp_reason = (
                    f"بيانات فترة {spec.label_ar} غير حديثة بما يكفي للتوقع — لا توجد طلبات مؤهلة "
                    f"خلال آخر {MIN_RECENT_WINDOW_DAYS} أيام (آخر نشاط بتاريخ {dp_last_day.isoformat()})؛ "
                    "يمتنع النموذج عن إصدار توقع صفري مضلل."
                )
            else:
                dp_reason = (
                    f"فترة {spec.label_ar} تحتوي {dp_series.active_demand_days} أيام نشاط فقط "
                    f"خلال نافذة {dp_series.history_span_days} يومًا (الحد الأدنى المعتمد للتوقع "
                    f"هو {MIN_DAYPART_ACTIVE_DAYS} يوم نشاط)."
                )
            dayparts_payload.append(
                {
                    "daypart_code": spec.code,
                    "label_ar": spec.label_ar,
                    "start_hour_local": spec.start_hour_local,
                    "end_hour_local": spec.end_hour_local,
                    "window_label_local": spec.window_label_local,
                    "status": "INSUFFICIENT_DATA",
                    "model_name": BASELINE_MODEL_SEASONAL_NAIVE_7,
                    "observed_orders_count": dp_total,
                    "observed_order_share_pct": share_pct,
                    "active_days_count": dp_series.active_demand_days,
                    "next_day_forecast": None,
                    "seven_day_forecast_total": None,
                    "horizon_forecast_total": None,
                    "mae": None,
                    "wape": None,
                    "evaluated_points": 0,
                    "confidence_level": "INSUFFICIENT_DATA",
                    "insufficient_data_reason": dp_reason,
                    "data_freshness_at": dp_freshness,
                    "daily_forecast": [],
                    "top_items": top_items,
                }
            )
            continue

        dp_eval = _evaluate_seasonal_naive_out_of_sample(dp_series)
        pts = dp_fc.points
        daily_payload = [
            {
                "forecast_date": p.forecast_date.isoformat(),
                "predicted_orders": round(p.predicted_value, 2),
                "is_yemen_weekend": p.is_yemen_weekend,
            }
            for p in pts[:horizon_days]
        ]

        dayparts_payload.append(
            {
                "daypart_code": spec.code,
                "label_ar": spec.label_ar,
                "start_hour_local": spec.start_hour_local,
                "end_hour_local": spec.end_hour_local,
                "window_label_local": spec.window_label_local,
                "status": "OK",
                "model_name": BASELINE_MODEL_SEASONAL_NAIVE_7,
                "observed_orders_count": dp_total,
                "observed_order_share_pct": share_pct,
                "active_days_count": dp_series.active_demand_days,
                "next_day_forecast": round(pts[0].predicted_value, 2),
                "seven_day_forecast_total": round(sum(p.predicted_value for p in pts[:7]), 2),
                "horizon_forecast_total": round(
                    sum(p.predicted_value for p in pts[:horizon_days]), 2
                ),
                "mae": round(dp_eval.mae, 4) if dp_eval else None,
                "wape": round(dp_eval.wape, 4) if dp_eval else None,
                "evaluated_points": dp_eval.evaluated_points if dp_eval else 0,
                "confidence_level": _classify_confidence(dp_eval),
                "insufficient_data_reason": (
                    None
                    if dp_eval is not None
                    else "العينة خارج العينة غير كافية لحساب MAE/WAPE (يتطلب 21 يومًا على الأقل)."
                ),
                "data_freshness_at": dp_freshness,
                "daily_forecast": daily_payload,
                "top_items": top_items,
            }
        )

    # 3. Build same-branch, same-window Channel Demand Comparison (`IE-DF-004`)
    channel_rows_payload: list[dict[str, Any]] = []
    for ch in channels:
        ch_orders = channel_order_counts.get(ch.integration_id, 0)
        ch_active_days = len(channel_active_dates.get(ch.integration_id, set()))
        ch_share = round((ch_orders / in_window_orders) * 100.0, 2) if in_window_orders > 0 else 0.0
        avg_daily = round(ch_orders / float(span_days), 2) if span_days > 0 else 0.0
        avg_active_day = round(ch_orders / float(ch_active_days), 2) if ch_active_days > 0 else 0.0

        dp_counts_for_ch = channel_daypart_counts.get(ch.integration_id, {})
        breakdown: list[dict[str, Any]] = []
        best_dp_code: Optional[str] = None
        best_dp_label: Optional[str] = None
        best_dp_count = 0

        for spec in DAYPART_SPECS:
            cnt = dp_counts_for_ch.get(spec.code, 0)
            if cnt > best_dp_count:
                best_dp_count = cnt
                best_dp_code = spec.code
                best_dp_label = spec.label_ar
            dp_total = daypart_totals[spec.code]
            breakdown.append(
                {
                    "daypart_code": spec.code,
                    "label_ar": spec.label_ar,
                    "orders_count": cnt,
                    "partner_daypart_share_pct": (
                        round((cnt / ch_orders) * 100.0, 2) if ch_orders > 0 else 0.0
                    ),
                    "daypart_channel_share_pct": (
                        round((cnt / dp_total) * 100.0, 2) if dp_total > 0 else 0.0
                    ),
                    "avg_daily_orders": round(cnt / float(span_days), 2) if span_days > 0 else 0.0,
                }
            )

        channel_rows_payload.append(
            {
                "partner_integration_id": ch.integration_id,
                "partner_source_code": ch.source_code,
                "partner_name": ch.partner_name,
                "orders_count": ch_orders,
                "order_share_pct": ch_share,
                "active_days_count": ch_active_days,
                "avg_daily_orders": avg_daily,
                "avg_active_day_orders": avg_active_day,
                "peak_daypart_code": best_dp_code,
                "peak_daypart_label_ar": best_dp_label,
                "daypart_breakdown": breakdown,
            }
        )

    channel_rows_payload.sort(key=lambda r: (-r["orders_count"], r["partner_name"]))

    comparable_channels = [
        c
        for c in channel_rows_payload
        if c["orders_count"] >= MIN_CHANNEL_ORDERS_FOR_COMPARISON
        and c["active_days_count"] >= MIN_CHANNEL_ACTIVE_DAYS_FOR_COMPARISON
    ]
    comparison_available = len(comparable_channels) >= 2
    comparison_reason: Optional[str] = None
    summary_insights: list[str] = []

    if len(channels) == 0:
        comparison_reason = (
            "لا توجد قنوات توصيل نشطة مربوطة بهذا الفرع؛ يتطلب التحليل ومقارنة القنوات "
            "ربط الفرع بشريكَي توصيل نشطَين على الأقل."
        )
    elif len(channels) < 2:
        comparison_reason = (
            "تتطلب مقارنة قنوات التوصيل وجود شريكَي توصيل نشطَين على الأقل مرتبطَين بهذا الفرع."
        )
    elif not comparison_available:
        comparison_reason = (
            f"العينة التاريخية غير كافية للمقارنة العادلة بين القنوات (يلزم شريكان على الأقل "
            f"بحد أدنى {MIN_CHANNEL_ORDERS_FOR_COMPARISON} طلبات مؤهلة و{MIN_CHANNEL_ACTIVE_DAYS_FOR_COMPARISON} "
            f"أيام نشاط لكل شريك ضمن نفس الفرع والفترة)."
        )
    else:
        leader = comparable_channels[0]
        runner_up = comparable_channels[1]
        summary_insights.append(
            f"يتصدّر {leader['partner_name']} حجم الطلبات بحصة {leader['order_share_pct']:.1f}٪ "
            f"({leader['orders_count']} طلبًا؛ متوسط {leader['avg_active_day_orders']:.1f} طلب/يوم نشط) "
            f"مقابل {runner_up['partner_name']} بحصة {runner_up['order_share_pct']:.1f}٪ "
            f"({runner_up['orders_count']} طلبًا؛ متوسط {runner_up['avg_active_day_orders']:.1f} طلب/يوم نشط)."
        )
        if leader["peak_daypart_label_ar"] and runner_up["peak_daypart_label_ar"]:
            summary_insights.append(
                f"فترة الذروة لدى {leader['partner_name']} هي «{leader['peak_daypart_label_ar']}»، "
                f"ولدى {runner_up['partner_name']} هي «{runner_up['peak_daypart_label_ar']}» بتوقيت اليمن."
            )

    if excluded_unmapped_orders > 0:
        exclusion_note = (
            f"تم استبعاد {excluded_unmapped_orders} طلبًا مرتبطًا بقنوات غير نشطة أو غير مربوطة بهذا الفرع "
            "لضمان تطابق إجمالي التحليل مع القنوات النشطة المعروضة."
        )
        if comparison_reason:
            comparison_reason = f"{comparison_reason} {exclusion_note}"
        else:
            summary_insights.append(exclusion_note)

    return {
        "branch_id": branch_id,
        "branch_code": branch_code,
        "branch_name": branch_name,
        "timezone": "Asia/Aden",
        "operating_hours_source": "OBSERVED_ORDERS",
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "history_days": span_days,
        "horizon_days": horizon_days,
        "baseline_model": BASELINE_MODEL_SEASONAL_NAIVE_7,
        "data_mode": data_mode,
        "is_training_overlay": is_training_overlay,
        "total_eligible_orders": in_window_orders,
        "data_freshness_at": _format_utc_iso(branch_latest_utc),
        "generated_at": ts,
        "dayparts": dayparts_payload,
        "channel_comparison": {
            "comparison_available": comparison_available,
            "comparison_insufficient_reason": comparison_reason,
            "total_eligible_orders": in_window_orders,
            "active_partners_count": len(channels),
            "summary_insights_ar": summary_insights,
            "channels": channel_rows_payload,
        },
    }
