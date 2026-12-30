"""
ORDURA Phase 1 — F-14 Remediation Verification Suite.

Provides both positive and negative tests proving strict fail-closed direct `ordura_app`
enforcement across `config.py`, `database.py`, `rls.py`, `conftest.py`, `/health`, and
authentication routes:

Group A (Offline / Structural — no PostgreSQL required):
- Missing/empty `APP_DATABASE_URL` fails closed even when `DATABASE_URL` or `POSTGRES_USER` is `postgres`.
- Non-`ordura_app` roles (`postgres`, `ordura_migrator`, `ordura_worker_queue`,
  `ordura_worker_parse`, `ordura_worker_apply`, arbitrary/missing role) are rejected with zero
  password/DSN leakage.
- Valid `ordura_app` DSN is accepted and normalized to `postgresql+asyncpg://`.
- Importing `Base`, all 20 SQLAlchemy models (18 historical REV_003 + 2 REV_004 revision archive tables
  per Phase 2 Plan §11.7), `engine`, `AsyncSessionLocal`, and FastAPI `app` succeeds offline without
  `APP_DATABASE_URL` and without initializing any engine.

Group D (Offline Fail-Closed Guardrails — no PostgreSQL required):
- Deleting `APP_DATABASE_URL` while setting `DATABASE_URL` to `postgres` causes `resolve_app_database_url`,
  `get_app_engine`, `AsyncSessionLocal`, `get_db_session`, `check_db_connection`, and
  `conftest.require_test_app_database_url` to fail closed explicitly.
- Live DB integration suites fail closed (NOT silently skipped) when `APP_DATABASE_URL` is absent.
- Static AST/source verification confirms `rls.py` contains zero `SET LOCAL ROLE` / `SET ROLE` SQL execution.

Group B (Live Session Identity — isolated PostgreSQL `127.0.0.1:15432 / ordura_test` only):
- `session_user='postgres'` is rejected even after `SET LOCAL ROLE ordura_app` produces
  `current_user='ordura_app'`.
- Least-privilege non-app worker roles (`ordura_worker_queue`) are rejected by app guards.
- Pool `connect` guard rejects a `postgres` connection before returning it.
- Direct `ordura_app` (`session_user='ordura_app'`, `current_user='ordura_app'`,
  `rolsuper=false`, `rolbypassrls=false`) is accepted.

Group C (Live App Engine, Pools, `/health`, and Auth Routes — isolated `127.0.0.1:15432 / ordura_test`):
- Both `QueuePool` (pooled reuse -> `connect` + `checkout`) and `NullPool` enforce role checks
  cleanly with zero dangling transactions.
- `/health` and `/api/v1/health` return 503 degraded (`connected=False`) whenever `APP_DATABASE_URL`
  is missing or non-`ordura_app`, and 200 healthy (`connected=True`) under direct `ordura_app`.
- Auth routes (`/api/v1/auth/login`, `/api/v1/auth/me`, `/api/v1/auth/refresh`) fail closed when
  `APP_DATABASE_URL` is missing or points to `postgres`, and execute cleanly under direct `ordura_app`
  without committing synthetic rows.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
import subprocess
import sys
import uuid

from httpx import AsyncClient
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.core.config import (
    REQUIRED_APP_DB_ROLE,
    Settings,
    settings,
    normalize_async_database_url,
    resolve_app_database_url,
    validate_app_database_url,
)
from backend.app.core.database import (
    AsyncSessionLocal,
    _attach_app_role_pool_guards,
    check_db_connection,
    create_app_async_engine,
    engine,
    get_app_engine,
    get_db_session,
    reset_app_engine_cache,
    verify_app_connection_role,
)
from backend.app.core.rls import (
    APP_ROLE_NAME,
    assert_direct_app_role,
    assert_non_superuser_role,
    switch_to_app_role,
)
from backend.app.core.security import create_access_token, create_refresh_token
from tests import conftest as conftest_module
from tests.conftest import (
    EXPLICIT_OFFLINE_TESTS_BY_PATH,
    LIVE_DB_FIXTURE_NAMES,
    classify_test_item,
    enforce_test_dsn_requirements,
    require_test_alembic_database_url,
    require_test_app_database_url,
    require_test_poc_database_url,
)
from tests.db_guard import (
    assert_safe_live_db,
    assert_safe_test_db_url,
    get_expected_isolated_port,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SENTINEL_SECRET = "F14RedactedSentinelSecret99!"


# =============================================================================
# GROUP A: Connection Configuration & DSN Guard (Offline — No PostgreSQL Needed)
# =============================================================================


@pytest.mark.structural
def test_f14_a1_missing_app_url_with_postgres_database_url_rejected():
    """Missing APP_DATABASE_URL MUST fail closed even when DATABASE_URL is configured as postgres."""
    s = Settings(
        _env_file=None,
        APP_DATABASE_URL=None,
        DATABASE_URL=f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
        POSTGRES_USER="postgres",
        POSTGRES_PASSWORD=SENTINEL_SECRET,
    )

    assert s.app_async_database_url is None
    assert s.async_database_url.startswith("postgresql+asyncpg://postgres:")

    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)") as exc_info:
        s.resolve_app_database_url()
    assert SENTINEL_SECRET not in str(exc_info.value)
    assert "postgresql://" not in str(exc_info.value)

    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)") as exc_info_2:
        resolve_app_database_url(settings_obj=s)
    assert SENTINEL_SECRET not in str(exc_info_2.value)


@pytest.mark.structural
@pytest.mark.parametrize("blank_value", ["", "   ", "\t\n"])
def test_f14_a2_empty_app_url_with_postgres_user_rejected(blank_value: str):
    """Empty/whitespace APP_DATABASE_URL MUST fail closed and never fall back to POSTGRES_USER."""
    s = Settings(
        _env_file=None,
        APP_DATABASE_URL=blank_value,
        DATABASE_URL=None,
        POSTGRES_USER="postgres",
        POSTGRES_PASSWORD=SENTINEL_SECRET,
        POSTGRES_PORT=15432,
        POSTGRES_DB="ordura_test",
    )

    assert s.app_async_database_url is None

    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)") as exc_info:
        s.resolve_app_database_url()
    assert SENTINEL_SECRET not in str(exc_info.value)


@pytest.mark.structural
@pytest.mark.parametrize(
    "forbidden_role",
    [
        "postgres",
        "ordura_migrator",
        "ordura_worker_queue",
        "ordura_worker_parse",
        "ordura_worker_apply",
        "unexpected_admin_role",
    ],
)
def test_f14_a3_forbidden_roles_in_app_database_url_rejected(forbidden_role: str):
    """Any APP_DATABASE_URL authenticating as a role other than `ordura_app` MUST be rejected."""
    dsn = f"postgresql://{forbidden_role}:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"

    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)") as exc_validate:
        validate_app_database_url(dsn)
    msg = str(exc_validate.value)
    assert forbidden_role in msg
    assert REQUIRED_APP_DB_ROLE in msg
    assert SENTINEL_SECRET not in msg
    assert dsn not in msg

    s = Settings(_env_file=None, APP_DATABASE_URL=dsn)
    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)") as exc_prop:
        _ = s.app_async_database_url
    assert SENTINEL_SECRET not in str(exc_prop.value)

    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)") as exc_engine:
        create_app_async_engine(dsn)
    assert SENTINEL_SECRET not in str(exc_engine.value)


@pytest.mark.structural
@pytest.mark.parametrize(
    "bad_dsn",
    [
        "postgresql://127.0.0.1:15432/ordura_test",  # missing username
        f"sqlite+aiosqlite:///tmp/{SENTINEL_SECRET}.db",  # non-postgresql driver
        f"postgresql://ordura_app:{SENTINEL_SECRET}@127.0.0.1:notaport/ordura_test",  # malformed URL
        f"postgresql://ordura_app:{SENTINEL_SECRET}@127.0.0.1:15432/",  # missing DB name
    ],
)
def test_f14_a3b_malformed_or_non_postgres_app_url_rejected_without_leaking_secret(bad_dsn: str):
    """Malformed, non-PostgreSQL, or incomplete APP_DATABASE_URL MUST fail closed with zero secret leakage."""
    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)") as exc_info:
        validate_app_database_url(bad_dsn)
    assert SENTINEL_SECRET not in str(exc_info.value)
    assert bad_dsn not in str(exc_info.value)


@pytest.mark.structural
@pytest.mark.parametrize(
    "valid_dsn",
    [
        f"postgresql://ordura_app:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
        f"postgresql+asyncpg://ordura_app:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
    ],
)
def test_f14_a4_valid_ordura_app_dsn_accepted_and_never_uses_database_url(valid_dsn: str):
    """Valid `ordura_app` DSN is accepted and normalized, completely independent of DATABASE_URL."""
    normalized = validate_app_database_url(valid_dsn)
    assert normalized.startswith("postgresql+asyncpg://ordura_app:")

    s = Settings(
        _env_file=None,
        APP_DATABASE_URL=valid_dsn,
        DATABASE_URL="postgresql://postgres:otherpw@127.0.0.1:15432/ordura_test",
        POSTGRES_USER="postgres",
    )
    assert s.app_async_database_url == normalized
    assert s.resolve_app_database_url() == normalized
    assert resolve_app_database_url(settings_obj=s) == normalized


@pytest.mark.structural
def test_f14_a5_base_and_models_import_cleanly_without_app_database_url():
    """
    Importing `Base`, all 20 SQLAlchemy models (18 historical REV_003 + 2 REV_004 revision archive
    tables per Phase 2 Plan §11.7), lazy `engine`, `AsyncSessionLocal`, and FastAPI `app` MUST
    succeed when `APP_DATABASE_URL` is absent and `DATABASE_URL` is `postgres`, while creating
    ZERO SQLAlchemy engine at import time.

    Explicitly preserves historical REV_003 baseline (18 tables / 16 functions) distinct from
    current REV_004 ORM metadata baseline (20 tables / 20 functions).
    """
    env = os.environ.copy()
    env.pop("APP_DATABASE_URL", None)
    env["ENVIRONMENT"] = "testing"
    env["DATABASE_URL"] = f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"
    env["POSTGRES_USER"] = "postgres"

    probe_code = (
        "import asyncio; "
        "from backend.app.core.config import settings; "
        "from backend.app.core.database import Base, engine, AsyncSessionLocal; "
        "import backend.app.models; "
        "from backend.app.main import app; "
        "assert settings.app_async_database_url is None; "
        "assert engine.is_initialized is False; "
        "rev003_tables = {"
        "'tenants','branches','users','user_branch_assignments','delivery_partners',"
        "'partner_api_credentials','integrations','branch_partner_mappings','security_audit_logs',"
        "'source_status_mapping_versions','source_status_mapping_entries','source_configs',"
        "'raw_events','processing_jobs','job_attempt_history',"
        "'orders','order_items','order_status_history'}; "
        "rev004_added = {'order_content_revisions','order_content_revision_items'}; "
        "rev005_added = {'menu_items','partner_menu_item_mappings'}; "
        "rev006_added = {'auth_sessions','auth_refresh_tokens'}; "
        "rev007_added = {'permissions','user_permissions'}; "
        "rev008_added = {'order_operations_states','order_operation_events'}; "
        "rev009_added = {'settlements','settlement_orders','settlement_payments','settlement_audit_events'}; "
        "rev010_added = {'menu_categories','menu_item_partner_prices','promotions','promotion_items','promotion_integrations','catalog_audit_events'}; "
        "rev012_added = {'outbound_sync_events','partner_sync_states','partner_circuit_breakers','partner_sync_reconciliation_runs'}; "
        "rev013_added = {'menu_item_display_metadata', 'settlement_agreements'}; "
        "rev016_added = {'partner_commission_terms', 'category_margin_defaults', 'item_unit_economics', 'decision_items', 'decision_audit_events'}; "
        "rev017_added = {'promotion_baseline_snapshots'}; "
        "registered = set(Base.metadata.tables.keys()); "
        "assert len(rev003_tables) == 18; "
        "assert rev003_tables.issubset(registered), f'Missing historical REV_003 tables: {rev003_tables - registered}'; "
        "rev004_tables = rev003_tables | rev004_added; "
        "assert rev004_tables.issubset(registered), f'Missing historical REV_004 tables: {rev004_tables - registered}'; "
        "rev005_tables = rev004_tables | rev005_added; "
        "assert rev005_tables.issubset(registered), f'Missing historical REV_005 tables: {rev005_tables - registered}'; "
        "rev006_tables = rev005_tables | rev006_added; "
        "assert rev006_tables.issubset(registered), f'Missing historical REV_006 tables: {rev006_tables - registered}'; "
        "rev008_tables = rev006_tables | rev007_added | rev008_added; "
        "assert rev008_tables.issubset(registered), f'Missing REV_008 tables: {rev008_tables - registered}'; "
        "rev009_tables = rev008_tables | rev009_added; "
        "assert rev009_tables.issubset(registered), f'Missing REV_009 tables: {rev009_tables - registered}'; "
        "rev011_tables = rev009_tables | rev010_added; "
        "assert rev011_tables.issubset(registered), f'Missing REV_011 tables: {rev011_tables - registered}'; "
        "rev012_tables = rev011_tables | rev012_added; "
        "assert rev012_tables.issubset(registered), f'Missing REV_012 tables: {rev012_tables - registered}'; "
        "rev014_tables = rev012_tables | rev013_added; "
        "assert rev014_tables.issubset(registered), f'Missing REV_014 tables: {rev014_tables - registered}'; "
        "assert registered - rev014_tables == (rev016_added | rev017_added), f'Unexpected table delta: {registered - rev014_tables}'; "
        "assert registered == (rev014_tables | rev016_added | rev017_added); "
        "assert len(registered) == 50, f'Expected 50 REV_017 tables, got {len(registered)}'; "
        "asyncio.run(engine.dispose()); "
        "assert app is not None; "
        "print('IMPORT_OK_REV003=18 IMPORT_OK_REV004=20 IMPORT_OK_REV005=22 IMPORT_OK_REV006=24 IMPORT_OK_REV008=28 IMPORT_OK_REV009=32 IMPORT_OK_REV011=38 IMPORT_OK_REV012=42 IMPORT_OK_REV014=44 IMPORT_OK_REV016=49 IMPORT_OK_REV017_TABLES=' + str(len(registered)))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe_code],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    assert proc.returncode == 0, f"Offline import failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "IMPORT_OK_REV003=18 IMPORT_OK_REV004=20 IMPORT_OK_REV005=22 IMPORT_OK_REV006=24 IMPORT_OK_REV008=28 IMPORT_OK_REV009=32 IMPORT_OK_REV011=38 IMPORT_OK_REV012=42 IMPORT_OK_REV014=44 IMPORT_OK_REV016=49 IMPORT_OK_REV017_TABLES=50" in proc.stdout


# =============================================================================
# GROUP D: Explicit Fail-Closed Guarantees (Offline — No PostgreSQL Needed)
# =============================================================================


@pytest.mark.structural
@pytest.mark.asyncio
async def test_f14_d1_explicit_delenv_app_url_with_postgres_database_url_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Explicitly deleting `APP_DATABASE_URL` while setting `DATABASE_URL` to `postgres` MUST cause
    all app DB entry points to fail closed and NEVER attempt to fall back to `postgres`.
    """
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)
    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
    )
    monkeypatch.setenv("POSTGRES_USER", "postgres")
    reset_app_engine_cache()

    try:
        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)") as e1:
            resolve_app_database_url()
        assert SENTINEL_SECRET not in str(e1.value)

        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)") as e2:
            get_app_engine()
        assert SENTINEL_SECRET not in str(e2.value)

        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)") as e3:
            _ = AsyncSessionLocal()
        assert SENTINEL_SECRET not in str(e3.value)

        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)") as e4:
            gen = get_db_session()
            await gen.__anext__()
        assert SENTINEL_SECRET not in str(e4.value)

        is_connected, details = await check_db_connection()
        assert is_connected is False
        assert "FAIL-CLOSED APP DB GUARD (F-14)" in details
        assert SENTINEL_SECRET not in details
        assert engine.is_initialized is False
    finally:
        reset_app_engine_cache()


