"""Offline tests: the platform read API is closed to restaurants and never carries people or money."""
from datetime import datetime, timezone
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

os.environ.setdefault("ENVIRONMENT", "testing")

from backend.app.api.deps import get_current_active_user, get_db
from backend.app.main import create_application

NOW = datetime(2026, 12, 30, tzinfo=timezone.utc)
PATHS = ("/api/v1/admin/overview", "/api/v1/admin/audit-events")


def _client(role: str, db=None) -> TestClient:
    app = create_application()
    app.dependency_overrides[get_current_active_user] = lambda: SimpleNamespace(role=role, is_active=True)
    app.dependency_overrides[get_db] = lambda: db or AsyncMock()
    return TestClient(app)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("role", ["RESTAURANT_ADMIN", "BRANCH_SUPERVISOR", "CASHIER"])
def test_restaurant_roles_are_refused(path, role):
    db = AsyncMock()
    assert _client(role, db).get(path).status_code == 403
    db.execute.assert_not_called()
    db.scalars.assert_not_called()


@pytest.mark.parametrize("path", PATHS)
def test_signed_out_request_is_refused(path):
    app = create_application()
    app.dependency_overrides[get_db] = lambda: AsyncMock()
    assert TestClient(app).get(path).status_code == 401


def test_overview_groups_rows_by_restaurant():
    first, second = uuid4(), uuid4()
    tenants = [SimpleNamespace(id=i, name=n, is_active=True, created_at=NOW)
               for i, n in ((first, "حازم"), (second, "كاسل"))]
    branch = SimpleNamespace(id=uuid4(), tenant_id=first, name="الرئيسي", code="S-1", district="حدة", is_active=True)
    db = SimpleNamespace(
        scalars=AsyncMock(side_effect=[SimpleNamespace(all=lambda: tenants), [branch]]),
        execute=AsyncMock(side_effect=[[(first, True, "mock_partner_a", "وصّلي")], [(first, "CASHIER", 2)]]))

    hazem, castle = _client("PLATFORM_SUPER_ADMIN", db).get(PATHS[0]).json()["restaurants"]

    assert [b["name"] for b in hazem["branches"]] == ["الرئيسي"]
    assert hazem["apps"] == [{"source_code": "mock_partner_a", "source_name": "وصّلي", "is_active": True}]
    assert hazem["active_users_by_role"] == {"CASHIER": 2}
    assert (castle["branches"], castle["apps"], castle["active_users_by_role"]) == ([], [], {})


def test_contract_has_no_people_money_or_device_fields():
    schemas = create_application().openapi()["components"]["schemas"]
    fields = json.dumps([schemas[name]["properties"] for name in schemas if name.startswith("Platform")])
    for word in ("email", "full_name", "amount", "revenue", "ip_address", "user_agent", "actor", "details", "secret"):
        assert word not in fields
