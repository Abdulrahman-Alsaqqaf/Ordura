from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKeyConstraint, Numeric
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.database import Base


class SettlementAgreement(Base):
    __tablename__ = "settlement_agreements"
    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    integration_id: Mapped[UUID] = mapped_column(primary_key=True)
    editor_id: Mapped[UUID]
    rate: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    day: Mapped[int]
    enabled: Mapped[bool]
    version: Mapped[int]
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "integration_id"], ["integrations.tenant_id", "integrations.id"]),
        ForeignKeyConstraint(["tenant_id", "editor_id"], ["users.tenant_id", "users.id"]),
        CheckConstraint("rate >= 0 AND rate < 100 AND day BETWEEN 0 AND 31"),
        CheckConstraint("version > 0 AND period_start < period_end"),
    )
