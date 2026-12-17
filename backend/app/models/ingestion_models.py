"""
Ingestion & Durable Job Pipeline Models (Single Write Owner: Ingestion Module).

Implements the 6 active MVP ingestion tables defined in:
- ORDURA Ingestion Pipeline v0.3.1.1
- ORDURA Backend Architecture & Project Structure v0.1.2 (§2.ب, §3.أ)
- ORDURA Database Design & ERD v0.1.6-draft (§5.2, §6, §7)
- ORDURA MVP Scope v0.1.1-draft (§6 & §6.1)

Tables:
1. source_status_mapping_versions (Append-Only, MP-4)
2. source_status_mapping_entries  (Append-Only, MP-3/MP-4)
3. source_configs                 (Source settings + active_mapping_version, F-01)
4. raw_events                     (Raw payload BYTEA + signature dedup IDM-5 + L4 derived state)
5. processing_jobs                (29 physical columns, PARSE_RAW & APPLY_EVENT + CanonicalEvent JSONB)
6. job_attempt_history            (11 physical columns, TC open INSERT + Write-Once close, IDM-6)
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.database import Base

if TYPE_CHECKING:
    from backend.app.models.delivery_partner import DeliveryPartner
    from backend.app.models.partner_integration import Integration
    from backend.app.models.tenant import Tenant
    from backend.app.models.user import User


CANONICAL_STATUS_SQL_TUPLE = (
    "('NEW', 'PENDING_CONFIRMATION', 'PREPARING', 'READY', "
    "'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')"
)


class SourceStatusMappingVersion(Base):
    """
    Immutable version header for source-to-canonical order status mappings (`MP-1..MP-4`).
    Protected by Append-Only triggers (`trg_append_only_immutable`, `trg_prevent_immutable_truncate`).
    """

    __tablename__ = "source_status_mapping_versions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("delivery_partners.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    mapping_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    published_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    notes: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )

    __table_args__ = (
        UniqueConstraint("source_id", "mapping_version", name="uq_ssm_versions_source_ver"),
        CheckConstraint("mapping_version >= 1", name="ck_ssm_versions_ver_pos"),
    )

    source: Mapped["DeliveryPartner"] = relationship("DeliveryPartner")
    published_by: Mapped[Optional["User"]] = relationship("User")
    entries: Mapped[List["SourceStatusMappingEntry"]] = relationship(
        "SourceStatusMappingEntry",
        back_populates="version",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return (
            f"<SourceStatusMappingVersion(id={self.id}, source_id={self.source_id}, "
            f"mapping_version={self.mapping_version})>"
        )


class SourceStatusMappingEntry(Base):
    """
    Immutable individual `source_status_raw -> canonical_status` mapping row within a published version.
    """

    __tablename__ = "source_status_mapping_entries"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    mapping_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    source_status_raw: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    canonical_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["source_id", "mapping_version"],
            [
                "source_status_mapping_versions.source_id",
                "source_status_mapping_versions.mapping_version",
            ],
            name="fk_ssm_entries_version",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "source_id",
            "mapping_version",
            "source_status_raw",
            name="uq_ssm_entries_raw_status",
        ),
        CheckConstraint("mapping_version >= 1", name="ck_ssm_entries_ver_pos"),
        CheckConstraint("btrim(source_status_raw) <> ''", name="ck_ssm_entries_raw_nonempty"),
        CheckConstraint(
            f"canonical_status IN {CANONICAL_STATUS_SQL_TUPLE}",
            name="ck_ssm_entries_canonical_status",
        ),
    )

    version: Mapped["SourceStatusMappingVersion"] = relationship(
        "SourceStatusMappingVersion",
        back_populates="entries",
        foreign_keys=[source_id, mapping_version],
    )

    def __repr__(self) -> str:
        return (
            f"<SourceStatusMappingEntry(source_id={self.source_id}, ver={self.mapping_version}, "
            f"raw='{self.source_status_raw}', canonical='{self.canonical_status}')>"
        )


class SourceConfig(Base):
    """
    Platform-level ingestion configuration per delivery partner source (`F-01`, `Pipeline §11.3`).
    Holds `active_mapping_version` pointer and clock-skew / freshness thresholds.
    """

    __tablename__ = "source_configs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("delivery_partners.id", ondelete="RESTRICT"),
        nullable=False,
    )
    active_mapping_version: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
    )
    freshness_mode: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )
    require_freshness_token: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    latest_snapshot_guaranteed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    declared_timezone: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
    )
    max_future_skew_seconds: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=300,
        server_default=text("300"),
    )
    max_past_placed_skew_seconds: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=300,
        server_default=text("300"),
    )
    late_arrival_warn_seconds: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=86400,
        server_default=text("86400"),
    )
    skew_monitor_window_size: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=50,
        server_default=text("50"),
    )
    skew_alert_upper_ms: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=600000,
        server_default=text("600000"),
    )
    skew_alert_lower_ms: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=-300000,
        server_default=text("-300000"),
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
        UniqueConstraint("source_id", name="uq_source_configs_source"),
        ForeignKeyConstraint(
            ["source_id", "active_mapping_version"],
            [
                "source_status_mapping_versions.source_id",
                "source_status_mapping_versions.mapping_version",
            ],
            name="fk_source_configs_active_version",
            match="SIMPLE",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "active_mapping_version IS NULL OR active_mapping_version >= 1",
            name="ck_source_configs_active_ver_pos",
        ),
        CheckConstraint(
            "freshness_mode IN ('VERSION', 'UPDATED_AT')",
            name="ck_source_configs_freshness_mode",
        ),
        CheckConstraint(
            "declared_timezone IS NULL OR btrim(declared_timezone) <> ''",
            name="ck_source_configs_tz_nonempty",
        ),
        CheckConstraint(
            "max_future_skew_seconds >= 0 "
            "AND max_past_placed_skew_seconds >= 0 "
            "AND late_arrival_warn_seconds >= 0 "
            "AND skew_monitor_window_size >= 1 "
            "AND skew_alert_upper_ms > 0 "
            "AND skew_alert_lower_ms < 0",
            name="ck_source_configs_skew_bounds",
        ),
    )

    source: Mapped["DeliveryPartner"] = relationship(
        "DeliveryPartner",
        back_populates="source_config",
    )

    def __repr__(self) -> str:
        return (
            f"<SourceConfig(id={self.id}, source_id={self.source_id}, "
            f"active_mapping_version={self.active_mapping_version}, mode='{self.freshness_mode}')>"
        )


class RawEvent(Base):
    """
    Durable raw webhook payload intake record (18 physical columns).
    Enforces `IDM-5` (`uq_raw_events_integration_sig`), `IN-2` immutability of `raw_payload`,
    and `L4` derived state & job counters.
    """

    __tablename__ = "raw_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("delivery_partners.id", ondelete="RESTRICT"),
        nullable=False,
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    raw_payload: Mapped[Optional[bytes]] = mapped_column(
        LargeBinary,
        nullable=True,
    )
    payload_sha256: Mapped[str] = mapped_column(
        CHAR(64),
        nullable=False,
    )
    payload_size_bytes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    filtered_headers: Mapped[Dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    signature_fingerprint: Mapped[str] = mapped_column(
        CHAR(64),
        nullable=False,
    )
    adapter_version: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True,
    )
    derived_state: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )
    final_reason: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
    )
    succeeded_jobs_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    rejected_jobs_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    cancelled_jobs_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    payload_purged_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "source_id", "integration_id"],
            ["integrations.tenant_id", "integrations.source_id", "integrations.id"],
            name="fk_raw_events_integration",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_raw_events_tenant_id"),
        UniqueConstraint(
            "integration_id",
            "signature_fingerprint",
            name="uq_raw_events_integration_sig",
        ),
        CheckConstraint(
            "payload_size_bytes >= 0 AND payload_size_bytes <= 262144",
            name="ck_raw_events_size",
        ),
        CheckConstraint(
            "payload_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_raw_events_payload_sha256_hex",
        ),
        CheckConstraint(
            "signature_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_raw_events_sig_fingerprint_hex",
        ),
        CheckConstraint(
            "jsonb_typeof(filtered_headers) = 'object'",
            name="ck_raw_events_headers_obj",
        ),
        CheckConstraint(
            "derived_state IN ('RECEIVED', 'PARSED', 'NEEDS_REVIEW', 'SETTLED', 'REJECTED')",
            name="ck_raw_events_derived_state",
        ),
        CheckConstraint(
            "(derived_state = 'REJECTED' AND final_reason IS NOT NULL AND btrim(final_reason) <> '') "
            "OR (derived_state <> 'REJECTED' AND final_reason IS NULL)",
            name="ck_raw_events_final_reason_coupling",
        ),
        CheckConstraint(
            "succeeded_jobs_count >= 0 AND rejected_jobs_count >= 0 AND cancelled_jobs_count >= 0",
            name="ck_raw_events_job_counts_nonneg",
        ),
        CheckConstraint(
            "(raw_payload IS NULL) = (payload_purged_at IS NOT NULL)",
            name="ck_raw_events_purge_sync",
        ),
        Index(
            "ix_raw_events_source_id",
            "source_id",
        ),
        Index(
            "idx_raw_events_purge_90d",
            "received_at",
            postgresql_where=text("raw_payload IS NOT NULL"),
        ),
    )

    tenant: Mapped["Tenant"] = relationship("Tenant")
    integration: Mapped["Integration"] = relationship(
        "Integration",
        foreign_keys=[tenant_id, source_id, integration_id],
        overlaps="tenant",
    )
    jobs: Mapped[List["ProcessingJob"]] = relationship(
        "ProcessingJob",
        back_populates="raw_event",
        passive_deletes=True,
        overlaps="integration,tenant",
    )

    def __repr__(self) -> str:
        return (
            f"<RawEvent(id={self.id}, tenant_id={self.tenant_id}, "
            f"integration_id={self.integration_id}, state='{self.derived_state}')>"
        )


class ProcessingJob(Base):
    """
    PostgreSQL-backed durable processing queue job (exact 29 physical columns:
    11 immutable + 14 operational + 4 traceability).

    Supports `PARSE_RAW` and `APPLY_EVENT` jobs, carrying `canonical_event` JSONB
    strictly on `APPLY_EVENT` jobs (`ck_jobs_canonical_event_presence`).
    `order_id` is stored as a traceability UUID WITHOUT a foreign key (`D17`).
    """

    __tablename__ = "processing_jobs"

    # 1. Immutable Identity & Linkage (8)
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("delivery_partners.id", ondelete="RESTRICT"),
        nullable=False,
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    raw_event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    job_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )
    event_ordinal: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
    )

    # 2. Operational Lifecycle & Lease Columns
    state: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
    )
    run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    attempt_no: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    failed_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    replay_generation: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    release_count: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    released_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    attempt_token: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    locked_by: Mapped[Optional[str]] = mapped_column(
        String(128),
        nullable=True,
    )
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # 3. Immutable Ordering & Canonical Event Payload (3)
    ordering_key: Mapped[Optional[str]] = mapped_column(
        String(300),
        nullable=True,
    )
    external_order_id: Mapped[Optional[str]] = mapped_column(
        String(128),
        nullable=True,
    )
    canonical_event: Mapped[Optional[Dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=True,
    )

    # 4. Traceability & Terminal Outcomes
    adapter_version: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True,
    )
    mapping_version_used: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
    )
    last_outcome: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
    )
    reason_code: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
    )
    # Plain traceability UUID (NO FK per D17 so ingestion retention never blocks Order Core)
    order_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    terminal_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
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
        ForeignKeyConstraint(
            ["tenant_id", "source_id", "integration_id"],
            ["integrations.tenant_id", "integrations.source_id", "integrations.id"],
            name="fk_jobs_integration",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "raw_event_id"],
            ["raw_events.tenant_id", "raw_events.id"],
            name="fk_jobs_raw_event",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_processing_jobs_tenant_id"),
        CheckConstraint(
            "job_type IN ('PARSE_RAW', 'APPLY_EVENT')",
            name="ck_jobs_job_type",
        ),
        CheckConstraint(
            "state IN ('QUEUED', 'RUNNING', 'WAITING_FOR_ORDER', 'SUCCEEDED', "
            "'REJECTED', 'NEEDS_REVIEW', 'CANCELLED')",
            name="ck_jobs_state",
        ),
        CheckConstraint(
            "(job_type = 'PARSE_RAW' AND event_ordinal IS NULL) "
            "OR (job_type = 'APPLY_EVENT' AND event_ordinal IS NOT NULL AND event_ordinal >= 0)",
            name="ck_jobs_event_ordinal_by_type",
        ),
        CheckConstraint(
            "(job_type = 'APPLY_EVENT' AND canonical_event IS NOT NULL "
            "AND jsonb_typeof(canonical_event) = 'object') "
            "OR (job_type = 'PARSE_RAW' AND canonical_event IS NULL)",
            name="ck_jobs_canonical_event_presence",
        ),
        CheckConstraint(
            "attempt_no >= 0 AND failed_attempts >= 0 AND failed_attempts <= 5 "
            "AND replay_generation >= 0 AND release_count IN (0, 1)",
            name="ck_jobs_counters_bounds",
        ),
        CheckConstraint(
            "(release_count = 0 AND released_at IS NULL) "
            "OR (release_count = 1 AND released_at IS NOT NULL)",
            name="ck_jobs_released_at_coupling",
        ),
        CheckConstraint(
            "(state = 'RUNNING' AND attempt_token IS NOT NULL AND locked_by IS NOT NULL "
            "AND btrim(locked_by) <> '' AND lease_expires_at IS NOT NULL) "
            "OR (state <> 'RUNNING' AND attempt_token IS NULL AND locked_by IS NULL "
            "AND lease_expires_at IS NULL)",
            name="ck_jobs_running_lease_fields",
        ),
        CheckConstraint(
            "(state = 'WAITING_FOR_ORDER' AND job_type = 'APPLY_EVENT' "
            "AND expires_at IS NOT NULL AND ordering_key IS NOT NULL) "
            "OR (state <> 'WAITING_FOR_ORDER' AND expires_at IS NULL)",
            name="ck_jobs_waiting_fields",
        ),
        CheckConstraint(
            "(job_type = 'APPLY_EVENT' AND ordering_key IS NOT NULL AND btrim(ordering_key) <> '' "
            "AND external_order_id IS NOT NULL AND btrim(external_order_id) <> '') "
            "OR (job_type = 'PARSE_RAW' AND ordering_key IS NULL AND external_order_id IS NULL)",
            name="ck_jobs_apply_ordering_fields",
        ),
        CheckConstraint(
            "reason_code IS DISTINCT FROM 'MALFORMED_JSON' "
            "OR (job_type = 'PARSE_RAW' AND state = 'REJECTED')",
            name="ck_jobs_malformed_json_rejected",
        ),
        CheckConstraint(
            "last_outcome IS NULL OR last_outcome IN ("
            "'PARSE_SUCCEEDED', 'CREATED', 'UPDATED', 'DUPLICATE_IGNORED', "
            "'STATUS_APPLIED', 'STATUS_RECORDED_ONLY', 'ORDER_NOT_FOUND', "
            "'REJECTED_PARSE', 'REJECTED_INVALID', 'REJECTED_CONFLICT', "
            "'NEEDS_REVIEW', 'TRANSIENT_ERROR', 'MANUALLY_CANCELLED')",
            name="ck_jobs_last_outcome_values",
        ),
        CheckConstraint(
            "(state IN ('SUCCEEDED', 'REJECTED', 'CANCELLED') AND terminal_at IS NOT NULL) "
            "OR (state NOT IN ('SUCCEEDED', 'REJECTED', 'CANCELLED') AND terminal_at IS NULL)",
            name="ck_jobs_terminal_at_coupling",
        ),
        CheckConstraint(
            "mapping_version_used IS NULL OR mapping_version_used >= 1",
            name="ck_jobs_mapping_ver_pos",
        ),
        # Partial unique constraints (IDM-4)
        Index(
            "uq_jobs_single_parse_raw",
            "raw_event_id",
            unique=True,
            postgresql_where=text("job_type = 'PARSE_RAW'"),
        ),
        Index(
            "uq_jobs_apply_event_ordinal",
            "raw_event_id",
            "event_ordinal",
            unique=True,
            postgresql_where=text("job_type = 'APPLY_EVENT'"),
        ),
        # Queue & Maintenance performance indexes (ERD §7.2)
        Index(
            "idx_jobs_claim_ready",
            "run_at",
            "id",
            postgresql_where=text("state = 'QUEUED'"),
        ),
        Index(
            "idx_jobs_reaper_expired",
            "lease_expires_at",
            postgresql_where=text("state = 'RUNNING'"),
        ),
        Index(
            "idx_jobs_waiting_key",
            "tenant_id",
            "source_id",
            "integration_id",
            "external_order_id",
            "id",
            postgresql_where=text("state = 'WAITING_FOR_ORDER' AND release_count = 0"),
        ),
        Index(
            "idx_jobs_sweeper_timeout",
            "expires_at",
            postgresql_where=text("state = 'WAITING_FOR_ORDER'"),
        ),
        Index(
            "idx_jobs_purger_retention",
            "raw_event_id",
            "terminal_at",
            postgresql_where=text("state IN ('SUCCEEDED', 'REJECTED', 'CANCELLED')"),
        ),
    )

    raw_event: Mapped["RawEvent"] = relationship(
        "RawEvent",
        back_populates="jobs",
        foreign_keys=[tenant_id, raw_event_id],
        overlaps="integration,tenant",
    )
    attempts: Mapped[List["JobAttemptHistory"]] = relationship(
        "JobAttemptHistory",
        back_populates="job",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return (
            f"<ProcessingJob(id={self.id}, type='{self.job_type}', state='{self.state}', "
            f"tenant_id={self.tenant_id}, attempt_no={self.attempt_no})>"
        )


class JobAttemptHistory(Base):
    """
    Execution attempt trail for `processing_jobs` (exact 11 physical columns).
    Inserted open in `TC` (`ordura_worker_queue`) and closed once (`Write-Once UPDATE`)
    under parent-job and lease fencing guards (`IDM-6`).
    """

    __tablename__ = "job_attempt_history"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    attempt_no: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    attempt_token: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    worker_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
    finished_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    outcome: Mapped[Optional[str]] = mapped_column(
        String(32),
        nullable=True,
    )
    error_code: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
    )
    mapping_version_used: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "job_id"],
            ["processing_jobs.tenant_id", "processing_jobs.id"],
            name="fk_attempts_job",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("job_id", "attempt_no", name="uq_attempts_job_attempt_no"),
        CheckConstraint("attempt_no >= 1", name="ck_attempts_no_pos"),
        CheckConstraint("btrim(worker_id) <> ''", name="ck_attempts_worker_nonempty"),
        CheckConstraint(
            "outcome IS NULL OR outcome IN ("
            "'SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'WAITING', "
            "'TRANSIENT_ERROR', 'LEASE_EXPIRED', 'LEASE_LOST')",
            name="ck_attempts_outcome_values",
        ),
        CheckConstraint(
            "(outcome IS NULL AND finished_at IS NULL) "
            "OR (outcome IS NOT NULL AND finished_at IS NOT NULL AND finished_at >= started_at)",
            name="ck_attempts_finish_coupling",
        ),
        CheckConstraint(
            "mapping_version_used IS NULL OR mapping_version_used >= 1",
            name="ck_attempts_mapping_ver_pos",
        ),
        Index(
            "uq_attempts_single_succeeded",
            "job_id",
            unique=True,
            postgresql_where=text("outcome = 'SUCCEEDED'"),
        ),
    )

    job: Mapped["ProcessingJob"] = relationship(
        "ProcessingJob",
        back_populates="attempts",
        foreign_keys=[tenant_id, job_id],
    )

    def __repr__(self) -> str:
        return (
            f"<JobAttemptHistory(id={self.id}, job_id={self.job_id}, "
            f"attempt_no={self.attempt_no}, outcome='{self.outcome}')>"
        )
