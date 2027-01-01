"""
Checks restaurant isolation in PostgreSQL itself, for every table and every runtime role.

    python scripts/verify_tenant_isolation_live_pg.py

The tables come from the database catalogue, so a table added by a later migration is checked without editing
this file. For each table with a `tenant_id`, one invented row is written for each of two restaurants, then each
role tries to read, change, move and add the other restaurant's rows. Everything runs in transactions that are
rolled back: constraints and triggers are lifted inside them, so that Row Level Security alone has to refuse.

Local only (`scripts/dev_db_guard.py`): needs `ENVIRONMENT=development` and `ORDURA_DEV_ADMIN_URL`, a superuser on
`ordura_dev @ 127.0.0.1:5432` migrated to head. With `APP_DATABASE_URL` set, it also checks a reused connection.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys
import uuid

import asyncpg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.bootstrap_dev_database import DEV_ADMIN_URL_ENV  # noqa: E402
from scripts.dev_db_guard import assert_safe_dev_db_url  # noqa: E402

MINE, OTHER = uuid.uuid4(), uuid.uuid4()
# These serve one restaurant at a time. `ordura_worker_queue` hands out jobs for all restaurants by design.
SCOPED_ROLES = ("ordura_app", "ordura_worker_parse", "ordura_worker_apply")
# Shared reference data, partner secrets (closed to these roles, checked below) and the restaurants list (by `id`).
WITHOUT_TENANT = {
    "alembic_version", "delivery_partners", "partner_api_credentials", "permissions", "source_configs",
    "source_status_mapping_entries", "source_status_mapping_versions", "tenants",
}
SAMPLES = {
    "uuid": "gen_random_uuid()", "timestamptz": "now()", "timestamp": "now()", "date": "current_date",
    "time": "'10:00'", "bool": "false", "jsonb": "'{}'", "json": "'{}'", "bytea": "'x'", "inet": "'127.0.0.1'",
}

failures: list[str] = []
checks = 0


def check(ok: bool, what: str) -> None:
    global checks
    checks += 1
    if not ok:
        failures.append(what)


async def attempt(conn: asyncpg.Connection, sql: str) -> int | None:
    """Rows touched, or None when PostgreSQL refused for lack of permission or by policy."""
    try:
        async with conn.transaction():
            return int((await conn.execute(sql)).split()[-1])
    except asyncpg.InsufficientPrivilegeError:
        return None


async def add_row(conn: asyncpg.Connection, table: str, key: str, tenant: uuid.UUID) -> str:
    """Writes a minimal row for `tenant` and returns the INSERT that made it."""
    columns = await conn.fetch(
        """select a.attname, t.typname, t.typcategory::text, a.atttypmod from pg_attribute a join pg_type t on t.oid = a.atttypid
           where a.attrelid = $1::regclass and a.attnum > 0 and not a.attisdropped and a.attgenerated = ''
             and a.attidentity = '' and a.attnotnull and (not a.atthasdef or a.attname = 'id') and a.attname <> $2""",
        table, key,
    )
    values = {key: f"'{tenant}'"}
    for name, kind, category, modifier in columns:
        if kind in SAMPLES:
            values[name] = SAMPLES[kind]
        elif category == "N":
            values[name] = "1"
        elif category == "A":
            values[name] = "'{}'"
        else:
            width = modifier - 4 if modifier > 4 else 32
            values[name] = f"left(md5(random()::text), {width})"
    sql = f"insert into {table} ({', '.join(values)}) values ({', '.join(values.values())})"
    await conn.execute(sql)
    return sql


async def check_table(conn: asyncpg.Connection, table: str) -> set[str]:
    """Runs every attempt on one table; returns the roles that could read their own restaurant's row."""
    key = "id" if table == "tenants" else "tenant_id"
    readers: set[str] = set()
    outer = conn.transaction()
    await outer.start()
    try:
        await conn.execute("set local session_replication_role = replica")
        for (name,) in await conn.fetch(
            "select conname from pg_constraint where conrelid = $1::regclass and contype = 'c'", table
        ):
            await conn.execute(f'alter table {table} drop constraint "{name}"')
        await add_row(conn, table, key, MINE)
        foreign_insert = await add_row(conn, table, key, OTHER)

        for role in SCOPED_ROLES:
            await conn.execute(f"set local role {role}")
            try:
                # Never set, and the empty text PostgreSQL leaves behind on a reused connection.
                for setting in (None, ""):
                    if setting is not None:
                        await conn.execute("select set_config('ordura.current_tenant_id', '', true)")
                    seen = await attempt(conn, f"select 1 from {table} where {key} in ('{MINE}', '{OTHER}')")
                    check(not seen, f"{table}: {role} reads {seen} rows with no restaurant chosen")

                await conn.execute("select set_config('ordura.current_tenant_id', $1, true)", str(MINE))
                if await attempt(conn, f"select 1 from {table} where {key} = '{MINE}'"):
                    readers.add(role)
                for verb, sql in {
                    "reads": f"select 1 from {table} where {key} = '{OTHER}'",
                    "changes": f"update {table} set {key} = {key} where {key} = '{OTHER}'",
                    "deletes": f"delete from {table} where {key} = '{OTHER}'",
                    "gives its own row to": f"update {table} set {key} = '{OTHER}' where {key} = '{MINE}'",
                    "adds a row for": foreign_insert,
                }.items():
                    touched = await attempt(conn, sql)
                    check(not touched, f"{table}: {role} {verb} another restaurant ({touched} rows)")
            finally:
                await conn.execute("reset role")
                await conn.execute("select set_config('ordura.current_tenant_id', '', true)")
    finally:
        await outer.rollback()
    return readers


