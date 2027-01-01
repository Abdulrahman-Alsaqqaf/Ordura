import ipaddress
import json
import os
import re
from pathlib import Path
from typing import Any, Optional, Union
from urllib.parse import quote_plus, urlsplit

from pydantic import Field, ValidationError, computed_field, field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict
from sqlalchemy.engine.url import URL, make_url

from backend.app.core.exceptions import ConfigurationError, WorkerDatabaseGuardError

BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent

ALLOWED_ENVIRONMENTS: frozenset[str] = frozenset({"development", "testing", "production"})
ALLOWED_JWT_ALGORITHMS: frozenset[str] = frozenset({"HS256", "HS384", "HS512"})
ALLOWED_COOKIE_SAMESITE_VALUES: frozenset[str] = frozenset({"lax", "strict", "none"})
DEFAULT_LOCAL_CORS_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)
MIN_PRODUCTION_SECRET_LENGTH: int = 32
MIN_PRODUCTION_SECRET_UNIQUE_CHARS: int = 8

_KNOWN_INSECURE_DEFAULT_SECRETS: frozenset[str] = frozenset(
    {
        "insecure-dev-key-change-in-production",
        "insecure-dev-jwt-secret-key-change-in-production",
        "dev-partner-key-pepper-v1-secret-32b",
    }
)
_FORBIDDEN_SECRET_PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "replace_with_",
    "insecure-dev",
    "insecure_dev",
    "dev-partner",
    "dev_partner",
    "change-in-production",
    "change_in_production",
    "change_me",
    "changeme",
    "your_secure",
    "your-secure",
    "placeholder",
    "default_secret",
    "default-secret",
    "local_dev",
    "local-dev",
)
_LOCAL_DEV_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})

REQUIRED_APP_DB_ROLE: str = "ordura_app"
REQUIRED_WORKER_QUEUE_ROLE: str = "ordura_worker_queue"
REQUIRED_WORKER_PARSE_ROLE: str = "ordura_worker_parse"
REQUIRED_WORKER_APPLY_ROLE: str = "ordura_worker_apply"

WORKER_ROLE_TO_ENV_VAR: dict[str, str] = {
    REQUIRED_WORKER_QUEUE_ROLE: "WORKER_QUEUE_DATABASE_URL",
    REQUIRED_WORKER_PARSE_ROLE: "WORKER_PARSE_DATABASE_URL",
    REQUIRED_WORKER_APPLY_ROLE: "WORKER_APPLY_DATABASE_URL",
}


def validate_environment_value(raw_env: Any) -> str:
    """
    Validates `ENVIRONMENT` against the strict fail-closed whitelist (`UD-P2-02 Option A`):
    `{"development", "testing", "production"}`.

    Rejects missing, `None`, empty, whitespace-only, or unknown values immediately.
    """
    if raw_env is None or not isinstance(raw_env, str):
        raise ValueError(
            "FAIL-CLOSED CONFIG GUARD: 'ENVIRONMENT' is required and must be one of "
            f"{sorted(ALLOWED_ENVIRONMENTS)}."
        )
    normalized = raw_env.strip().lower()
    if not normalized or normalized not in ALLOWED_ENVIRONMENTS:
        raise ValueError(
            f"FAIL-CLOSED CONFIG GUARD: Unsupported ENVIRONMENT={raw_env!r}. "
            f"Must be explicitly one of {sorted(ALLOWED_ENVIRONMENTS)}."
        )
    return normalized


def validate_jwt_algorithm(raw_algorithm: Any) -> str:
    """
    Validates `JWT_ALGORITHM` against the explicit symmetric HMAC allowlist (`DEF-01 / MR-03`):
    `{"HS256", "HS384", "HS512"}`.

    Rejects `none`, asymmetric algorithms lacking key infrastructure, empty strings, or
    any unlisted value fail-closed across ALL environments.
    """
    if not isinstance(raw_algorithm, str) or not raw_algorithm.strip():
        raise ConfigurationError(
            "FAIL-CLOSED SECURITY CONFIG GUARD: 'JWT_ALGORITHM' must be a non-empty string "
            f"in {sorted(ALLOWED_JWT_ALGORITHMS)}.",
            reason_code="INVALID_JWT_ALGORITHM",
        )
    normalized = raw_algorithm.strip()
    if normalized not in ALLOWED_JWT_ALGORITHMS:
        raise ConfigurationError(
            f"FAIL-CLOSED SECURITY CONFIG GUARD: Unsupported JWT_ALGORITHM={normalized!r}. "
            f"Allowed JWT algorithms: {sorted(ALLOWED_JWT_ALGORITHMS)}.",
            reason_code="INVALID_JWT_ALGORITHM",
        )
    return normalized


def normalize_cors_origin(raw_origin: Any) -> str:
    """
    Validates and normalizes a single explicit HTTP(S) Origin (`DEF-02`).

    Rules:
    - Rejects wildcards (`*`), `'null'`, whitespace/control chars, embedded credentials,
      query strings, fragments, or non-empty paths.
    - Permits ONLY explicit `http://` or `https://` scheme + host (+ optional valid port).
    - Normalizes scheme and hostname to lowercase and strips a single trailing slash.
    """
    if not isinstance(raw_origin, str):
        raise ConfigurationError(
            "FAIL-CLOSED CORS GUARD: Each CORS_ORIGINS entry must be a string.",
            reason_code="INVALID_CORS_ORIGIN",
        )
    candidate = raw_origin.strip()
    if not candidate:
        raise ConfigurationError(
            "FAIL-CLOSED CORS GUARD: Empty origin entry is not allowed in CORS_ORIGINS.",
            reason_code="INVALID_CORS_ORIGIN",
        )
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in candidate):
        raise ConfigurationError(
            "FAIL-CLOSED CORS GUARD: Control characters or whitespace are forbidden in CORS_ORIGINS.",
            reason_code="INVALID_CORS_ORIGIN",
        )
    if "*" in candidate:
        raise ConfigurationError(
            "FAIL-CLOSED CORS GUARD: Wildcard '*' origin is strictly forbidden when credentials "
            "(HttpOnly Refresh Cookies) are enabled.",
            reason_code="WILDCARD_CORS_FORBIDDEN",
        )
    if candidate.lower() == "null":
        raise ConfigurationError(
            "FAIL-CLOSED CORS GUARD: The 'null' origin is forbidden in CORS_ORIGINS.",
            reason_code="INVALID_CORS_ORIGIN",
        )

    cleaned = candidate[:-1] if candidate.endswith("/") else candidate
    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ConfigurationError(
            f"FAIL-CLOSED CORS GUARD: Origin '{cleaned}' must use 'http' or 'https' scheme.",
            reason_code="INVALID_CORS_ORIGIN",
        )
    if not parsed.hostname:
        raise ConfigurationError(
            f"FAIL-CLOSED CORS GUARD: Origin '{cleaned}' is missing a valid hostname.",
            reason_code="INVALID_CORS_ORIGIN",
        )
    if parsed.username is not None or parsed.password is not None:
        raise ConfigurationError(
            "FAIL-CLOSED CORS GUARD: Embedded credentials are forbidden in CORS_ORIGINS.",
            reason_code="INVALID_CORS_ORIGIN",
        )
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ConfigurationError(
            f"FAIL-CLOSED CORS GUARD: Origin '{cleaned}' must not include a path, query, or fragment.",
            reason_code="INVALID_CORS_ORIGIN",
        )
    try:
        port = parsed.port
    except ValueError as exc:
        raise ConfigurationError(
            f"FAIL-CLOSED CORS GUARD: Origin '{cleaned}' contains an invalid port.",
            reason_code="INVALID_CORS_ORIGIN",
        ) from exc

    host = parsed.hostname.lower()
    if ":" in host:
        host_formatted = f"[{host}]"
    else:
        host_formatted = host

    if port is not None:
        return f"{scheme}://{host_formatted}:{port}"
    return f"{scheme}://{host_formatted}"


