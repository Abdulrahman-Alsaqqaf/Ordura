"""Print a Markdown comparison of forecasting models on the simulated Sana'a archive.

Usage: python -m scripts.report_sanaa_forecast_accuracy
Needs `requirements-ml.txt` for the two scikit-learn models. Uses the first 180 days and the three
expanding folds of `evaluation.py`; every score comes from 30-day windows the model had not seen.
"""

from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
import json
import os
from pathlib import Path

# One process per restaurant already fills the processor. With several threads in each as well, scikit-learn
# takes many minutes instead of seconds. This must be set before numpy is imported.
for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_name, "1")

from backend.app.ml.contracts import DailyDemandSeries, DailySeriesPoint
from backend.app.ml.evaluation import evaluate_expanding_rolling_origin

ROOT = Path(__file__).resolve().parents[1]
DAYS = 180


def series(branch: dict, start: date, name: str, values: list[int], item: str | None) -> DailyDemandSeries:
    return DailyDemandSeries(
        series_key=name, granularity="BRANCH_ITEM_DAILY_QUANTITY" if item else "BRANCH_DAILY_ORDERS",
        tenant_id=branch["tenantId"], branch_id=branch["slug"], branch_code=branch["slug"], menu_item_id=item,
        internal_sku=item, canonical_name_ar=item, target_metric="item_quantity" if item else "order_count",
        points=tuple(DailySeriesPoint(start + timedelta(days=i), v, v, v, 0) for i, v in enumerate(values)))


def evaluate(args: tuple[dict, date]) -> list[dict[str, float]]:
    branch, start = args
    items: dict[int, list[int]] = {}
    for day in range(DAYS):
        for token in branch["baskets"][day].split(",")[:branch["history"][day]]:
            for pos in range(6, len(token), 2):
                items.setdefault(int(token[pos]), [0] * DAYS)[day] += int(token[pos + 1])
    groups = (
        [series(branch, start, "orders", branch["history"][:DAYS], None)],
        [series(branch, start, f"item-{i}", values, f"item-{i}") for i, values in sorted(items.items())],
    )
    return [
        {model: metrics.wape for model, metrics in evaluate_expanding_rolling_origin(
            group, tenant_name=branch["slug"], include_ml=True, include_calendar_model=True,
        ).overall_metrics.items()}
        for group in groups
    ]


def main() -> None:
    data = json.loads((ROOT / "backend/app/data/sanaa_operations.json").read_text("utf8"))
    catalog = json.loads((ROOT / "frontend/src/features/forecasting/sanaa_demo_catalog.json").read_text("utf8"))
    names = {entry["slug"]: entry["name"] for entry in catalog}
    start = date.fromisoformat(data["startDate"])
    with ProcessPoolExecutor() as pool:
        results = list(pool.map(evaluate, [(branch, start) for branch in data["branches"]]))
    for index, title in enumerate(("Daily orders per branch", "Daily quantity per item")):
        models = list(results[0][index])
        print(f"\n### {title} (WAPE, lower is better)\n")
        print("| Restaurant | " + " | ".join(models) + " |")
        print("| --- |" + " ---: |" * len(models))
        for branch, result in zip(data["branches"], results):
            best = min(result[index].values())
            cells = [f"**{v:.1%}**" if v == best else f"{v:.1%}" for v in result[index].values()]
            print(f"| {names[branch['slug']]} | " + " | ".join(cells) + " |")
        means = [sum(r[index][m] for r in results) / len(results) for m in models]
        print("| Average | " + " | ".join(f"{v:.1%}" for v in means) + " |")


if __name__ == "__main__":
    main()
