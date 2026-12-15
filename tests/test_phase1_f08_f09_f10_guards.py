"""
ORDURA Phase 1 Corrective Gate Verification Suite — F-08, F-09, and F-10.

Runs strictly WITHOUT executing Migration 003, WITHOUT `alembic upgrade head`,
WITHOUT touching port 5432 or `ordura_dev`, and WITHOUT committing any downgrade.

Covers:
- F-08 (Fail-Closed Alembic Connection):
  1. Rejects Alembic CLI execution when `ALEMBIC_DATABASE_URL` is missing or blank,
     even when `DATABASE_URL`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `alembic.ini`
     defaults are populated in the environment (proving zero fallback before connect).
  2. Rejects `backend.app.core.config.Settings.alembic_async_database_url` fallback.
  3. Rejects Alembic CLI execution when `ALEMBIC_DATABASE_URL` specifies any role
     other than `ordura_migrator` (e.g. `postgres`, `ordura_app`, `ordura_worker_apply`).
  4. Live PostgreSQL (isolated port 15432, read-only `alembic current` + live SQLAlchemy
     connection test) proves `verify_alembic_migrator_role(conn)` rejects `ordura_app`,
     `postgres`, and `SET LOCAL ROLE` drift while accepting `ordura_migrator` with
     `conn.in_transaction() is False` so `transaction_per_migration=True` stays intact.
- F-09 (Downgrade Role & Schema Ownership Guards):
  1. Static/op-order proof that the VERY FIRST operation emitted by BOTH `002 downgrade()`
     and `003 downgrade()` is the explicit `ordura_migrator` + `public` ownership guard
     BEFORE any `DROP`, `ALTER`, `CREATE`, `SET LOCAL ROLE`, `GRANT`, or `REVOKE`.
  2. Live PostgreSQL proof (inside strictly rolled-back transactions on isolated `ordura_test`
     at Revision 002 — ZERO committed DDL, ZERO executed downgrades, ZERO Migration 003 runs)
     that BOTH `002 downgrade()` and `003 downgrade()` abort immediately on statement #1 when
     invoked as `ordura_app`, as `postgres` (superuser), or when `public` schema owner !=
     `ordura_migrator`, leaving `alembic_version == 7a8b9c0d1e02` untouched.
- F-10 (S1 Structural Comparison — Logical vs Physical `attnum` Separation):
  1. Exact match (`002 -> 001`): `ownership_exact_match == True`,
     `logical_structure_and_policies_exact_match == True`,
     `physical_column_order_exact_match == True`,
     `full_structural_and_physical_match == True`.
  2. `003 -> 002 -> 001` declared `delivery_partner_id` `attnum` shift:
     `logical_structure_and_policies_exact_match == True`,
     `physical_column_order_exact_match == False`,
     `full_structural_and_physical_match == False` (refuses to label as full match!),
     `undeclared_physical_order_diffs == {}`,
     `declared_attnum_exceptions` documents the exact `branch_partner_mappings.delivery_partner_id`
     shift, and `passes_s1_contract == True` ONLY when `allow_003_delivery_partner_attnum_shift=True`
     (and FAILS when `allow_003_delivery_partner_attnum_shift=False`!).
  3. Any undeclared physical column-order shift (another table or another column in
     `branch_partner_mappings`) or ownership drift MUST FAIL closed.
"""

from __future__ import annotations

import copy
import importlib.util
import inspect
import os
from pathlib import Path
import subprocess
import sys
from typing import Any
from unittest.mock import patch

from alembic.migration import MigrationContext
from alembic.operations import Operations
import asyncpg
import pytest
from sqlalchemy import text

