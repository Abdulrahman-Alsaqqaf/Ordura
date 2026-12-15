"""
Fail-closed test database safety guard for ORDURA.

Enforces strict isolation so automated functional tests and PoC verification suites
NEVER connect to or mutate `ordura_dev`, the host PostgreSQL service on port 5432,
system databases, or any database outside explicit allowlists.

Mandatory checks:
1. Explicit allowlists separated by scope:
   - functional -> {"ordura_test"} ONLY
   - poc        -> {"ordura_poc_test"} ONLY
   Any other database name (EVEN if it ends with `_test`) is rejected.
2. Localhost allowlist (`localhost`, `127.0.0.1`, `::1`) — rejects remote hosts.
3. Port check — rejects port 5432 unconditionally and requires exact expected isolated port.
4. Mandatory user identity verification — NEVER optional:
   - `assert_safe_test_db_url` requires non-empty `allowed_users` (connection opener).
   - `assert_safe_live_db` and `assert_destructive_ops_allowed` require BOTH:
     * `allowed_users`: explicit allowlist for PostgreSQL `session_user` (who opened the connection)
     * `allowed_current_users`: explicit allowlist for PostgreSQL `current_user` (effective executing identity)
5. Live PostgreSQL verification — queries `current_database()`, `session_user`,
   `current_user`, `current_setting('port')::int`, and `inet_server_port()` after connecting.
6. Destructive operations (`TRUNCATE`, `DROP`, PoC schema reset) are DISABLED by default
   and require BOTH `ENVIRONMENT=testing` AND `ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS=true`
   plus passing all live guard assertions BEFORE any write/destructive SQL runs.
"""

from collections.abc import Collection
from dataclasses import dataclass
import os
import socket
from typing import Any, Literal, Optional, Set
from urllib.parse import unquote, urlparse, urlsplit, urlunsplit

from sqlalchemy import text

GuardScope = Literal["functional", "poc"]

ALLOWED_FUNCTIONAL_TEST_DBS: frozenset[str] = frozenset({"ordura_test"})
ALLOWED_POC_TEST_DBS: frozenset[str] = frozenset({"ordura_poc_test"})
ALLOWED_TEST_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})
FORBIDDEN_DB_NAMES: frozenset[str] = frozenset(
    {"ordura_dev", "postgres", "template0", "template1", ""}
)
FORBIDDEN_TEST_PORTS: frozenset[int] = frozenset({5432})
DEFAULT_ISOLATED_PG_PORT: int = 15432


@dataclass(frozen=True)
class LiveDbIdentity:
    database: str
    session_user: str
    current_user: str
    configured_port: int
    server_port: int


def _parse_user_allowlist(raw: str, *, env_var_name: str) -> frozenset[str]:
    users = frozenset(item.strip() for item in raw.split(",") if item.strip())
    if not users:
        raise RuntimeError(
            f"FAIL-CLOSED DB GUARD: Empty user allowlist in {env_var_name}."
        )
    return users


def _normalize_required_user_allowlist(
    users: Collection[str],
    *,
    param_name: str,
) -> frozenset[str]:
    if users is None or isinstance(users, (str, bytes)):
        raise RuntimeError(
            f"FAIL-CLOSED DB GUARD: '{param_name}' must be a non-empty collection of allowed usernames."
        )
    normalized = frozenset(str(u).strip() for u in users if str(u).strip())
    if not normalized:
        raise RuntimeError(
            f"FAIL-CLOSED DB GUARD: '{param_name}' must be non-empty; user verification cannot be bypassed."
        )
    return normalized


def get_allowed_functional_session_users() -> frozenset[str]:
    """Single source of truth for allowed connection-opening users (`session_user`) in functional tests."""
    raw = os.environ.get("ORDURA_TEST_PG_USER", "postgres")
    return _parse_user_allowlist(raw, env_var_name="ORDURA_TEST_PG_USER")


