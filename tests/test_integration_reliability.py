"""
Offline proofs for the reliability of the ORDURA -> partner link (outbox, retry, capabilities).
The database half is `scripts/verify_integration_reliability_live_pg.py`.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
import uuid

import httpx
import pytest

from backend.app.adapters.outbound.base import PartnerEndpointConfig
from backend.app.adapters.outbound.partner_a_outbound import PartnerAOutboundAdapter
from backend.app.core.config import Settings
from backend.app.services.outbound_sync_service import compute_retry_backoff_seconds
from backend.app.workers.outbound_sync_worker import run_outbound_once

CFG = PartnerEndpointConfig(source_code="mock_partner_a", base_url="http://partner.local", sync_token="tok-secret-1")


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_retry_after_never_shortens_the_backoff():
    kwargs = {"base_seconds": 2.0, "jitter_seconds": 0.0}
    # The partner asks for 1 s on the sixth failure, when the backoff has already grown to 64 s.
    assert compute_retry_backoff_seconds(6, retry_after_seconds=1, **kwargs) == 64.0
    assert compute_retry_backoff_seconds(1, retry_after_seconds=12, **kwargs) == 12.0


def test_retry_budget_outlasts_a_sleeping_partner_server():
    defaults = {name: field.default for name, field in Settings.model_fields.items()}
    waits = sum(
        compute_retry_backoff_seconds(
            attempt,
            base_seconds=defaults["OUTBOUND_SYNC_BASE_BACKOFF_SECONDS"],
            max_seconds=defaults["OUTBOUND_SYNC_MAX_BACKOFF_SECONDS"],
            jitter_seconds=0.0,
        )
        for attempt in range(1, defaults["OUTBOUND_SYNC_MAX_ATTEMPTS"])
    )
    assert waits >= 15 * 60


@pytest.mark.parametrize(
    ("operation", "change"),
    [
        ("ITEM_UPSERT", {"catalog_sync_mode": "UNSUPPORTED"}),
        ("PRICE_UPDATE", {"supports_price_update": False}),
        ("AVAILABILITY_UPDATE", {"supports_availability_toggle": False}),
        ("PROMOTION_UPSERT", {"promotions_mode": "UNSUPPORTED"}),
    ],
)
def test_nothing_is_sent_for_a_capability_the_partner_lacks(operation, change):
    class Limited(PartnerAOutboundAdapter):
        @property
        def capabilities(self):
            return replace(super().capabilities, **change)

    sent: list[httpx.Request] = []

    async def run():
        def answer(request: httpx.Request) -> httpx.Response:
            sent.append(request)
            return httpx.Response(200, json={"outcome": "APPLIED"})

        async with _client(answer) as client:
            return await Limited().dispatch_event(
                cfg=CFG, operation=operation, idempotency_key="k", correlation_id="c", payload={}, client=client
            )

    result = asyncio.run(run())
    assert (result.ok, result.retryable, result.error_code) == (False, False, "CAPABILITY_UNSUPPORTED")
    assert sent == []


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>waking up</html>"),
        httpx.Response(200, json=["not", "an", "object"]),
        httpx.Response(200, json={"items": "none"}),
        httpx.Response(200, json={"items": ["x"], "promotions": []}),
    ],
    ids=["html", "list", "items-not-a-list", "item-not-an-object"],
)
def test_unreadable_reconcile_answer_is_a_failed_comparison(response):
    async def run():
        async with _client(lambda _request: response) as client:
            return await PartnerAOutboundAdapter().fetch_reconcile_digest(cfg=CFG, tenant_id="t", client=client)

    result = asyncio.run(run())
    assert result.ok is False
    assert result.error_message


def test_unexpected_send_error_is_recorded_as_a_retry_without_its_text():
    """Otherwise the event stays PROCESSING until its lease ends, and repeats that for ever."""
    recorded = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def commit(self):
            return None

    class Service:
        async def claim_next_due_event(self, _db, **_kwargs):
            return SimpleNamespace(
                id=uuid.uuid4(), tenant_id=uuid.uuid4(), source_code="mock_partner_a", operation="ITEM_UPSERT",
                idempotency_key="k", correlation_id="c", payload={},
            )

        async def apply_dispatch_outcome(self, _db, *, result, **_kwargs):
            recorded.append(result)
            return SimpleNamespace(sync_status="RETRYING")

    async def run():
        # Not an httpx.RequestError, so the adapter does not handle it.
        bad = replace(CFG, base_url="http://partner.local:notaport")
        async with _client(lambda _request: httpx.Response(200)) as client:
            return await run_outbound_once(
                Session, worker_id="w", service=Service(), endpoint_overrides={"mock_partner_a": bad}, http_client=client
            )

    summary = asyncio.run(run())
    assert summary["error_code"] == "DISPATCH_ERROR"
    assert recorded[0].retryable is True
    assert recorded[0].error_message == "InvalidURL"
