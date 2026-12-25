"""
CLI Orchestrator & Automated Verification Runner for ORDURA Core AI Engine (`WS-4B`).

Usage:
    # Zero-dependency Pure Core run (Python stdlib only):
    python scripts/run_ai_pipeline.py --data-dir scratch/synthetic_rev006_180d --output-dir scratch/ai_outputs --horizon 7

    # Full ML Challenger Comparison (requires isolated `requirements-ml.txt` / Anaconda):
    python scripts/run_ai_pipeline.py --data-dir scratch/synthetic_rev006_180d --output-dir scratch/ai_outputs --horizon 7 --include-ml

Responsibilities:
1. Executes each tenant strictly independently via `CsvDataLoader` + runs an automated
   cross-tenant isolation self-check proving zero shared IDs/items/leakage.
2. Enforces runtime purity self-check: when `--include-ml` is NOT set, verifies that
   `numpy`, `pandas`, and `sklearn` were NEVER imported into `sys.modules`.
3. Runs `Expanding Rolling-Origin` 3-fold evaluation at BOTH `BRANCH_DAILY_ORDERS` and
   `BRANCH_ITEM_DAILY_QUANTITY` granularities, plus horizon forecasts (`horizon_days`).
4. Runs `Menu Intelligence v1` and `Rules-First v1` Promotional Recommendations per tenant,
   plus an explicit sparse-data `INSUFFICIENT_DATA` abstention guard verification.
5. Reads `ground_truth_manifest.json` ONLY post-hoc (NEVER fed to any model) to compute
   Menu Intelligence archetype & co-occurrence detection accuracy.
6. Exports clean UTF-8 LF JSON artifacts into `--output-dir` (`scratch/ai_outputs/`, gitignored).
"""

from __future__ import annotations

import argparse
from datetime import date, timedelta
import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.ml.contracts import (  # noqa: E402
    DailyDemandSeries,
    DailySeriesPoint,
    MenuItemIntelligenceCard,
)
from backend.app.ml.data_loader import CsvDataLoader  # noqa: E402
from backend.app.ml.evaluation import evaluate_expanding_rolling_origin  # noqa: E402
from backend.app.ml.features import (  # noqa: E402
    build_branch_daily_series,
    build_branch_item_daily_series,
)
from backend.app.ml.forecasting import (  # noqa: E402
    BASELINE_MODEL_SEASONAL_NAIVE_7,
    forecast_all_series_baseline,
    forecast_series_baseline,
)
from backend.app.ml.menu_intelligence import analyze_menu_intelligence  # noqa: E402
from backend.app.ml.promo_recommender import (  # noqa: E402
    evaluate_single_item_recommendation,
    generate_promo_recommendations,
)

DEFAULT_DATA_DIR = Path("scratch/synthetic_rev006_180d")
DEFAULT_OUTPUT_DIR = Path("scratch/ai_outputs")

# Map synthetic ground-truth archetype names to Menu Intelligence v1 tag names (POST-HOC audit only)
_GROUND_TRUTH_ARCHETYPE_TO_EXPECTED_TAG: dict[str, str] = {
    "best_seller": "BEST_SELLER",
    "growing": "GROWING",
    "declining": "DECLINING",
    "periodic": "PERIODIC_WEEKEND",
    "low_demand": "LOW_DEMAND",
    "high_value_low_freq": "HIGH_VALUE_LOW_FREQ",
}


