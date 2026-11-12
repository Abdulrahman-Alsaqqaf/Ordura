import os
import pytest
from httpx import ASGITransport, AsyncClient

# Set testing environment variable before importing app modules
os.environ["ENVIRONMENT"] = "testing"
os.environ["DEBUG"] = "true"

from backend.app.main import app


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client():
    """Async HTTP client fixture configured with the FastAPI ASGI transport."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
