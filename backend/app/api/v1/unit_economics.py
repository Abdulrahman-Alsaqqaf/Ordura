"""
ORDURA Unit Economics & Margin Protection Endpoints (`/api/v1/unit-economics` — Slice M2a).

Exposes 4 tenant-isolated endpoints under direct `ordura_app` PostgreSQL RLS:
- `GET  /api/v1/unit-economics/overview` (`RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`; `403` for `CASHIER` & `PLATFORM_SUPER_ADMIN`)
- `PUT  /api/v1/unit-economics/items/{menu_item_id}` (`RESTAURANT_ADMIN` only)
- `PUT  /api/v1/unit-economics/categories/{category_id}` (`RESTAURANT_ADMIN` only)
- `POST /api/v1/unit-economics/commission-terms` (`RESTAURANT_ADMIN` only)
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, log_security_event, require_tenant_dashboard_user
from backend.app.core.rls import clear_rls_context
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.schemas.unit_economics import (
    CategoryMarginDefaultDTO,
    CreatePartnerCommissionTermRequest,
    ItemUnitEconomicsDTO,
    PartnerCommissionTermDTO,
    UnitEconomicsOverviewResponse,
    UpsertCategoryMarginDefaultRequest,
    UpsertItemUnitEconomicsRequest,
)
from backend.app.services.unit_economics_service import (
    UnitEconomicsAccessDeniedError,
    UnitEconomicsConflictError,
    UnitEconomicsNotFoundError,
    UnitEconomicsService,
    UnitEconomicsValidationError,
    default_unit_economics_service,
)

router = APIRouter()


def get_unit_economics_service() -> UnitEconomicsService:
    """FastAPI dependency returning active UnitEconomicsService (overridable in tests)."""
    return default_unit_economics_service


def _meta(request: Request) -> tuple[Optional[str], Optional[str]]:
    return (request.client.host if request.client else None, request.headers.get("user-agent"))


async def _enforce_read_role(db: AsyncSession, principal: TenantDashboardPrincipal) -> None:
    if principal.role not in ("RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"):
        await clear_rls_context(db)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Unit economics are restricted to RESTAURANT_ADMIN and BRANCH_SUPERVISOR.",
        )


async def _enforce_write_role(db: AsyncSession, principal: TenantDashboardPrincipal) -> None:
    if principal.role != "RESTAURANT_ADMIN":
        await clear_rls_context(db)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only RESTAURANT_ADMIN can modify unit economics or commission terms.",
        )


@router.get(
    "/overview",
    response_model=UnitEconomicsOverviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Get estimated unit economics, commission terms, and margin alerts",
    responses={
        401: {"description": "Missing or invalid Bearer JWT."},
        403: {"description": "Forbidden role (CASHIER/PLATFORM_SUPER_ADMIN) or unauthorized branch."},
    },
)
async def get_unit_economics_overview(
    branch_id: Optional[uuid.UUID] = Query(default=None),
    as_of: Optional[datetime] = Query(default=None),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: UnitEconomicsService = Depends(get_unit_economics_service),
) -> UnitEconomicsOverviewResponse:
    await _enforce_read_role(db, principal)
    if as_of is not None and (as_of.tzinfo is None or as_of.utcoffset() is None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="'as_of' must include an explicit timezone offset.",
        )
    try:
        return await service.get_overview(
            db,
            principal=principal,
            branch_id=branch_id,
            as_of=as_of,
        )
    except UnitEconomicsAccessDeniedError as exc:
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from None
    except UnitEconomicsValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from None


@router.put(
    "/items/{menu_item_id}",
    response_model=ItemUnitEconomicsDTO,
    status_code=status.HTTP_200_OK,
    summary="Set or update estimated unit cost or margin override for a menu item",
    responses={
        401: {"description": "Missing or invalid Bearer JWT."},
        403: {"description": "Restricted strictly to RESTAURANT_ADMIN."},
        404: {"description": "Menu item not found within tenant scope."},
        422: {"description": "Invalid cost or margin override input."},
    },
)
async def upsert_item_unit_economics(
    menu_item_id: uuid.UUID,
    body: UpsertItemUnitEconomicsRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: UnitEconomicsService = Depends(get_unit_economics_service),
) -> ItemUnitEconomicsDTO:
    await _enforce_write_role(db, principal)
    ip, ua = _meta(request)
    try:
        dto = await service.upsert_item_unit_economics(
            db,
            principal=principal,
            menu_item_id=menu_item_id,
            estimated_cost_yer=body.estimated_cost_yer,
            margin_override_pct=body.margin_override_pct,
            notes=body.notes,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="ITEM_UNIT_ECONOMICS_UPDATED",
            resource_type="item_unit_economics",
            resource_id=str(menu_item_id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details=dto.model_dump(mode="json"),
        )
        await db.commit()
        return dto
    except UnitEconomicsAccessDeniedError as exc:
        await db.rollback()
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from None
    except UnitEconomicsNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from None
    except UnitEconomicsValidationError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from None


@router.put(
    "/categories/{category_id}",
    response_model=CategoryMarginDefaultDTO,
    status_code=status.HTTP_200_OK,
    summary="Set or update default estimated margin percentage for a menu category",
    responses={
        401: {"description": "Missing or invalid Bearer JWT."},
        403: {"description": "Restricted strictly to RESTAURANT_ADMIN."},
        404: {"description": "Menu category not found within tenant scope."},
        422: {"description": "Invalid default margin percentage."},
    },
)
async def upsert_category_margin_default(
    category_id: uuid.UUID,
    body: UpsertCategoryMarginDefaultRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: UnitEconomicsService = Depends(get_unit_economics_service),
) -> CategoryMarginDefaultDTO:
    await _enforce_write_role(db, principal)
    ip, ua = _meta(request)
    try:
        dto = await service.upsert_category_margin_default(
            db,
            principal=principal,
            category_id=category_id,
            default_margin_pct=body.default_margin_pct,
            notes=body.notes,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="CATEGORY_MARGIN_DEFAULT_UPDATED",
            resource_type="category_margin_default",
            resource_id=str(category_id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details=dto.model_dump(mode="json"),
        )
        await db.commit()
        return dto
    except UnitEconomicsAccessDeniedError as exc:
        await db.rollback()
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from None
    except UnitEconomicsNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from None
    except UnitEconomicsValidationError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from None


@router.post(
    "/commission-terms",
    response_model=PartnerCommissionTermDTO,
    status_code=status.HTTP_201_CREATED,
    summary="Create an effective-dated partner commission term and calculation basis",
    responses={
        401: {"description": "Missing or invalid Bearer JWT."},
        403: {"description": "Restricted strictly to RESTAURANT_ADMIN."},
        404: {"description": "Partner integration not found within tenant scope."},
        409: {"description": "Overlapping or duplicate effective window."},
        422: {"description": "Invalid commission rate, timezone, or window."},
    },
)
async def create_partner_commission_term(
    body: CreatePartnerCommissionTermRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: UnitEconomicsService = Depends(get_unit_economics_service),
) -> PartnerCommissionTermDTO:
    await _enforce_write_role(db, principal)
    ip, ua = _meta(request)
    try:
        dto = await service.create_commission_term(
            db,
            principal=principal,
            integration_id=body.integration_id,
            commission_rate=body.commission_rate,
            calculation_basis=body.calculation_basis,
            effective_from=body.effective_from,
            effective_to=body.effective_to,
            notes=body.notes,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="PARTNER_COMMISSION_TERM_CREATED",
            resource_type="partner_commission_term",
            resource_id=str(dto.id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details=dto.model_dump(mode="json"),
        )
        await db.commit()
        return dto
    except UnitEconomicsAccessDeniedError as exc:
        await db.rollback()
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from None
    except UnitEconomicsNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from None
    except UnitEconomicsConflictError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
    except UnitEconomicsValidationError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from None
