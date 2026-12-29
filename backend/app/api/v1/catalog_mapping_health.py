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
from backend.app.schemas.insights import CatalogMappingHealthResponse
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.catalog_mapping_health_service import (
    CatalogMappingHealthService,
    MappingHealthAccessDeniedError,
    default_catalog_mapping_health_service,
)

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
