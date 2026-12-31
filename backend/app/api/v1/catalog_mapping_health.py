"""
ORDURA Catalog Mapping Health Endpoint (`GET /api/v1/catalog/mapping-health` — `IE-CAT-001`).

Unblocks `OAD-07 A1` under explicit project-owner authorization as a strictly read-only,
tenant-and-branch RLS-scoped health endpoint for targeted active menu items.
"""

from __future__ import annotations

from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, require_tenant_dashboard_user
from backend.app.core.rls import clear_rls_context
from backend.app.schemas.insights import CatalogMappingHealthResponse, UnlinkedOrderItemDTO
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.catalog_mapping_health_service import (
    CatalogMappingHealthService,
    MappingHealthAccessDeniedError,
    default_catalog_mapping_health_service,
)
from backend.app.services.unlinked_order_items_service import load_unlinked_order_items

router = APIRouter()


def get_mapping_health_service() -> CatalogMappingHealthService:
    """FastAPI dependency returning active CatalogMappingHealthService (overridable in tests)."""
    return default_catalog_mapping_health_service


@router.get(
    "/mapping-health",
    response_model=CatalogMappingHealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Get per-branch, per-partner catalog mapping coverage and unmapped active items",
    description=(
        "Returns mapping health across active branch-partner channels strictly scoped to the "
        "authenticated tenant and authorized branches under direct `ordura_app` PostgreSQL RLS. "
        "Denominator counts only active canonical items targeted for each partner integration "
        "(excluding inactive or partner-excluded items). Accessible to RESTAURANT_ADMIN and "
        "BRANCH_SUPERVISOR (restricted to assigned branches); CASHIER and PLATFORM_SUPER_ADMIN "
        "receive 403 Forbidden."
    ),
    responses={
        401: {"description": "Missing or invalid Bearer JWT."},
        403: {"description": "Forbidden role or unauthorized/foreign/inactive branch_id."},
        422: {"description": "Invalid branch_id UUID."},
    },
)
async def get_catalog_mapping_health(
    branch_id: Optional[uuid.UUID] = Query(
        default=None,
        description="Optional active branch UUID filter within the authenticated tenant.",
    ),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogMappingHealthService = Depends(get_mapping_health_service),
) -> CatalogMappingHealthResponse:
    try:
        return await service.get_mapping_health(
            db,
            principal=principal,
            branch_id=branch_id,
        )
    except MappingHealthAccessDeniedError as exc:
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from None


@router.get(
    "/unlinked-order-items",
    response_model=list[UnlinkedOrderItemDTO],
    status_code=status.HTTP_200_OK,
    summary="List dishes received in orders of the last 90 days without an active link",
    description=(
        "Groups order lines that reached the kitchen without a unified menu item by the app's own "
        "item number (or name when the app sends none), and leaves out dishes linked since. "
        "Read-only, scoped to the tenant and, for BRANCH_SUPERVISOR, to the assigned branches."
    ),
    responses={
        401: {"description": "Missing or invalid Bearer JWT."},
        403: {"description": "Forbidden role."},
    },
)
async def list_unlinked_order_items(
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
) -> list[UnlinkedOrderItemDTO]:
    if principal.role not in {"RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"}:
        await clear_rls_context(db)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Linking requires RESTAURANT_ADMIN or BRANCH_SUPERVISOR role.",
        )
    return await load_unlinked_order_items(db, principal=principal)
