"""
ORDURA Centralized Catalog Categories, Partner Pricing Overrides, Targeted Promotions
& Append-Only Catalog Audit Models (`ADR-007`, `Migration 010`, Slice S5).

Strict Scope Boundaries:
- Manages LOCAL desired state (`LOCAL_SAVED` | `UNMAPPED`) ONLY.
- Outbound `Outbox/Retry`, `Partner Capability Matrix`, and external dispatch belong to `S6`.
- NEVER stores or assumes who bears promotion/discount cost (deferred business decision).
- `base_price` and `override_price` use exact `NUMERIC(14, 3)` (`Decimal`, default `'YER'`).
- Every table enforces `ENABLE + FORCE RLS`, `Composite Foreign Keys` with `tenant_id`,
  and least-privilege `ordura_app` grants (ZERO worker mutation grants).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Optional
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.database import Base

PARTNER_PRICE_SYNC_STATUS_SQL = "('LOCAL_SAVED', 'UNMAPPED')"
PROMOTION_DISCOUNT_TYPE_SQL = "('PERCENTAGE', 'FIXED_AMOUNT')"
CATALOG_AUDIT_ENTITY_TYPE_SQL = (
    "('CATEGORY', 'MENU_ITEM', 'PARTNER_PRICE', 'BULK_PRICE_APPLY', 'AVAILABILITY', 'PROMOTION')"
)


class MenuCategory(Base):
    """Tenant-scoped structured menu category (`menu_categories`, backward-compatible with `menu_items.category`)."""

    __tablename__ = "menu_categories"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name_ar: Mapped[str] = mapped_column(String(100), nullable=False)
    name_en: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_menu_categories_tenant_id"),
        UniqueConstraint("tenant_id", "name_ar", name="uq_menu_categories_tenant_name_ar"),
        CheckConstraint("btrim(name_ar) <> ''", name="ck_menu_categories_name_ar_nonempty"),
        CheckConstraint(
            "name_en IS NULL OR btrim(name_en) <> ''",
            name="ck_menu_categories_name_en_nonempty",
        ),
        Index("idx_menu_categories_tenant_sort", "tenant_id", "is_active", "sort_order"),
    )


class MenuItemPartnerPrice(Base):
    """
    Optional Partner-level price & availability override (`Partner Override` — `ADR-007`).

    - `is_override_locked = true` protects a custom partner price from `Apply to All`
      unless `force_override = true` is explicitly passed.
    - `sync_status` is strictly `'LOCAL_SAVED'` or `'UNMAPPED'` in S5 (never `'SYNCED'`).
    """

    __tablename__ = "menu_item_partner_prices"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    menu_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    integration_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    override_price: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 3), nullable=True)
    currency: Mapped[str] = mapped_column(
        CHAR(3), nullable=False, default="YER", server_default=text("'YER'")
    )
    is_override_locked: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    is_available: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    sync_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="LOCAL_SAVED", server_default=text("'LOCAL_SAVED'")
    )
    last_applied_base_version: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    updated_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "menu_item_id"],
            ["menu_items.tenant_id", "menu_items.id"],
            name="fk_mipp_menu_item",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_mipp_integration",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "tenant_id", "menu_item_id", "integration_id", name="uq_mipp_tenant_item_integration"
        ),
        CheckConstraint(
            "override_price IS NULL OR override_price >= 0", name="ck_mipp_price_nonneg"
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_mipp_currency_iso"),
        CheckConstraint(
            f"sync_status IN {PARTNER_PRICE_SYNC_STATUS_SQL}", name="ck_mipp_sync_status"
        ),
        Index("idx_mipp_tenant_integration", "tenant_id", "integration_id"),
    )


class Promotion(Base):
    """
    Targeted promotional offer (`ADR-007`, Slice S5).
    Deliberately excludes any discount-bearer column (deferred commercial decision).
    """

    __tablename__ = "promotions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    title_ar: Mapped[str] = mapped_column(String(150), nullable=False)
    title_en: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    description_ar: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    discount_type: Mapped[str] = mapped_column(String(24), nullable=False)
    discount_value: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    currency: Mapped[Optional[str]] = mapped_column(CHAR(3), nullable=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_promotions_tenant_id"),
        CheckConstraint("btrim(title_ar) <> ''", name="ck_promotions_title_ar_nonempty"),
        CheckConstraint(
            f"discount_type IN {PROMOTION_DISCOUNT_TYPE_SQL}", name="ck_promotions_discount_type"
        ),
        CheckConstraint("discount_value > 0", name="ck_promotions_discount_pos"),
        CheckConstraint(
            "(discount_type <> 'PERCENTAGE') OR (discount_value <= 100.000)",
            name="ck_promotions_pct_max",
        ),
        CheckConstraint(
            "(discount_type <> 'FIXED_AMOUNT') OR (currency IS NOT NULL AND currency ~ '^[A-Z]{3}$')",
            name="ck_promotions_fixed_currency",
        ),
        CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'", name="ck_promotions_currency_iso"
        ),
        CheckConstraint("ends_at > starts_at", name="ck_promotions_window"),
        CheckConstraint("version >= 1", name="ck_promotions_version_pos"),
        Index("idx_promotions_tenant_window", "tenant_id", "is_active", "starts_at", "ends_at"),
    )


class PromotionItem(Base):
    """Links a promotion to targeted canonical `menu_items` within the same tenant."""

    __tablename__ = "promotion_items"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    promotion_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    menu_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "promotion_id"],
            ["promotions.tenant_id", "promotions.id"],
            name="fk_promo_items_promotion",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "menu_item_id"],
            ["menu_items.tenant_id", "menu_items.id"],
            name="fk_promo_items_menu_item",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "tenant_id", "promotion_id", "menu_item_id", name="uq_promo_items_pair"
        ),
    )


class PromotionIntegration(Base):
    """Links a promotion to targeted partner `integrations` within the same tenant."""

    __tablename__ = "promotion_integrations"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    promotion_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    integration_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "promotion_id"],
            ["promotions.tenant_id", "promotions.id"],
            name="fk_promo_ints_promotion",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_promo_ints_integration",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "tenant_id", "promotion_id", "integration_id", name="uq_promo_ints_pair"
        ),
    )


class CatalogAuditEvent(Base):
    """Immutable append-only catalog, price, override, availability, and promotion audit trail."""

    __tablename__ = "catalog_audit_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    force_override: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    before_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    after_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        CheckConstraint(
            f"entity_type IN {CATALOG_AUDIT_ENTITY_TYPE_SQL}", name="ck_cae_entity_type"
        ),
        CheckConstraint("btrim(action) <> ''", name="ck_cae_action_nonempty"),
        Index(
            "idx_cae_tenant_entity_time",
            "tenant_id",
            "entity_type",
            "entity_id",
            text("occurred_at DESC"),
        ),
        Index("idx_cae_tenant_recent", "tenant_id", text("occurred_at DESC")),
    )


class MenuItemDisplayMetadata(Base):
    """
    Central ORDURA-owned display metadata (`image_url`, `is_popular`, `modifiers_json`)
    as a 1-to-1 extension of `menu_items` (`Migration 013`).

    Keeping this in a dedicated extension table preserves Migration 005's exact 16-column
    `menu_items` layout and column-level grants while making ORDURA the Single Source of
    Truth for images, popularity flags, and modifiers across all partner channels.
    """

    __tablename__ = "menu_item_display_metadata"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), primary_key=True
    )
    menu_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    image_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    is_popular: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    modifiers_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    updated_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "menu_item_id"],
            ["menu_items.tenant_id", "menu_items.id"],
            name="fk_midm_menu_item",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "image_url IS NULL OR btrim(image_url) <> ''",
            name="ck_midm_image_url_nonempty",
        ),
        CheckConstraint(
            "jsonb_typeof(modifiers_json) = 'array'",
            name="ck_midm_modifiers_array",
        ),
    )
