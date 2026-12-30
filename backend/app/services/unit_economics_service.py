"""
ORDURA Unit Economics, Commission Terms & Margin Protection Service (`Slice M2a`).

Implements `ORD-IE-REQ-001 v0.3` requirements `IE-UE-001`, `IE-UE-002`, `IE-UE-003`, `IE-UE-005`:
- Pure `Decimal` arithmetic (`0.001` YER quantization via `ROUND_HALF_UP`, zero binary floats).
- Strictly excludes `delivery_fee` from restaurant item sales at all times.
- Never fabricates profit margins or costs: returns `UNAVAILABLE` with exact `missing_inputs`
  whenever cost/margin or partner commission is absent.
- Cost precedence: `ITEM_COST` -> `ITEM_MARGIN_OVERRIDE` -> `CATEGORY_DEFAULT_MARGIN` -> `UNAVAILABLE`.
- Commission precedence: active `partner_commission_terms` -> enabled `settlement_agreements`
  (`rate / 100`, basis `RESTAURANT_SALES_EXCL_DELIVERY`) -> `UNAVAILABLE`.
- Read-only `Price Override` suggestions for `NEGATIVE_MARGIN` (`<= 0`) or `WEAK_MARGIN` (`< 10%`);
  NEVER mutates `menu_items` or `menu_item_partner_prices`.
- Enforces strict tenant isolation + explicit `403` for `CASHIER` and `PLATFORM_SUPER_ADMIN`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.branch import Branch
from backend.app.models.branch_partner_mapping import BranchPartnerMapping
from backend.app.models.catalog_pricing_models import MenuCategory, MenuItemPartnerPrice
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.intelligence_models import (
    CategoryMarginDefault,
    ItemUnitEconomics,
    PartnerCommissionTerm,
)
from backend.app.models.menu_models import MenuItem
from backend.app.models.order_models import Order  # noqa: F401 (parity reference for item sales)
from backend.app.models.partner_integration import Integration
from backend.app.models.settlement_agreement import SettlementAgreement
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.schemas.unit_economics import (
    UNIT_ECONOMICS_DISCLAIMER_AR,
    CategoryMarginDefaultDTO,
    CommissionCalculationBasis,
    CommissionSource,
    CostSource,
    ItemPartnerContributionDTO,
    ItemUnitEconomicsDTO,
    MarginAlertLevel,
    PartnerCommissionTermDTO,
    PriceOverrideSuggestionDTO,
    UnitEconomicsOverviewResponse,
    UnitEconomicsPartnerSummaryDTO,
    UnitEconomicsSummaryDTO,
)

MONEY_QUANT = Decimal("0.001")
RATE_QUANT = Decimal("0.0001")
PCT_QUANT = Decimal("0.01")
ZERO_MONEY = Decimal("0.000")
HUNDRED = Decimal("100")

WEAK_MARGIN_THRESHOLD_PCT = Decimal("10.00")
TARGET_SUGGESTED_MARGIN_PCT = Decimal("15.00")
READ_ALLOWED_ROLES: frozenset[str] = frozenset({"RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"})
WRITE_ALLOWED_ROLES: frozenset[str] = frozenset({"RESTAURANT_ADMIN"})


class UnitEconomicsError(Exception):
    """Base error for unit economics service."""


class UnitEconomicsAccessDeniedError(UnitEconomicsError):
    """Raised when caller role or branch scope is denied (`403`)."""


class UnitEconomicsNotFoundError(UnitEconomicsError):
    """Raised when target item, category, or integration is missing (`404`)."""


class UnitEconomicsConflictError(UnitEconomicsError):
    """Raised when commission effective dates overlap or duplicate (`409`)."""


class UnitEconomicsValidationError(UnitEconomicsError):
    """Raised on invalid monetary or commission inputs (`422`)."""


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _q_money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def _q_rate(value: Decimal) -> Decimal:
    return value.quantize(RATE_QUANT, rounding=ROUND_HALF_UP)


def _q_pct(value: Decimal) -> Decimal:
    return value.quantize(PCT_QUANT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class ResolvedCost:
    estimated_cost_yer: Optional[Decimal]
    cost_source: CostSource
    source_margin_pct: Optional[Decimal] = None


@dataclass(frozen=True)
class ResolvedCommission:
    commission_rate: Optional[Decimal]
    commission_source: CommissionSource
    calculation_basis: Optional[CommissionCalculationBasis]


def resolve_unit_cost(
    *,
    eligible_item_price_yer: Decimal,
    item_cost_yer: Optional[Decimal],
    item_margin_override_pct: Optional[Decimal],
    category_default_margin_pct: Optional[Decimal],
) -> ResolvedCost:
    """
    Deterministic cost precedence (`IE-UE-002`):
    `ITEM_COST` -> `ITEM_MARGIN_OVERRIDE` -> `CATEGORY_DEFAULT_MARGIN` -> `UNAVAILABLE`.
    """
    price = _q_money(eligible_item_price_yer)
    if item_cost_yer is not None:
        return ResolvedCost(
            estimated_cost_yer=_q_money(item_cost_yer),
            cost_source="ITEM_COST",
        )
    if item_margin_override_pct is not None:
        cost_ratio = Decimal("1") - (item_margin_override_pct / HUNDRED)
        return ResolvedCost(
            estimated_cost_yer=_q_money(price * cost_ratio),
            cost_source="ITEM_MARGIN_OVERRIDE",
            source_margin_pct=_q_pct(item_margin_override_pct),
        )
    if category_default_margin_pct is not None:
        cost_ratio = Decimal("1") - (category_default_margin_pct / HUNDRED)
        return ResolvedCost(
            estimated_cost_yer=_q_money(price * cost_ratio),
            cost_source="CATEGORY_DEFAULT_MARGIN",
            source_margin_pct=_q_pct(category_default_margin_pct),
        )
    return ResolvedCost(estimated_cost_yer=None, cost_source="UNAVAILABLE")


def resolve_partner_commission(
    *,
    terms: list[PartnerCommissionTerm],
    agreement: Optional[SettlementAgreement],
    as_of: datetime,
) -> ResolvedCommission:
    """
    Deterministic commission precedence (`IE-UE-001`):
    1. Latest effective `partner_commission_terms` covering `as_of`.
    2. Enabled `settlement_agreements` row (`rate / 100`, `RESTAURANT_SALES_EXCL_DELIVERY`).
    3. `UNAVAILABLE`.
    """
    as_of_utc = _ensure_utc(as_of)
    matching = [
        t
        for t in terms
        if _ensure_utc(t.effective_from) <= as_of_utc
        and (t.effective_to is None or _ensure_utc(t.effective_to) > as_of_utc)
    ]
    if matching:
        matching.sort(
            key=lambda t: (
                _ensure_utc(t.effective_from),
                _ensure_utc(t.created_at) if t.created_at is not None else as_of_utc,
            ),
            reverse=True,
        )
        chosen = matching[0]
        return ResolvedCommission(
            commission_rate=_q_rate(chosen.commission_rate),
            commission_source="COMMISSION_TERMS",
            calculation_basis=chosen.calculation_basis,  # type: ignore[arg-type]
        )

    if agreement is not None and agreement.enabled:
        fraction = _q_rate(agreement.rate / HUNDRED)
        return ResolvedCommission(
            commission_rate=fraction,
            commission_source="SETTLEMENT_AGREEMENT_FALLBACK",
            calculation_basis="RESTAURANT_SALES_EXCL_DELIVERY",
        )

    return ResolvedCommission(
        commission_rate=None,
        commission_source="UNAVAILABLE",
        calculation_basis=None,
    )


def compute_item_partner_contribution(
    *,
    menu_item_id: uuid.UUID,
    internal_sku: str,
    canonical_name_ar: str,
    category_id: Optional[uuid.UUID],
    category_name_ar: Optional[str],
    integration_id: uuid.UUID,
    source_code: str,
    source_name: str,
    currency: str,
    eligible_item_price_yer: Decimal,
    price_source: str,
    resolved_cost: ResolvedCost,
    resolved_commission: ResolvedCommission,
    merchant_discount_share_yer: Decimal = ZERO_MONEY,
    weak_margin_threshold_pct: Decimal = WEAK_MARGIN_THRESHOLD_PCT,
    target_margin_pct: Decimal = TARGET_SUGGESTED_MARGIN_PCT,
) -> ItemPartnerContributionDTO:
    """
    Pure `Decimal` unit contribution formula (`IE-UE-003`, `IE-UE-005`):
    `estimated_contribution_yer = eligible_item_price - merchant_discount_share`
    `                             - allocated_partner_commission - estimated_cost_yer`.
    Strictly excludes `delivery_fee` and never emits fabricated margins when inputs are absent.
    """
    price = _q_money(eligible_item_price_yer)
    discount_share = _q_money(merchant_discount_share_yer)
    if discount_share < ZERO_MONEY:
        raise UnitEconomicsValidationError("merchant_discount_share_yer cannot be negative.")

    missing: list[str] = []
    if resolved_cost.estimated_cost_yer is None:
        missing.append("COST_OR_MARGIN")
    if resolved_commission.commission_rate is None:
        missing.append("PARTNER_COMMISSION")
    if price <= ZERO_MONEY:
        missing.append("POSITIVE_ITEM_PRICE")

    rate = resolved_commission.commission_rate
    rate_pct = _q_pct(rate * HUNDRED) if rate is not None else None
    basis = resolved_commission.calculation_basis

    if missing or resolved_cost.estimated_cost_yer is None or rate is None or basis is None:
        return ItemPartnerContributionDTO(
            menu_item_id=menu_item_id,
            internal_sku=internal_sku,
            canonical_name_ar=canonical_name_ar,
            category_id=category_id,
            category_name_ar=category_name_ar,
            integration_id=integration_id,
            source_code=source_code,
            source_name=source_name,
            currency=currency,
            eligible_item_price_yer=price,
            price_source=price_source,  # type: ignore[arg-type]
            merchant_discount_share_yer=discount_share,
            estimated_cost_yer=resolved_cost.estimated_cost_yer,
            cost_source=resolved_cost.cost_source,
            commission_rate=rate,
            commission_rate_pct=rate_pct,
            commission_source=resolved_commission.commission_source,
            calculation_basis=basis,
            allocated_partner_commission_yer=None,
            estimated_contribution_yer=None,
            net_margin_pct=None,
            estimation_status="UNAVAILABLE",
            missing_inputs=missing,
            alert_level="UNAVAILABLE",
            formula_summary="غير متاح لعدم اكتمال المدخلات (التكلفة/الهامش أو عمولة الشريك).",
            price_override_suggestion=None,
        )

    commission_base = (
        max(ZERO_MONEY, price - discount_share)
        if basis == "NET_AFTER_MERCHANT_DISCOUNT"
        else price
    )
    allocated_commission = _q_money(commission_base * rate)
    contribution = _q_money(price - discount_share - allocated_commission - resolved_cost.estimated_cost_yer)
    net_margin_pct = _q_pct((contribution / price) * HUNDRED)

    basis_note = (
        " (delivery_fee excluded at item level)"
        if basis == "GROSS_INCLUDING_DELIVERY"
        else " (excl. delivery_fee)"
    )
    formula_summary = (
        f"{price:.3f} - {discount_share:.3f} - {allocated_commission:.3f} "
        f"- {resolved_cost.estimated_cost_yer:.3f} = {contribution:.3f} {currency}{basis_note}"
    )

    alert_level: MarginAlertLevel
    suggestion: Optional[PriceOverrideSuggestionDTO] = None

    if contribution <= ZERO_MONEY:
        alert_level = "NEGATIVE_MARGIN"
    elif net_margin_pct < weak_margin_threshold_pct:
        alert_level = "WEAK_MARGIN"
    else:
        alert_level = "HEALTHY"

    if alert_level in ("NEGATIVE_MARGIN", "WEAK_MARGIN"):
        suggested_price: Optional[Decimal] = None
        if resolved_cost.cost_source == "ITEM_COST":
            denom = Decimal("1") - rate - (target_margin_pct / HUNDRED)
            if denom > Decimal("0"):
                discount_factor = (
                    Decimal("1") - rate
                    if basis == "NET_AFTER_MERCHANT_DISCOUNT"
                    else Decimal("1")
                )
                numerator = resolved_cost.estimated_cost_yer + (discount_share * discount_factor)
                candidate = _q_money(numerator / denom)
                suggested_price = candidate if candidate > price else price
        if suggested_price is not None:
            status_label = "سالب" if alert_level == "NEGATIVE_MARGIN" else f"ضعيف ({net_margin_pct:.2f}%)"
            reason_ar = (
                f"هامش الصنف «{canonical_name_ar}» لدى {source_name} {status_label}. "
                f"يُقترح مراجعة سعر الشريك المخصص إلى نحو {suggested_price:.3f} {currency} للوصول "
                f"إلى هامش مستهدف {target_margin_pct:.0f}% (اقتراح فقط دون تعديل تلقائي)."
            )
        else:
            status_label = "سالب" if alert_level == "NEGATIVE_MARGIN" else f"ضعيف ({net_margin_pct:.2f}%)"
            reason_ar = (
                f"هامش الصنف «{canonical_name_ar}» لدى {source_name} {status_label} بناءً على نسبة هامش تقديرية. "
                f"أدخل تكلفة الصنف المباشرة لحساب سعر مستهدف دقيق، وراجع التسعير المخصص للشريك أو عمولة الشريك."
            )
        suggestion = PriceOverrideSuggestionDTO(
            menu_item_id=menu_item_id,
            integration_id=integration_id,
            alert_level=alert_level,
            current_price_yer=price,
            suggested_price_yer=suggested_price,
            target_margin_pct=_q_pct(target_margin_pct),
            reason_ar=reason_ar,
            target_route="/catalog/pricing",
        )

    return ItemPartnerContributionDTO(
        menu_item_id=menu_item_id,
        internal_sku=internal_sku,
        canonical_name_ar=canonical_name_ar,
        category_id=category_id,
        category_name_ar=category_name_ar,
        integration_id=integration_id,
        source_code=source_code,
        source_name=source_name,
        currency=currency,
        eligible_item_price_yer=price,
        price_source=price_source,  # type: ignore[arg-type]
        merchant_discount_share_yer=discount_share,
        estimated_cost_yer=resolved_cost.estimated_cost_yer,
        cost_source=resolved_cost.cost_source,
        commission_rate=rate,
        commission_rate_pct=rate_pct,
        commission_source=resolved_commission.commission_source,
        calculation_basis=basis,
        allocated_partner_commission_yer=allocated_commission,
        estimated_contribution_yer=contribution,
        net_margin_pct=net_margin_pct,
        estimation_status="ESTIMATED",
        missing_inputs=[],
        alert_level=alert_level,
        formula_summary=formula_summary,
        price_override_suggestion=suggestion,
    )


def assert_read_principal(principal: TenantDashboardPrincipal) -> None:
    if principal.role not in READ_ALLOWED_ROLES:
        raise UnitEconomicsAccessDeniedError(
            "Unit economics are restricted to RESTAURANT_ADMIN and BRANCH_SUPERVISOR."
        )


def assert_write_principal(principal: TenantDashboardPrincipal) -> None:
    if principal.role not in WRITE_ALLOWED_ROLES:
        raise UnitEconomicsAccessDeniedError(
            "Only RESTAURANT_ADMIN can modify unit economics or commission terms."
        )


class UnitEconomicsService:
    """Tenant-scoped SQLAlchemy 2.0 service for unit economics & margin alerts (`Slice M2a`)."""

    async def _validate_optional_branch(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        branch_id: Optional[uuid.UUID],
    ) -> Optional[uuid.UUID]:
        if branch_id is None:
            return None
        if (
            principal.role == "BRANCH_SUPERVISOR"
            and branch_id not in principal.assigned_branch_ids
        ):
            raise UnitEconomicsAccessDeniedError("Branch is outside assigned supervisor scope.")
        exists = await db.scalar(
            select(Branch.id).where(
                Branch.tenant_id == principal.tenant_id,
                Branch.id == branch_id,
                Branch.is_active.is_(True),
            )
        )
        if exists is None:
            raise UnitEconomicsAccessDeniedError("Branch not accessible or inactive.")
        return branch_id

    async def get_overview(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        branch_id: Optional[uuid.UUID] = None,
        as_of: Optional[datetime] = None,
    ) -> UnitEconomicsOverviewResponse:
        assert_read_principal(principal)
        scoped_branch = await self._validate_optional_branch(
            db, principal=principal, branch_id=branch_id
        )
        tid = principal.tenant_id
        now = _ensure_utc(as_of) if as_of is not None else datetime.now(timezone.utc)

        # Active integrations (optionally restricted to integrations mapped to scoped_branch via EXISTS)
        integ_stmt = (
            select(Integration.id, DeliveryPartner.code, DeliveryPartner.name)
            .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
            .where(
                Integration.tenant_id == tid,
                Integration.is_active.is_(True),
                DeliveryPartner.is_active.is_(True),
            )
            .order_by(DeliveryPartner.code.asc(), Integration.id.asc())
        )
        if scoped_branch is not None:
            bpm_exists = (
                select(BranchPartnerMapping.id)
                .where(
                    BranchPartnerMapping.tenant_id == tid,
                    BranchPartnerMapping.branch_id == scoped_branch,
                    BranchPartnerMapping.integration_id == Integration.id,
                    BranchPartnerMapping.is_active.is_(True),
                )
                .exists()
            )
            integ_stmt = integ_stmt.where(bpm_exists)
        elif principal.role == "BRANCH_SUPERVISOR":
            if not principal.assigned_branch_ids:
                integ_stmt = integ_stmt.where(Integration.id.is_(None))
            else:
                bpm_exists = (
                    select(BranchPartnerMapping.id)
                    .where(
                        BranchPartnerMapping.tenant_id == tid,
                        BranchPartnerMapping.branch_id.in_(list(principal.assigned_branch_ids)),
                        BranchPartnerMapping.integration_id == Integration.id,
                        BranchPartnerMapping.is_active.is_(True),
                    )
                    .exists()
                )
                integ_stmt = integ_stmt.where(bpm_exists)

        integrations = (await db.execute(integ_stmt)).all()
        integ_by_id = {row.id: row for row in integrations}

        # Active canonical menu items
        items = (
            await db.scalars(
                select(MenuItem)
                .where(MenuItem.tenant_id == tid, MenuItem.is_active.is_(True))
                .order_by(MenuItem.canonical_name_ar.asc(), MenuItem.internal_sku.asc())
            )
        ).all()

        categories = (
            await db.scalars(
                select(MenuCategory)
                .where(MenuCategory.tenant_id == tid)
                .order_by(MenuCategory.sort_order.asc(), MenuCategory.name_ar.asc())
            )
        ).all()
        cat_name_by_id = {c.id: c.name_ar for c in categories}

        partner_prices = (
            await db.scalars(
                select(MenuItemPartnerPrice).where(MenuItemPartnerPrice.tenant_id == tid)
            )
        ).all()
        pp_map = {(p.menu_item_id, p.integration_id): p for p in partner_prices}

        cat_margins = (
            await db.scalars(
                select(CategoryMarginDefault).where(CategoryMarginDefault.tenant_id == tid)
            )
        ).all()
        cat_margin_by_id = {cm.category_id: cm for cm in cat_margins}

        item_econs = (
            await db.scalars(
                select(ItemUnitEconomics).where(ItemUnitEconomics.tenant_id == tid)
            )
        ).all()
        item_econ_by_id = {ie.menu_item_id: ie for ie in item_econs}

        all_terms = (
            await db.scalars(
                select(PartnerCommissionTerm)
                .where(PartnerCommissionTerm.tenant_id == tid)
                .order_by(
                    PartnerCommissionTerm.effective_from.desc(),
                    PartnerCommissionTerm.created_at.desc(),
                )
            )
        ).all()
        terms_by_integ: dict[uuid.UUID, list[PartnerCommissionTerm]] = {}
        for term in all_terms:
            terms_by_integ.setdefault(term.integration_id, []).append(term)

        agreements = (
            await db.scalars(
                select(SettlementAgreement).where(SettlementAgreement.tenant_id == tid)
            )
        ).all()
        ag_by_integ = {ag.integration_id: ag for ag in agreements}

        # Partner summaries
        resolved_comm_by_integ: dict[uuid.UUID, ResolvedCommission] = {}
        partner_summaries: list[UnitEconomicsPartnerSummaryDTO] = []
        for row in integrations:
            rc = resolve_partner_commission(
                terms=terms_by_integ.get(row.id, []),
                agreement=ag_by_integ.get(row.id),
                as_of=now,
            )
            resolved_comm_by_integ[row.id] = rc
            partner_summaries.append(
                UnitEconomicsPartnerSummaryDTO(
                    integration_id=row.id,
                    source_code=row.code,
                    source_name=row.name,
                    effective_commission_rate=rc.commission_rate,
                    effective_commission_rate_pct=(
                        _q_pct(rc.commission_rate * HUNDRED)
                        if rc.commission_rate is not None
                        else None
                    ),
                    commission_source=rc.commission_source,
                    calculation_basis=rc.calculation_basis,
                )
            )

        # Contributions matrix (active item x scoped active partner)
        contributions: list[ItemPartnerContributionDTO] = []
        alerts: list[PriceOverrideSuggestionDTO] = []
        estimated_cnt = 0
        unavailable_cnt = 0
        neg_cnt = 0
        weak_cnt = 0
        healthy_cnt = 0

        for item in items:
            ie = item_econ_by_id.get(item.id)
            cm = cat_margin_by_id.get(item.category_id) if item.category_id is not None else None
            cat_name = cat_name_by_id.get(item.category_id) if item.category_id is not None else item.category
            for row in integrations:
                pp = pp_map.get((item.id, row.id))
                if pp is not None and pp.override_price is not None:
                    eff_price = _q_money(pp.override_price)
                    price_source = "PARTNER_OVERRIDE"
                    currency = pp.currency.strip().upper()
                else:
                    eff_price = _q_money(item.base_price)
                    price_source = "BASE_PRICE"
                    currency = item.currency.strip().upper()

                r_cost = resolve_unit_cost(
                    eligible_item_price_yer=eff_price,
                    item_cost_yer=ie.estimated_cost_yer if ie is not None else None,
                    item_margin_override_pct=ie.margin_override_pct if ie is not None else None,
                    category_default_margin_pct=cm.default_margin_pct if cm is not None else None,
                )
                r_comm = resolved_comm_by_integ[row.id]
                contrib = compute_item_partner_contribution(
                    menu_item_id=item.id,
                    internal_sku=item.internal_sku,
                    canonical_name_ar=item.canonical_name_ar,
                    category_id=item.category_id,
                    category_name_ar=cat_name,
                    integration_id=row.id,
                    source_code=row.code,
                    source_name=row.name,
                    currency=currency,
                    eligible_item_price_yer=eff_price,
                    price_source=price_source,
                    resolved_cost=r_cost,
                    resolved_commission=r_comm,
                )
                contributions.append(contrib)
                if contrib.estimation_status == "ESTIMATED":
                    estimated_cnt += 1
                else:
                    unavailable_cnt += 1
                if contrib.alert_level == "NEGATIVE_MARGIN":
                    neg_cnt += 1
                elif contrib.alert_level == "WEAK_MARGIN":
                    weak_cnt += 1
                elif contrib.alert_level == "HEALTHY":
                    healthy_cnt += 1
                if contrib.price_override_suggestion is not None:
                    alerts.append(contrib.price_override_suggestion)

        item_by_id = {i.id: i for i in items}
        item_econ_dtos = [
            ItemUnitEconomicsDTO(
                id=ie.id,
                menu_item_id=ie.menu_item_id,
                internal_sku=item_by_id[ie.menu_item_id].internal_sku,
                canonical_name_ar=item_by_id[ie.menu_item_id].canonical_name_ar,
                category_id=item_by_id[ie.menu_item_id].category_id,
                category_name_ar=(
                    cat_name_by_id.get(item_by_id[ie.menu_item_id].category_id)
                    if item_by_id[ie.menu_item_id].category_id is not None
                    else item_by_id[ie.menu_item_id].category
                ),
                estimated_cost_yer=ie.estimated_cost_yer,
                margin_override_pct=ie.margin_override_pct,
                notes=ie.notes,
                updated_at=ie.updated_at,
            )
            for ie in item_econs
            if ie.menu_item_id in item_by_id
        ]
        cat_margin_dtos = [
            CategoryMarginDefaultDTO(
                id=cm.id,
                category_id=cm.category_id,
                category_name_ar=cat_name_by_id.get(cm.category_id, ""),
                default_margin_pct=cm.default_margin_pct,
                notes=cm.notes,
                updated_at=cm.updated_at,
            )
            for cm in cat_margins
            if cm.category_id in cat_name_by_id
        ]
        term_dtos = [
            PartnerCommissionTermDTO(
                id=t.id,
                integration_id=t.integration_id,
                source_code=integ_by_id[t.integration_id].code,
                source_name=integ_by_id[t.integration_id].name,
                commission_rate=_q_rate(t.commission_rate),
                commission_rate_pct=_q_pct(t.commission_rate * HUNDRED),
                calculation_basis=t.calculation_basis,  # type: ignore[arg-type]
                effective_from=t.effective_from,
                effective_to=t.effective_to,
                notes=t.notes,
                created_at=t.created_at,
                updated_at=t.updated_at,
            )
            for t in all_terms
            if t.integration_id in integ_by_id
        ]

        return UnitEconomicsOverviewResponse(
            branch_id=scoped_branch,
            as_of=now,
            weak_margin_threshold_pct=WEAK_MARGIN_THRESHOLD_PCT,
            target_margin_pct=TARGET_SUGGESTED_MARGIN_PCT,
            disclaimer_ar=UNIT_ECONOMICS_DISCLAIMER_AR,
            summary=UnitEconomicsSummaryDTO(
                total_pairs=len(contributions),
                estimated_pairs=estimated_cnt,
                unavailable_pairs=unavailable_cnt,
                negative_margin_count=neg_cnt,
                weak_margin_count=weak_cnt,
                healthy_count=healthy_cnt,
            ),
            partners=partner_summaries,
            commission_terms=term_dtos,
            category_margin_defaults=cat_margin_dtos,
            item_unit_economics=item_econ_dtos,
            contributions=contributions,
            alerts=alerts,
        )

    async def upsert_item_unit_economics(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        menu_item_id: uuid.UUID,
        estimated_cost_yer: Optional[Decimal],
        margin_override_pct: Optional[Decimal],
        notes: Optional[str],
    ) -> ItemUnitEconomicsDTO:
        assert_write_principal(principal)
        tid = principal.tenant_id
        item = await db.scalar(
            select(MenuItem).where(MenuItem.tenant_id == tid, MenuItem.id == menu_item_id)
        )
        if item is None:
            raise UnitEconomicsNotFoundError("Menu item not found.")

        existing = await db.scalar(
            select(ItemUnitEconomics).where(
                ItemUnitEconomics.tenant_id == tid,
                ItemUnitEconomics.menu_item_id == menu_item_id,
            )
        )
        now = datetime.now(timezone.utc)
        if existing is None:
            row = ItemUnitEconomics(
                tenant_id=tid,
                menu_item_id=menu_item_id,
                estimated_cost_yer=_q_money(estimated_cost_yer) if estimated_cost_yer is not None else None,
                margin_override_pct=_q_pct(margin_override_pct) if margin_override_pct is not None else None,
                notes=notes.strip() if notes else None,
                updated_by_user_id=principal.user_id,
                updated_at=now,
            )
            db.add(row)
        else:
            existing.estimated_cost_yer = (
                _q_money(estimated_cost_yer) if estimated_cost_yer is not None else None
            )
            existing.margin_override_pct = (
                _q_pct(margin_override_pct) if margin_override_pct is not None else None
            )
            existing.notes = notes.strip() if notes else None
            existing.updated_by_user_id = principal.user_id
            existing.updated_at = now
            row = existing

        await db.flush()
        cat_name = item.category
        if item.category_id is not None:
            cat = await db.scalar(
                select(MenuCategory.name_ar).where(
                    MenuCategory.tenant_id == tid,
                    MenuCategory.id == item.category_id,
                )
            )
            if cat is not None:
                cat_name = cat

        return ItemUnitEconomicsDTO(
            id=row.id,
            menu_item_id=row.menu_item_id,
            internal_sku=item.internal_sku,
            canonical_name_ar=item.canonical_name_ar,
            category_id=item.category_id,
            category_name_ar=cat_name,
            estimated_cost_yer=row.estimated_cost_yer,
            margin_override_pct=row.margin_override_pct,
            notes=row.notes,
            updated_at=row.updated_at,
        )

    async def upsert_category_margin_default(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        category_id: uuid.UUID,
        default_margin_pct: Decimal,
        notes: Optional[str],
    ) -> CategoryMarginDefaultDTO:
        assert_write_principal(principal)
        tid = principal.tenant_id
        category = await db.scalar(
            select(MenuCategory).where(
                MenuCategory.tenant_id == tid,
                MenuCategory.id == category_id,
            )
        )
        if category is None:
            raise UnitEconomicsNotFoundError("Menu category not found.")

        existing = await db.scalar(
            select(CategoryMarginDefault).where(
                CategoryMarginDefault.tenant_id == tid,
                CategoryMarginDefault.category_id == category_id,
            )
        )
        now = datetime.now(timezone.utc)
        if existing is None:
            row = CategoryMarginDefault(
                tenant_id=tid,
                category_id=category_id,
                default_margin_pct=_q_pct(default_margin_pct),
                notes=notes.strip() if notes else None,
                updated_by_user_id=principal.user_id,
                updated_at=now,
            )
            db.add(row)
        else:
            existing.default_margin_pct = _q_pct(default_margin_pct)
            existing.notes = notes.strip() if notes else None
            existing.updated_by_user_id = principal.user_id
            existing.updated_at = now
            row = existing

        await db.flush()
        return CategoryMarginDefaultDTO(
            id=row.id,
            category_id=row.category_id,
            category_name_ar=category.name_ar,
            default_margin_pct=row.default_margin_pct,
            notes=row.notes,
            updated_at=row.updated_at,
        )

    async def create_commission_term(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        integration_id: uuid.UUID,
        commission_rate: Decimal,
        calculation_basis: CommissionCalculationBasis,
        effective_from: datetime,
        effective_to: Optional[datetime],
        notes: Optional[str],
    ) -> PartnerCommissionTermDTO:
        assert_write_principal(principal)
        tid = principal.tenant_id
        eff_from_utc = _ensure_utc(effective_from)
        eff_to_utc = _ensure_utc(effective_to) if effective_to is not None else None
        if eff_to_utc is not None and eff_to_utc <= eff_from_utc:
            raise UnitEconomicsValidationError("'effective_to' must be after 'effective_from'.")

        integ_row = (
            await db.execute(
                select(Integration.id, DeliveryPartner.code, DeliveryPartner.name)
                .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
                .where(Integration.tenant_id == tid, Integration.id == integration_id)
            )
        ).first()
        if integ_row is None:
            raise UnitEconomicsNotFoundError("Partner integration not found.")

        existing_terms = (
            await db.scalars(
                select(PartnerCommissionTerm)
                .where(
                    PartnerCommissionTerm.tenant_id == tid,
                    PartnerCommissionTerm.integration_id == integration_id,
                )
                .order_by(PartnerCommissionTerm.effective_from.asc())
                .with_for_update()
            )
        ).all()

        now = datetime.now(timezone.utc)
        for t in existing_terms:
            t_from = _ensure_utc(t.effective_from)
            t_to = _ensure_utc(t.effective_to) if t.effective_to is not None else None
            if t_from == eff_from_utc:
                raise UnitEconomicsConflictError(
                    "A commission term already exists starting at this exact timestamp."
                )
            # Automatically close prior open term if new term begins strictly after it
            if t_to is None and t_from < eff_from_utc:
                t.effective_to = eff_from_utc
                t.updated_by_user_id = principal.user_id
                t.updated_at = now
                continue
            # Reject overlapping bounded or future windows
            starts_before_t_end = t_to is None or eff_from_utc < t_to
            ends_after_t_start = eff_to_utc is None or eff_to_utc > t_from
            if starts_before_t_end and ends_after_t_start:
                raise UnitEconomicsConflictError(
                    "Commission term window overlaps an existing historical term."
                )

        new_term = PartnerCommissionTerm(
            tenant_id=tid,
            integration_id=integration_id,
            commission_rate=_q_rate(commission_rate),
            calculation_basis=calculation_basis,
            effective_from=eff_from_utc,
            effective_to=eff_to_utc,
            notes=notes.strip() if notes else None,
            updated_by_user_id=principal.user_id,
            updated_at=now,
        )
        db.add(new_term)
        await db.flush()
        return PartnerCommissionTermDTO(
            id=new_term.id,
            integration_id=new_term.integration_id,
            source_code=integ_row.code,
            source_name=integ_row.name,
            commission_rate=new_term.commission_rate,
            commission_rate_pct=_q_pct(new_term.commission_rate * HUNDRED),
            calculation_basis=new_term.calculation_basis,  # type: ignore[arg-type]
            effective_from=new_term.effective_from,
            effective_to=new_term.effective_to,
            notes=new_term.notes,
            created_at=new_term.created_at,
            updated_at=new_term.updated_at,
        )


default_unit_economics_service = UnitEconomicsService()
