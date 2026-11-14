"""
ORDURA Multi-Tenant Row-Level Security (RLS) Context Management.

This module provides transaction-scoped security context helpers and utilities
for PostgreSQL Row-Level Security (RLS) enforcement.

Key Architectural Guarantees:
1. Least Privilege Execution: Session switches locally to the unprivileged role
   `ordura_app` (`NOSUPERUSER`, `NOBYPASSRLS`) via `SET LOCAL ROLE ordura_app`.
2. Transaction Scoping: All session variables are injected using PostgreSQL
   `set_config(setting_name, new_value, true)` where `is_local = true`,
   ensuring settings automatically expire upon transaction commit or rollback
   and never leak across pooled connections.
3. Injection Protection: Fully parameterized queries prevent SQL injection.
4. Fail-Closed Default: If tenant context is missing or cleared, RLS policies
   default to denying all access (returning 0 rows).
"""

from contextlib import asynccontextmanager
from typing import AsyncGenerator, Optional, Union
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Session setting keys matching PostgreSQL RLS policies
SETTING_TENANT_ID = "ordura.current_tenant_id"
SETTING_PLATFORM_ADMIN = "ordura.is_platform_admin"
SETTING_AUTH_EMAIL = "ordura.auth_email"
SETTING_PARTNER_ID = "ordura.current_partner_id"
APP_ROLE_NAME = "ordura_app"


async def switch_to_app_role(session: AsyncSession) -> None:
    """
    Switches the active role in the current transaction to `ordura_app`.
    Because `SET LOCAL` is used, the role automatically reverts at transaction end.
    """
    await session.execute(text(f"SET LOCAL ROLE {APP_ROLE_NAME}"))


async def set_config_param(
    session: AsyncSession,
    setting_name: str,
    setting_value: Optional[str],
) -> None:
    """
    Sets a transaction-local configuration parameter using PostgreSQL set_config().
    
    Using parameterized query to guarantee protection against SQL injection.
    Setting is_local = true ensures the value is discarded at transaction end.
    """
    val = setting_value if setting_value is not None else ""
    await session.execute(
        text("SELECT set_config(:name, :val, true)"),
        {"name": setting_name, "val": val},
    )


async def set_tenant_context(
    session: AsyncSession,
    tenant_id: Union[str, uuid.UUID],
    enforce_role: bool = True,
) -> None:
    """
    Sets the active tenant ID for RLS filtering in the current transaction.
    
    Args:
        session: Active SQLAlchemy AsyncSession.
        tenant_id: The UUID of the authenticated restaurant tenant.
        enforce_role: If True, switches to `ordura_app` to ensure RLS is enforced.
    """
    if enforce_role:
        await switch_to_app_role(session)
    await set_config_param(session, SETTING_TENANT_ID, str(tenant_id))


async def set_platform_admin_context(
    session: AsyncSession,
    enforce_role: bool = True,
) -> None:
    """
    Grants platform super-admin visibility across all tenants in the current transaction.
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
    Sets the login email filter context to resolve the Auth Login Deadlock on `users`.
    Allows finding the specific user by email before tenant_id or role is known.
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
    Sets the delivery partner context to resolve the Webhook Store Mapping Deadlock.
    Allows matching external store IDs to branch mappings for the calling partner.
    """
    if enforce_role:
        await switch_to_app_role(session)
    await set_config_param(session, SETTING_PARTNER_ID, str(partner_id))


async def clear_rls_context(session: AsyncSession) -> None:
    """
    Clears all ORDURA RLS session parameters within the transaction,
    returning the session to the strict fail-closed state (0 rows).
    """
    await set_config_param(session, SETTING_TENANT_ID, "")
    await set_config_param(session, SETTING_PLATFORM_ADMIN, "false")
    await set_config_param(session, SETTING_AUTH_EMAIL, "")
    await set_config_param(session, SETTING_PARTNER_ID, "")


@asynccontextmanager
async def rls_transaction(
    session: AsyncSession,
    *,
    tenant_id: Optional[Union[str, uuid.UUID]] = None,
    is_platform_admin: bool = False,
    auth_email: Optional[str] = None,
    partner_id: Optional[Union[str, uuid.UUID]] = None,
    enforce_role: bool = True,
) -> AsyncGenerator[AsyncSession, None]:
    """
    Async context manager that wraps a transaction with explicit RLS context.
    
    Example usage:
        async with rls_transaction(session, tenant_id=tenant.id) as s:
            branches = (await s.execute(select(Branch))).scalars().all()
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

        yield session

