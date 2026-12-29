"""
ORDURA Mock Partner B Webhook Sender (Phase 2 — Slice 3).

Sends synthetic Mock Partner B flat payloads exclusively through the unified route:
`POST /api/v1/ingest/mock_partner_b`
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

PARTNER_B_SOURCE_CODE: str = "mock_partner_b"
PARTNER_B_INGEST_PATH: str = f"/api/v1/ingest/{PARTNER_B_SOURCE_CODE}"


def build_partner_b_ticket_upsert_payload(
    *,
    ticket_no: str,
    vendor_outlet_code: str = "MOCK-B-OUTLET-202",
    notice_id: Optional[str] = "ntc-b-0001",
    state_code: str = "10_NEW",
    created_local_time: str = "2026-12-07T14:30:00",
    last_modified_local_time: Optional[str] = "2026-12-07T14:31:00",
    notice_kind: str = "TICKET_CREATE",
    currency_code: str = "YER",
) -> dict[str, Any]:
    """Builds a 100% synthetic Mock Partner B flat `ORDER_UPSERT` payload."""
    payload: dict[str, Any] = {
        "notice_kind": notice_kind,
        "vendor_outlet_code": vendor_outlet_code,
        "ticket_no": ticket_no,
        "state_code": state_code,
        "created_local_time": created_local_time,
        "currency_code": currency_code,
        "grand_total": "65.000",
        "items_subtotal": "50.000",
        "promo_discount": "0.000",
        "shipping_fee": "15.000",
        "vat_amount": "0.000",
        "basket": [
            {
                "pos": 1,
                "sku": "B-SHAWARMA-01",
                "title": "Chicken Shawarma Wrap",
                "desc": "Garlic sauce and pickles in flatbread",
                "unit_cost": "25.000",
                "qty": 2,
                "line_total": "50.000",
            }
        ],
        "service_channel": "AGGREGATOR_B",
        "pos_terminal_type": "TABLET",
    }
    if notice_id is not None:
        payload["notice_id"] = notice_id
    if last_modified_local_time is not None:
        payload["last_modified_local_time"] = last_modified_local_time
    return payload


def build_partner_b_ticket_state_payload(
    *,
    ticket_no: str,
    state_code: str,
    vendor_outlet_code: str = "MOCK-B-OUTLET-202",
    notice_id: Optional[str] = None,
    event_local_time: str = "2026-12-07T14:40:00",
) -> dict[str, Any]:
    """Builds a 100% synthetic Mock Partner B flat `STATUS_CHANGE` payload."""
    payload: dict[str, Any] = {
        "notice_kind": "TICKET_STATE",
        "vendor_outlet_code": vendor_outlet_code,
        "ticket_no": ticket_no,
        "state_code": state_code,
        "event_local_time": event_local_time,
    }
    if notice_id is not None:
        payload["notice_id"] = notice_id
    return payload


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
    `ORDURA-DEV-AUTH-v1` HMAC-SHA256 protocol targeting `POST /api/v1/ingest/mock_partner_b`.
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
        request_target=PARTNER_B_INGEST_PATH,
        timestamp=ts,
        delivery_id=delivery_id,
        raw_body=raw_body,
    )
    headers: dict[str, str] = {
        "Content-Type": content_type,
        "User-Agent": "ordura-mock-partner-b-sender/1.0.0",
        HEADER_DEV_SENDER: sender_id,
        HEADER_TIMESTAMP: str(ts),
        HEADER_DELIVERY_ID: delivery_id,
        HEADER_SIGNATURE: signature,
    }
    if extra_headers:
        headers.update(extra_headers)
    return PARTNER_B_INGEST_PATH, headers, raw_body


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
        "User-Agent": "ordura-mock-partner-b-sender/1.0.0",
        HEADER_DEV_SENDER: sender_id,
        HEADER_TIMESTAMP: str(ts),
        HEADER_DELIVERY_ID: delivery_id,
        HEADER_SIGNATURE: signature,
    }
    return path, headers


async def send_partner_b_event(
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
    """Transmits a signed Mock Partner B webhook to `POST /api/v1/ingest/mock_partner_b`."""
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


async def fetch_partner_b_receipt(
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
