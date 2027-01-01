"""
ORDURA Auth Request Hardening Utilities & Bounded Process-Local Rate Limiter
(Pre-Phase 3 Gate — Slice 2, `DEF-02` & `DEF-03`).

Provides:
1. `BoundedProcessLocalRateLimiter`:
   - Thread-safe in-memory sliding-window rate limiter with expired-entry sweeping and
     a strict maximum bucket cap (LRU eviction) to prevent unbounded memory growth.
   - **Explicit Architecture Notice (Single-Process MVP Control):**
     This limiter stores state strictly in process-local memory for the single-process
     MVP deployment. It is **NOT** a distributed rate limiter across multiple API processes
     or horizontally scaled replicas (Redis / shared distributed rate limiting is explicitly
     deferred beyond Slice 2).
2. `sanitize_ip_address` & `extract_client_ip`:
   - Strict `ipaddress.ip_address` validation before persisting to PostgreSQL `INET`.
   - `X-Forwarded-For` is NEVER trusted unless the immediate socket peer IP belongs to an
     explicitly configured `TRUSTED_PROXY_IPS` CIDR/IP network.
3. `sanitize_user_agent`:
   - Strips ASCII/Unicode C0/C1 control characters and truncates strictly to `VARCHAR(255)`.
4. `validate_request_origin`:
   - Validates HTTP `Origin` headers strictly against the unified explicit `CORS_ORIGINS` list.
"""

from __future__ import annotations

from collections import OrderedDict, deque
import hashlib
import ipaddress
import math
import re
import threading
import time
from typing import Callable, Optional, Sequence, Union
import uuid

from backend.app.core.config import normalize_cors_origin
from backend.app.core.exceptions import (
    ConfigurationError,
    OrduraDomainError,
    RateLimitExceededError,
)

USER_AGENT_MAX_LENGTH: int = 255
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
_MULTISPACE_RE = re.compile(r" {2,}")

IPNetwork = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]


class OriginValidationError(OrduraDomainError):
    """Raised when an HTTP request's `Origin` header is missing (when required) or disallowed."""

    default_reason_code: str = "ORIGIN_NOT_ALLOWED"


