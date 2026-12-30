"""
Pure Standard-Library Demand Forecasting Baselines (`WS-4B`).

Implements:
- Mandatory `SeasonalNaive(7)` baseline (weekly seasonality benchmark for Yemeni Thu/Fri peaks)
- `MovingAverage(7)` short-horizon baseline
- `MovingAverage(28)` medium-horizon baseline
It also dispatches `YemenCalendarRidge`, the learned model in `calendar_regression.py`.

Features:
- Supports `horizon_days` in `1..30` (default `7`) for both branch-level and branch x item series.
- Explicit `INSUFFICIENT_DATA` handling whenever a series has fewer than `min_history_days`
  (default `14` calendar days) or fewer than `min_active_days` (default `14` non-zero demand days).
- 100% Python standard library ONLY and zero bare `assert` statements.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Sequence

from backend.app.ml.calendar_regression import CALENDAR_RIDGE_MODEL, MIN_TRAINING_DAYS, predict_calendar_ridge
from backend.app.ml.contracts import (
    DailyDemandSeries,
    ForecastDayPoint,
    SeriesForecast,
)
from backend.app.ml.features import is_yemen_weekend

BASELINE_MODEL_SEASONAL_NAIVE_7: str = "SeasonalNaive(7)"
BASELINE_MODEL_MOVING_AVG_7: str = "MovingAverage(7)"
BASELINE_MODEL_MOVING_AVG_28: str = "MovingAverage(28)"

PURE_BASELINE_MODELS: tuple[str, ...] = (
    BASELINE_MODEL_SEASONAL_NAIVE_7,
    BASELINE_MODEL_MOVING_AVG_7,
    BASELINE_MODEL_MOVING_AVG_28,
)

DEFAULT_HORIZON_DAYS: int = 7
DEFAULT_MIN_HISTORY_DAYS: int = 14
DEFAULT_MIN_ACTIVE_DAYS: int = 14


def _validate_horizon(horizon_days: int) -> int:
    if isinstance(horizon_days, bool) or not isinstance(horizon_days, int) or horizon_days < 1 or horizon_days > 30:
        raise ValueError(f"horizon_days must be an integer in 1..30, got {horizon_days!r}.")
    return horizon_days


def _predict_baseline_values(values: Sequence[int], *, model_name: str, horizon_days: int) -> list[float]:
    if not values:
        raise ValueError("Cannot compute baseline forecast on an empty history.")

    if model_name == BASELINE_MODEL_SEASONAL_NAIVE_7:
        if len(values) < 7:
            raise ValueError("SeasonalNaive(7) requires at least 7 history days.")
        last_7 = values[-7:]
        return [max(0.0, float(last_7[step % 7])) for step in range(horizon_days)]

    if model_name == BASELINE_MODEL_MOVING_AVG_7:
        win = values[-7:] if len(values) >= 7 else values
        avg = max(0.0, sum(win) / float(len(win)))
        return [avg for _ in range(horizon_days)]

    if model_name == BASELINE_MODEL_MOVING_AVG_28:
        win = values[-28:] if len(values) >= 28 else values
        avg = max(0.0, sum(win) / float(len(win)))
        return [avg for _ in range(horizon_days)]

    raise ValueError(
        f"Unsupported baseline model_name: {model_name!r}. "
        f"Expected one of {PURE_BASELINE_MODELS}."
    )


def forecast_series_baseline(
    series: DailyDemandSeries,
    *,
    model_name: str = BASELINE_MODEL_SEASONAL_NAIVE_7,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    min_history_days: int = DEFAULT_MIN_HISTORY_DAYS,
    min_active_days: int = DEFAULT_MIN_ACTIVE_DAYS,
) -> SeriesForecast:
    """
    Produces a deterministic horizon forecast for a single `DailyDemandSeries` using a pure
    Python baseline model, emitting explicit `INSUFFICIENT_DATA` when history is too sparse.
    """
    h = _validate_horizon(horizon_days)
    if model_name == CALENDAR_RIDGE_MODEL:
        min_history_days = max(min_history_days, MIN_TRAINING_DAYS)
    span_days = series.history_span_days
    active_days = series.active_demand_days

    if span_days < min_history_days:
        return SeriesForecast(
            series_key=series.series_key,
            granularity=series.granularity,
            tenant_id=series.tenant_id,
            branch_id=series.branch_id,
            branch_code=series.branch_code,
            menu_item_id=series.menu_item_id,
            internal_sku=series.internal_sku,
            canonical_name_ar=series.canonical_name_ar,
            model_name=model_name,
            horizon_days=h,
            status="INSUFFICIENT_DATA",
            insufficient_data_reason=(
                f"History span ({span_days} days) is below minimum threshold ({min_history_days} days)."
            ),
            history_span_days=span_days,
            active_demand_days=active_days,
            forecast_total=None,
            forecast_daily_avg=None,
            points=(),
        )

    if active_days < min_active_days:
        return SeriesForecast(
            series_key=series.series_key,
            granularity=series.granularity,
            tenant_id=series.tenant_id,
            branch_id=series.branch_id,
            branch_code=series.branch_code,
            menu_item_id=series.menu_item_id,
            internal_sku=series.internal_sku,
            canonical_name_ar=series.canonical_name_ar,
            model_name=model_name,
            horizon_days=h,
            status="INSUFFICIENT_DATA",
            insufficient_data_reason=(
                f"Active demand days ({active_days} non-zero days) is below minimum threshold "
                f"({min_active_days} days)."
            ),
            history_span_days=span_days,
            active_demand_days=active_days,
            forecast_total=None,
            forecast_daily_avg=None,
            points=(),
        )

    values = [p.value for p in series.points]
    last_date = series.points[-1].local_date
    preds = (
        predict_calendar_ridge(series.points, horizon_days=h)
        if model_name == CALENDAR_RIDGE_MODEL
        else _predict_baseline_values(values, model_name=model_name, horizon_days=h)
    )

    forecast_points = tuple(
        ForecastDayPoint(
            forecast_date=last_date + timedelta(days=idx + 1),
            predicted_value=round(pred_val, 4),
            day_of_week=(last_date + timedelta(days=idx + 1)).weekday(),
            is_yemen_weekend=is_yemen_weekend(last_date + timedelta(days=idx + 1)),
        )
        for idx, pred_val in enumerate(preds)
    )
    total_pred = sum(preds)
    return SeriesForecast(
        series_key=series.series_key,
        granularity=series.granularity,
        tenant_id=series.tenant_id,
        branch_id=series.branch_id,
        branch_code=series.branch_code,
        menu_item_id=series.menu_item_id,
        internal_sku=series.internal_sku,
        canonical_name_ar=series.canonical_name_ar,
        model_name=model_name,
        horizon_days=h,
        status="OK",
        insufficient_data_reason=None,
        history_span_days=span_days,
        active_demand_days=active_days,
        forecast_total=round(total_pred, 4),
        forecast_daily_avg=round(total_pred / float(h), 4),
        points=forecast_points,
    )


def forecast_all_series_baseline(
    series_list: Sequence[DailyDemandSeries],
    *,
    model_name: str = BASELINE_MODEL_SEASONAL_NAIVE_7,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    min_history_days: int = DEFAULT_MIN_HISTORY_DAYS,
    min_active_days: int = DEFAULT_MIN_ACTIVE_DAYS,
) -> tuple[SeriesForecast, ...]:
    """Forecasts all series belonging strictly to a single tenant using a pure baseline."""
    tenant_ids = {s.tenant_id for s in series_list}
    if len(tenant_ids) > 1:
        raise ValueError(
            f"Multi-tenant mixing forbidden in forecast_all_series_baseline: {sorted(tenant_ids)}"
        )
    return tuple(
        forecast_series_baseline(
            series,
            model_name=model_name,
            horizon_days=horizon_days,
            min_history_days=min_history_days,
            min_active_days=min_active_days,
        )
        for series in series_list
    )


__all__ = [
    "BASELINE_MODEL_MOVING_AVG_28",
    "BASELINE_MODEL_MOVING_AVG_7",
    "BASELINE_MODEL_SEASONAL_NAIVE_7",
    "DEFAULT_HORIZON_DAYS",
    "DEFAULT_MIN_ACTIVE_DAYS",
    "DEFAULT_MIN_HISTORY_DAYS",
    "PURE_BASELINE_MODELS",
    "forecast_all_series_baseline",
    "forecast_series_baseline",
]
