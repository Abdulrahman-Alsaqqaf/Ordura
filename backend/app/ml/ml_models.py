"""
Isolated Optional ML Challenger Models (`WS-4B`, `DEC-03` Lazy Imports Only).

Implements strictly single-tenant tabular forecasting challengers:
- `HistGradientBoostingRegressor`
- `RandomForestRegressor`

Design & Guardrails:
- ZERO top-level imports of `numpy`, `pandas`, or `scikit-learn` (lazy imports inside
  functions with an actionable `ImportError` referencing `requirements-ml.txt`).
- Proper categorical One-Hot Encoding for `branch_id`, `menu_item_id`, and `day_of_week`
  (NEVER raw arbitrary integer IDs).
- Strictly past-only features (`t < target_date`) with recursive multi-step roll-forward
  using ONLY prior observed training data + model's own predictions (ZERO future leakage).
- Predictions clamped strictly to `>= 0.0`.
- Zero bare `assert` statements.
"""

from __future__ import annotations

from datetime import date, timedelta
import math
from typing import Any, Mapping, Sequence

from backend.app.ml.contracts import (
    DailyDemandSeries,
    FeatureRow,
    ForecastDayPoint,
    SeriesForecast,
)
from backend.app.ml.features import (
    build_supervised_feature_rows,
    extract_past_only_feature_row,
    is_yemen_weekend,
)
from backend.app.ml.forecasting import (
    DEFAULT_HORIZON_DAYS,
    DEFAULT_MIN_ACTIVE_DAYS,
    DEFAULT_MIN_HISTORY_DAYS,
)

ML_MODEL_HGBR: str = "HistGradientBoostingRegressor"
ML_MODEL_RF: str = "RandomForestRegressor"
OPTIONAL_ML_MODELS: tuple[str, ...] = (ML_MODEL_HGBR, ML_MODEL_RF)

DEFAULT_ML_RANDOM_STATE: int = 20261225


def _lazy_import_ml_stack() -> tuple[Any, Any, Any]:
    """Lazily imports `numpy` and `scikit-learn` ensemble regressors on demand."""
    try:
        import numpy as np
        from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
    except ImportError as exc:
        raise ImportError(
            "Optional ML challenger dependencies (`numpy`, `scikit-learn`) are not installed "
            "in this Python environment. Install isolated ML dependencies via "
            "`pip install -r requirements-ml.txt` (DEC-03) or run Pure Core baselines without `--include-ml`."
        ) from exc
    return np, HistGradientBoostingRegressor, RandomForestRegressor


def _encode_feature_vector(
    row: FeatureRow,
    *,
    history_by_date: Mapping[date, float],
    branch_vocab: Sequence[str],
    item_vocab: Sequence[str],
) -> list[float]:
    """
    Converts a strictly past-only `FeatureRow` into a deterministic numeric vector with
    explicit One-Hot Encoding for `day_of_week`, `branch_id`, and `menu_item_id`.
    """
    # Strictly past-only 4-week same-weekday average (t-7, t-14, t-21, t-28)
    lag_21 = float(history_by_date.get(row.target_date - timedelta(days=21), row.lag_14))
    same_weekday_mean_4w = (row.lag_7 + row.lag_14 + lag_21 + row.lag_28) / 4.0
    trend_delta_7_vs_28 = row.rolling_mean_7 - row.rolling_mean_28

    # Cyclical month encoding + strictly past-only numerical features
    month_angle = 2.0 * math.pi * (row.month - 1) / 12.0
    vec: list[float] = [
        float(row.is_yemen_weekend),
        math.sin(month_angle),
        math.cos(month_angle),
        float(row.day_of_month),
        row.lag_1,
        row.lag_7,
        row.lag_14,
        row.lag_28,
        same_weekday_mean_4w,
        row.rolling_mean_7,
        row.rolling_mean_28,
        row.rolling_std_7,
        trend_delta_7_vs_28,
    ]

    # Proper One-Hot Encoding for day_of_week (0..6)
    for wd in range(7):
        vec.append(1.0 if row.day_of_week == wd else 0.0)

    # Proper One-Hot Encoding for branch_id (sorted training vocabulary)
    for bid in branch_vocab:
        vec.append(1.0 if row.branch_id == bid else 0.0)

    # Proper One-Hot Encoding for menu_item_id (only when series include items)
    for mid in item_vocab:
        vec.append(1.0 if row.menu_item_id == mid else 0.0)

    return vec