@pytest.mark.structural
def test_f14_d2_conftest_helper_fails_closed_without_app_url(monkeypatch: pytest.MonkeyPatch):
    """`tests.conftest.require_test_app_database_url()` MUST fail closed when APP_DATABASE_URL is unset."""
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)
    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
    )
    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)") as exc_info:
        require_test_app_database_url()
    assert SENTINEL_SECRET not in str(exc_info.value)


@pytest.mark.structural
def test_f14_d3_rls_integration_test_fails_closed_not_skipped_without_app_url():
    """
    Running a DB integration test (`test_tenant_isolation_rls.py`) with `APP_DATABASE_URL`
    unset and `DATABASE_URL` set to `postgres` MUST FAIL CLOSED (exit code != 0, 0 skipped),
    proving `conftest.py` prevents silent skip and prevents `postgres` fallback.
    """
    env = os.environ.copy()
    env.pop("APP_DATABASE_URL", None)
    env["ENVIRONMENT"] = "testing"
    env["ORDURA_ISOLATED_PG_PORT"] = str(get_expected_isolated_port())
    env["DATABASE_URL"] = f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"
    env["POSTGRES_USER"] = "postgres"

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "tests/test_tenant_isolation_rls.py::test_01_role_verification",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
    )
    combined = proc.stdout + "\n" + proc.stderr
    assert proc.returncode != 0, f"Expected fail-closed failure, got exit 0:\n{combined}"
    assert "FAIL-CLOSED APP DB GUARD (F-14)" in combined
    assert "1 skipped" not in combined
    assert SENTINEL_SECRET not in combined


