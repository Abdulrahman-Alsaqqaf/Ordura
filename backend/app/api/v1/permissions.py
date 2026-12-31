"""
ORDURA Dynamic Permissions Management Endpoints (`/api/v1/permissions` — Slice S1, `ADR-008`).

Exposes 5 tenant-scoped endpoints enforcing DB-authoritative dynamic permissions,
`Tenant`/`Branch` isolation under `ordura_app` `FORCE RLS`, and `security_audit_logs`.
"""

from __future__ import annotations

from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, log_security_event, require_tenant_dashboard_user
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.schemas.permission import (
    EffectivePermissionsResponse,
    PermissionDefinitionDTO,
    UpsertUserPermissionRequest,
    UserPermissionOverrideDTO,
)
from backend.app.services.permission_service import (
    PermissionDeniedError,
    PermissionNotFoundError,
    PermissionService,
    PermissionValidationError,
    default_permission_service,
)

router = APIRouter()


def get_permission_service() -> PermissionService:
    return default_permission_service


def _client_meta(request: Request) -> tuple[Optional[str], Optional[str]]:
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    return ip, ua


@router.get(
    "",
    response_model=list[PermissionDefinitionDTO],
    status_code=status.HTTP_200_OK,
    summary="List canonical dynamic permission keys",
)
async def list_permissions(
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: PermissionService = Depends(get_permission_service),
) -> list[PermissionDefinitionDTO]:
    try:
        await service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key="permissions.manage",
        )
    except PermissionDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    items = await service.list_catalog(db)
    return [PermissionDefinitionDTO.model_validate(item) for item in items]


@router.get(
    "/me",
    response_model=EffectivePermissionsResponse,
    status_code=status.HTTP_200_OK,
    summary="Resolve current user's effective dynamic permissions",
)
async def get_my_permissions(
    branch_id: Optional[uuid.UUID] = Query(default=None),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: PermissionService = Depends(get_permission_service),
) -> EffectivePermissionsResponse:
    if (
        branch_id is not None
        and principal.role in ("BRANCH_SUPERVISOR", "CASHIER")
        and branch_id not in set(principal.assigned_branch_ids)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Branch access denied.",
        )
    effective, overrides = await service.resolve_effective_for_user(
        db,
        tenant_id=principal.tenant_id,
        user_id=principal.user_id,
        role=principal.role,
        assigned_branch_ids=principal.assigned_branch_ids,
        branch_id=branch_id,
    )
    return EffectivePermissionsResponse(
        user_id=principal.user_id,
        role=principal.role,
        branch_id=branch_id,
        effective_permissions=sorted(effective),
        overrides=[UserPermissionOverrideDTO.model_validate(o) for o in overrides],
    )


@router.get(
    "/users/{user_id}",
    response_model=EffectivePermissionsResponse,
    status_code=status.HTTP_200_OK,
    summary="Inspect a tenant user's explicit permission overrides and effective set",
)
async def get_user_permissions(
    user_id: uuid.UUID,
    branch_id: Optional[uuid.UUID] = Query(default=None),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: PermissionService = Depends(get_permission_service),
) -> EffectivePermissionsResponse:
    try:
        await service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key="permissions.manage",
        )
        target = await service._get_tenant_user(
            db, tenant_id=principal.tenant_id, target_user_id=user_id
        )
        assigned = await service.load_assigned_branch_ids(
            db, tenant_id=principal.tenant_id, user_id=target.id
        )
        effective, overrides = await service.resolve_effective_for_user(
            db,
            tenant_id=principal.tenant_id,
            user_id=target.id,
            role=target.role,
            assigned_branch_ids=assigned,
            branch_id=branch_id,
        )
    except PermissionDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except PermissionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return EffectivePermissionsResponse(
        user_id=target.id,
        role=target.role,
        branch_id=branch_id,
        effective_permissions=sorted(effective),
        overrides=[UserPermissionOverrideDTO.model_validate(o) for o in overrides],
    )


@router.put(
    "/users/{user_id}",
    response_model=UserPermissionOverrideDTO,
    status_code=status.HTTP_200_OK,
    summary="Grant or deny a dynamic permission for a tenant user (tenant-wide or branch-scoped)",
)
async def upsert_user_permission(
    user_id: uuid.UUID,
    body: UpsertUserPermissionRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: PermissionService = Depends(get_permission_service),
) -> UserPermissionOverrideDTO:
    ip, ua = _client_meta(request)
    try:
        await service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key="permissions.manage",
        )
        await service.assert_may_change_permission(
            db,
            principal,
            target_user_id=user_id,
            permission_key=body.permission_key,
            branch_id=body.branch_id,
            gives_access=body.is_granted,
        )
        row = await service.upsert_user_permission(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            target_user_id=user_id,
            permission_key=body.permission_key,
            branch_id=body.branch_id,
            is_granted=body.is_granted,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="PERMISSION_GRANTED" if body.is_granted else "PERMISSION_DENIED",
            resource_type="user_permission",
            resource_id=str(row.id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={
                "target_user_id": str(user_id),
                "permission_key": row.permission_key,
                "branch_id": str(row.branch_id) if row.branch_id else None,
                "is_granted": row.is_granted,
            },
        )
        await db.commit()
    except PermissionDeniedError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except PermissionNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionValidationError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return UserPermissionOverrideDTO.model_validate(row)


@router.delete(
    "/users/{user_id}/{permission_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove an explicit dynamic permission override",
)
async def delete_user_permission(
    user_id: uuid.UUID,
    permission_id: uuid.UUID,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: PermissionService = Depends(get_permission_service),
) -> None:
    ip, ua = _client_meta(request)
    try:
        await service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key="permissions.manage",
        )
        removed = await service.revoke_user_permission(
            db,
            tenant_id=principal.tenant_id,
            target_user_id=user_id,
            permission_id=permission_id,
        )
        # Removing a denial gives the permission back, so it needs the same right as granting it.
        await service.assert_may_change_permission(
            db,
            principal,
            target_user_id=user_id,
            permission_key=removed.permission_key,
            branch_id=removed.branch_id,
            gives_access=not removed.is_granted,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="PERMISSION_REVOKED",
            resource_type="user_permission",
            resource_id=str(removed.id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={
                "target_user_id": str(user_id),
                "permission_key": removed.permission_key,
                "branch_id": str(removed.branch_id) if removed.branch_id else None,
            },
        )
        await db.commit()
    except PermissionDeniedError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except PermissionNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
