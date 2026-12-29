"""Offline tests for production OpenAPI/docs hardening, HTTP security headers,
and the fail-closed Sanaa settlement agreements verifier/activator script.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import os
import secrets
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

os.environ.setdefault("ENVIRONMENT", "testing")

from backend.app.api.deps import get_db
from backend.app.core.config import Settings
from backend.app.main import create_application
from backend.app.models.settlement_agreement import SettlementAgreement
from backend.app.services.training_history import CODES, SCOPES
from scripts.enable_sanaa_settlement_agreements import (
    TRAINING_AGREEMENT_DEFAULTS,
    validate_production_app_dsn,
    verify_and_enable_agreements,
)


def _prod_settings() -> Settings:
    return Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DEBUG=False,
        CORS_ORIGINS=["https://ordura.vercel.app"],
        AUTH_REFRESH_COOKIE_SECURE=True,
        ALLOW_DEV_MOCK_PARTNER_AUTH=False,
        SECRET_KEY=secrets.token_urlsafe(48),
        JWT_SECRET_KEY=secrets.token_urlsafe(48),
        PARTNER_KEY_PEPPER_V1=secrets.token_urlsafe(48),
        APP_DATABASE_URL="postgresql+asyncpg://ordura_app:TestSecretPass12345@127.0.0.1:15432/ordura_test",
    )


def _test_settings() -> Settings:
    return Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        DEBUG=False,
        SECRET_KEY=secrets.token_urlsafe(48),
        JWT_SECRET_KEY=secrets.token_urlsafe(48),
        PARTNER_KEY_PEPPER_V1=secrets.token_urlsafe(48),
    )


def test_production_disables_docs_and_sets_security_headers():
    prod_app = create_application(_prod_settings())
    assert prod_app.docs_url is None
    assert prod_app.redoc_url is None
    assert prod_app.openapi_url is None

    async def _dummy_db():
        yield MagicMock()

    prod_app.dependency_overrides[get_db] = _dummy_db

    with patch(
        "backend.app.api.v1.health.check_db_connection",
        new=AsyncMock(return_value=(True, "connected")),
    ):
        client = TestClient(prod_app)
        for hidden in ("/docs", "/redoc", "/openapi.json"):
            resp = client.get(hidden)
            assert resp.status_code == 404, f"{hidden} must return 404 in production"
            assert resp.headers.get("x-content-type-options") == "nosniff"
            assert resp.headers.get("x-frame-options") == "DENY"
            assert resp.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
            assert resp.headers.get("permissions-policy") == "camera=(), microphone=(), geolocation=()"
            assert "max-age=31536000" in (resp.headers.get("strict-transport-security") or "")

        health = client.get("/health")
        assert health.status_code == 200
        assert health.headers.get("x-content-type-options") == "nosniff"
        assert "max-age=31536000" in (health.headers.get("strict-transport-security") or "")

        unauth_auth = client.get("/api/v1/auth/me")
        assert unauth_auth.status_code == 401
        assert unauth_auth.headers.get("cache-control") == "no-store"

        unauth_settlements = client.get("/api/v1/settlements/agreements")
        assert unauth_settlements.status_code == 401
        assert unauth_settlements.headers.get("cache-control") == "no-store"

        unauth_ingest = client.post("/api/v1/ingest/mock_partner_a", json={})
        assert unauth_ingest.status_code in (401, 403, 415, 422)
        assert unauth_ingest.headers.get("cache-control") == "no-store"


def test_testing_keeps_docs_enabled_and_omits_hsts():
    test_app = create_application(_test_settings())
    assert test_app.docs_url == "/docs"
    assert test_app.redoc_url == "/redoc"
    assert test_app.openapi_url == "/openapi.json"

    with patch(
        "backend.app.api.v1.health.check_db_connection",
        new=AsyncMock(return_value=(True, "connected")),
    ):
        client = TestClient(test_app)
        resp = client.get("/openapi.json")
        assert resp.status_code == 200
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("x-frame-options") == "DENY"
        assert resp.headers.get("strict-transport-security") is None


def test_sanaa_agreements_dsn_guard_fails_closed():
    with pytest.raises(SystemExit):
        validate_production_app_dsn(
            "postgresql+asyncpg://ordura_app:secret@127.0.0.1:5432/ordura_dev"
        )
    valid = (
        "postgresql+asyncpg://ordura_app.wkelgjokinaypkwumbyh:secret@"
        "aws-0-eu-central-1.pooler.supabase.com:5432/postgres?ssl=require"
    )
    assert validate_production_app_dsn(valid) == valid


def test_sanaa_agreements_verifies_all_seven_restaurants_and_preserves_existing():
    now = datetime(2026, 12, 29, 14, 0, tzinfo=timezone.utc)
    tids = [UUID(t) for t in SCOPES]
    first_tid = tids[0]
    integ_by_tenant = {
        tid: {code: uuid4() for code in CODES}
        for tid in tids
    }
    existing_rule = SettlementAgreement(
        tenant_id=first_tid,
        integration_id=integ_by_tenant[first_tid]["mock_partner_a"],
        editor_id=uuid4(),
        rate=Decimal("12.50"),
        day=15,
        enabled=True,
        version=3,
        period_start=datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc),
        period_end=datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc),
    )

    # Sequence of session.scalar calls per restaurant:
    # 1. Tenant, 2. Branch, 3. Admin User, 4. Agreement(partner_a), 5. Agreement(partner_b)
    scalar_values = []
    execute_partner_rows = []
    for tid_str, (slug, bid_str) in SCOPES.items():
        tid = UUID(tid_str)
        bid = UUID(bid_str)
        scalar_values.extend([
            SimpleNamespace(id=tid, slug=slug, is_active=True),
            SimpleNamespace(id=bid, tenant_id=tid, is_active=True),
            SimpleNamespace(id=uuid4(), tenant_id=tid, role="RESTAURANT_ADMIN", is_active=True),
            existing_rule if tid == first_tid else None,
            None,
        ])
        execute_partner_rows.append([
            SimpleNamespace(code=code, integration_id=integ_by_tenant[tid][code])
            for code in CODES
        ])

    partner_iter = iter(execute_partner_rows)

    async def _fake_execute(stmt, *args, **kwargs):
        res = MagicMock()
        sql_txt = str(stmt)
        if "delivery_partners" in sql_txt:
            res.all.return_value = next(partner_iter)
        return res

    session = MagicMock()
    session.scalar = AsyncMock(side_effect=scalar_values)
    session.execute = AsyncMock(side_effect=_fake_execute)
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()

    with (
        patch("scripts.enable_sanaa_settlement_agreements.assert_direct_app_role", new=AsyncMock()),
        patch("scripts.enable_sanaa_settlement_agreements.set_platform_admin_context", new=AsyncMock()),
        patch("scripts.enable_sanaa_settlement_agreements.set_config_param", new=AsyncMock()),
        patch("scripts.enable_sanaa_settlement_agreements.set_tenant_context", new=AsyncMock()) as set_tenant_mock,
        patch("scripts.enable_sanaa_settlement_agreements.log_security_event", new=AsyncMock()) as audit_mock,
        patch(
            "scripts.enable_sanaa_settlement_agreements.default_permission_service.assert_has_permission",
            new=AsyncMock(),
        ),
    ):
        results = asyncio.run(verify_and_enable_agreements(session, apply=False, now_utc=now))

    assert len(results) == 14
    assert set_tenant_mock.await_count == 7
    assert session.rollback.await_count == 1
    assert session.commit.await_count == 0
    assert audit_mock.await_count == 13  # 14 channels minus 1 already enabled

    # Existing enabled agreement MUST keep its customized rate=12.50%, day=15, version=3
    preserved = next(
        r for r in results if r.tenant_id == first_tid and r.source_code == "mock_partner_a"
    )
    assert preserved.action == "ALREADY_ENABLED"
    assert preserved.rate == Decimal("12.50")
    assert preserved.day == 15
    assert preserved.version == 3

    # All remaining 13 channels get exact Sanaa training defaults
    for r in results:
        if r is preserved:
            continue
        assert r.action == "WOULD_ENABLE"
        exp_rate, exp_day = TRAINING_AGREEMENT_DEFAULTS[r.source_code]
        assert r.rate == exp_rate
        assert r.day == exp_day
        assert r.version == 1
