"""
ORDURA Unified Webhook Intake & Scoped Receipt API (`UD-P2-03 Approved Option A`).

Exposes EXACTLY two endpoints under `/api/v1/ingest`:
1. `POST /api/v1/ingest/{source_code}`
   Single unified intake gateway for ALL `ORDER_UPSERT` and `STATUS_CHANGE` events from
   configured partner sources (`mock_partner_a`, `mock_partner_b`).
2. `GET /api/v1/ingest/events/{raw_event_id}`
   Authenticated, tenant- and integration-scoped receipt lookup returning strictly the
   8 approved metadata/counter fields without `raw_payload`, `filtered_headers`, or secrets.

Architectural Guardrails:
- Strictly NO sub-routes such as `/orders` or `/status`.
- Strictly NO imports from `backend.app.adapters`, `backend.app.workers`, or Order Management.
- Strictly NO FastAPI `BackgroundTasks` replacing PostgreSQL's durable `processing_jobs` queue.
- Measures actual streamed request bytes (NEVER trusts `Content-Length` as a size ceiling).
"""

from __future__ import annotations

from typing import Any, Mapping
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse

from backend.app.core.exceptions import (
    IntakeAuthError,
    RateLimitExceededError,
    SourceConfigNotReadyError,
    TransientProcessingError,
)
from backend.app.services.intake_service import (
    IntakeService,
    NonEmptyGetBodyError,
    PayloadTooLargeError,
    ReceiptResponse,
    UnsupportedMediaTypeError,
    default_intake_service,
    validate_json_content_type,
)

router = APIRouter()


def get_intake_service() -> IntakeService:
    """FastAPI dependency returning the active IntakeService (overridable in tests)."""
    return default_intake_service


def _extract_raw_request_target(scope: Mapping[str, Any]) -> str:
    """
    Extracts the exact wire-level HTTP request target from ASGI `scope` fail-closed:
    - Strictly REQUIRES `scope["raw_path"]` (exact unmodified bytes before percent-decoding)
      concatenated with `?` + `scope["query_string"]` when query bytes are non-empty.
    - NEVER falls back to decoded `scope["path"]`: missing or `None` `raw_path` fails closed
      with `IntakeAuthError` (HTTP 401) so percent-encoded equivalents can never share signatures.
    - Fails closed with `IntakeAuthError` on empty `raw_path` (`b""`), non-ASCII bytes,
      control characters (`\\x00`, `\\r`, `\\n`), embedded `?` in path, or missing leading `/`.
    - ASGI 3.0 Query Equivalence Note: ASGI represents both a bare path (`/x`) and a trailing
      empty query (`/x?`) as `scope["query_string"] == b""`; under the ASGI 3.0 contract this
      canonical target treats both identically without a trailing `?`.
    """
    raw_path = scope.get("raw_path")
    if not isinstance(raw_path, (bytes, bytearray)) or len(raw_path) == 0:
        raise IntakeAuthError("Missing or invalid ASGI raw_path in request target.")
    try:
        path_str = bytes(raw_path).decode("ascii")
    except UnicodeDecodeError as exc:
        raise IntakeAuthError("Non-ASCII bytes in ASGI raw_path.") from exc

    if (
        not path_str.startswith("/")
        or "?" in path_str
        or "\x00" in path_str
        or "\r" in path_str
        or "\n" in path_str
    ):
        raise IntakeAuthError("Malformed request target path.")

    raw_query = scope.get("query_string", b"")
    if raw_query is None:
        raw_query = b""
    if not isinstance(raw_query, (bytes, bytearray)):
        raise IntakeAuthError("Invalid ASGI query_string type.")
    if len(raw_query) > 0:
        try:
            query_str = bytes(raw_query).decode("ascii")
        except UnicodeDecodeError as exc:
            raise IntakeAuthError("Non-ASCII bytes in ASGI query_string.") from exc
        if "\x00" in query_str or "\r" in query_str or "\n" in query_str:
            raise IntakeAuthError("Malformed control character in query_string.")
        return f"{path_str}?{query_str}"

    return path_str