from backend.app.core.config import Settings
from tests.db_guard import (
    assert_safe_live_db,
    assert_safe_test_db_url,
    get_allowed_functional_session_users,
    get_expected_isolated_port,
)
from tests.s1_catalog_compare import (
    DECLARED_003_BPM_ATTNUM_COLUMN,
    DECLARED_003_BPM_ATTNUM_TABLE,
    EXPECTED_S1_ALEMBIC_REVISION,
    capture_s1_catalog_snapshot,
    compare_s1_snapshots,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ALEMBIC_ENV_PATH = PROJECT_ROOT / "alembic" / "env.py"
MIGRATION_002_PATH = (
    PROJECT_ROOT
    / "alembic"
    / "versions"
    / "2026_12_05_2230-7a8b9c0d1e02_002_mvp_expand_schema_and_security.py"
)
MIGRATION_003_PATH = (
    PROJECT_ROOT
    / "alembic"
    / "versions"
    / "2026_12_05_2231-8b9c0d1e2f03_003_bpm_backfill_validate_contract.py"
)
EXPECTED_REV_002 = "7a8b9c0d1e02"
EXPECTED_REV_003 = "8b9c0d1e2f03"
ALLOWED_LIVE_REVS = (EXPECTED_REV_002, EXPECTED_REV_003)


def _load_module_from_path(module_name: str, file_path: Path):
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_alembic_cli(args: list[str], env_overrides: dict[str, str | None]) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    for key, val in env_overrides.items():
        if val is None:
            env.pop(key, None)
        else:
            env[key] = val
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


def _require_isolated_dsn(env_var: str, allowed_users: set[str]) -> str:
    raw = os.environ.get(env_var, "").strip()
    if not raw:
        pytest.skip(f"{env_var} not set; skipping live isolated PG 15432 guard test.")
    dsn = raw.replace("postgresql+asyncpg://", "postgresql://", 1)
    assert_safe_test_db_url(
        dsn,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users=allowed_users,
    )
    return dsn


# =============================================================================
# F-08 Tests: Fail-Closed Alembic Connection & Role Guard
# =============================================================================


@pytest.mark.structural
def test_f08_settings_alembic_url_never_falls_back_to_database_url():
    """Settings.alembic_async_database_url must return None when ALEMBIC_DATABASE_URL is unset."""
    s = Settings(
        _env_file=None,
        ALEMBIC_DATABASE_URL=None,
        DATABASE_URL="postgresql://postgres:secret@127.0.0.1:15432/ordura_test",
        POSTGRES_USER="postgres",
        POSTGRES_PASSWORD="secret",
    )
    assert s.alembic_async_database_url is None

    s_blank = Settings(
        _env_file=None,
        ALEMBIC_DATABASE_URL="   ",
        DATABASE_URL="postgresql://postgres:secret@127.0.0.1:15432/ordura_test",
    )
    assert s_blank.alembic_async_database_url is None


@pytest.mark.structural
@pytest.mark.parametrize("bad_alembic_url", [None, "", "   "])
def test_f08_alembic_cli_rejects_missing_or_empty_alembic_database_url_without_fallback(
    bad_alembic_url: str | None,
):
    """
    Alembic CLI MUST fail immediately BEFORE attempting any DB connection when
    ALEMBIC_DATABASE_URL is missing or whitespace, even when DATABASE_URL and
    POSTGRES_USER/POSTGRES_PASSWORD are set in the environment.
    """
    proc = _run_alembic_cli(
        ["current"],
        {
            "ALEMBIC_DATABASE_URL": bad_alembic_url,
            "DATABASE_URL": "postgresql://postgres:dummy@127.0.0.1:15432/ordura_test",
            "POSTGRES_USER": "postgres",
            "POSTGRES_PASSWORD": "dummy",
            "POSTGRES_PORT": "15432",
            "POSTGRES_DB": "ordura_test",
        },
    )
    combined = proc.stdout + "\n" + proc.stderr
    assert proc.returncode != 0, f"Expected failure when ALEMBIC_DATABASE_URL={bad_alembic_url!r}"
    assert "ALEMBIC_DATABASE_URL" in combined
    assert "FAIL-CLOSED ALEMBIC GUARD" in combined
    # Must fail before opening any TCP socket (no asyncpg/ConnectionRefusedError)
    assert "ConnectionRefusedError" not in combined
    assert "asyncpg" not in combined


@pytest.mark.structural
@pytest.mark.parametrize("wrong_role", ["postgres", "ordura_app", "ordura_worker_apply", "ordura_worker_queue"])
def test_f08_alembic_cli_rejects_non_migrator_role_before_connect(wrong_role: str):
    """Alembic CLI MUST reject any URL username other than `ordura_migrator` before connecting."""
    # Intentionally points to an unreachable port (1) to prove rejection happens BEFORE any connect!
    proc = _run_alembic_cli(
        ["current"],
        {
            "ALEMBIC_DATABASE_URL": f"postgresql://{wrong_role}:dummy@127.0.0.1:1/ordura_test",
        },
    )
    combined = proc.stdout + "\n" + proc.stderr
    assert proc.returncode != 0
    assert "ordura_migrator" in combined
    assert wrong_role in combined
    assert "FAIL-CLOSED ALEMBIC GUARD" in combined


@pytest.mark.structural
def test_f08_alembic_env_preserves_transaction_per_migration_and_exports_guards():
    """Verify alembic/env.py retains transaction_per_migration=True and does not fall back to settings."""
    env_source = ALEMBIC_ENV_PATH.read_text(encoding="utf-8")
    assert "transaction_per_migration=True" in env_source
    assert "settings.alembic_async_database_url" not in env_source
    assert "DATABASE_URL" not in env_source or "Falling back to DATABASE_URL" in env_source

    env_mod = _load_module_from_path("ordura_alembic_env_f08", ALEMBIC_ENV_PATH)
    assert hasattr(env_mod, "resolve_alembic_database_url")
    assert hasattr(env_mod, "verify_alembic_migrator_role")


@pytest.mark.db_integration
def test_f08_live_alembic_role_guard_on_isolated_pg_15432():
    """
    LIVE F-08 proof against isolated PG 18.4 (port 15432, read-only):
    1. `alembic current` as `ordura_migrator` succeeds and reports `7a8b9c0d1e02` (NO 003 run).
    2. `alembic current` with live `APP_DATABASE_URL` (`ordura_app`) and `ORDURA_BOOTSTRAP_ADMIN_URL`
       (`postgres`) fails closed.
    3. Direct live `verify_alembic_migrator_role(conn)` on real PostgreSQL connections rejects
       `ordura_app`, rejects `postgres`, rejects `SET LOCAL ROLE ordura_definer_releaser`,
       and accepts `ordura_migrator` leaving `conn.in_transaction() is False`.
    """
    mig_dsn = _require_isolated_dsn("ALEMBIC_DATABASE_URL", {"ordura_migrator"})
    app_dsn = _require_isolated_dsn("APP_DATABASE_URL", {"ordura_app"})
    admin_dsn = _require_isolated_dsn(
        "ORDURA_BOOTSTRAP_ADMIN_URL", get_allowed_functional_session_users()
    )

    # 1. Live CLI `alembic current` succeeds ONLY for ordura_migrator (works at 002 or 003)
    ok_proc = _run_alembic_cli(["current"], {"ALEMBIC_DATABASE_URL": mig_dsn})
    assert ok_proc.returncode == 0, ok_proc.stdout + ok_proc.stderr
    assert any(rev in ok_proc.stdout for rev in ALLOWED_LIVE_REVS), ok_proc.stdout

    # 2. Live CLI `alembic current` fails for ordura_app and postgres even with valid live credentials
    for label, bad_dsn in (("ordura_app", app_dsn), ("postgres", admin_dsn)):
        bad_proc = _run_alembic_cli(["current"], {"ALEMBIC_DATABASE_URL": bad_dsn})
        combined = bad_proc.stdout + "\n" + bad_proc.stderr
        assert bad_proc.returncode != 0, f"alembic current unexpectedly succeeded for {label}"
        assert "FAIL-CLOSED ALEMBIC GUARD" in combined

    # 3. Direct live Layer-B PostgreSQL connection check (verify_alembic_migrator_role)
    env_mod = _load_module_from_path("ordura_alembic_env_live_f08", ALEMBIC_ENV_PATH)

    def _to_psycopg2_or_psycopg_url(dsn: str) -> str:
        # Use psycopg2 if available, otherwise fall back to asyncpg sync test via async engine
        return dsn

    # Test Layer-B directly via SQLAlchemy AsyncEngine + run_sync (exact same path as alembic/env.py!)
    import asyncio
    from sqlalchemy.ext.asyncio import create_async_engine

    async def _run_layer_b_checks() -> None:
        # 3a. Valid ordura_migrator connection passes AND leaves in_transaction() == False
        mig_engine = create_async_engine(mig_dsn.replace("postgresql://", "postgresql+asyncpg://", 1))
        try:
            async with mig_engine.connect() as conn:
                def _check_ok(sync_conn):
                    env_mod.verify_alembic_migrator_role(sync_conn)
                    assert sync_conn.in_transaction() is False

                await conn.run_sync(_check_ok)
        finally:
            await mig_engine.dispose()

        # 3b. Live ordura_app connection fails Layer-B even if URL check were bypassed
        app_engine = create_async_engine(app_dsn.replace("postgresql://", "postgresql+asyncpg://", 1))
        try:
            async with app_engine.connect() as conn:
                with pytest.raises(RuntimeError, match="FAIL-CLOSED ALEMBIC GUARD"):
                    await conn.run_sync(env_mod.verify_alembic_migrator_role)
        finally:
            await app_engine.dispose()

        # 3c. Live postgres superuser connection fails Layer-B even if URL check were bypassed
        admin_engine = create_async_engine(admin_dsn.replace("postgresql://", "postgresql+asyncpg://", 1))
        try:
            async with admin_engine.connect() as conn:
                with pytest.raises(RuntimeError, match="FAIL-CLOSED ALEMBIC GUARD"):
                    await conn.run_sync(env_mod.verify_alembic_migrator_role)
        finally:
            await admin_engine.dispose()

        # 3d. Even if session_user='postgres' runs SET LOCAL ROLE ordura_migrator, session_user check STILL rejects!
        admin_engine2 = create_async_engine(admin_dsn.replace("postgresql://", "postgresql+asyncpg://", 1))
        try:
            async with admin_engine2.connect() as conn:
                def _check_spoofed_session(sync_conn):
                    sync_conn.execute(text("SET LOCAL ROLE ordura_migrator"))
                    env_mod.verify_alembic_migrator_role(sync_conn)

                with pytest.raises(RuntimeError, match="session_user='postgres'"):
                    await conn.run_sync(_check_spoofed_session)
        finally:
            await admin_engine2.dispose()

    asyncio.run(_run_layer_b_checks())


# =============================================================================
# F-09 Tests: Explicit Role & Schema Ownership Guards in 002 & 003 downgrade()
# =============================================================================


@pytest.mark.structural
@pytest.mark.parametrize(
    "mig_label,mig_path,expected_marker",
    [
        ("002", MIGRATION_002_PATH, "FAIL-CLOSED 002 DOWNGRADE GUARD (F-09)"),
        ("003", MIGRATION_003_PATH, "FAIL-CLOSED 003 DOWNGRADE GUARD (F-09)"),
    ],
)
def test_f09_downgrade_first_statement_is_explicit_role_and_schema_guard(
    mig_label: str, mig_path: Path, expected_marker: str
):
    """
    Static operation-order proof (F-09):
    The VERY FIRST operation emitted by BOTH `002 downgrade()` and `003 downgrade()` MUST be
    the explicit `ordura_migrator` + `public` ownership guard BEFORE any DDL, policy, role
    switch, or grant/revoke executes.
    """
    mod = _load_module_from_path(f"ordura_mig_{mig_label}_f09_static", mig_path)
    recorded_ops: list[tuple[str, str]] = []

    class _AbortAfterFirstGuard(Exception):
        pass

    def _spy_execute(sql_obj, *args, **kwargs):
        sql_str = str(sql_obj)
        recorded_ops.append(("execute", sql_str))
        raise _AbortAfterFirstGuard()

    def _spy_ddl(name: str):
        def _fn(*args, **kwargs):
            recorded_ops.append((name, repr(args)))
            raise _AbortAfterFirstGuard()
        return _fn

    with (
        patch.object(mod.op, "execute", side_effect=_spy_execute),
        patch.object(mod.op, "drop_table", side_effect=_spy_ddl("drop_table")),
        patch.object(mod.op, "drop_column", side_effect=_spy_ddl("drop_column")),
        patch.object(mod.op, "drop_constraint", side_effect=_spy_ddl("drop_constraint")),
        patch.object(mod.op, "drop_index", side_effect=_spy_ddl("drop_index")),
    ):
        with pytest.raises(_AbortAfterFirstGuard):
            mod.downgrade()

    assert len(recorded_ops) == 1
    op_kind, first_sql = recorded_ops[0]
    assert op_kind == "execute", f"Expected op.execute guard first, got {op_kind}"
    assert expected_marker in first_sql
    assert "current_user <> 'ordura_migrator'" in first_sql
    assert "pg_catalog.pg_namespace" in first_sql
    assert "nspowner" in first_sql
    assert "v_schema_owner IS DISTINCT FROM 'ordura_migrator'" in first_sql
    # Must contain ZERO DDL/policy/grant mutations in the guard itself
    upper_sql = first_sql.upper()
    for forbidden in ("DROP ", "ALTER ", "CREATE ", "REVOKE ", "GRANT ", "SET LOCAL ROLE"):
        assert forbidden not in upper_sql, f"Guard statement unexpectedly contained {forbidden!r}"


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_f09_live_002_and_003_downgrade_reject_wrong_role_and_wrong_schema_owner():
    """
    LIVE F-09 proof against isolated PG 18.4 (port 15432, Revision 002):
    Executes the REAL `downgrade()` functions of `Migration 002` AND `Migration 003`
    inside strictly rolled-back transactions with wrong roles (`ordura_app`, `postgres`)
    AND with wrong `public` schema owner (rolled back immediately).

    - Proves BOTH `002 downgrade()` and `003 downgrade()` abort on Statement #1 BEFORE any DDL.
    - Leaves `ordura_test` 100% untouched at Revision `7a8b9c0d1e02` (Migration 003 NEVER run).
    """
    from sqlalchemy.ext.asyncio import create_async_engine

    mig_dsn = _require_isolated_dsn("ALEMBIC_DATABASE_URL", {"ordura_migrator"})
    app_dsn = _require_isolated_dsn("APP_DATABASE_URL", {"ordura_app"})
    admin_dsn = _require_isolated_dsn(
        "ORDURA_BOOTSTRAP_ADMIN_URL", get_allowed_functional_session_users()
    )

    # Capture starting revision (002 or 003) so we prove the negative downgrade probes leave it untouched
    pre_conn = await asyncpg.connect(mig_dsn, timeout=10)
    try:
        initial_rev = await pre_conn.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1")
        assert initial_rev in ALLOWED_LIVE_REVS, f"Unexpected starting revision: {initial_rev}"
    finally:
        await pre_conn.close()

    mod_002 = _load_module_from_path("ordura_mig_002_f09_live", MIGRATION_002_PATH)
    mod_003 = _load_module_from_path("ordura_mig_003_f09_live", MIGRATION_003_PATH)

    async def _invoke_downgrade_expecting_guard(
        dsn: str,
        mod: Any,
        expected_error_substr: str,
        pre_sql: list[str] | None = None,
    ) -> None:
        engine = create_async_engine(dsn.replace("postgresql://", "postgresql+asyncpg://", 1))
        try:
            async with engine.connect() as conn:
                tx = await conn.begin()
                try:
                    def _run(sync_conn):
                        for stmt in pre_sql or []:
                            sync_conn.execute(text(stmt))
                        mc = MigrationContext.configure(sync_conn)
                        with Operations.context(mc):
                            mod.downgrade()

                    with pytest.raises(Exception) as exc_info:
                        await conn.run_sync(_run)
                    assert expected_error_substr in str(exc_info.value), (
                        f"Expected {expected_error_substr!r} in error, got: {exc_info.value}"
                    )
                finally:
                    await tx.rollback()
        finally:
            await engine.dispose()

    # 1. Wrong non-superuser role (`ordura_app`) rejected by BOTH 002 downgrade() and 003 downgrade()
    await _invoke_downgrade_expecting_guard(
        app_dsn,
        mod_002,
        "FAIL-CLOSED 002 DOWNGRADE GUARD (F-09): Downgrade must run as ordura_migrator, got ordura_app",
    )
    await _invoke_downgrade_expecting_guard(
        app_dsn,
        mod_003,
        "FAIL-CLOSED 003 DOWNGRADE GUARD (F-09): Downgrade must run as ordura_migrator, got ordura_app",
    )

    # 2. Wrong SUPERUSER role (`postgres`) rejected by BOTH 002 downgrade() and 003 downgrade()
    await _invoke_downgrade_expecting_guard(
        admin_dsn,
        mod_002,
        "FAIL-CLOSED 002 DOWNGRADE GUARD (F-09): Downgrade must run as ordura_migrator, got postgres",
    )
    await _invoke_downgrade_expecting_guard(
        admin_dsn,
        mod_003,
        "FAIL-CLOSED 003 DOWNGRADE GUARD (F-09): Downgrade must run as ordura_migrator, got postgres",
    )

    # 3. Wrong `public` schema owner rejected even when current_user == 'ordura_migrator' (fully rolled back)
    await _invoke_downgrade_expecting_guard(
        admin_dsn,
        mod_002,
        "FAIL-CLOSED 002 DOWNGRADE GUARD (F-09): Schema public must be owned by ordura_migrator, got postgres",
        pre_sql=[
            "ALTER SCHEMA public OWNER TO postgres",
            "SET LOCAL ROLE ordura_migrator",
        ],
    )
    await _invoke_downgrade_expecting_guard(
        admin_dsn,
        mod_003,
        "FAIL-CLOSED 003 DOWNGRADE GUARD (F-09): Schema public must be owned by ordura_migrator, got postgres",
        pre_sql=[
            "ALTER SCHEMA public OWNER TO postgres",
            "SET LOCAL ROLE ordura_migrator",
        ],
    )

    # 4. Verify ordura_test remained 100% untouched at starting revision (002 or 003) with public owned by ordura_migrator
    verify_conn = await asyncpg.connect(mig_dsn, timeout=10)
    try:
        await assert_safe_live_db(
            verify_conn,
            scope="functional",
            expected_port=get_expected_isolated_port(),
            allowed_users={"ordura_migrator"},
            allowed_current_users={"ordura_migrator"},
        )
        rev = await verify_conn.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1")
        schema_owner = await verify_conn.fetchval(
            "SELECT pg_catalog.pg_get_userbyid(nspowner) FROM pg_catalog.pg_namespace WHERE nspname = 'public'"
        )
        assert rev == initial_rev
        assert schema_owner == "ordura_migrator"
    finally:
        await verify_conn.close()


# =============================================================================
# F-10 Tests: S1 Logical Structure vs Physical Column Order (`attnum`) Separation
# =============================================================================


def _make_minimal_s1_snapshot() -> dict[str, Any]:
    bpm_cols = [
        {"table_name": "branch_partner_mappings", "column_name": "id", "data_type": "uuid", "is_nullable": "NO", "column_default": "gen_random_uuid()", "attnum": 1, "ordinal_position": 1},
        {"table_name": "branch_partner_mappings", "column_name": "tenant_id", "data_type": "uuid", "is_nullable": "NO", "column_default": None, "attnum": 2, "ordinal_position": 2},
        {"table_name": "branch_partner_mappings", "column_name": "branch_id", "data_type": "uuid", "is_nullable": "NO", "column_default": None, "attnum": 3, "ordinal_position": 3},
        {"table_name": "branch_partner_mappings", "column_name": "delivery_partner_id", "data_type": "uuid", "is_nullable": "NO", "column_default": None, "attnum": 4, "ordinal_position": 4},
        {"table_name": "branch_partner_mappings", "column_name": "external_store_id", "data_type": "character varying", "is_nullable": "NO", "column_default": None, "attnum": 5, "ordinal_position": 5},
        {"table_name": "branch_partner_mappings", "column_name": "is_active", "data_type": "boolean", "is_nullable": "NO", "column_default": "true", "attnum": 6, "ordinal_position": 6},
        {"table_name": "branch_partner_mappings", "column_name": "created_at", "data_type": "timestamp with time zone", "is_nullable": "NO", "column_default": "clock_timestamp()", "attnum": 7, "ordinal_position": 7},
        {"table_name": "branch_partner_mappings", "column_name": "updated_at", "data_type": "timestamp with time zone", "is_nullable": "NO", "column_default": "clock_timestamp()", "attnum": 8, "ordinal_position": 8},
    ]
    tenants_cols = [
        {"table_name": "tenants", "column_name": "id", "data_type": "uuid", "is_nullable": "NO", "column_default": "gen_random_uuid()", "attnum": 1, "ordinal_position": 1},
        {"table_name": "tenants", "column_name": "name", "data_type": "character varying", "is_nullable": "NO", "column_default": None, "attnum": 2, "ordinal_position": 2},
    ]
    return {
        "alembic_version": "314d8a6057e6",
        "ownership": {
            "pg_namespace_nspowner_public": "ordura_migrator",
            "pg_class_relowner": [
                {"relname": "branch_partner_mappings", "relkind": "r", "owner": "ordura_migrator"},
                {"relname": "tenants", "relkind": "r", "owner": "ordura_migrator"},
            ],
            "pg_proc_proowner": [
                {
                    "regprocedure": "prevent_audit_log_mutation()",
                    "proname": "prevent_audit_log_mutation",
                    "identity_args": "",
                    "owner": "ordura_migrator",
                }
            ],
        },
        "structural_and_policies": {
            "columns": bpm_cols + tenants_cols,
            "constraints": [],
            "indexes": [],
            "triggers": [],
            "rls_flags": [],
            "policies": [],
            "table_grants": [],
            "roles": [],
            "memberships": [],
        },
        "acl_and_function_hardening_layer": {
            "func_acl_and_config": [
                {
                    "regprocedure": "prevent_audit_log_mutation()",
                    "proconfig": None,
                    "has_public_execute": True,
                    "non_owner_acl": [
                        {"grantee": "PUBLIC", "privilege_type": "EXECUTE", "is_grantable": False}
                    ],
                }
            ],
            "pg_default_acl": [
                {
                    "defrole": "postgres",
                    "schema_name": "<GLOBAL>",
                    "objtype": "f",
                    "acl_text": "{postgres=X/postgres}",
                }
            ],
        },
    }


def _apply_declared_retained_acl_hardenings(snapshot: dict[str, Any]) -> None:
    """Applies ONLY the two declared S1 downgrade security retainments from Plan v1.4 §4.4 ب."""
    snapshot["acl_and_function_hardening_layer"]["func_acl_and_config"] = [
        {
            "regprocedure": "prevent_audit_log_mutation()",
            "proconfig": ["search_path=pg_catalog, public, pg_temp"],
            "has_public_execute": False,
            "non_owner_acl": [],
        }
    ]
    snapshot["acl_and_function_hardening_layer"]["pg_default_acl"] = [
        {
            "defrole": "ordura_definer_order_core",
            "schema_name": "<GLOBAL>",
            "objtype": "f",
            "acl_text": "{ordura_definer_order_core=X/ordura_definer_order_core}",
        },
        {
            "defrole": "ordura_definer_releaser",
            "schema_name": "<GLOBAL>",
            "objtype": "f",
            "acl_text": "{ordura_definer_releaser=X/ordura_definer_releaser}",
        },
        {
            "defrole": "ordura_migrator",
            "schema_name": "<GLOBAL>",
            "objtype": "f",
            "acl_text": "{ordura_migrator=X/ordura_migrator}",
        },
        {
            "defrole": "postgres",
            "schema_name": "<GLOBAL>",
            "objtype": "f",
            "acl_text": "{postgres=X/postgres}",
        },
    ]


@pytest.mark.structural
def test_f10_s1_compare_exact_logical_and_physical_match_for_002_to_001():
    """When revision, ownership, structure, physical order, and ACL all match, exact_match is True everywhere."""
    s1_before = _make_minimal_s1_snapshot()
    s1_after = copy.deepcopy(s1_before)

    report = compare_s1_snapshots(
        s1_before, s1_after, allow_003_delivery_partner_attnum_shift=False
    )
    assert report["alembic_revision"]["exact_match"] is True
    assert report["alembic_revision"]["expected_s1_revision"] == EXPECTED_S1_ALEMBIC_REVISION
    assert report["ownership"]["exact_match"] is True
    assert report["logical_structural_and_policies"]["exact_match"] is True
    assert report["physical_column_order"]["exact_match"] is True
    assert report["physical_column_order"]["declared_attnum_exceptions"] == []
    assert report["physical_column_order"]["undeclared_diffs"] == {}
    acl_layer = report["retained_acl_and_function_hardening_layer"]
    assert acl_layer["exact_match"] is True
    assert acl_layer["declared_retained_changes"] == []
    assert acl_layer["undeclared_acl_diffs"] == {}
    assert report["full_structural_and_physical_match"] is True
    assert report["passes_s1_contract"] is True
    assert report["verdict_label"] == "EXACT_LOGICAL_AND_PHYSICAL_MATCH"


@pytest.mark.structural
def test_f10_s1_compare_separates_logical_match_from_declared_003_delivery_partner_attnum_shift():
    """
    F-10: After 003 -> 002 -> 001, `branch_partner_mappings.delivery_partner_id` is physically
    appended at a higher `attnum` (ordinal_position 8 instead of 4), alongside the declared
    retained ACL hardenings.
    - MUST NOT be silently ignored or mislabeled as `full_structural_and_physical_match == True`.
    - MUST FAIL if `allow_003_delivery_partner_attnum_shift=False`.
    - MUST PASS `passes_s1_contract` ONLY when `allow_003_delivery_partner_attnum_shift=True`,
      reporting `logical_structural_and_policies.exact_match == True`,
      `physical_column_order.exact_match == False`,
      `full_structural_and_physical_match == False`, and the exact declared exceptions.
    """
    s1_before = _make_minimal_s1_snapshot()
    s1_after = copy.deepcopy(s1_before)
    _apply_declared_retained_acl_hardenings(s1_after)

    # Simulate exact single clean PostgreSQL 001->002->003->002->001 round-trip:
    # remaining 7 columns keep attnum=ordinal_position=[1,2,3,5,6,7,8]; delivery_partner_id shifts 4 -> 10.
    cols = s1_after["structural_and_policies"]["columns"]
    dp_col = next(
        c for c in cols
        if c["table_name"] == DECLARED_003_BPM_ATTNUM_TABLE
        and c["column_name"] == DECLARED_003_BPM_ATTNUM_COLUMN
    )
    other_bpm_cols = [
        dict(c) for c in cols
        if c["table_name"] == DECLARED_003_BPM_ATTNUM_TABLE
        and c["column_name"] != DECLARED_003_BPM_ATTNUM_COLUMN
    ]
    non_bpm_cols = [c for c in cols if c["table_name"] != DECLARED_003_BPM_ATTNUM_TABLE]

    dp_shifted = dict(dp_col)
    dp_shifted["attnum"] = 10
    dp_shifted["ordinal_position"] = 10
    s1_after["structural_and_policies"]["columns"] = other_bpm_cols + [dp_shifted] + non_bpm_cols

    # Strictly rejected when exception is NOT explicitly authorized
    strict_report = compare_s1_snapshots(
        s1_before, s1_after, allow_003_delivery_partner_attnum_shift=False
    )
    assert strict_report["alembic_revision"]["exact_match"] is True
    assert strict_report["logical_structural_and_policies"]["exact_match"] is True
    assert strict_report["physical_column_order"]["exact_match"] is False
    assert strict_report["full_structural_and_physical_match"] is False
    assert strict_report["passes_s1_contract"] is False
    assert DECLARED_003_BPM_ATTNUM_TABLE in strict_report["physical_column_order"]["undeclared_diffs"]

    # Accepted ONLY under the explicit, documented F-10 single clean 4 -> 10 exception!
    roundtrip_report = compare_s1_snapshots(
        s1_before, s1_after, allow_003_delivery_partner_attnum_shift=True
    )
    assert roundtrip_report["alembic_revision"]["exact_match"] is True
    assert roundtrip_report["ownership"]["exact_match"] is True
    assert roundtrip_report["logical_structural_and_policies"]["exact_match"] is True
    assert roundtrip_report["physical_column_order"]["exact_match"] is False
    assert roundtrip_report["physical_column_order"]["undeclared_diffs"] == {}
    assert len(roundtrip_report["physical_column_order"]["declared_attnum_exceptions"]) == 1
    exc = roundtrip_report["physical_column_order"]["declared_attnum_exceptions"][0]
    assert exc["table_name"] == "branch_partner_mappings"
    assert exc["column_name"] == "delivery_partner_id"
    assert exc["before_ordinal_position"] == 4
    assert exc["after_ordinal_position"] == 10
    assert exc["before_attnum"] == 4
    assert exc["after_attnum"] == 10
    acl_layer = roundtrip_report["retained_acl_and_function_hardening_layer"]
    assert acl_layer["exact_match"] is False
    assert acl_layer["undeclared_acl_diffs"] == {}
    assert len(acl_layer["declared_retained_changes"]) == 4
    assert roundtrip_report["full_structural_and_physical_match"] is False
    assert roundtrip_report["passes_s1_contract"] is True
    assert (
        roundtrip_report["verdict_label"]
        == "LOGICAL_MATCH_ONLY__DECLARED_BPM_DELIVERY_PARTNER_ATTNUM_SHIFT_AND_ACL_RETAINMENTS"
    )


@pytest.mark.structural
@pytest.mark.parametrize(
    "before_att,before_ord,after_att,after_ord",
    [
        (19, 19, 21, 21),  # polluted prior cycles (must NOT be accepted!)
        (4, 4, 9, 9),      # wrong post-roundtrip shift
        (4, 4, 11, 11),    # extra column drop/add drift
        (4, 4, 99, 99),    # arbitrary jump
        (5, 5, 10, 10),    # wrong starting baseline attnum
        (4, 4, 10, 8),     # mismatched ordinal_position vs PostgreSQL attnum
    ],
)
def test_f10_s1_compare_rejects_arbitrary_delivery_partner_attnum_transitions(
    before_att: int, before_ord: int, after_att: int, after_ord: int
):
    """
    F-10 Negative Test: Even with allow_003_delivery_partner_attnum_shift=True,
    ANY transition of `delivery_partner_id` other than exact clean S1 `4 -> 10`
    (`ordinal_position 4 -> 10`) MUST FAIL CLOSED!
    """
    s1_before = _make_minimal_s1_snapshot()
    s1_after = copy.deepcopy(s1_before)

    for col in s1_before["structural_and_policies"]["columns"]:
        if col["table_name"] == DECLARED_003_BPM_ATTNUM_TABLE and col["column_name"] == DECLARED_003_BPM_ATTNUM_COLUMN:
            col["attnum"] = before_att
            col["ordinal_position"] = before_ord

    other_bpm = [
        dict(c) for c in s1_after["structural_and_policies"]["columns"]
        if c["table_name"] == DECLARED_003_BPM_ATTNUM_TABLE and c["column_name"] != DECLARED_003_BPM_ATTNUM_COLUMN
    ]
    dp_col = next(
        dict(c) for c in s1_after["structural_and_policies"]["columns"]
        if c["table_name"] == DECLARED_003_BPM_ATTNUM_TABLE and c["column_name"] == DECLARED_003_BPM_ATTNUM_COLUMN
    )
    non_bpm = [
        c for c in s1_after["structural_and_policies"]["columns"]
        if c["table_name"] != DECLARED_003_BPM_ATTNUM_TABLE
    ]
    dp_col["attnum"] = after_att
    dp_col["ordinal_position"] = after_ord
    s1_after["structural_and_policies"]["columns"] = other_bpm + [dp_col] + non_bpm

    report = compare_s1_snapshots(
        s1_before, s1_after, allow_003_delivery_partner_attnum_shift=True
    )
    assert report["physical_column_order"]["exact_match"] is False
    assert report["physical_column_order"]["declared_attnum_exceptions"] == []
    assert DECLARED_003_BPM_ATTNUM_TABLE in report["physical_column_order"]["undeclared_diffs"]
    assert report["full_structural_and_physical_match"] is False
    assert report["passes_s1_contract"] is False
    assert report["verdict_label"] == "FAILED_UNDECLARED_DRIFT"


@pytest.mark.structural
def test_f10_s1_compare_fails_closed_on_any_undeclared_column_shift():
    """Even with allow_003_delivery_partner_attnum_shift=True, shifting any other table or column MUST FAIL."""
    s1_before = _make_minimal_s1_snapshot()
    s1_after = copy.deepcopy(s1_before)

    # Swap tenants columns (undeclared shift!)
    cols = s1_after["structural_and_policies"]["columns"]
    t_cols = [c for c in cols if c["table_name"] == "tenants"]
    other_cols = [c for c in cols if c["table_name"] != "tenants"]
    t_cols.reverse()
    for idx, c in enumerate(t_cols, start=1):
        c["ordinal_position"] = idx
        c["attnum"] = idx + 10
    s1_after["structural_and_policies"]["columns"] = other_cols + t_cols

    report = compare_s1_snapshots(
        s1_before, s1_after, allow_003_delivery_partner_attnum_shift=True
    )
    assert report["logical_structural_and_policies"]["exact_match"] is True
    assert report["physical_column_order"]["exact_match"] is False
    assert "tenants" in report["physical_column_order"]["undeclared_diffs"]
    assert report["full_structural_and_physical_match"] is False
    assert report["passes_s1_contract"] is False
    assert report["verdict_label"] == "FAILED_UNDECLARED_DRIFT"


@pytest.mark.structural
@pytest.mark.parametrize(
    "before_rev,after_rev",
    [
        ("314d8a6057e6", "7a8b9c0d1e02"),
        ("7a8b9c0d1e02", "314d8a6057e6"),
        ("7a8b9c0d1e02", "7a8b9c0d1e02"),
        ("8b9c0d1e2f03", "8b9c0d1e2f03"),
        (None, "314d8a6057e6"),
        ("314d8a6057e6", None),
    ],
)
def test_f10_s1_compare_rejects_alembic_version_mismatch_or_non_s1_revision(
    before_rev: str | None, after_rev: str | None
):
    """F-10 Alembic Revision Validation: both S1 snapshots MUST equal `314d8a6057e6`."""
    s1_before = _make_minimal_s1_snapshot()
    s1_after = copy.deepcopy(s1_before)
    s1_before["alembic_version"] = before_rev
    s1_after["alembic_version"] = after_rev

    report = compare_s1_snapshots(
        s1_before, s1_after, allow_003_delivery_partner_attnum_shift=False
    )
    assert report["alembic_revision"]["exact_match"] is False
    assert len(report["alembic_revision"]["diffs"]) >= 1
    assert report["full_structural_and_physical_match"] is False
    assert report["passes_s1_contract"] is False
    assert report["verdict_label"] == "FAILED_UNDECLARED_DRIFT"


@pytest.mark.structural
def test_f12_compare_s1_snapshots_signature_forbids_expected_revision_override():
    """
    F-12: `compare_s1_snapshots()` MUST NOT expose `expected_s1_revision` (or `*args`/`**kwargs`)
    and MUST enforce `EXPECTED_S1_ALEMBIC_REVISION == '314d8a6057e6'` exclusively.
    """
    assert EXPECTED_S1_ALEMBIC_REVISION == "314d8a6057e6"
    sig = inspect.signature(compare_s1_snapshots)
    params = sig.parameters
    assert "expected_s1_revision" not in params
    assert set(params.keys()) == {
        "s1_before",
        "s1_after",
        "allow_003_delivery_partner_attnum_shift",
    }
    for param in params.values():
        assert param.kind not in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        )


