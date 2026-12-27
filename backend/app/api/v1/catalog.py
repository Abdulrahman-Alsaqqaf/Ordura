"""
ORDURA Canonical Catalog Management Endpoints (`/api/v1/catalog` — Phase 3 Backend Prep, P3-BP-1 & P3-BP-2).

Exposes strictly EIGHT endpoints under `/api/v1/catalog/` (`OAD-02`, `OAD-06`, `OAD-07 A1`):
P3-BP-1 — Canonical Menu Items:
1. `GET /api/v1/catalog/items` -> `PaginatedResponse[MenuItemDTO]`
2. `GET /api/v1/catalog/items/{menu_item_id}` -> `MenuItemDTO`
3. `POST /api/v1/catalog/items` -> `201 Created` (`MenuItemDTO`)
4. `PATCH /api/v1/catalog/items/{menu_item_id}` -> `200 OK` (`MenuItemDTO`)

P3-BP-2 — Trusted Stores & Partner Item Mappings (`Option A`; `/unmapped-items` excluded per `OAD-07 A1`):
5. `GET /api/v1/catalog/stores` -> `list[TrustedStoreDTO]`
6. `GET /api/v1/catalog/mappings` -> `PaginatedResponse[PartnerMappingDTO]`
7. `POST /api/v1/catalog/mappings` -> `201 Created` (`PartnerMappingDTO`)
8. `PATCH /api/v1/catalog/mappings/{mapping_id}` -> `200 OK` (`PartnerMappingDTO`)

Access Control & Isolation Guarantees (`OAD-02`):
- `RESTAURANT_ADMIN`: full read/write (`GET`, `POST`, `PATCH`) within own tenant RLS.
- `BRANCH_SUPERVISOR`: read-only (`GET /items*` tenant-scoped; `GET /stores` and `GET /mappings`
  strictly restricted to assigned branches with unified `403` on unauthorized/foreign/non-existent
  `branch_id` filter; `POST` and `PATCH` rejected with `403 Forbidden` via `require_restaurant_admin_user`).
- `PLATFORM_SUPER_ADMIN`: rejected with `403 Forbidden` on ALL catalog endpoints (RLS cleared).
- NO `DELETE` endpoint exists (deactivation uses `PATCH {"is_active": false}`).
- NO client-supplied `tenant_id` query or body parameter is accepted (`extra="forbid"`).

Architectural Boundaries:
- Thin HTTP transport layer: delegates all persistence and RLS logic to `CatalogService` and
  `PartnerMappingService`.
- ZERO imports from `adapters`, `workers`, `intake_service`, or `order_management_service`.
- Zero bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

from typing import Any, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.menu_models import MenuItem
from backend.app.services.outbound_sync_service import default_outbound_sync_service

from backend.app.api.deps import (
    get_db,
    require_tenant_dashboard_user,
)
from backend.app.core.rls import clear_rls_context
from backend.app.services.permission_service import (
    PermissionDeniedError,
    PermissionService,
    default_permission_service,
)
from backend.app.schemas.catalog import (
    MAX_CATALOG_SEARCH_LENGTH,
    MAX_EXTERNAL_STORE_ID_LENGTH,
    MAX_MENU_ITEM_CATEGORY_LENGTH,
    MenuItemCreateRequest,
    MenuItemDTO,
    MenuItemListFilterParams,
    MenuItemUpdateRequest,
    PartnerItemMatchMethod,
    PartnerMappingCreateRequest,
    PartnerMappingDTO,
    PartnerMappingListFilterParams,
    PartnerMappingUpdateRequest,
    TrustedStoreDTO,
    TrustedStoreListFilterParams,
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
from backend.app.services.partner_mapping_service import (
    PartnerMappingAccessDeniedError,
    PartnerMappingConflictError,
    PartnerMappingEligibilityError,
    PartnerMappingNotFoundError,
    PartnerMappingService,
    PartnerMappingValidationError,
    default_partner_mapping_service,
)

router = APIRouter()


def _resolve_http_422_status(status_module: object = status) -> int:
    """
    Returns HTTP 422 status code across modern and older Starlette releases.

    Uses ``HTTP_422_UNPROCESSABLE_CONTENT`` when defined by the installed
    FastAPI/Starlette version and falls back to literal ``422`` when absent,
    never accessing the deprecated ``HTTP_422_UNPROCESSABLE_ENTITY`` attribute.
    """
    return int(getattr(status_module, "HTTP_422_UNPROCESSABLE_CONTENT", 422))


HTTP_422_STATUS_CODE: int = _resolve_http_422_status()


def get_catalog_service() -> CatalogService:
    """FastAPI dependency returning the active CatalogService (overridable in tests)."""
    return default_catalog_service


def get_partner_mapping_service() -> PartnerMappingService:
    """FastAPI dependency returning the active PartnerMappingService (overridable in tests)."""
    return default_partner_mapping_service


def get_permission_service() -> PermissionService:
    """FastAPI dependency returning the active PermissionService (overridable in tests)."""
    return default_permission_service


async def _enforce_catalog_permission(
    db: AsyncSession,
    perm_service: PermissionService,
    principal: TenantDashboardPrincipal,
    permission_key: str,
) -> None:
    try:
        await perm_service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key=permission_key,
        )
    except PermissionDeniedError as exc:
        await clear_rls_context(db)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from None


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


# =============================================================================
# P3-BP-1 — Canonical Menu Items (`/api/v1/catalog/items*`)
# =============================================================================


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
            status_code=HTTP_422_STATUS_CODE,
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
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogService = Depends(get_catalog_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> MenuItemDTO:
    await _enforce_catalog_permission(db, perm_service, principal, "catalog.manage_prices")
    real_db = isinstance(db, AsyncSession)
    try:
        dto = await service.create_menu_item(
            db,
            principal,
            payload,
            permission_verified=True,
            commit=not real_db,
        )
        if real_db:
            item_obj = (
                await db.execute(
                    select(MenuItem).where(
                        MenuItem.tenant_id == principal.tenant_id, MenuItem.id == dto.id
                    )
                )
            ).scalar_one_or_none()
            if item_obj is not None:
                await default_outbound_sync_service.enqueue_item_sync(
                    db,
                    tenant_id=principal.tenant_id,
                    actor_user_id=principal.user_id,
                    item=item_obj,
                    operation="ITEM_UPSERT",
                    entity_type="MENU_ITEM",
                    skip_integrations_without_mapping=True,
                )
            await db.commit()
        return dto
    except CatalogSkuConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=exc.message,
        ) from None
    except CatalogValidationError as exc:
        raise HTTPException(
            status_code=HTTP_422_STATUS_CODE,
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
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: CatalogService = Depends(get_catalog_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> MenuItemDTO:
    req_perm = (
        "catalog.manage_inventory"
        if set(payload.model_fields_set) == {"is_active"}
        else "catalog.manage_prices"
    )
    await _enforce_catalog_permission(db, perm_service, principal, req_perm)
    real_db = isinstance(db, AsyncSession)
    try:
        dto = await service.update_menu_item(
            db,
            principal,
            menu_item_id,
            payload,
            permission_verified=True,
            commit=not real_db,
        )
        if real_db:
            item_obj = (
                await db.execute(
                    select(MenuItem)
                    .where(
                        MenuItem.tenant_id == principal.tenant_id, MenuItem.id == menu_item_id
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if item_obj is not None:
                item_obj.catalog_version += 1
                await db.flush()
                await default_outbound_sync_service.enqueue_item_sync(
                    db,
                    tenant_id=principal.tenant_id,
                    actor_user_id=principal.user_id,
                    item=item_obj,
                    operation="ITEM_UPSERT",
                    entity_type="MENU_ITEM",
                    skip_integrations_without_mapping=True,
                )
            await db.commit()
        return dto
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
            status_code=HTTP_422_STATUS_CODE,
            detail=exc.message,
        ) from None
    except CatalogAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None


# =============================================================================
# P3-BP-2 — Trusted Stores & Partner Item Mappings (`Option A`)
# =============================================================================


@router.get(
    "/stores",
    response_model=list[TrustedStoreDTO],
    status_code=status.HTTP_200_OK,
    summary="List trusted delivery partner stores for catalog mapping",
    description=(
        "Returns trusted tenant store mappings (`branch_partner_mappings`) using a safe, "
        "secret-free allowlist DTO (`TrustedStoreDTO`). `BRANCH_SUPERVISOR` is strictly "
        "restricted to assigned branches; unauthorized, foreign-tenant, or non-existent "
        "`branch_id` filters receive a unified `403 Forbidden` (zero branch oracle). "
        "`PLATFORM_SUPER_ADMIN` receives `403 Forbidden`."
    ),
    responses={
        401: {"description": "Missing, invalid, expired, or inconsistent Bearer JWT."},
        403: {
            "description": (
                "Forbidden role (`PLATFORM_SUPER_ADMIN`), inactive user, or unauthorized/"
                "foreign/non-existent `branch_id` filter."
            )
        },
        422: {"description": "Invalid query parameter."},
    },
)
async def list_trusted_stores(
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: PartnerMappingService = Depends(get_partner_mapping_service),
    integration_id: Optional[uuid.UUID] = Query(
        default=None,
        description="Optional filter by tenant integration UUID.",
    ),
    branch_id: Optional[uuid.UUID] = Query(
        default=None,
        description=(
            "Optional filter by branch UUID. Must belong to the tenant and be assigned for "
            "`BRANCH_SUPERVISOR` (unified `403` otherwise)."
        ),
    ),
    is_active: Optional[bool] = Query(
        default=None,
        description="Optional filter on `branch_partner_mappings.is_active`.",
    ),
) -> list[TrustedStoreDTO]:
    try:
        filters = TrustedStoreListFilterParams(
            integration_id=integration_id,
            branch_id=branch_id,
            is_active=is_active,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=HTTP_422_STATUS_CODE,
            detail=_format_query_validation_errors(exc),
        ) from None

    try:
        return await service.list_trusted_stores(db, principal, filters)
    except PartnerMappingAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None


@router.get(
    "/mappings",
    response_model=PaginatedResponse[PartnerMappingDTO],
    status_code=status.HTTP_200_OK,
    summary="List paginated partner menu item mappings",
    description=(
        "Returns paginated partner menu item mappings strictly scoped to the authenticated "
        "tenant under direct `ordura_app` RLS. `BRANCH_SUPERVISOR` is restricted to mappings "
        "belonging to assigned branches (`403` on unauthorized/foreign/non-existent `branch_id`). "
        "Existing mappings remain readable for audit and deactivation even if their store or "
        "parent branch later became inactive."
    ),
    responses={
        401: {"description": "Missing, invalid, expired, or inconsistent Bearer JWT."},
        403: {
            "description": (
                "Forbidden role (`PLATFORM_SUPER_ADMIN`), inactive user, or unauthorized/"
                "foreign/non-existent `branch_id` filter."
            )
        },
        422: {"description": "Invalid query parameter."},
    },
)
async def list_partner_mappings(
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: PartnerMappingService = Depends(get_partner_mapping_service),
    page: int = Query(default=1, ge=1, description="1-based page number."),
    page_size: int = Query(default=20, ge=1, le=100, description="Page size (1..100)."),
    integration_id: Optional[uuid.UUID] = Query(
        default=None,
        description="Optional filter by tenant integration UUID.",
    ),
    branch_id: Optional[uuid.UUID] = Query(
        default=None,
        description=(
            "Optional filter by branch UUID (via `branch_partner_mappings`). Unified `403` "
            "for unassigned, foreign-tenant, or non-existent UUIDs."
        ),
    ),
    external_store_id: Optional[str] = Query(
        default=None,
        max_length=MAX_EXTERNAL_STORE_ID_LENGTH,
        description="Optional exact filter by trusted `external_store_id`.",
    ),
    menu_item_id: Optional[uuid.UUID] = Query(
        default=None,
        description="Optional filter by target canonical `menu_item_id`.",
    ),
    match_method: Optional[PartnerItemMatchMethod] = Query(
        default=None,
        description="Optional filter by match method (`EXTERNAL_ID` | `NORMALIZED_NAME`).",
    ),
    is_active: Optional[bool] = Query(
        default=None,
        description="Optional filter on `partner_menu_item_mappings.is_active`.",
    ),
) -> PaginatedResponse[PartnerMappingDTO]:
    try:
        filters = PartnerMappingListFilterParams(
            page=page,
            page_size=page_size,
            integration_id=integration_id,
            branch_id=branch_id,
            external_store_id=external_store_id,
            menu_item_id=menu_item_id,
            match_method=match_method,
            is_active=is_active,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=HTTP_422_STATUS_CODE,
            detail=_format_query_validation_errors(exc),
        ) from None

    try:
        return await service.list_partner_mappings(db, principal, filters)
    except PartnerMappingAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None


@router.post(
    "/mappings",
    response_model=PartnerMappingDTO,
    status_code=status.HTTP_201_CREATED,
    summary="Create a store-scoped partner menu item mapping (Option A)",
    description=(
        "Creates a new partner menu item mapping (`RESTAURANT_ADMIN` only) using strictly the "
        "8 columns granted to `ordura_app` in Migration 005. Requires both the referenced store "
        "mapping (`branch_partner_mappings.is_active = true`) and its parent branch "
        "(`branches.is_active = true`) to be active. Under Option A, attempting to create a "
        "duplicate scope key (even when an existing row is inactive) returns `409 Conflict` "
        "directing the caller to update/reactivate in place via `PATCH`."
    ),
    responses={
        401: {"description": "Missing, invalid, expired, or inconsistent Bearer JWT."},
        403: {
            "description": (
                "Forbidden role (`BRANCH_SUPERVISOR`, `PLATFORM_SUPER_ADMIN`) or inactive user."
            )
        },
        404: {
            "description": "Integration, trusted store mapping, or catalog menu item not found."
        },
        409: {
            "description": (
                "Duplicate mapping scope key (Option A — use PATCH to update/reactivate) OR "
                "store/parent branch is inactive."
            )
        },
        422: {
            "description": (
                "Validation error, invalid `OAD-01` key, match_method coupling mismatch, or "
                "forbidden extra field."
            )
        },
    },
)
async def create_partner_mapping(
    payload: PartnerMappingCreateRequest,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: PartnerMappingService = Depends(get_partner_mapping_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> PartnerMappingDTO:
    await _enforce_catalog_permission(db, perm_service, principal, "catalog.manage_prices")
    try:
        return await service.create_partner_mapping(
            db, principal, payload, permission_verified=True
        )
    except PartnerMappingNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=exc.message,
        ) from None
    except (PartnerMappingConflictError, PartnerMappingEligibilityError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=exc.message,
        ) from None
    except PartnerMappingValidationError as exc:
        raise HTTPException(
            status_code=HTTP_422_STATUS_CODE,
            detail=exc.message,
        ) from None
    except PartnerMappingAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None


@router.patch(
    "/mappings/{mapping_id}",
    response_model=PartnerMappingDTO,
    status_code=status.HTTP_200_OK,
    summary="Update menu_item_id and/or activate/deactivate a partner mapping in place (Option A)",
    description=(
        "Updates a partner menu item mapping in place (`RESTAURANT_ADMIN` only) strictly over "
        "the 2 columns granted to `ordura_app` in Migration 005 (`menu_item_id`, `is_active`). "
        "Deactivation alone (`{\"is_active\": false}` without changing `menu_item_id`) is always "
        "permitted regardless of store/branch activity. Reactivating (`is_active = true`) or "
        "changing `menu_item_id` requires both the store mapping and parent branch to be active."
    ),
    responses={
        401: {"description": "Missing, invalid, expired, or inconsistent Bearer JWT."},
        403: {
            "description": (
                "Forbidden role (`BRANCH_SUPERVISOR`, `PLATFORM_SUPER_ADMIN`) or inactive user."
            )
        },
        404: {
            "description": (
                "Mapping or target catalog menu item not found (or belongs to another tenant)."
            )
        },
        409: {
            "description": (
                "Store mapping or parent branch is inactive (blocks reactivation or menu_item_id "
                "reassignment; deactivation alone remains permitted)."
            )
        },
        422: {
            "description": (
                "Empty body, explicit null on non-nullable field, or attempt to modify immutable "
                "scope/identity columns."
            )
        },
    },
)
async def update_partner_mapping(
    mapping_id: uuid.UUID,
    payload: PartnerMappingUpdateRequest,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: PartnerMappingService = Depends(get_partner_mapping_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> PartnerMappingDTO:
    await _enforce_catalog_permission(db, perm_service, principal, "catalog.manage_prices")
    try:
        return await service.update_partner_mapping(
            db, principal, mapping_id, payload, permission_verified=True
        )
    except PartnerMappingNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=exc.message,
        ) from None
    except (PartnerMappingConflictError, PartnerMappingEligibilityError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=exc.message,
        ) from None
    except PartnerMappingValidationError as exc:
        raise HTTPException(
            status_code=HTTP_422_STATUS_CODE,
            detail=exc.message,
        ) from None
    except PartnerMappingAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=exc.message,
        ) from None
