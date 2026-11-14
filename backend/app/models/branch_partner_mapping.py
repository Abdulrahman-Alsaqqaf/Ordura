import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.branch import Branch
    from backend.app.models.delivery_partner import DeliveryPartner
    from backend.app.models.tenant import Tenant


class BranchPartnerMapping(Base):
    """
    Maps an internal restaurant branch to an external store ID provided by a delivery partner.
    Enforces critical architectural rules:
    1. Composite foreign key ensuring branch belongs to tenant_id.
    2. Single active branch per restaurant per partner in MVP.
    3. Permanent prohibition of external_store_id reuse for the same delivery partner.
    """

    __tablename__ = "branch_partner_mappings"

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
    delivery_partner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("delivery_partners.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    external_store_id: Mapped[str] = mapped_column(
        String(150),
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
        # Composite Foreign Key: ensures branch belongs to tenant_id
        ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_branch_partner_branch",
            ondelete="RESTRICT",
        ),
        # Store ID Reusability Ban: an external_store_id can NEVER be reused for the same partner
        UniqueConstraint(
            "delivery_partner_id",
            "external_store_id",
            name="uq_branch_partner_external_store",
        ),
        # Prevents duplicate mapping for the same branch and partner
        UniqueConstraint(
            "branch_id",
            "delivery_partner_id",
            name="uq_branch_partner_branch_partner",
        ),
        # MVP Rule: Exactly ONE active branch mapping per restaurant per delivery partner
        Index(
            "uq_branch_partner_active_tenant",
            "tenant_id",
            "delivery_partner_id",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
        Index("idx_bpm_branch_lookup", "branch_id", "is_active"),
    )

    # Relationships
    tenant: Mapped["Tenant"] = relationship(
        "Tenant",
        back_populates="branch_partner_mappings",
        overlaps="partner_mappings,branch",
    )
    branch: Mapped["Branch"] = relationship(
        "Branch",
        back_populates="partner_mappings",
        foreign_keys=[tenant_id, branch_id],
        overlaps="branch_partner_mappings,partner_mappings,tenant",
    )
    delivery_partner: Mapped["DeliveryPartner"] = relationship(
        "DeliveryPartner",
        back_populates="branch_mappings",
    )

    def __repr__(self) -> str:
        return (
            f"<BranchPartnerMapping(id={self.id}, tenant_id={self.tenant_id}, "
            f"branch_id={self.branch_id}, partner_id={self.delivery_partner_id}, "
            f"store_id='{self.external_store_id}', active={self.is_active})>"
        )
