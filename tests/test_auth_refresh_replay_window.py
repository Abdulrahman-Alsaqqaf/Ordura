"""
Offline tests for the short replay window on `POST /api/v1/auth/refresh`.

A page reload can abort a refresh after the server rotated the token but before the browser
stored the new cookie, and several tabs can present the same token together. Within the window
the same browser receives the same successor token. Outside it, or from another browser, the
existing Token Reuse Detection revokes the whole session family.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import os
import uuid

from httpx import ASGITransport, AsyncClient
import pytest

os.environ.setdefault("ENVIRONMENT", "testing")

from backend.app.api.deps import get_db  # noqa: E402
from backend.app.api.v1.auth import get_auth_rate_limiter, get_auth_session_service  # noqa: E402
from backend.app.core.rate_limit import BoundedProcessLocalRateLimiter  # noqa: E402
from backend.app.core.refresh_replay import RefreshReplayWindow, get_refresh_replay_window  # noqa: E402
from backend.app.core.security import hash_password  # noqa: E402
from backend.app.main import create_application  # noqa: E402
from tests.test_pre_phase3_slice2_auth_security import (  # noqa: E402
    _assert_double_submit_cookies,
    _build_cookie_header,
    _extract_cookie_value,
    _extract_set_cookie_header,
    _FakeAuthAsyncSession,
    _FakeUserRecord,
    _InMemoryAtomicAuthSessionService,
    _make_valid_prod_settings,
)

ORIGIN = "https://app.ordura.example"
PASSWORD = "ReplayPass!2026"
EMAIL = "replay@restaurant-alpha.example"
BROWSER = "Mozilla/5.0 replay-test"


class _Harness:
    def __init__(self, client, cfg, svc, user, audit_logs, clock):
        self.client, self.cfg, self.svc = client, cfg, svc
        self.user, self.audit_logs, self.clock = user, audit_logs, clock

    async def login(self) -> tuple[str, str]:
        response = await self.client.post(
            "/api/v1/auth/login",
            json={"email": EMAIL, "password": PASSWORD},
            headers={"Origin": ORIGIN, "User-Agent": BROWSER},
        )
        assert response.status_code == 200
        self.client.cookies.clear()
        return _assert_double_submit_cookies(response, cfg=self.cfg, expect_secure=True)

    async def send(self, path: str, token: str, csrf: str, agent: str = BROWSER, header_csrf=None):
        response = await self.client.post(
            f"/api/v1/auth/{path}",
            headers={
                "Origin": ORIGIN,
                "User-Agent": agent,
                "X-CSRF-Token": header_csrf or csrf,
                "Cookie": _build_cookie_header(refresh_token=token, csrf_token=csrf, cfg=self.cfg),
            },
        )
        self.client.cookies.clear()
        return response

    def cookie(self, response) -> str:
        return _extract_cookie_value(
            _extract_set_cookie_header(response, self.cfg.AUTH_REFRESH_COOKIE_NAME)
        )

    @property
    def session(self) -> dict:
        return next(reversed(self.svc.sessions_by_family.values()))


@asynccontextmanager
async def _harness(**settings_overrides):
    user = _FakeUserRecord(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        email=EMAIL,
        hashed_password=hash_password(PASSWORD),
        full_name="Replay Admin",
        role="RESTAURANT_ADMIN",
        is_active=True,
    )
    users = {user.id: user}
    audit_logs: list[dict] = []
    clock = [1000.0]
    svc = _InMemoryAtomicAuthSessionService(users, yield_inside_lock=True)
    limiter = BoundedProcessLocalRateLimiter()
    window = RefreshReplayWindow(clock=lambda: clock[0])

    async def _fake_get_db():
        yield _FakeAuthAsyncSession(users, audit_logs=audit_logs)

    cfg = _make_valid_prod_settings(CORS_ORIGINS=[ORIGIN], **settings_overrides)
    app = create_application(cfg)
    app.dependency_overrides[get_db] = _fake_get_db
    app.dependency_overrides[get_auth_session_service] = lambda: svc
    app.dependency_overrides[get_auth_rate_limiter] = lambda: limiter
    app.dependency_overrides[get_refresh_replay_window] = lambda: window
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://api.ordura.example"
    ) as client:
        yield _Harness(client, cfg, svc, user, audit_logs, clock)


@pytest.mark.asyncio
async def test_aborted_reload_receives_same_successor_and_session_survives():
    async with _harness() as h:
        old, csrf = await h.login()
        first = await h.send("refresh", old, csrf)
        replay = await h.send("refresh", old, csrf)
        assert (first.status_code, replay.status_code) == (200, 200)
        assert h.cookie(replay) == h.cookie(first)
        assert h.session["status"] == "ACTIVE"
        assert (await h.send("refresh", h.cookie(replay), csrf)).status_code == 200


@pytest.mark.asyncio
async def test_three_tabs_opened_together_all_stay_signed_in():
    async with _harness() as h:
        old, csrf = await h.login()
        responses = await asyncio.gather(*(h.send("refresh", old, csrf) for _ in range(3)))
        assert [r.status_code for r in responses] == [200, 200, 200]
        assert len({h.cookie(r) for r in responses}) == 1
        active = [t for t in h.svc.tokens_by_id.values() if t["status"] == "ACTIVE"]
        assert len(active) == 1


@pytest.mark.asyncio
async def test_replay_returns_latest_successor_after_a_further_rotation():
    async with _harness() as h:
        old, csrf = await h.login()
        second = h.cookie(await h.send("refresh", old, csrf))
        third = h.cookie(await h.send("refresh", second, csrf))
        assert h.cookie(await h.send("refresh", old, csrf)) == third


@pytest.mark.asyncio
async def test_replay_after_the_window_revokes_the_family():
    async with _harness() as h:
        old, csrf = await h.login()
        newer = h.cookie(await h.send("refresh", old, csrf))
        h.clock[0] += h.cfg.AUTH_REFRESH_REPLAY_WINDOW_SECONDS + 0.1
        assert (await h.send("refresh", old, csrf)).status_code == 401
        assert h.session["revoked_reason"] == "TOKEN_REUSE_DETECTED"
        assert (await h.send("refresh", newer, csrf)).status_code == 401


@pytest.mark.asyncio
async def test_replay_from_another_browser_revokes_the_family():
    async with _harness() as h:
        old, csrf = await h.login()
        newer = h.cookie(await h.send("refresh", old, csrf))
        assert (await h.send("refresh", old, csrf, agent="curl/8")).status_code == 401
        assert h.session["revoked_reason"] == "TOKEN_REUSE_DETECTED"
        # The window must not keep a revoked family alive for the original browser either.
        assert (await h.send("refresh", old, csrf)).status_code == 401
        assert (await h.send("refresh", newer, csrf)).status_code == 401


@pytest.mark.asyncio
async def test_replay_with_another_csrf_pair_is_refused():
    async with _harness() as h:
        old, csrf = await h.login()
        await h.send("refresh", old, csrf)
        response = await h.send("refresh", old, "forged-csrf-value-1234567890")
        assert response.status_code == 403


@pytest.mark.asyncio
async def test_logout_closes_the_window():
    async with _harness() as h:
        old, csrf = await h.login()
        newer = h.cookie(await h.send("refresh", old, csrf))
        assert (await h.send("logout", newer, csrf)).status_code == 200
        assert (await h.send("refresh", old, csrf)).status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [{"is_active": False}, {"role": "BRANCH_SUPERVISOR"}, {"hashed_password": hash_password("x" * 14)}],
)
async def test_replay_is_refused_when_the_account_changed(change):
    async with _harness() as h:
        old, csrf = await h.login()
        await h.send("refresh", old, csrf)
        for name, value in change.items():
            object.__setattr__(h.user, name, value)
        assert (await h.send("refresh", old, csrf)).status_code == 401


@pytest.mark.asyncio
async def test_zero_disables_the_window():
    async with _harness(AUTH_REFRESH_REPLAY_WINDOW_SECONDS=0) as h:
        old, csrf = await h.login()
        await h.send("refresh", old, csrf)
        assert (await h.send("refresh", old, csrf)).status_code == 401
        assert h.session["revoked_reason"] == "TOKEN_REUSE_DETECTED"


@pytest.mark.asyncio
async def test_window_drops_expired_entries_and_idle_locks():
    async with _harness() as h:
        window = RefreshReplayWindow(clock=lambda: h.clock[0], max_entries=2)
        family = uuid.uuid4()
        for index in range(5):
            async with window.family_lock(family):
                window.remember(
                    family, f"t{index}", f"t{index + 1}", binding="b", value=index, window_seconds=15
                )
        assert window.size == 2
        assert window.lock_count == 0
        assert window.find(family, "t3", binding="b") == 4
        h.clock[0] += 16
        assert window.find(family, "t3", binding="b") is None
        assert window.size == 0
