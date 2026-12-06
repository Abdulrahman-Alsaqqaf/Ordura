import os
import pytest
from httpx import AsyncClient

from backend.app.core.config import settings
from backend.app.core.database import check_db_connection


@pytest.mark.asyncio
async def test_root_health_check_endpoint(client: AsyncClient):
    """Verify that root /health endpoint responds with expected JSON schema and F-14 fail-closed rules."""
    response = await client.get("/health")
    # Response can be 200 (only if valid ordura_app DB connected) or 503 (if unconfigured/offline)
    assert response.status_code in (200, 503)
    data = response.json()

    assert "status" in data
    assert data["status"] in ("healthy", "degraded")
    assert data["service"] == settings.PROJECT_NAME
    assert "version" in data
    assert "database" in data
    assert "connected" in data["database"]
    assert "details" in data["database"]

    if not os.environ.get("APP_DATABASE_URL", "").strip() and settings.app_async_database_url is None:
        assert response.status_code == 503
        assert data["status"] == "degraded"
        assert data["database"]["connected"] is False
    elif response.status_code == 200:
        assert data["status"] == "healthy"
        assert data["database"]["connected"] is True
    else:
        assert data["status"] == "degraded"
        assert data["database"]["connected"] is False


@pytest.mark.asyncio
async def test_v1_health_check_endpoint(client: AsyncClient):
    """Verify that versioned /api/v1/health endpoint responds with expected JSON schema and F-14 fail-closed rules."""
    response = await client.get("/api/v1/health")
    assert response.status_code in (200, 503)
    data = response.json()

    assert "status" in data
    assert data["status"] in ("healthy", "degraded")
    assert data["service"] == settings.PROJECT_NAME
    assert data["database"]["connected"] in (True, False)

    if not os.environ.get("APP_DATABASE_URL", "").strip() and settings.app_async_database_url is None:
        assert response.status_code == 503
        assert data["status"] == "degraded"
        assert data["database"]["connected"] is False


def test_settings_configuration():
    """Verify core settings load properly with expected defaults and fail-closed app URL behavior."""
    assert settings.PROJECT_NAME is not None
    assert settings.API_V1_PREFIX == "/api/v1"
    assert settings.async_database_url.startswith("postgresql+asyncpg://")
    if settings.APP_DATABASE_URL and settings.APP_DATABASE_URL.strip():
        assert settings.app_async_database_url is not None
        assert settings.app_async_database_url.startswith("postgresql+asyncpg://")
    else:
        assert settings.app_async_database_url is None


@pytest.mark.asyncio
async def test_db_check_function_contract():
    """Verify check_db_connection returns a (bool, str) tuple without crashing."""
    is_connected, details = await check_db_connection()
    assert isinstance(is_connected, bool)
    assert isinstance(details, str)
    if not os.environ.get("APP_DATABASE_URL", "").strip() and settings.app_async_database_url is None:
        assert is_connected is False
        assert "FAIL-CLOSED APP DB GUARD (F-14)" in details
