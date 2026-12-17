"""
ORDURA Phase 1 Bootstrap Prerequisite Script (Path A — SUPERUSER, Outside Alembic).

Executes ONLY against an isolated PostgreSQL 18.4 instance (`port != 5432`, default `15432`)
and the explicitly allowlisted `ordura_test` database protected by `tests.db_guard`.
NEVER connects to port 5432 or `ordura_dev`, and contains ZERO hardcoded passwords.

Implements `ERD v0.1.6-draft §9.1, §9.2 أولاً (Path A), §11.1` & `Plan v1.4 §5`:
1. Creates / hardens the 7 MVP PostgreSQL roles (`NOSUPERUSER NOCREATEDB NOCREATEROLE
   NOBYPASSRLS NOINHERIT`), setting login passwords strictly from environment variables.
2. Grants the ONLY approved administrative role membership:
   `GRANT ordura_definer_order_core, ordura_definer_releaser TO ordura_migrator
    WITH INHERIT FALSE, SET TRUE, ADMIN FALSE`.
3. Cleans up Migration 001 `postgres` default privileges and revokes `ordura_app FROM postgres`.
4. Transfers ownership of `SCHEMA public`, all 8 Phase 1 domain tables, any `public`
   sequences, `public.prevent_audit_log_mutation()`, and `public.alembic_version`
   to `ordura_migrator` via temporary `GRANT CREATE ON DATABASE` + immediate `REVOKE CREATE`.
5. Locks down `SCHEMA public` to `USAGE` only for the 6 non-owner roles and sets
   `alembic_version` to `GRANT = NONE` for `PUBLIC` and all non-migrator roles.
6. Verifies all post-bootstrap invariants and prints a JSON summary (zero secrets).

Required environment variables:
- `ORDURA_BOOTSTRAP_ADMIN_URL` (e.g. `postgresql://postgres:<pw>@127.0.0.1:15432/ordura_test`)
- `ORDURA_MIGRATOR_PASSWORD`
- `ORDURA_APP_PASSWORD`
- `ORDURA_WORKER_QUEUE_PASSWORD`
- `ORDURA_WORKER_PARSE_PASSWORD`
- `ORDURA_WORKER_APPLY_PASSWORD`
"""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from typing import Dict

import asyncpg

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tests.db_guard import (
    assert_safe_live_db,
    assert_safe_test_db_url,
    get_allowed_functional_session_users,
    get_expected_isolated_port,
)

LOGIN_ROLE_ENV_MAP: Dict[str, str] = {
    "ordura_migrator": "ORDURA_MIGRATOR_PASSWORD",
    "ordura_app": "ORDURA_APP_PASSWORD",
    "ordura_worker_queue": "ORDURA_WORKER_QUEUE_PASSWORD",
    "ordura_worker_parse": "ORDURA_WORKER_PARSE_PASSWORD",
    "ordura_worker_apply": "ORDURA_WORKER_APPLY_PASSWORD",
}

NOLOGIN_DEFINER_ROLES = (
    "ordura_definer_order_core",
    "ordura_definer_releaser",
    "ordura_definer_auth",
)

NON_OWNER_ROLES = (
    "ordura_app",
    "ordura_worker_queue",
    "ordura_worker_parse",
    "ordura_worker_apply",
    "ordura_definer_order_core",
    "ordura_definer_releaser",
    "ordura_definer_auth",
)

ALL_MVP_ROLES = ("ordura_migrator",) + NON_OWNER_ROLES

SYNC_DEFINER_ALLOWED_REVISIONS = frozenset(
    {
        "7a8b9c0d1e02",  # REV_002
        "8b9c0d1e2f03",  # REV_003
        "9c0d1e2f3a04",  # REV_004
        "a1b2c3d4e505",  # REV_005
        "b2c3d4e5f606",  # REV_006
    }
)

PHASE1_DOMAIN_TABLES = (
    "tenants",
    "branches",
    "users",
    "user_branch_assignments",
    "delivery_partners",
    "partner_api_credentials",
    "branch_partner_mappings",
    "security_audit_logs",
)


