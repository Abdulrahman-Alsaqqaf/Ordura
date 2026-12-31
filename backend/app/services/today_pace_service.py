"""Loads one branch's orders for `backend.app.ml.day_pace` and turns an unusual day into a decision signal.

Read-only. The history uses the same orders as the forecast page, so both show the same expected number.
Simulated orders join in only for the training overlay, and only those whose time has come.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Optional
import uuid

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.ml.day_pace import HISTORY_DAYS, DayPace, PlacedOrder, compute_day_pace
from backend.app.models.branch_partner_mapping import BranchPartnerMapping
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.menu_models import MenuItem
from backend.app.models.order_models import Order, OrderItem
from backend.app.models.order_ops_models import OrderOperationsState
from backend.app.models.partner_integration import Integration
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services import training_history as training
from backend.app.services.anomaly_detection_service import DetectedActionSignal, compute_evidence_hash

NOT_COMING_STATUSES = ("CANCELLED_EXCEPTION", "REJECTED")
MAX_ORDERS = 12000
TOP_DISHES = 3
BELOW_PRIORITY = 86.0
ABOVE_PRIORITY = 72.0
SHORT_SHARE = 0.65


@dataclass(frozen=True)
class TodayPace:
    pace: DayPace
    app_names: dict[str, str]
    dishes: tuple[tuple[str, int], ...]


def _placed(at: datetime, app: str) -> PlacedOrder:
    aware = at if at.tzinfo is not None else at.replace(tzinfo=timezone.utc)
    local = aware.astimezone(training.YEMEN_TIMEZONE)
    return PlacedOrder(local.date(), local.hour + local.minute / 60 + local.second / 3600, app)


async def load_today_pace(
    db: AsyncSession,
    *,
    principal: TenantDashboardPrincipal,
    branch_id: uuid.UUID,
    include_training: bool,
    now: datetime,
) -> Optional[TodayPace]:
    """The caller has already checked access to the branch."""
    tenant_id = principal.tenant_id
    local_now = now.astimezone(training.YEMEN_TIMEZONE)
    today = local_now.date()
    midnight = datetime.combine(today, time.min, training.YEMEN_TIMEZONE)

    apps = (
        await db.execute(
            select(Integration.id, DeliveryPartner.code, DeliveryPartner.name)
            .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
            .where(
                Integration.tenant_id == tenant_id,
                Integration.is_active.is_(True),
                DeliveryPartner.is_active.is_(True),
                select(BranchPartnerMapping.id)
                .where(
                    BranchPartnerMapping.tenant_id == Integration.tenant_id,
                    BranchPartnerMapping.integration_id == Integration.id,
                    BranchPartnerMapping.branch_id == branch_id,
                    BranchPartnerMapping.is_active.is_(True),
                )
                .exists(),
            )
            .order_by(DeliveryPartner.code)
        )
    ).all()
    if not apps:
        return None
    code_of = {row.id: row.code for row in apps}

    has_known_dish = (
        select(OrderItem.id)
        .join(MenuItem, and_(MenuItem.tenant_id == OrderItem.tenant_id, MenuItem.id == OrderItem.menu_item_id))
        .where(
            OrderItem.tenant_id == Order.tenant_id, OrderItem.order_id == Order.id, MenuItem.is_active.is_(True)
        )
        .exists()
    )
    rows = (
        await db.execute(
            select(Order.id, Order.placed_at, Order.integration_id)
            .join(
                OrderOperationsState,
                and_(
                    OrderOperationsState.tenant_id == Order.tenant_id, OrderOperationsState.order_id == Order.id
                ),
            )
            .where(
                Order.tenant_id == tenant_id,
                Order.branch_id == branch_id,
                Order.integration_id.in_(code_of),
                Order.status != "CANCELLED",
                Order.placed_at >= midnight - timedelta(days=HISTORY_DAYS),
                Order.placed_at <= now,
                or_(
                    # Today counts whatever was ordered; the past counts what the forecast learns from.
                    and_(
                        Order.placed_at >= midnight,
                        OrderOperationsState.operational_status.not_in(NOT_COMING_STATUSES),
                    ),
                    and_(
                        Order.placed_at < midnight,
                        Order.currency == "YER",
                        OrderOperationsState.operational_status == "HANDED_TO_COURIER",
                        has_known_dish,
                    ),
                ),
            )
            .order_by(Order.placed_at.desc())
            .limit(MAX_ORDERS + 1)
        )
    ).all()
    if len(rows) > MAX_ORDERS:
        return None

    simulated = include_training and await training.scope(db, principal, branch_id) is not None
    bounds = training.archive_date_bounds() if simulated else None
    history: list[PlacedOrder] = []
    placed_today: list[PlacedOrder] = []
    live_today: list[uuid.UUID] = []
    for row in rows:
        order = _placed(row.placed_at, code_of[row.integration_id])
        if bounds is not None and not training.should_include_live_in_combined(order.day, bounds):
            continue
        if order.day == today:
            placed_today.append(order)
            live_today.append(row.id)
        else:
            history.append(order)

    dishes: Counter[str] = Counter()
    if simulated:
        for sample in training.visible_samples(tenant_id).values():
            order = _placed(sample.placed_at, sample.source_code)
            if order.day != today:
                history.append(order)
            elif sample.placed_at <= now:
                placed_today.append(order)
                for dish, quantity in sample.lines:
                    dishes[dish["name"]] += quantity

    pace = await asyncio.to_thread(
        compute_day_pace,
        history,
        placed_today,
        today=today,
        hour=local_now.hour + local_now.minute / 60,
        apps=[row.code for row in apps],
    )
    if pace is None:
        return None
    if pace.status == "ABOVE" and live_today:
        for name, quantity in (
            await db.execute(
                select(MenuItem.canonical_name_ar, func.sum(OrderItem.quantity))
                .join(
                    MenuItem,
                    and_(MenuItem.tenant_id == OrderItem.tenant_id, MenuItem.id == OrderItem.menu_item_id),
                )
                .where(OrderItem.tenant_id == tenant_id, OrderItem.order_id.in_(live_today))
                .group_by(MenuItem.canonical_name_ar)
            )
        ).all():
            dishes[name] += int(quantity)
    return TodayPace(
        pace=pace,
        app_names={row.code: row.name for row in apps},
        dishes=tuple(sorted(dishes.items(), key=lambda d: (-d[1], d[0]))[:TOP_DISHES]),
    )


def build_pace_signal(today: TodayPace, *, branch_id: uuid.UUID) -> Optional[DetectedActionSignal]:
    pace = today.pace
    if pace.status == "USUAL":
        return None
    above = pace.status == "ABOVE"
    # Point at the apps that are short of orders, or at all of them when none stands out.
    short = [a for a in pace.apps if a.orders < SHORT_SHARE * a.expected] or pace.apps
    names = " و".join(today.app_names[a.app] for a in short)
    day = pace.day.isoformat()
    return DetectedActionSignal(
        decision_type="DEMAND_ANOMALY",
        source_type="TODAY_PACE",
        fingerprint_key=f"pace:{branch_id}:{day}:{pace.status}",
        # One alert for each side of a day: more orders of the same kind do not reopen an answered one.
        evidence_hash=compute_evidence_hash("pace", branch_id, day, pace.status),
        priority_score=ABOVE_PRIORITY if above else BELOW_PRIORITY,
        title_ar="طلبات اليوم أكثر من المتوقع" if above else "طلبات اليوم أقل من المتوقع",
        summary_ar=(
            f"إذا سارت بقية اليوم كالمعتاد، ينتهي اليوم عند نحو {pace.projected_total} "
            f"بدل {round(pace.expected_total)}."
        ),
        reason_ar="المتوقع محسوب من طلباتك السابقة في مثل هذا اليوم والوقت.",
        expected_impact_ar=(
            "تأكد أن الكمية المجهزة من أكثر الأصناف طلبًا تكفي بقية اليوم."
            if above
            else f"تأكد أن المطعم ظاهر ومفتوح للزبائن في {names}."
        ),
        target_route="/orders" if above else "/integrations",
        target_entity_type="BRANCH",
        target_entity_id=branch_id,
        payload_json={
            "indicator": "TODAY_PACE",
            "local_date": day,
            "direction": pace.status,
            "hour": pace.hour,
            "orders": pace.orders,
            "expected_so_far": pace.expected_so_far,
            "expected_total": pace.expected_total,
            "projected_total": pace.projected_total,
            "apps": [
                {"code": a.app, "name": today.app_names[a.app], "orders": a.orders, "expected": a.expected}
                for a in pace.apps
            ],
            "curve": [asdict(point) for point in pace.curve],
            "dishes": [{"name": name, "quantity": quantity} for name, quantity in today.dishes] if above else [],
        },
    )
