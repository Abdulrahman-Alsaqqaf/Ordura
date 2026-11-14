import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, Optional

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.tenant import Tenant


class SecurityAuditLog(Base):
    """
    Immutable audit log (Append-Only) recording sensitive security and governance operations:
    - Partner API key generation, rotation, and revocation
    - User role and permission modifications
    - Failed authentication attempts
    - Tenant isolation boundary violations
    """

    __tablename__ = "security_audit_logs"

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
    actor_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )
    actor_id: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    ip_address: Mapped[Optional[str]] = mapped_column(
        INET,
        nullable=True,
    )
    user_agent: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    resource_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    resource_id: Mapped[Optional[str]] = mapped_column(
        String(100),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )
    details: Mapped[Dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('SUCCESS', 'FAILURE', 'WARNING')",
            name="ck_audit_status",
        ),
        Index("idx_audit_tenant_created", "tenant_id", text("created_at DESC")),
        Index("idx_audit_actor_action", "actor_id", "action", text("created_at DESC")),
    )

    # Relationships
    tenant: Mapped[Optional["Tenant"]] = relationship(
        "Tenant",
    )

    def __repr__(self) -> str:
        return (
            f"<SecurityAuditLog(id={self.id}, action='{self.action}', "
            f"actor='{self.actor_id}', status='{self.status}', tenant_id={self.tenant_id})>"
        )

