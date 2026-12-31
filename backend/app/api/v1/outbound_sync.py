"""
ORDURA Slice S6 Outbound Catalog Synchronization Endpoints (`/api/v1/catalog/sync/*`).

Security & Isolation:
- `ordura_app` strictly enforces single-tenant `FORCE RLS` (`ordura.current_tenant_id`).
- `PLATFORM_SUPER_ADMIN` denied (`403 Forbidden`).
- Mutations require dynamic permissions matching entity type (`catalog.manage_prices`,
  `catalog.manage_inventory` for availability retries, `catalog.manage_promotions` for promo retries).
- Manual retries & reconciliation write immutable audit entries (`catalog_audit_events` + `security_audit_logs`).
- ZERO partner tokens/secrets ever exposed in DTOs or error responses.
"""

from __future__ import annotations

from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, log_security_event, require_tenant_dashboard_user
from backend.app.core.rls import clear_rls_context
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.schemas.outbound_sync import (
    OutboundEntityType,
    OutboundSyncEventDTO,
    OutboundSyncStatus,
    PartnerCircuitBreakerDTO,
    PartnerSyncStateDTO,
    ReconcileRequest,
    ReconciliationRunDTO,
    ResyncItemRequest,
    ResyncItemResponse,
    RetryEventResponse,
)
from backend.app.services.outbound_sync_service import (
    OutboundSyncConflictError,
    OutboundSyncNotFoundError,
    OutboundSyncService,
    default_outbound_sync_service,
)
from backend.app.services.permission_service import (
    PermissionDeniedError,
    PermissionService,
    default_permission_service,
)

router = APIRouter()


def get_outbound_sync_service() -> OutboundSyncService:
    return default_outbound_sync_service


def get_permission_service() -> PermissionService:
    return default_permission_service


def _meta(request: Request) -> tuple[Optional[str], Optional[str]]:
    return (request.client.host if request.client else None, request.headers.get("user-agent"))


