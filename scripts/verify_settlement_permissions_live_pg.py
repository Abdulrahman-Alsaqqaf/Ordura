"""
Live PostgreSQL checks for settlement money rules, role permissions and branch isolation, through the API.

Runs the real FastAPI app in process against an isolated `ordura_test` database (never 5432 or `ordura_dev`)
migrated to head, connected as `ordura_app` under FORCE RLS. Every run creates its own two restaurants, so it
can be repeated on the same database. Setup rows are written by the bootstrap administrator with triggers and
foreign keys off, because orders normally arrive through the ingestion workers.

Required environment: ENVIRONMENT=testing, APP_DATABASE_URL (ordura_app), ORDURA_BOOTSTRAP_ADMIN_URL (postgres).

    python scripts/verify_settlement_permissions_live_pg.py
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
from pathlib import Path
import sys
import uuid

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import asyncpg
import httpx

from tests.db_guard import assert_safe_test_db_url

NOW = datetime.now(timezone.utc)
START, END = NOW - timedelta(days=2), NOW + timedelta(minutes=1)
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"  -> {detail}"))
    if not ok:
        FAILURES.append(name)


class World:
    """One restaurant with two branches, one delivery app and the accounts a check asks for."""

    def __init__(self, admin: asyncpg.Connection, client: httpx.AsyncClient) -> None:
        self.db, self.http = admin, client
        self.tenant, self.a, self.b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        self.integration = uuid.uuid4()

    async def create(self) -> "World":
        tag = self.tenant.hex[:8]
        await self.db.execute("INSERT INTO tenants (id, name, slug, is_active) VALUES ($1, $2, $2, true)",
                              self.tenant, f"check-{tag}")
        for branch, code in ((self.a, "A"), (self.b, "B")):
            await self.db.execute(
                "INSERT INTO branches (id, tenant_id, name, code, city, is_active) VALUES ($1,$2,$3,$3,'Sanaa',true)",
                branch, self.tenant, code)
        self.source = await self.db.fetchval(
            "INSERT INTO delivery_partners (name, code, adapter_name, is_active) "
            "VALUES ('Check partner','check_partner','mock_partner_a',true) "
            "ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name RETURNING id")
        await self.db.execute(
            "INSERT INTO integrations (id, tenant_id, source_id, is_active) VALUES ($1,$2,$3,true)",
            self.integration, self.tenant, self.source)
        self.admin = await self.user("RESTAURANT_ADMIN")
        return self

    async def user(self, role: str, *branches: uuid.UUID, grants=()) -> dict:
        from backend.app.core.security import create_access_token

        uid, email = uuid.uuid4(), f"{uuid.uuid4().hex}@ordura.example"
        await self.db.execute(
            "INSERT INTO users (id, tenant_id, email, hashed_password, full_name, role, is_active) "
            "VALUES ($1,$2,$3,'x','Check user',$4,true)", uid, self.tenant, email, role)
        for branch in branches:
            await self.db.execute("INSERT INTO user_branch_assignments (tenant_id, user_id, branch_id) VALUES ($1,$2,$3)",
                                  self.tenant, uid, branch)
        for key, branch, granted in grants:
            await self.db.execute(
                "INSERT INTO user_permissions (tenant_id, user_id, permission_key, branch_id, is_granted) "
                "VALUES ($1,$2,$3,$4,$5)", self.tenant, uid, key, branch, granted)
        return {"id": uid, "h": {"Authorization": f"Bearer {create_access_token(uid, self.tenant, role, email)}"}}

    async def order(self, branch: uuid.UUID, total: str, fee: str = "0", *, handed: datetime | None = None) -> uuid.UUID:
        oid, at = uuid.uuid4(), handed or NOW - timedelta(hours=1)
        await self.db.execute(
            "INSERT INTO orders (id, tenant_id, branch_id, source_id, integration_id, external_order_id, placed_at, "
            "status, status_event_time, status_received_at, status_origin, currency, total_amount, delivery_fee, content_hash) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,'OUT_FOR_DELIVERY',$7,$7,'SOURCE','YER',$8,$9,repeat('0',64))",
            oid, self.tenant, branch, self.source, self.integration, oid.hex, at, Decimal(total), Decimal(fee))
        await self.db.execute(
            "INSERT INTO order_operations_states (tenant_id, order_id, branch_id, operational_status, version, "
            "accept_deadline_at, accepted_at, preparing_started_at, ready_at, handed_to_courier_at) "
            "VALUES ($1,$2,$3,'HANDED_TO_COURIER',5,$4,$4,$4,$4,$4)", self.tenant, oid, branch, at)
        return oid

    async def call(self, method: str, path: str, user: dict, **kw) -> httpx.Response:
        return await self.http.request(method, f"/api/v1{path}", headers=user["h"], **kw)

    def draft(self, branch: uuid.UUID, **extra) -> dict:
        return {"branch_id": str(branch), "integration_id": str(self.integration), "period_type": "CUSTOM",
                "period_start": START.isoformat(), "period_end": END.isoformat(), **extra}

    async def settle(self, branch: uuid.UUID, user: dict | None = None, **extra) -> httpx.Response:
        return await self.call("POST", "/settlements", user or self.admin, json=self.draft(branch, **extra))

    async def approve(self, sid: str, version: int = 1) -> httpx.Response:
        return await self.call("POST", f"/settlements/{sid}/approve", self.admin, json={"expected_version": version})

    async def pay(self, sid: str, version: int, amount: str, key: str | None = None, **extra) -> httpx.Response:
        body = {"expected_version": version, "amount": amount, **extra} | ({"idempotency_key": key} if key else {})
        return await self.call("POST", f"/settlements/{sid}/payments", self.admin, json=body)

    async def permission(self, actor: dict, target: dict, key: str, granted: bool, branch=None) -> int:
        return (await self.call("PUT", f"/permissions/users/{target['id']}", actor, json={
            "permission_key": key, "is_granted": granted, "branch_id": str(branch) if branch else None})).status_code


async def money(w: World) -> None:
    await w.order(w.a, "1550", "550")
    await w.order(w.a, "2000.500", "500")
    await w.order(w.a, "9000", handed=NOW - timedelta(days=5))  # outside the period
    r = await w.settle(w.a, partner_deductions_amount="250.050", idempotency_key="k1")
    st = r.json()["settlement"]
    check("the total leaves out delivery fees and orders outside the period",
          (st["orders_count"], st["gross_sales_amount"], st["due_amount"]) == (2, "2500.500", "2250.450"), st)
    check("an order enters one active settlement only", (await w.settle(w.a)).status_code == 422)
    r = await w.settle(w.a, partner_deductions_amount="250.050", idempotency_key="k1")
    check("repeating the same create returns the first settlement",
          r.status_code == 201 and r.json()["idempotent_replay"] and r.json()["settlement"]["id"] == st["id"], r.text[:200])
    await w.order(w.b, "700")
    r = await w.settle(w.b, idempotency_key="k1")
    check("a create key used for another branch is refused", r.status_code == 409, r.text[:200])

    sid = st["id"]
    check("a draft takes no payment", (await w.pay(sid, 1, "1")).status_code == 409)
    check("a draft is approved", (await w.approve(sid)).json()["settlement"]["status"] == "APPROVED")
    r = await w.pay(sid, 2, "1000", "p1")
    check("a partial payment is recorded", r.json()["settlement"]["remaining_amount"] == "1250.450", r.text[:200])
    r = await w.pay(sid, 2, "1000", "p1")
    check("repeating the same payment records it once",
          r.status_code == 200 and r.json()["settlement"]["paid_amount"] == "1000.000", r.text[:200])
    r = await w.pay(sid, 3, "250", "p1")
    check("a payment key used for another amount is refused, not silently dropped", r.status_code == 409, r.text[:200])
    check("overpayment is refused", (await w.pay(sid, 3, "1250.451")).status_code == 409)
    r = await w.pay(sid, 3, "1", paid_at=(NOW + timedelta(days=30)).isoformat())
    check("a payment dated in the future is refused", r.status_code == 422, r.text[:200])
    r = await w.settle(w.b, manual_adjustment_amount="1" + "0" * 30, notes="x")
    check("an amount the ledger cannot store is refused", r.status_code == 422, r.status_code)
    codes = await asyncio.gather(*(w.pay(sid, 3, "1250.450", "p2") for _ in range(5)))
    check("five simultaneous copies of one payment all succeed", [c.status_code for c in codes] == [200] * 5,
          [c.status_code for c in codes])
    paid = await w.db.fetchrow("SELECT count(*) n, sum(amount) s FROM settlement_payments WHERE settlement_id=$1", uuid.UUID(sid))
    check("the ledger holds two payments that add up to the due amount", tuple(paid) == (2, Decimal("2250.450")), paid)
    detail = (await w.call("GET", f"/settlements/{sid}", w.admin)).json()
    check("the settlement closes when it is fully paid", detail["status"] == "SETTLED" and detail["settled_at"], detail["status"])


async def draft_changes(w: World) -> None:
    keep, gone = await w.order(w.a, "1000"), await w.order(w.a, "500")
    sid = (await w.settle(w.a)).json()["settlement"]["id"]
    await w.db.execute("UPDATE orders SET status='CANCELLED' WHERE id=$1", gone)
    r = await w.approve(sid)
    check("a draft with an order the app cancelled later is not approved", r.status_code == 409, r.text[:200])
    if r.status_code != 409:
        return
    r = await w.call("POST", f"/settlements/{sid}/cancel", w.admin, json={"expected_version": 1, "reason": "recount"})
    check("that draft can be cancelled", r.status_code == 200, r.text[:200])
    st = (await w.settle(w.a)).json()["settlement"]
    check("the new draft leaves the cancelled order out", st["due_amount"] == "1000.000", st)
    await w.db.execute("UPDATE orders SET total_amount=900 WHERE id=$1", keep)
    check("a draft with an amount the app corrected later is not approved", (await w.approve(st["id"])).status_code == 409)
    await w.db.execute("UPDATE orders SET total_amount=1000 WHERE id=$1", keep)
    check("an unchanged draft is approved", (await w.approve(st["id"])).status_code == 200)

    await w.order(w.b, "300")
    st = (await w.settle(w.b, partner_deductions_amount="300")).json()["settlement"]
    r = await w.approve(st["id"])
    check("a settlement with nothing due closes on approval", r.json()["settlement"]["status"] == "SETTLED", r.text[:200])


async def isolation(w: World, other: World) -> None:
    await w.order(w.a, "1000")
    await w.order(w.b, "2000")
    in_a = (await w.settle(w.a, idempotency_key="secret-a")).json()["settlement"]["id"]
    in_b = (await w.settle(w.b, idempotency_key="secret-b")).json()["settlement"]["id"]
    keys = ("settlements.read", "settlements.create", "settlements.approve", "settlements.record_payment")

    check("another restaurant gets 404 for the settlement",
          (await other.call("GET", f"/settlements/{in_a}", other.admin)).status_code == 404)
    check("another restaurant lists none of them", (await other.call("GET", "/settlements", other.admin)).json()["total"] == 0)

    cashier = await w.user("CASHIER", w.a, w.b, grants=[(k, None, True) for k in keys])
    window = {"branch_id": str(w.a), "integration_id": str(w.integration),
              "period_start": START.isoformat(), "period_end": END.isoformat()}
    answers = {
        "list": await w.call("GET", "/settlements", cashier),
        "list of a branch": await w.call("GET", "/settlements", cashier, params={"branch_id": str(w.a)}),
        "detail": await w.call("GET", f"/settlements/{in_a}", cashier),
        "eligible orders": await w.call("GET", "/settlements/eligible-orders", cashier, params=window),
        "history": await w.call("GET", "/settlements/history", cashier),
        "agreements": await w.call("GET", "/settlements/agreements", cashier),
        "create": await w.settle(w.a, cashier),
        "approve": await w.call("POST", f"/settlements/{in_a}/approve", cashier, json={"expected_version": 1}),
        "pay": await w.call("POST", f"/settlements/{in_a}/payments", cashier, json={"expected_version": 1, "amount": "1"}),
        "cancel": await w.call("POST", f"/settlements/{in_a}/cancel", cashier, json={"expected_version": 1, "reason": "x"}),
        "partner scorecard": await w.call("GET", "/insights/partner-scorecard", cashier, params={"branch_id": str(w.a)}),
        "unit economics": await w.call("GET", "/unit-economics/overview", cashier),
        "action feed": await w.call("GET", "/actions/feed", cashier, params={"branch_id": str(w.a)}),
    }
    open_ = {name: r.status_code for name, r in answers.items() if r.status_code != 403}
    check("a cashier is refused on every settlement path, even with stored grants", not open_, open_)

    sup = await w.user("BRANCH_SUPERVISOR", w.a, grants=[(k, None, True) for k in keys])
    rows = (await w.call("GET", "/settlements", sup)).json()
    check("a supervisor lists only the assigned branch", [i["id"] for i in rows["items"]] == [in_a], rows)
    codes = [(await w.call("GET", f"/settlements/{in_b}", sup)).status_code,
             (await w.call("POST", f"/settlements/{in_b}/approve", sup, json={"expected_version": 1})).status_code,
             (await w.settle(w.b, sup)).status_code]
    check("a supervisor cannot read, approve or create in another branch", codes == [403] * 3, codes)
    r = await w.settle(w.a, sup, idempotency_key="secret-b")
    check("a guessed create key does not reveal another branch's settlement", r.status_code == 409 and in_b not in r.text, r.text[:120])

    plain = await w.user("BRANCH_SUPERVISOR", w.a)
    check("a supervisor without a grant sees no settlements", (await w.call("GET", "/settlements", plain)).status_code == 403)
    limited = await w.user("RESTAURANT_ADMIN", grants=[("settlements.read", w.b, False)])
    rows = (await w.call("GET", "/settlements", limited)).json()
    check("a manager denied one branch does not get it in the list", [i["id"] for i in rows["items"]] == [in_a], rows.get("total"))


async def orders_scope(w: World) -> None:
    oid_a, oid_b = await w.order(w.a, "1000"), await w.order(w.b, "2000")
    denied = await w.user("BRANCH_SUPERVISOR", w.a, w.b, grants=[("orders.read", None, False)])
    codes = {p: (await w.call("GET", p, denied)).status_code
             for p in ("/orders", "/orders/summary", f"/orders/{oid_a}", f"/orders/{oid_a}/history")}
    check("denying orders.read closes every orders path", set(codes.values()) == {403}, codes)
    partly = await w.user("BRANCH_SUPERVISOR", w.a, w.b, grants=[("orders.read", w.b, False)])
    rows = (await w.call("GET", "/orders", partly)).json()
    check("denying one branch leaves only the other one's orders", [i["id"] for i in rows["items"]] == [str(oid_a)], rows.get("total"))
    check("and closes that branch's order detail", (await w.call("GET", f"/orders/{oid_b}", partly)).status_code == 403)
    boss = await w.user("RESTAURANT_ADMIN", grants=[("orders.read", w.b, False)])
    codes = [(await w.call("GET", f"/orders/{o}", boss)).status_code for o in (oid_a, oid_b)]
    check("the same denial holds for a manager", codes == [200, 403], codes)
    normal = await w.user("CASHIER", w.a)
    codes = [(await w.call("GET", f"/orders/{o}", normal)).status_code for o in (oid_a, oid_b)]
    check("a cashier with the default permission still reads the assigned branch", codes == [200, 403], codes)

    for order, branch in ((oid_a, w.a), (oid_b, w.b)):
        event = await w.db.fetchval(
            "INSERT INTO outbound_sync_events (tenant_id, branch_id, integration_id, source_code, entity_type, entity_id, "
            "operation, catalog_version, idempotency_key, correlation_id, sync_status) VALUES "
            "($1,$2,$3,'check_partner','ORDER_STATUS',$4,'ORDER_STATUS_UPDATE',1,$5,$5,'FAILED') RETURNING id",
            w.tenant, branch, w.integration, order, uuid.uuid4().hex)
        await w.db.execute("INSERT INTO partner_sync_states (tenant_id, integration_id, entity_type, entity_id, last_event_id) "
                           "VALUES ($1,$2,'ORDER_STATUS',$3,$4)", w.tenant, w.integration, order, event)
    sup = await w.user("BRANCH_SUPERVISOR", w.a, grants=[("orders.update_status", None, True)])
    seen = {p: [i["entity_id"] for i in (await w.call("GET", f"/catalog/sync/{p}", sup)).json()] for p in ("events", "states")}
    check("sync pages show a supervisor only the assigned branch's orders",
          seen == {"events": [str(oid_a)], "states": [str(oid_a)]}, seen)
    everything = (await w.call("GET", "/catalog/sync/events", w.admin)).json()
    check("the manager still sees all of them", len(everything) == 2, len(everything))
    r = await w.call("POST", f"/catalog/sync/events/{event}/retry", sup)
    check("a supervisor cannot resend another branch's order status", r.status_code == 403, r.status_code)


async def accounts(w: World) -> None:
    sup = await w.user("BRANCH_SUPERVISOR", w.a, grants=[("users.manage", None, True), ("permissions.manage", None, True)])
    mate = await w.user("CASHIER", w.a)

    async def create(actor: dict, role: str, *branches: uuid.UUID) -> int:
        return (await w.call("POST", "/users", actor, json={
            "email": f"{uuid.uuid4().hex}@ordura.example", "full_name": "New user", "password": "long-password-1",
            "role": role, "branch_ids": [str(b) for b in branches]})).status_code

    async def patch(actor: dict, target: dict, **body) -> int:
        return (await w.call("PATCH", f"/users/{target['id']}", actor, json=body)).status_code

    async def assign(actor: dict, target: dict, *branches: uuid.UUID) -> int:
        return (await w.call("PUT", f"/users/{target['id']}/branches", actor,
                             json={"branch_ids": [str(b) for b in branches]})).status_code

    got = {
        "create a manager": await create(sup, "RESTAURANT_ADMIN"),
        "create staff in another branch": await create(sup, "CASHIER", w.b),
        "promote self": await patch(sup, sup, role="RESTAURANT_ADMIN"),
        "promote a colleague": await patch(sup, mate, role="RESTAURANT_ADMIN"),
        "disable the manager": await patch(sup, w.admin, is_active=False),
        "take another branch": await assign(sup, sup, w.a, w.b),
        "give a colleague another branch": await assign(sup, mate, w.a, w.b),
        "grant self settlements": await w.permission(sup, sup, "settlements.approve", True),
        "grant a colleague more than they hold": await w.permission(sup, mate, "catalog.manage_prices", True),
        "deny the manager": await w.permission(sup, w.admin, "settlements.read", False),
    }
    check("a supervisor who manages users cannot raise anyone's access above their own", set(got.values()) == {403},
          {k: v for k, v in got.items() if v != 403})
    allowed = {"create a cashier": await create(sup, "CASHIER", w.a), "rename": await patch(sup, mate, full_name="Renamed"),
               "grant what they hold": await w.permission(sup, mate, "users.manage", True),
               "take it back": await w.permission(sup, mate, "users.manage", False)}
    check("and can still manage the staff of the assigned branch",
          list(allowed.values()) == [201, 200, 200, 200], allowed)
    blocked = await w.user("CASHIER", w.a, grants=[("orders.accept", None, False)])
    row = await w.db.fetchval("SELECT id FROM user_permissions WHERE user_id=$1", blocked["id"])
    r = await w.call("DELETE", f"/permissions/users/{blocked['id']}/{row}", sup)
    check("removing a denial counts as a grant", r.status_code == 403, r.status_code)
    check("the manager may do it", (await w.call("DELETE", f"/permissions/users/{blocked['id']}/{row}", w.admin)).status_code == 204)
    check("the manager creates another manager", await create(w.admin, "RESTAURANT_ADMIN") == 201)


async def lockout(w: World) -> None:
    second = await w.user("RESTAURANT_ADMIN")
    first = await w.permission(second, w.admin, "permissions.manage", False)
    last = await w.permission(second, second, "permissions.manage", False)
    check("the last manager who can manage permissions keeps that right", (first, last) == (200, 409), (first, last))
    r = await w.call("PATCH", f"/users/{second['id']}", second, json={"is_active": False})
    check("and cannot be disabled", r.status_code == 409, r.status_code)


async def simultaneous_lockout(w: World) -> None:
    second = await w.user("RESTAURANT_ADMIN")
    await asyncio.gather(w.call("PATCH", f"/users/{second['id']}", w.admin, json={"is_active": False}),
                         w.call("PATCH", f"/users/{w.admin['id']}", second, json={"is_active": False}))
    left = await w.db.fetchval("SELECT count(*) FROM users WHERE tenant_id=$1 AND is_active", w.tenant)
    check("two managers disabling each other at once leaves one active", left == 1, left)


async def automatic(w: World) -> None:
    from backend.app.core.database import AsyncSessionLocal
    from backend.app.core.rls import set_tenant_context
    from backend.app.models.settlement_agreement import SettlementAgreement
    from backend.app.services.settlement_automation import close_period

    async def close() -> None:
        async with AsyncSessionLocal() as db, db.begin():
            await set_tenant_context(db, w.tenant)
            await close_period(db, await db.get(SettlementAgreement, (w.tenant, w.integration)), datetime.now(timezone.utc))

    async def drafts() -> list:
        return [tuple(r) for r in await w.db.fetch(
            "SELECT gross_sales_amount, partner_deductions_amount, due_amount FROM settlements WHERE tenant_id=$1", w.tenant)]

    await w.order(w.a, "1550", "550")
    gone = await w.user("RESTAURANT_ADMIN")
    await w.db.execute(
        "INSERT INTO settlement_agreements (tenant_id, integration_id, editor_id, rate, day, enabled, version, period_start, period_end) "
        "VALUES ($1,$2,$3,12.5,0,true,1,$4,$5)", w.tenant, w.integration, gone["id"], START, NOW - timedelta(minutes=1))
    body = {"integration_id": str(w.integration), "rate": "12.50", "day": 0, "enabled": True, "version": 1}
    r = await w.call("PUT", "/settlements/agreements", w.admin, json=body)
    check("an ended period under an active manager waits for its own closing", r.status_code == 409, r.status_code)
    await w.db.execute("UPDATE users SET is_active=false WHERE id=$1", gone["id"])
    try:
        await close()
    except ValueError:
        pass
    check("nothing closes in the name of a disabled manager", await drafts() == [], await drafts())
    r = await w.call("PUT", "/settlements/agreements", w.admin, json=body | {"rate": "5"})
    check("taking the agreement over does not change the ended period's rate", r.status_code == 409, r.status_code)
    r = await w.call("PUT", "/settlements/agreements", w.admin, json=body)
    check("another manager can take it over", r.status_code == 200, r.text[:200])
    if r.status_code != 200:
        return
    await close()
    check("then the ended period closes with the agreed commission",
          await drafts() == [(Decimal("1000.000"), Decimal("125.000"), Decimal("875.000"))], await drafts())
    await close()
    check("closing again adds nothing", len(await drafts()) == 1, len(await drafts()))


async def main() -> int:
    if os.environ.get("ENVIRONMENT") != "testing":
        raise SystemExit("ENVIRONMENT=testing is required.")
    for name, user in (("APP_DATABASE_URL", "ordura_app"), ("ORDURA_BOOTSTRAP_ADMIN_URL", "postgres")):
        assert_safe_test_db_url(os.environ[name], allowed_users={user})
    from backend.app.main import app

    admin = await asyncpg.connect(os.environ["ORDURA_BOOTSTRAP_ADMIN_URL"])
    await admin.execute("SET session_replication_role = replica")
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver", timeout=60) as client:
        for group in (money, draft_changes, isolation, orders_scope, accounts, lockout, simultaneous_lockout, automatic):
            print(f"\n# {group.__name__}")
            world = await World(admin, client).create()
            extra = [await World(admin, client).create()] if group is isolation else []
            try:
                await group(world, *extra)
            except Exception as exc:  # one broken group must not hide the others
                check(f"{group.__name__} runs to the end", False, repr(exc)[:300])
    await admin.close()
    print(f"\n{len(FAILURES)} failed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
