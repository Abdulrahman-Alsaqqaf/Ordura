"""
ORDURA Trusted Stores & Partner Menu Item Mapping Service (Phase 3 Backend Prep — P3-BP-2, Option A).

Implements tenant-isolated, branch-scoped discovery of trusted delivery partner stores
(`branch_partner_mappings`) and Option A lifecycle management of partner item mappings
(`public.partner_menu_item_mappings`, Migration 005):

1. `list_trusted_stores`:
   - `RESTAURANT_ADMIN`: all tenant store mappings (`branch_partner_mappings`).
   - `BRANCH_SUPERVISOR`: strictly stores whose `branch_id` is in `principal.assigned_branch_ids`.
   - Unified `403 Forbidden` (zero branch-existence oracle) for unauthorized, foreign-tenant, or
     non-existent `branch_id` filters.
   - Safe 12-column projection; NEVER queries `source_configs` or `partner_api_credentials`,
     NEVER selects `adapter_name` or `clock_skew_suspected`.
2. `list_partner_mappings`:
   - Paginated listing with filters (`integration_id`, `branch_id`, `external_store_id`,
     `menu_item_id`, `match_method`, `is_active`).
   - Enforces the exact same branch isolation and zero-oracle `403` guard via
     `JOIN branch_partner_mappings`.
   - Keeps ALL existing mappings readable for audit/review/deactivation even if their store or
     parent branch later became inactive (`v1.0.3 §6 P3-BP-2`).
3. `create_partner_mapping` (`RESTAURANT_ADMIN` only):
   - Verifies store `(integration_id, external_store_id)` belongs to `principal.tenant_id` AND
     both `branch_partner_mappings.is_active = true` AND `branches.is_active = true`
     (matching `resolve_branch()` parent eligibility).
   - Verifies `menu_item_id` belongs to `principal.tenant_id` (preserves separation from
     `menu_items.is_active`).
   - Computes `normalized_name_key = normalize_catalog_item_name(payload.raw_item_name)` for
     `NORMALIZED_NAME`, or uses `normalize_optional_external_item_id(payload.external_item_id)`
     for `EXTERNAL_ID`.
   - Executes SQLAlchemy Core `INSERT` strictly on the 8 columns granted to `ordura_app` in
     Migration 005 (`tenant_id`, `integration_id`, `external_store_id`, `external_item_id`,
     `normalized_name_key`, `menu_item_id`, `match_method`, `is_active`) + `RETURNING`.
   - On Option A unique conflict (`SQLSTATE 23505` proven on `uq_pmim_scope_external_item_id` or
     `uq_pmim_scope_normalized_name` — active OR inactive row): rolls back cleanly and raises
     `PartnerMappingConflictError` (`409 Conflict`) directing the caller to use `PATCH`.
4. `update_partner_mapping` (`RESTAURANT_ADMIN` only — Option A in-place update):
   - Executes SQLAlchemy Core `UPDATE` strictly on a subset of the 2 columns granted to
     `ordura_app` in Migration 005 (`menu_item_id`, `is_active`) + `RETURNING`.
   - Deactivation-only (`is_active = false` without an actual change to `menu_item_id`,
     including when `menu_item_id` matches the mapping's current value) and no-op updates
     re-sending only the current `menu_item_id` are permitted regardless of store or parent
     branch active status.
   - Reactivation (`is_active = true`) OR an actual change to `menu_item_id` (different from
     the mapping's current value, alone or paired with `is_active`) requires BOTH
     `branch_partner_mappings.is_active = true` AND `branches.is_active = true`; otherwise
     rejects with `PartnerMappingEligibilityError` (`409`).

Security & Architectural Guardrails:
- Pure service layer: ZERO `fastapi` or `starlette` imports, ZERO imports from `api`,
  `adapters`, `workers`, `intake_service`, or `order_management_service`.
- Enforces transaction-local single-tenant PostgreSQL RLS (`ordura.is_platform_admin = 'false'`
  and `ordura.current_tenant_id = str(principal.tenant_id)`) under direct `ordura_app` with
  ZERO `SET ROLE` / `SET LOCAL ROLE`.
- ZERO `DELETE` statements or imports anywhere.
- Zero bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

import math
import re
from typing import Any, Mapping
import uuid

from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.exceptions import OrduraDomainError
from backend.app.core.rls import (
    SETTING_PLATFORM_ADMIN,
    set_config_param,
    set_tenant_context,
    switch_to_app_role,
)
from backend.app.models.branch import Branch
from backend.app.models.branch_partner_mapping import BranchPartnerMapping
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.menu_models import MenuItem, PartnerMenuItemMapping
from backend.app.models.partner_integration import Integration
from backend.app.schemas.catalog import (
    PartnerMappingCreateRequest,
    PartnerMappingDTO,
    PartnerMappingListFilterParams,
    PartnerMappingUpdateRequest,
    TrustedStoreDTO,
    TrustedStoreListFilterParams,
)
from backend.app.schemas.common import PaginatedResponse
from backend.app.schemas.order import (
    TENANT_DASHBOARD_ALLOWED_ROLES,
    TenantDashboardPrincipal,
)
from backend.app.services.catalog_normalization import (
    normalize_catalog_item_name,
    normalize_optional_external_item_id,
)

# Exact Migration 005 column-level GRANTs for `ordura_app` on `public.partner_menu_item_mappings`
PMIM_ALLOWED_INSERT_COLUMNS: frozenset[str] = frozenset(
    {
        "tenant_id",
        "integration_id",
        "external_store_id",
        "external_item_id",
        "normalized_name_key",
        "menu_item_id",
        "match_method",
        "is_active",
    }
)
PMIM_ALLOWED_UPDATE_COLUMNS: frozenset[str] = frozenset(
    {
        "menu_item_id",
        "is_active",
    }
)

PMIM_SCOPE_UNIQUE_CONSTRAINTS: frozenset[str] = frozenset(
    {
        "uq_pmim_scope_external_item_id",
        "uq_pmim_scope_normalized_name",
    }
)
_PMIM_UNIQUE_CONSTRAINT_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(uq_pmim_scope_external_item_id|uq_pmim_scope_normalized_name)(?![A-Za-z0-9_])"
)

_TRUSTED_STORE_PROJECTION = (
    BranchPartnerMapping.id.label("id"),
    BranchPartnerMapping.integration_id.label("integration_id"),
    DeliveryPartner.id.label("source_id"),
    DeliveryPartner.code.label("source_code"),
    DeliveryPartner.name.label("source_name"),
    Branch.id.label("branch_id"),
    Branch.code.label("branch_code"),
    Branch.name.label("branch_name"),
    BranchPartnerMapping.external_store_id.label("external_store_id"),
    BranchPartnerMapping.is_active.label("is_active"),
    Branch.is_active.label("branch_is_active"),
    Integration.is_active.label("integration_is_active"),
)

_PMIM_RETURNING_PROJECTION = (
    PartnerMenuItemMapping.id.label("id"),
    PartnerMenuItemMapping.integration_id.label("integration_id"),
    PartnerMenuItemMapping.external_store_id.label("external_store_id"),
    PartnerMenuItemMapping.match_method.label("match_method"),
    PartnerMenuItemMapping.external_item_id.label("external_item_id"),
    PartnerMenuItemMapping.normalized_name_key.label("normalized_name_key"),
    PartnerMenuItemMapping.menu_item_id.label("menu_item_id"),
    PartnerMenuItemMapping.is_active.label("is_active"),
    PartnerMenuItemMapping.created_at.label("created_at"),
    PartnerMenuItemMapping.updated_at.label("updated_at"),
)

_PMIM_LIST_PROJECTION = (
    PartnerMenuItemMapping.id.label("id"),
    PartnerMenuItemMapping.integration_id.label("integration_id"),
    DeliveryPartner.id.label("source_id"),
    DeliveryPartner.code.label("source_code"),
    DeliveryPartner.name.label("source_name"),
    Branch.id.label("branch_id"),
    Branch.code.label("branch_code"),
    Branch.name.label("branch_name"),
    PartnerMenuItemMapping.external_store_id.label("external_store_id"),
    PartnerMenuItemMapping.match_method.label("match_method"),
    PartnerMenuItemMapping.external_item_id.label("external_item_id"),
    PartnerMenuItemMapping.normalized_name_key.label("normalized_name_key"),
    PartnerMenuItemMapping.menu_item_id.label("menu_item_id"),
    MenuItem.internal_sku.label("menu_item_sku"),
    MenuItem.canonical_name_ar.label("menu_item_name_ar"),
    MenuItem.is_active.label("menu_item_is_active"),
    PartnerMenuItemMapping.is_active.label("is_active"),
    PartnerMenuItemMapping.created_at.label("created_at"),
    PartnerMenuItemMapping.updated_at.label("updated_at"),
)


class PartnerMappingAccessDeniedError(OrduraDomainError):
    """Raised when a caller lacks role or branch-scope authorization (HTTP 403)."""

    default_reason_code: str = "PARTNER_MAPPING_ACCESS_DENIED"


class PartnerMappingNotFoundError(OrduraDomainError):
    """Raised when a mapping, store, integration, or menu item is absent under RLS (HTTP 404)."""

    default_reason_code: str = "PARTNER_MAPPING_NOT_FOUND"


class PartnerMappingConflictError(OrduraDomainError):
    """Raised on Option A unique-scope duplicate conflict directing caller to PATCH (HTTP 409)."""

    default_reason_code: str = "PARTNER_MAPPING_CONFLICT"


class PartnerMappingEligibilityError(OrduraDomainError):
    """
    Raised when store (`branch_partner_mappings.is_active`) or parent branch (`branches.is_active`)
    is inactive during create, reactivation, or `menu_item_id` reassignment (HTTP 409).
    """

    default_reason_code: str = "STORE_OR_BRANCH_INACTIVE"


class PartnerMappingValidationError(OrduraDomainError):
    """Raised on mapping write contract violations at the service boundary (HTTP 422)."""

    default_reason_code: str = "PARTNER_MAPPING_VALIDATION_ERROR"


def _validate_read_principal(principal: TenantDashboardPrincipal) -> None:
    if not isinstance(principal, TenantDashboardPrincipal):
        raise PartnerMappingAccessDeniedError(
            "Authenticated tenant dashboard principal is required."
        )
    if principal.role not in TENANT_DASHBOARD_ALLOWED_ROLES:
        raise PartnerMappingAccessDeniedError(
            "Operation not permitted. Required role: RESTAURANT_ADMIN, BRANCH_SUPERVISOR."
        )


def _validate_write_principal(principal: TenantDashboardPrincipal) -> None:
    if not isinstance(principal, TenantDashboardPrincipal):
        raise PartnerMappingAccessDeniedError(
            "Authenticated restaurant admin principal is required."
        )
    if principal.role != "RESTAURANT_ADMIN":
        raise PartnerMappingAccessDeniedError(
            "Operation not permitted. Required role: RESTAURANT_ADMIN."
        )


async def _ensure_tenant_context(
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


def _is_mapping_scope_unique_violation(exc: IntegrityError) -> bool:
    """
    Fail-closed detector for Option A unique-scope violations on `partner_menu_item_mappings`.

    BOTH conditions are mandatory:
    1. `sqlstate` or `pgcode` on `exc.orig` MUST explicitly equal `"23505"` (missing or
       different SQLSTATE ALWAYS returns `False`).
    2. The violated constraint MUST be proven to be `uq_pmim_scope_external_item_id` or
       `uq_pmim_scope_normalized_name` — either via exact structured `constraint_name` on
       `exc.orig` (or `exc.orig.diag`), or when absent via word-boundary textual proof in
       `exc.orig` ONLY (never scanning SQL parameters, never classifying bare `23505`).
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
        return str(constraint_name).strip() in PMIM_SCOPE_UNIQUE_CONSTRAINTS

    return _PMIM_UNIQUE_CONSTRAINT_TOKEN_RE.search(str(orig)) is not None


