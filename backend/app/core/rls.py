"""
ORDURA Multi-Tenant Row-Level Security (RLS) Context Management.

Provides transaction-scoped PostgreSQL security context helpers (`is_local = true`)
designed for direct connections under dedicated least-privilege runtime roles
(`ordura_app`, `ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply`)
without role memberships or `SET ROLE` switching from `postgres`.

Key Architectural Guarantees:
1. Direct Session & Effective Role Verification (F-14): `assert_non_superuser_role(session)`
   verifies BOTH `session_user` and `current_user` (`session_user = current_user`,
   `rolsuper = false`, `rolbypassrls = false`), rejecting any superuser connection even if
   masked via `SET LOCAL ROLE ordura_app`.
2. Verification-Only App Guard: `switch_to_app_role(session)` (and `assert_direct_app_role`)
   strictly verifies direct `ordura_app` identity and NEVER executes `SET LOCAL ROLE`.
3. Transaction Scoping: All session variables are injected via parameterized
   `pg_catalog.set_config(name, val, true)` (`is_local = true`), guaranteeing
   automatic cleanup on COMMIT/ROLLBACK with zero Connection Pool leakage.
4. Fail-Closed Default: Missing/empty `ordura.current_tenant_id` yields `0 rows`.
"""

from contextlib import asynccontextmanager
from typing import AsyncGenerator, Optional, Union
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Session setting keys matching PostgreSQL RLS policies and fencing triggers
SETTING_TENANT_ID = "ordura.current_tenant_id"
SETTING_PLATFORM_ADMIN = "ordura.is_platform_admin"
SETTING_AUTH_EMAIL = "ordura.auth_email"
SETTING_PARTNER_ID = "ordura.current_partner_id"  # Legacy 001 only; removed in Migration 003
SETTING_ACTIVE_ATTEMPT_TOKEN = "ordura.active_attempt_token"
APP_ROLE_NAME = "ordura_app"
WORKER_QUEUE_ROLE_NAME = "ordura_worker_queue"
WORKER_PARSE_ROLE_NAME = "ordura_worker_parse"
WORKER_APPLY_ROLE_NAME = "ordura_worker_apply"
ALLOWED_WORKER_ROLE_NAMES: frozenset[str] = frozenset(
    {
        WORKER_QUEUE_ROLE_NAME,
        WORKER_PARSE_ROLE_NAME,
        WORKER_APPLY_ROLE_NAME,
    }
)