def _write_json_lf(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def _run_abstention_guard_self_check(tenant_id: str, branch_id: str, branch_code: str) -> dict[str, Any]:
    """
    Verifies hard `INSUFFICIENT_DATA` abstention behavior on a synthetic sparse 6-day / 4-unit
    series and item card across both Forecasting and Rules-First v1 Promo Recommender.
    """
    base_day = date(2026, 12, 19)
    sparse_pts = tuple(
        DailySeriesPoint(
            local_date=base_day + timedelta(days=i),
            value=(1 if i in {0, 2, 4, 5} else 0),
            order_count=(1 if i in {0, 2, 4, 5} else 0),
            item_quantity=(1 if i in {0, 2, 4, 5} else 0),
            sales_value_yer=(2500 if i in {0, 2, 4, 5} else 0),
        )
        for i in range(6)
    )
    sparse_series = DailyDemandSeries(
        series_key=f"{tenant_id}::{branch_id}::sparse-test-item",
        granularity="BRANCH_ITEM_DAILY_QUANTITY",
        tenant_id=tenant_id,
        branch_id=branch_id,
        branch_code=branch_code,
        menu_item_id="00000000-0000-4000-8000-000000009999",
        internal_sku="TEST-NEW-001",
        canonical_name_ar="صنف تجريبي جديد (بيانات غير كافية)",
        target_metric="item_quantity",
        points=sparse_pts,
    )
    sparse_fc = forecast_series_baseline(sparse_series, horizon_days=7)
    if sparse_fc.status != "INSUFFICIENT_DATA":
        raise RuntimeError(
            f"Forecasting abstention check failed: expected INSUFFICIENT_DATA, got {sparse_fc.status}"
        )

    sparse_card = MenuItemIntelligenceCard(
        tenant_id=tenant_id,
        branch_id=branch_id,
        branch_code=branch_code,
        menu_item_id="00000000-0000-4000-8000-000000009999",
        internal_sku="TEST-NEW-001",
        canonical_name_ar="صنف تجريبي جديد (بيانات غير كافية)",
        canonical_name_en="New Trial Item (Insufficient Data)",
        category="أصناف موسمية جديدة",
        reference_unit_price_yer=2500,
        total_quantity_sold=4,
        total_sales_value_yer=10000,
        avg_daily_demand=0.6667,
        order_frequency=0.01,
        active_selling_days=4,
        total_calendar_days=6,
        first_60d_quantity=4,
        prior_60d_quantity=0,
        recent_60d_quantity=4,
        recent_60d_vs_prior_60d_change_pct=None,
        recent_60d_vs_first_60d_change_pct=None,
        prior_30d_quantity=0,
        recent_30d_quantity=4,
        momentum_30d_change_pct=None,
        forecasted_7d_demand=None,
        demand_variability_cv=0.7071,
        weekend_lift_ratio=1.0,
        peak_day_of_week=4,
        peak_day_name_ar="الجمعة",
        cancellation_rate=0.0,
        data_sufficient=False,
        tags=("INSUFFICIENT_DATA",),
        quadrant="INSUFFICIENT_DATA",
    )
    sparse_rec = evaluate_single_item_recommendation(
        sparse_card,
        forecast_status=sparse_fc.status,
    )
    if sparse_rec.action_type != "INSUFFICIENT_DATA" or sparse_rec.priority_score != 0.0:
        raise RuntimeError(
            f"Promo abstention check failed: expected INSUFFICIENT_DATA / 0.0, got "
            f"{sparse_rec.action_type} / {sparse_rec.priority_score}"
        )
    return {
        "passed": True,
        "sparse_forecast": sparse_fc.to_dict(),
        "sparse_recommendation": sparse_rec.to_dict(),
    }


def _evaluate_post_hoc_ground_truth(
    *,
    manifest_path: Path,
    menu_reports_by_tenant: dict[str, Any],
) -> dict[str, Any] | None:
    """
    Post-hoc evaluation ONLY (reads `ground_truth_manifest.json` AFTER all models finish)
    to score Menu Intelligence v1 archetype classification & co-occurrence pair recall.
    """
    if not manifest_path.is_file():
        return None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    # 1. Archetype tag accuracy across all 20 injected canonical items
    cards_by_sku: dict[str, dict[str, Any]] = {}
    for rep in menu_reports_by_tenant.values():
        for card in rep["item_cards"]:
            cards_by_sku[card["internal_sku"]] = card

    item_checks: list[dict[str, Any]] = []
    matched_count = 0
    for gt in manifest.get("item_archetypes", []):
        sku = gt["internal_sku"]
        arch = gt["archetype"]
        expected_tag = _GROUND_TRUTH_ARCHETYPE_TO_EXPECTED_TAG[arch]
        card = cards_by_sku.get(sku)
        detected_tags = list(card["tags"]) if card else []
        matched = expected_tag in detected_tags
        if matched:
            matched_count += 1
        item_checks.append(
            {
                "internal_sku": sku,
                "canonical_name_ar": gt["canonical_name_ar"],
                "injected_archetype": arch,
                "expected_tag": expected_tag,
                "detected_tags": detected_tags,
                "quadrant": card["quadrant"] if card else None,
                "matched": matched,
            }
        )

    total_gt_items = len(item_checks)
    archetype_recall = (matched_count / float(total_gt_items)) if total_gt_items > 0 else 0.0

    # 2. Co-occurrence pair recall
    detected_pairs_by_tenant: dict[str, dict[tuple[str, str], dict[str, Any]]] = {}
    for tid, rep in menu_reports_by_tenant.items():
        detected_pairs_by_tenant[tid] = {
            (p["anchor_sku"], p["companion_sku"]): p for p in rep["co_occurrence_pairs"]
        }

    pair_checks: list[dict[str, Any]] = []
    pairs_matched = 0
    for gt_pair in manifest.get("co_occurrence_pairs", []):
        tid = gt_pair["tenant_id"]
        key = (gt_pair["anchor_sku"], gt_pair["companion_sku"])
        found = detected_pairs_by_tenant.get(tid, {}).get(key)
        is_found = found is not None
        if is_found:
            pairs_matched += 1
        pair_checks.append(
            {
                "pair_id": gt_pair["pair_id"],
                "anchor_sku": gt_pair["anchor_sku"],
                "companion_sku": gt_pair["companion_sku"],
                "detected": is_found,
                "detected_lift": found["lift"] if found else None,
                "detected_confidence": found["confidence"] if found else None,
            }
        )

    total_gt_pairs = len(pair_checks)
    pair_recall = (pairs_matched / float(total_gt_pairs)) if total_gt_pairs > 0 else 0.0

    return {
        "note": "Post-hoc audit ONLY; ground_truth_manifest.json was NEVER provided to any model.",
        "archetype_matched": matched_count,
        "archetype_total": total_gt_items,
        "archetype_recall": round(archetype_recall, 4),
        "item_checks": item_checks,
        "co_occurrence_matched": pairs_matched,
        "co_occurrence_total": total_gt_pairs,
        "co_occurrence_recall": round(pair_recall, 4),
        "pair_checks": pair_checks,
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run ORDURA WS-4B Core AI Pipeline (Forecasting, Menu Intelligence v1, Rules-First v1)."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=f"Input REV_006 CSV dataset directory (default: {DEFAULT_DATA_DIR.as_posix()}).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Output directory for verified JSON reports (default: {DEFAULT_OUTPUT_DIR.as_posix()}).",
    )
    parser.add_argument(
        "--horizon",
        type=int,
        default=7,
        help="Forecast horizon in days (7..30, default: 7).",
    )
    parser.add_argument(
        "--include-ml",
        action="store_true",
        help="Include optional ML challengers (HistGradientBoostingRegressor & RandomForestRegressor).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    if args.horizon < 7 or args.horizon > 30:
        raise ValueError(f"--horizon must be in 7..30, got {args.horizon}.")

    loader = CsvDataLoader(args.data_dir)
    tenant_ids = loader.list_tenant_ids()
    if not tenant_ids:
        raise RuntimeError(f"No active tenants found in {args.data_dir}.")

    # Load archetype map ONLY for post-hoc evaluation grouping (never passed to models)
    manifest_path = args.data_dir / "ground_truth_manifest.json"
    post_hoc_arch_by_sku: dict[str, str] | None = None
    if manifest_path.is_file():
        gt_raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        post_hoc_arch_by_sku = {
            row["internal_sku"]: row["archetype"] for row in gt_raw.get("item_archetypes", [])
        }

    # Cross-tenant isolation trackers
    seen_branch_ids_by_tenant: dict[str, set[str]] = {}
    seen_item_ids_by_tenant: dict[str, set[str]] = {}
    seen_order_ids_by_tenant: dict[str, set[str]] = {}

    tenant_outputs: dict[str, dict[str, Any]] = {}
    menu_reports_json: dict[str, dict[str, Any]] = {}

    for tid in tenant_ids:
        dataset = loader.load_tenant_dataset(tid)
        seen_branch_ids_by_tenant[tid] = set(dataset.branches.keys())
        seen_item_ids_by_tenant[tid] = set(dataset.menu_items.keys())
        seen_order_ids_by_tenant[tid] = {o.order_id for o in dataset.orders}

        # Verify BRANCH_SUPERVISOR single-branch scoping & cross-tenant rejection
        first_branch = sorted(dataset.branches.values(), key=lambda b: b.code)[0]
        scoped_ds = loader.load_tenant_dataset(tid, branch_ids=[first_branch.branch_id])
        if set(scoped_ds.branches.keys()) != {first_branch.branch_id}:
            raise RuntimeError("BRANCH_SUPERVISOR branch_ids filter verification failed.")

        # 1. Build strictly tenant-scoped daily series
        branch_order_series = build_branch_daily_series(dataset, target_metric="order_count")
        branch_qty_series = build_branch_daily_series(dataset, target_metric="item_quantity")
        branch_item_series = build_branch_item_daily_series(dataset)

        # 2. Expanding Rolling-Origin 3-Fold Evaluation (Branch-level & Branch x Item)
        eval_branch_orders = evaluate_expanding_rolling_origin(
            branch_order_series,
            tenant_name=dataset.tenant_name,
            include_ml=args.include_ml,
        )
        eval_branch_items = evaluate_expanding_rolling_origin(
            branch_item_series,
            tenant_name=dataset.tenant_name,
            include_ml=args.include_ml,
            archetype_by_sku=post_hoc_arch_by_sku,
        )

        # 3. Generate production horizon forecasts using champion model per granularity
        if args.include_ml and eval_branch_orders.ml_recommended_over_baseline:
            from backend.app.ml.ml_models import fit_and_forecast_ml_challenger

            branch_order_forecasts = fit_and_forecast_ml_challenger(
                branch_order_series,
                model_name=eval_branch_orders.winner_model,
                horizon_days=args.horizon,
            )
        else:
            branch_order_forecasts = forecast_all_series_baseline(
                branch_order_series,
                model_name=eval_branch_orders.winner_model,
                horizon_days=args.horizon,
            )

        branch_qty_forecasts = forecast_all_series_baseline(
            branch_qty_series,
            model_name=BASELINE_MODEL_SEASONAL_NAIVE_7,
            horizon_days=args.horizon,
        )

        if args.include_ml and eval_branch_items.ml_recommended_over_baseline:
            from backend.app.ml.ml_models import fit_and_forecast_ml_challenger

            branch_item_forecasts = fit_and_forecast_ml_challenger(
                branch_item_series,
                model_name=eval_branch_items.winner_model,
                horizon_days=args.horizon,
            )
        else:
            branch_item_forecasts = forecast_all_series_baseline(
                branch_item_series,
                model_name=eval_branch_items.winner_model,
                horizon_days=args.horizon,
            )

        # 4. Menu Intelligence v1 (Pure Core)
        menu_report = analyze_menu_intelligence(
            dataset,
            branch_item_forecasts=branch_item_forecasts,
        )
        menu_report_dict = menu_report.to_dict()
        menu_reports_json[tid] = menu_report_dict

        # 5. Smart Promotional Recommendations (`Rules-First v1`, Pure Core)
        promo_report = generate_promo_recommendations(
            menu_report,
            branch_item_forecasts=branch_item_forecasts,
        )
        promo_report_dict = promo_report.to_dict()

        tenant_payload = {
            "tenant_summary": dataset.to_summary_dict(),
            "evaluation": {
                "branch_daily_orders": eval_branch_orders.to_dict(),
                "branch_item_daily_quantity": eval_branch_items.to_dict(),
            },
            "forecasts": {
                "horizon_days": args.horizon,
                "branch_daily_orders": [f.to_dict() for f in branch_order_forecasts],
                "branch_daily_quantity": [f.to_dict() for f in branch_qty_forecasts],
                "branch_item_daily_quantity": [f.to_dict() for f in branch_item_forecasts],
            },
            "menu_intelligence": menu_report_dict,
            "promo_recommendations": promo_report_dict,
        }
        tenant_outputs[tid] = tenant_payload

        slug = dataset.tenant_slug
        _write_json_lf(args.output_dir / f"{slug}_forecast_evaluation.json", tenant_payload["evaluation"])
        _write_json_lf(args.output_dir / f"{slug}_forecasts_{args.horizon}d.json", tenant_payload["forecasts"])
        _write_json_lf(args.output_dir / f"{slug}_menu_intelligence.json", menu_report_dict)
        _write_json_lf(args.output_dir / f"{slug}_promo_recommendations.json", promo_report_dict)

    # =========================================================================
    # Cross-Tenant Isolation Self-Check (Zero Shared IDs + Cross-Branch Rejection)
    # =========================================================================
    t_list = list(tenant_ids)
    for i in range(len(t_list)):
        for j in range(i + 1, len(t_list)):
            ta, tb = t_list[i], t_list[j]
            if seen_branch_ids_by_tenant[ta] & seen_branch_ids_by_tenant[tb]:
                raise RuntimeError(f"Cross-tenant branch leakage between {ta} and {tb}.")
            if seen_item_ids_by_tenant[ta] & seen_item_ids_by_tenant[tb]:
                raise RuntimeError(f"Cross-tenant menu_item leakage between {ta} and {tb}.")
            if seen_order_ids_by_tenant[ta] & seen_order_ids_by_tenant[tb]:
                raise RuntimeError(f"Cross-tenant order leakage between {ta} and {tb}.")
            # Verify CsvDataLoader rejects cross-tenant branch_ids filter fail-closed
            other_branch_id = next(iter(seen_branch_ids_by_tenant[tb]))
            rejected_cross_branch = False
            try:
                loader.load_tenant_dataset(ta, branch_ids=[other_branch_id])
            except ValueError:
                rejected_cross_branch = True
            if not rejected_cross_branch:
                raise RuntimeError("CsvDataLoader failed to reject cross-tenant branch_ids filter.")

    # =========================================================================
    # Pure Core Zero-Dependency Runtime Check (When `--include-ml` is False)
    # =========================================================================
    loaded_ml_packages = sorted(
        pkg for pkg in ("numpy", "pandas", "sklearn") if pkg in sys.modules
    )
    if not args.include_ml and loaded_ml_packages:
        raise RuntimeError(
            f"Pure Core violation: ML packages {loaded_ml_packages} were imported without --include-ml."
        )

    # Abstention guard self-check
    sample_tid = t_list[0]
    sample_branch_id = next(iter(seen_branch_ids_by_tenant[sample_tid]))
    abstention_check = _run_abstention_guard_self_check(sample_tid, sample_branch_id, "SPARSE-TEST")

    # Post-hoc Ground-Truth Audit (NEVER fed to any model)
    post_hoc_audit = _evaluate_post_hoc_ground_truth(
        manifest_path=manifest_path,
        menu_reports_by_tenant=menu_reports_json,
    )

    summary_payload = {
        "execution_mode": "ML_CHALLENGER_INCLUDED" if args.include_ml else "PURE_CORE_STDLIB_ONLY",
        "python_executable": sys.executable,
        "python_version": sys.version.split()[0],
        "horizon_days": args.horizon,
        "tenants_processed": list(tenant_ids),
        "cross_tenant_isolation_verified": True,
        "loaded_ml_packages_in_sys_modules": loaded_ml_packages,
        "abstention_guard_self_check": abstention_check,
        "post_hoc_ground_truth_audit": post_hoc_audit,
    }
    _write_json_lf(args.output_dir / "ai_pipeline_summary.json", summary_payload)

    print(
        f"[OK] ORDURA WS-4B AI Pipeline completed ({summary_payload['execution_mode']}) "
        f"on {len(tenant_ids)} tenants | python={summary_payload['python_version']}"
    )
    print(f"     Output directory                : {args.output_dir}")
    print("     Cross-tenant isolation check    : PASS (0 shared branches/items/orders; cross-branch rejected)")
    print(f"     ML packages in sys.modules      : {loaded_ml_packages}")
    print("     INSUFFICIENT_DATA abstention    : PASS (forecasting + Rules-First v1)")

    for tid in tenant_ids:
        t_out = tenant_outputs[tid]
        t_name = t_out["tenant_summary"]["tenant_name"]
        b_ev = t_out["evaluation"]["branch_daily_orders"]
        i_ev = t_out["evaluation"]["branch_item_daily_quantity"]
        print(f"\n--- Tenant: {t_name} ({tid}) ---")
        print(
            f"  [Branch Orders Winner]     {b_ev['winner_model']} "
            f"(ml_recommended={b_ev['ml_recommended_over_baseline']})"
        )
        for m in b_ev["models_evaluated"]:
            om = b_ev["overall_metrics"][m]
            print(f"    - {m:<30} MAE={om['mae']:.4f}  RMSE={om['rmse']:.4f}  WAPE={om['wape'] * 100:.2f}%")
        print(
            f"  [Branch x Item Winner]     {i_ev['winner_model']} "
            f"(ml_recommended={i_ev['ml_recommended_over_baseline']})"
        )
        for m in i_ev["models_evaluated"]:
            om = i_ev["overall_metrics"][m]
            print(f"    - {m:<30} MAE={om['mae']:.4f}  RMSE={om['rmse']:.4f}  WAPE={om['wape'] * 100:.2f}%")
        recs = t_out["promo_recommendations"]["recommendations"]
        print(f"  [Rules-First v1 Top 3 Recs] ({len(recs)} total)")
        for rec in recs[:3]:
            pair_txt = f" + {rec['paired_sku']}" if rec["paired_sku"] else ""
            print(
                f"    - [{rec['priority_score']:5.1f}] {rec['action_type']:<19} | "
                f"{rec['target_sku']}{pair_txt} | {rec['rule_code']}"
            )

    if post_hoc_audit is not None:
        print(
            f"\n[POST-HOC AUDIT] Archetype Recall: "
            f"{post_hoc_audit['archetype_matched']}/{post_hoc_audit['archetype_total']} "
            f"({post_hoc_audit['archetype_recall'] * 100:.1f}%) | "
            f"Co-occurrence Recall: "
            f"{post_hoc_audit['co_occurrence_matched']}/{post_hoc_audit['co_occurrence_total']} "
            f"({post_hoc_audit['co_occurrence_recall'] * 100:.1f}%)"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
