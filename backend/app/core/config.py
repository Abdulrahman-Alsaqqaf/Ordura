from pathlib import Path
from urllib.parse import quote_plus

from pydantic import computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent


class Settings(BaseSettings):
    """Central application configuration loaded from environment variables or .env file."""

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

    # PostgreSQL Connection Settings
    POSTGRES_SERVER: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = ""
    POSTGRES_DB: str = "ordura_dev"

    # Direct database URL override (optional)
    DATABASE_URL: str | None = None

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
            # Ensure asyncpg driver prefix is present
            if self.DATABASE_URL.startswith("postgresql://"):
                return self.DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://", 1)
            return self.DATABASE_URL

        encoded_user = quote_plus(self.POSTGRES_USER)
        encoded_password = quote_plus(self.POSTGRES_PASSWORD)
        return (
            f"postgresql+asyncpg://{encoded_user}:{encoded_password}"
            f"@{self.POSTGRES_SERVER}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )


settings = Settings()
