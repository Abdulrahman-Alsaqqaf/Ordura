"""Pydantic v2 schemas for ORDURA S6 Outbound Catalog Synchronization (`/api/v1/catalog/sync/*`)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field

OutboundSyncStatus = Literal[
    "PENDING", "PROCESSING", "SYNCED", "RETRYING", "FAILED", "UNMAPPED", "SUPERSEDED"
]
OutboundEntityType = Literal[
    "MENU_ITEM", "PARTNER_PRICE", "AVAILABILITY", "PROMOTION", "ORDER_STATUS"
]
OutboundOperation = Literal[
    "ITEM_UPSERT",
    "PRICE_UPDATE",
    "AVAILABILITY_UPDATE",
    "PROMOTION_UPSERT",
    "PROMOTION_EXPIRE",
    "ORDER_STATUS_UPDATE",
]
CircuitBreakerState = Literal["CLOSED", "OPEN", "HALF_OPEN"]
ReconcileRunStatus = Literal["COMPLETED", "PARTIAL", "FAILED"]


class OutboundSyncEventDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID
    branch_id: Optional[uuid.UUID] = None
    integration_id: uuid.UUID
    source_code: str
    entity_type: OutboundEntityType
    entity_id: uuid.UUID
    operation: OutboundOperation
    catalog_version: int
    idempotency_key: str
    correlation_id: str
    sync_status: OutboundSyncStatus
    attempt_count: int
    max_attempts: int
    next_attempt_at: datetime
    last_http_status: Optional[int] = None
    last_error_code: Optional[str] = None
    last_error_message: Optional[str] = None
    partner_ack_outcome: Optional[str] = None
    synced_at: Optional[datetime] = None
    superseded_by_event_id: Optional[uuid.UUID] = None
    created_at: datetime
    updated_at: datetime


class PartnerSyncStateDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID
    integration_id: uuid.UUID
    source_code: str
    source_name: str
    entity_type: OutboundEntityType
    entity_id: uuid.UUID
    sync_status: OutboundSyncStatus
    local_version: int
    partner_confirmed_version: Optional[int] = None
    last_event_id: Optional[uuid.UUID] = None
    last_synced_at: Optional[datetime] = None
    last_error_at: Optional[datetime] = None
    last_http_status: Optional[int] = None
    last_error_code: Optional[str] = None
    last_error_message: Optional[str] = None
    updated_at: datetime


class PartnerCircuitBreakerDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID
    integration_id: uuid.UUID
    source_code: str
    source_name: str
    state: CircuitBreakerState
    consecutive_failures: int
    failure_threshold: int
    recovery_timeout_seconds: int
    opened_at: Optional[datetime] = None
    open_until: Optional[datetime] = None
    half_open_probe_in_flight: bool
    last_failure_at: Optional[datetime] = None
    last_success_at: Optional[datetime] = None
    last_error_code: Optional[str] = None
    updated_at: datetime


class ReconcileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    integration_id: Optional[uuid.UUID] = None


class ReconcileDriftEntryDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_type: OutboundEntityType
    entity_id: uuid.UUID
    local_version: int
    partner_version: Optional[int] = None
    issue: str


class ReconciliationRunDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID
    integration_id: uuid.UUID
    source_code: str
    source_name: str
    status: ReconcileRunStatus
    checked_items_count: int
    drifted_items_count: int
    checked_promotions_count: int
    drifted_promotions_count: int
    drifts: list[dict[str, Any]] = Field(default_factory=list)
    error_message: Optional[str] = None
    created_at: datetime


class ResyncItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    integration_ids: Optional[list[uuid.UUID]] = None


class RetryEventResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: OutboundSyncEventDTO


class ResyncItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    menu_item_id: uuid.UUID
    enqueued_count: int
    unmapped_count: int
    events: list[OutboundSyncEventDTO] = Field(default_factory=list)
