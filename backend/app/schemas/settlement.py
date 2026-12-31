"""Pydantic v2 schemas for Periodic Partner Settlements (`Slice S4`)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, Optional
import re
import uuid

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_serializer

SettlementPeriodType = Literal["MONTHLY", "BIWEEKLY_15D", "CUSTOM"]
SettlementStatus = Literal["DRAFT", "APPROVED", "PARTIALLY_PAID", "SETTLED", "CANCELLED"]
SettlementEventType = Literal[
    "SETTLEMENT_CREATED",
    "SETTLEMENT_APPROVED",
    "PAYMENT_RECORDED",
    "SETTLEMENT_CANCELLED",
]


# Markers written by the simulated operation and by automated checks. They stay in the database,
# where they document what the rows are, and never reach the interface or a printed statement.
_INTERNAL_NOTE = re.compile(
    r"TRAINING-.*|qa[0-9a-f]{12}|تدريب القلعة فقط، عمولة محاكاة 10%، دون تحويل أموال"
)


def _without_internal_note(text: Optional[str]) -> Optional[str]:
    return None if text is not None and _INTERNAL_NOTE.fullmatch(text.strip()) else text


ShownNote = Annotated[Optional[str], AfterValidator(_without_internal_note)]


def _fmt_dec3(val: Optional[Decimal]) -> Optional[str]:
    if val is None:
        return None
    return f"{val.quantize(Decimal('0.001'))}"


class EligibleOrderDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: uuid.UUID
    external_order_id: str
    branch_id: uuid.UUID
    integration_id: uuid.UUID
    currency: str
    total_amount: Decimal
    handed_to_courier_at: datetime

    @field_serializer("total_amount")
    def _ser_total(self, val: Decimal) -> str:
        return f"{val.quantize(Decimal('0.001'))}"


class EligibleOrdersPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_id: uuid.UUID
    integration_id: uuid.UUID
    currency: Optional[str] = None
    period_start: datetime
    period_end: datetime
    orders_count: int
    excluded_cancelled_count: int = 0
    gross_sales_amount: Decimal
    items: list[EligibleOrderDTO] = Field(default_factory=list)

    @field_serializer("gross_sales_amount")
    def _ser_gross(self, val: Decimal) -> str:
        return f"{val.quantize(Decimal('0.001'))}"


class SettlementSummaryDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID
    branch_id: uuid.UUID
    source_id: uuid.UUID
    integration_id: uuid.UUID
    currency: str
    period_type: SettlementPeriodType
    period_start: datetime
    period_end: datetime
    status: SettlementStatus
    orders_count: int
    gross_sales_amount: Decimal
    partner_deductions_amount: Decimal
    manual_adjustment_amount: Decimal
    due_amount: Decimal
    paid_amount: Decimal
    remaining_amount: Decimal
    difference_amount: Decimal
    notes: ShownNote = None
    version: int
    created_by_user_id: uuid.UUID
    approved_by_user_id: Optional[uuid.UUID] = None
    approved_at: Optional[datetime] = None
    settled_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    cancel_reason: ShownNote = None
    created_at: datetime
    updated_at: datetime

    @field_serializer(
        "gross_sales_amount",
        "partner_deductions_amount",
        "manual_adjustment_amount",
        "due_amount",
        "paid_amount",
        "remaining_amount",
        "difference_amount",
    )
    def _ser_money(self, val: Decimal) -> str:
        return f"{val.quantize(Decimal('0.001'))}"


class SettlementOrderDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID
    order_id: uuid.UUID
    order_external_id: str
    order_total_amount: Decimal
    currency: str
    handed_to_courier_at: datetime
    is_active: bool

    @field_serializer("order_total_amount")
    def _ser_amt(self, val: Decimal) -> str:
        return f"{val.quantize(Decimal('0.001'))}"


class SettlementPaymentDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID
    amount: Decimal
    currency: str
    payment_reference: ShownNote = None
    notes: ShownNote = None
    recorded_by_user_id: uuid.UUID
    paid_at: datetime
    created_at: datetime

    @field_serializer("amount")
    def _ser_amt(self, val: Decimal) -> str:
        return f"{val.quantize(Decimal('0.001'))}"


class SettlementAuditEventDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID
    event_type: SettlementEventType
    from_status: Optional[SettlementStatus] = None
    to_status: SettlementStatus
    amount: Optional[Decimal] = None
    actor_user_id: uuid.UUID
    reason: ShownNote = None
    version_after: int
    occurred_at: datetime

    @field_serializer("amount")
    def _ser_amt(self, val: Optional[Decimal]) -> Optional[str]:
        return _fmt_dec3(val)


class SettlementDetailDTO(SettlementSummaryDTO):
    orders: list[SettlementOrderDTO] = Field(default_factory=list)
    payments: list[SettlementPaymentDTO] = Field(default_factory=list)
    audit_events: list[SettlementAuditEventDTO] = Field(default_factory=list)


class CreateSettlementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_id: uuid.UUID
    integration_id: uuid.UUID
    period_type: SettlementPeriodType
    period_start: datetime
    period_end: datetime
    currency: Optional[str] = Field(default=None, min_length=3, max_length=3)
    partner_deductions_amount: Decimal = Field(default=Decimal("0.000"), ge=Decimal("0.000"))
    manual_adjustment_amount: Decimal = Field(default=Decimal("0.000"))
    notes: Optional[str] = Field(default=None, max_length=1000)
    idempotency_key: Optional[str] = Field(default=None, min_length=1, max_length=128)


class ApproveSettlementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(..., ge=1)
    notes: Optional[str] = Field(default=None, max_length=500)
    idempotency_key: Optional[str] = Field(default=None, min_length=1, max_length=128)


class RecordSettlementPaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(..., ge=1)
    amount: Decimal = Field(..., gt=Decimal("0.000"))
    payment_reference: Optional[str] = Field(default=None, max_length=128)
    notes: Optional[str] = Field(default=None, max_length=500)
    paid_at: Optional[datetime] = None
    idempotency_key: Optional[str] = Field(default=None, min_length=1, max_length=128)


class CancelSettlementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(..., ge=1)
    reason: str = Field(..., min_length=1, max_length=500)
    idempotency_key: Optional[str] = Field(default=None, min_length=1, max_length=128)


class SettlementMutationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    settlement: SettlementDetailDTO
    idempotent_replay: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
