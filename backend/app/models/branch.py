import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.tenant import Tenant
    from backend.app.models.user_branch_assignment import UserBranchAssignment
    from backend.app.models.branch_partner_mapping import BranchPartnerMapping


class Branch(Base):
    """
    Represents an operational kitchen / physical restaurant branch.
    Enforces tenant scoping and composite constraints for cross-tenant protection.
    """

    __tablename__ = "branches"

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
    name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )
    code: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )
    city: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    district: Mapped[Optional[str]] = mapped_column(
        String(100),
        nullable=True,
    )
    latitude: Mapped[Optional[Decimal]] = mapped_column(
        Numeric(9, 6),
        nullable=True,
    )
    longitude: Mapped[Optional[Decimal]] = mapped_column(
        Numeric(9, 6),
        nullable=True,
    )
    phone: Mapped[Optional[str]] = mapped_column(
        String(30),
        nullable=True,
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
        UniqueConstraint("tenant_id", "code", name="uq_branches_tenant_code"),
        # Crucial composite unique constraint referenced by composite foreign keys
        UniqueConstraint("tenant_id", "id", name="uq_branches_tenant_id"),
        Index("idx_branches_tenant_lookup", "tenant_id", "is_active"),
    )

    # Relationships
    tenant: Mapped["Tenant"] = relationship(
        "Tenant",
        back_populates="branches",
    )
    user_assignments: Mapped[List["UserBranchAssignment"]] = relationship(
        "UserBranchAssignment",
        back_populates="branch",
        cascade="all, delete-orphan",
        overlaps="branch_assignments,user",
    )
    partner_mappings: Mapped[List["BranchPartnerMapping"]] = relationship(
        "BranchPartnerMapping",
        back_populates="branch",
        passive_deletes=True,
        overlaps="branch_partner_mappings,branch_mappings,integration,tenant",
    )

    def __repr__(self) -> str:
        return f"<Branch(id={self.id}, code='{self.code}', name='{self.name}', tenant_id={self.tenant_id})>"
