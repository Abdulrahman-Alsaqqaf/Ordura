"""Shared WS4 pipeline for a single scoped restaurant dataset."""
from backend.app.ml.contracts import TenantAnalyticsDataset
from backend.app.ml.forecasting import forecast_all_series_baseline
from backend.app.ml.features import build_branch_item_daily_series
from backend.app.ml.evaluation import evaluate_expanding_rolling_origin
from backend.app.ml.menu_intelligence import analyze_menu_intelligence
from backend.app.ml.promo_recommender import generate_promo_recommendations


def summarize_items(dataset: TenantAnalyticsDataset) -> list[dict]:
    series = build_branch_item_daily_series(dataset)
    model = "SeasonalNaive(7)"
    if any(sum(p.value > 0 for p in s.points[:90]) >= 14 for s in series):
        model = evaluate_expanding_rolling_origin(series, tenant_name=dataset.tenant_name).winner_model
    forecasts = forecast_all_series_baseline(series, model_name=model)
    report = analyze_menu_intelligence(dataset, branch_item_forecasts=forecasts)
    promos = generate_promo_recommendations(report, branch_item_forecasts=forecasts)
    cards = {c.menu_item_id: c for c in report.item_cards}
    recommendations = {p.target_menu_item_id: p for p in promos.recommendations}

    return [{
        "name": f.canonical_name_ar, "sku": f.internal_sku, "model": model, "category": cards[f.menu_item_id].quadrant,
        "daily": [round(p.predicted_value, 1) for p in f.points],
        "sold": cards[f.menu_item_id].total_quantity_sold,
        "recent": cards[f.menu_item_id].recent_30d_quantity,
        "prior": cards[f.menu_item_id].prior_30d_quantity,
        "advice": recommendations[f.menu_item_id].reason_ar if f.menu_item_id in recommendations else "",
        "action": recommendations[f.menu_item_id].action_type if f.menu_item_id in recommendations else "",
    } for f in forecasts]