def get_allowed_functional_effective_users() -> frozenset[str]:
    """Single source of truth for allowed effective executing users (`current_user`) in functional tests."""
    raw = os.environ.get("ORDURA_TEST_EFFECTIVE_USERS", "").strip()
    if raw:
        return _parse_user_allowlist(raw, env_var_name="ORDURA_TEST_EFFECTIVE_USERS")
    return get_allowed_functional_session_users()


def get_allowed_poc_admin_users() -> frozenset[str]:
    """Single source of truth for allowed bootstrap/admin users in isolated PoC tests."""
    raw = os.environ.get("ORDURA_POC_ADMIN_USER", "postgres")
    return _parse_user_allowlist(raw, env_var_name="ORDURA_POC_ADMIN_USER")


def get_allowed_dbs_for_scope(scope: GuardScope) -> frozenset[str]:
    if scope == "functional":
        return ALLOWED_FUNCTIONAL_TEST_DBS
    if scope == "poc":
        return ALLOWED_POC_TEST_DBS
    raise RuntimeError(f"FAIL-CLOSED DB GUARD: Unsupported guard scope '{scope}'.")


def get_expected_isolated_port() -> int:
    raw = os.environ.get("ORDURA_ISOLATED_PG_PORT", str(DEFAULT_ISOLATED_PG_PORT)).strip()
    try:
        port = int(raw)
    except ValueError as exc:
        raise RuntimeError(
            f"FAIL-CLOSED DB GUARD: Invalid ORDURA_ISOLATED_PG_PORT='{raw}'."
        ) from exc
    if port in FORBIDDEN_TEST_PORTS or port <= 0 or port > 65535:
        raise RuntimeError(
            f"FAIL-CLOSED DB GUARD: Forbidden or out-of-range test port '{port}'. "
            "Host PostgreSQL service port 5432 is strictly forbidden for isolated tests."
        )
    return port


def extract_db_name_from_url(url: str) -> str:
    """Extracts the PostgreSQL database name from a connection URL."""
    if not url or not isinstance(url, str):
        return ""
    parsed = urlparse(url.strip())
    path = (parsed.path or "").lstrip("/")
    if not path:
        return ""
    return unquote(path.split("/")[0])


def assert_safe_test_db_name(
    db_name: str,
    *,
    scope: GuardScope = "functional",
    allowed_names: Optional[Set[str]] = None,
) -> str:
    """
    Validates that a database name is strictly in the explicit allowlist for `scope`.
    Does NOT accept arbitrary `*_test` names. Fails closed by raising RuntimeError.
    """
    scope_allowlist = get_allowed_dbs_for_scope(scope)
    effective_allowlist = (
        frozenset(n.strip().lower() for n in allowed_names)
        if allowed_names is not None
        else scope_allowlist
    )
    if not effective_allowlist or not effective_allowlist.issubset(scope_allowlist):
        raise RuntimeError(
            f"FAIL-CLOSED DB GUARD: Custom allowlist {sorted(effective_allowlist)} "
            f"is outside permitted scope '{scope}' allowlist {sorted(scope_allowlist)}."
        )

    normalized = (db_name or "").strip().lower()
    if not normalized or normalized in FORBIDDEN_DB_NAMES:
        raise RuntimeError(
            f"FAIL-CLOSED DB GUARD: Forbidden target database '{db_name}'. "
            "Tests must never touch ordura_dev or system databases."
        )
    if normalized not in effective_allowlist:
        raise RuntimeError(
            f"FAIL-CLOSED DB GUARD: Target database '{normalized}' is not in "
            f"explicit '{scope}' allowlist {sorted(effective_allowlist)}."
        )
    return normalized


def assert_safe_test_port(port: Optional[int], *, expected_port: Optional[int] = None) -> int:
    target_expected = expected_port if expected_port is not None else get_expected_isolated_port()
    if target_expected in FORBIDDEN_TEST_PORTS:
        raise RuntimeError(
            f"FAIL-CLOSED DB GUARD: Expected port {target_expected} is forbidden (host dev service)."
        )
    if port is None or port in FORBIDDEN_TEST_PORTS or port != target_expected:
        raise RuntimeError(
            f"FAIL-CLOSED DB GUARD: Port '{port}' rejected. Must connect strictly to "
            f"isolated PostgreSQL instance on port {target_expected} (never 5432)."
        )
    return port


