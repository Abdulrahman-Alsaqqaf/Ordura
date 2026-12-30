"""
Expanding Rolling-Origin Evaluation Engine (`WS-4B`, `PROJECT_ROADMAP.md` Protocol).

Validation Folds (180-day history):
- Fold 1: Train days `1..90`  -> Test days `91..120`  (30-day out-of-sample test)
- Fold 2: Train days `1..120` -> Test days `121..150` (30-day out-of-sample test)
- Fold 3: Train days `1..150` -> Test days `151..180` (30-day out-of-sample test)

Metrics (NEVER MAPE due to true zero-demand days):
- `MAE`  (Mean Absolute Error)
- `RMSE` (Root Mean Squared Error)
- `WAPE` (Weighted Absolute Percentage Error = sum(|y - y_hat|) / sum(|y|))

Winner Selection Discipline:
- `SeasonalNaive(7)` is the mandatory benchmark.
- An optional ML challenger (`HistGradientBoostingRegressor` / `RandomForestRegressor`) is
  recommended over `SeasonalNaive(7)` ONLY IF it achieves measurable improvement (`>= 1%`
  relative gain in both `WAPE` and `MAE` overall AND beats `SeasonalNaive(7)` on at least
  2 of the 3 folds).

Strict Guardrails:
- 100% Python standard library ONLY (ML challengers are invoked lazily ONLY when `include_ml=True`).
- Strictly single-tenant evaluation (zero cross-tenant mixing).
- Zero bare `assert` statements.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
import math
from typing import Mapping, Sequence

from backend.app.ml.calendar_regression import CALENDAR_RIDGE_MODEL
from backend.app.ml.contracts import (
    DailyDemandSeries,
    FoldEvaluationResult,
    MetricSummary,
    ModelComparisonReport,
    SeriesForecast,
)
from backend.app.ml.features import slice_series_by_date
from backend.app.ml.forecasting import (
    BASELINE_MODEL_MOVING_AVG_7,
    BASELINE_MODEL_MOVING_AVG_28,
    BASELINE_MODEL_SEASONAL_NAIVE_7,
    PURE_BASELINE_MODELS,
    forecast_all_series_baseline,
)

# Exact 1-indexed inclusive (train_end_day, test_start_day, test_end_day) expanding folds
EXPANDING_ROLLING_ORIGIN_FOLDS: tuple[tuple[int, int, int, int], ...] = (
    (1, 90, 91, 120),
    (2, 120, 121, 150),
    (3, 150, 151, 180),
)

MIN_RELATIVE_IMPROVEMENT_OVER_BASELINE: float = 0.01  # >= 1% gain in both WAPE & MAE


def compute_forecast_metrics(
    actuals: Sequence[float],
    predictions: Sequence[float],
) -> MetricSummary:
    """Computes `MAE`, `RMSE`, and `WAPE` (strictly avoiding `MAPE` on zero-demand days)."""
    if len(actuals) != len(predictions):
        raise ValueError(
            f"Length mismatch between actuals ({len(actuals)}) and predictions ({len(predictions)})."
        )
    n = len(actuals)
    if n == 0:
        return MetricSummary(
            mae=0.0,
            rmse=0.0,
            wape=0.0,
            total_actual=0.0,
            total_predicted=0.0,
            evaluated_points=0,
        )

    abs_err_sum = 0.0
    sq_err_sum = 0.0
    actual_sum = 0.0
    pred_sum = 0.0

    for y, y_hat in zip(actuals, predictions):
        err = abs(y - y_hat)
        abs_err_sum += err
        sq_err_sum += (y - y_hat) ** 2
        actual_sum += abs(y)
        pred_sum += y_hat

    mae = abs_err_sum / float(n)
    rmse = math.sqrt(sq_err_sum / float(n))
    wape = (abs_err_sum / actual_sum) if actual_sum > 0.0 else 0.0

    return MetricSummary(
        mae=round(mae, 6),
        rmse=round(rmse, 6),
        wape=round(wape, 6),
        total_actual=round(actual_sum, 4),
        total_predicted=round(pred_sum, 4),
        evaluated_points=n,
    )


def _select_winner_model(
    *,
    overall_metrics: Mapping[str, MetricSummary],
    folds: Sequence[FoldEvaluationResult],
    baseline_model: str,
    ml_model_names: frozenset[str],
) -> tuple[str, bool, str]:
    """
    Applies the explicit champion/challenger decision rule:
    An ML challenger beats `SeasonalNaive(7)` ONLY with measurable improvement (`>= 1%`
    relative reduction in both `WAPE` and `MAE` overall) AND wins on `>= 2/3` folds.
    """
    base_overall = overall_metrics[baseline_model]
    if base_overall.evaluated_points == 0 or base_overall.total_actual == 0:
        return (
            baseline_model,
            False,
            "The evaluation window has no observed positive demand on the common sample. "
            f"WAPE cannot establish an improvement; retaining {baseline_model} as the fallback.",
        )

    required_fold_wins = max(1, math.ceil(2 * len(folds) / 3))

    def _beats_baseline(model_name: str) -> tuple[bool, float, float, int]:
        cand = overall_metrics[model_name]
        wape_gain = (
            (base_overall.wape - cand.wape) / base_overall.wape
            if base_overall.wape > 0.0
            else 0.0
        )
        mae_gain = (
            (base_overall.mae - cand.mae) / base_overall.mae
            if base_overall.mae > 0.0
            else 0.0
        )
        fold_wins = 0
        for f in folds:
            bm = f.model_metrics[baseline_model]
            cm = f.model_metrics[model_name]
            if (
                bm.evaluated_points > 0
                and bm.total_actual > 0
                and cm.evaluated_points == bm.evaluated_points
                and cm.wape < bm.wape
                and cm.mae < bm.mae
            ):
                fold_wins += 1
        qualifies = (
            cand.evaluated_points == base_overall.evaluated_points
            and wape_gain >= MIN_RELATIVE_IMPROVEMENT_OVER_BASELINE
            and mae_gain >= MIN_RELATIVE_IMPROVEMENT_OVER_BASELINE
            and fold_wins >= required_fold_wins
        )
        return qualifies, wape_gain, mae_gain, fold_wins

    # Rank all models by (WAPE, MAE, RMSE) ascending
    ranked = sorted(
        overall_metrics.keys(),
        key=lambda m: (
            overall_metrics[m].wape,
            overall_metrics[m].mae,
            overall_metrics[m].rmse,
        ),
    )
    if ranked[0] == baseline_model:
        return (
            baseline_model,
            False,
            f"{baseline_model} achieved the lowest overall WAPE ({base_overall.wape:.4f}) "
            f"and MAE ({base_overall.mae:.4f}); kept as production champion.",
        )

    for model_name in ranked:
        if model_name == baseline_model:
            break
        qualifies, wape_gain, mae_gain, fold_wins = _beats_baseline(model_name)
        if qualifies:
            return (
                model_name,
                model_name in ml_model_names,
                f"{model_name} outperformed {baseline_model} with {wape_gain * 100:.2f}% relative WAPE "
                f"reduction and {mae_gain * 100:.2f}% relative MAE reduction across {fold_wins}/{len(folds)} folds.",
            )

    return (
        baseline_model,
        False,
        f"No challenger achieved at least 1% overall WAPE and MAE improvement and "
        f"{required_fold_wins}/{len(folds)} fold wins over {baseline_model}; retaining the baseline.",
    )


def evaluate_expanding_rolling_origin(
    series_list: Sequence[DailyDemandSeries],
    *,
    tenant_name: str,
    include_ml: bool = False,
    include_calendar_model: bool = False,
    archetype_by_sku: Mapping[str, str] | None = None,
    min_active_days_for_eval: int = 1,
) -> ModelComparisonReport:
    """
    Runs strict Expanding Rolling-Origin cross-validation across all 3 folds (`1–90 -> 91–120`,
    `1–120 -> 121–150`, `1–150 -> 151–180`) for a single tenant's series at one granularity.

    NOTE: `archetype_by_sku` is used EXCLUSIVELY for post-hoc metric grouping by archetype
    and is NEVER passed into any forecasting or ML model.
    """
    if not series_list:
        raise ValueError("series_list cannot be empty for Expanding Rolling-Origin evaluation.")

    tenant_ids = {s.tenant_id for s in series_list}
    if len(tenant_ids) != 1:
        raise ValueError(
            f"Multi-tenant mixing forbidden in evaluation: got tenant_ids={sorted(tenant_ids)}"
        )
    tenant_id = next(iter(tenant_ids))

    granularities = {s.granularity for s in series_list}
    if len(granularities) != 1:
        raise ValueError(f"Mixed granularities forbidden in evaluation: {sorted(granularities)}")
    granularity = next(iter(granularities))

    first_series = series_list[0]
    total_days = first_series.history_span_days
    if total_days < 180:
        raise ValueError(
            f"Expanding Rolling-Origin 3-fold protocol requires >= 180 calendar days, got {total_days}."
        )
    window_start = first_series.points[0].local_date
    for s in series_list:
        if s.history_span_days != total_days or s.points[0].local_date != window_start:
            raise ValueError(
                f"All series in an evaluation batch must share identical calendar alignment; "
                f"mismatch on {s.series_key}."
            )

    baseline_models: tuple[str, ...] = (
        BASELINE_MODEL_SEASONAL_NAIVE_7,
        BASELINE_MODEL_MOVING_AVG_7,
        BASELINE_MODEL_MOVING_AVG_28,
        *((CALENDAR_RIDGE_MODEL,) if include_calendar_model else ()),
    )
    ml_models: tuple[str, ...] = ()
    ml_runner = None
    if include_ml:
        from backend.app.ml.ml_models import (
            OPTIONAL_ML_MODELS,
            fit_and_forecast_ml_challenger,
        )

        ml_models = OPTIONAL_ML_MODELS
        ml_runner = fit_and_forecast_ml_challenger

    all_models = (*baseline_models, *ml_models)

    overall_actuals: dict[str, list[float]] = {m: [] for m in all_models}
    overall_preds: dict[str, list[float]] = {m: [] for m in all_models}
    branch_actuals: dict[str, dict[str, list[float]]] = defaultdict(lambda: {m: [] for m in all_models})
    branch_preds: dict[str, dict[str, list[float]]] = defaultdict(lambda: {m: [] for m in all_models})
    arch_actuals: dict[str, dict[str, list[float]]] = defaultdict(lambda: {m: [] for m in all_models})
    arch_preds: dict[str, dict[str, list[float]]] = defaultdict(lambda: {m: [] for m in all_models})

    fold_results: list[FoldEvaluationResult] = []

    for fold_id, train_end_day, test_start_day, test_end_day in EXPANDING_ROLLING_ORIGIN_FOLDS:
        train_start_date = window_start
        train_end_date = window_start + timedelta(days=train_end_day - 1)
        test_start_date = window_start + timedelta(days=test_start_day - 1)
        test_end_date = window_start + timedelta(days=test_end_day - 1)
        horizon_days = test_end_day - test_start_day + 1

        # Strictly slice training history <= train_end_date (ZERO test data visible to models)
        train_series = tuple(
            slice_series_by_date(s, start_date=train_start_date, end_date=train_end_date)
            for s in series_list
        )
        test_series_by_key = {
            s.series_key: slice_series_by_date(s, start_date=test_start_date, end_date=test_end_date)
            for s in series_list
        }

        fold_forecasts_by_model: dict[str, tuple[SeriesForecast, ...]] = {}
        for m_name in baseline_models:
            fold_forecasts_by_model[m_name] = forecast_all_series_baseline(
                train_series,
                model_name=m_name,
                horizon_days=horizon_days,
                min_history_days=14,
                min_active_days=min_active_days_for_eval,
            )

        if include_ml and ml_runner is not None:
            for m_name in ml_models:
                fold_forecasts_by_model[m_name] = ml_runner(
                    train_series,
                    model_name=m_name,
                    horizon_days=horizon_days,
                    min_warmup_days=28,
                    min_history_days=14,
                    min_active_days=min_active_days_for_eval,
                )

        # Evaluate ONLY on common OK series across all compared models for apples-to-apples fairness
        ok_keys_per_model = [
            {fc.series_key for fc in fcs if fc.status == "OK"}
            for fcs in fold_forecasts_by_model.values()
        ]
        common_ok_keys = set.intersection(*ok_keys_per_model) if ok_keys_per_model else set()

        fold_model_metrics: dict[str, MetricSummary] = {}
        for m_name in all_models:
            f_actuals: list[float] = []
            f_preds: list[float] = []
            for fc in fold_forecasts_by_model[m_name]:
                if fc.series_key not in common_ok_keys:
                    continue
                test_s = test_series_by_key[fc.series_key]
                actual_by_date = {pt.local_date: float(pt.value) for pt in test_s.points}
                for fpt in fc.points:
                    if fpt.forecast_date not in actual_by_date:
                        raise RuntimeError(
                            f"Forecast date {fpt.forecast_date} missing from test fold {fold_id}."
                        )
                    y_true = actual_by_date[fpt.forecast_date]
                    y_pred = float(fpt.predicted_value)
                    f_actuals.append(y_true)
                    f_preds.append(y_pred)
                    overall_actuals[m_name].append(y_true)
                    overall_preds[m_name].append(y_pred)
                    branch_actuals[fc.branch_code][m_name].append(y_true)
                    branch_preds[fc.branch_code][m_name].append(y_pred)
                    if archetype_by_sku is not None and fc.internal_sku is not None:
                        arch = archetype_by_sku.get(fc.internal_sku, "unclassified")
                        arch_actuals[arch][m_name].append(y_true)
                        arch_preds[arch][m_name].append(y_pred)
            fold_model_metrics[m_name] = compute_forecast_metrics(f_actuals, f_preds)

        fold_results.append(
            FoldEvaluationResult(
                fold_id=fold_id,
                train_start_day=1,
                train_end_day=train_end_day,
                test_start_day=test_start_day,
                test_end_day=test_end_day,
                train_start_date=train_start_date,
                train_end_date=train_end_date,
                test_start_date=test_start_date,
                test_end_date=test_end_date,
                model_metrics=fold_model_metrics,
            )
        )

    overall_metrics = {
        m_name: compute_forecast_metrics(overall_actuals[m_name], overall_preds[m_name])
        for m_name in all_models
    }
    per_branch_metrics = {
        b_code: {
            m_name: compute_forecast_metrics(
                branch_actuals[b_code][m_name], branch_preds[b_code][m_name]
            )
            for m_name in all_models
        }
        for b_code in sorted(branch_actuals.keys())
    }
    per_archetype_metrics: dict[str, dict[str, MetricSummary]] | None = None
    if archetype_by_sku is not None and arch_actuals:
        per_archetype_metrics = {
            arch: {
                m_name: compute_forecast_metrics(
                    arch_actuals[arch][m_name], arch_preds[arch][m_name]
                )
                for m_name in all_models
            }
            for arch in sorted(arch_actuals.keys())
        }

    winner_model, ml_recommended, rationale = _select_winner_model(
        overall_metrics=overall_metrics,
        folds=fold_results,
        baseline_model=BASELINE_MODEL_SEASONAL_NAIVE_7,
        ml_model_names=frozenset((*ml_models, CALENDAR_RIDGE_MODEL)),
    )

    return ModelComparisonReport(
        tenant_id=tenant_id,
        tenant_name=tenant_name,
        granularity=granularity,
        models_evaluated=all_models,
        baseline_model=BASELINE_MODEL_SEASONAL_NAIVE_7,
        folds=tuple(fold_results),
        overall_metrics=overall_metrics,
        per_branch_metrics=per_branch_metrics,
        per_archetype_metrics=per_archetype_metrics,
        winner_model=winner_model,
        ml_recommended_over_baseline=ml_recommended,
        winner_rationale=rationale,
    )


__all__ = [
    "EXPANDING_ROLLING_ORIGIN_FOLDS",
    "MIN_RELATIVE_IMPROVEMENT_OVER_BASELINE",
    "compute_forecast_metrics",
    "evaluate_expanding_rolling_origin",
]
