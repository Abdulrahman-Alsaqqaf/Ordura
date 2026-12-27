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
    response = client.request(
        method, url, headers={"X-Partner-Customer-Request": "1", **(headers or {})},
        json=body, params=params,
    )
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

def partner_customer(brand):
    base = storefront(brand) + "/customers"
    credentials = {"phone": f"777{uuid4().int % 1_000_000:06d}", "password": "Local-only-" + uuid4().hex}
    registered = send("POST", base + "/register", expected=201, body={
        "fullName": "Local acceptance customer",
        **credentials,
        "deliveryAddress": "Local synthetic acceptance fixture",
    })
    registration = session_cookie(registered, brand)
    logout = send("POST", base + "/logout", headers=registration)
    require("Max-Age=0" in logout.headers["set-cookie"], "Logout did not clear the session cookie")
    send("GET", base + "/me", headers=registration, expected=401)
    return session_cookie(send("POST", base + "/login", body=credentials), brand)

def session_cookie(response, brand):
    value = response.headers["set-cookie"]
    require("sessionToken" not in response.json(), "Authentication response exposed a token")
    parts = {part.strip() for part in value.split(";")}
    require({"HttpOnly", "Secure", "SameSite=Strict", f"Path=/api/sim/{brand}"} <= parts, "Insecure session cookie")
    # The loopback HTTP client cannot auto-send Secure cookies. Restrict explicit
    # forwarding to this script's fixed, isolated demonstration endpoints.
    return {"Cookie": value.split(";", 1)[0]}

def verify_customer_access(brand, ref, owner, other, other_brand_owner):
    base = storefront(brand)
    path = f"{base}/orders/{ref}"
    public_data = catalog(brand)
    require(bool(public_data["restaurants"]), "Public catalog is unavailable")
    require(not public_data["orders"] and not public_data["syncAuditLog"], "Public data contains private orders or logs")
    send("GET", path, expected=401)
    send("GET", path, headers=other, expected=404)
    send("GET", path, headers=other_brand_owner, expected=401)
    require(send("GET", path, headers=owner).json()["order"]["orderRef"] == ref, "Owner order lookup failed")
    mine = send("GET", base + "/customers/me/orders", headers=owner).json()["orders"]
    theirs = send("GET", base + "/customers/me/orders", headers=other).json()["orders"]
    require(any(order["orderRef"] == ref for order in mine), "Order missing from its owner's list")
    require(all(order["orderRef"] != ref for order in theirs), "Foreign order visible in customer list")
    send("POST", path + "/status", body={"status": "PREPARING"}, expected=401)
    send("POST", path + "/status", headers=owner, body={"status": "PREPARING"}, expected=403)
    send("POST", path + "/status", headers=other, body={"status": "CANCELLED"}, expected=404)
    send("POST", path + "/receipts/refresh", headers=other, expected=404)
    send("POST", path + "/retry", headers=owner, body={"deliveryId": "local-fixture"}, expected=401)

def find_order(headers, ref):
    items = send("GET", f"{api}/api/v1/orders", headers=headers, params={"search": ref, "page_size": 50}).json()["items"]
    return [item for item in items if item["external_order_id"] == ref]

def create(brand, branch, item_id, case, admin, customer, other=None):
    body = {
        "tenantId": tenant,
        "branchId": branch,
        "clientRequestId": f"{run_id}-{brand}-{case}",
        "selections": [{"canonicalMenuItemId": item_id, "quantity": 1, "modifierIds": []}],
        "deliveryAddress": "Local synthetic acceptance fixture",
    }
    url = storefront(brand) + "/orders"
    send("POST", url, body=body, expected=401)
    ref = send("POST", url, headers=customer, body=body, expected=201).json()["order"]["orderRef"]
    replay = send("POST", url, headers=customer, body=body).json()
    require(replay["isDuplicateClientRequest"] and replay["order"]["orderRef"] == ref, "Partner duplicate guard")
    if other is not None:
        send("POST", url, headers=other, body=body, expected=409)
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
    owners = {brand: partner_customer(brand) for brand in origins}
    others = {brand: partner_customer(brand) for brand in origins}
    for brand, owner in owners.items():
        other_brand = "partner_b" if brand == "partner_a" else "partner_a"
        ref, order_id = create(brand, shared_branch, item_id, "handover", admin, owner, others[brand])
        verify_customer_access(brand, ref, owner, others[brand], owners[other_brand])
        require(not find_order(outsiders, ref), "Cross-tenant order was visible")
        advance(cashier, order_id, ("ACCEPTED", "PREPARING", "READY_FOR_PICKUP", "HANDED_TO_COURIER"))
        partner = eventually(
            lambda: send("GET", f"{storefront(brand)}/orders/{ref}", headers=owner).json()["order"],
            lambda x: x.get("orduraOperationalStatus") == "HANDED_TO_COURIER",
            f"handover reached {brand}",
        )
        require(partner["status"] == "OUT_FOR_DELIVERY", "Partner status mismatch")
        send(
            "POST", f"{storefront(brand)}/orders/{ref}/status",
            headers=owner, body={"status": "CANCELLED"}, expected=409,
        )
        own_ref, _ = create(brand, shared_branch, item_id, "customer-cancel", admin, owner)
        own_cancel = send(
            "POST", f"{storefront(brand)}/orders/{own_ref}/status",
            headers=owner, body={"status": "CANCELLED", "cancelReason": "Local acceptance fixture"},
        ).json()["order"]
        require(own_cancel["status"] == "CANCELLED", "Owner could not cancel an eligible order")
        report["orders"][brand] = ref
        print(f"PASS {brand}: {ref} deduplicated, isolated, handed over, mirrored", flush=True)

    reject_ref, rejected = create("partner_a", shared_branch, item_id, "reject", admin, owners["partner_a"])
    advance(cashier, rejected, ("REJECTED",))
    cancel_ref, cancelled = create("partner_b", shared_branch, item_id, "cancel", admin, owners["partner_b"])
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
    report["customer_order_isolation"] = "owner-only order reads, authenticated checkout, and status authorization verified on both brands"
    for brand, owner in owners.items():
        base = storefront(brand) + "/customers"
        send("POST", base + "/logout", headers=owner)
        send("GET", base + "/me/orders", headers=owner, expected=401)
    report["customer_sessions"] = "secure cookie flags, sign-in, logout and server-side revocation verified"
    output = demo / "reports" / f"{run_id}.json"
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"PASS local acceptance: {output}", flush=True)

if __name__ == "__main__":
    main()
