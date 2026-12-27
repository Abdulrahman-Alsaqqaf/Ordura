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
from sqlalchemy.engine.url import make_url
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
    REQUIRED_WORKER_APPLY_ROLE,
    REQUIRED_WORKER_PARSE_ROLE,
    REQUIRED_WORKER_QUEUE_ROLE,
    WORKER_ROLE_TO_ENV_VAR,
    Settings,
    normalize_async_database_url,
    database_login_role,
    is_supabase_session_pooler,
    resolve_app_database_url,
    resolve_validated_worker_settings,
    resolve_worker_database_url,
    settings,
    validate_worker_database_url,
)
from backend.app.core.exceptions import WorkerDatabaseGuardError


class Base(DeclarativeBase):
    """Base declarative class for all SQLAlchemy models in ORDURA."""
    pass


def _is_testing_env(testing: Optional[bool] = None) -> bool:
    if testing is not None:
        return testing
    return os.environ.get("ENVIRONMENT", settings.ENVIRONMENT).strip().lower() == "testing"


def _build_pool_kwargs(is_testing: bool, pool_size: int = 10, max_overflow: int = 20) -> dict:
    if is_testing:
        return {"poolclass": NullPool}
    return {"pool_size": pool_size, "max_overflow": max_overflow}


def _extract_url_username(url: str) -> Optional[str]:
    try:
        return database_login_role(make_url(normalize_async_database_url(url)))
    except Exception:
        return None


def create_role_async_engine(
    url: str,
    *,
    statement_timeout_ms: Optional[int] = None,
    lock_timeout_ms: Optional[int] = None,
    idle_in_transaction_session_timeout_ms: Optional[int] = None,
    isolation_level: str = "READ COMMITTED",
    pool_size: int = 5,
    max_overflow: int = 10,
    testing: Optional[bool] = None,
    settings_obj: Optional[Settings] = None,
) -> AsyncEngine:
    """
    Creates an isolated asyncpg SQLAlchemy engine for a dedicated PostgreSQL role
    with explicit transaction isolation and server-side timeout guardrails (`LK-6`, `LK-8`).

    Fail-Closed `LK-8` & `F-14` Enforcement (AUD-S1-05):
    Whenever `url` authenticates as any of the 3 dedicated worker roles
    (`ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply`):
    1. ALL `LK-8` worker timing invariants are enforced via `resolve_validated_worker_settings()`
       BEFORE calling `create_async_engine()`, closing any alternate direct-construction bypass.
    2. Live `connect` + `checkout` PostgreSQL role-identity guards (`_attach_worker_role_pool_guards`)
       are attached idempotently on the returned engine so direct worker engine creation cannot
       bypass `F-14` role identity verification (and layered factories never register duplicate
       listeners). Unrelated application/migration roles are NOT given worker guards here.
    """
    normalized_url = normalize_async_database_url(url)
    url_username = _extract_url_username(normalized_url)

    effective_stmt_ms = statement_timeout_ms
    effective_lock_ms = lock_timeout_ms
    effective_idle_ms = idle_in_transaction_session_timeout_ms

    if url_username in WORKER_ROLE_TO_ENV_VAR:
        is_autocommit = isolation_level.strip().upper() == "AUTOCOMMIT"
        if is_autocommit:
            validated_cfg = resolve_validated_worker_settings(
                settings_obj=settings_obj,
                heartbeat_statement_timeout_ms=statement_timeout_ms,
                lock_timeout_ms=lock_timeout_ms,
            )
            effective_stmt_ms = validated_cfg.HEARTBEAT_STATEMENT_TIMEOUT_MS
            effective_lock_ms = validated_cfg.WORKER_LOCK_TIMEOUT_MS
            effective_idle_ms = None
        else:
            validated_cfg = resolve_validated_worker_settings(
                settings_obj=settings_obj,
                statement_timeout_ms=statement_timeout_ms,
                lock_timeout_ms=lock_timeout_ms,
                idle_in_transaction_session_timeout_ms=idle_in_transaction_session_timeout_ms,
            )
            effective_stmt_ms = validated_cfg.WORKER_STATEMENT_TIMEOUT_MS
            effective_lock_ms = validated_cfg.WORKER_LOCK_TIMEOUT_MS
            effective_idle_ms = validated_cfg.WORKER_IDLE_IN_TX_TIMEOUT_MS

    use_testing_pool = _is_testing_env(testing)
    server_settings: dict[str, str] = {}
    if effective_stmt_ms is not None:
        server_settings["statement_timeout"] = str(int(effective_stmt_ms))
    if effective_lock_ms is not None:
        server_settings["lock_timeout"] = str(int(effective_lock_ms))
    if effective_idle_ms is not None:
        server_settings["idle_in_transaction_session_timeout"] = str(int(effective_idle_ms))

    use_session_pooler = is_supabase_session_pooler(make_url(normalized_url))
    connect_args = (
        {"server_settings": server_settings} if server_settings and not use_session_pooler else {}
    )
    if use_session_pooler:
        pool_size, max_overflow = 2, 0
    role_engine = create_async_engine(
        normalized_url,
        echo=settings.DEBUG and not use_testing_pool,
        pool_pre_ping=True,
        isolation_level=isolation_level,
        connect_args=connect_args,
        **_build_pool_kwargs(use_testing_pool, pool_size=pool_size, max_overflow=max_overflow),
    )
    if url_username in WORKER_ROLE_TO_ENV_VAR:
        _attach_worker_role_pool_guards(role_engine, expected_role=url_username)
    if use_session_pooler and server_settings:
        # Apply LK-8 timeouts on the PostgreSQL session after Supavisor routes it.
        async def set_session_timeouts(connection):
            for name, value in server_settings.items():
                await connection.fetchval("SELECT pg_catalog.set_config($1, $2, false)", name, value)

        @event.listens_for(role_engine.sync_engine, "connect")
        def _configure_session(dbapi_connection, _connection_record):
            dbapi_connection.run_async(set_session_timeouts)
    return role_engine


