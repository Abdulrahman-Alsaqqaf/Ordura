"""
Live PostgreSQL proofs for the ORDURA -> partner outbox, retry and comparison rules that need real
locks and row-level security. The partner is played by an in-process HTTP transport.

Preconditions: an isolated, migrated and seeded `ordura_test`, never the live database, with its
credentials JSON in `ORDURA_VERIFY_CREDS_FILE` (the same file the S6 live scripts use).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import traceback
from urllib.parse import quote_plus
import uuid

import asyncpg
import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("ENVIRONMENT", "testing")

from backend.app.adapters.outbound.base import PartnerEndpointConfig  # noqa: E402
from backend.app.core.database import create_app_async_engine, create_role_async_engine  # noqa: E402
from backend.app.core.rls import set_tenant_context  # noqa: E402
from backend.app.models.menu_models import MenuItem  # noqa: E402
from backend.app.services.catalog_pricing_service import default_catalog_pricing_service as catalog  # noqa: E402
from backend.app.services.outbound_sync_service import default_outbound_sync_service as sync  # noqa: E402
from backend.app.workers.outbound_sync_worker import run_outbound_once  # noqa: E402

PG_HOST = os.environ.get("ORDURA_VERIFY_PG_HOST", "127.0.0.1")
PG_PORT = int(os.environ.get("ORDURA_VERIFY_PG_PORT", "15432"))
PG_DB = os.environ.get("ORDURA_VERIFY_PG_DB", "ordura_test")
CODES = ("mock_partner_a", "mock_partner_b")
ENDPOINTS = {c: PartnerEndpointConfig(source_code=c, base_url="http://partner.local", sync_token="tok-live-1") for c in CODES}


class Partners:
    """Keeps what each partner app was sent, and answers the comparison from it."""

    def __init__(self) -> None:
        self.items: dict[str, dict[str, dict]] = {"partner_a": {}, "partner_b": {}}
        self.sent: list[tuple[str, dict]] = []
        self.answer = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        brand = request.url.path.split("/")[3]
        if request.method == "GET":
            return httpx.Response(200, json={"items": list(self.items[brand].values()), "promotions": []})
        body = json.loads(request.content)
        self.sent.append((brand, body))
        if self.answer is not None:
            return self.answer
        for item in body.get("items", []):
            held = self.items[brand].get(item["canonicalMenuItemId"])
            if held and held["syncVersion"] > item["syncVersion"]:
                return httpx.Response(200, json={"outcome": "STALE_VERSION_IGNORED"})
            self.items[brand][item["canonicalMenuItemId"]] = item
        return httpx.Response(200, json={"outcome": "APPLIED"})


class World:
    def __init__(self, creds: dict, fixtures: dict) -> None:
        def dsn(scheme: str, role: str) -> str:
            return f"{scheme}://{role}:{quote_plus(creds[role])}@{PG_HOST}:{PG_PORT}/{PG_DB}"

        self.admin_dsn = dsn("postgresql", "postgres")
        self.app = create_app_async_engine(dsn("postgresql+asyncpg", "ordura_app"))
        self.queue = create_role_async_engine(dsn("postgresql+asyncpg", "ordura_worker_queue"))
        self.app_sf = async_sessionmaker(self.app, expire_on_commit=False)
        self.queue_sf = async_sessionmaker(self.queue, expire_on_commit=False)
        self.tenant = uuid.UUID(fixtures["tenant_alpha_id"])
        self.int_a = uuid.UUID(fixtures["int_alpha_a_id"])
        self.int_b = uuid.UUID(fixtures["int_alpha_b_id"])

    async def open(self) -> None:
        self.adm = await asyncpg.connect(self.admin_dsn)
        self.actor = await self.adm.fetchval("SELECT id FROM users WHERE tenant_id = $1 ORDER BY email LIMIT 1", self.tenant)

    async def close(self) -> None:
        await self.adm.close()
        await self.app.dispose()
        await self.queue.dispose()

    async def as_app(self, work, *, commit: bool = True):
        async with self.app_sf() as db:
            await set_tenant_context(db, self.tenant, enforce_role=False)
            result = await work(db)
            if commit:
                await db.commit()
            return result

    async def reset(self) -> Partners:
        """Clears work left by earlier checks, so that the worker picks only this check's events."""
        await self.adm.execute(
            "UPDATE outbound_sync_events SET sync_status='FAILED', locked_by=NULL, locked_until=NULL "
            "WHERE sync_status IN ('PENDING','RETRYING','PROCESSING')"
        )
        await self.adm.execute("DELETE FROM partner_circuit_breakers")
        self.partners = Partners()
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self.partners))
        return self.partners

    async def work_once(self, worker: str = "rel-worker"):
        return await run_outbound_once(
            self.queue_sf, worker_id=worker, endpoint_overrides=ENDPOINTS, http_client=self.client
        )

    async def drain(self) -> None:
        for _ in range(50):
            if await self.work_once() is None:
                return
        raise AssertionError("queue did not empty")

    async def dish(self, integrations=None) -> uuid.UUID:
        """A dish linked to the given apps by number."""
        code = uuid.uuid4().hex[:10]
        item = await self.adm.fetchval(
            "INSERT INTO menu_items (tenant_id, internal_sku, canonical_name_ar, base_price) VALUES ($1,$2,$3,1000) RETURNING id",
            self.tenant, f"REL-{code}", f"طبق {code}",
        )
        for integration in integrations or (self.int_a, self.int_b):
            await self.link(item, integration, f"N-{code}")
        return item

    async def link(self, item: uuid.UUID, integration: uuid.UUID, number: str | None) -> None:
        store = await self.adm.fetchval(
            "SELECT external_store_id FROM branch_partner_mappings WHERE integration_id = $1 LIMIT 1", integration
        )
        await self.adm.execute(
            "INSERT INTO partner_menu_item_mappings (tenant_id, integration_id, external_store_id, external_item_id, "
            "normalized_name_key, menu_item_id, match_method) VALUES ($1,$2,$3,$4,$5,$6,$7)",
            self.tenant, integration, store, number, None if number else f"name-{uuid.uuid4().hex[:8]}", item,
            "EXTERNAL_ID" if number else "NORMALIZED_NAME",
        )

    async def resync(self, item: uuid.UUID, integrations=None):
        return await self.as_app(
            lambda db: sync.resync_item(
                db, tenant_id=self.tenant, actor_user_id=self.actor, menu_item_id=item, integration_ids=integrations
            )
        )

    async def compare(self, item: uuid.UUID) -> dict[uuid.UUID, set[str]]:
        runs = await self.as_app(
            lambda db: sync.run_reconciliation(
                db, tenant_id=self.tenant, actor_user_id=self.actor, endpoint_overrides=ENDPOINTS, http_client=self.client
            )
        )
        return {r.integration_id: {d["issue"] for d in r.drifts if d["entity_id"] == str(item)} for r in runs}

    async def event(self, event_id) -> asyncpg.Record:
        return await self.adm.fetchrow("SELECT * FROM outbound_sync_events WHERE id = $1", event_id)