def assert_safe_test_host(host: Optional[str]) -> str:
    normalized = (host or "").strip().lower()
    if normalized not in ALLOWED_TEST_HOSTS:
        raise RuntimeError(
            f"FAIL-CLOSED DB GUARD: Host '{host}' rejected. Allowed local hosts: {sorted(ALLOWED_TEST_HOSTS)}."
        )
    return normalized


def assert_isolated_port_available(
    port: Optional[int] = None,
    *,
    host: str = "127.0.0.1",
) -> int:
    """
    Fail-closed pre-flight check BEFORE starting an isolated PostgreSQL cluster.
    Validates host and port (unconditionally rejecting 5432), then probes actual
    OS TCP bind availability on `(host, port)`. Refuses startup on ANY conflict or
    OS port exclusion (e.g., Windows WinNAT) and NEVER auto-switches to another port.
    """
    safe_host = assert_safe_test_host(host)
    target_port = assert_safe_test_port(
        port if port is not None else get_expected_isolated_port(),
        expected_port=port if port is not None else get_expected_isolated_port(),
    )
    family = socket.AF_INET6 if safe_host == "::1" else socket.AF_INET
    bind_addr = (safe_host, target_port) if family == socket.AF_INET else (safe_host, target_port, 0, 0)
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind(bind_addr)
        except OSError as exc:
            raise RuntimeError(
                f"FAIL-CLOSED DB GUARD: Isolated port {safe_host}:{target_port} is unavailable, "
                f"already in use, or excluded by OS ({exc}). Refusing to start or auto-switch ports."
            ) from exc
    return target_port


def assert_safe_test_user(
    user: Optional[str],
    *,
    allowed_users: Collection[str],
    identity_label: str = "user",
) -> str:
    normalized_allowlist = _normalize_required_user_allowlist(
        allowed_users, param_name=f"allowed_{identity_label}s"
    )
    normalized = (user or "").strip()
    if not normalized or normalized not in normalized_allowlist:
        raise RuntimeError(
            f"FAIL-CLOSED DB GUARD: {identity_label} '{user}' rejected. "
            f"Allowed {identity_label}s: {sorted(normalized_allowlist)}."
        )
    return normalized


def assert_safe_test_db_url(
    url: str,
    *,
    scope: GuardScope = "functional",
    allowed_users: Collection[str],
    expected_port: Optional[int] = None,
    allowed_names: Optional[Set[str]] = None,
) -> str:
    """
    Validates host, port, mandatory connection user (`allowed_users`), and explicit
    database allowlist from a connection URL BEFORE opening any database connection.
    """
    if not url or not isinstance(url, str):
        raise RuntimeError("FAIL-CLOSED DB GUARD: Empty database URL.")
    parsed = urlparse(url.strip())
    assert_safe_test_host(parsed.hostname)
    assert_safe_test_port(parsed.port, expected_port=expected_port)
    url_username = unquote(parsed.username) if parsed.username is not None else None
    assert_safe_test_user(
        url_username,
        allowed_users=allowed_users,
        identity_label="session_user",
    )
    db_name = extract_db_name_from_url(url)
    return assert_safe_test_db_name(db_name, scope=scope, allowed_names=allowed_names)


