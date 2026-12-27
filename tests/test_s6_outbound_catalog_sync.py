"""
Focused Offline Unit Tests for ORDURA Slice S6 Outbound Catalog Synchronization.
Zero PostgreSQL required.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import uuid

import httpx
import pytest

from backend.app.adapters.outbound.base import (
    PartnerEndpointConfig,
    classify_http_status,
    decimal_to_minor,
    sanitize_sync_error,
)
from backend.app.adapters.outbound.partner_a_outbound import PartnerAOutboundAdapter
from backend.app.adapters.outbound.partner_b_outbound import PartnerBOutboundAdapter
from backend.app.models.catalog_pricing_models import Promotion
from backend.app.models.menu_models import MenuItem
from backend.app.services.outbound_sync_service import (
    build_catalog_item_outbound_payload,
    build_promotion_outbound_payload,
    compute_retry_backoff_seconds,
    evaluate_circuit_breaker_transition,
)


def test_decimal_to_minor_exact_integer_and_secret_scrubbing():
    assert decimal_to_minor(Decimal("1500.500")) == 1_500_500
    assert decimal_to_minor(Decimal("0.000")) == 0
    assert decimal_to_minor(Decimal("25.125")) == 25_125
    assert isinstance(decimal_to_minor(Decimal("10.000")), int)

    scrubbed = sanitize_sync_error(
        "Auth failed token=SUPER_SECRET_XYZ123 authorization: Bearer abcdef",
        secret_values=("SUPER_SECRET_XYZ123",),
    )
    assert scrubbed is not None
    assert "SUPER_SECRET_XYZ123" not in scrubbed
    assert "abcdef" not in scrubbed


def test_classify_http_status_and_exponential_backoff_with_jitter():
    assert classify_http_status(200) == (True, False, "")
    assert classify_http_status(429) == (False, True, "HTTP_429_RATE_LIMITED")
    assert classify_http_status(408) == (False, True, "HTTP_408_TIMEOUT")
    assert classify_http_status(500) == (False, True, "HTTP_500_SERVER_ERROR")
    assert classify_http_status(503) == (False, True, "HTTP_503_SERVER_ERROR")
    for permanent in (400, 401, 403, 404, 422):
        ok, retryable, _ = classify_http_status(permanent)
        assert ok is False and retryable is False

    assert compute_retry_backoff_seconds(1, base_seconds=2.0, jitter_seconds=0.5) == 2.5
    assert compute_retry_backoff_seconds(2, base_seconds=2.0, jitter_seconds=0.5) == 4.5
    assert compute_retry_backoff_seconds(3, base_seconds=2.0, jitter_seconds=0.5) == 8.5
    assert compute_retry_backoff_seconds(10, base_seconds=2.0, max_seconds=30.0, jitter_seconds=5.0) == 30.0
    assert compute_retry_backoff_seconds(1, retry_after_seconds=12, jitter_seconds=0.2) == 12.2


def test_circuit_breaker_closed_open_half_open_recovery_and_permanent_4xx_isolation():
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)

    # Permanent 4xx does NOT increment failures or trip breaker
    s, f, _, ou, p = evaluate_circuit_breaker_transition(
        current_state="CLOSED",
        consecutive_failures=2,
        failure_threshold=3,
        recovery_timeout_seconds=30,
        succeeded=False,
        retryable_failure=False,
        now=now,
    )
    assert (s, f, ou, p) == ("CLOSED", 2, None, False)

    # 3rd retryable failure opens breaker
    s, f, oa, ou, p = evaluate_circuit_breaker_transition(
        current_state="CLOSED",
        consecutive_failures=2,
        failure_threshold=3,
        recovery_timeout_seconds=30,
        succeeded=False,
        retryable_failure=True,
        now=now,
    )
    assert s == "OPEN" and f == 3 and oa == now and ou == now + timedelta(seconds=30) and p is False

    # HALF_OPEN probe failure re-opens immediately
    s2, f2, _, ou2, _ = evaluate_circuit_breaker_transition(
        current_state="HALF_OPEN",
        consecutive_failures=3,
        failure_threshold=3,
        recovery_timeout_seconds=30,
        succeeded=False,
        retryable_failure=True,
        now=now,
    )
    assert s2 == "OPEN" and f2 == 4 and ou2 == now + timedelta(seconds=30)

    # HALF_OPEN probe success closes and resets failures
    s3, f3, oa3, ou3, p3 = evaluate_circuit_breaker_transition(
        current_state="HALF_OPEN",
        consecutive_failures=4,
        failure_threshold=3,
        recovery_timeout_seconds=30,
        succeeded=True,
        retryable_failure=False,
        now=now,
    )
    assert (s3, f3, oa3, ou3, p3) == ("CLOSED", 0, None, None, False)


def test_outbound_payload_builders_match_partner_contract_without_discount_bearer():
    tid = uuid.uuid4()
    item = MenuItem(
        id=uuid.uuid4(),
        tenant_id=tid,
        internal_sku="SKU-S6-1",
        canonical_name_ar="مندي لحم",
        description_ar="وصف",
        category="أطباق رئيسية",
        base_price=Decimal("1500.500"),
        currency="YER",
        is_active=True,
        is_available=False,
        catalog_version=3,
    )
    cat_payload = build_catalog_item_outbound_payload(
        tenant_id=tid,
        idempotency_key="idem-1",
        item=item,
        external_item_id="EXT-1",
        branch_ids=[],
        override_price=Decimal("1700.000"),
        is_partner_available=True,
        sync_version=3,
    )
    assert cat_payload["items"][0]["basePriceMinor"] == 1_500_500
    assert cat_payload["items"][0]["channelPriceMinor"] == 1_700_000
    assert cat_payload["items"][0]["isPublished"] is True
    assert cat_payload["items"][0]["isAvailable"] is False
    assert cat_payload["items"][0]["syncVersion"] == 3

    promo = Promotion(
        id=uuid.uuid4(),
        tenant_id=tid,
        title_ar="خصم خاص",
        discount_type="PERCENTAGE",
        discount_value=Decimal("15.000"),
        currency=None,
        starts_at=datetime(2026, 12, 26, 0, 0, tzinfo=timezone.utc),
        ends_at=datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc),
        is_active=True,
        version=2,
        created_by_user_id=uuid.uuid4(),
    )
    p_payload = build_promotion_outbound_payload(
        tenant_id=tid,
        idempotency_key="idem-p1",
        promo=promo,
        item_ids=[item.id],
        action="UPSERT",
    )
    serialized = json.dumps(p_payload)
    for forbidden in ("discount_bearer", "discountBearer", "fundedBy", "platformShare"):
        assert forbidden not in serialized
    assert p_payload["promotion"]["discountValue"] == 15
    assert p_payload["action"] == "UPSERT"


@pytest.mark.asyncio
async def test_outbound_adapters_handle_ack_missing_ack_429_500_422_and_timeout():
    adapter_a = PartnerAOutboundAdapter()
    adapter_b = PartnerBOutboundAdapter()
    assert adapter_a.capabilities.promotions_mode == "NATIVE_PROMO_API"
    assert adapter_b.capabilities.promotions_mode == "PRICE_OVERRIDE_FALLBACK"
    cfg = PartnerEndpointConfig(source_code="mock_partner_a", base_url="http://partner.local", sync_token="tok-1234")

    # 1. Explicit ACK succeeds
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"outcome": "APPLIED"}))
    ) as c:
        r = await adapter_a.dispatch_event(cfg=cfg, operation="PRICE_UPDATE", idempotency_key="k1", correlation_id="c1", payload={}, client=c)
        assert r.ok is True and r.ack_outcome == "APPLIED"

    # 2. Missing ACK fails closed (never fake SYNCED!)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True}))
    ) as c:
        r = await adapter_a.dispatch_event(cfg=cfg, operation="PRICE_UPDATE", idempotency_key="k2", correlation_id="c2", payload={}, client=c)
        assert r.ok is False and r.error_code == "MISSING_PARTNER_ACK"

    # 3. 429 retryable + Retry-After
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(429, headers={"Retry-After": "4"}, json={"error": "rate_limit"}))
    ) as c:
        r = await adapter_a.dispatch_event(cfg=cfg, operation="PRICE_UPDATE", idempotency_key="k3", correlation_id="c3", payload={}, client=c)
        assert r.ok is False and r.retryable is True and r.retry_after_seconds == 4

    # 4. 500 retryable
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(500, json={"error": "boom"}))
    ) as c:
        r = await adapter_a.dispatch_event(cfg=cfg, operation="PRICE_UPDATE", idempotency_key="k4", correlation_id="c4", payload={}, client=c)
        assert r.ok is False and r.retryable is True and r.error_code == "HTTP_500_SERVER_ERROR"

    # 5. 422 permanent (NO blind retries!)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(422, json={"error": "bad token=tok-1234"}))
    ) as c:
        r = await adapter_a.dispatch_event(cfg=cfg, operation="PRICE_UPDATE", idempotency_key="k5", correlation_id="c5", payload={}, client=c)
        assert r.ok is False and r.retryable is False and "tok-1234" not in (r.error_message or "")

    # 6. Timeout retryable
    def _timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=req)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_timeout)) as c:
        r = await adapter_a.dispatch_event(cfg=cfg, operation="PRICE_UPDATE", idempotency_key="k6", correlation_id="c6", payload={}, client=c)
        assert r.ok is False and r.retryable is True and r.error_code == "TIMEOUT"


def test_s6_1_entity_version_family_lock_key_and_monotonic_state_guard():
    from backend.app.models.outbound_sync_models import PartnerSyncState
    from backend.app.services.outbound_sync_service import (
        entity_family_lock_key,
        entity_version_family,
        select_authoritative_item_sync_state,
        should_overwrite_sync_state,
    )

    # All item mutation types share one unified version family & lock key
    for et in ("MENU_ITEM", "PARTNER_PRICE", "AVAILABILITY"):
        assert set(entity_version_family(et)) == {"MENU_ITEM", "PARTNER_PRICE", "AVAILABILITY"}
    assert entity_version_family("PROMOTION") == ("PROMOTION",)

    tid, iid, eid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    k1 = entity_family_lock_key(tid, iid, eid, "MENU_ITEM")
    k2 = entity_family_lock_key(tid, iid, eid, "PARTNER_PRICE")
    k3 = entity_family_lock_key(tid, iid, eid, "AVAILABILITY")
    k4 = entity_family_lock_key(tid, iid, eid, "PROMOTION")
    assert k1 == k2 == k3 and k4 != k1

    # Older version NEVER overwrites newer version
    assert should_overwrite_sync_state(
        existing_local_version=3,
        existing_confirmed_version=3,
        existing_status="SYNCED",
        incoming_version=2,
        incoming_status="SUPERSEDED",
    ) is False
    assert should_overwrite_sync_state(
        existing_local_version=3,
        existing_confirmed_version=3,
        existing_status="SYNCED",
        incoming_version=3,
        incoming_status="SUPERSEDED",
    ) is False
    assert should_overwrite_sync_state(
        existing_local_version=3,
        existing_confirmed_version=None,
        existing_status="PENDING",
        incoming_version=3,
        incoming_status="SYNCED",
    ) is True
    assert should_overwrite_sync_state(
        existing_local_version=3,
        existing_confirmed_version=3,
        existing_status="SYNCED",
        incoming_version=4,
        incoming_status="PENDING",
    ) is True

    # Authoritative projection picks highest version even if older row has later updated_at!
    t_old = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)
    t_later = datetime(2026, 12, 26, 10, 5, tzinfo=timezone.utc)
    s_v2_late_superseded = PartnerSyncState(
        tenant_id=tid,
        integration_id=iid,
        entity_type="MENU_ITEM",
        entity_id=eid,
        sync_status="SUPERSEDED",
        local_version=2,
        partner_confirmed_version=None,
        updated_at=t_later,
    )
    s_v3_synced = PartnerSyncState(
        tenant_id=tid,
        integration_id=iid,
        entity_type="AVAILABILITY",
        entity_id=eid,
        sync_status="SYNCED",
        local_version=3,
        partner_confirmed_version=3,
        updated_at=t_old,
    )
    best, max_conf = select_authoritative_item_sync_state([s_v2_late_superseded, s_v3_synced])
    assert best is s_v3_synced and best.sync_status == "SYNCED" and max_conf == 3
