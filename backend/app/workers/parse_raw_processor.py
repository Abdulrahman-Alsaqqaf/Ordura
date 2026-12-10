"""
ORDURA `PARSE_RAW` Processor (Phase 2 — Slice 4).

Executes pure partner payload parsing and atomic `TP` / `ADAPTER_DRIFT` / `TPr` / `IN-2`
persistence strictly under `ordura_worker_parse` (`parse_raw_session_factory`) with
single-tenant `SET LOCAL ordura.current_tenant_id = job.tenant_id` (`Fail-Closed`).

Architectural & Security Guardrails:
- ZERO access to `source_configs`, `source_status_mapping_*`, `integrations`, `branches`,
  or any of the 5 `Order Core` tables (`MP-1`, `T45`).
- NEVER resolves timezones or computes `content_hash v1`; preserves `SourceTimestampValue`
  verbatim inside stored `CanonicalEvent` JSONB for downstream `T2` resolution.
- NEVER executes `SET ROLE` or `SET LOCAL ROLE`.
- `IN-2` payload integrity failures (`raw_payload IS NULL`, byte-length mismatch, SHA-256
  mismatch, or linkage mismatch) commit `NEEDS_REVIEW / PAYLOAD_INTEGRITY_ERROR` directly
  without invoking any adapter, creating `APPLY_EVENT` jobs, or triggering `TF` retry (`S4-D3`).
- `ADAPTER_DRIFT` (`T32`) commits `NEEDS_REVIEW / ADAPTER_DRIFT` without inserting or
  mutating any `APPLY_EVENT` rows and without overwriting recorded `adapter_version`.
- `L3 CAS == 0 rows` or transient DB errors trigger full transaction `ROLLBACK` (`LK-2`).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
from typing import Any, Mapping, Optional, Sequence
import uuid

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.adapters.base import AdapterParseContext
from backend.app.adapters.registry import DEFAULT_ADAPTER_REGISTRY, AdapterRegistry
from backend.app.core.exceptions import (
    LeaseLostRollbackSignal,
    ParseError,
    TransientProcessingError,
)
from backend.app.core.rls import (
    WORKER_PARSE_ROLE_NAME,
    worker_rls_transaction,
)
from backend.app.schemas.common import JobState
from backend.app.schemas.ingestion import CanonicalEvent, build_ordering_key
from backend.app.workers.lifecycle import (
    ClaimedJob,
    DerivedRawEventState,
    cas_transition_running_job,
    classify_transient_db_reason,
    close_job_attempt,
    reconcile_raw_event_under_l4,
)

PAYLOAD_INTEGRITY_ERROR_CODE: str = "PAYLOAD_INTEGRITY_ERROR"
ADAPTER_DRIFT_ERROR_CODE: str = "ADAPTER_DRIFT"


# =============================================================================
# 1. Immutable Result & Internal Snapshot Models
# =============================================================================


@dataclass(frozen=True)
class ExistingApplyJobSnapshot:
    """Minimal snapshot of an existing `APPLY_EVENT` job used for `ADAPTER_DRIFT` detection."""

    job_id: uuid.UUID
    event_ordinal: int
    adapter_version: Optional[str]


@dataclass(frozen=True)
class _RawEventParseInput:
    """Read-only snapshot fetched before pure CPU adapter execution."""

    raw_event_id: uuid.UUID
    tenant_id: uuid.UUID
    source_id: uuid.UUID
    integration_id: uuid.UUID
    raw_payload: Optional[bytes]
    payload_sha256: str
    payload_size_bytes: int
    recorded_adapter_version: Optional[str]
    source_code: str
    adapter_name: str
    partner_active: bool


@dataclass(frozen=True)
class ParseRawResult:
    """Structured outcome of `execute_parse_raw()`."""

    job_id: uuid.UUID
    raw_event_id: uuid.UUID
    final_job_state: JobState
    reason_code: Optional[str]
    adapter_version: Optional[str]
    created_apply_job_ids: tuple[uuid.UUID, ...]
    events_parsed_count: int
    derived: DerivedRawEventState


# =============================================================================
# 2. Pure Verification Helpers (`IN-2` Integrity & `T32` ADAPTER_DRIFT)
# =============================================================================


def verify_raw_payload_integrity(
    *,
    raw_payload: Optional[bytes],
    expected_sha256: str,
    expected_size_bytes: int,
    expected_source_id: uuid.UUID,
    actual_source_id: uuid.UUID,
    expected_integration_id: uuid.UUID,
    actual_integration_id: uuid.UUID,
) -> Optional[str]:
    """
    Pure `IN-2` integrity verification helper (`S4-D3`).

    Returns `None` when the raw payload bytes match `payload_sha256`, `payload_size_bytes`,
    and parent job linkage; otherwise returns a concise diagnostic reason string.
    """
    if raw_payload is None:
        return "raw_payload is NULL while PARSE_RAW is non-terminal."
    payload_bytes = bytes(raw_payload)
    if len(payload_bytes) != int(expected_size_bytes):
        return (
            f"raw_payload byte length mismatch: actual={len(payload_bytes)}, "
            f"expected={int(expected_size_bytes)}."
        )
    actual_sha = hashlib.sha256(payload_bytes).hexdigest()
    expected_sha_norm = (expected_sha256 or "").strip().lower()
    if actual_sha != expected_sha_norm:
        return "raw_payload SHA-256 digest does not match recorded payload_sha256."
    if actual_source_id != expected_source_id:
        return "raw_events.source_id does not match PARSE_RAW job.source_id."
    if actual_integration_id != expected_integration_id:
        return "raw_events.integration_id does not match PARSE_RAW job.integration_id."
    return None


def detect_adapter_drift(
    existing_apply_jobs: Sequence[ExistingApplyJobSnapshot],
    *,
    expected_event_count: int,
    current_adapter_version: str,
    recorded_raw_adapter_version: Optional[str],
    recorded_job_adapter_version: Optional[str],
) -> Optional[str]:
    """
    Pure `ADAPTER_DRIFT` detector (`Ingestion Pipeline v0.3.1.1 §7`, `T32`).

    Returns a non-empty reason string when prior `APPLY_EVENT` jobs or recorded
    `adapter_version` values conflict with the current adapter output; returns `None`
    when there is no drift.
    """
    if (
        recorded_raw_adapter_version is not None
        and recorded_raw_adapter_version != current_adapter_version
    ):
        return (
            f"raw_events.adapter_version drift: recorded={recorded_raw_adapter_version!r}, "
            f"current={current_adapter_version!r}."
        )
    if (
        recorded_job_adapter_version is not None
        and recorded_job_adapter_version != current_adapter_version
    ):
        return (
            f"processing_jobs.adapter_version drift: recorded={recorded_job_adapter_version!r}, "
            f"current={current_adapter_version!r}."
        )
    if not existing_apply_jobs:
        return None

    if len(existing_apply_jobs) != expected_event_count:
        return (
            f"APPLY_EVENT count drift: existing={len(existing_apply_jobs)}, "
            f"parsed={expected_event_count}."
        )

    ordinals = sorted(int(row.event_ordinal) for row in existing_apply_jobs)
    if ordinals != list(range(expected_event_count)):
        return f"APPLY_EVENT ordinal sequence drift: existing={ordinals}."

    for row in existing_apply_jobs:
        if row.adapter_version is not None and row.adapter_version != current_adapter_version:
            return (
                f"Existing APPLY_EVENT {row.job_id} adapter_version drift: "
                f"recorded={row.adapter_version!r}, current={current_adapter_version!r}."
            )
    return None


def serialize_canonical_event_json(event: CanonicalEvent) -> str:
    """
    Serializes a `CanonicalEvent` to strict JSON text for `processing_jobs.canonical_event`.
    Preserves `SourceTimestampValue` verbatim (`raw_value`, `has_explicit_offset`) and
    unfreezes `source_extras` tuples back to JSON-compatible arrays.
    """
    payload = event.model_dump(mode="json")
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


# =============================================================================
# 3. SQL Statements (`ordura_worker_parse` — ZERO `source_configs` / `Order Core`)
# =============================================================================

_FETCH_RAW_EVENT_AND_PARTNER_SQL = text(
    """
    SELECT
        re.id,
        re.tenant_id,
        re.source_id,
        re.integration_id,
        re.raw_payload,
        re.payload_sha256,
        re.payload_size_bytes,
        re.adapter_version AS recorded_adapter_version,
        dp.code AS source_code,
        dp.adapter_name AS adapter_name,
        dp.is_active AS partner_active
    FROM public.raw_events re
    JOIN public.delivery_partners dp ON dp.id = re.source_id
    WHERE re.id = :raw_event_id
      AND re.tenant_id = :tenant_id
    """
)

_FETCH_EXISTING_APPLY_JOBS_SQL = text(
    """
    SELECT id, event_ordinal, adapter_version
    FROM public.processing_jobs
    WHERE tenant_id = :tenant_id
      AND raw_event_id = :raw_event_id
      AND job_type = 'APPLY_EVENT'
    ORDER BY event_ordinal ASC
    """
)

_INSERT_APPLY_EVENT_JOB_SQL = text(
    """
    INSERT INTO public.processing_jobs (
        tenant_id,
        source_id,
        integration_id,
        raw_event_id,
        job_type,
        event_ordinal,
        state,
        ordering_key,
        external_order_id,
        canonical_event,
        adapter_version
    ) VALUES (
        :tenant_id,
        :source_id,
        :integration_id,
        :raw_event_id,
        'APPLY_EVENT',
        :event_ordinal,
        'QUEUED',
        :ordering_key,
        :external_order_id,
        CAST(:canonical_event_json AS jsonb),
        :adapter_version
    )
    ON CONFLICT (raw_event_id, event_ordinal) WHERE job_type = 'APPLY_EVENT' DO NOTHING
    RETURNING id
    """
)


def _check_lease_not_lost(lease_lost_event: Optional[asyncio.Event], *, stage: str) -> None:
    if lease_lost_event is not None and lease_lost_event.is_set():
        raise LeaseLostRollbackSignal(
            f"Aborting PARSE_RAW before {stage}: heartbeat reported lease lost.",
            reason_code="LEASE_LOST",
        )


async def _fetch_parse_input_readonly(
    parse_raw_session_factory: async_sessionmaker[AsyncSession],
    *,
    job: ClaimedJob,
) -> Optional[_RawEventParseInput]:
    """
    Reads `raw_events` + `delivery_partners` in a short `READ ONLY` transaction under
    `ordura_worker_parse` (`SET LOCAL ordura.current_tenant_id = job.tenant_id`) and
    closes the connection BEFORE pure CPU adapter parsing runs.
    """
    try:
        async with parse_raw_session_factory() as session:
            async with worker_rls_transaction(
                session,
                expected_role=WORKER_PARSE_ROLE_NAME,
                tenant_id=job.tenant_id,
            ):
                await session.execute(text("SET TRANSACTION READ ONLY"))
                row = (
                    await session.execute(
                        _FETCH_RAW_EVENT_AND_PARTNER_SQL,
                        {
                            "raw_event_id": job.raw_event_id,
                            "tenant_id": job.tenant_id,
                        },
                    )
                ).mappings().first()
                if row is None:
                    return None
                return _RawEventParseInput(
                    raw_event_id=uuid.UUID(str(row["id"])),
                    tenant_id=uuid.UUID(str(row["tenant_id"])),
                    source_id=uuid.UUID(str(row["source_id"])),
                    integration_id=uuid.UUID(str(row["integration_id"])),
                    raw_payload=(
                        bytes(row["raw_payload"]) if row["raw_payload"] is not None else None
                    ),
                    payload_sha256=str(row["payload_sha256"]),
                    payload_size_bytes=int(row["payload_size_bytes"]),
                    recorded_adapter_version=row["recorded_adapter_version"],
                    source_code=str(row["source_code"]),
                    adapter_name=str(row["adapter_name"]),
                    partner_active=bool(row["partner_active"]),
                )
    except SQLAlchemyError as exc:
        raise TransientProcessingError(
            f"Transient DB error reading raw_event {job.raw_event_id}: {type(exc).__name__}",
            reason_code=classify_transient_db_reason(exc),
        ) from exc


async def _commit_parse_needs_review(
    parse_raw_session_factory: async_sessionmaker[AsyncSession],
    *,
    job: ClaimedJob,
    reason_code: str,
    lease_lost_event: Optional[asyncio.Event],
) -> ParseRawResult:
    """Commits `PARSE_RAW -> NEEDS_REVIEW` via `L3 CAS` + attempt close + `L4 derive`."""
    _check_lease_not_lost(lease_lost_event, stage=f"NEEDS_REVIEW({reason_code})")
    try:
        async with parse_raw_session_factory() as session:
            async with worker_rls_transaction(
                session,
                expected_role=WORKER_PARSE_ROLE_NAME,
                tenant_id=job.tenant_id,
                active_attempt_token=job.attempt_token,
            ):
                _check_lease_not_lost(lease_lost_event, stage=f"L3 CAS NEEDS_REVIEW({reason_code})")
                await cas_transition_running_job(
                    session,
                    job_id=job.job_id,
                    job_type="PARSE_RAW",
                    attempt_token=job.attempt_token,
                    new_state="NEEDS_REVIEW",
                    last_outcome="NEEDS_REVIEW",
                    reason_code=reason_code,
                    adapter_version=None,
                )
                await close_job_attempt(
                    session,
                    attempt_id=job.attempt_id,
                    job_id=job.job_id,
                    attempt_token=job.attempt_token,
                    outcome="NEEDS_REVIEW",
                    error_code=reason_code,
                )
                derived = await reconcile_raw_event_under_l4(
                    session,
                    raw_event_id=job.raw_event_id,
                    tenant_id=job.tenant_id,
                    adapter_version=None,
                )
                return ParseRawResult(
                    job_id=job.job_id,
                    raw_event_id=job.raw_event_id,
                    final_job_state="NEEDS_REVIEW",
                    reason_code=reason_code,
                    adapter_version=job.adapter_version,
                    created_apply_job_ids=(),
                    events_parsed_count=0,
                    derived=derived,
                )
    except LeaseLostRollbackSignal:
        raise
    except SQLAlchemyError as exc:
        raise TransientProcessingError(
            f"Transient DB error committing NEEDS_REVIEW({reason_code}) for job {job.job_id}: "
            f"{type(exc).__name__}",
            reason_code=classify_transient_db_reason(exc),
        ) from exc


async def _commit_tpr_rejected(
    parse_raw_session_factory: async_sessionmaker[AsyncSession],
    *,
    job: ClaimedJob,
    reason_code: str,
    adapter_version: Optional[str],
    lease_lost_event: Optional[asyncio.Event],
) -> ParseRawResult:
    """Commits `TPr`: `PARSE_RAW -> REJECTED` (`last_outcome = 'REJECTED_PARSE'`) + `L4`."""
    _check_lease_not_lost(lease_lost_event, stage=f"TPr({reason_code})")
    # Never overwrite an already-recorded adapter_version (`trg_raw_events_payload_guard` /
    # `trg_jobs_immutable_cols_guard` forbid changing non-null adapter_version).
    effective_ver = adapter_version if job.adapter_version is None else None
    try:
        async with parse_raw_session_factory() as session:
            async with worker_rls_transaction(
                session,
                expected_role=WORKER_PARSE_ROLE_NAME,
                tenant_id=job.tenant_id,
                active_attempt_token=job.attempt_token,
            ):
                _check_lease_not_lost(lease_lost_event, stage=f"L3 CAS TPr({reason_code})")
                await cas_transition_running_job(
                    session,
                    job_id=job.job_id,
                    job_type="PARSE_RAW",
                    attempt_token=job.attempt_token,
                    new_state="REJECTED",
                    last_outcome="REJECTED_PARSE",
                    reason_code=reason_code,
                    adapter_version=effective_ver,
                )
                await close_job_attempt(
                    session,
                    attempt_id=job.attempt_id,
                    job_id=job.job_id,
                    attempt_token=job.attempt_token,
                    outcome="REJECTED",
                    error_code=reason_code,
                )
                derived = await reconcile_raw_event_under_l4(
                    session,
                    raw_event_id=job.raw_event_id,
                    tenant_id=job.tenant_id,
                    adapter_version=effective_ver,
                )
                return ParseRawResult(
                    job_id=job.job_id,
                    raw_event_id=job.raw_event_id,
                    final_job_state="REJECTED",
                    reason_code=reason_code,
                    adapter_version=adapter_version or job.adapter_version,
                    created_apply_job_ids=(),
                    events_parsed_count=0,
                    derived=derived,
                )
    except LeaseLostRollbackSignal:
        raise
    except SQLAlchemyError as exc:
        raise TransientProcessingError(
            f"Transient DB error committing TPr({reason_code}) for job {job.job_id}: "
            f"{type(exc).__name__}",
            reason_code=classify_transient_db_reason(exc),
        ) from exc


async def execute_parse_raw(
    job: ClaimedJob,
    *,
    parse_raw_session_factory: async_sessionmaker[AsyncSession],
    adapter_registry: AdapterRegistry = DEFAULT_ADAPTER_REGISTRY,
    lease_lost_event: Optional[asyncio.Event] = None,
) -> ParseRawResult:
    """
    Executes the full `PARSE_RAW` stage for an already-claimed `PARSE_RAW` job:

    1. Short `READ ONLY` session (`ordura_worker_parse` + single-tenant `RLS`) fetches
       `raw_events` + `delivery_partners` (ZERO access to `source_configs` or `Order Core`).
    2. `IN-2` integrity verification (`S4-D3`): on NULL payload, byte-length mismatch,
       SHA-256 mismatch, or missing row -> commits `NEEDS_REVIEW / PAYLOAD_INTEGRITY_ERROR`
       without calling any adapter, inserting `APPLY_EVENT`, or triggering `TF` retry.
    3. Pure in-memory `Adapter.parse()` (outside any DB transaction, timezone-agnostic).
       Permanent `ParseError` (`PARSE_ERROR`, `MISSING_FIELD`, `UNSUPPORTED_EVENT`) -> `TPr`.
    4. Atomic `TP` transaction (`ordura_worker_parse` + `SET LOCAL tenant_id` + `active_attempt_token`):
       - Checks `ADAPTER_DRIFT` (`T32`) against prior `APPLY_EVENT` rows and recorded
         `adapter_version`; if drifted, commits `NEEDS_REVIEW / ADAPTER_DRIFT` with 0 new
         or modified `APPLY_EVENT` rows.
       - Otherwise inserts `APPLY_EVENT (QUEUED)` jobs (`ON CONFLICT DO NOTHING`) carrying
         verbatim `CanonicalEvent` JSONB + `ordering_key`, runs `L3 CAS -> SUCCEEDED`, closes
         attempt, reconciles `raw_events` under `L4 -> PARSED`, and commits.
    """
    if job.job_type != "PARSE_RAW":
        raise ValueError(
            f"execute_parse_raw requires job_type='PARSE_RAW', got {job.job_type!r}."
        )

    _check_lease_not_lost(lease_lost_event, stage="READ ONLY fetch")
    parse_input = await _fetch_parse_input_readonly(parse_raw_session_factory, job=job)

    # S4-D3: Missing raw_event or IN-2 payload integrity violation -> NEEDS_REVIEW directly
    if parse_input is None:
        return await _commit_parse_needs_review(
            parse_raw_session_factory,
            job=job,
            reason_code=PAYLOAD_INTEGRITY_ERROR_CODE,
            lease_lost_event=lease_lost_event,
        )

    integrity_error = verify_raw_payload_integrity(
        raw_payload=parse_input.raw_payload,
        expected_sha256=parse_input.payload_sha256,
        expected_size_bytes=parse_input.payload_size_bytes,
        expected_source_id=job.source_id,
        actual_source_id=parse_input.source_id,
        expected_integration_id=job.integration_id,
        actual_integration_id=parse_input.integration_id,
    )
    if integrity_error is not None:
        return await _commit_parse_needs_review(
            parse_raw_session_factory,
            job=job,
            reason_code=PAYLOAD_INTEGRITY_ERROR_CODE,
            lease_lost_event=lease_lost_event,
        )

    _check_lease_not_lost(lease_lost_event, stage="adapter parse")

    # Pure in-memory adapter execution (outside DB transaction — MP-1)
    resolved_adapter_version: Optional[str] = None
    try:
        adapter = adapter_registry.get(parse_input.adapter_name)
        resolved_adapter_version = adapter.adapter_version
        context = AdapterParseContext(
            source_code=parse_input.source_code,
            adapter_name=parse_input.adapter_name,
        )
        events = adapter.parse(parse_input.raw_payload or b"", context)
        if not events:
            raise ParseError(
                "Partner adapter returned zero canonical events.",
                reason_code="PARSE_ERROR",
            )
    except ParseError as parse_exc:
        return await _commit_tpr_rejected(
            parse_raw_session_factory,
            job=job,
            reason_code=parse_exc.reason_code,
            adapter_version=resolved_adapter_version,
            lease_lost_event=lease_lost_event,
        )

    # Pre-build deterministic ordering keys and serialized JSONB outside DB transaction
    prepared_apply_rows: list[Mapping[str, Any]] = []
    for ordinal, event in enumerate(events):
        ordering_key = build_ordering_key(
            job.tenant_id,
            job.source_id,
            job.integration_id,
            event.external_order_id,
        )
        prepared_apply_rows.append(
            {
                "tenant_id": job.tenant_id,
                "source_id": job.source_id,
                "integration_id": job.integration_id,
                "raw_event_id": job.raw_event_id,
                "event_ordinal": ordinal,
                "ordering_key": ordering_key,
                "external_order_id": event.external_order_id,
                "canonical_event_json": serialize_canonical_event_json(event),
                "adapter_version": adapter.adapter_version,
            }
        )

    _check_lease_not_lost(lease_lost_event, stage="TP write transaction")

    try:
        async with parse_raw_session_factory() as session:
            async with worker_rls_transaction(
                session,
                expected_role=WORKER_PARSE_ROLE_NAME,
                tenant_id=job.tenant_id,
                active_attempt_token=job.attempt_token,
            ):
                existing_rows = (
                    await session.execute(
                        _FETCH_EXISTING_APPLY_JOBS_SQL,
                        {
                            "tenant_id": job.tenant_id,
                            "raw_event_id": job.raw_event_id,
                        },
                    )
                ).mappings().all()
                existing_snapshots = [
                    ExistingApplyJobSnapshot(
                        job_id=uuid.UUID(str(r["id"])),
                        event_ordinal=int(r["event_ordinal"]),
                        adapter_version=r["adapter_version"],
                    )
                    for r in existing_rows
                ]

                drift_reason = detect_adapter_drift(
                    existing_snapshots,
                    expected_event_count=len(prepared_apply_rows),
                    current_adapter_version=adapter.adapter_version,
                    recorded_raw_adapter_version=parse_input.recorded_adapter_version,
                    recorded_job_adapter_version=job.adapter_version,
                )
                if drift_reason is not None:
                    # T32: Zero APPLY_EVENT inserted or modified; commit NEEDS_REVIEW (ADAPTER_DRIFT)
                    _check_lease_not_lost(lease_lost_event, stage="L3 CAS ADAPTER_DRIFT")
                    await cas_transition_running_job(
                        session,
                        job_id=job.job_id,
                        job_type="PARSE_RAW",
                        attempt_token=job.attempt_token,
                        new_state="NEEDS_REVIEW",
                        last_outcome="NEEDS_REVIEW",
                        reason_code=ADAPTER_DRIFT_ERROR_CODE,
                        adapter_version=None,
                    )
                    await close_job_attempt(
                        session,
                        attempt_id=job.attempt_id,
                        job_id=job.job_id,
                        attempt_token=job.attempt_token,
                        outcome="NEEDS_REVIEW",
                        error_code=ADAPTER_DRIFT_ERROR_CODE,
                    )
                    derived = await reconcile_raw_event_under_l4(
                        session,
                        raw_event_id=job.raw_event_id,
                        tenant_id=job.tenant_id,
                        adapter_version=None,
                    )
                    return ParseRawResult(
                        job_id=job.job_id,
                        raw_event_id=job.raw_event_id,
                        final_job_state="NEEDS_REVIEW",
                        reason_code=ADAPTER_DRIFT_ERROR_CODE,
                        adapter_version=parse_input.recorded_adapter_version or job.adapter_version,
                        created_apply_job_ids=(),
                        events_parsed_count=len(prepared_apply_rows),
                        derived=derived,
                    )

                # Normal TP: insert APPLY_EVENT jobs idempotently, then L3 CAS + Attempt + L4
                created_ids: list[uuid.UUID] = []
                for params in prepared_apply_rows:
                    ins = await session.execute(_INSERT_APPLY_EVENT_JOB_SQL, params)
                    new_id = ins.scalar_one_or_none()
                    if new_id is not None:
                        created_ids.append(uuid.UUID(str(new_id)))

                _check_lease_not_lost(lease_lost_event, stage="L3 CAS TP SUCCEEDED")
                await cas_transition_running_job(
                    session,
                    job_id=job.job_id,
                    job_type="PARSE_RAW",
                    attempt_token=job.attempt_token,
                    new_state="SUCCEEDED",
                    last_outcome="PARSE_SUCCEEDED",
                    reason_code=None,
                    adapter_version=adapter.adapter_version,
                )
                await close_job_attempt(
                    session,
                    attempt_id=job.attempt_id,
                    job_id=job.job_id,
                    attempt_token=job.attempt_token,
                    outcome="SUCCEEDED",
                    error_code=None,
                )
                derived = await reconcile_raw_event_under_l4(
                    session,
                    raw_event_id=job.raw_event_id,
                    tenant_id=job.tenant_id,
                    adapter_version=adapter.adapter_version,
                )
                return ParseRawResult(
                    job_id=job.job_id,
                    raw_event_id=job.raw_event_id,
                    final_job_state="SUCCEEDED",
                    reason_code=None,
                    adapter_version=adapter.adapter_version,
                    created_apply_job_ids=tuple(created_ids),
                    events_parsed_count=len(prepared_apply_rows),
                    derived=derived,
                )
    except LeaseLostRollbackSignal:
        raise
    except SQLAlchemyError as exc:
        raise TransientProcessingError(
            f"Transient DB error committing TP for job {job.job_id}: {type(exc).__name__}",
            reason_code=classify_transient_db_reason(exc),
        ) from exc


__all__ = [
    "PAYLOAD_INTEGRITY_ERROR_CODE",
    "ADAPTER_DRIFT_ERROR_CODE",
    "ExistingApplyJobSnapshot",
    "ParseRawResult",
    "verify_raw_payload_integrity",
    "detect_adapter_drift",
    "serialize_canonical_event_json",
    "execute_parse_raw",
]
