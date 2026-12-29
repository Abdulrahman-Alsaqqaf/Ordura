"""
ORDURA Daypart Demand Forecasting & Channel Demand Comparison Service (`IE-DF-003` / `IE-DF-004`).

Strict Security, RLS & SQL Guarantees:
- Read-only; ZERO DB writes, ZERO Migrations, ZERO bare `assert`s (`python -O` safe).
- Enforces `RESTAURANT_ADMIN` / `BRANCH_SUPERVISOR` + dynamic `orders.read` permission on
  the exact target `branch_id` (forbids `CASHIER` and `PLATFORM_SUPER_ADMIN` with `403`).
- Pure SQLAlchemy 2.0 ORM queries filtered explicitly by `tenant_id` and `branch_id` under
  direct `ordura_app` transaction-local `FORCE RLS` (ZERO deprecated `DISTINCT ON`, ZERO
  `SADeprecationWarning`).
- Includes ONLY eligible non-cancelled `HANDED_TO_COURIER` orders within the last 180 local
  `Asia/Aden` dates; optional `SIM` training overlay activates strictly when
  `include_training=True` for an authorized mapped `RESTAURANT_ADMIN` with `is_training_overlay=True`.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.ml.daypart_forecasting import (
    ADEN,
    DaypartChannelInfo,
    DaypartOrderLineSample,
    DaypartOrderSample,
    compute_daypart_and_channel_insights,
)
from backend.app.models.branch import Branch
from backend.app.models.branch_partner_mapping import BranchPartnerMapping
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.menu_models import MenuItem
from backend.app.models.order_models import Order, OrderItem
from backend.app.models.order_ops_models import OrderOperationsState
from backend.app.models.partner_integration import Integration
from backend.app.schemas.insights import BranchDaypartInsightsResponse
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.permission_service import (
    PermissionDeniedError,
    PermissionService,
    default_permission_service,
)

MAX_INTERACTIVE_ORDERS: int = 12000
MAX_INTERACTIVE_ORDER_LINES: int = 24000


class DaypartForecastAccessDeniedError(Exception):
    """Raised when caller lacks role, `orders.read`, or branch access (`403`)."""


class DaypartForecastCapacityError(Exception):
    """Raised when branch interactive analysis window exceeds safe row bounds (`422`)."""


class DaypartForecastService:
    """Tenant & branch RLS-scoped read-only Daypart Forecasting & Channel Comparison service."""

    def __init__(self, permission_service: PermissionService = default_permission_service) -> None:
        self._perms = permission_service

    async def get_daypart_insights(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        branch_id: uuid.UUID,
        horizon_days: int = 7,
        include_training: bool = False,
    ) -> BranchDaypartInsightsResponse:
        if principal.role not in {"RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"}:
            raise DaypartForecastAccessDeniedError(
                "Daypart insights require RESTAURANT_ADMIN or BRANCH_SUPERVISOR role."
            )

        try:
            await self._perms.assert_has_permission(
                db,
                tenant_id=principal.tenant_id,
                user_id=principal.user_id,
                role=principal.role,
                assigned_branch_ids=principal.assigned_branch_ids,
                permission_key="orders.read",
                branch_id=branch_id,
            )
        except PermissionDeniedError as exc:
            raise DaypartForecastAccessDeniedError("Branch access denied") from exc

        tenant_id = principal.tenant_id
        branch = (
            await db.execute(
                select(Branch).where(
                    Branch.tenant_id == tenant_id,
                    Branch.id == branch_id,
                    Branch.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if branch is None:
            raise DaypartForecastAccessDeniedError("Branch access denied")

        now_utc = datetime.now(timezone.utc)
        end_local = now_utc.astimezone(ADEN).date()
        start_local = end_local - timedelta(days=179)
        start_utc = datetime.combine(start_local, datetime.min.time(), ADEN).astimezone(timezone.utc)

        # Active partner integrations linked to this exact branch via EXISTS (zero DISTINCT ON warning)
        active_branch_link = (
            select(BranchPartnerMapping.id)
            .where(
                BranchPartnerMapping.tenant_id == Integration.tenant_id,
                BranchPartnerMapping.integration_id == Integration.id,
                BranchPartnerMapping.branch_id == branch_id,
                BranchPartnerMapping.is_active.is_(True),
            )
            .exists()
        )
        channel_rows = (
            await db.execute(
                select(Integration, DeliveryPartner)
                .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
                .where(
                    Integration.tenant_id == tenant_id,
                    Integration.is_active.is_(True),
                    active_branch_link,
                )
                .order_by(DeliveryPartner.name.asc(), Integration.id.asc())
            )
        ).all()

        channels = [
            DaypartChannelInfo(
                integration_id=integ.id,
                source_code=dp.code,
                partner_name=dp.name,
            )
            for integ, dp in channel_rows
        ]
        channel_by_code = {ch.source_code: ch for ch in channels}

        # Eligible non-cancelled HANDED_TO_COURIER orders strictly within (tenant_id, branch_id)
        order_rows = (
            await db.execute(
                select(
                    Order.id,
                    Order.placed_at,
                    Order.integration_id,
                )
                .join(
                    OrderOperationsState,
                    (OrderOperationsState.tenant_id == Order.tenant_id)
                    & (OrderOperationsState.order_id == Order.id),
                )
                .where(
                    Order.tenant_id == tenant_id,
                    Order.branch_id == branch_id,
                    Order.status != "CANCELLED",
                    OrderOperationsState.operational_status == "HANDED_TO_COURIER",
                    Order.placed_at >= start_utc,
                    Order.placed_at <= now_utc,
                )
                .order_by(Order.placed_at.asc(), Order.id.asc())
                .limit(MAX_INTERACTIVE_ORDERS + 1)
            )
        ).all()

        if len(order_rows) > MAX_INTERACTIVE_ORDERS:
            raise DaypartForecastCapacityError("Branch exceeds interactive analysis capacity")

        lines_by_order: dict[uuid.UUID, list[DaypartOrderLineSample]] = defaultdict(list)
        if order_rows:
            item_rows = (
                await db.execute(
                    select(
                        OrderItem.order_id,
                        MenuItem.id,
                        MenuItem.internal_sku,
                        MenuItem.canonical_name_ar,
                        MenuItem.category,
                        OrderItem.quantity,
                    )
                    .join(
                        Order,
                        (Order.tenant_id == OrderItem.tenant_id)
                        & (Order.id == OrderItem.order_id),
                    )
                    .join(
                        OrderOperationsState,
                        (OrderOperationsState.tenant_id == Order.tenant_id)
                        & (OrderOperationsState.order_id == Order.id),
                    )
                    .join(
                        MenuItem,
                        (MenuItem.tenant_id == OrderItem.tenant_id)
                        & (MenuItem.id == OrderItem.menu_item_id),
                    )
                    .where(
                        OrderItem.tenant_id == tenant_id,
                        Order.tenant_id == tenant_id,
                        Order.branch_id == branch_id,
                        Order.status != "CANCELLED",
                        OrderOperationsState.operational_status == "HANDED_TO_COURIER",
                        Order.placed_at >= start_utc,
                        Order.placed_at <= now_utc,
                        MenuItem.tenant_id == tenant_id,
                        MenuItem.is_active.is_(True),
                    )
                    .order_by(Order.placed_at.asc(), OrderItem.order_id.asc(), OrderItem.line_no.asc())
                    .limit(MAX_INTERACTIVE_ORDER_LINES + 1)
                )
            ).all()

            if len(item_rows) > MAX_INTERACTIVE_ORDER_LINES:
                raise DaypartForecastCapacityError("Branch exceeds interactive analysis capacity")

            for oid, mid, sku, name_ar, category, qty in item_rows:
                lines_by_order[oid].append(
                    DaypartOrderLineSample(
                        menu_item_id=str(mid),
                        sku=sku,
                        name_ar=name_ar,
                        category=category,
                        quantity=int(qty),
                    )
                )

        samples: list[DaypartOrderSample] = [
            DaypartOrderSample(
                order_id=str(oid),
                integration_id=integ_id,
                placed_at_utc=placed_at,
                lines=tuple(lines_by_order.get(oid, ())),
            )
            for oid, placed_at, integ_id in order_rows
        ]

        # Track existing SKU -> menu_item_id so training overlay preserves single series per SKU
        sku_to_id: dict[str, str] = {}
        for lines in lines_by_order.values():
            for ln in lines:
                sku_to_id.setdefault(ln.sku, ln.menu_item_id)

        data_mode = "live"
        is_training_overlay = False
        if include_training and principal.role == "RESTAURANT_ADMIN":
            from backend.app.services import training_history as training

            if await training.scope(db, principal, branch_id):
                data_mode = "combined_training"
                is_training_overlay = True
                for sim_row in training.samples(tenant_id).values():
                    local_d = sim_row.placed_at.astimezone(ADEN).date()
                    if not (start_local <= local_d <= end_local):
                        continue
                    ch_match = channel_by_code.get(sim_row.source_code)
                    if ch_match is None:
                        continue
                    sim_lines = tuple(
                        DaypartOrderLineSample(
                            menu_item_id=sku_to_id.setdefault(m["sku"], str(m["id"])),
                            sku=m["sku"],
                            name_ar=m["name"],
                            category=m.get("category"),
                            quantity=int(qty),
                        )
                        for m, qty in sim_row.lines
                    )
                    samples.append(
                        DaypartOrderSample(
                            order_id=str(sim_row.id),
                            integration_id=ch_match.integration_id,
                            placed_at_utc=sim_row.placed_at,
                            lines=sim_lines,
                        )
                    )

        payload = await asyncio.to_thread(
            compute_daypart_and_channel_insights,
            tenant_id=tenant_id,
            branch_id=branch.id,
            branch_code=branch.code,
            branch_name=branch.name,
            window_start=start_local,
            window_end=end_local,
            horizon_days=horizon_days,
            channels=channels,
            orders=samples,
            data_mode=data_mode,
            is_training_overlay=is_training_overlay,
            now_utc=now_utc,
        )
        return BranchDaypartInsightsResponse.model_validate(payload)


default_daypart_forecast_service = DaypartForecastService()
