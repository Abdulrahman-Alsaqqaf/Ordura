"""Offline tests: asking for a new password reveals nothing, and only the right admin sees the request."""
from datetime import datetime, timedelta, timezone
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

os.environ.setdefault("ENVIRONMENT", "testing")

from backend.app.api.deps import get_current_active_user, get_db
from backend.app.api.v1 import auth
from backend.app.core.rate_limit import BoundedProcessLocalRateLimiter
from backend.app.main import create_application
from backend.app.models.user import User

PATH = "/api/v1/auth/password/reset-requests"
NOW = datetime(2026, 12, 30, 20, 0, tzinfo=timezone.utc)
RESTAURANT = uuid4()


def _user(role="CASHIER", tenant_id=RESTAURANT, is_active=True) -> User:
    return User(id=uuid4(), role=role, tenant_id=tenant_id, is_active=is_active, full_name="سالم", email="s@od.example")


def _client(db, actor=None) -> TestClient:
    app = create_application()
    app.dependency_overrides[get_db] = lambda: db
    limiter = BoundedProcessLocalRateLimiter()
    app.dependency_overrides[auth.get_auth_rate_limiter] = lambda: limiter
    if actor is not None:
        app.dependency_overrides[get_current_active_user] = lambda: actor
    return TestClient(app)


@pytest.fixture
def events(monkeypatch):
    log = AsyncMock()
    monkeypatch.setattr(auth, "log_security_event", log)
    monkeypatch.setattr(auth, "switch_to_app_role", AsyncMock())
    monkeypatch.setattr(auth, "set_auth_email_context", AsyncMock())
    return log


def _db(user) -> AsyncMock:
    db = AsyncMock()
    db.in_transaction = MagicMock(return_value=True)
    db.scalar.return_value = user
    return db


@pytest.mark.parametrize("user", [_user(), _user(is_active=False), _user("PLATFORM_SUPER_ADMIN", None), None])
def test_answer_is_the_same_for_every_account(events, user):
    response = _client(_db(user)).post(PATH, json={"email": "S@od.example"})

    assert (response.status_code, response.json()) == (202, {"received": True})
    logged = events.await_args.kwargs
    known = user is not None and user.is_active and user.tenant_id is not None
    assert logged["resource_id"] == (str(user.id) if known else None)
    assert logged["tenant_id"] == (RESTAURANT if known else None)


def test_repeated_requests_are_limited(events):
    client = _client(_db(None))
    codes = [client.post(PATH, json={"email": "s@od.example"}).status_code for _ in range(30)]
    assert codes[0] == 202 and codes[-1] == 429


def _list(actor, rows, people) -> list[dict]:
    db = AsyncMock()
    db.execute.side_effect = [rows, [(p, "حازم") for p in people]]
    response = _client(db, actor).get(PATH)
    assert response.status_code == 200
    return response.json()


def _requested(user, at=NOW):
    return ("PASSWORD_RESET_REQUESTED", str(user.id), str(user.id), at)


def test_each_admin_sees_only_accounts_they_may_reset():
    cashier, supervisor, manager = _user(), _user("BRANCH_SUPERVISOR"), _user("RESTAURANT_ADMIN")
    people = [cashier, supervisor, manager]
    rows = [_requested(p) for p in people]

    own = _list(_user("RESTAURANT_ADMIN"), rows, people)
    platform = _list(_user("PLATFORM_SUPER_ADMIN", None), rows, people)

    assert {r["user_id"] for r in own} == {str(cashier.id), str(supervisor.id)}
    assert [r["user_id"] for r in platform] == [str(manager.id)]


@pytest.mark.parametrize("role", ["CASHIER", "BRANCH_SUPERVISOR"])
def test_staff_cannot_list_requests(role):
    db = AsyncMock()
    assert _client(db, _user(role)).get(PATH).status_code == 403
    db.execute.assert_not_called()


@pytest.mark.parametrize("event", ["PASSWORD_RESET", "PASSWORD_CHANGE", "USER_LOGIN_SUCCESS"])
def test_request_closes_once_the_person_can_sign_in(event):
    cashier, admin = _user(), _user("RESTAURANT_ADMIN")
    actor_id, resource = (str(cashier.id), str(uuid4())) if event == "USER_LOGIN_SUCCESS" else (str(admin.id), str(cashier.id))

    later = (event, actor_id, resource, NOW + timedelta(minutes=5))
    earlier = (event, actor_id, resource, NOW - timedelta(minutes=5))

    assert _list(admin, [_requested(cashier), later], [cashier]) == []
    assert len(_list(admin, [earlier, _requested(cashier)], [cashier])) == 1