async def assert_non_superuser_role(
    session: AsyncSession,
    *,
    expected_role: Optional[str] = APP_ROLE_NAME,
) -> str:
    """
    Defensively verifies direct least-privilege PostgreSQL session identity (`F-14`,
    `ERD v0.1.6-draft §9.1`, `AGENTS.md §5.D`).

    Verifies BOTH `session_user` (connection opener) and `current_user` (effective executor):
    - Both roles must have `rolsuper = false` and `rolbypassrls = false`.
    - `session_user` MUST equal `current_user` (rejects `SET ROLE` / `SET LOCAL ROLE` masking).
    - When `expected_role` is set (default: `ordura_app`), BOTH `session_user` and
      `current_user` MUST equal `expected_role`.

    Fails closed by raising `RuntimeError` on any violation.
    """
    result = await session.execute(
        text(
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
    )
    row = result.mappings().one()
    session_role = str(row["session_role"])
    current_role = str(row["current_role"])

    if row["session_rolsuper"] or row["session_rolbypassrls"]:
        raise RuntimeError(
            f"FAIL-CLOSED RLS GUARD (F-14): session_user '{session_role}' has elevated privileges "
            f"(rolsuper={row['session_rolsuper']}, rolbypassrls={row['session_rolbypassrls']}). "
            "Connect directly using a least-privilege non-superuser role."
        )
    if row["current_rolsuper"] or row["current_rolbypassrls"]:
        raise RuntimeError(
            f"FAIL-CLOSED RLS GUARD (F-14): current_user '{current_role}' has elevated privileges "
            f"(rolsuper={row['current_rolsuper']}, rolbypassrls={row['current_rolbypassrls']}). "
            "Connect directly using a least-privilege non-superuser role."
        )
    if session_role != current_role:
        raise RuntimeError(
            f"FAIL-CLOSED RLS GUARD (F-14): Role switching detected "
            f"(session_user='{session_role}', current_user='{current_role}'). "
            "SET ROLE / SET LOCAL ROLE masking is strictly forbidden."
        )
    if expected_role is not None and (
        session_role != expected_role or current_role != expected_role
    ):
        raise RuntimeError(
            f"FAIL-CLOSED RLS GUARD (F-14): Expected direct PostgreSQL role '{expected_role}', "
            f"but connected with session_user='{session_role}', current_user='{current_role}'."
        )
    return session_role


async def assert_direct_app_role(session: AsyncSession) -> str:
    """Verifies that the active session is connected directly as `ordura_app` (F-14)."""
    return await assert_non_superuser_role(session, expected_role=APP_ROLE_NAME)


async def assert_direct_worker_role(session: AsyncSession, expected_role: str) -> str:
    """
    Verifies that the active session is connected directly as one of the 3 least-privilege
    worker roles (`ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply`) with
    `session_user == current_user == expected_role`, `rolsuper = false`, `rolbypassrls = false`.

    NEVER executes `SET ROLE` or `SET LOCAL ROLE`. Fails closed on any mismatch.
    """
    if expected_role not in ALLOWED_WORKER_ROLE_NAMES:
        raise RuntimeError(
            f"FAIL-CLOSED RLS GUARD (F-14): Expected role '{expected_role}' is not an approved "
            f"worker role ({sorted(ALLOWED_WORKER_ROLE_NAMES)})."
        )
    return await assert_non_superuser_role(session, expected_role=expected_role)


async def assert_direct_worker_queue_role(session: AsyncSession) -> str:
    """Verifies direct `ordura_worker_queue` identity (F-14 parity)."""
    return await assert_direct_worker_role(session, WORKER_QUEUE_ROLE_NAME)


async def assert_direct_worker_parse_role(session: AsyncSession) -> str:
    """Verifies direct `ordura_worker_parse` identity (F-14 parity)."""
    return await assert_direct_worker_role(session, WORKER_PARSE_ROLE_NAME)


async def assert_direct_worker_apply_role(session: AsyncSession) -> str:
    """Verifies direct `ordura_worker_apply` identity (F-14 parity)."""
    return await assert_direct_worker_role(session, WORKER_APPLY_ROLE_NAME)


async def switch_to_app_role(session: AsyncSession) -> None:
    """
    Verification-only compatibility guard ensuring the current transaction executes
    directly as `ordura_app` (`session_user = current_user = 'ordura_app'`,
    `rolsuper = false`, `rolbypassrls = false`).

    F-14 Remediation: Operational `SET LOCAL ROLE` switching has been completely removed.
    Any session opened as `postgres` or any role other than `ordura_app` (even if masked via
    `SET LOCAL ROLE ordura_app`) fails closed with `RuntimeError`.
    """
    await assert_direct_app_role(session)


async def set_config_param(
    session: AsyncSession,
    setting_name: str,
    setting_value: Optional[str],
) -> None:
    """
    Sets a transaction-local configuration parameter using `pg_catalog.set_config()`.

    Uses parameterized SQL to prevent SQL injection.
    Setting `is_local = true` ensures the value is discarded automatically at transaction end.
    """
    val = setting_value if setting_value is not None else ""
    await session.execute(
        text("SELECT pg_catalog.set_config(:name, :val, true)"),
        {"name": setting_name, "val": val},
    )


async def set_tenant_context(
    session: AsyncSession,
    tenant_id: Union[str, uuid.UUID],
    enforce_role: bool = True,
) -> None:
    """
    Sets `ordura.current_tenant_id` (`is_local = true`) for RLS filtering in the current transaction.
    """
    if enforce_role:
        await switch_to_app_role(session)
    await set_config_param(session, SETTING_TENANT_ID, str(tenant_id))


async def set_platform_admin_context(
    session: AsyncSession,
    enforce_role: bool = True,
) -> None:
    """
    Grants platform super-admin visibility (`ordura.is_platform_admin = 'true'`)
    strictly for `ordura_app` administrative transactions.
    """
    if enforce_role:
        await switch_to_app_role(session)
    await set_config_param(session, SETTING_PLATFORM_ADMIN, "true")


async def set_auth_email_context(
    session: AsyncSession,
    email: str,
    enforce_role: bool = True,
) -> None:
    """
    Sets `ordura.auth_email` (`is_local = true`) for login email lookup on `users`.
    """
    if enforce_role:
        await switch_to_app_role(session)
    await set_config_param(session, SETTING_AUTH_EMAIL, email.strip().lower())


async def set_partner_context(
    session: AsyncSession,
    partner_id: Union[str, uuid.UUID],
    enforce_role: bool = True,
) -> None:
    """
    Legacy Phase 1 helper (`ordura.current_partner_id`).
    Deprecated in Phase 1 MVP (`ERD §2.2`, `§9.4`): removed from `branch_partner_mappings` RLS
    in Migration 003 in favor of `ordura.current_tenant_id`.
    """
    if enforce_role:
        await switch_to_app_role(session)
    await set_config_param(session, SETTING_PARTNER_ID, str(partner_id))


async def set_active_attempt_token(
    session: AsyncSession,
    attempt_token: Union[str, uuid.UUID],
) -> None:
    """
    Sets `ordura.active_attempt_token` (`is_local = true`) for Lease Fencing (`LK-2`)
    enforced by `trg_jobs_state_transition_guard` and `trg_job_attempts_write_once_guard`.
    """
    await set_config_param(session, SETTING_ACTIVE_ATTEMPT_TOKEN, str(attempt_token))


async def clear_rls_context(session: AsyncSession) -> None:
    """
    Clears all ORDURA session parameters within the transaction,
    returning the session to the strict fail-closed state (0 rows).
    """
    await set_config_param(session, SETTING_TENANT_ID, "")
    await set_config_param(session, SETTING_PLATFORM_ADMIN, "false")
    await set_config_param(session, SETTING_AUTH_EMAIL, "")
    await set_config_param(session, SETTING_PARTNER_ID, "")
    await set_config_param(session, SETTING_ACTIVE_ATTEMPT_TOKEN, "")


@asynccontextmanager
async def rls_transaction(
    session: AsyncSession,
    *,
    tenant_id: Optional[Union[str, uuid.UUID]] = None,
    is_platform_admin: bool = False,
    auth_email: Optional[str] = None,
    partner_id: Optional[Union[str, uuid.UUID]] = None,
    active_attempt_token: Optional[Union[str, uuid.UUID]] = None,
    enforce_role: bool = True,
) -> AsyncGenerator[AsyncSession, None]:
    """
    Async context manager that wraps a transaction with explicit transaction-local RLS context.
    """
    async with session.begin():
        if enforce_role:
            await switch_to_app_role(session)

        if is_platform_admin:
            await set_platform_admin_context(session, enforce_role=False)
        elif tenant_id is not None:
            await set_tenant_context(session, tenant_id, enforce_role=False)

        if auth_email is not None:
            await set_auth_email_context(session, auth_email, enforce_role=False)

        if partner_id is not None:
            await set_partner_context(session, partner_id, enforce_role=False)

        if active_attempt_token is not None:
            await set_active_attempt_token(session, active_attempt_token)

        yield session


@asynccontextmanager
async def worker_rls_transaction(
    session: AsyncSession,
    *,
    expected_role: str,
    tenant_id: Optional[Union[str, uuid.UUID]] = None,
    active_attempt_token: Optional[Union[str, uuid.UUID]] = None,
) -> AsyncGenerator[AsyncSession, None]:
    """
    Async context manager for worker transactions enforcing direct worker role verification
    and strict single-tenant RLS context without ever executing `SET ROLE` / `SET LOCAL ROLE`
    or setting `ordura.is_platform_admin`.

    Rules:
    - `ordura_worker_parse` and `ordura_worker_apply` MUST supply `tenant_id` (fail-closed).
    - `ordura_worker_queue` operates cross-tenant without `tenant_id` (and may set
      `active_attempt_token` for `TF` lease fencing).
    """
    if expected_role not in ALLOWED_WORKER_ROLE_NAMES:
        raise RuntimeError(
            f"FAIL-CLOSED RLS GUARD (F-14): Unsupported worker role '{expected_role}'."
        )
    if expected_role in {WORKER_PARSE_ROLE_NAME, WORKER_APPLY_ROLE_NAME} and tenant_id is None:
        raise RuntimeError(
            f"FAIL-CLOSED RLS GUARD (F-14): Single-tenant worker role '{expected_role}' "
            "requires an explicit tenant_id before executing any SQL."
        )

    async with session.begin():
        await assert_direct_worker_role(session, expected_role)
        if tenant_id is not None:
            await set_config_param(session, SETTING_TENANT_ID, str(tenant_id))
        if active_attempt_token is not None:
            await set_active_attempt_token(session, active_attempt_token)
        yield session
