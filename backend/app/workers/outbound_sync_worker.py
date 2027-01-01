"""
Standalone Outbound Catalog Synchronization Worker (`ADR-007`, Slice S6).

Execution model:
- Connects strictly via `WORKER_QUEUE_DATABASE_URL` (`ordura_worker_queue`, F-14 compliant).
- Claims ONE due event per short DB transaction using `FOR UPDATE SKIP LOCKED` + lease.
- Releases DB lock & commits claim BEFORE issuing outbound HTTP call to partner API.
- Persists ACK/retry/Dead-Letter/Circuit-Breaker transition in a second short DB transaction.
- Safe for multiple concurrent worker processes; auto-recovers expired leases after crashes.

Usage:
    python -m backend.app.workers.outbound_sync_worker --worker-id s6-sync-1 --poll-interval 0.5
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from typing import Optional
import uuid

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.adapters.outbound.base import OutboundDispatchResult, PartnerEndpointConfig
from backend.app.adapters.outbound.registry import (
    DEFAULT_OUTBOUND_ADAPTER_REGISTRY,
    OutboundAdapterRegistry,
)
from backend.app.core.config import REQUIRED_WORKER_QUEUE_ROLE, Settings, resolve_worker_database_url, settings
from backend.app.core.database import create_role_async_engine
from backend.app.services.outbound_sync_service import (
    OutboundSyncService,
    default_outbound_sync_service,
)

logger = logging.getLogger(__name__)


async def run_outbound_once(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    worker_id: str,
    service: OutboundSyncService = default_outbound_sync_service,
    registry: OutboundAdapterRegistry = DEFAULT_OUTBOUND_ADAPTER_REGISTRY,
    endpoint_overrides: Optional[dict[str, PartnerEndpointConfig]] = None,
    http_client: Optional[httpx.AsyncClient] = None,
    lease_seconds: Optional[int] = None,
) -> Optional[dict[str, object]]:
    """
    Claims and dispatches AT MOST ONE outbound sync event.
    Returns a summary dict when an event was processed, or `None` when queue is idle.
    """
    eff_lease = lease_seconds if lease_seconds is not None else settings.OUTBOUND_SYNC_LEASE_SECONDS
    async with session_factory() as claim_db:
        ev = await service.claim_next_due_event(
            claim_db, worker_id=worker_id, lease_seconds=eff_lease
        )
        await claim_db.commit()
        if ev is None:
            return None
        ev_id = ev.id
        source_code = ev.source_code
        operation = ev.operation
        idem_key = ev.idempotency_key
        corr_id = ev.correlation_id
        payload = dict(ev.payload or {})
        tenant_id = ev.tenant_id

    # Perform outbound HTTP strictly OUTSIDE any database transaction!
    adapter = registry.get(source_code)
    if adapter is None:
        result = OutboundDispatchResult(
            ok=False,
            http_status=None,
            retryable=False,
            error_code="UNKNOWN_PARTNER_ADAPTER",
            error_message=f"No outbound adapter registered for source_code='{source_code}'.",
        )
    else:
        try:
            cfg = registry.resolve_endpoint(
                source_code,
                overrides=endpoint_overrides,
                timeout_seconds=settings.OUTBOUND_SYNC_TIMEOUT_SECONDS,
            )
            result = await adapter.dispatch_event(
                cfg=cfg,
                operation=operation,
                idempotency_key=idem_key,
                correlation_id=corr_id,
                payload=payload,
                client=http_client,
            )
        except Exception as exc:
            # Leaving here would keep the event PROCESSING until its lease ends. Only the class
            # name is kept, because the text of an unknown error may hold the partner's token.
            result = OutboundDispatchResult(
                ok=False,
                http_status=None,
                retryable=True,
                error_code="DISPATCH_ERROR",
                error_message=type(exc).__name__,
            )

    async with session_factory() as done_db:
        updated = await service.apply_dispatch_outcome(
            done_db,
            event_id=ev_id,
            result=result,
            worker_id=worker_id,
            base_backoff_seconds=settings.OUTBOUND_SYNC_BASE_BACKOFF_SECONDS,
            max_backoff_seconds=settings.OUTBOUND_SYNC_MAX_BACKOFF_SECONDS,
        )
        await done_db.commit()

    return {
        "event_id": str(ev_id),
        "tenant_id": str(tenant_id),
        "source_code": source_code,
        "operation": operation,
        "ok": result.ok,
        "status": updated.sync_status if updated else None,
        "http_status": result.http_status,
        "ack_outcome": result.ack_outcome,
        "error_code": result.error_code,
    }


async def run_outbound_forever(
    *,
    worker_id: str,
    poll_interval: float = 0.5,
    max_idle_interval: float = 3.0,
    stop_event: asyncio.Event | None = None,
    settings_obj: Settings | None = None,
) -> None:
    wq_url = resolve_worker_database_url(
        expected_role=REQUIRED_WORKER_QUEUE_ROLE, settings_obj=settings_obj
    )
    engine = create_role_async_engine(wq_url, settings_obj=settings_obj)
    stop = stop_event if stop_event is not None else asyncio.Event()
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    idle_sleep = poll_interval
    try:
        async with httpx.AsyncClient(timeout=settings.OUTBOUND_SYNC_TIMEOUT_SECONDS) as client:
            while not stop.is_set():
                try:
                    summary = await run_outbound_once(
                        session_factory, worker_id=worker_id, http_client=client
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning(
                        "Outbound sync iteration failed (worker=%s, error=%s)", worker_id, type(exc).__name__
                    )
                    summary = None
                if summary is None:
                    try:
                        await asyncio.wait_for(stop.wait(), timeout=idle_sleep)
                    except TimeoutError:
                        pass
                    idle_sleep = min(max_idle_interval, idle_sleep * 1.5)
                else:
                    idle_sleep = poll_interval
                    logger.info("Outbound sync processed: %s", summary)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="ORDURA S6 Outbound Catalog Sync Worker")
    parser.add_argument("--worker-id", default=f"outbound-{uuid.uuid4().hex[:8]}")
    parser.add_argument("--poll-interval", type=float, default=0.5)
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO))
    asyncio.run(run_outbound_forever(worker_id=args.worker_id, poll_interval=args.poll_interval))


if __name__ == "__main__":
    main()