async def _assert_perm(
    db: AsyncSession,
    perm_service: PermissionService,
    principal: TenantDashboardPrincipal,
    key: str,
    branch_id: Optional[uuid.UUID] = None,
) -> None:
    try:
        await perm_service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key=key,
            branch_id=branch_id,
        )
    except PermissionDeniedError as exc:
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("/sync/events", response_model=list[OutboundSyncEventDTO], status_code=status.HTTP_200_OK)
async def list_sync_events(
    integration_id: Optional[uuid.UUID] = Query(default=None),
    entity_id: Optional[uuid.UUID] = Query(default=None),
    sync_status: Optional[OutboundSyncStatus] = Query(default=None),
    entity_type: Optional[OutboundEntityType] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: OutboundSyncService = Depends(get_outbound_sync_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> list[OutboundSyncEventDTO]:
    return await service.list_events(
        db,
        tenant_id=principal.tenant_id,
        integration_id=integration_id,
        entity_id=entity_id,
        sync_status=sync_status,
        entity_type=entity_type,
        order_branch_ids=await perm_service.permitted_branch_ids(db, principal, "orders.read"),
        limit=limit,
    )


@router.get("/sync/states", response_model=list[PartnerSyncStateDTO], status_code=status.HTTP_200_OK)
async def list_sync_states(
    integration_id: Optional[uuid.UUID] = Query(default=None),
    entity_type: Optional[OutboundEntityType] = Query(default=None),
    entity_id: Optional[uuid.UUID] = Query(default=None),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: OutboundSyncService = Depends(get_outbound_sync_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> list[PartnerSyncStateDTO]:
    return await service.list_states(
        db,
        tenant_id=principal.tenant_id,
        integration_id=integration_id,
        entity_type=entity_type,
        entity_id=entity_id,
        order_branch_ids=await perm_service.permitted_branch_ids(db, principal, "orders.read"),
    )


@router.get(
    "/sync/circuit-breakers",
    response_model=list[PartnerCircuitBreakerDTO],
    status_code=status.HTTP_200_OK,
)
async def list_circuit_breakers(
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: OutboundSyncService = Depends(get_outbound_sync_service),
) -> list[PartnerCircuitBreakerDTO]:
    return await service.list_circuit_breakers(db, tenant_id=principal.tenant_id)


@router.post(
    "/sync/events/{event_id}/retry",
    response_model=RetryEventResponse,
    status_code=status.HTTP_200_OK,
)
async def retry_sync_event(
    event_id: uuid.UUID,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: OutboundSyncService = Depends(get_outbound_sync_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> RetryEventResponse:
    try:
        target = await service.get_event_for_permission_check(
            db, tenant_id=principal.tenant_id, event_id=event_id
        )
    except OutboundSyncNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    required_perm = (
        "orders.update_status"
        if target.entity_type == "ORDER_STATUS"
        else (
            "catalog.manage_inventory"
            if target.operation == "AVAILABILITY_UPDATE"
            else ("catalog.manage_promotions" if target.entity_type == "PROMOTION" else "catalog.manage_prices")
        )
    )
    await _assert_perm(
        db, perm_service, principal, required_perm,
        branch_id=target.branch_id if target.entity_type == "ORDER_STATUS" else None,
    )
    ip, ua = _meta(request)
    try:
        dto = await service.retry_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            event_id=event_id,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="OUTBOUND_SYNC_RETRY_REQUESTED",
            resource_type="outbound_sync_event",
            resource_id=str(dto.id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={"integration_id": str(dto.integration_id), "entity_id": str(dto.entity_id)},
        )
        await db.commit()
        return RetryEventResponse(event=dto)
    except OutboundSyncNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except OutboundSyncConflictError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post(
    "/sync/resync-item/{menu_item_id}",
    response_model=ResyncItemResponse,
    status_code=status.HTTP_200_OK,
)
async def resync_menu_item(
    menu_item_id: uuid.UUID,
    body: ResyncItemRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: OutboundSyncService = Depends(get_outbound_sync_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> ResyncItemResponse:
    await _assert_perm(db, perm_service, principal, "catalog.manage_prices")
    ip, ua = _meta(request)
    try:
        events, enqueued, unmapped = await service.resync_item(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            menu_item_id=menu_item_id,
            integration_ids=body.integration_ids,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="OUTBOUND_SYNC_ITEM_RESYNC",
            resource_type="menu_item",
            resource_id=str(menu_item_id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={"enqueued_count": enqueued, "unmapped_count": unmapped},
        )
        await db.commit()
        return ResyncItemResponse(
            menu_item_id=menu_item_id,
            enqueued_count=enqueued,
            unmapped_count=unmapped,
            events=events,
        )
    except OutboundSyncNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/sync/reconcile",
    response_model=list[ReconciliationRunDTO],
    status_code=status.HTTP_200_OK,
)
async def run_reconciliation(
    body: ReconcileRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: OutboundSyncService = Depends(get_outbound_sync_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> list[ReconciliationRunDTO]:
    await _assert_perm(db, perm_service, principal, "catalog.manage_prices")
    ip, ua = _meta(request)
    try:
        runs = await service.run_reconciliation(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            integration_id=body.integration_id,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="OUTBOUND_SYNC_RECONCILED",
            resource_type="integration",
            resource_id=str(body.integration_id) if body.integration_id else str(principal.tenant_id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={"runs": len(runs)},
        )
        await db.commit()
        return runs
    except OutboundSyncNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get(
    "/sync/reconcile/runs",
    response_model=list[ReconciliationRunDTO],
    status_code=status.HTTP_200_OK,
)
async def list_reconciliation_runs(
    limit: int = Query(default=30, ge=1, le=100),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: OutboundSyncService = Depends(get_outbound_sync_service),
) -> list[ReconciliationRunDTO]:
    return await service.list_reconciliation_runs(db, tenant_id=principal.tenant_id, limit=limit)
