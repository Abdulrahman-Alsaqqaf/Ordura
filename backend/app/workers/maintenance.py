"""
ORDURA Queue Maintenance Loops & Invariant Verification (Phase 2 — Slice 4).

Implements the PostgreSQL-backed queue maintenance operations under `ordura_worker_queue`:
- `run_reaper_batch()`: Recovers expired `RUNNING` leases (`lease_expires_at < clock_timestamp()`),
  closes open `job_attempt_history` rows with `outcome='LEASE_EXPIRED'`, applies backoff or
  transitions 5th failure to `NEEDS_REVIEW / RETRIES_EXHAUSTED`, and reconciles `L4` in
  ascending `raw_event_id` order (`LK-5`, `LK-7`, `TX-3`, `S4-D4`).
- `run_releaser_batch()`: Checks `WAITING_FOR_ORDER (release_count = 0)` jobs strictly via the
  narrow 4-key SECURITY DEFINER gateway `public.fn_filter_existing_order_keys(jsonb)` (`T45`)
  and releases matched jobs once (`release_count = 1`, `WR-1..WR-4`) with ascending `L4`.
- `run_sweeper_batch()`: Expires overdue `WAITING_FOR_ORDER` jobs (`expires_at < clock_timestamp()`)
  to `NEEDS_REVIEW / WAITING_TIMEOUT` and reconciles any `I5` `raw_events` derived-state drift.
- `check_slice4_invariants()`: Read-only verification of `I1`, `I2`, `I3`, and `I5` using
  only `ordura_worker_queue`-permitted columns.

Security & Isolation Guardrails:
- NEVER executes `SET ROLE` or `SET LOCAL ROLE`.
- `ordura_worker_queue` column-level grants (`Migration 002 L1336–1395`):
  * `SELECT`: NEVER selects `raw_events.raw_payload`, `processing_jobs.canonical_event`, or any
    `Order Core` / `source_configs` table directly (`T45` — accesses order key existence
    exclusively via `fn_filter_existing_order_keys`).
  * `UPDATE`: NEVER attempts `UPDATE` on `raw_events.adapter_version`,
    `processing_jobs.adapter_version`, or `processing_jobs.terminal_at`.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
import time
from typing import Any, Optional, Sequence
import uuid

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import Settings
from backend.app.core.rls import WORKER_QUEUE_ROLE_NAME, worker_rls_transaction
from backend.app.workers.lifecycle import (
    MAX_TRANSIENT_FAILED_ATTEMPTS,
    JobStateSnapshot,
    derive_raw_event_state,
    reconcile_raw_event_under_l4,
    validate_backoff_schedule,
)

# Deterministic signed 64-bit advisory lock key reserved for ORDURA Reaper batch coordination.
# Optimization only — correctness is independently guaranteed by `FOR UPDATE SKIP LOCKED` + triggers.
REAPER_ADVISORY_LOCK_KEY: int = 0x4F52445552415250  # "ORDURARP" in ASCII hex (fits signed int64)

# Hard ceiling on distinct order keys sent in a single call to `fn_filter_existing_order_keys(jsonb)`.
MAX_RELEASER_GATEWAY_BATCH_SIZE: int = 200


@dataclass(frozen=True)
class ReleaserKeyCursor:
    """
    Deterministic 4-tuple keyset pagination cursor for fair round-robin `Releaser` sweeps (`DEF-05`).
    Held strictly in worker memory (zero DB schema/migration changes required).
    """

    tenant_id: uuid.UUID
    source_id: uuid.UUID
    integration_id: uuid.UUID
    external_order_id: str


# =============================================================================
# 1. Immutable Maintenance Result DTOs
# =============================================================================


@dataclass(frozen=True)
class ReaperBatchResult:
    """Structured summary of one `run_reaper_batch()` cycle."""

    lock_acquired: bool
    scanned: int
    requeued: int
    exhausted: int
    attempts_closed: int
    reconciled_raw_events: int
    job_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True)
class ReleaserBatchResult:
    """Structured summary of one `run_releaser_batch()` cycle (`DEF-05` keyset pagination aware)."""

    candidate_keys: int
    matched_keys: int
    released: int
    reconciled_raw_events: int
    job_ids: tuple[uuid.UUID, ...]
    pages_scanned: int = 1
    last_scanned_key: Optional[ReleaserKeyCursor] = None
    wrapped_around: bool = False


@dataclass(frozen=True)
class SweeperBatchResult:
    """Structured summary of one `run_sweeper_batch()` cycle."""

    timed_out_waiting: int
    reconciled_waiting_raw_events: int
    i5_scanned_raw_events: int
    i5_repaired_raw_events: int
    timed_out_job_ids: tuple[uuid.UUID, ...]
    i5_repaired_raw_event_ids: tuple[uuid.UUID, ...]
    i5_last_scanned_raw_event_id: Optional[uuid.UUID] = None


@dataclass(frozen=True)
class Slice4InvariantCounts:
    """Read-only violation counts for Slice 4 pipeline invariants `I1`, `I2`, `I3`, `I5`."""

    i1_raw_events_without_jobs: int
    i2_attempt_history_violations: int
    i3_job_structure_and_lease_violations: int
    i5_derived_state_drift_count: int

    @property
    def all_zero(self) -> bool:
        return (
            self.i1_raw_events_without_jobs == 0
            and self.i2_attempt_history_violations == 0
            and self.i3_job_structure_and_lease_violations == 0
            and self.i5_derived_state_drift_count == 0
        )


# =============================================================================
# 2. Reaper (`run_reaper_batch`) — Expired `RUNNING` Leases
# =============================================================================

_REAPER_TRY_ADVISORY_XACT_LOCK_SQL = text(
    "SELECT pg_catalog.pg_try_advisory_xact_lock(:lock_key)"
)

_REAPER_SELECT_EXPIRED_SQL = text(
    """
    SELECT id, raw_event_id, failed_attempts, attempt_no, attempt_token
    FROM public.processing_jobs
    WHERE state = 'RUNNING'
      AND lease_expires_at < pg_catalog.clock_timestamp()
    ORDER BY lease_expires_at ASC, id ASC
    FOR UPDATE SKIP LOCKED
    LIMIT :batch_size
    """
)

# `last_outcome = 'TRANSIENT_ERROR'` + `reason_code = 'LEASE_EXPIRED'` is strictly required by
# `Migration 002` (`ck_jobs_last_outcome_values` & `trg_fn_jobs_state_transition_guard`).
_REAPER_REQUEUE_EXPIRED_SQL = text(
    """
    UPDATE public.processing_jobs
    SET state = 'QUEUED',
        failed_attempts = :next_failed_attempts,
        attempt_token = NULL,
        locked_by = NULL,
        lease_expires_at = NULL,
        last_outcome = 'TRANSIENT_ERROR',
        reason_code = 'LEASE_EXPIRED',
        run_at = pg_catalog.clock_timestamp() + make_interval(secs => :backoff_seconds)
    WHERE id = :job_id
      AND state = 'RUNNING'
      AND lease_expires_at < pg_catalog.clock_timestamp()
    RETURNING id
    """
)

_REAPER_EXHAUST_EXPIRED_SQL = text(
    """
    UPDATE public.processing_jobs
    SET state = 'NEEDS_REVIEW',
        failed_attempts = 5,
        attempt_token = NULL,
        locked_by = NULL,
        lease_expires_at = NULL,
        last_outcome = 'NEEDS_REVIEW',
        reason_code = 'RETRIES_EXHAUSTED'
    WHERE id = :job_id
      AND state = 'RUNNING'
      AND lease_expires_at < pg_catalog.clock_timestamp()
    RETURNING id
    """
)

_REAPER_CLOSE_EXPIRED_ATTEMPT_SQL = text(
    """
    UPDATE public.job_attempt_history
    SET finished_at = pg_catalog.clock_timestamp(),
        outcome = 'LEASE_EXPIRED',
        error_code = 'LEASE_EXPIRED'
    WHERE job_id = :job_id
      AND attempt_no = :attempt_no
      AND attempt_token = :attempt_token
      AND outcome IS NULL
    RETURNING id
    """
)


async def run_reaper_batch(
    queue_session_factory: async_sessionmaker[AsyncSession],
    *,
    batch_size: int = 100,
    use_advisory_lock: bool = True,
    backoff_schedule_seconds: Optional[Sequence[int]] = None,
    settings_obj: Optional[Settings] = None,
) -> ReaperBatchResult:
    """
    Recovers expired `RUNNING` jobs (`lease_expires_at < clock_timestamp()`) under
    `ordura_worker_queue`:
    - Validates `backoff_schedule_seconds` fail-closed (`S4-D4`) BEFORE opening DB session.
    - Optionally acquires transaction-scoped `pg_try_advisory_xact_lock` (auto-released on
      commit/rollback; never leaks across pooled connections).
    - Transitions expired jobs (`failed_attempts + 1 < 5 -> QUEUED/TRANSIENT_ERROR/LEASE_EXPIRED`;
      `failed_attempts + 1 == 5 -> NEEDS_REVIEW/NEEDS_REVIEW/RETRIES_EXHAUSTED`).
    - Closes matching open `job_attempt_history` rows with `outcome='LEASE_EXPIRED'`.
    - Reconciles all affected `raw_events` in ascending UUID order under `L4` (`TX-3`).
    """
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError(f"batch_size must be a positive integer, got {batch_size!r}.")

    validated_schedule = validate_backoff_schedule(
        backoff_schedule_seconds,
        settings_obj=settings_obj,
    )

    async with queue_session_factory() as session:
        async with worker_rls_transaction(session, expected_role=WORKER_QUEUE_ROLE_NAME):
            if use_advisory_lock:
                got_lock = bool(
                    (
                        await session.execute(
                            _REAPER_TRY_ADVISORY_XACT_LOCK_SQL,
                            {"lock_key": REAPER_ADVISORY_LOCK_KEY},
                        )
                    ).scalar_one()
                )
                if not got_lock:
                    return ReaperBatchResult(
                        lock_acquired=False,
                        scanned=0,
                        requeued=0,
                        exhausted=0,
                        attempts_closed=0,
                        reconciled_raw_events=0,
                        job_ids=(),
                    )

            rows = (
                await session.execute(
                    _REAPER_SELECT_EXPIRED_SQL,
                    {"batch_size": batch_size},
                )
            ).mappings().all()

            if not rows:
                return ReaperBatchResult(
                    lock_acquired=True,
                    scanned=0,
                    requeued=0,
                    exhausted=0,
                    attempts_closed=0,
                    reconciled_raw_events=0,
                    job_ids=(),
                )

            requeued = 0
            exhausted = 0
            attempts_closed = 0
            recovered_job_ids: list[uuid.UUID] = []
            affected_raw_event_ids: set[uuid.UUID] = set()

            for row in rows:
                job_id = uuid.UUID(str(row["id"]))
                raw_event_id = uuid.UUID(str(row["raw_event_id"]))
                attempt_no = int(row["attempt_no"])
                attempt_token = uuid.UUID(str(row["attempt_token"]))
                next_failed = int(row["failed_attempts"]) + 1

                if next_failed < MAX_TRANSIENT_FAILED_ATTEMPTS:
                    delay_s = validated_schedule[next_failed - 1]
                    upd = await session.execute(
                        _REAPER_REQUEUE_EXPIRED_SQL,
                        {
                            "job_id": job_id,
                            "next_failed_attempts": next_failed,
                            "backoff_seconds": delay_s,
                        },
                    )
                    was_exhausted = False
                else:
                    upd = await session.execute(
                        _REAPER_EXHAUST_EXPIRED_SQL,
                        {"job_id": job_id},
                    )
                    was_exhausted = True

                if upd.scalar_one_or_none() is None:
                    continue

                closed = await session.execute(
                    _REAPER_CLOSE_EXPIRED_ATTEMPT_SQL,
                    {
                        "job_id": job_id,
                        "attempt_no": attempt_no,
                        "attempt_token": attempt_token,
                    },
                )
                if closed.scalar_one_or_none() is None:
                    raise RuntimeError(
                        f"FAIL-CLOSED ATTEMPT CLOSE (I2): Reaper transitioned expired RUNNING job "
                        f"{job_id} (attempt_no={attempt_no}) but 0 open job_attempt_history rows "
                        f"matched for LEASE_EXPIRED closure; rolling back batch."
                    )

                if was_exhausted:
                    exhausted += 1
                else:
                    requeued += 1
                recovered_job_ids.append(job_id)
                affected_raw_event_ids.add(raw_event_id)
                attempts_closed += 1

            # TX-3 deadlock prevention: acquire L4 locks strictly in ascending UUID order
            reconciled_count = 0
            for raw_id in sorted(affected_raw_event_ids, key=lambda u: str(u)):
                await reconcile_raw_event_under_l4(session, raw_event_id=raw_id)
                reconciled_count += 1

            return ReaperBatchResult(
                lock_acquired=True,
                scanned=len(rows),
                requeued=requeued,
                exhausted=exhausted,
                attempts_closed=attempts_closed,
                reconciled_raw_events=reconciled_count,
                job_ids=tuple(recovered_job_ids),
            )


# =============================================================================
# 3. Releaser (`run_releaser_batch`) — `WAITING_FOR_ORDER -> QUEUED` (`WR-1..4`)
# =============================================================================

_RELEASER_SELECT_CANDIDATE_KEYS_SQL = text(
    """
    SELECT DISTINCT tenant_id, source_id, integration_id, external_order_id
    FROM public.processing_jobs
    WHERE state = 'WAITING_FOR_ORDER'
      AND release_count = 0
      AND external_order_id IS NOT NULL
    ORDER BY tenant_id ASC, source_id ASC, integration_id ASC, external_order_id ASC
    LIMIT :batch_size
    """
)

# Keyset continuation query (`DEF-05`): deterministic tuple comparison avoids OFFSET drift
# and guarantees fair round-robin progress beyond the first 200 waiting keys.
_RELEASER_SELECT_CANDIDATE_KEYS_AFTER_SQL = text(
    """
    SELECT DISTINCT tenant_id, source_id, integration_id, external_order_id
    FROM public.processing_jobs
    WHERE state = 'WAITING_FOR_ORDER'
      AND release_count = 0
      AND external_order_id IS NOT NULL
      AND (tenant_id, source_id, integration_id, external_order_id)
          > (:after_tenant_id, :after_source_id, :after_integration_id, :after_external_order_id)
    ORDER BY tenant_id ASC, source_id ASC, integration_id ASC, external_order_id ASC
    LIMIT :batch_size
    """
)

# Narrow 4-key SECURITY DEFINER gateway (`ordura_definer_releaser`, `T45`)
_RELEASER_FILTER_EXISTING_ORDERS_SQL = text(
    """
    SELECT tenant_id, source_id, integration_id, external_order_id
    FROM public.fn_filter_existing_order_keys(CAST(:keys_json AS jsonb))
    """
)

_RELEASER_LOCK_MATCHED_WAITING_SQL = text(
    """
    SELECT pj.id, pj.raw_event_id
    FROM public.processing_jobs pj
    JOIN pg_catalog.jsonb_to_recordset(CAST(:matched_keys_json AS jsonb)) AS mk(
        tenant_id uuid,
        source_id uuid,
        integration_id uuid,
        external_order_id text
    )
      ON pj.tenant_id = mk.tenant_id
     AND pj.source_id = mk.source_id
     AND pj.integration_id = mk.integration_id
     AND pj.external_order_id = mk.external_order_id
    WHERE pj.state = 'WAITING_FOR_ORDER'
      AND pj.release_count = 0
    ORDER BY pj.id ASC
    FOR UPDATE OF pj SKIP LOCKED
    LIMIT :batch_size
    """
)

_RELEASER_UPDATE_QUEUED_SQL = text(
    """
    UPDATE public.processing_jobs
    SET state = 'QUEUED',
        release_count = 1,
        released_at = pg_catalog.clock_timestamp(),
        expires_at = NULL,
        run_at = pg_catalog.clock_timestamp()
    WHERE id = :job_id
      AND state = 'WAITING_FOR_ORDER'
      AND release_count = 0
    RETURNING id
    """
)


async def run_releaser_batch(
    queue_session_factory: async_sessionmaker[AsyncSession],
    *,
    batch_size: int = MAX_RELEASER_GATEWAY_BATCH_SIZE,
    after_key: Optional[ReleaserKeyCursor] = None,
    max_pages: int = 1,
    max_cycle_seconds: Optional[float] = None,
) -> ReleaserBatchResult:
    """
    Checks `WAITING_FOR_ORDER` jobs (`release_count = 0`) against existing order keys via
    `public.fn_filter_existing_order_keys(jsonb)` (`T45` — zero direct access to `public.orders`)
    and releases matched jobs once (`release_count = 1`, `WR-2` / `IDM-8`), then reconciles
    affected `raw_events` in ascending UUID order under `L4` (`TX-3`).

    Fairness & Anti-Starvation (`DEF-05`):
    - Enforces `1 <= batch_size <= 200` so no single gateway request exceeds 200 keys.
    - Uses deterministic 4-tuple keyset pagination (`(tenant_id, source_id, integration_id,
      external_order_id) > after_key`) instead of OFFSET so concurrent additions/releases
      never shift page boundaries or silently drop keys.
    - Persists `last_scanned_key` when a full page (`len == batch_size`) is scanned and wraps
      cleanly (`last_scanned_key = None`, `wrapped_around = True`) upon reaching the sorted tail.
    - Deduplicates checked keys within a cycle (`seen_keys`) and honors `max_pages` and optional
      `max_cycle_seconds` so Releaser never starves other workers.
    """
    if (
        isinstance(batch_size, bool)
        or not isinstance(batch_size, int)
        or batch_size < 1
        or batch_size > MAX_RELEASER_GATEWAY_BATCH_SIZE
    ):
        raise ValueError(
            f"batch_size must be an integer between 1 and {MAX_RELEASER_GATEWAY_BATCH_SIZE}, "
            f"got {batch_size!r}."
        )
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
        raise ValueError(f"max_pages must be a positive integer, got {max_pages!r}.")
    if max_cycle_seconds is not None and (
        isinstance(max_cycle_seconds, bool) or max_cycle_seconds <= 0
    ):
        raise ValueError(f"max_cycle_seconds must be > 0 when set, got {max_cycle_seconds!r}.")

    deadline = (time.monotonic() + max_cycle_seconds) if max_cycle_seconds is not None else None
    cursor: Optional[ReleaserKeyCursor] = after_key
    seen_keys: set[ReleaserKeyCursor] = set()

    total_candidates = 0
    total_matched = 0
    total_reconciled = 0
    all_released_ids: list[uuid.UUID] = []
    pages_scanned = 0
    wrapped_around = False
    wrapped_this_call = False

    while pages_scanned < max_pages:
        if deadline is not None and pages_scanned > 0 and time.monotonic() >= deadline:
            break

        async with queue_session_factory() as session:
            async with worker_rls_transaction(session, expected_role=WORKER_QUEUE_ROLE_NAME):
                if cursor is not None:
                    candidate_rows = (
                        await session.execute(
                            _RELEASER_SELECT_CANDIDATE_KEYS_AFTER_SQL,
                            {
                                "after_tenant_id": cursor.tenant_id,
                                "after_source_id": cursor.source_id,
                                "after_integration_id": cursor.integration_id,
                                "after_external_order_id": cursor.external_order_id,
                                "batch_size": batch_size,
                            },
                        )
                    ).mappings().all()
                else:
                    candidate_rows = (
                        await session.execute(
                            _RELEASER_SELECT_CANDIDATE_KEYS_SQL,
                            {"batch_size": batch_size},
                        )
                    ).mappings().all()

                pages_scanned += 1

                if not candidate_rows:
                    if cursor is not None and not wrapped_this_call:
                        # Reached tail after prior cursor (e.g. exact multiple of batch_size or
                        # tail rows vanished): wrap cleanly to start without losing progress.
                        cursor = None
                        wrapped_around = True
                        wrapped_this_call = True
                        if pages_scanned < max_pages:
                            continue
                    else:
                        cursor = None
                    break

                page_keys: list[ReleaserKeyCursor] = []
                fresh_payload: list[dict[str, str]] = []
                for r in candidate_rows:
                    key_obj = ReleaserKeyCursor(
                        tenant_id=uuid.UUID(str(r["tenant_id"])),
                        source_id=uuid.UUID(str(r["source_id"])),
                        integration_id=uuid.UUID(str(r["integration_id"])),
                        external_order_id=str(r["external_order_id"]),
                    )
                    page_keys.append(key_obj)
                    if key_obj not in seen_keys:
                        seen_keys.add(key_obj)
                        fresh_payload.append(
                            {
                                "tenant_id": str(key_obj.tenant_id),
                                "source_id": str(key_obj.source_id),
                                "integration_id": str(key_obj.integration_id),
                                "external_order_id": key_obj.external_order_id,
                            }
                        )

                total_candidates += len(fresh_payload)

                if fresh_payload:
                    matched_rows = (
                        await session.execute(
                            _RELEASER_FILTER_EXISTING_ORDERS_SQL,
                            {"keys_json": json.dumps(fresh_payload, separators=(",", ":"))},
                        )
                    ).mappings().all()

                    if matched_rows:
                        total_matched += len(matched_rows)
                        matched_payload = [
                            {
                                "tenant_id": str(r["tenant_id"]),
                                "source_id": str(r["source_id"]),
                                "integration_id": str(r["integration_id"]),
                                "external_order_id": str(r["external_order_id"]),
                            }
                            for r in matched_rows
                        ]

                        locked_jobs = (
                            await session.execute(
                                _RELEASER_LOCK_MATCHED_WAITING_SQL,
                                {
                                    "matched_keys_json": json.dumps(
                                        matched_payload, separators=(",", ":")
                                    ),
                                    "batch_size": batch_size,
                                },
                            )
                        ).mappings().all()

                        affected_raw_event_ids: set[uuid.UUID] = set()
                        for job_row in locked_jobs:
                            job_id = uuid.UUID(str(job_row["id"]))
                            raw_event_id = uuid.UUID(str(job_row["raw_event_id"]))
                            upd = await session.execute(
                                _RELEASER_UPDATE_QUEUED_SQL,
                                {"job_id": job_id},
                            )
                            if upd.scalar_one_or_none() is not None:
                                all_released_ids.append(job_id)
                                affected_raw_event_ids.add(raw_event_id)

                        for raw_id in sorted(affected_raw_event_ids, key=lambda u: str(u)):
                            await reconcile_raw_event_under_l4(session, raw_event_id=raw_id)
                            total_reconciled += 1

                if len(candidate_rows) < batch_size:
                    # Completed the sorted sweep through the tail -> wrap cursor for next cycle
                    cursor = None
                    wrapped_around = True
                    break
                else:
                    # Full page scanned -> advance cursor strictly past last key on this page
                    cursor = page_keys[-1]

    return ReleaserBatchResult(
        candidate_keys=total_candidates,
        matched_keys=total_matched,
        released=len(all_released_ids),
        reconciled_raw_events=total_reconciled,
        job_ids=tuple(all_released_ids),
        pages_scanned=pages_scanned,
        last_scanned_key=cursor,
        wrapped_around=wrapped_around,
    )


# =============================================================================
# 4. Sweeper (`run_sweeper_batch`) — `WAITING_TIMEOUT` + `I5` Reconciliation
# =============================================================================

_SWEEPER_SELECT_TIMED_OUT_SQL = text(
    """
    SELECT id, raw_event_id
    FROM public.processing_jobs
    WHERE state = 'WAITING_FOR_ORDER'
      AND expires_at < pg_catalog.clock_timestamp()
    ORDER BY expires_at ASC, id ASC
    FOR UPDATE SKIP LOCKED
    LIMIT :batch_size
    """
)

_SWEEPER_EXPIRE_WAITING_SQL = text(
    """
    UPDATE public.processing_jobs
    SET state = 'NEEDS_REVIEW',
        expires_at = NULL,
        last_outcome = 'NEEDS_REVIEW',
        reason_code = 'WAITING_TIMEOUT'
    WHERE id = :job_id
      AND state = 'WAITING_FOR_ORDER'
      AND expires_at < pg_catalog.clock_timestamp()
    RETURNING id
    """
)

# Explicit non-raw_payload columns permitted for `ordura_worker_queue`
_SWEEPER_SCAN_RAW_EVENTS_I5_SQL = text(
    """
    SELECT
        id,
        derived_state,
        final_reason,
        succeeded_jobs_count,
        rejected_jobs_count,
        cancelled_jobs_count
    FROM public.raw_events
    ORDER BY id ASC
    LIMIT :i5_batch_size
    """
)

_SWEEPER_SCAN_RAW_EVENTS_I5_AFTER_SQL = text(
    """
    SELECT
        id,
        derived_state,
        final_reason,
        succeeded_jobs_count,
        rejected_jobs_count,
        cancelled_jobs_count
    FROM public.raw_events
    WHERE id > :after_id
    ORDER BY id ASC
    LIMIT :i5_batch_size
    """
)

_SWEEPER_FETCH_JOBS_FOR_RAW_IDS_SQL = text(
    """
    SELECT raw_event_id, job_type, state, reason_code, event_ordinal
    FROM public.processing_jobs
    WHERE raw_event_id IN :raw_event_ids
    ORDER BY raw_event_id ASC, job_type ASC, event_ordinal ASC NULLS FIRST, id ASC
    """
).bindparams(bindparam("raw_event_ids", expanding=True))

_SWEEPER_LOCK_RAW_EVENT_SKIP_LOCKED_SQL = text(
    """
    SELECT
        id,
        derived_state,
        final_reason,
        succeeded_jobs_count,
        rejected_jobs_count,
        cancelled_jobs_count
    FROM public.raw_events
    WHERE id = :raw_event_id
    FOR UPDATE SKIP LOCKED
    """
)

_SWEEPER_FETCH_SINGLE_RAW_JOBS_SQL = text(
    """
    SELECT job_type, state, reason_code, event_ordinal
    FROM public.processing_jobs
    WHERE raw_event_id = :raw_event_id
    ORDER BY job_type ASC, event_ordinal ASC NULLS FIRST, id ASC
    """
)

_SWEEPER_UPDATE_RAW_EVENT_I5_SQL = text(
    """
    UPDATE public.raw_events
    SET derived_state = :derived_state,
        final_reason = :final_reason,
        succeeded_jobs_count = :succeeded_jobs_count,
        rejected_jobs_count = :rejected_jobs_count,
        cancelled_jobs_count = :cancelled_jobs_count
    WHERE id = :raw_event_id
    """
)


def _raw_event_row_matches_derived(row: Any, derived: Any) -> bool:
    return (
        str(row["derived_state"]) == derived.derived_state
        and row["final_reason"] == derived.final_reason
        and int(row["succeeded_jobs_count"]) == derived.succeeded_jobs_count
        and int(row["rejected_jobs_count"]) == derived.rejected_jobs_count
        and int(row["cancelled_jobs_count"]) == derived.cancelled_jobs_count
    )


async def run_sweeper_batch(
    queue_session_factory: async_sessionmaker[AsyncSession],
    *,
    batch_size: int = 200,
    i5_batch_size: int = 200,
    i5_after_id: Optional[uuid.UUID] = None,
) -> SweeperBatchResult:
    """
    Executes two short transactions under `ordura_worker_queue`:
    1. Transitions expired `WAITING_FOR_ORDER` jobs (`expires_at < clock_timestamp()`) to
       `NEEDS_REVIEW / WAITING_TIMEOUT` and reconciles affected `raw_events` ascending (`L4`).
    2. Scans `raw_events` (`I5` self-healing drift check, optionally resuming strictly after
       `i5_after_id` for bounded cursor pagination across the full table) and repairs any
       unlocked drifted `raw_events` row under `FOR UPDATE SKIP LOCKED` in ascending UUID order.
    """
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError(f"batch_size must be a positive integer, got {batch_size!r}.")
    if isinstance(i5_batch_size, bool) or not isinstance(i5_batch_size, int) or i5_batch_size < 1:
        raise ValueError(f"i5_batch_size must be a positive integer, got {i5_batch_size!r}.")

    timed_out_ids: list[uuid.UUID] = []
    reconciled_waiting_count = 0

    # Tx 1: WAITING_FOR_ORDER timeout -> NEEDS_REVIEW (WAITING_TIMEOUT)
    async with queue_session_factory() as session:
        async with worker_rls_transaction(session, expected_role=WORKER_QUEUE_ROLE_NAME):
            expired_rows = (
                await session.execute(
                    _SWEEPER_SELECT_TIMED_OUT_SQL,
                    {"batch_size": batch_size},
                )
            ).mappings().all()

            affected_raw_event_ids: set[uuid.UUID] = set()
            for row in expired_rows:
                job_id = uuid.UUID(str(row["id"]))
                raw_event_id = uuid.UUID(str(row["raw_event_id"]))
                upd = await session.execute(
                    _SWEEPER_EXPIRE_WAITING_SQL,
                    {"job_id": job_id},
                )
                if upd.scalar_one_or_none() is not None:
                    timed_out_ids.append(job_id)
                    affected_raw_event_ids.add(raw_event_id)

            for raw_id in sorted(affected_raw_event_ids, key=lambda u: str(u)):
                await reconcile_raw_event_under_l4(session, raw_event_id=raw_id)
                reconciled_waiting_count += 1

    # Tx 2: I5 drift detection & lock-safe repair (ascending raw_event_id order with cursor pagination)
    i5_scanned = 0
    i5_repaired_ids: list[uuid.UUID] = []
    i5_last_scanned_id: Optional[uuid.UUID] = None

    async with queue_session_factory() as session:
        async with worker_rls_transaction(session, expected_role=WORKER_QUEUE_ROLE_NAME):
            if i5_after_id is not None:
                raw_rows = (
                    await session.execute(
                        _SWEEPER_SCAN_RAW_EVENTS_I5_AFTER_SQL,
                        {"after_id": i5_after_id, "i5_batch_size": i5_batch_size},
                    )
                ).mappings().all()
            else:
                raw_rows = (
                    await session.execute(
                        _SWEEPER_SCAN_RAW_EVENTS_I5_SQL,
                        {"i5_batch_size": i5_batch_size},
                    )
                ).mappings().all()
            i5_scanned = len(raw_rows)

            if raw_rows:
                raw_ids = [uuid.UUID(str(r["id"])) for r in raw_rows]
                i5_last_scanned_id = raw_ids[-1]
                job_rows = (
                    await session.execute(
                        _SWEEPER_FETCH_JOBS_FOR_RAW_IDS_SQL,
                        {"raw_event_ids": raw_ids},
                    )
                ).mappings().all()

                jobs_by_raw: dict[uuid.UUID, list[JobStateSnapshot]] = defaultdict(list)
                for jr in job_rows:
                    jobs_by_raw[uuid.UUID(str(jr["raw_event_id"]))].append(
                        JobStateSnapshot(
                            job_type=jr["job_type"],
                            state=jr["state"],
                            reason_code=jr["reason_code"],
                            event_ordinal=jr["event_ordinal"],
                        )
                    )

                drifted_ids: list[uuid.UUID] = []
                for rr in raw_rows:
                    rid = uuid.UUID(str(rr["id"]))
                    snaps = jobs_by_raw.get(rid)
                    if not snaps:
                        continue
                    expected = derive_raw_event_state(snaps)
                    if not _raw_event_row_matches_derived(rr, expected):
                        drifted_ids.append(rid)

                for rid in sorted(drifted_ids, key=lambda u: str(u)):
                    locked_raw = (
                        await session.execute(
                            _SWEEPER_LOCK_RAW_EVENT_SKIP_LOCKED_SQL,
                            {"raw_event_id": rid},
                        )
                    ).mappings().first()
                    if locked_raw is None:
                        continue
                    fresh_job_rows = (
                        await session.execute(
                            _SWEEPER_FETCH_SINGLE_RAW_JOBS_SQL,
                            {"raw_event_id": rid},
                        )
                    ).mappings().all()
                    if not fresh_job_rows:
                        continue
                    fresh_snaps = [
                        JobStateSnapshot(
                            job_type=jr["job_type"],
                            state=jr["state"],
                            reason_code=jr["reason_code"],
                            event_ordinal=jr["event_ordinal"],
                        )
                        for jr in fresh_job_rows
                    ]
                    fresh_derived = derive_raw_event_state(fresh_snaps)
                    if not _raw_event_row_matches_derived(locked_raw, fresh_derived):
                        await session.execute(
                            _SWEEPER_UPDATE_RAW_EVENT_I5_SQL,
                            {
                                "raw_event_id": rid,
                                "derived_state": fresh_derived.derived_state,
                                "final_reason": fresh_derived.final_reason,
                                "succeeded_jobs_count": fresh_derived.succeeded_jobs_count,
                                "rejected_jobs_count": fresh_derived.rejected_jobs_count,
                                "cancelled_jobs_count": fresh_derived.cancelled_jobs_count,
                            },
                        )
                        i5_repaired_ids.append(rid)

    return SweeperBatchResult(
        timed_out_waiting=len(timed_out_ids),
        reconciled_waiting_raw_events=reconciled_waiting_count,
        i5_scanned_raw_events=i5_scanned,
        i5_repaired_raw_events=len(i5_repaired_ids),
        timed_out_job_ids=tuple(timed_out_ids),
        i5_repaired_raw_event_ids=tuple(i5_repaired_ids),
        i5_last_scanned_raw_event_id=i5_last_scanned_id,
    )


# =============================================================================
# 5. Read-Only Slice 4 Invariant Verifier (`I1`, `I2`, `I3`, `I5`)
# =============================================================================

_INVARIANT_I1_SQL = text(
    """
    SELECT COUNT(*)
    FROM public.raw_events re
    WHERE NOT EXISTS (
        SELECT 1
        FROM public.processing_jobs pj
        WHERE pj.raw_event_id = re.id
          AND pj.job_type = 'PARSE_RAW'
    )
    """
)

_INVARIANT_I2_SQL = text(
    """
    SELECT (
        (
            SELECT COUNT(*)
            FROM public.processing_jobs pj
            WHERE pj.state = 'RUNNING'
              AND (
                  SELECT COUNT(*)
                  FROM public.job_attempt_history jah
                  WHERE jah.job_id = pj.id
                    AND jah.outcome IS NULL
              ) <> 1
        )
        + (
            SELECT COUNT(*)
            FROM public.processing_jobs pj
            WHERE pj.state <> 'RUNNING'
              AND EXISTS (
                  SELECT 1
                  FROM public.job_attempt_history jah
                  WHERE jah.job_id = pj.id
                    AND jah.outcome IS NULL
              )
        )
        + (
            SELECT COUNT(*)
            FROM public.job_attempt_history jah
            JOIN public.processing_jobs pj ON pj.id = jah.job_id
            WHERE jah.outcome IS NULL
              AND pj.state = 'RUNNING'
              AND (
                  pj.attempt_no <> jah.attempt_no
                  OR pj.attempt_token IS DISTINCT FROM jah.attempt_token
              )
        )
    ) AS violations
    """
)

_INVARIANT_I3_SQL = text(
    """
    SELECT (
        (
            SELECT COUNT(*)
            FROM (
                SELECT raw_event_id
                FROM public.processing_jobs
                WHERE job_type = 'PARSE_RAW'
                GROUP BY raw_event_id
                HAVING COUNT(*) > 1
            ) dup_parse
        )
        + (
            SELECT COUNT(*)
            FROM (
                SELECT raw_event_id, event_ordinal
                FROM public.processing_jobs
                WHERE job_type = 'APPLY_EVENT'
                GROUP BY raw_event_id, event_ordinal
                HAVING COUNT(*) > 1
            ) dup_apply
        )
        + (
            SELECT COUNT(*)
            FROM public.processing_jobs
            WHERE (
                state = 'RUNNING'
                AND (attempt_token IS NULL OR locked_by IS NULL OR lease_expires_at IS NULL)
            )
            OR (
                state <> 'RUNNING'
                AND (attempt_token IS NOT NULL OR locked_by IS NOT NULL OR lease_expires_at IS NOT NULL)
            )
        )
        + (
            SELECT COUNT(*)
            FROM public.processing_jobs pj_parse
            WHERE pj_parse.job_type = 'PARSE_RAW'
              AND pj_parse.state = 'SUCCEEDED'
              AND NOT EXISTS (
                  SELECT 1
                  FROM public.processing_jobs pj_apply
                  WHERE pj_apply.raw_event_id = pj_parse.raw_event_id
                    AND pj_apply.job_type = 'APPLY_EVENT'
              )
        )
    ) AS violations
    """
)

_INVARIANT_ALL_RAW_EVENTS_SQL = text(
    """
    SELECT
        id,
        derived_state,
        final_reason,
        succeeded_jobs_count,
        rejected_jobs_count,
        cancelled_jobs_count
    FROM public.raw_events
    ORDER BY id ASC
    """
)

_INVARIANT_ALL_JOBS_FOR_I5_SQL = text(
    """
    SELECT raw_event_id, job_type, state, reason_code, event_ordinal
    FROM public.processing_jobs
    ORDER BY raw_event_id ASC, job_type ASC, event_ordinal ASC NULLS FIRST, id ASC
    """
)


async def check_slice4_invariants(
    queue_session_factory: async_sessionmaker[AsyncSession],
) -> Slice4InvariantCounts:
    """
    Verifies pipeline invariants `I1`, `I2`, `I3`, and `I5` inside a `READ ONLY` transaction
    under `ordura_worker_queue` (using strictly permitted non-payload, non-canonical columns).
    """
    async with queue_session_factory() as session:
        async with worker_rls_transaction(session, expected_role=WORKER_QUEUE_ROLE_NAME):
            await session.execute(text("SET TRANSACTION READ ONLY"))
            i1 = int((await session.execute(_INVARIANT_I1_SQL)).scalar_one())
            i2 = int((await session.execute(_INVARIANT_I2_SQL)).scalar_one())
            i3 = int((await session.execute(_INVARIANT_I3_SQL)).scalar_one())

            raw_rows = (await session.execute(_INVARIANT_ALL_RAW_EVENTS_SQL)).mappings().all()
            job_rows = (await session.execute(_INVARIANT_ALL_JOBS_FOR_I5_SQL)).mappings().all()

            jobs_by_raw: dict[uuid.UUID, list[JobStateSnapshot]] = defaultdict(list)
            for jr in job_rows:
                jobs_by_raw[uuid.UUID(str(jr["raw_event_id"]))].append(
                    JobStateSnapshot(
                        job_type=jr["job_type"],
                        state=jr["state"],
                        reason_code=jr["reason_code"],
                        event_ordinal=jr["event_ordinal"],
                    )
                )

            i5_drift = 0
            for rr in raw_rows:
                rid = uuid.UUID(str(rr["id"]))
                snaps = jobs_by_raw.get(rid)
                if not snaps:
                    i5_drift += 1
                    continue
                try:
                    expected = derive_raw_event_state(snaps)
                except ValueError:
                    i5_drift += 1
                    continue
                if not _raw_event_row_matches_derived(rr, expected):
                    i5_drift += 1

            return Slice4InvariantCounts(
                i1_raw_events_without_jobs=i1,
                i2_attempt_history_violations=i2,
                i3_job_structure_and_lease_violations=i3,
                i5_derived_state_drift_count=i5_drift,
            )


__all__ = [
    "REAPER_ADVISORY_LOCK_KEY",
    "ReaperBatchResult",
    "ReleaserBatchResult",
    "SweeperBatchResult",
    "Slice4InvariantCounts",
    "run_reaper_batch",
    "run_releaser_batch",
    "run_sweeper_batch",
    "check_slice4_invariants",
]
