import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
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
    from backend.app.models.partner_integration import Integration
    from backend.app.models.tenant import Tenant


class BranchPartnerMapping(Base):
    """
    Maps an internal restaurant branch to an external store ID within a tenant Integration.

    Reflects the post-Migration 003 (Contract) schema (`ERD v0.1.6-draft §5.1, §11.2`):
    1. Composite FK `(tenant_id, branch_id) -> branches(tenant_id, id) ON DELETE RESTRICT`.
    2. Composite FK `(tenant_id, integration_id) -> integrations(tenant_id, id) ON DELETE RESTRICT`.
    3. Permanent Store ID reusability ban within the Integration:
       `uq_bpm_integration_store UNIQUE (integration_id, external_store_id)` + non-empty check.
    4. Explicitly leaves `OD-02` (no `UNIQUE(branch_id, integration_id)`) and `OD-03`
       (no global `UNIQUE(source_id, external_store_id)`) open without forced cardinality.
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
    integration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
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
        # Composite Foreign Key: ensures integration belongs to tenant_id
        ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_bpm_integration",
            ondelete="RESTRICT",
        ),
        # Store ID Reusability Ban within Integration (even if is_active = false)
        UniqueConstraint(
            "integration_id",
            "external_store_id",
            name="uq_bpm_integration_store",
        ),
        CheckConstraint(
            "btrim(external_store_id) <> ''",
            name="ck_bpm_ext_store_nonempty",
        ),
        Index("idx_bpm_branch_lookup", "branch_id", "is_active"),
        Index("idx_bpm_integration_lookup", "tenant_id", "integration_id", "is_active"),
    )

    # Relationships
    tenant: Mapped["Tenant"] = relationship(
        "Tenant",
        back_populates="branch_partner_mappings",
        overlaps="partner_mappings,branch,branch_mappings,integration",
    )
    branch: Mapped["Branch"] = relationship(
        "Branch",
        back_populates="partner_mappings",
        foreign_keys=[tenant_id, branch_id],
        overlaps="branch_partner_mappings,partner_mappings,branch_mappings,integration,tenant",
    )
    integration: Mapped["Integration"] = relationship(
        "Integration",
        back_populates="branch_mappings",
        foreign_keys=[tenant_id, integration_id],
        overlaps="branch_partner_mappings,partner_mappings,branch,tenant",
    )

    def __repr__(self) -> str:
        return (
            f"<BranchPartnerMapping(id={self.id}, tenant_id={self.tenant_id}, "
            f"branch_id={self.branch_id}, integration_id={self.integration_id}, "
            f"store_id='{self.external_store_id}', active={self.is_active})>"
        )