def _quote_ident(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def _require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(
            f"FAIL-CLOSED BOOTSTRAP: Required environment variable '{name}' is missing or empty. "
            "Hardcoded passwords are strictly forbidden."
        )
    return value


def _load_role_passwords() -> Dict[str, str]:
    return {role: _require_env(env_var) for role, env_var in LOGIN_ROLE_ENV_MAP.items()}


async def _ensure_role(
    conn: asyncpg.Connection,
    role_name: str,
    *,
    can_login: bool,
    password: str | None = None,
) -> None:
    ident = _quote_ident(role_name)
    exists = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = $1)",
        role_name,
    )
    login_clause = "LOGIN" if can_login else "NOLOGIN"
    attrs = (
        f"{login_clause} NOSUPERUSER NOCREATEDB NOCREATEROLE "
        "NOBYPASSRLS NOINHERIT NOREPLICATION"
    )

    if can_login:
        if not password:
            raise RuntimeError(f"Missing password for login role '{role_name}'.")
        quoted_pw = await conn.fetchval("SELECT pg_catalog.quote_literal($1)", password)
        if not exists:
            await conn.execute(f"CREATE ROLE {ident} WITH {attrs} PASSWORD {quoted_pw}")
        else:
            await conn.execute(f"ALTER ROLE {ident} WITH {attrs} PASSWORD {quoted_pw}")
    else:
        if not exists:
            await conn.execute(f"CREATE ROLE {ident} WITH {attrs}")
        else:
            await conn.execute(f"ALTER ROLE {ident} WITH {attrs} PASSWORD NULL")