@pytest.mark.structural
def test_f14_d4_rls_source_contains_no_executable_set_role():
    """
    Static AST inspection of `backend/app/core/rls.py` proves:
    1. Zero SQL `text(...)` or `.execute(...)` arguments contain `SET ROLE` or `SET LOCAL ROLE`.
    2. `switch_to_app_role()` contains zero direct `.execute(...)` calls (verification-only wrapper).
    """
    rls_path = REPO_ROOT / "backend" / "app" / "core" / "rls.py"
    source = rls_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    def _extract_strings(node: ast.AST) -> list[str]:
        found: list[str] = []
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                found.append(sub.value)
        return found

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func_name = ""
            if isinstance(node.func, ast.Name):
                func_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                func_name = node.func.attr
            if func_name in {"text", "execute"}:
                for literal in _extract_strings(node):
                    upper = literal.upper()
                    assert "SET LOCAL ROLE" not in upper, f"Forbidden SQL in rls.py: {literal!r}"
                    assert "SET ROLE" not in upper, f"Forbidden SQL in rls.py: {literal!r}"

    switch_fn = next(
        (
            n
            for n in tree.body
            if isinstance(n, ast.AsyncFunctionDef) and n.name == "switch_to_app_role"
        ),
        None,
    )
    assert switch_fn is not None
    for sub in ast.walk(switch_fn):
        if isinstance(sub, ast.Attribute):
            assert sub.attr != "execute", "switch_to_app_role() must not execute SQL directly"


# =============================================================================
# Helpers for Isolated Live Tests (127.0.0.1:15432 / ordura_test ONLY)
# =============================================================================


def _require_isolated_admin_url() -> str:
    raw = os.environ.get("ORDURA_BOOTSTRAP_ADMIN_URL", "").strip()
    if not raw:
        raise RuntimeError(
            "ORDURA_BOOTSTRAP_ADMIN_URL is required for F-14 live superuser-rejection test "
            "(fail-closed; no silent skip)."
        )
    url = normalize_async_database_url(raw)
    assert_safe_test_db_url(
        url,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users={"postgres"},
    )
    return url


def _require_isolated_worker_queue_url() -> str:
    raw = os.environ.get("WORKER_QUEUE_DATABASE_URL", "").strip()
    if not raw:
        raise RuntimeError(
            "WORKER_QUEUE_DATABASE_URL is required for F-14 live non-app worker-role rejection test "
            "(fail-closed; no silent skip)."
        )
    url = normalize_async_database_url(raw)
    assert_safe_test_db_url(
        url,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users={"ordura_worker_queue"},
    )
    return url


