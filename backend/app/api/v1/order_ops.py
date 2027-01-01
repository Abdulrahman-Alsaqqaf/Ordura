"""
ORDURA Restaurant Order Operations Endpoints (`/api/v1/order-ops` — Slice S2, `ADR-008`).

Exposes 3 Cashier-ready operational endpoints strictly enforcing:
- Dynamic branch-scoped permissions (`orders.read`, `orders.accept`, `orders.reject`, `orders.update_status`).
- Direct `ordura_app` `FORCE RLS` + branch assignment isolation.
- Optimistic `version` locking, `idempotency_key`, SLA delay alert (zero auto-reject),
  and append-only transition timeline terminating at `HANDED_TO_COURIER`.
"""

from __future__ import annotations

import math
from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, log_security_event, require_tenant_dashboard_user
from backend.app.core.config import Settings, settings
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.order_models import Order
from backend.app.schemas.common import PaginatedResponse
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.schemas.order_ops import (
    OperationalOrderStatus,
    OrderOperationsDetailDTO,
    OrderOpsQueueItemDTO,
    OrderOpsQueueStage,
    OrderTransitionRequest,
    OrderTransitionResponse,
)
from backend.app.services.outbound_sync_service import default_outbound_sync_service
from backend.app.services.order_ops_service import (
    REQUIRED_PERMISSION_BY_TARGET,
    OrderOpsBranchDeniedError,
    OrderOpsInvalidTransitionError,
    OrderOpsNotFoundError,
    OrderOpsService,
    OrderOpsValidationError,
    OrderOpsVersionConflictError,
    default_order_ops_service,
)
from backend.app.services.permission_service import (
    OverrideRule,
    PermissionDeniedError,
    PermissionService,
    default_permission_service,
    evaluate_effective_permissions,
)

router = APIRouter()


def get_order_ops_service() -> OrderOpsService:
    return default_order_ops_service


def get_permission_service() -> PermissionService:
    return default_permission_service


def _active_sla_seconds(request: Request) -> int:
    cfg: Settings = getattr(request.app.state, "settings", settings)
    return int(cfg.ORDER_OPS_ACCEPT_SLA_SECONDS)


