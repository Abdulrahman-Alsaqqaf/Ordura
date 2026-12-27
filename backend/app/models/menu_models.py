"""
Canonical Menu Catalog & Partner Item Mapping Models (Pre-Phase 3 Gate — Slice 1, Migration 005).

Implements the tenant-owned canonical menu identity foundation approved in
`ORDURA_Decision_Freeze_Pre_Phase_3_v1.0.md §2`:
1. `menu_items`:
   - Tenant-owned canonical dish catalog (`Arabic-First`: `canonical_name_ar` required,
     `canonical_name_en` optional; `internal_sku` unique per tenant).
   - Exposes `UNIQUE (tenant_id, id)` (`uq_menu_items_tenant_id`) for tenant-scoped Composite FKs.
   - Deactivation is performed via `is_active = false` (NO `DELETE` grant for `ordura_app`).
2. `partner_menu_item_mappings`:
   - Conservative tenant/integration/store-scoped mapping to `menu_items`:
     * Primary key scope: `(tenant_id, integration_id, external_store_id, external_item_id)`
       when `external_item_id IS NOT NULL` (`match_method = 'EXTERNAL_ID'`).
     * Fallback key scope: `(tenant_id, integration_id, external_store_id, normalized_name_key)`
       ONLY when `external_item_id IS NULL` (`match_method = 'NORMALIZED_NAME'`).
   - Approved Option A uniqueness & deactivation semantics (NO `AND is_active = true` filter):
     * `Unlink`: `UPDATE ... SET is_active = false`.
     * `Re-map`: `UPDATE ... SET menu_item_id = <new_id>, is_active = true` in place on the
       existing row (creating a second row for the same scope key is blocked even if inactive).
     * `Reactivate`: `UPDATE ... SET is_active = true`.
     * Future `APPLY_EVENT` resolution queries MUST filter `partner_menu_item_mappings.is_active = true`.
     * `menu_items.is_active` controls catalog visibility/activity and does NOT by itself halt
       matching for historical/incoming items while the partner mapping remains active.
   - Non-empty constraints & normalization boundary:
     * Database `btrim(...) <> ''` checks enforce baseline ASCII non-emptiness matching
       Migrations 001–004; full normalization (Unicode NFC, non-ASCII whitespace, control chars,
       canonical name normalization) is enforced in the Application/Pydantic layer and future
       matching logic (NOT implemented in Slice 1).
   - Does NOT duplicate `source_id` (`source_id` is derived authoritatively from `integrations`).
   - Enforces tenant/integration/store consistency via:
     * `fk_pmim_integration`: `(tenant_id, integration_id) -> integrations(tenant_id, id)`
     * `fk_pmim_store_mapping`: `(integration_id, external_store_id) -> branch_partner_mappings(integration_id, external_store_id)`
       (paired with Migration 003's `fk_bpm_integration`, guaranteeing the store belongs to the same tenant)
     * `fk_pmim_menu_item`: `(tenant_id, menu_item_id) -> menu_items(tenant_id, id)`
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, List, Optional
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
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.branch_partner_mapping import BranchPartnerMapping
    from backend.app.models.partner_integration import Integration
    from backend.app.models.tenant import Tenant


PARTNER_ITEM_MATCH_METHODS_SQL_TUPLE = "('EXTERNAL_ID', 'NORMALIZED_NAME')"


class MenuItem(Base):
    """
    Tenant-owned canonical menu item (`menu_items`, 9 physical columns).

    - Sizes (e.g. Small / Large) are represented as distinct `menu_items` rows.
    - Modifiers / add-ons remain in `order_items.options` and are not auto-promoted.
    - `is_active` controls catalog activity/display and does NOT alone halt partner mapping
      resolution while `partner_menu_item_mappings.is_active = true`.
    - Protected by `ENABLE + FORCE ROW LEVEL SECURITY`; `ordura_app` has table-level `SELECT`
      plus column-level `INSERT`/`UPDATE` strictly on allowed business columns (NO `DELETE`,
      NO mutation of `id`, `tenant_id`, `created_at`, `updated_at`), and `ordura_worker_apply`
      has `SELECT` only.
    """

    __tablename__ = "menu_items"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    internal_sku: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    canonical_name_ar: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    canonical_name_en: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    category: Mapped[Optional[str]] = mapped_column(
        String(100),
        nullable=True,
    )
    description_ar: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    description_en: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    category_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    base_price: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
        server_default=text("0.000"),
    )
    currency: Mapped[str] = mapped_column(
        CHAR(3),
        nullable=False,
        server_default=text("'YER'"),
    )
    is_available: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )
    catalog_version: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("1"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )

    __table_args__ = (
        # Composite unique key referenced by `partner_menu_item_mappings` and `order_items`
        UniqueConstraint("tenant_id", "id", name="uq_menu_items_tenant_id"),
        # Tenant-scoped SKU uniqueness
        UniqueConstraint("tenant_id", "internal_sku", name="uq_menu_items_tenant_sku"),
        CheckConstraint("btrim(internal_sku) <> ''", name="ck_menu_items_sku_nonempty"),
        CheckConstraint(
            "btrim(canonical_name_ar) <> ''",
            name="ck_menu_items_name_ar_nonempty",
        ),
        CheckConstraint(
            "canonical_name_en IS NULL OR btrim(canonical_name_en) <> ''",
            name="ck_menu_items_name_en_nonempty",
        ),
        CheckConstraint(
            "category IS NULL OR btrim(category) <> ''",
            name="ck_menu_items_category_nonempty",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "category_id"],
            ["menu_categories.tenant_id", "menu_categories.id"],
            name="fk_menu_items_category",
            ondelete="RESTRICT",
        ),
        CheckConstraint("base_price >= 0", name="ck_menu_items_base_price_nonneg"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_menu_items_currency_iso"),
        CheckConstraint("catalog_version >= 1", name="ck_menu_items_version_pos"),
        # Catalog listing & active/available filtering per tenant
        Index("idx_menu_items_tenant_active", "tenant_id", "is_active"),
        Index("idx_menu_items_tenant_available", "tenant_id", "is_available"),
    )

    tenant: Mapped["Tenant"] = relationship("Tenant")
    partner_mappings: Mapped[List["PartnerMenuItemMapping"]] = relationship(
        "PartnerMenuItemMapping",
        back_populates="menu_item",
        passive_deletes=True,
        overlaps="tenant",
    )

    def __repr__(self) -> str:
        return (
            f"<MenuItem(id={self.id}, tenant_id={self.tenant_id}, "
            f"internal_sku='{self.internal_sku}', active={self.is_active})>"
        )


class PartnerMenuItemMapping(Base):
    """
    Conservative store-and-integration-scoped mapping from partner item identifiers
    (or deterministic normalized name fallback) to a tenant's canonical `MenuItem`
    (`partner_menu_item_mappings`, 11 physical columns).

    - Priority goes strictly to `external_item_id` within `(tenant_id, integration_id, external_store_id)`.
    - Only when `external_item_id IS NULL` is an exact deterministic `normalized_name_key`
      mapping permitted (zero fuzzy auto-matching).
    - Approved Option A lifecycle: uniqueness applies across ALL rows (without `is_active = true`).
      `Unlink` sets `is_active = false`; `Re-map` updates `menu_item_id` (and `is_active`) in place;
      `Reactivate` sets `is_active = true`; duplicate rows for the same scope key are prohibited.
    - Future `APPLY_EVENT` resolution queries MUST filter `partner_menu_item_mappings.is_active = true`.
    - `external_store_id` MUST reference a trusted `branch_partner_mappings` row via
      `fk_pmim_store_mapping` rather than trusting unverified payload values.
    - Column-level `ordura_app` `UPDATE` is strictly restricted to `(menu_item_id, is_active)`
      (immutable scope identity and system columns cannot be modified via `UPDATE`).
    """

    __tablename__ = "partner_menu_item_mappings"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    external_store_id: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )
    external_item_id: Mapped[Optional[str]] = mapped_column(
        String(128),
        nullable=True,
    )
    normalized_name_key: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    menu_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    match_method: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )

    __table_args__ = (
        # Composite FK: proves integration_id belongs to tenant_id
        ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_pmim_integration",
            ondelete="RESTRICT",
        ),
        # Composite FK: proves (integration_id, external_store_id) exists in trusted branch_partner_mappings
        # (paired with Migration 003's fk_bpm_integration, proving same-tenant store ownership)
        ForeignKeyConstraint(
            ["integration_id", "external_store_id"],
            [
                "branch_partner_mappings.integration_id",
                "branch_partner_mappings.external_store_id",
            ],
            name="fk_pmim_store_mapping",
            ondelete="RESTRICT",
        ),
        # Composite FK: proves menu_item_id belongs to tenant_id
        ForeignKeyConstraint(
            ["tenant_id", "menu_item_id"],
            ["menu_items.tenant_id", "menu_items.id"],
            name="fk_pmim_menu_item",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "btrim(external_store_id) <> ''",
            name="ck_pmim_ext_store_nonempty",
        ),
        CheckConstraint(
            f"match_method IN {PARTNER_ITEM_MATCH_METHODS_SQL_TUPLE}",
            name="ck_pmim_match_method_values",
        ),
        CheckConstraint(
            "(match_method = 'EXTERNAL_ID' "
            "AND external_item_id IS NOT NULL AND btrim(external_item_id) <> '' "
            "AND normalized_name_key IS NULL) "
            "OR (match_method = 'NORMALIZED_NAME' "
            "AND external_item_id IS NULL "
            "AND normalized_name_key IS NOT NULL AND btrim(normalized_name_key) <> '')",
            name="ck_pmim_match_key_coupling",
        ),
        # Partial Unique Index 1 (Option A — all rows, NO `is_active` filter):
        # exact external_item_id uniqueness & primary APPLY_EVENT lookup
        Index(
            "uq_pmim_scope_external_item_id",
            "tenant_id",
            "integration_id",
            "external_store_id",
            "external_item_id",
            unique=True,
            postgresql_where=text("external_item_id IS NOT NULL"),
        ),
        # Partial Unique Index 2 (Option A — all rows, NO `is_active` filter):
        # deterministic normalized_name_key fallback uniqueness & lookup
        Index(
            "uq_pmim_scope_normalized_name",
            "tenant_id",
            "integration_id",
            "external_store_id",
            "normalized_name_key",
            unique=True,
            postgresql_where=text("external_item_id IS NULL AND normalized_name_key IS NOT NULL"),
        ),
        # Supports fk_pmim_store_mapping (integration_id, external_store_id) lookups & RESTRICT checks
        Index(
            "idx_pmim_integration_store",
            "integration_id",
            "external_store_id",
        ),
        # Catalog reverse-lookup (mappings per menu_item) & RESTRICT FK maintenance
        Index("idx_pmim_tenant_menu_item", "tenant_id", "menu_item_id"),
    )

    tenant: Mapped["Tenant"] = relationship("Tenant")
    integration: Mapped["Integration"] = relationship(
        "Integration",
        foreign_keys=[tenant_id, integration_id],
        overlaps="partner_mappings,tenant",
    )
    store_mapping: Mapped["BranchPartnerMapping"] = relationship(
        "BranchPartnerMapping",
        foreign_keys=[integration_id, external_store_id],
        overlaps="integration",
    )
    menu_item: Mapped["MenuItem"] = relationship(
        "MenuItem",
        back_populates="partner_mappings",
        foreign_keys=[tenant_id, menu_item_id],
        overlaps="integration,tenant",
    )

    def __repr__(self) -> str:
        return (
            f"<PartnerMenuItemMapping(id={self.id}, tenant_id={self.tenant_id}, "
            f"integration_id={self.integration_id}, store='{self.external_store_id}', "
            f"method='{self.match_method}', menu_item_id={self.menu_item_id})>"
        )