async def _read_bounded_raw_body(request: Request, *, max_bytes: int) -> bytes:
    """
    Streams actual request body bytes while enforcing `max_bytes` strictly.
    NEVER trusts the client-supplied `Content-Length` header.
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise PayloadTooLargeError(max_bytes)
        chunks.append(chunk)
    return b"".join(chunks)


async def _assert_empty_get_body(request: Request) -> None:
    """
    Streams actual request body chunks on `GET` and immediately rejects ANY non-empty
    body bytes regardless of `Content-Length`, before authentication or DB access.
    """
    async for chunk in request.stream():
        if chunk:
            raise NonEmptyGetBodyError("GET receipt requests must have an empty body.")


@router.post(
    "/{source_code}",
    summary="Unified partner webhook ingestion endpoint",
    description=(
        "Single durable intake endpoint for all partner webhook events (`ORDER_UPSERT` and "
        "`STATUS_CHANGE`). Applies Pre-Auth + SourceConfig readiness gate (`UD-P2-05`), "
        "single-process MVP rate limiting (`A9`), syntactic JSON/depth checks, and atomic "
        "`T1`/`T1r` persistence under `ordura_app` RLS."
    ),
)
async def ingest_partner_webhook(
    source_code: str,
    request: Request,
    service: IntakeService = Depends(get_intake_service),
) -> JSONResponse:
    # 1. Validate Content-Type before reading body (415)
    try:
        validate_json_content_type(request.headers.get("content-type"))
    except UnsupportedMediaTypeError:
        return JSONResponse(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            content={
                "status": "REJECTED",
                "reason_code": "UNSUPPORTED_MEDIA_TYPE",
            },
        )

    # 2. Stream actual raw body bytes with strict ceiling (413)
    try:
        raw_bytes = await _read_bounded_raw_body(
            request,
            max_bytes=service.max_payload_bytes,
        )
    except PayloadTooLargeError:
        return JSONResponse(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            content={
                "status": "REJECTED",
                "reason_code": "PAYLOAD_TOO_LARGE",
            },
        )

    # 3. Delegate Pre-Auth -> Rate Limit -> T1 / T1r to IntakeService
    try:
        request_target = _extract_raw_request_target(request.scope)
        result = await service.ingest_webhook(
            source_code=source_code,
            request_target=request_target,
            content_type=request.headers.get("content-type"),
            raw_headers=list(request.headers.raw),
            raw_bytes=raw_bytes,
        )
    except UnsupportedMediaTypeError:
        return JSONResponse(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            content={
                "status": "REJECTED",
                "reason_code": "UNSUPPORTED_MEDIA_TYPE",
            },
        )
    except PayloadTooLargeError:
        return JSONResponse(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            content={
                "status": "REJECTED",
                "reason_code": "PAYLOAD_TOO_LARGE",
            },
        )
    except IntakeAuthError:
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={
                "status": "UNAUTHORIZED",
                "reason_code": "INTAKE_AUTH_FAILED",
            },
        )
    except SourceConfigNotReadyError:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "UNAVAILABLE",
                "reason_code": "SOURCE_CONFIG_NOT_READY",
            },
        )
    except RateLimitExceededError as exc:
        retry_after = exc.retry_after_seconds if exc.retry_after_seconds is not None else 1
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after)},
            content={
                "status": "RATE_LIMITED",
                "reason_code": "RATE_LIMIT_EXCEEDED",
            },
        )
    except TransientProcessingError:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "UNAVAILABLE",
                "reason_code": "DB_TRANSIENT_ERROR",
            },
        )

    return JSONResponse(
        status_code=result.http_status,
        content=result.to_response_body(),
    )


@router.get(
    "/events/{raw_event_id}",
    response_model=ReceiptResponse,
    summary="Authenticated integration-scoped raw event receipt lookup",
    description=(
        "Returns the 8 approved metadata/counter fields for an ingested `raw_event_id` "
        "strictly scoped to the authenticated sender's `(tenant_id, integration_id)`. "
        "Returns 404 for unknown, Cross-Tenant, or Cross-Integration IDs."
    ),
)
async def get_ingested_event_receipt(
    raw_event_id: uuid.UUID,
    request: Request,
    service: IntakeService = Depends(get_intake_service),
) -> ReceiptResponse:
    # 1. Reject ANY actual body bytes on GET before authentication or DB access
    try:
        await _assert_empty_get_body(request)
    except NonEmptyGetBodyError:
        return JSONResponse(  # type: ignore[return-value]
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "status": "REJECTED",
                "reason_code": "GET_BODY_NOT_ALLOWED",
            },
        )

    # 2. Extract exact raw request target (raw_path + raw query_string) and query scoped receipt
    try:
        request_target = _extract_raw_request_target(request.scope)
        receipt = await service.get_receipt(
            raw_event_id=raw_event_id,
            request_target=request_target,
            raw_headers=list(request.headers.raw),
            raw_body=b"",
        )
    except NonEmptyGetBodyError:
        return JSONResponse(  # type: ignore[return-value]
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "status": "REJECTED",
                "reason_code": "GET_BODY_NOT_ALLOWED",
            },
        )
    except IntakeAuthError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication failed.",
        ) from None
    except TransientProcessingError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Receipt service temporarily unavailable.",
        ) from None

    if receipt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event receipt not found.",
        )

    return receipt
