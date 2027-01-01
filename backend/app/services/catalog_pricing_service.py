"""
ORDURA Slice S5 Services (`ADR-007`, `Migration 010`):
- Menu Categories CRUD (`menu_categories`, backward-compatible with `menu_items.category`)
- Base Price & Partner Override (`menu_item_partner_prices`, default `'YER'`, `Decimal` only)
- `Apply to All` with mandatory `Preview` + default-off `Force Override` + `UNMAPPED` partner skipping
- Operational Availability Toggle (`is_available` decoupled from `is_active`)
- Targeted Promotions (`promotions`, `promotion_items`, `promotion_integrations`, ZERO discount-bearer!)
- Append-Only `catalog_audit_events`

Strict boundary: NEVER makes outbound HTTP calls, NEVER marks anything `'SYNCED'`,
and NEVER touches `Outbox/Retry` (those belong strictly to `S6`).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional
import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.catalog_pricing_models import (
    CatalogAuditEvent,
    MenuCategory,
    MenuItemDisplayMetadata,
    MenuItemPartnerPrice,
    Promotion,
    PromotionIntegration,
    PromotionItem,
)
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.menu_models import MenuItem, PartnerMenuItemMapping
from backend.app.models.outbound_sync_models import PartnerSyncState
from backend.app.models.partner_integration import Integration
from backend.app.services.outbound_sync_service import (
    ITEM_SYNC_ENTITY_TYPES,
    default_outbound_sync_service,
    select_authoritative_item_sync_state,
)
from backend.app.schemas.catalog_s5 import (
    BulkApplyPriceResponse,
    BulkApplyPriceTargetPreview,
    CatalogAuditEventDTO,
    MenuCategoryDTO,
    MenuItemPartnerPriceDTO,
    MenuItemPricingDetailDTO,
    PromotionDTO,
)

MONEY_QUANT = Decimal("0.001")
ZERO_MONEY = Decimal("0.000")


class CatalogS5Error(Exception):
    """Base error for S5 catalog pricing/categories/promotions."""


class CatalogS5NotFoundError(CatalogS5Error):
    """Resource not found within tenant RLS (`404`)."""


class CatalogS5ConflictError(CatalogS5Error):
    """Duplicate category or conflict (`409`)."""


class CatalogS5ValidationError(CatalogS5Error):
    """Invalid price, currency, window, or promotion parameters (`422`)."""


def normalize_price(val: Decimal, field: str = "price") -> Decimal:
    if not isinstance(val, Decimal) or val.is_nan() or val.is_infinite():
        raise CatalogS5ValidationError(f"'{field}' must be a finite Decimal.")
    exp = val.as_tuple().exponent
    if isinstance(exp, int) and exp < -3:
        raise CatalogS5ValidationError(f"'{field}' supports at most 3 decimal places.")
    q = val.quantize(MONEY_QUANT)
    if q < ZERO_MONEY:
        raise CatalogS5ValidationError(f"'{field}' cannot be negative.")
    return q


def normalize_iso_currency(raw: str) -> str:
    c = raw.strip().upper()
    if len(c) != 3 or not c.isalpha() or not c.isascii():
        raise CatalogS5ValidationError(f"Invalid ISO-4217 currency code: '{raw}'.")
    return c


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_bulk_price_decision(
    *,
    base_price: Decimal,
    currency: str,
    is_mapped: bool,
    existing_override_price: Optional[Decimal],
    existing_is_locked: bool,
    force_override: bool,
) -> tuple[str, Optional[Decimal], str]:
    """Pure deterministic decision rule for `Apply to All` (`ADR-007`)."""
    norm_base = normalize_price(base_price, "base_price")
    if not is_mapped:
        return (
            "SKIP_UNMAPPED",
            None,
            "غير مربوط في Catalog Mapping — تم تخطي هذا الشريك لهذا الصنف.",
        )
    if existing_override_price is not None and existing_is_locked and not force_override:
        return (
            "SKIP_LOCKED_OVERRIDE",
            existing_override_price,
            "سعر مخصص محمي — فعّل خيار الفرض (Force Override) لاستبداله.",
        )
    if existing_override_price is None:
        return ("APPLY_CREATE", norm_base, f"سيُطبّق السعر الأساسي ({norm_base} {currency}).")
    if force_override and existing_is_locked:
        return (
            "APPLY_UPDATE",
            norm_base,
            f"سيُستبدل السعر المخصص ({existing_override_price}) بالسعر الأساسي ({norm_base} {currency}) بسبب Force Override.",
        )
    return (
        "APPLY_UPDATE",
        norm_base,
        f"سيُحدّث السعر من ({existing_override_price}) إلى ({norm_base} {currency}).",
    )


class CatalogPricingService:
    """Tenant-isolated S5 pricing, categories, overrides, availability, and audit service."""

    async def _audit(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        entity_type: str,
        entity_id: uuid.UUID,
        action: str,
        actor_user_id: uuid.UUID,
        before: dict[str, Any],
        after: dict[str, Any],
        force_override: bool = False,
        reason: Optional[str] = None,
    ) -> None:
        db.add(
            CatalogAuditEvent(
                tenant_id=tenant_id,
                entity_type=entity_type,
                entity_id=entity_id,
                action=action,
                actor_user_id=actor_user_id,
                force_override=force_override,
                reason=reason.strip() if reason and reason.strip() else None,
                before_snapshot=before,
                after_snapshot=after,
            )
        )

    async def _get_item(
        self, db: AsyncSession, *, tenant_id: uuid.UUID, menu_item_id: uuid.UUID, for_update: bool = False
    ) -> MenuItem:
        stmt = select(MenuItem).where(MenuItem.tenant_id == tenant_id, MenuItem.id == menu_item_id)
        if for_update:
            stmt = stmt.with_for_update()
        item = (await db.execute(stmt)).scalar_one_or_none()
        if item is None:
            raise CatalogS5NotFoundError("Menu item not found.")
        return item

    async def _mapped_integration_ids(
        self, db: AsyncSession, *, tenant_id: uuid.UUID, menu_item_id: uuid.UUID
    ) -> set[uuid.UUID]:
        rows = (
            await db.execute(
                select(PartnerMenuItemMapping.integration_id).where(
                    PartnerMenuItemMapping.tenant_id == tenant_id,
                    PartnerMenuItemMapping.menu_item_id == menu_item_id,
                    PartnerMenuItemMapping.is_active.is_(True),
                )
            )
        ).scalars().all()
        return set(rows)

    async def _list_tenant_integrations(
        self, db: AsyncSession, *, tenant_id: uuid.UUID, integration_ids: Optional[list[uuid.UUID]] = None
    ) -> list[tuple[Integration, DeliveryPartner]]:
        stmt = (
            select(Integration, DeliveryPartner)
            .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
            .where(Integration.tenant_id == tenant_id)
            .order_by(DeliveryPartner.name.asc(), Integration.id.asc())
        )
        if integration_ids is not None:
            stmt = stmt.where(Integration.id.in_(integration_ids))
        return [(i, dp) for i, dp in (await db.execute(stmt)).all()]

    # --- Categories ---
    async def list_categories(self, db: AsyncSession, *, tenant_id: uuid.UUID) -> list[MenuCategoryDTO]:
        rows = (
            await db.execute(
                select(MenuCategory)
                .where(MenuCategory.tenant_id == tenant_id)
                .order_by(MenuCategory.sort_order.asc(), MenuCategory.name_ar.asc())
            )
        ).scalars().all()
        return [MenuCategoryDTO.model_validate(r) for r in rows]

    async def create_category(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        name_ar: str,
        name_en: Optional[str],
        sort_order: int,
        is_active: bool,
    ) -> MenuCategoryDTO:
        cat = MenuCategory(
            tenant_id=tenant_id,
            name_ar=name_ar.strip(),
            name_en=name_en.strip() if name_en and name_en.strip() else None,
            sort_order=sort_order,
            is_active=is_active,
        )
        db.add(cat)
        try:
            await db.flush()
        except IntegrityError as exc:
            raise CatalogS5ConflictError("Category name already exists.") from exc
        await self._audit(
            db,
            tenant_id=tenant_id,
            entity_type="CATEGORY",
            entity_id=cat.id,
            action="CATEGORY_CREATED",
            actor_user_id=actor_user_id,
            before={},
            after={"name_ar": cat.name_ar, "sort_order": cat.sort_order, "is_active": cat.is_active},
        )
        await db.refresh(cat)
        return MenuCategoryDTO.model_validate(cat)

    async def update_category(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        category_id: uuid.UUID,
        name_ar: Optional[str],
        name_en: Optional[str],
        sort_order: Optional[int],
        is_active: Optional[bool],
        fields_set: set[str],
    ) -> MenuCategoryDTO:
        cat = (
            await db.execute(
                select(MenuCategory).where(
                    MenuCategory.tenant_id == tenant_id, MenuCategory.id == category_id
                )
            )
        ).scalar_one_or_none()
        if cat is None:
            raise CatalogS5NotFoundError("Category not found.")
        before = {"name_ar": cat.name_ar, "name_en": cat.name_en, "sort_order": cat.sort_order, "is_active": cat.is_active}
        if "name_ar" in fields_set and name_ar is not None:
            cat.name_ar = name_ar.strip()
        if "name_en" in fields_set:
            cat.name_en = name_en.strip() if name_en and name_en.strip() else None
        if "sort_order" in fields_set and sort_order is not None:
            cat.sort_order = sort_order
        if "is_active" in fields_set and is_active is not None:
            cat.is_active = is_active
        try:
            await db.flush()
        except IntegrityError as exc:
            raise CatalogS5ConflictError("Category name already exists.") from exc
        after = {"name_ar": cat.name_ar, "name_en": cat.name_en, "sort_order": cat.sort_order, "is_active": cat.is_active}
        await self._audit(
            db,
            tenant_id=tenant_id,
            entity_type="CATEGORY",
            entity_id=cat.id,
            action="CATEGORY_UPDATED",
            actor_user_id=actor_user_id,
            before=before,
            after=after,
        )
        await db.refresh(cat)
        return MenuCategoryDTO.model_validate(cat)

    # --- Pricing Detail & Listing ---
    async def list_items_pricing(
        self, db: AsyncSession, *, tenant_id: uuid.UUID
    ) -> list[MenuItemPricingDetailDTO]:
        items = (
            await db.execute(
                select(MenuItem)
                .where(MenuItem.tenant_id == tenant_id)
                .order_by(MenuItem.is_active.desc(), MenuItem.canonical_name_ar.asc(), MenuItem.id.asc())
            )
        ).scalars().all()
        return await self._build_pricing_details(db, tenant_id=tenant_id, items=items)

    async def get_item_pricing(
        self, db: AsyncSession, *, tenant_id: uuid.UUID, menu_item_id: uuid.UUID
    ) -> MenuItemPricingDetailDTO:
        item = await self._get_item(db, tenant_id=tenant_id, menu_item_id=menu_item_id)
        return await self._build_pricing_detail(db, tenant_id=tenant_id, item=item)

    async def _build_pricing_detail(
        self, db: AsyncSession, *, tenant_id: uuid.UUID, item: MenuItem
    ) -> MenuItemPricingDetailDTO:
        return (await self._build_pricing_details(db, tenant_id=tenant_id, items=[item]))[0]

    async def _build_pricing_details(
        self, db: AsyncSession, *, tenant_id: uuid.UUID, items: Sequence[MenuItem]
    ) -> list[MenuItemPricingDetailDTO]:
        """Reads everything the given items need in five queries, however many items there are."""
        if not items:
            return []
        ids = [item.id for item in items]
        integrations = await self._list_tenant_integrations(db, tenant_id=tenant_id)
        mapped_ids: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
        for item_id, integration_id in (
            await db.execute(
                select(PartnerMenuItemMapping.menu_item_id, PartnerMenuItemMapping.integration_id).where(
                    PartnerMenuItemMapping.tenant_id == tenant_id,
                    PartnerMenuItemMapping.menu_item_id.in_(ids),
                    PartnerMenuItemMapping.is_active.is_(True),
                )
            )
        ).all():
            mapped_ids[item_id].add(integration_id)
        overrides: dict[uuid.UUID, dict[uuid.UUID, MenuItemPartnerPrice]] = defaultdict(dict)
        for price in (
            await db.execute(
                select(MenuItemPartnerPrice).where(
                    MenuItemPartnerPrice.tenant_id == tenant_id,
                    MenuItemPartnerPrice.menu_item_id.in_(ids),
                )
            )
        ).scalars().all():
            overrides[price.menu_item_id][price.integration_id] = price
        states: dict[uuid.UUID, dict[uuid.UUID, list[PartnerSyncState]]] = defaultdict(lambda: defaultdict(list))
        for state in (
            await db.execute(
                select(PartnerSyncState).where(
                    PartnerSyncState.tenant_id == tenant_id,
                    PartnerSyncState.entity_id.in_(ids),
                    PartnerSyncState.entity_type.in_(ITEM_SYNC_ENTITY_TYPES),
                )
            )
        ).scalars().all():
            states[state.entity_id][state.integration_id].append(state)
        metadata = {
            row.menu_item_id: row
            for row in (
                await db.execute(
                    select(MenuItemDisplayMetadata).where(
                        MenuItemDisplayMetadata.tenant_id == tenant_id,
                        MenuItemDisplayMetadata.menu_item_id.in_(ids),
                    )
                )
            ).scalars().all()
        }
        return [
            self._pricing_dto(
                item,
                integrations=integrations,
                mapped_ids=mapped_ids[item.id],
                overrides=overrides[item.id],
                states_by_int=states[item.id],
                meta_row=metadata.get(item.id),
            )
            for item in items
        ]

    @staticmethod
    def _pricing_dto(
        item: MenuItem,
        *,
        integrations: list[tuple[Integration, DeliveryPartner]],
        mapped_ids: set[uuid.UUID],
        overrides: dict[uuid.UUID, MenuItemPartnerPrice],
        states_by_int: dict[uuid.UUID, list[PartnerSyncState]],
        meta_row: Optional[MenuItemDisplayMetadata],
    ) -> MenuItemPricingDetailDTO:
        base_curr = (item.currency or "YER").strip().upper()
        partner_dtos: list[MenuItemPartnerPriceDTO] = []
        for integ, dp in integrations:
            ov = overrides.get(integ.id)
            st, max_confirmed_ver = select_authoritative_item_sync_state(
                states_by_int.get(integ.id, [])
            )
            is_mapped = integ.id in mapped_ids
            resolved_status = (
                "UNMAPPED"
                if not is_mapped
                else (st.sync_status if st is not None else "LOCAL_SAVED")
            )
            if ov is not None:
                eff = ov.override_price if ov.override_price is not None else item.base_price
                partner_dtos.append(
                    MenuItemPartnerPriceDTO(
                        id=ov.id,
                        menu_item_id=item.id,
                        integration_id=integ.id,
                        source_code=dp.code,
                        source_name=dp.name,
                        is_mapped=is_mapped,
                        override_price=ov.override_price,
                        effective_price=eff,
                        currency=(ov.currency or base_curr).strip().upper(),
                        is_override_locked=ov.is_override_locked,
                        is_available=ov.is_available,
                        sync_status=resolved_status,  # type: ignore[arg-type]
                        last_applied_base_version=ov.last_applied_base_version,
                        partner_confirmed_version=max_confirmed_ver,
                        last_synced_at=st.last_synced_at if st else None,
                        last_error_code=st.last_error_code if st else None,
                        last_error_message=st.last_error_message if st else None,
                        updated_at=ov.updated_at,
                    )
                )
            else:
                partner_dtos.append(
                    MenuItemPartnerPriceDTO(
                        id=None,
                        menu_item_id=item.id,
                        integration_id=integ.id,
                        source_code=dp.code,
                        source_name=dp.name,
                        is_mapped=is_mapped,
                        override_price=None,
                        effective_price=item.base_price,
                        currency=base_curr,
                        is_override_locked=False,
                        is_available=item.is_available,
                        sync_status=resolved_status,  # type: ignore[arg-type]
                        last_applied_base_version=None,
                        partner_confirmed_version=max_confirmed_ver,
                        last_synced_at=st.last_synced_at if st else None,
                        last_error_code=st.last_error_code if st else None,
                        last_error_message=st.last_error_message if st else None,
                        updated_at=None,
                    )
                )

        return MenuItemPricingDetailDTO(
            id=item.id,
            internal_sku=item.internal_sku,
            canonical_name_ar=item.canonical_name_ar,
            canonical_name_en=item.canonical_name_en,
            description_ar=item.description_ar,
            description_en=item.description_en,
            category=item.category,
            category_id=item.category_id,
            image_url=meta_row.image_url if meta_row is not None else None,
            is_popular=bool(meta_row.is_popular) if meta_row is not None else False,
            modifiers=list(meta_row.modifiers_json or []) if meta_row is not None else [],
            base_price=item.base_price,
            currency=base_curr,
            is_active=item.is_active,
            is_available=item.is_available,
            catalog_version=item.catalog_version,
            partner_prices=partner_dtos,
            updated_at=item.updated_at,
        )

    async def update_base_pricing(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        menu_item_id: uuid.UUID,
        base_price: Optional[Decimal],
        currency: Optional[str],
        description_ar: Optional[str],
        description_en: Optional[str],
        category_id: Optional[uuid.UUID],
        image_url: Optional[str] = None,
        is_popular: Optional[bool] = None,
        modifiers: Optional[list[dict[str, Any]]] = None,
        reason: Optional[str],
        fields_set: set[str],
    ) -> MenuItemPricingDetailDTO:
        item = await self._get_item(db, tenant_id=tenant_id, menu_item_id=menu_item_id, for_update=True)
        before = {
            "base_price": str(item.base_price),
            "currency": (item.currency or "YER").strip().upper(),
            "category_id": str(item.category_id) if item.category_id else None,
            "catalog_version": item.catalog_version,
        }
        if "base_price" in fields_set and base_price is not None:
            item.base_price = normalize_price(base_price, "base_price")
        if "currency" in fields_set and currency is not None:
            item.currency = normalize_iso_currency(currency)
        if "description_ar" in fields_set:
            item.description_ar = description_ar.strip() if description_ar and description_ar.strip() else None
        if "description_en" in fields_set:
            item.description_en = description_en.strip() if description_en and description_en.strip() else None
        if "category_id" in fields_set:
            if category_id is not None:
                cat = (
                    await db.execute(
                        select(MenuCategory).where(
                            MenuCategory.tenant_id == tenant_id, MenuCategory.id == category_id
                        )
                    )
                ).scalar_one_or_none()
                if cat is None:
                    raise CatalogS5NotFoundError("Category not found.")
                item.category_id = cat.id
                item.category = cat.name_ar
            else:
                item.category_id = None
        if fields_set & {"image_url", "is_popular", "modifiers"}:
            meta = (
                await db.execute(
                    select(MenuItemDisplayMetadata)
                    .where(
                        MenuItemDisplayMetadata.tenant_id == tenant_id,
                        MenuItemDisplayMetadata.menu_item_id == item.id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if meta is None:
                meta = MenuItemDisplayMetadata(
                    tenant_id=tenant_id,
                    menu_item_id=item.id,
                    image_url=None,
                    is_popular=False,
                    modifiers_json=[],
                    updated_by_user_id=actor_user_id,
                )
                db.add(meta)
            if "image_url" in fields_set:
                meta.image_url = image_url.strip() if image_url and image_url.strip() else None
            if "is_popular" in fields_set and is_popular is not None:
                meta.is_popular = bool(is_popular)
            if "modifiers" in fields_set and modifiers is not None:
                meta.modifiers_json = list(modifiers)
            meta.updated_by_user_id = actor_user_id
            meta.updated_at = datetime.now(timezone.utc)
        item.catalog_version += 1
        await db.flush()
        after = {
            "base_price": str(item.base_price),
            "currency": (item.currency or "YER").strip().upper(),
            "category_id": str(item.category_id) if item.category_id else None,
            "catalog_version": item.catalog_version,
        }
        await self._audit(
            db,
            tenant_id=tenant_id,
            entity_type="MENU_ITEM",
            entity_id=item.id,
            action="BASE_PRICE_UPDATED",
            actor_user_id=actor_user_id,
            before=before,
            after=after,
            reason=reason,
        )
        # Transactional Outbox (S6): enqueue inside SAME DB transaction (respects locked overrides)
        await default_outbound_sync_service.enqueue_item_sync(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            item=item,
            operation="PRICE_UPDATE",
            entity_type="MENU_ITEM",
            respect_locked_overrides=True,
        )
        await db.refresh(item)
        return await self._build_pricing_detail(db, tenant_id=tenant_id, item=item)

    async def upsert_partner_price(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        menu_item_id: uuid.UUID,
        integration_id: uuid.UUID,
        override_price: Optional[Decimal],
        currency: Optional[str],
        is_override_locked: bool,
        is_available: bool,
        reason: Optional[str],
    ) -> MenuItemPricingDetailDTO:
        item = await self._get_item(db, tenant_id=tenant_id, menu_item_id=menu_item_id, for_update=True)
        integ = (
            await db.execute(
                select(Integration).where(
                    Integration.tenant_id == tenant_id, Integration.id == integration_id
                )
            )
        ).scalar_one_or_none()
        if integ is None:
            raise CatalogS5NotFoundError("Partner integration not found.")
        mapped_ids = await self._mapped_integration_ids(db, tenant_id=tenant_id, menu_item_id=item.id)
        is_mapped = integ.id in mapped_ids
        norm_ov = normalize_price(override_price, "override_price") if override_price is not None else None
        resolved_curr = normalize_iso_currency(currency) if currency else (item.currency or "YER").strip().upper()

        row = (
            await db.execute(
                select(MenuItemPartnerPrice)
                .where(
                    MenuItemPartnerPrice.tenant_id == tenant_id,
                    MenuItemPartnerPrice.menu_item_id == item.id,
                    MenuItemPartnerPrice.integration_id == integ.id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        before = (
            {
                "override_price": str(row.override_price) if row.override_price is not None else None,
                "currency": row.currency.strip().upper(),
                "is_override_locked": row.is_override_locked,
                "is_available": row.is_available,
            }
            if row is not None
            else {}
        )
        sync_st = "PENDING" if is_mapped else "UNMAPPED"
        item.catalog_version += 1
        if row is None:
            row = MenuItemPartnerPrice(
                tenant_id=tenant_id,
                menu_item_id=item.id,
                integration_id=integ.id,
                override_price=norm_ov,
                currency=resolved_curr,
                is_override_locked=is_override_locked,
                is_available=is_available,
                sync_status=sync_st,
                updated_by_user_id=actor_user_id,
            )
            db.add(row)
        else:
            row.override_price = norm_ov
            row.currency = resolved_curr
            row.is_override_locked = is_override_locked
            row.is_available = is_available
            row.sync_status = sync_st
            row.updated_by_user_id = actor_user_id
        await db.flush()
        await self._audit(
            db,
            tenant_id=tenant_id,
            entity_type="PARTNER_PRICE",
            entity_id=row.id,
            action="PARTNER_OVERRIDE_UPSERTED",
            actor_user_id=actor_user_id,
            before=before,
            after={
                "menu_item_id": str(item.id),
                "integration_id": str(integ.id),
                "override_price": str(norm_ov) if norm_ov is not None else None,
                "currency": resolved_curr,
                "is_override_locked": is_override_locked,
                "is_available": is_available,
                "sync_status": sync_st,
                "catalog_version": item.catalog_version,
            },
            reason=reason,
        )
        # Transactional Outbox (S6): enqueue strictly for this single target partner
        await default_outbound_sync_service.enqueue_item_sync(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            item=item,
            operation="PRICE_UPDATE",
            entity_type="PARTNER_PRICE",
            target_integration_ids=[integ.id],
            respect_locked_overrides=False,
        )
        return await self._build_pricing_detail(db, tenant_id=tenant_id, item=item)

    async def toggle_availability(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        menu_item_id: uuid.UUID,
        is_available: bool,
        reason: Optional[str],
    ) -> MenuItemPricingDetailDTO:
        """Operational out-of-stock toggle (`is_available` decoupled from archival `is_active`)."""
        item = await self._get_item(db, tenant_id=tenant_id, menu_item_id=menu_item_id, for_update=True)
        before = {"is_available": item.is_available, "is_active": item.is_active}
        item.is_available = is_available
        item.catalog_version += 1
        await db.flush()
        await self._audit(
            db,
            tenant_id=tenant_id,
            entity_type="AVAILABILITY",
            entity_id=item.id,
            action="ITEM_AVAILABILITY_ENABLED" if is_available else "ITEM_MARKED_OUT_OF_STOCK",
            actor_user_id=actor_user_id,
            before=before,
            after={"is_available": item.is_available, "is_active": item.is_active, "catalog_version": item.catalog_version},
            reason=reason,
        )
        # Transactional Outbox (S6): enqueue availability update in SAME DB transaction
        await default_outbound_sync_service.enqueue_item_sync(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            item=item,
            operation="AVAILABILITY_UPDATE",
            entity_type="AVAILABILITY",
            respect_locked_overrides=False,
        )
        await db.refresh(item)
        return await self._build_pricing_detail(db, tenant_id=tenant_id, item=item)

    async def apply_price_to_all(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        menu_item_id: uuid.UUID,
        integration_ids: list[uuid.UUID],
        force_override: bool,
        dry_run: bool,
        reason: Optional[str],
    ) -> BulkApplyPriceResponse:
        item = await self._get_item(db, tenant_id=tenant_id, menu_item_id=menu_item_id, for_update=not dry_run)
        unique_ids = list(dict.fromkeys(integration_ids))
        integrations = await self._list_tenant_integrations(db, tenant_id=tenant_id, integration_ids=unique_ids)
        if not integrations:
            raise CatalogS5NotFoundError("No matching partner integrations found.")
        mapped_ids = await self._mapped_integration_ids(db, tenant_id=tenant_id, menu_item_id=item.id)
        existing_map = {
            row.integration_id: row
            for row in (
                await db.execute(
                    select(MenuItemPartnerPrice).where(
                        MenuItemPartnerPrice.tenant_id == tenant_id,
                        MenuItemPartnerPrice.menu_item_id == item.id,
                        MenuItemPartnerPrice.integration_id.in_(unique_ids),
                    )
                )
            ).scalars().all()
        }
        base_curr = (item.currency or "YER").strip().upper()
        targets: list[BulkApplyPriceTargetPreview] = []
        applied = 0
        skipped_locked = 0
        skipped_unmapped = 0

        for integ, dp in integrations:
            ov = existing_map.get(integ.id)
            decision, proposed, msg_ar = compute_bulk_price_decision(
                base_price=item.base_price,
                currency=base_curr,
                is_mapped=integ.id in mapped_ids,
                existing_override_price=ov.override_price if ov else None,
                existing_is_locked=ov.is_override_locked if ov else False,
                force_override=force_override,
            )
            if decision == "SKIP_UNMAPPED":
                skipped_unmapped += 1
            elif decision == "SKIP_LOCKED_OVERRIDE":
                skipped_locked += 1
            else:
                applied += 1
                if not dry_run:
                    if ov is None:
                        db.add(
                            MenuItemPartnerPrice(
                                tenant_id=tenant_id,
                                menu_item_id=item.id,
                                integration_id=integ.id,
                                override_price=proposed,
                                currency=base_curr,
                                is_override_locked=False,
                                is_available=item.is_available,
                                sync_status="LOCAL_SAVED",
                                last_applied_base_version=item.catalog_version,
                                updated_by_user_id=actor_user_id,
                            )
                        )
                    else:
                        ov.override_price = proposed
                        ov.currency = base_curr
                        ov.is_override_locked = False
                        ov.sync_status = "LOCAL_SAVED"
                        ov.last_applied_base_version = item.catalog_version
                        ov.updated_by_user_id = actor_user_id

            targets.append(
                BulkApplyPriceTargetPreview(
                    integration_id=integ.id,
                    source_code=dp.code,
                    source_name=dp.name,
                    is_mapped=integ.id in mapped_ids,
                    current_price=ov.override_price if ov else None,
                    proposed_price=proposed,
                    currency=base_curr,
                    is_override_locked=ov.is_override_locked if ov else False,
                    decision=decision,  # type: ignore[arg-type]
                    message_ar=msg_ar,
                )
            )

        if not dry_run:
            applied_int_ids: list[uuid.UUID] = []
            unmapped_int_ids: list[uuid.UUID] = []
            for t in targets:
                if t.decision in ("APPLY_CREATE", "APPLY_UPDATE"):
                    applied_int_ids.append(t.integration_id)
                elif t.decision == "SKIP_UNMAPPED":
                    unmapped_int_ids.append(t.integration_id)
            if applied_int_ids:
                item.catalog_version += 1
            await db.flush()
            if applied_int_ids:
                await default_outbound_sync_service.enqueue_item_sync(
                    db,
                    tenant_id=tenant_id,
                    actor_user_id=actor_user_id,
                    item=item,
                    operation="PRICE_UPDATE",
                    entity_type="PARTNER_PRICE",
                    target_integration_ids=applied_int_ids,
                    respect_locked_overrides=False,
                )
            if unmapped_int_ids:
                await default_outbound_sync_service.enqueue_item_sync(
                    db,
                    tenant_id=tenant_id,
                    actor_user_id=actor_user_id,
                    item=item,
                    operation="PRICE_UPDATE",
                    entity_type="PARTNER_PRICE",
                    target_integration_ids=unmapped_int_ids,
                    respect_locked_overrides=False,
                )
            await self._audit(
                db,
                tenant_id=tenant_id,
                entity_type="BULK_PRICE_APPLY",
                entity_id=item.id,
                action="APPLY_TO_ALL_EXECUTED",
                actor_user_id=actor_user_id,
                force_override=force_override,
                reason=reason,
                before={"base_price": str(item.base_price), "currency": base_curr},
                after={
                    "applied_count": applied,
                    "skipped_locked_count": skipped_locked,
                    "skipped_unmapped_count": skipped_unmapped,
                    "force_override": force_override,
                    "targets": [
                        {
                            "integration_id": str(t.integration_id),
                            "decision": t.decision,
                            "current_price": str(t.current_price) if t.current_price is not None else None,
                            "proposed_price": str(t.proposed_price) if t.proposed_price is not None else None,
                        }
                        for t in targets
                    ],
                },
            )

        return BulkApplyPriceResponse(
            menu_item_id=item.id,
            base_price=item.base_price,
            currency=base_curr,
            force_override=force_override,
            applied_count=applied,
            skipped_locked_count=skipped_locked,
            skipped_unmapped_count=skipped_unmapped,
            dry_run=dry_run,
            targets=targets,
        )

    # --- Promotions (ZERO discount-bearer assumptions) ---
    async def _promo_to_dto(self, db: AsyncSession, *, tenant_id: uuid.UUID, p: Promotion) -> PromotionDTO:
        item_ids = list(
            (
                await db.execute(
                    select(PromotionItem.menu_item_id).where(
                        PromotionItem.tenant_id == tenant_id, PromotionItem.promotion_id == p.id
                    )
                )
            ).scalars().all()
        )
        int_ids = list(
            (
                await db.execute(
                    select(PromotionIntegration.integration_id).where(
                        PromotionIntegration.tenant_id == tenant_id,
                        PromotionIntegration.promotion_id == p.id,
                    )
                )
            ).scalars().all()
        )
        promo_states = (
            await db.execute(
                select(PartnerSyncState).where(
                    PartnerSyncState.tenant_id == tenant_id,
                    PartnerSyncState.entity_type == "PROMOTION",
                    PartnerSyncState.entity_id == p.id,
                )
            )
        ).scalars().all()
        if not promo_states:
            agg_status = "LOCAL_SAVED"
        else:
            st_set = {s.sync_status for s in promo_states}
            if int_ids and len(promo_states) >= len(int_ids) and st_set == {"SYNCED"}:
                agg_status = "SYNCED"
            elif "FAILED" in st_set:
                agg_status = "FAILED"
            elif "RETRYING" in st_set:
                agg_status = "RETRYING"
            elif "PROCESSING" in st_set:
                agg_status = "PROCESSING"
            elif "PENDING" in st_set:
                agg_status = "PENDING"
            else:
                agg_status = "LOCAL_SAVED"
        return PromotionDTO(
            id=p.id,
            title_ar=p.title_ar,
            title_en=p.title_en,
            description_ar=p.description_ar,
            discount_type=p.discount_type,  # type: ignore[arg-type]
            discount_value=p.discount_value,
            currency=p.currency.strip().upper() if p.currency else None,
            starts_at=p.starts_at,
            ends_at=p.ends_at,
            is_active=p.is_active,
            version=p.version,
            item_ids=item_ids,
            integration_ids=int_ids,
            sync_status=agg_status,  # type: ignore[arg-type]
            created_at=p.created_at,
            updated_at=p.updated_at,
        )

    async def list_promotions(self, db: AsyncSession, *, tenant_id: uuid.UUID) -> list[PromotionDTO]:
        rows = (
            await db.execute(
                select(Promotion)
                .where(Promotion.tenant_id == tenant_id)
                .order_by(Promotion.is_active.desc(), Promotion.starts_at.desc())
            )
        ).scalars().all()
        return [await self._promo_to_dto(db, tenant_id=tenant_id, p=r) for r in rows]

    def _validate_promo_rules(
        self,
        *,
        discount_type: str,
        discount_value: Decimal,
        currency: Optional[str],
        starts_at: datetime,
        ends_at: datetime,
    ) -> tuple[Decimal, Optional[str], datetime, datetime]:
        s_utc = _ensure_utc(starts_at)
        e_utc = _ensure_utc(ends_at)
        if e_utc <= s_utc:
            raise CatalogS5ValidationError("'ends_at' must be strictly after 'starts_at'.")
        val = normalize_price(discount_value, "discount_value")
        if val <= ZERO_MONEY:
            raise CatalogS5ValidationError("'discount_value' must be greater than 0.000.")
        if discount_type == "PERCENTAGE":
            if val > Decimal("100.000"):
                raise CatalogS5ValidationError("Percentage discount cannot exceed 100.000.")
            return val, normalize_iso_currency(currency) if currency else None, s_utc, e_utc
        if discount_type == "FIXED_AMOUNT":
            if not currency:
                raise CatalogS5ValidationError("'currency' is required for FIXED_AMOUNT promotions.")
            return val, normalize_iso_currency(currency), s_utc, e_utc
        raise CatalogS5ValidationError(f"Unsupported discount_type: '{discount_type}'.")

    async def _verify_promo_targets(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        item_ids: list[uuid.UUID],
        integration_ids: list[uuid.UUID],
    ) -> None:
        if item_ids:
            found_items = int(
                (
                    await db.execute(
                        select(func.count(MenuItem.id)).where(
                            MenuItem.tenant_id == tenant_id, MenuItem.id.in_(set(item_ids))
                        )
                    )
                ).scalar() or 0
            )
            if found_items != len(set(item_ids)):
                raise CatalogS5NotFoundError("One or more target menu items were not found.")
        if integration_ids:
            found_ints = int(
                (
                    await db.execute(
                        select(func.count(Integration.id)).where(
                            Integration.tenant_id == tenant_id, Integration.id.in_(set(integration_ids))
                        )
                    )
                ).scalar() or 0
            )
            if found_ints != len(set(integration_ids)):
                raise CatalogS5NotFoundError("One or more target integrations were not found.")

    async def create_promotion(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        title_ar: str,
        title_en: Optional[str],
        description_ar: Optional[str],
        discount_type: str,
        discount_value: Decimal,
        currency: Optional[str],
        starts_at: datetime,
        ends_at: datetime,
        is_active: bool,
        item_ids: list[uuid.UUID],
        integration_ids: list[uuid.UUID],
    ) -> PromotionDTO:
        val, curr, s_utc, e_utc = self._validate_promo_rules(
            discount_type=discount_type,
            discount_value=discount_value,
            currency=currency,
            starts_at=starts_at,
            ends_at=ends_at,
        )
        await self._verify_promo_targets(
            db, tenant_id=tenant_id, item_ids=item_ids, integration_ids=integration_ids
        )
        promo = Promotion(
            tenant_id=tenant_id,
            title_ar=title_ar.strip(),
            title_en=title_en.strip() if title_en and title_en.strip() else None,
            description_ar=description_ar.strip() if description_ar and description_ar.strip() else None,
            discount_type=discount_type,
            discount_value=val,
            currency=curr,
            starts_at=s_utc,
            ends_at=e_utc,
            is_active=is_active,
            version=1,
            created_by_user_id=actor_user_id,
        )
        db.add(promo)
        await db.flush()
        for iid in dict.fromkeys(item_ids):
            db.add(PromotionItem(tenant_id=tenant_id, promotion_id=promo.id, menu_item_id=iid))
        for int_id in dict.fromkeys(integration_ids):
            db.add(PromotionIntegration(tenant_id=tenant_id, promotion_id=promo.id, integration_id=int_id))
        await db.flush()
        await self._audit(
            db,
            tenant_id=tenant_id,
            entity_type="PROMOTION",
            entity_id=promo.id,
            action="PROMOTION_CREATED",
            actor_user_id=actor_user_id,
            before={},
            after={
                "title_ar": promo.title_ar,
                "discount_type": promo.discount_type,
                "discount_value": str(val),
                "currency": curr,
                "item_ids": [str(x) for x in set(item_ids)],
                "integration_ids": [str(x) for x in set(integration_ids)],
            },
        )
        # Transactional Outbox (S6): targeted integrations ONLY
        await default_outbound_sync_service.enqueue_promotion_sync(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            promo=promo,
            item_ids=list(dict.fromkeys(item_ids)),
            integration_ids=list(dict.fromkeys(integration_ids)),
            action="UPSERT" if promo.is_active else "EXPIRE",
        )
        await db.refresh(promo)
        return await self._promo_to_dto(db, tenant_id=tenant_id, p=promo)

    async def update_promotion(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        promotion_id: uuid.UUID,
        payload: dict[str, Any],
    ) -> PromotionDTO:
        promo = (
            await db.execute(
                select(Promotion)
                .where(Promotion.tenant_id == tenant_id, Promotion.id == promotion_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if promo is None:
            raise CatalogS5NotFoundError("Promotion not found.")
        before = {
            "title_ar": promo.title_ar,
            "discount_type": promo.discount_type,
            "discount_value": str(promo.discount_value),
            "is_active": promo.is_active,
            "version": promo.version,
        }
        d_type = payload.get("discount_type", promo.discount_type)
        d_val = payload.get("discount_value", promo.discount_value)
        curr = payload.get("currency", promo.currency)
        s_at = payload.get("starts_at", promo.starts_at)
        e_at = payload.get("ends_at", promo.ends_at)
        norm_val, norm_curr, s_utc, e_utc = self._validate_promo_rules(
            discount_type=d_type, discount_value=d_val, currency=curr, starts_at=s_at, ends_at=e_at
        )
        if "item_ids" in payload or "integration_ids" in payload:
            await self._verify_promo_targets(
                db,
                tenant_id=tenant_id,
                item_ids=payload.get("item_ids") or [],
                integration_ids=payload.get("integration_ids") or [],
            )
        if "title_ar" in payload and payload["title_ar"] is not None:
            promo.title_ar = str(payload["title_ar"]).strip()
        if "title_en" in payload:
            v = payload["title_en"]
            promo.title_en = str(v).strip() if v and str(v).strip() else None
        if "description_ar" in payload:
            v = payload["description_ar"]
            promo.description_ar = str(v).strip() if v and str(v).strip() else None
        promo.discount_type = d_type
        promo.discount_value = norm_val
        promo.currency = norm_curr
        promo.starts_at = s_utc
        promo.ends_at = e_utc
        if "is_active" in payload and payload["is_active"] is not None:
            promo.is_active = bool(payload["is_active"])
        promo.version += 1

        if "item_ids" in payload and payload["item_ids"] is not None:
            await db.execute(
                delete(PromotionItem).where(
                    PromotionItem.tenant_id == tenant_id, PromotionItem.promotion_id == promo.id
                )
            )
            for iid in dict.fromkeys(payload["item_ids"]):
                db.add(PromotionItem(tenant_id=tenant_id, promotion_id=promo.id, menu_item_id=iid))
        dropped_ints: list[uuid.UUID] = []
        if "integration_ids" in payload and payload["integration_ids"] is not None:
            previous_ints = (
                await db.execute(
                    select(PromotionIntegration.integration_id).where(
                        PromotionIntegration.tenant_id == tenant_id,
                        PromotionIntegration.promotion_id == promo.id,
                    )
                )
            ).scalars().all()
            dropped_ints = [i for i in previous_ints if i not in payload["integration_ids"]]
            await db.execute(
                delete(PromotionIntegration).where(
                    PromotionIntegration.tenant_id == tenant_id,
                    PromotionIntegration.promotion_id == promo.id,
                )
            )
            for int_id in dict.fromkeys(payload["integration_ids"]):
                db.add(
                    PromotionIntegration(
                        tenant_id=tenant_id, promotion_id=promo.id, integration_id=int_id
                    )
                )
        await db.flush()
        await self._audit(
            db,
            tenant_id=tenant_id,
            entity_type="PROMOTION",
            entity_id=promo.id,
            action="PROMOTION_UPDATED",
            actor_user_id=actor_user_id,
            before=before,
            after={
                "title_ar": promo.title_ar,
                "discount_type": promo.discount_type,
                "discount_value": str(promo.discount_value),
                "is_active": promo.is_active,
                "version": promo.version,
            },
        )
        eff_items = list(
            (
                await db.execute(
                    select(PromotionItem.menu_item_id).where(
                        PromotionItem.tenant_id == tenant_id, PromotionItem.promotion_id == promo.id
                    )
                )
            ).scalars().all()
        )
        eff_ints = list(
            (
                await db.execute(
                    select(PromotionIntegration.integration_id).where(
                        PromotionIntegration.tenant_id == tenant_id,
                        PromotionIntegration.promotion_id == promo.id,
                    )
                )
            ).scalars().all()
        )
        await default_outbound_sync_service.enqueue_promotion_sync(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            promo=promo,
            item_ids=eff_items,
            integration_ids=eff_ints,
            action="UPSERT" if promo.is_active else "EXPIRE",
        )
        # An app taken off the offer keeps selling at the offer price until it is told to stop.
        await default_outbound_sync_service.enqueue_promotion_sync(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            promo=promo,
            item_ids=eff_items,
            integration_ids=dropped_ints,
            action="EXPIRE",
        )
        await db.refresh(promo)
        return await self._promo_to_dto(db, tenant_id=tenant_id, p=promo)

    # --- Audit Trail ---
    async def list_audit_events(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        entity_id: Optional[uuid.UUID] = None,
        limit: int = 50,
    ) -> list[CatalogAuditEventDTO]:
        stmt = select(CatalogAuditEvent).where(CatalogAuditEvent.tenant_id == tenant_id)
        if entity_id is not None:
            stmt = stmt.where(CatalogAuditEvent.entity_id == entity_id)
        rows = (
            await db.execute(stmt.order_by(CatalogAuditEvent.occurred_at.desc()).limit(min(limit, 200)))
        ).scalars().all()
        return [CatalogAuditEventDTO.model_validate(r) for r in rows]


default_catalog_pricing_service = CatalogPricingService()
