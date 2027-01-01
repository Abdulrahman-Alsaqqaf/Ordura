"""Offline tests: heavy or hostile traffic cannot exhaust the server's memory, database connections or event loop."""
import asyncio
from datetime import datetime, timezone
import os
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

os.environ.setdefault("ENVIRONMENT", "testing")

from backend.app.api.deps import get_db
from backend.app.api.v1 import auth
from backend.app.core import security
from backend.app.core.rate_limit import BoundedProcessLocalRateLimiter
from backend.app.main import create_application
from backend.app.models.menu_models import MenuItem
from backend.app.services.analysis_cache import AnalysisCache
from backend.app.services.catalog_pricing_service import CatalogPricingService

LOGIN = "/api/v1/auth/login"
CREDENTIALS = {"email": "s@od.example", "password": "not-the-password"}


def _client(db, limiter=None) -> TestClient:
    app = create_application()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[auth.get_auth_rate_limiter] = lambda: limiter or BoundedProcessLocalRateLimiter()
    return TestClient(app)


@pytest.fixture
def signed_out(monkeypatch):
    """The sign-in route with the database and the audit log replaced; no account matches."""
    for name in ("log_security_event", "switch_to_app_role", "set_auth_email_context"):
        monkeypatch.setattr(auth, name, AsyncMock())
    db = AsyncMock()
    db.in_transaction = MagicMock(return_value=True)
    db.execute.return_value = MagicMock(scalar_one_or_none=MagicMock(return_value=None))
    return db


# --- Request size -----------------------------------------------------------------------------------------------

def test_a_huge_body_is_refused_before_the_route_reads_it(signed_out):
    response = _client(signed_out).post(LOGIN, content=b"a" * 2_000_000, headers={"content-type": "application/json"})
    assert response.status_code == 413
    signed_out.execute.assert_not_called()


def test_a_huge_body_without_a_declared_length_is_refused_too():
    async def run():
        sent, pulled = [], 0

        async def receive():
            nonlocal pulled
            pulled += 1
            return {"type": "http.request", "body": b"a" * 100_000, "more_body": pulled < 200}

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
                 "path": LOGIN, "raw_path": LOGIN.encode(), "query_string": b"", "root_path": "",
                 "headers": [(b"content-type", b"application/json")], "client": ("127.0.0.1", 1),
                 "server": ("127.0.0.1", 80)}
        await create_application()(scope, receive, send)
        return sent[0]["status"], pulled

    status, pulled = asyncio.run(run())
    assert status == 413
    assert pulled < 15


def test_an_ordinary_body_still_reaches_the_route(signed_out):
    assert _client(signed_out).post(LOGIN, json=CREDENTIALS).status_code == 401


# --- Sign-in ----------------------------------------------------------------------------------------------------

def test_only_two_passwords_are_hashed_at_once(monkeypatch):
    """Each Argon2id check takes 64 MiB, and the hosting plan has 512 MB in all."""
    running = peak = 0
    lock = threading.Lock()

    def slow_check(_plain, _hashed):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.03)
        with lock:
            running -= 1
        return False

    monkeypatch.setattr(security, "verify_password", slow_check)

    async def many():
        await asyncio.gather(*(security.verify_password_async("a", "b") for _ in range(12)))

    asyncio.run(many())
    assert peak == 2


def test_sign_in_gives_its_database_connection_back_while_it_checks_the_password(signed_out, monkeypatch):
    connection_free = []

    async def check(_plain, _hashed):
        connection_free.append(signed_out.commit.await_count == 1)
        return False

    monkeypatch.setattr(auth, "verify_password_async", check)
    assert _client(signed_out).post(LOGIN, json=CREDENTIALS).status_code == 401
    assert connection_free == [True]


