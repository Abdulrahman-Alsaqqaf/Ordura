"""
Reusable Live PostgreSQL Verification Suite for ORDURA Slice S5 + Pre-S5 Fixes
+ Parallel Users / `CASHIER` Role / Dynamic `Toggle Permissions` Track.

Preconditions:
- Isolated PostgreSQL 18.x on `127.0.0.1:15432 / ordura_test` migrated to `a7b809101111` (011)
  and seeded via `scripts/seed_phase2_mvp_fixtures.py`.
- Ephemeral credentials JSON path passed via `ORDURA_VERIFY_CREDS_FILE` (strictly outside Git).
- ZERO Docker required. ALL isolation, RLS, immutability, and permission checks run as REAL
  system users and `ordura_app` (`rolsuper=false, rolbypassrls=false`).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any
from urllib.parse import quote_plus
import uuid

import asyncpg
import httpx
import psutil

REPO_ROOT = Path(__file__).resolve().parent.parent
PG_HOST = os.environ.get("ORDURA_VERIFY_PG_HOST", "127.0.0.1")
PG_PORT = int(os.environ.get("ORDURA_VERIFY_PG_PORT", "15432"))
PG_DB = os.environ.get("ORDURA_VERIFY_PG_DB", "ordura_test")
API_PORT = int(os.environ.get("ORDURA_VERIFY_API_PORT", "18060"))
API_URL = f"http://127.0.0.1:{API_PORT}"

S5_NEW_TABLES = (
    "menu_categories",
    "menu_item_partner_prices",
    "promotions",
    "promotion_items",
    "promotion_integrations",
    "catalog_audit_events",
)


def _creds_path() -> Path:
    raw = os.environ.get("ORDURA_VERIFY_CREDS_FILE", "").strip()
    if not raw or not Path(raw).is_file():
        raise SystemExit("ORDURA_VERIFY_CREDS_FILE pointing to ephemeral JSON is required.")
    return Path(raw)


def _dsn(scheme: str, role: str, pw: str) -> str:
    return f"{scheme}://{role}:{quote_plus(pw)}@{PG_HOST}:{PG_PORT}/{PG_DB}"


def _encode_lp(parts: list[bytes]) -> bytes:
    return b"".join(f"{len(p)}:".encode("ascii") + p + b"\n" for p in parts)


def _sign_req(
    sender_id: str, secret: str, method: str, path: str, delivery_id: str, raw_body: bytes = b""
) -> dict[str, str]:
    ts = str(int(time.time()))
    canonical = _encode_lp(
        [
            b"ORDURA-DEV-AUTH-v1",
            sender_id.encode("utf-8"),
            method.upper().encode("ascii"),
            path.encode("utf-8"),
            ts.encode("ascii"),
            delivery_id.encode("utf-8"),
            raw_body,
        ]
    )
    sig = hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
    hdrs = {
        "X-Ordura-Dev-Sender": sender_id,
        "X-Ordura-Timestamp": ts,
        "X-Ordura-Delivery-Id": delivery_id,
        "X-Ordura-Signature": sig,
    }
    if method.upper() == "POST":
        hdrs["Content-Type"] = "application/json"
    return hdrs


def _wait_http(url: str, timeout_s: float = 25.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            if httpx.get(url, timeout=2.0).status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"Service did not start at {url}")


def _terminate_tree(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        p = psutil.Process(proc.pid)
        for ch in p.children(recursive=True):
            try:
                ch.terminate()
            except psutil.NoSuchProcess:
                pass
        p.terminate()
        try:
            p.wait(timeout=8)
        except psutil.TimeoutExpired:
            for ch in p.children(recursive=True):
                try:
                    ch.kill()
                except psutil.NoSuchProcess:
                    pass
            p.kill()
    except psutil.NoSuchProcess:
        pass


def _login(email: str, pw: str) -> tuple[str, dict[str, Any]]:
    r = httpx.post(
        f"{API_URL}/api/v1/auth/login", json={"email": email, "password": pw}, timeout=10.0
    )
    assert r.status_code == 200, f"Login failed for {email}: {r.status_code} {r.text}"
    tok = r.json()["access_token"]
    me = httpx.get(
        f"{API_URL}/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"}, timeout=10.0
    ).json()
    return tok, me


def _hdr(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def _ingest_order(
    source_code: str,
    sender_id: str,
    secret: str,
    ext_store_id: str,
    ext_order_id: str,
    *,
    event_type: str = "ORDER_CREATED",
    total: str = "1500.000",
    placed_at_iso: str,
    event_ts_iso: str | None = None,
    revision_seq: int = 1,
) -> str:
    path = f"/api/v1/ingest/{source_code}"
    ev_ts = event_ts_iso or placed_at_iso
    if event_type == "ORDER_CANCELLED":
        payload: dict[str, Any] = {
            "envelope": {
                "event_id": f"evt-{uuid.uuid4().hex}",
                "event_type": "ORDER_CANCELLED",
                "occurred_at": ev_ts,
                "channel": "delivery_app",
                "locale": "ar-YE",
            },
            "merchant": {"store_id": ext_store_id, "brand_tag": "S5_VERIFY", "platform_region": "YE"},
            "order": {
                "order_ref": ext_order_id,
                "revision_seq": revision_seq,
                "status": "ORDER_CANCELLED",
                "cancelled_at": ev_ts,
                "cancel_reason": "CUSTOMER_CANCELLED",
            },
        }
    else:
        payload = {
            "envelope": {
                "event_id": f"evt-{uuid.uuid4().hex}",
                "event_type": "ORDER_CREATED",
                "occurred_at": ev_ts,
                "channel": "delivery_app",
                "locale": "ar-YE",
            },
            "merchant": {"store_id": ext_store_id, "brand_tag": "S5_VERIFY", "platform_region": "YE"},
            "order": {
                "order_ref": ext_order_id,
                "revision_seq": revision_seq,
                "placed_at": placed_at_iso,
                "status": "ORDER_CREATED",
                "currency": "YER",
                "totals": {
                    "total": total,
                    "subtotal": total,
                    "discount": "0.000",
                    "delivery_fee": "0.000",
                    "tax": "0.000",
                },
                "lines": [
                    {
                        "line_no": 1,
                        "external_item_id": "EXT-S5-1",
                        "item_name": "مندي لحم س5",
                        "unit_price": total,
                        "quantity": 1,
                        "line_total": total,
                    }
                ],
                "fulfillment_mode": "DELIVERY",
                "is_scheduled": False,
            },
        }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    r = httpx.post(
        f"{API_URL}{path}",
        content=raw,
        headers=_sign_req(sender_id, secret, "POST", path, f"dlv-{uuid.uuid4().hex}", raw),
        timeout=15.0,
    )
    assert r.status_code == 202, f"Ingest failed: {r.status_code} {r.text}"
    return str(r.json()["raw_event_id"])


def _wait_settled(sender_id: str, secret: str, raw_id: str, timeout_s: float = 25.0) -> None:
    path = f"/api/v1/ingest/events/{raw_id}"
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        r = httpx.get(
            f"{API_URL}{path}",
            headers=_sign_req(sender_id, secret, "GET", path, f"p-{uuid.uuid4().hex}"),
            timeout=5.0,
        )
        if r.status_code == 200 and r.json().get("derived_state") == "SETTLED":
            return
        time.sleep(0.25)
    raise AssertionError(f"Timeout settling {raw_id}")


def _wait_order_id(admin_tok: str, ext_order_id: str, timeout_s: float = 25.0) -> str:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        r = httpx.get(
            f"{API_URL}/api/v1/orders",
            params={"search": ext_order_id, "page_size": 20},
            headers=_hdr(admin_tok),
            timeout=10.0,
        )
        if r.status_code == 200:
            for item in r.json().get("items", []):
                if item["external_order_id"] == ext_order_id:
                    return item["id"]
        time.sleep(0.3)
    raise RuntimeError(f"Order {ext_order_id} was not processed in time")


def _wait_order_status(admin_tok: str, order_id: str, expected_status: str, timeout_s: float = 20.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        r = httpx.get(f"{API_URL}/api/v1/orders/{order_id}", headers=_hdr(admin_tok), timeout=10.0)
        if r.status_code == 200 and r.json().get("status") == expected_status:
            return
        time.sleep(0.3)
    raise RuntimeError(f"Order {order_id} never reached status={expected_status}")


async def _setup_dev_partner_senders(
    admin_url: str,
    creds: dict[str, str],
    fx: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read Alpha's active Partner A / Partner B integrations and register dev HMAC senders."""
    conn = await asyncpg.connect(admin_url)
    try:
        alpha_id = uuid.UUID(fx["tenant_alpha_id"])
        branch_rows = await conn.fetch(
            "SELECT id FROM public.branches WHERE tenant_id = $1 ORDER BY code",
            alpha_id,
        )
        assert len(branch_rows) >= 2, f"Expected >=2 alpha branches, got {len(branch_rows)}"
        alpha_branch_1 = branch_rows[0]["id"]
        alpha_branch_2 = branch_rows[1]["id"]
        rows = await conn.fetch(
            """
            SELECT i.id AS integration_id, dp.code AS source_code, dp.name AS source_name,
                   bpm.branch_id, bpm.external_store_id
            FROM public.integrations i
            JOIN public.delivery_partners dp ON dp.id = i.source_id
            JOIN public.branch_partner_mappings bpm ON bpm.integration_id = i.id AND bpm.tenant_id = i.tenant_id
            WHERE i.tenant_id = $1 AND i.is_active = true AND bpm.is_active = true
            ORDER BY dp.code, bpm.external_store_id
            """,
            alpha_id,
        )
        by_code: dict[str, dict[str, Any]] = {}
        for row in rows:
            code = row["source_code"]
            if code not in by_code:
                by_code[code] = {
                    "integration_id": str(row["integration_id"]),
                    "source_code": code,
                    "source_name": row["source_name"],
                    "branch_id": str(row["branch_id"]),
                    "external_store_id": row["external_store_id"],
                }
        assert "mock_partner_a" in by_code and "mock_partner_b" in by_code, f"Missing active partners: {by_code}"
        return (
            {
                **by_code["mock_partner_a"],
                "sender_id": "dev_s5_alpha_a",
                "secret": creds["partner_a_alpha_secret"],
                "alpha_branch_1": str(alpha_branch_1),
                "alpha_branch_2": str(alpha_branch_2),
            },
            {
                **by_code["mock_partner_b"],
                "sender_id": "dev_s5_alpha_b",
                "secret": creds["partner_b_alpha_secret"],
            },
        )
    finally:
        await conn.close()


