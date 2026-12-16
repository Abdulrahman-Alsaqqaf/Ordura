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
import inspect
import logging
import re
import signal
from typing import Any, Awaitable, Callable, Optional, Sequence

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from backend.app.adapters.registry import DEFAULT_ADAPTER_REGISTRY, AdapterRegistry
from backend.app.core.config import Settings, resolve_validated_worker_settings
from backend.app.core.database import (
    initialize_worker_runtime_factories,
    reset_worker_engine_caches,
)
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
    MAX_RELEASER_GATEWAY_BATCH_SIZE,
    ReaperBatchResult,
    ReleaserBatchResult,
    ReleaserKeyCursor,
    SweeperBatchResult,
    run_reaper_batch,
    run_releaser_batch,
    run_sweeper_batch,
)

logger = logging.getLogger(__name__)

_PG_URI_CRED_RE = re.compile(
    r"(postgres(?:ql)?(?:\+asyncpg)?://[^:\s]+:)([^@\s]+)(@)",
    re.IGNORECASE,
)


def sanitize_worker_error(exc: BaseException) -> str:
    """Formats an exception message safely without leaking PostgreSQL DSNs or credentials."""
    raw = str(exc)
    redacted = _PG_URI_CRED_RE.sub(r"\1<REDACTED>\3", raw)
    if len(redacted) > 300:
        redacted = redacted[:297] + "..."
    return f"{type(exc).__name__}: {redacted}" if redacted else type(exc).__name__


def _extract_engine_from_factory(factory: Any) -> Optional[Any]:
    if factory is None:
        return None
    kw = getattr(factory, "kw", None)
    if isinstance(kw, dict):
        bound = kw.get("bind")
        if bound is not None and callable(getattr(bound, "dispose", None)):
            return bound
    return None


def _collect_unique_disposable_engines(*candidates: Any) -> tuple[Any, ...]:
    unique: list[Any] = []
    seen_ids: set[int] = set()
    for candidate in candidates:
        if candidate is None:
            continue
        if not callable(getattr(candidate, "dispose", None)):
            continue
        obj_id = id(candidate)
        if obj_id not in seen_ids:
            seen_ids.add(obj_id)
            unique.append(candidate)
    return tuple(unique)


def install_shutdown_signal_handlers(
    loop: asyncio.AbstractEventLoop,
    stop_event: asyncio.Event,
    *,
    signals_to_handle: Optional[Sequence[signal.Signals]] = None,
) -> Callable[[], None]:
    """
    Installs idempotent cross-platform `SIGINT`/`SIGTERM` shutdown handlers (`DEF-04`).

    - Uses `loop.add_signal_handler()` where supported (POSIX).
    - Falls back cleanly to `signal.signal()` + `loop.call_soon_threadsafe()` on platforms
      where `add_signal_handler` raises `NotImplementedError` (Windows).
    - Multiple identical or successive signals set `stop_event` once without duplicating cleanup.
    - Returns a restoration callback that unregisters/restores prior signal handlers cleanly.
    """
    if signals_to_handle is None:
        target_sigs: list[signal.Signals] = [signal.SIGINT]
        if hasattr(signal, "SIGTERM"):
            target_sigs.append(signal.SIGTERM)
    else:
        target_sigs = list(signals_to_handle)

    triggered = False

    def _trigger_stop(sig_name: str) -> None:
        nonlocal triggered
        if triggered or stop_event.is_set():
            return
        triggered = True
        logger.info("Worker received shutdown signal (%s); initiating graceful shutdown.", sig_name)
        stop_event.set()

    installed_loop_sigs: list[signal.Signals] = []
    previous_sync_handlers: list[tuple[signal.Signals, Any]] = []

    for sig in target_sigs:
        sig_name = sig.name
        try:
            loop.add_signal_handler(sig, _trigger_stop, sig_name)
            installed_loop_sigs.append(sig)
            continue
        except (NotImplementedError, RuntimeError, ValueError):
            pass

        try:
            prev = signal.getsignal(sig)

            def _sync_handler(_signum: int, _frame: Any, _name: str = sig_name) -> None:
                if loop.is_closed():
                    return
                try:
                    loop.call_soon_threadsafe(_trigger_stop, _name)
                except RuntimeError:
                    pass

            signal.signal(sig, _sync_handler)
            previous_sync_handlers.append((sig, prev))
        except (ValueError, OSError, RuntimeError):
            logger.debug("Unable to register signal handler for %s in current context.", sig_name)

    def _restore() -> None:
        for sig in installed_loop_sigs:
            try:
                loop.remove_signal_handler(sig)
            except (NotImplementedError, RuntimeError, ValueError):
                pass
        for sig, prev in previous_sync_handlers:
            try:
                signal.signal(sig, prev)
            except (ValueError, OSError, RuntimeError):
                pass

    return _restore


@dataclass(frozen=True)
class MaintenanceTickResult:
    """Deterministic result of running Reaper, Releaser, and Sweeper once."""

    reaper: ReaperBatchResult
    releaser: ReleaserBatchResult
    sweeper: SweeperBatchResult