def test_guessing_one_account_from_many_addresses_is_limited(signed_out, monkeypatch):
    monkeypatch.setattr(auth, "verify_password_async", AsyncMock(return_value=False))
    addresses = iter(f"203.0.113.{n}" for n in range(1, 200))
    monkeypatch.setattr(auth, "_extract_request_metadata", lambda *_: (next(addresses), "agent"))
    client = _client(signed_out, BoundedProcessLocalRateLimiter())

    codes = [client.post(LOGIN, json=CREDENTIALS).status_code for _ in range(60)]
    other = client.post(LOGIN, json={**CREDENTIALS, "email": "other@od.example"}).status_code

    assert codes[0] == 401 and codes[-1] == 429
    assert other == 401


def test_an_account_switched_off_during_the_password_check_cannot_sign_in(signed_out, monkeypatch):
    before = SimpleNamespace(id=uuid4(), tenant_id=uuid4(), hashed_password="h", is_active=True)
    after = SimpleNamespace(**{**vars(before), "is_active": False})
    signed_out.execute.return_value.scalar_one_or_none.side_effect = [before, after]
    monkeypatch.setattr(auth, "verify_password_async", AsyncMock(return_value=True))
    assert _client(signed_out).post(LOGIN, json=CREDENTIALS).status_code == 401


# --- Queries and analysis ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("dishes", [1, 60])
def test_the_price_list_costs_the_same_queries_for_any_menu_size(dishes):
    tenant = uuid4()
    menu = [MenuItem(id=uuid4(), tenant_id=tenant, internal_sku=f"S{n}", canonical_name_ar="صنف", base_price=100,
                     currency="YER", is_active=True, is_available=True, catalog_version=1) for n in range(dishes)]
    for item in menu:
        item.updated_at = datetime(2026, 12, 31, tzinfo=timezone.utc)
    first = MagicMock()
    first.scalars.return_value.all.return_value = menu
    empty = MagicMock()
    empty.scalars.return_value.all.return_value = []
    empty.all.return_value = []
    empty.scalar_one_or_none.return_value = None
    db = AsyncMock()
    db.execute.side_effect = lambda *_a, **_k: first if db.execute.await_count == 1 else empty

    answer = asyncio.run(CatalogPricingService().list_items_pricing(db, tenant_id=tenant))

    assert len(answer) == dishes
    assert db.execute.await_count <= 6


def test_an_unchanged_analysis_runs_once_and_off_the_event_loop():
    cache, threads = AnalysisCache(max_entries=2), []

    def analyse():
        threads.append(threading.get_ident())
        return len(threads)

    async def run():
        first = [await cache.get(("restaurant-a",), ([(1, 2)],), analyse) for _ in range(3)]
        return first, await cache.get(("restaurant-b",), ([(1, 2)],), analyse), await cache.get(("restaurant-a",), ([(1, 3)],), analyse)

    assert asyncio.run(run()) == ([1, 1, 1], 2, 3)
    assert threading.get_ident() not in threads


def test_rows_that_hash_alike_still_never_answer_another_restaurant():
    class SameHash(str):
        __hash__ = lambda self: 1  # noqa: E731

    async def run():
        cache = AnalysisCache(max_entries=4)
        return [await cache.get((who,), ([SameHash(who)],), lambda who=who: who) for who in ("restaurant-a", "restaurant-b")]

    assert asyncio.run(run()) == ["restaurant-a", "restaurant-b"]


def test_pages_opened_together_share_one_analysis():
    cache, runs = AnalysisCache(max_entries=2), []

    def analyse():
        runs.append(1)
        time.sleep(0.05)
        return "report"

    async def run():
        return await asyncio.gather(*(cache.get(("restaurant-a",), (), analyse) for _ in range(5)))

    assert asyncio.run(run()) == ["report"] * 5
    assert len(runs) == 1


def test_a_failed_analysis_is_not_remembered():
    cache = AnalysisCache(max_entries=2)

    def fail():
        raise ValueError("no data")

    async def run():
        with pytest.raises(ValueError):
            await cache.get(("restaurant-a",), (), fail)
        return await cache.get(("restaurant-a",), (), lambda: "report")

    assert asyncio.run(run()) == "report"