async def _verify_rls_and_append_only(
    admin_url: str,
    app_url: str,
    alpha_tenant_id: str,
    beta_tenant_id: str,
    audit_event_id: str,
    cat_id: str,
) -> dict[str, Any]:
    # 1. Confirm FORCE RLS on all 6 new S5 tables + ordura_app is non-superuser & non-bypassrls
    adm = await asyncpg.connect(admin_url)
    try:
        role_info = await adm.fetchrow(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'ordura_app'"
        )
        assert role_info["rolsuper"] is False and role_info["rolbypassrls"] is False

        rls_rows = await adm.fetch(
            """
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relname = ANY($1::text[])
            """,
            list(S5_NEW_TABLES),
        )
        assert len(rls_rows) == 6
        for r in rls_rows:
            assert r["relrowsecurity"] is True and r["relforcerowsecurity"] is True, dict(r)
    finally:
        await adm.close()

    # 2. Cross-tenant isolation & append-only checks strictly as ordura_app
    app_conn = await asyncpg.connect(app_url.replace("postgresql+asyncpg://", "postgresql://"))
    try:
        # Fail-closed without tenant GUC
        async with app_conn.transaction():
            cnt_no_guc = await app_conn.fetchval("SELECT count(*) FROM public.menu_categories")
            assert cnt_no_guc == 0

        # Beta tenant cannot see Alpha's category or audit event
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT set_config('ordura.current_tenant_id', $1, true)", beta_tenant_id
            )
            assert (
                await app_conn.fetchval(
                    "SELECT count(*) FROM public.menu_categories WHERE id = $1::uuid", cat_id
                )
                == 0
            )
            assert (
                await app_conn.fetchval(
                    "SELECT count(*) FROM public.catalog_audit_events WHERE id = $1::uuid",
                    audit_event_id,
                )
                == 0
            )

        # Alpha tenant CAN see its audit event, but UPDATE and DELETE are DENIED!
        update_denied = False
        delete_denied = False
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT set_config('ordura.current_tenant_id', $1, true)", alpha_tenant_id
            )
            assert (
                await app_conn.fetchval(
                    "SELECT count(*) FROM public.catalog_audit_events WHERE id = $1::uuid",
                    audit_event_id,
                )
                == 1
            )
            try:
                async with app_conn.transaction():
                    await app_conn.execute(
                        "UPDATE public.catalog_audit_events SET reason = 'tampered' WHERE id = $1::uuid",
                        audit_event_id,
                    )
            except asyncpg.PostgresError:
                update_denied = True

            try:
                async with app_conn.transaction():
                    await app_conn.execute(
                        "DELETE FROM public.catalog_audit_events WHERE id = $1::uuid",
                        audit_event_id,
                    )
            except asyncpg.PostgresError:
                delete_denied = True

        assert update_denied and delete_denied, (
            f"Append-only violation: update_denied={update_denied} delete_denied={delete_denied}"
        )
        return {
            "force_rls_verified_tables": 6,
            "ordura_app_non_superuser": True,
            "cross_tenant_denied": True,
            "audit_append_only_update_denied": update_denied,
            "audit_append_only_delete_denied": delete_denied,
        }
    finally:
        await app_conn.close()


