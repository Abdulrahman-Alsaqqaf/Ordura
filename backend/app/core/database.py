"""
Database Engines & Role-Isolated Async Session Factories for ORDURA.

Implements the four strictly isolated runtime database access paths mandated by
`Backend Architecture v0.1.2 §5.ب–ج` and `ERD v0.1.6-draft §9.1`:
1. `AsyncSessionLocal` (`ordura_app`) — FastAPI HTTP & Intake T1/T1r
2. `queue_session_factory` + `heartbeat_autocommit_engine` (`ordura_worker_queue`) — TC, HB, TF, TR
3. `parse_raw_session_factory` (`ordura_worker_parse`) — TP / TPr (single-tenant RLS)
4. `t2_session_factory` (`ordura_worker_apply`) — T2 APPLY_EVENT (single-tenant RLS, T45)

Fail-closed design (F-14):
- Primary application engine (`ordura_app`) is NEVER constructed from `DATABASE_URL` or
  `POSTGRES_USER` fallbacks and NEVER created lazily/eagerly with an unvalidated DSN.
- Module/model imports (`Base`, SQLAlchemy models) remain decoupled from engine creation.
- Every application connection (fresh and pooled checkout) enforces live PostgreSQL identity:
  `session_user = 'ordura_app'`, `current_user = 'ordura_app'`, `rolsuper = false`,
  `rolbypassrls = false`.
- Worker session factories NEVER silently fall back to `ordura_app` or `DATABASE_URL`;
  if a dedicated worker URL is not configured in environment variables, requesting that
  worker session factory raises `RuntimeError`.
"""

import os
from typing import Any, AsyncGenerator, Optional

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from backend.app.core.config import (
    REQUIRED_APP_DB_ROLE,
    normalize_async_database_url,
    resolve_app_database_url,
    settings,
)


class Base(DeclarativeBase):
    """Base declarative class for all SQLAlchemy models in ORDURA."""
    pass


def _build_pool_kwargs(is_testing: bool, pool_size: int = 10, max_overflow: int = 20) -> dict:
    if is_testing:
        return {"poolclass": NullPool}
    return {"pool_size": pool_size, "max_overflow": max_overflow}


def create_role_async_engine(
    url: str,
    *,
    statement_timeout_ms: Optional[int] = None,
    lock_timeout_ms: Optional[int] = None,
    idle_in_transaction_session_timeout_ms: Optional[int] = None,
    isolation_level: str = "READ COMMITTED",
    pool_size: int = 5,
    max_overflow: int = 10,
) -> AsyncEngine:
    """
    Creates an isolated asyncpg SQLAlchemy engine for a dedicated PostgreSQL role
    with explicit transaction isolation and server-side timeout guardrails (`LK-6`, `LK-8`).
    """
    testing = settings.ENVIRONMENT == "testing"
    server_settings: dict[str, str] = {}
    if statement_timeout_ms is not None:
        server_settings["statement_timeout"] = str(int(statement_timeout_ms))
    if lock_timeout_ms is not None:
        server_settings["lock_timeout"] = str(int(lock_timeout_ms))
    if idle_in_transaction_session_timeout_ms is not None:
        server_settings["idle_in_transaction_session_timeout"] = str(
            int(idle_in_transaction_session_timeout_ms)
        )

    connect_args = {"server_settings": server_settings} if server_settings else {}
    return create_async_engine(
        normalize_async_database_url(url),
        echo=settings.DEBUG and not testing,
        pool_pre_ping=True,
        isolation_level=isolation_level,
        connect_args=connect_args,
        **_build_pool_kwargs(testing, pool_size=pool_size, max_overflow=max_overflow),
    )


