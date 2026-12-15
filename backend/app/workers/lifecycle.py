"""
ORDURA Durable Worker Job Lifecycle Management (Phase 2 — Slice 4).

Implements the PostgreSQL-backed durable queue lifecycle primitives defined in:
- `ORDURA – Ingestion Pipeline v0.3.1.1` (§4.3 `derive`, §5 `TC`/`HB`/`TF`, §6 `LK-1..LK-8`)
- `ORDURA – Backend Architecture & Project Structure v0.1.2` (§5)
- `Migration 002` physical triggers, column-level privileges, and RLS policies
- Architect-approved Slice 4 decisions `S4-D1`, `S4-D2`, and `S4-D4`.

Security & Isolation Guardrails:
- NEVER executes `SET ROLE` or `SET LOCAL ROLE`.
- `ordura_worker_queue` column-level grants (`Migration 002 L1336–1395`):
  * `SELECT`: enumerates ONLY permitted columns (NEVER `SELECT *`, NEVER `raw_events.raw_payload`,
    NEVER `processing_jobs.canonical_event`; `SELECT` on `adapter_version` and `terminal_at` IS
    permitted by `Migration 002`).
  * `UPDATE`: touches ONLY permitted columns (NEVER `UPDATE` on `raw_events.adapter_version`,
    `processing_jobs.adapter_version`, or `processing_jobs.terminal_at`).
  * ZERO direct access to `source_configs` or the 5 `Order Core` tables.
- `ordura_worker_parse` holds `UPDATE(adapter_version)` on `raw_events` and `processing_jobs`
  (write-once from `NULL` per `trg_fn_raw_events_payload_guard` / `trg_fn_jobs_immutable_cols_guard`).
- All time comparisons use PostgreSQL `pg_catalog.clock_timestamp()` (`D15`).
- Production transient backoff schedule is strictly immutable `(60, 300, 1800, 7200)` seconds;
  test overrides fail closed outside `ENVIRONMENT == 'testing'` (`S4-D4`).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
import logging
import os
import time
from typing import Any, Callable, Optional, Sequence
import uuid

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from backend.app.core.config import (
    Settings,
    settings as default_settings,
    validate_environment_value,
)
from backend.app.core.exceptions import (
    ConfigurationError,
    LeaseLostRollbackSignal,
    TransientProcessingError,
)
from backend.app.core.rls import (
    WORKER_QUEUE_ROLE_NAME,
    worker_rls_transaction,
)
from backend.app.schemas.common import (
    AttemptOutcome,
    JobLastOutcome,
    JobState,
    JobType,
    RawEventDerivedState,
)

logger = logging.getLogger(__name__)

# =============================================================================
# 1. Immutable Lifecycle Constants (`Pipeline §6.4`, `LK-7`, `S4-D4`)
# =============================================================================

DEFAULT_TRANSIENT_BACKOFF_SECONDS: tuple[int, int, int, int] = (60, 300, 1800, 7200)
MAX_TRANSIENT_FAILED_ATTEMPTS: int = 5
VALID_JOB_TYPES: frozenset[str] = frozenset({"PARSE_RAW", "APPLY_EVENT"})
VALID_JOB_STATES: frozenset[str] = frozenset(
    {
        "QUEUED",
        "RUNNING",
        "WAITING_FOR_ORDER",
        "SUCCEEDED",
        "REJECTED",
        "NEEDS_REVIEW",
        "CANCELLED",
    }
)
NON_TERMINAL_APPLY_STATES: frozenset[str] = frozenset(
    {"QUEUED", "RUNNING", "WAITING_FOR_ORDER"}
)
TERMINAL_JOB_STATES: frozenset[str] = frozenset({"SUCCEEDED", "REJECTED", "CANCELLED"})


# =============================================================================
# 2. Immutable Lifecycle Value Objects
# =============================================================================


@dataclass(frozen=True)
class JobStateSnapshot:
    """Minimal immutable job snapshot consumed by pure `derive_raw_event_state()`."""

    job_type: JobType
    state: JobState
    reason_code: Optional[str] = None
    event_ordinal: Optional[int] = None


@dataclass(frozen=True)
class DerivedRawEventState:
    """Pure output of `derive_raw_event_state()` written under `L4` (`Pipeline §4.3`)."""

    derived_state: RawEventDerivedState
    final_reason: Optional[str]
    succeeded_jobs_count: int
    rejected_jobs_count: int
    cancelled_jobs_count: int


@dataclass(frozen=True)
class ClaimedJob:
    """Immutable descriptor of a job exclusively claimed by `TC` (`FOR UPDATE SKIP LOCKED`)."""

    job_id: uuid.UUID
    tenant_id: uuid.UUID
    source_id: uuid.UUID
    integration_id: uuid.UUID
    raw_event_id: uuid.UUID
    job_type: JobType
    event_ordinal: Optional[int]
    attempt_no: int
    failed_attempts: int
    replay_generation: int
    release_count: int
    attempt_token: uuid.UUID
    locked_by: str
    lease_expires_at: datetime
    attempt_id: uuid.UUID
    ordering_key: Optional[str] = None
    external_order_id: Optional[str] = None
    adapter_version: Optional[str] = None
    raw_received_at: Optional[datetime] = None


@dataclass(frozen=True)
class TransientFailureOutcome:
    """Structured result of `record_transient_failure()` (`TF`)."""

    applied: bool
    lease_lost: bool
    new_state: Optional[JobState]
    failed_attempts: Optional[int]
    reason_code: Optional[str]
    backoff_seconds: Optional[int]
    derived: Optional[DerivedRawEventState]


# =============================================================================
# 3. Pure Domain Functions (`derive_raw_event_state` & Backoff Guard)
# =============================================================================


def derive_raw_event_state(jobs: Sequence[JobStateSnapshot]) -> DerivedRawEventState:
    """
    Pure, deterministic state-derivation function for `public.raw_events`
    (`Ingestion Pipeline v0.3.1.1 §4.3`, `T26`, `S4-D1`).

    Strict 5-priority ordering (`NEEDS_REVIEW -> RECEIVED -> REJECTED -> PARSED -> SETTLED`):
    1. If ANY job (`PARSE_RAW` or `APPLY_EVENT`) is in `NEEDS_REVIEW` ->
       `derived_state = 'NEEDS_REVIEW'`, `final_reason = None`.
    2. Else if `PARSE_RAW` is missing or in `('QUEUED', 'RUNNING')` ->
       `derived_state = 'RECEIVED'`, `final_reason = None`.
    3. Else if `PARSE_RAW` is in `'REJECTED'` ->
       `derived_state = 'REJECTED'`, `final_reason = non-empty parse reason_code`
       (satisfying `ck_raw_events_final_reason_coupling`).
       Else if `PARSE_RAW` is in `'CANCELLED'` ->
       `derived_state = 'REJECTED'`, `final_reason = 'MANUALLY_CLOSED'`
       (`Pipeline §4.3`, with `cancelled_jobs_count = 1` when no `APPLY_EVENT` jobs exist).
    4. Fail-Closed TP Invariant: `PARSE_RAW == 'SUCCEEDED'` MUST have `>= 1` `APPLY_EVENT`
       job; `PARSE_RAW == 'SUCCEEDED'` with zero `APPLY_EVENT` jobs raises `ValueError`.
       If ANY `APPLY_EVENT` job is non-terminal (`QUEUED`, `RUNNING`, `WAITING_FOR_ORDER`) ->
       `derived_state = 'PARSED'`, `final_reason = None`.
    5. Else (`PARSE_RAW == 'SUCCEEDED'` and ALL `APPLY_EVENT` jobs are in terminal states
       `{SUCCEEDED, REJECTED, CANCELLED}`, INCLUDING when 100% of `APPLY_EVENT` jobs are
       `REJECTED` per `S4-D1`) ->
       `derived_state = 'SETTLED'`, `final_reason = None`.

    Job Counter Accounting (`S4-D1`):
    - When `APPLY_EVENT` jobs exist, counters reflect `APPLY_EVENT` terminal states
      (`SUCCEEDED`, `REJECTED`, `CANCELLED`).
    - When no `APPLY_EVENT` jobs exist (pre-parse, `T1r`/`TPr` parse rejection, or
      `PARSE_RAW = CANCELLED`), counters reflect `PARSE_RAW` `REJECTED`/`CANCELLED` counts
      (`succeeded_jobs_count = 0`).
    """
    if not jobs:
        raise ValueError("Cannot derive raw_event state from an empty job list (I1 violation).")

    parse_jobs: list[JobStateSnapshot] = []
    apply_jobs: list[JobStateSnapshot] = []
    for job in jobs:
        if job.job_type not in VALID_JOB_TYPES:
            raise ValueError(f"Unsupported job_type {job.job_type!r} in derive_raw_event_state.")
        if job.state not in VALID_JOB_STATES:
            raise ValueError(f"Unsupported job state {job.state!r} in derive_raw_event_state.")
        if job.job_type == "PARSE_RAW":
            parse_jobs.append(job)
        else:
            apply_jobs.append(job)

    if len(parse_jobs) > 1:
        raise ValueError(
            f"Invariant violation: expected at most 1 PARSE_RAW job, found {len(parse_jobs)}."
        )

    parse_job = parse_jobs[0] if parse_jobs else None

    if apply_jobs:
        succeeded_count = sum(1 for j in apply_jobs if j.state == "SUCCEEDED")
        rejected_count = sum(1 for j in apply_jobs if j.state == "REJECTED")
        cancelled_count = sum(1 for j in apply_jobs if j.state == "CANCELLED")
    else:
        succeeded_count = 0
        rejected_count = sum(1 for j in parse_jobs if j.state == "REJECTED")
        cancelled_count = sum(1 for j in parse_jobs if j.state == "CANCELLED")

    # Priority 1: NEEDS_REVIEW anywhere dominates
    if any(j.state == "NEEDS_REVIEW" for j in jobs):
        return DerivedRawEventState(
            derived_state="NEEDS_REVIEW",
            final_reason=None,
            succeeded_jobs_count=succeeded_count,
            rejected_jobs_count=rejected_count,
            cancelled_jobs_count=cancelled_count,
        )

    # Priority 2: RECEIVED while PARSE_RAW has not yet completed
    if parse_job is None or parse_job.state in ("QUEUED", "RUNNING"):
        return DerivedRawEventState(
            derived_state="RECEIVED",
            final_reason=None,
            succeeded_jobs_count=succeeded_count,
            rejected_jobs_count=rejected_count,
            cancelled_jobs_count=cancelled_count,
        )

    # Priority 3: REJECTED when PARSE_RAW was permanently rejected (`T1r` / `TPr`)
    # OR manually cancelled (`PARSE_RAW = CANCELLED -> REJECTED / MANUALLY_CLOSED`, `Pipeline §4.3`)
    if parse_job.state == "REJECTED":
        reason = (parse_job.reason_code or "").strip() or "PARSE_ERROR"
        return DerivedRawEventState(
            derived_state="REJECTED",
            final_reason=reason,
            succeeded_jobs_count=succeeded_count,
            rejected_jobs_count=rejected_count,
            cancelled_jobs_count=cancelled_count,
        )

    if parse_job.state == "CANCELLED":
        return DerivedRawEventState(
            derived_state="REJECTED",
            final_reason="MANUALLY_CLOSED",
            succeeded_jobs_count=succeeded_count,
            rejected_jobs_count=rejected_count,
            cancelled_jobs_count=cancelled_count,
        )

    if parse_job.state != "SUCCEEDED":
        raise ValueError(
            f"Invariant violation: invalid PARSE_RAW state {parse_job.state!r} in derive_raw_event_state."
        )

    # Fail-Closed TP Invariant: PARSE_RAW == 'SUCCEEDED' MUST have >= 1 APPLY_EVENT job
    if not apply_jobs:
        raise ValueError(
            "Invariant violation: PARSE_RAW is SUCCEEDED with zero APPLY_EVENT jobs "
            "(atomic TP requires at least one APPLY_EVENT job)."
        )

    # Priority 4: PARSED while any APPLY_EVENT is still non-terminal
    if any(j.state in NON_TERMINAL_APPLY_STATES for j in apply_jobs):
        return DerivedRawEventState(
            derived_state="PARSED",
            final_reason=None,
            succeeded_jobs_count=succeeded_count,
            rejected_jobs_count=rejected_count,
            cancelled_jobs_count=cancelled_count,
        )

    # Priority 5: SETTLED when PARSE_RAW == 'SUCCEEDED' and ALL APPLY_EVENT jobs are terminal
    # (`SUCCEEDED` / `REJECTED` / `CANCELLED`), including when 100% of APPLY_EVENT jobs are REJECTED (S4-D1).
    return DerivedRawEventState(
        derived_state="SETTLED",
        final_reason=None,
        succeeded_jobs_count=succeeded_count,
        rejected_jobs_count=rejected_count,
        cancelled_jobs_count=cancelled_count,
    )


def validate_backoff_schedule(
    backoff_schedule_seconds: Optional[Sequence[int]] = None,
    *,
    settings_obj: Optional[Settings] = None,
) -> tuple[int, int, int, int]:
    """
    Validates and returns the effective 4-step transient retry backoff schedule (`S4-D4`).

    Fail-Closed Production Guard:
    - Default schedule is strictly `(60, 300, 1800, 7200)` seconds (`1m, 5m, 30m, 2h`).
    - Any custom non-default schedule is permitted ONLY when `ENVIRONMENT == 'testing'`
      (checked via explicit `settings_obj` or live environment/settings). Attempting to
      override backoff in `production` or `development` raises `ConfigurationError`.
    """
    if backoff_schedule_seconds is None:
        return DEFAULT_TRANSIENT_BACKOFF_SECONDS

    if isinstance(backoff_schedule_seconds, (str, bytes)):
        raise ConfigurationError(
            "Backoff schedule must be a 4-element sequence of non-negative integers.",
            reason_code="INVALID_BACKOFF_SCHEDULE",
        )

    schedule = tuple(backoff_schedule_seconds)
    expected_len = MAX_TRANSIENT_FAILED_ATTEMPTS - 1
    if len(schedule) != expected_len:
        raise ConfigurationError(
            f"Backoff schedule must contain exactly {expected_len} integer delays, got {len(schedule)}.",
            reason_code="INVALID_BACKOFF_SCHEDULE",
        )
    for idx, val in enumerate(schedule):
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise ConfigurationError(
                f"Backoff schedule entry [{idx}] must be a non-negative integer, got {val!r}.",
                reason_code="INVALID_BACKOFF_SCHEDULE",
            )

    if schedule == DEFAULT_TRANSIENT_BACKOFF_SECONDS:
        return DEFAULT_TRANSIENT_BACKOFF_SECONDS

    # Non-default test override: strictly forbidden outside ENVIRONMENT == 'testing' (S4-D4)
    if settings_obj is not None:
        env_raw: Any = settings_obj.ENVIRONMENT
    elif "ENVIRONMENT" in os.environ:
        env_raw = os.environ.get("ENVIRONMENT")
    else:
        env_raw = default_settings.ENVIRONMENT

    try:
        effective_env = validate_environment_value(env_raw)
    except ValueError as exc:
        raise ConfigurationError(
            f"FAIL-CLOSED BACKOFF GUARD (S4-D4): {exc}",
            reason_code="BACKOFF_OVERRIDE_FORBIDDEN_OUTSIDE_TESTING",
        ) from exc

    if effective_env != "testing":
        raise ConfigurationError(
            "FAIL-CLOSED BACKOFF GUARD (S4-D4): Custom transient backoff schedules are strictly "
            f"forbidden outside ENVIRONMENT='testing' (got ENVIRONMENT={effective_env!r}).",
            reason_code="BACKOFF_OVERRIDE_FORBIDDEN_OUTSIDE_TESTING",
        )
    return schedule  # type: ignore[return-value]


def resolve_backoff_seconds(
    next_failed_attempts: int,
    *,
    backoff_schedule_seconds: Optional[Sequence[int]] = None,
    settings_obj: Optional[Settings] = None,
) -> int:
    """
    Returns the backoff delay (seconds) for `next_failed_attempts` in `{1, 2, 3, 4}`.
    Fails closed if `next_failed_attempts` is outside `1..4` (5th failure must go to `NEEDS_REVIEW`).
    """
    schedule = validate_backoff_schedule(
        backoff_schedule_seconds,
        settings_obj=settings_obj,
    )
    if (
        isinstance(next_failed_attempts, bool)
        or not isinstance(next_failed_attempts, int)
        or next_failed_attempts < 1
        or next_failed_attempts >= MAX_TRANSIENT_FAILED_ATTEMPTS
    ):
        raise ValueError(
            f"next_failed_attempts for retry backoff must be in 1..{MAX_TRANSIENT_FAILED_ATTEMPTS - 1}, "
            f"got {next_failed_attempts!r}."
        )
    return schedule[next_failed_attempts - 1]


def validate_allowed_job_types(
    allowed_job_types: Sequence[JobType],
) -> tuple[JobType, ...]:
    """Validates and normalizes `allowed_job_types` for `TC` claim filtering (`S4-D2`)."""
    if isinstance(allowed_job_types, (str, bytes)):
        raise ValueError("allowed_job_types must be a sequence of JobType values, not a bare string.")
    items = tuple(dict.fromkeys(allowed_job_types))
    if not items:
        raise ValueError("allowed_job_types must contain at least one supported job_type.")
    for jt in items:
        if jt not in VALID_JOB_TYPES:
            raise ValueError(f"Unsupported job_type in allowed_job_types: {jt!r}.")
    return items  # type: ignore[return-value]


def classify_transient_db_reason(exc: BaseException) -> str:
    """Maps transient PostgreSQL/asyncpg errors to deterministic `reason_code` strings."""
    msg = str(exc).lower()
    if "lock timeout" in msg or "55p03" in msg or "locknotavailable" in msg:
        return "LOCK_TIMEOUT"
    if "statement timeout" in msg or "57014" in msg or "querycanceled" in msg:
        return "STATEMENT_TIMEOUT"
    if "deadlock detected" in msg or "40p01" in msg:
        return "DEADLOCK_DETECTED"
    if "idle-in-transaction" in msg or "25p03" in msg:
        return "IDLE_IN_TX_TIMEOUT"
    return "DB_TRANSIENT_ERROR"


# =============================================================================
# 4. Shared Transaction Helpers: `L3 CAS`, Attempt Close & `L4` Reconciliation
# =============================================================================

_LOCK_RAW_EVENT_L4_SQL = text(
    """
    SELECT id
    FROM public.raw_events
    WHERE id = :raw_event_id
    FOR UPDATE
    """
)

_LOCK_RAW_EVENT_L4_TENANT_SQL = text(
    """
    SELECT id
    FROM public.raw_events
    WHERE id = :raw_event_id
      AND tenant_id = :tenant_id
    FOR UPDATE
    """
)

# Explicit column projection (NO `canonical_event`) so `ordura_worker_queue`,
# `ordura_worker_parse`, and `ordura_worker_apply` can all share `L4` safely.
_FETCH_JOBS_FOR_DERIVE_SQL = text(
    """
    SELECT job_type, state, reason_code, event_ordinal
    FROM public.processing_jobs
    WHERE raw_event_id = :raw_event_id
    ORDER BY job_type ASC, event_ordinal ASC NULLS FIRST, id ASC
    """
)

_UPDATE_RAW_EVENT_DERIVED_ONLY_SQL = text(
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

# Used ONLY by `ordura_worker_parse` (which holds `UPDATE(adapter_version)` privilege).
_UPDATE_RAW_EVENT_DERIVED_WITH_ADAPTER_VER_SQL = text(
    """
    UPDATE public.raw_events
    SET adapter_version = COALESCE(adapter_version, :adapter_version),
        derived_state = :derived_state,
        final_reason = :final_reason,
        succeeded_jobs_count = :succeeded_jobs_count,
        rejected_jobs_count = :rejected_jobs_count,
        cancelled_jobs_count = :cancelled_jobs_count
    WHERE id = :raw_event_id
    """
)

_CAS_TRANSITION_JOB_NO_ADAPTER_VER_SQL = text(
    """
    UPDATE public.processing_jobs
    SET state = :new_state,
        attempt_token = NULL,
        locked_by = NULL,
        lease_expires_at = NULL,
        last_outcome = :last_outcome,
        reason_code = :reason_code,
        terminal_at = CASE WHEN :is_terminal THEN pg_catalog.clock_timestamp() ELSE NULL END
    WHERE id = :job_id
      AND job_type = :job_type
      AND state = 'RUNNING'
      AND attempt_token = :attempt_token
      AND lease_expires_at > pg_catalog.clock_timestamp()
    RETURNING id
    """
)

_CAS_TRANSITION_JOB_WITH_ADAPTER_VER_SQL = text(
    """
    UPDATE public.processing_jobs
    SET state = :new_state,
        attempt_token = NULL,
        locked_by = NULL,
        lease_expires_at = NULL,
        adapter_version = COALESCE(adapter_version, :adapter_version),
        last_outcome = :last_outcome,
        reason_code = :reason_code,
        terminal_at = CASE WHEN :is_terminal THEN pg_catalog.clock_timestamp() ELSE NULL END
    WHERE id = :job_id
      AND job_type = :job_type
      AND state = 'RUNNING'
      AND attempt_token = :attempt_token
      AND lease_expires_at > pg_catalog.clock_timestamp()
    RETURNING id
    """
)

_CLOSE_JOB_ATTEMPT_SQL = text(
    """
    UPDATE public.job_attempt_history
    SET finished_at = pg_catalog.clock_timestamp(),
        outcome = :outcome,
        error_code = :error_code
    WHERE id = :attempt_id
      AND job_id = :job_id
      AND attempt_token = :attempt_token
      AND outcome IS NULL
    RETURNING id
    """
)


async def reconcile_raw_event_under_l4(
    session: AsyncSession,
    *,
    raw_event_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
    adapter_version: Optional[str] = None,
) -> DerivedRawEventState:
    """
    Acquires `L4` row lock on `public.raw_events` (`FOR UPDATE`), derives the authoritative
    state and job counters from all `processing_jobs` of `raw_event_id`, and updates
    `public.raw_events` inside the caller's active transaction.

    Note: Caller MUST already hold any required `L1`/`L2`/`L3` locks so global lock order
    `L1 -> L2 -> L3 -> L4` (`TX-3`) is strictly preserved.
    """
    if tenant_id is not None:
        lock_res = await session.execute(
            _LOCK_RAW_EVENT_L4_TENANT_SQL,
            {"raw_event_id": raw_event_id, "tenant_id": tenant_id},
        )
    else:
        lock_res = await session.execute(
            _LOCK_RAW_EVENT_L4_SQL,
            {"raw_event_id": raw_event_id},
        )

    locked_id = lock_res.scalar_one_or_none()
    if locked_id is None:
        raise RuntimeError(
            f"L4 reconciliation failed: raw_event {raw_event_id} not found or inaccessible under RLS."
        )

    rows = (
        await session.execute(_FETCH_JOBS_FOR_DERIVE_SQL, {"raw_event_id": raw_event_id})
    ).mappings().all()
    snapshots = [
        JobStateSnapshot(
            job_type=row["job_type"],
            state=row["state"],
            reason_code=row["reason_code"],
            event_ordinal=row["event_ordinal"],
        )
        for row in rows
    ]
    derived = derive_raw_event_state(snapshots)

    params: dict[str, Any] = {
        "raw_event_id": raw_event_id,
        "derived_state": derived.derived_state,
        "final_reason": derived.final_reason,
        "succeeded_jobs_count": derived.succeeded_jobs_count,
        "rejected_jobs_count": derived.rejected_jobs_count,
        "cancelled_jobs_count": derived.cancelled_jobs_count,
    }
    if adapter_version is not None:
        params["adapter_version"] = adapter_version
        await session.execute(_UPDATE_RAW_EVENT_DERIVED_WITH_ADAPTER_VER_SQL, params)
    else:
        await session.execute(_UPDATE_RAW_EVENT_DERIVED_ONLY_SQL, params)

    return derived


async def cas_transition_running_job(
    session: AsyncSession,
    *,
    job_id: uuid.UUID,
    job_type: JobType,
    attempt_token: uuid.UUID,
    new_state: JobState,
    last_outcome: JobLastOutcome,
    reason_code: Optional[str] = None,
    adapter_version: Optional[str] = None,
) -> None:
    """
    Executes final `L3 CAS / Fencing` transition out of `RUNNING` (`LK-2`).

    Requires `ordura.active_attempt_token` to be set locally in the current transaction.
    Raises `LeaseLostRollbackSignal` if 0 rows matched (meaning the lease expired or was
    reaped by another worker), triggering full transaction `ROLLBACK`.
    """
    is_terminal = new_state in TERMINAL_JOB_STATES
    params: dict[str, Any] = {
        "job_id": job_id,
        "job_type": job_type,
        "attempt_token": attempt_token,
        "new_state": new_state,
        "last_outcome": last_outcome,
        "reason_code": reason_code,
        "is_terminal": is_terminal,
    }
    if adapter_version is not None:
        params["adapter_version"] = adapter_version
        res = await session.execute(_CAS_TRANSITION_JOB_WITH_ADAPTER_VER_SQL, params)
    else:
        res = await session.execute(_CAS_TRANSITION_JOB_NO_ADAPTER_VER_SQL, params)

    if res.scalar_one_or_none() is None:
        raise LeaseLostRollbackSignal(
            f"LK-2 Fencing CAS affected 0 rows for job {job_id} ({job_type} -> {new_state}).",
            reason_code="LEASE_LOST",
            details={"job_id": str(job_id), "target_state": new_state},
        )


async def close_job_attempt(
    session: AsyncSession,
    *,
    attempt_id: uuid.UUID,
    job_id: uuid.UUID,
    attempt_token: uuid.UUID,
    outcome: AttemptOutcome,
    error_code: Optional[str] = None,
) -> uuid.UUID:
    """
    Closes an open `job_attempt_history` row once (`Write-Once UPDATE`, `IDM-6`, `I2`).

    Fail-Closed Guarantee:
    If 0 rows matched (attempt row missing, already closed, or mismatched `(job_id, attempt_token)`),
    raises `RuntimeError` immediately so the enclosing transaction rolls back completely and no
    partial `processing_jobs` transition out of `RUNNING` can commit with an unclosed attempt.
    """
    res = await session.execute(
        _CLOSE_JOB_ATTEMPT_SQL,
        {
            "attempt_id": attempt_id,
            "job_id": job_id,
            "attempt_token": attempt_token,
            "outcome": outcome,
            "error_code": error_code,
        },
    )
    closed_id = res.scalar_one_or_none()
    if closed_id is None:
        raise RuntimeError(
            f"FAIL-CLOSED ATTEMPT CLOSE (I2): Expected to close open job_attempt_history row "
            f"{attempt_id} for job {job_id} with outcome={outcome!r}, but 0 rows matched."
        )
    return uuid.UUID(str(closed_id))


# =============================================================================
# 5. Claim Transaction (`TC`) — `ordura_worker_queue`
# =============================================================================

# Explicit non-canonical_event column projection respecting `ordura_worker_queue` column grants
_CLAIM_SELECT_NEXT_JOB_SQL = text(
    """
    SELECT
        id,
        tenant_id,
        source_id,
        integration_id,
        raw_event_id,
        job_type,
        event_ordinal,
        attempt_no,
        failed_attempts,
        replay_generation,
        release_count,
        ordering_key,
        external_order_id,
        adapter_version
    FROM public.processing_jobs
    WHERE state = 'QUEUED'
      AND run_at <= pg_catalog.clock_timestamp()
      AND job_type IN :allowed_job_types
    ORDER BY run_at ASC, id ASC
    FOR UPDATE SKIP LOCKED
    LIMIT 1
    """
).bindparams(bindparam("allowed_job_types", expanding=True))

_CLAIM_UPDATE_RUNNING_SQL = text(
    """
    UPDATE public.processing_jobs pj
    SET state = 'RUNNING',
        attempt_no = pj.attempt_no + 1,
        attempt_token = :attempt_token,
        locked_by = :worker_id,
        lease_expires_at = pg_catalog.clock_timestamp() + make_interval(secs => :lease_seconds)
    FROM public.raw_events re
    WHERE pj.id = :job_id
      AND pj.state = 'QUEUED'
      AND pj.run_at <= pg_catalog.clock_timestamp()
      AND re.id = pj.raw_event_id
      AND re.tenant_id = pj.tenant_id
    RETURNING pj.attempt_no, pj.lease_expires_at, re.received_at AS raw_received_at
    """
)

_CLAIM_INSERT_ATTEMPT_SQL = text(
    """
    INSERT INTO public.job_attempt_history (
        tenant_id,
        job_id,
        attempt_no,
        attempt_token,
        worker_id
    ) VALUES (
        :tenant_id,
        :job_id,
        :attempt_no,
        :attempt_token,
        :worker_id
    )
    RETURNING id
    """
)


async def claim_next_job(
    queue_session_factory: async_sessionmaker[AsyncSession],
    *,
    worker_id: str,
    lease_seconds: int = 60,
    allowed_job_types: Sequence[JobType] = ("PARSE_RAW",),
) -> Optional[ClaimedJob]:
    """
    Executes short atomic claim transaction `TC` under `ordura_worker_queue` (`LK-1`, `S4-D2`):
    1. Selects at most one ready `QUEUED` job matching `allowed_job_types` using
       `FOR UPDATE SKIP LOCKED` ordered by `(run_at ASC, id ASC)`.
    2. Transitions it to `RUNNING` with a fresh `attempt_token` and `lease_expires_at`
       computed via `pg_catalog.clock_timestamp()`.
    3. Inserts the matching open `job_attempt_history` row.
    4. Commits immediately before returning so no DB lock is held during processing.
    """
    cleaned_worker_id = worker_id.strip() if isinstance(worker_id, str) else ""
    if not cleaned_worker_id or len(cleaned_worker_id) > 128:
        raise ValueError("worker_id must be a non-empty string of length <= 128.")
    if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or lease_seconds < 1:
        raise ValueError(f"lease_seconds must be a positive integer, got {lease_seconds!r}.")
    validated_types = validate_allowed_job_types(allowed_job_types)

    async with queue_session_factory() as session:
        async with worker_rls_transaction(session, expected_role=WORKER_QUEUE_ROLE_NAME):
            row = (
                await session.execute(
                    _CLAIM_SELECT_NEXT_JOB_SQL,
                    {"allowed_job_types": list(validated_types)},
                )
            ).mappings().first()
            if row is None:
                return None

            job_id = uuid.UUID(str(row["id"]))
            tenant_id = uuid.UUID(str(row["tenant_id"]))
            source_id = uuid.UUID(str(row["source_id"]))
            integration_id = uuid.UUID(str(row["integration_id"]))
            raw_event_id = uuid.UUID(str(row["raw_event_id"]))
            attempt_token = uuid.uuid4()

            updated = (
                await session.execute(
                    _CLAIM_UPDATE_RUNNING_SQL,
                    {
                        "job_id": job_id,
                        "attempt_token": attempt_token,
                        "worker_id": cleaned_worker_id,
                        "lease_seconds": lease_seconds,
                    },
                )
            ).mappings().first()
            if updated is None:
                raise RuntimeError(
                    f"FAIL-CLOSED CLAIM (S5-D2): Locked QUEUED job {job_id} "
                    f"(raw_event_id={raw_event_id}, tenant_id={tenant_id}) updated 0 rows "
                    "because no matching public.raw_events row was found for (raw_event_id, tenant_id)."
                )

            new_attempt_no = int(updated["attempt_no"])
            lease_expires_at = updated["lease_expires_at"]
            raw_received_at = updated.get("raw_received_at")

            attempt_id = uuid.UUID(
                str(
                    (
                        await session.execute(
                            _CLAIM_INSERT_ATTEMPT_SQL,
                            {
                                "tenant_id": tenant_id,
                                "job_id": job_id,
                                "attempt_no": new_attempt_no,
                                "attempt_token": attempt_token,
                                "worker_id": cleaned_worker_id,
                            },
                        )
                    ).scalar_one()
                )
            )

            return ClaimedJob(
                job_id=job_id,
                tenant_id=tenant_id,
                source_id=source_id,
                integration_id=integration_id,
                raw_event_id=raw_event_id,
                job_type=row["job_type"],
                event_ordinal=row["event_ordinal"],
                attempt_no=new_attempt_no,
                failed_attempts=int(row["failed_attempts"]),
                replay_generation=int(row["replay_generation"]),
                release_count=int(row["release_count"]),
                attempt_token=attempt_token,
                locked_by=cleaned_worker_id,
                lease_expires_at=lease_expires_at,
                attempt_id=attempt_id,
                ordering_key=row["ordering_key"],
                external_order_id=row["external_order_id"],
                adapter_version=row["adapter_version"],
                raw_received_at=raw_received_at,
            )


# =============================================================================
# 6. Independent Autocommit Heartbeat (`HB`) — `LK-3`, `LK-4`
# =============================================================================

# Strictly extends ONLY `lease_expires_at` (`trg_fn_jobs_state_transition_guard` L901-L923).
# `GREATEST(..., lease_expires_at + 1ms)` guarantees `NEW.lease_expires_at > OLD.lease_expires_at`
# while the `WHERE lease_expires_at > clock_timestamp()` predicate guarantees LK-4 never revives
# an expired lease.
_HEARTBEAT_EXTEND_SQL = text(
    """
    UPDATE public.processing_jobs
    SET lease_expires_at = GREATEST(
            pg_catalog.clock_timestamp() + make_interval(secs => :lease_seconds),
            lease_expires_at + interval '1 millisecond'
        )
    WHERE id = :job_id
      AND state = 'RUNNING'
      AND attempt_token = :attempt_token
      AND lease_expires_at > pg_catalog.clock_timestamp()
    RETURNING lease_expires_at
    """
)


async def send_heartbeat_once(
    heartbeat_engine: AsyncEngine,
    *,
    job_id: uuid.UUID,
    attempt_token: uuid.UUID,
    lease_seconds: int,
) -> Optional[datetime]:
    """
    Executes a single independent `AUTOCOMMIT` lease-extension statement (`HB`, `LK-3`/`LK-4`).

    Returns the extended `lease_expires_at` on success, or `None` when 0 rows matched
    (indicating the lease expired, was reaped, or was superseded).
    """
    if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or lease_seconds < 1:
        raise ValueError(f"lease_seconds must be a positive integer, got {lease_seconds!r}.")

    async with heartbeat_engine.connect() as conn:
        result = await conn.execute(
            _HEARTBEAT_EXTEND_SQL,
            {
                "job_id": job_id,
                "attempt_token": attempt_token,
                "lease_seconds": lease_seconds,
            },
        )
        return result.scalar_one_or_none()


class HeartbeatLoop:
    """
    Managed background heartbeat loop running on `heartbeat_autocommit_engine` (`LK-3`, `LK-4`).

    Signals `lease_lost_event` immediately when:
    - PostgreSQL returns 0 rows (lease expired / reaped / token mismatch), OR
    - Local heartbeat renewal fails continuously past the local lease expiry budget.
    """

    def __init__(
        self,
        heartbeat_engine: AsyncEngine,
        *,
        job_id: uuid.UUID,
        attempt_token: uuid.UUID,
        lease_seconds: int,
        interval_seconds: float,
        monotonic_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if lease_seconds < 1:
            raise ValueError(f"lease_seconds must be >= 1, got {lease_seconds!r}.")
        if interval_seconds <= 0:
            raise ValueError(f"interval_seconds must be > 0, got {interval_seconds!r}.")
        self._engine = heartbeat_engine
        self._job_id = job_id
        self._attempt_token = attempt_token
        self._lease_seconds = lease_seconds
        self._interval_seconds = float(interval_seconds)
        self._clock = monotonic_clock
        self.lease_lost_event: asyncio.Event = asyncio.Event()
        self._stop_event: asyncio.Event = asyncio.Event()
        self._task: Optional[asyncio.Task[None]] = None
        self.beats_succeeded: int = 0
        self.last_confirmed_lease_expires_at: Optional[datetime] = None

    def start(self) -> None:
        if self._task is not None:
            return
        self._task = asyncio.create_task(self._run(), name=f"ordura-hb-{self._job_id}")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is None:
            return
        task = self._task
        self._task = None
        if not task.done():
            task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            if not task.done():
                task.cancel()
                try:
                    await asyncio.shield(task)
                except BaseException:
                    pass
                raise

    async def __aenter__(self) -> "HeartbeatLoop":
        self.start()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.stop()

    async def _run(self) -> None:
        last_confirmed_mono = self._clock()
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._interval_seconds)
                return
            except asyncio.TimeoutError:
                pass

            if self._stop_event.is_set():
                return

            try:
                new_exp = await send_heartbeat_once(
                    self._engine,
                    job_id=self._job_id,
                    attempt_token=self._attempt_token,
                    lease_seconds=self._lease_seconds,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Heartbeat renewal error for job %s: %s",
                    self._job_id,
                    type(exc).__name__,
                )
                if (self._clock() - last_confirmed_mono) >= float(self._lease_seconds):
                    self.lease_lost_event.set()
                    return
                continue

            if new_exp is None:
                self.lease_lost_event.set()
                return

            self.beats_succeeded += 1
            self.last_confirmed_lease_expires_at = new_exp
            last_confirmed_mono = self._clock()


# =============================================================================
# 7. Transient Failure & Backoff Transaction (`TF`) — `ordura_worker_queue`
# =============================================================================

_TF_LOCK_RUNNING_JOB_SQL = text(
    """
    SELECT id, raw_event_id, failed_attempts
    FROM public.processing_jobs
    WHERE id = :job_id
      AND state = 'RUNNING'
      AND attempt_token = :attempt_token
      AND lease_expires_at > pg_catalog.clock_timestamp()
    FOR UPDATE
    """
)

_TF_REQUEUE_JOB_SQL = text(
    """
    UPDATE public.processing_jobs
    SET state = 'QUEUED',
        failed_attempts = :next_failed_attempts,
        attempt_token = NULL,
        locked_by = NULL,
        lease_expires_at = NULL,
        last_outcome = 'TRANSIENT_ERROR',
        reason_code = :reason_code,
        run_at = pg_catalog.clock_timestamp() + make_interval(secs => :backoff_seconds)
    WHERE id = :job_id
      AND state = 'RUNNING'
      AND attempt_token = :attempt_token
      AND lease_expires_at > pg_catalog.clock_timestamp()
    RETURNING id
    """
)

_TF_EXHAUST_JOB_SQL = text(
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
      AND attempt_token = :attempt_token
      AND lease_expires_at > pg_catalog.clock_timestamp()
    RETURNING id
    """
)


