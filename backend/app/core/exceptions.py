"""
ORDURA Domain Exceptions (HTTP-Independent).

Defines structured, domain-level exceptions used across Phase 2 configuration,
ingestion contract validation, partner adapters, worker lifecycle fencing,
and database role guards.

Design Guardrails:
- Strictly decoupled from HTTP / FastAPI (zero `fastapi` or `starlette` imports).
- Never embeds raw secrets, credentials, passwords, or raw PostgreSQL DSN strings.
- Carries deterministic `reason_code` values aligned with `Ingestion Pipeline v0.3.1.1`
  and `Migration 002` constraints.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional


class OrduraDomainError(Exception):
    """Base domain exception independent of transport/HTTP layer."""

    default_reason_code: str = "DOMAIN_ERROR"

    def __init__(
        self,
        message: str,
        *,
        reason_code: Optional[str] = None,
        details: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self.reason_code: str = (reason_code or self.default_reason_code).strip()
        self.message: str = message
        self.details: dict[str, Any] = dict(details) if details is not None else {}
        super().__init__(message)

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(reason_code={self.reason_code!r}, "
            f"message={self.message!r})"
        )


class ParseError(OrduraDomainError):
    """
    Permanent payload parsing or adapter transformation error (`TPr -> REJECTED`).
    Expected `reason_code` values include `PARSE_ERROR`, `MISSING_FIELD`,
    `UNSUPPORTED_EVENT`, and `MALFORMED_JSON`.
    """

    default_reason_code: str = "PARSE_ERROR"


class ContractValidationError(OrduraDomainError):
    """
    Canonical event contract validation or timestamp resolution error (`T2 -> REJECTED_INVALID`).
    Expected `reason_code` values include `INVALID_CONTRACT`, `MISSING_REQUIRED_STATUS`,
    `MISSING_DECLARED_TIMEZONE`, `INVALID_DECLARED_TIMEZONE`, `INVALID_TIMESTAMP`,
    `AMBIGUOUS_LOCAL_TIMESTAMP`, `NONEXISTENT_LOCAL_TIMESTAMP`, and `CONFLICTING_FRESHNESS_TOKENS`.
    """

    default_reason_code: str = "INVALID_CONTRACT"


class LeaseLostRollbackSignal(OrduraDomainError):
    """
    Internal control signal raised when `Heartbeat` returns 0 rows or `L3 CAS` fails
    (`LK-2` / `LK-4`), instructing the worker transaction to execute full `ROLLBACK`.
    """

    default_reason_code: str = "LEASE_LOST"


class IntakeAuthError(OrduraDomainError):
    """
    Authentication or binding failure in `Pre-Auth` before any database write (`0 rows`).
    Never reveals internal secret material or binding details.
    """

    default_reason_code: str = "INTAKE_AUTH_FAILED"


class SourceConfigNotReadyError(OrduraDomainError):
    """
    Fail-closed readiness error raised in `Pre-Auth` when an authenticated source
    has no provisioned `public.source_configs` row (`UD-P2-05 Option A` — `0 rows`).
    """

    default_reason_code: str = "SOURCE_CONFIG_NOT_READY"


class RateLimitExceededError(OrduraDomainError):
    """
    Raised when an authenticated integration exceeds the process-local intake rate limit
    (`Pipeline A9` — single-process MVP control; `0 rows`).
    """

    default_reason_code: str = "RATE_LIMIT_EXCEEDED"

    def __init__(
        self,
        message: str = "Process-local intake rate limit exceeded.",
        *,
        reason_code: Optional[str] = None,
        retry_after_seconds: Optional[int] = None,
        details: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self.retry_after_seconds: Optional[int] = retry_after_seconds
        super().__init__(message, reason_code=reason_code, details=details)


class TransientProcessingError(OrduraDomainError):
    """
    Retryable infrastructure or deadline error (`TF -> QUEUED` with backoff, up to 5 attempts).
    Examples: `LOCK_TIMEOUT`, `T2_DEADLINE`, `DB_TRANSIENT_ERROR`.
    """

    default_reason_code: str = "TRANSIENT_ERROR"


class AdapterDriftError(OrduraDomainError):
    """
    Raised in `PARSE_RAW` when existing `APPLY_EVENT` jobs for a `raw_event_id` disagree
    in count or `adapter_version` (`T32 -> NEEDS_REVIEW / ADAPTER_DRIFT`).
    """

    default_reason_code: str = "ADAPTER_DRIFT"


class ConfigurationError(RuntimeError, OrduraDomainError):
    """
    Fail-closed startup or configuration invariant violation (subclasses `RuntimeError`).
    Used for invalid `ENVIRONMENT`, `Production Fail-Closed Guard` (`UD-P2-02`), and
    `LK-8` worker timing invariant failures (`T15`).
    """

    default_reason_code: str = "CONFIGURATION_ERROR"

    def __init__(
        self,
        message: str,
        *,
        reason_code: Optional[str] = None,
        details: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self.reason_code = (reason_code or self.default_reason_code).strip()
        self.message = message
        self.details = dict(details) if details is not None else {}
        RuntimeError.__init__(self, message)


class WorkerDatabaseGuardError(RuntimeError, OrduraDomainError):
    """
    Fail-closed worker DSN or live PostgreSQL role identity violation (subclasses `RuntimeError`).
    Mirrors `F-14` enforcement for `ordura_worker_queue`, `ordura_worker_parse`, and
    `ordura_worker_apply`.
    """

    default_reason_code: str = "WORKER_DB_GUARD_VIOLATION"

    def __init__(
        self,
        message: str,
        *,
        reason_code: Optional[str] = None,
        details: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self.reason_code = (reason_code or self.default_reason_code).strip()
        self.message = message
        self.details = dict(details) if details is not None else {}
        RuntimeError.__init__(self, message)


__all__ = [
    "OrduraDomainError",
    "ParseError",
    "ContractValidationError",
    "LeaseLostRollbackSignal",
    "IntakeAuthError",
    "SourceConfigNotReadyError",
    "RateLimitExceededError",
    "TransientProcessingError",
    "AdapterDriftError",
    "ConfigurationError",
    "WorkerDatabaseGuardError",
]
