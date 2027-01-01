"""
Smart Promotional Recommendations Engine — Strictly `Rules-First v1` (`WS-4B`, `DEC-06` Aligned).

Design & Transparency Guardrails:
- Explicitly labeled `"engine_type": "RULES_FIRST_V1"` on every recommendation and report
  (NEVER labeled or marketed as Machine Learning).
- Consumes `MenuIntelligenceReport` + Demand Forecasting outputs (`SeriesForecast`) strictly
  within a single tenant boundary.
- Hard abstention rule: whenever `not card.data_sufficient` or `"INSUFFICIENT_DATA"` is
  present, emits `action_type = "INSUFFICIENT_DATA"` with `priority_score = 0.0` regardless
  of any other signal.
- Produces normalized `priority_score` (`0..100`), Arabic & English explanations, structured
  `evidence_metrics`, and target fields aligned with future `DEC-06` promotions
  (`target_branch_id`, `target_menu_item_id`, `paired_menu_item_id`, `suggested_time_window`).
- 100% Python standard library ONLY and zero bare `assert` statements.
"""

from __future__ import annotations

import hashlib
from typing import Mapping, Sequence

from backend.app.ml.contracts import (
    PROFIT_MARGIN_DISCLAIMER,
    BasketCoOccurrencePair,
    MenuIntelligenceReport,
    MenuItemIntelligenceCard,
    PromoRecommendation,
    PromoRecommendationsReport,
    SeriesForecast,
)

ENGINE_TYPE_RULES_FIRST_V1: str = "RULES_FIRST_V1"

MIN_BUNDLE_LIFT: float = 1.25
MIN_BUNDLE_CONFIDENCE: float = 0.35
MIN_BUNDLE_CO_ORDERS: int = 50


def _deterministic_rec_id(tenant_id: str, branch_id: str | None, menu_item_id: str, rule_code: str) -> str:
    payload = f"{tenant_id}|{branch_id or 'ALL'}|{menu_item_id}|{rule_code}".encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()[:12]
    return f"rec-rf1-{digest}"


# Thursday and Friday must sell at least this much more than other days before a text says so.
NOTABLE_WEEKEND_LIFT: float = 1.2

# A 30-day total below this share of the previous one is reported as a drop.
ORGANIC_DROP_RATIO: float = 0.85


def _clamp_score(score: float) -> float:
    return round(max(0.0, min(100.0, score)), 2)


def _select_best_branch_for_item(
    item_id: str,
    branch_cards_by_item: Mapping[str, list[MenuItemIntelligenceCard]],
    *,
    prefer_lowest_momentum: bool = False,
) -> tuple[str | None, str | None]:
    """Selects the single most relevant branch target for `DEC-06` promotion targeting when multiple exist."""
    candidates = [c for c in branch_cards_by_item.get(item_id, []) if c.data_sufficient]
    if not candidates:
        return None, None
    if len(candidates) == 1:
        return candidates[0].branch_id, candidates[0].branch_code
    if prefer_lowest_momentum:
        chosen = min(
            candidates,
            key=lambda c: (
                c.recent_60d_vs_prior_60d_change_pct
                if c.recent_60d_vs_prior_60d_change_pct is not None
                else 0.0,
                -c.total_sales_value_yer,
            ),
        )
        return chosen.branch_id, chosen.branch_code
    chosen = max(candidates, key=lambda c: (c.total_sales_value_yer, c.total_quantity_sold))
    return chosen.branch_id, chosen.branch_code


def _organic_reason_ar(card: MenuItemIntelligenceCard) -> str:
    """Wording for items that need no discount. It must agree with the last two 30-day totals."""
    name, recent, prior = card.canonical_name_ar, card.recent_30d_quantity, card.prior_30d_quantity
    if prior > 0 and recent < prior * ORGANIC_DROP_RATIO:
        return (
            f"انخفضت مبيعات «{name}» من {prior} إلى {recent} وحدة خلال آخر 30 يومًا. لا يُوصى بخصم الآن؛ "
            f"راجع توفر الصنف وظهوره في التطبيقات، ثم قرر إذا استمر الانخفاض."
        )
    trend = "ارتفعت" if prior > 0 and recent > prior * (2 - ORGANIC_DROP_RATIO) else "مستقرة"
    return (
        f"مبيعات «{name}» {trend} ({recent} وحدة في آخر 30 يومًا مقابل {prior} قبلها)؛ "
        f"لا يُوصى بطرح خصم سعري حاليًا."
    )