def parse_cors_origins(raw_value: Any) -> list[str]:
    """
    Parses `CORS_ORIGINS` from a Python list/tuple, JSON array string, or comma-separated string
    into a deduplicated list of normalized explicit HTTP(S) origins (NEVER allows wildcard `*`).
    """
    items: list[Any]
    if raw_value is None:
        items = []
    elif isinstance(raw_value, str):
        stripped = raw_value.strip()
        if not stripped:
            items = []
        elif stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except (ValueError, TypeError) as exc:
                raise ConfigurationError(
                    "FAIL-CLOSED CORS GUARD: 'CORS_ORIGINS' JSON array is malformed.",
                    reason_code="INVALID_CORS_ORIGIN",
                ) from exc
            if not isinstance(parsed, list):
                raise ConfigurationError(
                    "FAIL-CLOSED CORS GUARD: 'CORS_ORIGINS' JSON value must be a list of origin strings.",
                    reason_code="INVALID_CORS_ORIGIN",
                )
            items = parsed
        else:
            items = [part.strip() for part in stripped.split(",")]
    elif isinstance(raw_value, (list, tuple, set, frozenset)):
        items = list(raw_value)
    else:
        raise ConfigurationError(
            "FAIL-CLOSED CORS GUARD: 'CORS_ORIGINS' must be a list or comma-separated string.",
            reason_code="INVALID_CORS_ORIGIN",
        )

    normalized: list[str] = []
    seen: set[str] = set()
    for entry in items:
        origin = normalize_cors_origin(entry)
        if origin not in seen:
            seen.add(origin)
            normalized.append(origin)
    return normalized


def parse_trusted_proxy_ips(raw_value: Any) -> list[str]:
    """
    Parses `TRUSTED_PROXY_IPS` (explicit IP addresses or CIDR ranges) into canonical strings.
    Defaults to empty list so `X-Forwarded-For` is NEVER trusted unless explicitly configured.
    """
    items: list[Any]
    if raw_value is None:
        items = []
    elif isinstance(raw_value, str):
        stripped = raw_value.strip()
        if not stripped:
            items = []
        elif stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except (ValueError, TypeError) as exc:
                raise ConfigurationError(
                    "FAIL-CLOSED SECURITY CONFIG GUARD: 'TRUSTED_PROXY_IPS' JSON array is malformed.",
                    reason_code="INVALID_TRUSTED_PROXY_IPS",
                ) from exc
            if not isinstance(parsed, list):
                raise ConfigurationError(
                    "FAIL-CLOSED SECURITY CONFIG GUARD: 'TRUSTED_PROXY_IPS' JSON value must be a list.",
                    reason_code="INVALID_TRUSTED_PROXY_IPS",
                )
            items = parsed
        else:
            items = [part.strip() for part in stripped.split(",") if part.strip()]
    elif isinstance(raw_value, (list, tuple, set, frozenset)):
        items = list(raw_value)
    else:
        raise ConfigurationError(
            "FAIL-CLOSED SECURITY CONFIG GUARD: 'TRUSTED_PROXY_IPS' must be a list or string.",
            reason_code="INVALID_TRUSTED_PROXY_IPS",
        )

    normalized: list[str] = []
    seen: set[str] = set()
    for entry in items:
        if not isinstance(entry, str) or not entry.strip():
            raise ConfigurationError(
                "FAIL-CLOSED SECURITY CONFIG GUARD: Invalid empty entry in 'TRUSTED_PROXY_IPS'.",
                reason_code="INVALID_TRUSTED_PROXY_IPS",
            )
        try:
            net = ipaddress.ip_network(entry.strip(), strict=False)
        except ValueError as exc:
            raise ConfigurationError(
                f"FAIL-CLOSED SECURITY CONFIG GUARD: Invalid IP/CIDR entry in 'TRUSTED_PROXY_IPS': {entry!r}.",
                reason_code="INVALID_TRUSTED_PROXY_IPS",
            ) from exc
        canonical = str(net)
        if canonical not in seen:
            seen.add(canonical)
            normalized.append(canonical)
    return normalized


def validate_production_secret(field_name: str, value: Optional[str]) -> None:
    """
    Fail-closed validator for sensitive secrets in `ENVIRONMENT == "production"` (`DEF-01 / MR-03`).

    Rejects missing, blank, short (< 32 chars), low-entropy (< 8 unique chars), known default,
    or placeholder (`REPLACE_WITH_*`, `insecure-dev*`, etc.) secrets WITHOUT ever echoing the
    secret value in error messages or logs.
    """
    if value is None or not isinstance(value, str) or not value.strip():
        raise ConfigurationError(
            f"FAIL-CLOSED PRODUCTION GUARD (DEF-01): '{field_name}' is required and must be "
            "a non-empty secret in production (value redacted).",
            reason_code="PRODUCTION_WEAK_SECRET",
        )
    stripped = value.strip()
    lowered = stripped.lower()
    if len(stripped) < MIN_PRODUCTION_SECRET_LENGTH:
        raise ConfigurationError(
            f"FAIL-CLOSED PRODUCTION GUARD (DEF-01): '{field_name}' is too short for production "
            f"(minimum {MIN_PRODUCTION_SECRET_LENGTH} characters required; value redacted).",
            reason_code="PRODUCTION_WEAK_SECRET",
        )
    if stripped in _KNOWN_INSECURE_DEFAULT_SECRETS or any(
        marker in lowered for marker in _FORBIDDEN_SECRET_PLACEHOLDER_MARKERS
    ):
        raise ConfigurationError(
            f"FAIL-CLOSED PRODUCTION GUARD (DEF-01): '{field_name}' uses a forbidden default "
            "or placeholder value in production (value redacted).",
            reason_code="PRODUCTION_PLACEHOLDER_SECRET",
        )
    if len(set(stripped)) < MIN_PRODUCTION_SECRET_UNIQUE_CHARS:
        raise ConfigurationError(
            f"FAIL-CLOSED PRODUCTION GUARD (DEF-01): '{field_name}' has insufficient character "
            "diversity for production (value redacted).",
            reason_code="PRODUCTION_WEAK_SECRET",
        )


def normalize_async_database_url(url: str) -> str:
    """Ensures a PostgreSQL connection URL uses the `postgresql+asyncpg://` driver prefix."""
    cleaned = url.strip()
    if cleaned.startswith("postgresql://"):
        return cleaned.replace("postgresql://", "postgresql+asyncpg://", 1)
    return cleaned


def is_supabase_session_pooler(url: URL) -> bool:
    return (
        url.port == 5432
        and url.database == "postgres"
        and re.fullmatch(r"aws-[0-9]+-[a-z0-9-]+\.pooler\.supabase\.com", url.host or "") is not None
        and url.query.get("ssl") in ("require", "verify-full")
        and set(url.query) == {"ssl"}
    )


