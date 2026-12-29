"""
ORDURA Partner Commercial Scorecard & Unsettled Balance Aging Service (`IE-PAR-001/002/003`).

Strict Financial & Isolation Guarantees:
- Pure `Decimal` (`NUMERIC(14, 3)`) arithmetic reusing `restaurant_sales()` and `commission()`.
- Reuses exact `HANDED_TO_COURIER` eligibility and excludes `delivery_fee` and cancelled orders.
- Never fabricates commission rates (`commission_status = "unavailable"` when no active agreement).
- Unsettled Balance Aging strictly reflects REAL PostgreSQL orders and settlements ledger
  (`unclaimed eligible orders` + `open settlement remaining_amount` in `DRAFT/APPROVED/PARTIALLY_PAID`),
  with ZERO double counting and ZERO mixing of `SIM` training rows into aging balances.
- Strictly blocks `CASHIER` and `PLATFORM_SUPER_ADMIN` (`403 Forbidden`); requires `settlements.read`.
- Zero bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Mapping, Optional, Sequence
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.branch import Branch
from backend.app.models.branch_partner_mapping import BranchPartnerMapping
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.order_models import Order
from backend.app.models.order_ops_models import OrderOperationsState
from backend.app.models.partner_integration import Integration
from backend.app.models.settlement_agreement import SettlementAgreement
from backend.app.models.settlement_models import Settlement, SettlementOrder
from backend.app.schemas.insights import (
    PartnerCommercialScorecardResponse,
    PartnerScorecardRowDTO,
    ScorecardComparisonDriverDTO,
    ScorecardDataMode,
    UnsettledBalanceAgingDTO,
)
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services import training_history as training
from backend.app.services.permission_service import (
    PermissionDeniedError,
    PermissionService,
    default_permission_service,
)
from backend.app.services.settlement_automation import commission
from backend.app.services.settlement_service import (
    MONEY_QUANT,
    ZERO_MONEY,
    restaurant_sales,
)

YEMEN_TIMEZONE = timezone(timedelta(hours=3))
ADEN = YEMEN_TIMEZONE
MIN_ORDERS_FOR_COMPARISON: int = 5
CANCELLED_OPS_STATUSES: frozenset[str] = frozenset({"CANCELLED_EXCEPTION", "REJECTED"})
OPEN_SETTLEMENT_STATUSES: frozenset[str] = frozenset({"DRAFT", "APPROVED", "PARTIALLY_PAID"})


class PartnerScorecardAccessDeniedError(Exception):
    """Raised when caller is forbidden from accessing partner commercial scorecard (`403`)."""


@dataclass(frozen=True)
class PartnerChannelInfo:
    integration_id: uuid.UUID
    source_code: str
    partner_name: str
    active_commission_rate: Optional[Decimal]


@dataclass(frozen=True)
class ScorecardOrderSample:
    integration_id: uuid.UUID
    is_eligible: bool
    is_cancelled: bool
    restaurant_sales_yer: Decimal


@dataclass(frozen=True)
class UnclaimedOrderAgingSample:
    integration_id: uuid.UUID
    restaurant_sales_yer: Decimal
    handed_to_courier_at: datetime


@dataclass(frozen=True)
class OpenSettlementAgingSample:
    integration_id: uuid.UUID
    status: str
    remaining_amount: Decimal
    reference_time: datetime


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _age_bucket_name(age_days: int) -> str:
    if age_days <= 7:
        return "0_7"
    if age_days <= 15:
        return "8_15"
    if age_days <= 30:
        return "16_30"
    return "over_30"


def compute_unsettled_balance_aging(
    *,
    unclaimed_orders: Sequence[UnclaimedOrderAgingSample],
    open_settlements: Sequence[OpenSettlementAgingSample],
    now_utc: datetime,
) -> UnsettledBalanceAgingDTO:
    """
    Pure Decimal aging calculator strictly over real unsettled orders and open settlements.
    - Unclaimed eligible orders age from `handed_to_courier_at`.
    - Open settlements (`DRAFT` / `APPROVED` / `PARTIALLY_PAID`) contribute their authoritative
      `remaining_amount` (respecting partial payments & deductions) aged from `reference_time`
      (`min(period_end, now_utc)`).
    - Zero double counting because claimed orders are excluded from `unclaimed_orders`.
    """
    now_norm = _ensure_utc(now_utc)
    buckets: dict[str, Decimal] = {
        "0_7": ZERO_MONEY,
        "8_15": ZERO_MONEY,
        "16_30": ZERO_MONEY,
        "over_30": ZERO_MONEY,
    }
    unclaimed_total = ZERO_MONEY
    for item in unclaimed_orders:
        amt = item.restaurant_sales_yer.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
        if amt < ZERO_MONEY:
            continue
        age_days = max(0, (now_norm - _ensure_utc(item.handed_to_courier_at)).days)
        buckets[_age_bucket_name(age_days)] = (
            buckets[_age_bucket_name(age_days)] + amt
        ).quantize(MONEY_QUANT)
        unclaimed_total = (unclaimed_total + amt).quantize(MONEY_QUANT)

    open_total = ZERO_MONEY
    draft_count = 0
    approved_count = 0
    partial_count = 0
    for st in open_settlements:
        if st.status not in OPEN_SETTLEMENT_STATUSES:
            continue
        if st.status == "DRAFT":
            draft_count += 1
        elif st.status == "APPROVED":
            approved_count += 1
        elif st.status == "PARTIALLY_PAID":
            partial_count += 1
        rem = st.remaining_amount.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
        if rem <= ZERO_MONEY:
            continue
        ref_utc = _ensure_utc(st.reference_time)
        age_days = max(0, (now_norm - ref_utc).days)
        buckets[_age_bucket_name(age_days)] = (
            buckets[_age_bucket_name(age_days)] + rem
        ).quantize(MONEY_QUANT)
        open_total = (open_total + rem).quantize(MONEY_QUANT)

    total_unsettled = (
        buckets["0_7"] + buckets["8_15"] + buckets["16_30"] + buckets["over_30"]
    ).quantize(MONEY_QUANT)

    return UnsettledBalanceAgingDTO(
        bucket_0_7_days_yer=buckets["0_7"],
        bucket_8_15_days_yer=buckets["8_15"],
        bucket_16_30_days_yer=buckets["16_30"],
        bucket_over_30_days_yer=buckets["over_30"],
        total_unsettled_yer=total_unsettled,
        unclaimed_orders_count=len(unclaimed_orders),
        unclaimed_orders_amount_yer=unclaimed_total,
        open_settlements_count=draft_count + approved_count + partial_count,
        open_settlements_remaining_yer=open_total,
        draft_settlements_count=draft_count,
        approved_settlements_count=approved_count,
        partially_paid_settlements_count=partial_count,
    )


def build_comparison_drivers(
    partners: Sequence[PartnerScorecardRowDTO],
) -> tuple[bool, Optional[str], list[ScorecardComparisonDriverDTO]]:
    """
    Produces transparent, criterion-backed comparison drivers between partners.
    Never emits vague labels like 'best partner' without quantitative evidence, and
    hides comparison with an explicit message when sample size is insufficient.
    """
    comparable = [p for p in partners if p.eligible_orders_count >= MIN_ORDERS_FOR_COMPARISON]
    if len(comparable) < 2:
        return (
            False,
            (
                f"تتطلب المقارنة العادلة بين الشركاء وجود شريكين على الأقل بعينة لا تقل عن "
                f"{MIN_ORDERS_FOR_COMPARISON} طلبات مؤهلة لكل شريك ضمن نفس الفرع والفترة."
            ),
            [],
        )

    drivers: list[ScorecardComparisonDriverDTO] = []

    # 1. Commission & Estimated Net Revenue driver (only when agreements exist for >=2 partners)
    with_commission = [
        p
        for p in comparable
        if p.commission_status == "estimated"
        and p.commission_rate is not None
        and p.estimated_net_revenue_yer is not None
    ]
    if len(with_commission) >= 2:
        low_comm = min(with_commission, key=lambda p: p.commission_rate or Decimal("0.00"))
        high_comm = max(with_commission, key=lambda p: p.commission_rate or Decimal("0.00"))
        if low_comm.partner_integration_id != high_comm.partner_integration_id and (
            high_comm.commission_rate != low_comm.commission_rate
        ):
            rate_diff = (high_comm.commission_rate - low_comm.commission_rate).quantize(
                Decimal("0.01")
            )
            drivers.append(
                ScorecardComparisonDriverDTO(
                    driver_code="COMMISSION",
                    title_ar="فارق نسبة العمولة وصافي العائد التقديري",
                    summary_ar=(
                        f"نسبة عمولة {low_comm.partner_name} ({low_comm.commission_rate:.2f}%) أقل من "
                        f"{high_comm.partner_name} ({high_comm.commission_rate:.2f}%) بفارق {rate_diff:.2f} نقطة مئوية؛ "
                        f"صافي العائد التقديري: {low_comm.estimated_net_revenue_yer:,.0f} ر.ي مقابل "
                        f"{high_comm.estimated_net_revenue_yer:,.0f} ر.ي."
                    ),
                )
            )
    elif len(with_commission) < len(comparable):
        drivers.append(
            ScorecardComparisonDriverDTO(
                driver_code="COMMISSION",
                title_ar="نقص اتفاق تسوية مفعّل لبعض الشركاء",
                summary_ar=(
                    "بعض الشركاء لا يمتلكون اتفاق عمولة مفعّلاً؛ لذا يظهر صافي العائد التقديري "
                    "كـ «غير متوفر» دون افتراض أي نسبة عمولة."
                ),
            )
        )

    # 2. Cancellation rate driver (>= 1 percentage point delta)
    with_cancel = [p for p in comparable if p.cancellation_rate is not None]
    if len(with_cancel) >= 2:
        low_c = min(with_cancel, key=lambda p: p.cancellation_rate or 0.0)
        high_c = max(with_cancel, key=lambda p: p.cancellation_rate or 0.0)
        if (
            low_c.partner_integration_id != high_c.partner_integration_id
            and (high_c.cancellation_rate - low_c.cancellation_rate) >= 0.01
        ):
            drivers.append(
                ScorecardComparisonDriverDTO(
                    driver_code="CANCELLATION_RATE",
                    title_ar="فارق معدل الإلغاء بين الشركاء",
                    summary_ar=(
                        f"معدل إلغاء {high_c.partner_name} أعلى ({high_c.cancellation_rate * 100:.1f}%؛ "
                        f"{high_c.cancellation_numerator}/{high_c.cancellation_denominator}) مقارنةً بـ "
                        f"{low_c.partner_name} ({low_c.cancellation_rate * 100:.1f}%؛ "
                        f"{low_c.cancellation_numerator}/{low_c.cancellation_denominator})."
                    ),
                )
            )

    # 3. Average Order Value (`AOV`) driver (>= 5% relative gap)
    with_aov = [p for p in comparable if p.aov_yer is not None and p.aov_yer > ZERO_MONEY]
    if len(with_aov) >= 2:
        low_a = min(with_aov, key=lambda p: p.aov_yer or ZERO_MONEY)
        high_a = max(with_aov, key=lambda p: p.aov_yer or ZERO_MONEY)
        if (
            low_a.partner_integration_id != high_a.partner_integration_id
            and low_a.aov_yer
            and high_a.aov_yer
            and ((high_a.aov_yer - low_a.aov_yer) / low_a.aov_yer) >= Decimal("0.05")
        ):
            drivers.append(
                ScorecardComparisonDriverDTO(
                    driver_code="AOV",
                    title_ar="فارق متوسط قيمة السلة (AOV)",
                    summary_ar=(
                        f"متوسط السلة المؤهلة لدى {high_a.partner_name} ({high_a.aov_yer:,.0f} ر.ي) "
                        f"أعلى من {low_a.partner_name} ({low_a.aov_yer:,.0f} ر.ي) ضمن نفس الفرع والفترة."
                    ),
                )
            )

    # 4. Unsettled balance aging (>15 days) driver
    aged_partners = [
        (
            p,
            (
                p.unsettled_balance_aging.bucket_16_30_days_yer
                + p.unsettled_balance_aging.bucket_over_30_days_yer
            ).quantize(MONEY_QUANT),
        )
        for p in comparable
    ]
    max_aged_partner, max_aged_amount = max(aged_partners, key=lambda pair: pair[1])
    if max_aged_amount > ZERO_MONEY:
        drivers.append(
            ScorecardComparisonDriverDTO(
                driver_code="UNSETTLED_AGING",
                title_ar="تأخر مستحقات غير مسوّاة (> 15 يومًا)",
                summary_ar=(
                    f"توجد مستحقات غير مسوّاة أقدم من 15 يومًا لدى {max_aged_partner.partner_name} "
                    f"بقيمة {max_aged_amount:,.0f} ر.ي من إجمالي مستحقات غير مسوّاة "
                    f"{max_aged_partner.unsettled_balance_aging.total_unsettled_yer:,.0f} ر.ي."
                ),
            )
        )

    if not drivers:
        drivers.append(
            ScorecardComparisonDriverDTO(
                driver_code="AOV",
                title_ar="أداء متقارب بين الشركاء",
                summary_ar=(
                    "معدلات الإلغاء ومتوسط السلة والعمولات متقاربة بين الشركاء في الفترة المحددة "
                    "دون فروق جوهرية تتجاوز عتبات التنبيه."
                ),
            )
        )

    return True, None, drivers


def compute_partner_scorecard(
    *,
    branch_id: uuid.UUID,
    branch_code: str,
    branch_name: str,
    days: int,
    window_start: date,
    window_end: date,
    data_mode: ScorecardDataMode,
    channels: Sequence[PartnerChannelInfo],
    order_samples: Sequence[ScorecardOrderSample],
    unclaimed_orders: Sequence[UnclaimedOrderAgingSample],
    open_settlements: Sequence[OpenSettlementAgingSample],
    now_utc: Optional[datetime] = None,
) -> PartnerCommercialScorecardResponse:
    """Pure Decimal Partner Commercial Scorecard + Aging builder (zero DB I/O)."""
    now_norm = _ensure_utc(now_utc or datetime.now(timezone.utc))
    orders_by_int: dict[uuid.UUID, list[ScorecardOrderSample]] = {}
    for sample in order_samples:
        orders_by_int.setdefault(sample.integration_id, []).append(sample)

    unclaimed_by_int: dict[uuid.UUID, list[UnclaimedOrderAgingSample]] = {}
    for u in unclaimed_orders:
        unclaimed_by_int.setdefault(u.integration_id, []).append(u)

    settlements_by_int: dict[uuid.UUID, list[OpenSettlementAgingSample]] = {}
    for s in open_settlements:
        settlements_by_int.setdefault(s.integration_id, []).append(s)

    rows: list[PartnerScorecardRowDTO] = []
    for ch in channels:
        samples = orders_by_int.get(ch.integration_id, [])
        eligible_sales: list[Decimal] = []
        cancelled_count = 0
        for s in samples:
            if s.is_eligible:
                eligible_sales.append(s.restaurant_sales_yer.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP))
            elif s.is_cancelled:
                cancelled_count += 1

        eligible_count = len(eligible_sales)
        total_sales = sum(eligible_sales, ZERO_MONEY).quantize(MONEY_QUANT)
        aov = (
            (total_sales / Decimal(eligible_count)).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
            if eligible_count > 0
            else None
        )

        cancel_denom = eligible_count + cancelled_count
        cancel_rate = round(cancelled_count / cancel_denom, 4) if cancel_denom > 0 else None

        if ch.active_commission_rate is not None:
            comm_status = "estimated"
            comm_rate = ch.active_commission_rate.quantize(Decimal("0.01"))
            est_comm = commission(eligible_sales, comm_rate)
            est_net = (total_sales - est_comm).quantize(MONEY_QUANT)
        else:
            comm_status = "unavailable"
            comm_rate = None
            est_comm = None
            est_net = None

        aging = compute_unsettled_balance_aging(
            unclaimed_orders=unclaimed_by_int.get(ch.integration_id, ()),
            open_settlements=settlements_by_int.get(ch.integration_id, ()),
            now_utc=now_norm,
        )

        rows.append(
            PartnerScorecardRowDTO(
                partner_integration_id=ch.integration_id,
                partner_source_code=ch.source_code,
                partner_name=ch.partner_name,
                eligible_orders_count=eligible_count,
                cancelled_orders_count=cancelled_count,
                cancellation_numerator=cancelled_count,
                cancellation_denominator=cancel_denom,
                cancellation_rate=cancel_rate,
                restaurant_sales_yer=total_sales,
                aov_yer=aov,
                commission_status=comm_status,
                commission_rate=comm_rate,
                estimated_commission_yer=est_comm,
                estimated_net_revenue_yer=est_net,
                unsettled_balance_aging=aging,
            )
        )

    comparison_available, insufficient_reason, drivers = build_comparison_drivers(rows)

    return PartnerCommercialScorecardResponse(
        branch_id=branch_id,
        branch_code=branch_code,
        branch_name=branch_name,
        currency="YER",
        timezone="Asia/Aden",
        days=days,
        window_start=window_start.isoformat(),
        window_end=window_end.isoformat(),
        data_mode=data_mode,
        training_excluded_from_aging=True,
        generated_at=now_norm,
        comparison_available=comparison_available,
        comparison_insufficient_reason=insufficient_reason,
        comparison_drivers=drivers,
        partners=rows,
    )


class PartnerScorecardService:
    """Tenant/branch RLS-scoped Partner Commercial Scorecard & Aging read service."""

    def __init__(self, permission_service: PermissionService = default_permission_service) -> None:
        self._perms = permission_service

    async def get_partner_scorecard(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        branch_id: uuid.UUID,
        days: int = 30,
        include_training: bool = False,
    ) -> PartnerCommercialScorecardResponse:
        # Strict RBAC: explicitly forbid CASHIER and PLATFORM_SUPER_ADMIN (`403`)
        if principal.role not in {"RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"}:
            raise PartnerScorecardAccessDeniedError(
                "Partner commercial scorecard is forbidden for this role."
            )

        try:
            await self._perms.assert_has_permission(
                db,
                tenant_id=principal.tenant_id,
                user_id=principal.user_id,
                role=principal.role,
                assigned_branch_ids=principal.assigned_branch_ids,
                permission_key="settlements.read",
                branch_id=branch_id,
            )
        except PermissionDeniedError as exc:
            raise PartnerScorecardAccessDeniedError(str(exc)) from None

        tenant_id = principal.tenant_id
        branch = (
            await db.execute(
                select(Branch).where(
                    Branch.tenant_id == tenant_id,
                    Branch.id == branch_id,
                    Branch.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if branch is None:
            raise PartnerScorecardAccessDeniedError("Branch access denied.")

        now_utc = datetime.now(timezone.utc)
        end_local = now_utc.astimezone(ADEN).date()
        start_local = end_local - timedelta(days=days - 1)
        start_utc = datetime.combine(start_local, datetime.min.time(), ADEN).astimezone(timezone.utc)

        # Active partner integrations linked to this branch (EXISTS avoids DISTINCT ON deprecation)
        active_branch_link = (
            select(BranchPartnerMapping.id)
            .where(
                BranchPartnerMapping.tenant_id == Integration.tenant_id,
                BranchPartnerMapping.integration_id == Integration.id,
                BranchPartnerMapping.branch_id == branch_id,
                BranchPartnerMapping.is_active.is_(True),
            )
            .exists()
        )
        channel_rows = (
            await db.execute(
                select(Integration, DeliveryPartner)
                .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
                .where(
                    Integration.tenant_id == tenant_id,
                    Integration.is_active.is_(True),
                    DeliveryPartner.is_active.is_(True),
                    active_branch_link,
                )
                .order_by(DeliveryPartner.name.asc(), Integration.id.asc())
            )
        ).all()

        agreements_rows = (
            await db.execute(
                select(SettlementAgreement).where(
                    SettlementAgreement.tenant_id == tenant_id,
                    SettlementAgreement.enabled.is_(True),
                )
            )
        ).scalars().all()
        rate_by_integration: Mapping[uuid.UUID, Decimal] = {
            a.integration_id: a.rate for a in agreements_rows
        }

        channels = sorted(
            [
                PartnerChannelInfo(
                    integration_id=integ.id,
                    source_code=dp.code,
                    partner_name=dp.name,
                    active_commission_rate=rate_by_integration.get(integ.id),
                )
                for integ, dp in channel_rows
            ],
            key=lambda c: (c.partner_name, str(c.integration_id)),
        )
        active_integration_ids = tuple(ch.integration_id for ch in channels)
        active_integration_id_set = frozenset(active_integration_ids)

        # 1. Real orders in window `[start_utc, now_utc]` for commercial metrics
        order_rows = (
            (
                await db.execute(
                    select(Order, OrderOperationsState)
                    .outerjoin(
                        OrderOperationsState,
                        (OrderOperationsState.tenant_id == Order.tenant_id)
                        & (OrderOperationsState.order_id == Order.id),
                    )
                    .where(
                        Order.tenant_id == tenant_id,
                        Order.branch_id == branch_id,
                        Order.integration_id.in_(active_integration_ids),
                        Order.currency == "YER",
                        Order.placed_at >= start_utc,
                        Order.placed_at <= now_utc,
                    )
                )
            ).all()
            if active_integration_ids
            else []
        )

        # Optional read-only training overlay (ONLY in commercial metrics, NEVER in unsettled aging!)
        resolved_training_integrations: dict[str, uuid.UUID] = {}
        archive_bounds: Optional[tuple[date, date]] = None
        sim_in_window_rows: list[tuple[object, uuid.UUID]] = []
        if include_training and principal.role == "RESTAURANT_ADMIN" and active_integration_ids:
            training_scope = await training.scope(db, principal, branch_id)
            if training_scope is not None:
                _, training_sources = training_scope
                for code, partner_row in training_sources.items():
                    integ_id = getattr(partner_row, "integration_id", None)
                    if integ_id in active_integration_id_set:
                        resolved_training_integrations[code] = integ_id

                if len(resolved_training_integrations) == len(training.CODES):
                    archive_bounds = training.archive_date_bounds()
                    for sample_row in training.samples(tenant_id).values():
                        local_d = training.to_yemen_local_date(sample_row.placed_at)
                        if not (start_local <= local_d <= end_local):
                            continue
                        if not training.is_within_archive_bounds(local_d, archive_bounds):
                            continue
                        target_integ_id = resolved_training_integrations.get(sample_row.source_code)
                        if target_integ_id is None:
                            continue
                        sim_in_window_rows.append((sample_row, target_integ_id))

        training_overlay_active = bool(archive_bounds is not None and sim_in_window_rows)
        data_mode: ScorecardDataMode = "combined_training" if training_overlay_active else "live"

        # Deterministic non-overlapping temporal partition for commercial metrics in combined mode:
        # - SIM is authoritative inside `[archive_start, archive_end]` (Yemen local dates, inclusive).
        # - Live is included strictly outside that interval (and remains fully available in `connected`).
        # Real PostgreSQL unsettled balance aging below is ALWAYS strictly real-only regardless of bounds.
        order_samples: list[ScorecardOrderSample] = []
        for ord_row, ops_row in order_rows:
            if training_overlay_active and archive_bounds is not None:
                local_d = training.to_yemen_local_date(ord_row.placed_at)
                if not training.should_include_live_in_combined(local_d, archive_bounds):
                    continue
            ops_status = ops_row.operational_status if ops_row is not None else None
            is_cancelled = (
                ord_row.status == "CANCELLED" or ops_status in CANCELLED_OPS_STATUSES
            )
            is_eligible = (
                not is_cancelled and ops_status == "HANDED_TO_COURIER"
            )
            sales_amt = restaurant_sales(ord_row) if is_eligible else ZERO_MONEY
            order_samples.append(
                ScorecardOrderSample(
                    integration_id=ord_row.integration_id,
                    is_eligible=is_eligible,
                    is_cancelled=is_cancelled,
                    restaurant_sales_yer=sales_amt,
                )
            )

        if training_overlay_active:
            for sample_row, target_integ_id in sim_in_window_rows:
                # Training sample total_amount includes 550 YER delivery fee -> exclude it
                net_item_sales = Decimal(sample_row.total_amount - 550).quantize(MONEY_QUANT)  # type: ignore[attr-defined]
                order_samples.append(
                    ScorecardOrderSample(
                        integration_id=target_integ_id,
                        is_eligible=True,
                        is_cancelled=False,
                        restaurant_sales_yer=net_item_sales,
                    )
                )

        # 2. Strictly REAL PostgreSQL Unsettled Balance Aging (NEVER includes SIM/training!)
        active_claim_subq = (
            select(SettlementOrder.order_id)
            .where(
                SettlementOrder.tenant_id == tenant_id,
                SettlementOrder.branch_id == branch_id,
                SettlementOrder.is_active.is_(True),
            )
            .scalar_subquery()
        )
        unclaimed_rows = (
            await db.execute(
                select(Order, OrderOperationsState)
                .join(
                    OrderOperationsState,
                    (OrderOperationsState.tenant_id == Order.tenant_id)
                    & (OrderOperationsState.order_id == Order.id),
                )
                .where(
                    Order.tenant_id == tenant_id,
                    Order.branch_id == branch_id,
                    Order.currency == "YER",
                    Order.status != "CANCELLED",
                    OrderOperationsState.operational_status == "HANDED_TO_COURIER",
                    OrderOperationsState.handed_to_courier_at.is_not(None),
                    Order.id.notin_(active_claim_subq),
                )
            )
        ).all()

        unclaimed_samples = [
            UnclaimedOrderAgingSample(
                integration_id=ord_row.integration_id,
                restaurant_sales_yer=restaurant_sales(ord_row),
                handed_to_courier_at=ops_row.handed_to_courier_at,
            )
            for ord_row, ops_row in unclaimed_rows
            if ops_row.handed_to_courier_at is not None
        ]

        open_stl_rows = (
            await db.execute(
                select(Settlement).where(
                    Settlement.tenant_id == tenant_id,
                    Settlement.branch_id == branch_id,
                    Settlement.currency == "YER",
                    Settlement.status.in_(tuple(OPEN_SETTLEMENT_STATUSES)),
                )
            )
        ).scalars().all()

        open_stl_samples = [
            OpenSettlementAgingSample(
                integration_id=st.integration_id,
                status=st.status,
                remaining_amount=st.remaining_amount,
                reference_time=(
                    st.period_end if _ensure_utc(st.period_end) <= now_utc else st.created_at
                ),
            )
            for st in open_stl_rows
        ]

        return compute_partner_scorecard(
            branch_id=branch.id,
            branch_code=branch.code,
            branch_name=branch.name,
            days=days,
            window_start=start_local,
            window_end=end_local,
            data_mode=data_mode,
            channels=channels,
            order_samples=order_samples,
            unclaimed_orders=unclaimed_samples,
            open_settlements=open_stl_samples,
            now_utc=now_utc,
        )


default_partner_scorecard_service = PartnerScorecardService()
