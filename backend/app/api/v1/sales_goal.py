"""The sales a restaurant wants from each branch every month."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, log_security_event, require_tenant_dashboard_user
from backend.app.core.rls import clear_rls_context
from backend.app.models.branch import Branch
from backend.app.models.security_audit_log import SecurityAuditLog
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.permission_service import PermissionDeniedError, default_permission_service

router = APIRouter()
_GOAL_SET = "SALES_GOAL_SET"


class SalesGoalDTO(BaseModel):
    """The same goal holds for every month until it is changed; null means no goal."""

    branch_id: uuid.UUID
    goal_yer: Optional[Decimal] = None
    set_at: Optional[datetime] = None


class SetSalesGoalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal_yer: Optional[Decimal] = Field(
        description="Monthly sales in rials, without delivery fees; null removes the goal.",
        ge=1000, le=Decimal("9999999999"), decimal_places=0,
    )


async def _check_branch(db: AsyncSession, principal: TenantDashboardPrincipal, branch_id: uuid.UUID) -> None:
    try:
        await default_permission_service.assert_has_permission(
            db, tenant_id=principal.tenant_id, user_id=principal.user_id, role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids, permission_key="orders.read", branch_id=branch_id,
        )
        allowed = await db.scalar(select(Branch.id).where(
            Branch.tenant_id == principal.tenant_id, Branch.id == branch_id, Branch.is_active))
    except PermissionDeniedError:
        allowed = None
    if principal.role == "CASHIER" or allowed is None:
        await clear_rls_context(db)
        raise HTTPException(403, "Branch access denied")


async def _latest(db: AsyncSession, principal: TenantDashboardPrincipal, branch_id: uuid.UUID) -> SalesGoalDTO:
    row = (await db.execute(
        select(SecurityAuditLog.details, SecurityAuditLog.created_at)
        .where(SecurityAuditLog.tenant_id == principal.tenant_id, SecurityAuditLog.action == _GOAL_SET,
               SecurityAuditLog.resource_id == str(branch_id), SecurityAuditLog.status == "SUCCESS")
        .order_by(SecurityAuditLog.created_at.desc()).limit(1))).first()
    goal = row.details.get("goal_yer") if row else None
    return SalesGoalDTO(branch_id=branch_id, goal_yer=goal, set_at=row.created_at if goal else None)


_ERRORS: dict = {
    401: {"description": "Missing or invalid Bearer JWT."},
    403: {"description": "Role or branch not allowed."},
}


@router.get("/sales-goal", response_model=SalesGoalDTO, responses=_ERRORS,
            summary="Get the monthly sales goal of a branch")
async def get_sales_goal(
    branch_id: uuid.UUID = Query(...),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
) -> SalesGoalDTO:
    await _check_branch(db, principal, branch_id)
    return await _latest(db, principal, branch_id)


@router.put("/sales-goal", response_model=SalesGoalDTO, responses=_ERRORS,
            summary="Set or remove the monthly sales goal of a branch")
async def set_sales_goal(
    body: SetSalesGoalRequest,
    branch_id: uuid.UUID = Query(...),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
) -> SalesGoalDTO:
    """
    Kept as an append-only event, so who changed the goal and when stays on record; the latest one counts.
    """
    if principal.role != "RESTAURANT_ADMIN":
        await clear_rls_context(db)
        raise HTTPException(403, "Only the restaurant admin sets the goal")
    await _check_branch(db, principal, branch_id)
    await log_security_event(
        db, tenant_id=principal.tenant_id, actor_type="USER", actor_id=str(principal.user_id),
        action=_GOAL_SET, resource_type="branch", resource_id=str(branch_id), status="SUCCESS",
        details={"goal_yer": None if body.goal_yer is None else str(int(body.goal_yer))},
    )
    saved = await _latest(db, principal, branch_id)
    await db.commit()
    return saved