def database_login_role(url: URL) -> str | None:
    """Supavisor routes by role.project_ref, while PostgreSQL authenticates the role."""
    username = url.username or ""
    if (url.host or "").endswith(".pooler.supabase.com"):
        if not is_supabase_session_pooler(url):
            return None
        role, separator, project_ref = username.partition(".")
        if separator and re.fullmatch(r"[a-z0-9]{20}", project_ref):
            return role
        return None
    return url.username


def validate_app_database_url(raw_url: Optional[str]) -> str:
    """
    Validates and normalizes `APP_DATABASE_URL` in strict fail-closed mode (F-14).

    Rules:
    - Missing, None, or whitespace-only values are rejected (NEVER falls back to
      `DATABASE_URL` or `POSTGRES_USER`).
    - Must parse cleanly as a PostgreSQL URL via SQLAlchemy's `make_url`.
    - Username MUST be exactly `ordura_app` (rejects `postgres`, `ordura_migrator`,
      worker roles, or any other/missing role).
    - NEVER includes passwords or raw DSN strings in error messages.
    """
    if raw_url is None or not isinstance(raw_url, str) or not raw_url.strip():
        raise RuntimeError(
            "FAIL-CLOSED APP DB GUARD (F-14): 'APP_DATABASE_URL' is required and must be non-empty. "
            "Falling back to DATABASE_URL or POSTGRES_USER is strictly forbidden."
        )

    normalized = normalize_async_database_url(raw_url)
    try:
        parsed = make_url(normalized)
    except Exception:
        raise RuntimeError(
            "FAIL-CLOSED APP DB GUARD (F-14): 'APP_DATABASE_URL' is not a valid PostgreSQL "
            "connection URL (DSN details redacted)."
        ) from None

    driver = (parsed.drivername or "").strip().lower()
    if driver not in {"postgresql", "postgresql+asyncpg"}:
        raise RuntimeError(
            f"FAIL-CLOSED APP DB GUARD (F-14): 'APP_DATABASE_URL' must use a PostgreSQL driver "
            f"('postgresql' or 'postgresql+asyncpg'), got '{driver or '<missing>'}'."
        )

    username = database_login_role(parsed)
    if username != REQUIRED_APP_DB_ROLE:
        role_label = username if username else "<missing>"
        raise RuntimeError(
            f"FAIL-CLOSED APP DB GUARD (F-14): 'APP_DATABASE_URL' must authenticate directly as "
            f"'{REQUIRED_APP_DB_ROLE}', got role '{role_label}'. "
            "Direct least-privilege runtime role connection is mandatory."
        )

    if not parsed.database or not parsed.database.strip():
        raise RuntimeError(
            "FAIL-CLOSED APP DB GUARD (F-14): 'APP_DATABASE_URL' must specify a target database name."
        )

    return normalized


def validate_worker_database_url(
    raw_url: Optional[str],
    *,
    expected_role: str,
    env_var: Optional[str] = None,
) -> str:
    """
    Validates and normalizes a dedicated worker PostgreSQL DSN in strict fail-closed mode
    (`F-14` parity for `ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply`).

    Rules:
    - `expected_role` MUST be one of the 3 approved worker roles.
    - Missing, None, or whitespace-only values are rejected (NEVER falls back to
      `APP_DATABASE_URL`, `DATABASE_URL`, or `POSTGRES_USER`).
    - Must parse cleanly as a PostgreSQL URL via SQLAlchemy's `make_url`.
    - Username MUST equal `expected_role` strictly.
    - NEVER includes passwords or raw DSN strings in error messages.
    """
    if expected_role not in WORKER_ROLE_TO_ENV_VAR:
        raise WorkerDatabaseGuardError(
            f"FAIL-CLOSED WORKER DB GUARD (F-14): Unknown worker role '{expected_role}'. "
            f"Allowed worker roles: {sorted(WORKER_ROLE_TO_ENV_VAR)}."
        )

    var_name = env_var or WORKER_ROLE_TO_ENV_VAR[expected_role]
    if raw_url is None or not isinstance(raw_url, str) or not raw_url.strip():
        raise WorkerDatabaseGuardError(
            f"FAIL-CLOSED WORKER DB GUARD (F-14): '{var_name}' is required and must be non-empty. "
            "Falling back to APP_DATABASE_URL, DATABASE_URL, or POSTGRES_USER is strictly forbidden."
        )

    normalized = normalize_async_database_url(raw_url)
    try:
        parsed = make_url(normalized)
    except Exception:
        raise WorkerDatabaseGuardError(
            f"FAIL-CLOSED WORKER DB GUARD (F-14): '{var_name}' is not a valid PostgreSQL "
            "connection URL (DSN details redacted)."
        ) from None

    driver = (parsed.drivername or "").strip().lower()
    if driver not in {"postgresql", "postgresql+asyncpg"}:
        raise WorkerDatabaseGuardError(
            f"FAIL-CLOSED WORKER DB GUARD (F-14): '{var_name}' must use a PostgreSQL driver "
            f"('postgresql' or 'postgresql+asyncpg'), got '{driver or '<missing>'}'."
        )

    username = database_login_role(parsed)
    if username != expected_role:
        role_label = username if username else "<missing>"
        raise WorkerDatabaseGuardError(
            f"FAIL-CLOSED WORKER DB GUARD (F-14): '{var_name}' must authenticate directly as "
            f"'{expected_role}', got role '{role_label}'. "
            "Direct least-privilege worker role connection is mandatory."
        )

    if not parsed.database or not parsed.database.strip():
        raise WorkerDatabaseGuardError(
            f"FAIL-CLOSED WORKER DB GUARD (F-14): '{var_name}' must specify a target database name."
        )

    return normalized


# Version of the HTTP contract in docs/api/phase2_backend_api_contract.md and of its OpenAPI snapshot.
API_CONTRACT_VERSION = "2.4.0"