async def check_manual_retry_follows_the_lock_order(w: World) -> None:
    """A retry that holds the row while it waits for the family lock deadlocks with a price edit."""
    await w.reset()
    item = await w.dish([w.int_a])
    (events, _, _) = await w.resync(item)
    await w.adm.execute("UPDATE outbound_sync_events SET sync_status='FAILED' WHERE id=$1", events[0].id)

    async with w.app_sf() as editor:
        await set_tenant_context(editor, w.tenant, enforce_role=False)
        await sync._acquire_family_lock(
            editor, tenant_id=w.tenant, integration_id=w.int_a, entity_id=item, entity_type="MENU_ITEM"
        )
        retry = asyncio.create_task(
            w.as_app(lambda db: sync.retry_event(db, tenant_id=w.tenant, actor_user_id=w.actor, event_id=events[0].id))
        )
        await asyncio.sleep(0.5)
        assert not retry.done(), "the retry must wait for the family lock"
        free = await w.adm.fetchval(
            "SELECT id FROM outbound_sync_events WHERE id=$1 FOR UPDATE SKIP LOCKED", events[0].id
        )
        await editor.rollback()
        await retry
    assert free is not None, "the waiting retry holds the event row"


async def check_event_that_kills_its_worker_stops(w: World) -> None:
    await w.reset()
    item = await w.dish([w.int_a])
    (events, _, _) = await w.resync(item)
    await w.adm.execute(
        "UPDATE outbound_sync_events SET sync_status='PROCESSING', attempt_count=max_attempts, locked_by='dead', "
        "locked_until=now()-interval '1 minute' WHERE id=$1",
        events[0].id,
    )
    assert await w.work_once() is None
    row = await w.event(events[0].id)
    assert (row["sync_status"], row["last_error_code"]) == ("FAILED", "LEASE_EXPIRED_MAX_ATTEMPTS"), dict(row)
    state = await w.adm.fetchval("SELECT sync_status FROM partner_sync_states WHERE last_event_id=$1", events[0].id)
    assert state == "FAILED", state


async def check_app_left_alone_is_not_called_outdated(w: World) -> None:
    await w.reset()
    item = await w.dish()
    await w.resync(item)
    await w.drain()
    await w.resync(item, [w.int_a])
    await w.drain()
    drifts = await w.compare(item)
    assert drifts[w.int_b] == set(), drifts


async def check_locked_price_hides_a_base_price_change(w: World) -> None:
    """The app keeps its own locked price, so ORDURA does not send it the new base price on purpose."""
    await w.reset()
    item = await w.dish([w.int_a])
    await w.adm.execute(
        "INSERT INTO menu_item_partner_prices (tenant_id, integration_id, menu_item_id, override_price, currency, "
        "is_override_locked) VALUES ($1,$2,$3,1200,'YER',true)",
        w.tenant, w.int_a, item,
    )
    await w.resync(item)
    await w.drain()
    await w.adm.execute("UPDATE menu_items SET base_price=1100, catalog_version=catalog_version+1 WHERE id=$1", item)
    assert (await w.compare(item))[w.int_a] == set()