# =============================================================================
# GROUP B: Live Session Identity Verification (Isolated 127.0.0.1:15432 / ordura_test)
# =============================================================================


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_f14_b1_live_rejects_postgres_even_after_set_local_role_ordura_app():
    """
    Proves on live isolated PostgreSQL (127.0.0.1:15432 / ordura_test) that a `postgres` session
    is REJECTED both directly AND after `SET LOCAL ROLE ordura_app` (where `session_user='postgres'`
    and `current_user='ordura_app'`).
    """
    expected_port = get_expected_isolated_port()
    admin_url = _require_isolated_admin_url()
    admin_engine = create_async_engine(admin_url, poolclass=NullPool)
    admin_sf = async_sessionmaker(bind=admin_engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with admin_sf() as session:
            async with session.begin():
                live_id = await assert_safe_live_db(
                    session,
                    scope="functional",
                    expected_port=expected_port,
                    allowed_users={"postgres"},
                    allowed_current_users={"postgres"},
                )
                assert live_id.database == "ordura_test"
                assert live_id.server_port == expected_port
                assert live_id.session_user == "postgres"
                assert live_id.current_user == "postgres"

                # 1. Raw postgres session MUST be rejected by every guard
                with pytest.raises(RuntimeError, match=r"FAIL-CLOSED RLS GUARD \(F-14\)"):
                    await assert_non_superuser_role(session)
                with pytest.raises(RuntimeError, match=r"FAIL-CLOSED RLS GUARD \(F-14\)"):
                    await assert_direct_app_role(session)
                with pytest.raises(RuntimeError, match=r"FAIL-CLOSED RLS GUARD \(F-14\)"):
                    await switch_to_app_role(session)
                with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)"):
                    await verify_app_connection_role(session)

                # 2. Switch effective role via SET LOCAL ROLE ordura_app
                await session.execute(text("SET LOCAL ROLE ordura_app"))
                masked = (
                    await session.execute(
                        text("SELECT session_user::text AS su, current_user::text AS cu")
                    )
                ).mappings().one()
                assert masked["su"] == "postgres"
                assert masked["cu"] == "ordura_app"

                # 3. Even with current_user == 'ordura_app', ALL guards MUST STILL REJECT it!
                with pytest.raises(RuntimeError, match=r"FAIL-CLOSED RLS GUARD \(F-14\)"):
                    await assert_non_superuser_role(session)
                with pytest.raises(RuntimeError, match=r"FAIL-CLOSED RLS GUARD \(F-14\)"):
                    await assert_non_superuser_role(session, expected_role=APP_ROLE_NAME)
                with pytest.raises(RuntimeError, match=r"FAIL-CLOSED RLS GUARD \(F-14\)"):
                    await assert_non_superuser_role(session, expected_role=None)
                with pytest.raises(RuntimeError, match=r"FAIL-CLOSED RLS GUARD \(F-14\)"):
                    await assert_direct_app_role(session)
                with pytest.raises(RuntimeError, match=r"FAIL-CLOSED RLS GUARD \(F-14\)"):
                    await switch_to_app_role(session)
                with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)"):
                    await verify_app_connection_role(session)

                await session.rollback()
    finally:
        await admin_engine.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_f14_b2_live_rejects_non_app_worker_role():
    """
    Proves that even a non-superuser, NOBYPASSRLS worker role (`ordura_worker_queue`) is REJECTED
    by `ordura_app` guards (`assert_direct_app_role`, `switch_to_app_role`, `verify_app_connection_role`).
    """
    expected_port = get_expected_isolated_port()
    worker_url = _require_isolated_worker_queue_url()
    worker_engine = create_async_engine(worker_url, poolclass=NullPool)
    worker_sf = async_sessionmaker(bind=worker_engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with worker_sf() as session:
            async with session.begin():
                live_id = await assert_safe_live_db(
                    session,
                    scope="functional",
                    expected_port=expected_port,
                    allowed_users={"ordura_worker_queue"},
                    allowed_current_users={"ordura_worker_queue"},
                )
                assert live_id.session_user == "ordura_worker_queue"
                assert live_id.current_user == "ordura_worker_queue"

                # App role guards MUST reject ordura_worker_queue
                with pytest.raises(RuntimeError, match=r"FAIL-CLOSED RLS GUARD \(F-14\)"):
                    await assert_non_superuser_role(session)
                with pytest.raises(RuntimeError, match=r"FAIL-CLOSED RLS GUARD \(F-14\)"):
                    await switch_to_app_role(session)
                with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)"):
                    await verify_app_connection_role(session)

                # Explicit expected_role='ordura_worker_queue' passes (direct least-privilege match)
                verified = await assert_non_superuser_role(
                    session, expected_role="ordura_worker_queue"
                )
                assert verified == "ordura_worker_queue"
                await session.rollback()
    finally:
        await worker_engine.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_f14_b3_live_pool_connect_guard_rejects_postgres_connection():
    """
    Proves that the SQLAlchemy pool `connect` listener in `database.py` rejects a live `postgres`
    connection directly at the connection-pool layer before handing it to any caller.
    """
    admin_url = _require_isolated_admin_url()
    guarded_pg_engine = _attach_app_role_pool_guards(
        create_async_engine(admin_url, poolclass=NullPool)
    )
    try:
        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)"):
            async with guarded_pg_engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
    finally:
        await guarded_pg_engine.dispose()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_f14_b4_live_accepts_direct_ordura_app_identity(app_db_url: str):
    """
    Proves that a direct `ordura_app` connection (`session_user='ordura_app'`,
    `current_user='ordura_app'`, `rolsuper=false`, `rolbypassrls=false`) on isolated `15432 / ordura_test`
    is accepted by `get_app_engine()`, `AsyncSessionLocal()`, `verify_app_connection_role()`,
    `assert_non_superuser_role()`, `assert_direct_app_role()`, and `switch_to_app_role()`.
    """
    expected_port = get_expected_isolated_port()
    assert app_db_url.startswith("postgresql+asyncpg://ordura_app:")

    async with AsyncSessionLocal() as session:
        async with session.begin():
            live_id = await assert_safe_live_db(
                session,
                scope="functional",
                expected_port=expected_port,
                allowed_users={APP_ROLE_NAME},
                allowed_current_users={APP_ROLE_NAME},
            )
            assert live_id.database == "ordura_test"
            assert live_id.server_port == expected_port
            assert live_id.session_user == APP_ROLE_NAME
            assert live_id.current_user == APP_ROLE_NAME

            row = (
                await session.execute(
                    text(
                        "SELECT session_user::text AS su, current_user::text AS cu, "
                        "rolsuper, rolbypassrls FROM pg_catalog.pg_roles WHERE rolname = session_user"
                    )
                )
            ).mappings().one()
            assert row["su"] == "ordura_app"
            assert row["cu"] == "ordura_app"
            assert row["rolsuper"] is False
            assert row["rolbypassrls"] is False

            assert await verify_app_connection_role(session) == ("ordura_app", "ordura_app")
            assert await assert_non_superuser_role(session) == "ordura_app"
            assert await assert_direct_app_role(session) == "ordura_app"
            await switch_to_app_role(session)
            await session.rollback()


# =============================================================================
# GROUP C: Live App Engine, Connection Pools, `/health`, and Auth Routes
# =============================================================================


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_f14_c1_live_queuepool_and_nullpool_both_enforce_role_guard(app_db_url: str):
    """
    Proves that BOTH `QueuePool` (`testing=False`, testing fresh `connect` + pooled `checkout` reuse)
    AND `NullPool` (`testing=True`) enforce the F-14 live identity check cleanly with zero dangling
    transactions.
    """
    # 1. QueuePool (production pooling behavior): triggers `connect` on acquire #1 and `checkout` on acquire #2
    pooled_engine = create_app_async_engine(app_db_url, testing=False)
    try:
        async with pooled_engine.connect() as conn1:
            assert conn1.in_transaction() is False
            res1 = await conn1.execute(text("SELECT session_user::text, current_user::text"))
            su1, cu1 = res1.one()
            assert (su1, cu1) == ("ordura_app", "ordura_app")
            await conn1.rollback()

        # Second checkout reuses the pooled DBAPI connection -> triggers `_on_app_checkout`!
        async with pooled_engine.connect() as conn2:
            assert conn2.in_transaction() is False
            res2 = await conn2.execute(text("SELECT session_user::text, current_user::text"))
            su2, cu2 = res2.one()
            assert (su2, cu2) == ("ordura_app", "ordura_app")
            await conn2.rollback()
    finally:
        await pooled_engine.dispose()

    # 2. NullPool + get_db_session() generator
    gen = get_db_session()
    session = await gen.__anext__()
    try:
        assert session.in_transaction() is False
        su, cu = await verify_app_connection_role(session)
        assert (su, cu) == ("ordura_app", "ordura_app")
    finally:
        try:
            await gen.aclose()
        except Exception:
            pass


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_f14_c2_live_health_endpoints_fail_closed_and_succeed_only_for_ordura_app(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    app_db_url: str,
):
    """
    Proves `/health` and `/api/v1/health`:
    1. Return 200 healthy (`connected=True`) under direct `ordura_app`.
    2. Return 503 degraded (`connected=False`) when `APP_DATABASE_URL` is deleted even with
       live `DATABASE_URL` set to `postgres` on port 15432.
    3. Return 503 degraded (`connected=False`) when `APP_DATABASE_URL` points to `postgres` or
       `ordura_worker_queue`.
    """
    admin_url = _require_isolated_admin_url()
    worker_url = _require_isolated_worker_queue_url()
    assert app_db_url.startswith("postgresql+asyncpg://ordura_app:")

    try:
        # 1. Valid direct ordura_app -> 200 healthy
        reset_app_engine_cache()
        r_ok = await client.get("/health")
        assert r_ok.status_code == 200
        d_ok = r_ok.json()
        assert d_ok["status"] == "healthy"
        assert d_ok["database"]["connected"] is True
        assert d_ok["database"]["details"] == "connected"

        r_v1_ok = await client.get("/api/v1/health")
        assert r_v1_ok.status_code == 200
        assert r_v1_ok.json()["database"]["connected"] is True

        # 2. Missing APP_DATABASE_URL with live postgres DATABASE_URL -> 503 degraded
        monkeypatch.delenv("APP_DATABASE_URL", raising=False)
        monkeypatch.setenv("DATABASE_URL", admin_url)
        reset_app_engine_cache()

        for path in ("/health", "/api/v1/health"):
            r_miss = await client.get(path)
            assert r_miss.status_code == 503
            body = r_miss.json()
            assert body["status"] == "degraded"
            assert body["database"]["connected"] is False
            assert "FAIL-CLOSED APP DB GUARD (F-14)" in body["database"]["details"]

        # 3. APP_DATABASE_URL set to live postgres -> 503 degraded
        monkeypatch.setenv("APP_DATABASE_URL", admin_url)
        reset_app_engine_cache()
        r_pg = await client.get("/health")
        assert r_pg.status_code == 503
        body_pg = r_pg.json()
        assert body_pg["status"] == "degraded"
        assert body_pg["database"]["connected"] is False
        assert "FAIL-CLOSED APP DB GUARD (F-14)" in body_pg["database"]["details"]

        # 4. APP_DATABASE_URL set to live ordura_worker_queue -> 503 degraded
        monkeypatch.setenv("APP_DATABASE_URL", worker_url)
        reset_app_engine_cache()
        r_wk = await client.get("/api/v1/health")
        assert r_wk.status_code == 503
        body_wk = r_wk.json()
        assert body_wk["status"] == "degraded"
        assert body_wk["database"]["connected"] is False
        assert "FAIL-CLOSED APP DB GUARD (F-14)" in body_wk["database"]["details"]
    finally:
        reset_app_engine_cache()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_f14_c3_live_auth_endpoints_cannot_bypass_guard(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    app_db_url: str,
):
    """
    Proves authentication routes (`/api/v1/auth/login`, `/api/v1/auth/me`, `/api/v1/auth/refresh`):
    1. Fail closed BEFORE touching PostgreSQL when `APP_DATABASE_URL` is missing (with live `postgres`
       in `DATABASE_URL`) or when `APP_DATABASE_URL` points to `postgres`.
    2. Enforce the Slice 2 Cookie-only + Double-Submit CSRF + Origin refresh contract (never
       accepting `json={"refresh_token": ...}` without cookies).
    3. Execute cleanly under direct `ordura_app` via `switch_to_app_role` + `fn_auth_rotate_refresh_session`
       (returning `401` for an unknown session family).
    """
    admin_url = _require_isolated_admin_url()
    assert app_db_url.startswith("postgresql+asyncpg://ordura_app:")

    probe_user_id = uuid.uuid4()
    probe_tenant_id = uuid.uuid4()
    probe_csrf = "f14-probe-csrf-token-value-1234567890"
    allowed_origin = "http://localhost:5173"
    access_tok = create_access_token(
        subject=probe_user_id,
        tenant_id=probe_tenant_id,
        role="RESTAURANT_ADMIN",
        email="f14-probe@ordura.test",
    )
    refresh_tok = create_refresh_token(
        subject=probe_user_id,
        tenant_id=probe_tenant_id,
        role="RESTAURANT_ADMIN",
        email="f14-probe@ordura.test",
    )
    refresh_headers = {
        "Origin": allowed_origin,
        "X-CSRF-Token": probe_csrf,
        "Cookie": (
            f"{settings.AUTH_REFRESH_COOKIE_NAME}={refresh_tok}; "
            f"{settings.AUTH_CSRF_COOKIE_NAME}={probe_csrf}"
        ),
    }

    try:
        # 1. Missing APP_DATABASE_URL with live postgres DATABASE_URL -> fail closed on login & /me
        monkeypatch.delenv("APP_DATABASE_URL", raising=False)
        monkeypatch.setenv("DATABASE_URL", admin_url)
        reset_app_engine_cache()

        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)"):
            await client.post(
                "/api/v1/auth/login",
                json={"email": "f14-probe@ordura.test", "password": "irrelevant-password"},
            )

        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)"):
            await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {access_tok}"},
            )

        # 2. APP_DATABASE_URL pointing to live postgres -> fail closed on login & Cookie+CSRF refresh
        monkeypatch.setenv("APP_DATABASE_URL", admin_url)
        reset_app_engine_cache()

        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)"):
            await client.post(
                "/api/v1/auth/login",
                json={"email": "f14-probe@ordura.test", "password": "irrelevant-password"},
            )

        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)"):
            await client.post(
                "/api/v1/auth/refresh",
                headers=refresh_headers,
            )

        # 3. Direct ordura_app -> /me and Cookie+CSRF /refresh execute switch_to_app_role + RLS cleanly (401)
        monkeypatch.setenv("APP_DATABASE_URL", app_db_url)
        reset_app_engine_cache()

        r_me = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {access_tok}"},
        )
        assert r_me.status_code == 401

        # Legacy JSON-only refresh contract without cookies/Origin/CSRF is rejected with 403
        r_legacy_json = await client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": refresh_tok},
        )
        assert r_legacy_json.status_code == 403

        r_ref = await client.post(
            "/api/v1/auth/refresh",
            headers=refresh_headers,
        )
        assert r_ref.status_code == 401
    finally:
        reset_app_engine_cache()