# ---------------------------------------------------------------------------
# Role Identity Verification Helpers (Shared F-14 App & Worker Enforcement)
# ---------------------------------------------------------------------------
_APP_ROLE_IDENTITY_SQL = (
    "SELECT "
    "session_user::text AS session_role, "
    "current_user::text AS current_role, "
    "sr.rolsuper AS session_rolsuper, "
    "sr.rolbypassrls AS session_rolbypassrls, "
    "cr.rolsuper AS current_rolsuper, "
    "cr.rolbypassrls AS current_rolbypassrls "
    "FROM pg_catalog.pg_roles sr "
    "JOIN pg_catalog.pg_roles cr ON cr.rolname = current_user "
    "WHERE sr.rolname = session_user"
)


def _assert_role_identity_row(
    row: Any,
    *,
    expected_role: str,
    guard_label: str,
    error_cls: type[RuntimeError] = RuntimeError,
) -> tuple[str, str]:
    """
    Validates a live PostgreSQL role identity row ensuring:
    - `session_user == current_user == expected_role`
    - `rolsuper == false` and `rolbypassrls == false` for BOTH `session_user` and `current_user`.

    Supports both the 6-column dual-role query and legacy 4-column tuples.
    Fails closed without ever executing `SET ROLE` or `SET LOCAL ROLE`.
    """
    if row is None:
        raise error_cls(
            f"FAIL-CLOSED {guard_label} (F-14): Unable to resolve live PostgreSQL session_user in pg_roles."
        )
    session_role = str(row[0])
    current_role = str(row[1])
    if len(row) >= 6:
        session_super = bool(row[2])
        session_bypass = bool(row[3])
        current_super = bool(row[4])
        current_bypass = bool(row[5])
    else:
        session_super = bool(row[2])
        session_bypass = bool(row[3])
        current_super = session_super
        current_bypass = session_bypass

    if session_super or session_bypass or current_super or current_bypass:
        raise error_cls(
            f"FAIL-CLOSED {guard_label} (F-14): Connection role "
            f"(session_user='{session_role}', current_user='{current_role}') has forbidden "
            f"elevated privileges (rolsuper={session_super or current_super}, "
            f"rolbypassrls={session_bypass or current_bypass})."
        )
    if session_role != expected_role or current_role != expected_role:
        raise error_cls(
            f"FAIL-CLOSED {guard_label} (F-14): Direct '{expected_role}' connection required, "
            f"but live session has session_user='{session_role}', current_user='{current_role}'. "
            "Superuser connections and SET ROLE / SET LOCAL ROLE switching are strictly forbidden."
        )
    return session_role, current_role


def _assert_app_role_identity_row(row: Any) -> tuple[str, str]:
    """Validates a live `(session_user, current_user, rolsuper, rolbypassrls)` tuple for `ordura_app`."""
    return _assert_role_identity_row(
        row,
        expected_role=REQUIRED_APP_DB_ROLE,
        guard_label="APP DB GUARD",
        error_cls=RuntimeError,
    )


