"""Alembic profile for the Supabase IPv4 Session Pooler."""

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alembic import context
from sqlalchemy import text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.core.config import database_login_role, is_supabase_session_pooler
from backend.app.models import Base


def resolve_pooler_url(raw: str):
    try:
        url = make_url(raw)
    except (ArgumentError, ValueError, TypeError):
        raise RuntimeError("F-08: invalid ALEMBIC_DATABASE_URL.") from None
    if (
        url.drivername != "postgresql+asyncpg"
        or not is_supabase_session_pooler(url)
        or database_login_role(url) != "ordura_migrator"
    ):
        raise RuntimeError("F-08: expected the TLS Supabase Session Pooler URL for ordura_migrator.")
    return url


def migrate(connection: Connection) -> None:
    identity = connection.execute(text("""
        SELECT current_user::text, session_user::text, rolsuper, rolbypassrls
        FROM pg_catalog.pg_roles WHERE rolname = current_user
    """)).one_or_none()
    connection.rollback()
    if identity != ("ordura_migrator", "ordura_migrator", False, False):
        raise RuntimeError("F-08: PostgreSQL did not authenticate the restricted migrator role.")
    connection.execute(text("SELECT pg_catalog.set_config('ordura.managed_pg17_migrations', 'on', false)"))
    connection.commit()
    context.configure(connection=connection, target_metadata=Base.metadata, transaction_per_migration=True)
    with context.begin_transaction():
        context.run_migrations()


async def main() -> None:
    if context.is_offline_mode():
        raise RuntimeError("The Supabase profile requires a live role check.")
    url = resolve_pooler_url(os.environ.get("ALEMBIC_DATABASE_URL", ""))
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()


if getattr(context, "config", None) is not None:
    asyncio.run(main())