@pytest.mark.structural
@pytest.mark.parametrize("non_s1_rev", ["7a8b9c0d1e02", "8b9c0d1e2f03"])
def test_f12_compare_s1_snapshots_rejects_002_and_003_even_if_caller_attempts_override(
    non_s1_rev: str,
):
    """
    F-12 Negative Test:
    1. Attempting to pass `expected_s1_revision=<002 or 003>` as a keyword OR extra positional
       argument MUST raise `TypeError` (override impossible at interface level).
    2. Comparing snapshots at `7a8b9c0d1e02` (002) or `8b9c0d1e2f03` (003) directly MUST fail
       `alembic_revision.exact_match`, `passes_s1_contract`, and `full_structural_and_physical_match`.
    """
    snap = _make_minimal_s1_snapshot()
    snap["alembic_version"] = non_s1_rev
    snap_copy = copy.deepcopy(snap)

    # Keyword override attempt MUST raise TypeError
    with pytest.raises(TypeError, match="expected_s1_revision"):
        compare_s1_snapshots(snap, snap_copy, expected_s1_revision=non_s1_rev)  # type: ignore[call-arg]

    # Extra positional argument override attempt MUST also raise TypeError
    with pytest.raises(TypeError):
        compare_s1_snapshots(snap, snap_copy, False, non_s1_rev)  # type: ignore[misc]

    # Direct comparison of 002 or 003 snapshots MUST fail closed against hardcoded S1 = 314d8a6057e6
    report = compare_s1_snapshots(snap, snap_copy)
    assert report["alembic_revision"]["expected_s1_revision"] == "314d8a6057e6"
    assert report["alembic_revision"]["before"] == non_s1_rev
    assert report["alembic_revision"]["after"] == non_s1_rev
    assert report["alembic_revision"]["exact_match"] is False
    assert "before_not_expected_s1" in report["alembic_revision"]["diffs"]
    assert "after_not_expected_s1" in report["alembic_revision"]["diffs"]
    assert report["full_structural_and_physical_match"] is False
    assert report["passes_s1_contract"] is False
    assert report["verdict_label"] == "FAILED_UNDECLARED_DRIFT"


