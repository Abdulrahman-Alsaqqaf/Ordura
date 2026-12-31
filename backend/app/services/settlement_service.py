"""
ORDURA Periodic Partner Settlements Service (`Slice S4`, `Migration 009`).

Guarantees:
- Pure `Decimal` (`NUMERIC(14, 3)`) arithmetic — ZERO floating point.
- Exact deterministic ledger equation:
    `due_amount = gross_sales_amount - partner_deductions_amount + manual_adjustment_amount`
    `remaining_amount = due_amount - paid_amount`
    `difference_amount = due_amount - gross_sales_amount`
- Eligible orders strictly match `order_operations_states.operational_status = 'HANDED_TO_COURIER'`
  within `[period_start, period_end)` for `(tenant_id, branch_id, integration_id)` and single ISO currency.
- ZERO fabricated commission rates, discount-bearer assumptions, or bank secrets.
- `uq_settlement_orders_active_order` prevents double-inclusion even under concurrent creators.
- `SELECT ... FOR UPDATE` + `expected_version` + `idempotency_key` protect approve, pay, and cancel.
- Overpayment strictly blocked (`amount <= remaining_amount`).
- Append-only `settlement_payments` and `settlement_audit_events` preserve complete financial history.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Iterable, Optional
import uuid

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.branch import Branch
from backend.app.models.order_models import Order
from backend.app.models.order_ops_models import OrderOperationsState
from backend.app.models.partner_integration import Integration
from backend.app.models.settlement_models import (
    Settlement,
    SettlementAuditEvent,
    SettlementOrder,
    SettlementPayment,
)
from backend.app.schemas.settlement import (
    EligibleOrderDTO,
    SettlementAuditEventDTO,
    SettlementDetailDTO,
    SettlementOrderDTO,
    SettlementPaymentDTO,
    SettlementSummaryDTO,
)

MONEY_QUANT = Decimal("0.001")
ZERO_MONEY = Decimal("0.000")
MONEY_LIMIT = Decimal(10) ** 11  # NUMERIC(14, 3)


class SettlementError(Exception):
    """Base domain error for settlements."""


class SettlementNotFoundError(SettlementError):
    """Resource not found within tenant scope (`404`)."""


class SettlementBranchDeniedError(SettlementError):
    """Caller lacks branch access (`403`)."""


class SettlementConflictError(SettlementError):
    """State conflict, version conflict, duplicate claim, or overpayment (`409`)."""


class SettlementValidationError(SettlementError):
    """Invalid monetary inputs, mixed currencies, empty period, or missing reason (`422`)."""


def normalize_money(value: Decimal, field_name: str) -> Decimal:
    """Enforces exact <=3 fractional digits and returns `NUMERIC(14, 3)` `Decimal` (no float)."""
    if not isinstance(value, Decimal) or value.is_nan() or value.is_infinite():
        raise SettlementValidationError(f"'{field_name}' must be a finite Decimal value.")
    if abs(value) >= MONEY_LIMIT:
        raise SettlementValidationError(f"'{field_name}' is too large.")
    exp = value.as_tuple().exponent
    if isinstance(exp, int) and exp < -3:
        raise SettlementValidationError(f"'{field_name}' supports at most 3 decimal places.")
    return value.quantize(MONEY_QUANT)


@dataclass(frozen=True)
class SettlementTotals:
    gross_sales_amount: Decimal
    partner_deductions_amount: Decimal
    manual_adjustment_amount: Decimal
    due_amount: Decimal
    paid_amount: Decimal
    remaining_amount: Decimal
    difference_amount: Decimal


def restaurant_sales(order: Order) -> Decimal:
    """Both partner totals include delivery, which belongs to the courier company."""
    fee = order.delivery_fee if order.delivery_fee is not None else ZERO_MONEY
    if fee < ZERO_MONEY or fee > order.total_amount:
        raise SettlementValidationError("Invalid delivery fee for settlement.")
    return normalize_money(order.total_amount - fee, "restaurant_sales")


def compute_settlement_totals(
    *,
    order_totals: Iterable[Decimal],
    partner_deductions_amount: Decimal = ZERO_MONEY,
    manual_adjustment_amount: Decimal = ZERO_MONEY,
    paid_amount: Decimal = ZERO_MONEY,
) -> SettlementTotals:
    """Pure deterministic Decimal calculation enforcing ledger invariants."""
    gross = ZERO_MONEY
    for amt in order_totals:
        norm = normalize_money(amt, "order_total_amount")
        if norm < ZERO_MONEY:
            raise SettlementValidationError("Order total amount cannot be negative.")
        gross += norm
    deductions = normalize_money(partner_deductions_amount, "partner_deductions_amount")
    if deductions < ZERO_MONEY:
        raise SettlementValidationError("'partner_deductions_amount' cannot be negative.")
    adjustment = normalize_money(manual_adjustment_amount, "manual_adjustment_amount")
    paid = normalize_money(paid_amount, "paid_amount")
    if paid < ZERO_MONEY:
        raise SettlementValidationError("'paid_amount' cannot be negative.")

    due = (gross - deductions + adjustment).quantize(MONEY_QUANT)
    if due < ZERO_MONEY:
        raise SettlementValidationError(
            "Computed due_amount cannot be negative (deductions/adjustment exceed gross sales)."
        )
    if paid > due:
        raise SettlementConflictError(
            f"Overpayment rejected: paid_amount ({paid}) exceeds due_amount ({due})."
        )
    remaining = (due - paid).quantize(MONEY_QUANT)
    difference = (due - gross).quantize(MONEY_QUANT)
    return SettlementTotals(
        gross_sales_amount=gross,
        partner_deductions_amount=deductions,
        manual_adjustment_amount=adjustment,
        due_amount=due,
        paid_amount=paid,
        remaining_amount=remaining,
        difference_amount=difference,
    )


def compute_payment_outcome(
    *,
    current_status: str,
    due_amount: Decimal,
    paid_amount: Decimal,
    payment_amount: Decimal,
) -> tuple[Decimal, Decimal, str]:
    """Pure payment transition validator (`APPROVED | PARTIALLY_PAID -> PARTIALLY_PAID | SETTLED`)."""
    if current_status not in ("APPROVED", "PARTIALLY_PAID"):
        raise SettlementConflictError(
            f"Cannot record payment when settlement status is '{current_status}'."
        )
    amt = normalize_money(payment_amount, "amount")
    if amt <= ZERO_MONEY:
        raise SettlementValidationError("Payment amount must be greater than 0.000.")
    remaining = (due_amount - paid_amount).quantize(MONEY_QUANT)
    if amt > remaining:
        raise SettlementConflictError(
            f"Payment amount ({amt}) exceeds remaining balance ({remaining}); overpayment is forbidden."
        )
    new_paid = (paid_amount + amt).quantize(MONEY_QUANT)
    new_remaining = (due_amount - new_paid).quantize(MONEY_QUANT)
    new_status = "SETTLED" if new_remaining == ZERO_MONEY else "PARTIALLY_PAID"
    return new_paid, new_remaining, new_status


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class SettlementService:
    """Tenant/branch-isolated settlements ledger service executed under `ordura_app` RLS."""

    async def _build_detail(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        settlement: Settlement,
    ) -> SettlementDetailDTO:
        orders_rows = (
            await db.execute(
                select(SettlementOrder)
                .where(
                    SettlementOrder.tenant_id == tenant_id,
                    SettlementOrder.settlement_id == settlement.id,
                )
                .order_by(SettlementOrder.handed_to_courier_at.asc(), SettlementOrder.id.asc())
            )
        ).scalars().all()
        payments_rows = (
            await db.execute(
                select(SettlementPayment)
                .where(
                    SettlementPayment.tenant_id == tenant_id,
                    SettlementPayment.settlement_id == settlement.id,
                )
                .order_by(SettlementPayment.paid_at.asc(), SettlementPayment.id.asc())
            )
        ).scalars().all()
        audit_rows = (
            await db.execute(
                select(SettlementAuditEvent)
                .where(
                    SettlementAuditEvent.tenant_id == tenant_id,
                    SettlementAuditEvent.settlement_id == settlement.id,
                )
                .order_by(SettlementAuditEvent.occurred_at.asc(), SettlementAuditEvent.id.asc())
            )
        ).scalars().all()

        base = SettlementSummaryDTO.model_validate(settlement)
        return SettlementDetailDTO(
            **base.model_dump(),
            orders=[SettlementOrderDTO.model_validate(o) for o in orders_rows],
            payments=[SettlementPaymentDTO.model_validate(p) for p in payments_rows],
            audit_events=[SettlementAuditEventDTO.model_validate(e) for e in audit_rows],
        )

    async def _lock_settlement(
        self, db: AsyncSession, *, tenant_id: uuid.UUID, settlement_id: uuid.UUID
    ) -> Settlement:
        st = (
            await db.execute(
                select(Settlement)
                .where(Settlement.tenant_id == tenant_id, Settlement.id == settlement_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if st is None:
            raise SettlementNotFoundError("Settlement not found.")
        return st

    async def _assert_orders_unchanged(self, db: AsyncSession, *, settlement: Settlement) -> None:
        """The partner may cancel or correct an order after the draft copied it; that draft is no longer owed."""
        changed = (
            await db.execute(
                select(SettlementOrder.order_external_id)
                .join(
                    Order,
                    (Order.tenant_id == SettlementOrder.tenant_id) & (Order.id == SettlementOrder.order_id),
                )
                .where(
                    SettlementOrder.tenant_id == settlement.tenant_id,
                    SettlementOrder.settlement_id == settlement.id,
                    SettlementOrder.is_active.is_(True),
                    or_(
                        Order.status == "CANCELLED",
                        Order.currency != SettlementOrder.currency,
                        Order.total_amount - func.coalesce(Order.delivery_fee, 0)
                        != SettlementOrder.order_total_amount,
                    ),
                )
                .order_by(SettlementOrder.order_external_id)
            )
        ).scalars().all()
        if changed:
            raise SettlementConflictError(
                f"Orders changed since this draft was created ({len(changed)}): {', '.join(changed[:5])}. "
                "Cancel the draft and create it again."
            )

    async def _load_eligible_rows(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        branch_id: uuid.UUID,
        integration_id: uuid.UUID,
        period_start: datetime,
        period_end: datetime,
        currency: Optional[str],
    ) -> list[tuple[Order, OrderOperationsState]]:
        start_utc = _ensure_utc(period_start)
        end_utc = _ensure_utc(period_end)
        if end_utc <= start_utc:
            raise SettlementValidationError("'period_end' must be strictly after 'period_start'.")

        active_claim_subq = (
            select(SettlementOrder.order_id)
            .where(
                SettlementOrder.tenant_id == tenant_id,
                SettlementOrder.is_active.is_(True),
            )
            .scalar_subquery()
        )
        stmt = (
            select(Order, OrderOperationsState)
            .join(
                OrderOperationsState,
                (OrderOperationsState.tenant_id == Order.tenant_id)
                & (OrderOperationsState.order_id == Order.id),
            )
            .where(
                Order.tenant_id == tenant_id,
                Order.branch_id == branch_id,
                Order.integration_id == integration_id,
                OrderOperationsState.operational_status == "HANDED_TO_COURIER",
                Order.status != "CANCELLED",
                OrderOperationsState.handed_to_courier_at >= start_utc,
                OrderOperationsState.handed_to_courier_at < end_utc,
                Order.id.not_in(active_claim_subq),
            )
            .order_by(OrderOperationsState.handed_to_courier_at.asc(), Order.id.asc())
        )
        if currency is not None:
            stmt = stmt.where(Order.currency == currency.upper())
        rows = (await db.execute(stmt)).all()
        return [(o, st) for o, st in rows]

    async def count_excluded_cancelled_orders(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        branch_id: uuid.UUID,
        integration_id: uuid.UUID,
        period_start: datetime,
        period_end: datetime,
        currency: Optional[str] = None,
    ) -> int:
        start_utc = _ensure_utc(period_start)
        end_utc = _ensure_utc(period_end)
        stmt = (
            select(func.count(Order.id))
            .join(
                OrderOperationsState,
                (OrderOperationsState.tenant_id == Order.tenant_id)
                & (OrderOperationsState.order_id == Order.id),
            )
            .where(
                Order.tenant_id == tenant_id,
                Order.branch_id == branch_id,
                Order.integration_id == integration_id,
                OrderOperationsState.operational_status == "HANDED_TO_COURIER",
                Order.status == "CANCELLED",
                OrderOperationsState.handed_to_courier_at >= start_utc,
                OrderOperationsState.handed_to_courier_at < end_utc,
            )
        )
        if currency is not None:
            stmt = stmt.where(Order.currency == currency.upper())
        return int((await db.execute(stmt)).scalar() or 0)

    async def preview_eligible_orders(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        branch_id: uuid.UUID,
        integration_id: uuid.UUID,
        period_start: datetime,
        period_end: datetime,
        currency: Optional[str] = None,
    ) -> tuple[Optional[str], list[EligibleOrderDTO], Decimal]:
        rows = await self._load_eligible_rows(
            db,
            tenant_id=tenant_id,
            branch_id=branch_id,
            integration_id=integration_id,
            period_start=period_start,
            period_end=period_end,
            currency=currency,
        )
        currencies = {o.currency.strip().upper() for o, _ in rows}
        if len(currencies) > 1:
            raise SettlementValidationError(
                f"Mixed currencies found in period ({sorted(currencies)}); filter by a single currency."
            )
        resolved_currency = (
            currency.strip().upper() if currency else (next(iter(currencies)) if currencies else None)
        )
        totals = compute_settlement_totals(order_totals=[restaurant_sales(o) for o, _ in rows])
        items = [
            EligibleOrderDTO(
                order_id=o.id,
                external_order_id=o.external_order_id,
                branch_id=o.branch_id,
                integration_id=o.integration_id,
                currency=o.currency.strip().upper(),
                total_amount=restaurant_sales(o),
                handed_to_courier_at=st.handed_to_courier_at,  # type: ignore[arg-type]
            )
            for o, st in rows
        ]
        return resolved_currency, items, totals.gross_sales_amount

    async def list_settlements(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        allowed_branch_ids: Optional[list[uuid.UUID]],
        branch_id: Optional[uuid.UUID] = None,
        integration_id: Optional[uuid.UUID] = None,
        status: Optional[str] = None,
        period_type: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[SettlementSummaryDTO], int]:
        stmt = select(Settlement).where(Settlement.tenant_id == tenant_id)
        if allowed_branch_ids is not None:
            if not allowed_branch_ids:
                return [], 0
            stmt = stmt.where(Settlement.branch_id.in_(allowed_branch_ids))
        if branch_id is not None:
            stmt = stmt.where(Settlement.branch_id == branch_id)
        if integration_id is not None:
            stmt = stmt.where(Settlement.integration_id == integration_id)
        if status is not None:
            stmt = stmt.where(Settlement.status == status)
        if period_type is not None:
            stmt = stmt.where(Settlement.period_type == period_type)

        total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar() or 0)
        rows = (
            await db.execute(
                stmt.order_by(Settlement.period_start.desc(), Settlement.created_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).scalars().all()
        return [SettlementSummaryDTO.model_validate(r) for r in rows], total

    async def get_settlement_detail(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        settlement_id: uuid.UUID,
    ) -> SettlementDetailDTO:
        row = (
            await db.execute(
                select(Settlement).where(
                    Settlement.tenant_id == tenant_id,
                    Settlement.id == settlement_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise SettlementNotFoundError("Settlement not found.")
        return await self._build_detail(db, tenant_id=tenant_id, settlement=row)

    async def create_settlement(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        branch_id: uuid.UUID,
        integration_id: uuid.UUID,
        period_type: str,
        period_start: datetime,
        period_end: datetime,
        currency: Optional[str],
        partner_deductions_amount: Decimal,
        manual_adjustment_amount: Decimal,
        notes: Optional[str],
        idempotency_key: Optional[str],
        automatic_rate: Optional[Decimal] = None,
    ) -> tuple[SettlementDetailDTO, bool]:
        cleaned_idem = idempotency_key.strip() if isinstance(idempotency_key, str) else None
        if cleaned_idem:
            # A simultaneous copy of this request waits here, then finds the first one below.
            await db.execute(
                select(func.pg_advisory_xact_lock(func.hashtextextended(f"settlement:{tenant_id}:{cleaned_idem}", 0)))
            )
            dup = (
                await db.execute(
                    select(Settlement).where(
                        Settlement.tenant_id == tenant_id,
                        Settlement.idempotency_key == cleaned_idem,
                    )
                )
            ).scalar_one_or_none()
            if dup is not None:
                # The caller was authorized for `branch_id`, so anything else must not be returned to them.
                if (
                    dup.branch_id, dup.integration_id, dup.period_type, dup.period_start, dup.period_end,
                    dup.manual_adjustment_amount,
                ) != (
                    branch_id, integration_id, period_type, _ensure_utc(period_start), _ensure_utc(period_end),
                    normalize_money(manual_adjustment_amount, "manual_adjustment_amount"),
                ) or (
                    automatic_rate is None
                    and dup.partner_deductions_amount
                    != normalize_money(partner_deductions_amount, "partner_deductions_amount")
                ):
                    raise SettlementConflictError("This idempotency key already created a different settlement.")
                return await self._build_detail(db, tenant_id=tenant_id, settlement=dup), True

        cleaned_notes = notes.strip() if isinstance(notes, str) and notes.strip() else None
        adj_norm = normalize_money(manual_adjustment_amount, "manual_adjustment_amount")
        if adj_norm != ZERO_MONEY and cleaned_notes is None:
            raise SettlementValidationError(
                "A clear note explaining manual_adjustment_amount is required when non-zero."
            )

        br_exists = (
            await db.execute(
                select(Branch.id).where(Branch.tenant_id == tenant_id, Branch.id == branch_id)
            )
        ).scalar_one_or_none()
        if br_exists is None:
            raise SettlementNotFoundError("Branch not found.")

        integ = (
            await db.execute(
                select(Integration).where(
                    Integration.tenant_id == tenant_id,
                    Integration.id == integration_id,
                )
            )
        ).scalar_one_or_none()
        if integ is None:
            raise SettlementNotFoundError("Partner integration not found.")

        eligible_rows = await self._load_eligible_rows(
            db,
            tenant_id=tenant_id,
            branch_id=branch_id,
            integration_id=integration_id,
            period_start=period_start,
            period_end=period_end,
            currency=currency,
        )
        if not eligible_rows:
            raise SettlementValidationError(
                "No eligible HANDED_TO_COURIER un-settled orders found in the selected period."
            )

        currencies = {o.currency.strip().upper() for o, _ in eligible_rows}
        if len(currencies) > 1:
            raise SettlementValidationError(
                f"Mixed currencies found in period ({sorted(currencies)}); specify a single currency."
            )
        resolved_currency = next(iter(currencies))

        if automatic_rate is not None:
            from backend.app.services.settlement_automation import commission
            partner_deductions_amount = commission(
                (restaurant_sales(o) for o, _ in eligible_rows), automatic_rate)
        totals = compute_settlement_totals(
            order_totals=[restaurant_sales(o) for o, _ in eligible_rows],
            partner_deductions_amount=partner_deductions_amount,
            manual_adjustment_amount=adj_norm,
        )

        # Lock eligible operational rows in deterministic order (`ordura_app` has UPDATE
        # privilege on `order_operations_states`, never on Inbound `orders`) to serialize
        # concurrent settlement creation without expanding privileges on `orders`.
        order_ids = sorted(o.id for o, _ in eligible_rows)
        await db.execute(
            select(OrderOperationsState.order_id)
            .where(
                OrderOperationsState.tenant_id == tenant_id,
                OrderOperationsState.order_id.in_(order_ids),
            )
            .order_by(OrderOperationsState.order_id.asc())
            .with_for_update()
        )
        already_claimed = (
            await db.execute(
                select(SettlementOrder.order_id).where(
                    SettlementOrder.tenant_id == tenant_id,
                    SettlementOrder.order_id.in_(order_ids),
                    SettlementOrder.is_active.is_(True),
                )
            )
        ).scalars().all()
        if already_claimed:
            raise SettlementConflictError(
                "One or more orders were concurrently claimed by another active settlement."
            )

        settlement = Settlement(
            tenant_id=tenant_id,
            branch_id=branch_id,
            source_id=integ.source_id,
            integration_id=integ.id,
            currency=resolved_currency,
            period_type=period_type,
            period_start=_ensure_utc(period_start),
            period_end=_ensure_utc(period_end),
            status="DRAFT",
            orders_count=len(eligible_rows),
            gross_sales_amount=totals.gross_sales_amount,
            partner_deductions_amount=totals.partner_deductions_amount,
            manual_adjustment_amount=totals.manual_adjustment_amount,
            due_amount=totals.due_amount,
            paid_amount=ZERO_MONEY,
            remaining_amount=totals.remaining_amount,
            difference_amount=totals.difference_amount,
            notes=cleaned_notes,
            version=1,
            idempotency_key=cleaned_idem,
            created_by_user_id=actor_user_id,
        )
        db.add(settlement)
        await db.flush()

        for o, st in eligible_rows:
            db.add(
                SettlementOrder(
                    tenant_id=tenant_id,
                    settlement_id=settlement.id,
                    order_id=o.id,
                    branch_id=branch_id,
                    currency=resolved_currency,
                    order_external_id=o.external_order_id,
                    order_total_amount=restaurant_sales(o),
                    handed_to_courier_at=st.handed_to_courier_at,  # type: ignore[arg-type]
                    is_active=True,
                )
            )

        db.add(
            SettlementAuditEvent(
                tenant_id=tenant_id,
                settlement_id=settlement.id,
                branch_id=branch_id,
                event_type="SETTLEMENT_CREATED",
                from_status=None,
                to_status="DRAFT",
                amount=totals.due_amount,
                actor_user_id=actor_user_id,
                reason=cleaned_notes,
                idempotency_key=cleaned_idem,
                version_after=1,
                event_metadata={
                    "orders_count": len(eligible_rows),
                    "gross_sales_amount": str(totals.gross_sales_amount),
                    "partner_deductions_amount": str(totals.partner_deductions_amount),
                    "manual_adjustment_amount": str(totals.manual_adjustment_amount),
                },
            )
        )
        try:
            await db.flush()
        except IntegrityError as exc:
            msg = str(exc).lower()
            if "uq_settlement_orders_active_order" in msg:
                raise SettlementConflictError(
                    "One or more orders were concurrently claimed by another active settlement."
                ) from exc
            if "uq_settlements_idempotency_key" in msg:
                raise SettlementConflictError(
                    "Settlement idempotency key conflict; retry to fetch existing record."
                ) from exc
            raise

        await db.refresh(settlement)
        return await self._build_detail(db, tenant_id=tenant_id, settlement=settlement), False

    async def approve_settlement(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        settlement_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        expected_version: int,
        notes: Optional[str],
        idempotency_key: Optional[str],
    ) -> tuple[SettlementDetailDTO, bool]:
        cleaned_idem = idempotency_key.strip() if isinstance(idempotency_key, str) else None
        # Locked before the replay lookup, so a simultaneous copy of this request waits and then finds the first one.
        st = await self._lock_settlement(db, tenant_id=tenant_id, settlement_id=settlement_id)
        if cleaned_idem:
            dup_ev = (
                await db.execute(
                    select(SettlementAuditEvent).where(
                        SettlementAuditEvent.tenant_id == tenant_id,
                        SettlementAuditEvent.settlement_id == settlement_id,
                        SettlementAuditEvent.event_type == "SETTLEMENT_APPROVED",
                        SettlementAuditEvent.idempotency_key == cleaned_idem,
                    )
                )
            ).scalar_one_or_none()
            if dup_ev is not None:
                return await self._build_detail(db, tenant_id=tenant_id, settlement=st), True

        if st.version != expected_version:
            raise SettlementConflictError(
                f"Settlement version conflict: expected {expected_version}, actual {st.version}."
            )
        if st.status != "DRAFT":
            raise SettlementConflictError(
                f"Cannot approve settlement in status '{st.status}' (must be DRAFT)."
            )

        await self._assert_orders_unchanged(db, settlement=st)

        now_utc = datetime.now(timezone.utc)
        # Nothing is owed, so no payment could ever close it.
        st.status = "SETTLED" if st.due_amount == ZERO_MONEY else "APPROVED"
        if st.status == "SETTLED":
            st.settled_at = now_utc
        st.approved_by_user_id = actor_user_id
        st.approved_at = now_utc
        st.version += 1
        st.updated_at = now_utc
        db.add(
            SettlementAuditEvent(
                tenant_id=tenant_id,
                settlement_id=st.id,
                branch_id=st.branch_id,
                event_type="SETTLEMENT_APPROVED",
                from_status="DRAFT",
                to_status=st.status,
                amount=st.due_amount,
                actor_user_id=actor_user_id,
                reason=notes.strip() if notes and notes.strip() else None,
                idempotency_key=cleaned_idem,
                version_after=st.version,
                event_metadata={},
                occurred_at=now_utc,
            )
        )
        await db.flush()
        await db.refresh(st)
        return await self._build_detail(db, tenant_id=tenant_id, settlement=st), False

    async def record_payment(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        settlement_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        expected_version: int,
        amount: Decimal,
        payment_reference: Optional[str],
        notes: Optional[str],
        paid_at: Optional[datetime],
        idempotency_key: Optional[str],
    ) -> tuple[SettlementDetailDTO, bool]:
        cleaned_idem = idempotency_key.strip() if isinstance(idempotency_key, str) else None
        # Locked before the replay lookup, so a simultaneous copy of this request waits and then finds the first one.
        st = await self._lock_settlement(db, tenant_id=tenant_id, settlement_id=settlement_id)
        if cleaned_idem:
            dup_pay = (
                await db.execute(
                    select(SettlementPayment).where(
                        SettlementPayment.tenant_id == tenant_id,
                        SettlementPayment.settlement_id == settlement_id,
                        SettlementPayment.idempotency_key == cleaned_idem,
                    )
                )
            ).scalar_one_or_none()
            if dup_pay is not None:
                if dup_pay.amount != normalize_money(amount, "amount") or dup_pay.payment_reference != (
                    (payment_reference or "").strip() or None
                ):
                    raise SettlementConflictError("This idempotency key already recorded a different payment.")
                return await self._build_detail(db, tenant_id=tenant_id, settlement=st), True

        if st.version != expected_version:
            raise SettlementConflictError(
                f"Settlement version conflict: expected {expected_version}, actual {st.version}."
            )

        new_paid, new_remaining, new_status = compute_payment_outcome(
            current_status=st.status,
            due_amount=st.due_amount,
            paid_amount=st.paid_amount,
            payment_amount=amount,
        )
        amt_norm = normalize_money(amount, "amount")
        now_utc = datetime.now(timezone.utc)
        effective_paid_at = _ensure_utc(paid_at) if paid_at is not None else now_utc
        if effective_paid_at > now_utc + timedelta(minutes=5):  # small allowance for the caller's clock
            raise SettlementValidationError("'paid_at' cannot be in the future.")
        prev_status = st.status

        st.paid_amount = new_paid
        st.remaining_amount = new_remaining
        st.status = new_status
        if new_status == "SETTLED":
            st.settled_at = now_utc
        st.version += 1
        st.updated_at = now_utc

        db.add(
            SettlementPayment(
                tenant_id=tenant_id,
                settlement_id=st.id,
                branch_id=st.branch_id,
                amount=amt_norm,
                currency=st.currency.strip().upper(),
                payment_reference=(
                    payment_reference.strip()
                    if payment_reference and payment_reference.strip()
                    else None
                ),
                notes=notes.strip() if notes and notes.strip() else None,
                idempotency_key=cleaned_idem,
                recorded_by_user_id=actor_user_id,
                paid_at=effective_paid_at,
            )
        )
        db.add(
            SettlementAuditEvent(
                tenant_id=tenant_id,
                settlement_id=st.id,
                branch_id=st.branch_id,
                event_type="PAYMENT_RECORDED",
                from_status=prev_status,
                to_status=new_status,
                amount=amt_norm,
                actor_user_id=actor_user_id,
                reason=notes.strip() if notes and notes.strip() else None,
                idempotency_key=cleaned_idem,
                version_after=st.version,
                event_metadata={
                    "paid_amount_after": str(new_paid),
                    "remaining_amount_after": str(new_remaining),
                },
                occurred_at=now_utc,
            )
        )
        await db.flush()
        await db.refresh(st)
        return await self._build_detail(db, tenant_id=tenant_id, settlement=st), False

    async def cancel_settlement(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        settlement_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        expected_version: int,
        reason: str,
        idempotency_key: Optional[str],
    ) -> tuple[SettlementDetailDTO, bool]:
        cleaned_reason = reason.strip() if isinstance(reason, str) else ""
        if not cleaned_reason:
            raise SettlementValidationError("A non-empty cancellation reason is required.")

        cleaned_idem = idempotency_key.strip() if isinstance(idempotency_key, str) else None
        # Locked before the replay lookup, so a simultaneous copy of this request waits and then finds the first one.
        st = await self._lock_settlement(db, tenant_id=tenant_id, settlement_id=settlement_id)
        if cleaned_idem:
            dup_ev = (
                await db.execute(
                    select(SettlementAuditEvent).where(
                        SettlementAuditEvent.tenant_id == tenant_id,
                        SettlementAuditEvent.settlement_id == settlement_id,
                        SettlementAuditEvent.event_type == "SETTLEMENT_CANCELLED",
                        SettlementAuditEvent.idempotency_key == cleaned_idem,
                    )
                )
            ).scalar_one_or_none()
            if dup_ev is not None:
                return await self._build_detail(db, tenant_id=tenant_id, settlement=st), True

        if st.version != expected_version:
            raise SettlementConflictError(
                f"Settlement version conflict: expected {expected_version}, actual {st.version}."
            )
        if st.status not in ("DRAFT", "APPROVED"):
            raise SettlementConflictError(
                f"Cannot cancel settlement in status '{st.status}'."
            )
        if st.paid_amount > ZERO_MONEY:
            raise SettlementConflictError("Cannot cancel a settlement that already has payments.")

        now_utc = datetime.now(timezone.utc)
        prev_status = st.status
        st.status = "CANCELLED"
        st.cancelled_at = now_utc
        st.cancel_reason = cleaned_reason
        st.version += 1
        st.updated_at = now_utc

        # Release claimed orders so they can cleanly enter a replacement settlement
        await db.execute(
            update(SettlementOrder)
            .where(
                SettlementOrder.tenant_id == tenant_id,
                SettlementOrder.settlement_id == st.id,
                SettlementOrder.is_active.is_(True),
            )
            .values(is_active=False)
        )
        db.add(
            SettlementAuditEvent(
                tenant_id=tenant_id,
                settlement_id=st.id,
                branch_id=st.branch_id,
                event_type="SETTLEMENT_CANCELLED",
                from_status=prev_status,
                to_status="CANCELLED",
                amount=st.due_amount,
                actor_user_id=actor_user_id,
                reason=cleaned_reason,
                idempotency_key=cleaned_idem,
                version_after=st.version,
                event_metadata={"released_orders": True},
                occurred_at=now_utc,
            )
        )
        await db.flush()
        await db.refresh(st)
        return await self._build_detail(db, tenant_id=tenant_id, settlement=st), False


default_settlement_service = SettlementService()
