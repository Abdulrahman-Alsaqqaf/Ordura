"""
Fills an empty local `ordura_dev` database with a multi-restaurant volume for load and isolation tests.

    python scripts/seed_load_dataset.py --tenants 10 --orders-per-tenant 20000

Local only: `scripts/dev_db_guard.py` accepts nothing but `ordura_dev @ 127.0.0.1:5432`, and the script stops
when the database already holds restaurants. Needs `ORDURA_DEV_ADMIN_URL` and `ORDURA_DEV_SEED_PASSWORD`.
Every row is invented; none of it is a real restaurant's sales.
"""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
import sys
import time

import asyncpg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.core.security import hash_password  # noqa: E402
from scripts.bootstrap_dev_database import DEV_ADMIN_URL_ENV  # noqa: E402
from scripts.dev_db_guard import assert_development_environment, assert_safe_dev_db_url  # noqa: E402

STATEMENTS = (
    """insert into tenants(name, slug) select 'مطعم حمل ' || t, 'load-' || t from generate_series(1, $1::int) t""",
    """insert into branches(tenant_id, name, code, city)
       select t.id, 'فرع ' || b, 'B' || b, 'صنعاء' from tenants t, generate_series(1, 2) b""",
    """insert into users(tenant_id, email, hashed_password, full_name, role)
       select id, 'admin@' || slug || '.example', $1, 'مدير', 'RESTAURANT_ADMIN' from tenants
       union all select id, 'cashier@' || slug || '.example', $1, 'كاشير', 'CASHIER' from tenants""",
    """insert into users(tenant_id, email, hashed_password, full_name, role)
       values (null, 'platform@load.example', $1, 'المنصة', 'PLATFORM_SUPER_ADMIN')""",
    """insert into user_branch_assignments(tenant_id, user_id, branch_id)
       select u.tenant_id, u.id, b.id from users u join branches b on b.tenant_id = u.tenant_id and b.code = 'B1'
       where u.role = 'CASHIER'""",
    """insert into delivery_partners(name, code, adapter_name)
       values ('وصّلي', 'mock_partner_a', 'mock_partner_a'), ('لقمة', 'mock_partner_b', 'mock_partner_b')""",
    """insert into integrations(tenant_id, source_id) select t.id, p.id from tenants t, delivery_partners p""",
    """insert into branch_partner_mappings(tenant_id, branch_id, integration_id, external_store_id)
       select b.tenant_id, b.id, i.id, t.slug || '-' || b.code || '-' || p.code
       from branches b join tenants t on t.id = b.tenant_id join integrations i on i.tenant_id = b.tenant_id
       join delivery_partners p on p.id = i.source_id""",
    """insert into menu_items(tenant_id, internal_sku, canonical_name_ar, category, base_price, currency)
       select t.id, 'S' || m, 'صنف ' || m, 'قسم ' || (m % 5), 500 + m * 100, 'YER'
       from tenants t, generate_series(1, 40) m""",
    """insert into partner_menu_item_mappings(tenant_id, integration_id, external_store_id, external_item_id,
           menu_item_id, match_method)
       select m.tenant_id, x.integration_id, x.external_store_id, m.internal_sku, m.id, 'EXTERNAL_ID'
       from menu_items m join branch_partner_mappings x on x.tenant_id = m.tenant_id where m.internal_sku <> 'S40'""",
    """insert into menu_item_partner_prices(tenant_id, menu_item_id, integration_id, override_price, currency)
       select m.tenant_id, m.id, i.id, m.base_price + 150, 'YER'
       from menu_items m join integrations i on i.tenant_id = m.tenant_id where m.internal_sku in ('S1', 'S7')""",
    """insert into partner_sync_states(tenant_id, integration_id, entity_type, entity_id, sync_status)
       select m.tenant_id, i.id, 'PARTNER_PRICE', m.id, 'PENDING'
       from menu_items m join integrations i on i.tenant_id = m.tenant_id where m.internal_sku in ('S1', 'S9')""",
    # A year of orders. The last 30 per restaurant are still open; the rest reached the courier or were cancelled.
    """insert into orders(tenant_id, branch_id, source_id, integration_id, external_order_id, placed_at, status,
           status_event_time, status_received_at, status_origin, currency, total_amount, delivery_fee, content_hash)
       select t.id, b.ids[1 + n % 2], i.source_id, i.id, 'L-' || n, at, st, at, at, 'SOURCE', 'YER',
              1500 + (n * 37) % 9000, 550, repeat('0', 64)
       from tenants t
       cross join lateral (select array_agg(id order by code) ids from branches where tenant_id = t.id) b
       cross join generate_series(1, $1::int) n
       join lateral (select id, source_id from integrations where tenant_id = t.id
                     order by source_id offset n % 2 limit 1) i on true
       cross join lateral (select now() - (n * interval '365 days' / $1::int) as at,
           case when n <= 30 then 'NEW' when n % 25 = 0 then 'CANCELLED' else 'DELIVERED' end as st) s""",
    """insert into order_items(tenant_id, order_id, line_no, external_item_id, item_name, unit_price, quantity,
           line_total, menu_item_id)
       select o.tenant_id, o.id, l, m.internal_sku, m.canonical_name_ar, m.base_price, l, m.base_price * l, m.id
       from orders o cross join generate_series(1, 2) l
       join menu_items m on m.tenant_id = o.tenant_id
        and m.internal_sku = 'S' || (1 + (substr(o.external_order_id, 3)::int * 7 + l * 3) % 40)""",
    """insert into order_operations_states(tenant_id, order_id, branch_id, operational_status, accept_deadline_at,
           reason, created_at)
       select tenant_id, id, branch_id,
              case status when 'NEW' then 'PENDING_RESTAURANT' when 'CANCELLED' then 'CANCELLED_EXCEPTION'
                          else 'HANDED_TO_COURIER' end,
              placed_at + interval '10 minutes', case status when 'CANCELLED' then 'ألغاه العميل' end, placed_at
       from orders""",
)


async def seed(tenants: int, orders: int) -> None:
    assert_development_environment()
    url = os.environ[DEV_ADMIN_URL_ENV].rsplit("/", 1)[0] + "/ordura_dev"
    assert_safe_dev_db_url(url, allowed_users={"postgres"})
    password_hash = hash_password(os.environ["ORDURA_DEV_SEED_PASSWORD"])
    db = await asyncpg.connect(url)
    try:
        if await db.fetchval("select exists(select 1 from tenants)"):
            raise SystemExit("The database already holds restaurants; use an empty ordura_dev.")
        started = time.perf_counter()
        async with db.transaction():
            for sql in STATEMENTS:
                args = [password_hash] if "hashed_password" in sql else (
                    [tenants] if sql.startswith("insert into tenants") else [orders] if "$1" in sql else [])
                await db.execute(sql, *args)
        await db.execute("analyze")
        counts = await db.fetchrow("select (select count(*) from orders) o, (select count(*) from order_items) i")
        print(f"{tenants} restaurants, {counts['o']} orders, {counts['i']} items "
              f"in {time.perf_counter() - started:.0f}s")
    finally:
        await db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenants", type=int, default=10)
    parser.add_argument("--orders-per-tenant", type=int, default=20000)
    options = parser.parse_args()
    asyncio.run(seed(options.tenants, options.orders_per_tenant))
