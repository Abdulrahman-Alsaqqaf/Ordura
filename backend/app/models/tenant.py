import uuid
from datetime import datetime
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import Boolean, DateTime, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.branch import Branch
    from backend.app.models.user import User
    from backend.app.models.branch_partner_mapping import BranchPartnerMapping
    from backend.app.models.partner_integration import Integration


class Tenant(Base):
    """
    Represents a restaurant brand / organization entity (Tenant).
    Serves as the root boundary for multi-tenant data isolation.
    """

    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )
    slug: Mapped[str] = mapped_column(
        String(100),
        unique=True,
        nullable=False,
        index=True,
    )
    commercial_registration: Mapped[Optional[str]] = mapped_column(
        String(50),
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

    # Relationships (passive_deletes=True to align with ON DELETE RESTRICT — ERD §6.3)
    branches: Mapped[List["Branch"]] = relationship(
        "Branch",
        back_populates="tenant",
        passive_deletes=True,
    )
    users: Mapped[List["User"]] = relationship(
        "User",
        back_populates="tenant",
        passive_deletes=True,
    )
    integrations: Mapped[List["Integration"]] = relationship(
        "Integration",
        back_populates="tenant",
        passive_deletes=True,
    )
    branch_partner_mappings: Mapped[List["BranchPartnerMapping"]] = relationship(
        "BranchPartnerMapping",
        back_populates="tenant",
        passive_deletes=True,
        overlaps="branch_mappings,integration,partner_mappings,branch",
    )

    def __repr__(self) -> str:
        return f"<Tenant(id={self.id}, name='{self.name}', slug='{self.slug}', is_active={self.is_active})>"

