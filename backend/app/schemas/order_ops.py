"""Pydantic v2 schemas for Restaurant Order Operations (`ADR-008`, Slice S2)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field

from backend.app.schemas.order import MoneyDecimal, OptionalMoneyDecimal

OperationalOrderStatus = Literal[
    "PENDING_RESTAURANT",
    "ACCEPTED",
    "PREPARING",
    "READY_FOR_PICKUP",
    "HANDED_TO_COURIER",
    "REJECTED",
    "CANCELLED_EXCEPTION",
]
OrderOpsQueueStage = Literal["active", "finished"]


class OrderOperationEventDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID
    order_id: uuid.UUID
    branch_id: uuid.UUID
    from_status: Optional[OperationalOrderStatus] = None
    to_status: OperationalOrderStatus
    actor_user_id: Optional[uuid.UUID] = None
    reason: Optional[str] = None
    version_after: int
    occurred_at: datetime


class OrderOperationsStateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: uuid.UUID
    external_order_id: str
    branch_id: uuid.UUID
    operational_status: OperationalOrderStatus
    version: int
    accept_deadline_at: datetime
    is_acceptance_overdue: bool
    overdue_seconds: int
    accepted_at: Optional[datetime] = None
    preparing_started_at: Optional[datetime] = None
    ready_at: Optional[datetime] = None
    handed_to_courier_at: Optional[datetime] = None
    rejected_at: Optional[datetime] = None
    cancelled_exception_at: Optional[datetime] = None
    reason: Optional[str] = None
    last_actor_user_id: Optional[uuid.UUID] = None
    updated_at: datetime


class OrderOpsQueueLineDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_name: str
    quantity: int


class OrderOpsQueueItemDTO(OrderOperationsStateDTO):
    """Queue row with what the cashier needs to decide: the app, the items, and the value."""

    source_code: str
    source_name: str
    placed_at: datetime
    currency: str
    total_amount: MoneyDecimal
    delivery_fee: OptionalMoneyDecimal = None
    cancelled_by_partner: bool = False
    lines: list[OrderOpsQueueLineDTO] = Field(default_factory=list)


class OrderOperationsDetailDTO(OrderOperationsStateDTO):
    events: list[OrderOperationEventDTO] = Field(default_factory=list)


class OrderTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: OperationalOrderStatus
    expected_version: int = Field(..., ge=1)
    reason: Optional[str] = Field(default=None, max_length=500)
    idempotency_key: Optional[str] = Field(default=None, min_length=1, max_length=128)


class OrderTransitionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: OrderOperationsStateDTO
    event: Optional[OrderOperationEventDTO] = None
    idempotent_replay: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
