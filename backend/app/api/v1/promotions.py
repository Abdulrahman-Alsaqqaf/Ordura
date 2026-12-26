"""
ORDURA Targeted Promotions Endpoints (`/api/v1/promotions` — `ADR-007`, Slice S5).
Guarded by `catalog.manage_promotions` for mutations; ZERO discount-bearer assumptions.
"""

from __future__ import annotations

from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, log_security_event, require_tenant_dashboard_user
from backend.app.core.rls import clear_rls_context
from backend.app.schemas.catalog_s5 import (
    CreatePromotionRequest,
    PromotionDTO,
    UpdatePromotionRequest,
)
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.catalog_pricing_service import (
    CatalogPricingService,
    CatalogS5NotFoundError,
    CatalogS5ValidationError,
    default_catalog_pricing_service,
)
from backend.app.services.permission_service import (
    PermissionDeniedError,
    PermissionService,
    default_permission_service,
)

router = APIRouter()


def get_catalog_pricing_service() -> CatalogPricingService:
    return default_catalog_pricing_service


def get_permission_service() -> PermissionService:
    return default_permission_service


def _meta(request: Request) -> tuple[Optional[str], Optional[str]]:
    return (request.client.host if request.client else None, request.headers.get("user-agent"))


async def _assert_promo_perm(
    db: AsyncSession, perm_service: PermissionService, principal: TenantDashboardPrincipal
) -> None:
    try:
        await perm_service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key="catalog.manage_promotions",
        )
    except PermissionDeniedError as exc:
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("", response_model=list[PromotionDTO], status_code=status.HTTP_200_OK)
async def list_promotions(
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogPricingService = Depends(get_catalog_pricing_service),
) -> list[PromotionDTO]:
    return await service.list_promotions(db, tenant_id=principal.tenant_id)


@router.post("", response_model=PromotionDTO, status_code=status.HTTP_201_CREATED)
async def create_promotion(
    body: CreatePromotionRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogPricingService = Depends(get_catalog_pricing_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> PromotionDTO:
    await _assert_promo_perm(db, perm_service, principal)
    ip, ua = _meta(request)
    try:
        dto = await service.create_promotion(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            title_ar=body.title_ar,
            title_en=body.title_en,
            description_ar=body.description_ar,
            discount_type=body.discount_type,
            discount_value=body.discount_value,
            currency=body.currency,
            starts_at=body.starts_at,
            ends_at=body.ends_at,
            is_active=body.is_active,
            item_ids=body.item_ids,
            integration_ids=body.integration_ids,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="PROMOTION_CREATED",
            resource_type="promotion",
            resource_id=str(dto.id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={"discount_type": dto.discount_type, "discount_value": str(dto.discount_value)},
        )
        await db.commit()
        return dto
    except CatalogS5NotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except CatalogS5ValidationError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("/{promotion_id}", response_model=PromotionDTO, status_code=status.HTTP_200_OK)
async def update_promotion(
    promotion_id: uuid.UUID,
    body: UpdatePromotionRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogPricingService = Depends(get_catalog_pricing_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> PromotionDTO:
    await _assert_promo_perm(db, perm_service, principal)
    ip, ua = _meta(request)
    try:
        dto = await service.update_promotion(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            promotion_id=promotion_id,
            payload=body.model_dump(exclude_unset=True),
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="PROMOTION_UPDATED",
            resource_type="promotion",
            resource_id=str(dto.id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={"version": dto.version, "is_active": dto.is_active},
        )
        await db.commit()
        return dto
    except CatalogS5NotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except CatalogS5ValidationError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