class Settings(BaseSettings):
    """
    Central application configuration loaded from environment variables or .env file.

    Direct Runtime DB Role URLs (Backend Architecture v0.1.2 §5.ب–ج, ERD v0.1.6-draft §9.1):
    - Read exclusively from environment variables — NEVER hardcode role passwords in code.
    - Each runtime role (`ordura_app`, `ordura_worker_queue`, `ordura_worker_parse`,
      `ordura_worker_apply`) and migration role (`ordura_migrator`) connects directly
      using its dedicated least-privilege PostgreSQL account without role memberships.
    """

    model_config = SettingsConfigDict(
        env_file=[str(BASE_DIR / ".env"), ".env"],
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """
        Isolate `ENVIRONMENT=testing` from developer `.env` files so a local
        `ordura_dev:5432` `.env` never leaks into offline or isolated test runs.
        """
        if os.environ.get("ENVIRONMENT", "").strip().lower() == "testing":
            return (init_settings, env_settings, file_secret_settings)
        return (init_settings, env_settings, dotenv_settings, file_secret_settings)

    # General App Config
    PROJECT_NAME: str = "ORDURA Ingestion & Analytics API"
    # Strictly required via whitelist {"development", "testing", "production"} — no silent fallback
    ENVIRONMENT: str
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"

    # Explicit CORS & Origin Allowlist (`DEF-02` — Unified across CORSMiddleware and Auth routes)
    # Wildcard '*' is unconditionally forbidden because HttpOnly Refresh Cookies require credentials.
    CORS_ORIGINS: Union[list[str], tuple[str, ...], str] = Field(
        default=",".join(DEFAULT_LOCAL_CORS_ORIGINS),
    )

    # Explicit Trusted Reverse Proxy IPs/CIDRs (`DEF-03` — empty means never trust X-Forwarded-For)
    TRUSTED_PROXY_IPS: Union[list[str], tuple[str, ...], str] = ""

    # PostgreSQL Connection Settings (Legacy fallback / testing override)
    POSTGRES_SERVER: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = ""
    POSTGRES_DB: str = "ordura_dev"

    # Direct database URL override (optional)
    DATABASE_URL: Optional[str] = None

    # Dedicated Least-Privilege Role Connection URLs (env-only; zero hardcoded passwords)
    APP_DATABASE_URL: Optional[str] = None
    WORKER_QUEUE_DATABASE_URL: Optional[str] = None
    WORKER_PARSE_DATABASE_URL: Optional[str] = None
    WORKER_APPLY_DATABASE_URL: Optional[str] = None
    ALEMBIC_DATABASE_URL: Optional[str] = None

    # Dev-Only Mock Partner Authentication (`UD-P2-02 Approved Option A` — Production Fail-Closed)
    ALLOW_DEV_MOCK_PARTNER_AUTH: bool = False
    EMBED_WORKERS_IN_API: bool = False
    DEV_MOCK_PARTNER_CREDENTIALS_JSON: str = ""
    INTAKE_PRODUCTION_KEYS_JSON: str = Field(default="", repr=False)

    # Worker Lifecycle & Maintenance Timing Defaults (`Ingestion Pipeline v0.3.1.1 §6.5`, `LK-8`)
    WORKER_LEASE_SECONDS: int = 60
    WORKER_HEARTBEAT_INTERVAL_SECONDS: int = 20
    WORKER_REAPER_INTERVAL_SECONDS: int = 15
    WORKER_RELEASER_INTERVAL_SECONDS: int = 5
    WORKER_SWEEPER_INTERVAL_SECONDS: int = 60
    WORKER_T2_DEADLINE_SECONDS: int = 45

    # Worker PostgreSQL Session Timeouts (Ingestion Pipeline v0.3.1.1 LK-6 / LK-8)
    WORKER_STATEMENT_TIMEOUT_MS: int = 15000
    WORKER_LOCK_TIMEOUT_MS: int = 5000
    WORKER_IDLE_IN_TX_TIMEOUT_MS: int = 30000
    HEARTBEAT_STATEMENT_TIMEOUT_MS: int = 5000

    # Process-Local Intake Rate-Limiting & Boundary Controls (`Pipeline A9`, Single-Process MVP)
    # Note: Process-local only (no Redis in MVP); effective limit scales with process count.
    INTAKE_RATE_LIMIT_ENABLED: bool = True
    INTAKE_RATE_LIMIT_MAX_REQUESTS: int = 120
    INTAKE_RATE_LIMIT_WINDOW_SECONDS: int = 60
    INTAKE_MAX_PAYLOAD_BYTES: int = 262144
    INTAKE_MAX_JSON_DEPTH: int = 64
    INTAKE_TIMESTAMP_SKEW_WINDOW_SECONDS: int = 300

    # Restaurant Order Operations (`ADR-008` — SLA delay alert only, ZERO auto-rejection)
    ORDER_OPS_ACCEPT_SLA_SECONDS: int = 300

    # Outbound Catalog Synchronization (`ADR-007`, Slice S6 — Outbox / Retry / Circuit Breaker)
    OUTBOUND_SYNC_TIMEOUT_SECONDS: float = 5.0
    # About half an hour of retries: a partner server that sleeps or restarts must not lose updates.
    OUTBOUND_SYNC_MAX_ATTEMPTS: int = 20
    OUTBOUND_SYNC_BASE_BACKOFF_SECONDS: float = 2.0
    OUTBOUND_SYNC_MAX_BACKOFF_SECONDS: float = 120.0
    OUTBOUND_SYNC_CB_FAILURE_THRESHOLD: int = 3
    OUTBOUND_SYNC_CB_RECOVERY_SECONDS: int = 30
    OUTBOUND_SYNC_LEASE_SECONDS: int = 60

    # Security, JWT, Refresh Cookies, CSRF & Auth Rate Limiting (`DEF-01 / MR-03 / DEF-03`)
    SECRET_KEY: str = "insecure-dev-key-change-in-production"
    JWT_SECRET_KEY: str = "insecure-dev-jwt-secret-key-change-in-production"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # HttpOnly Host-Only Refresh Cookie & Double-Submit CSRF Cookie (`Decision Freeze §3, §4`)
    AUTH_REFRESH_COOKIE_NAME: str = "ordura_refresh_token"
    AUTH_REFRESH_COOKIE_PATH: str = "/api/v1/auth"
    AUTH_REFRESH_COOKIE_SAMESITE: str = "lax"
    # None -> auto-resolved: True in production (mandatory), False in local development/testing
    AUTH_REFRESH_COOKIE_SECURE: Optional[bool] = None
    # Non-HttpOnly Host-Only CSRF Cookie (`Path=/` so React SPA can read via document.cookie)
    AUTH_CSRF_COOKIE_NAME: str = "ordura_csrf_token"
    AUTH_CSRF_COOKIE_PATH: str = "/"
    AUTH_CSRF_HEADER_NAME: str = "X-CSRF-Token"

    # Process-Local Auth Rate-Limiting Controls (Single-Process MVP Control — NOT Distributed)
    AUTH_RATE_LIMIT_ENABLED: bool = True
    AUTH_LOGIN_RATE_LIMIT_MAX_REQUESTS: int = 10
    AUTH_LOGIN_IP_RATE_LIMIT_MAX_REQUESTS: int = 30
    # One account from all addresses together, so changing address does not buy more guesses.
    AUTH_LOGIN_ACCOUNT_RATE_LIMIT_MAX_REQUESTS: int = 30
    AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 60
    AUTH_REFRESH_RATE_LIMIT_MAX_REQUESTS: int = 30
    AUTH_REFRESH_FAMILY_RATE_LIMIT_MAX_REQUESTS: int = 15
    AUTH_REFRESH_RATE_LIMIT_WINDOW_SECONDS: int = 60
    AUTH_RATE_LIMIT_MAX_BUCKETS: int = 10000
    # Seconds in which the same browser may present a just-rotated refresh token again and
    # receive the same successor (aborted reloads, several tabs). 0 disables the window.
    AUTH_REFRESH_REPLAY_WINDOW_SECONDS: int = Field(default=15, ge=0, le=60)

    # Partner API Key External Pepper Settings (ADR-003)
    PARTNER_KEY_PEPPER_V1: str = "dev-partner-key-pepper-v1-secret-32b"
    CURRENT_PEPPER_VERSION: int = 1

    @field_validator("ENVIRONMENT", mode="before")
    @classmethod
    def _validate_environment(cls, value: Any) -> str:
        return validate_environment_value(value)

    @field_validator("JWT_ALGORITHM", mode="before")
    @classmethod
    def _validate_jwt_algorithm(cls, value: Any) -> str:
        return validate_jwt_algorithm(value)

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _validate_cors_origins(cls, value: Any) -> list[str]:
        return parse_cors_origins(value)

    @field_validator("TRUSTED_PROXY_IPS", mode="before")
    @classmethod
    def _validate_trusted_proxy_ips(cls, value: Any) -> list[str]:
        return parse_trusted_proxy_ips(value)

    @field_validator("AUTH_REFRESH_COOKIE_SAMESITE", mode="before")
    @classmethod
    def _validate_cookie_samesite(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ConfigurationError(
                "FAIL-CLOSED SECURITY CONFIG GUARD: 'AUTH_REFRESH_COOKIE_SAMESITE' must be one of "
                f"{sorted(ALLOWED_COOKIE_SAMESITE_VALUES)}.",
                reason_code="INVALID_COOKIE_CONFIG",
            )
        normalized = value.strip().lower()
        if normalized not in ALLOWED_COOKIE_SAMESITE_VALUES:
            raise ConfigurationError(
                f"FAIL-CLOSED SECURITY CONFIG GUARD: Invalid AUTH_REFRESH_COOKIE_SAMESITE={value!r}. "
                f"Allowed values: {sorted(ALLOWED_COOKIE_SAMESITE_VALUES)}.",
                reason_code="INVALID_COOKIE_CONFIG",
            )
        return normalized

    @field_validator("AUTH_REFRESH_COOKIE_PATH", "AUTH_CSRF_COOKIE_PATH", mode="before")
    @classmethod
    def _validate_cookie_path(cls, value: Any, info: Any) -> str:
        if not isinstance(value, str) or not value.strip().startswith("/"):
            raise ConfigurationError(
                f"FAIL-CLOSED SECURITY CONFIG GUARD: '{info.field_name}' must start with '/'.",
                reason_code="INVALID_COOKIE_CONFIG",
            )
        return value.strip()

    @field_validator("ORDER_OPS_ACCEPT_SLA_SECONDS")
    @classmethod
    def _validate_order_ops_sla(cls, value: int) -> int:
        if isinstance(value, bool) or value < 30:
            raise ValueError(
                f"'ORDER_OPS_ACCEPT_SLA_SECONDS' must be >= 30 seconds, got {value}."
            )
        return value

    @field_validator(
        "ACCESS_TOKEN_EXPIRE_MINUTES",
        "REFRESH_TOKEN_EXPIRE_DAYS",
        "AUTH_LOGIN_RATE_LIMIT_MAX_REQUESTS",
        "AUTH_LOGIN_IP_RATE_LIMIT_MAX_REQUESTS",
        "AUTH_LOGIN_ACCOUNT_RATE_LIMIT_MAX_REQUESTS",
        "AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS",
        "AUTH_REFRESH_RATE_LIMIT_MAX_REQUESTS",
        "AUTH_REFRESH_FAMILY_RATE_LIMIT_MAX_REQUESTS",
        "AUTH_REFRESH_RATE_LIMIT_WINDOW_SECONDS",
        "AUTH_RATE_LIMIT_MAX_BUCKETS",
    )
    @classmethod
    def _validate_positive_auth_config(cls, value: int, info: Any) -> int:
        if isinstance(value, bool) or value < 1:
            raise ValueError(f"'{info.field_name}' must be >= 1, got {value}.")
        return value

    @field_validator("DEV_MOCK_PARTNER_CREDENTIALS_JSON", mode="before")
    @classmethod
    def _normalize_dev_mock_credentials(cls, value: Any) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ValueError("DEV_MOCK_PARTNER_CREDENTIALS_JSON must be a string.")
        return value

    @field_validator(
        "INTAKE_RATE_LIMIT_MAX_REQUESTS",
        "INTAKE_RATE_LIMIT_WINDOW_SECONDS",
        "INTAKE_TIMESTAMP_SKEW_WINDOW_SECONDS",
    )
    @classmethod
    def _validate_positive_intake_config(cls, value: int, info: Any) -> int:
        if value < 1:
            raise ValueError(f"'{info.field_name}' must be >= 1, got {value}.")
        return value

    @field_validator("INTAKE_MAX_PAYLOAD_BYTES")
    @classmethod
    def _validate_max_payload_bytes(cls, value: int) -> int:
        if value < 1 or value > 262144:
            raise ValueError(
                f"'INTAKE_MAX_PAYLOAD_BYTES' must be between 1 and 262144 bytes, got {value}."
            )
        return value

    @field_validator("INTAKE_MAX_JSON_DEPTH")
    @classmethod
    def _validate_max_json_depth(cls, value: int) -> int:
        if value < 1 or value > 64:
            raise ValueError(
                f"'INTAKE_MAX_JSON_DEPTH' must be between 1 and 64, got {value}."
            )
        return value

    @model_validator(mode="after")
    def _enforce_production_fail_closed_guard(self) -> "Settings":
        validate_production_fail_closed(self)
        return self

    def validate_worker_timing_invariants(self) -> None:
        """Validates `LK-8` worker timing and PostgreSQL timeout invariants (`Pipeline §6.5`)."""
        validate_worker_timing_invariants(self)

    def is_dev_mock_partner_auth_enabled(self) -> bool:
        """
        Returns `True` ONLY when `ENVIRONMENT in {'development', 'testing'}` AND
        `ALLOW_DEV_MOCK_PARTNER_AUTH is True`. Always fails closed in `production`.
        """
        return is_dev_mock_partner_auth_enabled(self)

    def get_partner_pepper(self, version: int = 1) -> str:
        """Retrieves external cryptographic pepper for partner HMAC-SHA256 verification."""
        if version == 1:
            return self.PARTNER_KEY_PEPPER_V1
        pepper = getattr(self, f"PARTNER_KEY_PEPPER_V{version}", None)
        if pepper:
            return pepper
        raise ValueError(f"Unknown partner key pepper version: {version}")

    @property
    def cors_origins_list(self) -> list[str]:
        """Returns normalized explicit CORS / Auth Origins list (never contains '*')."""
        return parse_cors_origins(self.CORS_ORIGINS)

    @property
    def trusted_proxy_networks(
        self,
    ) -> tuple[Union[ipaddress.IPv4Network, ipaddress.IPv6Network], ...]:
        """Returns parsed IPv4/IPv6 trusted proxy networks for gated X-Forwarded-For resolution."""
        return tuple(
            ipaddress.ip_network(entry, strict=False)
            for entry in parse_trusted_proxy_ips(self.TRUSTED_PROXY_IPS)
        )

    @property
    def effective_auth_cookie_secure(self) -> bool:
        """
        Resolves the effective `Secure` attribute for the HttpOnly Refresh Cookie:
        - Production: ALWAYS `True` (`False` is rejected fail-closed at startup).
        - Development / Testing: defaults to `False` unless explicitly set `True`.
        """
        if self.AUTH_REFRESH_COOKIE_SECURE is not None:
            return bool(self.AUTH_REFRESH_COOKIE_SECURE)
        return self.ENVIRONMENT == "production"

    @computed_field
    @property
    def async_database_url(self) -> str:
        """Returns asyncpg-compatible SQLAlchemy connection string with URL-encoded credentials."""
        if self.DATABASE_URL and self.DATABASE_URL.strip():
            return normalize_async_database_url(self.DATABASE_URL)

        encoded_user = quote_plus(self.POSTGRES_USER)
        encoded_password = quote_plus(self.POSTGRES_PASSWORD)
        return (
            f"postgresql+asyncpg://{encoded_user}:{encoded_password}"
            f"@{self.POSTGRES_SERVER}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    @property
    def app_async_database_url(self) -> Optional[str]:
        """
        Direct connection URL for `ordura_app` (F-14 fail-closed).

        - Returns `None` if `APP_DATABASE_URL` is unset or blank — NEVER falls back to
          `async_database_url`, `DATABASE_URL`, or `POSTGRES_USER`.
        - When `APP_DATABASE_URL` is present, validates it via `validate_app_database_url()`
          so any non-`ordura_app` role or invalid PostgreSQL URL fails closed immediately.
        """
        if self.APP_DATABASE_URL is None or not self.APP_DATABASE_URL.strip():
            return None
        return validate_app_database_url(self.APP_DATABASE_URL)

    def resolve_app_database_url(self) -> str:
        """
        Strictly resolves and validates `APP_DATABASE_URL` for application DB initialization.
        Raises `RuntimeError` if missing, empty, invalid, or authenticating as any role other
        than `ordura_app`.
        """
        return validate_app_database_url(self.APP_DATABASE_URL)

    @property
    def alembic_async_database_url(self) -> Optional[str]:
        """
        Direct connection URL for `ordura_migrator` used by Alembic (F-08 fail-closed).
        Returns None if unset; NEVER falls back to DATABASE_URL or POSTGRES_USER defaults.
        """
        if self.ALEMBIC_DATABASE_URL and self.ALEMBIC_DATABASE_URL.strip():
            return normalize_async_database_url(self.ALEMBIC_DATABASE_URL)
        return None

    @property
    def worker_queue_async_database_url(self) -> Optional[str]:
        if self.WORKER_QUEUE_DATABASE_URL is None or not self.WORKER_QUEUE_DATABASE_URL.strip():
            return None
        return validate_worker_database_url(
            self.WORKER_QUEUE_DATABASE_URL,
            expected_role=REQUIRED_WORKER_QUEUE_ROLE,
        )

    @property
    def worker_parse_async_database_url(self) -> Optional[str]:
        if self.WORKER_PARSE_DATABASE_URL is None or not self.WORKER_PARSE_DATABASE_URL.strip():
            return None
        return validate_worker_database_url(
            self.WORKER_PARSE_DATABASE_URL,
            expected_role=REQUIRED_WORKER_PARSE_ROLE,
        )

    @property
    def worker_apply_async_database_url(self) -> Optional[str]:
        if self.WORKER_APPLY_DATABASE_URL is None or not self.WORKER_APPLY_DATABASE_URL.strip():
            return None
        return validate_worker_database_url(
            self.WORKER_APPLY_DATABASE_URL,
            expected_role=REQUIRED_WORKER_APPLY_ROLE,
        )

    def resolve_worker_queue_database_url(self) -> str:
        return validate_worker_database_url(
            self.WORKER_QUEUE_DATABASE_URL,
            expected_role=REQUIRED_WORKER_QUEUE_ROLE,
        )

    def resolve_worker_parse_database_url(self) -> str:
        return validate_worker_database_url(
            self.WORKER_PARSE_DATABASE_URL,
            expected_role=REQUIRED_WORKER_PARSE_ROLE,
        )

    def resolve_worker_apply_database_url(self) -> str:
        return validate_worker_database_url(
            self.WORKER_APPLY_DATABASE_URL,
            expected_role=REQUIRED_WORKER_APPLY_ROLE,
        )


def validate_production_fail_closed(settings_obj: Settings) -> None:
    """
    Mandatory Production & Security Fail-Closed Guard (`UD-P2-02`, `DEF-01 / MR-03`, `DEF-02`).

    Enforced across ALL environments:
    - `JWT_ALGORITHM` must be in `ALLOWED_JWT_ALGORITHMS` (`HS256`, `HS384`, `HS512`).
    - `CORS_ORIGINS` must contain ONLY explicit valid HTTP(S) origins (ZERO wildcard `*`).
    - `AUTH_REFRESH_COOKIE_SAMESITE='none'` requires `effective_auth_cookie_secure=True`.

    Enforced strictly in `ENVIRONMENT == "production"`:
    - Unconditionally rejects `ALLOW_DEV_MOCK_PARTNER_AUTH == True`.
    - Unconditionally rejects any non-empty `DEV_MOCK_PARTNER_CREDENTIALS_JSON`.
    - Unconditionally rejects `DEBUG == True`.
    - Rejects missing, short (< 32 chars), low-entropy, default, or placeholder (`REPLACE_WITH_*`)
      values for `SECRET_KEY`, `JWT_SECRET_KEY`, `PARTNER_KEY_PEPPER_V1`, and the active
      `CURRENT_PEPPER_VERSION` pepper — NEVER echoes secret values in errors or logs.
    - Requires at least one explicit `https://` non-localhost origin in `CORS_ORIGINS`.
    - Rejects `AUTH_REFRESH_COOKIE_SECURE == False`.
    """
    env = validate_environment_value(settings_obj.ENVIRONMENT)
    validate_jwt_algorithm(settings_obj.JWT_ALGORITHM)
    origins = parse_cors_origins(settings_obj.CORS_ORIGINS)

    if (
        settings_obj.AUTH_REFRESH_COOKIE_SAMESITE == "none"
        and not settings_obj.effective_auth_cookie_secure
    ):
        raise ConfigurationError(
            "FAIL-CLOSED SECURITY CONFIG GUARD: AUTH_REFRESH_COOKIE_SAMESITE='none' requires "
            "AUTH_REFRESH_COOKIE_SECURE=true.",
            reason_code="INVALID_COOKIE_CONFIG",
        )

    if env == "production":
        if settings_obj.ALLOW_DEV_MOCK_PARTNER_AUTH:
            raise ConfigurationError(
                "FAIL-CLOSED PRODUCTION GUARD (UD-P2-02): ALLOW_DEV_MOCK_PARTNER_AUTH=true "
                "is strictly forbidden when ENVIRONMENT='production'.",
                reason_code="PRODUCTION_MOCK_AUTH_FORBIDDEN",
            )
        if settings_obj.DEV_MOCK_PARTNER_CREDENTIALS_JSON.strip():
            raise ConfigurationError(
                "FAIL-CLOSED PRODUCTION GUARD (UD-P2-02): Non-empty "
                "DEV_MOCK_PARTNER_CREDENTIALS_JSON is strictly forbidden when "
                "ENVIRONMENT='production' (credentials redacted).",
                reason_code="PRODUCTION_MOCK_CREDENTIALS_FORBIDDEN",
            )
        if settings_obj.DEBUG:
            raise ConfigurationError(
                "FAIL-CLOSED PRODUCTION GUARD (DEF-01): DEBUG=true is strictly forbidden "
                "when ENVIRONMENT='production'.",
                reason_code="PRODUCTION_DEBUG_FORBIDDEN",
            )

        validate_production_secret("SECRET_KEY", settings_obj.SECRET_KEY)
        validate_production_secret("JWT_SECRET_KEY", settings_obj.JWT_SECRET_KEY)
        validate_production_secret("PARTNER_KEY_PEPPER_V1", settings_obj.PARTNER_KEY_PEPPER_V1)
        if settings_obj.CURRENT_PEPPER_VERSION != 1:
            try:
                active_pepper = settings_obj.get_partner_pepper(settings_obj.CURRENT_PEPPER_VERSION)
            except ValueError as exc:
                raise ConfigurationError(
                    "FAIL-CLOSED PRODUCTION GUARD (DEF-01): Active CURRENT_PEPPER_VERSION "
                    "does not resolve to a configured partner pepper (value redacted).",
                    reason_code="PRODUCTION_WEAK_SECRET",
                ) from exc
            validate_production_secret(
                f"PARTNER_KEY_PEPPER_V{settings_obj.CURRENT_PEPPER_VERSION}",
                active_pepper,
            )

        if not origins:
            raise ConfigurationError(
                "FAIL-CLOSED PRODUCTION GUARD (DEF-02): CORS_ORIGINS must define at least one "
                "explicit HTTPS origin in production.",
                reason_code="PRODUCTION_CORS_EMPTY",
            )
        for origin in origins:
            parsed = urlsplit(origin)
            if parsed.scheme.lower() != "https":
                raise ConfigurationError(
                    f"FAIL-CLOSED PRODUCTION GUARD (DEF-02): Production CORS origin '{origin}' "
                    "must use the 'https://' scheme.",
                    reason_code="PRODUCTION_CORS_INSECURE_SCHEME",
                )
            if (parsed.hostname or "").lower() in _LOCAL_DEV_HOSTS:
                raise ConfigurationError(
                    f"FAIL-CLOSED PRODUCTION GUARD (DEF-02): Local development origin '{origin}' "
                    "is forbidden in production CORS_ORIGINS.",
                    reason_code="PRODUCTION_CORS_LOCAL_ORIGIN_FORBIDDEN",
                )

        if not settings_obj.effective_auth_cookie_secure:
            raise ConfigurationError(
                "FAIL-CLOSED PRODUCTION GUARD (DEF-01): AUTH_REFRESH_COOKIE_SECURE=false "
                "is strictly forbidden when ENVIRONMENT='production'.",
                reason_code="PRODUCTION_INSECURE_COOKIE_FORBIDDEN",
            )


def is_dev_mock_partner_auth_enabled(settings_obj: Optional[Settings] = None) -> bool:
    """
    Fail-closed runtime predicate for dev-only mock partner authentication (`UD-P2-02`).

    - Re-validates `ENVIRONMENT` and production invariants (zero silent fallback).
    - Returns `True` ONLY when `ENVIRONMENT in {'development', 'testing'}` AND
      `ALLOW_DEV_MOCK_PARTNER_AUTH is True`.
    """
    cfg = settings_obj if settings_obj is not None else settings
    validate_production_fail_closed(cfg)
    return cfg.ENVIRONMENT in {"development", "testing"} and bool(cfg.ALLOW_DEV_MOCK_PARTNER_AUTH)


def validate_worker_timing_invariants(settings_obj: Optional[Settings] = None) -> None:
    """
    Validates all mandatory `LK-8` worker timing & PostgreSQL session timeout invariants
    (`Ingestion Pipeline v0.3.1.1 §6.5`, `T15`) at worker startup.

    Approved Defaults:
    - Lease = 60s, Heartbeat = 20s, Reaper = 15s, Releaser = 5s, Sweeper = 60s, T2 deadline = 45s
    - statement_timeout = 15000ms, lock_timeout = 5000ms, idle_in_tx = 30000ms, heartbeat_stmt = 5000ms

    Enforced Invariants (fails closed with `ConfigurationError` / `RuntimeError` naming the violated rule):
    1. All timing intervals and timeout settings must be strictly > 0.
    2. `Lease >= 3 * Heartbeat`
    3. `Reaper <= Lease / 4`
    4. `statement_timeout <= Lease / 2`
    5. `idle_in_transaction <= Lease / 2`
    6. `lock_timeout <= statement_timeout`
    7. `T2_deadline < Lease`
    8. `heartbeat_statement_timeout < Heartbeat`
    """
    cfg = settings_obj if settings_obj is not None else settings

    positive_fields = (
        ("WORKER_LEASE_SECONDS", cfg.WORKER_LEASE_SECONDS),
        ("WORKER_HEARTBEAT_INTERVAL_SECONDS", cfg.WORKER_HEARTBEAT_INTERVAL_SECONDS),
        ("WORKER_REAPER_INTERVAL_SECONDS", cfg.WORKER_REAPER_INTERVAL_SECONDS),
        ("WORKER_RELEASER_INTERVAL_SECONDS", cfg.WORKER_RELEASER_INTERVAL_SECONDS),
        ("WORKER_SWEEPER_INTERVAL_SECONDS", cfg.WORKER_SWEEPER_INTERVAL_SECONDS),
        ("WORKER_T2_DEADLINE_SECONDS", cfg.WORKER_T2_DEADLINE_SECONDS),
        ("WORKER_STATEMENT_TIMEOUT_MS", cfg.WORKER_STATEMENT_TIMEOUT_MS),
        ("WORKER_LOCK_TIMEOUT_MS", cfg.WORKER_LOCK_TIMEOUT_MS),
        ("WORKER_IDLE_IN_TX_TIMEOUT_MS", cfg.WORKER_IDLE_IN_TX_TIMEOUT_MS),
        ("HEARTBEAT_STATEMENT_TIMEOUT_MS", cfg.HEARTBEAT_STATEMENT_TIMEOUT_MS),
    )
    for name, val in positive_fields:
        if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
            raise ConfigurationError(
                f"LK-8 INVARIANT VIOLATION [positive_timing]: '{name}' must be a positive integer (> 0), got {val!r}.",
                reason_code="LK8_INVALID_TIMING",
            )

    lease_s = cfg.WORKER_LEASE_SECONDS
    lease_ms = lease_s * 1000
    heartbeat_s = cfg.WORKER_HEARTBEAT_INTERVAL_SECONDS
    heartbeat_ms = heartbeat_s * 1000
    reaper_s = cfg.WORKER_REAPER_INTERVAL_SECONDS
    t2_deadline_s = cfg.WORKER_T2_DEADLINE_SECONDS
    stmt_ms = cfg.WORKER_STATEMENT_TIMEOUT_MS
    lock_ms = cfg.WORKER_LOCK_TIMEOUT_MS
    idle_ms = cfg.WORKER_IDLE_IN_TX_TIMEOUT_MS
    hb_stmt_ms = cfg.HEARTBEAT_STATEMENT_TIMEOUT_MS

    if lease_s < 3 * heartbeat_s:
        raise ConfigurationError(
            f"LK-8 INVARIANT VIOLATION [Lease >= 3 * Heartbeat]: "
            f"WORKER_LEASE_SECONDS ({lease_s}s) must be >= 3 * WORKER_HEARTBEAT_INTERVAL_SECONDS ({3 * heartbeat_s}s).",
            reason_code="LK8_LEASE_HEARTBEAT_VIOLATION",
        )

    if reaper_s * 4 > lease_s:
        raise ConfigurationError(
            f"LK-8 INVARIANT VIOLATION [Reaper <= Lease / 4]: "
            f"WORKER_REAPER_INTERVAL_SECONDS ({reaper_s}s) must be <= WORKER_LEASE_SECONDS / 4 ({lease_s / 4:g}s).",
            reason_code="LK8_REAPER_LEASE_VIOLATION",
        )

    if stmt_ms * 2 > lease_ms:
        raise ConfigurationError(
            f"LK-8 INVARIANT VIOLATION [statement_timeout <= Lease / 2]: "
            f"WORKER_STATEMENT_TIMEOUT_MS ({stmt_ms}ms) must be <= WORKER_LEASE_SECONDS / 2 ({lease_ms // 2}ms).",
            reason_code="LK8_STATEMENT_TIMEOUT_VIOLATION",
        )

    if idle_ms * 2 > lease_ms:
        raise ConfigurationError(
            f"LK-8 INVARIANT VIOLATION [idle_in_transaction <= Lease / 2]: "
            f"WORKER_IDLE_IN_TX_TIMEOUT_MS ({idle_ms}ms) must be <= WORKER_LEASE_SECONDS / 2 ({lease_ms // 2}ms).",
            reason_code="LK8_IDLE_IN_TX_TIMEOUT_VIOLATION",
        )

    if lock_ms > stmt_ms:
        raise ConfigurationError(
            f"LK-8 INVARIANT VIOLATION [lock_timeout <= statement_timeout]: "
            f"WORKER_LOCK_TIMEOUT_MS ({lock_ms}ms) must be <= WORKER_STATEMENT_TIMEOUT_MS ({stmt_ms}ms).",
            reason_code="LK8_LOCK_TIMEOUT_VIOLATION",
        )

    if t2_deadline_s >= lease_s:
        raise ConfigurationError(
            f"LK-8 INVARIANT VIOLATION [T2_deadline < Lease]: "
            f"WORKER_T2_DEADLINE_SECONDS ({t2_deadline_s}s) must be strictly < WORKER_LEASE_SECONDS ({lease_s}s).",
            reason_code="LK8_T2_DEADLINE_VIOLATION",
        )

    if hb_stmt_ms >= heartbeat_ms:
        raise ConfigurationError(
            f"LK-8 INVARIANT VIOLATION [heartbeat_statement_timeout < Heartbeat]: "
            f"HEARTBEAT_STATEMENT_TIMEOUT_MS ({hb_stmt_ms}ms) must be strictly < "
            f"WORKER_HEARTBEAT_INTERVAL_SECONDS ({heartbeat_ms}ms).",
            reason_code="LK8_HEARTBEAT_STATEMENT_TIMEOUT_VIOLATION",
        )


def resolve_validated_worker_settings(
    settings_obj: Optional[Settings] = None,
    *,
    statement_timeout_ms: Optional[int] = None,
    lock_timeout_ms: Optional[int] = None,
    idle_in_transaction_session_timeout_ms: Optional[int] = None,
    heartbeat_statement_timeout_ms: Optional[int] = None,
) -> Settings:
    """
    Resolves current worker configuration and enforces ALL `LK-8` timing invariants fail-closed
    BEFORE any worker engine or session factory is constructed.

    When `settings_obj` is not supplied, instantiates a fresh `Settings()` snapshot so live
    environment variable overrides (never stale import-time snapshots) are always validated.
    Any explicit engine-level timeout overrides are merged into the effective configuration
    and validated against the exact approved `LK-8` inequalities (`Pipeline §6.5`).
    """
    if settings_obj is not None:
        base_cfg = settings_obj
    else:
        try:
            base_cfg = Settings()
        except ValidationError as exc:
            raise ConfigurationError(
                "FAIL-CLOSED WORKER CONFIG GUARD (LK-8): Invalid worker configuration in environment.",
                reason_code="LK8_INVALID_TIMING",
            ) from exc

    overrides: dict[str, Any] = {}
    if statement_timeout_ms is not None:
        overrides["WORKER_STATEMENT_TIMEOUT_MS"] = statement_timeout_ms
    if lock_timeout_ms is not None:
        overrides["WORKER_LOCK_TIMEOUT_MS"] = lock_timeout_ms
    if idle_in_transaction_session_timeout_ms is not None:
        overrides["WORKER_IDLE_IN_TX_TIMEOUT_MS"] = idle_in_transaction_session_timeout_ms
    if heartbeat_statement_timeout_ms is not None:
        overrides["HEARTBEAT_STATEMENT_TIMEOUT_MS"] = heartbeat_statement_timeout_ms

    effective_cfg = base_cfg.model_copy(update=overrides) if overrides else base_cfg
    validate_worker_timing_invariants(effective_cfg)
    return effective_cfg


settings = Settings()


def resolve_app_database_url(
    raw_url: Optional[str] = None,
    *,
    settings_obj: Optional[Settings] = None,
) -> str:
    """
    Central fail-closed resolver for the primary application database DSN (`ordura_app`).

    Resolution order (ZERO fallback to `DATABASE_URL` or `POSTGRES_USER`):
    1. Explicit `raw_url` argument if provided.
    2. Explicit `settings_obj.APP_DATABASE_URL` if `settings_obj` is provided.
    3. Current `os.environ["APP_DATABASE_URL"]` if present in the environment
       (including empty/whitespace values, which are explicitly rejected).
    4. Fresh `Settings().APP_DATABASE_URL` (allows `.env`-configured `APP_DATABASE_URL` in
       deployments while ensuring runtime environment deletions in tests are never shadowed
       by a stale import-time `settings.APP_DATABASE_URL` snapshot).
    """
    if raw_url is not None:
        return validate_app_database_url(raw_url)
    if settings_obj is not None:
        return validate_app_database_url(settings_obj.APP_DATABASE_URL)
    if "APP_DATABASE_URL" in os.environ:
        return validate_app_database_url(os.environ.get("APP_DATABASE_URL"))
    return validate_app_database_url(Settings().APP_DATABASE_URL)


def resolve_worker_database_url(
    expected_role: str,
    raw_url: Optional[str] = None,
    *,
    settings_obj: Optional[Settings] = None,
) -> str:
    """
    Central fail-closed resolver for dedicated worker database DSNs
    (`ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply`).

    Resolution order (ZERO fallback to `APP_DATABASE_URL`, `DATABASE_URL`, or `POSTGRES_USER`):
    1. Explicit `raw_url` argument if provided.
    2. Explicit `settings_obj.<WORKER_*_DATABASE_URL>` if `settings_obj` is provided.
    3. Current `os.environ[<WORKER_*_DATABASE_URL>]` if present in the environment
       (including empty/whitespace values, which are explicitly rejected).
    4. Fresh `Settings()` attribute for `.env` support without stale import-time shadowing.
    """
    if expected_role not in WORKER_ROLE_TO_ENV_VAR:
        raise WorkerDatabaseGuardError(
            f"FAIL-CLOSED WORKER DB GUARD (F-14): Unknown worker role '{expected_role}'. "
            f"Allowed worker roles: {sorted(WORKER_ROLE_TO_ENV_VAR)}."
        )

    env_var = WORKER_ROLE_TO_ENV_VAR[expected_role]
    if raw_url is not None:
        return validate_worker_database_url(raw_url, expected_role=expected_role, env_var=env_var)
    if settings_obj is not None:
        return validate_worker_database_url(
            getattr(settings_obj, env_var, None),
            expected_role=expected_role,
            env_var=env_var,
        )
    if env_var in os.environ:
        return validate_worker_database_url(
            os.environ.get(env_var),
            expected_role=expected_role,
            env_var=env_var,
        )
    return validate_worker_database_url(
        getattr(Settings(), env_var, None),
        expected_role=expected_role,
        env_var=env_var,
    )