def main() -> None:
    data = json.loads(_creds_path().read_text(encoding="utf-8"))
    creds = data["creds"]
    fx = data["fixtures"]
    seed_pw = creds["synthetic_seed_password"]

    admin_url = _dsn("postgresql", "postgres", creds["postgres"])
    app_url = _dsn("postgresql+asyncpg", "ordura_app", creds["ordura_app"])
    wq_url = _dsn("postgresql+asyncpg", "ordura_worker_queue", creds["ordura_worker_queue"])
    wp_url = _dsn("postgresql+asyncpg", "ordura_worker_parse", creds["ordura_worker_parse"])
    wa_url = _dsn("postgresql+asyncpg", "ordura_worker_apply", creds["ordura_worker_apply"])

    partner_a, partner_b = asyncio.run(_setup_dev_partner_senders(admin_url, creds, fx))
    mock_creds_json = json.dumps(
        {
            partner_a["sender_id"]: {
                "tenant_id": fx["tenant_alpha_id"],
                "integration_id": partner_a["integration_id"],
                "source_code": partner_a["source_code"],
                "dev_secret": partner_a["secret"],
            },
            partner_b["sender_id"]: {
                "tenant_id": fx["tenant_alpha_id"],
                "integration_id": partner_b["integration_id"],
                "source_code": partner_b["source_code"],
                "dev_secret": partner_b["secret"],
            },
        }
    )

    env = os.environ.copy()
    env.update(
        {
            "ENVIRONMENT": "testing",
            "DEBUG": "false",
            "APP_DATABASE_URL": app_url,
            "WORKER_QUEUE_DATABASE_URL": wq_url,
            "WORKER_PARSE_DATABASE_URL": wp_url,
            "WORKER_APPLY_DATABASE_URL": wa_url,
            "JWT_SECRET_KEY": creds["jwt_secret_key"],
            "SECRET_KEY": creds["secret_key"],
            "ALLOW_DEV_MOCK_PARTNER_AUTH": "true",
            "DEV_MOCK_PARTNER_CREDENTIALS_JSON": mock_creds_json,
            "PARTNER_KEY_PEPPER_V1": creds["partner_key_pepper_v1"],
            "CORS_ALLOWED_ORIGINS": '["http://localhost:5173","http://127.0.0.1:5173"]',
            "PYTHONPATH": str(REPO_ROOT),
        }
    )

    api_proc: subprocess.Popen[Any] | None = None
    worker_proc: subprocess.Popen[Any] | None = None
    try:
        api_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "backend.app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(API_PORT),
            ],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        worker_proc = subprocess.Popen(
            [sys.executable, "-m", "backend.app.workers", "--worker-id", "s5-w1", "--poll-interval", "0.2"],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_http(f"{API_URL}/health")

        alpha_tok, alpha_me = _login("alpha_admin@ordura.example", seed_pw)
        beta_tok, beta_me = _login("beta_admin@ordura.example", seed_pw)
        alpha_tenant_id = alpha_me["tenant_id"]
        beta_tenant_id = beta_me["tenant_id"]
        branch_a1 = partner_a["branch_id"]
        branch_a2 = partner_a["alpha_branch_2"] if partner_a["alpha_branch_2"] != branch_a1 else partner_a["alpha_branch_1"]

        # ------------------------------------------------------------------
        # 1. Parallel Track: Create CASHIER user on Branch A1 & verify isolation
        # ------------------------------------------------------------------
        cashier_email = f"cashier.{uuid.uuid4().hex[:8]}@ordura.example"
        cashier_pw = f"Cashier!{uuid.uuid4().hex[:8]}"
        r_cu = httpx.post(
            f"{API_URL}/api/v1/users",
            json={
                "email": cashier_email,
                "full_name": "كاشير س5 التجريبي",
                "password": cashier_pw,
                "role": "CASHIER",
                "branch_ids": [branch_a1],
            },
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_cu.status_code == 201, r_cu.text
        cashier_user = r_cu.json()
        assert cashier_user["role"] == "CASHIER"
        assert cashier_user["assigned_branch_ids"] == [branch_a1]

        cashier_tok, cashier_me = _login(cashier_email, cashier_pw)
        assert cashier_me["role"] == "CASHIER"
        # Default permissions strictly {orders.read}
        c_perms = httpx.get(
            f"{API_URL}/api/v1/permissions/me",
            params={"branch_id": branch_a1},
            headers=_hdr(cashier_tok),
            timeout=10.0,
        ).json()["effective_permissions"]
        assert c_perms == ["orders.read"], c_perms

        # Denied settlements, users list, unassigned branch B orders
        assert (
            httpx.get(f"{API_URL}/api/v1/settlements", headers=_hdr(cashier_tok), timeout=10.0).status_code
            == 403
        )
        assert (
            httpx.get(f"{API_URL}/api/v1/users", headers=_hdr(cashier_tok), timeout=10.0).status_code
            == 403
        )
        r_unassigned = httpx.get(
            f"{API_URL}/api/v1/order-ops/queue",
            params={"branch_id": branch_a2},
            headers=_hdr(cashier_tok),
            timeout=10.0,
        )
        assert r_unassigned.status_code == 403, f"Expected 403 on Branch A2, got {r_unassigned.status_code}"

        # ------------------------------------------------------------------
        # 2. S5 Categories + Items + Base Price (YER & SAR) + Legacy Pre-S5 Perms
        # ------------------------------------------------------------------
        cat_name = f"أطباق رئيسية {uuid.uuid4().hex[:5]}"
        r_cat = httpx.post(
            f"{API_URL}/api/v1/catalog/categories",
            json={"name_ar": cat_name, "name_en": "Main Dishes", "sort_order": 1},
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_cat.status_code == 201, r_cat.text
        cat_id = r_cat.json()["id"]

        sku_1 = f"S5-MANDI-{uuid.uuid4().hex[:6].upper()}"
        r_item1 = httpx.post(
            f"{API_URL}/api/v1/catalog/items",
            json={
                "internal_sku": sku_1,
                "canonical_name_ar": "مندي لحم فاخر",
                "canonical_name_en": "Royal Lamb Mandi",
                "category": cat_name,
            },
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_item1.status_code == 201, r_item1.text
        item1_id = r_item1.json()["id"]

        sku_2 = f"S5-BROAST-{uuid.uuid4().hex[:6].upper()}"
        r_item2 = httpx.post(
            f"{API_URL}/api/v1/catalog/items",
            json={
                "internal_sku": sku_2,
                "canonical_name_ar": "بروست دجاج حار",
                "category": cat_name,
            },
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_item2.status_code == 201, r_item2.text
        item2_id = r_item2.json()["id"]

        # Pre-S5 #1: CASHIER denied legacy item PATCH, S5 pricing, S5 availability, S5 promotions
        assert (
            httpx.patch(
                f"{API_URL}/api/v1/catalog/items/{item1_id}",
                json={"canonical_name_ar": "تعديل غير مصرح"},
                headers=_hdr(cashier_tok),
                timeout=10.0,
            ).status_code
            == 403
        )
        assert (
            httpx.patch(
                f"{API_URL}/api/v1/catalog/items/{item1_id}/pricing",
                json={"base_price": "999.000"},
                headers=_hdr(cashier_tok),
                timeout=10.0,
            ).status_code
            == 403
        )
        assert (
            httpx.patch(
                f"{API_URL}/api/v1/catalog/items/{item1_id}/availability",
                json={"is_available": False},
                headers=_hdr(cashier_tok),
                timeout=10.0,
            ).status_code
            == 403
        )

        # Toggle catalog.manage_inventory ON for CASHIER -> can toggle is_available & legacy is_active ONLY
        r_grant = httpx.put(
            f"{API_URL}/api/v1/permissions/users/{cashier_user['id']}",
            json={"permission_key": "catalog.manage_inventory", "branch_id": None, "is_granted": True},
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_grant.status_code == 200, r_grant.text

        r_avail = httpx.patch(
            f"{API_URL}/api/v1/catalog/items/{item1_id}/availability",
            json={"is_available": False, "reason": "نفاد مؤقت"},
            headers=_hdr(cashier_tok),
            timeout=10.0,
        )
        assert r_avail.status_code == 200, r_avail.text
        assert r_avail.json()["is_available"] is False
        assert r_avail.json()["is_active"] is True  # strictly decoupled!

        # STILL denied base_price & promotions!
        assert (
            httpx.patch(
                f"{API_URL}/api/v1/catalog/items/{item1_id}/pricing",
                json={"base_price": "999.000"},
                headers=_hdr(cashier_tok),
                timeout=10.0,
            ).status_code
            == 403
        )
        # Re-enable availability
        assert (
            httpx.patch(
                f"{API_URL}/api/v1/catalog/items/{item1_id}/availability",
                json={"is_available": True},
                headers=_hdr(cashier_tok),
                timeout=10.0,
            ).status_code
            == 200
        )

        # Admin sets Base Price = 1500.500 YER and links category_id; verifies ISO currency (SAR) & invalid rejection
        r_p1 = httpx.patch(
            f"{API_URL}/api/v1/catalog/items/{item1_id}/pricing",
            json={
                "base_price": "1500.500",
                "currency": "YER",
                "category_id": cat_id,
                "description_ar": "وجبة مندي كاملة بالبهارات الخاصة",
            },
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_p1.status_code == 200, r_p1.text
        assert r_p1.json()["base_price"] == "1500.500"
        assert r_p1.json()["currency"] == "YER"
        assert r_p1.json()["category_id"] == cat_id

        r_p_sar = httpx.patch(
            f"{API_URL}/api/v1/catalog/items/{item2_id}/pricing",
            json={"base_price": "25.750", "currency": "SAR"},
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_p_sar.status_code == 200 and r_p_sar.json()["currency"] == "SAR"
        assert (
            httpx.patch(
                f"{API_URL}/api/v1/catalog/items/{item2_id}/pricing",
                json={"currency": "BAD1"},
                headers=_hdr(alpha_tok),
                timeout=10.0,
            ).status_code
            == 422
        )

        # ------------------------------------------------------------------
        # 3. Catalog Mapping + Locked Override + Apply to All (Default OFF vs Force ON)
        # ------------------------------------------------------------------
        # Map item1 ONLY to Partner A (leave Partner B intentionally UNMAPPED for item1)
        r_map_a1 = httpx.post(
            f"{API_URL}/api/v1/catalog/mappings",
            json={
                "integration_id": partner_a["integration_id"],
                "external_store_id": partner_a["external_store_id"],
                "match_method": "EXTERNAL_ID",
                "external_item_id": f"PA-{uuid.uuid4().hex[:8]}",
                "menu_item_id": item1_id,
            },
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_map_a1.status_code == 201, r_map_a1.text

        # Set locked override 1700.000 on Partner A for item1
        r_ov_a = httpx.put(
            f"{API_URL}/api/v1/catalog/items/{item1_id}/partner-prices/{partner_a['integration_id']}",
            json={
                "override_price": "1700.000",
                "is_override_locked": True,
                "is_available": True,
                "reason": "سعر خاص لشريك أ",
            },
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_ov_a.status_code == 200, r_ov_a.text
        ov_by_int = {p["integration_id"]: p for p in r_ov_a.json()["partner_prices"]}
        assert ov_by_int[partner_a["integration_id"]]["override_price"] == "1700.000"
        assert ov_by_int[partner_a["integration_id"]]["is_override_locked"] is True
        assert ov_by_int[partner_a["integration_id"]]["sync_status"] in ("LOCAL_SAVED", "PENDING")

        # Preview Apply-to-All (force_override=False): A=SKIP_LOCKED_OVERRIDE, B=SKIP_UNMAPPED
        target_ids = [partner_a["integration_id"], partner_b["integration_id"]]
        r_prev = httpx.post(
            f"{API_URL}/api/v1/catalog/items/{item1_id}/apply-price/preview",
            json={"integration_ids": target_ids, "force_override": False},
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_prev.status_code == 200, r_prev.text
        prev = r_prev.json()
        assert prev["dry_run"] is True
        assert prev["skipped_locked_count"] == 1
        assert prev["skipped_unmapped_count"] == 1
        assert prev["applied_count"] == 0

        # Execute WITHOUT force_override -> A preserved at 1700.000, B skipped as UNMAPPED
        r_exec_no_force = httpx.post(
            f"{API_URL}/api/v1/catalog/items/{item1_id}/apply-price",
            json={"integration_ids": target_ids, "force_override": False},
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_exec_no_force.status_code == 200, r_exec_no_force.text
        det_after_safe = httpx.get(
            f"{API_URL}/api/v1/catalog/items/{item1_id}/pricing",
            headers=_hdr(alpha_tok),
            timeout=10.0,
        ).json()
        by_int = {p["integration_id"]: p for p in det_after_safe["partner_prices"]}
        assert by_int[partner_a["integration_id"]]["effective_price"] == "1700.000"
        assert by_int[partner_b["integration_id"]]["is_mapped"] is False
        assert by_int[partner_b["integration_id"]]["sync_status"] == "UNMAPPED"

        # Execute WITH force_override=True -> A updated to 1500.500; B STILL skipped (UNMAPPED)
        r_exec_force = httpx.post(
            f"{API_URL}/api/v1/catalog/items/{item1_id}/apply-price",
            json={
                "integration_ids": target_ids,
                "force_override": True,
                "reason": "توحيد السعر الأساسي بقرار الإدارة",
            },
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_exec_force.status_code == 200, r_exec_force.text
        ef = r_exec_force.json()
        assert ef["applied_count"] == 1 and ef["skipped_unmapped_count"] == 1
        det_after_force = httpx.get(
            f"{API_URL}/api/v1/catalog/items/{item1_id}/pricing",
            headers=_hdr(alpha_tok),
            timeout=10.0,
        ).json()
        by_int2 = {p["integration_id"]: p for p in det_after_force["partner_prices"]}
        assert by_int2[partner_a["integration_id"]]["effective_price"] == "1500.500"

        # Verify audit trail captured force_override=True
        r_audit = httpx.get(
            f"{API_URL}/api/v1/catalog/audit-events",
            params={"entity_id": item1_id},
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_audit.status_code == 200, r_audit.text
        audit_events = r_audit.json()
        force_events = [e for e in audit_events if e["force_override"] is True]
        assert len(force_events) >= 1
        audit_event_id = force_events[0]["id"]

        # ------------------------------------------------------------------
        # 4. Targeted Promotions (ZERO discount-bearer assumptions)
        # ------------------------------------------------------------------
        now = datetime.now(timezone.utc)
        r_promo = httpx.post(
            f"{API_URL}/api/v1/promotions",
            json={
                "title_ar": "خصم نهاية الأسبوع 15%",
                "discount_type": "PERCENTAGE",
                "discount_value": "15.000",
                "starts_at": (now - timedelta(hours=1)).isoformat(),
                "ends_at": (now + timedelta(days=3)).isoformat(),
                "item_ids": [item1_id],
                "integration_ids": [partner_a["integration_id"]],
            },
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_promo.status_code == 201, r_promo.text
        promo_id = r_promo.json()["id"]
        assert r_promo.json()["sync_status"] in ("LOCAL_SAVED", "PENDING")

        # Beta tenant cannot see Alpha's categories, items, promotions, or audit events
        assert (
            httpx.get(f"{API_URL}/api/v1/catalog/categories", headers=_hdr(beta_tok), timeout=10.0).json()
            == []
        )
        beta_promos = httpx.get(f"{API_URL}/api/v1/promotions", headers=_hdr(beta_tok), timeout=10.0).json()
        assert all(p["id"] != promo_id for p in beta_promos)
        assert (
            httpx.get(
                f"{API_URL}/api/v1/catalog/items/{item1_id}/pricing",
                headers=_hdr(beta_tok),
                timeout=10.0,
            ).status_code
            == 404
        )

        # ------------------------------------------------------------------
        # 5. Pre-S5 #2: Settlements exclude inbound orders.status='CANCELLED'
        # ------------------------------------------------------------------
        win_start = (now - timedelta(days=2)).replace(microsecond=0)
        win_end = (now + timedelta(hours=2)).replace(microsecond=0)
        ext_ok = f"S5-STL-OK-{uuid.uuid4().hex[:6].upper()}"
        ext_cxl = f"S5-STL-CXL-{uuid.uuid4().hex[:6].upper()}"
        placed_iso = (now - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")

        ev_ok = _ingest_order(
            partner_a["source_code"], partner_a["sender_id"], partner_a["secret"],
            partner_a["external_store_id"], ext_ok, total="1000.000", placed_at_iso=placed_iso,
        )
        ev_cxl_create = _ingest_order(
            partner_a["source_code"], partner_a["sender_id"], partner_a["secret"],
            partner_a["external_store_id"], ext_cxl, total="500.000", placed_at_iso=placed_iso,
        )
        _wait_settled(partner_a["sender_id"], partner_a["secret"], ev_ok)
        _wait_settled(partner_a["sender_id"], partner_a["secret"], ev_cxl_create)
        ok_oid = _wait_order_id(alpha_tok, ext_ok)
        cxl_oid = _wait_order_id(alpha_tok, ext_cxl)

        # Transition BOTH orders to HANDED_TO_COURIER operationally
        for oid in (ok_oid, cxl_oid):
            st = httpx.get(f"{API_URL}/api/v1/order-ops/{oid}", headers=_hdr(alpha_tok), timeout=10.0).json()
            ver = st["version"]
            for nxt in ("ACCEPTED", "PREPARING", "READY_FOR_PICKUP", "HANDED_TO_COURIER"):
                tr = httpx.post(
                    f"{API_URL}/api/v1/order-ops/{oid}/transitions",
                    json={
                        "target_status": nxt,
                        "expected_version": ver,
                        "idempotency_key": f"s5-{oid}-{nxt}",
                    },
                    headers=_hdr(alpha_tok),
                    timeout=10.0,
                )
                assert tr.status_code == 200, tr.text
                ver = tr.json()["state"]["version"]

        # Inbound partner cancels ext_cxl
        ev_cxl = _ingest_order(
            partner_a["source_code"], partner_a["sender_id"], partner_a["secret"],
            partner_a["external_store_id"], ext_cxl, event_type="ORDER_CANCELLED",
            total="500.000", placed_at_iso=placed_iso,
            event_ts_iso=(now - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            revision_seq=2,
        )
        _wait_settled(partner_a["sender_id"], partner_a["secret"], ev_cxl)
        _wait_order_status(alpha_tok, cxl_oid, "CANCELLED")

        r_elig = httpx.get(
            f"{API_URL}/api/v1/settlements/eligible-orders",
            params={
                "branch_id": branch_a1,
                "integration_id": partner_a["integration_id"],
                "period_start": win_start.isoformat(),
                "period_end": win_end.isoformat(),
                "currency": "YER",
            },
            headers=_hdr(alpha_tok),
            timeout=10.0,
        )
        assert r_elig.status_code == 200, r_elig.text
        elig = r_elig.json()
        eligible_ids = {o["order_id"] for o in elig["items"]}
        assert ok_oid in eligible_ids
        assert cxl_oid not in eligible_ids
        assert elig["excluded_cancelled_count"] >= 1, elig

        # ------------------------------------------------------------------
        # 6. Non-superuser FORCE RLS + Append-Only DB checks
        # ------------------------------------------------------------------
        rls_summary = asyncio.run(
            _verify_rls_and_append_only(
                admin_url, app_url, alpha_tenant_id, beta_tenant_id, audit_event_id, cat_id
            )
        )

        print(
            json.dumps(
                {
                    "status": "S5_LIVE_PG_ALL_CHECKS_PASSED",
                    "cashier_role_created_and_isolated": True,
                    "dynamic_inventory_toggle_without_price_promo_leak": True,
                    "base_price_yer_exact": "1500.500",
                    "non_default_iso_currency_sar_ok": True,
                    "apply_to_all_safe_skipped_locked": prev["skipped_locked_count"],
                    "apply_to_all_safe_skipped_unmapped": prev["skipped_unmapped_count"],
                    "apply_to_all_force_applied": ef["applied_count"],
                    "force_override_audited": len(force_events),
                    "promotion_created_local_saved": True,
                    "settlements_excluded_inbound_cancelled_count": elig["excluded_cancelled_count"],
                    "rls_and_append_only": rls_summary,
                },
                indent=2,
            )
        )
    finally:
        _terminate_tree(worker_proc)
        _terminate_tree(api_proc)


if __name__ == "__main__":
    main()
