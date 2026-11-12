import pytest
from httpx import AsyncClient

from backend.app.core.config import settings
from backend.app.core.database import check_db_connection


@pytest.mark.asyncio
async def test_root_health_check_endpoint(client: AsyncClient):
    """Verify that root /health endpoint responds with expected JSON schema."""
    response = await client.get("/health")
    # Response can be 200 (if DB connected) or 503 (if DB offline), both are valid health responses
    assert response.status_code in (200, 503)
    data = response.json()

    assert "status" in data
    assert data["status"] in ("healthy", "degraded")
    assert data["service"] == settings.PROJECT_NAME
    assert "version" in data
    assert "database" in data
    assert "connected" in data["database"]
    assert "details" in data["database"]


@pytest.mark.asyncio
async def test_v1_health_check_endpoint(client: AsyncClient):
    """Verify that versioned /api/v1/health endpoint responds with expected JSON schema."""
    response = await client.get("/api/v1/health")
    assert response.status_code in (200, 503)
    data = response.json()

    assert "status" in data
    assert data["status"] in ("healthy", "degraded")
    assert data["service"] == settings.PROJECT_NAME
    assert data["database"]["connected"] in (True, False)


def test_settings_configuration():
    """Verify core settings load properly with expected defaults."""
    assert settings.PROJECT_NAME is not None
    assert settings.API_V1_PREFIX == "/api/v1"
    assert settings.async_database_url.startswith("postgresql+asyncpg://")


@pytest.mark.asyncio
async def test_db_check_function_contract():
    """Verify check_db_connection returns a (bool, str) tuple without crashing."""
    is_connected, details = await check_db_connection()
    assert isinstance(is_connected, bool)
    assert isinstance(details, str)