def evaluate_single_item_recommendation(
    card: MenuItemIntelligenceCard,
    *,
    best_pair: BasketCoOccurrencePair | None = None,
    target_branch_id: str | None = None,
    target_branch_code: str | None = None,
    forecast_status: str | None = None,
    forecast_7d_demand: float | None = None,
) -> PromoRecommendation:
    """
    Applies the deterministic `Rules-First v1` decision hierarchy to a single item card.
    """
    resolved_branch_id = target_branch_id if target_branch_id is not None else card.branch_id
    resolved_branch_code = target_branch_code if target_branch_code is not None else card.branch_code
    resolved_f7 = forecast_7d_demand if forecast_7d_demand is not None else card.forecasted_7d_demand
    tag_set = set(card.tags)

    base_evidence = {
        "total_quantity_sold": card.total_quantity_sold,
        "total_sales_value_yer": card.total_sales_value_yer,
        "reference_unit_price_yer": card.reference_unit_price_yer,
        "avg_daily_demand": card.avg_daily_demand,
        "active_selling_days": card.active_selling_days,
        "total_calendar_days": card.total_calendar_days,
        "recent_60d_vs_prior_60d_change_pct": card.recent_60d_vs_prior_60d_change_pct,
        "recent_60d_vs_first_60d_change_pct": card.recent_60d_vs_first_60d_change_pct,
        "weekend_lift_ratio": card.weekend_lift_ratio,
        "cancellation_rate": card.cancellation_rate,
        "forecasted_7d_demand": resolved_f7,
        "quadrant": card.quadrant,
        "tags": list(card.tags),
    }

    # -------------------------------------------------------------------------
    # Hard Abstention Rule (`R0`): INSUFFICIENT_DATA overrides every other signal
    # -------------------------------------------------------------------------
    if (
        not card.data_sufficient
        or "INSUFFICIENT_DATA" in tag_set
        or forecast_status == "INSUFFICIENT_DATA"
    ):
        rule_code = "R0_INSUFFICIENT_DATA_ABSTAIN"
        return PromoRecommendation(
            recommendation_id=_deterministic_rec_id(
                card.tenant_id, resolved_branch_id, card.menu_item_id, rule_code
            ),
            engine_type=ENGINE_TYPE_RULES_FIRST_V1,
            tenant_id=card.tenant_id,
            target_branch_id=resolved_branch_id,
            target_branch_code=resolved_branch_code,
            target_menu_item_id=card.menu_item_id,
            target_sku=card.internal_sku,
            target_name_ar=card.canonical_name_ar,
            paired_menu_item_id=None,
            paired_sku=None,
            paired_name_ar=None,
            action_type="INSUFFICIENT_DATA",
            priority_score=0.0,
            rule_code=rule_code,
            suggested_time_window="NONE",
            reason_ar=(
                f"تم الامتناع عن إصدار توصية ترويجية للصنف «{card.canonical_name_ar}» لعدم كفاية "
                f"البيانات التاريخية ({card.active_selling_days} يوماً نشطاً، إجمالي {card.total_quantity_sold} وحدة)."
            ),
            reason_en=(
                f"Abstained from promotional recommendation for '{card.internal_sku}' due to "
                f"insufficient historical data ({card.active_selling_days} active days, "
                f"{card.total_quantity_sold} total units)."
            ),
            evidence_metrics=base_evidence,
        )

    # -------------------------------------------------------------------------
    # Rule R1: Declining demand recovery (`PROMOTION_REVIEW`)
    # -------------------------------------------------------------------------
    if "DECLINING" in tag_set:
        rule_code = "R1_DECLINING_RECOVERY_PROMO"
        drop_prior = abs(card.recent_60d_vs_prior_60d_change_pct or 0.0)
        drop_first = abs(card.recent_60d_vs_first_60d_change_pct or drop_prior)
        sales_bonus = min(12.0, card.total_sales_value_yer / 400_000.0)
        score = _clamp_score(70.0 + min(18.0, drop_first * 0.35) + sales_bonus)
        window = "SAT_WED_OFF_PEAK" if card.weekend_lift_ratio < 1.5 else "ALL_WEEK_14D"
        window_ar = (
            "أيام منتصف الأسبوع (السبت–الأربعاء)"
            if window == "SAT_WED_OFF_PEAK"
            else "نافذة تجريبية لمدة 14 يوماً"
        )
        return PromoRecommendation(
            recommendation_id=_deterministic_rec_id(
                card.tenant_id, resolved_branch_id, card.menu_item_id, rule_code
            ),
            engine_type=ENGINE_TYPE_RULES_FIRST_V1,
            tenant_id=card.tenant_id,
            target_branch_id=resolved_branch_id,
            target_branch_code=resolved_branch_code,
            target_menu_item_id=card.menu_item_id,
            target_sku=card.internal_sku,
            target_name_ar=card.canonical_name_ar,
            paired_menu_item_id=None,
            paired_sku=None,
            paired_name_ar=None,
            action_type="PROMOTION_REVIEW",
            priority_score=score,
            rule_code=rule_code,
            suggested_time_window=window,
            reason_ar=(
                f"تراجع ملموس في الطلب على «{card.canonical_name_ar}» بنسبة "
                f"{card.recent_60d_vs_prior_60d_change_pct:.1f}% في آخر 60 يوماً مقارنةً بالـ 60 يوماً السابقة "
                f"(وبنسبة {card.recent_60d_vs_first_60d_change_pct:.1f}% عن بداية الفترة). "
                f"يُوصى بتقييم طرح عرض ترويجي محدد المدة خلال {window_ar} بعد مراجعة تكلفة الصنف وهامش الربح المتاح."
            ),
            reason_en=(
                f"Significant demand decline on '{card.internal_sku}' ({card.recent_60d_vs_prior_60d_change_pct:.1f}% "
                f"vs prior 60d, {card.recent_60d_vs_first_60d_change_pct:.1f}% vs initial 60d). "
                f"Recommend evaluating a time-boxed promotional offer during {window} after reviewing "
                f"item costs and available margins."
            ),
            evidence_metrics=base_evidence,
        )

    # -------------------------------------------------------------------------
    # Rule R2: High-lift basket co-occurrence bundle (`BUNDLE_OFFER`)
    # -------------------------------------------------------------------------
    if (
        best_pair is not None
        and best_pair.lift >= MIN_BUNDLE_LIFT
        and best_pair.confidence >= MIN_BUNDLE_CONFIDENCE
        and best_pair.co_occurrence_orders >= MIN_BUNDLE_CO_ORDERS
        and card.quadrant in {"STAR", "HIGH_TICKET_NICHE", "TRAFFIC_DRIVER"}
    ):
        rule_code = "R2_COOCCURRENCE_BUNDLE_OFFER"
        lift_component = min(20.0, (best_pair.lift - 1.0) * 10.0)
        conf_component = min(15.0, best_pair.confidence * 25.0)
        score = _clamp_score(55.0 + lift_component + conf_component)
        window = "THU_FRI_WEEKEND_PEAK" if "PERIODIC_WEEKEND" in tag_set else "ALL_WEEK_14D"
        pair_evidence = {
            **base_evidence,
            "co_occurrence_orders": best_pair.co_occurrence_orders,
            "pair_support": best_pair.support,
            "pair_confidence": best_pair.confidence,
            "pair_lift": best_pair.lift,
        }
        return PromoRecommendation(
            recommendation_id=_deterministic_rec_id(
                card.tenant_id, resolved_branch_id, card.menu_item_id, rule_code
            ),
            engine_type=ENGINE_TYPE_RULES_FIRST_V1,
            tenant_id=card.tenant_id,
            target_branch_id=resolved_branch_id,
            target_branch_code=resolved_branch_code,
            target_menu_item_id=card.menu_item_id,
            target_sku=card.internal_sku,
            target_name_ar=card.canonical_name_ar,
            paired_menu_item_id=best_pair.companion_menu_item_id,
            paired_sku=best_pair.companion_sku,
            paired_name_ar=best_pair.companion_name_ar,
            action_type="BUNDLE_OFFER",
            priority_score=score,
            rule_code=rule_code,
            suggested_time_window=window,
            reason_ar=(
                f"تلازم قوي في سلة الطلبات بين «{card.canonical_name_ar}» و«{best_pair.companion_name_ar}» "
                f"(معامل ترابط Lift = {best_pair.lift:.2f}x وثقة {best_pair.confidence * 100:.1f}% عبر "
                f"{best_pair.co_occurrence_orders} طلباً). يُوصى بطرح باقة مدمجة لرفع متوسط قيمة السلة دون خصم عشوائي."
            ),
            reason_en=(
                f"Strong basket affinity between '{card.internal_sku}' and '{best_pair.companion_sku}' "
                f"(Lift={best_pair.lift:.2f}x, Confidence={best_pair.confidence * 100:.1f}% across "
                f"{best_pair.co_occurrence_orders} baskets). Recommend launching a curated combo bundle."
            ),
            evidence_metrics=pair_evidence,
        )

    # -------------------------------------------------------------------------
    # Rule R3: High-value niche or low-demand visibility (`VISIBILITY_CAMPAIGN`)
    # -------------------------------------------------------------------------
    if "HIGH_VALUE_LOW_FREQ" in tag_set:
        rule_code = "R3A_HIGH_TICKET_NICHE_SPOTLIGHT"
        score = _clamp_score(56.0 + min(10.0, card.weekend_lift_ratio * 3.0))
        weekend = card.weekend_lift_ratio >= NOTABLE_WEEKEND_LIFT
        return PromoRecommendation(
            recommendation_id=_deterministic_rec_id(
                card.tenant_id, resolved_branch_id, card.menu_item_id, rule_code
            ),
            engine_type=ENGINE_TYPE_RULES_FIRST_V1,
            tenant_id=card.tenant_id,
            target_branch_id=resolved_branch_id,
            target_branch_code=resolved_branch_code,
            target_menu_item_id=card.menu_item_id,
            target_sku=card.internal_sku,
            target_name_ar=card.canonical_name_ar,
            paired_menu_item_id=None,
            paired_sku=None,
            paired_name_ar=None,
            action_type="VISIBILITY_CAMPAIGN",
            priority_score=score,
            rule_code=rule_code,
            suggested_time_window="THU_FRI_WEEKEND_PEAK" if weekend else "ALL_WEEK_14D",
            reason_ar=(
                f"الصنف «{card.canonical_name_ar}» مرتفع السعر ({card.reference_unit_price_yer:,} ر.ي) ومحدود التكرار"
                + (
                    f" مع ارتفاع ملحوظ في عطلة نهاية الأسبوع ({card.weekend_lift_ratio:.2f}x). يُوصى بإبرازه في "
                    f"واجهة التطبيقات للطلبات العائلية يومي الخميس والجمعة بدلاً من تخفيض سعره."
                    if weekend
                    else ". يُوصى بإبرازه في واجهة التطبيقات بدلاً من تخفيض سعره."
                )
            ),
            reason_en=(
                f"High-ticket low-frequency item '{card.internal_sku}' ({card.reference_unit_price_yer} YER) "
                f"with {card.weekend_lift_ratio:.2f}x weekend lift. Recommend featured placement"
                f"{' on Thu/Fri' if weekend else ''} rather than price discounting."
            ),
            evidence_metrics=base_evidence,
        )

    if "LOW_DEMAND" in tag_set:
        rule_code = "R3B_LOW_DEMAND_DISCOVERY_CAMPAIGN"
        zero_ratio = 1.0 - (card.active_selling_days / float(max(1, card.total_calendar_days)))
        score = _clamp_score(48.0 + min(12.0, zero_ratio * 20.0))
        return PromoRecommendation(
            recommendation_id=_deterministic_rec_id(
                card.tenant_id, resolved_branch_id, card.menu_item_id, rule_code
            ),
            engine_type=ENGINE_TYPE_RULES_FIRST_V1,
            tenant_id=card.tenant_id,
            target_branch_id=resolved_branch_id,
            target_branch_code=resolved_branch_code,
            target_menu_item_id=card.menu_item_id,
            target_sku=card.internal_sku,
            target_name_ar=card.canonical_name_ar,
            paired_menu_item_id=None,
            paired_sku=None,
            paired_name_ar=None,
            action_type="VISIBILITY_CAMPAIGN",
            priority_score=score,
            rule_code=rule_code,
            suggested_time_window="SAT_WED_OFF_PEAK",
            reason_ar=(
                f"معدل طلب منخفض ومتقطع على «{card.canonical_name_ar}» ({card.total_quantity_sold} وحدة "
                f"عبر {card.active_selling_days} يوماً نشطاً من أصل {card.total_calendar_days}). "
                f"يُوصى بحملة إبراز وتجربة في القائمة ومراجعة ترتيب ظهوره في تطبيقات التوصيل."
            ),
            reason_en=(
                f"Intermittent low demand on '{card.internal_sku}' ({card.total_quantity_sold} units over "
                f"{card.active_selling_days}/{card.total_calendar_days} active days). Recommend menu visibility "
                f"campaign and listing review before considering menu pruning."
            ),
            evidence_metrics=base_evidence,
        )

    # -------------------------------------------------------------------------
    # Rule R4: Strong weekend periodic specialty (`VISIBILITY_CAMPAIGN`)
    # -------------------------------------------------------------------------
    if "PERIODIC_WEEKEND" in tag_set:
        rule_code = "R4_WEEKEND_PERIODIC_FEATURE"
        score = _clamp_score(52.0 + min(14.0, (card.weekend_lift_ratio - 2.0) * 5.0))
        return PromoRecommendation(
            recommendation_id=_deterministic_rec_id(
                card.tenant_id, resolved_branch_id, card.menu_item_id, rule_code
            ),
            engine_type=ENGINE_TYPE_RULES_FIRST_V1,
            tenant_id=card.tenant_id,
            target_branch_id=resolved_branch_id,
            target_branch_code=resolved_branch_code,
            target_menu_item_id=card.menu_item_id,
            target_sku=card.internal_sku,
            target_name_ar=card.canonical_name_ar,
            paired_menu_item_id=None,
            paired_sku=None,
            paired_name_ar=None,
            action_type="VISIBILITY_CAMPAIGN",
            priority_score=score,
            rule_code=rule_code,
            suggested_time_window="THU_FRI_WEEKEND_PEAK",
            reason_ar=(
                f"طلب موسمي مرتفع جداً في نهاية الأسبوع على «{card.canonical_name_ar}» "
                f"(مضاعف الخميس/الجمعة = {card.weekend_lift_ratio:.2f}x). يُوصى بتعزيز ظهوره كخيار "
                f"مميز قبل ذروة الخميس والجمعة مع ضمان الجاهزية التموينية."
            ),
            reason_en=(
                f"Strong Thu/Fri weekend seasonality on '{card.internal_sku}' ({card.weekend_lift_ratio:.2f}x "
                f"weekend lift). Recommend pre-weekend visibility spotlight and prep readiness."
            ),
            evidence_metrics=base_evidence,
        )

    # -------------------------------------------------------------------------
    # Rule R5: Healthy organic demand (`NO_PROMO_NEEDED`)
    # -------------------------------------------------------------------------
    rule_code = "R5_HEALTHY_ORGANIC_NO_PROMO"
    growth_bonus = 6.0 if "GROWING" in tag_set else 0.0
    star_bonus = 4.0 if card.quadrant == "STAR" else 0.0
    score = _clamp_score(12.0 + growth_bonus + star_bonus)
    return PromoRecommendation(
        recommendation_id=_deterministic_rec_id(
            card.tenant_id, resolved_branch_id, card.menu_item_id, rule_code
        ),
        engine_type=ENGINE_TYPE_RULES_FIRST_V1,
        tenant_id=card.tenant_id,
        target_branch_id=resolved_branch_id,
        target_branch_code=resolved_branch_code,
        target_menu_item_id=card.menu_item_id,
        target_sku=card.internal_sku,
        target_name_ar=card.canonical_name_ar,
        paired_menu_item_id=None,
        paired_sku=None,
        paired_name_ar=None,
        action_type="NO_PROMO_NEEDED",
        priority_score=score,
        rule_code=rule_code,
        suggested_time_window="NONE",
        reason_ar=_organic_reason_ar(card),
        reason_en=(
            f"Item '{card.internal_sku}' shows strong organic demand ({card.total_quantity_sold} units, "
            f"{card.total_sales_value_yer} YER sales value); no promotional discount recommended to "
            f"avoid cannibalizing full-price organic sales."
        ),
        evidence_metrics=base_evidence,
    )


