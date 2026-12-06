import uuid
from datetime import datetime
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import Boolean, DateTime, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.ingestion_models import SourceConfig
    from backend.app.models.partner_api_credential import PartnerApiCredential
    from backend.app.models.partner_integration import Integration


class DeliveryPartner(Base):
    """
    Platform-level catalog of supported delivery partner platforms (Partner A, Partner B, Partner C).
    Defines the partner code and the corresponding adapter class name.
    """

    __tablename__ = "delivery_partners"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    code: Mapped[str] = mapped_column(
        String(50),
        unique=True,
        nullable=False,
        index=True,
    )
    adapter_name: Mapped[str] = mapped_column(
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

    # Relationships (passive_deletes=True to align with ON DELETE RESTRICT / quarantine — ERD §6.3)
    credentials: Mapped[List["PartnerApiCredential"]] = relationship(
        "PartnerApiCredential",
        back_populates="delivery_partner",
        passive_deletes=True,
    )
    integrations: Mapped[List["Integration"]] = relationship(
        "Integration",
        back_populates="source",
        passive_deletes=True,
    )
    source_config: Mapped[Optional["SourceConfig"]] = relationship(
        "SourceConfig",
        back_populates="source",
        uselist=False,
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"<DeliveryPartner(id={self.id}, code='{self.code}', name='{self.name}', is_active={self.is_active})>"

