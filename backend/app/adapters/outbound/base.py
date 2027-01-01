"""Base contracts and safe helpers for ORDURA S6 Outbound Partner Adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
import re
from typing import Any, Optional

import httpx

_SECRET_SCRUB_RE = re.compile(
    r"(token|secret|password|authorization|bearer)([\s:=]+(?:bearer\s+)?)[^\s\"',;}]+",
    re.IGNORECASE,
)


def sanitize_sync_error(raw: Optional[str], *, secret_values: tuple[str, ...] = ()) -> Optional[str]:
    """Scrubs tokens, credentials, and long noise before persisting or exposing any error."""
    if not raw:
        return None
    cleaned = raw
    for sec in secret_values:
        if sec and len(sec) >= 4:
            cleaned = cleaned.replace(sec, "<REDACTED>")
    cleaned = _SECRET_SCRUB_RE.sub(r"\1\2<REDACTED>", cleaned)
    cleaned = cleaned.strip()
    if len(cleaned) > 480:
        cleaned = cleaned[:477] + "..."
    return cleaned or None


def decimal_to_minor(val: Decimal) -> int:
    """Converts exact `NUMERIC(14,3)` Decimal money to integer minor units (`1000 = 1.000`)."""
    scaled = (val * Decimal("1000")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(scaled)


@dataclass(frozen=True)
class OutboundCapabilityMatrix:
    catalog_sync_mode: str  # ITEM_DELTA | FULL_MENU_PUSH | UNSUPPORTED
    supports_price_update: bool
    supports_availability_toggle: bool
    promotions_mode: str  # NATIVE_PROMO_API | PRICE_OVERRIDE_FALLBACK | UNSUPPORTED
    supports_scheduled_promos: bool
    supports_reconciliation_pull: bool


@dataclass(frozen=True)
class PartnerEndpointConfig:
    source_code: str
    base_url: str
    sync_token: str = ""
    timeout_seconds: float = 5.0


@dataclass(frozen=True)
class OutboundDispatchResult:
    ok: bool
    http_status: Optional[int]
    retryable: bool
    ack_outcome: Optional[str] = None  # APPLIED | DUPLICATE_IGNORED | STALE_VERSION_IGNORED
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    retry_after_seconds: Optional[int] = None


@dataclass(frozen=True)
class OutboundReconcileResult:
    ok: bool
    http_status: Optional[int] = None
    items: list[dict[str, Any]] = field(default_factory=list)
    promotions: list[dict[str, Any]] = field(default_factory=list)
    error_message: Optional[str] = None


def parse_retry_after_seconds(value: Optional[str]) -> Optional[int]:
    if not value:
        return None
    v = value.strip()
    if v.isdigit():
        return max(1, min(300, int(v)))
    return None


def classify_http_status(status_code: int) -> tuple[bool, bool, str]:
    """Returns `(ok, retryable, error_code)`."""
    if 200 <= status_code < 300:
        return True, False, ""
    if status_code == 429:
        return False, True, "HTTP_429_RATE_LIMITED"
    if status_code == 408:
        return False, True, "HTTP_408_TIMEOUT"
    if status_code >= 500:
        return False, True, f"HTTP_{status_code}_SERVER_ERROR"
    return False, False, f"HTTP_{status_code}_PERMANENT_ERROR"


class OutboundSyncAdapter(ABC):
    """Protocol-independent adapter dispatching ORDURA Outbox snapshots to a partner API."""

    @property
    @abstractmethod
    def source_code(self) -> str: ...

    @property
    @abstractmethod
    def brand_key(self) -> str: ...

    @property
    @abstractmethod
    def capabilities(self) -> OutboundCapabilityMatrix: ...

    def _headers(self, cfg: PartnerEndpointConfig, idempotency_key: str, correlation_id: str) -> dict[str, str]:
        hdrs = {
            "Content-Type": "application/json",
            "X-Idempotency-Key": idempotency_key,
            "X-Correlation-Id": correlation_id,
        }
        if cfg.sync_token:
            hdrs["X-Partner-Sync-Token"] = cfg.sync_token
        return hdrs

    def _supports(self, operation: str) -> bool:
        caps = self.capabilities
        if operation in ("PROMOTION_UPSERT", "PROMOTION_EXPIRE"):
            return caps.promotions_mode != "UNSUPPORTED"
        if operation == "ORDER_STATUS_UPDATE":
            return True
        if operation == "PRICE_UPDATE" and not caps.supports_price_update:
            return False
        if operation == "AVAILABILITY_UPDATE" and not caps.supports_availability_toggle:
            return False
        return caps.catalog_sync_mode != "UNSUPPORTED"

    async def dispatch_event(
        self,
        *,
        cfg: PartnerEndpointConfig,
        operation: str,
        idempotency_key: str,
        correlation_id: str,
        payload: dict[str, Any],
        client: Optional[httpx.AsyncClient] = None,
    ) -> OutboundDispatchResult:
        if not cfg.base_url.strip():
            return OutboundDispatchResult(
                ok=False,
                http_status=None,
                retryable=False,
                error_code="PARTNER_ENDPOINT_NOT_CONFIGURED",
                error_message="Partner outbound sync endpoint URL is not configured.",
            )

        is_promo = operation in ("PROMOTION_UPSERT", "PROMOTION_EXPIRE")
        if not self._supports(operation):
            return OutboundDispatchResult(
                ok=False,
                http_status=None,
                retryable=False,
                error_code="CAPABILITY_UNSUPPORTED",
                error_message=f"Partner '{self.source_code}' does not support {operation}.",
            )

        if operation == "ORDER_STATUS_UPDATE":
            path = f"/api/sim/{self.brand_key}/sync/order-status"
        elif is_promo:
            path = f"/api/sim/{self.brand_key}/sync/promotions"
        else:
            path = f"/api/sim/{self.brand_key}/sync/catalog"
        url = f"{cfg.base_url.rstrip('/')}{path}"
        headers = self._headers(cfg, idempotency_key, correlation_id)
        owns_client = client is None
        http = client or httpx.AsyncClient(timeout=cfg.timeout_seconds)
        try:
            resp = await http.post(url, json=payload, headers=headers, timeout=cfg.timeout_seconds)
            ok, retryable, err_code = classify_http_status(resp.status_code)
            body: dict[str, Any] = {}
            try:
                parsed = resp.json()
                if isinstance(parsed, dict):
                    body = parsed
            except Exception:
                body = {}

            if ok:
                outcome = str(body.get("outcome") or "").strip().upper()
                if outcome not in ("APPLIED", "DUPLICATE_IGNORED", "STALE_VERSION_IGNORED"):
                    return OutboundDispatchResult(
                        ok=False,
                        http_status=resp.status_code,
                        retryable=True,
                        error_code="MISSING_PARTNER_ACK",
                        error_message="Partner returned 2xx without an explicit sync acknowledgement.",
                    )
                return OutboundDispatchResult(
                    ok=True,
                    http_status=resp.status_code,
                    retryable=False,
                    ack_outcome=outcome,
                )

            raw_err = str(body.get("error") or body.get("detail") or f"HTTP {resp.status_code}")
            return OutboundDispatchResult(
                ok=False,
                http_status=resp.status_code,
                retryable=retryable,
                error_code=err_code,
                error_message=sanitize_sync_error(raw_err, secret_values=(cfg.sync_token,)),
                retry_after_seconds=parse_retry_after_seconds(resp.headers.get("Retry-After")),
            )
        except httpx.TimeoutException as exc:
            return OutboundDispatchResult(
                ok=False,
                http_status=None,
                retryable=True,
                error_code="TIMEOUT",
                error_message=sanitize_sync_error(f"Request timed out: {exc}", secret_values=(cfg.sync_token,)),
            )
        except httpx.RequestError as exc:
            return OutboundDispatchResult(
                ok=False,
                http_status=None,
                retryable=True,
                error_code="CONNECTION_ERROR",
                error_message=sanitize_sync_error(f"Connection failed: {exc}", secret_values=(cfg.sync_token,)),
            )
        finally:
            if owns_client:
                await http.aclose()

    async def fetch_reconcile_digest(
        self,
        *,
        cfg: PartnerEndpointConfig,
        tenant_id: str,
        client: Optional[httpx.AsyncClient] = None,
    ) -> OutboundReconcileResult:
        if not self.capabilities.supports_reconciliation_pull:
            return OutboundReconcileResult(
                ok=False, error_message="Partner does not support reconciliation pull."
            )
        if not cfg.base_url.strip():
            return OutboundReconcileResult(
                ok=False, error_message="Partner outbound sync endpoint URL is not configured."
            )
        url = f"{cfg.base_url.rstrip('/')}/api/sim/{self.brand_key}/sync/reconcile"
        hdrs: dict[str, str] = {}
        if cfg.sync_token:
            hdrs["X-Partner-Sync-Token"] = cfg.sync_token
        owns_client = client is None
        http = client or httpx.AsyncClient(timeout=cfg.timeout_seconds)
        try:
            resp = await http.get(url, params={"tenant_id": tenant_id}, headers=hdrs, timeout=cfg.timeout_seconds)
            if resp.status_code != 200:
                return OutboundReconcileResult(
                    ok=False,
                    http_status=resp.status_code,
                    error_message=sanitize_sync_error(
                        f"Reconcile HTTP {resp.status_code}", secret_values=(cfg.sync_token,)
                    ),
                )
            try:
                data = resp.json()
            except ValueError:
                data = None
            items = (data.get("items") or []) if isinstance(data, dict) else None
            promotions = (data.get("promotions") or []) if isinstance(data, dict) else None
            if not all(
                isinstance(rows, list) and all(isinstance(row, dict) for row in rows) for rows in (items, promotions)
            ):
                return OutboundReconcileResult(
                    ok=False, http_status=200, error_message="Partner returned an unreadable reconcile answer."
                )
            return OutboundReconcileResult(ok=True, http_status=200, items=items, promotions=promotions)
        except (httpx.TimeoutException, httpx.RequestError) as exc:
            return OutboundReconcileResult(
                ok=False,
                error_message=sanitize_sync_error(str(exc), secret_values=(cfg.sync_token,)),
            )
        finally:
            if owns_client:
                await http.aclose()
