"""
Restaurant Order Operations Lifecycle Models (`ADR-008`, `Migration 008`, Slice S2).

Decouples the restaurant's operational Cashier lifecycle cleanly from:
- `raw_events.derived_state` / `processing_jobs.state` (Worker & Webhook pipeline)
- `orders.status` (`Inbound` `SOURCE` canonical status contract)

Tables:
1. `order_operations_states`: current operational state, optimistic `version`, `accept_deadline_at`
   (SLA delay alert only — ZERO auto-rejection), timestamps, and mandatory reason for terminal
   rejection / post-accept exceptional cancellation.
2. `order_operation_events`: immutable append-only transition timeline with `idempotency_key`
   deduplication per `(tenant_id, order_id, idempotency_key)`.

Operational lifecycle ends strictly at `HANDED_TO_COURIER` (`DELIVERED` remains future reference
only on `Inbound` `orders.status`).
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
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
    from backend.app.models.order_models import Order
    from backend.app.models.tenant import Tenant


OPERATIONAL_STATUS_SQL_TUPLE = (
    "('PENDING_RESTAURANT', 'ACCEPTED', 'PREPARING', 'READY_FOR_PICKUP', "
    "'HANDED_TO_COURIER', 'REJECTED', 'CANCELLED_EXCEPTION')"
)


class OrderOperationsState(Base):
    """Current restaurant operational state for an order (`ADR-008`)."""

    __tablename__ = "order_operations_states"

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
    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    operational_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="PENDING_RESTAURANT",
        server_default=text("'PENDING_RESTAURANT'"),
    )
    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    accept_deadline_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    preparing_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    ready_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    handed_to_courier_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_exception_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    last_actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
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
        ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["orders.tenant_id", "orders.id"],
            name="fk_oos_order",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_oos_branch",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("tenant_id", "order_id", name="uq_oos_tenant_order"),
        CheckConstraint(
            f"operational_status IN {OPERATIONAL_STATUS_SQL_TUPLE}",
            name="ck_oos_status_values",
        ),
        CheckConstraint("version >= 1", name="ck_oos_version_pos"),
        CheckConstraint(
            "(operational_status NOT IN ('REJECTED', 'CANCELLED_EXCEPTION')) "
            "OR (reason IS NOT NULL AND btrim(reason) <> '')",
            name="ck_oos_reason_required_on_cancel_reject",
        ),
        Index(
            "idx_oos_queue_lookup",
            "tenant_id",
            "branch_id",
            "operational_status",
            "accept_deadline_at",
        ),
    )

    tenant: Mapped["Tenant"] = relationship("Tenant")
    order: Mapped["Order"] = relationship("Order", foreign_keys=[tenant_id, order_id], overlaps="tenant")
    branch: Mapped["Branch"] = relationship("Branch", foreign_keys=[tenant_id, branch_id], overlaps="tenant,order")

    def __repr__(self) -> str:
        return (
            f"<OrderOperationsState(order_id={self.order_id}, status='{self.operational_status}', "
            f"v={self.version})>"
        )


class OrderOperationEvent(Base):
    """Immutable append-only restaurant operational transition log (`ADR-008`)."""

    __tablename__ = "order_operation_events"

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
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    from_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    version_after: Mapped[int] = mapped_column(Integer, nullable=False)
    event_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["orders.tenant_id", "orders.id"],
            name="fk_ooe_order",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_ooe_branch",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            f"to_status IN {OPERATIONAL_STATUS_SQL_TUPLE}",
            name="ck_ooe_to_status_values",
        ),
        CheckConstraint(
            f"from_status IS NULL OR from_status IN {OPERATIONAL_STATUS_SQL_TUPLE}",
            name="ck_ooe_from_status_values",
        ),
        CheckConstraint("version_after >= 1", name="ck_ooe_version_after_pos"),
        CheckConstraint(
            "(to_status NOT IN ('REJECTED', 'CANCELLED_EXCEPTION')) "
            "OR (reason IS NOT NULL AND btrim(reason) <> '')",
            name="ck_ooe_reason_required_on_cancel_reject",
        ),
        Index(
            "uq_ooe_idempotency_key",
            "tenant_id",
            "order_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("idx_ooe_order_timeline", "tenant_id", "order_id", "occurred_at", "id"),
    )

    def __repr__(self) -> str:
        return (
            f"<OrderOperationEvent(order_id={self.order_id}, {self.from_status}->{self.to_status}, "
            f"v={self.version_after})>"
        )
