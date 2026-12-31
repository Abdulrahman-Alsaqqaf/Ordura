"""
Dishes that delivery apps sold but the menu does not know yet (read-only).

An order line without `menu_item_id` was received while its app item had no link. The line keeps the
app's own item number and name, so the manager can link it without looking the number up. A dish
leaves the list as soon as an active link exists; received orders are never rewritten.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Iterable, Mapping, Optional
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.branch import Branch
from backend.app.models.branch_partner_mapping import BranchPartnerMapping
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.menu_models import MenuItem, PartnerMenuItemMapping
from backend.app.models.order_models import Order, OrderItem
from backend.app.models.partner_integration import Integration
from backend.app.schemas.insights import UnlinkedOrderItemDTO
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.catalog_normalization import (
    CatalogNormalizationError,
    normalize_catalog_item_name,
    normalize_optional_external_item_id,
)

LOOKBACK_DAYS = 90
MAX_ROWS = 500

Channel = tuple[uuid.UUID, uuid.UUID]  # (branch_id, integration_id)
LinkKey = tuple[str, str]  # (match_method, key)


@dataclass(frozen=True)
class SoldLine:
    branch_id: uuid.UUID
    integration_id: uuid.UUID
    external_item_id: Optional[str]
    item_name: str
    orders_count: int
    quantity: int
    unit_price: Decimal
    last_ordered_at: datetime


@dataclass(frozen=True)
class ChannelInfo:
    branch_name: str
    source_code: str
    partner_name: str
    external_store_id: str


def link_key(external_item_id: Optional[str], item_name: str) -> Optional[LinkKey]:
    """The key order intake looks up: the app number when present, otherwise the name."""
    try:
        if external_item_id is not None:
            number = normalize_optional_external_item_id(external_item_id)
            return ("EXTERNAL_ID", number) if number else None
        return ("NORMALIZED_NAME", normalize_catalog_item_name(item_name))
    except CatalogNormalizationError:
        return None


def build_unlinked_items(
    *,
    lines: Iterable[SoldLine],
    channels: Mapping[Channel, ChannelInfo],
    active_links: Mapping[Channel, frozenset[LinkKey]],
    menu_names: Mapping[str, uuid.UUID],
) -> list[UnlinkedOrderItemDTO]:
    """`lines` come newest first, so the newest name and price of a dish are the ones shown."""
    merged: dict[tuple[Channel, LinkKey], UnlinkedOrderItemDTO] = {}
    for line in lines:
        channel = (line.branch_id, line.integration_id)
        info = channels.get(channel)
        key = link_key(line.external_item_id, line.item_name)
        # Without a store or a usable key no link can be created, so there is nothing to offer.
        if info is None or key is None or key in active_links.get(channel, frozenset()):
            continue
        seen = merged.get((channel, key))
        if seen is not None:
            merged[(channel, key)] = seen.model_copy(
                update={
                    "orders_count": seen.orders_count + line.orders_count,
                    "quantity": seen.quantity + line.quantity,
                }
            )
            continue
        name_key = link_key(None, line.item_name)
        merged[(channel, key)] = UnlinkedOrderItemDTO(
            branch_id=line.branch_id,
            branch_name=info.branch_name,
            integration_id=line.integration_id,
            source_code=info.source_code,
            partner_name=info.partner_name,
            external_store_id=info.external_store_id,
            external_item_id=key[1] if key[0] == "EXTERNAL_ID" else None,
            item_name=line.item_name,
            unit_price=line.unit_price,
            orders_count=line.orders_count,
            quantity=line.quantity,
            last_ordered_at=line.last_ordered_at,
            suggested_menu_item_id=menu_names.get(name_key[1]) if name_key else None,
        )
    return sorted(merged.values(), key=lambda row: (-row.orders_count, row.item_name))


async def load_unlinked_order_items(
    db: AsyncSession,
    *,
    principal: TenantDashboardPrincipal,
    now_utc: Optional[datetime] = None,
) -> list[UnlinkedOrderItemDTO]:
    tenant_id = principal.tenant_id
    since = (now_utc or datetime.now(timezone.utc)) - timedelta(days=LOOKBACK_DAYS)
    last_ordered = func.max(Order.placed_at)
    stmt = (
        select(
            Order.branch_id,
            Order.integration_id,
            OrderItem.external_item_id,
            OrderItem.item_name,
            func.count(func.distinct(Order.id)),
            func.sum(OrderItem.quantity),
            func.max(OrderItem.unit_price),
            last_ordered,
        )
        .join(Order, (Order.tenant_id == OrderItem.tenant_id) & (Order.id == OrderItem.order_id))
        .where(
            OrderItem.tenant_id == tenant_id,
            OrderItem.menu_item_id.is_(None),
            Order.placed_at >= since,
        )
        .group_by(
            Order.branch_id, Order.integration_id, OrderItem.external_item_id, OrderItem.item_name
        )
        .order_by(last_ordered.desc())
        .limit(MAX_ROWS)
    )
    if principal.role == "BRANCH_SUPERVISOR":
        if not principal.assigned_branch_ids:
            return []
        stmt = stmt.where(Order.branch_id.in_(list(principal.assigned_branch_ids)))
    lines = [SoldLine(*row) for row in (await db.execute(stmt)).all()]
    if not lines:
        return []

    store_rows = (
        await db.execute(
            select(BranchPartnerMapping, Branch.name, DeliveryPartner.code, DeliveryPartner.name)
            .join(
                Branch,
                (Branch.tenant_id == BranchPartnerMapping.tenant_id)
                & (Branch.id == BranchPartnerMapping.branch_id),
            )
            .join(
                Integration,
                (Integration.tenant_id == BranchPartnerMapping.tenant_id)
                & (Integration.id == BranchPartnerMapping.integration_id),
            )
            .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
            .where(
                BranchPartnerMapping.tenant_id == tenant_id,
                BranchPartnerMapping.is_active.is_(True),
                Branch.is_active.is_(True),
            )
            .order_by(BranchPartnerMapping.external_store_id)
        )
    ).all()
    channels: dict[Channel, ChannelInfo] = {}
    channel_by_store: dict[tuple[uuid.UUID, str], Channel] = {}
    for store, branch_name, code, partner_name in store_rows:
        channel = (store.branch_id, store.integration_id)
        channel_by_store[(store.integration_id, store.external_store_id)] = channel
        # Orders do not keep the store number; a branch with several stores in one app uses the first.
        channels.setdefault(
            channel, ChannelInfo(branch_name, code, partner_name, store.external_store_id)
        )

    links: dict[Channel, set[LinkKey]] = {}
    for link in (
        await db.execute(
            select(PartnerMenuItemMapping).where(
                PartnerMenuItemMapping.tenant_id == tenant_id,
                PartnerMenuItemMapping.is_active.is_(True),
            )
        )
    ).scalars():
        linked_channel = channel_by_store.get((link.integration_id, link.external_store_id))
        key = link.external_item_id or link.normalized_name_key
        if linked_channel and key:
            links.setdefault(linked_channel, set()).add((link.match_method, key))

    menu_names: dict[str, uuid.UUID] = {}
    for item_id, name in (
        await db.execute(
            select(MenuItem.id, MenuItem.canonical_name_ar).where(
                MenuItem.tenant_id == tenant_id, MenuItem.is_active.is_(True)
            )
        )
    ).all():
        name_key = link_key(None, name)
        if name_key:
            menu_names[name_key[1]] = item_id

    return build_unlinked_items(
        lines=lines,
        channels=channels,
        active_links={channel: frozenset(keys) for channel, keys in links.items()},
        menu_names=menu_names,
    )
