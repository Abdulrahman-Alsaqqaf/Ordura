import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.delivery_partner import DeliveryPartner


class PartnerApiCredential(Base):
    """
    DEPRECATED / QUARANTINED legacy Phase 1 table (ERD v0.1.6-draft §3.1, §8.1, §9.3, §11.2;
    MVP Scope v0.1.1-draft §6.1; Decision B-1).

    Retained in Base.metadata ONLY so Alembic autogenerate never proposes dropping the table.
    Physically quarantined in PostgreSQL via Migration 002:
    - GRANT = NONE for PUBLIC and all runtime / definer roles
    - ENABLE + FORCE ROW LEVEL SECURITY with 0 policies (absolute Default-Deny)
    - Must NEVER be reused for Mock Partner A/B webhook authentication.
    """

    __tablename__ = "partner_api_credentials"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    delivery_partner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("delivery_partners.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    key_prefix: Mapped[str] = mapped_column(
        String(16),
        unique=True,
        nullable=False,
        index=True,
    )
    hashed_secret: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )
    pepper_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    is_revoked: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    rotated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint(
            "is_revoked = false OR revoked_at IS NOT NULL",
            name="ck_partner_credentials_revocation",
        ),
        Index("idx_partner_cred_lookup", "key_prefix", "is_active", "is_revoked"),
    )

    # Relationships
    delivery_partner: Mapped["DeliveryPartner"] = relationship(
        "DeliveryPartner",
        back_populates="credentials",
    )

    def __repr__(self) -> str:
        return f"<PartnerApiCredential(id={self.id}, prefix='{self.key_prefix}', partner_id={self.delivery_partner_id}, active={self.is_active})>"