async def run_bootstrap(admin_url: str | None = None) -> dict:
    """
    Executes the fail-closed Path A (SUPERUSER) bootstrap on the isolated `ordura_test` DB.
    Returns a structured verification dictionary containing ZERO secrets.
    """
    expected_port = get_expected_isolated_port()
    allowed_admin_users = get_allowed_functional_session_users()

    raw_url = (admin_url or _require_env("ORDURA_BOOTSTRAP_ADMIN_URL")).strip()
    dsn = raw_url.replace("postgresql+asyncpg://", "postgresql://", 1)

    target_db = assert_safe_test_db_url(
        dsn,
        scope="functional",
        expected_port=expected_port,
        allowed_users=allowed_admin_users,
    )
    passwords = _load_role_passwords()

    conn = await asyncpg.connect(dsn, timeout=10)
    try:
        identity = await assert_safe_live_db(
            conn,
            scope="functional",
            expected_port=expected_port,
            allowed_users=allowed_admin_users,
            allowed_current_users=allowed_admin_users,
        )

        is_super = await conn.fetchval(
            "SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = current_user"
        )
        if not is_super:
            raise RuntimeError(
                f"FAIL-CLOSED BOOTSTRAP: Path A requires a SUPERUSER account, "
                f"but '{identity.current_user}' is not a superuser."
            )

        # Verify Migration 001 baseline exists before transferring ownership
        alembic_rev = await conn.fetchval(
            "SELECT version_num FROM public.alembic_version LIMIT 1"
        )
        if alembic_rev != "314d8a6057e6":
            raise RuntimeError(
                f"FAIL-CLOSED BOOTSTRAP: Expected Migration 001 ('314d8a6057e6') before bootstrap, "
                f"found '{alembic_rev}'."
            )

        db_ident = _quote_ident(identity.database)
        admin_ident = _quote_ident(identity.current_user)

        # 1. Create / harden the 7 MVP roles
        for role_name, password in passwords.items():
            await _ensure_role(conn, role_name, can_login=True, password=password)
        for definer_role in NOLOGIN_DEFINER_ROLES:
            await _ensure_role(conn, definer_role, can_login=False)

        # 2. Database-level CONNECT / CREATE hygiene
        await conn.execute(f"REVOKE CREATE ON DATABASE {db_ident} FROM PUBLIC")
        for role_name in ALL_MVP_ROLES:
            r_ident = _quote_ident(role_name)
            await conn.execute(f"REVOKE CREATE ON DATABASE {db_ident} FROM {r_ident}")
        for login_role in LOGIN_ROLE_ENV_MAP:
            r_ident = _quote_ident(login_role)
            await conn.execute(f"GRANT CONNECT ON DATABASE {db_ident} TO {r_ident}")

        # 3. Clean any stray memberships involving our 7 roles, then grant ONLY the approved exception
        existing_memberships = await conn.fetch(
            """
            SELECT r.rolname AS role_name, m.rolname AS member_name
            FROM pg_catalog.pg_auth_members am
            JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
            JOIN pg_catalog.pg_roles m ON m.oid = am.member
            WHERE r.rolname = ANY($1::text[]) OR m.rolname = ANY($1::text[])
            """,
            list(ALL_MVP_ROLES),
        )
        for row in existing_memberships:
            r_name = row["role_name"]
            m_name = row["member_name"]
            await conn.execute(f"REVOKE {_quote_ident(r_name)} FROM {_quote_ident(m_name)}")

        await conn.execute(
            """
            GRANT ordura_definer_order_core, ordura_definer_releaser, ordura_definer_auth
            TO ordura_migrator WITH INHERIT FALSE, SET TRUE, ADMIN FALSE
            """
        )

        # 4. Clean Migration 001 default privileges created by postgres / current bootstrap admin
        for creator_role in {identity.current_user, "postgres"}:
            exists_creator = await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = $1)",
                creator_role,
            )
            if not exists_creator:
                continue
            c_ident = _quote_ident(creator_role)
            await conn.execute(
                f"ALTER DEFAULT PRIVILEGES FOR ROLE {c_ident} IN SCHEMA public "
                "REVOKE ALL ON TABLES FROM ordura_app, PUBLIC"
            )
            await conn.execute(
                f"ALTER DEFAULT PRIVILEGES FOR ROLE {c_ident} IN SCHEMA public "
                "REVOKE ALL ON SEQUENCES FROM ordura_app, PUBLIC"
            )
            await conn.execute(
                f"ALTER DEFAULT PRIVILEGES FOR ROLE {c_ident} IN SCHEMA public "
                "REVOKE ALL ON FUNCTIONS FROM ordura_app, PUBLIC"
            )
            await conn.execute(
                f"ALTER DEFAULT PRIVILEGES FOR ROLE {c_ident} "
                "REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC"
            )

        # Explicitly revoke Migration 001 `GRANT ordura_app TO CURRENT_USER`
        await conn.execute(f"REVOKE ordura_app FROM {admin_ident}")

        # 5. Path A Schema & Phase 1 Object Ownership Transfer to `ordura_migrator`
        await conn.execute(f"GRANT CREATE ON DATABASE {db_ident} TO ordura_migrator")
        try:
            await conn.execute("ALTER SCHEMA public OWNER TO ordura_migrator")
        finally:
            await conn.execute(f"REVOKE CREATE ON DATABASE {db_ident} FROM ordura_migrator")

        for tbl in PHASE1_DOMAIN_TABLES:
            await conn.execute(f"ALTER TABLE public.{_quote_ident(tbl)} OWNER TO ordura_migrator")

        # Transfer any sequences present in schema public
        sequences = await conn.fetch(
            """
            SELECT c.relname
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind = 'S'
            """
        )
        for seq in sequences:
            await conn.execute(
                f"ALTER SEQUENCE public.{_quote_ident(seq['relname'])} OWNER TO ordura_migrator"
            )

        await conn.execute(
            "ALTER FUNCTION public.prevent_audit_log_mutation() OWNER TO ordura_migrator"
        )
        await conn.execute("ALTER TABLE public.alembic_version OWNER TO ordura_migrator")
        non_owner_csv = ", ".join(_quote_ident(r) for r in NON_OWNER_ROLES)
        await conn.execute(
            f"REVOKE ALL ON TABLE public.alembic_version FROM PUBLIC, {non_owner_csv}"
        )

        # 6. Lock down SCHEMA public to USAGE only for non-owner roles
        await conn.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        await conn.execute(f"REVOKE ALL ON SCHEMA public FROM {non_owner_csv}")
        await conn.execute(f"GRANT USAGE ON SCHEMA public TO {non_owner_csv}")

        # 7. Post-Bootstrap Self-Verification
        schema_owner = await conn.fetchval(
            """
            SELECT pg_catalog.pg_get_userbyid(nspowner)
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public'
            """
        )
        migrator_db_create = await conn.fetchval(
            "SELECT pg_catalog.has_database_privilege('ordura_migrator', current_database(), 'CREATE')"
        )
        role_rows = await conn.fetch(
            """
            SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb,
                   rolcanlogin, rolbypassrls
            FROM pg_catalog.pg_roles
            WHERE rolname = ANY($1::text[])
            ORDER BY rolname
            """,
            list(ALL_MVP_ROLES),
        )
        membership_rows = await conn.fetch(
            """
            SELECT r.rolname AS role_name, m.rolname AS member_name,
                   am.inherit_option, am.set_option, am.admin_option
            FROM pg_catalog.pg_auth_members am
            JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
            JOIN pg_catalog.pg_roles m ON m.oid = am.member
            WHERE r.rolname = ANY($1::text[]) OR m.rolname = ANY($1::text[])
            ORDER BY r.rolname, m.rolname
            """,
            list(ALL_MVP_ROLES),
        )
        table_owners = await conn.fetch(
            """
            SELECT c.relname, c.relkind::text AS relkind,
                   pg_catalog.pg_get_userbyid(c.relowner) AS owner
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'S')
            ORDER BY c.relkind, c.relname
            """
        )
        func_owners = await conn.fetch(
            """
            SELECT p.oid::regprocedure::text AS signature,
                   pg_catalog.pg_get_userbyid(p.proowner) AS owner
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public'
            ORDER BY signature
            """
        )

        # Assert invariants fail-closed
        assert schema_owner == "ordura_migrator", f"Unexpected schema owner: {schema_owner}"
        assert migrator_db_create is False, "ordura_migrator still has CREATE ON DATABASE!"
        assert len(role_rows) == len(ALL_MVP_ROLES), (
            f"Expected {len(ALL_MVP_ROLES)} roles, found {len(role_rows)}"
        )
        for r in role_rows:
            assert r["rolsuper"] is False
            assert r["rolinherit"] is False
            assert r["rolcreaterole"] is False
            assert r["rolcreatedb"] is False
            assert r["rolbypassrls"] is False
            expected_login = r["rolname"] not in NOLOGIN_DEFINER_ROLES
            assert r["rolcanlogin"] is expected_login

        expected_memberships = {
            ("ordura_definer_order_core", "ordura_migrator", False, True, False),
            ("ordura_definer_releaser", "ordura_migrator", False, True, False),
            ("ordura_definer_auth", "ordura_migrator", False, True, False),
        }
        actual_memberships = {
            (
                m["role_name"],
                m["member_name"],
                bool(m["inherit_option"]),
                bool(m["set_option"]),
                bool(m["admin_option"]),
            )
            for m in membership_rows
        }
        assert actual_memberships == expected_memberships, (
            f"Unexpected role memberships: {actual_memberships}"
        )
        for t in table_owners:
            assert t["owner"] == "ordura_migrator", f"Table/seq {t['relname']} owner={t['owner']}"
        for f in func_owners:
            assert f["owner"] == "ordura_migrator", f"Func {f['signature']} owner={f['owner']}"

        return {
            "status": "SUCCESS",
            "database": target_db,
            "port": identity.server_port,
            "alembic_version": alembic_rev,
            "public_schema_owner": schema_owner,
            "migrator_has_db_create": migrator_db_create,
            "roles": [dict(r) for r in role_rows],
            "memberships": [dict(m) for m in membership_rows],
            "tables_and_sequences_owned": [dict(t) for t in table_owners],
            "functions_owned": [dict(f) for f in func_owners],
        }
    finally:
        await conn.close()


