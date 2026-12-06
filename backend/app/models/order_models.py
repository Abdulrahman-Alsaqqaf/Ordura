"""
Order Core & State Engine Models (Single Write Owner: Order Core).

Implements the 3 active MVP Order Core tables defined in:
- Canonical Order Model v1.1 + v1.2 amendments in Ingestion Pipeline v0.3.1.1 §16.1
- ORDURA Database Design & ERD v0.1.6-draft (§5.3, §6, §7)
- ORDURA MVP Scope v0.1.1-draft (§6 & §6.1) + Decisions B-2, B-3, D17

Tables:
1. orders               (Permanent canonical order record — NO customer_rating/review per B-2)
2. order_items          (Order line snapshot — menu_item_id plain nullable UUID without FK in MVP per B-3)
3. order_status_history (Append-Only status trail — raw_event_id & job_id plain UUIDs without FK per D17)

Note: `order_content_revisions` and `order_content_revision_items` are deferred outside MVP.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Dict, List, Optional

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
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.branch import Branch
    from backend.app.models.delivery_partner import DeliveryPartner
    from backend.app.models.partner_integration import Integration
    from backend.app.models.tenant import Tenant
    from backend.app.models.user import User


CANONICAL_STATUS_SQL_TUPLE = (
    "('NEW', 'PENDING_CONFIRMATION', 'PREPARING', 'READY', "
    "'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')"
)


class Order(Base):
    """
    Canonical order entity (29 physical columns, permanent retention `RT-3`).
    Enforces `IDM-1` (`uq_orders_canonical_key`) and `IDM-7` immutable columns via trigger.
    Protected by `T45`: worker roles have `GRANT = NONE` and write strictly through
    narrow `SECURITY DEFINER` gateway functions owned by `ordura_definer_order_core`.
    """

    __tablename__ = "orders"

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
    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("delivery_partners.id", ondelete="RESTRICT"),
        nullable=False,
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    external_order_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )
    placed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    source_version: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        nullable=True,
    )
    source_updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    source_status_raw: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    status_event_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    status_received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    status_origin: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )
    status_conflict: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    currency: Mapped[str] = mapped_column(
        CHAR(3),
        nullable=False,
    )
    total_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
    )
    subtotal_amount: Mapped[Optional[Decimal]] = mapped_column(
        Numeric(14, 3),
        nullable=True,
    )
    discount_total: Mapped[Optional[Decimal]] = mapped_column(
        Numeric(14, 3),
        nullable=True,
    )
    delivery_fee: Mapped[Optional[Decimal]] = mapped_column(
        Numeric(14, 3),
        nullable=True,
    )
    tax_total: Mapped[Optional[Decimal]] = mapped_column(
        Numeric(14, 3),
        nullable=True,
    )
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    cancel_reason_raw: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    content_hash: Mapped[str] = mapped_column(
        CHAR(64),
        nullable=False,
    )
    content_hash_version: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    has_quality_warning: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    source_extras: Mapped[Optional[Dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=True,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_orders_branch",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "source_id", "integration_id"],
            ["integrations.tenant_id", "integrations.source_id", "integrations.id"],
            name="fk_orders_integration",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_orders_tenant_id"),
        UniqueConstraint(
            "tenant_id",
            "source_id",
            "integration_id",
            "external_order_id",
            name="uq_orders_canonical_key",
        ),
        CheckConstraint("btrim(external_order_id) <> ''", name="ck_orders_ext_id_nonempty"),
        CheckConstraint(
            f"status IN {CANONICAL_STATUS_SQL_TUPLE}",
            name="ck_orders_status_values",
        ),
        CheckConstraint(
            "status_origin IN ('SOURCE', 'STAFF')",
            name="ck_orders_status_origin_values",
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_orders_currency_iso"),
        CheckConstraint(
            "num_nonnulls(source_version, source_updated_at) <= 1",
            name="ck_orders_freshness_exclusive",
        ),
        CheckConstraint(
            "source_version IS NULL OR source_version >= 1",
            name="ck_orders_source_version_pos",
        ),
        CheckConstraint(
            "total_amount >= 0 "
            "AND (subtotal_amount IS NULL OR subtotal_amount >= 0) "
            "AND (discount_total IS NULL OR discount_total >= 0) "
            "AND (delivery_fee IS NULL OR delivery_fee >= 0) "
            "AND (tax_total IS NULL OR tax_total >= 0)",
            name="ck_orders_amounts_nonneg",
        ),
        CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_orders_content_hash_hex",
        ),
        CheckConstraint(
            "content_hash_version >= 1",
            name="ck_orders_hash_version_pos",
        ),
        CheckConstraint(
            "source_extras IS NULL OR ("
            "jsonb_typeof(source_extras) = 'object' "
            "AND octet_length(source_extras::text) <= 16384)",
            name="ck_orders_extras_obj_size",
        ),
        # Direct Indexed Analytics Queries (ADR-005, ERD §7.2)
        Index(
            "idx_orders_tenant_branch_placed",
            "tenant_id",
            "branch_id",
            text("placed_at DESC"),
        ),
        Index(
            "idx_orders_tenant_source_status",
            "tenant_id",
            "source_id",
            "status",
            text("placed_at DESC"),
        ),
    )

    tenant: Mapped["Tenant"] = relationship("Tenant")
    branch: Mapped["Branch"] = relationship(
        "Branch",
        foreign_keys=[tenant_id, branch_id],
        overlaps="tenant",
    )
    source: Mapped["DeliveryPartner"] = relationship("DeliveryPartner")
    integration: Mapped["Integration"] = relationship(
        "Integration",
        foreign_keys=[tenant_id, source_id, integration_id],
        overlaps="branch,source,tenant",
    )
    items: Mapped[List["OrderItem"]] = relationship(
        "OrderItem",
        back_populates="order",
        passive_deletes=True,
    )
    status_history: Mapped[List["OrderStatusHistory"]] = relationship(
        "OrderStatusHistory",
        back_populates="order",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return (
            f"<Order(id={self.id}, tenant_id={self.tenant_id}, "
            f"external_order_id='{self.external_order_id}', status='{self.status}')>"
        )


class OrderItem(Base):
    """
    Canonical order line-item snapshot (12 physical columns, `IDM-3`, `B-3`).
    `menu_item_id` is retained as a plain nullable UUID without a foreign key in MVP
    because `menu_items` is deferred outside MVP (`MVP Scope v0.1.1-draft §6.1`).
    """

    __tablename__ = "order_items"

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
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    line_no: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    external_item_id: Mapped[Optional[str]] = mapped_column(
        String(128),
        nullable=True,
    )
    item_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    item_description: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    unit_price: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
    )
    quantity: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    line_total: Mapped[Decimal] = mapped_column(
        Numeric(14, 3),
        nullable=False,
    )
    options: Mapped[Optional[List[Any]]] = mapped_column(
        JSONB,
        nullable=True,
    )
    # Optional catalog link (plain nullable UUID in MVP; `menu_items` table deferred per B-3/MVP Scope §6.1)
    menu_item_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["orders.tenant_id", "orders.id"],
            name="fk_order_items_order",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("order_id", "line_no", name="uq_order_items_order_line"),
        CheckConstraint("line_no >= 1", name="ck_order_items_line_no_pos"),
        CheckConstraint("btrim(item_name) <> ''", name="ck_order_items_name_nonempty"),
        CheckConstraint(
            "external_item_id IS NULL OR btrim(external_item_id) <> ''",
            name="ck_order_items_ext_id_nonempty",
        ),
        CheckConstraint("quantity > 0", name="ck_order_items_quantity_pos"),
        CheckConstraint(
            "unit_price >= 0 AND line_total >= 0",
            name="ck_order_items_prices_nonneg",
        ),
        CheckConstraint(
            "options IS NULL OR jsonb_typeof(options) = 'array'",
            name="ck_order_items_options_array",
        ),
    )

    order: Mapped["Order"] = relationship(
        "Order",
        back_populates="items",
        foreign_keys=[tenant_id, order_id],
    )

    def __repr__(self) -> str:
        return (
            f"<OrderItem(id={self.id}, order_id={self.order_id}, "
            f"line_no={self.line_no}, item_name='{self.item_name}')>"
        )


class OrderStatusHistory(Base):
    """
    Append-Only canonical order status history (20 physical columns, `IDM-2`, `ADR-004`, `D17`).
    Preserves both `event_time` (source UTC) and `received_at` (server UTC).
    `raw_event_id` and `job_id` are traceability UUIDs WITHOUT foreign keys (`D17`).
    """

    __tablename__ = "order_status_history"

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
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    origin: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    previous_status: Mapped[Optional[str]] = mapped_column(
        String(32),
        nullable=True,
    )
    source_status_raw: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    mapping_version: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
    )
    external_event_id: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    dedup_key: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    dedup_key_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    event_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    clock_skew_ms: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    applied: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
    )
    transition_kind: Mapped[Optional[str]] = mapped_column(
        String(24),
        nullable=True,
    )
    ignored_reason: Mapped[Optional[str]] = mapped_column(
        String(40),
        nullable=True,
    )
    # Traceability UUIDs WITHOUT Foreign Keys (`D17`, `RT-3`, `RT-4`)
    raw_event_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    job_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["orders.tenant_id", "orders.id"],
            name="fk_osh_order",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "tenant_id",
            "order_id",
            "dedup_key",
            name="uq_osh_tenant_order_dedup",
        ),
        CheckConstraint("origin IN ('SOURCE', 'STAFF')", name="ck_osh_origin_values"),
        CheckConstraint(
            "(origin = 'STAFF') = (actor_user_id IS NOT NULL)",
            name="ck_osh_actor_origin",
        ),
        CheckConstraint(
            f"status IN {CANONICAL_STATUS_SQL_TUPLE}",
            name="ck_osh_status_values",
        ),
        CheckConstraint(
            f"previous_status IS NULL OR previous_status IN {CANONICAL_STATUS_SQL_TUPLE}",
            name="ck_osh_prev_status_values",
        ),
        CheckConstraint(
            "(origin = 'SOURCE' AND source_status_raw IS NOT NULL "
            "AND btrim(source_status_raw) <> '' "
            "AND mapping_version IS NOT NULL AND mapping_version >= 1) "
            "OR (origin = 'STAFF' AND source_status_raw IS NULL AND mapping_version IS NULL)",
            name="ck_osh_source_raw_mapping",
        ),
        CheckConstraint("btrim(dedup_key) <> ''", name="ck_osh_dedup_key_nonempty"),
        CheckConstraint(
            "dedup_key_type IN ('EXTERNAL_EVENT_ID', 'FALLBACK_FINGERPRINT')",
            name="ck_osh_dedup_key_type",
        ),
        CheckConstraint(
            "(dedup_key_type = 'EXTERNAL_EVENT_ID' AND external_event_id IS NOT NULL "
            "AND btrim(external_event_id) <> '' AND dedup_key = external_event_id) "
            "OR (dedup_key_type = 'FALLBACK_FINGERPRINT' AND external_event_id IS NULL)",
            name="ck_osh_ext_event_id_coupling",
        ),
        CheckConstraint(
            "transition_kind IS NULL OR transition_kind IN ('NORMAL', 'SKIPPED_STATES')",
            name="ck_osh_transition_kind_values",
        ),
        CheckConstraint(
            "ignored_reason IS NULL OR ignored_reason IN ("
            "'TIME_ANOMALY', 'SAME_STATUS', 'ALREADY_FINAL', "
            "'CROSS_ORIGIN_FINAL_CONFLICT', 'BACKWARD_TRANSITION', 'OUT_OF_ORDER_EVENT')",
            name="ck_osh_ignored_reason_values",
        ),
        CheckConstraint(
            "(applied = true AND transition_kind IS NOT NULL AND ignored_reason IS NULL) "
            "OR (applied = false AND transition_kind IS NULL AND ignored_reason IS NOT NULL)",
            name="ck_osh_applied_outcome_coupling",
        ),
        Index(
            "idx_osh_order_event_time",
            "tenant_id",
            "order_id",
            text("event_time ASC"),
            postgresql_where=text("applied = true"),
        ),
    )

    order: Mapped["Order"] = relationship(
        "Order",
        back_populates="status_history",
        foreign_keys=[tenant_id, order_id],
    )
    actor_user: Mapped[Optional["User"]] = relationship("User")

    def __repr__(self) -> str:
        return (
            f"<OrderStatusHistory(id={self.id}, order_id={self.order_id}, "
            f"status='{self.status}', applied={self.applied})>"
        )
