"""Opt-in lifespan integration for the two standalone worker loops."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import uuid4

from backend.app.core.config import Settings
from backend.app.workers.outbound_sync_worker import run_outbound_forever
from backend.app.workers.runtime import WorkerRuntime

logger = logging.getLogger(__name__)


async def _supervise(
    name: str,
    run: Callable[[], Awaitable[None]],
    stop: asyncio.Event,
) -> None:
    while not stop.is_set():
        try:
            await run()
        except Exception:
            # A database or partner exception may contain connection details.
            logger.error("Embedded %s worker exited with an error", name)
        else:
            if not stop.is_set():
                logger.error("Embedded %s worker exited unexpectedly", name)
        try:
            await asyncio.wait_for(stop.wait(), timeout=5)
        except TimeoutError:
            pass


@asynccontextmanager
async def embedded_workers(settings: Settings):
    stop = asyncio.Event()
    worker_id = f"embedded-{uuid4().hex[:12]}"
    # Validates LK-8 and all three worker URLs before scheduling either loop.
    runtime = WorkerRuntime.from_settings(worker_id=worker_id, settings_obj=settings)
    from backend.app.services.settlement_automation import run_forever
    tasks = (
        asyncio.create_task(
            _supervise("settlements", lambda: run_forever(stop), stop),
            name="ordura-settlements",
        ),
        asyncio.create_task(
            _supervise(
                "ingestion",
                lambda: runtime.run_worker_forever(
                    stop_event=stop, poll_interval_seconds=1, shutdown_timeout_seconds=15
                ),
                stop,
            ),
            name="ordura-ingestion",
        ),
        asyncio.create_task(
            _supervise(
                "outbound sync",
                lambda: run_outbound_forever(
                    worker_id=worker_id,
                    poll_interval=1,
                    stop_event=stop,
                    settings_obj=settings,
                ),
                stop,
            ),
            name="ordura-outbound-sync",
        ),
    )
    try:
        yield
    finally:
        stop.set()
        try:
            await asyncio.wait(tasks, timeout=20)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await runtime.close()
