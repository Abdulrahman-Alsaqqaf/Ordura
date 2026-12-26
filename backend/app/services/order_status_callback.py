"""
Minimal post-commit Partner Order Status Callback (`ORDURA -> Partner A / Partner B`).

Why this exists:
- Existing outbound sync (`outbound_sync_worker.py`) propagates catalog, prices, availability,
  and promotions to partners, whereas Cashier order-ops transitions previously stayed local.
- This helper runs strictly AFTER `db.commit()` (zero open DB transactions during HTTP),
  reuses `DEFAULT_OUTBOUND_ADAPTER_REGISTRY.resolve_endpoint(...)`, scrubs tokens/secrets,
  and introduces ZERO migrations, ZERO new OpenAPI endpoints, and ZERO changes to ADRs.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from typing import Optional
import uuid

import httpx

from backend.app.adapters.outbound.base import sanitize_sync_error
from backend.app.adapters.outbound.registry import DEFAULT_OUTBOUND_ADAPTER_REGISTRY
from backend.app.core.config import settings

logger = logging.getLogger(__name__)


async def notify_partner_order_status(
    *,
    source_code: Optional[str],
    external_order_id: str,
    ordura_order_id: uuid.UUID,
    operational_status: str,
    version: int,
    reason: Optional[str] = None,
    occurred_at: Optional[datetime] = None,
    http_client: Optional[httpx.AsyncClient] = None,
) -> bool:
    """
    Sends an idempotent status callback to a configured partner BFF (`Wassily` / `Luqmah`).
    Returns `True` when acknowledged with 2xx, `False` when unconfigured or unreachable.
    """
    if not source_code:
        return False
    adapter = DEFAULT_OUTBOUND_ADAPTER_REGISTRY.get(source_code)
    if adapter is None:
        return False
    cfg = DEFAULT_OUTBOUND_ADAPTER_REGISTRY.resolve_endpoint(
        source_code,
        timeout_seconds=settings.OUTBOUND_SYNC_TIMEOUT_SECONDS,
    )
    if not cfg.base_url.strip():
        return False

    url = f"{cfg.base_url.rstrip('/')}/api/sim/{adapter.brand_key}/sync/order-status"
    headers = {"Content-Type": "application/json"}
    if cfg.sync_token:
        headers["X-Partner-Sync-Token"] = cfg.sync_token

    occurred_iso = (occurred_at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    payload = {
        "idempotencyKey": f"ordura-order-ops-{ordura_order_id}-v{version}-{operational_status}",
        "externalOrderId": external_order_id,
        "orduraOrderId": str(ordura_order_id),
        "operationalStatus": operational_status,
        "version": version,
        "reason": reason.strip() if reason and reason.strip() else None,
        "occurredAtIso": occurred_iso,
    }

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=cfg.timeout_seconds)
    try:
        for attempt in range(3):
            try:
                resp = await client.post(url, json=payload, headers=headers, timeout=cfg.timeout_seconds)
                if 200 <= resp.status_code < 300:
                    return True
                if resp.status_code < 500 and resp.status_code != 429:
                    logger.warning(
                        "Partner order-status callback rejected (%s) for %s v%s",
                        resp.status_code,
                        external_order_id,
                        version,
                    )
                    return False
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                if attempt == 2:
                    logger.warning(
                        "Partner order-status callback failed for %s v%s: %s",
                        external_order_id,
                        version,
                        sanitize_sync_error(str(exc), secret_values=(cfg.sync_token,)),
                    )
                    return False
            await asyncio.sleep(0.25 * (attempt + 1))
        return False
    finally:
        if owns_client:
            await client.aclose()