async def assert_safe_live_db(
    session_or_conn: Any,
    *,
    scope: GuardScope = "functional",
    allowed_users: Collection[str],
    allowed_current_users: Collection[str],
    expected_port: Optional[int] = None,
    allowed_names: Optional[Set[str]] = None,
) -> LiveDbIdentity:
    """
    Queries live PostgreSQL identity (`current_database()`, `session_user`,
    `current_user`, `current_setting('port')`, `inet_server_port()`) and fails closed
    on ANY mismatch.

    Separates:
    - `allowed_users`: explicit allowlist for `session_user` (connection opener).
    - `allowed_current_users`: explicit allowlist for `current_user` (effective executor).
    """
    normalized_session_allowlist = _normalize_required_user_allowlist(
        allowed_users, param_name="allowed_users"
    )
    normalized_current_allowlist = _normalize_required_user_allowlist(
        allowed_current_users, param_name="allowed_current_users"
    )

    query = (
        "SELECT current_database() AS db_name, "
        "session_user AS session_user_name, "
        "current_user AS current_user_name, "
        "current_setting('port')::int AS configured_port, "
        "inet_server_port() AS server_port"
    )
    if hasattr(session_or_conn, "fetchrow"):
        row = await session_or_conn.fetchrow(query)
    else:
        result = await session_or_conn.execute(text(query))
        row = result.mappings().one()

    db_name = str(row["db_name"] or "")
    session_user_name = str(row["session_user_name"] or "")
    current_user_name = str(row["current_user_name"] or "")
    configured_port = int(row["configured_port"])
    server_port = int(row["server_port"]) if row["server_port"] is not None else None

    safe_db = assert_safe_test_db_name(db_name, scope=scope, allowed_names=allowed_names)
    safe_cfg_port = assert_safe_test_port(configured_port, expected_port=expected_port)
    safe_srv_port = assert_safe_test_port(server_port, expected_port=expected_port)
    safe_session_user = assert_safe_test_user(
        session_user_name,
        allowed_users=normalized_session_allowlist,
        identity_label="session_user",
    )
    safe_current_user = assert_safe_test_user(
        current_user_name,
        allowed_users=normalized_current_allowlist,
        identity_label="current_user",
    )

    return LiveDbIdentity(
        database=safe_db,
        session_user=safe_session_user,
        current_user=safe_current_user,
        configured_port=safe_cfg_port,
        server_port=safe_srv_port,
    )


async def assert_destructive_ops_allowed(
    session_or_conn: Any,
    *,
    scope: GuardScope,
    allowed_users: Collection[str],
    allowed_current_users: Collection[str],
    operation: str,
    expected_port: Optional[int] = None,
) -> LiveDbIdentity:
    """
    Destructive operations (TRUNCATE, DROP, PoC schema reset) are DISABLED by default.
    Requires ENVIRONMENT=testing, ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS=true, AND passing
    all live database isolation guard checks (including both session_user and current_user).
    """
    if os.environ.get("ENVIRONMENT", "").strip().lower() != "testing":
        raise RuntimeError(
            f"FAIL-CLOSED DB GUARD: Destructive op '{operation}' blocked because ENVIRONMENT != 'testing'."
        )
    if os.environ.get("ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS", "").strip().lower() != "true":
        raise RuntimeError(
            f"FAIL-CLOSED DB GUARD: Destructive op '{operation}' is DISABLED by default. "
            "Set ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS=true strictly inside an isolated test run."
        )
    return await assert_safe_live_db(
        session_or_conn,
        scope=scope,
        expected_port=expected_port,
        allowed_users=allowed_users,
        allowed_current_users=allowed_current_users,
    )


def build_isolated_db_url(
    base_url: str,
    target_db_name: str,
    *,
    scope: GuardScope,
    allowed_users: Collection[str],
    expected_port: Optional[int] = None,
) -> str:
    """
    Safely replaces the database name in `base_url` with `target_db_name` after
    enforcing all host, port, mandatory user, and explicit scope allowlist checks.
    """
    safe_target = assert_safe_test_db_name(target_db_name, scope=scope)
    parts = urlsplit(base_url.strip())
    if not parts.scheme or not parts.netloc:
        raise RuntimeError("FAIL-CLOSED DB GUARD: Invalid base database URL.")
    candidate = urlunsplit((parts.scheme, parts.netloc, f"/{safe_target}", parts.query, parts.fragment))
    assert_safe_test_db_url(
        candidate,
        scope=scope,
        expected_port=expected_port,
        allowed_users=allowed_users,
    )
    return candidate