async def run_sync_definer_roles(admin_url: str | None = None) -> dict:
    """
    Narrow, idempotent Path A (SUPERUSER) helper for provisioning/hardening ONLY
    `ordura_definer_auth` on an already-bootstrapped isolated `ordura_test` database
    (`REV_002` through `REV_006`, e.g. `REV_005 / a1b2c3d4e505`).

    Strictly preserves:
    - All existing table/schema/function ownership (`ordura_migrator`).
    - All existing login role passwords and attributes (does NOT require login passwords).
    - Existing `ordura_definer_order_core` and `ordura_definer_releaser` memberships & grants.
    """
    expected_port = get_expected_isolated_port()
    allowed_admin_users = get_allowed_functional_session_users()

    raw_url = (admin_url or _require_env("ORDURA_BOOTSTRAP_ADMIN_URL")).strip()
    dsn = raw_url.replace("postgresql+asyncpg://", "postgresql://", 1)

    target_db = assert_safe_test_db_url(
        dsn,
        scope="functional",
        expected_port=expected_port,
        allowed_users=allowed_admin_users,
    )

    conn = await asyncpg.connect(dsn, timeout=10)
    try:
        identity = await assert_safe_live_db(
            conn,
            scope="functional",
            expected_port=expected_port,
            allowed_users=allowed_admin_users,
            allowed_current_users=allowed_admin_users,
        )

        is_super = await conn.fetchval(
            "SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = current_user"
        )
        if not is_super:
            raise RuntimeError(
                f"FAIL-CLOSED SYNC-DEFINER: Requires SUPERUSER account, "
                f"got '{identity.current_user}'."
            )

        alembic_rev = await conn.fetchval(
            "SELECT version_num FROM public.alembic_version LIMIT 1"
        )
        if alembic_rev not in SYNC_DEFINER_ALLOWED_REVISIONS:
            raise RuntimeError(
                f"FAIL-CLOSED SYNC-DEFINER: Expected post-bootstrap revision in "
                f"{sorted(SYNC_DEFINER_ALLOWED_REVISIONS)}, found '{alembic_rev}'."
            )

        schema_owner = await conn.fetchval(
            """
            SELECT pg_catalog.pg_get_userbyid(nspowner)
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public'
            """
        )
        if schema_owner != "ordura_migrator":
            raise RuntimeError(
                f"FAIL-CLOSED SYNC-DEFINER: Schema public must be owned by ordura_migrator, "
                f"found '{schema_owner}'."
            )

        # Ensure prerequisite base roles already exist (never mutates their passwords/grants)
        existing_base_roles = {
            r["rolname"]
            for r in await conn.fetch(
                "SELECT rolname FROM pg_catalog.pg_roles WHERE rolname = ANY($1::text[])",
                [
                    "ordura_migrator",
                    "ordura_app",
                    "ordura_worker_queue",
                    "ordura_worker_parse",
                    "ordura_worker_apply",
                    "ordura_definer_order_core",
                    "ordura_definer_releaser",
                ],
            )
        }
        missing_base = {
            "ordura_migrator",
            "ordura_app",
            "ordura_worker_queue",
            "ordura_worker_parse",
            "ordura_worker_apply",
            "ordura_definer_order_core",
            "ordura_definer_releaser",
        } - existing_base_roles
        if missing_base:
            raise RuntimeError(
                f"FAIL-CLOSED SYNC-DEFINER: Missing prerequisite ORDURA roles: {sorted(missing_base)}."
            )

        db_ident = _quote_ident(identity.database)

        # 1. Create or harden `ordura_definer_auth` (NOLOGIN, NO password, NOBYPASSRLS, NOINHERIT)
        await _ensure_role(conn, "ordura_definer_auth", can_login=False)

        # 2. Enforce database, schema, alembic_version, and default privilege hygiene for `ordura_definer_auth`
        await conn.execute(f"REVOKE ALL ON DATABASE {db_ident} FROM ordura_definer_auth")
        await conn.execute("REVOKE ALL ON SCHEMA public FROM ordura_definer_auth")
        await conn.execute("GRANT USAGE ON SCHEMA public TO ordura_definer_auth")
        await conn.execute("REVOKE ALL ON TABLE public.alembic_version FROM ordura_definer_auth")
        await conn.execute(
            "ALTER DEFAULT PRIVILEGES FOR ROLE ordura_definer_auth "
            "REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC"
        )
        await conn.execute(
            "ALTER DEFAULT PRIVILEGES FOR ROLE ordura_definer_auth IN SCHEMA public "
            "REVOKE ALL ON FUNCTIONS FROM PUBLIC"
        )

        # 3. Clean any stray memberships strictly involving `ordura_definer_auth`, then grant ONLY
        #    `GRANT ordura_definer_auth TO ordura_migrator WITH INHERIT FALSE, SET TRUE, ADMIN FALSE`
        auth_def_memberships = await conn.fetch(
            """
            SELECT r.rolname AS role_name, m.rolname AS member_name
            FROM pg_catalog.pg_auth_members am
            JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
            JOIN pg_catalog.pg_roles m ON m.oid = am.member
            WHERE r.rolname = 'ordura_definer_auth' OR m.rolname = 'ordura_definer_auth'
            """
        )
        for row in auth_def_memberships:
            await conn.execute(
                f"REVOKE {_quote_ident(row['role_name'])} FROM {_quote_ident(row['member_name'])}"
            )

        await conn.execute(
            """
            GRANT ordura_definer_auth
            TO ordura_migrator WITH INHERIT FALSE, SET TRUE, ADMIN FALSE
            """
        )

        # 4. Fail-closed verification of `ordura_definer_auth` and all existing definer memberships
        auth_role = await conn.fetchrow(
            """
            SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb,
                   rolcanlogin, rolbypassrls, rolreplication
            FROM pg_catalog.pg_roles
            WHERE rolname = 'ordura_definer_auth'
            """
        )
        if auth_role is None:
            raise RuntimeError("FAIL-CLOSED SYNC-DEFINER: ordura_definer_auth not found after creation.")
        for flag in (
            "rolsuper",
            "rolinherit",
            "rolcreaterole",
            "rolcreatedb",
            "rolcanlogin",
            "rolbypassrls",
            "rolreplication",
        ):
            if auth_role[flag] is not False:
                raise RuntimeError(
                    f"FAIL-CLOSED SYNC-DEFINER: ordura_definer_auth.{flag} must be False, got {auth_role[flag]!r}."
                )

        has_schema_create = await conn.fetchval(
            "SELECT pg_catalog.has_schema_privilege('ordura_definer_auth', 'public', 'CREATE')"
        )
        has_schema_usage = await conn.fetchval(
            "SELECT pg_catalog.has_schema_privilege('ordura_definer_auth', 'public', 'USAGE')"
        )
        has_db_create = await conn.fetchval(
            "SELECT pg_catalog.has_database_privilege('ordura_definer_auth', current_database(), 'CREATE')"
        )
        if has_schema_create or not has_schema_usage or has_db_create:
            raise RuntimeError(
                f"FAIL-CLOSED SYNC-DEFINER: Invalid schema/db privileges on ordura_definer_auth "
                f"(schema_usage={has_schema_usage}, schema_create={has_schema_create}, db_create={has_db_create})."
            )

        membership_rows = await conn.fetch(
            """
            SELECT r.rolname AS role_name, m.rolname AS member_name,
                   am.inherit_option, am.set_option, am.admin_option
            FROM pg_catalog.pg_auth_members am
            JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
            JOIN pg_catalog.pg_roles m ON m.oid = am.member
            WHERE r.rolname = ANY($1::text[]) OR m.rolname = ANY($1::text[])
            ORDER BY r.rolname, m.rolname
            """,
            list(ALL_MVP_ROLES),
        )
        expected_memberships = {
            ("ordura_definer_order_core", "ordura_migrator", False, True, False),
            ("ordura_definer_releaser", "ordura_migrator", False, True, False),
            ("ordura_definer_auth", "ordura_migrator", False, True, False),
        }
        actual_memberships = {
            (
                m["role_name"],
                m["member_name"],
                bool(m["inherit_option"]),
                bool(m["set_option"]),
                bool(m["admin_option"]),
            )
            for m in membership_rows
        }
        if actual_memberships != expected_memberships:
            raise RuntimeError(
                f"FAIL-CLOSED SYNC-DEFINER: Unexpected role memberships: {sorted(actual_memberships)}"
            )

        return {
            "status": "SUCCESS",
            "mode": "sync-definer-roles",
            "database": target_db,
            "port": identity.server_port,
            "alembic_version": alembic_rev,
            "public_schema_owner": schema_owner,
            "ordura_definer_auth": dict(auth_role),
            "ordura_definer_auth_has_public_usage": bool(has_schema_usage),
            "ordura_definer_auth_has_public_create": bool(has_schema_create),
            "ordura_definer_auth_has_db_create": bool(has_db_create),
            "memberships": [dict(m) for m in membership_rows],
        }
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="ORDURA isolated DB role bootstrap utility.")
    parser.add_argument(
        "--sync-definer-roles",
        action="store_true",
        help=(
            "Idempotently provision/harden ONLY ordura_definer_auth on an already-bootstrapped "
            "isolated ordura_test DB (REV_002–REV_006) without modifying existing roles or tables."
        ),
    )
    args = parser.parse_args()
    if args.sync_definer_roles:
        report = asyncio.run(run_sync_definer_roles())
    else:
        report = asyncio.run(run_bootstrap())
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