class WorkerRuntime:
    """
    Standalone durable worker runtime (`Phase 2 — Slice 4`, hardened in `Pre-Phase 3 Slice 3`).

    Separates deterministic test-friendly execution (`run_worker_once`, `run_maintenance_once`)
    from continuous standalone operation (`run_worker_forever`), enforcing `LK-8`, `S4-D2`,
    `S4-D4`, cycle-level exception isolation with bounded backoff, and idempotent graceful
    shutdown with full `AsyncEngine` disposal (`DEF-04`).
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
        owned_engines: Optional[Sequence[Any]] = None,
        _owns_cached_factories: bool = False,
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
        self._owns_cached_factories: bool = bool(_owns_cached_factories)
        self._closed: bool = False
        self._close_lock: asyncio.Lock = asyncio.Lock()
        self._releaser_cursor: Optional[ReleaserKeyCursor] = None

        extracted = (
            _extract_engine_from_factory(queue_session_factory),
            heartbeat_autocommit_engine,
            _extract_engine_from_factory(parse_raw_session_factory),
            _extract_engine_from_factory(t2_session_factory),
            *(owned_engines or ()),
        )
        self._owned_engines: tuple[Any, ...] = _collect_unique_disposable_engines(*extracted)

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
            _owns_cached_factories=True,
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

    @property
    def owned_engines(self) -> tuple[Any, ...]:
        """Returns the deduplicated tuple of disposable engines owned by this runtime."""
        return self._owned_engines

    @property
    def is_closed(self) -> bool:
        return self._closed

    @property
    def releaser_cursor(self) -> Optional[ReleaserKeyCursor]:
        """Current in-memory round-robin keyset cursor for Releaser fairness (`DEF-05`)."""
        return self._releaser_cursor

    async def close(self) -> int:
        """
        Idempotently disposes every `AsyncEngine` owned by this `WorkerRuntime` (`DEF-04`).

        Safe to invoke multiple times (including upon duplicate shutdown signals): each owned
        engine is disposed at most once. Returns the number of engines disposed on this call.
        """
        async with self._close_lock:
            if self._closed:
                return 0
            self._closed = True
            disposed_count = 0
            for eng in self._owned_engines:
                try:
                    maybe_coro = eng.dispose()
                    if inspect.isawaitable(maybe_coro):
                        await maybe_coro
                    disposed_count += 1
                except Exception as exc:
                    logger.warning(
                        "Error disposing worker engine for '%s': %s",
                        self._worker_id,
                        sanitize_worker_error(exc),
                    )
            if self._owns_cached_factories:
                reset_worker_engine_caches()
            return disposed_count

    async def dispose(self) -> int:
        """Alias for `await close()`."""
        return await self.close()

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
        releaser_batch_size: int = MAX_RELEASER_GATEWAY_BATCH_SIZE,
        releaser_max_pages: int = 1,
        releaser_max_cycle_seconds: Optional[float] = None,
        sweeper_batch_size: int = 200,
        sweeper_i5_batch_size: int = 200,
        use_reaper_advisory_lock: bool = True,
    ) -> MaintenanceTickResult:
        """
        Executes one deterministic pass of Reaper, Releaser, and Sweeper.
        Persists `self._releaser_cursor` across ticks (`DEF-05`) so waiting keys beyond 200
        advance fairly across consecutive ticks without starving.
        """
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
            after_key=self._releaser_cursor,
            max_pages=releaser_max_pages,
            max_cycle_seconds=releaser_max_cycle_seconds,
        )
        self._releaser_cursor = releaser_res.last_scanned_key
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
                logger.warning(
                    "Maintenance loop '%s' error (worker=%s): %s",
                    name,
                    self._worker_id,
                    sanitize_worker_error(exc),
                )

    async def run_worker_forever(
        self,
        *,
        stop_event: Optional[asyncio.Event] = None,
        poll_interval_seconds: float = 0.25,
        enable_maintenance_loops: bool = True,
        shutdown_timeout_seconds: float = 30.0,
        error_backoff_base_seconds: float = 1.0,
        error_backoff_max_seconds: float = 30.0,
        dispose_on_exit: bool = False,
    ) -> None:
        """
        Continuous standalone worker loop (`Phase 2 — Slice 4`, hardened in `DEF-04`).

        Guarantees:
        - `S4-D4` Production Backoff Guard: accepts NO custom transient-retry backoff override
          parameter and fails closed if runtime holds any non-default backoff schedule.
        - Cycle-level exception isolation (`DEF-04`): catches unexpected `Exception` (NEVER
          `BaseException`; ALWAYS propagates `asyncio.CancelledError`), logs redacted context,
          applies bounded exponential backoff to prevent hot spinning, and continues to the
          next cycle.
        - Graceful shutdown (`DEF-04`): once `stop_event` is set, stops claiming new cycles,
          allows any in-flight cycle up to `shutdown_timeout_seconds` to finish cleanly before
          cancelling safely (leaving incomplete jobs for Lease/Reaper recovery — NEVER marking
          them `SUCCEEDED`), stops maintenance loops, and optionally disposes owned engines.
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
        if shutdown_timeout_seconds <= 0:
            raise ValueError(
                f"shutdown_timeout_seconds must be > 0, got {shutdown_timeout_seconds!r}."
            )
        if error_backoff_base_seconds <= 0:
            raise ValueError(
                f"error_backoff_base_seconds must be > 0, got {error_backoff_base_seconds!r}."
            )
        if error_backoff_max_seconds < error_backoff_base_seconds:
            raise ValueError(
                "error_backoff_max_seconds must be >= error_backoff_base_seconds."
            )

        effective_stop = stop_event if stop_event is not None else asyncio.Event()
        maintenance_tasks: list[asyncio.Task[None]] = []
        in_flight_task: Optional[asyncio.Task[Optional[DispatchResult]]] = None
        consecutive_errors = 0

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
            async def _releaser_step() -> None:
                res = await run_releaser_batch(
                    self._queue_session_factory,
                    batch_size=MAX_RELEASER_GATEWAY_BATCH_SIZE,
                    after_key=self._releaser_cursor,
                    max_pages=5,
                    max_cycle_seconds=5.0,
                )
                self._releaser_cursor = res.last_scanned_key

            maintenance_tasks.append(
                asyncio.create_task(
                    self._periodic_loop(
                        name="releaser",
                        interval_seconds=float(self._settings.WORKER_RELEASER_INTERVAL_SECONDS),
                        stop_event=effective_stop,
                        action=_releaser_step,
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
                in_flight_task = asyncio.create_task(
                    self.run_worker_once(),
                    name=f"ordura-cycle-{self._worker_id}",
                )
                stop_waiter = asyncio.create_task(effective_stop.wait())
                try:
                    done, _ = await asyncio.wait(
                        {in_flight_task, stop_waiter},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    if not stop_waiter.done():
                        stop_waiter.cancel()
                        await asyncio.gather(stop_waiter, return_exceptions=True)

                if in_flight_task not in done:
                    # Shutdown requested while a cycle is actively in-flight: allow graceful drain
                    try:
                        await asyncio.wait_for(
                            asyncio.shield(in_flight_task),
                            timeout=shutdown_timeout_seconds,
                        )
                    except asyncio.TimeoutError:
                        logger.warning(
                            "In-flight worker cycle did not finish within %.2fs shutdown timeout "
                            "(worker=%s); cancelling safely for Lease/Reaper recovery.",
                            shutdown_timeout_seconds,
                            self._worker_id,
                        )
                        in_flight_task.cancel()
                        await asyncio.gather(in_flight_task, return_exceptions=True)
                    except asyncio.CancelledError:
                        in_flight_task.cancel()
                        await asyncio.gather(in_flight_task, return_exceptions=True)
                        raise
                    except Exception as exc:
                        logger.error(
                            "In-flight worker cycle failed during shutdown (worker=%s): %s",
                            self._worker_id,
                            sanitize_worker_error(exc),
                        )
                    finally:
                        in_flight_task = None
                    break

                # In-flight cycle completed before stop signal
                try:
                    result = in_flight_task.result()
                    consecutive_errors = 0
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    consecutive_errors += 1
                    backoff_s = min(
                        error_backoff_max_seconds,
                        error_backoff_base_seconds * (2 ** (consecutive_errors - 1)),
                    )
                    logger.error(
                        "Unexpected worker cycle error (worker=%s, consecutive_errors=%d, "
                        "backoff=%.2fs): %s",
                        self._worker_id,
                        consecutive_errors,
                        backoff_s,
                        sanitize_worker_error(exc),
                    )
                    try:
                        await asyncio.wait_for(effective_stop.wait(), timeout=backoff_s)
                        break
                    except asyncio.TimeoutError:
                        continue
                finally:
                    in_flight_task = None

                if effective_stop.is_set():
                    break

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
            if in_flight_task is not None and not in_flight_task.done():
                in_flight_task.cancel()
                await asyncio.gather(in_flight_task, return_exceptions=True)
            for task in maintenance_tasks:
                if not task.done():
                    task.cancel()
            if maintenance_tasks:
                await asyncio.gather(*maintenance_tasks, return_exceptions=True)
            if dispose_on_exit:
                await self.close()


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
    shutdown_timeout_seconds: float = 30.0,
    error_backoff_base_seconds: float = 1.0,
    error_backoff_max_seconds: float = 30.0,
    dispose_on_exit: bool = False,
) -> None:
    """Top-level standalone continuous worker entrypoint."""
    await runtime.run_worker_forever(
        stop_event=stop_event,
        poll_interval_seconds=poll_interval_seconds,
        enable_maintenance_loops=enable_maintenance_loops,
        shutdown_timeout_seconds=shutdown_timeout_seconds,
        error_backoff_base_seconds=error_backoff_base_seconds,
        error_backoff_max_seconds=error_backoff_max_seconds,
        dispose_on_exit=dispose_on_exit,
    )


__all__ = [
    "MaintenanceTickResult",
    "WorkerRuntime",
    "build_worker_runtime",
    "install_shutdown_signal_handlers",
    "run_worker_once",
    "run_worker_forever",
    "sanitize_worker_error",
]
