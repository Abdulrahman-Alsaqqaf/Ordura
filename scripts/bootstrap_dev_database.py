"""
ORDURA Clean Multi-Stage Local Development Bootstrap CLI (`DEF-07` — `ordura_dev @ 127.0.0.1:5432`).

Solves the circular dependency between `alembic/env.py` (`F-08`), frozen `Migration 001`
(`CREATE ROLE ordura_app` + `GRANT ordura_app TO CURRENT_USER`), frozen `Migration 002`
(strict 7-role pre-flight membership guard), and `Migration 006` (`ordura_definer_auth`
8th role guard) — WITHOUT modifying `alembic/env.py`, `tests/db_guard.py`, or `Migrations 001–006`.

Exact 5-Stage Sequence (Empty `ordura_dev` -> `REV_006 = b2c3d4e5f606` + 8 Roles):
- Stage A (Pre-Migration 001 Admin Bootstrap):
  * Verifies `ENVIRONMENT=development` and `ordura_dev @ 127.0.0.1:5432` via `scripts/dev_db_guard.py`.
  * Creates `ordura_dev` ONLY if missing (NEVER drops/resets/truncates a non-empty database).
  * Creates/hardens `ordura_migrator` & `ordura_app` with env-supplied passwords, transfers
    `SCHEMA public` ownership to `ordura_migrator`, and grants temporary `ADMIN TRUE`
    (`INHERIT FALSE, SET FALSE`) on `ordura_app` to `ordura_migrator` strictly so frozen
    `Migration 001` line 203 (`GRANT ordura_app TO CURRENT_USER`) succeeds under `NOCREATEROLE`.
- Stage B (Initial Migration 001 — `ordura_migrator` via Alembic):
  * Executes `alembic upgrade 314d8a6057e6` strictly via `ALEMBIC_DATABASE_URL` (`ordura_migrator`)
    and `ENVIRONMENT=development`, passing `verify_alembic_migrator_role()` unmodified.
- Stage C (Post-001 / Pre-002 Runtime & Core Definer Roles Hardening — Admin):
  * Immediately revokes `ordura_app` membership from `ordura_migrator` (and `postgres` if present).
  * Creates/hardens the 3 workers (`ordura_worker_{queue,parse,apply}`) + `ordura_definer_order_core`
    + `ordura_definer_releaser` (`NOLOGIN`, zero password).
  * Ensures ONLY the 2 memberships permitted by frozen `Migration 002`'s guard exist on
    `ordura_migrator` (`ordura_definer_order_core`, `ordura_definer_releaser` with
    `INHERIT FALSE, SET TRUE, ADMIN FALSE`; defers `ordura_definer_auth` membership until Stage E).
  * Transfers any remaining Phase 1 object ownership to `ordura_migrator`, locks down
    `SCHEMA public` (`USAGE` only for non-owners), `alembic_version` (`NONE`), and ensures
    `ordura_migrator` retains ZERO `CREATE ON DATABASE`.
- Stage D (Migrations 002–005 — `ordura_migrator` via Alembic):
  * Executes `alembic upgrade a1b2c3d4e505` strictly via `ALEMBIC_DATABASE_URL` (`ordura_migrator`).
- Stage E (8th Role `ordura_definer_auth` + Migration 006 + Verification):
  * Admin creates/hardens `ordura_definer_auth` (`NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOBYPASSRLS NOINHERIT NOREPLICATION PASSWORD NULL`), grants `USAGE ON SCHEMA public` (NO `CREATE`),
    and grants its sole membership `GRANT ordura_definer_auth TO ordura_migrator WITH INHERIT FALSE,
    SET TRUE, ADMIN FALSE`.
  * Executes `alembic upgrade b2c3d4e5f606`, `alembic current`, and `alembic check` strictly as
    `ordura_migrator` (`ENVIRONMENT=development`), verifying `b2c3d4e5f606` and zero ORM/DB drift.

Strict Safety Guardrails:
- NEVER touches `tests/db_guard.py`, `ordura_test`, port `15432`, or `15432` DPAPI secrets.
- NEVER writes `.env` or prints passwords/DSNs.
- Fails closed if `ordura_dev` already contains non-empty application data.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Mapping, Optional, Sequence
from urllib.parse import quote_plus, unquote, urlparse, urlunparse

import asyncpg

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.dev_db_guard import (
    DEV_REQUIRED_DATABASE,
    DEV_REQUIRED_ENVIRONMENT,
    DEV_REQUIRED_PORT,
    assert_development_environment,
    assert_safe_dev_db_url,
    assert_safe_live_dev_db,
    redact_dsn_text,
)

REV_001: str = "314d8a6057e6"
REV_005: str = "a1b2c3d4e505"
REV_006: str = "b2c3d4e5f606"

KNOWN_REVISIONS_ORDER: tuple[str, ...] = (
    "314d8a6057e6",  # 001
    "7a8b9c0d1e02",  # 002
    "8b9c0d1e2f03",  # 003
    "9c0d1e2f3a04",  # 004
    "a1b2c3d4e505",  # 005
    "b2c3d4e5f606",  # 006
)

DEV_ADMIN_URL_ENV: str = "ORDURA_DEV_ADMIN_URL"
MIN_ROLE_PASSWORD_LEN: int = 12

LOGIN_ROLE_ENV_MAP: dict[str, str] = {
    "ordura_migrator": "ORDURA_MIGRATOR_PASSWORD",
    "ordura_app": "ORDURA_APP_PASSWORD",
    "ordura_worker_queue": "ORDURA_WORKER_QUEUE_PASSWORD",
    "ordura_worker_parse": "ORDURA_WORKER_PARSE_PASSWORD",
    "ordura_worker_apply": "ORDURA_WORKER_APPLY_PASSWORD",
}

CORE_DEFINER_ROLES: tuple[str, ...] = (
    "ordura_definer_order_core",
    "ordura_definer_releaser",
)
AUTH_DEFINER_ROLE: str = "ordura_definer_auth"
ALL_DEFINER_ROLES: tuple[str, ...] = (*CORE_DEFINER_ROLES, AUTH_DEFINER_ROLE)
ALL_EIGHT_ROLES: tuple[str, ...] = (
    "ordura_migrator",
    "ordura_app",
    "ordura_worker_queue",
    "ordura_worker_parse",
    "ordura_worker_apply",
    "ordura_definer_order_core",
    "ordura_definer_releaser",
    "ordura_definer_auth",
)
NON_OWNER_SEVEN_ROLES: tuple[str, ...] = tuple(
    r for r in ALL_EIGHT_ROLES if r != "ordura_migrator"
)


@dataclass(frozen=True)
class DevBootstrapConfig:
    """Validated non-secret/in-memory configuration for multi-stage `ordura_dev` bootstrap."""

    admin_url: str
    admin_user: str
    maintenance_url: str
    migrator_alembic_url: str
    role_passwords: Mapping[str, str]


def _quote_ident(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def _quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _replace_url_db_and_creds(
    base_url: str,
    *,
    database: Optional[str] = None,
    username: Optional[str] = None,
    password: Optional[str] = None,
) -> str:
    parsed = urlparse(base_url)
    target_user = username if username is not None else unquote(parsed.username or "")
    target_pw = password if password is not None else unquote(parsed.password or "")
    target_host = parsed.hostname or "127.0.0.1"
    target_port = parsed.port or DEV_REQUIRED_PORT
    target_db = database if database is not None else (parsed.path or "").lstrip("/")
    userinfo = f"{quote_plus(target_user)}:{quote_plus(target_pw)}" if target_pw else quote_plus(target_user)
    netloc = f"{userinfo}@{target_host}:{target_port}"
    return urlunparse(("postgresql", netloc, f"/{target_db}", "", "", ""))


def resolve_dev_bootstrap_config(
    *,
    env: Optional[Mapping[str, str]] = None,
    require_role_passwords: bool = True,
) -> DevBootstrapConfig:
    """
    Fail-closed resolver for `ordura_dev @ 127.0.0.1:5432` bootstrap inputs:
    - Enforces `ENVIRONMENT=development`.
    - Validates `ORDURA_DEV_ADMIN_URL` targeting loopback `5432/ordura_dev` (never `15432` / `ordura_test`).
    - Validates all 5 login role password env vars (`>= 12` chars) when `require_role_passwords=True`.
    - NEVER reads `15432` DPAPI store and NEVER echoes passwords.
    """
    source = env if env is not None else os.environ
    assert_development_environment(env=source)

    raw_admin = source.get(DEV_ADMIN_URL_ENV)
    # Reject runtime roles as bootstrap admin (must be local admin role such as `postgres`)
    parsed_preview = urlparse((raw_admin or "").strip())
    candidate_user = (parsed_preview.username or "").strip()
    if candidate_user in set(ALL_EIGHT_ROLES):
        raise RuntimeError(
            f"FAIL-CLOSED DEV BOOTSTRAP: '{DEV_ADMIN_URL_ENV}' must use a local PostgreSQL "
            f"admin role (e.g. 'postgres'), not runtime/migrator role {candidate_user!r}."
        )
    allowed_admin_roles = {candidate_user} if candidate_user else {"postgres"}
    validated_admin_url = assert_safe_dev_db_url(
        raw_admin,
        allowed_users=allowed_admin_roles,
        allow_maintenance_db=True,
        env=source,
    )
    # Normalize asyncpg prefix if supplied so raw asyncpg connects cleanly
    if validated_admin_url.startswith("postgresql+asyncpg://"):
        validated_admin_url = "postgresql://" + validated_admin_url[len("postgresql+asyncpg://") :]

    passwords: dict[str, str] = {}
    if require_role_passwords:
        missing_or_short: list[str] = []
        for role, env_var in LOGIN_ROLE_ENV_MAP.items():
            val = (source.get(env_var) or "").strip()
            if len(val) < MIN_ROLE_PASSWORD_LEN:
                missing_or_short.append(env_var)
            else:
                passwords[role] = val
        if missing_or_short:
            raise RuntimeError(
                "FAIL-CLOSED DEV BOOTSTRAP: Required role password environment variable(s) "
                f"missing or shorter than {MIN_ROLE_PASSWORD_LEN} chars: {missing_or_short}."
            )

    maintenance_url = _replace_url_db_and_creds(validated_admin_url, database="postgres")
    target_admin_url = _replace_url_db_and_creds(
        validated_admin_url, database=DEV_REQUIRED_DATABASE
    )
    migrator_url = _replace_url_db_and_creds(
        validated_admin_url,
        database=DEV_REQUIRED_DATABASE,
        username="ordura_migrator",
        password=passwords.get("ordura_migrator", ""),
    )
    return DevBootstrapConfig(
        admin_url=target_admin_url,
        admin_user=candidate_user,
        maintenance_url=maintenance_url,
        migrator_alembic_url=migrator_url,
        role_passwords=passwords,
    )


def build_bootstrap_plan() -> dict[str, Any]:
    """Returns the authoritative sanitized 5-stage bootstrap & 8-role plan (zero secrets)."""
    return {
        "target_environment": DEV_REQUIRED_ENVIRONMENT,
        "target_host": "127.0.0.1",
        "target_port": DEV_REQUIRED_PORT,
        "target_database": DEV_REQUIRED_DATABASE,
        "target_revision": REV_006,
        "roles_matrix": [
            {
                "role": r,
                "login": r in LOGIN_ROLE_ENV_MAP,
                "attributes": (
                    "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT NOREPLICATION"
                    if r in LOGIN_ROLE_ENV_MAP
                    else "NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT NOREPLICATION PASSWORD NULL"
                ),
            }
            for r in ALL_EIGHT_ROLES
        ],
        "approved_memberships": [
            {
                "role": definer,
                "member": "ordura_migrator",
                "inherit": False,
                "set": True,
                "admin": False,
            }
            for definer in ALL_DEFINER_ROLES
        ],
        "stages": [
            {
                "stage": "A",
                "actor": "local_admin",
                "summary": (
                    "Create ordura_dev if missing; verify empty/clean state; create/harden "
                    "ordura_migrator & ordura_app; transfer SCHEMA public owner to ordura_migrator; "
                    "grant temporary ADMIN-only ordura_app membership to ordura_migrator for frozen Migration 001."
                ),
            },
            {
                "stage": "B",
                "actor": "ordura_migrator (Alembic)",
                "summary": f"Run `alembic upgrade {REV_001}` under ENVIRONMENT=development + ALEMBIC_DATABASE_URL.",
            },
            {
                "stage": "C",
                "actor": "local_admin",
                "summary": (
                    "Immediately revoke temporary ordura_app membership from ordura_migrator; "
                    "create/harden 3 worker roles + ordura_definer_order_core + ordura_definer_releaser; "
                    "grant SET-only core definer memberships (matching frozen Migration 002 guard); "
                    "lock SCHEMA public & alembic_version and ensure zero CREATE ON DATABASE."
                ),
            },
            {
                "stage": "D",
                "actor": "ordura_migrator (Alembic)",
                "summary": f"Run `alembic upgrade {REV_005}` (Migrations 002-005) strictly as ordura_migrator.",
            },
            {
                "stage": "E",
                "actor": "local_admin + ordura_migrator (Alembic)",
                "summary": (
                    f"Create/harden 8th role {AUTH_DEFINER_ROLE} (NOLOGIN, PASSWORD NULL, USAGE on public only) "
                    "with sole SET-only membership to ordura_migrator; run "
                    f"`alembic upgrade {REV_006}`, `alembic current`, and `alembic check`."
                ),
            },
        ],
    }


def _find_alembic_executable() -> list[str]:
    venv_alembic = Path(sys.executable).parent / "Scripts" / "alembic.exe"
    if venv_alembic.exists():
        return [str(venv_alembic)]
    sibling_alembic = Path(sys.executable).parent / "alembic"
    if sibling_alembic.exists():
        return [str(sibling_alembic)]
    return [sys.executable, "-m", "alembic"]


def _run_alembic_as_migrator(
    alembic_args: Sequence[str],
    *,
    migrator_alembic_url: str,
) -> tuple[int, str, str]:
    """
    Executes Alembic strictly as `ordura_migrator` under `ENVIRONMENT=development`.
    Explicitly strips admin/app/default DB env vars so Alembic cannot accidentally connect
    as any role other than `ordura_migrator`.
    """
    env = os.environ.copy()
    for strip_key in (
        "DATABASE_URL",
        "APP_DATABASE_URL",
        "ORDURA_DEV_ADMIN_URL",
        "ORDURA_BOOTSTRAP_ADMIN_URL",
        "ORDURA_TEST_DATABASE_URL",
        "ORDURA_POC_DATABASE_URL",
        "PGPASSWORD",
    ):
        env.pop(strip_key, None)

    env["ENVIRONMENT"] = DEV_REQUIRED_ENVIRONMENT
    env["ALEMBIC_DATABASE_URL"] = migrator_alembic_url

    cmd = [*_find_alembic_executable(), *alembic_args]
    proc = subprocess.run(
        cmd,
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return (
        proc.returncode,
        redact_dsn_text(proc.stdout),
        redact_dsn_text(proc.stderr),
    )


async def _ensure_login_role(conn: asyncpg.Connection, role: str, password: str) -> None:
    exists = await conn.fetchval("SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = $1", role)
    ident = _quote_ident(role)
    pw_lit = _quote_literal(password)
    if exists is None:
        await conn.execute(
            f"CREATE ROLE {ident} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
            f"NOBYPASSRLS NOINHERIT NOREPLICATION PASSWORD {pw_lit}"
        )
    else:
        await conn.execute(
            f"ALTER ROLE {ident} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
            f"NOBYPASSRLS NOINHERIT NOREPLICATION PASSWORD {pw_lit}"
        )


async def _ensure_nologin_definer_role(conn: asyncpg.Connection, role: str) -> None:
    exists = await conn.fetchval("SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = $1", role)
    ident = _quote_ident(role)
    if exists is None:
        await conn.execute(
            f"CREATE ROLE {ident} WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
            f"NOBYPASSRLS NOINHERIT NOREPLICATION PASSWORD NULL"
        )
    else:
        await conn.execute(
            f"ALTER ROLE {ident} WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
            f"NOBYPASSRLS NOINHERIT NOREPLICATION PASSWORD NULL"
        )


async def inspect_dev_database(
    cfg: DevBootstrapConfig,
) -> dict[str, Any]:
    """
    Strictly READ-ONLY preflight inspection of `ordura_dev @ 127.0.0.1:5432` (§10).
    NEVER creates, drops, or modifies any database, role, table, or row.
    """
    maint_conn = await asyncpg.connect(cfg.maintenance_url)
    try:
        maint_id = await assert_safe_live_dev_db(
            maint_conn,
            allowed_users={cfg.admin_user},
            allow_maintenance_db=True,
        )
        db_exists = bool(
            await maint_conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_database WHERE datname = $1)",
                DEV_REQUIRED_DATABASE,
            )
        )
        existing_roles = [
            dict(r)
            for r in await maint_conn.fetch(
                """
                SELECT rolname, rolcanlogin, rolsuper, rolcreatedb, rolcreaterole,
                       rolbypassrls, rolinherit, rolreplication
                FROM pg_catalog.pg_roles
                WHERE rolname = ANY($1::text[])
                ORDER BY rolname
                """,
                list(ALL_EIGHT_ROLES),
            )
        ]
    finally:
        await maint_conn.close()

    result: dict[str, Any] = {
        "status": "INSPECTED_READ_ONLY",
        "host": maint_id.server_addr,
        "port": maint_id.server_port,
        "server_version": maint_id.server_version,
        "admin_role": maint_id.current_user,
        "database_name": DEV_REQUIRED_DATABASE,
        "database_exists": db_exists,
        "existing_ordura_roles": existing_roles,
        "alembic_version": None,
        "public_tables": [],
        "table_row_counts": {},
        "is_empty_for_fresh_bootstrap": not db_exists,
    }

    if not db_exists:
        return result

    dev_conn = await asyncpg.connect(cfg.admin_url)
    try:
        await assert_safe_live_dev_db(
            dev_conn,
            allowed_users={cfg.admin_user},
            allow_maintenance_db=False,
        )
        tables = [
            str(r["tablename"])
            for r in await dev_conn.fetch(
                "SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname = 'public' ORDER BY tablename"
            )
        ]
        counts: dict[str, int] = {}
        for tbl in tables:
            counts[tbl] = int(await dev_conn.fetchval(f'SELECT COUNT(*) FROM public.{_quote_ident(tbl)}'))

        alembic_ver: Optional[str] = None
        if "alembic_version" in tables:
            alembic_ver = await dev_conn.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1")

        non_empty_domain = {k: v for k, v in counts.items() if k != "alembic_version" and v > 0}
        result["public_tables"] = tables
        result["table_row_counts"] = counts
        result["alembic_version"] = alembic_ver
        result["non_empty_domain_tables"] = non_empty_domain
        result["is_empty_for_fresh_bootstrap"] = len(tables) == 0
    finally:
        await dev_conn.close()

    return result


async def _verify_final_eight_roles_and_memberships(conn: asyncpg.Connection) -> dict[str, Any]:
    roles = await conn.fetch(
        """
        SELECT rolname, rolcanlogin, rolsuper, rolcreatedb, rolcreaterole,
               rolbypassrls, rolinherit, rolreplication,
               (rolpassword IS NULL) AS password_is_null
        FROM pg_catalog.pg_authid
        WHERE rolname = ANY($1::text[])
        ORDER BY rolname
        """,
        list(ALL_EIGHT_ROLES),
    )
    if len(roles) != 8:
        raise RuntimeError(f"Expected 8 ORDURA roles, found {len(roles)}.")
    for r in roles:
        is_definer = r["rolname"] in ALL_DEFINER_ROLES
        if (
            r["rolsuper"]
            or r["rolcreatedb"]
            or r["rolcreaterole"]
            or r["rolbypassrls"]
            or r["rolinherit"]
            or r["rolreplication"]
            or (is_definer and (r["rolcanlogin"] or not r["password_is_null"]))
            or ((not is_definer) and not r["rolcanlogin"])
        ):
            raise RuntimeError(f"Role attribute verification failed for {r['rolname']!r}.")

    memberships = await conn.fetch(
        """
        SELECT r.rolname AS role_name, m.rolname AS member_name,
               am.inherit_option, am.set_option, am.admin_option
        FROM pg_catalog.pg_auth_members am
        JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
        JOIN pg_catalog.pg_roles m ON m.oid = am.member
        WHERE r.rolname = ANY($1::text[]) OR m.rolname = ANY($1::text[])
        ORDER BY r.rolname, m.rolname
        """,
        list(ALL_EIGHT_ROLES),
    )
    expected_memberships = {
        (definer, "ordura_migrator", False, True, False) for definer in ALL_DEFINER_ROLES
    }
    actual_memberships = {
        (
            str(m["role_name"]),
            str(m["member_name"]),
            bool(m["inherit_option"]),
            bool(m["set_option"]),
            bool(m["admin_option"]),
        )
        for m in memberships
    }
    if actual_memberships != expected_memberships:
        raise RuntimeError(
            f"Role membership mismatch: expected {sorted(expected_memberships)}, "
            f"got {sorted(actual_memberships)}."
        )

    for definer in ALL_DEFINER_ROLES:
        if await conn.fetchval(
            "SELECT pg_catalog.has_schema_privilege($1, 'public', 'CREATE')", definer
        ):
            raise RuntimeError(f"Definer role {definer!r} must NOT hold CREATE ON SCHEMA public.")

    if await conn.fetchval(
        "SELECT pg_catalog.has_database_privilege('ordura_migrator', current_database(), 'CREATE')"
    ):
        raise RuntimeError("ordura_migrator must NOT retain CREATE ON DATABASE.")

    return {
        "roles_verified": [dict(r) for r in roles],
        "memberships_verified": [dict(m) for m in memberships],
    }


async def run_dev_bootstrap(
    *,
    dry_run: bool = False,
    inspect_only: bool = False,
    env: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """
    Executes `--dry-run`, `--inspect-only`, or the full 5-stage idempotent `ordura_dev`
    bootstrap from an empty database to `REV_006 = b2c3d4e5f606`.
    """
    cfg = resolve_dev_bootstrap_config(
        env=env,
        require_role_passwords=not inspect_only,
    )
    if dry_run:
        return {
            "status": "DRY_RUN_VALID",
            **build_bootstrap_plan(),
        }

    inspection = await inspect_dev_database(cfg)
    if inspect_only:
        return inspection

    # Safety Guard (§7.5 & §10): NEVER drop, reset, or overwrite a non-empty ordura_dev!
    non_empty = inspection.get("non_empty_domain_tables") or {}
    if non_empty:
        raise RuntimeError(
            "FAIL-CLOSED DEV BOOTSTRAP: Refusing to bootstrap non-empty 'ordura_dev' database "
            f"(tables with existing rows: {non_empty}). NEVER dropping or resetting existing data."
        )
    if inspection["database_exists"] and inspection["public_tables"] and inspection["alembic_version"] is None:
        raise RuntimeError(
            "FAIL-CLOSED DEV BOOTSTRAP: 'ordura_dev' contains unexpected tables without "
            f"alembic_version ({inspection['public_tables']}). Refusing destructive modification."
        )

    current_rev: Optional[str] = inspection.get("alembic_version")
    if current_rev is not None and current_rev not in KNOWN_REVISIONS_ORDER:
        raise RuntimeError(
            f"FAIL-CLOSED DEV BOOTSTRAP: Unrecognized alembic_version {current_rev!r} in 'ordura_dev'."
        )

    # Create database ONLY if absent
    db_created = False
    if not inspection["database_exists"]:
        maint_conn = await asyncpg.connect(cfg.maintenance_url)
        try:
            await assert_safe_live_dev_db(
                maint_conn,
                allowed_users={cfg.admin_user},
                allow_maintenance_db=True,
            )
            await maint_conn.execute(f"CREATE DATABASE {_quote_ident(DEV_REQUIRED_DATABASE)}")
            db_created = True
        finally:
            await maint_conn.close()

    stages_executed: list[str] = []

    # -------------------------------------------------------------------------
    # STAGE A & B: Fresh empty DB -> ordura_migrator + ordura_app -> Migration 001
    # -------------------------------------------------------------------------
    if current_rev is None:
        dev_conn = await asyncpg.connect(cfg.admin_url)
        try:
            await assert_safe_live_dev_db(dev_conn, allowed_users={cfg.admin_user})
            async with dev_conn.transaction():
                await _ensure_login_role(dev_conn, "ordura_migrator", cfg.role_passwords["ordura_migrator"])
                await _ensure_login_role(dev_conn, "ordura_app", cfg.role_passwords["ordura_app"])
                await dev_conn.execute(
                    f"GRANT CREATE ON DATABASE {_quote_ident(DEV_REQUIRED_DATABASE)} TO ordura_migrator"
                )
                await dev_conn.execute("ALTER SCHEMA public OWNER TO ordura_migrator")
                await dev_conn.execute(
                    f"REVOKE CREATE ON DATABASE {_quote_ident(DEV_REQUIRED_DATABASE)} FROM ordura_migrator"
                )
                # Temporary ADMIN-only grant strictly so frozen Migration 001 line 203
                # (`GRANT ordura_app TO CURRENT_USER`) succeeds under NOCREATEROLE; revoked in Stage C.
                await dev_conn.execute(
                    "GRANT ordura_app TO ordura_migrator WITH INHERIT FALSE, SET FALSE, ADMIN TRUE"
                )
        finally:
            await dev_conn.close()
        stages_executed.append("STAGE_A_PRE_001_ROLES_AND_SCHEMA")

        rc_001, out_001, err_001 = _run_alembic_as_migrator(
            ["upgrade", REV_001],
            migrator_alembic_url=cfg.migrator_alembic_url,
        )
        if rc_001 != 0:
            raise RuntimeError(f"Stage B (`alembic upgrade {REV_001}`) failed: {out_001} {err_001}")
        current_rev = REV_001
        stages_executed.append("STAGE_B_MIGRATION_001")

    # -------------------------------------------------------------------------
    # STAGE C & D: Post-001 7-Role Hardening -> Migrations 002..005
    # -------------------------------------------------------------------------
    rev_idx = KNOWN_REVISIONS_ORDER.index(current_rev)
    if rev_idx < KNOWN_REVISIONS_ORDER.index(REV_005):
        dev_conn = await asyncpg.connect(cfg.admin_url)
        try:
            await assert_safe_live_dev_db(dev_conn, allowed_users={cfg.admin_user})
            async with dev_conn.transaction():
                for login_role, pw in cfg.role_passwords.items():
                    await _ensure_login_role(dev_conn, login_role, pw)
                for core_definer in CORE_DEFINER_ROLES:
                    await _ensure_nologin_definer_role(dev_conn, core_definer)

                # Revoke ALL unauthorized memberships involving any of the 8 roles across
                # ALL grantors (PostgreSQL 16/18 tracks grantor in pg_auth_members; frozen
                # Migration 001 L203 records grantor='ordura_migrator' on ordura_app).
                existing_memberships = await dev_conn.fetch(
                    """
                    SELECT r.rolname AS role_name,
                           m.rolname AS member_name,
                           g.rolname AS grantor_name
                    FROM pg_catalog.pg_auth_members am
                    JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
                    JOIN pg_catalog.pg_roles m ON m.oid = am.member
                    JOIN pg_catalog.pg_roles g ON g.oid = am.grantor
                    WHERE r.rolname = ANY($1::text[]) OR m.rolname = ANY($1::text[])
                    """,
                    list(ALL_EIGHT_ROLES),
                )
                for row in existing_memberships:
                    r_name = str(row["role_name"])
                    m_name = str(row["member_name"])
                    g_name = str(row["grantor_name"])
                    await dev_conn.execute(
                        f"REVOKE {_quote_ident(r_name)} FROM {_quote_ident(m_name)} "
                        f"GRANTED BY {_quote_ident(g_name)} CASCADE"
                    )

                for core_definer in CORE_DEFINER_ROLES:
                    await dev_conn.execute(
                        f"GRANT {core_definer} TO ordura_migrator WITH INHERIT FALSE, SET TRUE, ADMIN FALSE"
                    )

                await dev_conn.execute(
                    f"GRANT CREATE ON DATABASE {_quote_ident(DEV_REQUIRED_DATABASE)} TO ordura_migrator"
                )
                await dev_conn.execute("ALTER SCHEMA public OWNER TO ordura_migrator")
                await dev_conn.execute(
                    f"REVOKE CREATE ON DATABASE {_quote_ident(DEV_REQUIRED_DATABASE)} FROM ordura_migrator"
                )
                await dev_conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
                for role_name in (
                    "ordura_app",
                    "ordura_worker_queue",
                    "ordura_worker_parse",
                    "ordura_worker_apply",
                    *CORE_DEFINER_ROLES,
                ):
                    await dev_conn.execute(f"REVOKE ALL ON SCHEMA public FROM {role_name}")
                    await dev_conn.execute(f"GRANT USAGE ON SCHEMA public TO {role_name}")
                    await dev_conn.execute(f"REVOKE ALL ON TABLE public.alembic_version FROM {role_name}")
                await dev_conn.execute("REVOKE ALL ON TABLE public.alembic_version FROM PUBLIC")
        finally:
            await dev_conn.close()
        stages_executed.append("STAGE_C_SEVEN_ROLES_HARDENING")

        rc_005, out_005, err_005 = _run_alembic_as_migrator(
            ["upgrade", REV_005],
            migrator_alembic_url=cfg.migrator_alembic_url,
        )
        if rc_005 != 0:
            raise RuntimeError(f"Stage D (`alembic upgrade {REV_005}`) failed: {out_005} {err_005}")
        current_rev = REV_005
        stages_executed.append("STAGE_D_MIGRATIONS_002_TO_005")

    # -------------------------------------------------------------------------
    # STAGE E: Sync 8th Role `ordura_definer_auth` -> Migration 006 -> Check
    # -------------------------------------------------------------------------
    dev_conn = await asyncpg.connect(cfg.admin_url)
    try:
        await assert_safe_live_dev_db(dev_conn, allowed_users={cfg.admin_user})
        async with dev_conn.transaction():
            await _ensure_nologin_definer_role(dev_conn, AUTH_DEFINER_ROLE)
            await dev_conn.execute(
                f"GRANT {AUTH_DEFINER_ROLE} TO ordura_migrator WITH INHERIT FALSE, SET TRUE, ADMIN FALSE"
            )
            await dev_conn.execute(f"REVOKE ALL ON SCHEMA public FROM {AUTH_DEFINER_ROLE}")
            await dev_conn.execute(f"GRANT USAGE ON SCHEMA public TO {AUTH_DEFINER_ROLE}")
            await dev_conn.execute(
                f"REVOKE CREATE ON DATABASE {_quote_ident(DEV_REQUIRED_DATABASE)} FROM {AUTH_DEFINER_ROLE}"
            )
            await dev_conn.execute(
                f"REVOKE ALL ON TABLE public.alembic_version FROM {AUTH_DEFINER_ROLE}"
            )
    finally:
        await dev_conn.close()
    stages_executed.append("STAGE_E1_SYNC_ORDURA_DEFINER_AUTH")

    if current_rev != REV_006:
        rc_006, out_006, err_006 = _run_alembic_as_migrator(
            ["upgrade", REV_006],
            migrator_alembic_url=cfg.migrator_alembic_url,
        )
        if rc_006 != 0:
            raise RuntimeError(f"Stage E (`alembic upgrade {REV_006}`) failed: {out_006} {err_006}")
        stages_executed.append("STAGE_E2_MIGRATION_006")

    rc_cur, out_cur, err_cur = _run_alembic_as_migrator(
        ["current"],
        migrator_alembic_url=cfg.migrator_alembic_url,
    )
    rc_chk, out_chk, err_chk = _run_alembic_as_migrator(
        ["check"],
        migrator_alembic_url=cfg.migrator_alembic_url,
    )
    cur_combined = f"{out_cur}\n{err_cur}"
    chk_combined = f"{out_chk}\n{err_chk}"
    if rc_cur != 0 or REV_006 not in cur_combined:
        raise RuntimeError(f"Alembic current verification failed: {out_cur} {err_cur}")
    if rc_chk != 0 or "No new upgrade operations detected" not in chk_combined:
        raise RuntimeError(f"Alembic check verification failed: {out_chk} {err_chk}")

    dev_conn = await asyncpg.connect(cfg.admin_url)
    try:
        await assert_safe_live_dev_db(dev_conn, allowed_users={cfg.admin_user})
        role_verification = await _verify_final_eight_roles_and_memberships(dev_conn)
    finally:
        await dev_conn.close()

    return {
        "status": "BOOTSTRAPPED_DEV_DATABASE",
        "database": DEV_REQUIRED_DATABASE,
        "port": DEV_REQUIRED_PORT,
        "database_created": db_created,
        "stages_executed": stages_executed,
        "alembic_current": out_cur.strip(),
        "alembic_check": out_chk.strip(),
        **role_verification,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python scripts/bootstrap_dev_database.py",
        description=(
            "Multi-stage clean bootstrap for local development database ordura_dev @ 127.0.0.1:5432 "
            "from empty database to REV_006 (b2c3d4e5f606) with all 8 least-privilege roles."
        ),
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate ENVIRONMENT, dev admin URL, and role password env vars and print plan (0 DB connections).",
    )
    mode.add_argument(
        "--inspect-only",
        action="store_true",
        help="Read-only preflight inspection of ordura_dev @ 127.0.0.1:5432 (0 mutations).",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        report = asyncio.run(
            run_dev_bootstrap(dry_run=args.dry_run, inspect_only=args.inspect_only)
        )
        print(json.dumps(report, indent=2))
        return 0
    except Exception as exc:
        print(
            json.dumps(
                {"status": "ERROR", "detail": redact_dsn_text(f"{type(exc).__name__}: {exc}")},
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