# =============================================================================
# F-11 Tests: ACL & Function Hardening Layer Strict Comparison
# =============================================================================


@pytest.mark.structural
def test_f11_s1_compare_accepts_only_declared_retained_acl_and_search_path_hardenings():
    """
    F-11 Positive Test:
    Accepts ONLY the two approved security retainments from Plan v1.4 §4.4 ب:
    1. `prevent_audit_log_mutation()` hardened (`search_path=pg_catalog, public, pg_temp`,
       `has_public_execute=False`, empty `non_owner_acl`).
    2. Global function `pg_default_acl` revocations for `ordura_migrator`,
       `ordura_definer_order_core`, and `ordura_definer_releaser`.
    """
    s1_before = _make_minimal_s1_snapshot()
    s1_after = copy.deepcopy(s1_before)
    _apply_declared_retained_acl_hardenings(s1_after)

    report = compare_s1_snapshots(
        s1_before, s1_after, allow_003_delivery_partner_attnum_shift=False
    )
    acl_layer = report["retained_acl_and_function_hardening_layer"]
    assert acl_layer["exact_match"] is False
    assert acl_layer["undeclared_acl_diffs"] == {}
    assert len(acl_layer["declared_retained_changes"]) == 4

    change_ids = {c["change_id"] for c in acl_layer["declared_retained_changes"]}
    assert "F-11-PREVENT-AUDIT-LOG-MUTATION-HARDENING" in change_ids
    assert "F-11-RETAINED-PG-DEFAULT-ACL-REVOCATION" in change_ids

    assert report["alembic_revision"]["exact_match"] is True
    assert report["ownership"]["exact_match"] is True
    assert report["logical_structural_and_policies"]["exact_match"] is True
    assert report["physical_column_order"]["exact_match"] is True
    assert report["full_structural_and_physical_match"] is True
    assert report["passes_s1_contract"] is True
    assert report["verdict_label"] == "EXACT_LOGICAL_AND_PHYSICAL_MATCH_WITH_DECLARED_ACL_RETAINMENTS"


