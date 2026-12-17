"""
ORDURA Active Partner Integrations Read Endpoint (`/api/v1/integrations/active` — Pre-Phase 3 Gate, Slice 4).

Exposes strictly ONE read-only endpoint:
- `GET /api/v1/integrations/active` -> `list[ActiveIntegrationSummaryDTO]`
  * `RESTAURANT_ADMIN` / `BRANCH_SUPERVISOR`: active integrations of their authenticated tenant
    (where both `integrations.is_active = true` and `delivery_partners.is_active = true`).
  * `PLATFORM_SUPER_ADMIN`: `403 Forbidden` (no global listing, no `tenant_id` override parameter).
  * Deterministic ordering: `(delivery_partners.code ASC, integrations.id ASC)`.
  * Zero secret fields, credentials, or `source_configs` exposed.

Architectural Boundaries:
- Thin HTTP transport layer: delegates all query and authorization logic to `IntegrationQueryService`.
- ZERO imports from `adapters`, `workers`, `intake_service`, or `order_management_service`.
- ZERO mutation routes (`POST`/`PUT`/`PATCH`/`DELETE`).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, require_tenant_dashboard_user
from backend.app.schemas.integration import ActiveIntegrationSummaryDTO
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.integration_query_service import (
    IntegrationAccessDeniedError,
    IntegrationQueryService,
    default_integration_query_service,
)

router = APIRouter()


def get_integration_query_service() -> IntegrationQueryService:
    """FastAPI dependency returning the active IntegrationQueryService (overridable in tests)."""
    return default_integration_query_service


@router.get(
    "/active",
    response_model=list[ActiveIntegrationSummaryDTO],
    status_code=status.HTTP_200_OK,
    summary="List active delivery partner integrations for the authenticated tenant",
    description=(
        "Returns active delivery partner integrations belonging strictly to the authenticated "
        "restaurant tenant ordered deterministically by `(source_code ASC, integration_id ASC)`. "
        "Exposes only minimal display and source-filtering fields (`ActiveIntegrationSummaryDTO`) "
        "with zero secrets, credentials, or raw `source_configs`. Restricted strictly to "
        "`RESTAURANT_ADMIN` and `BRANCH_SUPERVISOR` under direct `ordura_app` tenant RLS "
        "(`PLATFORM_SUPER_ADMIN` receives 403 Forbidden)."
    ),
    responses={
        401: {"description": "Missing, invalid, expired, or inconsistent Bearer JWT."},
        403: {"description": "Role not permitted (`PLATFORM_SUPER_ADMIN`) or inactive user."},
    },
)
async def list_active_integrations(
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: IntegrationQueryService = Depends(get_integration_query_service),
) -> list[ActiveIntegrationSummaryDTO]:
    try:
        return await service.list_active_integrations(db, principal)
    except IntegrationAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None
