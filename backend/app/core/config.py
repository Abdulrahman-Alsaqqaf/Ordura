import os
from pathlib import Path
from typing import Optional
from urllib.parse import quote_plus

from pydantic import computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine.url import make_url

BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent
REQUIRED_APP_DB_ROLE: str = "ordura_app"


def normalize_async_database_url(url: str) -> str:
    """Ensures a PostgreSQL connection URL uses the `postgresql+asyncpg://` driver prefix."""
    cleaned = url.strip()
    if cleaned.startswith("postgresql://"):
        return cleaned.replace("postgresql://", "postgresql+asyncpg://", 1)
    return cleaned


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

    username = parsed.username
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

    # General App Config
    PROJECT_NAME: str = "ORDURA Ingestion & Analytics API"
    ENVIRONMENT: str = "development"
    DEBUG: bool = True
    API_V1_PREFIX: str = "/api/v1"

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

    # Worker PostgreSQL Session Timeouts (Ingestion Pipeline v0.3.1.1 LK-6 / LK-8)
    WORKER_STATEMENT_TIMEOUT_MS: int = 15000
    WORKER_LOCK_TIMEOUT_MS: int = 5000
    WORKER_IDLE_IN_TX_TIMEOUT_MS: int = 30000
    HEARTBEAT_STATEMENT_TIMEOUT_MS: int = 5000

    # Security, JWT & Tokens
    SECRET_KEY: str = "insecure-dev-key-change-in-production"
    JWT_SECRET_KEY: str = "insecure-dev-jwt-secret-key-change-in-production"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # Partner API Key External Pepper Settings (ADR-003)
    PARTNER_KEY_PEPPER_V1: str = "dev-partner-key-pepper-v1-secret-32b"
    CURRENT_PEPPER_VERSION: int = 1

    def get_partner_pepper(self, version: int = 1) -> str:
        """Retrieves external cryptographic pepper for partner HMAC-SHA256 verification."""
        if version == 1:
            return self.PARTNER_KEY_PEPPER_V1
        pepper = getattr(self, f"PARTNER_KEY_PEPPER_V{version}", None)
        if pepper:
            return pepper
        raise ValueError(f"Unknown partner key pepper version: {version}")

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
        if self.WORKER_QUEUE_DATABASE_URL and self.WORKER_QUEUE_DATABASE_URL.strip():
            return normalize_async_database_url(self.WORKER_QUEUE_DATABASE_URL)
        return None

    @property
    def worker_parse_async_database_url(self) -> Optional[str]:
        if self.WORKER_PARSE_DATABASE_URL and self.WORKER_PARSE_DATABASE_URL.strip():
            return normalize_async_database_url(self.WORKER_PARSE_DATABASE_URL)
        return None

    @property
    def worker_apply_async_database_url(self) -> Optional[str]:
        if self.WORKER_APPLY_DATABASE_URL and self.WORKER_APPLY_DATABASE_URL.strip():
            return normalize_async_database_url(self.WORKER_APPLY_DATABASE_URL)
        return None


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
