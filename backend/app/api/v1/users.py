"""
ORDURA Restaurant Users & Branch Assignments Endpoints (`/api/v1/users` — Parallel Track `v1.1 §5.3`).
Strictly enforces `users.manage` dynamic permission under `ordura_app` `FORCE RLS`.
Supports `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`, and `CASHIER` roles.
"""

from __future__ import annotations

from typing import Optional, Sequence
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, log_security_event, require_tenant_dashboard_user
from backend.app.core.rls import clear_rls_context
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.schemas.users import (
    AssignUserBranchesRequest,
    CreateUserRequest,
    UpdateUserRequest,
    UserSummaryDTO,
)
from backend.app.services.permission_service import (
    PermissionDeniedError,
    PermissionService,
    default_permission_service,
)
from backend.app.services.user_management_service import (
    UserManagementService,
    UserMgmtConflictError,
    UserMgmtNotFoundError,
    default_user_management_service,
)

router = APIRouter()


def get_user_management_service() -> UserManagementService:
    return default_user_management_service


def get_permission_service() -> PermissionService:
    return default_permission_service


def _meta(request: Request) -> tuple[Optional[str], Optional[str]]:
    return (request.client.host if request.client else None, request.headers.get("user-agent"))


async def _assert_users_perm(
    db: AsyncSession, perm_service: PermissionService, principal: TenantDashboardPrincipal
) -> None:
    try:
        await perm_service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key="users.manage",
        )
    except PermissionDeniedError as exc:
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


_BEYOND_OWN_ACCESS = "Only a RESTAURANT_ADMIN can give access beyond their own."


async def _assert_may_manage(
    db: AsyncSession,
    service: UserManagementService,
    perm_service: PermissionService,
    principal: TenantDashboardPrincipal,
    user_id: uuid.UUID,
    new_branch_ids: Sequence[uuid.UUID] = (),
) -> None:
    if principal.role == "RESTAURANT_ADMIN":
        return
    target = await service.get_user(db, tenant_id=principal.tenant_id, target_user_id=user_id)
    try:
        await perm_service.assert_may_manage_account(db, principal, target, new_branch_ids=new_branch_ids)
    except PermissionDeniedError as exc:
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("", response_model=list[UserSummaryDTO], status_code=status.HTTP_200_OK)
async def list_users(
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: UserManagementService = Depends(get_user_management_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> list[UserSummaryDTO]:
    await _assert_users_perm(db, perm_service, principal)
    users = await service.list_users(db, tenant_id=principal.tenant_id)
    if principal.role == "RESTAURANT_ADMIN":
        return users
    own = set(principal.assigned_branch_ids)
    return [
        u for u in users
        if u.id == principal.user_id or (u.role != "RESTAURANT_ADMIN" and set(u.assigned_branch_ids) <= own)
    ]


@router.post("", response_model=UserSummaryDTO, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: CreateUserRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: UserManagementService = Depends(get_user_management_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> UserSummaryDTO:
    await _assert_users_perm(db, perm_service, principal)
    if principal.role != "RESTAURANT_ADMIN" and (
        body.role == "RESTAURANT_ADMIN" or not set(body.branch_ids) <= set(principal.assigned_branch_ids)
    ):
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_BEYOND_OWN_ACCESS)
    ip, ua = _meta(request)
    try:
        dto = await service.create_user(
            db,
            tenant_id=principal.tenant_id,
            email=body.email,
            full_name=body.full_name,
            phone=body.phone,
            password=body.password,
            role=body.role,
            branch_ids=body.branch_ids,
            is_active=body.is_active,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="USER_CREATED",
            resource_type="user",
            resource_id=str(dto.id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={"role": dto.role, "branch_count": len(dto.assigned_branch_ids)},
        )
        await db.commit()
        return dto
    except UserMgmtNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except UserMgmtConflictError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.patch("/{user_id}", response_model=UserSummaryDTO, status_code=status.HTTP_200_OK)
async def update_user(
    user_id: uuid.UUID,
    body: UpdateUserRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: UserManagementService = Depends(get_user_management_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> UserSummaryDTO:
    await _assert_users_perm(db, perm_service, principal)
    ip, ua = _meta(request)
    if body.password is not None:
        raise HTTPException(403, detail="Use the authenticated password change endpoint.")
    if principal.role != "RESTAURANT_ADMIN" and body.role == "RESTAURANT_ADMIN":
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_BEYOND_OWN_ACCESS)
    try:
        await _assert_may_manage(db, service, perm_service, principal, user_id)
        dto = await service.update_user(
            db,
            tenant_id=principal.tenant_id,
            target_user_id=user_id,
            fields_set=set(body.model_fields_set),
            full_name=body.full_name,
            phone=body.phone,
            role=body.role,
            is_active=body.is_active,
            password=body.password,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="USER_UPDATED",
            resource_type="user",
            resource_id=str(dto.id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={"role": dto.role, "is_active": dto.is_active},
        )
        await db.commit()
        return dto
    except UserMgmtNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except UserMgmtConflictError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.put("/{user_id}/branches", response_model=UserSummaryDTO, status_code=status.HTTP_200_OK)
async def assign_user_branches(
    user_id: uuid.UUID,
    body: AssignUserBranchesRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: UserManagementService = Depends(get_user_management_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> UserSummaryDTO:
    await _assert_users_perm(db, perm_service, principal)
    ip, ua = _meta(request)
    try:
        await _assert_may_manage(db, service, perm_service, principal, user_id, body.branch_ids)
        dto = await service.assign_branches(
            db,
            tenant_id=principal.tenant_id,
            target_user_id=user_id,
            branch_ids=body.branch_ids,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="USER_BRANCHES_ASSIGNED",
            resource_type="user",
            resource_id=str(dto.id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={"branch_ids": [str(b) for b in dto.assigned_branch_ids]},
        )
        await db.commit()
        return dto
    except UserMgmtNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
