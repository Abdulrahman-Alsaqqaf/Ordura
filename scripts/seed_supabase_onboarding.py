"""Explicit, transactional onboarding for the ORDURA Supabase project."""

import asyncio
import os
from getpass import getpass

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.core.config import validate_app_database_url
from backend.app.core.database import create_app_async_engine
from backend.app.core.rls import SETTING_PLATFORM_ADMIN, set_config_param, set_platform_admin_context, set_tenant_context
from backend.app.core.security import hash_password
from backend.app.schemas.auth import LoginRequest
from scripts.seed_phase2_mvp_fixtures import (
    SYNTHETIC_FIXTURE_SPEC,
    _ensure_branch_mapping,
    _get_or_create_integration,
    _upsert_branch,
    _upsert_partner_and_source_config,
    _upsert_tenant,
    _upsert_user,
)


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value or value.startswith("REPLACE_WITH_"):
        raise SystemExit(f"Set {name} before running onboarding.")
    return value


async def main() -> None:
    if required("ORDURA_ONBOARD_PROJECT") != "wkelgjokinaypkwumbyh":
        raise SystemExit("Confirm the ORDURA Supabase project in ORDURA_ONBOARD_PROJECT.")
    dsn = validate_app_database_url(required("APP_DATABASE_URL"))
    url = make_url(dsn)
    if (
        url.username != "ordura_app.wkelgjokinaypkwumbyh"
        or url.host != "aws-0-eu-central-1.pooler.supabase.com"
        or url.port != 5432
        or url.database != "postgres"
    ):
        raise SystemExit("Onboarding requires the restricted app role on the ORDURA Session Pooler.")

    tenant_name, tenant_slug = required("ORDURA_TENANT_NAME"), required("ORDURA_TENANT_SLUG")
    branch_name, branch_code = required("ORDURA_BRANCH_NAME"), required("ORDURA_BRANCH_CODE")
    city = required("ORDURA_BRANCH_CITY")
    credentials = []
    for kind, role in (("ADMIN", "RESTAURANT_ADMIN"), ("CASHIER", "CASHIER")):
        email = required(f"ORDURA_{kind}_EMAIL").lower()
        password = getpass(f"{kind} password (existing logins are preserved): ")
        try:
            LoginRequest(email=email, password=password)
        except ValueError:
            raise SystemExit(f"Invalid {kind} login fields.") from None
        if len(password) < 16:
            raise SystemExit("Use a password of at least 16 characters.")
        credentials.append((email, required(f"ORDURA_{kind}_NAME"), role, hash_password(password)))
    if credentials[0][0] == credentials[1][0]:
        raise SystemExit("Use different emails for administrator and cashier.")
    stores = {k: required(f"ORDURA_{k.upper()}_STORE_ID") for k in ("wassali", "luqma")}

    engine = create_app_async_engine(dsn)
    bindings = []
    try:
        async with async_sessionmaker(engine).begin() as session:
            await session.execute(text("SELECT pg_advisory_xact_lock(84197035641)"))
            # All work rolls back if the target lacks the deployed schema.
            await session.execute(text("SELECT id FROM public.outbound_sync_events LIMIT 0"))
            await set_platform_admin_context(session)
            tenant = await _upsert_tenant(session, name=tenant_name, slug=tenant_slug)
            await set_config_param(session, SETTING_PLATFORM_ADMIN, "false")
            await set_tenant_context(session, tenant)
            branch = await _upsert_branch(session, tenant_id=tenant, name=branch_name, code=branch_code, city=city)
            users = []
            for email, name, role, password_hash in credentials:
                user_id = await _upsert_user(
                    session, tenant_id=tenant, email=email, full_name=name, role=role,
                    password_hash=password_hash,
                )
                match = await session.execute(text("""
                    SELECT id FROM public.users
                    WHERE id = :user_id AND tenant_id = :tenant AND role = :role AND is_active
                """), {"user_id": user_id, "tenant": tenant, "role": role})
                if match.scalar_one_or_none() is None:
                    raise RuntimeError("The existing login does not match the active tenant and role.")
                users.append(user_id)
            await session.execute(text("""
                INSERT INTO public.user_branch_assignments (tenant_id, user_id, branch_id)
                VALUES (:tenant, :cashier, :branch)
                ON CONFLICT (user_id, branch_id) DO NOTHING
            """), {"tenant": tenant, "cashier": users[1], "branch": branch})

            for brand, code, name in (("wassali", "mock_partner_a", "وصّلي"), ("luqma", "mock_partner_b", "لقمة")):
                spec = SYNTHETIC_FIXTURE_SPEC["partners"][code]
                source = spec["source_config"]
                await set_platform_admin_context(session)
                partner = await _upsert_partner_and_source_config(
                    session, name=name, code=code, adapter_name=code,
                    freshness_mode=source["freshness_mode"],
                    require_freshness_token=source["require_freshness_token"],
                    latest_snapshot_guaranteed=source["latest_snapshot_guaranteed"],
                    declared_timezone=source["declared_timezone"],
                    status_mappings_v1=tuple(spec["status_mappings_v1"].items()),
                    published_by_user_id=users[0],
                )
                await set_config_param(session, SETTING_PLATFORM_ADMIN, "false")
                await set_tenant_context(session, tenant)
                integration = await _get_or_create_integration(session, tenant_id=tenant, source_id=partner)
                await _ensure_branch_mapping(
                    session, tenant_id=tenant, branch_id=branch,
                    integration_id=integration, external_store_id=stores[brand],
                )
                resolved_branch = await session.scalar(text("""
                    SELECT branch_id FROM public.branch_partner_mappings
                    WHERE integration_id = :integration AND external_store_id = :store AND is_active
                """), {"integration": integration, "store": stores[brand]})
                if resolved_branch != branch:
                    raise RuntimeError("Store ID is already mapped to a different or inactive branch.")
                bindings.append((brand, code, integration))
    finally:
        await engine.dispose()

    for brand, code, integration in bindings:
        print(f"{brand}: source_code={code} tenant_id={tenant} integration_id={integration}")


if __name__ == "__main__":
    asyncio.run(main())