# =============================================================================
# GROUP G: Fail-Closed Default-Require Test Guard & Classification Tests (Offline)
# =============================================================================


class _FakePytestItem:
    """Minimal stand-in for `pytest.Item` used to verify `conftest.py` classification logic offline."""

    def __init__(
        self,
        rel_path: str,
        name: str,
        *,
        originalname: str | None = None,
        markers: tuple[str, ...] = (),
        fixturenames: tuple[str, ...] = (),
    ) -> None:
        self.path = REPO_ROOT / rel_path
        self.name = name
        self.originalname = originalname or name.split("[", 1)[0]
        self._markers = set(markers)
        self.fixturenames = fixturenames

    def get_closest_marker(self, marker_name: str):
        return object() if marker_name in self._markers else None


def _clean_offline_env(**overrides: str) -> dict[str, str]:
    """Builds a clean subprocess environment with ALL DB DSN env vars removed before applying overrides."""
    env = os.environ.copy()
    for var in (
        "APP_DATABASE_URL",
        "ALEMBIC_DATABASE_URL",
        "WORKER_QUEUE_DATABASE_URL",
        "WORKER_PARSE_DATABASE_URL",
        "WORKER_APPLY_DATABASE_URL",
        "ORDURA_BOOTSTRAP_ADMIN_URL",
        "ORDURA_POC_DATABASE_URL",
        "ORDURA_TEST_DATABASE_URL",
        "ORDURA_ALLOW_SLICE4_003_TESTS",
    ):
        env.pop(var, None)
    env["ENVIRONMENT"] = "testing"
    env["ORDURA_ISOLATED_PG_PORT"] = str(get_expected_isolated_port())
    env["DATABASE_URL"] = f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test"
    env["POSTGRES_USER"] = "postgres"
    env.update(overrides)
    return env