def _build_training_matrix(
    series_list: Sequence[DailyDemandSeries],
    *,
    min_warmup_days: int = 28,
) -> tuple[list[list[float]], list[float], tuple[str, ...], tuple[str, ...]]:
    """Assembles strictly single-tenant `(X, y, branch_vocab, item_vocab)` with zero leakage."""
    tenant_ids = {s.tenant_id for s in series_list}
    if len(tenant_ids) > 1:
        raise ValueError(
            f"Multi-tenant mixing forbidden in ML training: {sorted(tenant_ids)}"
        )

    branch_vocab = tuple(sorted({s.branch_id for s in series_list}))
    item_vocab = tuple(sorted({s.menu_item_id for s in series_list if s.menu_item_id is not None}))

    # Pre-index per-series history strictly up to each row's date
    series_by_key = {s.series_key: s for s in series_list}
    supervised_rows = build_supervised_feature_rows(series_list, min_warmup_days=min_warmup_days)

    x_rows: list[list[float]] = []
    y_vals: list[float] = []

    # Cache per-series observed lookup map (only dates `< target_date` are ever read)
    full_obs_by_key: dict[str, dict[date, float]] = {
        sk: {pt.local_date: float(pt.value) for pt in s.points}
        for sk, s in series_by_key.items()
    }

    for row in supervised_rows:
        if row.target_value is None:
            continue
        # Pass strictly past-only subset check via target_date - 21 inside `_encode_feature_vector`
        hist = full_obs_by_key[row.series_key]
        x_rows.append(
            _encode_feature_vector(
                row,
                history_by_date=hist,
                branch_vocab=branch_vocab,
                item_vocab=item_vocab,
            )
        )
        y_vals.append(float(row.target_value))

    return x_rows, y_vals, branch_vocab, item_vocab


def _instantiate_regressor(model_name: str, *, random_state: int) -> Any:
    _, HGBR, RF = _lazy_import_ml_stack()

    if model_name == ML_MODEL_HGBR:
        return HGBR(
            loss="poisson",
            max_iter=150,
            max_depth=5,
            learning_rate=0.05,
            min_samples_leaf=10,
            l2_regularization=1.0,
            random_state=random_state,
        )
    if model_name == ML_MODEL_RF:
        return RF(
            n_estimators=120,
            max_depth=10,
            min_samples_leaf=4,
            random_state=random_state,
            n_jobs=1,
        )
    raise ValueError(
        f"Unsupported ML challenger model_name: {model_name!r}. "
        f"Expected one of {OPTIONAL_ML_MODELS}."
    )


