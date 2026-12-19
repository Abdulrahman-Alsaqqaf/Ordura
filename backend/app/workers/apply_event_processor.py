"""
ORDURA `APPLY_EVENT` (`T2`) Processor (Phase 2 — Slice 5).

Orchestrates the approved 10-step `T2` transaction on `t2_session_factory` (`ordura_worker_apply`):
1. `SET LOCAL ordura.current_tenant_id = job.tenant_id` & `SET LOCAL ordura.active_attempt_token`
   via `worker_rls_transaction` (direct `ordura_worker_apply`, ZERO `SET ROLE`) + `AU-5`
   verification (`TENANT_INTEGRATION_MISMATCH` / `INACTIVE_INTEGRATION` -> `REJECTED /
   REJECTED_INVALID` with ZERO `Order Core` calls, `T45`) + load `canonical_event` from
   `public.processing_jobs`.
2. Load immutable `SourceConfigSnapshot` in one consistent SQL query (`MP-3`, `D11`).
3. Run pure `Contract Validator` (`validate_and_normalize_canonical_event`) to normalize UTC
   timestamps & single-pass NFC/trim (`S5-D5`) WITHOUT computing final `content_hash v1`.
4. Run `Branch Resolver` (`resolve_branch` -> trusted `branch_id` or `NEEDS_REVIEW / UNMAPPED_STORE`).
5. Run event-kind-aware `Status Mapper` (`map_source_status` -> mapped status or `NEEDS_REVIEW /
   UNMAPPED_STATUS`).
6. Build immutable `ResolvedEvent` carrying trusted `(tenant_id, branch_id, source_id,
   integration_id)` and `raw_events.received_at` (`S5-D2`).
7. Acquire transactional advisory lock `L1` (`pg_advisory_xact_lock(hashtextextended(ordering_key, 0))`)
   STRICTLY BEFORE creating `SAVEPOINT`.
8. Compute pure `content_hash v1` inside `Order Management` (for `ORDER_UPSERT`), verify ZERO
   pending ORM writes exist on the session, and open `SAVEPOINT` (`await session.begin_nested()`)
   strictly before any `Order Core` gateway call.
9. Execute `order_management_service.apply_event(...)` inside `SAVEPOINT` via `public.fn_t2_*`
   exclusively (`T45`), then enforce `UD-P2-06 Approved Option B`:
   - `RELEASE SAVEPOINT` (`await sp.commit()`) when both paths succeed (including
     `STATUS_RECORDED_ONLY` and `ORDER_NOT_FOUND`),
   - `ROLLBACK TO SAVEPOINT` (`await sp.rollback()`) when either path produces `NEEDS_REVIEW`
     or `REJECTED_CONFLICT`.
   Handle `ORDER_NOT_FOUND` under `L1` (`WR-5` max 100 waiting per key, `WR-7` max 1 release).
10. Outside `SAVEPOINT`: execute dedicated `ordura_worker_apply` `L3 CAS` (`LK-2`), close
    `job_attempt_history` (`I2`, with `mapping_version_used`), reconcile `raw_events` under `L4`
    (`TX-3`), and `COMMIT` the outer `T2` transaction.

Architectural & Security Guardrails (`S5-D1..S5-D6`, `T45`, `F-16`):
- Uses dedicated `ordura_worker_apply` `CAS` & attempt-close SQL (NEVER mutates `lifecycle.py`'s
  shared `cas_transition_running_job` / `close_job_attempt` SQL).
- Fails closed if `job.raw_received_at is None` (NEVER falls back to `created_at` or
  `clock_timestamp()`, `S5-D2`).
- NEVER accesses any of the 5 `Order Core` tables directly or `raw_events.raw_payload`/`received_at`.
- NEVER imports or calls `maintenance.py` (`S5-D6` Option B: periodic Releaser releases waiting jobs).
- NEVER executes `SET ROLE`, `SET LOCAL ROLE`, `SELECT *`, or Python `assert`.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Mapping, Optional
import uuid

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.exceptions import (
    ContractValidationError,
    LeaseLostRollbackSignal,
    SourceConfigNotReadyError,
    TransientProcessingError,
)
from backend.app.core.rls import (
    WORKER_APPLY_ROLE_NAME,
    worker_rls_transaction,
)
from backend.app.schemas.common import (
    AttemptOutcome,
    JobLastOutcome,
    JobState,
)
from backend.app.schemas.ingestion import (
    ApplyResult,
    CanonicalEvent,
    build_ordering_key,
)
from backend.app.services.catalog_resolution_service import (
    resolve_order_items_catalog,
)
from backend.app.services.ingestion_pipeline_steps import (
    build_resolved_event,
    load_source_config_snapshot,
    map_source_status,
    resolve_branch,
    validate_and_normalize_canonical_event,
)
from backend.app.services.order_management_service import (
    DEFAULT_ORDER_CORE_GATEWAY,
    OrderCoreGateway,
    apply_event,
    compute_order_content_hash_v1,
)
from backend.app.workers.lifecycle import (
    TERMINAL_JOB_STATES,
    ClaimedJob,
    DerivedRawEventState,
    classify_transient_db_reason,
    reconcile_raw_event_under_l4,
)

# =============================================================================
# 1. Domain Constants (`S5-D5`, `WR-5`, `WR-7`)
# =============================================================================

AU5_TENANT_MISMATCH_REASON: str = "TENANT_INTEGRATION_MISMATCH"
AU5_INACTIVE_REASON: str = "INACTIVE_INTEGRATION"
WAITING_FOR_ORDER_TTL_SECONDS: int = 86400  # 24 hours (`Pipeline §9.2`)
WAITING_FOR_ORDER_MAX_PER_KEY: int = 100  # `WR-5`


@dataclass(frozen=True)
class ApplyEventJobResult:
    """Immutable structured result returned by `execute_apply_event()`."""

    job_id: uuid.UUID
    raw_event_id: uuid.UUID
    final_job_state: JobState
    last_outcome: JobLastOutcome
    reason_code: Optional[str]
    order_id: Optional[uuid.UUID]
    mapping_version_used: Optional[int]
    apply_result: Optional[ApplyResult]
    derived: DerivedRawEventState
    savepoint_rolled_back: bool = False


# =============================================================================
# 2. Dedicated `ordura_worker_apply` SQL Statements (`S5-D1`, `Migration 002`)
# =============================================================================

_FETCH_INTEGRATION_AU5_SQL = text(
    """
    SELECT id, tenant_id, source_id, is_active
    FROM public.integrations
    WHERE id = :integration_id
    """
)

_FETCH_APPLY_JOB_PAYLOAD_SQL = text(
    """
    SELECT
        id,
        tenant_id,
        source_id,
        integration_id,
        raw_event_id,
        event_ordinal,
        ordering_key,
        external_order_id,
        release_count,
        canonical_event
    FROM public.processing_jobs
    WHERE id = :job_id
      AND tenant_id = :tenant_id
      AND job_type = 'APPLY_EVENT'
    """
)

_ACQUIRE_L1_ADVISORY_LOCK_SQL = text(
    "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(:ordering_key, 0))"
)

_COUNT_WAITING_JOBS_FOR_ORDERING_KEY_SQL = text(
    """
    SELECT COUNT(*)::integer AS waiting_count
    FROM public.processing_jobs
    WHERE tenant_id = :tenant_id
      AND ordering_key = :ordering_key
      AND state = 'WAITING_FOR_ORDER'
    """
)

# Dedicated `ordura_worker_apply` L3 CAS (`Migration 002 L1384–1388`, `R2`)
_CAS_TRANSITION_APPLY_JOB_SQL = text(
    """
    UPDATE public.processing_jobs
    SET state = :new_state,
        attempt_token = NULL,
        locked_by = NULL,
        lease_expires_at = NULL,
        expires_at = CASE
            WHEN CAST(:is_waiting AS BOOLEAN)
            THEN pg_catalog.clock_timestamp() + make_interval(
                secs => CAST(:waiting_ttl_seconds AS DOUBLE PRECISION)
            )
            ELSE NULL
        END,
        mapping_version_used = :mapping_version_used,
        last_outcome = :last_outcome,
        reason_code = :reason_code,
        order_id = :order_id,
        terminal_at = CASE
            WHEN CAST(:is_terminal AS BOOLEAN)
            THEN pg_catalog.clock_timestamp()
            ELSE NULL
        END
    WHERE id = :job_id
      AND tenant_id = :tenant_id
      AND job_type = 'APPLY_EVENT'
      AND state = 'RUNNING'
      AND attempt_token = :attempt_token
      AND lease_expires_at > pg_catalog.clock_timestamp()
    RETURNING id
    """
)

# Dedicated `ordura_worker_apply` attempt close (`Migration 002 L1401–1403`, `D11`, `I2`)
_CLOSE_APPLY_JOB_ATTEMPT_SQL = text(
    """
    UPDATE public.job_attempt_history
    SET finished_at = pg_catalog.clock_timestamp(),
        outcome = :outcome,
        error_code = :error_code,
        mapping_version_used = :mapping_version_used
    WHERE id = :attempt_id
      AND tenant_id = :tenant_id
      AND job_id = :job_id
      AND attempt_token = :attempt_token
      AND outcome IS NULL
    RETURNING id
    """
)


# =============================================================================
# 3. Internal Fail-Closed Helpers
# =============================================================================


def _check_lease_still_active(
    lease_lost_event: Optional[asyncio.Event],
    *,
    job_id: uuid.UUID,
    stage: str,
) -> None:
    if lease_lost_event is not None and lease_lost_event.is_set():
        raise LeaseLostRollbackSignal(
            f"Heartbeat signaled lease loss for APPLY_EVENT job {job_id} before {stage}.",
            reason_code="LEASE_LOST",
            details={"job_id": str(job_id), "stage": stage},
        )


def _assert_no_pending_orm_writes(session: AsyncSession) -> None:
    """
    Fail-closed runtime guard (NEVER uses Python `assert`) ensuring zero ORM writes are queued
    in the session before `session.begin_nested()`, preventing SQLAlchemy auto-flush outside
    the `SAVEPOINT` boundary.
    """
    pending_new = getattr(session, "new", ())
    pending_dirty = getattr(session, "dirty", ())
    pending_deleted = getattr(session, "deleted", ())
    if pending_new or pending_dirty or pending_deleted:
        raise RuntimeError(
            "FAIL-CLOSED SAVEPOINT GUARD: Pending ORM writes detected on T2 session prior to "
            "session.begin_nested(); all Order Core writes must execute strictly inside SAVEPOINT."
        )


def _map_job_state_to_attempt_outcome(final_state: JobState) -> AttemptOutcome:
    if final_state == "SUCCEEDED":
        return "SUCCEEDED"
    if final_state == "REJECTED":
        return "REJECTED"
    if final_state == "NEEDS_REVIEW":
        return "NEEDS_REVIEW"
    if final_state == "WAITING_FOR_ORDER":
        return "WAITING"
    raise ValueError(f"Unsupported APPLY_EVENT final_state for attempt close: {final_state!r}.")


def _derive_job_reason_code_from_apply_result(result: ApplyResult) -> Optional[str]:
    """
    Maps `ApplyResult` to the exact `processing_jobs.reason_code` specified in
    `ORDURA Phase 2 Plan v1.7.0-draft §7 Slice 5` (`L621–636`).
    """
    if result.outcome == "CREATED":
        return None
    if result.outcome == "UPDATED":
        return result.status_reason if result.status_outcome == "STATUS_RECORDED_ONLY" else None
    if result.outcome == "STATUS_APPLIED":
        return None
    if result.outcome == "STATUS_RECORDED_ONLY":
        return result.status_reason or result.ignored_reason
    if result.outcome == "DUPLICATE_IGNORED":
        return "STALE_UPDATE" if result.content_reason == "STALE_UPDATE" else None
    if result.outcome == "REJECTED_CONFLICT":
        return result.ignored_reason or result.content_reason
    if result.outcome == "NEEDS_REVIEW":
        return result.review_reason
    return None


async def _cas_transition_apply_job(
    session: AsyncSession,
    *,
    job: ClaimedJob,
    new_state: JobState,
    last_outcome: JobLastOutcome,
    reason_code: Optional[str],
    mapping_version_used: Optional[int],
    order_id: Optional[uuid.UUID],
    waiting_ttl_seconds: int = WAITING_FOR_ORDER_TTL_SECONDS,
) -> None:
    """
    Executes dedicated `ordura_worker_apply` `L3 CAS` fencing transition (`LK-2`, `S5-D1`).
    Raises `LeaseLostRollbackSignal` when 0 rows match so outer `T2` rolls back completely.
    """
    is_waiting = new_state == "WAITING_FOR_ORDER"
    is_terminal = new_state in TERMINAL_JOB_STATES
    res = await session.execute(
        _CAS_TRANSITION_APPLY_JOB_SQL,
        {
            "job_id": job.job_id,
            "tenant_id": job.tenant_id,
            "attempt_token": job.attempt_token,
            "new_state": new_state,
            "is_waiting": is_waiting,
            "last_outcome": last_outcome,
            "reason_code": reason_code,
            "mapping_version_used": mapping_version_used,
            "order_id": order_id,
            "is_terminal": is_terminal,
            "waiting_ttl_seconds": waiting_ttl_seconds,
        },
    )
    if res.scalar_one_or_none() is None:
        raise LeaseLostRollbackSignal(
            f"LK-2 Fencing CAS affected 0 rows for APPLY_EVENT job {job.job_id} (-> {new_state}).",
            reason_code="LEASE_LOST",
            details={"job_id": str(job.job_id), "target_state": new_state},
        )


async def _close_apply_job_attempt(
    session: AsyncSession,
    *,
    job: ClaimedJob,
    outcome: AttemptOutcome,
    error_code: Optional[str],
    mapping_version_used: Optional[int],
) -> uuid.UUID:
    """
    Closes the open `job_attempt_history` row for `ordura_worker_apply` (`I2`, `D11`, `S5-D1`).
    Fails closed with `RuntimeError` if 0 rows match so outer `T2` rolls back completely.
    """
    res = await session.execute(
        _CLOSE_APPLY_JOB_ATTEMPT_SQL,
        {
            "attempt_id": job.attempt_id,
            "tenant_id": job.tenant_id,
            "job_id": job.job_id,
            "attempt_token": job.attempt_token,
            "outcome": outcome,
            "error_code": error_code,
            "mapping_version_used": mapping_version_used,
        },
    )
    closed_id = res.scalar_one_or_none()
    if closed_id is None:
        raise RuntimeError(
            f"FAIL-CLOSED ATTEMPT CLOSE (I2): Expected to close open job_attempt_history row "
            f"{job.attempt_id} for APPLY_EVENT job {job.job_id} with outcome={outcome!r}, "
            "but 0 rows matched."
        )
    return uuid.UUID(str(closed_id))


async def _finalize_outer_t2_job(
    session: AsyncSession,
    *,
    job: ClaimedJob,
    final_state: JobState,
    last_outcome: JobLastOutcome,
    reason_code: Optional[str],
    order_id: Optional[uuid.UUID],
    mapping_version_used: Optional[int],
    apply_result: Optional[ApplyResult],
    savepoint_rolled_back: bool,
    lease_lost_event: Optional[asyncio.Event],
) -> ApplyEventJobResult:
    """
    Executes Step 10 outside `SAVEPOINT`:
    `L3 CAS` -> `close_apply_job_attempt` (`I2`) -> `reconcile_raw_event_under_l4` (`L4`, `TX-3`).
    """
    _check_lease_still_active(lease_lost_event, job_id=job.job_id, stage="L3_CAS")

    await _cas_transition_apply_job(
        session,
        job=job,
        new_state=final_state,
        last_outcome=last_outcome,
        reason_code=reason_code,
        mapping_version_used=mapping_version_used,
        order_id=order_id,
    )

    attempt_outcome = _map_job_state_to_attempt_outcome(final_state)
    attempt_error_code = None if attempt_outcome == "SUCCEEDED" else reason_code
    await _close_apply_job_attempt(
        session,
        job=job,
        outcome=attempt_outcome,
        error_code=attempt_error_code,
        mapping_version_used=mapping_version_used,
    )

    derived = await reconcile_raw_event_under_l4(
        session,
        raw_event_id=job.raw_event_id,
        tenant_id=job.tenant_id,
    )

    return ApplyEventJobResult(
        job_id=job.job_id,
        raw_event_id=job.raw_event_id,
        final_job_state=final_state,
        last_outcome=last_outcome,
        reason_code=reason_code,
        order_id=order_id,
        mapping_version_used=mapping_version_used,
        apply_result=apply_result,
        derived=derived,
        savepoint_rolled_back=savepoint_rolled_back,
    )


# =============================================================================
# 4. Main `T2` Entrypoint (`execute_apply_event`)
# =============================================================================


async def execute_apply_event(
    job: ClaimedJob,
    *,
    t2_session_factory: async_sessionmaker[AsyncSession],
    lease_lost_event: Optional[asyncio.Event] = None,
    gateway: OrderCoreGateway = DEFAULT_ORDER_CORE_GATEWAY,
) -> ApplyEventJobResult:
    """
    Executes the complete 10-step `T2` transaction for a claimed `APPLY_EVENT` job under
    `ordura_worker_apply` (`t2_session_factory`).

    Fail-Closed Guarantees:
    - Rejects non-`APPLY_EVENT` jobs.
    - Fails closed with `RuntimeError` if `job.raw_received_at is None` (`S5-D2`; never uses
      `processing_jobs.created_at` or `clock_timestamp()` as fallback).
    - Wraps transient `SQLAlchemyError` in `TransientProcessingError` after outer rollback.
    - Propagates `LeaseLostRollbackSignal` after outer rollback so `JobDispatcher` skips `TF`.
    """
    if job.job_type != "APPLY_EVENT":
        raise ValueError(
            f"execute_apply_event expects job_type='APPLY_EVENT', got {job.job_type!r}."
        )
    if job.raw_received_at is None:
        raise RuntimeError(
            f"FAIL-CLOSED S5-D2: Claimed APPLY_EVENT job {job.job_id} is missing raw_received_at "
            "(must be loaded from public.raw_events.received_at during TC; never falls back to "
            "created_at or clock_timestamp())."
        )

    _check_lease_still_active(lease_lost_event, job_id=job.job_id, stage="T2_START")

    try:
        async with t2_session_factory() as session:
            async with worker_rls_transaction(
                session,
                expected_role=WORKER_APPLY_ROLE_NAME,
                tenant_id=job.tenant_id,
                active_attempt_token=job.attempt_token,
            ):
                # -------------------------------------------------------------
                # Step 1a — `AU-5` Verification (strictly BEFORE any Order Core access, `T45`)
                # -------------------------------------------------------------
                integ_row = (
                    await session.execute(
                        _FETCH_INTEGRATION_AU5_SQL,
                        {"integration_id": job.integration_id},
                    )
                ).mappings().first()

                if (
                    integ_row is None
                    or uuid.UUID(str(integ_row["tenant_id"])) != job.tenant_id
                    or uuid.UUID(str(integ_row["source_id"])) != job.source_id
                ):
                    return await _finalize_outer_t2_job(
                        session,
                        job=job,
                        final_state="REJECTED",
                        last_outcome="REJECTED_INVALID",
                        reason_code=AU5_TENANT_MISMATCH_REASON,
                        order_id=None,
                        mapping_version_used=None,
                        apply_result=None,
                        savepoint_rolled_back=False,
                        lease_lost_event=lease_lost_event,
                    )

                if integ_row["is_active"] is not True:
                    return await _finalize_outer_t2_job(
                        session,
                        job=job,
                        final_state="REJECTED",
                        last_outcome="REJECTED_INVALID",
                        reason_code=AU5_INACTIVE_REASON,
                        order_id=None,
                        mapping_version_used=None,
                        apply_result=None,
                        savepoint_rolled_back=False,
                        lease_lost_event=lease_lost_event,
                    )

                # -------------------------------------------------------------
                # Step 1b — Load `canonical_event` payload from `public.processing_jobs`
                # -------------------------------------------------------------
                payload_row = (
                    await session.execute(
                        _FETCH_APPLY_JOB_PAYLOAD_SQL,
                        {"job_id": job.job_id, "tenant_id": job.tenant_id},
                    )
                ).mappings().first()

                if payload_row is None or payload_row["canonical_event"] is None:
                    return await _finalize_outer_t2_job(
                        session,
                        job=job,
                        final_state="REJECTED",
                        last_outcome="REJECTED_INVALID",
                        reason_code="INVALID_CONTRACT",
                        order_id=None,
                        mapping_version_used=None,
                        apply_result=None,
                        savepoint_rolled_back=False,
                        lease_lost_event=lease_lost_event,
                    )

                event_ordinal = int(payload_row["event_ordinal"])
                db_ordering_key = str(payload_row["ordering_key"])
                release_count = int(payload_row["release_count"])
                raw_canonical_obj: Any = payload_row["canonical_event"]

                try:
                    canonical_event = CanonicalEvent.model_validate(raw_canonical_obj)
                except (ValidationError, ValueError):
                    return await _finalize_outer_t2_job(
                        session,
                        job=job,
                        final_state="REJECTED",
                        last_outcome="REJECTED_INVALID",
                        reason_code="INVALID_CONTRACT",
                        order_id=None,
                        mapping_version_used=None,
                        apply_result=None,
                        savepoint_rolled_back=False,
                        lease_lost_event=lease_lost_event,
                    )

                # -------------------------------------------------------------
                # Step 2 — Load immutable `SourceConfigSnapshot` (`MP-3`, `D11`)
                # -------------------------------------------------------------
                try:
                    config_snapshot = await load_source_config_snapshot(
                        session,
                        source_id=job.source_id,
                    )
                except SourceConfigNotReadyError as exc:
                    return await _finalize_outer_t2_job(
                        session,
                        job=job,
                        final_state="NEEDS_REVIEW",
                        last_outcome="NEEDS_REVIEW",
                        reason_code=exc.reason_code,
                        order_id=None,
                        mapping_version_used=None,
                        apply_result=None,
                        savepoint_rolled_back=False,
                        lease_lost_event=lease_lost_event,
                    )

                # -------------------------------------------------------------
                # Step 3 — Pure `Contract Validator` (`MP-5`, UTC + NFC/trim, NO final hash)
                # -------------------------------------------------------------
                try:
                    normalized_event = validate_and_normalize_canonical_event(
                        canonical_event,
                        config_snapshot,
                    )
                except ContractValidationError as exc:
                    return await _finalize_outer_t2_job(
                        session,
                        job=job,
                        final_state="REJECTED",
                        last_outcome="REJECTED_INVALID",
                        reason_code=exc.reason_code,
                        order_id=None,
                        mapping_version_used=None,
                        apply_result=None,
                        savepoint_rolled_back=False,
                        lease_lost_event=lease_lost_event,
                    )

                # -------------------------------------------------------------
                # Step 4 — `Branch Resolver` (trusted `branch_id` or `UNMAPPED_STORE`)
                # -------------------------------------------------------------
                branch_res = await resolve_branch(
                    session,
                    tenant_id=job.tenant_id,
                    integration_id=job.integration_id,
                    external_store_id=normalized_event.external_store_id,
                )
                if not branch_res.resolved or branch_res.branch_id is None:
                    return await _finalize_outer_t2_job(
                        session,
                        job=job,
                        final_state="NEEDS_REVIEW",
                        last_outcome="NEEDS_REVIEW",
                        reason_code=branch_res.reason_code or "UNMAPPED_STORE",
                        order_id=None,
                        mapping_version_used=None,
                        apply_result=None,
                        savepoint_rolled_back=False,
                        lease_lost_event=lease_lost_event,
                    )

                # -------------------------------------------------------------
                # Step 5 — Pure event-kind-aware `Status Mapper` (`MP-3`, `D11`)
                # -------------------------------------------------------------
                try:
                    status_res = map_source_status(normalized_event, config_snapshot)
                except ContractValidationError as exc:
                    return await _finalize_outer_t2_job(
                        session,
                        job=job,
                        final_state="REJECTED",
                        last_outcome="REJECTED_INVALID",
                        reason_code=exc.reason_code,
                        order_id=None,
                        mapping_version_used=None,
                        apply_result=None,
                        savepoint_rolled_back=False,
                        lease_lost_event=lease_lost_event,
                    )

                if not status_res.mapped:
                    return await _finalize_outer_t2_job(
                        session,
                        job=job,
                        final_state="NEEDS_REVIEW",
                        last_outcome="NEEDS_REVIEW",
                        reason_code=status_res.reason_code or "UNMAPPED_STATUS",
                        order_id=None,
                        mapping_version_used=None,
                        apply_result=None,
                        savepoint_rolled_back=False,
                        lease_lost_event=lease_lost_event,
                    )

                # -------------------------------------------------------------
                # Step 6 — Build complete `ResolvedEvent`
                # -------------------------------------------------------------
                expected_ordering_key = build_ordering_key(
                    job.tenant_id,
                    job.source_id,
                    job.integration_id,
                    normalized_event.external_order_id,
                )
                if db_ordering_key != expected_ordering_key:
                    return await _finalize_outer_t2_job(
                        session,
                        job=job,
                        final_state="REJECTED",
                        last_outcome="REJECTED_INVALID",
                        reason_code="INVALID_CONTRACT",
                        order_id=None,
                        mapping_version_used=status_res.mapping_version,
                        apply_result=None,
                        savepoint_rolled_back=False,
                        lease_lost_event=lease_lost_event,
                    )

                resolved_event = build_resolved_event(
                    tenant_id=job.tenant_id,
                    branch_id=branch_res.branch_id,
                    source_id=job.source_id,
                    integration_id=job.integration_id,
                    trusted_external_store_id=branch_res.trusted_external_store_id,
                    normalized_event=normalized_event,
                    config_snapshot=config_snapshot,
                    status_mapping=status_res,
                    raw_event_id=job.raw_event_id,
                    job_id=job.job_id,
                    event_ordinal=event_ordinal,
                    received_at=job.raw_received_at,
                    ordering_key=expected_ordering_key,
                )

                # -------------------------------------------------------------
                # Step 6b — Catalog Resolution (`OAD-03 Option 1A`):
                #           Executes strictly AFTER Steps 1-6 and BEFORE `L1`,
                #           `content_hash v1`, and `SAVEPOINT` for `ORDER_UPSERT`
                #           events carrying a trusted `trusted_external_store_id`.
                #           Skipped with 0 queries for `STATUS_CHANGE` or when
                #           optional `trusted_external_store_id` is absent.
                # -------------------------------------------------------------
                resolved_menu_item_ids: Optional[Mapping[int, Optional[uuid.UUID]]] = None
                if (
                    resolved_event.event.kind == "ORDER_UPSERT"
                    and resolved_event.trusted_external_store_id is not None
                ):
                    resolved_menu_item_ids = await resolve_order_items_catalog(
                        session,
                        tenant_id=resolved_event.tenant_id,
                        integration_id=resolved_event.integration_id,
                        trusted_external_store_id=resolved_event.trusted_external_store_id,
                        items=resolved_event.event.items,
                    )

                # -------------------------------------------------------------
                # Step 7 — Acquire transactional advisory lock `L1` BEFORE `SAVEPOINT`
                # -------------------------------------------------------------
                await session.execute(
                    _ACQUIRE_L1_ADVISORY_LOCK_SQL,
                    {"ordering_key": resolved_event.ordering_key},
                )

                # -------------------------------------------------------------
                # Step 8 — Compute `content_hash v1` in Order Management + open `SAVEPOINT`
                # -------------------------------------------------------------
                precomputed_hash: Optional[str] = (
                    compute_order_content_hash_v1(resolved_event)
                    if resolved_event.event.kind == "ORDER_UPSERT"
                    else None
                )
                _check_lease_still_active(
                    lease_lost_event,
                    job_id=job.job_id,
                    stage="PRE_SAVEPOINT",
                )
                _assert_no_pending_orm_writes(session)

                savepoint = await session.begin_nested()
                savepoint_rolled_back = False

                # -------------------------------------------------------------
                # Step 9 — Execute Order Management inside `SAVEPOINT` + Atomic Gate
                # (`UD-P2-06 Approved Option B`)
                # -------------------------------------------------------------
                try:
                    apply_result = await apply_event(
                        session,
                        resolved_event,
                        precomputed_content_hash=precomputed_hash,
                        resolved_menu_item_ids=resolved_menu_item_ids,
                        gateway=gateway,
                    )
                except BaseException:
                    if savepoint.is_active:
                        await savepoint.rollback()
                    raise

                if apply_result.requires_order_core_rollback:
                    await savepoint.rollback()
                    savepoint_rolled_back = True
                else:
                    await savepoint.commit()
                    savepoint_rolled_back = False

                # -------------------------------------------------------------
                # Step 9b — `ORDER_NOT_FOUND` -> `WAITING_FOR_ORDER` / `WR-5` / `WR-7`
                # -------------------------------------------------------------
                final_state: JobState
                last_outcome: JobLastOutcome
                reason_code: Optional[str]
                final_order_id: Optional[uuid.UUID] = apply_result.order_id

                if apply_result.outcome == "ORDER_NOT_FOUND":
                    if release_count >= 1:
                        final_state = "NEEDS_REVIEW"
                        last_outcome = "NEEDS_REVIEW"
                        reason_code = "ORDER_NOT_FOUND_AFTER_RELEASE"
                    else:
                        waiting_count = int(
                            (
                                await session.execute(
                                    _COUNT_WAITING_JOBS_FOR_ORDERING_KEY_SQL,
                                    {
                                        "tenant_id": job.tenant_id,
                                        "ordering_key": resolved_event.ordering_key,
                                    },
                                )
                            ).scalar_one()
                        )
                        if waiting_count >= WAITING_FOR_ORDER_MAX_PER_KEY:
                            final_state = "NEEDS_REVIEW"
                            last_outcome = "NEEDS_REVIEW"
                            reason_code = "WAITING_QUEUE_LIMIT_EXCEEDED"
                        else:
                            final_state = "WAITING_FOR_ORDER"
                            last_outcome = "ORDER_NOT_FOUND"
                            reason_code = "ORDER_NOT_FOUND"
                else:
                    final_state = apply_result.to_job_state()
                    last_outcome = apply_result.outcome
                    reason_code = _derive_job_reason_code_from_apply_result(apply_result)

                # -------------------------------------------------------------
                # Step 10 — Outer `T2`: `L3 CAS` + Attempt Close + `L4 derive` + `COMMIT`
                # -------------------------------------------------------------
                return await _finalize_outer_t2_job(
                    session,
                    job=job,
                    final_state=final_state,
                    last_outcome=last_outcome,
                    reason_code=reason_code,
                    order_id=final_order_id,
                    mapping_version_used=resolved_event.mapping_version,
                    apply_result=apply_result,
                    savepoint_rolled_back=savepoint_rolled_back,
                    lease_lost_event=lease_lost_event,
                )
    except LeaseLostRollbackSignal:
        raise
    except TransientProcessingError:
        raise
    except SQLAlchemyError as exc:
        raise TransientProcessingError(
            f"Transient PostgreSQL error during T2 APPLY_EVENT execution for job {job.job_id}: "
            f"{type(exc).__name__}",
            reason_code=classify_transient_db_reason(exc),
            details={"job_id": str(job.job_id)},
        ) from exc


__all__ = [
    "AU5_TENANT_MISMATCH_REASON",
    "AU5_INACTIVE_REASON",
    "WAITING_FOR_ORDER_TTL_SECONDS",
    "WAITING_FOR_ORDER_MAX_PER_KEY",
    "ApplyEventJobResult",
    "execute_apply_event",
]