@pytest.mark.structural
def test_f14_g1_unclassified_new_test_defaults_to_fail_closed_app_db_guard(
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Proves Fail-Closed Default-Require:
    1. Any newly created/unclassified test file defaults to `('app_db_integration', ('app',))`.
    2. Basename collision (e.g. `tests/api/test_db_guard.py`) does NOT match `tests/test_db_guard.py`
       because classification uses repo-relative paths exclusively.
    3. Parametrized test names are resolved cleanly via `originalname`.
    4. Async tests in mixed files (`test_security_and_auth.py`) are enforced WITHOUT relying on
       `asyncio_mode=auto` markers.
    """
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)
    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
    )

    # 1. Brand-new unclassified file (e.g., future Phase 2 test)
    new_item = _FakePytestItem("tests/test_future_phase2_orders_api.py", "test_create_order")
    assert classify_test_item(new_item) == ("app_db_integration", ("app",))
    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)") as exc_info:
        enforce_test_dsn_requirements(new_item)
    assert SENTINEL_SECRET not in str(exc_info.value)

    # 2. Basename collision in subdirectory MUST NOT inherit `tests/test_db_guard.py` exemption
    subdir_collision = _FakePytestItem("tests/api/test_db_guard.py", "test_api_guard")
    assert classify_test_item(subdir_collision) == ("app_db_integration", ("app",))

    # 3. Parametrized offline test vs parametrized live test
    param_offline = _FakePytestItem(
        "tests/test_phase1_f08_f09_f10_guards.py",
        "test_f08_alembic_cli_rejects_non_migrator_role_before_connect[postgres]",
        originalname="test_f08_alembic_cli_rejects_non_migrator_role_before_connect",
    )
    assert classify_test_item(param_offline) == ("structural", ())

    # 4. Async auth integration test WITHOUT any `asyncio` marker is STILL enforced fail-closed
    auth_no_marker = _FakePytestItem(
        "tests/test_security_and_auth.py",
        "test_api_login_restaurant_admin_success",
        markers=(),
    )
    assert classify_test_item(auth_no_marker) == ("app_db_integration", ("app",))


@pytest.mark.structural
def test_f14_g2_f08_sync_live_test_cannot_bypass_guard_when_dsn_missing():
    """
    Proves the synchronous live test `test_f08_live_alembic_role_guard_on_isolated_pg_15432`
    cannot bypass `conftest.py` and fails closed (0 skipped) when either `APP_DATABASE_URL`
    or `ALEMBIC_DATABASE_URL` is missing.
    """
    node_id = "tests/test_phase1_f08_f09_f10_guards.py::test_f08_live_alembic_role_guard_on_isolated_pg_15432"

    # Case 1: Missing ALEMBIC_DATABASE_URL (with dummy APP_DATABASE_URL + ADMIN present)
    env_no_alembic = _clean_offline_env(
        APP_DATABASE_URL=f"postgresql://ordura_app:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
        ORDURA_BOOTSTRAP_ADMIN_URL=f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
    )
    proc1 = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", node_id],
        cwd=str(REPO_ROOT),
        env=env_no_alembic,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
    )
    out1 = proc1.stdout + "\n" + proc1.stderr
    assert proc1.returncode != 0, f"Expected fail-closed error, got 0:\n{out1}"
    assert "FAIL-CLOSED ALEMBIC DB GUARD (F-14)" in out1
    assert "1 skipped" not in out1
    assert SENTINEL_SECRET not in out1

    # Case 2: Missing APP_DATABASE_URL (with dummy ALEMBIC + ADMIN present)
    env_no_app = _clean_offline_env(
        ALEMBIC_DATABASE_URL=f"postgresql://ordura_migrator:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
        ORDURA_BOOTSTRAP_ADMIN_URL=f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
    )
    proc2 = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", node_id],
        cwd=str(REPO_ROOT),
        env=env_no_app,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
    )
    out2 = proc2.stdout + "\n" + proc2.stderr
    assert proc2.returncode != 0, f"Expected fail-closed error, got 0:\n{out2}"
    assert "FAIL-CLOSED APP DB GUARD (F-14)" in out2
    assert "1 skipped" not in out2
    assert SENTINEL_SECRET not in out2


@pytest.mark.structural
def test_f14_g3_f09_and_f10_live_tests_fail_closed_without_silent_skip():
    """
    Proves F-09 and F-10 live tests fail closed on missing required DSNs (never silently skip),
    and that F-10 live test enforces ONLY `ALEMBIC_DATABASE_URL` (never imposing unneeded `APP_DATABASE_URL`).
    """
    # Verify exact per-test DSN requirement for F-10 live test (alembic ONLY)
    f10_item = _FakePytestItem(
        "tests/test_phase1_f08_f09_f10_guards.py",
        "test_f10_live_capture_s1_catalog_snapshot_includes_attnum_and_ordinal_position",
    )
    assert classify_test_item(f10_item) == ("db_integration", ("alembic",))

    # F-09 live test with APP_DATABASE_URL missing -> fails closed (0 skipped)
    f09_node = "tests/test_phase1_f08_f09_f10_guards.py::test_f09_live_002_and_003_downgrade_reject_wrong_role_and_wrong_schema_owner"
    env_f09 = _clean_offline_env(
        ALEMBIC_DATABASE_URL=f"postgresql://ordura_migrator:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
        ORDURA_BOOTSTRAP_ADMIN_URL=f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
    )
    proc_f09 = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", f09_node],
        cwd=str(REPO_ROOT),
        env=env_f09,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
    )
    out_f09 = proc_f09.stdout + "\n" + proc_f09.stderr
    assert proc_f09.returncode != 0, f"Expected F-09 fail-closed, got 0:\n{out_f09}"
    assert "FAIL-CLOSED APP DB GUARD (F-14)" in out_f09
    assert "1 skipped" not in out_f09

    # F-10 live test with ALEMBIC_DATABASE_URL missing (even if APP_DATABASE_URL is set) -> fails closed (0 skipped)
    f10_node = "tests/test_phase1_f08_f09_f10_guards.py::test_f10_live_capture_s1_catalog_snapshot_includes_attnum_and_ordinal_position"
    env_f10 = _clean_offline_env(
        APP_DATABASE_URL=f"postgresql://ordura_app:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
    )
    proc_f10 = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", f10_node],
        cwd=str(REPO_ROOT),
        env=env_f10,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
    )
    out_f10 = proc_f10.stdout + "\n" + proc_f10.stderr
    assert proc_f10.returncode != 0, f"Expected F-10 fail-closed, got 0:\n{out_f10}"
    assert "FAIL-CLOSED ALEMBIC DB GUARD (F-14)" in out_f10
    assert "1 skipped" not in out_f10


@pytest.mark.structural
@pytest.mark.parametrize("live_fixture", sorted(LIVE_DB_FIXTURE_NAMES))
def test_f14_g4_structural_marker_with_live_fixture_rejected(live_fixture: str):
    """Anti-Mislabeling Guard: `@pytest.mark.structural` paired with any live DB/app fixture MUST fail closed."""
    bad_item = _FakePytestItem(
        "tests/test_hypothetical_mislabelled.py",
        "test_bad_structural_with_fixture",
        markers=("structural",),
        fixturenames=(live_fixture,),
    )
    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED TEST CLASSIFICATION CONFLICT \(F-14\)"):
        classify_test_item(bad_item)
    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED TEST CLASSIFICATION CONFLICT \(F-14\)"):
        enforce_test_dsn_requirements(bad_item)


@pytest.mark.structural
@pytest.mark.parametrize(
    "conflicting_markers",
    [
        ("structural", "db_integration"),
        ("structural", "poc_db_integration"),
        ("db_integration", "poc_db_integration"),
        ("structural", "db_integration", "poc_db_integration"),
    ],
)
def test_f14_g5_conflicting_classification_markers_rejected(conflicting_markers: tuple[str, ...]):
    """Anti-Mislabeling Guard: mutually exclusive classification markers MUST fail closed."""
    bad_item = _FakePytestItem(
        "tests/test_hypothetical_conflict.py",
        "test_conflicting_markers",
        markers=conflicting_markers,
    )
    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED TEST CLASSIFICATION CONFLICT \(F-14\)"):
        classify_test_item(bad_item)

    # Also reject `@pytest.mark.structural` placed on a registered live DB or PoC test
    live_conflict = _FakePytestItem(
        "tests/poc/test_phase05_poc_gate.py",
        "test_poc04_1a_bootstrap_schema_ownership_and_atomic_definer_creation",
        markers=("structural",),
    )
    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED TEST CLASSIFICATION CONFLICT \(F-14\)"):
        classify_test_item(live_conflict)


@pytest.mark.structural
def test_f14_g6_approved_structural_suites_run_without_postgres():
    """
    Proves approved Pure Structural suites (`test_models_structure.py`, `test_db_guard.py`)
    and explicitly approved offline unit tests run cleanly with ALL DB DSN env vars unset.
    """
    env = _clean_offline_env()
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "tests/test_models_structure.py",
            "tests/test_db_guard.py",
            "tests/test_health.py::test_settings_configuration",
            "tests/test_security_and_auth.py::test_argon2id_password_hashing",
            "tests/test_phase1_f08_f09_f10_guards.py::test_f08_settings_alembic_url_never_falls_back_to_database_url",
            "tests/test_phase1_slice3_pre003_gate.py::test_slice1_mappers_zero_warnings_and_exact_18_tables",
            "tests/test_phase1_slice5_ac_security_and_rls.py::test_ac_db_01_pg_default_acl_validator_rejects_missing_roles_extra_grants_and_non_function_acls",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    combined = proc.stdout + "\n" + proc.stderr
    assert proc.returncode == 0, f"Approved structural suites failed offline:\n{combined}"
    assert "39 passed" in combined


@pytest.mark.structural
def test_f14_g7_poc_tests_use_independent_poc_guard_not_app_database_url(
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Proves PoC tests (`tests/poc/test_phase05_poc_gate.py`):
    1. Classify as `('poc_db_integration', ('poc',))` — NEVER requiring `APP_DATABASE_URL`.
    2. Succeed guard validation with valid `ORDURA_POC_DATABASE_URL` (`ordura_poc_test`, port 15432,
       allowed PoC admin user) even when `APP_DATABASE_URL` is deleted.
    3. Fail closed when `ORDURA_POC_DATABASE_URL` is missing, targets `5432`/`ordura_dev`/`ordura_test`,
       or authenticates as an unauthorized role (e.g. `ordura_app`).
    """
    poc_item = _FakePytestItem(
        "tests/poc/test_phase05_poc_gate.py",
        "test_poc04_1a_bootstrap_schema_ownership_and_atomic_definer_creation",
        fixturenames=("poc_env",),
    )
    assert classify_test_item(poc_item) == ("poc_db_integration", ("poc",))

    # 1. Valid PoC DSN passes WITHOUT APP_DATABASE_URL
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)
    monkeypatch.setenv(
        "ORDURA_POC_DATABASE_URL",
        f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_poc_test",
    )
    assert enforce_test_dsn_requirements(poc_item) == ("poc_db_integration", ("poc",))
    assert require_test_poc_database_url().startswith("postgresql+asyncpg://postgres:")

    # 2. Missing ORDURA_POC_DATABASE_URL fails closed
    monkeypatch.delenv("ORDURA_POC_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED POC DB GUARD \(F-14\)"):
        enforce_test_dsn_requirements(poc_item)

    # 3. Wrong DB (`ordura_test` / `ordura_dev`), forbidden port (`5432`), or wrong role (`ordura_app`) rejected
    for bad_poc_url in (
        f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
        f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_dev",
        f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:5432/ordura_poc_test",
        f"postgresql://ordura_app:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_poc_test",
    ):
        monkeypatch.setenv("ORDURA_POC_DATABASE_URL", bad_poc_url)
        with pytest.raises(RuntimeError) as exc_info:
            enforce_test_dsn_requirements(poc_item)
        assert SENTINEL_SECRET not in str(exc_info.value)