@pytest.mark.structural
def test_f11_s1_compare_rejects_public_execute_added_to_unauthorized_function():
    """F-11 Negative Test: adding PUBLIC EXECUTE to any function (other or audit fn) MUST FAIL."""
    # Case A: another function gains PUBLIC EXECUTE
    s1_before = _make_minimal_s1_snapshot()
    s1_before["acl_and_function_hardening_layer"]["func_acl_and_config"].append(
        {
            "regprocedure": "helper_check_fn()",
            "proconfig": ["search_path=pg_catalog, public, pg_temp"],
            "has_public_execute": False,
            "non_owner_acl": [],
        }
    )
    s1_after = copy.deepcopy(s1_before)
    s1_after["acl_and_function_hardening_layer"]["func_acl_and_config"][1]["has_public_execute"] = True
    s1_after["acl_and_function_hardening_layer"]["func_acl_and_config"][1]["non_owner_acl"] = [
        {"grantee": "PUBLIC", "privilege_type": "EXECUTE", "is_grantable": False}
    ]

    report_other = compare_s1_snapshots(s1_before, s1_after)
    acl_other = report_other["retained_acl_and_function_hardening_layer"]
    assert acl_other["exact_match"] is False
    assert "func_acl_and_config" in acl_other["undeclared_acl_diffs"]
    assert "helper_check_fn()" in acl_other["undeclared_acl_diffs"]["func_acl_and_config"]
    assert report_other["passes_s1_contract"] is False
    assert report_other["full_structural_and_physical_match"] is False
    assert report_other["verdict_label"] == "FAILED_UNDECLARED_DRIFT"

    # Case B: prevent_audit_log_mutation() regresses from hardened back to PUBLIC EXECUTE=True
    s1_hardened = _make_minimal_s1_snapshot()
    _apply_declared_retained_acl_hardenings(s1_hardened)
    s1_regressed = copy.deepcopy(s1_hardened)
    s1_regressed["acl_and_function_hardening_layer"]["func_acl_and_config"][0]["has_public_execute"] = True

    report_reg = compare_s1_snapshots(s1_hardened, s1_regressed)
    assert report_reg["passes_s1_contract"] is False
    assert "prevent_audit_log_mutation()" in (
        report_reg["retained_acl_and_function_hardening_layer"]["undeclared_acl_diffs"]["func_acl_and_config"]
    )

    # Case C: prevent_audit_log_mutation() gets non-owner EXECUTE grant (e.g. ordura_app) even with has_public_execute=False
    s1_app_exec = copy.deepcopy(s1_hardened)
    s1_app_exec["acl_and_function_hardening_layer"]["func_acl_and_config"][0]["non_owner_acl"] = [
        {"grantee": "ordura_app", "privilege_type": "EXECUTE", "is_grantable": False}
    ]
    report_app_exec = compare_s1_snapshots(s1_hardened, s1_app_exec)
    assert report_app_exec["passes_s1_contract"] is False
    assert "prevent_audit_log_mutation()" in (
        report_app_exec["retained_acl_and_function_hardening_layer"]["undeclared_acl_diffs"]["func_acl_and_config"]
    )


