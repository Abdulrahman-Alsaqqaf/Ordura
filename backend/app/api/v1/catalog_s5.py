"""
ORDURA Slice S5 Catalog Pricing, Categories, Partner Overrides, Apply-to-All,
Availability Toggle & Audit Endpoints (mounted under `/api/v1/catalog`).

Enforces S1 Dynamic Permissions (`ADR-007` + `ADR-008`):
- Read: `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`, `CASHIER` (tenant RLS).
- Categories / Base Price / Partner Override / Apply-to-All: `catalog.manage_prices`.
- Operational Availability (`is_available` out-of-stock toggle): `catalog.manage_inventory`.
- Audit Events: `catalog.manage_prices` OR `permissions.manage`.
"""

from __future__ import annotations

from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, log_security_event, require_tenant_dashboard_user
from backend.app.core.rls import clear_rls_context
from backend.app.schemas.catalog_s5 import (
    BulkApplyPriceRequest,
    BulkApplyPriceResponse,
    CatalogAuditEventDTO,
    CreateMenuCategoryRequest,
    MenuCategoryDTO,
    MenuItemPricingDetailDTO,
    ToggleItemAvailabilityRequest,
    UpdateMenuCategoryRequest,
    UpdateMenuItemPricingRequest,
    UpsertPartnerPriceRequest,
)
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.catalog_pricing_service import (
    CatalogPricingService,
    CatalogS5ConflictError,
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


async def _assert_perm(
    db: AsyncSession,
    perm_service: PermissionService,
    principal: TenantDashboardPrincipal,
    key: str,
) -> None:
    try:
        await perm_service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key=key,
        )
    except PermissionDeniedError as exc:
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


# --- Categories ---
@router.get("/categories", response_model=list[MenuCategoryDTO], status_code=status.HTTP_200_OK)
async def list_categories(
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogPricingService = Depends(get_catalog_pricing_service),
) -> list[MenuCategoryDTO]:
    return await service.list_categories(db, tenant_id=principal.tenant_id)


