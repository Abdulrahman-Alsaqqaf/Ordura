"""
ORDURA Worker Job Dispatcher (Phase 2 — Slice 4).

Routes a claimed job (`ClaimedJob`) to its role-isolated processor while managing:
- Independent `AUTOCOMMIT` heartbeat (`HeartbeatLoop` on `heartbeat_autocommit_engine`, `LK-3`/`LK-4`)
- Hard per-job execution deadline (`WORKER_T2_DEADLINE_SECONDS = 45s`, `LK-8`)
- Fail-closed startup validation (`LK-8` timing invariants + `S4-D4` backoff guard)
- `S4-D2` Slice 4 claim scope (`("PARSE_RAW",)` when no `APPLY_EVENT` handler is wired)
- Clean separation between `LeaseLostRollbackSignal` (no `TF` call) and transient errors
  (`TransientProcessingError`, `asyncio.TimeoutError` -> `T2_DEADLINE`, `SQLAlchemyError` -> `TF`).

Security & Isolation Guardrails:
- NEVER executes `SET ROLE` or `SET LOCAL ROLE`.
- NEVER imports FastAPI `BackgroundTasks` or Intake API modules.
- NEVER silently accepts or mutates unregistered `APPLY_EVENT` jobs in Slice 4.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Literal, Optional, Sequence
import uuid

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from backend.app.adapters.registry import DEFAULT_ADAPTER_REGISTRY, AdapterRegistry
from backend.app.core.config import Settings, resolve_validated_worker_settings
from backend.app.core.exceptions import (
    LeaseLostRollbackSignal,
    TransientProcessingError,
)
from backend.app.schemas.common import JobType
from backend.app.workers.apply_event_processor import execute_apply_event
from backend.app.workers.lifecycle import (
    ClaimedJob,
    HeartbeatLoop,
    TransientFailureOutcome,
    classify_transient_db_reason,
    record_transient_failure,
    validate_backoff_schedule,
)
from backend.app.workers.parse_raw_processor import ParseRawResult, execute_parse_raw

ParseRawHandler = Callable[[ClaimedJob, Optional[asyncio.Event]], Awaitable[ParseRawResult]]
ApplyEventHandler = Callable[[ClaimedJob, Optional[asyncio.Event]], Awaitable[Any]]
DispatchOutcome = Literal["COMPLETED", "TRANSIENT_FAILURE", "LEASE_LOST"]


@dataclass(frozen=True)
class DispatchResult:
    """Immutable outcome returned by `JobDispatcher.dispatch_claimed_job()`."""

    job_id: uuid.UUID
    job_type: JobType
    outcome: DispatchOutcome
    parse_result: Optional[ParseRawResult] = None
    apply_result: Optional[Any] = None
    transient_outcome: Optional[TransientFailureOutcome] = None
    reason_code: Optional[str] = None
    beats_succeeded: int = 0


class JobDispatcher:
    """
    Coordinating dispatcher for durable PostgreSQL worker jobs (`Phase 2 — Slice 4`).

    - In Slice 4 (`apply_event_handler=None`), `supported_job_types` is strictly `("PARSE_RAW",)`
      (`S4-D2`), ensuring `TC` claims ONLY `PARSE_RAW` jobs until Slice 5 wires `APPLY_EVENT`.
    - Validates `LK-8` timing invariants and `S4-D4` backoff guard fail-closed in `__init__`.
    - Runs `HeartbeatLoop` on `heartbeat_autocommit_engine` and stops it unconditionally in
      `finally` / context-manager teardown.
    """

    def __init__(
        self,
        *,
        queue_session_factory: async_sessionmaker[AsyncSession],
        heartbeat_autocommit_engine: AsyncEngine,
        parse_raw_session_factory: async_sessionmaker[AsyncSession],
        t2_session_factory: Optional[async_sessionmaker[AsyncSession]] = None,
        settings_obj: Optional[Settings] = None,
        adapter_registry: AdapterRegistry = DEFAULT_ADAPTER_REGISTRY,
        apply_event_handler: Optional[ApplyEventHandler] = None,
        parse_raw_handler: Optional[ParseRawHandler] = None,
        backoff_schedule_seconds: Optional[Sequence[int]] = None,
    ) -> None:
        validated_cfg = resolve_validated_worker_settings(settings_obj=settings_obj)
        validated_backoff = validate_backoff_schedule(
            backoff_schedule_seconds,
            settings_obj=validated_cfg,
        )
        self._settings: Settings = validated_cfg
        self._backoff_schedule: tuple[int, int, int, int] = validated_backoff
        self._queue_session_factory = queue_session_factory
        self._heartbeat_engine = heartbeat_autocommit_engine
        self._parse_raw_session_factory = parse_raw_session_factory
        self._t2_session_factory = t2_session_factory
        self._adapter_registry = adapter_registry
        self._apply_event_handler = apply_event_handler
        self._parse_raw_handler = parse_raw_handler

    @property
    def settings(self) -> Settings:
        return self._settings

    @property
    def backoff_schedule_seconds(self) -> tuple[int, int, int, int]:
        return self._backoff_schedule

    @property
    def supported_job_types(self) -> tuple[JobType, ...]:
        """
        Returns claimable job types (`S4-D2`, `S5-D1`):
        - Without T2 wiring (`apply_event_handler is None and t2_session_factory is None`):
          `("PARSE_RAW",)` ONLY.
        - With T2 wiring (`t2_session_factory is not None` or `apply_event_handler is not None`):
          `("PARSE_RAW", "APPLY_EVENT")`.
        """
        if self._apply_event_handler is None and self._t2_session_factory is None:
            return ("PARSE_RAW",)
        return ("PARSE_RAW", "APPLY_EVENT")

    async def dispatch_claimed_job(self, job: ClaimedJob) -> DispatchResult:
        """
        Dispatches a claimed job under an active `HeartbeatLoop` and `WORKER_T2_DEADLINE_SECONDS`
        timeout budget (`45s` default).
        """
        if (
            job.job_type == "APPLY_EVENT"
            and self._apply_event_handler is None
            and self._t2_session_factory is None
        ):
            raise NotImplementedError(
                "APPLY_EVENT processing is not registered (S4-D2: provide t2_session_factory or apply_event_handler)."
            )
        if job.job_type not in ("PARSE_RAW", "APPLY_EVENT"):
            raise ValueError(f"Unsupported claimed job_type: {job.job_type!r}.")

        hb = HeartbeatLoop(
            self._heartbeat_engine,
            job_id=job.job_id,
            attempt_token=job.attempt_token,
            lease_seconds=self._settings.WORKER_LEASE_SECONDS,
            interval_seconds=self._settings.WORKER_HEARTBEAT_INTERVAL_SECONDS,
        )

        outcome: DispatchOutcome = "COMPLETED"
        parse_result: Optional[ParseRawResult] = None
        apply_result: Optional[Any] = None
        transient_outcome: Optional[TransientFailureOutcome] = None
        reason_code: Optional[str] = None
        transient_reason: Optional[str] = None

        async with hb:
            try:
                if job.job_type == "PARSE_RAW":
                    if self._parse_raw_handler is not None:
                        coro = self._parse_raw_handler(job, hb.lease_lost_event)
                    else:
                        coro = execute_parse_raw(
                            job,
                            parse_raw_session_factory=self._parse_raw_session_factory,
                            adapter_registry=self._adapter_registry,
                            lease_lost_event=hb.lease_lost_event,
                        )
                    parse_result = await asyncio.wait_for(
                        coro,
                        timeout=float(self._settings.WORKER_T2_DEADLINE_SECONDS),
                    )
                    reason_code = parse_result.reason_code
                else:
                    if self._apply_event_handler is not None:
                        apply_coro = self._apply_event_handler(job, hb.lease_lost_event)
                    elif self._t2_session_factory is not None:
                        apply_coro = execute_apply_event(
                            job,
                            t2_session_factory=self._t2_session_factory,
                            lease_lost_event=hb.lease_lost_event,
                        )
                    else:
                        raise NotImplementedError(
                            "APPLY_EVENT processing is not registered (S4-D2: provide t2_session_factory or apply_event_handler)."
                        )
                    apply_result = await asyncio.wait_for(
                        apply_coro,
                        timeout=float(self._settings.WORKER_T2_DEADLINE_SECONDS),
                    )
                    reason_code = getattr(apply_result, "reason_code", None)
            except LeaseLostRollbackSignal:
                outcome = "LEASE_LOST"
                reason_code = "LEASE_LOST"
            except asyncio.TimeoutError:
                if hb.lease_lost_event.is_set():
                    outcome = "LEASE_LOST"
                    reason_code = "LEASE_LOST"
                else:
                    transient_reason = "T2_DEADLINE"
            except TransientProcessingError as exc:
                if hb.lease_lost_event.is_set():
                    outcome = "LEASE_LOST"
                    reason_code = "LEASE_LOST"
                else:
                    transient_reason = exc.reason_code
            except SQLAlchemyError as exc:
                if hb.lease_lost_event.is_set():
                    outcome = "LEASE_LOST"
                    reason_code = "LEASE_LOST"
                else:
                    transient_reason = classify_transient_db_reason(exc)

        # Heartbeat is now stopped cleanly; record TF if a transient failure occurred
        if transient_reason is not None:
            transient_outcome = await record_transient_failure(
                self._queue_session_factory,
                job=job,
                reason_code=transient_reason,
                backoff_schedule_seconds=self._backoff_schedule,
                settings_obj=self._settings,
            )
            if transient_outcome.lease_lost:
                outcome = "LEASE_LOST"
                reason_code = "LEASE_LOST"
            else:
                outcome = "TRANSIENT_FAILURE"
                reason_code = transient_outcome.reason_code

        return DispatchResult(
            job_id=job.job_id,
            job_type=job.job_type,
            outcome=outcome,
            parse_result=parse_result,
            apply_result=apply_result,
            transient_outcome=transient_outcome,
            reason_code=reason_code,
            beats_succeeded=hb.beats_succeeded,
        )


__all__ = [
    "ParseRawHandler",
    "ApplyEventHandler",
    "DispatchOutcome",
    "DispatchResult",
    "JobDispatcher",
]
