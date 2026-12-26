"""
ORDURA Tenant Canonical Menu Catalog Service (`public.menu_items` — Phase 3 Backend Prep, P3-BP-1).

Implements tenant-isolated read and management operations for canonical restaurant menu items:
- `list_menu_items`: paginated listing with `is_active`, `category`, and escaped `ILIKE` `search`
  (`RESTAURANT_ADMIN` & `BRANCH_SUPERVISOR` read-only).
- `get_menu_item`: single-item detail retrieval (`RESTAURANT_ADMIN` & `BRANCH_SUPERVISOR`).
- `create_menu_item`: SQLAlchemy Core `INSERT` strictly on the 6 columns granted to `ordura_app`
  in Migration 005 (`tenant_id`, `internal_sku`, `canonical_name_ar`, `canonical_name_en`,
  `category`, `is_active`) + explicit 8-column `RETURNING` (`RESTAURANT_ADMIN` only).
- `update_menu_item`: SQLAlchemy Core `UPDATE` strictly on the 5 columns granted to `ordura_app`
  in Migration 005 (`internal_sku`, `canonical_name_ar`, `canonical_name_en`, `category`,
  `is_active`) + explicit 8-column `RETURNING` (`RESTAURANT_ADMIN` only). Supports partial edits
  and activation/deactivation via `is_active`. NEVER touches `id`, `tenant_id`, `created_at`, or
  `updated_at` (`trg_touch_updated_at` handles `updated_at`).

Security & Architectural Guardrails:
- Pure service layer: ZERO `fastapi` or `starlette` imports, ZERO imports from `api`,
  `adapters`, `workers`, `intake_service`, or `order_management_service`.
- Enforces single-tenant transaction-local PostgreSQL RLS (`ordura.is_platform_admin = 'false'`
  and `ordura.current_tenant_id = str(principal.tenant_id)`) under direct `ordura_app` with
  ZERO `SET ROLE` / `SET LOCAL ROLE`.
- ZERO `DELETE` statements anywhere (Migration 005 revokes `DELETE` from `ordura_app`; items are
  deactivated exclusively via `is_active = false`).
- Zero bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

import math
import re
from typing import Any, Mapping
import uuid

from sqlalchemy import func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.exceptions import OrduraDomainError
from backend.app.core.rls import (
    SETTING_PLATFORM_ADMIN,
    set_config_param,
    set_tenant_context,
    switch_to_app_role,
)
from backend.app.models.menu_models import MenuItem
from backend.app.schemas.catalog import (
    MenuItemCreateRequest,
    MenuItemDTO,
    MenuItemListFilterParams,
    MenuItemUpdateRequest,
)
from backend.app.schemas.common import PaginatedResponse
from backend.app.schemas.order import (
    TENANT_DASHBOARD_ALLOWED_ROLES,
    TenantDashboardPrincipal,
)
from backend.app.services.order_query_service import escape_ilike_pattern

# Exact Migration 005 column-level GRANTs for `ordura_app` on `public.menu_items`
MENU_ITEMS_ALLOWED_INSERT_COLUMNS: frozenset[str] = frozenset(
    {
        "tenant_id",
        "internal_sku",
        "canonical_name_ar",
        "canonical_name_en",
        "category",
        "is_active",
    }
)
MENU_ITEMS_ALLOWED_UPDATE_COLUMNS: frozenset[str] = frozenset(
    {
        "internal_sku",
        "canonical_name_ar",
        "canonical_name_en",
        "category",
        "is_active",
    }
)

_MENU_ITEM_PROJECTION = (
    MenuItem.id.label("id"),
    MenuItem.internal_sku.label("internal_sku"),
    MenuItem.canonical_name_ar.label("canonical_name_ar"),
    MenuItem.canonical_name_en.label("canonical_name_en"),
    MenuItem.category.label("category"),
    MenuItem.is_active.label("is_active"),
    MenuItem.created_at.label("created_at"),
    MenuItem.updated_at.label("updated_at"),
)


class CatalogAccessDeniedError(OrduraDomainError):
    """Raised when a caller lacks authorization for a catalog operation (HTTP 403)."""

    default_reason_code: str = "CATALOG_ACCESS_DENIED"


class CatalogItemNotFoundError(OrduraDomainError):
    """Raised when a menu item does not exist or is hidden by tenant RLS (HTTP 404)."""

    default_reason_code: str = "CATALOG_ITEM_NOT_FOUND"


class CatalogSkuConflictError(OrduraDomainError):
    """Raised when `uq_menu_items_tenant_sku` detects a duplicate `internal_sku` (HTTP 409)."""

    default_reason_code: str = "CATALOG_SKU_CONFLICT"


class CatalogValidationError(OrduraDomainError):
    """Raised on catalog write contract violations at the service boundary (HTTP 422)."""

    default_reason_code: str = "CATALOG_VALIDATION_ERROR"


def _validate_read_principal(principal: TenantDashboardPrincipal) -> None:
    """Permits strictly `RESTAURANT_ADMIN` and `BRANCH_SUPERVISOR` (fail-closed)."""
    if not isinstance(principal, TenantDashboardPrincipal):
        raise CatalogAccessDeniedError("Authenticated tenant dashboard principal is required.")
    if principal.role not in TENANT_DASHBOARD_ALLOWED_ROLES:
        raise CatalogAccessDeniedError(
            "Operation not permitted. Required role: RESTAURANT_ADMIN, BRANCH_SUPERVISOR."
        )


def _validate_write_principal(principal: TenantDashboardPrincipal) -> None:
    """Permits strictly `RESTAURANT_ADMIN` for catalog mutations (fail-closed, `OAD-02`)."""
    if not isinstance(principal, TenantDashboardPrincipal):
        raise CatalogAccessDeniedError("Authenticated restaurant admin principal is required.")
    if principal.role != "RESTAURANT_ADMIN":
        raise CatalogAccessDeniedError(
            "Operation not permitted. Required role: RESTAURANT_ADMIN."
        )


async def _ensure_tenant_catalog_context(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    verify_role: bool = False,
) -> None:
    """
    Guarantees an active transaction with single-tenant transaction-local RLS settings
    (`ordura.is_platform_admin = 'false'` and `ordura.current_tenant_id = str(tenant_id)`).
    NEVER executes `SET ROLE` or `SET LOCAL ROLE`.
    """
    if not db.in_transaction():
        await db.begin()
    if verify_role:
        await switch_to_app_role(db)
    await set_config_param(db, SETTING_PLATFORM_ADMIN, "false")
    await set_tenant_context(db, tenant_id, enforce_role=False)


def _row_to_menu_item_dto(row: Mapping[str, Any]) -> MenuItemDTO:
    """Maps an explicit 8-column projection row into `MenuItemDTO` (never exposes `tenant_id`)."""
    return MenuItemDTO(
        id=row["id"],
        internal_sku=row["internal_sku"],
        canonical_name_ar=row["canonical_name_ar"],
        canonical_name_en=row["canonical_name_en"],
        category=row["category"],
        is_active=bool(row["is_active"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


MENU_ITEMS_SKU_UNIQUE_CONSTRAINT: str = "uq_menu_items_tenant_sku"
_SKU_CONSTRAINT_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])uq_menu_items_tenant_sku(?![A-Za-z0-9_])"
)


def _is_sku_unique_violation(exc: IntegrityError) -> bool:
    """
    Detects PostgreSQL unique-constraint violations strictly on `uq_menu_items_tenant_sku`.

    Fail-closed rules (BOTH conditions are mandatory):
    1. `sqlstate` or `pgcode` on `exc.orig` MUST explicitly equal `"23505"` (missing or
       different SQLSTATE ALWAYS returns `False`).
    2. The violated constraint MUST be proven to be `"uq_menu_items_tenant_sku"`, either via
       exact structured `constraint_name` on `exc.orig` (or `exc.orig.diag`), or — when
       structured `constraint_name` is absent — via explicit word-boundary textual proof in
       `exc.orig` (never scanning SQL statement/parameters, and never classifying bare `23505`).
    """
    orig = getattr(exc, "orig", None)
    if orig is None:
        return False

    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate is None or str(sqlstate) != "23505":
        return False

    diag = getattr(orig, "diag", None)
    constraint_name = getattr(orig, "constraint_name", None) or (
        getattr(diag, "constraint_name", None) if diag is not None else None
    )
    if constraint_name is not None:
        return str(constraint_name).strip() == MENU_ITEMS_SKU_UNIQUE_CONSTRAINT

    return _SKU_CONSTRAINT_TOKEN_RE.search(str(orig)) is not None


class CatalogService:
    """
    Tenant-isolated catalog service for `public.menu_items` (`OAD-02`, Migration 005).
    """

    async def list_menu_items(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        filters: MenuItemListFilterParams,
        *,
        verify_role: bool = False,
    ) -> PaginatedResponse[MenuItemDTO]:
        """
        Lists tenant catalog items with deterministic ordering
        `(is_active DESC, canonical_name_ar ASC, id ASC)`.
        """
        _validate_read_principal(principal)
        await _ensure_tenant_catalog_context(db, principal.tenant_id, verify_role=verify_role)

        predicates: list[Any] = [MenuItem.tenant_id == principal.tenant_id]
        if filters.is_active is not None:
            predicates.append(MenuItem.is_active.is_(filters.is_active))
        if filters.category is not None:
            predicates.append(MenuItem.category == filters.category)
        if filters.search is not None:
            escaped = escape_ilike_pattern(filters.search)
            pattern = f"%{escaped}%"
            predicates.append(
                or_(
                    MenuItem.internal_sku.ilike(pattern, escape="\\"),
                    MenuItem.canonical_name_ar.ilike(pattern, escape="\\"),
                    MenuItem.canonical_name_en.ilike(pattern, escape="\\"),
                )
            )

        count_stmt = select(func.count(MenuItem.id)).select_from(MenuItem).where(*predicates)
        total = int((await db.execute(count_stmt)).scalar_one() or 0)
        total_pages = math.ceil(total / filters.page_size) if total > 0 else 0

        offset = (filters.page - 1) * filters.page_size
        if total == 0 or offset >= total:
            return PaginatedResponse[MenuItemDTO](
                items=(),
                total=total,
                page=filters.page,
                page_size=filters.page_size,
                total_pages=total_pages,
            )

        items_stmt = (
            select(*_MENU_ITEM_PROJECTION)
            .select_from(MenuItem)
            .where(*predicates)
            .order_by(
                MenuItem.is_active.desc(),
                MenuItem.canonical_name_ar.asc(),
                MenuItem.id.asc(),
            )
            .limit(filters.page_size)
            .offset(offset)
        )
        rows = (await db.execute(items_stmt)).mappings().all()
        return PaginatedResponse[MenuItemDTO](
            items=tuple(_row_to_menu_item_dto(row) for row in rows),
            total=total,
            page=filters.page,
            page_size=filters.page_size,
            total_pages=total_pages,
        )

    async def get_menu_item(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        menu_item_id: uuid.UUID,
        *,
        verify_role: bool = False,
    ) -> MenuItemDTO:
        """Retrieves a single tenant menu item by UUID under active tenant RLS."""
        _validate_read_principal(principal)
        await _ensure_tenant_catalog_context(db, principal.tenant_id, verify_role=verify_role)

        stmt = (
            select(*_MENU_ITEM_PROJECTION)
            .select_from(MenuItem)
            .where(
                MenuItem.tenant_id == principal.tenant_id,
                MenuItem.id == menu_item_id,
            )
        )
        row = (await db.execute(stmt)).mappings().one_or_none()
        if row is None:
            raise CatalogItemNotFoundError("Catalog menu item not found.")
        return _row_to_menu_item_dto(row)

    async def create_menu_item(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        payload: MenuItemCreateRequest,
        *,
        verify_role: bool = False,
        permission_verified: bool = False,
        commit: bool = True,
    ) -> MenuItemDTO:
        """
        Creates a new tenant-owned menu item using SQLAlchemy Core `INSERT` strictly over
        the 6 columns granted to `ordura_app` in Migration 005 (`tenant_id` derived exclusively
        from `principal.tenant_id`).
        """
        if not permission_verified:
            _validate_write_principal(principal)
        else:
            _validate_read_principal(principal)
        await _ensure_tenant_catalog_context(db, principal.tenant_id, verify_role=verify_role)

        insert_values: dict[str, Any] = {
            "tenant_id": principal.tenant_id,
            "internal_sku": payload.internal_sku,
            "canonical_name_ar": payload.canonical_name_ar,
            "canonical_name_en": payload.canonical_name_en,
            "category": payload.category,
            "is_active": payload.is_active,
        }
        disallowed = set(insert_values.keys()) - MENU_ITEMS_ALLOWED_INSERT_COLUMNS
        if disallowed:
            raise CatalogValidationError(
                f"Disallowed INSERT column(s) for menu_items: {sorted(disallowed)}."
            )

        stmt = insert(MenuItem).values(**insert_values).returning(*_MENU_ITEM_PROJECTION)
        try:
            res = await db.execute(stmt)
            row = res.mappings().one()
            if commit:
                await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            if _is_sku_unique_violation(exc):
                raise CatalogSkuConflictError(
                    "A catalog menu item with this internal_sku already exists for the tenant."
                ) from None
            raise

        return _row_to_menu_item_dto(row)

    async def update_menu_item(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        menu_item_id: uuid.UUID,
        payload: MenuItemUpdateRequest,
        *,
        verify_role: bool = False,
        permission_verified: bool = False,
        commit: bool = True,
    ) -> MenuItemDTO:
        """
        Partially updates a tenant menu item (including activation/deactivation via `is_active`)
        using SQLAlchemy Core `UPDATE` strictly over the 5 columns granted to `ordura_app` in
        Migration 005. NEVER emits `id`, `tenant_id`, `created_at`, or `updated_at` in `SET`.
        """
        if not permission_verified:
            _validate_write_principal(principal)
        else:
            _validate_read_principal(principal)
        await _ensure_tenant_catalog_context(db, principal.tenant_id, verify_role=verify_role)

        requested_fields = set(payload.model_fields_set)
        if not requested_fields:
            raise CatalogValidationError("At least one updatable field must be provided.")

        disallowed = requested_fields - MENU_ITEMS_ALLOWED_UPDATE_COLUMNS
        if disallowed:
            raise CatalogValidationError(
                f"Disallowed UPDATE column(s) for menu_items: {sorted(disallowed)}."
            )

        update_values: dict[str, Any] = {
            field_name: getattr(payload, field_name)
            for field_name in sorted(requested_fields)
        }

        stmt = (
            update(MenuItem)
            .where(
                MenuItem.tenant_id == principal.tenant_id,
                MenuItem.id == menu_item_id,
            )
            .values(**update_values)
            .returning(*_MENU_ITEM_PROJECTION)
        )
        try:
            res = await db.execute(stmt)
            row = res.mappings().one_or_none()
            if row is None:
                await db.rollback()
                raise CatalogItemNotFoundError("Catalog menu item not found.")
            if commit:
                await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            if _is_sku_unique_violation(exc):
                raise CatalogSkuConflictError(
                    "A catalog menu item with this internal_sku already exists for the tenant."
                ) from None
            raise

        return _row_to_menu_item_dto(row)


default_catalog_service = CatalogService()

__all__ = [
    "MENU_ITEMS_ALLOWED_INSERT_COLUMNS",
    "MENU_ITEMS_ALLOWED_UPDATE_COLUMNS",
    "MENU_ITEMS_SKU_UNIQUE_CONSTRAINT",
    "CatalogAccessDeniedError",
    "CatalogItemNotFoundError",
    "CatalogSkuConflictError",
    "CatalogValidationError",
    "CatalogService",
    "default_catalog_service",
]
