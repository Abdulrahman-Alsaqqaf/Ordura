"""
ORDURA Slice 6 (M3) — Margin-Safe Promotions, Partner Capability Checks,
Rules-First v1 Recommendations & Frozen Pre-Promo Baseline Impact Service.

Implements `ORD-IE-REQ-001 v0.3` (`IE-UE-004`, `IE-PRO-001..005`):
1. Pure `Decimal` `Margin Guardrail` reusing `unit_economics_service.py` helpers.
   When discount-bearer is undecided, conservatively assumes the merchant bears the
   full discount strictly for safety guardrails (without altering settlement contracts).
2. Explicit Partner `Capability Matrix` check reusing `DEFAULT_OUTBOUND_ADAPTER_REGISTRY`.
   Never recommends or dispatches unsupported promotions; never claims `SYNCED` before ACK.
3. Integrates Ashraf's untouched `promo_recommender.py` (`RULES_FIRST_V1`, NEVER labeled ML)
   into `Action Feed`, filtering out `BLOCKED_NEGATIVE_MARGIN` discount suggestions.
4. Captures an immutable `Frozen Pre-Promo Baseline` ONCE per `(tenant_id, promotion_id)` in
   `promotion_baseline_snapshots` (`SeasonalNaive(7)` strictly using pre-promo history) and
   evaluates `Actual (HANDED_TO_COURIER) vs Frozen Baseline` as estimated (non-causal) uplift.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import statistics
from typing import Optional, Sequence
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.adapters.outbound.registry import (
    DEFAULT_OUTBOUND_ADAPTER_REGISTRY,
    OutboundAdapterRegistry,
)
from backend.app.ml.contracts import (
    BranchRecord,
    MenuIntelligenceReport,
    MenuItemIntelligenceCard,
    MenuItemRecord,
    OrderItemRecord,
    OrderRecord,
    PartnerRecord,
    TenantAnalyticsDataset,
)
from backend.app.ml.daypart_forecasting import YEMEN_TIMEZONE
from backend.app.ml.menu_intelligence import analyze_menu_intelligence
from backend.app.ml.promo_recommender import (
    ENGINE_TYPE_RULES_FIRST_V1,
    generate_promo_recommendations,
)
from backend.app.models.branch import Branch
from backend.app.models.branch_partner_mapping import BranchPartnerMapping
from backend.app.models.catalog_pricing_models import (
    MenuCategory,
    MenuItemPartnerPrice,
    Promotion,
    PromotionIntegration,
    PromotionItem,
)
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.intelligence_models import (
    CategoryMarginDefault,
    ItemUnitEconomics,
    PartnerCommissionTerm,
    PromotionBaselineSnapshot,
)
from backend.app.models.menu_models import MenuItem
from backend.app.models.order_models import Order, OrderItem
from backend.app.models.order_ops_models import OrderOperationsState
from backend.app.models.partner_integration import Integration
from backend.app.models.settlement_agreement import SettlementAgreement
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.schemas.promo_intelligence import (
    CONSERVATIVE_BEARER_ASSUMPTION_AR,
    ESTIMATED_UPLIFT_DISCLAIMER_AR,
    DailyBaselinePointDTO,
    FrozenBaselineSnapshotDTO,
    GuardrailStatus,
    PartnerPromoCapabilityDTO,
    PromoGuardrailLineDTO,
    PromoGuardrailPreviewResponse,
    PromotionImpactResponse,
)
from backend.app.services.analysis_cache import AnalysisCache
from backend.app.services.anomaly_detection_service import (
    DetectedActionSignal,
    compute_evidence_hash,
)
from backend.app.services.unit_economics_service import (
    resolve_partner_commission,
    resolve_unit_cost,
)

MONEY_QUANT = Decimal("0.001")
RATE_QUANT = Decimal("0.0001")
PCT_QUANT = Decimal("0.01")
ZERO_MONEY = Decimal("0.000")
HUNDRED = Decimal("100")

PRE_PROMO_LOOKBACK_DAYS = 56
MIN_PRE_PROMO_OBSERVED_DAYS = 14
DEFAULT_PROMO_REVIEW_DISCOUNT_PCT = Decimal("10.000")

READ_ALLOWED_ROLES: frozenset[str] = frozenset({"RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"})
FREEZE_ALLOWED_ROLES: frozenset[str] = frozenset({"RESTAURANT_ADMIN"})


class PromoIntelligenceError(Exception):
    """Base error for M3 promo intelligence operations."""


class PromoAccessDeniedError(PromoIntelligenceError):
    """Raised when caller role or branch scope is denied (`403`)."""


class PromoNotFoundError(PromoIntelligenceError):
    """Raised when target promotion, branch, item, or integration is missing (`404`)."""


class PromoValidationError(PromoIntelligenceError):
    """Raised on invalid guardrail or baseline parameters (`422`)."""


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _q_money(v: Decimal) -> Decimal:
    return v.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def _q_pct(v: Decimal) -> Decimal:
    return v.quantize(PCT_QUANT, rounding=ROUND_HALF_UP)


def _pct_delta(actual: Decimal, expected: Decimal) -> Optional[Decimal]:
    if expected <= ZERO_MONEY:
        return None
    return _q_pct(((actual - expected) / expected) * HUNDRED)


@dataclass(frozen=True)
class ComputedGuardrailLine:
    guardrail_status: GuardrailStatus
    discount_amount_yer: Decimal
    discounted_price_yer: Decimal
    estimated_cost_yer: Optional[Decimal]
    cost_source: str
    commission_rate: Optional[Decimal]
    commission_source: str
    allocated_commission_yer: Optional[Decimal]
    post_discount_contribution_yer: Optional[Decimal]
    post_discount_margin_pct: Optional[Decimal]
    missing_inputs: list[str]
    reason_ar: str


def evaluate_partner_promo_capability(
    *,
    integration_id: uuid.UUID,
    source_code: str,
    source_name: str,
    is_scheduled: bool,
    registry: OutboundAdapterRegistry = DEFAULT_OUTBOUND_ADAPTER_REGISTRY,
) -> PartnerPromoCapabilityDTO:
    """Checks partner `Capability Matrix` without assuming unsupported promotion sync."""
    adapter = registry.get(source_code)
    if adapter is None:
        return PartnerPromoCapabilityDTO(
            integration_id=integration_id,
            source_code=source_code,
            source_name=source_name,
            promotions_mode="UNSUPPORTED",
            supports_scheduled_promos=False,
            capability_supported=False,
            reason_ar=f"لا يوجد محوّل تكامل مسجّل للشريك {source_name}؛ يُحجب إرسال العرض تلقائيًا.",
        )
    caps = adapter.capabilities
    if caps.promotions_mode == "UNSUPPORTED":
        return PartnerPromoCapabilityDTO(
            integration_id=integration_id,
            source_code=source_code,
            source_name=source_name,
            promotions_mode=caps.promotions_mode,
            supports_scheduled_promos=caps.supports_scheduled_promos,
            capability_supported=False,
            reason_ar=f"الشريك {source_name} لا يدعم استقبال العروض عبر التكامل حاليًا.",
        )
    if is_scheduled and not caps.supports_scheduled_promos:
        return PartnerPromoCapabilityDTO(
            integration_id=integration_id,
            source_code=source_code,
            source_name=source_name,
            promotions_mode=caps.promotions_mode,
            supports_scheduled_promos=False,
            capability_supported=False,
            reason_ar=(
                f"الشريك {source_name} يعمل بوضع {caps.promotions_mode} ولا يدعم العروض المجدولة مسبقًا."
            ),
        )
    mode_note = (
        "واجهة عروض أصلية (NATIVE_PROMO_API)"
        if caps.promotions_mode == "NATIVE_PROMO_API"
        else "بديل تعديل سعر يدوي/مباشر (PRICE_OVERRIDE_FALLBACK)"
    )
    return PartnerPromoCapabilityDTO(
        integration_id=integration_id,
        source_code=source_code,
        source_name=source_name,
        promotions_mode=caps.promotions_mode,
        supports_scheduled_promos=caps.supports_scheduled_promos,
        capability_supported=True,
        reason_ar=f"الشريك {source_name} يدعم التمرير عبر {mode_note}. لا يُعلن SYNCED قبل ACK فعلي.",
    )


def compute_margin_guardrail_line(
    *,
    effective_price_yer: Decimal,
    item_currency: str,
    discount_type: str,
    discount_value: Decimal,
    discount_currency: Optional[str],
    item_cost_yer: Optional[Decimal],
    item_margin_override_pct: Optional[Decimal],
    category_default_margin_pct: Optional[Decimal],
    commission_rate: Optional[Decimal],
    commission_source: str,
    calculation_basis: Optional[str],
) -> ComputedGuardrailLine:
    """
    Pure `Decimal` margin guardrail (`IE-UE-004`).
    Conservatively treats the entire discount as restaurant-borne for safety screening ONLY.
    """
    price = _q_money(effective_price_yer)
    if discount_type == "PERCENTAGE":
        disc_amt = _q_money((price * discount_value) / HUNDRED)
    else:
        disc_amt = _q_money(discount_value)
    discounted_price = max(ZERO_MONEY, _q_money(price - disc_amt))

    cost_res = resolve_unit_cost(
        eligible_item_price_yer=price,
        item_cost_yer=item_cost_yer,
        item_margin_override_pct=item_margin_override_pct,
        category_default_margin_pct=category_default_margin_pct,
    )

    missing: list[str] = []
    if price <= ZERO_MONEY:
        missing.append("POSITIVE_ITEM_PRICE")
    if discount_type == "FIXED_AMOUNT" and discount_currency and discount_currency != item_currency:
        missing.append("CURRENCY_MISMATCH")
    if cost_res.estimated_cost_yer is None:
        missing.append("COST_OR_MARGIN")
    if commission_rate is None:
        missing.append("PARTNER_COMMISSION")

    if missing or cost_res.estimated_cost_yer is None or commission_rate is None:
        return ComputedGuardrailLine(
            guardrail_status="REVIEW_REQUIRED_MISSING_DATA",
            discount_amount_yer=disc_amt,
            discounted_price_yer=discounted_price,
            estimated_cost_yer=cost_res.estimated_cost_yer,
            cost_source=cost_res.cost_source,
            commission_rate=commission_rate,
            commission_source=commission_source,
            allocated_commission_yer=None,
            post_discount_contribution_yer=None,
            post_discount_margin_pct=None,
            missing_inputs=missing,
            reason_ar=(
                "يتطلب مراجعة لعدم اكتمال مدخلات الهامش ("
                + "، ".join(missing)
                + ") — لا يُفترض أن الخصم آمن تلقائيًا."
            ),
        )

    # Conservative commission base: if net-after-discount is specified, apply on discounted price;
    # otherwise conservatively keep pre-discount effective price.
    comm_base = (
        discounted_price if calculation_basis == "NET_AFTER_MERCHANT_DISCOUNT" else price
    )
    comm_amt = _q_money(comm_base * commission_rate)
    contrib = _q_money(discounted_price - comm_amt - cost_res.estimated_cost_yer)
    margin_pct = (
        _q_pct((contrib / discounted_price) * HUNDRED) if discounted_price > ZERO_MONEY else None
    )

    if contrib <= ZERO_MONEY:
        return ComputedGuardrailLine(
            guardrail_status="BLOCKED_NEGATIVE_MARGIN",
            discount_amount_yer=disc_amt,
            discounted_price_yer=discounted_price,
            estimated_cost_yer=cost_res.estimated_cost_yer,
            cost_source=cost_res.cost_source,
            commission_rate=commission_rate,
            commission_source=commission_source,
            allocated_commission_yer=comm_amt,
            post_discount_contribution_yer=contrib,
            post_discount_margin_pct=margin_pct,
            missing_inputs=[],
            reason_ar=(
                f"محجوب: المساهمة التقديرية بعد الخصم ({contrib:.3f} {item_currency}) سالبة أو صفرية "
                "وفق الافتراض التحفظي لتحمّل الخصم."
            ),
        )

    return ComputedGuardrailLine(
        guardrail_status="MARGIN_SAFE",
        discount_amount_yer=disc_amt,
        discounted_price_yer=discounted_price,
        estimated_cost_yer=cost_res.estimated_cost_yer,
        cost_source=cost_res.cost_source,
        commission_rate=commission_rate,
        commission_source=commission_source,
        allocated_commission_yer=comm_amt,
        post_discount_contribution_yer=contrib,
        post_discount_margin_pct=margin_pct,
        missing_inputs=[],
        reason_ar=(
            f"آمن وفق الافتراض التحفظي: المساهمة التقديرية بعد الخصم "
            f"{contrib:.3f} {item_currency} ({margin_pct:.2f}%)."
        ),
    )


def aggregate_guardrail_status(lines: Sequence[ComputedGuardrailLine]) -> GuardrailStatus:
    if not lines:
        return "REVIEW_REQUIRED_MISSING_DATA"
    if any(ln.guardrail_status == "BLOCKED_NEGATIVE_MARGIN" for ln in lines):
        return "BLOCKED_NEGATIVE_MARGIN"
    if any(ln.guardrail_status == "REVIEW_REQUIRED_MISSING_DATA" for ln in lines):
        return "REVIEW_REQUIRED_MISSING_DATA"
    return "MARGIN_SAFE"


def compute_seasonal_naive_baseline(
    *,
    campaign_starts_at: datetime,
    campaign_ends_at: datetime,
    pre_promo_daily_metrics: dict[date, tuple[int, Decimal, int]],
    data_freshness_at: Optional[datetime],
    lookback_days: int = PRE_PROMO_LOOKBACK_DAYS,
) -> tuple[
    Decimal,
    Decimal,
    Decimal,
    list[dict[str, object]],
    dict[str, object],
    str,
]:
    """
    Pure `SeasonalNaive(7)` pre-promo baseline computation (`IE-PRO-005`).
    Strictly consumes days BEFORE `campaign_starts_at` (zero campaign-period leakage).
    """
    start_utc = _ensure_utc(campaign_starts_at)
    end_utc = _ensure_utc(campaign_ends_at)
    start_local = start_utc.astimezone(YEMEN_TIMEZONE).date()
    end_local = end_utc.astimezone(YEMEN_TIMEZONE).date()
    if end_local < start_local:
        end_local = start_local

    # Group strictly pre-campaign observed days by weekday (Mon=0..Sun=6)
    by_weekday: dict[int, list[tuple[int, Decimal, int]]] = defaultdict(list)
    observed_days: list[tuple[int, Decimal, int]] = []
    for d_local, metrics in sorted(pre_promo_daily_metrics.items()):
        if d_local < start_local:
            by_weekday[d_local.weekday()].append(metrics)
            observed_days.append(metrics)

    total_orders = Decimal("0.000")
    total_revenue = Decimal("0.000")
    total_units = Decimal("0.000")
    daily_points: list[dict[str, object]] = []
    all_weekdays_covered = True

    cur_d = start_local
    while cur_d <= end_local:
        wk_samples = by_weekday.get(cur_d.weekday(), [])
        if wk_samples:
            exp_o = _q_money(
                sum((Decimal(s[0]) for s in wk_samples), Decimal("0")) / Decimal(len(wk_samples))
            )
            exp_r = _q_money(
                sum((s[1] for s in wk_samples), Decimal("0")) / Decimal(len(wk_samples))
            )
            exp_u = _q_money(
                sum((Decimal(s[2]) for s in wk_samples), Decimal("0")) / Decimal(len(wk_samples))
            )
        else:
            all_weekdays_covered = False
            exp_o = ZERO_MONEY
            exp_r = ZERO_MONEY
            exp_u = ZERO_MONEY
        total_orders += exp_o
        total_revenue += exp_r
        total_units += exp_u
        daily_points.append(
            {
                "date_local": cur_d.isoformat(),
                "weekday": cur_d.weekday(),
                "expected_orders": f"{exp_o:.3f}",
                "expected_revenue_yer": f"{exp_r:.3f}",
                "expected_units": f"{exp_u:.3f}",
                "sample_days": len(wk_samples),
            }
        )
        cur_d += timedelta(days=1)

    observed_cnt = len(observed_days)
    if observed_cnt > 0:
        avg_o = _q_money(
            sum((Decimal(s[0]) for s in observed_days), Decimal("0")) / Decimal(observed_cnt)
        )
        avg_r = _q_money(
            sum((s[1] for s in observed_days), Decimal("0")) / Decimal(observed_cnt)
        )
        avg_u = _q_money(
            sum((Decimal(s[2]) for s in observed_days), Decimal("0")) / Decimal(observed_cnt)
        )
    else:
        avg_o = avg_r = avg_u = ZERO_MONEY

    prior_ref: dict[str, object] = {
        "lookback_days": lookback_days,
        "observed_prior_days": observed_cnt,
        "window_before_utc": start_utc.isoformat(),
        "prior_daily_avg_orders": f"{avg_o:.3f}",
        "prior_daily_avg_revenue_yer": f"{avg_r:.3f}",
        "prior_daily_avg_units": f"{avg_u:.3f}",
        "data_freshness_at": _ensure_utc(data_freshness_at).isoformat() if data_freshness_at else None,
    }
    confidence = (
        "OK"
        if observed_cnt >= MIN_PRE_PROMO_OBSERVED_DAYS and all_weekdays_covered
        else "INSUFFICIENT_DATA"
    )
    return (
        _q_money(total_orders),
        _q_money(total_revenue),
        _q_money(total_units),
        daily_points,
        prior_ref,
        confidence,
    )


def _expected_until(
    snapshot: PromotionBaselineSnapshot, *, starts_at: datetime, through: datetime
) -> tuple[Decimal, Decimal, Decimal]:
    """Orders, revenue and units expected in the compared time only. A part of a day counts as that part."""
    if not snapshot.daily_baseline_json:
        return (
            _q_money(snapshot.baseline_orders_expected),
            _q_money(snapshot.baseline_revenue_yer_expected),
            _q_money(snapshot.baseline_units_expected),
        )
    orders = revenue = units = Decimal("0")
    for point in snapshot.daily_baseline_json:
        day_start = datetime.combine(date.fromisoformat(str(point["date_local"])), time.min, YEMEN_TIMEZONE)
        covered = min(through, day_start + timedelta(days=1)) - max(starts_at, day_start)
        minutes = max(0, round(covered.total_seconds() / 60))
        # An offer that ends at 23:59 covers the whole day.
        share = Decimal(1) if minutes >= 1439 else Decimal(minutes) / Decimal(1440)
        orders += Decimal(str(point["expected_orders"])) * share
        revenue += Decimal(str(point["expected_revenue_yer"])) * share
        units += Decimal(str(point["expected_units"])) * share
    return _q_money(orders), _q_money(revenue), _q_money(units)


def _snapshot_to_dto(
    row: PromotionBaselineSnapshot, *, already_frozen: bool = False
) -> FrozenBaselineSnapshotDTO:
    daily_pts = [
        DailyBaselinePointDTO(
            date_local=str(pt["date_local"]),
            weekday=int(pt["weekday"]),
            expected_orders=Decimal(str(pt["expected_orders"])),
            expected_revenue_yer=Decimal(str(pt["expected_revenue_yer"])),
            expected_units=Decimal(str(pt["expected_units"])),
            sample_days=int(pt["sample_days"]),
        )
        for pt in (row.daily_baseline_json or [])
    ]
    return FrozenBaselineSnapshotDTO(
        id=row.id,
        branch_id=row.branch_id,
        promotion_id=row.promotion_id,
        integration_id=row.integration_id,
        menu_item_id=row.menu_item_id,
        baseline_model=row.baseline_model,
        campaign_starts_at=_ensure_utc(row.campaign_starts_at),
        campaign_ends_at=_ensure_utc(row.campaign_ends_at),
        frozen_at=_ensure_utc(row.frozen_at),
        baseline_orders_expected=_q_money(row.baseline_orders_expected),
        baseline_revenue_yer_expected=_q_money(row.baseline_revenue_yer_expected),
        baseline_units_expected=_q_money(row.baseline_units_expected),
        prior_weeks_reference=dict(row.prior_weeks_reference_json or {}),
        daily_baseline=daily_pts,
        data_freshness_at=_ensure_utc(row.data_freshness_at) if row.data_freshness_at else None,
        confidence_status=row.confidence_status,  # type: ignore[arg-type]
        notes=row.notes,
        already_frozen=already_frozen,
    )


_promo_analyses = AnalysisCache(max_entries=14)


class PromoIntelligenceService:
    """Margin Guardrail, Capability Matrix, Rules-First v1 & Frozen Baseline Impact (`Slice M3`)."""

    def __init__(
        self,
        *,
        adapter_registry: OutboundAdapterRegistry = DEFAULT_OUTBOUND_ADAPTER_REGISTRY,
    ) -> None:
        self._registry = adapter_registry

    async def _assert_role_and_branch(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        allowed_roles: frozenset[str],
        branch_id: Optional[uuid.UUID],
    ) -> Optional[Branch]:
        if principal.role not in allowed_roles:
            raise PromoAccessDeniedError(
                f"Operation restricted to {sorted(allowed_roles)}."
            )
        if branch_id is None:
            return None
        if principal.role == "BRANCH_SUPERVISOR" and branch_id not in principal.assigned_branch_ids:
            raise PromoAccessDeniedError("Branch is outside assigned supervisor scope.")
        branch = await db.scalar(
            select(Branch).where(
                Branch.tenant_id == principal.tenant_id,
                Branch.id == branch_id,
                Branch.is_active.is_(True),
            )
        )
        if branch is None:
            raise PromoAccessDeniedError("Branch not accessible or inactive.")
        return branch

    async def preview_guardrail(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        discount_type: str,
        discount_value: Decimal,
        currency: Optional[str],
        item_ids: Sequence[uuid.UUID],
        integration_ids: Sequence[uuid.UUID],
        starts_at: Optional[datetime] = None,
        ends_at: Optional[datetime] = None,
        branch_id: Optional[uuid.UUID] = None,
        now: Optional[datetime] = None,
    ) -> PromoGuardrailPreviewResponse:
        await self._assert_role_and_branch(
            db, principal=principal, allowed_roles=READ_ALLOWED_ROLES, branch_id=branch_id
        )
        now_utc = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
        is_scheduled = bool(starts_at is not None and _ensure_utc(starts_at) > now_utc + timedelta(minutes=5))
        tid = principal.tenant_id

        unique_item_ids = sorted(set(item_ids), key=str)
        unique_int_ids = sorted(set(integration_ids), key=str)

        menu_rows = (
            await db.scalars(
                select(MenuItem).where(
                    MenuItem.tenant_id == tid,
                    MenuItem.id.in_(unique_item_ids),
                )
            )
        ).all()
        menu_by_id = {m.id: m for m in menu_rows}
        if not menu_by_id:
            raise PromoNotFoundError("No matching menu items found inside tenant scope.")

        int_rows = (
            await db.execute(
                select(Integration.id, DeliveryPartner.code, DeliveryPartner.name)
                .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
                .where(
                    Integration.tenant_id == tid,
                    Integration.id.in_(unique_int_ids),
                    Integration.is_active.is_(True),
                    DeliveryPartner.is_active.is_(True),
                )
            )
        ).all()
        if not int_rows:
            raise PromoNotFoundError("No matching active partner integrations found.")

        partner_caps: dict[uuid.UUID, PartnerPromoCapabilityDTO] = {}
        cap_list: list[PartnerPromoCapabilityDTO] = []
        for r in int_rows:
            dto = evaluate_partner_promo_capability(
                integration_id=r.id,
                source_code=r.code,
                source_name=r.name,
                is_scheduled=is_scheduled,
                registry=self._registry,
            )
            partner_caps[r.id] = dto
            cap_list.append(dto)

        # Load unit economics, category margins, partner overrides, commissions, and agreements
        iue_rows = (
            await db.scalars(
                select(ItemUnitEconomics).where(
                    ItemUnitEconomics.tenant_id == tid,
                    ItemUnitEconomics.menu_item_id.in_(list(menu_by_id.keys())),
                )
            )
        ).all()
        iue_by_item = {r.menu_item_id: r for r in iue_rows}

        cat_rows = (
            await db.scalars(
                select(CategoryMarginDefault).where(CategoryMarginDefault.tenant_id == tid)
            )
        ).all()
        cmd_by_cat = {r.category_id: r.default_margin_pct for r in cat_rows}

        pp_rows = (
            await db.scalars(
                select(MenuItemPartnerPrice).where(
                    MenuItemPartnerPrice.tenant_id == tid,
                    MenuItemPartnerPrice.menu_item_id.in_(list(menu_by_id.keys())),
                    MenuItemPartnerPrice.integration_id.in_(list(partner_caps.keys())),
                )
            )
        ).all()
        pp_map = {(r.menu_item_id, r.integration_id): r for r in pp_rows}

        pct_rows = (
            await db.scalars(
                select(PartnerCommissionTerm).where(
                    PartnerCommissionTerm.tenant_id == tid,
                    PartnerCommissionTerm.integration_id.in_(list(partner_caps.keys())),
                )
            )
        ).all()
        terms_by_int: dict[uuid.UUID, list[PartnerCommissionTerm]] = defaultdict(list)
        for t in pct_rows:
            terms_by_int[t.integration_id].append(t)

        sa_rows = (
            await db.scalars(
                select(SettlementAgreement).where(
                    SettlementAgreement.tenant_id == tid,
                    SettlementAgreement.integration_id.in_(list(partner_caps.keys())),
                    SettlementAgreement.enabled.is_(True),
                )
            )
        ).all()
        sa_by_int = {s.integration_id: s for s in sa_rows}

        # Map text category -> MenuCategory.id if MenuItem.category_id is absent
        cat_meta_rows = (
            await db.scalars(
                select(MenuCategory).where(MenuCategory.tenant_id == tid)
            )
        ).all()
        cat_id_by_name = {c.name_ar: c.id for c in cat_meta_rows}

        out_lines: list[PromoGuardrailLineDTO] = []
        computed_lines: list[ComputedGuardrailLine] = []
        safe_cnt = blocked_cnt = review_cnt = 0

        for mid in sorted(menu_by_id.keys(), key=str):
            item = menu_by_id[mid]
            iue = iue_by_item.get(mid)
            cat_id = getattr(item, "category_id", None) or (
                cat_id_by_name.get(item.category) if item.category else None
            )
            cat_margin = cmd_by_cat.get(cat_id) if cat_id is not None else None
            base_price = getattr(item, "base_price", None) or ZERO_MONEY
            item_curr = getattr(item, "currency", None) or "YER"

            for r in int_rows:
                pp = pp_map.get((mid, r.id))
                eff_price = (
                    pp.override_price if pp is not None and pp.override_price is not None else base_price
                )
                eff_curr = pp.currency if pp is not None and pp.currency else item_curr
                comm = resolve_partner_commission(
                    terms=terms_by_int.get(r.id, []),
                    agreement=sa_by_int.get(r.id),
                    as_of=now_utc,
                )
                res = compute_margin_guardrail_line(
                    effective_price_yer=Decimal(eff_price),
                    item_currency=str(eff_curr),
                    discount_type=discount_type,
                    discount_value=discount_value,
                    discount_currency=currency,
                    item_cost_yer=iue.estimated_cost_yer if iue is not None else None,
                    item_margin_override_pct=iue.margin_override_pct if iue is not None else None,
                    category_default_margin_pct=cat_margin,
                    commission_rate=comm.commission_rate,
                    commission_source=comm.commission_source,
                    calculation_basis=comm.calculation_basis,
                )
                computed_lines.append(res)
                if res.guardrail_status == "MARGIN_SAFE":
                    safe_cnt += 1
                elif res.guardrail_status == "BLOCKED_NEGATIVE_MARGIN":
                    blocked_cnt += 1
                else:
                    review_cnt += 1
                cap = partner_caps[r.id]
                out_lines.append(
                    PromoGuardrailLineDTO(
                        menu_item_id=mid,
                        internal_sku=item.internal_sku,
                        canonical_name_ar=item.canonical_name_ar,
                        integration_id=r.id,
                        source_code=r.code,
                        source_name=r.name,
                        currency=str(eff_curr),
                        effective_price_yer=_q_money(Decimal(eff_price)),
                        discount_amount_yer=res.discount_amount_yer,
                        discounted_price_yer=res.discounted_price_yer,
                        estimated_cost_yer=res.estimated_cost_yer,
                        cost_source=res.cost_source,
                        commission_rate=res.commission_rate,
                        commission_source=res.commission_source,
                        allocated_commission_yer=res.allocated_commission_yer,
                        post_discount_contribution_yer=res.post_discount_contribution_yer,
                        post_discount_margin_pct=res.post_discount_margin_pct,
                        guardrail_status=res.guardrail_status,
                        capability_supported=cap.capability_supported,
                        missing_inputs=res.missing_inputs,
                        reason_ar=res.reason_ar,
                    )
                )

        return PromoGuardrailPreviewResponse(
            guardrail_status=aggregate_guardrail_status(computed_lines),
            has_unsupported_partner=any(not c.capability_supported for c in cap_list),
            safe_count=safe_cnt,
            blocked_count=blocked_cnt,
            review_required_count=review_cnt,
            requires_human_approval=True,
            conservative_assumption_ar=CONSERVATIVE_BEARER_ASSUMPTION_AR,
            partner_capabilities=cap_list,
            items=out_lines,
            evaluated_at=now_utc,
        )

    async def freeze_promotion_baseline(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        promotion_id: uuid.UUID,
        branch_id: uuid.UUID,
        integration_id: Optional[uuid.UUID] = None,
        menu_item_id: Optional[uuid.UUID] = None,
        notes: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> FrozenBaselineSnapshotDTO:
        await self._assert_role_and_branch(
            db, principal=principal, allowed_roles=FREEZE_ALLOWED_ROLES, branch_id=branch_id
        )
        tid = principal.tenant_id
        now_utc = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)

        promo = await db.scalar(
            select(Promotion).where(
                Promotion.tenant_id == tid,
                Promotion.id == promotion_id,
            )
        )
        if promo is None:
            raise PromoNotFoundError("Promotion not found.")

        # Idempotent: return existing immutable snapshot verbatim without recalculating
        existing = await db.scalar(
            select(PromotionBaselineSnapshot).where(
                PromotionBaselineSnapshot.tenant_id == tid,
                PromotionBaselineSnapshot.promotion_id == promotion_id,
            )
        )
        if existing is not None:
            return _snapshot_to_dto(existing, already_frozen=True)

        # Resolve scope strictly before campaign start (zero campaign-period leakage)
        cutoff_utc = min(_ensure_utc(promo.starts_at), now_utc)
        # Finished days only: a day that has just begun would lower what is expected.
        cutoff_day = cutoff_utc.astimezone(YEMEN_TIMEZONE).date()
        lookback_end = datetime.combine(cutoff_day, time.min, YEMEN_TIMEZONE)
        lookback_start = lookback_end - timedelta(days=PRE_PROMO_LOOKBACK_DAYS)

        promo_item_ids = list(
            (
                await db.scalars(
                    select(PromotionItem.menu_item_id).where(
                        PromotionItem.tenant_id == tid,
                        PromotionItem.promotion_id == promotion_id,
                    )
                )
            ).all()
        )
        promo_int_ids = list(
            (
                await db.scalars(
                    select(PromotionIntegration.integration_id).where(
                        PromotionIntegration.tenant_id == tid,
                        PromotionIntegration.promotion_id == promotion_id,
                    )
                )
            ).all()
        )
        target_int_ids = [integration_id] if integration_id else promo_int_ids
        target_item_ids = [menu_item_id] if menu_item_id else promo_item_ids

        stmt = (
            select(
                Order.id,
                Order.placed_at,
                Order.subtotal_amount,
                Order.total_amount,
                Order.delivery_fee,
            )
            .join(
                OrderOperationsState,
                (OrderOperationsState.tenant_id == Order.tenant_id)
                & (OrderOperationsState.order_id == Order.id),
            )
            .where(
                Order.tenant_id == tid,
                Order.branch_id == branch_id,
                OrderOperationsState.operational_status == "HANDED_TO_COURIER",
                Order.placed_at >= lookback_start,
                Order.placed_at < lookback_end,
            )
        )
        if target_int_ids:
            stmt = stmt.where(Order.integration_id.in_(target_int_ids))

        orders = (await db.execute(stmt)).all()
        order_ids = [r.id for r in orders]
        units_by_order: dict[uuid.UUID, int] = defaultdict(int)
        rev_by_order: dict[uuid.UUID, Decimal] = {}

        if order_ids:
            line_stmt = select(OrderItem.order_id, OrderItem.menu_item_id, OrderItem.quantity, OrderItem.line_total).where(
                OrderItem.tenant_id == tid,
                OrderItem.order_id.in_(order_ids),
            )
            if target_item_ids:
                line_stmt = line_stmt.where(OrderItem.menu_item_id.in_(target_item_ids))
            lines = (await db.execute(line_stmt)).all()
            item_rev_sum: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO_MONEY)
            for l_oid, _l_mid, l_qty, l_tot in lines:
                units_by_order[l_oid] += int(l_qty)
                if l_tot is not None:
                    item_rev_sum[l_oid] += Decimal(l_tot)
            for r in orders:
                if target_item_ids:
                    rev_by_order[r.id] = _q_money(item_rev_sum.get(r.id, ZERO_MONEY))
                else:
                    # Strictly exclude delivery_fee from restaurant sales!
                    base_rev = (
                        Decimal(r.subtotal_amount)
                        if r.subtotal_amount is not None
                        else max(ZERO_MONEY, Decimal(r.total_amount or 0) - Decimal(r.delivery_fee or 0))
                    )
                    rev_by_order[r.id] = _q_money(base_rev)

        daily_metrics: dict[date, tuple[int, Decimal, int]] = {}
        latest_freshness: Optional[datetime] = None
        for r in orders:
            p_utc = _ensure_utc(r.placed_at)
            d_loc = p_utc.astimezone(YEMEN_TIMEZONE).date()
            if d_loc >= cutoff_day:
                continue
            # A working day without a sale of these dishes is a zero, not a missing day.
            daily_metrics.setdefault(d_loc, (0, ZERO_MONEY, 0))
            if target_item_ids and units_by_order.get(r.id, 0) == 0:
                continue
            if latest_freshness is None or p_utc > latest_freshness:
                latest_freshness = p_utc
            prev_o, prev_r, prev_u = daily_metrics[d_loc]
            daily_metrics[d_loc] = (
                prev_o + 1,
                _q_money(prev_r + rev_by_order.get(r.id, ZERO_MONEY)),
                prev_u + units_by_order.get(r.id, 0),
            )

        exp_orders, exp_rev, exp_units, daily_json, prior_ref, conf_status = (
            compute_seasonal_naive_baseline(
                campaign_starts_at=promo.starts_at,
                campaign_ends_at=promo.ends_at,
                pre_promo_daily_metrics=daily_metrics,
                data_freshness_at=latest_freshness,
                lookback_days=PRE_PROMO_LOOKBACK_DAYS,
            )
        )

        snapshot = PromotionBaselineSnapshot(
            id=uuid.uuid4(),
            tenant_id=tid,
            branch_id=branch_id,
            promotion_id=promotion_id,
            integration_id=integration_id,
            menu_item_id=menu_item_id,
            baseline_model="SeasonalNaive(7)",
            campaign_starts_at=_ensure_utc(promo.starts_at),
            campaign_ends_at=_ensure_utc(promo.ends_at),
            frozen_at=now_utc,
            frozen_by_user_id=principal.user_id,
            baseline_orders_expected=exp_orders,
            baseline_revenue_yer_expected=exp_rev,
            baseline_units_expected=exp_units,
            prior_weeks_reference_json=prior_ref,
            daily_baseline_json=daily_json,
            data_freshness_at=latest_freshness,
            confidence_status=conf_status,
            notes=notes,
        )
        db.add(snapshot)
        try:
            await db.flush()
        except IntegrityError:
            await db.rollback()
            reread = await db.scalar(
                select(PromotionBaselineSnapshot).where(
                    PromotionBaselineSnapshot.tenant_id == tid,
                    PromotionBaselineSnapshot.promotion_id == promotion_id,
                )
            )
            if reread is not None:
                return _snapshot_to_dto(reread, already_frozen=True)
            raise
        return _snapshot_to_dto(snapshot, already_frozen=False)

    async def get_promotion_impact(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        promotion_id: uuid.UUID,
        branch_id: Optional[uuid.UUID] = None,
        now: Optional[datetime] = None,
    ) -> PromotionImpactResponse:
        await self._assert_role_and_branch(
            db, principal=principal, allowed_roles=READ_ALLOWED_ROLES, branch_id=branch_id
        )
        tid = principal.tenant_id
        now_utc = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)

        promo = await db.scalar(
            select(Promotion).where(
                Promotion.tenant_id == tid,
                Promotion.id == promotion_id,
            )
        )
        if promo is None:
            raise PromoNotFoundError("Promotion not found.")

        snap = await db.scalar(
            select(PromotionBaselineSnapshot).where(
                PromotionBaselineSnapshot.tenant_id == tid,
                PromotionBaselineSnapshot.promotion_id == promotion_id,
            )
        )
        starts_utc = _ensure_utc(promo.starts_at)
        ends_utc = _ensure_utc(promo.ends_at)
        ongoing = now_utc < ends_utc
        # While the offer runs, only its finished days are compared, with the same days of the baseline.
        last_midnight = datetime.combine(now_utc.astimezone(YEMEN_TIMEZONE).date(), time.min, YEMEN_TIMEZONE)
        through_utc = max(starts_utc, last_midnight.astimezone(timezone.utc)) if ongoing else ends_utc

        limitations = [
            ESTIMATED_UPLIFT_DISCLAIMER_AR,
            CONSERVATIVE_BEARER_ASSUMPTION_AR,
            "قد تتأثر المقارنة بعوامل موسمية أو خارجية غير ممثّلة في التوقع الأساسي.",
        ]
        if ongoing:
            limitations.append("الحملة لا تزال جارية؛ المقارنة حتى نهاية يوم أمس فقط، وتبدأ بعد اكتمال أول يوم.")

        if snap is None:
            return PromotionImpactResponse(
                promotion_id=promotion_id,
                promotion_title_ar=promo.title_ar,
                branch_id=branch_id,
                baseline_status="BASELINE_NOT_FROZEN",
                causal_disclaimer_ar=ESTIMATED_UPLIFT_DISCLAIMER_AR,
                limitations_ar=[
                    *limitations,
                    "لم تُجمّد لقطة التوقع الأساسي قبل هذا العرض بعد؛ لا يمكن قياس الأثر دون خط أساس مجمّد.",
                ],
                campaign_starts_at=starts_utc,
                campaign_ends_at=ends_utc,
                comparison_through_utc=through_utc,
                is_campaign_ongoing=ongoing,
                evaluated_at=now_utc,
            )

        if (
            principal.role == "BRANCH_SUPERVISOR"
            and snap.branch_id not in principal.assigned_branch_ids
        ):
            raise PromoAccessDeniedError("Frozen baseline branch is outside supervisor scope.")

        promo_item_ids = list(
            (
                await db.scalars(
                    select(PromotionItem.menu_item_id).where(
                        PromotionItem.tenant_id == tid,
                        PromotionItem.promotion_id == promotion_id,
                    )
                )
            ).all()
        )
        promo_int_ids = list(
            (
                await db.scalars(
                    select(PromotionIntegration.integration_id).where(
                        PromotionIntegration.tenant_id == tid,
                        PromotionIntegration.promotion_id == promotion_id,
                    )
                )
            ).all()
        )
        target_int_ids = [snap.integration_id] if snap.integration_id else promo_int_ids
        target_item_ids = [snap.menu_item_id] if snap.menu_item_id else promo_item_ids

        stmt = (
            select(
                Order.id,
                Order.subtotal_amount,
                Order.total_amount,
                Order.delivery_fee,
            )
            .join(
                OrderOperationsState,
                (OrderOperationsState.tenant_id == Order.tenant_id)
                & (OrderOperationsState.order_id == Order.id),
            )
            .where(
                Order.tenant_id == tid,
                Order.branch_id == snap.branch_id,
                OrderOperationsState.operational_status == "HANDED_TO_COURIER",
                Order.placed_at >= starts_utc,
                Order.placed_at < through_utc if ongoing else Order.placed_at <= through_utc,
            )
        )
        if target_int_ids:
            stmt = stmt.where(Order.integration_id.in_(target_int_ids))

        actual_orders_rows = (await db.execute(stmt)).all()
        actual_oids = [r.id for r in actual_orders_rows]
        actual_orders_cnt = 0
        actual_rev = ZERO_MONEY
        actual_units = 0

        if actual_oids:
            line_stmt = select(OrderItem.order_id, OrderItem.quantity, OrderItem.line_total).where(
                OrderItem.tenant_id == tid,
                OrderItem.order_id.in_(actual_oids),
            )
            if target_item_ids:
                line_stmt = line_stmt.where(OrderItem.menu_item_id.in_(target_item_ids))
            lines = (await db.execute(line_stmt)).all()
            matching_oids: set[uuid.UUID] = set()
            line_rev_by_oid: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO_MONEY)
            for l_oid, l_qty, l_tot in lines:
                matching_oids.add(l_oid)
                actual_units += int(l_qty)
                if l_tot is not None:
                    line_rev_by_oid[l_oid] += Decimal(l_tot)
            if target_item_ids:
                actual_orders_cnt = len(matching_oids)
                actual_rev = _q_money(sum(line_rev_by_oid.values(), ZERO_MONEY))
            else:
                actual_orders_cnt = len(actual_orders_rows)
                for r in actual_orders_rows:
                    base_rev = (
                        Decimal(r.subtotal_amount)
                        if r.subtotal_amount is not None
                        else max(ZERO_MONEY, Decimal(r.total_amount or 0) - Decimal(r.delivery_fee or 0))
                    )
                    actual_rev += _q_money(base_rev)
                actual_rev = _q_money(actual_rev)

        exp_orders, exp_rev, exp_units = _expected_until(snap, starts_at=starts_utc, through=through_utc)

        uplift_o = _q_money(Decimal(actual_orders_cnt) - exp_orders)
        uplift_r = _q_money(actual_rev - exp_rev)
        uplift_u = _q_money(Decimal(actual_units) - exp_units)

        eval_status = "OK" if snap.confidence_status == "OK" else "INSUFFICIENT_DATA"
        if eval_status == "INSUFFICIENT_DATA":
            limitations.append(
                "التوقع الأساسي المجمّد موسوم بـ INSUFFICIENT_DATA لقلة التاريخ المتاح قبل العرض."
            )

        return PromotionImpactResponse(
            promotion_id=promotion_id,
            promotion_title_ar=promo.title_ar,
            branch_id=snap.branch_id,
            baseline_status=eval_status,  # type: ignore[arg-type]
            causal_disclaimer_ar=ESTIMATED_UPLIFT_DISCLAIMER_AR,
            limitations_ar=limitations,
            campaign_starts_at=starts_utc,
            campaign_ends_at=ends_utc,
            comparison_through_utc=through_utc,
            is_campaign_ongoing=ongoing,
            baseline_snapshot=_snapshot_to_dto(snap, already_frozen=True),
            actual_orders_handed_over=actual_orders_cnt,
            actual_revenue_yer=actual_rev,
            actual_units_sold=actual_units,
            estimated_orders_uplift=uplift_o,
            estimated_orders_uplift_pct=_pct_delta(Decimal(actual_orders_cnt), exp_orders),
            estimated_revenue_uplift_yer=uplift_r,
            estimated_revenue_uplift_pct=_pct_delta(actual_rev, exp_rev),
            estimated_units_uplift=uplift_u,
            estimated_units_uplift_pct=_pct_delta(Decimal(actual_units), exp_units),
            prior_weeks_comparison=dict(snap.prior_weeks_reference_json or {}),
            evaluated_at=now_utc,
        )

    async def build_rules_first_promo_signals(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        branch_id: uuid.UUID,
        now: datetime,
    ) -> list[DetectedActionSignal]:
        """
        Generates explainable `RULES_FIRST_V1` promotional recommendation cards for `Action Feed`
        using Ashraf's untouched `menu_intelligence` + `promo_recommender` modules (`IE-PRO-001/002`),
        strictly screened by `Margin Guardrail` and Partner `Capability Matrix`.
        - NEVER claims recommendations are Machine Learning (`ML`).
        - Strictly drops any `PROMOTION_REVIEW` discount marked `BLOCKED_NEGATIVE_MARGIN`.
        - Zero auto-creation or auto-publishing.
        """
        tid = principal.tenant_id
        now_utc = _ensure_utc(now)
        # Finished days only, like the forecasts.
        end_local = now_utc.astimezone(YEMEN_TIMEZONE).date() - timedelta(days=1)
        start_local = end_local - timedelta(days=179)
        start_utc = datetime.combine(start_local, datetime.min.time(), YEMEN_TIMEZONE).astimezone(
            timezone.utc
        )

        branch = await db.scalar(
            select(Branch).where(
                Branch.tenant_id == tid, Branch.id == branch_id, Branch.is_active.is_(True)
            )
        )
        if branch is None:
            return []

        bpm_exists = (
            select(BranchPartnerMapping.id)
            .where(
                BranchPartnerMapping.tenant_id == tid,
                BranchPartnerMapping.branch_id == branch_id,
                BranchPartnerMapping.integration_id == Integration.id,
                BranchPartnerMapping.is_active.is_(True),
            )
            .exists()
        )
        int_rows = (
            await db.execute(
                select(Integration.id, Integration.source_id, DeliveryPartner.code, DeliveryPartner.name)
                .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
                .where(
                    Integration.tenant_id == tid,
                    Integration.is_active.is_(True),
                    DeliveryPartner.is_active.is_(True),
                    bpm_exists,
                )
            )
        ).all()
        if not int_rows:
            return []

        menu_rows = (
            await db.scalars(
                select(MenuItem).where(MenuItem.tenant_id == tid, MenuItem.is_active.is_(True))
            )
        ).all()
        if not menu_rows:
            return []

        order_rows = (
            await db.execute(
                select(
                    Order.id,
                    Order.source_id,
                    Order.integration_id,
                    Order.external_order_id,
                    Order.placed_at,
                    Order.status,
                    Order.currency,
                    Order.total_amount,
                    Order.subtotal_amount,
                    Order.discount_total,
                    Order.delivery_fee,
                    Order.tax_total,
                    Order.has_quality_warning,
                    OrderOperationsState.operational_status,
                )
                .join(
                    OrderOperationsState,
                    (OrderOperationsState.tenant_id == Order.tenant_id)
                    & (OrderOperationsState.order_id == Order.id),
                )
                .where(
                    Order.tenant_id == tid,
                    Order.branch_id == branch_id,
                    Order.placed_at >= start_utc,
                )
                .order_by(Order.placed_at, Order.id)
            )
        ).all()
        if not order_rows:
            return []

        line_rows = (
            await db.execute(
                select(
                    OrderItem.id,
                    OrderItem.order_id,
                    OrderItem.line_no,
                    OrderItem.external_item_id,
                    OrderItem.item_name,
                    OrderItem.unit_price,
                    OrderItem.quantity,
                    OrderItem.line_total,
                    OrderItem.menu_item_id,
                )
                .join(Order, (Order.tenant_id == OrderItem.tenant_id) & (Order.id == OrderItem.order_id))
                .where(
                    OrderItem.tenant_id == tid,
                    Order.branch_id == branch_id,
                    Order.placed_at >= start_utc,
                )
                .order_by(OrderItem.order_id, OrderItem.line_no)
            )
        ).all()

        def analyse():
            lines_by_order: dict[uuid.UUID, list[OrderItemRecord]] = defaultdict(list)
            menu_id_set = {str(m.id) for m in menu_rows}
            for l in line_rows:
                mid_str = str(l.menu_item_id) if l.menu_item_id is not None and str(l.menu_item_id) in menu_id_set else None
                lines_by_order[l.order_id].append(
                    OrderItemRecord(
                        item_id=str(l.id),
                        tenant_id=str(tid),
                        order_id=str(l.order_id),
                        line_no=int(l.line_no),
                        external_item_id=l.external_item_id,
                        item_name=l.item_name,
                        unit_price_yer=max(0, int(round(Decimal(l.unit_price or 0)))),
                        quantity=max(1, int(l.quantity)),
                        line_total_yer=max(0, int(round(Decimal(l.line_total or 0)))),
                        menu_item_id=mid_str,
                    )
                )

            partners_dict = {
                str(r.source_id): PartnerRecord(source_id=str(r.source_id), name=r.name, code=r.code)
                for r in int_rows
            }
            menu_dict = {
                str(m.id): MenuItemRecord(
                    menu_item_id=str(m.id),
                    tenant_id=str(tid),
                    internal_sku=m.internal_sku,
                    canonical_name_ar=m.canonical_name_ar,
                    canonical_name_en=m.canonical_name_en,
                    category=m.category,
                    is_active=bool(m.is_active),
                )
                for m in menu_rows
            }
            order_records: list[OrderRecord] = []
            seen_keys: set[tuple[str, str, str]] = set()
            for r in order_rows:
                key = (str(r.source_id), str(r.integration_id), r.external_order_id)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                p_utc = _ensure_utc(r.placed_at)
                loc_d = p_utc.astimezone(YEMEN_TIMEZONE).date()
                if loc_d < start_local or loc_d > end_local or (r.currency or "YER") != "YER":
                    continue
                order_records.append(
                    OrderRecord(
                        order_id=str(r.id),
                        tenant_id=str(tid),
                        branch_id=str(branch_id),
                        source_id=str(r.source_id),
                        integration_id=str(r.integration_id),
                        external_order_id=r.external_order_id,
                        placed_at_utc=p_utc,
                        local_date=loc_d,
                        status=r.status,
                        currency=r.currency or "YER",
                        total_amount_yer=max(0, int(round(Decimal(r.total_amount or 0)))),
                        subtotal_amount_yer=max(0, int(round(Decimal(r.subtotal_amount or 0)))),
                        discount_total_yer=max(0, int(round(Decimal(r.discount_total or 0)))),
                        delivery_fee_yer=max(0, int(round(Decimal(r.delivery_fee or 0)))),
                        tax_total_yer=max(0, int(round(Decimal(r.tax_total or 0)))),
                        has_quality_warning=bool(r.has_quality_warning),
                        items=tuple(lines_by_order.get(r.id, ())),
                        operational_status=r.operational_status,
                        cashier_lifecycle=True,
                    )
                )

            if not order_records:
                return ()

            dataset = TenantAnalyticsDataset(
                tenant_id=str(tid),
                tenant_name=branch.name,
                tenant_slug=str(branch.code),
                branch_ids_filter=(str(branch_id),),
                start_local_date=start_local,
                end_local_date=end_local,
                branches={
                    str(branch_id): BranchRecord(
                        branch_id=str(branch_id),
                        tenant_id=str(tid),
                        name=branch.name,
                        code=branch.code,
                        city=getattr(branch, "city", None) or "",
                        is_active=True,
                    )
                },
                partners=partners_dict,
                menu_items=menu_dict,
                orders=tuple(order_records),
            )
            menu_report: MenuIntelligenceReport = analyze_menu_intelligence(dataset)
            return generate_promo_recommendations(menu_report).recommendations

        menu_key = [
            (m.id, m.internal_sku, m.canonical_name_ar, m.canonical_name_en, m.category, m.is_active) for m in menu_rows
        ]
        recommendations = await _promo_analyses.get(
            (tid, branch_id, branch.name, branch.code, branch.city, start_local, end_local),
            (int_rows, menu_key, order_rows, line_rows),
            analyse,
        )

        int_ids = [r.id for r in int_rows]
        available_ids = {str(m.id) for m in menu_rows if m.is_available}
        signals: list[DetectedActionSignal] = []

        for rec in recommendations:
            if rec.action_type not in ("PROMOTION_REVIEW", "BUNDLE_OFFER", "VISIBILITY_CAMPAIGN"):
                continue
            dish_ids = [rec.target_menu_item_id]
            if rec.action_type == "BUNDLE_OFFER" and rec.paired_menu_item_id:
                dish_ids.append(rec.paired_menu_item_id)
            if not available_ids.issuperset(dish_ids):
                continue  # Customers cannot order it now, so an offer on it helps nobody.
            item_uuid = uuid.UUID(rec.target_menu_item_id)
            is_discount = rec.action_type in ("PROMOTION_REVIEW", "BUNDLE_OFFER")
            suggested_pct = DEFAULT_PROMO_REVIEW_DISCOUNT_PCT if is_discount else Decimal("0.000")

            if is_discount:
                preview = await self.preview_guardrail(
                    db,
                    principal=principal,
                    discount_type="PERCENTAGE",
                    discount_value=suggested_pct,
                    currency="YER",
                    item_ids=[uuid.UUID(i) for i in dish_ids],
                    integration_ids=int_ids,
                    branch_id=branch_id,
                    now=now_utc,
                )
                # MANDATORY: Hard-block any discount recommendation with negative margin!
                if preview.guardrail_status == "BLOCKED_NEGATIVE_MARGIN":
                    continue
                supported_partners = [
                    c.source_name for c in preview.partner_capabilities if c.capability_supported
                ]
                unsupported_partners = [
                    c.source_name for c in preview.partner_capabilities if not c.capability_supported
                ]
                if not supported_partners:
                    continue
                guardrail_status = preview.guardrail_status
            else:
                guardrail_status = "MARGIN_SAFE"
                supported_partners = [r.name for r in int_rows]
                unsupported_partners = []

            ev_hash = compute_evidence_hash(
                ENGINE_TYPE_RULES_FIRST_V1,
                rec.rule_code,
                rec.target_menu_item_id,
                guardrail_status,
                int(round(rec.priority_score)),
            )
            signals.append(
                DetectedActionSignal(
                    decision_type="PROMO_RECOMMENDATION",
                    source_type=ENGINE_TYPE_RULES_FIRST_V1,
                    fingerprint_key=f"promo_rf1:{branch_id}:{rec.target_menu_item_id}:{rec.rule_code}",
                    evidence_hash=ev_hash,
                    priority_score=round(min(85.0, max(35.0, rec.priority_score)), 2),
                    title_ar=(
                        f"اجمع {rec.target_name_ar} و{rec.paired_name_ar} في باقة"
                        if len(dish_ids) > 1
                        else f"جرّب عرضًا على {rec.target_name_ar}"
                        if is_discount
                        else f"أبرز {rec.target_name_ar} في التطبيقات"
                    ),
                    summary_ar=f"{rec.reason_ar} — تتطلب موافقة قبل النشر." if is_discount else rec.reason_ar,
                    reason_ar=rec.reason_ar,
                    expected_impact_ar=(
                        "تُعدّ توصية قواعدية لتحسين الطلب أو السلة ضمن حاجز الهامش التحفظي؛ لا يُنشر أي عرض تلقائيًا."
                    ),
                    target_route="/catalog/promotions" if is_discount else "/catalog/items",
                    target_entity_type="MENU_ITEM",
                    target_entity_id=item_uuid,
                    payload_json={
                        "engine_type": ENGINE_TYPE_RULES_FIRST_V1,
                        "is_ml": False,
                        "rule_code": rec.rule_code,
                        "action_type": rec.action_type,
                        "guardrail_status": guardrail_status,
                        "conservative_assumption_ar": CONSERVATIVE_BEARER_ASSUMPTION_AR,
                        "suggested_discount_type": "PERCENTAGE" if is_discount else None,
                        "suggested_discount_value": f"{suggested_pct:.3f}" if is_discount else None,
                        "supported_partners": supported_partners,
                        "unsupported_partners": unsupported_partners,
                        "suggested_time_window": rec.suggested_time_window,
                        "requires_human_approval": True,
                        "evidence_metrics": rec.evidence_metrics,
                    },
                )
            )
            if len(signals) >= 6:
                break

        return signals


default_promo_intelligence_service = PromoIntelligenceService()