def generate_promo_recommendations(
    menu_report: MenuIntelligenceReport,
    *,
    branch_item_forecasts: Sequence[SeriesForecast] = (),
) -> PromoRecommendationsReport:
    """
    Generates ranked, explainable `Rules-First v1` promotional recommendations strictly
    scoped to `menu_report.tenant_id` (`DEC-06` aligned).
    """
    for fc in branch_item_forecasts:
        if fc.tenant_id != menu_report.tenant_id:
            raise ValueError(
                f"Cross-tenant forecast {fc.series_key} cannot enter recommendations for {menu_report.tenant_id}."
            )

    # Index best directed co-occurrence pair per anchor, deduplicating symmetric reverse pairs
    # by anchoring each unordered pair {A, B} on the higher-ticket (or higher-confidence) item.
    cards_by_id = {c.menu_item_id: c for c in menu_report.item_cards}
    best_pair_by_anchor: dict[str, BasketCoOccurrencePair] = {}
    claimed_unordered_pairs: set[frozenset[str]] = set()
    ordered_pairs = sorted(
        menu_report.co_occurrence_pairs,
        key=lambda p: (
            -p.lift,
            -(
                cards_by_id[p.anchor_menu_item_id].reference_unit_price_yer
                if p.anchor_menu_item_id in cards_by_id
                else 0
            ),
            -p.confidence,
            -p.co_occurrence_orders,
            p.anchor_sku,
            p.companion_sku,
        ),
    )
    for pair in ordered_pairs:
        if (
            pair.lift < MIN_BUNDLE_LIFT
            or pair.confidence < MIN_BUNDLE_CONFIDENCE
            or pair.co_occurrence_orders < MIN_BUNDLE_CO_ORDERS
        ):
            continue
        pair_key = frozenset({pair.anchor_menu_item_id, pair.companion_menu_item_id})
        if pair_key in claimed_unordered_pairs:
            continue
        if pair.anchor_menu_item_id not in best_pair_by_anchor:
            best_pair_by_anchor[pair.anchor_menu_item_id] = pair
            claimed_unordered_pairs.add(pair_key)

    # Group branch cards by menu_item_id to pick concrete `DEC-06` branch targets
    branch_cards_by_item: dict[str, list[MenuItemIntelligenceCard]] = {}
    for bc in menu_report.branch_item_cards:
        branch_cards_by_item.setdefault(bc.menu_item_id, []).append(bc)

    # Track if all forecasts for an item are INSUFFICIENT_DATA
    forecast_statuses_by_item: dict[str, set[str]] = {}
    for fc in branch_item_forecasts:
        if fc.menu_item_id is not None:
            forecast_statuses_by_item.setdefault(fc.menu_item_id, set()).add(fc.status)

    recs: list[PromoRecommendation] = []
    for card in menu_report.item_cards:
        is_declining = "DECLINING" in card.tags
        tgt_bid, tgt_bcode = _select_best_branch_for_item(
            card.menu_item_id,
            branch_cards_by_item,
            prefer_lowest_momentum=is_declining,
        )
        f_statuses = forecast_statuses_by_item.get(card.menu_item_id, set())
        agg_fc_status = (
            "INSUFFICIENT_DATA" if f_statuses and f_statuses == {"INSUFFICIENT_DATA"} else "OK"
        )
        rec = evaluate_single_item_recommendation(
            card,
            best_pair=best_pair_by_anchor.get(card.menu_item_id),
            target_branch_id=tgt_bid,
            target_branch_code=tgt_bcode,
            forecast_status=agg_fc_status,
            forecast_7d_demand=card.forecasted_7d_demand,
        )
        recs.append(rec)

    recs.sort(key=lambda r: (-r.priority_score, r.target_sku, r.recommendation_id))

    return PromoRecommendationsReport(
        engine_type=ENGINE_TYPE_RULES_FIRST_V1,
        tenant_id=menu_report.tenant_id,
        tenant_name=menu_report.tenant_name,
        branch_ids_filter=menu_report.branch_ids_filter,
        window_start_date=menu_report.start_local_date,
        window_end_date=menu_report.end_local_date,
        recommendations=tuple(recs),
        profit_margin_disclaimer=PROFIT_MARGIN_DISCLAIMER,
    )


__all__ = [
    "ENGINE_TYPE_RULES_FIRST_V1",
    "evaluate_single_item_recommendation",
    "generate_promo_recommendations",
]