@router.get(
    "/queue",
    response_model=PaginatedResponse[OrderOpsQueueItemDTO],
    status_code=status.HTTP_200_OK,
    summary="List Cashier operational order queue with SLA delay alerts",
)
async def list_order_ops_queue(
    request: Request,
    operational_status: Optional[OperationalOrderStatus] = Query(default=None),
    branch_id: Optional[uuid.UUID] = Query(default=None),
    overdue_only: bool = Query(default=False),
    stage: Optional[OrderOpsQueueStage] = Query(
        default=None,
        description="`active`: orders that still need work, earliest deadline first. "
        "`finished`: handed over, rejected or cancelled orders, and orders the partner cancelled "
        "before they were accepted, newest first.",
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: OrderOpsService = Depends(get_order_ops_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> PaginatedResponse[OrderOpsQueueItemDTO]:
    try:
        permitted_branch_ids: Optional[list[uuid.UUID]] = None
        if branch_id is None and principal.role in ("BRANCH_SUPERVISOR", "CASHIER"):
            overrides = await perm_service.load_user_overrides(
                db,
                tenant_id=principal.tenant_id,
                user_id=principal.user_id,
            )
            rules = [
                OverrideRule(
                    permission_key=row.permission_key,
                    branch_id=row.branch_id,
                    is_granted=row.is_granted,
                )
                for row in overrides
            ]
            permitted_branch_ids = [
                bid
                for bid in principal.assigned_branch_ids
                if "orders.read"
                in evaluate_effective_permissions(
                    role=principal.role,
                    assigned_branch_ids=principal.assigned_branch_ids,
                    overrides=rules,
                    branch_id=bid,
                )
            ]
            if not permitted_branch_ids:
                raise PermissionDeniedError("Missing required permission: orders.read")
        else:
            await perm_service.assert_has_permission(
                db,
                tenant_id=principal.tenant_id,
                user_id=principal.user_id,
                role=principal.role,
                assigned_branch_ids=principal.assigned_branch_ids,
                permission_key="orders.read",
                branch_id=branch_id,
            )
        items, total = await service.list_queue(
            db,
            tenant_id=principal.tenant_id,
            role=principal.role,
            assigned_branch_ids=(
                permitted_branch_ids
                if permitted_branch_ids is not None
                else principal.assigned_branch_ids
            ),
            sla_seconds=_active_sla_seconds(request),
            operational_status=operational_status,
            branch_id=branch_id,
            overdue_only=overdue_only,
            stage=stage,
            page=page,
            page_size=page_size,
        )
        await db.commit()
    except (PermissionDeniedError, OrderOpsBranchDeniedError) as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 0
    return PaginatedResponse[OrderOpsQueueItemDTO](
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get(
    "/{order_id}",
    response_model=OrderOperationsDetailDTO,
    status_code=status.HTTP_200_OK,
    summary="Get order operational state, SLA alert, and full transition timeline",
)
async def get_order_ops_detail(
    order_id: uuid.UUID,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: OrderOpsService = Depends(get_order_ops_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> OrderOperationsDetailDTO:
    try:
        state_dto, events = await service.get_order_ops_detail(
            db,
            tenant_id=principal.tenant_id,
            order_id=order_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            sla_seconds=_active_sla_seconds(request),
        )
        await perm_service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key="orders.read",
            branch_id=state_dto.branch_id,
        )
        await db.commit()
    except OrderOpsNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (PermissionDeniedError, OrderOpsBranchDeniedError) as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    return OrderOperationsDetailDTO(**state_dto.model_dump(), events=events)


@router.post(
    "/{order_id}/transitions",
    response_model=OrderTransitionResponse,
    status_code=status.HTTP_200_OK,
    summary="Apply a validated Cashier operational transition with optimistic locking and idempotency",
    responses={
        409: {
            "description": (
                "Stale `version`, transition not allowed from the current status, or `idempotency_key` "
                "already used for another target status."
            )
        },
    },
)
async def transition_order_ops_status(
    order_id: uuid.UUID,
    body: OrderTransitionRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: OrderOpsService = Depends(get_order_ops_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> OrderTransitionResponse:
    required_perm = REQUIRED_PERMISSION_BY_TARGET.get(body.target_status)
    if required_perm is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Target status '{body.target_status}' cannot be set directly.",
        )

    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    try:
        # Resolve owning branch & partner metadata under tenant RLS before committing
        order_meta_res = await db.execute(
            select(Order.branch_id, Order.external_order_id, Order.source_id, DeliveryPartner.code)
            .join(DeliveryPartner, DeliveryPartner.id == Order.source_id)
            .where(
                Order.tenant_id == principal.tenant_id,
                Order.id == order_id,
            )
        )
        order_meta = order_meta_res.one_or_none()
        if order_meta is None:
            raise OrderOpsNotFoundError("Order not found.")
        branch_id, external_order_id, source_id, source_code = order_meta

        await perm_service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key=required_perm,
            branch_id=branch_id,
        )

        state_dto, event_dto, is_replay = await service.apply_transition(
            db,
            tenant_id=principal.tenant_id,
            order_id=order_id,
            actor_user_id=principal.user_id,
            target_status=body.target_status,
            expected_version=body.expected_version,
            reason=body.reason,
            idempotency_key=body.idempotency_key,
            sla_seconds=_active_sla_seconds(request),
        )
        if not is_replay and body.target_status in ("REJECTED", "CANCELLED_EXCEPTION"):
            await log_security_event(
                db,
                tenant_id=principal.tenant_id,
                actor_type="USER",
                actor_id=str(principal.user_id),
                action=(
                    "ORDER_REJECTED"
                    if body.target_status == "REJECTED"
                    else "ORDER_CANCELLED_EXCEPTION"
                ),
                resource_type="order_operations_state",
                resource_id=str(order_id),
                status="SUCCESS",
                ip_address=ip,
                user_agent=ua,
                details={
                    "branch_id": str(branch_id),
                    "reason": body.reason.strip() if body.reason else None,
                    "version_after": state_dto.version,
                },
            )
        # Durable Transactional Outbox (Migration 013): persist ORDER_STATUS event
        # atomically in the SAME DB transaction as the order transition!
        if not is_replay:
            await default_outbound_sync_service.enqueue_order_status_sync(
                db,
                tenant_id=principal.tenant_id,
                branch_id=branch_id,
                actor_user_id=principal.user_id,
                source_id=source_id,
                source_code=source_code,
                ordura_order_id=order_id,
                external_order_id=external_order_id,
                operational_status=state_dto.operational_status,
                version=state_dto.version,
                reason=body.reason,
                occurred_at=event_dto.occurred_at,
            )
        await db.commit()
    except OrderOpsNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (PermissionDeniedError, OrderOpsBranchDeniedError) as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except (OrderOpsInvalidTransitionError, OrderOpsVersionConflictError) as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except OrderOpsValidationError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return OrderTransitionResponse(
        state=state_dto,
        event=event_dto,
        idempotent_replay=is_replay,
        metadata={"permission_checked": required_perm},
    )
