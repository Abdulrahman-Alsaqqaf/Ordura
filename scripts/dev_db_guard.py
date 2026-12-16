"""
ORDURA Dedicated Local Development Database Guard (`DEF-06` / `DEF-07`).

Completely independent of `tests/db_guard.py` (which protects isolated `ordura_test:15432`
and MUST remain untouched). This module strictly protects the local development database
target ONLY:
- `ENVIRONMENT == "development"` (rejects `production`, `testing`, or missing/empty)
- Host strictly loopback (`127.0.0.1`, `localhost`, `::1`)
- Port strictly `5432` (explicitly forbids isolated test port `15432`)
- Database strictly `ordura_dev` (explicitly forbids `ordura_test`, `ordura_poc_test`, etc.;
  only allows maintenance DB `postgres` when `allow_maintenance_db=True` strictly to check
  or create a missing `ordura_dev` database)
- Explicit expected role check per operation (`postgres` admin vs `ordura_migrator` vs `ordura_app`)
- NEVER leaks raw DSNs or passwords in error messages.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import re
from typing import Any, Mapping, Optional, Set
from urllib.parse import urlparse

DEV_REQUIRED_ENVIRONMENT: str = "development"
DEV_REQUIRED_PORT: int = 5432
DEV_REQUIRED_DATABASE: str = "ordura_dev"
DEV_ALLOWED_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
FORBIDDEN_TEST_PORT: int = 15432
FORBIDDEN_TEST_DATABASES: frozenset[str] = frozenset({"ordura_test", "ordura_poc_test"})

_PG_URI_CRED_RE = re.compile(
    r"(postgres(?:ql)?(?:\+asyncpg)?://[^:\s]+:)([^@\s]+)(@)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LiveDevDbIdentity:
    """Verified live PostgreSQL identity of the local development target."""

    database: str
    server_addr: str
    server_port: int
    session_user: str
    current_user: str
    server_version: str


def redact_dsn_text(raw: str) -> str:
    """Scrubs PostgreSQL URI credentials from any log/error string."""
    return _PG_URI_CRED_RE.sub(r"\1<REDACTED>\3", raw)


def assert_development_environment(env: Optional[Mapping[str, str]] = None) -> str:
    """
    Fail-closed environment check for `ordura_dev` bootstrap and seeding (`DEF-06`, `DEF-07`).
    Permits ONLY `ENVIRONMENT='development'`; explicitly rejects missing, `production`,
    `testing`, and any other value.
    """
    source = env if env is not None else os.environ
    env_val = (source.get("ENVIRONMENT") or "").strip().lower()
    if env_val != DEV_REQUIRED_ENVIRONMENT:
        raise RuntimeError(
            "FAIL-CLOSED DEV GUARD: Development bootstrap/seed is permitted ONLY when "
            f"ENVIRONMENT='{DEV_REQUIRED_ENVIRONMENT}', got ENVIRONMENT={env_val!r}."
        )
    return env_val


def assert_safe_dev_db_url(
    url: Optional[str],
    *,
    allowed_users: Set[str] | frozenset[str],
    allow_maintenance_db: bool = False,
    env: Optional[Mapping[str, str]] = None,
) -> str:
    """
    Fail-closed URL guard for `ordura_dev @ 127.0.0.1:5432` (`DEF-06`, `DEF-07`).

    Verifies without echoing credentials:
    1. `ENVIRONMENT == 'development'`.
    2. Valid PostgreSQL scheme (`postgresql` or `postgresql+asyncpg`).
    3. Loopback host (`127.0.0.1`, `localhost`, `::1`).
    4. Exact port `5432` (never `15432`).
    5. Exact database `ordura_dev` (or `postgres` ONLY when `allow_maintenance_db=True`).
    6. Username strictly within `allowed_users`.
    """
    assert_development_environment(env=env)

    if url is None or not isinstance(url, str) or not url.strip():
        raise RuntimeError(
            "FAIL-CLOSED DEV GUARD: Database URL is required and must be non-empty "
            "(fallback to default DSN or isolated test DPAPI is forbidden)."
        )

    cleaned = url.strip()
    try:
        parsed = urlparse(cleaned)
    except Exception:
        raise RuntimeError(
            "FAIL-CLOSED DEV GUARD: Malformed PostgreSQL URL (credentials redacted)."
        ) from None

    scheme = (parsed.scheme or "").strip().lower()
    if scheme not in {"postgresql", "postgresql+asyncpg"}:
        raise RuntimeError(
            f"FAIL-CLOSED DEV GUARD: Unsupported URL scheme {scheme!r}; "
            "expected 'postgresql' or 'postgresql+asyncpg'."
        )

    host = (parsed.hostname or "").strip().lower()
    if host not in DEV_ALLOWED_HOSTS:
        raise RuntimeError(
            f"FAIL-CLOSED DEV GUARD: Refusing non-loopback host {host!r}; "
            f"allowed hosts are {sorted(DEV_ALLOWED_HOSTS)}."
        )

    try:
        port = parsed.port
    except ValueError:
        raise RuntimeError(
            "FAIL-CLOSED DEV GUARD: Invalid port in database URL (credentials redacted)."
        ) from None

    if port == FORBIDDEN_TEST_PORT:
        raise RuntimeError(
            f"FAIL-CLOSED DEV GUARD: Refusing isolated test port {FORBIDDEN_TEST_PORT}. "
            "Development bootstrap/seed MUST target local port 5432 only."
        )
    if port != DEV_REQUIRED_PORT:
        raise RuntimeError(
            f"FAIL-CLOSED DEV GUARD: Refusing port {port!r}; expected {DEV_REQUIRED_PORT}."
        )

    db_name = (parsed.path or "").lstrip("/").strip()
    if db_name.lower() in FORBIDDEN_TEST_DATABASES:
        raise RuntimeError(
            f"FAIL-CLOSED DEV GUARD: Refusing test database {db_name!r}. "
            "Development bootstrap/seed MUST target 'ordura_dev' only."
        )
    allowed_dbs = {DEV_REQUIRED_DATABASE}
    if allow_maintenance_db:
        allowed_dbs.add("postgres")
    if db_name not in allowed_dbs:
        raise RuntimeError(
            f"FAIL-CLOSED DEV GUARD: Refusing database {db_name!r}; "
            f"expected one of {sorted(allowed_dbs)}."
        )

    username = (parsed.username or "").strip()
    if not username or username not in allowed_users:
        role_label = username if username else "<missing>"
        raise RuntimeError(
            f"FAIL-CLOSED DEV GUARD: Refusing role {role_label!r}; "
            f"expected one of {sorted(allowed_users)}."
        )

    return cleaned


async def assert_safe_live_dev_db(
    conn: Any,
    *,
    allowed_users: Set[str] | frozenset[str],
    allow_maintenance_db: bool = False,
) -> LiveDevDbIdentity:
    """
    Live in-connection identity verification inside PostgreSQL for `ordura_dev:5432`.
    Supports both `asyncpg.Connection` and SQLAlchemy `AsyncSession`/`AsyncConnection`.
    """
    query = (
        "SELECT current_database() AS db, "
        "COALESCE(host(inet_server_addr()), 'local') AS addr, "
        "COALESCE(inet_server_port(), 0) AS port, "
        "session_user::text AS session_user, "
        "current_user::text AS current_user, "
        "current_setting('server_version') AS server_version"
    )
    if hasattr(conn, "fetchrow"):
        row = await conn.fetchrow(query)
        db = str(row["db"])
        addr = str(row["addr"])
        port = int(row["port"])
        su = str(row["session_user"])
        cu = str(row["current_user"])
        ver = str(row["server_version"])
    else:
        from sqlalchemy import text

        res = (await conn.execute(text(query))).mappings().one()
        db = str(res["db"])
        addr = str(res["addr"])
        port = int(res["port"])
        su = str(res["session_user"])
        cu = str(res["current_user"])
        ver = str(res["server_version"])

    allowed_dbs = {DEV_REQUIRED_DATABASE}
    if allow_maintenance_db:
        allowed_dbs.add("postgres")

    if db not in allowed_dbs:
        raise RuntimeError(
            f"FAIL-CLOSED LIVE DEV GUARD: Connected to unexpected database {db!r}; "
            f"expected one of {sorted(allowed_dbs)}."
        )
    if port != DEV_REQUIRED_PORT:
        raise RuntimeError(
            f"FAIL-CLOSED LIVE DEV GUARD: Connected to unexpected port {port}; "
            f"expected {DEV_REQUIRED_PORT}."
        )
    if addr not in {"127.0.0.1", "::1"}:
        raise RuntimeError(
            f"FAIL-CLOSED LIVE DEV GUARD: Connected to non-loopback address {addr!r}."
        )
    if su not in allowed_users or cu not in allowed_users:
        raise RuntimeError(
            f"FAIL-CLOSED LIVE DEV GUARD: Unexpected connection role "
            f"(session_user={su!r}, current_user={cu!r}); expected {sorted(allowed_users)}."
        )

    return LiveDevDbIdentity(
        database=db,
        server_addr=addr,
        server_port=port,
        session_user=su,
        current_user=cu,
        server_version=ver,
    )


__all__ = [
    "DEV_ALLOWED_HOSTS",
    "DEV_REQUIRED_DATABASE",
    "DEV_REQUIRED_ENVIRONMENT",
    "DEV_REQUIRED_PORT",
    "FORBIDDEN_TEST_DATABASES",
    "FORBIDDEN_TEST_PORT",
    "LiveDevDbIdentity",
    "assert_development_environment",
    "assert_safe_dev_db_url",
    "assert_safe_live_dev_db",
    "redact_dsn_text",
]