@router.post("/categories", response_model=MenuCategoryDTO, status_code=status.HTTP_201_CREATED)
async def create_category(
    body: CreateMenuCategoryRequest,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogPricingService = Depends(get_catalog_pricing_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> MenuCategoryDTO:
    await _assert_perm(db, perm_service, principal, "catalog.manage_prices")
    try:
        dto = await service.create_category(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            name_ar=body.name_ar,
            name_en=body.name_en,
            sort_order=body.sort_order,
            is_active=body.is_active,
        )
        await db.commit()
        return dto
    except CatalogS5ConflictError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.patch("/categories/{category_id}", response_model=MenuCategoryDTO, status_code=status.HTTP_200_OK)
async def update_category(
    category_id: uuid.UUID,
    body: UpdateMenuCategoryRequest,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogPricingService = Depends(get_catalog_pricing_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> MenuCategoryDTO:
    await _assert_perm(db, perm_service, principal, "catalog.manage_prices")
    try:
        dto = await service.update_category(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            category_id=category_id,
            name_ar=body.name_ar,
            name_en=body.name_en,
            sort_order=body.sort_order,
            is_active=body.is_active,
            fields_set=set(body.model_fields_set),
        )
        await db.commit()
        return dto
    except CatalogS5NotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except CatalogS5ConflictError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


# --- Pricing Views & Mutations ---
@router.get("/pricing", response_model=list[MenuItemPricingDetailDTO], status_code=status.HTTP_200_OK)
async def list_items_pricing(
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogPricingService = Depends(get_catalog_pricing_service),
) -> list[MenuItemPricingDetailDTO]:
    return await service.list_items_pricing(db, tenant_id=principal.tenant_id)


@router.get(
    "/items/{menu_item_id}/pricing",
    response_model=MenuItemPricingDetailDTO,
    status_code=status.HTTP_200_OK,
)
async def get_item_pricing(
    menu_item_id: uuid.UUID,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogPricingService = Depends(get_catalog_pricing_service),
) -> MenuItemPricingDetailDTO:
    try:
        return await service.get_item_pricing(
            db, tenant_id=principal.tenant_id, menu_item_id=menu_item_id
        )
    except CatalogS5NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.patch(
    "/items/{menu_item_id}/pricing",
    response_model=MenuItemPricingDetailDTO,
    status_code=status.HTTP_200_OK,
)
async def update_item_pricing(
    menu_item_id: uuid.UUID,
    body: UpdateMenuItemPricingRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogPricingService = Depends(get_catalog_pricing_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> MenuItemPricingDetailDTO:
    await _assert_perm(db, perm_service, principal, "catalog.manage_prices")
    ip, ua = _meta(request)
    try:
        dto = await service.update_base_pricing(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            menu_item_id=menu_item_id,
            base_price=body.base_price,
            currency=body.currency,
            description_ar=body.description_ar,
            description_en=body.description_en,
            category_id=body.category_id,
            image_url=body.image_url,
            is_popular=body.is_popular,
            modifiers=[m.model_dump() for m in body.modifiers] if body.modifiers is not None else None,
            reason=body.reason,
            fields_set=set(body.model_fields_set),
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="CATALOG_BASE_PRICE_UPDATED",
            resource_type="menu_item",
            resource_id=str(menu_item_id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={"base_price": str(dto.base_price), "currency": dto.currency},
        )
        await db.commit()
        return dto
    except CatalogS5NotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except CatalogS5ValidationError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put(
    "/items/{menu_item_id}/partner-prices/{integration_id}",
    response_model=MenuItemPricingDetailDTO,
    status_code=status.HTTP_200_OK,
)
async def upsert_partner_price(
    menu_item_id: uuid.UUID,
    integration_id: uuid.UUID,
    body: UpsertPartnerPriceRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogPricingService = Depends(get_catalog_pricing_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> MenuItemPricingDetailDTO:
    await _assert_perm(db, perm_service, principal, "catalog.manage_prices")
    ip, ua = _meta(request)
    try:
        dto = await service.upsert_partner_price(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            menu_item_id=menu_item_id,
            integration_id=integration_id,
            override_price=body.override_price,
            currency=body.currency,
            is_override_locked=body.is_override_locked,
            is_available=body.is_available,
            reason=body.reason,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="CATALOG_PARTNER_OVERRIDE_UPDATED",
            resource_type="menu_item_partner_price",
            resource_id=str(menu_item_id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={
                "integration_id": str(integration_id),
                "override_price": str(body.override_price) if body.override_price is not None else None,
                "is_override_locked": body.is_override_locked,
            },
        )
        await db.commit()
        return dto
    except CatalogS5NotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except CatalogS5ValidationError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# --- Availability (Out-of-stock toggle decoupled from archival is_active) ---
@router.patch(
    "/items/{menu_item_id}/availability",
    response_model=MenuItemPricingDetailDTO,
    status_code=status.HTTP_200_OK,
)
async def toggle_item_availability(
    menu_item_id: uuid.UUID,
    body: ToggleItemAvailabilityRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogPricingService = Depends(get_catalog_pricing_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> MenuItemPricingDetailDTO:
    await _assert_perm(db, perm_service, principal, "catalog.manage_inventory")
    ip, ua = _meta(request)
    try:
        dto = await service.toggle_availability(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            menu_item_id=menu_item_id,
            is_available=body.is_available,
            reason=body.reason,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="CATALOG_AVAILABILITY_CHANGED",
            resource_type="menu_item",
            resource_id=str(menu_item_id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={"is_available": body.is_available},
        )
        await db.commit()
        return dto
    except CatalogS5NotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


# --- Apply to All (Preview + Execute with Force Override default False) ---
@router.post(
    "/items/{menu_item_id}/apply-price/preview",
    response_model=BulkApplyPriceResponse,
    status_code=status.HTTP_200_OK,
)
async def preview_apply_price_to_all(
    menu_item_id: uuid.UUID,
    body: BulkApplyPriceRequest,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogPricingService = Depends(get_catalog_pricing_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> BulkApplyPriceResponse:
    await _assert_perm(db, perm_service, principal, "catalog.manage_prices")
    try:
        return await service.apply_price_to_all(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            menu_item_id=menu_item_id,
            integration_ids=body.integration_ids,
            force_override=body.force_override,
            dry_run=True,
            reason=body.reason,
        )
    except CatalogS5NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/items/{menu_item_id}/apply-price",
    response_model=BulkApplyPriceResponse,
    status_code=status.HTTP_200_OK,
)
async def apply_price_to_all(
    menu_item_id: uuid.UUID,
    body: BulkApplyPriceRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogPricingService = Depends(get_catalog_pricing_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> BulkApplyPriceResponse:
    await _assert_perm(db, perm_service, principal, "catalog.manage_prices")
    ip, ua = _meta(request)
    try:
        res = await service.apply_price_to_all(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            menu_item_id=menu_item_id,
            integration_ids=body.integration_ids,
            force_override=body.force_override,
            dry_run=False,
            reason=body.reason,
        )
        await log_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_type="USER",
            actor_id=str(principal.user_id),
            action="CATALOG_BULK_PRICE_APPLIED",
            resource_type="menu_item",
            resource_id=str(menu_item_id),
            status="SUCCESS",
            ip_address=ip,
            user_agent=ua,
            details={
                "force_override": body.force_override,
                "applied_count": res.applied_count,
                "skipped_locked_count": res.skipped_locked_count,
                "skipped_unmapped_count": res.skipped_unmapped_count,
            },
        )
        await db.commit()
        return res
    except CatalogS5NotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


# --- Audit Log ---
@router.get(
    "/audit-events",
    response_model=list[CatalogAuditEventDTO],
    status_code=status.HTTP_200_OK,
)
async def list_catalog_audit_events(
    entity_id: Optional[uuid.UUID] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogPricingService = Depends(get_catalog_pricing_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> list[CatalogAuditEventDTO]:
    try:
        await perm_service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key="catalog.manage_prices",
        )
    except PermissionDeniedError:
        await _assert_perm(db, perm_service, principal, "permissions.manage")
    return await service.list_audit_events(
        db, tenant_id=principal.tenant_id, entity_id=entity_id, limit=limit
    )