def _row_to_trusted_store_dto(row: Mapping[str, Any]) -> TrustedStoreDTO:
    return TrustedStoreDTO(
        id=row["id"],
        integration_id=row["integration_id"],
        source_id=row["source_id"],
        source_code=row["source_code"],
        source_name=row["source_name"],
        branch_id=row["branch_id"],
        branch_code=row["branch_code"],
        branch_name=row["branch_name"],
        external_store_id=row["external_store_id"],
        is_active=bool(row["is_active"]),
        branch_is_active=bool(row["branch_is_active"]),
        integration_is_active=bool(row["integration_is_active"]),
    )


def _row_to_partner_mapping_dto(row: Mapping[str, Any]) -> PartnerMappingDTO:
    return PartnerMappingDTO(
        id=row["id"],
        integration_id=row["integration_id"],
        source_id=row["source_id"],
        source_code=row["source_code"],
        source_name=row["source_name"],
        branch_id=row["branch_id"],
        branch_code=row["branch_code"],
        branch_name=row["branch_name"],
        external_store_id=row["external_store_id"],
        match_method=row["match_method"],
        external_item_id=row["external_item_id"],
        normalized_name_key=row["normalized_name_key"],
        menu_item_id=row["menu_item_id"],
        menu_item_sku=row["menu_item_sku"],
        menu_item_name_ar=row["menu_item_name_ar"],
        menu_item_is_active=bool(row["menu_item_is_active"]),
        is_active=bool(row["is_active"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


async def _resolve_authorized_branch_predicate(
    db: AsyncSession,
    principal: TenantDashboardPrincipal,
    requested_branch_id: uuid.UUID | None,
) -> tuple[bool, Any]:
    """
    Enforces strict branch authorization with zero branch-existence oracle (`OAD-02` / `S6-D2`).

    Returns `(short_circuit_empty, optional_sqlalchemy_predicate)`:
    - `BRANCH_SUPERVISOR` with unauthorized/foreign/non-existent `branch_id` -> `403`.
    - `BRANCH_SUPERVISOR` with zero assigned branches and no filter -> `(True, None)`.
    - `RESTAURANT_ADMIN` with foreign-tenant or non-existent `branch_id` -> unified `403`.
    """
    if principal.role in ("BRANCH_SUPERVISOR", "CASHIER"):
        if requested_branch_id is not None:
            if requested_branch_id not in principal.assigned_branch_ids:
                raise PartnerMappingAccessDeniedError(
                    "Access to the requested branch is not permitted."
                )
            return False, (BranchPartnerMapping.branch_id == requested_branch_id)
        if not principal.assigned_branch_ids:
            return True, None
        return False, BranchPartnerMapping.branch_id.in_(
            tuple(sorted(principal.assigned_branch_ids))
        )

    if requested_branch_id is not None:
        branch_res = await db.execute(
            select(Branch.id).where(
                Branch.tenant_id == principal.tenant_id,
                Branch.id == requested_branch_id,
            )
        )
        if branch_res.scalar_one_or_none() is None:
            raise PartnerMappingAccessDeniedError(
                "Access to the requested branch is not permitted."
            )
        return False, (BranchPartnerMapping.branch_id == requested_branch_id)

    return False, None


class PartnerMappingService:
    """
    Tenant-isolated service for trusted store discovery and Option A partner item mappings.
    """

    async def list_trusted_stores(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        filters: TrustedStoreListFilterParams | None = None,
        *,
        verify_role: bool = False,
    ) -> list[TrustedStoreDTO]:
        """
        Lists trusted delivery partner store mappings for the authenticated tenant,
        strictly scoped to assigned branches for `BRANCH_SUPERVISOR`.
        """
        _validate_read_principal(principal)
        effective_filters = filters if filters is not None else TrustedStoreListFilterParams()
        await _ensure_tenant_context(db, principal.tenant_id, verify_role=verify_role)

        short_circuit_empty, branch_pred = await _resolve_authorized_branch_predicate(
            db, principal, effective_filters.branch_id
        )
        if short_circuit_empty:
            return []

        predicates: list[Any] = [
            BranchPartnerMapping.tenant_id == principal.tenant_id,
            Integration.tenant_id == principal.tenant_id,
            Branch.tenant_id == principal.tenant_id,
        ]
        if branch_pred is not None:
            predicates.append(branch_pred)
        if effective_filters.integration_id is not None:
            predicates.append(
                BranchPartnerMapping.integration_id == effective_filters.integration_id
            )
        if effective_filters.is_active is not None:
            predicates.append(BranchPartnerMapping.is_active.is_(effective_filters.is_active))

        stmt = (
            select(*_TRUSTED_STORE_PROJECTION)
            .select_from(BranchPartnerMapping)
            .join(
                Integration,
                (Integration.tenant_id == BranchPartnerMapping.tenant_id)
                & (Integration.id == BranchPartnerMapping.integration_id),
            )
            .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
            .join(
                Branch,
                (Branch.tenant_id == BranchPartnerMapping.tenant_id)
                & (Branch.id == BranchPartnerMapping.branch_id),
            )
            .where(*predicates)
            .order_by(
                DeliveryPartner.code.asc(),
                Branch.code.asc(),
                BranchPartnerMapping.external_store_id.asc(),
                BranchPartnerMapping.id.asc(),
            )
        )
        rows = (await db.execute(stmt)).mappings().all()
        return [_row_to_trusted_store_dto(row) for row in rows]

    async def list_partner_mappings(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        filters: PartnerMappingListFilterParams | None = None,
        *,
        verify_role: bool = False,
    ) -> PaginatedResponse[PartnerMappingDTO]:
        """
        Lists paginated partner menu item mappings strictly scoped to tenant RLS and
        assigned branches (for `BRANCH_SUPERVISOR`). Existing mappings remain readable for
        review/deactivation even if their store or parent branch later became inactive.
        """
        _validate_read_principal(principal)
        effective_filters = filters if filters is not None else PartnerMappingListFilterParams()
        await _ensure_tenant_context(db, principal.tenant_id, verify_role=verify_role)

        short_circuit_empty, branch_pred = await _resolve_authorized_branch_predicate(
            db, principal, effective_filters.branch_id
        )
        if short_circuit_empty:
            return PaginatedResponse[PartnerMappingDTO](
                items=(),
                total=0,
                page=effective_filters.page,
                page_size=effective_filters.page_size,
                total_pages=0,
            )

        predicates: list[Any] = [
            PartnerMenuItemMapping.tenant_id == principal.tenant_id,
            BranchPartnerMapping.tenant_id == principal.tenant_id,
            Integration.tenant_id == principal.tenant_id,
            Branch.tenant_id == principal.tenant_id,
            MenuItem.tenant_id == principal.tenant_id,
        ]
        if branch_pred is not None:
            predicates.append(branch_pred)
        if effective_filters.integration_id is not None:
            predicates.append(
                PartnerMenuItemMapping.integration_id == effective_filters.integration_id
            )
        if effective_filters.external_store_id is not None:
            predicates.append(
                PartnerMenuItemMapping.external_store_id == effective_filters.external_store_id
            )
        if effective_filters.menu_item_id is not None:
            predicates.append(
                PartnerMenuItemMapping.menu_item_id == effective_filters.menu_item_id
            )
        if effective_filters.match_method is not None:
            predicates.append(
                PartnerMenuItemMapping.match_method == effective_filters.match_method
            )
        if effective_filters.is_active is not None:
            predicates.append(PartnerMenuItemMapping.is_active.is_(effective_filters.is_active))

        def _with_pmim_joins(stmt: Any) -> Any:
            return (
                stmt.select_from(PartnerMenuItemMapping)
                .join(
                    Integration,
                    (Integration.tenant_id == PartnerMenuItemMapping.tenant_id)
                    & (Integration.id == PartnerMenuItemMapping.integration_id),
                )
                .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
                .join(
                    BranchPartnerMapping,
                    (BranchPartnerMapping.tenant_id == PartnerMenuItemMapping.tenant_id)
                    & (
                        BranchPartnerMapping.integration_id
                        == PartnerMenuItemMapping.integration_id
                    )
                    & (
                        BranchPartnerMapping.external_store_id
                        == PartnerMenuItemMapping.external_store_id
                    ),
                )
                .join(
                    Branch,
                    (Branch.tenant_id == BranchPartnerMapping.tenant_id)
                    & (Branch.id == BranchPartnerMapping.branch_id),
                )
                .join(
                    MenuItem,
                    (MenuItem.tenant_id == PartnerMenuItemMapping.tenant_id)
                    & (MenuItem.id == PartnerMenuItemMapping.menu_item_id),
                )
            )

        count_stmt = _with_pmim_joins(select(func.count(PartnerMenuItemMapping.id))).where(
            *predicates
        )
        total = int((await db.execute(count_stmt)).scalar_one() or 0)
        total_pages = math.ceil(total / effective_filters.page_size) if total > 0 else 0
        offset = (effective_filters.page - 1) * effective_filters.page_size

        if total == 0 or offset >= total:
            return PaginatedResponse[PartnerMappingDTO](
                items=(),
                total=total,
                page=effective_filters.page,
                page_size=effective_filters.page_size,
                total_pages=total_pages,
            )

        items_stmt = (
            _with_pmim_joins(select(*_PMIM_LIST_PROJECTION))
            .where(*predicates)
            .order_by(
                PartnerMenuItemMapping.is_active.desc(),
                DeliveryPartner.code.asc(),
                PartnerMenuItemMapping.external_store_id.asc(),
                PartnerMenuItemMapping.match_method.asc(),
                PartnerMenuItemMapping.id.asc(),
            )
            .limit(effective_filters.page_size)
            .offset(offset)
        )
        rows = (await db.execute(items_stmt)).mappings().all()
        return PaginatedResponse[PartnerMappingDTO](
            items=tuple(_row_to_partner_mapping_dto(row) for row in rows),
            total=total,
            page=effective_filters.page,
            page_size=effective_filters.page_size,
            total_pages=total_pages,
        )

    async def create_partner_mapping(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        payload: PartnerMappingCreateRequest,
        *,
        verify_role: bool = False,
        permission_verified: bool = False,
    ) -> PartnerMappingDTO:
        """
        Creates a new partner menu item mapping (`RESTAURANT_ADMIN` only, Option A).

        Enforces:
        - Store `(integration_id, external_store_id)` belongs to `principal.tenant_id` AND
          BOTH `branch_partner_mappings.is_active = true` AND `branches.is_active = true`.
        - `menu_item_id` belongs to `principal.tenant_id`.
        - Core `INSERT` strictly over the 8 columns granted to `ordura_app` in Migration 005.
        - Option A duplicate conflict (active OR inactive row) -> `rollback()` + `409 Conflict`
          guiding the caller to update/reactivate in place via `PATCH`.
        """
        if not permission_verified:
            _validate_write_principal(principal)
        else:
            _validate_read_principal(principal)
        await _ensure_tenant_context(db, principal.tenant_id, verify_role=verify_role)

        # 1. Verify trusted store + integration + parent branch within tenant RLS
        store_stmt = (
            select(*_TRUSTED_STORE_PROJECTION)
            .select_from(BranchPartnerMapping)
            .join(
                Integration,
                (Integration.tenant_id == BranchPartnerMapping.tenant_id)
                & (Integration.id == BranchPartnerMapping.integration_id),
            )
            .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
            .join(
                Branch,
                (Branch.tenant_id == BranchPartnerMapping.tenant_id)
                & (Branch.id == BranchPartnerMapping.branch_id),
            )
            .where(
                BranchPartnerMapping.tenant_id == principal.tenant_id,
                BranchPartnerMapping.integration_id == payload.integration_id,
                BranchPartnerMapping.external_store_id == payload.external_store_id,
                Integration.tenant_id == principal.tenant_id,
                Branch.tenant_id == principal.tenant_id,
            )
        )
        store_row = (await db.execute(store_stmt)).mappings().one_or_none()
        if store_row is None:
            raise PartnerMappingNotFoundError(
                "Trusted store mapping or integration not found for this tenant."
            )
        if not bool(store_row["is_active"]) or not bool(store_row["branch_is_active"]):
            raise PartnerMappingEligibilityError(
                "Cannot create mapping: both the store mapping (branch_partner_mappings.is_active) "
                "and its parent branch (branches.is_active) must be active."
            )

        # 2. Verify target canonical menu_item belongs to tenant (menu_items.is_active stays independent)
        menu_stmt = (
            select(
                MenuItem.id.label("menu_item_id"),
                MenuItem.internal_sku.label("menu_item_sku"),
                MenuItem.canonical_name_ar.label("menu_item_name_ar"),
                MenuItem.is_active.label("menu_item_is_active"),
            )
            .select_from(MenuItem)
            .where(
                MenuItem.tenant_id == principal.tenant_id,
                MenuItem.id == payload.menu_item_id,
            )
        )
        menu_row = (await db.execute(menu_stmt)).mappings().one_or_none()
        if menu_row is None:
            raise PartnerMappingNotFoundError("Catalog menu item not found for this tenant.")

        # 3. Compute exact OAD-01 matching key
        if payload.match_method == "EXTERNAL_ID":
            ext_item_id = normalize_optional_external_item_id(payload.external_item_id)
            if ext_item_id is None:
                raise PartnerMappingValidationError(
                    "'external_item_id' is required when match_method is 'EXTERNAL_ID'."
                )
            norm_name_key = None
        else:
            if payload.raw_item_name is None:
                raise PartnerMappingValidationError(
                    "'raw_item_name' is required when match_method is 'NORMALIZED_NAME'."
                )
            ext_item_id = None
            norm_name_key = normalize_catalog_item_name(payload.raw_item_name)

        # 4. Core INSERT strictly on Migration 005 allowed 8 columns
        insert_values: dict[str, Any] = {
            "tenant_id": principal.tenant_id,
            "integration_id": payload.integration_id,
            "external_store_id": payload.external_store_id,
            "external_item_id": ext_item_id,
            "normalized_name_key": norm_name_key,
            "menu_item_id": payload.menu_item_id,
            "match_method": payload.match_method,
            "is_active": payload.is_active,
        }
        disallowed = set(insert_values.keys()) - PMIM_ALLOWED_INSERT_COLUMNS
        if disallowed:
            raise PartnerMappingValidationError(
                f"Disallowed INSERT column(s) for partner_menu_item_mappings: {sorted(disallowed)}."
            )

        stmt = (
            insert(PartnerMenuItemMapping)
            .values(**insert_values)
            .returning(*_PMIM_RETURNING_PROJECTION)
        )
        try:
            res = await db.execute(stmt)
            created_row = res.mappings().one()
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            if _is_mapping_scope_unique_violation(exc):
                raise PartnerMappingConflictError(
                    "A partner item mapping already exists for this scope key (Option A applies "
                    "to both active and inactive mappings). Update or reactivate the existing "
                    "mapping in place using PATCH /api/v1/catalog/mappings/{mapping_id}."
                ) from None
            raise

        return _row_to_partner_mapping_dto(
            {
                **created_row,
                "source_id": store_row["source_id"],
                "source_code": store_row["source_code"],
                "source_name": store_row["source_name"],
                "branch_id": store_row["branch_id"],
                "branch_code": store_row["branch_code"],
                "branch_name": store_row["branch_name"],
                "menu_item_sku": menu_row["menu_item_sku"],
                "menu_item_name_ar": menu_row["menu_item_name_ar"],
                "menu_item_is_active": menu_row["menu_item_is_active"],
            }
        )

    async def update_partner_mapping(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        mapping_id: uuid.UUID,
        payload: PartnerMappingUpdateRequest,
        *,
        verify_role: bool = False,
        permission_verified: bool = False,
    ) -> PartnerMappingDTO:
        """
        Updates a partner menu item mapping in place (`RESTAURANT_ADMIN` only, Option A).

        Parent-eligibility rules (`v1.0.3 §6 P3-BP-2`):
        - Deactivation-only (`is_active = false` without actually changing `menu_item_id`,
          including when `menu_item_id` equals the current value) and no-op updates sending only
          the current `menu_item_id` are permitted regardless of store or parent branch active
          status.
        - Reactivation (`is_active = true`) OR an actual change to `menu_item_id` (different
          from the current value, alone or paired with `is_active`) requires BOTH
          `branch_partner_mappings.is_active = true` AND `branches.is_active = true`; rejected
          with `PartnerMappingEligibilityError` (`409`) if either is inactive.
        - Core `UPDATE` emits strictly a subset of `{menu_item_id, is_active}` (Migration 005).
        """
        if not permission_verified:
            _validate_write_principal(principal)
        else:
            _validate_read_principal(principal)
        await _ensure_tenant_context(db, principal.tenant_id, verify_role=verify_role)

        requested_fields = set(payload.model_fields_set)
        if not requested_fields:
            raise PartnerMappingValidationError(
                "At least one updatable field ('menu_item_id' or 'is_active') must be provided."
            )
        disallowed = requested_fields - PMIM_ALLOWED_UPDATE_COLUMNS
        if disallowed:
            raise PartnerMappingValidationError(
                f"Disallowed UPDATE column(s) for partner_menu_item_mappings: {sorted(disallowed)}."
            )

        # 1. Fetch existing mapping + current menu_item_id + store/branch eligibility under RLS
        existing_stmt = (
            select(
                PartnerMenuItemMapping.id.label("id"),
                PartnerMenuItemMapping.menu_item_id.label("menu_item_id"),
                DeliveryPartner.id.label("source_id"),
                DeliveryPartner.code.label("source_code"),
                DeliveryPartner.name.label("source_name"),
                Branch.id.label("branch_id"),
                Branch.code.label("branch_code"),
                Branch.name.label("branch_name"),
                BranchPartnerMapping.is_active.label("store_is_active"),
                Branch.is_active.label("branch_is_active"),
                MenuItem.internal_sku.label("menu_item_sku"),
                MenuItem.canonical_name_ar.label("menu_item_name_ar"),
                MenuItem.is_active.label("menu_item_is_active"),
            )
            .select_from(PartnerMenuItemMapping)
            .join(
                Integration,
                (Integration.tenant_id == PartnerMenuItemMapping.tenant_id)
                & (Integration.id == PartnerMenuItemMapping.integration_id),
            )
            .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
            .join(
                BranchPartnerMapping,
                (BranchPartnerMapping.tenant_id == PartnerMenuItemMapping.tenant_id)
                & (BranchPartnerMapping.integration_id == PartnerMenuItemMapping.integration_id)
                & (
                    BranchPartnerMapping.external_store_id
                    == PartnerMenuItemMapping.external_store_id
                ),
            )
            .join(
                Branch,
                (Branch.tenant_id == BranchPartnerMapping.tenant_id)
                & (Branch.id == BranchPartnerMapping.branch_id),
            )
            .join(
                MenuItem,
                (MenuItem.tenant_id == PartnerMenuItemMapping.tenant_id)
                & (MenuItem.id == PartnerMenuItemMapping.menu_item_id),
            )
            .where(
                PartnerMenuItemMapping.tenant_id == principal.tenant_id,
                PartnerMenuItemMapping.id == mapping_id,
            )
        )
        existing_row = (await db.execute(existing_stmt)).mappings().one_or_none()
        if existing_row is None:
            raise PartnerMappingNotFoundError("Partner menu item mapping not found.")

        # 2. Enforce parent eligibility based on actual effective mutation:
        #    - Actual remap (`menu_item_id_changed`) OR reactivation (`is_active=true`) requires
        #      BOTH `branch_partner_mappings.is_active = true` AND `branches.is_active = true`.
        #    - Sending the same current `menu_item_id` is NOT an actual remap; paired with
        #      `is_active=false` it is treated strictly as a deactivation-only change.
        current_menu_item_id = existing_row["menu_item_id"]
        menu_item_id_changed = (
            "menu_item_id" in requested_fields
            and payload.menu_item_id != current_menu_item_id
        )
        is_reactivating = "is_active" in requested_fields and payload.is_active is True
        if menu_item_id_changed or is_reactivating:
            if not bool(existing_row["store_is_active"]) or not bool(
                existing_row["branch_is_active"]
            ):
                raise PartnerMappingEligibilityError(
                    "Cannot reactivate mapping or change menu_item_id while the store mapping "
                    "(branch_partner_mappings.is_active) or its parent branch (branches.is_active) "
                    "is inactive. Deactivation alone (is_active=false) remains permitted."
                )

        # 3. If actually changing menu_item_id, verify target menu item belongs to same tenant under RLS
        target_menu_sku = existing_row["menu_item_sku"]
        target_menu_name_ar = existing_row["menu_item_name_ar"]
        target_menu_is_active = existing_row["menu_item_is_active"]
        if menu_item_id_changed:
            target_menu_stmt = (
                select(
                    MenuItem.id.label("menu_item_id"),
                    MenuItem.internal_sku.label("menu_item_sku"),
                    MenuItem.canonical_name_ar.label("menu_item_name_ar"),
                    MenuItem.is_active.label("menu_item_is_active"),
                )
                .select_from(MenuItem)
                .where(
                    MenuItem.tenant_id == principal.tenant_id,
                    MenuItem.id == payload.menu_item_id,
                )
            )
            target_menu_row = (await db.execute(target_menu_stmt)).mappings().one_or_none()
            if target_menu_row is None:
                raise PartnerMappingNotFoundError(
                    "Target catalog menu item not found for this tenant."
                )
            target_menu_sku = target_menu_row["menu_item_sku"]
            target_menu_name_ar = target_menu_row["menu_item_name_ar"]
            target_menu_is_active = target_menu_row["menu_item_is_active"]

        # 4. Core UPDATE strictly over allowed subset of `{menu_item_id, is_active}`
        #    When `menu_item_id` equals the current value and `is_active` is also provided,
        #    omit unchanged `menu_item_id` so deactivation (`is_active=false`) emits only `is_active`.
        effective_update_fields = set(requested_fields)
        if not menu_item_id_changed and "is_active" in effective_update_fields:
            effective_update_fields.discard("menu_item_id")
        update_values: dict[str, Any] = {
            field_name: getattr(payload, field_name)
            for field_name in sorted(effective_update_fields)
        }
        stmt = (
            update(PartnerMenuItemMapping)
            .where(
                PartnerMenuItemMapping.tenant_id == principal.tenant_id,
                PartnerMenuItemMapping.id == mapping_id,
            )
            .values(**update_values)
            .returning(*_PMIM_RETURNING_PROJECTION)
        )
        try:
            res = await db.execute(stmt)
            updated_row = res.mappings().one_or_none()
            if updated_row is None:
                await db.rollback()
                raise PartnerMappingNotFoundError("Partner menu item mapping not found.")
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            if _is_mapping_scope_unique_violation(exc):
                raise PartnerMappingConflictError(
                    "Partner item mapping scope conflict detected."
                ) from None
            raise

        return _row_to_partner_mapping_dto(
            {
                **updated_row,
                "source_id": existing_row["source_id"],
                "source_code": existing_row["source_code"],
                "source_name": existing_row["source_name"],
                "branch_id": existing_row["branch_id"],
                "branch_code": existing_row["branch_code"],
                "branch_name": existing_row["branch_name"],
                "menu_item_sku": target_menu_sku,
                "menu_item_name_ar": target_menu_name_ar,
                "menu_item_is_active": target_menu_is_active,
            }
        )


default_partner_mapping_service = PartnerMappingService()

__all__ = [
    "PMIM_ALLOWED_INSERT_COLUMNS",
    "PMIM_ALLOWED_UPDATE_COLUMNS",
    "PMIM_SCOPE_UNIQUE_CONSTRAINTS",
    "PartnerMappingAccessDeniedError",
    "PartnerMappingNotFoundError",
    "PartnerMappingConflictError",
    "PartnerMappingEligibilityError",
    "PartnerMappingValidationError",
    "PartnerMappingService",
    "default_partner_mapping_service",
]
