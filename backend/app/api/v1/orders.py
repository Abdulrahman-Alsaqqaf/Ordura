"""
ORDURA Restaurant Dashboard Orders Read Endpoints (`/api/v1/orders` — Phase 2, Slice 6).

Exposes strictly THREE read-only endpoints (`UD-P2-04 Approved Option A`, `S6-D2..S6-D5`):
1. `GET /api/v1/orders` -> `PaginatedResponse[OrderSummaryDTO]`
2. `GET /api/v1/orders/{order_id}` -> `OrderDetailDTO`
3. `GET /api/v1/orders/{order_id}/history` -> `list[OrderStatusHistoryEntryDTO]`

Access Control & Isolation Guarantees:
- Restricted exclusively to `RESTAURANT_ADMIN` and `BRANCH_SUPERVISOR` via
  `require_tenant_dashboard_user` (`PLATFORM_SUPER_ADMIN` receives `403 Forbidden`; no `tenant_id`
  override parameter exists).
- Executed strictly under direct `ordura_app` with transaction-local PostgreSQL RLS.
- Never returns `raw_payload`, `source_extras`, `content_hash`, `content_hash_version`,
  `menu_item_id`, or partner secrets.

Architectural Boundaries:
- Thin HTTP transport layer: delegates all query, filtering, sorting, and branch-scope
  authorization logic to `OrderQueryService`.
- ZERO imports from `adapters`, `workers`, `intake_service`, or `order_management_service`.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, require_tenant_dashboard_user
from backend.app.core.rls import clear_rls_context
from backend.app.schemas.common import CanonicalOrderStatus, PaginatedResponse
from backend.app.schemas.order import (
    OrderDetailDTO,
    OrderListFilterParams,
    OrderSortBy,
    OrderSortOrder,
    OrderStatusHistoryEntryDTO,
    OrderSummaryDTO,
    OrderSummaryStatsDTO,
    TenantDashboardPrincipal,
)
from backend.app.services.order_query_service import (
    BranchAccessDeniedError,
    OrderNotFoundError,
    OrderQueryService,
    default_order_query_service,
)
from backend.app.services.permission_service import default_permission_service

router = APIRouter()


def get_order_query_service() -> OrderQueryService:
    """FastAPI dependency returning the active OrderQueryService (overridable in tests)."""
    return default_order_query_service


async def require_orders_reader(
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
) -> TenantDashboardPrincipal:
    """The caller, narrowed to the branches where `orders.read` holds (`403` when a denial leaves none)."""
    if principal.role != "RESTAURANT_ADMIN" and not principal.assigned_branch_ids:
        return principal
    permitted = await default_permission_service.permitted_branch_ids(db, principal, "orders.read")
    if permitted is None:
        return principal
    if not permitted:
        await clear_rls_context(db)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Missing required permission: orders.read"
        )
    # An admin denied some branches reads like a supervisor of the others.
    role = "BRANCH_SUPERVISOR" if principal.role == "RESTAURANT_ADMIN" else principal.role
    return replace(principal, role=role, assigned_branch_ids=permitted)


def _format_query_validation_errors(exc: ValidationError) -> list[dict[str, Any]]:
    """Converts Pydantic ValidationError into JSON-serializable FastAPI 422 detail entries."""
    formatted: list[dict[str, Any]] = []
    for err in exc.errors(include_url=False):
        loc_parts = [str(part) for part in err.get("loc", ())]
        formatted.append(
            {
                "loc": ["query", *loc_parts] if loc_parts else ["query"],
                "msg": str(err.get("msg", "Invalid query parameter")),
                "type": str(err.get("type", "value_error")),
            }
        )
    return formatted


@router.get(
    "",
    response_model=PaginatedResponse[OrderSummaryDTO],
    status_code=status.HTTP_200_OK,
    summary="List paginated tenant orders with filtering and deterministic sorting",
    description=(
        "Returns paginated canonical order summaries strictly scoped to the authenticated "
        "restaurant tenant and authorized branches. Supports repeated `status` parameters "
        "(CSV not supported), mutually exclusive `source_code` / `source_id`, inclusive "
        "timezone-aware `placed_from` / `placed_to`, `external_order_id` substring `search`, "
        "quality/conflict flags, and deterministic sorting on `placed_at | updated_at | total_amount` "
        "with `orders.id` tie-breaker."
    ),
    responses={
        401: {"description": "Missing, invalid, expired, or inconsistent Bearer JWT."},
        403: {
            "description": (
                "Forbidden role (`PLATFORM_SUPER_ADMIN`), inactive user, or unauthorized/"
                "foreign/non-existent `branch_id` filter."
            )
        },
        422: {
            "description": (
                "Invalid query parameter (unsupported `sort_by`/`sort_order`, invalid or CSV "
                "`status`, both `source_code` and `source_id`, naive or reversed `placed_from`/`placed_to`)."
            )
        },
    },
)
async def list_orders(
    include_training: bool = Query(False),
    principal: TenantDashboardPrincipal = Depends(require_orders_reader),
    db: AsyncSession = Depends(get_db),
    service: OrderQueryService = Depends(get_order_query_service),
    page: int = Query(default=1, ge=1, description="1-based page number."),
    page_size: int = Query(default=20, ge=1, le=100, description="Page size (1..100)."),
    status_filter: Optional[list[CanonicalOrderStatus]] = Query(
        default=None,
        alias="status",
        description=(
            "Optional canonical order status filter. Repeat query parameter for multiple "
            "values (`?status=PREPARING&status=READY`); comma-separated CSV is not supported."
        ),
    ),
    branch_id: Optional[uuid.UUID] = Query(
        default=None,
        description=(
            "Optional branch UUID filter. Must belong to the authenticated tenant and be "
            "assigned for `BRANCH_SUPERVISOR`; unauthorized, foreign, or non-existent UUIDs "
            "receive a unified 403 Forbidden."
        ),
    ),
    source_code: Optional[str] = Query(
        default=None,
        min_length=1,
        max_length=50,
        description="Optional delivery partner source code (mutually exclusive with `source_id`).",
    ),
    source_id: Optional[uuid.UUID] = Query(
        default=None,
        description="Optional delivery partner UUID (mutually exclusive with `source_code`).",
    ),
    search: Optional[str] = Query(
        default=None,
        max_length=128,
        description="Optional case-insensitive substring search against `external_order_id`.",
    ),
    placed_from: Optional[datetime] = Query(
        default=None,
        description="Optional inclusive lower bound on `placed_at` (timezone-aware TIMESTAMPTZ required).",
    ),
    placed_to: Optional[datetime] = Query(
        default=None,
        description="Optional inclusive upper bound on `placed_at` (timezone-aware TIMESTAMPTZ required).",
    ),
    has_quality_warning: Optional[bool] = Query(
        default=None,
        description="Optional filter on `orders.has_quality_warning`.",
    ),
    status_conflict: Optional[bool] = Query(
        default=None,
        description=(
            "Optional filter on orders whose ending is disputed: `orders.status_conflict` is set, or the "
            "restaurant and the delivery app disagree (for example rejected here, delivered there)."
        ),
    ),
    sort_by: OrderSortBy = Query(
        default="placed_at",
        description="Whitelisted sort field: `placed_at` | `updated_at` | `total_amount`.",
    ),
    sort_order: OrderSortOrder = Query(
        default="desc",
        description="Sort direction: `desc` | `asc` (always paired with deterministic `orders.id` tie-breaker).",
    ),
) -> PaginatedResponse[OrderSummaryDTO]:
    try:
        filters = OrderListFilterParams(
            page=page,
            page_size=page_size,
            statuses=tuple(status_filter) if status_filter is not None else (),
            branch_id=branch_id,
            source_code=source_code,
            source_id=source_id,
            search=search,
            placed_from=placed_from,
            placed_to=placed_to,
            has_quality_warning=has_quality_warning,
            status_conflict=status_conflict,
            sort_by=sort_by,
            sort_order=sort_order,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=_format_query_validation_errors(exc),
        ) from None

    try:
        if include_training and principal.role == "RESTAURANT_ADMIN":
            return await service.list_orders(db, principal, filters, include_training=True)
        return await service.list_orders(db, principal, filters)
    except BranchAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None


@router.get(
    "/summary",
    response_model=OrderSummaryStatsDTO,
    status_code=status.HTTP_200_OK,
    summary="Get full-dataset order KPIs, status/partner breakdown, and trend series",
    description=(
        "Returns exact read-only aggregates computed across ALL matching orders (never a 50-row "
        "page sample) strictly scoped to the authenticated tenant and authorized branches under "
        "PostgreSQL FORCE RLS. Optional `include_training=true` includes the read-only synthetic "
        "archive for eligible mapped `RESTAURANT_ADMIN` scopes."
    ),
    responses={
        401: {"description": "Missing, invalid, expired, or inconsistent Bearer JWT."},
        403: {"description": "Forbidden role (`PLATFORM_SUPER_ADMIN`), inactive user, or unauthorized branch."},
    },
)
async def get_order_summary(
    branch_id: Optional[uuid.UUID] = Query(default=None, description="Optional authorized branch UUID filter."),
    days: int = Query(default=30, ge=1, le=365, description="Trend window length in Yemen-local days (1..365)."),
    include_training: bool = Query(default=False),
    principal: TenantDashboardPrincipal = Depends(require_orders_reader),
    db: AsyncSession = Depends(get_db),
    service: OrderQueryService = Depends(get_order_query_service),
) -> OrderSummaryStatsDTO:
    try:
        return await service.get_order_summary(
            db,
            principal,
            branch_id=branch_id,
            days=days,
            include_training=bool(include_training and principal.role == "RESTAURANT_ADMIN"),
        )
    except BranchAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None


@router.get(
    "/{order_id}",
    response_model=OrderDetailDTO,
    status_code=status.HTTP_200_OK,
    summary="Get canonical order details and current items",
    description=(
        "Returns the complete canonical order detail including current line items ordered by "
        "`line_no ASC`. Returns 404 Not Found for non-existent or foreign-tenant orders (via RLS) "
        "and 403 Forbidden for same-tenant orders outside a `BRANCH_SUPERVISOR`'s assigned branches."
    ),
    responses={
        401: {"description": "Missing, invalid, expired, or inconsistent Bearer JWT."},
        403: {"description": "Forbidden role (`PLATFORM_SUPER_ADMIN`), inactive user, or unassigned branch."},
        404: {"description": "Order not found or belongs to another tenant (hidden by RLS)."},
    },
)
async def get_order_detail(
    order_id: uuid.UUID,
    principal: TenantDashboardPrincipal = Depends(require_orders_reader),
    db: AsyncSession = Depends(get_db),
    service: OrderQueryService = Depends(get_order_query_service),
) -> OrderDetailDTO:
    try:
        return await service.get_order_detail(db, principal, order_id)
    except OrderNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=exc.message,
        ) from None
    except BranchAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None


@router.get(
    "/{order_id}/history",
    response_model=list[OrderStatusHistoryEntryDTO],
    status_code=status.HTTP_200_OK,
    summary="Get chronological append-only order status history",
    description=(
        "Returns all recorded status history entries for an order ordered deterministically by "
        "`(event_time ASC, received_at ASC, id ASC)`, including both applied transitions "
        "(`applied=true`) and recorded-only events (`applied=false` with `ignored_reason`)."
    ),
    responses={
        401: {"description": "Missing, invalid, expired, or inconsistent Bearer JWT."},
        403: {"description": "Forbidden role (`PLATFORM_SUPER_ADMIN`), inactive user, or unassigned branch."},
        404: {"description": "Order not found or belongs to another tenant (hidden by RLS)."},
    },
)
async def get_order_status_history(
    order_id: uuid.UUID,
    principal: TenantDashboardPrincipal = Depends(require_orders_reader),
    db: AsyncSession = Depends(get_db),
    service: OrderQueryService = Depends(get_order_query_service),
) -> list[OrderStatusHistoryEntryDTO]:
    try:
        return await service.get_order_status_history(db, principal, order_id)
    except OrderNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=exc.message,
        ) from None
    except BranchAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None
