"""Stage only the reviewed Sanaa catalog in ORDURA production as inactive records."""

import argparse
import asyncio
import json
import os
from decimal import Decimal
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker

CATALOG_PATH = Path(__file__).resolve().parents[1] / "docs/development/sanaa_restaurant_catalog.json"


async def stage_catalog(*, apply: bool) -> None:
    from backend.app.core.config import validate_app_database_url
    from backend.app.core.database import create_app_async_engine
    from backend.app.core.rls import (
        SETTING_PLATFORM_ADMIN,
        assert_direct_app_role,
        set_config_param,
        set_platform_admin_context,
        set_tenant_context,
    )

    dsn = validate_app_database_url(os.environ.get("APP_DATABASE_URL", ""))
    url = make_url(dsn)
    if (url.username, url.host, url.port, url.database) != (
        "ordura_app.wkelgjokinaypkwumbyh", "aws-0-eu-central-1.pooler.supabase.com", 5432, "postgres"
    ):
        raise SystemExit("This import requires the designated ORDURA production app role and pooler.")

    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    engine = create_app_async_engine(dsn)
    try:
        async with async_sessionmaker(engine)() as session:
            await assert_direct_app_role(session)
            await session.execute(text("SELECT pg_advisory_xact_lock(84197035641)"))
            for restaurant in catalog:
                await set_platform_admin_context(session)
                existing = (await session.execute(text("""
                    SELECT id, slug, name, is_active FROM public.tenants
                    WHERE slug = :slug OR name = :name
                """), restaurant)).mappings().all()
                if existing:
                    if (
                        len(existing) != 1
                        or existing[0]["slug"] != restaurant["slug"]
                        or existing[0]["name"] != restaurant["name"]
                        or existing[0]["is_active"]
                    ):
                        raise RuntimeError(f"Conflicting or active tenant: {restaurant['slug']}")
                    tenant_id = existing[0]["id"]
                else:
                    tenant_id = await session.scalar(text("""
                        INSERT INTO public.tenants (slug, name, is_active)
                        VALUES (:slug, :name, false) RETURNING id
                    """), restaurant)
                await set_config_param(session, SETTING_PLATFORM_ADMIN, "false")
                await set_tenant_context(session, tenant_id)

                branch = {"tenant_id": tenant_id, "branch": restaurant["branch"]}
                await session.execute(text("""
                    INSERT INTO public.branches (tenant_id, code, name, city, is_active)
                    VALUES (:tenant_id, 'SANAA-01', :branch, 'صنعاء', false)
                    ON CONFLICT (tenant_id, code) DO NOTHING
                """), branch)
                stored_branch = (await session.execute(text("""
                    SELECT name, city, is_active FROM public.branches
                    WHERE tenant_id = :tenant_id AND code = 'SANAA-01'
                """), branch)).one()
                if tuple(stored_branch) != (restaurant["branch"], "صنعاء", False):
                    raise RuntimeError(f"Conflicting branch: {restaurant['slug']}")

                for item in restaurant["items"]:
                    price = item["price_yer"]
                    if type(price) is not int or price <= 0:
                        raise ValueError(f"Invalid YER price for {item['sku']}")
                    values = {**item, "tenant_id": tenant_id, "price_yer": Decimal(price)}
                    await session.execute(text("""
                        INSERT INTO public.menu_items (
                            tenant_id, internal_sku, canonical_name_ar, category,
                            base_price, currency, is_active, is_available
                        ) VALUES (:tenant_id, :sku, :name, :category, :price_yer, 'YER', false, false)
                        ON CONFLICT (tenant_id, internal_sku) DO NOTHING
                    """), values)
                    stored = (await session.execute(text("""
                        SELECT canonical_name_ar, category, base_price, currency, is_active, is_available
                        FROM public.menu_items WHERE tenant_id = :tenant_id AND internal_sku = :sku
                    """), values)).one()
                    if tuple(stored) != (item["name"], item["category"], Decimal(price), "YER", False, False):
                        raise RuntimeError(f"Conflicting item: {restaurant['slug']}/{item['sku']}")

            if apply:
                await session.commit()
                result = "Saved inactive catalog"
            else:
                await session.rollback()
                result = "Dry run rolled back"
            print(f"{result}: {len(catalog)} restaurants and {sum(len(entry['items']) for entry in catalog)} menu items.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Persist the inactive catalog in ORDURA.")
    asyncio.run(stage_catalog(apply=parser.parse_args().apply))