@pytest.mark.structural
def test_f11_s1_compare_rejects_search_path_change_on_other_function_or_unapproved_value():
    """F-11 Negative Test: changing search_path on another function or to an unapproved value MUST FAIL."""
    # Case A: another function's search_path changes
    s1_before = _make_minimal_s1_snapshot()
    s1_before["acl_and_function_hardening_layer"]["func_acl_and_config"].append(
        {
            "regprocedure": "other_trigger_fn()",
            "proconfig": ["search_path=pg_catalog, public, pg_temp"],
            "has_public_execute": False,
            "non_owner_acl": [],
        }
    )
    s1_after = copy.deepcopy(s1_before)
    s1_after["acl_and_function_hardening_layer"]["func_acl_and_config"][1]["proconfig"] = [
        "search_path=public"
    ]

    report_other = compare_s1_snapshots(s1_before, s1_after)
    assert report_other["passes_s1_contract"] is False
    assert "other_trigger_fn()" in (
        report_other["retained_acl_and_function_hardening_layer"]["undeclared_acl_diffs"]["func_acl_and_config"]
    )

    # Case B: prevent_audit_log_mutation() gets an unapproved search_path (missing pg_catalog / pg_temp)
    s1_base = _make_minimal_s1_snapshot()
    s1_bad_sp = copy.deepcopy(s1_base)
    s1_bad_sp["acl_and_function_hardening_layer"]["func_acl_and_config"][0]["proconfig"] = [
        "search_path=public"
    ]
    s1_bad_sp["acl_and_function_hardening_layer"]["func_acl_and_config"][0]["has_public_execute"] = False
    s1_bad_sp["acl_and_function_hardening_layer"]["func_acl_and_config"][0]["non_owner_acl"] = []

    report_bad_sp = compare_s1_snapshots(s1_base, s1_bad_sp)
    assert report_bad_sp["passes_s1_contract"] is False
    assert "prevent_audit_log_mutation()" in (
        report_bad_sp["retained_acl_and_function_hardening_layer"]["undeclared_acl_diffs"]["func_acl_and_config"]
    )