def fit_and_forecast_ml_challenger(
    series_list: Sequence[DailyDemandSeries],
    *,
    model_name: str = ML_MODEL_HGBR,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    min_warmup_days: int = 28,
    min_history_days: int = DEFAULT_MIN_HISTORY_DAYS,
    min_active_days: int = DEFAULT_MIN_ACTIVE_DAYS,
    random_state: int = DEFAULT_ML_RANDOM_STATE,
) -> tuple[SeriesForecast, ...]:
    """
    Trains an isolated, strictly single-tenant ML challenger (`HistGradientBoostingRegressor`
    or `RandomForestRegressor`) on past-only features and produces recursive multi-step
    forecasts clamped strictly to `>= 0.0`.
    """
    if isinstance(horizon_days, bool) or not isinstance(horizon_days, int) or horizon_days < 1 or horizon_days > 30:
        raise ValueError(f"horizon_days must be in 1..30, got {horizon_days!r}.")
    if not series_list:
        return ()

    tenant_ids = {s.tenant_id for s in series_list}
    if len(tenant_ids) > 1:
        raise ValueError(
            f"Multi-tenant mixing forbidden in fit_and_forecast_ml_challenger: {sorted(tenant_ids)}"
        )

    np, _, _ = _lazy_import_ml_stack()

    eligible_series = [
        s
        for s in series_list
        if s.history_span_days >= max(min_history_days, min_warmup_days + 1)
        and s.active_demand_days >= min_active_days
    ]

    trained_model: Any | None = None
    branch_vocab: tuple[str, ...] = ()
    item_vocab: tuple[str, ...] = ()

    if eligible_series:
        x_rows, y_vals, branch_vocab, item_vocab = _build_training_matrix(
            eligible_series, min_warmup_days=min_warmup_days
        )
        if x_rows:
            x_arr = np.asarray(x_rows, dtype=np.float64)
            y_arr = np.asarray(y_vals, dtype=np.float64)
            trained_model = _instantiate_regressor(model_name, random_state=random_state)
            trained_model.fit(x_arr, y_arr)

    forecasts_out: list[SeriesForecast] = []
    for series in series_list:
        span_days = series.history_span_days
        active_days = series.active_demand_days
        min_req_span = max(min_history_days, min_warmup_days + 1)

        if span_days < min_req_span or active_days < min_active_days or trained_model is None:
            reason = (
                f"History span ({span_days}d) < required ({min_req_span}d) for ML warmup."
                if span_days < min_req_span
                else f"Active demand days ({active_days}d) < minimum threshold ({min_active_days}d)."
            )
            forecasts_out.append(
                SeriesForecast(
                    series_key=series.series_key,
                    granularity=series.granularity,
                    tenant_id=series.tenant_id,
                    branch_id=series.branch_id,
                    branch_code=series.branch_code,
                    menu_item_id=series.menu_item_id,
                    internal_sku=series.internal_sku,
                    canonical_name_ar=series.canonical_name_ar,
                    model_name=model_name,
                    horizon_days=horizon_days,
                    status="INSUFFICIENT_DATA",
                    insufficient_data_reason=reason,
                    history_span_days=span_days,
                    active_demand_days=active_days,
                    forecast_total=None,
                    forecast_daily_avg=None,
                    points=(),
                )
            )
            continue

        # Recursive multi-step forecast using ONLY observed training dates + prior predictions
        rolling_history: dict[date, float] = {
            pt.local_date: float(pt.value) for pt in series.points
        }
        last_obs_date = series.points[-1].local_date

        day_points: list[ForecastDayPoint] = []
        raw_preds: list[float] = []
        for step in range(1, horizon_days + 1):
            f_date = last_obs_date + timedelta(days=step)
            feat_row = extract_past_only_feature_row(
                series_key=series.series_key,
                tenant_id=series.tenant_id,
                branch_id=series.branch_id,
                menu_item_id=series.menu_item_id,
                target_date=f_date,
                history_by_date=rolling_history,
                target_value=None,
            )
            vec = _encode_feature_vector(
                feat_row,
                history_by_date=rolling_history,
                branch_vocab=branch_vocab,
                item_vocab=item_vocab,
            )
            pred_raw = float(trained_model.predict(np.asarray([vec], dtype=np.float64))[0])
            pred_clamped = max(0.0, pred_raw)
            rolling_history[f_date] = pred_clamped
            raw_preds.append(pred_clamped)
            day_points.append(
                ForecastDayPoint(
                    forecast_date=f_date,
                    predicted_value=round(pred_clamped, 4),
                    day_of_week=f_date.weekday(),
                    is_yemen_weekend=is_yemen_weekend(f_date),
                )
            )

        total_pred = sum(raw_preds)
        forecasts_out.append(
            SeriesForecast(
                series_key=series.series_key,
                granularity=series.granularity,
                tenant_id=series.tenant_id,
                branch_id=series.branch_id,
                branch_code=series.branch_code,
                menu_item_id=series.menu_item_id,
                internal_sku=series.internal_sku,
                canonical_name_ar=series.canonical_name_ar,
                model_name=model_name,
                horizon_days=horizon_days,
                status="OK",
                insufficient_data_reason=None,
                history_span_days=span_days,
                active_demand_days=active_days,
                forecast_total=round(total_pred, 4),
                forecast_daily_avg=round(total_pred / float(horizon_days), 4),
                points=tuple(day_points),
            )
        )

    return tuple(forecasts_out)


__all__ = [
    "DEFAULT_ML_RANDOM_STATE",
    "ML_MODEL_HGBR",
    "ML_MODEL_RF",
    "OPTIONAL_ML_MODELS",
    "fit_and_forecast_ml_challenger",
]