@pytest.mark.structural
def test_f14_g8_health_endpoint_tests_require_app_database_url_option_a():
    """
    Proves Option A for `tests/test_health.py`:
    - All 3 `/health` & `check_db_connection` tests default to `('app_db_integration', ('app',))`
      and FAIL CLOSED when `APP_DATABASE_URL` is absent (cannot pass offline with 503).
    - `test_settings_configuration` remains explicitly offline-capable.
    """
    for fn in (
        "test_root_health_check_endpoint",
        "test_v1_health_check_endpoint",
        "test_db_check_function_contract",
    ):
        assert classify_test_item(_FakePytestItem("tests/test_health.py", fn)) == (
            "app_db_integration",
            ("app",),
        )
    assert classify_test_item(
        _FakePytestItem("tests/test_health.py", "test_settings_configuration")
    ) == ("structural", ())

    env = _clean_offline_env()
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "tests/test_health.py::test_root_health_check_endpoint",
            "tests/test_health.py::test_v1_health_check_endpoint",
            "tests/test_health.py::test_db_check_function_contract",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
    )
    combined = proc.stdout + "\n" + proc.stderr
    assert proc.returncode != 0, f"Option A violation: health tests did not fail closed offline:\n{combined}"
    assert "3 errors" in combined or "3 failed" in combined
    assert "FAIL-CLOSED APP DB GUARD (F-14)" in combined
    assert "passed" not in combined
    assert "skipped" not in combined


@pytest.mark.structural
def test_f14_g9_slice4_gate_skips_when_disabled_and_enforces_dsns_when_enabled():
    """
    Proves Slice 4 (`tests/test_phase1_slice4_migration_003.py`):
    1. When `ORDURA_ALLOW_SLICE4_003_TESTS` is unset, skips cleanly ONLY due to the explicit Slice 4 gate.
    2. When `ORDURA_ALLOW_SLICE4_003_TESTS=1`, `conftest.py` enforces ALL required DSNs
       (`alembic`, `app`, `bootstrap_admin`) fail-closed BEFORE any DB or Alembic code executes.
    """
    # 1. Disabled Slice 4 skips cleanly via explicit gate even with all DSNs unset
    env_disabled = _clean_offline_env()
    proc_dis = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/test_phase1_slice4_migration_003.py"],
        cwd=str(REPO_ROOT),
        env=env_disabled,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
    )
    out_dis = proc_dis.stdout + "\n" + proc_dis.stderr
    assert proc_dis.returncode == 0, f"Disabled Slice 4 should skip cleanly:\n{out_dis}"
    assert "5 skipped" in out_dis

    target_node = (
        "tests/test_phase1_slice4_migration_003.py::"
        "test_slice4_003_scenario1_match_count_0_single_integration_and_all_branches_linked"
    )

    # 2. Enabled Slice 4 with APP_DATABASE_URL missing -> fails closed BEFORE any migration/DB call
    env_en_no_app = _clean_offline_env(
        ORDURA_ALLOW_SLICE4_003_TESTS="1",
        ALEMBIC_DATABASE_URL=f"postgresql://ordura_migrator:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
        ORDURA_BOOTSTRAP_ADMIN_URL=f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
    )
    proc_no_app = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", target_node],
        cwd=str(REPO_ROOT),
        env=env_en_no_app,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
    )
    out_no_app = proc_no_app.stdout + "\n" + proc_no_app.stderr
    assert proc_no_app.returncode != 0, f"Enabled Slice 4 must fail closed without APP_DATABASE_URL:\n{out_no_app}"
    assert "FAIL-CLOSED APP DB GUARD (F-14)" in out_no_app
    assert "skipped" not in out_no_app
    assert SENTINEL_SECRET not in out_no_app

    # 3. Enabled Slice 4 with ALEMBIC_DATABASE_URL missing -> fails closed BEFORE any migration/DB call
    env_en_no_alembic = _clean_offline_env(
        ORDURA_ALLOW_SLICE4_003_TESTS="1",
        APP_DATABASE_URL=f"postgresql://ordura_app:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
        ORDURA_BOOTSTRAP_ADMIN_URL=f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
    )
    proc_no_alembic = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", target_node],
        cwd=str(REPO_ROOT),
        env=env_en_no_alembic,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
    )
    out_no_alembic = proc_no_alembic.stdout + "\n" + proc_no_alembic.stderr
    assert proc_no_alembic.returncode != 0, (
        f"Enabled Slice 4 must fail closed without ALEMBIC_DATABASE_URL:\n{out_no_alembic}"
    )
    assert "FAIL-CLOSED ALEMBIC DB GUARD (F-14)" in out_no_alembic
    assert "skipped" not in out_no_alembic
    assert SENTINEL_SECRET not in out_no_alembic

    # 4. Also verify require_test_alembic_database_url rejects wrong role directly
    assert classify_test_item(
        _FakePytestItem(
            "tests/test_phase1_slice4_migration_003.py",
            "test_slice4_003_scenario1_match_count_0_single_integration_and_all_branches_linked",
        )
    ) == ("db_integration", ("alembic", "app", "bootstrap_admin"))


