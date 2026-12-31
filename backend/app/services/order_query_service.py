"""
ORDURA Order & Branch Read Query Service (Phase 2 — Slice 6).

Implements the tenant-isolated, branch-aware read queries powering the 4 Restaurant
Dashboard Read APIs (`UD-P2-04 Approved Option A`, `S6-D1..S6-D5`):

1. `list_accessible_branches()`:
   - `RESTAURANT_ADMIN`: all tenant branches (active and inactive), ordered `(code ASC, id ASC)`.
   - `BRANCH_SUPERVISOR`: assigned branches only (active and inactive), ordered `(code ASC, id ASC)`.
2. `list_orders()`:
   - Paginated list of `OrderSummaryDTO` with branch scope enforcement (`S6-D2`), query filters
     (`S6-D3`), safe `ILIKE` wildcard escaping, and deterministic sort + `orders.id` tie-breaker.
   - Unified `BranchAccessDeniedError` (`403 Forbidden`) for unauthorized, foreign-tenant, OR
     non-existent `branch_id` filters — preventing branch-existence oracles.
3. `get_order_detail()`:
   - Returns `OrderDetailDTO` with current items ordered by `line_no ASC`.
   - Foreign-tenant or non-existent orders raise `OrderNotFoundError` (`404 Not Found` via RLS);
     same-tenant unassigned-branch orders for `BRANCH_SUPERVISOR` raise `BranchAccessDeniedError` (`403`).
4. `get_order_status_history()`:
   - Returns `list[OrderStatusHistoryEntryDTO]` ordered deterministically by
     `(event_time ASC, received_at ASC, id ASC)` with identical `404` / `403` isolation rules.

Security & Architectural Guardrails:
- Pure read-only service layer: ZERO `fastapi` or `starlette` imports, ZERO imports from
  `adapters`, `workers`, `intake_service`, or `order_management_service`.
- Explicitly enforces transaction-local RLS context (`ordura.is_platform_admin = 'false'`
  and `ordura.current_tenant_id = str(principal.tenant_id)`) before every read query.
- NEVER executes `SET ROLE` or `SET LOCAL ROLE`.
- Explicit column projections NEVER select `orders.source_extras`, `orders.content_hash`,
  `orders.content_hash_version`, `order_items.menu_item_id`, or `raw_events.raw_payload`.
- Zero security-critical bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Mapping, Optional
import uuid

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.exceptions import OrduraDomainError
from backend.app.core.rls import (
    SETTING_PLATFORM_ADMIN,
    set_config_param,
    set_tenant_context,
    switch_to_app_role,
)
from backend.app.services import training_history as training
from backend.app.models.branch import Branch
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.order_models import Order, OrderItem, OrderStatusHistory
from backend.app.models.order_ops_models import OrderOperationsState
from backend.app.schemas.common import PaginatedResponse
from backend.app.schemas.order import (
    TENANT_DASHBOARD_ALLOWED_ROLES,
    BranchSummaryDTO,
    OrderDetailDTO,
    OrderItemDTO,
    OrderListFilterParams,
    OrderPartnerCountDTO,
    OrderStatusHistoryEntryDTO,
    OrderSummaryDTO,
    OrderSummaryStatsDTO,
    OrderTrendPointDTO,
    TenantDashboardPrincipal,
)

YEMEN_TIMEZONE = timezone(timedelta(hours=3))
_ZERO_MONEY = Decimal("0.000")


# =============================================================================
# 1. Domain Exceptions (HTTP-Independent; Translated in `api/v1/`)
# =============================================================================


class BranchAccessDeniedError(OrduraDomainError):
    """Raised when a principal lacks authorization for a role or branch scope (HTTP 403)."""

    default_reason_code: str = "BRANCH_ACCESS_DENIED"


class OrderNotFoundError(OrduraDomainError):
    """Raised when an order does not exist or is hidden by tenant RLS (HTTP 404)."""

    default_reason_code: str = "ORDER_NOT_FOUND"


# =============================================================================
# 2. Pure Query & Mapping Helpers
# =============================================================================

# What the cashier did with the order. Delivery apps do not report back every step, so an order that was
# handed over or rejected here can keep the app's first status ("NEW") for ever.
_CASHIER_STATUS = (
    select(OrderOperationsState.operational_status)
    .where(
        OrderOperationsState.tenant_id == Order.tenant_id,
        OrderOperationsState.order_id == Order.id,
    )
    .correlate(Order)
    .scalar_subquery()
)
_CASHIER_DONE = ("HANDED_TO_COURIER", "REJECTED", "CANCELLED_EXCEPTION")

# The status people see: the app's own once the order left the restaurant, else what the cashier did.
_SHOWN_STATUS = case(
    (Order.status.in_(("OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED")), Order.status),
    (_CASHIER_STATUS.in_(("REJECTED", "CANCELLED_EXCEPTION")), "CANCELLED"),
    (_CASHIER_STATUS == "HANDED_TO_COURIER", "OUT_FOR_DELIVERY"),
    (_CASHIER_STATUS == "READY_FOR_PICKUP", "READY"),
    (_CASHIER_STATUS.in_(("ACCEPTED", "PREPARING")), "PREPARING"),
    else_=Order.status,
)

# The same orders the cashier screen lists as current (`stage=active` in `OrderOpsService.list_queue`).
# An order without a cashier status becomes `PENDING_RESTAURANT` when that screen opens, so both count alike.
_IS_WITH_RESTAURANT = or_(
    and_(_CASHIER_STATUS.is_(None), Order.status != "CANCELLED"),
    and_(
        _CASHIER_STATUS.notin_(_CASHIER_DONE),
        or_(_CASHIER_STATUS != "PENDING_RESTAURANT", Order.status != "CANCELLED"),
    ),
)

# The restaurant and the delivery app disagree about how the order ended. `orders.status_conflict` alone
# never says so, because it compares app events with each other and staff never write `orders.status`.
_STATUS_CONFLICT = func.coalesce(
    or_(
        Order.status_conflict.is_(True),
        and_(
            _CASHIER_STATUS.in_(("REJECTED", "CANCELLED_EXCEPTION")),
            Order.status.in_(("OUT_FOR_DELIVERY", "DELIVERED")),
        ),
        and_(_CASHIER_STATUS == "HANDED_TO_COURIER", Order.status == "CANCELLED"),
        and_(_CASHIER_STATUS.notin_(_CASHIER_DONE), Order.status == "DELIVERED"),
    ),
    False,
)

_SORT_COLUMN_MAP = {
    "placed_at": Order.placed_at,
    "updated_at": Order.updated_at,
    "total_amount": Order.total_amount - func.coalesce(Order.delivery_fee, 0),
}


def escape_ilike_pattern(raw: str) -> str:
    """
    Escapes PostgreSQL `ILIKE` special characters (`\\`, `%`, `_`) using backslash escape
    (`ESCAPE '\\'`), preventing wildcard injection when searching `external_order_id`.
    """
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _validate_principal_role(principal: TenantDashboardPrincipal) -> None:
    """Fail-closed role check guaranteeing only tenant dashboard roles enter read queries."""
    if not isinstance(principal, TenantDashboardPrincipal):
        raise BranchAccessDeniedError("Authenticated tenant dashboard principal is required.")
    if principal.role not in TENANT_DASHBOARD_ALLOWED_ROLES:
        raise BranchAccessDeniedError(
            "Operation not permitted. Required role: RESTAURANT_ADMIN, BRANCH_SUPERVISOR."
        )


async def _ensure_tenant_read_context(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    verify_role: bool = False,
) -> None:
    """
    Guarantees an active transaction with strict single-tenant RLS settings
    (`ordura.is_platform_admin = 'false'` and `ordura.current_tenant_id = str(tenant_id)`).
    NEVER executes `SET ROLE` or `SET LOCAL ROLE`.
    """
    if not db.in_transaction():
        await db.begin()
    if verify_role:
        await switch_to_app_role(db)
    await set_config_param(db, SETTING_PLATFORM_ADMIN, "false")
    await set_tenant_context(db, tenant_id, enforce_role=False)


def _row_to_branch_dto(row: Mapping[str, Any]) -> BranchSummaryDTO:
    return BranchSummaryDTO(
        id=row["id"],
        code=row["code"],
        name=row["name"],
        city=row["city"],
        district=row["district"],
        is_active=row["is_active"],
    )


def _row_to_order_summary_dto(row: Mapping[str, Any]) -> OrderSummaryDTO:
    return OrderSummaryDTO(
        id=row["id"],
        external_order_id=row["external_order_id"],
        source_id=row["source_id"],
        source_code=row["source_code"],
        source_name=row["source_name"],
        branch_id=row["branch_id"],
        branch_code=row["branch_code"],
        branch_name=row["branch_name"],
        status=row["status"],
        placed_at=row["placed_at"],
        status_event_time=row["status_event_time"],
        updated_at=row["updated_at"],
        currency=str(row["currency"]).strip(),
        total_amount=row["total_amount"],
        delivery_fee=row.get("delivery_fee"),
        items_count=int(row["items_count"]),
        has_quality_warning=bool(row["has_quality_warning"]),
        status_conflict=bool(row["status_conflict"]),
    )


def _row_to_order_item_dto(row: Mapping[str, Any]) -> OrderItemDTO:
    return OrderItemDTO(
        id=row["id"],
        line_no=int(row["line_no"]),
        external_item_id=row["external_item_id"],
        item_name=row["item_name"],
        item_description=row["item_description"],
        unit_price=row["unit_price"],
        quantity=int(row["quantity"]),
        line_total=row["line_total"],
        options=row["options"],
    )


def _row_to_order_detail_dto(
    row: Mapping[str, Any],
    items: list[OrderItemDTO],
) -> OrderDetailDTO:
    return OrderDetailDTO(
        id=row["id"],
        external_order_id=row["external_order_id"],
        source_id=row["source_id"],
        source_code=row["source_code"],
        source_name=row["source_name"],
        branch_id=row["branch_id"],
        branch_code=row["branch_code"],
        branch_name=row["branch_name"],
        status=row["status"],
        placed_at=row["placed_at"],
        status_event_time=row["status_event_time"],
        updated_at=row["updated_at"],
        currency=str(row["currency"]).strip(),
        total_amount=row["total_amount"],
        items_count=len(items),
        has_quality_warning=bool(row["has_quality_warning"]),
        status_conflict=bool(row["status_conflict"]),
        received_at=row["received_at"],
        source_status_raw=row["source_status_raw"],
        status_received_at=row["status_received_at"],
        status_origin=row["status_origin"],
        subtotal_amount=row["subtotal_amount"],
        discount_total=row["discount_total"],
        delivery_fee=row["delivery_fee"],
        tax_total=row["tax_total"],
        source_version=row["source_version"],
        source_updated_at=row["source_updated_at"],
        cancelled_at=row["cancelled_at"],
        cancel_reason_raw=row["cancel_reason_raw"],
        items=items,
    )


def _row_to_history_entry_dto(row: Mapping[str, Any]) -> OrderStatusHistoryEntryDTO:
    return OrderStatusHistoryEntryDTO(
        id=row["id"],
        status=row["status"],
        previous_status=row["previous_status"],
        origin=row["origin"],
        source_status_raw=row["source_status_raw"],
        mapping_version=row["mapping_version"],
        event_time=row["event_time"],
        received_at=row["received_at"],
        clock_skew_ms=int(row["clock_skew_ms"]),
        applied=bool(row["applied"]),
        transition_kind=row["transition_kind"],
        ignored_reason=row["ignored_reason"],
    )


# =============================================================================
# 3. OrderQueryService
# =============================================================================


class OrderQueryService:
    """
    Read-only query service for Restaurant Dashboard endpoints (`Slice 6`).
    All queries execute under `ordura_app` with strict transaction-local tenant RLS.
    """

    async def list_accessible_branches(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        *,
        verify_role: bool = False,
    ) -> list[BranchSummaryDTO]:
        """
        Lists all branches authorized for `principal` (`S6-D1`):
        - `RESTAURANT_ADMIN`: all tenant branches (active and inactive).
        - `BRANCH_SUPERVISOR`: assigned branches only (active and inactive).
        - Ordered deterministically by `(branches.code ASC, branches.id ASC)`.
        """
        _validate_principal_role(principal)
        await _ensure_tenant_read_context(db, principal.tenant_id, verify_role=verify_role)

        if principal.role in ("BRANCH_SUPERVISOR", "CASHIER") and not principal.assigned_branch_ids:
            return []

        stmt = select(
            Branch.id.label("id"),
            Branch.code.label("code"),
            Branch.name.label("name"),
            Branch.city.label("city"),
            Branch.district.label("district"),
            Branch.is_active.label("is_active"),
        ).where(Branch.tenant_id == principal.tenant_id)

        if principal.role in ("BRANCH_SUPERVISOR", "CASHIER"):
            stmt = stmt.where(Branch.id.in_(tuple(sorted(principal.assigned_branch_ids))))

        stmt = stmt.order_by(Branch.code.asc(), Branch.id.asc())

        rows = (await db.execute(stmt)).mappings().all()
        return [_row_to_branch_dto(row) for row in rows]

    async def list_orders(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        filters: Optional[OrderListFilterParams] = None,
        *,
        verify_role: bool = False,
        include_training: bool = False,
    ) -> PaginatedResponse[OrderSummaryDTO]:
        """
        Returns paginated, filtered, deterministically sorted `OrderSummaryDTO` records
        strictly scoped to `principal.tenant_id` and authorized branches (`S6-D2`, `S6-D3`).
        """
        _validate_principal_role(principal)
        effective_filters = filters if filters is not None else OrderListFilterParams()
        await _ensure_tenant_read_context(db, principal.tenant_id, verify_role=verify_role)

        # 1. Strict Branch Authorization (`S6-D2` — unified 403, zero existence oracle)
        predicates: list[Any] = [Order.tenant_id == principal.tenant_id]

        if principal.role in ("BRANCH_SUPERVISOR", "CASHIER"):
            if effective_filters.branch_id is not None:
                if effective_filters.branch_id not in principal.assigned_branch_ids:
                    raise BranchAccessDeniedError(
                        "Access to the requested branch is not permitted."
                    )
                predicates.append(Order.branch_id == effective_filters.branch_id)
            else:
                if not principal.assigned_branch_ids:
                    return PaginatedResponse[OrderSummaryDTO](
                        items=(),
                        total=0,
                        page=effective_filters.page,
                        page_size=effective_filters.page_size,
                        total_pages=0,
                    )
                predicates.append(
                    Order.branch_id.in_(tuple(sorted(principal.assigned_branch_ids)))
                )
        else:
            # RESTAURANT_ADMIN: verify requested branch_id belongs to tenant under RLS.
            # Foreign-tenant AND non-existent UUIDs produce identical 403 (zero oracle).
            if effective_filters.branch_id is not None:
                branch_check = await db.execute(
                    select(Branch.id).where(
                        Branch.tenant_id == principal.tenant_id,
                        Branch.id == effective_filters.branch_id,
                    )
                )
                if branch_check.scalar_one_or_none() is None:
                    raise BranchAccessDeniedError(
                        "Access to the requested branch is not permitted."
                    )
                predicates.append(Order.branch_id == effective_filters.branch_id)

        # 2. Query Filters (`S6-D3`)
        if effective_filters.statuses:
            predicates.append(_SHOWN_STATUS.in_(effective_filters.statuses))

        if effective_filters.source_code is not None:
            predicates.append(DeliveryPartner.code == effective_filters.source_code)
        elif effective_filters.source_id is not None:
            predicates.append(Order.source_id == effective_filters.source_id)

        if effective_filters.search is not None:
            escaped_pattern = f"%{escape_ilike_pattern(effective_filters.search)}%"
            predicates.append(Order.external_order_id.ilike(escaped_pattern, escape="\\"))

        if effective_filters.placed_from is not None:
            predicates.append(Order.placed_at >= effective_filters.placed_from)

        if effective_filters.placed_to is not None:
            predicates.append(Order.placed_at <= effective_filters.placed_to)

        if effective_filters.has_quality_warning is not None:
            predicates.append(
                Order.has_quality_warning.is_(effective_filters.has_quality_warning)
            )

        if effective_filters.status_conflict is not None:
            predicates.append(_STATUS_CONFLICT.is_(effective_filters.status_conflict))

        # 3. Total Count Query
        count_stmt = (
            select(func.count(Order.id))
            .select_from(Order)
            .join(
                Branch,
                (Branch.tenant_id == Order.tenant_id) & (Branch.id == Order.branch_id),
            )
            .join(DeliveryPartner, DeliveryPartner.id == Order.source_id)
            .where(*predicates)
        )
        total = int((await db.execute(count_stmt)).scalar_one() or 0)
        scope = await training.scope(db, principal, effective_filters.branch_id) if include_training else None
        archive = []
        if scope:
            archive = [r for r in training.visible_samples(principal.tenant_id).values()
                       if training.matches(r, scope[1], effective_filters)]
        total += len(archive)
        total_pages = math.ceil(total / effective_filters.page_size) if total > 0 else 0
        offset = (effective_filters.page - 1) * effective_filters.page_size

        if total == 0 or offset >= total:
            return PaginatedResponse[OrderSummaryDTO](
                items=(),
                total=total,
                page=effective_filters.page,
                page_size=effective_filters.page_size,
                total_pages=total_pages,
            )

        # 4. Deterministic Sort Whitelist + Tie-Breaker (`§13.2`, `S6-D3`)
        sort_col = _SORT_COLUMN_MAP.get(effective_filters.sort_by)
        if sort_col is None:
            raise ValueError(f"Unsupported sort_by field: {effective_filters.sort_by!r}.")
        if effective_filters.sort_order == "desc":
            order_by_clauses = (sort_col.desc(), Order.id.desc())
        elif effective_filters.sort_order == "asc":
            order_by_clauses = (sort_col.asc(), Order.id.asc())
        else:
            raise ValueError(f"Unsupported sort_order value: {effective_filters.sort_order!r}.")

        # 5. Page Query with Explicit Allowed Column Projection (NEVER selects excluded columns)
        items_count_subq = (
            select(func.count(OrderItem.id))
            .where(
                OrderItem.tenant_id == Order.tenant_id,
                OrderItem.order_id == Order.id,
            )
            .correlate(Order)
            .scalar_subquery()
            .label("items_count")
        )

        # At most len(archive) live rows can move past the requested page.
        live_start = max(0, offset - len(archive))
        page_stmt = (
            select(
                Order.id.label("id"),
                Order.external_order_id.label("external_order_id"),
                Order.source_id.label("source_id"),
                DeliveryPartner.code.label("source_code"),
                DeliveryPartner.name.label("source_name"),
                Order.branch_id.label("branch_id"),
                Branch.code.label("branch_code"),
                Branch.name.label("branch_name"),
                _SHOWN_STATUS.label("status"),
                Order.placed_at.label("placed_at"),
                Order.status_event_time.label("status_event_time"),
                Order.updated_at.label("updated_at"),
                Order.currency.label("currency"),
                Order.total_amount.label("total_amount"),
                Order.delivery_fee.label("delivery_fee"),
                items_count_subq,
                Order.has_quality_warning.label("has_quality_warning"),
                _STATUS_CONFLICT.label("status_conflict"),
            )
            .select_from(Order)
            .join(
                Branch,
                (Branch.tenant_id == Order.tenant_id) & (Branch.id == Order.branch_id),
            )
            .join(DeliveryPartner, DeliveryPartner.id == Order.source_id)
            .where(*predicates)
            .order_by(*order_by_clauses)
            .limit(offset - live_start + effective_filters.page_size)
            .offset(live_start)
        )

        rows = (await db.execute(page_stmt)).mappings().all()
        items = tuple(_row_to_order_summary_dto(row) for row in rows)
        if archive:
            def _merge_sort_key(row: OrderSummaryDTO | training.Sample) -> tuple[Any, uuid.UUID]:
                if effective_filters.sort_by == "total_amount":
                    if isinstance(row, training.Sample):
                        val: Any = row.total_amount - 550
                    else:
                        val = row.total_amount - (row.delivery_fee or 0)
                    return (val, row.id)
                return (getattr(row, effective_filters.sort_by), row.id)

            merged = [*items, *archive]
            merged.sort(key=_merge_sort_key, reverse=effective_filters.sort_order == "desc")
            first = offset - live_start
            items = tuple(training.summary(r, scope) if isinstance(r, training.Sample) else r
                          for r in merged[first:first + effective_filters.page_size])
        return PaginatedResponse[OrderSummaryDTO](
            items=items,
            total=total,
            page=effective_filters.page,
            page_size=effective_filters.page_size,
            total_pages=total_pages,
        )

    async def get_order_detail(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        order_id: uuid.UUID,
        *,
        verify_role: bool = False,
    ) -> OrderDetailDTO:
        """
        Fetches full canonical detail for a single order including items ordered by
        `line_no ASC` (`S6-D2`, `S6-D4`).
        - Foreign-tenant or non-existent order -> `OrderNotFoundError` (`404` via RLS).
        - Same-tenant order on unassigned branch for `BRANCH_SUPERVISOR` -> `BranchAccessDeniedError` (`403`).
        """
        _validate_principal_role(principal)
        await _ensure_tenant_read_context(db, principal.tenant_id, verify_role=verify_role)

        order_stmt = (
            select(
                Order.id.label("id"),
                Order.external_order_id.label("external_order_id"),
                Order.source_id.label("source_id"),
                DeliveryPartner.code.label("source_code"),
                DeliveryPartner.name.label("source_name"),
                Order.branch_id.label("branch_id"),
                Branch.code.label("branch_code"),
                Branch.name.label("branch_name"),
                _SHOWN_STATUS.label("status"),
                Order.placed_at.label("placed_at"),
                Order.status_event_time.label("status_event_time"),
                Order.updated_at.label("updated_at"),
                Order.currency.label("currency"),
                Order.total_amount.label("total_amount"),
                Order.has_quality_warning.label("has_quality_warning"),
                _STATUS_CONFLICT.label("status_conflict"),
                Order.received_at.label("received_at"),
                Order.source_status_raw.label("source_status_raw"),
                Order.status_received_at.label("status_received_at"),
                Order.status_origin.label("status_origin"),
                Order.subtotal_amount.label("subtotal_amount"),
                Order.discount_total.label("discount_total"),
                Order.delivery_fee.label("delivery_fee"),
                Order.tax_total.label("tax_total"),
                Order.source_version.label("source_version"),
                Order.source_updated_at.label("source_updated_at"),
                Order.cancelled_at.label("cancelled_at"),
                Order.cancel_reason_raw.label("cancel_reason_raw"),
            )
            .select_from(Order)
            .join(
                Branch,
                (Branch.tenant_id == Order.tenant_id) & (Branch.id == Order.branch_id),
            )
            .join(DeliveryPartner, DeliveryPartner.id == Order.source_id)
            .where(
                Order.tenant_id == principal.tenant_id,
                Order.id == order_id,
            )
        )

        order_row = (await db.execute(order_stmt)).mappings().one_or_none()
        if order_row is None:
            if order_id.version == 5:
                scope = await training.scope(db, principal)
                if scope and (row := training.visible_samples(principal.tenant_id).get(order_id)):
                    return training.detail(row, scope)
            raise OrderNotFoundError(f"Order '{order_id}' not found.")

        if (
            principal.role in ("BRANCH_SUPERVISOR", "CASHIER")
            and order_row["branch_id"] not in principal.assigned_branch_ids
        ):
            raise BranchAccessDeniedError("Access to orders in this branch is not permitted.")

        items_stmt = (
            select(
                OrderItem.id.label("id"),
                OrderItem.line_no.label("line_no"),
                OrderItem.external_item_id.label("external_item_id"),
                OrderItem.item_name.label("item_name"),
                OrderItem.item_description.label("item_description"),
                OrderItem.unit_price.label("unit_price"),
                OrderItem.quantity.label("quantity"),
                OrderItem.line_total.label("line_total"),
                OrderItem.options.label("options"),
            )
            .where(
                OrderItem.tenant_id == principal.tenant_id,
                OrderItem.order_id == order_id,
            )
            .order_by(OrderItem.line_no.asc(), OrderItem.id.asc())
        )
        item_rows = (await db.execute(items_stmt)).mappings().all()
        items = [_row_to_order_item_dto(row) for row in item_rows]
        return _row_to_order_detail_dto(order_row, items)

    async def get_order_status_history(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        order_id: uuid.UUID,
        *,
        verify_role: bool = False,
    ) -> list[OrderStatusHistoryEntryDTO]:
        """
        Fetches append-only canonical status history for an order ordered deterministically by
        `(event_time ASC, received_at ASC, id ASC)` (`§13.2`, `S6-D2`, `S6-D4`).
        - Foreign-tenant or non-existent order -> `OrderNotFoundError` (`404` via RLS).
        - Same-tenant order on unassigned branch for `BRANCH_SUPERVISOR` -> `BranchAccessDeniedError` (`403`).
        """
        _validate_principal_role(principal)
        await _ensure_tenant_read_context(db, principal.tenant_id, verify_role=verify_role)

        scope_stmt = select(Order.id.label("id"), Order.branch_id.label("branch_id")).where(
            Order.tenant_id == principal.tenant_id,
            Order.id == order_id,
        )
        scope_row = (await db.execute(scope_stmt)).mappings().one_or_none()
        if scope_row is None:
            if order_id.version == 5:
                scope = await training.scope(db, principal)
                if scope and (row := training.visible_samples(principal.tenant_id).get(order_id)):
                    return training.history(row)
            raise OrderNotFoundError(f"Order '{order_id}' not found.")

        if (
            principal.role in ("BRANCH_SUPERVISOR", "CASHIER")
            and scope_row["branch_id"] not in principal.assigned_branch_ids
        ):
            raise BranchAccessDeniedError("Access to orders in this branch is not permitted.")

        history_stmt = (
            select(
                OrderStatusHistory.id.label("id"),
                OrderStatusHistory.status.label("status"),
                OrderStatusHistory.previous_status.label("previous_status"),
                OrderStatusHistory.origin.label("origin"),
                OrderStatusHistory.source_status_raw.label("source_status_raw"),
                OrderStatusHistory.mapping_version.label("mapping_version"),
                OrderStatusHistory.event_time.label("event_time"),
                OrderStatusHistory.received_at.label("received_at"),
                OrderStatusHistory.clock_skew_ms.label("clock_skew_ms"),
                OrderStatusHistory.applied.label("applied"),
                OrderStatusHistory.transition_kind.label("transition_kind"),
                OrderStatusHistory.ignored_reason.label("ignored_reason"),
            )
            .where(
                OrderStatusHistory.tenant_id == principal.tenant_id,
                OrderStatusHistory.order_id == order_id,
            )
            .order_by(
                OrderStatusHistory.event_time.asc(),
                OrderStatusHistory.received_at.asc(),
                OrderStatusHistory.id.asc(),
            )
        )
        history_rows = (await db.execute(history_stmt)).mappings().all()
        return [_row_to_history_entry_dto(row) for row in history_rows]

    async def get_order_summary(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        *,
        branch_id: Optional[uuid.UUID] = None,
        days: int = 30,
        verify_role: bool = False,
        include_training: bool = False,
        now: Optional[datetime] = None,
    ) -> OrderSummaryStatsDTO:
        """
        Computes exact SQL aggregates across ALL matching orders (never capped to a page sample)
        plus a bounded `Asia/Aden` trend series for `days` (`1..365`).

        `total_orders`, `active_orders_count` and `attention_count` cover all time;
        `active_orders_count` is exactly what the cashier screen shows as current orders.
        `status_counts` and `partner_counts` cover only the selected period.
        """
        _validate_principal_role(principal)
        if days < 1 or days > 365:
            raise ValueError("'days' must be between 1 and 365.")
        await _ensure_tenant_read_context(db, principal.tenant_id, verify_role=verify_role)

        now_utc = (
            now.astimezone(timezone.utc)
            if now is not None and now.tzinfo is not None
            else (now.replace(tzinfo=timezone.utc) if now is not None else datetime.now(timezone.utc))
        )
        today_local = now_utc.astimezone(YEMEN_TIMEZONE).date()
        period_start_local = today_local - timedelta(days=days - 1)
        period_start_utc = datetime.combine(
            period_start_local, datetime.min.time(), YEMEN_TIMEZONE
        ).astimezone(timezone.utc)
        # The equal stretch before the period, stopped at the same clock time so far today.
        window = timedelta(days=days)
        previous_start_utc, previous_end_utc = period_start_utc - window, now_utc - window

        def _empty_series() -> list[OrderTrendPointDTO]:
            if days == 1:
                return [
                    OrderTrendPointDTO(bucket_label=f"{h:02d}:00", orders_count=0, revenue_yer=_ZERO_MONEY)
                    for h in range(24)
                ]
            return [
                OrderTrendPointDTO(
                    bucket_label=(period_start_local + timedelta(days=i)).isoformat(),
                    orders_count=0,
                    revenue_yer=_ZERO_MONEY,
                )
                for i in range(days)
            ]

        predicates: list[Any] = [Order.tenant_id == principal.tenant_id]
        if principal.role in ("BRANCH_SUPERVISOR", "CASHIER"):
            if branch_id is not None:
                if branch_id not in principal.assigned_branch_ids:
                    raise BranchAccessDeniedError("Access to the requested branch is not permitted.")
                predicates.append(Order.branch_id == branch_id)
            else:
                if not principal.assigned_branch_ids:
                    return OrderSummaryStatsDTO(
                        total_orders=0,
                        active_orders_count=0,
                        attention_count=0,
                        today_orders_count=0,
                        today_revenue_yer=_ZERO_MONEY,
                        period_orders_count=0,
                        period_revenue_yer=_ZERO_MONEY,
                        days=days,
                        timezone="Asia/Aden",
                        status_counts={},
                        partner_counts=[],
                        trend_series=_empty_series(),
                        data_mode="live",
                    )
                predicates.append(Order.branch_id.in_(tuple(sorted(principal.assigned_branch_ids))))
        elif branch_id is not None:
            branch_check = await db.execute(
                select(Branch.id).where(
                    Branch.tenant_id == principal.tenant_id,
                    Branch.id == branch_id,
                )
            )
            if branch_check.scalar_one_or_none() is None:
                raise BranchAccessDeniedError("Access to the requested branch is not permitted.")
            predicates.append(Order.branch_id == branch_id)

        # 1. All-time headline counts via SQL aggregation
        totals_stmt = select(
            func.count(Order.id).label("total_orders"),
            func.coalesce(
                func.sum(case((_IS_WITH_RESTAURANT, 1), else_=0)),
                0,
            ).label("active_orders_count"),
            func.coalesce(
                func.sum(
                    case(
                        (or_(Order.has_quality_warning.is_(True), _STATUS_CONFLICT.is_(True)), 1),
                        else_=0,
                    )
                ),
                0,
            ).label("attention_count"),
            func.min(Order.placed_at).label("first_order_at"),
        ).where(*predicates)
        totals_row = (await db.execute(totals_stmt)).mappings().one()
        total_orders = int(totals_row["total_orders"] or 0)
        active_orders_count = int(totals_row["active_orders_count"] or 0)
        attention_count = int(totals_row["attention_count"] or 0)
        first_order_at = totals_row.get("first_order_at")

        # 2. Period orders (`placed_at >= period_start_utc`) for Yemen-local revenue, trend curve,
        # and the status/partner breakdowns, so every breakdown sums to `period_orders_count`.
        # The previous period is read with it, only for the two comparison totals.
        period_stmt = select(
            Order.placed_at.label("placed_at"),
            _SHOWN_STATUS.label("status"),
            Order.currency.label("currency"),
            Order.total_amount.label("total_amount"),
            Order.delivery_fee.label("delivery_fee"),
            DeliveryPartner.code.label("source_code"),
            DeliveryPartner.name.label("source_name"),
        ).select_from(Order).join(DeliveryPartner, DeliveryPartner.id == Order.source_id).where(
            *predicates,
            Order.placed_at >= previous_start_utc,
            Order.placed_at <= now_utc,
        )
        status_counts: dict[str, int] = defaultdict(int)
        partner_totals: dict[str, int] = defaultdict(int)
        partner_revenue: dict[str, Decimal] = defaultdict(lambda: _ZERO_MONEY)
        partner_names: dict[str, str] = {}
        partner_bucket_orders: dict[tuple[str, str], int] = defaultdict(int)
        partner_bucket_revenue: dict[tuple[str, str], Decimal] = defaultdict(lambda: _ZERO_MONEY)
        bucket_orders: dict[str, int] = defaultdict(int)
        bucket_revenue: dict[str, Decimal] = defaultdict(lambda: _ZERO_MONEY)
        today_orders_count = 0
        today_revenue_yer = _ZERO_MONEY
        period_orders_count = 0
        period_revenue_yer = _ZERO_MONEY
        previous_orders_count = 0
        previous_revenue_yer = _ZERO_MONEY

        for row in (await db.execute(period_stmt)).mappings().all():
            placed_raw = row["placed_at"]
            placed_utc = (
                placed_raw.astimezone(timezone.utc)
                if placed_raw.tzinfo is not None
                else placed_raw.replace(tzinfo=timezone.utc)
            )
            local_dt = placed_utc.astimezone(YEMEN_TIMEZONE)
            local_date = local_dt.date()
            if local_date > today_local:
                continue
            row_status = str(row["status"])
            net_rev = _ZERO_MONEY
            if row_status != "CANCELLED" and str(row["currency"]).upper() == "YER":
                gross = Decimal(str(row["total_amount"]))
                fee = Decimal(str(row["delivery_fee"])) if row["delivery_fee"] is not None else _ZERO_MONEY
                net_rev = max(_ZERO_MONEY, gross - fee)
            if local_date < period_start_local:
                if previous_start_utc <= placed_utc <= previous_end_utc:
                    previous_orders_count += 1
                    previous_revenue_yer += net_rev
                continue
            source_code = str(row["source_code"])
            status_counts[row_status] += 1
            partner_totals[source_code] += 1
            partner_revenue[source_code] += net_rev
            partner_names[source_code] = str(row["source_name"])

            key = f"{local_dt.hour:02d}:00" if days == 1 else local_date.isoformat()
            bucket_orders[key] += 1
            bucket_revenue[key] += net_rev
            partner_bucket_orders[source_code, key] += 1
            partner_bucket_revenue[source_code, key] += net_rev
            period_orders_count += 1
            period_revenue_yer += net_rev
            if local_date == today_local:
                today_orders_count += 1
                today_revenue_yer += net_rev

        # 3. Optional read-only training overlay (identical eligibility rules to `list_orders`)
        data_mode = "live"
        if include_training and principal.role == "RESTAURANT_ADMIN":
            scope = await training.scope(db, principal, branch_id)
            if scope:
                data_mode = "combined_training"
                _branch, sources = scope
                for code, partner_row in sources.items():
                    partner_names.setdefault(code, str(partner_row.name))
                for sample in training.visible_samples(principal.tenant_id).values():
                    total_orders += 1
                    sample_status = training.status_of(sample)
                    local_dt = sample.placed_at.astimezone(YEMEN_TIMEZONE)
                    local_date = local_dt.date()
                    sample_rev = max(_ZERO_MONEY, Decimal(sample.total_amount - 550))
                    if first_order_at is None or sample.placed_at < first_order_at:
                        first_order_at = sample.placed_at
                    if previous_start_utc <= sample.placed_at <= previous_end_utc:
                        previous_orders_count += 1
                        previous_revenue_yer += sample_rev
                    if period_start_local <= local_date <= today_local:
                        status_counts[sample_status] += 1
                        partner_totals[sample.source_code] += 1
                        partner_revenue[sample.source_code] += sample_rev
                        key = f"{local_dt.hour:02d}:00" if days == 1 else local_date.isoformat()
                        bucket_orders[key] += 1
                        bucket_revenue[key] += sample_rev
                        partner_bucket_orders[sample.source_code, key] += 1
                        partner_bucket_revenue[sample.source_code, key] += sample_rev
                        period_orders_count += 1
                        period_revenue_yer += sample_rev
                        if local_date == today_local:
                            today_orders_count += 1
                            today_revenue_yer += sample_rev

        if days == 1:
            keys = [f"{h:02d}:00" for h in range(24)]
        else:
            keys = [(period_start_local + timedelta(days=i)).isoformat() for i in range(days)]

        trend_series = [
            OrderTrendPointDTO(
                bucket_label=k,
                orders_count=bucket_orders.get(k, 0),
                revenue_yer=bucket_revenue.get(k, _ZERO_MONEY).quantize(Decimal("0.001")),
            )
            for k in keys
        ]

        partner_counts = [
            OrderPartnerCountDTO(
                source_code=code,
                source_name=partner_names.get(code, code),
                order_count=cnt,
                share_pct=round((cnt / period_orders_count) * 100.0, 1),
                revenue_yer=partner_revenue[code].quantize(Decimal("0.001")),
                trend_series=[
                    OrderTrendPointDTO(
                        bucket_label=k,
                        orders_count=partner_bucket_orders.get((code, k), 0),
                        revenue_yer=partner_bucket_revenue.get((code, k), _ZERO_MONEY).quantize(Decimal("0.001")),
                    )
                    for k in keys
                ],
            )
            for code, cnt in sorted(partner_totals.items(), key=lambda kv: (-kv[1], kv[0]))
            if cnt > 0
        ]

        # A restaurant that joined midway has no full earlier period to be measured against.
        has_previous = first_order_at is not None and first_order_at <= previous_start_utc + timedelta(days=1)

        return OrderSummaryStatsDTO(
            total_orders=total_orders,
            active_orders_count=active_orders_count,
            attention_count=attention_count,
            today_orders_count=today_orders_count,
            today_revenue_yer=today_revenue_yer.quantize(Decimal("0.001")),
            period_orders_count=period_orders_count,
            period_revenue_yer=period_revenue_yer.quantize(Decimal("0.001")),
            previous_orders_count=previous_orders_count if has_previous else None,
            previous_revenue_yer=previous_revenue_yer.quantize(Decimal("0.001")) if has_previous else None,
            days=days,
            timezone="Asia/Aden",
            status_counts=dict(status_counts),
            partner_counts=partner_counts,
            trend_series=trend_series,
            data_mode=data_mode,
        )


default_order_query_service = OrderQueryService()

__all__ = [
    "BranchAccessDeniedError",
    "OrderNotFoundError",
    "escape_ilike_pattern",
    "OrderQueryService",
    "default_order_query_service",
]
