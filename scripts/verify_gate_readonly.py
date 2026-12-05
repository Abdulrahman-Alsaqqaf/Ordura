"""
Read-only Verify Gate inspection script for PostgreSQL 18.4 (ERD §11.1).

Strictly READ ONLY (`SET TRANSACTION READ ONLY` via asyncpg readonly=True).
Reports:
- PostgreSQL Version
- Current Database & Current User (and Server Port / Data Directory when visible)
- Existing Roles & Role Memberships
- Verifiable Privileges (`pg_default_acl`, schema `public` ACL/owner, table grants)
- Current Tables, Row Counts, RLS Status, Policies & Alembic Version
- Status of `ordura_dev` without any DDL or DML writes.
"""

import asyncio
from pathlib import Path
import sys
from urllib.parse import unquote, urlparse, urlsplit, urlunsplit

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import asyncpg
from backend.app.core.config import settings


PLACEHOLDER_PASSWORDS: frozenset[str] = frozenset(
    {"", "REPLACE_WITH_LOCAL_POSTGRES_PASSWORD", "your_secure_password_here"}
)


def _quote_ident(identifier: str) -> str:
    """Safely quotes a PostgreSQL identifier by doubling embedded double quotes."""
    if not identifier or "\x00" in identifier:
        raise ValueError(f"Invalid PostgreSQL identifier: {identifier!r}")
    return '"' + identifier.replace('"', '""') + '"'


def _extract_effective_connection_info(sqlalchemy_url: str) -> tuple[str, int | None, str, str]:
    """Extracts effective (host, port, user, password) directly from the resolved DSN."""
    parsed = urlparse((sqlalchemy_url or "").strip())
    host = (parsed.hostname or "").strip()
    port = parsed.port
    user = unquote(parsed.username) if parsed.username is not None else ""
    password = unquote(parsed.password) if parsed.password is not None else ""
    return host, port, user, password


def _validate_effective_credentials(sqlalchemy_url: str) -> str | None:
    """Returns a [BLOCKED] reason string if effective DSN credentials are incomplete or placeholder."""
    host, port, user, password = _extract_effective_connection_info(sqlalchemy_url)
    if not host or port is None or not user:
        return (
            "[BLOCKED] Effective database connection URL is missing host, port, or username. "
            "Configure local connection parameters in .env before running verify_gate_readonly.py."
        )
    if password.strip() in PLACEHOLDER_PASSWORDS:
        return (
            "[BLOCKED] Effective PostgreSQL password in resolved DSN is empty or still a placeholder. "
            "Set your local PostgreSQL password in .env before running verify_gate_readonly.py."
        )
    return None


def _to_asyncpg_dsn(sqlalchemy_url: str, db_name: str | None = None) -> str:
    dsn = sqlalchemy_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    if db_name:
        parts = urlsplit(dsn)
        dsn = urlunsplit((parts.scheme, parts.netloc, f"/{db_name}", parts.query, parts.fragment))
    return dsn