def _assert_worker_role_identity_row(row: Any, *, expected_role: str) -> tuple[str, str]:
    """Validates a live role identity row strictly for one of the 3 least-privilege worker roles."""
    if expected_role not in WORKER_ROLE_TO_ENV_VAR:
        raise WorkerDatabaseGuardError(
            f"FAIL-CLOSED WORKER DB GUARD (F-14): Invalid expected worker role '{expected_role}'."
        )
    return _assert_role_identity_row(
        row,
        expected_role=expected_role,
        guard_label="WORKER DB GUARD",
        error_cls=WorkerDatabaseGuardError,
    )


def _verify_dbapi_role(
    dbapi_connection: Any,
    *,
    expected_role: str,
    guard_label: str,
    error_cls: type[RuntimeError] = RuntimeError,
) -> tuple[str, str]:
    """
    Executes the mandatory live role identity check on a SQLAlchemy/asyncpg DBAPI
    connection and rolls back the lightweight check so the connection returns to an idle
    state before transactions begin.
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
    return _assert_role_identity_row(
        row,
        expected_role=expected_role,
        guard_label=guard_label,
        error_cls=error_cls,
    )


def _verify_dbapi_app_role(dbapi_connection: Any) -> tuple[str, str]:
    return _verify_dbapi_role(
        dbapi_connection,
        expected_role=REQUIRED_APP_DB_ROLE,
        guard_label="APP DB GUARD",
        error_cls=RuntimeError,
    )


def _attach_role_pool_guards(
    target_engine: AsyncEngine,
    *,
    expected_role: str,
    guard_label: str,
    error_cls: type[RuntimeError] = RuntimeError,
    marker_key: str,
) -> AsyncEngine:
    """
    Attaches fail-closed SQLAlchemy pool `connect` and `checkout` listeners to verify live
    PostgreSQL `session_user`, `current_user`, `rolsuper`, and `rolbypassrls` on every
    newly opened AND reused pooled connection (F-14).

    Idempotent per `(expected_role, guard_label, error_cls)` on `target_engine.sync_engine`
    so repeated attachment across layered constructors never registers duplicate listeners,
    while conflicting role guards on the same engine fail closed immediately.
    """
    guard_spec = (expected_role, guard_label, error_cls)
    existing_spec = getattr(target_engine.sync_engine, "_ordura_f14_role_guard_spec", None)
    if existing_spec is not None:
        if existing_spec == guard_spec:
            return target_engine
        raise error_cls(
            f"FAIL-CLOSED {guard_label} (F-14): Conflicting role guard registration on engine "
            f"(existing={existing_spec[0]!r}, requested={expected_role!r})."
        )

    @event.listens_for(target_engine.sync_engine, "connect")
    def _on_connect(dbapi_connection: Any, connection_record: Any) -> None:
        try:
            _verify_dbapi_role(
                dbapi_connection,
                expected_role=expected_role,
                guard_label=guard_label,
                error_cls=error_cls,
            )
        except Exception:
            try:
                dbapi_connection.close()
            except Exception:
                pass
            raise
        if connection_record is not None:
            connection_record.info[marker_key] = True

    @event.listens_for(target_engine.sync_engine, "checkout")
    def _on_checkout(
        dbapi_connection: Any,
        connection_record: Any,
        connection_proxy: Any,
    ) -> None:
        if connection_record is not None and connection_record.info.pop(marker_key, False):
            return
        try:
            _verify_dbapi_role(
                dbapi_connection,
                expected_role=expected_role,
                guard_label=guard_label,
                error_cls=error_cls,
            )
        except Exception as exc:
            try:
                connection_proxy.invalidate(e=exc)
            except Exception:
                pass
            raise

    setattr(target_engine.sync_engine, "_ordura_f14_role_guard_spec", guard_spec)
    return target_engine


def _attach_app_role_pool_guards(app_engine: AsyncEngine) -> AsyncEngine:
    """Attaches F-14 `connect` + `checkout` live role guards strictly for `ordura_app`."""
    return _attach_role_pool_guards(
        app_engine,
        expected_role=REQUIRED_APP_DB_ROLE,
        guard_label="APP DB GUARD",
        error_cls=RuntimeError,
        marker_key="_f14_verified_on_connect",
    )


def _attach_worker_role_pool_guards(
    worker_engine: AsyncEngine,
    *,
    expected_role: str,
) -> AsyncEngine:
    """Attaches F-14 `connect` + `checkout` live role guards strictly for a worker role."""
    if expected_role not in WORKER_ROLE_TO_ENV_VAR:
        raise WorkerDatabaseGuardError(
            f"FAIL-CLOSED WORKER DB GUARD (F-14): Invalid expected worker role '{expected_role}'."
        )
    return _attach_role_pool_guards(
        worker_engine,
        expected_role=expected_role,
        guard_label="WORKER DB GUARD",
        error_cls=WorkerDatabaseGuardError,
        marker_key=f"_f14_worker_verified_{expected_role}",
    )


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


async def verify_worker_connection_role(
    conn_or_session: Any,
    *,
    expected_role: str,
) -> tuple[str, str]:
    """
    Verifies on an active worker `AsyncConnection` or `AsyncSession` that:
    - `expected_role` is one of `ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply`
    - `session_user == current_user == expected_role`
    - `rolsuper == false` and `rolbypassrls == false` for both roles.

    Fails closed with `WorkerDatabaseGuardError` (subclass of `RuntimeError`) on any violation.
    """
    if expected_role not in WORKER_ROLE_TO_ENV_VAR:
        raise WorkerDatabaseGuardError(
            f"FAIL-CLOSED WORKER DB GUARD (F-14): Invalid expected worker role '{expected_role}'."
        )
    result = await conn_or_session.execute(text(_APP_ROLE_IDENTITY_SQL))
    row = result.first()
    return _assert_worker_role_identity_row(row, expected_role=expected_role)


def create_worker_session_factory(
    url: str,
    *,
    expected_role: str,
    statement_timeout_ms: Optional[int] = None,
    lock_timeout_ms: Optional[int] = None,
    idle_in_transaction_session_timeout_ms: Optional[int] = None,
    testing: Optional[bool] = None,
    settings_obj: Optional[Settings] = None,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """
    Builds a fail-closed worker engine (`READ COMMITTED`) and its bound `async_sessionmaker`.

    Fail-closed pre-construction order:
    1. Validates the DSN strictly for `expected_role` (`F-14`).
    2. Enforces ALL `LK-8` worker timing & timeout invariants (`validate_worker_timing_invariants`)
       BEFORE constructing any SQLAlchemy engine.
    3. Attaches live `connect` + `checkout` PostgreSQL role-identity guards (`F-14` parity).
    """
    validated_url = validate_worker_database_url(url, expected_role=expected_role)
    validated_cfg = resolve_validated_worker_settings(
        settings_obj=settings_obj,
        statement_timeout_ms=statement_timeout_ms,
        lock_timeout_ms=lock_timeout_ms,
        idle_in_transaction_session_timeout_ms=idle_in_transaction_session_timeout_ms,
    )
    worker_engine = create_role_async_engine(
        validated_url,
        statement_timeout_ms=validated_cfg.WORKER_STATEMENT_TIMEOUT_MS,
        lock_timeout_ms=validated_cfg.WORKER_LOCK_TIMEOUT_MS,
        idle_in_transaction_session_timeout_ms=validated_cfg.WORKER_IDLE_IN_TX_TIMEOUT_MS,
        isolation_level="READ COMMITTED",
        testing=testing,
        settings_obj=validated_cfg,
    )
    _attach_worker_role_pool_guards(worker_engine, expected_role=expected_role)
    factory = async_sessionmaker(
        bind=worker_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    return worker_engine, factory


def create_heartbeat_autocommit_engine(
    url: str,
    *,
    expected_role: str = REQUIRED_WORKER_QUEUE_ROLE,
    statement_timeout_ms: Optional[int] = None,
    lock_timeout_ms: Optional[int] = None,
    testing: Optional[bool] = None,
    settings_obj: Optional[Settings] = None,
) -> AsyncEngine:
    """
    Creates the dedicated `AUTOCOMMIT` heartbeat engine strictly for `ordura_worker_queue`
    with `statement_timeout = HEARTBEAT_STATEMENT_TIMEOUT_MS` (`Backend Architecture §5.ب`,
    `LK-3`, `LK-4`, `LK-8`) and live `connect` + `checkout` role-identity guards.

    Enforces ALL `LK-8` worker timing invariants fail-closed BEFORE constructing the engine.
    """
    if expected_role != REQUIRED_WORKER_QUEUE_ROLE:
        raise WorkerDatabaseGuardError(
            f"FAIL-CLOSED WORKER DB GUARD (F-14): Heartbeat engine requires "
            f"'{REQUIRED_WORKER_QUEUE_ROLE}', got '{expected_role}'."
        )
    validated_url = validate_worker_database_url(url, expected_role=REQUIRED_WORKER_QUEUE_ROLE)
    validated_cfg = resolve_validated_worker_settings(
        settings_obj=settings_obj,
        heartbeat_statement_timeout_ms=statement_timeout_ms,
        lock_timeout_ms=lock_timeout_ms,
    )
    hb_engine = create_role_async_engine(
        validated_url,
        statement_timeout_ms=validated_cfg.HEARTBEAT_STATEMENT_TIMEOUT_MS,
        lock_timeout_ms=validated_cfg.WORKER_LOCK_TIMEOUT_MS,
        isolation_level="AUTOCOMMIT",
        pool_size=2,
        max_overflow=4,
        testing=testing,
        settings_obj=validated_cfg,
    )
    return _attach_worker_role_pool_guards(hb_engine, expected_role=REQUIRED_WORKER_QUEUE_ROLE)


# ---------------------------------------------------------------------------
# 1. Primary Application Engine & Session Factory (`ordura_app`, F-14 Fail-Closed)
# ---------------------------------------------------------------------------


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
    use_testing_pool = _is_testing_env(testing)
    pool_size, max_overflow = (4, 0) if is_supabase_session_pooler(make_url(validated_url)) else (10, 20)
    app_engine = create_async_engine(
        validated_url,
        echo=settings.DEBUG and not use_testing_pool,
        pool_pre_ping=True,
        isolation_level="READ COMMITTED",
        **_build_pool_kwargs(use_testing_pool, pool_size=pool_size, max_overflow=max_overflow),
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
    use_testing_pool = _is_testing_env()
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
# 2. Lazy Fail-Closed Worker Engines & Session Factories (`F-14` Parity)
# ---------------------------------------------------------------------------
queue_engine: Optional[AsyncEngine] = None
queue_session_factory: Optional[async_sessionmaker[AsyncSession]] = None
heartbeat_autocommit_engine: Optional[AsyncEngine] = None
parse_raw_engine: Optional[AsyncEngine] = None
parse_raw_session_factory: Optional[async_sessionmaker[AsyncSession]] = None
t2_engine: Optional[AsyncEngine] = None
t2_session_factory: Optional[async_sessionmaker[AsyncSession]] = None

_worker_factory_cache: dict[
    tuple[str, str, bool, int, int, int], tuple[AsyncEngine, async_sessionmaker[AsyncSession]]
] = {}
_heartbeat_engine_cache: dict[tuple[str, bool, int, int], AsyncEngine] = {}


def reset_worker_engine_caches() -> None:
    """Clears cached worker engine/session factory references (primarily for isolated tests)."""
    global queue_engine, queue_session_factory, heartbeat_autocommit_engine
    global parse_raw_engine, parse_raw_session_factory, t2_engine, t2_session_factory
    _worker_factory_cache.clear()
    _heartbeat_engine_cache.clear()
    queue_engine = None
    queue_session_factory = None
    heartbeat_autocommit_engine = None
    parse_raw_engine = None
    parse_raw_session_factory = None
    t2_engine = None
    t2_session_factory = None


def _get_cached_worker_session_factory(
    expected_role: str,
    *,
    settings_obj: Optional[Settings] = None,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    validated_cfg = resolve_validated_worker_settings(settings_obj=settings_obj)
    validated_url = resolve_worker_database_url(expected_role, settings_obj=settings_obj)
    use_testing_pool = _is_testing_env()
    cache_key = (
        expected_role,
        validated_url,
        use_testing_pool,
        validated_cfg.WORKER_STATEMENT_TIMEOUT_MS,
        validated_cfg.WORKER_LOCK_TIMEOUT_MS,
        validated_cfg.WORKER_IDLE_IN_TX_TIMEOUT_MS,
    )
    cached = _worker_factory_cache.get(cache_key)
    if cached is None:
        cached = create_worker_session_factory(
            validated_url,
            expected_role=expected_role,
            testing=use_testing_pool,
            settings_obj=validated_cfg,
        )
        _worker_factory_cache[cache_key] = cached
    return cached


def get_queue_session_factory(
    *,
    settings_obj: Optional[Settings] = None,
) -> async_sessionmaker[AsyncSession]:
    """
    Returns the validated `ordura_worker_queue` session factory.
    Enforces `LK-8` worker timing invariants AND `F-14` role/DSN validation fail-closed
    before returning or constructing any engine (NEVER falls back to `APP_DATABASE_URL`).
    """
    global queue_engine, queue_session_factory
    queue_engine, queue_session_factory = _get_cached_worker_session_factory(
        REQUIRED_WORKER_QUEUE_ROLE,
        settings_obj=settings_obj,
    )
    return queue_session_factory


def get_heartbeat_autocommit_engine(
    *,
    settings_obj: Optional[Settings] = None,
) -> AsyncEngine:
    """
    Returns the validated `AUTOCOMMIT` heartbeat engine strictly for `ordura_worker_queue`.
    Enforces `LK-8` worker timing invariants AND `F-14` role/DSN validation fail-closed
    before returning or constructing any engine.
    """
    global heartbeat_autocommit_engine
    validated_cfg = resolve_validated_worker_settings(settings_obj=settings_obj)
    validated_url = resolve_worker_database_url(
        REQUIRED_WORKER_QUEUE_ROLE,
        settings_obj=settings_obj,
    )
    use_testing_pool = _is_testing_env()
    cache_key = (
        validated_url,
        use_testing_pool,
        validated_cfg.HEARTBEAT_STATEMENT_TIMEOUT_MS,
        validated_cfg.WORKER_LOCK_TIMEOUT_MS,
    )
    cached = _heartbeat_engine_cache.get(cache_key)
    if cached is None:
        cached = create_heartbeat_autocommit_engine(
            validated_url,
            expected_role=REQUIRED_WORKER_QUEUE_ROLE,
            testing=use_testing_pool,
            settings_obj=validated_cfg,
        )
        _heartbeat_engine_cache[cache_key] = cached
    heartbeat_autocommit_engine = cached
    return cached


def get_parse_raw_session_factory(
    *,
    settings_obj: Optional[Settings] = None,
) -> async_sessionmaker[AsyncSession]:
    """
    Returns the validated `ordura_worker_parse` session factory.
    Enforces `LK-8` worker timing invariants AND `F-14` role/DSN validation fail-closed
    before returning or constructing any engine (NEVER falls back to `APP_DATABASE_URL`).
    """
    global parse_raw_engine, parse_raw_session_factory
    parse_raw_engine, parse_raw_session_factory = _get_cached_worker_session_factory(
        REQUIRED_WORKER_PARSE_ROLE,
        settings_obj=settings_obj,
    )
    return parse_raw_session_factory


def get_t2_session_factory(
    *,
    settings_obj: Optional[Settings] = None,
) -> async_sessionmaker[AsyncSession]:
    """
    Returns the validated `ordura_worker_apply` session factory.
    Enforces `LK-8` worker timing invariants AND `F-14` role/DSN validation fail-closed
    before returning or constructing any engine (NEVER falls back to `APP_DATABASE_URL`).
    """
    global t2_engine, t2_session_factory
    t2_engine, t2_session_factory = _get_cached_worker_session_factory(
        REQUIRED_WORKER_APPLY_ROLE,
        settings_obj=settings_obj,
    )
    return t2_session_factory


def initialize_worker_runtime_factories(
    *,
    settings_obj: Optional[Settings] = None,
) -> dict[str, Any]:
    """
    Authoritative fail-closed worker startup bootstrap entrypoint (`LK-8` + `F-14`).

    Validates ALL `LK-8` worker timing invariants AND all 3 dedicated worker DSNs FIRST —
    BEFORE constructing ANY worker engine or session factory — then initializes all 4 isolated
    worker DB access paths (`queue_session_factory`, `heartbeat_autocommit_engine`,
    `parse_raw_session_factory`, `t2_session_factory`). If `LK-8` validation or any dedicated
    worker DSN check fails, startup aborts fail-closed with zero engines started.
    """
    validated_cfg = resolve_validated_worker_settings(settings_obj=settings_obj)
    for role in (
        REQUIRED_WORKER_QUEUE_ROLE,
        REQUIRED_WORKER_PARSE_ROLE,
        REQUIRED_WORKER_APPLY_ROLE,
    ):
        resolve_worker_database_url(role, settings_obj=validated_cfg)
    return {
        "queue_session_factory": get_queue_session_factory(settings_obj=validated_cfg),
        "heartbeat_autocommit_engine": get_heartbeat_autocommit_engine(settings_obj=validated_cfg),
        "parse_raw_session_factory": get_parse_raw_session_factory(settings_obj=validated_cfg),
        "t2_session_factory": get_t2_session_factory(settings_obj=validated_cfg),
    }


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