def create_worker_session_factory(
    url: str,
    *,
    statement_timeout_ms: Optional[int] = None,
    lock_timeout_ms: Optional[int] = None,
    idle_in_transaction_session_timeout_ms: Optional[int] = None,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Builds a worker engine (`READ COMMITTED`) and its bound `async_sessionmaker`."""
    worker_engine = create_role_async_engine(
        url,
        statement_timeout_ms=(
            statement_timeout_ms
            if statement_timeout_ms is not None
            else settings.WORKER_STATEMENT_TIMEOUT_MS
        ),
        lock_timeout_ms=(
            lock_timeout_ms
            if lock_timeout_ms is not None
            else settings.WORKER_LOCK_TIMEOUT_MS
        ),
        idle_in_transaction_session_timeout_ms=(
            idle_in_transaction_session_timeout_ms
            if idle_in_transaction_session_timeout_ms is not None
            else settings.WORKER_IDLE_IN_TX_TIMEOUT_MS
        ),
        isolation_level="READ COMMITTED",
    )
    factory = async_sessionmaker(
        bind=worker_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    return worker_engine, factory


def create_heartbeat_autocommit_engine(url: str) -> AsyncEngine:
    """
    Creates the dedicated `AUTOCOMMIT` heartbeat engine (`ordura_worker_queue`)
    with `statement_timeout = 5000ms` (`Backend Architecture §5.ب`, `LK-3`, `LK-4`).
    """
    return create_role_async_engine(
        url,
        statement_timeout_ms=settings.HEARTBEAT_STATEMENT_TIMEOUT_MS,
        lock_timeout_ms=settings.WORKER_LOCK_TIMEOUT_MS,
        isolation_level="AUTOCOMMIT",
        pool_size=2,
        max_overflow=4,
    )


# ---------------------------------------------------------------------------
# 1. Primary Application Engine & Session Factory (`ordura_app`, F-14 Fail-Closed)
# ---------------------------------------------------------------------------
_APP_ROLE_IDENTITY_SQL = (
    "SELECT "
    "session_user::text AS session_role, "
    "current_user::text AS current_role, "
    "rolsuper, "
    "rolbypassrls "
    "FROM pg_catalog.pg_roles "
    "WHERE rolname = session_user"
)


def _assert_app_role_identity_row(row: Any) -> tuple[str, str]:
    """Validates a live `(session_user, current_user, rolsuper, rolbypassrls)` tuple for `ordura_app`."""
    if row is None:
        raise RuntimeError(
            "FAIL-CLOSED APP DB GUARD (F-14): Unable to resolve live PostgreSQL session_user in pg_roles."
        )
    session_role = str(row[0])
    current_role = str(row[1])
    rolsuper = bool(row[2])
    rolbypassrls = bool(row[3])

    if rolsuper or rolbypassrls:
        raise RuntimeError(
            f"FAIL-CLOSED APP DB GUARD (F-14): Connection role '{session_role}' has forbidden "
            f"elevated privileges (rolsuper={rolsuper}, rolbypassrls={rolbypassrls})."
        )
    if session_role != REQUIRED_APP_DB_ROLE or current_role != REQUIRED_APP_DB_ROLE:
        raise RuntimeError(
            f"FAIL-CLOSED APP DB GUARD (F-14): Direct '{REQUIRED_APP_DB_ROLE}' connection required, "
            f"but live session has session_user='{session_role}', current_user='{current_role}'. "
            "Superuser connections and SET LOCAL ROLE switching are strictly forbidden."
        )
    return session_role, current_role


def _verify_dbapi_app_role(dbapi_connection: Any) -> tuple[str, str]:
    """
    Executes the mandatory F-14 live role identity check on a SQLAlchemy/asyncpg DBAPI
    connection and rolls back the lightweight check so the connection returns to an idle
    state before application transactions begin.
    """
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(_APP_ROLE_IDENTITY_SQL)
        row = cursor.fetchone()
    finally:
        cursor.close()
        try:
            dbapi_connection.rollback()
        except Exception:
            pass
    return _assert_app_role_identity_row(row)


async def verify_app_connection_role(conn_or_session: Any) -> tuple[str, str]:
    """
    Verifies on an active `AsyncConnection` or `AsyncSession` that:
    - `session_user == 'ordura_app'`
    - `current_user == 'ordura_app'`
    - `rolsuper == false`
    - `rolbypassrls == false`

    Fails closed with `RuntimeError` on any violation.
    """
    result = await conn_or_session.execute(text(_APP_ROLE_IDENTITY_SQL))
    row = result.first()
    return _assert_app_role_identity_row(row)


def _attach_app_role_pool_guards(app_engine: AsyncEngine) -> AsyncEngine:
    """
    Attaches fail-closed SQLAlchemy pool `connect` and `checkout` listeners to verify live
    PostgreSQL `session_user`, `current_user`, `rolsuper`, and `rolbypassrls` on every
    newly opened AND reused pooled application connection (F-14).
    """

    @event.listens_for(app_engine.sync_engine, "connect")
    def _on_app_connect(dbapi_connection: Any, connection_record: Any) -> None:
        try:
            _verify_dbapi_app_role(dbapi_connection)
        except Exception:
            try:
                dbapi_connection.close()
            except Exception:
                pass
            raise
        if connection_record is not None:
            connection_record.info["_f14_verified_on_connect"] = True

    @event.listens_for(app_engine.sync_engine, "checkout")
    def _on_app_checkout(
        dbapi_connection: Any,
        connection_record: Any,
        connection_proxy: Any,
    ) -> None:
        if connection_record is not None and connection_record.info.pop(
            "_f14_verified_on_connect", False
        ):
            return
        try:
            _verify_dbapi_app_role(dbapi_connection)
        except Exception as exc:
            try:
                connection_proxy.invalidate(e=exc)
            except Exception:
                pass
            raise

    return app_engine


def create_app_async_engine(
    url: Optional[str] = None,
    *,
    testing: Optional[bool] = None,
) -> AsyncEngine:
    """
    Creates the primary application `AsyncEngine` strictly for `ordura_app` (F-14).

    Validates the DSN via `resolve_app_database_url()` BEFORE engine construction and
    attaches live pool `connect` + `checkout` role-identity guards so no application
    connection can bypass `ordura_app` enforcement.
    """
    validated_url = resolve_app_database_url(url)
    use_testing_pool = (
        testing
        if testing is not None
        else (os.environ.get("ENVIRONMENT", settings.ENVIRONMENT).strip().lower() == "testing")
    )
    app_engine = create_async_engine(
        validated_url,
        echo=settings.DEBUG and not use_testing_pool,
        pool_pre_ping=True,
        isolation_level="READ COMMITTED",
        **_build_pool_kwargs(use_testing_pool, pool_size=10, max_overflow=20),
    )
    return _attach_app_role_pool_guards(app_engine)


_app_engine_cache_key: Optional[tuple[str, bool]] = None
_app_engine_instance: Optional[AsyncEngine] = None


def reset_app_engine_cache() -> None:
    """Clears the cached application engine reference (primarily for isolated tests)."""
    global _app_engine_cache_key, _app_engine_instance
    _app_engine_cache_key = None
    _app_engine_instance = None


def get_app_engine() -> AsyncEngine:
    """
    Returns the validated `ordura_app` `AsyncEngine`, initializing it lazily on first use.

    Always validates `APP_DATABASE_URL` fail-closed before returning or constructing an engine.
    NEVER falls back to `DATABASE_URL` or `POSTGRES_USER`.
    """
    global _app_engine_cache_key, _app_engine_instance
    validated_url = resolve_app_database_url()
    use_testing_pool = (
        os.environ.get("ENVIRONMENT", settings.ENVIRONMENT).strip().lower() == "testing"
    )
    cache_key = (validated_url, use_testing_pool)
    if _app_engine_instance is None or _app_engine_cache_key != cache_key:
        _app_engine_instance = create_app_async_engine(
            validated_url,
            testing=use_testing_pool,
        )
        _app_engine_cache_key = cache_key
    return _app_engine_instance


class _FailClosedAppEngineProxy:
    """
    Lazy fail-closed proxy for the primary application `AsyncEngine`.

    Separates module/model import (`Base`, SQLAlchemy models, FastAPI `app`) from engine
    creation so structural tests work without a database, while ANY connection or session
    operation enforces `APP_DATABASE_URL` (`ordura_app`) fail-closed before touching PostgreSQL.
    """

    @property
    def is_initialized(self) -> bool:
        return _app_engine_instance is not None

    def connect(self, *args: Any, **kwargs: Any):
        return get_app_engine().connect(*args, **kwargs)

    def begin(self, *args: Any, **kwargs: Any):
        return get_app_engine().begin(*args, **kwargs)

    async def dispose(self, close: bool = True) -> None:
        global _app_engine_cache_key, _app_engine_instance
        if _app_engine_instance is not None:
            eng = _app_engine_instance
            _app_engine_instance = None
            _app_engine_cache_key = None
            await eng.dispose(close=close)

    def __getattr__(self, name: str) -> Any:
        return getattr(get_app_engine(), name)


class _FailClosedAppSessionFactory:
    """
    Lazy fail-closed session factory compatible with `async with AsyncSessionLocal() as session:`.
    Resolves and validates the `ordura_app` engine on every session creation.
    """

    def __call__(self, **local_kw: Any) -> AsyncSession:
        factory = async_sessionmaker(
            bind=get_app_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
        return factory(**local_kw)


is_testing = settings.ENVIRONMENT == "testing"
engine = _FailClosedAppEngineProxy()
AsyncSessionLocal = _FailClosedAppSessionFactory()


# ---------------------------------------------------------------------------
# 2. Optional Module-Level Worker Engines & Session Factories (Fail-Closed)
# ---------------------------------------------------------------------------
queue_engine: Optional[AsyncEngine] = None
queue_session_factory: Optional[async_sessionmaker[AsyncSession]] = None
heartbeat_autocommit_engine: Optional[AsyncEngine] = None

if settings.worker_queue_async_database_url:
    queue_engine, queue_session_factory = create_worker_session_factory(
        settings.worker_queue_async_database_url
    )
    heartbeat_autocommit_engine = create_heartbeat_autocommit_engine(
        settings.worker_queue_async_database_url
    )

parse_raw_engine: Optional[AsyncEngine] = None
parse_raw_session_factory: Optional[async_sessionmaker[AsyncSession]] = None

if settings.worker_parse_async_database_url:
    parse_raw_engine, parse_raw_session_factory = create_worker_session_factory(
        settings.worker_parse_async_database_url
    )

t2_engine: Optional[AsyncEngine] = None
t2_session_factory: Optional[async_sessionmaker[AsyncSession]] = None

if settings.worker_apply_async_database_url:
    t2_engine, t2_session_factory = create_worker_session_factory(
        settings.worker_apply_async_database_url
    )


def get_queue_session_factory() -> async_sessionmaker[AsyncSession]:
    """Returns `queue_session_factory` (`ordura_worker_queue`) or fails closed if unconfigured."""
    if queue_session_factory is None:
        raise RuntimeError(
            "WORKER_QUEUE_DATABASE_URL is not configured. Refusing to fall back to application DB URL."
        )
    return queue_session_factory


def get_heartbeat_autocommit_engine() -> AsyncEngine:
    """Returns `heartbeat_autocommit_engine` (`ordura_worker_queue`) or fails closed if unconfigured."""
    if heartbeat_autocommit_engine is None:
        raise RuntimeError(
            "WORKER_QUEUE_DATABASE_URL is not configured for heartbeat_autocommit_engine."
        )
    return heartbeat_autocommit_engine


def get_parse_raw_session_factory() -> async_sessionmaker[AsyncSession]:
    """Returns `parse_raw_session_factory` (`ordura_worker_parse`) or fails closed if unconfigured."""
    if parse_raw_session_factory is None:
        raise RuntimeError(
            "WORKER_PARSE_DATABASE_URL is not configured. Refusing to fall back to application DB URL."
        )
    return parse_raw_session_factory


def get_t2_session_factory() -> async_sessionmaker[AsyncSession]:
    """Returns `t2_session_factory` (`ordura_worker_apply`) or fails closed if unconfigured."""
    if t2_session_factory is None:
        raise RuntimeError(
            "WORKER_APPLY_DATABASE_URL is not configured. Refusing to fall back to application DB URL."
        )
    return t2_session_factory


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """Dependency provider yielding an asynchronous SQLAlchemy session."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def check_db_connection() -> tuple[bool, str]:
    """
    Safely tests application database connectivity AND verifies direct `ordura_app`
    session identity (`session_user`, `current_user`, `rolsuper=false`, `rolbypassrls=false`).

    Returns `(True, 'connected')` ONLY when both connectivity and F-14 role identity pass;
    returns `(False, sanitized_message)` on any configuration, role, or connection failure.
    """
    try:
        app_engine = get_app_engine()
        async with app_engine.connect() as conn:
            await verify_app_connection_role(conn)
            result = await conn.execute(text("SELECT 1"))
            row = result.scalar()
            if row == 1:
                return True, "connected"
            return False, "unexpected response from database"
    except RuntimeError as exc:
        if "FAIL-CLOSED" in str(exc):
            return False, str(exc)
        return False, "database connection check failed (RuntimeError)"
    except Exception as exc:
        return False, f"database connection check failed ({type(exc).__name__})"
