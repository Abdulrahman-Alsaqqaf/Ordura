"""
Settlements & Reconciliation Models (`Slice S4`, `Migration 009`).

Implements tenant/branch-scoped periodic partner settlements with ZERO floating point
(`Numeric(14, 3)` throughout), strict `ENABLE + FORCE RLS`, `Composite Foreign Keys`,
append-only `settlement_payments` & `settlement_audit_events`, and DB-enforced exclusion
of double-settled orders via `uq_settlement_orders_active_order`.

Accounting Guardrail:
- ZERO fabricated partner commission rates, ZERO assumed discount-bearer rules, ZERO
  bank account numbers or payment gateway secrets stored in these tables.
- Deterministic ledger invariants enforced by PostgreSQL CHECK constraints:
  * `due_amount = gross_sales_amount - partner_deductions_amount + manual_adjustment_amount`
  * `remaining_amount = due_amount - paid_amount`
  * `difference_amount = due_amount - gross_sales_amount`
  * `0 <= paid_amount <= due_amount`
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Optional
import uuid

from sqlalchemy import (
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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.branch import Branch
    from backend.app.models.delivery_partner import DeliveryPartner
    from backend.app.models.order_models import Order
    from backend.app.models.partner_integration import Integration
    from backend.app.models.tenant import Tenant


SETTLEMENT_PERIOD_TYPES_SQL = "('MONTHLY', 'BIWEEKLY_15D', 'CUSTOM')"
SETTLEMENT_STATUSES_SQL = "('DRAFT', 'APPROVED', 'PARTIALLY_PAID', 'SETTLED', 'CANCELLED')"
SETTLEMENT_EVENT_TYPES_SQL = (
    "('SETTLEMENT_CREATED', 'SETTLEMENT_APPROVED', 'PAYMENT_RECORDED', 'SETTLEMENT_CANCELLED')"
)


class Settlement(Base):
    """Periodic settlement ledger header per `(tenant, branch, integration, currency)`."""

    __tablename__ = "settlements"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("delivery_partners.id", ondelete="RESTRICT"), nullable=False
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False)
    period_type: Mapped[str] = mapped_column(String(24), nullable=False)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="DRAFT", server_default=text("'DRAFT'")
    )
    orders_count: Mapped[int] = mapped_column(Integer, nullable=False)
    gross_sales_amount: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    partner_deductions_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 3), nullable=False, default=Decimal("0.000"), server_default=text("0.000")
    )
    manual_adjustment_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 3), nullable=False, default=Decimal("0.000"), server_default=text("0.000")
    )
    due_amount: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    paid_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 3), nullable=False, default=Decimal("0.000"), server_default=text("0.000")
    )
    remaining_amount: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    difference_amount: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    approved_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    settled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_settlements_branch",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "source_id", "integration_id"],
            ["integrations.tenant_id", "integrations.source_id", "integrations.id"],
            name="fk_settlements_integration",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_settlements_tenant_id"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_settlements_currency_iso"),
        CheckConstraint(f"period_type IN {SETTLEMENT_PERIOD_TYPES_SQL}", name="ck_settlements_period_type"),
        CheckConstraint("period_end > period_start", name="ck_settlements_period_range"),
        CheckConstraint(f"status IN {SETTLEMENT_STATUSES_SQL}", name="ck_settlements_status"),
        CheckConstraint("orders_count > 0", name="ck_settlements_orders_count_pos"),
        CheckConstraint("gross_sales_amount >= 0", name="ck_settlements_gross_nonneg"),
        CheckConstraint("partner_deductions_amount >= 0", name="ck_settlements_deductions_nonneg"),
        CheckConstraint("due_amount >= 0", name="ck_settlements_due_nonneg"),
        CheckConstraint("paid_amount >= 0 AND paid_amount <= due_amount", name="ck_settlements_paid_bounds"),
        CheckConstraint(
            "due_amount = gross_sales_amount - partner_deductions_amount + manual_adjustment_amount",
            name="ck_settlements_due_equation",
        ),
        CheckConstraint(
            "remaining_amount = due_amount - paid_amount",
            name="ck_settlements_remaining_equation",
        ),
        CheckConstraint(
            "difference_amount = due_amount - gross_sales_amount",
            name="ck_settlements_diff_equation",
        ),
        CheckConstraint("version >= 1", name="ck_settlements_version_pos"),
        CheckConstraint(
            "(status <> 'CANCELLED') OR (cancel_reason IS NOT NULL AND btrim(cancel_reason) <> '')",
            name="ck_settlements_cancel_reason",
        ),
        CheckConstraint(
            "(status <> 'CANCELLED') OR (paid_amount = 0)",
            name="ck_settlements_cancel_unpaid_only",
        ),
        Index(
            "uq_settlements_idempotency_key",
            "tenant_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "idx_settlements_lookup",
            "tenant_id",
            "branch_id",
            "integration_id",
            text("period_start DESC"),
        ),
    )

    tenant: Mapped["Tenant"] = relationship("Tenant")
    branch: Mapped["Branch"] = relationship("Branch", foreign_keys=[tenant_id, branch_id], overlaps="tenant")
    source: Mapped["DeliveryPartner"] = relationship("DeliveryPartner")
    integration: Mapped["Integration"] = relationship(
        "Integration",
        foreign_keys=[tenant_id, source_id, integration_id],
        overlaps="branch,source,tenant",
    )


class SettlementOrder(Base):
    """Snapshot of an eligible order claimed by a settlement (`uq_settlement_orders_active_order`)."""

    __tablename__ = "settlement_orders"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    settlement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False)
    order_external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    order_total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    handed_to_courier_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "settlement_id"],
            ["settlements.tenant_id", "settlements.id"],
            name="fk_so_settlement",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["orders.tenant_id", "orders.id"],
            name="fk_so_order",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_so_branch",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("settlement_id", "order_id", name="uq_so_settlement_order"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_so_currency_iso"),
        CheckConstraint("order_total_amount >= 0", name="ck_so_amount_nonneg"),
        Index(
            "uq_settlement_orders_active_order",
            "tenant_id",
            "order_id",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
        Index("idx_so_settlement", "tenant_id", "settlement_id"),
    )


class SettlementPayment(Base):
    """Immutable append-only partial/full settlement payment record (NO bank secrets)."""

    __tablename__ = "settlement_payments"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    settlement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False)
    payment_reference: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    recorded_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "settlement_id"],
            ["settlements.tenant_id", "settlements.id"],
            name="fk_sp_settlement",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_sp_branch",
            ondelete="RESTRICT",
        ),
        CheckConstraint("amount > 0", name="ck_sp_amount_pos"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_sp_currency_iso"),
        Index(
            "uq_settlement_payments_idempotency",
            "tenant_id",
            "settlement_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("idx_sp_settlement", "tenant_id", "settlement_id", "paid_at"),
    )


class SettlementAuditEvent(Base):
    """Immutable append-only financial audit trail for every settlement mutation."""

    __tablename__ = "settlement_audit_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    settlement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 3), nullable=True)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    version_after: Mapped[int] = mapped_column(Integer, nullable=False)
    event_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "settlement_id"],
            ["settlements.tenant_id", "settlements.id"],
            name="fk_sae_settlement",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_sae_branch",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"event_type IN {SETTLEMENT_EVENT_TYPES_SQL}", name="ck_sae_event_type"),
        CheckConstraint(f"to_status IN {SETTLEMENT_STATUSES_SQL}", name="ck_sae_to_status"),
        CheckConstraint(
            f"from_status IS NULL OR from_status IN {SETTLEMENT_STATUSES_SQL}",
            name="ck_sae_from_status",
        ),
        CheckConstraint("version_after >= 1", name="ck_sae_version_after_pos"),
        Index("idx_sae_settlement_timeline", "tenant_id", "settlement_id", "occurred_at", "id"),
    )
