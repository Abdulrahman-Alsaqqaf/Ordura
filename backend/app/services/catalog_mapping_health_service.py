"""
ORDURA Catalog Mapping Health Service (`IE-CAT-001`, unblocks `OAD-07 A1`).

Computes per-(branch, partner_integration) mapping coverage strictly within
tenant & branch RLS boundaries:
- Denominator (`targeted_active_items_count`) includes ONLY active canonical
  `MenuItem`s targeted for that partner integration (excluding `is_active = false`
  and items explicitly disabled or exclusively scoped to other partner integrations).
- Lists unmapped items (`item_id`, `sku`, `name`, `category`, `partner_integration_id`,
  `partner_name`, `branch_id`, `branch_name`) so operators can jump straight to
  `/catalog/mappings`.
- Read-only; zero DB writes, zero bare `assert`s.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Mapping, Optional, Sequence
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.branch import Branch
from backend.app.models.branch_partner_mapping import BranchPartnerMapping
from backend.app.models.catalog_pricing_models import MenuItemPartnerPrice
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.menu_models import MenuItem, PartnerMenuItemMapping
from backend.app.models.partner_integration import Integration
from backend.app.schemas.insights import (
    BranchPartnerMappingHealthDTO,
    CatalogMappingHealthResponse,
    UnmappedCatalogItemDTO,
)
from backend.app.schemas.order import TenantDashboardPrincipal


class MappingHealthAccessDeniedError(Exception):
    """Raised when caller lacks branch or role access (`403`)."""


@dataclass(frozen=True)
class MenuItemRecordLite:
    id: uuid.UUID
    internal_sku: str
    canonical_name_ar: str
    category: Optional[str]
    is_active: bool


@dataclass(frozen=True)
class PartnerPriceTargetLite:
    menu_item_id: uuid.UUID
    integration_id: uuid.UUID
    is_available: bool


@dataclass(frozen=True)
class BranchPartnerChannelLite:
    branch_id: uuid.UUID
    branch_code: str
    branch_name: str
    integration_id: uuid.UUID
    source_code: str
    partner_name: str
    external_store_ids: tuple[str, ...]


def is_item_targeted_for_partner(
    *,
    item: MenuItemRecordLite,
    integration_id: uuid.UUID,
    is_actively_mapped_on_partner: bool,
    partner_price_rows_for_item: Sequence[PartnerPriceTargetLite],
) -> bool:
    """
    Pure targeting rule for `targeted_active_items_count`:
    1. Inactive items (`is_active=False`) are NEVER targeted.
    2. Already actively mapped active items ARE targeted.
    3. If an unmapped active item has an explicit `MenuItemPartnerPrice` row for this
       partner with `is_available=False`, it is NOT targeted for this partner.
    4. If an unmapped active item has `MenuItemPartnerPrice` rows exclusively targeting
       OTHER partner integrations (none for this integration), it is NOT targeted here.
    5. Otherwise (standard shared active menu item), it IS targeted for this partner.
    """
    if not item.is_active:
        return False
    if is_actively_mapped_on_partner:
        return True
    if not partner_price_rows_for_item:
        return True

    row_for_this = next(
        (r for r in partner_price_rows_for_item if r.integration_id == integration_id),
        None,
    )
    if row_for_this is not None:
        return bool(row_for_this.is_available)

    # Item has explicit partner rows only for other partners (not this one)
    return False


def compute_mapping_health(
    *,
    channels: Sequence[BranchPartnerChannelLite],
    menu_items: Sequence[MenuItemRecordLite],
    active_mapped_item_ids_by_channel: Mapping[tuple[uuid.UUID, uuid.UUID], frozenset[uuid.UUID]],
    partner_prices: Sequence[PartnerPriceTargetLite],
    now_utc: Optional[datetime] = None,
) -> CatalogMappingHealthResponse:
    """Pure deterministic mapping-health calculator (zero DB I/O)."""
    ts = now_utc or datetime.now(timezone.utc)
    prices_by_item: dict[uuid.UUID, list[PartnerPriceTargetLite]] = {}
    for pp in partner_prices:
        prices_by_item.setdefault(pp.menu_item_id, []).append(pp)

    sorted_items = sorted(
        menu_items,
        key=lambda m: (m.category or "", m.canonical_name_ar, m.internal_sku),
    )

    channel_dtos: list[BranchPartnerMappingHealthDTO] = []
    total_targeted = 0
    total_mapped = 0

    for ch in channels:
        mapped_set = active_mapped_item_ids_by_channel.get(
            (ch.branch_id, ch.integration_id), frozenset()
        )
        targeted_items: list[MenuItemRecordLite] = []
        unmapped_dtos: list[UnmappedCatalogItemDTO] = []

        for item in sorted_items:
            is_mapped = item.id in mapped_set
            if not is_item_targeted_for_partner(
                item=item,
                integration_id=ch.integration_id,
                is_actively_mapped_on_partner=is_mapped,
                partner_price_rows_for_item=prices_by_item.get(item.id, ()),
            ):
                continue
            targeted_items.append(item)
            if not is_mapped:
                unmapped_dtos.append(
                    UnmappedCatalogItemDTO(
                        item_id=item.id,
                        sku=item.internal_sku,
                        name=item.canonical_name_ar,
                        category=item.category,
                        partner_integration_id=ch.integration_id,
                        partner_name=ch.partner_name,
                        branch_id=ch.branch_id,
                        branch_name=ch.branch_name,
                    )
                )

        targeted_count = len(targeted_items)
        unmapped_count = len(unmapped_dtos)
        mapped_count = targeted_count - unmapped_count
        unmapped_rate = round(unmapped_count / targeted_count, 4) if targeted_count > 0 else 0.0

        total_targeted += targeted_count
        total_mapped += mapped_count

        channel_dtos.append(
            BranchPartnerMappingHealthDTO(
                branch_id=ch.branch_id,
                branch_code=ch.branch_code,
                branch_name=ch.branch_name,
                partner_integration_id=ch.integration_id,
                partner_source_code=ch.source_code,
                partner_name=ch.partner_name,
                external_store_ids=list(ch.external_store_ids),
                targeted_active_items_count=targeted_count,
                mapped_items_count=mapped_count,
                unmapped_items_count=unmapped_count,
                unmapped_rate=unmapped_rate,
                unmapped_items=unmapped_dtos,
            )
        )

    total_unmapped = total_targeted - total_mapped
    overall_rate = round(total_unmapped / total_targeted, 4) if total_targeted > 0 else 0.0

    return CatalogMappingHealthResponse(
        generated_at=ts,
        total_targeted_pairs=total_targeted,
        total_mapped_pairs=total_mapped,
        total_unmapped_pairs=total_unmapped,
        overall_unmapped_rate=overall_rate,
        channels=channel_dtos,
    )


class CatalogMappingHealthService:
    """Tenant & branch RLS-scoped read-only Mapping Health service."""

    async def get_mapping_health(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        branch_id: Optional[uuid.UUID] = None,
    ) -> CatalogMappingHealthResponse:
        if principal.role not in {"RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"}:
            raise MappingHealthAccessDeniedError(
                "Mapping health requires RESTAURANT_ADMIN or BRANCH_SUPERVISOR role."
            )

        tenant_id = principal.tenant_id

        # Enforce branch scope identically to catalog.py `/stores` & `/mappings`
        if principal.role == "BRANCH_SUPERVISOR":
            assigned = set(principal.assigned_branch_ids)
            if branch_id is not None:
                if branch_id not in assigned:
                    raise MappingHealthAccessDeniedError("Branch access denied.")
                scoped_branch_ids: Optional[set[uuid.UUID]] = {branch_id}
            else:
                if not assigned:
                    return CatalogMappingHealthResponse(
                        generated_at=datetime.now(timezone.utc),
                        total_targeted_pairs=0,
                        total_mapped_pairs=0,
                        total_unmapped_pairs=0,
                        overall_unmapped_rate=0.0,
                        channels=[],
                    )
                scoped_branch_ids = assigned
        else:
            scoped_branch_ids = {branch_id} if branch_id is not None else None

        branch_stmt = (
            select(Branch)
            .where(Branch.tenant_id == tenant_id, Branch.is_active.is_(True))
            .order_by(Branch.name.asc(), Branch.id.asc())
        )
        if scoped_branch_ids is not None:
            branch_stmt = branch_stmt.where(Branch.id.in_(scoped_branch_ids))

        branches = (await db.execute(branch_stmt)).scalars().all()
        if branch_id is not None and not branches:
            raise MappingHealthAccessDeniedError("Branch access denied.")
        if not branches:
            return CatalogMappingHealthResponse(
                generated_at=datetime.now(timezone.utc),
                total_targeted_pairs=0,
                total_mapped_pairs=0,
                total_unmapped_pairs=0,
                overall_unmapped_rate=0.0,
                channels=[],
            )

        branch_map = {b.id: b for b in branches}
        bpm_rows = (
            await db.execute(
                select(BranchPartnerMapping, Integration, DeliveryPartner)
                .join(
                    Integration,
                    (Integration.tenant_id == BranchPartnerMapping.tenant_id)
                    & (Integration.id == BranchPartnerMapping.integration_id),
                )
                .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
                .where(
                    BranchPartnerMapping.tenant_id == tenant_id,
                    BranchPartnerMapping.branch_id.in_(list(branch_map.keys())),
                    BranchPartnerMapping.is_active.is_(True),
                    Integration.is_active.is_(True),
                )
                .order_by(DeliveryPartner.name.asc(), Integration.id.asc())
            )
        ).all()

        if not bpm_rows:
            return CatalogMappingHealthResponse(
                generated_at=datetime.now(timezone.utc),
                total_targeted_pairs=0,
                total_mapped_pairs=0,
                total_unmapped_pairs=0,
                overall_unmapped_rate=0.0,
                channels=[],
            )

        # Group trusted external stores per (branch_id, integration_id)
        stores_by_pair: dict[tuple[uuid.UUID, uuid.UUID], list[str]] = {}
        channel_meta: dict[tuple[uuid.UUID, uuid.UUID], tuple[Branch, Integration, DeliveryPartner]] = {}
        for bpm, integ, dp in bpm_rows:
            key = (bpm.branch_id, integ.id)
            stores_by_pair.setdefault(key, []).append(bpm.external_store_id)
            channel_meta.setdefault(key, (branch_map[bpm.branch_id], integ, dp))

        channels: list[BranchPartnerChannelLite] = []
        for (bid, iid), (br, integ, dp) in sorted(
            channel_meta.items(),
            key=lambda kv: (kv[1][0].name, kv[1][2].name, str(kv[0][1])),
        ):
            channels.append(
                BranchPartnerChannelLite(
                    branch_id=bid,
                    branch_code=br.code,
                    branch_name=br.name,
                    integration_id=iid,
                    source_code=dp.code,
                    partner_name=dp.name,
                    external_store_ids=tuple(sorted(set(stores_by_pair[(bid, iid)]))),
                )
            )

        menu_rows = (
            await db.execute(
                select(MenuItem).where(
                    MenuItem.tenant_id == tenant_id,
                    MenuItem.is_active.is_(True),
                )
            )
        ).scalars().all()
        menu_lites = [
            MenuItemRecordLite(
                id=m.id,
                internal_sku=m.internal_sku,
                canonical_name_ar=m.canonical_name_ar,
                category=m.category,
                is_active=m.is_active,
            )
            for m in menu_rows
        ]

        integration_ids = sorted({ch.integration_id for ch in channels}, key=str)
        price_rows = (
            await db.execute(
                select(MenuItemPartnerPrice).where(
                    MenuItemPartnerPrice.tenant_id == tenant_id,
                )
            )
        ).scalars().all()
        price_lites = [
            PartnerPriceTargetLite(
                menu_item_id=pp.menu_item_id,
                integration_id=pp.integration_id,
                is_available=pp.is_available,
            )
            for pp in price_rows
        ]

        # Map each (integration_id, external_store_id) back to branch_id(s) before querying mappings
        store_to_branches: dict[tuple[uuid.UUID, str], list[uuid.UUID]] = {}
        for ch in channels:
            for ext_store in ch.external_store_ids:
                store_to_branches.setdefault((ch.integration_id, ext_store), []).append(ch.branch_id)
        scoped_store_ids = sorted({ext_store for _, ext_store in store_to_branches})

        mapping_rows = (
            await db.execute(
                select(
                    PartnerMenuItemMapping.integration_id,
                    PartnerMenuItemMapping.external_store_id,
                    PartnerMenuItemMapping.menu_item_id,
                ).where(
                    PartnerMenuItemMapping.tenant_id == tenant_id,
                    PartnerMenuItemMapping.integration_id.in_(integration_ids),
                    PartnerMenuItemMapping.external_store_id.in_(scoped_store_ids),
                    PartnerMenuItemMapping.is_active.is_(True),
                )
            )
        ).all()

        mapped_by_channel_mut: dict[tuple[uuid.UUID, uuid.UUID], set[uuid.UUID]] = {}
        for iid, ext_store, mid in mapping_rows:
            for bid in store_to_branches.get((iid, ext_store), ()):
                mapped_by_channel_mut.setdefault((bid, iid), set()).add(mid)

        mapped_by_channel = {k: frozenset(v) for k, v in mapped_by_channel_mut.items()}

        return compute_mapping_health(
            channels=channels,
            menu_items=menu_lites,
            active_mapped_item_ids_by_channel=mapped_by_channel,
            partner_prices=price_lites,
        )


default_catalog_mapping_health_service = CatalogMappingHealthService()