async def main() -> int:
    url = assert_safe_dev_db_url(os.environ.get(DEV_ADMIN_URL_ENV), allowed_users={"postgres"}, allow_maintenance_db=True)
    conn = await asyncpg.connect(url.replace("+asyncpg", ""), database="ordura_dev")
    try:
        tables = await conn.fetch(
            """select c.relname, c.relrowsecurity and c.relforcerowsecurity as forced,
                      exists(select 1 from pg_attribute a where a.attrelid = c.oid and a.attname = 'tenant_id'
                             and not a.attisdropped) as scoped
               from pg_class c where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p') order by 1"""
        )
        scoped = [t["relname"] for t in tables if t["scoped"]] + ["tenants"]
        for name, forced, has_tenant in tables:
            check(forced or name == "alembic_version", f"{name}: Row Level Security is not forced")
            check(has_tenant or name in WITHOUT_TENANT, f"{name}: no tenant_id and not listed as shared data")
        for role, superuser, bypass in await conn.fetch(
            "select rolname, rolsuper, rolbypassrls from pg_roles where rolname like 'ordura\\_%'"
        ):
            check(not superuser and not bypass, f"{role}: can bypass Row Level Security")
        readable = {table: await check_table(conn, table) for table in scoped}
        for role in SCOPED_ROLES:
            allowed = await conn.fetchval("select has_any_column_privilege($1, 'partner_api_credentials', 'SELECT')", role)
            check(not allowed, f"partner_api_credentials: {role} can read partner secrets")
        # Without this, a policy that hides everything would pass every check above.
        check("ordura_app" in readable["orders"], "orders: ordura_app cannot read its own restaurant")
        unread = sorted(t for t, roles in readable.items() if not roles)
    finally:
        await conn.close()

    app_url = os.environ.get("APP_DATABASE_URL")
    if app_url:
        app_url = assert_safe_dev_db_url(app_url, allowed_users={"ordura_app"})
        app = await asyncpg.connect(app_url.replace("+asyncpg", ""))
        try:
            async with app.transaction():
                await app.execute("select set_config('ordura.current_tenant_id', $1, true)", str(MINE))
            left = await app.fetchval("select current_setting('ordura.current_tenant_id', true)")
            check(not left, "the chosen restaurant survives on a connection returned to the pool")
            check(not await app.fetchval("select count(*) from orders"), "orders are readable after the transaction ends")
        finally:
            await app.close()

    for failure in failures:
        print("FAIL", failure)
    print(f"{checks - len(failures)}/{checks} checks passed on {len(scoped)} tables and {len(SCOPED_ROLES)} roles")
    print("not readable by these roles even for their own restaurant:", ", ".join(unread) or "none")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
