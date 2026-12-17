"""
ORDURA Canonical Catalog Management Endpoints (`/api/v1/catalog` — Phase 3 Backend Prep, P3-BP-1).

Exposes strictly FOUR endpoints for tenant-owned canonical menu items (`OAD-02`, `OAD-06`):
1. `GET /api/v1/catalog/items` -> `PaginatedResponse[MenuItemDTO]`
2. `GET /api/v1/catalog/items/{menu_item_id}` -> `MenuItemDTO`
3. `POST /api/v1/catalog/items` -> `201 Created` (`MenuItemDTO`)
4. `PATCH /api/v1/catalog/items/{menu_item_id}` -> `200 OK` (`MenuItemDTO`)

Access Control & Isolation Guarantees (`OAD-02`):
- `RESTAURANT_ADMIN`: full read/write (`GET`, `POST`, `PATCH`) within own tenant RLS.
- `BRANCH_SUPERVISOR`: read-only (`GET /items`, `GET /items/{menu_item_id}` allowed; `POST` and
  `PATCH` rejected with `403 Forbidden` via `require_restaurant_admin_user`).
- `PLATFORM_SUPER_ADMIN`: rejected with `403 Forbidden` on ALL catalog endpoints (RLS cleared).
- NO `DELETE` endpoint exists (menu items are deactivated via `PATCH {"is_active": false}`).
- NO client-supplied `tenant_id` query or body parameter is accepted (`extra="forbid"`).

Architectural Boundaries:
- Thin HTTP transport layer: delegates all persistence and RLS logic to `CatalogService`.
- ZERO imports from `adapters`, `workers`, `intake_service`, or `order_management_service`.
- Zero bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

from typing import Any, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import (
    get_db,
    require_restaurant_admin_user,
    require_tenant_dashboard_user,
)
from backend.app.schemas.catalog import (
    MAX_CATALOG_SEARCH_LENGTH,
    MAX_MENU_ITEM_CATEGORY_LENGTH,
    MenuItemCreateRequest,
    MenuItemDTO,
    MenuItemListFilterParams,
    MenuItemUpdateRequest,
)
from backend.app.schemas.common import PaginatedResponse
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.catalog_service import (
    CatalogAccessDeniedError,
    CatalogItemNotFoundError,
    CatalogService,
    CatalogSkuConflictError,
    CatalogValidationError,
    default_catalog_service,
)

router = APIRouter()


def get_catalog_service() -> CatalogService:
    """FastAPI dependency returning the active CatalogService (overridable in tests)."""
    return default_catalog_service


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
    "/items",
    response_model=PaginatedResponse[MenuItemDTO],
    status_code=status.HTTP_200_OK,
    summary="List paginated tenant canonical menu items",
    description=(
        "Returns paginated tenant-owned canonical menu items strictly scoped to the authenticated "
        "restaurant tenant under direct `ordura_app` PostgreSQL RLS. Supports optional filtering "
        "by `is_active`, exact `category`, and escaped substring `search` across `internal_sku`, "
        "`canonical_name_ar`, and `canonical_name_en`. Accessible to `RESTAURANT_ADMIN` and "
        "`BRANCH_SUPERVISOR` (read-only); `PLATFORM_SUPER_ADMIN` receives `403 Forbidden`."
    ),
    responses={
        401: {"description": "Missing, invalid, expired, or inconsistent Bearer JWT."},
        403: {"description": "Forbidden role (`PLATFORM_SUPER_ADMIN`) or inactive user account."},
        422: {"description": "Invalid query parameter."},
    },
)
async def list_menu_items(
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogService = Depends(get_catalog_service),
    page: int = Query(default=1, ge=1, description="1-based page number."),
    page_size: int = Query(default=20, ge=1, le=100, description="Page size (1..100)."),
    is_active: Optional[bool] = Query(
        default=None,
        description="Optional filter on `menu_items.is_active`.",
    ),
    category: Optional[str] = Query(
        default=None,
        max_length=MAX_MENU_ITEM_CATEGORY_LENGTH,
        description="Optional exact category filter (trimmed NFC).",
    ),
    search: Optional[str] = Query(
        default=None,
        max_length=MAX_CATALOG_SEARCH_LENGTH,
        description=(
            "Optional escaped case-insensitive substring search against `internal_sku`, "
            "`canonical_name_ar`, and `canonical_name_en`."
        ),
    ),
) -> PaginatedResponse[MenuItemDTO]:
    try:
        filters = MenuItemListFilterParams(
            page=page,
            page_size=page_size,
            is_active=is_active,
            category=category,
            search=search,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=_format_query_validation_errors(exc),
        ) from None

    try:
        return await service.list_menu_items(db, principal, filters)
    except CatalogAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None


@router.get(
    "/items/{menu_item_id}",
    response_model=MenuItemDTO,
    status_code=status.HTTP_200_OK,
    summary="Get a single tenant canonical menu item",
    description=(
        "Returns a single tenant-owned canonical menu item by UUID under direct `ordura_app` "
        "PostgreSQL RLS. Returns `404 Not Found` for non-existent or foreign-tenant items. "
        "Accessible to `RESTAURANT_ADMIN` and `BRANCH_SUPERVISOR` (read-only); "
        "`PLATFORM_SUPER_ADMIN` receives `403 Forbidden`."
    ),
    responses={
        401: {"description": "Missing, invalid, expired, or inconsistent Bearer JWT."},
        403: {"description": "Forbidden role (`PLATFORM_SUPER_ADMIN`) or inactive user account."},
        404: {"description": "Menu item not found or belongs to another tenant (hidden by RLS)."},
        422: {"description": "Invalid UUID path parameter."},
    },
)
async def get_menu_item(
    menu_item_id: uuid.UUID,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogService = Depends(get_catalog_service),
) -> MenuItemDTO:
    try:
        return await service.get_menu_item(db, principal, menu_item_id)
    except CatalogItemNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=exc.message,
        ) from None
    except CatalogAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None


@router.post(
    "/items",
    response_model=MenuItemDTO,
    status_code=status.HTTP_201_CREATED,
    summary="Create a tenant canonical menu item",
    description=(
        "Creates a new tenant-owned canonical menu item (`RESTAURANT_ADMIN` only). Derives "
        "`tenant_id` exclusively from the authenticated principal and persists strictly the 6 "
        "columns granted to `ordura_app` in Migration 005. Returns `409 Conflict` if "
        "`internal_sku` already exists for the tenant."
    ),
    responses={
        401: {"description": "Missing, invalid, expired, or inconsistent Bearer JWT."},
        403: {
            "description": (
                "Forbidden role (`BRANCH_SUPERVISOR`, `PLATFORM_SUPER_ADMIN`) or inactive user."
            )
        },
        409: {"description": "Duplicate `internal_sku` for the authenticated tenant."},
        422: {"description": "Validation error or forbidden extra field in request body."},
    },
)
async def create_menu_item(
    payload: MenuItemCreateRequest,
    principal: TenantDashboardPrincipal = Depends(require_restaurant_admin_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogService = Depends(get_catalog_service),
) -> MenuItemDTO:
    try:
        return await service.create_menu_item(db, principal, payload)
    except CatalogSkuConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=exc.message,
        ) from None
    except CatalogValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=exc.message,
        ) from None
    except CatalogAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None


@router.patch(
    "/items/{menu_item_id}",
    response_model=MenuItemDTO,
    status_code=status.HTTP_200_OK,
    summary="Partially update or activate/deactivate a tenant canonical menu item",
    description=(
        "Partially updates a tenant-owned canonical menu item (`RESTAURANT_ADMIN` only), "
        "including activation/deactivation via `is_active`. Emits SQL `UPDATE` strictly on the "
        "5 columns granted to `ordura_app` in Migration 005. Rejects empty bodies or forbidden "
        "extra fields with `422`, duplicate `internal_sku` with `409`, and missing/foreign items "
        "with `404`."
    ),
    responses={
        401: {"description": "Missing, invalid, expired, or inconsistent Bearer JWT."},
        403: {
            "description": (
                "Forbidden role (`BRANCH_SUPERVISOR`, `PLATFORM_SUPER_ADMIN`) or inactive user."
            )
        },
        404: {"description": "Menu item not found or belongs to another tenant (hidden by RLS)."},
        409: {"description": "Duplicate `internal_sku` for the authenticated tenant."},
        422: {"description": "Empty body, invalid value, or forbidden extra field."},
    },
)
async def update_menu_item(
    menu_item_id: uuid.UUID,
    payload: MenuItemUpdateRequest,
    principal: TenantDashboardPrincipal = Depends(require_restaurant_admin_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogService = Depends(get_catalog_service),
) -> MenuItemDTO:
    try:
        return await service.update_menu_item(db, principal, menu_item_id, payload)
    except CatalogItemNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=exc.message,
        ) from None
    except CatalogSkuConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=exc.message,
        ) from None
    except CatalogValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=exc.message,
        ) from None
    except CatalogAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None
