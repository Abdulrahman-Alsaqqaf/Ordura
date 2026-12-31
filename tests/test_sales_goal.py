"""Offline tests: the monthly sales goal is kept as events, and only the restaurant admin changes it."""
from datetime import datetime, timezone
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

os.environ.setdefault("ENVIRONMENT", "testing")

from backend.app.api.deps import get_db, require_tenant_dashboard_user
from backend.app.api.v1 import sales_goal
from backend.app.main import create_application
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.permission_service import PermissionDeniedError

NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)
BRANCH = uuid4()
PATH = f"/api/v1/insights/sales-goal?branch_id={BRANCH}"


@pytest.fixture
def call(monkeypatch):
    log, permission = AsyncMock(), AsyncMock()
    monkeypatch.setattr(sales_goal, "log_security_event", log)
    monkeypatch.setattr(sales_goal, "clear_rls_context", AsyncMock())
    monkeypatch.setattr(sales_goal.default_permission_service, "assert_has_permission", permission)

    def run(method, role="RESTAURANT_ADMIN", saved=None, denied=False, branch=BRANCH, **kwargs):
        db = AsyncMock()
        db.scalar.return_value = branch
        permission.side_effect = PermissionDeniedError("orders.read") if denied else None
        row = SimpleNamespace(details={"goal_yer": saved}, created_at=NOW) if saved != "none" else None
        db.execute.return_value = SimpleNamespace(first=lambda: row)
        principal = TenantDashboardPrincipal(
            user_id=uuid4(), tenant_id=uuid4(), role=role, email="s@od.example", assigned_branch_ids=frozenset({BRANCH}))
        app = create_application()
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[require_tenant_dashboard_user] = lambda: principal
        return TestClient(app).request(method, PATH, **kwargs), db, log

    return run


def test_reads_the_latest_goal_and_none_before_the_first(call):
    for role in ("RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"):
        assert call("GET", role, saved="2500000")[0].json()["goal_yer"] == "2500000"
    for saved in ("none", None):
        assert call("GET", saved=saved)[0].json() == {"branch_id": str(BRANCH), "goal_yer": None, "set_at": None}


def test_admin_sets_and_removes_the_goal(call):
    response, db, log = call("PUT", saved="2500000", json={"goal_yer": 2500000})
    assert response.status_code == 200
    assert log.await_args.kwargs["details"] == {"goal_yer": "2500000"}
    assert log.await_args.kwargs["resource_id"] == str(BRANCH)
    db.commit.assert_awaited_once()

    assert call("PUT", json={"goal_yer": None})[2].await_args.kwargs["details"] == {"goal_yer": None}


@pytest.mark.parametrize("goal", [0, -5, 999, 1500.5, 10**11, "x"])
def test_refuses_a_goal_that_is_not_a_plain_amount(call, goal):
    response, _, log = call("PUT", json={"goal_yer": goal})
    assert response.status_code == 422
    log.assert_not_awaited()


@pytest.mark.parametrize("case", [
    dict(method="PUT", role="BRANCH_SUPERVISOR", json={"goal_yer": 5000}),
    dict(method="PUT", role="CASHIER", json={"goal_yer": 5000}),
    dict(method="GET", role="CASHIER"),
    dict(method="GET", role="BRANCH_SUPERVISOR", denied=True),
    dict(method="PUT", branch=None, json={"goal_yer": 5000}),
])
def test_refuses_other_roles_and_branches(call, case):
    response, db, log = call(**case)
    assert response.status_code == 403
    log.assert_not_awaited()
    db.commit.assert_not_awaited()
