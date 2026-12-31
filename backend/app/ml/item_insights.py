"""Shared WS4 pipeline for a single scoped restaurant dataset (`IE-DF-001/005/006`).

Additive, backward-compatible extension over Ashraf's `WS-4B` core engine:
- Preserves `SeasonalNaive(7)` as the mandatory benchmark (`evaluation.py`).
- Never uses `MAPE` (uses strictly `MAE` and `WAPE` via `compute_forecast_metrics`).
- Never replaces `evaluation.py`, `forecasting.py`, or `menu_intelligence.py` with hardcoded values.
- Emits explicit `INSUFFICIENT_DATA` state & reason whenever out-of-sample history is insufficient.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import math
from typing import Any, Mapping, Optional, Sequence

from backend.app.ml.calendar_regression import CALENDAR_RIDGE_MODEL, calendar_effects
from backend.app.ml.contracts import (
    DailyDemandSeries,
    MetricSummary,
    ModelComparisonReport,
    TenantAnalyticsDataset,
)
from backend.app.ml.evaluation import (
    EXPANDING_ROLLING_ORIGIN_FOLDS,
    compute_forecast_metrics,
    evaluate_expanding_rolling_origin,
)
from backend.app.ml.features import (
    build_branch_daily_series,
    build_branch_item_daily_series,
    slice_series_by_date,
)
from backend.app.ml.forecasting import (
    BASELINE_MODEL_SEASONAL_NAIVE_7,
    forecast_all_series_baseline,
    forecast_series_baseline,
)
from backend.app.ml.menu_intelligence import analyze_menu_intelligence
from backend.app.ml.promo_recommender import generate_promo_recommendations

BASELINE_MODEL_NAME: str = BASELINE_MODEL_SEASONAL_NAIVE_7
MIN_RECENT_WINDOW_DAYS: int = 7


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
    if metrics.wape <= 0.45 and metrics.evaluated_points >= 30:
        return "MEDIUM"
    return "LOW"


def _evaluate_per_item_out_of_sample(
    series_list: Sequence[DailyDemandSeries],
    *,
    winning_model: str,
    baseline_model: str = BASELINE_MODEL_NAME,
) -> dict[str, tuple[Optional[MetricSummary], Optional[MetricSummary]]]:
    """Computes strictly out-of-sample 3-fold `MAE`/`WAPE` per item without touching `evaluation.py`."""
    results: dict[str, tuple[Optional[MetricSummary], Optional[MetricSummary]]] = {}
    if not series_list:
        return results

    first_series = series_list[0]
    if first_series.history_span_days < 180:
        for s in series_list:
            if s.menu_item_id is not None:
                results[s.menu_item_id] = (None, None)
        return results

    window_start = first_series.points[0].local_date
    for s in series_list:
        if s.menu_item_id is None:
            continue
        win_actuals: list[float] = []
        win_preds: list[float] = []
        base_actuals: list[float] = []
        base_preds: list[float] = []

        for _fold_id, train_end_day, test_start_day, test_end_day in EXPANDING_ROLLING_ORIGIN_FOLDS:
            train_end_date = window_start + timedelta(days=train_end_day - 1)
            test_start_date = window_start + timedelta(days=test_start_day - 1)
            test_end_date = window_start + timedelta(days=test_end_day - 1)
            horizon_days = test_end_day - test_start_day + 1

            train_s = slice_series_by_date(s, start_date=window_start, end_date=train_end_date)
            test_s = slice_series_by_date(s, start_date=test_start_date, end_date=test_end_date)
            actual_by_date = {pt.local_date: float(pt.value) for pt in test_s.points}

            fc_base = forecast_series_baseline(
                train_s,
                model_name=baseline_model,
                horizon_days=horizon_days,
                min_history_days=14,
                min_active_days=1,
            )
            fc_win = (
                fc_base
                if winning_model == baseline_model
                else forecast_series_baseline(
                    train_s,
                    model_name=winning_model,
                    horizon_days=horizon_days,
                    min_history_days=14,
                    min_active_days=1,
                )
            )
            if fc_base.status != "OK" or fc_win.status != "OK":
                continue

            for fpt in fc_base.points:
                if fpt.forecast_date in actual_by_date:
                    base_actuals.append(actual_by_date[fpt.forecast_date])
                    base_preds.append(float(fpt.predicted_value))
            for fpt in fc_win.points:
                if fpt.forecast_date in actual_by_date:
                    win_actuals.append(actual_by_date[fpt.forecast_date])
                    win_preds.append(float(fpt.predicted_value))

        win_summary = (
            compute_forecast_metrics(win_actuals, win_preds) if win_actuals else None
        )
        base_summary = (
            compute_forecast_metrics(base_actuals, base_preds) if base_actuals else None
        )
        results[s.menu_item_id] = (win_summary, base_summary)
    return results


def _compute_data_freshness(dataset: TenantAnalyticsDataset) -> tuple[Optional[str], dict[str, str]]:
    """Returns branch-level latest order UTC timestamp and per-item latest UTC timestamp."""
    branch_latest: Optional[datetime] = None
    item_latest: dict[str, datetime] = {}
    for order in dataset.orders:
        if order.status == "CANCELLED":
            continue
        placed = order.placed_at_utc
        if branch_latest is None or placed > branch_latest:
            branch_latest = placed
        for line in order.items:
            if line.menu_item_id is None:
                continue
            prev = item_latest.get(line.menu_item_id)
            if prev is None or placed > prev:
                item_latest[line.menu_item_id] = placed
    return _format_utc_iso(branch_latest), {
        mid: ts for mid, dt in item_latest.items() if (ts := _format_utc_iso(dt)) is not None
    }


def _beats_baseline_flag(
    *,
    winning_model: str,
    baseline_model: str,
    win_metrics: Optional[MetricSummary],
    base_metrics: Optional[MetricSummary],
) -> Optional[bool]:
    if (
        win_metrics is None
        or base_metrics is None
        or win_metrics.evaluated_points <= 0
        or win_metrics.total_actual <= 0.0
        or base_metrics.evaluated_points <= 0
        or base_metrics.total_actual <= 0.0
    ):
        return None
    if winning_model == baseline_model:
        return False
    return bool(win_metrics.wape < base_metrics.wape and win_metrics.mae < base_metrics.mae)


def forecast_branch_orders(dataset: TenantAnalyticsDataset) -> Optional[dict[str, Any]]:
    """
    Forecasts next week's daily orders with the method that was most accurate on this branch.
    """
    series = build_branch_daily_series(dataset)
    return forecast_daily_orders(series[0], tenant_name=dataset.tenant_name) if len(series) == 1 else None


def forecast_daily_orders(branch: DailyDemandSeries, *, tenant_name: str = "") -> Optional[dict[str, Any]]:
    """
    The same forecast from a series of daily counts.

    The range around each day covers about 80% of the errors that method made on days it had not seen.
    Returns `None` when 180 days with enough recent activity are not available.
    """
    if (
        branch.history_span_days < 180
        or sum(p.value > 0 for p in branch.points[:90]) < 14
        or not any(p.value for p in branch.points[-MIN_RECENT_WINDOW_DAYS:])
    ):
        return None
    report = evaluate_expanding_rolling_origin(
        (branch,), tenant_name=tenant_name, include_calendar_model=True
    )
    model = report.winner_model
    start = branch.points[0].local_date
    backtest: list[dict[str, Any]] = []
    errors: list[float] = []
    for _, train_end, test_start, test_end in EXPANDING_ROLLING_ORIGIN_FOLDS:
        past = slice_series_by_date(branch, end_date=start + timedelta(days=train_end - 1))
        predicted = forecast_series_baseline(
            past, model_name=model, horizon_days=test_end - test_start + 1
        ).points
        actual = branch.points[test_start - 1:test_end]
        for a, p in zip(actual, predicted, strict=True):
            errors.append(abs(a.value - p.predicted_value))
            backtest.append(
                {"date": a.local_date.isoformat(), "actual": a.value, "predicted": round(p.predicted_value)}
            )
    margin = sorted(errors)[math.ceil(0.8 * len(errors)) - 1]
    metrics, baseline = report.overall_metrics[model], report.overall_metrics[BASELINE_MODEL_NAME]
    return {
        "model": model,
        "is_machine_learning": model == CALENDAR_RIDGE_MODEL,
        "wape": round(metrics.wape, 4),
        "baseline_model": BASELINE_MODEL_NAME,
        "baseline_wape": round(baseline.wape, 4),
        "evaluated_days": metrics.evaluated_points,
        "days": [
            {
                "date": p.forecast_date.isoformat(),
                "expected": round(p.predicted_value),
                "low": max(0, round(p.predicted_value - margin)),
                "high": round(p.predicted_value + margin),
            }
            for p in forecast_series_baseline(branch, model_name=model).points
        ],
        "backtest": backtest,
        "effects": [
            {"code": code, "change": round(change, 4)} for code, change in calendar_effects(branch.points)
        ] if model == CALENDAR_RIDGE_MODEL else [],
    }


def summarize_branch_insights(
    dataset: TenantAnalyticsDataset,
    *,
    training_archive_end: Optional[date] = None,
    latest_live_local_date: Optional[date] = None,
) -> dict[str, Any]:
    """Runs WS-4B pipeline and returns both branch-level evaluation summary and per-item insights."""
    series = build_branch_item_daily_series(dataset)
    branch_freshness, item_freshness_map = _compute_data_freshness(dataset)
    series_by_item_id = {s.menu_item_id: s for s in series if s.menu_item_id is not None}

    stale_training_archive = bool(
        training_archive_end is not None
        and dataset.end_local_date > training_archive_end
        and (latest_live_local_date is None or latest_live_local_date <= training_archive_end)
    )
    stale_training_reason = (
        f"انتهت نافذة السجل التاريخي الاصطناعي في {training_archive_end.isoformat()} ولا توجد طلبات "
        "تشغيلية حية حديثة بعدها؛ يمتنع النموذج عن إصدار توقع غير موثوق أو صفري مضلل حتى تتوفر "
        "بيانات تشغيلية حديثة."
        if stale_training_archive and training_archive_end is not None
        else None
    )
    branch_recent_7_total = sum(
        sum(p.value for p in s.points[-MIN_RECENT_WINDOW_DAYS:]) for s in series
    )
    branch_stale_zero_tail = bool(series and branch_recent_7_total == 0)

    comparison_report: Optional[ModelComparisonReport] = None
    model = BASELINE_MODEL_NAME
    can_run_rolling = bool(
        series
        and not stale_training_archive
        and not branch_stale_zero_tail
        and series[0].history_span_days >= 180
        and any(sum(p.value > 0 for p in s.points[:90]) >= 14 for s in series)
    )
    if can_run_rolling:
        comparison_report = evaluate_expanding_rolling_origin(
            series, tenant_name=dataset.tenant_name, include_calendar_model=True
        )
        model = comparison_report.winner_model

    forecasts = forecast_all_series_baseline(series, model_name=model)
    report = analyze_menu_intelligence(dataset, branch_item_forecasts=forecasts)
    promos = generate_promo_recommendations(report, branch_item_forecasts=forecasts)
    cards = {c.menu_item_id: c for c in report.item_cards}
    recommendations = {p.target_menu_item_id: p for p in promos.recommendations}

    per_item_eval: Mapping[str, tuple[Optional[MetricSummary], Optional[MetricSummary]]] = (
        _evaluate_per_item_out_of_sample(
            series, winning_model=model, baseline_model=BASELINE_MODEL_NAME
        )
        if can_run_rolling
        else {}
    )

    branch_win_metrics = (
        comparison_report.overall_metrics.get(model) if comparison_report is not None else None
    )
    branch_base_metrics = (
        comparison_report.overall_metrics.get(BASELINE_MODEL_NAME)
        if comparison_report is not None
        else None
    )
    branch_has_eval = (
        not stale_training_archive
        and not branch_stale_zero_tail
        and branch_win_metrics is not None
        and branch_win_metrics.evaluated_points > 0
        and branch_win_metrics.total_actual > 0.0
    )
    branch_confidence = _classify_confidence(branch_win_metrics) if branch_has_eval else "INSUFFICIENT_DATA"
    branch_insuff_reason: Optional[str] = None
    if not branch_has_eval:
        if stale_training_archive and stale_training_reason is not None:
            branch_insuff_reason = stale_training_reason
        elif branch_stale_zero_tail:
            branch_insuff_reason = (
                f"لا توجد طلبات مؤهلة خلال آخر {MIN_RECENT_WINDOW_DAYS} أيام في نافذة التحليل؛ "
                "يمتنع النموذج عن إصدار توقع صفري مضلل حتى تتوفر مبيعات حديثة."
            )
        elif not series:
            branch_insuff_reason = "لا توجد سلاسل طلبات أصناف نشطة كافية لتقييم التوقعات."
        elif series[0].history_span_days < 180:
            branch_insuff_reason = (
                "يتطلب التقييم خارج العينة 180 يومًا على الأقل من السجل؛ يُعتمد خط الأساس "
                f"{BASELINE_MODEL_NAME} احتياطيًا."
            )
        else:
            branch_insuff_reason = (
                "لا توجد عينة نشطة كافية (14 يوم بيع في نافذة التدريب الأولى) لتقييم دقة النموذج "
                f"خارج العينة؛ يُستخدم خط الأساس {BASELINE_MODEL_NAME} مع وسم نقص البيانات."
            )

    branch_eval_summary: dict[str, Any] = {
        "status": "OK" if branch_has_eval else "INSUFFICIENT_DATA",
        "winning_model": model,
        "baseline_model": BASELINE_MODEL_NAME,
        "mae": round(branch_win_metrics.mae, 4) if branch_has_eval and branch_win_metrics else None,
        "wape": round(branch_win_metrics.wape, 4) if branch_has_eval and branch_win_metrics else None,
        "baseline_mae": (
            round(branch_base_metrics.mae, 4)
            if branch_has_eval and branch_base_metrics
            else None
        ),
        "baseline_wape": (
            round(branch_base_metrics.wape, 4)
            if branch_has_eval and branch_base_metrics
            else None
        ),
        "beats_baseline": _beats_baseline_flag(
            winning_model=model,
            baseline_model=BASELINE_MODEL_NAME,
            win_metrics=branch_win_metrics,
            base_metrics=branch_base_metrics,
        ),
        "evaluated_points": branch_win_metrics.evaluated_points if branch_win_metrics else 0,
        "confidence_level": branch_confidence,
        "insufficient_data_reason": branch_insuff_reason,
        "data_freshness_at": branch_freshness,
        "rationale": (
            comparison_report.winner_rationale
            if comparison_report is not None
            else branch_insuff_reason
        ),
    }

    items: list[dict[str, Any]] = []
    for f in forecasts:
        if f.menu_item_id is None:
            continue
        card = cards[f.menu_item_id]
        rec = recommendations.get(f.menu_item_id)
        item_series = series_by_item_id.get(f.menu_item_id)
        item_recent_7 = (
            sum(p.value for p in item_series.points[-MIN_RECENT_WINDOW_DAYS:])
            if item_series is not None
            else 0
        )
        raw_daily = [round(p.predicted_value, 1) for p in f.points]
        item_stale_zero = bool(item_recent_7 == 0 and (not raw_daily or all(v == 0.0 for v in raw_daily)))
        abstain_item = stale_training_archive or item_stale_zero or f.status == "INSUFFICIENT_DATA"

        item_win, item_base = per_item_eval.get(f.menu_item_id, (None, None))
        item_eval_ok = (
            not abstain_item
            and item_win is not None
            and item_win.evaluated_points > 0
            and item_win.total_actual > 0.0
        )
        item_confidence = _classify_confidence(item_win) if item_eval_ok else "INSUFFICIENT_DATA"
        item_insuff_reason: Optional[str] = None
        if stale_training_archive and stale_training_reason is not None:
            item_insuff_reason = stale_training_reason
        elif item_stale_zero:
            item_insuff_reason = (
                f"لا توجد مبيعات مؤهلة لهذا الصنف خلال آخر {MIN_RECENT_WINDOW_DAYS} أيام؛ "
                "يمتنع النموذج عن إصدار توقع صفري مضلل."
            )
        elif f.status == "INSUFFICIENT_DATA":
            item_insuff_reason = (
                f.insufficient_data_reason
                or "لا تتوفر أيام بيع نشطة كافية لتوليد توقع موثوق لهذا الصنف."
            )
        elif not item_eval_ok:
            item_insuff_reason = (
                "العينة التاريخية خارج العينة غير كافية لحساب MAE/WAPE لهذا الصنف."
            )

        items.append(
            {
                # Existing backward-compatible keys
                "name": f.canonical_name_ar,
                "sku": f.internal_sku,
                "model": model,
                "category": card.quadrant,
                "daily": [] if abstain_item else raw_daily,
                "sold": card.total_quantity_sold,
                "recent": card.recent_30d_quantity,
                "prior": card.prior_30d_quantity,
                "advice": rec.reason_ar if rec is not None else "",
                "action": rec.action_type if rec is not None else "",
                # Additive IE-DF-001/005/006 evaluation fields (never MAPE)
                "winning_model": model,
                "baseline_model": BASELINE_MODEL_NAME,
                "mae": round(item_win.mae, 4) if item_eval_ok and item_win else None,
                "wape": round(item_win.wape, 4) if item_eval_ok and item_win else None,
                "beats_baseline": (
                    _beats_baseline_flag(
                        winning_model=model,
                        baseline_model=BASELINE_MODEL_NAME,
                        win_metrics=item_win,
                        base_metrics=item_base,
                    )
                    if item_eval_ok
                    else None
                ),
                "data_freshness_at": item_freshness_map.get(f.menu_item_id, branch_freshness),
                "confidence_level": item_confidence,
                "insufficient_data_reason": item_insuff_reason,
            }
        )

    return {
        "data_freshness_at": branch_freshness,
        "evaluation": branch_eval_summary,
        "orders_forecast": None if stale_training_archive else forecast_branch_orders(dataset),
        "items": items,
    }


def summarize_items(dataset: TenantAnalyticsDataset) -> list[dict[str, Any]]:
    """Backward-compatible helper returning per-item insights enriched with `MAE`/`WAPE` metadata."""
    return summarize_branch_insights(dataset)["items"]
