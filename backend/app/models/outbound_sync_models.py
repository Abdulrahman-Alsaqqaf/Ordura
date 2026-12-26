"""
ORDURA Slice S6 Outbound Catalog Synchronization Models (`Migration 012`, `ADR-007`).

Tables (all protected by `ENABLE + FORCE RLS` + `Composite Foreign Keys` with `tenant_id`):
1. `outbound_sync_events` — Transactional Outbox storing exact immutable outbound snapshots.
2. `partner_sync_states` — Per `(tenant_id, integration_id, entity_type, entity_id)` sync cursor
   tracking `local_version`, `partner_confirmed_version`, last success, last error, and status.
3. `partner_circuit_breakers` — Durable per `(tenant_id, integration_id)` Circuit Breaker state
   (`CLOSED` | `OPEN` | `HALF_OPEN`) shared across concurrent workers.
4. `partner_sync_reconciliation_runs` — Audit log of Reconciliation checks comparing local state
   vs partner state (ZERO secrets, ZERO discount-bearer assumptions).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.database import Base

OUTBOUND_SYNC_STATUS_SQL = (
    "('PENDING', 'PROCESSING', 'SYNCED', 'RETRYING', 'FAILED', 'UNMAPPED', 'SUPERSEDED')"
)
OUTBOUND_ENTITY_TYPE_SQL = (
    "('MENU_ITEM', 'PARTNER_PRICE', 'AVAILABILITY', 'PROMOTION', 'ORDER_STATUS')"
)
OUTBOUND_OPERATION_SQL = (
    "('ITEM_UPSERT', 'PRICE_UPDATE', 'AVAILABILITY_UPDATE', "
    "'PROMOTION_UPSERT', 'PROMOTION_EXPIRE', 'ORDER_STATUS_UPDATE')"
)
CIRCUIT_BREAKER_STATE_SQL = "('CLOSED', 'OPEN', 'HALF_OPEN')"
RECONCILE_STATUS_SQL = "('COMPLETED', 'PARTIAL', 'FAILED')"


class OutboundSyncEvent(Base):
    """Durable Transactional Outbox event persisted atomically with catalog/price/promo writes."""

    __tablename__ = "outbound_sync_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    branch_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    integration_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_code: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    operation: Mapped[str] = mapped_column(String(32), nullable=False)
    catalog_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    sync_status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'PENDING'")
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("5")
    )
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    locked_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_http_status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    last_error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    last_error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    partner_ack_outcome: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)
    synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    superseded_by_event_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_ose_branch",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_ose_integration",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "tenant_id", "integration_id", "idempotency_key", name="uq_ose_idempotency"
        ),
        CheckConstraint(f"entity_type IN {OUTBOUND_ENTITY_TYPE_SQL}", name="ck_ose_entity_type"),
        CheckConstraint(f"operation IN {OUTBOUND_OPERATION_SQL}", name="ck_ose_operation"),
        CheckConstraint(f"sync_status IN {OUTBOUND_SYNC_STATUS_SQL}", name="ck_ose_sync_status"),
        CheckConstraint("catalog_version >= 1", name="ck_ose_version_pos"),
        CheckConstraint("attempt_count >= 0", name="ck_ose_attempt_nonneg"),
        CheckConstraint("max_attempts >= 1", name="ck_ose_max_attempts_pos"),
        CheckConstraint("btrim(idempotency_key) <> ''", name="ck_ose_idem_nonempty"),
        CheckConstraint("btrim(correlation_id) <> ''", name="ck_ose_corr_nonempty"),
        Index(
            "idx_ose_claim_due",
            "sync_status",
            "next_attempt_at",
            "locked_until",
        ),
        Index(
            "idx_ose_entity_version",
            "tenant_id",
            "integration_id",
            "entity_type",
            "entity_id",
            text("catalog_version DESC"),
        ),
        Index("idx_ose_tenant_created", "tenant_id", text("created_at DESC")),
    )


class PartnerSyncState(Base):
    """Authoritative latest sync state & confirmed partner version per entity/integration."""

    __tablename__ = "partner_sync_states"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    sync_status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'PENDING'")
    )
    local_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    partner_confirmed_version: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    last_event_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_http_status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    last_error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    last_error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_pss_integration",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "tenant_id", "integration_id", "entity_type", "entity_id", name="uq_pss_entity_key"
        ),
        CheckConstraint(f"entity_type IN {OUTBOUND_ENTITY_TYPE_SQL}", name="ck_pss_entity_type"),
        CheckConstraint(f"sync_status IN {OUTBOUND_SYNC_STATUS_SQL}", name="ck_pss_sync_status"),
        CheckConstraint("local_version >= 1", name="ck_pss_local_ver_pos"),
        CheckConstraint(
            "partner_confirmed_version IS NULL OR partner_confirmed_version >= 1",
            name="ck_pss_confirmed_ver_pos",
        ),
        Index("idx_pss_tenant_integration", "tenant_id", "integration_id", "sync_status"),
    )


class PartnerCircuitBreaker(Base):
    """Durable per `(tenant_id, integration_id)` Circuit Breaker state shared across workers."""

    __tablename__ = "partner_circuit_breakers"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'CLOSED'")
    )
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    failure_threshold: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("3")
    )
    recovery_timeout_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("30")
    )
    opened_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    open_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    half_open_probe_in_flight: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    last_failure_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_success_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_pcb_integration",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("tenant_id", "integration_id", name="uq_pcb_tenant_integration"),
        CheckConstraint(f"state IN {CIRCUIT_BREAKER_STATE_SQL}", name="ck_pcb_state"),
        CheckConstraint("consecutive_failures >= 0", name="ck_pcb_failures_nonneg"),
        CheckConstraint("failure_threshold >= 1", name="ck_pcb_threshold_pos"),
        CheckConstraint("recovery_timeout_seconds >= 1", name="ck_pcb_recovery_pos"),
    )


class PartnerSyncReconciliationRun(Base):
    """Audit record comparing ORDURA local catalog/promo versions against partner reported state."""

    __tablename__ = "partner_sync_reconciliation_runs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    triggered_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    checked_items_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    drifted_items_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    checked_promotions_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    drifted_promotions_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    drifts: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_psrr_integration",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"status IN {RECONCILE_STATUS_SQL}", name="ck_psrr_status"),
        CheckConstraint("checked_items_count >= 0", name="ck_psrr_chk_items_nonneg"),
        CheckConstraint("drifted_items_count >= 0", name="ck_psrr_drf_items_nonneg"),
        CheckConstraint("checked_promotions_count >= 0", name="ck_psrr_chk_promos_nonneg"),
        CheckConstraint("drifted_promotions_count >= 0", name="ck_psrr_drf_promos_nonneg"),
        Index("idx_psrr_tenant_created", "tenant_id", text("created_at DESC")),
    )
