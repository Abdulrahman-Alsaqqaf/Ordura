import asyncio
import os
import sys
from logging.config import fileConfig
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.engine.url import make_url
from sqlalchemy.ext.asyncio import async_engine_from_config

from backend.app.core.config import normalize_async_database_url
from backend.app.models import Base

REQUIRED_ALEMBIC_ROLE = "ordura_migrator"

# Model metadata for autogenerate (17 active MVP tables + quarantined partner_api_credentials)
target_metadata = Base.metadata


def resolve_alembic_database_url() -> str:
    """
    Fail-closed resolution of `ALEMBIC_DATABASE_URL` (F-08).

    Enforces BEFORE creating any SQLAlchemy engine or database connection:
    1. `ALEMBIC_DATABASE_URL` MUST be explicitly present and non-empty in `os.environ`.
    2. NEVER falls back to `DATABASE_URL`, `POSTGRES_USER`, `.env` defaults, or `alembic.ini`.
    3. The configured URL username MUST be strictly `ordura_migrator`.
    """
    raw_url = os.environ.get("ALEMBIC_DATABASE_URL")
    if raw_url is None or not raw_url.strip():
        raise RuntimeError(
            "FAIL-CLOSED ALEMBIC GUARD (F-08): Environment variable 'ALEMBIC_DATABASE_URL' "
            "is required and must be non-empty. Falling back to DATABASE_URL, POSTGRES_USER, "
            "or alembic.ini defaults is strictly forbidden."
        )

    resolved_url = normalize_async_database_url(raw_url)
    parsed_url = make_url(resolved_url)
    if parsed_url.username != REQUIRED_ALEMBIC_ROLE:
        raise RuntimeError(
            "FAIL-CLOSED ALEMBIC GUARD (F-08): ALEMBIC_DATABASE_URL must authenticate as "
            f"'{REQUIRED_ALEMBIC_ROLE}', got '{parsed_url.username}'."
        )
    return resolved_url


def verify_alembic_migrator_role(connection: Connection) -> None:
    """
    Live in-connection fail-closed role verification (F-08) executed BEFORE any
    migration runs.

    Verifies BOTH `current_user` AND `session_user` equal `ordura_migrator`, then
    closes the read-only SQLAlchemy 2.0 autobegin transaction via `connection.rollback()`
    so Alembic's `transaction_per_migration=True` begins cleanly outside any outer tx.
    """
    row = connection.execute(
        text("SELECT current_user::text, session_user::text")
    ).one()
    current_db_user, session_db_user = str(row[0]), str(row[1])
    connection.rollback()

    if (
        current_db_user != REQUIRED_ALEMBIC_ROLE
        or session_db_user != REQUIRED_ALEMBIC_ROLE
    ):
        raise RuntimeError(
            "FAIL-CLOSED ALEMBIC GUARD (F-08): Live PostgreSQL connection must run as "
            f"'{REQUIRED_ALEMBIC_ROLE}' (current_user='{current_db_user}', "
            f"session_user='{session_db_user}')."
        )


def run_migrations_offline(alembic_config) -> None:
    """Run migrations in 'offline' mode with per-migration transaction boundaries."""
    url = alembic_config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        transaction_per_migration=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """
    Verifies the live PostgreSQL connection runs strictly as `ordura_migrator` (F-08)
    and configures Alembic with `transaction_per_migration=True` (F-01) so each
    revision commits in its own PostgreSQL transaction.

    Operational rule: for revisions requiring manual inspection/overrides (002 -> 003),
    always invoke `alembic upgrade <rev_002>` and `alembic upgrade <rev_003>` separately
    rather than `alembic upgrade head`.
    """
    verify_alembic_migrator_role(connection)

    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        transaction_per_migration=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations(alembic_config) -> None:
    """Create an Engine and associate a connection with the context."""
    connectable = async_engine_from_config(
        alembic_config.get_section(alembic_config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online(alembic_config) -> None:
    """Run migrations in 'online' mode."""
    asyncio.run(run_async_migrations(alembic_config))


def _execute_alembic_env() -> None:
    alembic_config = context.config

    if alembic_config.config_file_name is not None:
        fileConfig(alembic_config.config_file_name)

    # Immediately scrub any default sqlalchemy.url from alembic.ini before resolving env URL.
    alembic_config.set_main_option("sqlalchemy.url", "")
    resolved_alembic_url = resolve_alembic_database_url()
    # Escape '%' for ConfigParser interpolation safety.
    alembic_config.set_main_option("sqlalchemy.url", resolved_alembic_url.replace("%", "%%"))

    if context.is_offline_mode():
        run_migrations_offline(alembic_config)
    else:
        run_migrations_online(alembic_config)


# Execute only when invoked inside an active Alembic EnvironmentContext (allows direct
# import of fail-closed guard helpers in verification tests without side effects).
if getattr(context, "config", None) is not None:
    _execute_alembic_env()
