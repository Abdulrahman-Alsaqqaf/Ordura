import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    DateTime,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.branch import Branch
    from backend.app.models.user import User


class UserBranchAssignment(Base):
    """
    Associates branch supervisors with their designated geographical branches.
    Enforces composite foreign keys (tenant_id, user_id) and (tenant_id, branch_id)
    to structurally forbid assigning a user to a branch belonging to another tenant.
    """

    __tablename__ = "user_branch_assignments"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )

    __table_args__ = (
        # Composite Foreign Key: ensures user belongs to tenant_id
        ForeignKeyConstraint(
            ["tenant_id", "user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_user_branch_user",
            ondelete="CASCADE",
        ),
        # Composite Foreign Key: ensures branch belongs to tenant_id
        ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_user_branch_branch",
            ondelete="CASCADE",
        ),
        UniqueConstraint("user_id", "branch_id", name="uq_user_branch_assignment"),
        Index("idx_user_branch_user", "user_id"),
        Index("idx_user_branch_branch", "branch_id"),
    )

    # Relationships
    user: Mapped["User"] = relationship(
        "User",
        back_populates="branch_assignments",
        foreign_keys=[tenant_id, user_id],
        overlaps="branch_assignments,user_assignments,branch",
    )
    branch: Mapped["Branch"] = relationship(
        "Branch",
        back_populates="user_assignments",
        foreign_keys=[tenant_id, branch_id],
        overlaps="branch_assignments,user_assignments,user",
    )

    def __repr__(self) -> str:
        return f"<UserBranchAssignment(tenant_id={self.tenant_id}, user_id={self.user_id}, branch_id={self.branch_id})>"