@pytest.mark.structural
@pytest.mark.parametrize(
    "bad_entry",
    [
        # Unapproved role (ordura_app)
        {
            "defrole": "ordura_app",
            "schema_name": "<GLOBAL>",
            "objtype": "f",
            "acl_text": "{ordura_app=X/ordura_app}",
        },
        # Approved role, but unsafe acl_text granting PUBLIC execute (=X/ordura_migrator)
        {
            "defrole": "ordura_migrator",
            "schema_name": "<GLOBAL>",
            "objtype": "f",
            "acl_text": "{ordura_migrator=X/ordura_migrator,=X/ordura_migrator}",
        },
        # Approved role, but unapproved table grant in schema public to ordura_app
        {
            "defrole": "ordura_migrator",
            "schema_name": "public",
            "objtype": "r",
            "acl_text": "{ordura_app=arwd/ordura_migrator}",
        },
    ],
)
def test_f11_s1_compare_rejects_unauthorized_pg_default_acl_changes(bad_entry: dict[str, Any]):
    """F-11 Negative Test: any pg_default_acl change outside the exact approved exceptions MUST FAIL."""
    s1_before = _make_minimal_s1_snapshot()
    s1_after = copy.deepcopy(s1_before)
    _apply_declared_retained_acl_hardenings(s1_after)

    # Replace or append the unauthorized pg_default_acl entry
    existing = s1_after["acl_and_function_hardening_layer"]["pg_default_acl"]
    replaced = False
    for idx, row in enumerate(existing):
        if (row["defrole"], row["schema_name"], row["objtype"]) == (
            bad_entry["defrole"],
            bad_entry["schema_name"],
            bad_entry["objtype"],
        ):
            existing[idx] = bad_entry
            replaced = True
            break
    if not replaced:
        existing.append(bad_entry)

    report = compare_s1_snapshots(s1_before, s1_after)
    acl_layer = report["retained_acl_and_function_hardening_layer"]
    assert acl_layer["exact_match"] is False
    assert "pg_default_acl" in acl_layer["undeclared_acl_diffs"]
    assert report["passes_s1_contract"] is False
    assert report["full_structural_and_physical_match"] is False
    assert report["verdict_label"] == "FAILED_UNDECLARED_DRIFT"


