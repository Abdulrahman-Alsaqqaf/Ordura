"""
Partner Integration Model (Single Write Owner: IAM & Partner Mapping).

Represents a tenant-level integration with an external delivery partner source (`delivery_partners`).
Separated strictly from `source_configs` (Backend Architecture v0.1.2 F-01 / Decision B-1).
Multiple integrations per `(tenant_id, source_id)` remain structurally allowed (OD-04 open).
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, List

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.branch_partner_mapping import BranchPartnerMapping
    from backend.app.models.delivery_partner import DeliveryPartner
    from backend.app.models.tenant import Tenant


class Integration(Base):
    """
    Tenant-scoped integration linking a restaurant organization (`tenant_id`)
    to an external delivery platform source (`source_id` -> `delivery_partners.id`).

    Exposes composite unique keys `(tenant_id, id)` and `(tenant_id, source_id, id)`
    so downstream tenant-scoped entities (`branch_partner_mappings`, `raw_events`,
    `processing_jobs`, `orders`) enforce cross-tenant and cross-source integrity in PostgreSQL.
    """

    __tablename__ = "integrations"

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
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("delivery_partners.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    clock_skew_suspected: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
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
        UniqueConstraint("tenant_id", "id", name="uq_integrations_tenant_id"),
        UniqueConstraint(
            "tenant_id",
            "source_id",
            "id",
            name="uq_integrations_tenant_source_id",
        ),
        Index(
            "idx_integrations_tenant_source",
            "tenant_id",
            "source_id",
            "is_active",
        ),
    )

    # Relationships (passive_deletes=True to align with ON DELETE RESTRICT)
    tenant: Mapped["Tenant"] = relationship(
        "Tenant",
        back_populates="integrations",
    )
    source: Mapped["DeliveryPartner"] = relationship(
        "DeliveryPartner",
        back_populates="integrations",
    )
    branch_mappings: Mapped[List["BranchPartnerMapping"]] = relationship(
        "BranchPartnerMapping",
        back_populates="integration",
        passive_deletes=True,
        overlaps="branch_partner_mappings,tenant",
    )

    def __repr__(self) -> str:
        return (
            f"<Integration(id={self.id}, tenant_id={self.tenant_id}, "
            f"source_id={self.source_id}, is_active={self.is_active})>"
        )
