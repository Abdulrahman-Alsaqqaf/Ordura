import uuid
from datetime import datetime
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.tenant import Tenant
    from backend.app.models.user_branch_assignment import UserBranchAssignment


class User(Base):
    """
    User entity supporting Platform Super Admins, Restaurant Admins, and Branch Supervisors.
    Enforces global email uniqueness (case-insensitive) and strict role-tenant association.
    """

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    tenant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    email: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    hashed_password: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    full_name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )
    phone: Mapped[Optional[str]] = mapped_column(
        String(30),
        nullable=True,
    )
    role: Mapped[str] = mapped_column(
        String(50),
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
        # Case-insensitive global unique email index
        Index("uq_users_lower_email", func.lower(email), unique=True),
        CheckConstraint(
            "role IN ('PLATFORM_SUPER_ADMIN', 'RESTAURANT_ADMIN', 'BRANCH_SUPERVISOR', 'CASHIER')",
            name="ck_users_role",
        ),
        CheckConstraint(
            "((role = 'PLATFORM_SUPER_ADMIN' AND tenant_id IS NULL) OR "
            "(role != 'PLATFORM_SUPER_ADMIN' AND tenant_id IS NOT NULL))",
            name="ck_users_tenant_role",
        ),
        # Crucial composite unique constraint referenced by user_branch_assignments
        UniqueConstraint("tenant_id", "id", name="uq_users_tenant_id"),
        Index("idx_users_tenant_role", "tenant_id", "role"),
    )

    # Relationships
    tenant: Mapped[Optional["Tenant"]] = relationship(
        "Tenant",
        back_populates="users",
    )
    branch_assignments: Mapped[List["UserBranchAssignment"]] = relationship(
        "UserBranchAssignment",
        back_populates="user",
        cascade="all, delete-orphan",
        overlaps="user_assignments,branch",
    )

    def __repr__(self) -> str:
        return f"<User(id={self.id}, email='{self.email}', role='{self.role}', tenant_id={self.tenant_id})>"