async def check_missed_update_is_still_found(w: World) -> None:
    partners = await w.reset()
    item = await w.dish()
    await w.resync(item)
    await w.drain()
    partners.answer = httpx.Response(422, json={"error": "no"})
    await w.resync(item, [w.int_a])
    await w.drain()
    partners.answer = None
    drifts = await w.compare(item)
    assert drifts[w.int_a] == {"VERSION_BEHIND"} and drifts[w.int_b] == set(), drifts


async def check_ordura_restored_from_an_older_backup_catches_up(w: World) -> None:
    partners = await w.reset()
    item = await w.dish([w.int_a])
    await w.resync(item)
    await w.drain()
    partners.items["partner_a"][str(item)]["syncVersion"] = 50
    drifts = await w.compare(item)
    assert drifts[w.int_a] == {"VERSION_AHEAD"}, drifts
    (events, _, _) = await w.resync(item)
    await w.drain()
    assert (await w.event(events[0].id))["sync_status"] == "SYNCED"
    assert (await w.compare(item))[w.int_a] == set()


async def check_partner_nulls_do_not_break_the_comparison(w: World) -> None:
    partners = await w.reset()
    item = await w.dish([w.int_a])
    await w.resync(item)
    await w.drain()
    partners.items["partner_a"][str(item)].update(syncVersion=None, basePriceMinor="?")
    assert {"VERSION_BEHIND", "PRICE_MISMATCH"} <= (await w.compare(item))[w.int_a]


async def check_app_dropped_from_an_offer_is_told(w: World) -> None:
    partners = await w.reset()
    item = await w.dish()
    now = datetime.now(timezone.utc)
    promo = await w.as_app(
        lambda db: catalog.create_promotion(
            db, tenant_id=w.tenant, actor_user_id=w.actor, title_ar="عرض", title_en=None, description_ar=None,
            discount_type="PERCENTAGE", discount_value=Decimal("10"), currency=None, starts_at=now,
            ends_at=now + timedelta(days=5), is_active=True, item_ids=[item], integration_ids=[w.int_a, w.int_b],
        )
    )
    await w.drain()
    partners.sent.clear()
    await w.as_app(
        lambda db: catalog.update_promotion(
            db, tenant_id=w.tenant, actor_user_id=w.actor, promotion_id=promo.id, payload={"integration_ids": [w.int_a]}
        )
    )
    await w.drain()
    assert {brand: body["action"] for brand, body in partners.sent} == {"partner_a": "UPSERT", "partner_b": "EXPIRE"}


async def check_app_number_wins_over_a_name_link(w: World) -> None:
    partners = await w.reset()
    item = await w.dish([w.int_a])
    await w.link(item, w.int_a, None)
    await w.resync(item)
    await w.drain()
    assert partners.items["partner_a"][str(item)]["externalItemId"] is not None


async def check_price_edit_and_worker_share_the_item(w: World) -> None:
    """Edits, manual retries and workers on one dish at once: no deadlock, and the last version wins."""
    partners = await w.reset()
    item = await w.dish([w.int_a])

    async def edit() -> None:
        for _ in range(8):
            (events, _, _) = await w.resync(item)
            try:
                await w.as_app(
                    lambda db, e=events[0].id: sync.retry_event(db, tenant_id=w.tenant, actor_user_id=w.actor, event_id=e)
                )
            except Exception as exc:  # Conflict is a correct answer here; a deadlock is not.
                assert type(exc).__name__ == "OutboundSyncConflictError", repr(exc)

    async def work(name: str) -> None:
        for _ in range(25):
            await w.work_once(name)

    await asyncio.gather(edit(), edit(), work("w1"), work("w2"))
    await w.drain()
    version = await w.adm.fetchval("SELECT catalog_version FROM menu_items WHERE id=$1", item)
    assert partners.items["partner_a"][str(item)]["syncVersion"] == version
    sent = [b["items"][0]["syncVersion"] for _, b in partners.sent if b["items"][0]["canonicalMenuItemId"] == str(item)]
    assert sent == sorted(sent), sent


async def main() -> int:
    path = os.environ.get("ORDURA_VERIFY_CREDS_FILE", "").strip()
    if not path or not Path(path).is_file():
        raise SystemExit("ORDURA_VERIFY_CREDS_FILE pointing to the isolated database's credentials JSON is required.")
    if PG_HOST not in ("127.0.0.1", "localhost") or "test" not in PG_DB:
        raise SystemExit("This script writes and deletes rows: it runs on a local test database only.")
    info = json.loads(Path(path).read_text(encoding="utf-8"))
    world = World(info["creds"], info["fixtures"])
    await world.open()
    failed = 0
    try:
        for check in [v for k, v in globals().items() if k.startswith("check_")]:
            try:
                await check(world)
                print(f"PASS {check.__name__}")
            except Exception:
                failed += 1
                print(f"FAIL {check.__name__}\n{traceback.format_exc(limit=-2)}")
            await world.client.aclose()
    finally:
        await world.close()
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