@pytest.mark.structural
def test_f11_s1_compare_rejects_removal_of_existing_pg_default_acl_entry():
    """F-11 Negative Test: removing a pre-existing pg_default_acl entry (e.g. postgres) MUST FAIL."""
    s1_before = _make_minimal_s1_snapshot()
    s1_after = copy.deepcopy(s1_before)
    s1_after["acl_and_function_hardening_layer"]["pg_default_acl"] = []

    report = compare_s1_snapshots(s1_before, s1_after)
    assert report["passes_s1_contract"] is False
    assert "pg_default_acl" in (
        report["retained_acl_and_function_hardening_layer"]["undeclared_acl_diffs"]
    )


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_f10_live_capture_s1_catalog_snapshot_includes_attnum_and_ordinal_position():
    """
    LIVE read-only F-10 & F-11 verification against isolated PG 18.4 (port 15432, Revision 002 or 003):
    - Proves `capture_s1_catalog_snapshot` retrieves live `pg_attribute.attnum`,
      `information_schema.columns.ordinal_position`, and full function `non_owner_acl`.
    - Proves F-10/F-12 Alembic Revision Validation REJECTS a live Revision `002` (`7a8b9c0d1e02`)
      or `003` (`8b9c0d1e2f03`) snapshot when passed to `compare_s1_snapshots(...)`!
    """
    mig_dsn = _require_isolated_dsn("ALEMBIC_DATABASE_URL", {"ordura_migrator"})
    snap = await capture_s1_catalog_snapshot(
        mig_dsn,
        expected_port=get_expected_isolated_port(),
        expected_user="ordura_migrator",
    )
    assert snap["alembic_version"] in ALLOWED_LIVE_REVS
    bpm_cols = [
        c
        for c in snap["structural_and_policies"]["columns"]
        if c["table_name"] == "branch_partner_mappings"
    ]
    assert len(bpm_cols) >= 8
    assert all(isinstance(c["attnum"], int) and isinstance(c["ordinal_position"], int) for c in bpm_cols)
    if snap["alembic_version"] == EXPECTED_REV_002:
        dp_col = next(c for c in bpm_cols if c["column_name"] == "delivery_partner_id")
        assert dp_col["attnum"] == 4 and dp_col["ordinal_position"] == 4
    else:
        assert not any(c["column_name"] == "delivery_partner_id" for c in bpm_cols)
        int_col = next(c for c in bpm_cols if c["column_name"] == "integration_id")
        assert int_col["attnum"] >= 1 and int_col["ordinal_position"] >= 1

    # Live snapshot includes non_owner_acl on prevent_audit_log_mutation()
    fn_rows = snap["acl_and_function_hardening_layer"]["func_acl_and_config"]
    audit_fn = next(f for f in fn_rows if f["regprocedure"] == "prevent_audit_log_mutation()")
    assert audit_fn["has_public_execute"] is False
    assert audit_fn["proconfig"] == ["search_path=pg_catalog, public, pg_temp"]
    assert audit_fn["non_owner_acl"] == []

    # F-10/F-12 Revision Validation MUST reject a live 002 or 003 snapshot as an S1 comparison!
    non_s1_report = compare_s1_snapshots(
        snap, snap, allow_003_delivery_partner_attnum_shift=False
    )
    assert non_s1_report["alembic_revision"]["exact_match"] is False
    assert non_s1_report["alembic_revision"]["expected_s1_revision"] == EXPECTED_S1_ALEMBIC_REVISION
    assert non_s1_report["passes_s1_contract"] is False
    assert non_s1_report["full_structural_and_physical_match"] is False