async def record_transient_failure(
    queue_session_factory: async_sessionmaker[AsyncSession],
    *,
    job: ClaimedJob,
    reason_code: str = "TRANSIENT_ERROR",
    backoff_schedule_seconds: Optional[Sequence[int]] = None,
    settings_obj: Optional[Settings] = None,
) -> TransientFailureOutcome:
    """
    Executes `TF` on `queue_session_factory` (`ordura_worker_queue`, `LK-7`, `S4-D4`):
    - Enforces `S4-D4` fail-closed backoff validation BEFORE opening any DB session.
    - Injects `SET LOCAL ordura.active_attempt_token = str(job.attempt_token)`.
    - If `failed_attempts + 1 < 5`: requeues (`QUEUED`) with backoff (`1m, 5m, 30m, 2h`),
      `last_outcome = 'TRANSIENT_ERROR'`, and closes attempt with `outcome = 'TRANSIENT_ERROR'`.
    - If `failed_attempts + 1 == 5`: transitions job to `NEEDS_REVIEW / RETRIES_EXHAUSTED`
      while closing `job_attempt_history` with `outcome = 'TRANSIENT_ERROR'` (required by
      `jah_worker_queue_close_update_rls` in `Migration 002`).
    - Reconciles `raw_events` under `L4` and commits.
    - If lease already expired / reaped (`0 rows`), performs no write and returns `lease_lost=True`.
    """
    cleaned_reason = (reason_code or "TRANSIENT_ERROR").strip()[:64] or "TRANSIENT_ERROR"
    if cleaned_reason == "LEASE_EXPIRED":
        # `LEASE_EXPIRED` on RUNNING->QUEUED is reserved strictly for Reaper on expired leases
        cleaned_reason = "TRANSIENT_ERROR"

    validated_schedule = validate_backoff_schedule(
        backoff_schedule_seconds,
        settings_obj=settings_obj,
    )

    async with queue_session_factory() as session:
        try:
            async with worker_rls_transaction(
                session,
                expected_role=WORKER_QUEUE_ROLE_NAME,
                active_attempt_token=job.attempt_token,
            ):
                locked = (
                    await session.execute(
                        _TF_LOCK_RUNNING_JOB_SQL,
                        {
                            "job_id": job.job_id,
                            "attempt_token": job.attempt_token,
                        },
                    )
                ).mappings().first()
                if locked is None:
                    return TransientFailureOutcome(
                        applied=False,
                        lease_lost=True,
                        new_state=None,
                        failed_attempts=None,
                        reason_code=None,
                        backoff_seconds=None,
                        derived=None,
                    )

                next_failed = int(locked["failed_attempts"]) + 1
                if next_failed < MAX_TRANSIENT_FAILED_ATTEMPTS:
                    delay_s = validated_schedule[next_failed - 1]
                    upd = await session.execute(
                        _TF_REQUEUE_JOB_SQL,
                        {
                            "job_id": job.job_id,
                            "attempt_token": job.attempt_token,
                            "next_failed_attempts": next_failed,
                            "reason_code": cleaned_reason,
                            "backoff_seconds": delay_s,
                        },
                    )
                    new_state: JobState = "QUEUED"
                    effective_reason = cleaned_reason
                    effective_delay: Optional[int] = delay_s
                else:
                    upd = await session.execute(
                        _TF_EXHAUST_JOB_SQL,
                        {
                            "job_id": job.job_id,
                            "attempt_token": job.attempt_token,
                        },
                    )
                    new_state = "NEEDS_REVIEW"
                    effective_reason = "RETRIES_EXHAUSTED"
                    effective_delay = None
                    next_failed = MAX_TRANSIENT_FAILED_ATTEMPTS

                if upd.scalar_one_or_none() is None:
                    raise LeaseLostRollbackSignal(
                        f"TF CAS lost lease for job {job.job_id}.",
                        reason_code="LEASE_LOST",
                    )

                await close_job_attempt(
                    session,
                    attempt_id=job.attempt_id,
                    job_id=job.job_id,
                    attempt_token=job.attempt_token,
                    outcome="TRANSIENT_ERROR",
                    error_code=cleaned_reason,
                )
                derived = await reconcile_raw_event_under_l4(
                    session,
                    raw_event_id=job.raw_event_id,
                )

                return TransientFailureOutcome(
                    applied=True,
                    lease_lost=False,
                    new_state=new_state,
                    failed_attempts=next_failed,
                    reason_code=effective_reason,
                    backoff_seconds=effective_delay,
                    derived=derived,
                )
        except LeaseLostRollbackSignal:
            return TransientFailureOutcome(
                applied=False,
                lease_lost=True,
                new_state=None,
                failed_attempts=None,
                reason_code=None,
                backoff_seconds=None,
                derived=None,
            )


__all__ = [
    "DEFAULT_TRANSIENT_BACKOFF_SECONDS",
    "MAX_TRANSIENT_FAILED_ATTEMPTS",
    "VALID_JOB_TYPES",
    "VALID_JOB_STATES",
    "NON_TERMINAL_APPLY_STATES",
    "TERMINAL_JOB_STATES",
    "JobStateSnapshot",
    "DerivedRawEventState",
    "ClaimedJob",
    "TransientFailureOutcome",
    "derive_raw_event_state",
    "validate_backoff_schedule",
    "resolve_backoff_seconds",
    "validate_allowed_job_types",
    "classify_transient_db_reason",
    "reconcile_raw_event_under_l4",
    "cas_transition_running_job",
    "close_job_attempt",
    "claim_next_job",
    "send_heartbeat_once",
    "HeartbeatLoop",
    "record_transient_failure",
]
