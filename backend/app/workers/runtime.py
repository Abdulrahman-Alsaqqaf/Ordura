"""
ORDURA Standalone Durable Worker Runtime (Phase 2 — Slice 4).

Provides the independent worker runtime process entrypoints without FastAPI `BackgroundTasks`:
- `WorkerRuntime`: encapsulates validated `LK-8` settings, role-isolated factories,
  `JobDispatcher`, deterministic single-step `run_worker_once()`, deterministic single-step
  `run_maintenance_once()`, and standalone continuous `run_worker_forever()`.
- `build_worker_runtime()`: production-safe fail-closed factory enforcing `LK-8` + all 3
  dedicated worker DSNs (`F-14`) before creating any engine, with ZERO custom backoff override.
- `run_worker_once()` / `run_worker_forever()`: top-level convenience entrypoints matching
  Phase 2 Plan §7 Slice 4.

Security & Isolation Guardrails:
- NEVER executes `SET ROLE` or `SET LOCAL ROLE`.
- NEVER imports FastAPI `BackgroundTasks`, `ingest.py`, or `intake_service.py`.
- `S4-D2`: Claims ONLY `PARSE_RAW` jobs while `apply_event_handler is None`.
- `S4-D4`: `run_worker_forever()` accepts NO backoff override and fails closed if invoked
  on a runtime configured with any non-default backoff schedule.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
from typing import Awaitable, Callable, Optional, Sequence

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from backend.app.adapters.registry import DEFAULT_ADAPTER_REGISTRY, AdapterRegistry
from backend.app.core.config import Settings, resolve_validated_worker_settings
from backend.app.core.database import initialize_worker_runtime_factories
from backend.app.core.exceptions import ConfigurationError
from backend.app.workers.dispatcher import (
    ApplyEventHandler,
    DispatchResult,
    JobDispatcher,
    ParseRawHandler,
)
from backend.app.workers.lifecycle import (
    DEFAULT_TRANSIENT_BACKOFF_SECONDS,
    claim_next_job,
    validate_backoff_schedule,
)
from backend.app.workers.maintenance import (
    ReaperBatchResult,
    ReleaserBatchResult,
    SweeperBatchResult,
    run_reaper_batch,
    run_releaser_batch,
    run_sweeper_batch,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MaintenanceTickResult:
    """Deterministic result of running Reaper, Releaser, and Sweeper once."""

    reaper: ReaperBatchResult
    releaser: ReleaserBatchResult
    sweeper: SweeperBatchResult


class WorkerRuntime:
    """
    Standalone durable worker runtime (`Phase 2 — Slice 4`).

    Separates deterministic test-friendly execution (`run_worker_once`, `run_maintenance_once`)
    from continuous standalone operation (`run_worker_forever`), enforcing `LK-8`, `S4-D2`,
    and `S4-D4` fail-closed at startup.
    """

    def __init__(
        self,
        *,
        worker_id: str,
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
        cleaned_worker_id = worker_id.strip() if isinstance(worker_id, str) else ""
        if not cleaned_worker_id or len(cleaned_worker_id) > 128:
            raise ValueError("worker_id must be a non-empty string of length <= 128.")

        validated_cfg = resolve_validated_worker_settings(settings_obj=settings_obj)
        validated_backoff = validate_backoff_schedule(
            backoff_schedule_seconds,
            settings_obj=validated_cfg,
        )

        self._worker_id: str = cleaned_worker_id
        self._settings: Settings = validated_cfg
        self._backoff_schedule: tuple[int, int, int, int] = validated_backoff
        self._queue_session_factory = queue_session_factory
        self._heartbeat_engine = heartbeat_autocommit_engine
        self._parse_raw_session_factory = parse_raw_session_factory
        self._t2_session_factory = t2_session_factory
        self._dispatcher = JobDispatcher(
            queue_session_factory=queue_session_factory,
            heartbeat_autocommit_engine=heartbeat_autocommit_engine,
            parse_raw_session_factory=parse_raw_session_factory,
            t2_session_factory=t2_session_factory,
            settings_obj=validated_cfg,
            adapter_registry=adapter_registry,
            apply_event_handler=apply_event_handler,
            parse_raw_handler=parse_raw_handler,
            backoff_schedule_seconds=validated_backoff,
        )

    @classmethod
    def from_settings(
        cls,
        *,
        worker_id: str,
        settings_obj: Optional[Settings] = None,
        adapter_registry: AdapterRegistry = DEFAULT_ADAPTER_REGISTRY,
        apply_event_handler: Optional[ApplyEventHandler] = None,
        backoff_schedule_seconds: Optional[Sequence[int]] = None,
    ) -> "WorkerRuntime":
        """
        Fail-closed runtime bootstrap:
        1. Validates `LK-8` timing invariants and `S4-D4` backoff guard FIRST.
        2. Validates all 3 dedicated worker DSNs (`F-14`) via
           `initialize_worker_runtime_factories()` BEFORE constructing any engine.
        3. Wires the isolated session factories and autocommit heartbeat engine.
        """
        validated_cfg = resolve_validated_worker_settings(settings_obj=settings_obj)
        validated_backoff = validate_backoff_schedule(
            backoff_schedule_seconds,
            settings_obj=validated_cfg,
        )
        factories = initialize_worker_runtime_factories(settings_obj=validated_cfg)
        return cls(
            worker_id=worker_id,
            queue_session_factory=factories["queue_session_factory"],
            heartbeat_autocommit_engine=factories["heartbeat_autocommit_engine"],
            parse_raw_session_factory=factories["parse_raw_session_factory"],
            t2_session_factory=factories["t2_session_factory"],
            settings_obj=validated_cfg,
            adapter_registry=adapter_registry,
            apply_event_handler=apply_event_handler,
            backoff_schedule_seconds=validated_backoff,
        )

    @property
    def worker_id(self) -> str:
        return self._worker_id

    @property
    def settings(self) -> Settings:
        return self._settings

    @property
    def dispatcher(self) -> JobDispatcher:
        return self._dispatcher

    async def run_worker_once(self) -> Optional[DispatchResult]:
        """
        Deterministic single worker cycle (ZERO random sleep):
        1. Claims at most one ready job matching `dispatcher.supported_job_types`
           (`("PARSE_RAW",)` in Slice 4 — `S4-D2`).
        2. Dispatches the claimed job if one was found; returns `None` when queue is idle.
        """
        claimed = await claim_next_job(
            self._queue_session_factory,
            worker_id=self._worker_id,
            lease_seconds=self._settings.WORKER_LEASE_SECONDS,
            allowed_job_types=self._dispatcher.supported_job_types,
        )
        if claimed is None:
            return None
        return await self._dispatcher.dispatch_claimed_job(claimed)

    async def run_maintenance_once(
        self,
        *,
        reaper_batch_size: int = 100,
        releaser_batch_size: int = 200,
        sweeper_batch_size: int = 200,
        sweeper_i5_batch_size: int = 200,
        use_reaper_advisory_lock: bool = True,
    ) -> MaintenanceTickResult:
        """Executes one deterministic pass of Reaper, Releaser, and Sweeper."""
        reaper_res = await run_reaper_batch(
            self._queue_session_factory,
            batch_size=reaper_batch_size,
            use_advisory_lock=use_reaper_advisory_lock,
            backoff_schedule_seconds=self._backoff_schedule,
            settings_obj=self._settings,
        )
        releaser_res = await run_releaser_batch(
            self._queue_session_factory,
            batch_size=releaser_batch_size,
        )
        sweeper_res = await run_sweeper_batch(
            self._queue_session_factory,
            batch_size=sweeper_batch_size,
            i5_batch_size=sweeper_i5_batch_size,
        )
        return MaintenanceTickResult(
            reaper=reaper_res,
            releaser=releaser_res,
            sweeper=sweeper_res,
        )

    async def _periodic_loop(
        self,
        *,
        name: str,
        interval_seconds: float,
        stop_event: asyncio.Event,
        action: Callable[[], Awaitable[object]],
    ) -> None:
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
                return
            except asyncio.TimeoutError:
                pass
            if stop_event.is_set():
                return
            try:
                await action()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Maintenance loop '%s' error: %s", name, type(exc).__name__)

    async def run_worker_forever(
        self,
        *,
        stop_event: Optional[asyncio.Event] = None,
        poll_interval_seconds: float = 0.25,
        enable_maintenance_loops: bool = True,
    ) -> None:
        """
        Continuous standalone worker loop (`Phase 2 — Slice 4`).

        `S4-D4` Production Backoff Guard:
        - Accepts NO custom backoff schedule parameter.
        - Fails closed with `ConfigurationError` if the runtime holds any non-default
          backoff schedule (custom schedules are restricted strictly to deterministic
          `ENVIRONMENT='testing'` unit/integration calls).
        """
        if self._backoff_schedule != DEFAULT_TRANSIENT_BACKOFF_SECONDS:
            raise ConfigurationError(
                "FAIL-CLOSED BACKOFF GUARD (S4-D4): run_worker_forever() forbids non-default "
                "transient backoff schedules; production forever loop requires immutable "
                f"{DEFAULT_TRANSIENT_BACKOFF_SECONDS}.",
                reason_code="BACKOFF_OVERRIDE_FORBIDDEN_IN_FOREVER_LOOP",
            )
        if poll_interval_seconds <= 0:
            raise ValueError(
                f"poll_interval_seconds must be > 0, got {poll_interval_seconds!r}."
            )

        effective_stop = stop_event if stop_event is not None else asyncio.Event()
        maintenance_tasks: list[asyncio.Task[None]] = []

        if enable_maintenance_loops:
            maintenance_tasks.append(
                asyncio.create_task(
                    self._periodic_loop(
                        name="reaper",
                        interval_seconds=float(self._settings.WORKER_REAPER_INTERVAL_SECONDS),
                        stop_event=effective_stop,
                        action=lambda: run_reaper_batch(
                            self._queue_session_factory,
                            settings_obj=self._settings,
                        ),
                    ),
                    name=f"ordura-reaper-{self._worker_id}",
                )
            )
            maintenance_tasks.append(
                asyncio.create_task(
                    self._periodic_loop(
                        name="releaser",
                        interval_seconds=float(self._settings.WORKER_RELEASER_INTERVAL_SECONDS),
                        stop_event=effective_stop,
                        action=lambda: run_releaser_batch(self._queue_session_factory),
                    ),
                    name=f"ordura-releaser-{self._worker_id}",
                )
            )
            sweeper_i5_cursor: list[Optional[object]] = [None]
            sweeper_i5_page_size = 200

            async def _sweeper_step() -> None:
                res = await run_sweeper_batch(
                    self._queue_session_factory,
                    i5_batch_size=sweeper_i5_page_size,
                    i5_after_id=sweeper_i5_cursor[0],  # type: ignore[arg-type]
                )
                if res.i5_scanned_raw_events < sweeper_i5_page_size:
                    sweeper_i5_cursor[0] = None
                else:
                    sweeper_i5_cursor[0] = res.i5_last_scanned_raw_event_id

            maintenance_tasks.append(
                asyncio.create_task(
                    self._periodic_loop(
                        name="sweeper",
                        interval_seconds=float(self._settings.WORKER_SWEEPER_INTERVAL_SECONDS),
                        stop_event=effective_stop,
                        action=_sweeper_step,
                    ),
                    name=f"ordura-sweeper-{self._worker_id}",
                )
            )

        try:
            while not effective_stop.is_set():
                result = await self.run_worker_once()
                if result is None:
                    try:
                        await asyncio.wait_for(
                            effective_stop.wait(),
                            timeout=poll_interval_seconds,
                        )
                        break
                    except asyncio.TimeoutError:
                        continue
        finally:
            effective_stop.set()
            for task in maintenance_tasks:
                if not task.done():
                    task.cancel()
            if maintenance_tasks:
                await asyncio.gather(*maintenance_tasks, return_exceptions=True)


def build_worker_runtime(
    *,
    worker_id: str,
    settings_obj: Optional[Settings] = None,
    adapter_registry: AdapterRegistry = DEFAULT_ADAPTER_REGISTRY,
    apply_event_handler: Optional[ApplyEventHandler] = None,
) -> WorkerRuntime:
    """
    Production-safe runtime constructor (`LK-8` + `F-14` + `S4-D4`).
    Exposes zero backoff override knob; uses immutable `(60, 300, 1800, 7200)`.
    """
    return WorkerRuntime.from_settings(
        worker_id=worker_id,
        settings_obj=settings_obj,
        adapter_registry=adapter_registry,
        apply_event_handler=apply_event_handler,
    )


async def run_worker_once(runtime: WorkerRuntime) -> Optional[DispatchResult]:
    """Top-level deterministic single-cycle worker helper."""
    return await runtime.run_worker_once()


async def run_worker_forever(
    runtime: WorkerRuntime,
    *,
    stop_event: Optional[asyncio.Event] = None,
    poll_interval_seconds: float = 0.25,
    enable_maintenance_loops: bool = True,
) -> None:
    """Top-level standalone continuous worker entrypoint."""
    await runtime.run_worker_forever(
        stop_event=stop_event,
        poll_interval_seconds=poll_interval_seconds,
        enable_maintenance_loops=enable_maintenance_loops,
    )


__all__ = [
    "MaintenanceTickResult",
    "WorkerRuntime",
    "build_worker_runtime",
    "run_worker_once",
    "run_worker_forever",
]
