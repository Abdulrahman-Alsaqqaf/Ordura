"""
ORDURA Restaurant Order Operations Domain Service (`ADR-008`, Slice S2).

Implements the operational Cashier order lifecycle strictly decoupled from
`raw_events.derived_state`, `processing_jobs.state`, and `Inbound` `orders.status`:

  PENDING_RESTAURANT -> ACCEPTED -> PREPARING -> READY_FOR_PICKUP -> HANDED_TO_COURIER
  PENDING_RESTAURANT -> REJECTED                     (reason required)
  ACCEPTED | PREPARING | READY_FOR_PICKUP -> CANCELLED_EXCEPTION (reason required)

Operational responsibility ends at `HANDED_TO_COURIER` (`DELIVERED` remains a future/inbound
reference status only). SLA delay alert flags `is_acceptance_overdue=True` with ZERO auto-reject.
Optimistic `version` + `SELECT ... FOR UPDATE` + `idempotency_key` guarantee zero lost or
duplicate updates when multiple staff members operate concurrently.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional
import uuid

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.order_models import Order, OrderItem
from backend.app.models.order_ops_models import (
    OrderOperationEvent,
    OrderOperationsState,
)
from backend.app.schemas.order_ops import (
    OrderOperationEventDTO,
    OrderOperationsStateDTO,
    OrderOpsQueueItemDTO,
    OrderOpsQueueLineDTO,
)

OPERATIONAL_STATUSES: frozenset[str] = frozenset(
    {
        "PENDING_RESTAURANT",
        "ACCEPTED",
        "PREPARING",
        "READY_FOR_PICKUP",
        "HANDED_TO_COURIER",
        "REJECTED",
        "CANCELLED_EXCEPTION",
    }
)

OPERATIONAL_TERMINAL_STATUSES: frozenset[str] = frozenset(
    {"HANDED_TO_COURIER", "REJECTED", "CANCELLED_EXCEPTION"}
)

ALLOWED_OPS_TRANSITIONS: dict[str, frozenset[str]] = {
    "PENDING_RESTAURANT": frozenset({"ACCEPTED", "REJECTED"}),
    "ACCEPTED": frozenset({"PREPARING", "CANCELLED_EXCEPTION"}),
    "PREPARING": frozenset({"READY_FOR_PICKUP", "CANCELLED_EXCEPTION"}),
    "READY_FOR_PICKUP": frozenset({"HANDED_TO_COURIER", "CANCELLED_EXCEPTION"}),
    "HANDED_TO_COURIER": frozenset(),
    "REJECTED": frozenset(),
    "CANCELLED_EXCEPTION": frozenset(),
}

REQUIRED_PERMISSION_BY_TARGET: dict[str, str] = {
    "ACCEPTED": "orders.accept",
    "REJECTED": "orders.reject",
    "PREPARING": "orders.update_status",
    "READY_FOR_PICKUP": "orders.update_status",
    "HANDED_TO_COURIER": "orders.update_status",
    "CANCELLED_EXCEPTION": "orders.reject",
}

# Accepting an order means the kitchen starts on it: the cashier never confirms twice.
# `orders.accept` covers the whole step; both states stay in the audit trail.
AUTOMATIC_NEXT_STATUS: dict[str, str] = {"ACCEPTED": "PREPARING"}

_TIMESTAMP_FIELD_BY_STATUS: dict[str, str] = {
    "ACCEPTED": "accepted_at",
    "PREPARING": "preparing_started_at",
    "READY_FOR_PICKUP": "ready_at",
    "HANDED_TO_COURIER": "handed_to_courier_at",
    "REJECTED": "rejected_at",
    "CANCELLED_EXCEPTION": "cancelled_exception_at",
}

REASON_REQUIRED_STATUSES: frozenset[str] = frozenset({"REJECTED", "CANCELLED_EXCEPTION"})


class OrderOpsError(Exception):
    """Base domain error for Order Operations."""


class OrderOpsNotFoundError(OrderOpsError):
    """Order not found within tenant scope (`404`)."""


class OrderOpsBranchDeniedError(OrderOpsError):
    """Caller lacks branch access (`403`)."""


class OrderOpsInvalidTransitionError(OrderOpsError):
    """Disallowed state machine transition (`409`)."""


class OrderOpsVersionConflictError(OrderOpsError):
    """Optimistic concurrency mismatch (`409`)."""


class OrderOpsValidationError(OrderOpsError):
    """Missing mandatory reason or invalid payload (`422`)."""


@dataclass(frozen=True)
class SlaStatus:
    is_acceptance_overdue: bool
    overdue_seconds: int


def compute_acceptance_sla(
    *,
    operational_status: str,
    accept_deadline_at: datetime,
    now_utc: Optional[datetime] = None,
) -> SlaStatus:
    """Computes acceptance delay alert without ever auto-rejecting the order."""
    if operational_status != "PENDING_RESTAURANT":
        return SlaStatus(is_acceptance_overdue=False, overdue_seconds=0)
    current = now_utc if now_utc is not None else datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    deadline = accept_deadline_at
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    delta = (current - deadline).total_seconds()
    if delta > 0:
        return SlaStatus(is_acceptance_overdue=True, overdue_seconds=int(delta))
    return SlaStatus(is_acceptance_overdue=False, overdue_seconds=0)


def validate_transition_rule(
    *,
    current_status: str,
    target_status: str,
    reason: Optional[str],
    order_status: Optional[str] = None,
) -> Optional[str]:
    """Pure state-machine transition and reason validator (zero DB I/O)."""
    if target_status not in OPERATIONAL_STATUSES or target_status == "PENDING_RESTAURANT":
        raise OrderOpsInvalidTransitionError(
            f"Unsupported operational target status: '{target_status}'."
        )
    if order_status == "CANCELLED" and target_status not in {"REJECTED", "CANCELLED_EXCEPTION"}:
        raise OrderOpsInvalidTransitionError("Partner cancelled this order.")
    allowed = ALLOWED_OPS_TRANSITIONS.get(current_status, frozenset())
    if target_status not in allowed:
        raise OrderOpsInvalidTransitionError(
            f"Invalid transition from '{current_status}' to '{target_status}'."
        )
    cleaned_reason = reason.strip() if isinstance(reason, str) else None
    if cleaned_reason == "":
        cleaned_reason = None
    if target_status in REASON_REQUIRED_STATUSES and cleaned_reason is None:
        raise OrderOpsValidationError(
            f"A non-empty reason is required when transitioning to '{target_status}'."
        )
    return cleaned_reason


def _state_to_dto(
    state: OrderOperationsState,
    external_order_id: str,
    *,
    now_utc: Optional[datetime] = None,
    order_status: Optional[str] = None,
) -> OrderOperationsStateDTO:
    # Nobody is late with an order that the partner has already cancelled.
    sla = (
        SlaStatus(is_acceptance_overdue=False, overdue_seconds=0)
        if order_status == "CANCELLED"
        else compute_acceptance_sla(
            operational_status=state.operational_status,
            accept_deadline_at=state.accept_deadline_at,
            now_utc=now_utc,
        )
    )
    return OrderOperationsStateDTO(
        order_id=state.order_id,
        external_order_id=external_order_id,
        branch_id=state.branch_id,
        operational_status=state.operational_status,  # type: ignore[arg-type]
        version=state.version,
        accept_deadline_at=state.accept_deadline_at,
        is_acceptance_overdue=sla.is_acceptance_overdue,
        overdue_seconds=sla.overdue_seconds,
        accepted_at=state.accepted_at,
        preparing_started_at=state.preparing_started_at,
        ready_at=state.ready_at,
        handed_to_courier_at=state.handed_to_courier_at,
        rejected_at=state.rejected_at,
        cancelled_exception_at=state.cancelled_exception_at,
        reason=state.reason,
        last_actor_user_id=state.last_actor_user_id,
        updated_at=state.updated_at,
    )


def _queue_item(
    state: OrderOperationsState,
    order: Order,
    partner: DeliveryPartner,
    lines: Iterable[tuple[str, int]],
    *,
    now_utc: datetime,
) -> OrderOpsQueueItemDTO:
    return OrderOpsQueueItemDTO(
        **_state_to_dto(
            state, order.external_order_id, now_utc=now_utc, order_status=order.status
        ).model_dump(),
        source_code=partner.code,
        source_name=partner.name,
        placed_at=order.placed_at,
        currency=order.currency,
        total_amount=order.total_amount,
        delivery_fee=order.delivery_fee,
        cancelled_by_partner=order.status == "CANCELLED",
        lines=[OrderOpsQueueLineDTO(item_name=name, quantity=qty) for name, qty in lines],
    )


class OrderOpsService:
    """Tenant/branch-isolated Order Operations service executed under `ordura_app` RLS."""

    async def enroll_missing_orders(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        sla_seconds: int,
        branch_ids: Optional[Iterable[uuid.UUID]] = None,
        order_id: Optional[uuid.UUID] = None,
    ) -> int:
        """
        Idempotently enrolls Inbound `orders` rows into `order_operations_states`
        (`PENDING_RESTAURANT`) without touching `WorkerRuntime` or `T45` triggers.
        """
        branch_filter_sql = ""
        params: dict[str, object] = {
            "tenant_id": tenant_id,
            "sla_seconds": int(sla_seconds),
        }
        if order_id is not None:
            branch_filter_sql += " AND o.id = :order_id"
            params["order_id"] = order_id
        if branch_ids is not None:
            b_list = list(branch_ids)
            if not b_list:
                return 0
            branch_filter_sql += " AND o.branch_id = ANY(:branch_ids)"
            params["branch_ids"] = b_list

        res = await db.execute(
            text(
                f"""
                WITH inserted AS (
                    INSERT INTO public.order_operations_states (
                        tenant_id, order_id, branch_id, operational_status, version, accept_deadline_at
                    )
                    SELECT
                        o.tenant_id,
                        o.id,
                        o.branch_id,
                        'PENDING_RESTAURANT',
                        1,
                        o.received_at + make_interval(secs => :sla_seconds)
                    FROM public.orders o
                    LEFT JOIN public.order_operations_states s
                        ON s.tenant_id = o.tenant_id AND s.order_id = o.id
                    WHERE o.tenant_id = :tenant_id
                      AND s.id IS NULL
                      {branch_filter_sql}
                    ON CONFLICT (tenant_id, order_id) DO NOTHING
                    RETURNING tenant_id, order_id, branch_id
                )
                INSERT INTO public.order_operation_events (
                    tenant_id, order_id, branch_id, from_status, to_status,
                    actor_user_id, reason, idempotency_key, version_after, event_metadata
                )
                SELECT
                    i.tenant_id, i.order_id, i.branch_id, NULL, 'PENDING_RESTAURANT',
                    NULL, NULL, 'enroll:v1', 1, '{{"source":"inbound_enrollment"}}'::jsonb
                FROM inserted i
                ON CONFLICT (tenant_id, order_id, idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING
                """
            ),
            params,
        )
        return int(res.rowcount or 0)

    async def get_order_ops_detail(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        role: str,
        assigned_branch_ids: Iterable[uuid.UUID],
        sla_seconds: int,
    ) -> tuple[OrderOperationsStateDTO, list[OrderOperationEventDTO]]:
        order_res = await db.execute(
            select(Order.branch_id, Order.external_order_id, Order.status).where(
                Order.tenant_id == tenant_id,
                Order.id == order_id,
            )
        )
        order_row = order_res.one_or_none()
        if order_row is None:
            raise OrderOpsNotFoundError("Order not found.")
        branch_id, external_order_id, order_status = order_row
        if role in ("BRANCH_SUPERVISOR", "CASHIER") and branch_id not in set(assigned_branch_ids):
            raise OrderOpsBranchDeniedError("Branch access denied.")

        await self.enroll_missing_orders(
            db, tenant_id=tenant_id, sla_seconds=sla_seconds, order_id=order_id
        )
        state_res = await db.execute(
            select(OrderOperationsState).where(
                OrderOperationsState.tenant_id == tenant_id,
                OrderOperationsState.order_id == order_id,
            )
        )
        state = state_res.scalar_one()
        events_res = await db.execute(
            select(OrderOperationEvent)
            .where(
                OrderOperationEvent.tenant_id == tenant_id,
                OrderOperationEvent.order_id == order_id,
            )
            .order_by(
                OrderOperationEvent.occurred_at.asc(),
                OrderOperationEvent.version_after.asc(),
                OrderOperationEvent.id.asc(),
            )
        )
        events = [OrderOperationEventDTO.model_validate(e) for e in events_res.scalars().all()]
        return _state_to_dto(state, external_order_id, order_status=order_status), events

    async def list_queue(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        role: str,
        assigned_branch_ids: Iterable[uuid.UUID],
        sla_seconds: int,
        operational_status: Optional[str] = None,
        branch_id: Optional[uuid.UUID] = None,
        overdue_only: bool = False,
        stage: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[OrderOpsQueueItemDTO], int]:
        allowed_branches: Optional[list[uuid.UUID]] = None
        if role in ("BRANCH_SUPERVISOR", "CASHIER"):
            b_set = set(assigned_branch_ids)
            if branch_id is not None and branch_id not in b_set:
                raise OrderOpsBranchDeniedError("Branch access denied.")
            allowed_branches = [branch_id] if branch_id is not None else list(b_set)
            if not allowed_branches:
                return [], 0
        elif branch_id is not None:
            allowed_branches = [branch_id]

        await self.enroll_missing_orders(
            db,
            tenant_id=tenant_id,
            sla_seconds=sla_seconds,
            branch_ids=allowed_branches,
        )

        stmt = (
            select(OrderOperationsState, Order, DeliveryPartner)
            .join(
                Order,
                (Order.tenant_id == OrderOperationsState.tenant_id)
                & (Order.id == OrderOperationsState.order_id),
            )
            .join(DeliveryPartner, DeliveryPartner.id == Order.source_id)
            .where(OrderOperationsState.tenant_id == tenant_id)
        )
        if allowed_branches is not None:
            stmt = stmt.where(OrderOperationsState.branch_id.in_(allowed_branches))
        # The partner cancelled it before the restaurant accepted: nobody has to work on it.
        is_withdrawn = and_(
            OrderOperationsState.operational_status == "PENDING_RESTAURANT",
            Order.status == "CANCELLED",
        )
        if operational_status is not None:
            matches = OrderOperationsState.operational_status == operational_status
            if stage == "finished" and operational_status == "CANCELLED_EXCEPTION":
                matches = or_(matches, is_withdrawn)
            stmt = stmt.where(matches)

        if stage is not None:
            is_finished = or_(
                OrderOperationsState.operational_status.in_(OPERATIONAL_TERMINAL_STATUSES),
                is_withdrawn,
            )
            stmt = stmt.where(is_finished if stage == "finished" else ~is_finished)

        now_utc = datetime.now(timezone.utc)
        if overdue_only:
            stmt = stmt.where(
                OrderOperationsState.operational_status == "PENDING_RESTAURANT",
                OrderOperationsState.accept_deadline_at < now_utc,
                Order.status != "CANCELLED",
            )

        count_stmt = select(func.count()).select_from(
            stmt.with_only_columns(OrderOperationsState.id).subquery()
        )
        total = int((await db.execute(count_stmt)).scalar() or 0)

        rows = (
            await db.execute(
                stmt.order_by(
                    OrderOperationsState.updated_at.desc()
                    if stage == "finished"
                    else OrderOperationsState.accept_deadline_at.asc(),
                    OrderOperationsState.id.asc(),
                )
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).all()
        lines: dict[uuid.UUID, list[tuple[str, int]]] = {}
        if rows:
            line_rows = await db.execute(
                select(OrderItem.order_id, OrderItem.item_name, OrderItem.quantity)
                .where(
                    OrderItem.tenant_id == tenant_id,
                    OrderItem.order_id.in_([order.id for _, order, _ in rows]),
                )
                .order_by(OrderItem.order_id, OrderItem.line_no)
            )
            for order_id, name, quantity in line_rows:
                lines.setdefault(order_id, []).append((name, quantity))
        items = [
            _queue_item(state, order, partner, lines.get(order.id, []), now_utc=now_utc)
            for state, order, partner in rows
        ]
        return items, total

    async def apply_transition(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        target_status: str,
        expected_version: int,
        reason: Optional[str],
        idempotency_key: Optional[str],
        sla_seconds: int,
    ) -> tuple[OrderOperationsStateDTO, Optional[OrderOperationEventDTO], bool]:
        """
        Atomically applies a validated operational transition with:
        - `SELECT ... FOR UPDATE` row lock + `expected_version` optimistic check.
        - `idempotency_key` deduplication under that lock, so a retry that overlaps the first
          request replays its result. A key reused for another target status is refused.
        - Append-only `order_operation_events` audit entry per state entered.
        - `AUTOMATIC_NEXT_STATUS`: accepting also starts preparation in the same transaction.
          The returned event is the requested one; the returned state is the final one.
        """
        order_res = await db.execute(
            select(Order.id, Order.branch_id, Order.external_order_id).where(
                Order.tenant_id == tenant_id,
                Order.id == order_id,
            )
        )
        order_row = order_res.one_or_none()
        if order_row is None:
            raise OrderOpsNotFoundError("Order not found.")
        _, branch_id, external_order_id = order_row

        await self.enroll_missing_orders(
            db, tenant_id=tenant_id, sla_seconds=sla_seconds, order_id=order_id
        )

        # Exclusive row lock preventing concurrent double-accept or lost updates
        state_res = await db.execute(
            select(OrderOperationsState)
            .where(
                OrderOperationsState.tenant_id == tenant_id,
                OrderOperationsState.order_id == order_id,
            )
            .with_for_update()
        )
        state = state_res.scalar_one()

        cleaned_idem = idempotency_key.strip() if isinstance(idempotency_key, str) else None
        if cleaned_idem:
            existing_event = (
                await db.execute(
                    select(OrderOperationEvent).where(
                        OrderOperationEvent.tenant_id == tenant_id,
                        OrderOperationEvent.order_id == order_id,
                        OrderOperationEvent.idempotency_key == cleaned_idem,
                    )
                )
            ).scalar_one_or_none()
            if existing_event is not None:
                if existing_event.to_status != target_status:
                    raise OrderOpsInvalidTransitionError(
                        "This idempotency key was already used for another transition."
                    )
                return (
                    _state_to_dto(state, external_order_id),
                    OrderOperationEventDTO.model_validate(existing_event),
                    True,
                )

        if state.version != expected_version:
            raise OrderOpsVersionConflictError(
                f"Order operational version conflict: expected {expected_version}, actual {state.version}."
            )

        # Check the latest partner status after locking operations and handling replays.
        order_status = (await db.execute(
            select(Order.status).where(Order.tenant_id == tenant_id, Order.id == order_id)
        )).scalar_one()
        cleaned_reason = validate_transition_rule(
            order_status=order_status,
            current_status=state.operational_status,
            target_status=target_status,
            reason=reason,
        )

        now_utc = datetime.now(timezone.utc)
        state.last_actor_user_id = actor_user_id
        state.updated_at = now_utc
        if target_status in REASON_REQUIRED_STATUSES:
            state.reason = cleaned_reason

        requested_event: Optional[OrderOperationEvent] = None
        step: Optional[str] = target_status
        while step is not None:
            event_row = OrderOperationEvent(
                tenant_id=tenant_id,
                order_id=order_id,
                branch_id=branch_id,
                from_status=state.operational_status,
                to_status=step,
                actor_user_id=actor_user_id,
                reason=cleaned_reason,
                idempotency_key=cleaned_idem if requested_event is None else None,
                version_after=state.version + 1,
                event_metadata={"origin": "STAFF" if requested_event is None else "AUTOMATIC"},
                occurred_at=now_utc,
            )
            db.add(event_row)
            requested_event = requested_event or event_row
            state.operational_status = step
            state.version += 1
            setattr(state, _TIMESTAMP_FIELD_BY_STATUS[step], now_utc)
            step = AUTOMATIC_NEXT_STATUS.get(step)
        assert requested_event is not None

        await db.flush()
        await db.refresh(requested_event)
        await db.refresh(state)
        return (
            _state_to_dto(state, external_order_id, now_utc=now_utc),
            OrderOperationEventDTO.model_validate(requested_event),
            False,
        )


default_order_ops_service = OrderOpsService()