class BoundedProcessLocalRateLimiter:
    """
    Bounded in-memory sliding-window rate limiter for authentication endpoints (`/login`, `/refresh`).

    Single-Process Scope Notice:
    - Suitable strictly for ORDURA's single-process bare-metal MVP deployment.
    - Does NOT enforce global distributed limits across multiple API worker processes or replicas.
    - Enforces bounded memory via expired-bucket sweeping and a hard `max_buckets` LRU cap.
    """

    def __init__(
        self,
        *,
        max_buckets: int = 10000,
        sweep_interval: int = 256,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_buckets < 1:
            raise ConfigurationError("max_buckets must be >= 1.")
        if sweep_interval < 1:
            raise ConfigurationError("sweep_interval must be >= 1.")
        self._max_buckets = max_buckets
        self._sweep_interval = sweep_interval
        self._clock = clock
        self._lock = threading.Lock()
        # Maps key -> (window_seconds, deque_of_monotonic_timestamps)
        self._buckets: OrderedDict[str, tuple[float, deque[float]]] = OrderedDict()
        self._ops_since_sweep: int = 0

    def _sweep_expired_locked(self, now: float) -> None:
        expired_keys: list[str] = []
        for key, (win_sec, timestamps) in self._buckets.items():
            cutoff = now - win_sec
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()
            if not timestamps:
                expired_keys.append(key)
        for key in expired_keys:
            self._buckets.pop(key, None)

    def check_and_record(
        self,
        key: str,
        *,
        enabled: bool = True,
        max_requests: int,
        window_seconds: int,
        max_buckets_override: Optional[int] = None,
    ) -> None:
        """
        Checks and records an attempt under `key`.
        Raises `RateLimitExceededError(retry_after_seconds=...)` when the sliding window is full.
        """
        if not enabled:
            return
        if max_requests < 1 or window_seconds < 1:
            raise ConfigurationError(
                "Invalid auth rate limit configuration (max_requests and window_seconds must be >= 1)."
            )

        effective_cap = max_buckets_override if max_buckets_override is not None else self._max_buckets
        if effective_cap < 1:
            raise ConfigurationError("max_buckets must be >= 1.")

        now = self._clock()
        win_f = float(window_seconds)
        cutoff = now - win_f

        with self._lock:
            self._ops_since_sweep += 1
            if self._ops_since_sweep >= self._sweep_interval:
                self._sweep_expired_locked(now)
                self._ops_since_sweep = 0

            entry = self._buckets.get(key)
            if entry is not None:
                _, timestamps = entry
                while timestamps and timestamps[0] <= cutoff:
                    timestamps.popleft()
                if len(timestamps) >= max_requests:
                    oldest = timestamps[0]
                    retry_after = max(1, int(math.ceil((oldest + win_f) - now)))
                    self._buckets.move_to_end(key)
                    raise RateLimitExceededError(
                        "Too many authentication requests. Please retry later.",
                        retry_after_seconds=retry_after,
                    )
                timestamps.append(now)
                self._buckets[key] = (win_f, timestamps)
                self._buckets.move_to_end(key)
                return

            # New key: enforce hard memory bound before inserting
            if len(self._buckets) >= effective_cap:
                self._sweep_expired_locked(now)
            while len(self._buckets) >= effective_cap:
                self._buckets.popitem(last=False)

            self._buckets[key] = (win_f, deque([now]))

    @property
    def bucket_count(self) -> int:
        """Returns current number of active tracked buckets (for diagnostics and tests)."""
        with self._lock:
            return len(self._buckets)

    def sweep_now(self) -> int:
        """Explicitly purges expired entries and returns remaining bucket count."""
        now = self._clock()
        with self._lock:
            self._sweep_expired_locked(now)
            return len(self._buckets)

    def reset(self) -> None:
        """Clears all process-local auth rate limit buckets (intended for isolated tests)."""
        with self._lock:
            self._buckets.clear()
            self._ops_since_sweep = 0


# Module-level process-local auth rate limiter for single-process MVP deployment
auth_rate_limiter = BoundedProcessLocalRateLimiter()


# =============================================================================
# Client IP, User-Agent, Origin & Rate-Limit Key Helpers
# =============================================================================

def sanitize_ip_address(raw_ip: Optional[str]) -> Optional[str]:
    """
    Validates `raw_ip` strictly via `ipaddress.ip_address` and returns canonical IPv4/IPv6 text,
    or `None` if missing, malformed, or containing control characters.
    Prevents malformed values from failing PostgreSQL `INET` casts.
    """
    if not isinstance(raw_ip, str):
        return None
    if _CONTROL_CHARS_RE.search(raw_ip):
        return None
    candidate = raw_ip.strip()
    if not candidate or len(candidate) > 64:
        return None
    # Strip optional IPv6 zone index or brackets safely? Reject non-standard tokens fail-closed
    try:
        parsed = ipaddress.ip_address(candidate)
    except ValueError:
        return None
    return str(parsed)


def _is_trusted_proxy(ip_str: str, trusted_networks: Sequence[IPNetwork]) -> bool:
    if not trusted_networks:
        return False
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return any(addr in net for net in trusted_networks)


def extract_client_ip(
    peer_host: Optional[str],
    x_forwarded_for: Optional[str] = None,
    trusted_proxy_networks: Sequence[IPNetwork] = (),
) -> Optional[str]:
    """
    Determines the validated client IP address without blindly trusting `X-Forwarded-For`:
    - If `peer_host` is NOT a valid IP inside `trusted_proxy_networks`, `X-Forwarded-For`
      is completely ignored and the sanitized `peer_host` (or `None` if invalid) is returned.
    - If `peer_host` IS inside `trusted_proxy_networks` and `X-Forwarded-For` is supplied,
      walks the comma-separated chain right-to-left skipping trusted proxies and returns the
      first valid untrusted client IP (or falls back to sanitized `peer_host`).
    """
    peer_ip = sanitize_ip_address(peer_host)
    if peer_ip is None:
        return None

    if not trusted_proxy_networks or not x_forwarded_for or not isinstance(x_forwarded_for, str):
        return peer_ip

    if not _is_trusted_proxy(peer_ip, trusted_proxy_networks):
        return peer_ip

    hops = [part.strip() for part in x_forwarded_for.split(",") if part.strip()]
    for hop in reversed(hops):
        hop_ip = sanitize_ip_address(hop)
        if hop_ip is None:
            # Fail closed on spoofed/malformed XFF entry instead of trusting further left values
            return peer_ip
        if not _is_trusted_proxy(hop_ip, trusted_proxy_networks):
            return hop_ip

    # All XFF hops were trusted proxies; pick leftmost valid hop if present
    for hop in hops:
        hop_ip = sanitize_ip_address(hop)
        if hop_ip is not None:
            return hop_ip
    return peer_ip


def sanitize_user_agent(
    raw_user_agent: Optional[str],
    *,
    max_length: int = USER_AGENT_MAX_LENGTH,
) -> Optional[str]:
    """
    Removes ASCII/Unicode C0/C1 control characters (including CR, LF, NUL, TAB) from
    `User-Agent` and truncates strictly to `max_length` (default 255 for DB `VARCHAR(255)`).
    """
    if not isinstance(raw_user_agent, str):
        return None
    cleaned = _CONTROL_CHARS_RE.sub(" ", raw_user_agent)
    cleaned = _MULTISPACE_RE.sub(" ", cleaned).strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip()
    return cleaned or None


def validate_request_origin(
    origin_header: Optional[str],
    *,
    allowed_origins: Sequence[str],
    required: bool,
) -> None:
    """
    Validates the HTTP `Origin` header against the unified explicit `CORS_ORIGINS` allowlist.

    - When `required=True` (cookie-authenticated `/refresh`, `/logout`):
      missing, blank, malformed, `'null'`, or non-allowlisted `Origin` raises `OriginValidationError`.
    - When `required=False` (`/login`):
      absent `Origin` (non-browser API client) is permitted; if `Origin` is present, it MUST
      normalize cleanly and appear in `allowed_origins`.
    """
    if origin_header is None or not origin_header.strip():
        if required:
            raise OriginValidationError("Missing required Origin header.")
        return

    try:
        normalized_origin = normalize_cors_origin(origin_header)
    except ConfigurationError as exc:
        raise OriginValidationError("Invalid Origin header.") from exc

    allowed_set = set(allowed_origins)
    if normalized_origin not in allowed_set:
        raise OriginValidationError("Origin is not allowed.")


def build_login_rate_limit_keys(
    client_ip: Optional[str],
    normalized_email: str,
) -> tuple[str, str]:
    """
    Builds process-local login rate-limit keys:
    1. Composite `(client_ip, sha256_prefix(normalized_email))` — per-account brute-force guard.
    2. `client_ip` — IP-level credential-stuffing guard.
    """
    ip_part = client_ip or "unknown"
    email_digest = hashlib.sha256(normalized_email.strip().lower().encode("utf-8")).hexdigest()[:24]
    return (f"login:ip_email:{ip_part}:{email_digest}", f"login:ip:{ip_part}")


def build_login_account_rate_limit_key(normalized_email: str) -> str:
    """Key for one account whatever the address: a caller behind a proxy may be able to forge its address."""
    return f"login:account:{hashlib.sha256(normalized_email.strip().lower().encode('utf-8')).hexdigest()[:24]}"


def build_refresh_rate_limit_keys(
    client_ip: Optional[str],
    family_id: Optional[uuid.UUID],
) -> tuple[str, Optional[str]]:
    """
    Builds process-local refresh rate-limit keys using client IP and optional session `family_id`.
    NEVER accepts, hashes, or logs raw refresh tokens.
    """
    ip_part = client_ip or "unknown"
    ip_key = f"refresh:ip:{ip_part}"
    family_key = f"refresh:family:{ip_part}:{family_id}" if family_id is not None else None
    return (ip_key, family_key)
