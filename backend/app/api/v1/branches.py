"""
ORDURA Restaurant Dashboard Branches Read Endpoint (`/api/v1/branches` — Phase 2, Slice 6).

Exposes strictly ONE read-only endpoint (`UD-P2-04 Approved Option A`, `S6-D1`):
- `GET /api/v1/branches` -> `list[BranchSummaryDTO]` (no pagination, no `is_active` query param)
  * `RESTAURANT_ADMIN`: all branches of their tenant (active & inactive).
  * `BRANCH_SUPERVISOR`: assigned branches only (active & inactive).
  * `PLATFORM_SUPER_ADMIN`: `403 Forbidden` (no `tenant_id` override parameter).
  * Deterministic ordering: `(branches.code ASC, branches.id ASC)`.

Architectural Boundaries:
- Thin HTTP transport layer: delegates all query and authorization logic to `OrderQueryService`.
- ZERO imports from `adapters`, `workers`, `intake_service`, or `order_management_service`.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, require_tenant_dashboard_user
from backend.app.schemas.order import BranchSummaryDTO, TenantDashboardPrincipal
from backend.app.services.order_query_service import (
    BranchAccessDeniedError,
    OrderQueryService,
    default_order_query_service,
)

router = APIRouter()


def get_order_query_service() -> OrderQueryService:
    """FastAPI dependency returning the active OrderQueryService (overridable in tests)."""
    return default_order_query_service


@router.get(
    "",
    response_model=list[BranchSummaryDTO],
    status_code=status.HTTP_200_OK,
    summary="List authorized restaurant branches",
    description=(
        "Returns all authorized branches for the authenticated restaurant user ordered "
        "deterministically by `(code ASC, id ASC)`. Includes inactive branches (`is_active=false`) "
        "so historical order branch attribution remains visible. Restricted strictly to "
        "`RESTAURANT_ADMIN` and `BRANCH_SUPERVISOR` (`PLATFORM_SUPER_ADMIN` receives 403 Forbidden)."
    ),
    responses={
        401: {"description": "Missing, invalid, expired, or inconsistent Bearer JWT."},
        403: {"description": "Role not permitted (`PLATFORM_SUPER_ADMIN`) or inactive user."},
    },
)
async def list_branches(
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: OrderQueryService = Depends(get_order_query_service),
) -> list[BranchSummaryDTO]:
    try:
        return await service.list_accessible_branches(db, principal)
    except BranchAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None