async def inspect_cluster_and_ordura_dev() -> int:
    effective_url = settings.async_database_url
    blocked_reason = _validate_effective_credentials(effective_url)
    if blocked_reason is not None:
        print(blocked_reason)
        return 2

    admin_dsn = _to_asyncpg_dsn(effective_url, "postgres")
    try:
        conn = await asyncpg.connect(admin_dsn, timeout=5)
    except Exception as exc:
        print(f"[ERROR] Could not connect to PostgreSQL 'postgres' database: {exc}")
        return 1

    try:
        async with conn.transaction(readonly=True):
            ident = await conn.fetchrow(
                """
                SELECT version() AS pg_version,
                       current_database() AS cur_db,
                       current_user AS cur_user,
                       session_user AS sess_user,
                       current_setting('port') AS pg_port,
                       inet_server_port() AS server_port
                """
            )
            print("=== Connection Identity (READ ONLY) ===")
            print(f"PostgreSQL Version : {ident['pg_version']}")
            print(f"Current Database   : {ident['cur_db']}")
            print(f"Current User       : {ident['cur_user']} (session_user={ident['sess_user']})")
            print(f"Server Port        : {ident['pg_port']} (inet_server_port={ident['server_port']})\n")

            dbs = await conn.fetch(
                "SELECT datname, pg_get_userbyid(datdba) AS owner FROM pg_database WHERE NOT datistemplate ORDER BY datname"
            )
            print("=== Databases ===")
            for r in dbs:
                print(f"  - {r['datname']} (owner={r['owner']})")

            roles = await conn.fetch(
                """
                SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb, rolcanlogin, rolbypassrls
                FROM pg_roles
                WHERE rolname NOT LIKE 'pg_%'
                ORDER BY rolname
                """
            )
            print("\n=== Non-System Roles ===")
            for r in roles:
                print(
                    f"  - {r['rolname']}: super={r['rolsuper']} inherit={r['rolinherit']} "
                    f"createrole={r['rolcreaterole']} createdb={r['rolcreatedb']} "
                    f"login={r['rolcanlogin']} bypassrls={r['rolbypassrls']}"
                )

            members = await conn.fetch(
                """
                SELECT r.rolname AS role_name, m.rolname AS member_name,
                       am.inherit_option, am.set_option, am.admin_option
                FROM pg_auth_members am
                JOIN pg_roles r ON r.oid = am.roleid
                JOIN pg_roles m ON m.oid = am.member
                WHERE r.rolname NOT LIKE 'pg_%' OR m.rolname NOT LIKE 'pg_%'
                ORDER BY r.rolname, m.rolname
                """
            )
            print("\n=== Role Memberships (pg_auth_members) ===")
            if not members:
                print("  (none)")
            for r in members:
                print(
                    f"  - {r['member_name']} -> {r['role_name']} "
                    f"(inherit={r['inherit_option']}, set={r['set_option']}, admin={r['admin_option']})"
                )

            has_ordura_dev = any(r["datname"] == "ordura_dev" for r in dbs)
    finally:
        await conn.close()

    if not has_ordura_dev:
        print("\n=== ordura_dev Status ===\nDatabase 'ordura_dev' does not exist on this PostgreSQL instance.")
        return 0

    dev_dsn = _to_asyncpg_dsn(settings.async_database_url, "ordura_dev")
    dev_conn = await asyncpg.connect(dev_dsn, timeout=5)
    try:
        async with dev_conn.transaction(readonly=True):
            dev_ident = await dev_conn.fetchrow(
                "SELECT current_database() AS cur_db, current_user AS cur_user"
            )
            schema_info = await dev_conn.fetchrow(
                "SELECT pg_get_userbyid(nspowner) AS owner, nspacl::text AS acl FROM pg_namespace WHERE nspname = 'public'"
            )
            print("\n=== ordura_dev Inspection (READ ONLY) ===")
            print(f"Current Database   : {dev_ident['cur_db']}")
            print(f"Current User       : {dev_ident['cur_user']}")
            print(f"public schema owner: {schema_info['owner']} (acl={schema_info['acl']})")

            default_acls = await dev_conn.fetch(
                """
                SELECT pg_get_userbyid(defaclrole) AS def_role,
                       COALESCE(n.nspname, '<GLOBAL>') AS schema_name,
                       defaclobjtype::text AS obj_type,
                       defaclacl::text AS acl
                FROM pg_default_acl d
                LEFT JOIN pg_namespace n ON n.oid = d.defaclnamespace
                ORDER BY def_role, schema_name, obj_type
                """
            )
            print("\npg_default_acl:")
            if not default_acls:
                print("  (none)")
            for r in default_acls:
                print(f"  - role={r['def_role']} schema={r['schema_name']} type={r['obj_type']} acl={r['acl']}")

            tables = await dev_conn.fetch(
                """
                SELECT c.relname AS table_name,
                       pg_get_userbyid(c.relowner) AS owner,
                       c.relrowsecurity AS rls_enabled,
                       c.relforcerowsecurity AS rls_forced
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind = 'r'
                ORDER BY c.relname
                """
            )
            print("\nTables in public (with exact row counts):")
            for t in tables:
                tname = t["table_name"]
                safe_tbl = _quote_ident(tname)
                cnt = await dev_conn.fetchval(f"SELECT COUNT(*) FROM public.{safe_tbl}")
                print(
                    f"  - {tname}: rows={cnt}, owner={t['owner']}, "
                    f"rls_enabled={t['rls_enabled']}, rls_forced={t['rls_forced']}"
                )

            grants = await dev_conn.fetch(
                """
                SELECT grantee, table_name, string_agg(privilege_type, ', ' ORDER BY privilege_type) AS privs
                FROM information_schema.role_table_grants
                WHERE table_schema = 'public'
                GROUP BY grantee, table_name
                ORDER BY grantee, table_name
                """
            )
            print("\nVerifiable Table Privileges (public):")
            for g in grants:
                print(f"  - {g['grantee']} on {g['table_name']}: {g['privs']}")

            if any(t["table_name"] == "alembic_version" for t in tables):
                vers = await dev_conn.fetch("SELECT version_num FROM public.alembic_version")
                print(f"\nalembic_version: {[v['version_num'] for v in vers]}")

            policies = await dev_conn.fetch(
                """
                SELECT tablename, policyname, permissive, roles::text, cmd
                FROM pg_policies
                WHERE schemaname = 'public'
                ORDER BY tablename, policyname
                """
            )
            print("\nRLS Policies in public:")
            for p in policies:
                print(
                    f"  - {p['tablename']}.{p['policyname']}: "
                    f"{p['permissive']} {p['cmd']} TO {p['roles']}"
                )
    finally:
        await dev_conn.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(inspect_cluster_and_ordura_dev()))
