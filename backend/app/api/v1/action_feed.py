"""
ORDURA Unified Action Feed & Owner Daily Brief Endpoints (`/api/v1/actions` — Slice M2b).

Exposes 2 tenant-and-branch RLS-isolated endpoints:
- `GET  /api/v1/actions/feed`
- `POST /api/v1/actions/{decision_id}/act`

Strictly blocks `CASHIER` and `PLATFORM_SUPER_ADMIN` with `403` and calls `clear_rls_context(db)`.
"""

from __future__ import annotations

from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, log_security_event, require_tenant_dashboard_user
from backend.app.core.rls import clear_rls_context
from backend.app.schemas.action_feed import (
    ActionFeedResponse,
    ActOnDecisionRequest,
    ActOnDecisionResponse,
    DecisionStatusLiteral,
)
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.action_feed_service import (
    ActionFeedAccessDeniedError,
    ActionFeedNotFoundError,
    ActionFeedService,
    ActionFeedValidationError,
    default_action_feed_service,
)

router = APIRouter()


def get_action_feed_service() -> ActionFeedService:
    """FastAPI dependency returning active ActionFeedService (overridable in tests)."""
    return default_action_feed_service


def _meta(request: Request) -> tuple[Optional[str], Optional[str]]:
    return (request.client.host if request.client else None, request.headers.get("user-agent"))


async def _enforce_role(db: AsyncSession, principal: TenantDashboardPrincipal) -> None:
    if principal.role not in ("RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"):
        await clear_rls_context(db)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Action Feed is restricted to RESTAURANT_ADMIN and BRANCH_SUPERVISOR.",
        )


@router.get(
    "/feed",
    response_model=ActionFeedResponse,
    status_code=status.HTTP_200_OK,
    summary="Get unified Action Feed and 4-line Arabic Owner Daily Brief for a branch",
    responses={
        401: {"description": "Missing or invalid Bearer JWT."},
        403: {"description": "Forbidden role (CASHIER/PLATFORM_SUPER_ADMIN) or unauthorized branch."},
    },
)
async def get_action_feed(
    branch_id: uuid.UUID = Query(..., description="Authorized active branch UUID."),
    status_filter: Optional[DecisionStatusLiteral] = Query(default=None, alias="status"),
    decision_type: Optional[str] = Query(default=None, max_length=48),
    include_training: bool = Query(default=False),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: ActionFeedService = Depends(get_action_feed_service),
) -> ActionFeedResponse:
    await _enforce_role(db, principal)
    try:
        return await service.get_action_feed(
            db,
            principal=principal,
            branch_id=branch_id,
            status_filter=status_filter,
            decision_type_filter=decision_type,
            include_training=include_training,
        )
    except ActionFeedAccessDeniedError as exc:
        await db.rollback()
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from None
    except ActionFeedValidationError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from None


@router.post(
    "/{decision_id}/act",
    response_model=ActOnDecisionResponse,
    status_code=status.HTTP_200_OK,
    summary="Record a human decision action (review, accept, dismiss with cooldown, snooze, resolve)",
    responses={
        401: {"description": "Missing or invalid Bearer JWT."},
        403: {"description": "Forbidden role or unauthorized branch."},
        404: {"description": "Decision item not found within tenant scope."},
        422: {"description": "Missing dismiss_reason, invalid cooldown_days, or past snoozed_until."},
    },
)
async def act_on_decision(
    decision_id: uuid.UUID,
    body: ActOnDecisionRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: ActionFeedService = Depends(get_action_feed_service),
) -> ActOnDecisionResponse:
    await _enforce_role(db, principal)
    ip, ua = _meta(request)
    try:
        res = await service.act_on_decision(
            db,
            principal=principal,
            decision_id=decision_id,
            to_status=body.to_status,
            dismiss_reason=body.dismiss_reason,
            cooldown_days=body.cooldown_days,
            snoozed_until=body.snoozed_until,
            note=body.note,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action=f"DECISION_{body.to_status}",
            resource_type="decision_item",
            resource_id=str(decision_id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={
                "to_status": body.to_status,
                "dismiss_reason": body.dismiss_reason,
                "cooldown_days": body.cooldown_days,
            },
        )
        await db.commit()
        return res
    except ActionFeedAccessDeniedError as exc:
        await db.rollback()
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from None
    except ActionFeedNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from None
    except ActionFeedValidationError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from None
