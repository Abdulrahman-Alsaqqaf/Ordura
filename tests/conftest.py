import os
import pytest
from httpx import ASGITransport, AsyncClient

from tests.db_guard import (
    assert_safe_test_db_name,
    assert_safe_test_db_url,
    get_allowed_functional_session_users,
    get_expected_isolated_port,
)

# Set testing environment variables and enforce isolated PostgreSQL instance BEFORE importing app modules
os.environ["ENVIRONMENT"] = "testing"
os.environ["DEBUG"] = "true"

_expected_port = get_expected_isolated_port()
_allowed_test_users = get_allowed_functional_session_users()

if os.environ.get("ORDURA_TEST_DATABASE_URL", "").strip():
    test_db_url = os.environ["ORDURA_TEST_DATABASE_URL"].strip()
    assert_safe_test_db_url(
        test_db_url,
        scope="functional",
        expected_port=_expected_port,
        allowed_users=_allowed_test_users,
    )
    os.environ["DATABASE_URL"] = test_db_url
else:
    target_test_db = assert_safe_test_db_name(
        os.environ.get("ORDURA_TEST_DB", "ordura_test"),
        scope="functional",
    )
    os.environ["POSTGRES_DB"] = target_test_db
    os.environ["POSTGRES_PORT"] = str(_expected_port)
    if os.environ.get("DATABASE_URL", "").strip():
        assert_safe_test_db_url(
            os.environ["DATABASE_URL"],
            scope="functional",
            expected_port=_expected_port,
            allowed_users=_allowed_test_users,
        )

from backend.app.core.config import settings

# Fail closed before any SQLAlchemy engine or test can touch a non-test database or port 5432
assert_safe_test_db_url(
    settings.async_database_url,
    scope="functional",
    expected_port=_expected_port,
    allowed_users=_allowed_test_users,
)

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