@pytest.mark.structural
def test_f14_g10_unregistered_structural_marker_cannot_bypass_guard():
    """
    Proves strict explicit allowlisting for `@pytest.mark.structural` (zero blanket bypass):
    1. A brand-new unregistered test carrying `@pytest.mark.structural` with ZERO fixtures
       (e.g., direct `asyncpg.connect()` without fixtures) is REJECTED fail-closed.
    2. Live DB tests (registered in `PER_TEST_REQUIRED_DSNS` / `PER_MODULE_REQUIRED_DSNS` OR
       falling into Default-Require such as `test_health.py` / `test_tenant_isolation_rls.py` /
       `test_security_and_auth.py`) CANNOT obtain an offline exemption by adding `structural`.
    3. Unregistered parametrized tests carrying `@pytest.mark.structural` are REJECTED.
    4. Approved F-14 offline unit tests (including parametrized cases) remain cleanly classified
       as `('structural', ())` and runnable without PostgreSQL.
    """
    # 1. Unregistered new file with `@pytest.mark.structural` and ZERO fixtures -> REJECTED!
    rogue_direct_db_test = _FakePytestItem(
        "tests/test_rogue_direct_db_connect.py",
        "test_bypass_via_structural_marker_without_fixtures",
        markers=("structural",),
        fixturenames=(),
    )
    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED UNAPPROVED STRUCTURAL MARKER \(F-14\)"):
        classify_test_item(rogue_direct_db_test)
    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED UNAPPROVED STRUCTURAL MARKER \(F-14\)"):
        enforce_test_dsn_requirements(rogue_direct_db_test)

    # 2a. Registered live DB / Slice 4 / F-14 live tests with `structural` -> CONFLICT rejected!
    for rel_path, fn_name in (
        ("tests/test_phase1_f08_f09_f10_guards.py", "test_f08_live_alembic_role_guard_on_isolated_pg_15432"),
        ("tests/test_phase1_slice4_migration_003.py", "test_slice4_003_scenario1_match_count_0_single_integration_and_all_branches_linked"),
        ("tests/test_phase1_f14_app_db_guard.py", "test_f14_b4_live_accepts_direct_ordura_app_identity"),
        ("tests/poc/test_phase05_poc_gate.py", "test_poc04_1a_bootstrap_schema_ownership_and_atomic_definer_creation"),
    ):
        live_tagged = _FakePytestItem(rel_path, fn_name, markers=("structural",), fixturenames=())
        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED TEST CLASSIFICATION CONFLICT \(F-14\)"):
            classify_test_item(live_tagged)

    # 2b. Default-Require live tests (not in offline allowlist) with `structural` & 0 fixtures -> UNAPPROVED rejected!
    for rel_path, fn_name in (
        ("tests/test_tenant_isolation_rls.py", "test_01_role_verification"),
        ("tests/test_health.py", "test_root_health_check_endpoint"),
        ("tests/test_security_and_auth.py", "test_api_login_restaurant_admin_success"),
    ):
        default_live_tagged = _FakePytestItem(rel_path, fn_name, markers=("structural",), fixturenames=())
        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED UNAPPROVED STRUCTURAL MARKER \(F-14\)"):
            classify_test_item(default_live_tagged)

    # 3. Unregistered parametrized test in F-14 file carrying `structural` -> REJECTED!
    unreg_param = _FakePytestItem(
        "tests/test_phase1_f14_app_db_guard.py",
        "test_f14_unregistered_rogue_case[case_1]",
        originalname="test_f14_unregistered_rogue_case",
        markers=("structural",),
        fixturenames=(),
    )
    with pytest.raises(RuntimeError, match=r"FAIL-CLOSED UNAPPROVED STRUCTURAL MARKER \(F-14\)"):
        classify_test_item(unreg_param)

    # 4. Approved F-14 parametrized offline test -> cleanly classified as `('structural', ())`
    approved_param = _FakePytestItem(
        "tests/test_phase1_f14_app_db_guard.py",
        "test_f14_a3_forbidden_roles_in_app_database_url_rejected[postgres]",
        originalname="test_f14_a3_forbidden_roles_in_app_database_url_rejected",
        markers=("structural",),
        fixturenames=(),
    )
    assert classify_test_item(approved_param) == ("structural", ())


@pytest.mark.structural
@pytest.mark.parametrize("case_label", ["alpha", "beta"])
def test_f14_g10b_parametrized_allowlisted_structural_classification(case_label: str):
    """Proves parametrized allowlisted `@pytest.mark.structural` tests execute cleanly offline."""
    assert case_label in {"alpha", "beta"}
    item = _FakePytestItem(
        "tests/test_phase1_f14_app_db_guard.py",
        f"test_f14_g10b_parametrized_allowlisted_structural_classification[{case_label}]",
        originalname="test_f14_g10b_parametrized_allowlisted_structural_classification",
        markers=("structural",),
    )
    assert classify_test_item(item) == ("structural", ())


@pytest.mark.structural
def test_f14_g11_unregistered_test_in_models_or_db_guard_cannot_bypass(
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Proves ZERO whole-file automatic offline exemptions remain for `tests/test_models_structure.py`
    or `tests/test_db_guard.py`:
    1. `PURE_STRUCTURAL_TEST_PATHS` has been completely removed from `tests.conftest`.
    2. A newly added unregistered test inside `tests/test_models_structure.py` or `tests/test_db_guard.py`
       (with zero fixtures) falls into Fail-Closed Default-Require `('app_db_integration', ('app',))`
       and fails closed when `APP_DATABASE_URL` is absent.
    3. Adding `@pytest.mark.structural` to an unregistered test inside either file (plain or parametrized)
       does NOT grant an offline exemption — it is rejected with `FAIL-CLOSED UNAPPROVED STRUCTURAL MARKER (F-14)`.
    4. Every existing AST-verified function in both files (10 in `test_models_structure.py`, 12 in
       `test_db_guard.py`, including parametrized cases) remains explicitly allowlisted and classified
       as `('structural', ())`.
    """
    assert not hasattr(conftest_module, "PURE_STRUCTURAL_TEST_PATHS")

    monkeypatch.delenv("APP_DATABASE_URL", raising=False)
    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql://postgres:{SENTINEL_SECRET}@127.0.0.1:15432/ordura_test",
    )

    # 1 & 2. Unregistered new tests inside test_models_structure.py and test_db_guard.py -> Default-Require!
    for rel_path, new_fn in (
        ("tests/test_models_structure.py", "test_new_unregistered_direct_db_probe"),
        ("tests/test_db_guard.py", "test_new_unregistered_direct_db_probe"),
    ):
        unreg_item = _FakePytestItem(rel_path, new_fn, markers=(), fixturenames=())
        assert classify_test_item(unreg_item) == ("app_db_integration", ("app",))
        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED APP DB GUARD \(F-14\)"):
            enforce_test_dsn_requirements(unreg_item)

        # 3. Adding `@pytest.mark.structural` STILL cannot bypass!
        marked_unreg = _FakePytestItem(rel_path, new_fn, markers=("structural",), fixturenames=())
        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED UNAPPROVED STRUCTURAL MARKER \(F-14\)"):
            classify_test_item(marked_unreg)
        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED UNAPPROVED STRUCTURAL MARKER \(F-14\)"):
            enforce_test_dsn_requirements(marked_unreg)

        # Unregistered parametrized case inside either file ALSO cannot bypass!
        marked_unreg_param = _FakePytestItem(
            rel_path,
            f"{new_fn}[param_1]",
            originalname=new_fn,
            markers=("structural",),
            fixturenames=(),
        )
        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED UNAPPROVED STRUCTURAL MARKER \(F-14\)"):
            classify_test_item(marked_unreg_param)

    # 4. All 10 existing functions in test_models_structure.py & 12 in test_db_guard.py stay allowlisted
    assert len(EXPLICIT_OFFLINE_TESTS_BY_PATH["tests/test_models_structure.py"]) == 10
    assert len(EXPLICIT_OFFLINE_TESTS_BY_PATH["tests/test_db_guard.py"]) == 12

    for rel_path in ("tests/test_models_structure.py", "tests/test_db_guard.py"):
        for fn_name in EXPLICIT_OFFLINE_TESTS_BY_PATH[rel_path]:
            item = _FakePytestItem(rel_path, fn_name, originalname=fn_name)
            assert classify_test_item(item) == ("structural", ())

    # 5. Parametrized allowlisted test in test_db_guard.py classifies cleanly as `('structural', ())`
    db_guard_param = _FakePytestItem(
        "tests/test_db_guard.py",
        "test_explicit_allowlist_rejects_non_allowlisted_including_other_test_suffix[ordura_dev]",
        originalname="test_explicit_allowlist_rejects_non_allowlisted_including_other_test_suffix",
    )
    assert classify_test_item(db_guard_param) == ("structural", ())
