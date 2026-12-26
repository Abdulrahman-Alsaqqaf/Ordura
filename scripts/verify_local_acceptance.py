"""Run the local acceptance flow against the existing synthetic demo.

Start the isolated demo first. ORDURA_DEMO_DIR can point to its status and
credentials directory. The check creates synthetic orders and a settlement,
and restores temporary catalog availability changes.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import time
from uuid import uuid4

import httpx

client = httpx.Client(timeout=12, trust_env=False)
api = "http://127.0.0.1:8000"
origins = {"partner_a": "http://127.0.0.1:5174", "partner_b": "http://127.0.0.1:5175"}
tenant = "11111111-1111-4111-8111-111111111103"
run_id = f"acceptance-{uuid4().hex[:12]}"

def require(condition, label):
    if not condition:
        raise RuntimeError(label)

def send(method, url, *, headers=None, body=None, params=None, expected=200):
    response = client.request(method, url, headers=headers, json=body, params=params)
    codes = (expected,) if isinstance(expected, int) else expected
    if response.status_code not in codes:
        error_code = None
        try:
            data = response.json()
            details = data.get("detail")
            error_code = data.get("code") or data.get("error")
            if error_code is None and isinstance(details, dict):
                error_code = details.get("code")
        except (ValueError, AttributeError):
            pass
        raise RuntimeError(f"{method} {url} returned HTTP {response.status_code}; code={error_code!r}")
    return response

def eventually(load, predicate, label, timeout=24):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = load()
        if predicate(value):
            return value
        time.sleep(0.35)
    raise RuntimeError(f"Timed out: {label}")

def auth(email, password):
    data = send("POST", f"{api}/api/v1/auth/login", body={"email": email, "password": password}).json()
    return {"Authorization": f"Bearer {data['access_token']}"}

def storefront(brand):
    return f"{origins[brand]}/api/sim/{brand}"

def catalog(brand):
    return send("GET", storefront(brand) + "/bootstrap").json()

def find_order(headers, ref):
    items = send("GET", f"{api}/api/v1/orders", headers=headers, params={"search": ref, "page_size": 50}).json()["items"]
    return [item for item in items if item["external_order_id"] == ref]

def create(brand, branch, item_id, case, admin):
    body = {
        "tenantId": tenant,
        "branchId": branch,
        "clientRequestId": f"{run_id}-{brand}-{case}",
        "selections": [{"canonicalMenuItemId": item_id, "quantity": 1, "modifierIds": []}],
        "deliveryAddress": "Local synthetic acceptance fixture",
    }
    url = storefront(brand) + "/orders"
    ref = send("POST", url, body=body, expected=201).json()["order"]["orderRef"]
    replay = send("POST", url, body=body).json()
    require(replay["isDuplicateClientRequest"] and replay["order"]["orderRef"] == ref, "Partner duplicate guard")
    matches = eventually(lambda: find_order(admin, ref), lambda items: bool(items), f"ingestion {ref}")
    require(len(matches) == 1, "Duplicate order in ORDURA")
    return ref, matches[0]["id"]

def operations(cashier, order_id):
    response = send("GET", f"{api}/api/v1/order-ops/{order_id}", headers=cashier, expected=(200, 404))
    return response.json() if response.status_code == 200 else {}

def advance(cashier, order_id, steps):
    state = eventually(lambda: operations(cashier, order_id), lambda x: x.get("operational_status") == "PENDING_RESTAURANT", "cashier queue")
    for step in steps:
        body = {"target_status": step, "expected_version": state["version"], "idempotency_key": uuid4().hex}
        if step in ("REJECTED", "CANCELLED_EXCEPTION"):
            body["reason"] = "Synthetic acceptance fixture"
        state = send("POST", f"{api}/api/v1/order-ops/{order_id}/transitions", headers=cashier, body=body).json()["state"]
        require(state["operational_status"] == step, "Unexpected cashier state")

def main():
    demo = Path(os.environ.get("ORDURA_DEMO_DIR", "C:/ordura_demo"))
    state = json.loads((demo / "demo_status.json").read_text(encoding="utf-8"))
    require(state["ordura_pg"] == "127.0.0.1:15432/ordura_test", "Unexpected ORDURA database")
    require(state["partners_pg"] == "127.0.0.1:15433/partner_a_db,partner_b_db", "Unexpected partner databases")
    require(send("GET", api + "/health").json()["environment"] == "testing", "Unexpected API environment")
    for origin in [*origins.values(), "http://localhost:5173"]:
        send("GET", origin)
    password = json.loads((demo / "demo_creds.json").read_text(encoding="utf-8"))["creds"]["demo_user_password"]
    admin = auth("r3_admin@ordura.example", password)
    cashier = auth("r3_cashier@ordura.example", password)
    outsiders = auth("alpha_admin@ordura.example", password)
    integrations = {
        x["source_code"]: x["integration_id"]
        for x in send("GET", f"{api}/api/v1/integrations/active", headers=admin).json()
    }
    snapshots = {brand: catalog(brand) for brand in origins}
    branches = {
        brand: {
            b["branchId"] for r in snap["restaurants"] if r["tenantId"] == tenant
            for b in r["branches"] if b["isActive"]
        }
        for brand, snap in snapshots.items()
    }
    common_branches = sorted(set.intersection(*branches.values()))
    require(bool(common_branches), "No active demo branch belongs to both partner catalogs")
    shared_branch = common_branches[0]
    menus = {
        brand: {
            item["canonicalMenuItemId"] for item in snap["catalogs"][tenant]
            if item["isPublished"] and item["isAvailable"] and not item["modifiers"]
            and (not item.get("branchIds") or shared_branch in item["branchIds"])
        }
        for brand, snap in snapshots.items()
    }
    common_items = sorted(set.intersection(*menus.values()))
    require(bool(common_items), "No available item without modifiers is shared by both partners")
    item_id = common_items[0]
    created = datetime.now(timezone.utc) - timedelta(seconds=1)
    report = {"run_id": run_id, "orders": {}, "database": state["ordura_pg"]}
    for brand in origins:
        ref, order_id = create(brand, shared_branch, item_id, "handover", admin)
        require(not find_order(outsiders, ref), "Cross-tenant order was visible")
        advance(cashier, order_id, ("ACCEPTED", "PREPARING", "READY_FOR_PICKUP", "HANDED_TO_COURIER"))
        partner = eventually(
            lambda: send("GET", f"{storefront(brand)}/orders/{ref}").json()["order"],
            lambda x: x.get("orduraOperationalStatus") == "HANDED_TO_COURIER",
            f"handover reached {brand}",
        )
        require(partner["status"] == "OUT_FOR_DELIVERY", "Partner status mismatch")
        report["orders"][brand] = ref
        print(f"PASS {brand}: {ref} deduplicated, isolated, handed over, mirrored", flush=True)

    reject_ref, rejected = create("partner_a", shared_branch, item_id, "reject", admin)
    advance(cashier, rejected, ("REJECTED",))
    cancel_ref, cancelled = create("partner_b", shared_branch, item_id, "cancel", admin)
    advance(cashier, cancelled, ("ACCEPTED", "CANCELLED_EXCEPTION"))
    end = datetime.now(timezone.utc) + timedelta(seconds=3)
    for brand, ref in report["orders"].items():
        params = {
            "branch_id": shared_branch, "integration_id": integrations[f"mock_{brand}"],
            "period_start": created.isoformat(), "period_end": end.isoformat(),
        }
        preview = send("GET", f"{api}/api/v1/settlements/eligible-orders", headers=admin, params=params).json()
        refs = {item["external_order_id"] for item in preview["items"]}
        require(ref in refs and reject_ref not in refs and cancel_ref not in refs, "Settlement eligibility mismatch")
        if brand == "partner_a":
            settlement = send("POST", f"{api}/api/v1/settlements", headers=admin, expected=201, body={
                **params, "period_type": "MONTHLY", "currency": preview["currency"],
                "notes": run_id, "idempotency_key": run_id + "-settlement",
            }).json()["settlement"]
            path = f"{api}/api/v1/settlements/{settlement['id']}"
            approved = send("POST", path + "/approve", headers=admin, body={
                "expected_version": settlement["version"], "idempotency_key": run_id + "-approve",
            }).json()["settlement"]
            payment = (Decimal(approved["due_amount"]) / 2).quantize(Decimal("0.001"))
            paid = send("POST", path + "/payments", headers=admin, body={
                "expected_version": approved["version"], "amount": str(payment), "idempotency_key": run_id + "-payment",
            }).json()["settlement"]
            require(paid["status"] == "PARTIALLY_PAID", "Payment state mismatch")
            require(Decimal(paid["remaining_amount"]) == Decimal(approved["due_amount"]) - payment, "Settlement remaining balance mismatch")
            report["settlement"] = {"id": settlement["id"], "status": paid["status"]}

    def availability(brand):
        items = catalog(brand)["catalogs"][tenant]
        return next(item["isAvailable"] for item in items if item["canonicalMenuItemId"] == item_id)

    path = f"{api}/api/v1/catalog/items/{item_id}/availability"
    try:
        send("PATCH", path, headers=admin, body={"is_available": False, "reason": run_id})
        for brand in origins:
            eventually(lambda: availability(brand), lambda available: available is False, f"sold-out synced to {brand}")
    finally:
        send("PATCH", path, headers=admin, body={"is_available": True, "reason": run_id + "-restore"})
        for brand in origins:
            eventually(lambda: availability(brand), lambda available: available is True, f"availability restored to {brand}")

    report["cashier_exceptions"] = {"rejected": reject_ref, "cancelled": cancel_ref}
    report["availability"] = "unavailable and restored on both partners"
    output = Path("C:/ordura_demo/reports") / f"{run_id}.json"
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"PASS local acceptance: {output}", flush=True)

if __name__ == "__main__":
    main()
