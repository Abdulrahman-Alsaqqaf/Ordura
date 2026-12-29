"""
ORDURA Mock Partner A Webhook Sender (Phase 2 — Slice 3).

Sends synthetic Mock Partner A payloads exclusively through the unified route:
`POST /api/v1/ingest/mock_partner_a`
and queries receipts through:
`GET /api/v1/ingest/events/{raw_event_id}`

Uses the EXACT shared `ORDURA-DEV-AUTH-v1` HMAC canonicalization from
`backend.app.services.intake_service` (single source of truth; zero divergent signing logic).
"""

from __future__ import annotations

import json
import time
from typing import Any, Optional
import uuid

import httpx

from backend.app.services.intake_service import (
    HEADER_DELIVERY_ID,
    HEADER_DEV_SENDER,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    compute_dev_auth_signature,
)

PARTNER_A_SOURCE_CODE: str = "mock_partner_a"
PARTNER_A_INGEST_PATH: str = f"/api/v1/ingest/{PARTNER_A_SOURCE_CODE}"


def build_partner_a_order_upsert_payload(
    *,
    event_id: str,
    order_ref: str,
    store_id: str = "MOCK-A-STORE-101",
    revision_seq: int = 1,
    occurred_at: str = "2026-12-07T11:30:00Z",
    placed_at: str = "2026-12-07T11:29:45Z",
    status: Optional[str] = "ORDER_CREATED",
    event_type: str = "ORDER_CREATED",
    currency: str = "YER",
) -> dict[str, Any]:
    """Builds a 100% synthetic Mock Partner A nested `ORDER_UPSERT` payload."""
    order_block: dict[str, Any] = {
        "order_ref": order_ref,
        "revision_seq": revision_seq,
        "placed_at": placed_at,
        "currency": currency,
        "totals": {
            "total": "95.500",
            "subtotal": "80.000",
            "discount": "5.000",
            "delivery_fee": "10.000",
            "tax": "10.500",
        },
        "lines": [
            {
                "line_no": 1,
                "external_item_id": "SKU-BURGER-01",
                "item_name": "Classic Beef Burger",
                "item_description": "Chargrilled patty with aged cheddar",
                "unit_price": "40.000",
                "quantity": 2,
                "line_total": "80.000",
                "modifiers": [
                    {"name": "Extra Cheddar", "price_delta": "5.000", "quantity": 1},
                ],
            }
        ],
        "fulfillment_mode": "DELIVERY",
        "is_scheduled": False,
    }
    if status is not None:
        order_block["status"] = status

    return {
        "envelope": {
            "event_id": event_id,
            "event_type": event_type,
            "occurred_at": occurred_at,
            "channel": "delivery_app",
        },
        "merchant": {
            "store_id": store_id,
            "brand_tag": "SYNTHETIC_ALPHA",
        },
        "order": order_block,
    }


def build_partner_a_status_change_payload(
    *,
    event_id: str,
    order_ref: str,
    status: str,
    store_id: str = "MOCK-A-STORE-101",
    occurred_at: str = "2026-12-07T11:35:00Z",
) -> dict[str, Any]:
    """Builds a 100% synthetic Mock Partner A nested `STATUS_CHANGE` payload."""
    return {
        "envelope": {
            "event_id": event_id,
            "event_type": "ORDER_STATUS_CHANGED",
            "occurred_at": occurred_at,
            "channel": "delivery_app",
        },
        "merchant": {"store_id": store_id},
        "order": {
            "order_ref": order_ref,
            "status": status,
        },
    }


def build_signed_ingest_request(
    *,
    sender_id: str,
    dev_secret: str,
    payload: Any,
    delivery_id: str,
    timestamp: Optional[int] = None,
    raw_bytes_override: Optional[bytes] = None,
    content_type: str = "application/json",
    extra_headers: Optional[dict[str, str]] = None,
) -> tuple[str, dict[str, str], bytes]:
    """
    Constructs `(path, headers, raw_body)` signed with the exact approved
    `ORDURA-DEV-AUTH-v1` HMAC-SHA256 protocol targeting `POST /api/v1/ingest/mock_partner_a`.
    """
    ts = int(time.time()) if timestamp is None else int(timestamp)
    raw_body = (
        raw_bytes_override
        if raw_bytes_override is not None
        else json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    signature = compute_dev_auth_signature(
        dev_secret=dev_secret,
        sender_id=sender_id,
        method="POST",
        request_target=PARTNER_A_INGEST_PATH,
        timestamp=ts,
        delivery_id=delivery_id,
        raw_body=raw_body,
    )
    headers: dict[str, str] = {
        "Content-Type": content_type,
        "User-Agent": "ordura-mock-partner-a-sender/1.0.0",
        HEADER_DEV_SENDER: sender_id,
        HEADER_TIMESTAMP: str(ts),
        HEADER_DELIVERY_ID: delivery_id,
        HEADER_SIGNATURE: signature,
    }
    if extra_headers:
        headers.update(extra_headers)
    return PARTNER_A_INGEST_PATH, headers, raw_body


def build_signed_receipt_request(
    *,
    sender_id: str,
    dev_secret: str,
    raw_event_id: uuid.UUID | str,
    delivery_id: str,
    timestamp: Optional[int] = None,
) -> tuple[str, dict[str, str]]:
    """Constructs `(path, headers)` for `GET /api/v1/ingest/events/{raw_event_id}`."""
    ts = int(time.time()) if timestamp is None else int(timestamp)
    path = f"/api/v1/ingest/events/{raw_event_id}"
    signature = compute_dev_auth_signature(
        dev_secret=dev_secret,
        sender_id=sender_id,
        method="GET",
        request_target=path,
        timestamp=ts,
        delivery_id=delivery_id,
        raw_body=b"",
    )
    headers = {
        "User-Agent": "ordura-mock-partner-a-sender/1.0.0",
        HEADER_DEV_SENDER: sender_id,
        HEADER_TIMESTAMP: str(ts),
        HEADER_DELIVERY_ID: delivery_id,
        HEADER_SIGNATURE: signature,
    }
    return path, headers


async def send_partner_a_event(
    client: httpx.AsyncClient,
    *,
    sender_id: str,
    dev_secret: str,
    payload: Any,
    delivery_id: str,
    timestamp: Optional[int] = None,
    raw_bytes_override: Optional[bytes] = None,
    content_type: str = "application/json",
) -> httpx.Response:
    """Transmits a signed Mock Partner A webhook to `POST /api/v1/ingest/mock_partner_a`."""
    path, headers, body = build_signed_ingest_request(
        sender_id=sender_id,
        dev_secret=dev_secret,
        payload=payload,
        delivery_id=delivery_id,
        timestamp=timestamp,
        raw_bytes_override=raw_bytes_override,
        content_type=content_type,
    )
    return await client.post(path, content=body, headers=headers)


async def fetch_partner_a_receipt(
    client: httpx.AsyncClient,
    *,
    sender_id: str,
    dev_secret: str,
    raw_event_id: uuid.UUID | str,
    delivery_id: str,
    timestamp: Optional[int] = None,
) -> httpx.Response:
    """Fetches a scoped receipt via `GET /api/v1/ingest/events/{raw_event_id}`."""
    path, headers = build_signed_receipt_request(
        sender_id=sender_id,
        dev_secret=dev_secret,
        raw_event_id=raw_event_id,
        delivery_id=delivery_id,
        timestamp=timestamp,
    )
    return await client.get(path, headers=headers)
