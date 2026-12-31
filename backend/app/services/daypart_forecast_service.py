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

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Optional
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.ml.daypart_forecasting import (
    YEMEN_TIMEZONE,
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
from backend.app.services import training_history as training
from backend.app.services.analysis_cache import AnalysisCache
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


# The overview, the forecast page and the decision feed ask for the same report; one run serves them all.
_reports = AnalysisCache(max_entries=14)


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
        # Complete days only: a half-finished today would look like a collapse in demand.
        end_local = now_utc.astimezone(YEMEN_TIMEZONE).date() - timedelta(days=1)
        start_local = end_local - timedelta(days=179)
        start_utc = datetime.combine(start_local, datetime.min.time(), YEMEN_TIMEZONE).astimezone(timezone.utc)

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
                    DeliveryPartner.is_active.is_(True),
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
        active_integration_ids = tuple(ch.integration_id for ch in channels)
        active_integration_id_set = frozenset(active_integration_ids)

        # Eligible non-cancelled HANDED_TO_COURIER orders strictly within (tenant_id, branch_id)
        # AND strictly scoped to active branch-mapped partner integrations (multi-currency preserved).
        order_rows = (
            (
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
                        Order.integration_id.in_(active_integration_ids),
                        Order.status != "CANCELLED",
                        OrderOperationsState.operational_status == "HANDED_TO_COURIER",
                        Order.placed_at >= start_utc,
                        Order.placed_at <= now_utc,
                    )
                    .order_by(Order.placed_at.asc(), Order.id.asc())
                    .limit(MAX_INTERACTIVE_ORDERS + 1)
                )
            ).all()
            if active_integration_ids
            else []
        )

        if len(order_rows) > MAX_INTERACTIVE_ORDERS:
            raise DaypartForecastCapacityError("Branch exceeds interactive analysis capacity")

        lines_by_order: dict[uuid.UUID, list[DaypartOrderLineSample]] = defaultdict(list)
        item_rows = []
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
                        Order.integration_id.in_(active_integration_ids),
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

        resolved_training_integrations: dict[str, uuid.UUID] = {}
        archive_bounds: Optional[tuple[date, date]] = None
        sim_in_window_rows: list[tuple[object, uuid.UUID]] = []
        if include_training and principal.role == "RESTAURANT_ADMIN" and active_integration_ids:
            training_scope = await training.scope(db, principal, branch_id)
            if training_scope is not None:
                _, training_sources = training_scope
                for code, partner_row in training_sources.items():
                    integ_id = getattr(partner_row, "integration_id", None)
                    if integ_id in active_integration_id_set:
                        resolved_training_integrations[code] = integ_id

                if len(resolved_training_integrations) == len(training.CODES):
                    archive_bounds = training.archive_date_bounds()
                    for sim_row in training.samples(tenant_id).values():
                        local_d = training.to_yemen_local_date(sim_row.placed_at)
                        if not (start_local <= local_d <= end_local):
                            continue
                        if not training.is_within_archive_bounds(local_d, archive_bounds):
                            continue
                        target_integ_id = resolved_training_integrations.get(sim_row.source_code)
                        if target_integ_id is None:
                            continue
                        sim_in_window_rows.append((sim_row, target_integ_id))

        training_overlay_active = bool(archive_bounds is not None and sim_in_window_rows)
        data_mode = "combined_training" if training_overlay_active else "live"
        is_training_overlay = training_overlay_active
        training_archive_end: Optional[date] = (
            archive_bounds[1] if training_overlay_active and archive_bounds is not None else None
        )

        # Deterministic non-overlapping temporal partition in combined mode:
        # - SIM is authoritative inside `[archive_start, archive_end]` (Yemen local dates, inclusive).
        # - Live is included strictly outside that interval (and remains fully available in `connected`).
        def analyse() -> dict:
            live_order_ids: set[str] = set()
            latest_live_local_date: Optional[date] = None
            samples: list[DaypartOrderSample] = []
            sku_to_id: dict[str, str] = {}
            for oid, placed_at, integ_id in order_rows:
                local_d = training.to_yemen_local_date(placed_at)
                if (
                    training_overlay_active
                    and archive_bounds is not None
                    and not training.should_include_live_in_combined(local_d, archive_bounds)
                ):
                    continue
                oid_str = str(oid)
                live_order_ids.add(oid_str)
                if latest_live_local_date is None or local_d > latest_live_local_date:
                    latest_live_local_date = local_d
                order_lines = tuple(lines_by_order.get(oid, ()))
                for ln in order_lines:
                    sku_to_id.setdefault(ln.sku, ln.menu_item_id)
                samples.append(
                    DaypartOrderSample(
                        order_id=oid_str,
                        integration_id=integ_id,
                        placed_at_utc=placed_at,
                        lines=order_lines,
                    )
                )

            if training_overlay_active:
                for sim_row, target_integ_id in sim_in_window_rows:
                    sim_oid = str(sim_row.id)  # type: ignore[attr-defined]
                    if sim_oid in live_order_ids:
                        continue
                    sim_lines = tuple(
                        DaypartOrderLineSample(
                            menu_item_id=sku_to_id.setdefault(m["sku"], str(m["id"])),
                            sku=m["sku"],
                            name_ar=m["name"],
                            category=m.get("category"),
                            quantity=int(qty),
                        )
                        for m, qty in sim_row.lines  # type: ignore[attr-defined]
                    )
                    samples.append(
                        DaypartOrderSample(
                            order_id=sim_oid,
                            integration_id=target_integ_id,
                            placed_at_utc=sim_row.placed_at,  # type: ignore[attr-defined]
                            lines=sim_lines,
                        )
                    )

            return compute_daypart_and_channel_insights(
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
                training_archive_end=training_archive_end,
                latest_live_local_date=latest_live_local_date,
            )

        scope = (
            tenant_id, branch.id, branch.code, branch.name, start_local, end_local, horizon_days, tuple(channels),
            data_mode, archive_bounds, tuple(sorted(resolved_training_integrations.items())),
            len(sim_in_window_rows),
        )
        payload = {**await _reports.get(scope, (order_rows, item_rows), analyse), "generated_at": now_utc}
        return BranchDaypartInsightsResponse.model_validate(payload)


default_daypart_forecast_service = DaypartForecastService()
