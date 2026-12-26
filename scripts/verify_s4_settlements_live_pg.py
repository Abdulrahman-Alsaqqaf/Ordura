"""
Reusable Live PostgreSQL Verification Suite for ORDURA Slice S4 (Settlements Ledger).

Preconditions:
- Isolated PostgreSQL 18.x on `127.0.0.1:15432 / ordura_test` migrated to `e5f607080909`
  and seeded via `scripts/seed_phase2_mvp_fixtures.py`.
- Ephemeral credentials JSON path passed via `ORDURA_VERIFY_CREDS_FILE` (strictly outside Git).
- ZERO Docker required. ALL isolation and immutability checks run as REAL system users
  and `ordura_app` (`rolsuper=false, rolbypassrls=false`).
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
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
API_PORT = int(os.environ.get("ORDURA_VERIFY_API_PORT", "18050"))
API_URL = f"http://127.0.0.1:{API_PORT}"


def _creds_path() -> Path:
    raw = os.environ.get("ORDURA_VERIFY_CREDS_FILE", "").strip()
    if not raw or not Path(raw).is_file():
        raise SystemExit("ORDURA_VERIFY_CREDS_FILE pointing to ephemeral JSON is required.")
    return Path(raw)


def _dsn(scheme: str, role: str, pw: str) -> str:
    return f"{scheme}://{role}:{quote_plus(pw)}@{PG_HOST}:{PG_PORT}/{PG_DB}"


def _encode_lp(parts: list[bytes]) -> bytes:
    return b"".join(f"{len(p)}:".encode("ascii") + p + b"\n" for p in parts)


def _sign_req(sender_id: str, secret: str, method: str, path: str, delivery_id: str, raw_body: bytes = b"") -> dict[str, str]:
    ts = str(int(time.time()))
    canonical = _encode_lp([
        b"ORDURA-DEV-AUTH-v1", sender_id.encode("utf-8"), method.upper().encode("ascii"),
        path.encode("utf-8"), ts.encode("ascii"), delivery_id.encode("utf-8"), raw_body,
    ])
    sig = hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
    hdrs = {
        "X-Ordura-Dev-Sender": sender_id, "X-Ordura-Timestamp": ts,
        "X-Ordura-Delivery-Id": delivery_id, "X-Ordura-Signature": sig,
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
    r = httpx.post(f"{API_URL}/api/v1/auth/login", json={"email": email, "password": pw}, timeout=10.0)
    assert r.status_code == 200, r.text
    tok = r.json()["access_token"]
    me = httpx.get(f"{API_URL}/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"}, timeout=10.0).json()
    return tok, me


def _hdr(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def _send_partner_a(secret: str, store_id: str, ref: str, total: str, subtotal: str) -> str:
    b_utc = datetime.now(timezone.utc) - timedelta(seconds=15)
    occ_iso = b_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {
        "envelope": {"event_id": f"evt-{uuid.uuid4().hex}", "event_type": "ORDER_CREATED", "occurred_at": occ_iso, "channel": "delivery_app", "locale": "ar-SA"},
        "merchant": {"store_id": store_id, "brand_tag": "S4_VERIFY", "platform_region": "SA"},
        "order": {
            "order_ref": ref, "revision_seq": 1, "placed_at": occ_iso, "status": "ORDER_CREATED", "currency": "SAR",
            "totals": {"total": total, "subtotal": subtotal, "discount": "0.000", "delivery_fee": "8.000", "tax": "0.000"},
            "lines": [{"line_no": 1, "external_item_id": "SKU-S4", "item_name": "Kabsa", "unit_price": subtotal, "quantity": 1, "line_total": subtotal}],
            "fulfillment_mode": "DELIVERY", "is_scheduled": False,
        },
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    path = "/api/v1/ingest/mock_partner_a"
    r = httpx.post(f"{API_URL}{path}", content=raw, headers=_sign_req("dev_alpha_a", secret, "POST", path, f"dlv-{uuid.uuid4().hex}", raw), timeout=10.0)
    assert r.status_code == 202, r.text
    return str(r.json()["raw_event_id"])


def _wait_settled(sender_id: str, secret: str, raw_id: str) -> None:
    path = f"/api/v1/ingest/events/{raw_id}"
    deadline = time.time() + 25.0
    while time.time() < deadline:
        r = httpx.get(f"{API_URL}{path}", headers=_sign_req(sender_id, secret, "GET", path, f"p-{uuid.uuid4().hex}"), timeout=5.0)
        if r.status_code == 200 and r.json().get("derived_state") == "SETTLED":
            return
        time.sleep(0.25)
    raise AssertionError(f"Timeout settling {raw_id}")


def _hand_order_to_courier(tok: str, order_id: str) -> None:
    for tgt, v in (("ACCEPTED", 1), ("PREPARING", 2), ("READY_FOR_PICKUP", 3), ("HANDED_TO_COURIER", 4)):
        r = httpx.post(f"{API_URL}/api/v1/order-ops/{order_id}/transitions", headers=_hdr(tok), json={"target_status": tgt, "expected_version": v}, timeout=10.0)
        assert r.status_code == 200, f"{tgt} failed: {r.status_code} {r.text}"


async def _verify_rls_and_immutability(
    app_dsn_pg: str, tenant_alpha: str, tenant_beta: str, settlement_id: str
) -> dict[str, Any]:
    conn = await asyncpg.connect(app_dsn_pg)
    try:
        role_row = await conn.fetchrow("SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        assert role_row["current_user"] == "ordura_app" and not role_row["rolsuper"] and not role_row["rolbypassrls"]

        no_guc = {
            t: int(await conn.fetchval(f"SELECT count(*)::int FROM public.{t}"))
            for t in ("settlements", "settlement_orders", "settlement_payments", "settlement_audit_events")
        }
        assert all(v == 0 for v in no_guc.values()), no_guc

        async with conn.transaction():
            await conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", tenant_beta)
            beta_sees = int(await conn.fetchval("SELECT count(*)::int FROM public.settlements WHERE id = $1::uuid", settlement_id))
            assert beta_sees == 0

        async with conn.transaction():
            await conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", tenant_alpha)
            for tbl in ("settlement_payments", "settlement_audit_events"):
                for op_sql in (
                    f"UPDATE public.{tbl} SET id = id WHERE settlement_id = $1::uuid",
                    f"DELETE FROM public.{tbl} WHERE settlement_id = $1::uuid",
                ):
                    try:
                        async with conn.transaction():
                            await conn.execute(op_sql, settlement_id)
                        raise AssertionError(f"ordura_app mutated append-only {tbl}!")
                    except asyncpg.InsufficientPrivilegeError:
                        pass

            actions = await conn.fetch(
                "SELECT DISTINCT action FROM public.security_audit_logs "
                "WHERE action LIKE 'SETTLEMENT_%' ORDER BY action"
            )
            audit_actions = [str(r["action"]) for r in actions]

        return {
            "role": dict(role_row),
            "no_guc_counts": no_guc,
            "beta_sees_alpha": beta_sees,
            "append_only_enforced": True,
            "security_audit_actions": audit_actions,
        }
    finally:
        await conn.close()


def main() -> None:
    if PG_PORT == 5432 or PG_DB.lower() == "ordura_dev":
        raise SystemExit("Refusing to run against port 5432 / ordura_dev!")
    data = json.loads(_creds_path().read_text(encoding="utf-8"))
    creds, fx = data["creds"], data["fixtures"]
    py_exe = sys.executable

    app_dsn_pg = _dsn("postgresql", "ordura_app", creds["ordura_app"])
    app_dsn_sa = _dsn("postgresql+asyncpg", "ordura_app", creds["ordura_app"])
    wq_dsn = _dsn("postgresql+asyncpg", "ordura_worker_queue", creds["ordura_worker_queue"])
    wp_dsn = _dsn("postgresql+asyncpg", "ordura_worker_parse", creds["ordura_worker_parse"])
    wa_dsn = _dsn("postgresql+asyncpg", "ordura_worker_apply", creds["ordura_worker_apply"])

    mock_creds_json = json.dumps({
        "dev_alpha_a": {"tenant_id": fx["tenant_alpha_id"], "integration_id": fx["int_alpha_a_id"], "source_code": "mock_partner_a", "dev_secret": creds["partner_a_alpha_secret"]},
    })
    base_env = os.environ.copy()
    base_env.update({
        "ENVIRONMENT": "testing", "DEBUG": "false",
        "SECRET_KEY": creds["secret_key"], "JWT_SECRET_KEY": creds["jwt_secret_key"],
        "PARTNER_KEY_PEPPER_V1": creds["partner_key_pepper_v1"],
        "PYTHONPATH": str(REPO_ROOT),
    })

    import tempfile
    api_log = Path(tempfile.mkstemp(prefix='ordura_s4_api_', suffix='.log')[1])
    w_log = Path(tempfile.mkstemp(prefix='ordura_s4_w_', suffix='.log')[1])
    api_fh = api_log.open('w', encoding='utf-8')
    w_fh = w_log.open('w', encoding='utf-8')
    t_start = time.time()
    def _step(msg: str) -> None:
        print(f'[STEP {time.time() - t_start:6.2f}s] {msg}', file=sys.stderr, flush=True)
    api_proc: subprocess.Popen[Any] | None = None
    w_proc: subprocess.Popen[Any] | None = None
    try:
        api_proc = subprocess.Popen(
            [py_exe, "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "info"],
            cwd=str(REPO_ROOT),
            env={**base_env, "APP_DATABASE_URL": app_dsn_sa, "ALLOW_DEV_MOCK_PARTNER_AUTH": "true", "DEV_MOCK_PARTNER_CREDENTIALS_JSON": mock_creds_json},
            stdout=api_fh, stderr=subprocess.STDOUT, text=True,
        )
        w_proc = subprocess.Popen(
            [py_exe, "-m", "backend.app.workers", "--worker-id", "s4-w1", "--poll-interval", "0.2", "--log-level", "INFO"],
            cwd=str(REPO_ROOT),
            env={**base_env, "WORKER_QUEUE_DATABASE_URL": wq_dsn, "WORKER_PARSE_DATABASE_URL": wp_dsn, "WORKER_APPLY_DATABASE_URL": wa_dsn},
            stdout=w_fh, stderr=subprocess.STDOUT, text=True,
        )
        _wait_http(f"{API_URL}/health")
        _step('API healthy')

        pw = creds["synthetic_seed_password"]
        super_tok, _ = _login("platform_super_admin@ordura.example", pw)
        adm_tok, _ = _login("alpha_admin@ordura.example", pw)
        sup_tok, sup_me = _login("alpha_sup_main@ordura.example", pw)
        beta_tok, _ = _login("beta_admin@ordura.example", pw)

        br_list = httpx.get(f"{API_URL}/api/v1/branches", headers=_hdr(adm_tok)).json()
        br_map = {b["code"]: b["id"] for b in (br_list["items"] if isinstance(br_list, dict) else br_list)}
        br_a, br_b = br_map["ALP-RYD-01"], br_map["ALP-RYD-02"]
        int_a = fx["int_alpha_a_id"]

        # Create 3 orders on Branch A (2 HANDED_TO_COURIER, 1 stays PENDING_RESTAURANT -> must be excluded!)
        ev1 = _send_partner_a(creds["partner_a_alpha_secret"], "MOCK-A-STORE-101", "S4-O1", "62.100", "54.100")
        ev2 = _send_partner_a(creds["partner_a_alpha_secret"], "MOCK-A-STORE-101", "S4-O2", "40.200", "32.200")
        ev3 = _send_partner_a(creds["partner_a_alpha_secret"], "MOCK-A-STORE-101", "S4-O3-EXCL", "99.000", "91.000")
        ev_b = _send_partner_a(creds["partner_a_alpha_secret"], "MOCK-A-STORE-102", "S4-BRB", "50.000", "42.000")
        for ev in (ev1, ev2, ev3, ev_b):
            _wait_settled("dev_alpha_a", creds["partner_a_alpha_secret"], ev)

        q = httpx.get(f"{API_URL}/api/v1/order-ops/queue?page_size=50", headers=_hdr(adm_tok)).json()
        by_ref = {i["external_order_id"]: i["order_id"] for i in q["items"]}
        _hand_order_to_courier(adm_tok, by_ref["S4-O1"])
        _hand_order_to_courier(adm_tok, by_ref["S4-O2"])
        _hand_order_to_courier(adm_tok, by_ref["S4-BRB"])

        p_start = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        p_end = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

        _step('# 1. Permission denials before grants')
        # 1. Permission denials before grants
        assert httpx.get(f"{API_URL}/api/v1/settlements", headers=_hdr(super_tok)).status_code == 403
        assert httpx.get(f"{API_URL}/api/v1/settlements", headers=_hdr(sup_tok)).status_code == 403

        _step('# 2. Eligible preview')
        # 2. Eligible preview excludes PENDING_RESTAURANT & Branch B -> exact Decimal sum 102.300
        prev = httpx.get(
            f"{API_URL}/api/v1/settlements/eligible-orders",
            headers=_hdr(adm_tok),
            params={"branch_id": br_a, "integration_id": int_a, "period_start": p_start, "period_end": p_end},
        )
        assert prev.status_code == 200, prev.text
        prev_json = prev.json()
        assert prev_json["orders_count"] == 2 and prev_json["gross_sales_amount"] == "102.300", prev_json

        _step('# 3. Concurrent creation race:')
        # 3. Concurrent creation race: EXACTLY one 201 and one 409 (no double-inclusion!)
        def _race_create(idem: str) -> int:
            return httpx.post(
                f"{API_URL}/api/v1/settlements",
                headers=_hdr(adm_tok),
                json={
                    "branch_id": br_a, "integration_id": int_a, "period_type": "BIWEEKLY_15D",
                    "period_start": p_start, "period_end": p_end, "currency": "SAR",
                    "partner_deductions_amount": "12.300", "manual_adjustment_amount": "0.000",
                    "notes": "Biweekly race test", "idempotency_key": idem,
                },
                timeout=10.0,
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_race_create, "s4-race-1")
            f2 = pool.submit(_race_create, "s4-race-2")
            race_codes = sorted([f1.result(), f2.result()])
        assert race_codes in ([201, 409], [201, 422]), race_codes

        # Fetch created settlement
        lst = httpx.get(f"{API_URL}/api/v1/settlements", headers=_hdr(adm_tok)).json()
        assert lst["total"] == 1
        s_id = lst["items"][0]["id"]
        assert lst["items"][0]["due_amount"] == "90.000"
        assert lst["items"][0]["difference_amount"] == "-12.300"

        _step('# 4. Cancel unpaid DRAFT')
        # 4. Cancel unpaid DRAFT (releases orders), then create fresh MONTHLY settlement with idempotent replay
        assert httpx.post(
            f"{API_URL}/api/v1/settlements/{s_id}/cancel",
            headers=_hdr(adm_tok),
            json={"expected_version": 1, "reason": "إعادة احتساب الفترة الشهرية"},
        ).status_code == 200

        c_body = {
            "branch_id": br_a, "integration_id": int_a, "period_type": "MONTHLY",
            "period_start": p_start, "period_end": p_end, "currency": "SAR",
            "partner_deductions_amount": "10.300", "manual_adjustment_amount": "0.000",
            "notes": "Monthly settlement", "idempotency_key": "s4-monthly-idem",
        }
        c1 = httpx.post(f"{API_URL}/api/v1/settlements", headers=_hdr(adm_tok), json=c_body)
        c2 = httpx.post(f"{API_URL}/api/v1/settlements", headers=_hdr(adm_tok), json=c_body)
        assert c1.status_code == 201 and c1.json()["idempotent_replay"] is False
        assert c2.status_code == 201 and c2.json()["idempotent_replay"] is True
        s2_id = c1.json()["settlement"]["id"]
        assert c1.json()["settlement"]["due_amount"] == "92.000"

        _step('# 5. Approve -> pay partial')
        # 5. Approve -> pay partial (40.000) -> overpayment rejected (409) -> idempotent pay replay -> final pay (52.000) -> SETTLED
        a1 = httpx.post(f"{API_URL}/api/v1/settlements/{s2_id}/approve", headers=_hdr(adm_tok), json={"expected_version": 1, "idempotency_key": "app-1"})
        assert a1.status_code == 200 and a1.json()["settlement"]["status"] == "APPROVED"

        p1_body = {"expected_version": 2, "amount": "40.000", "payment_reference": "RCPT-001", "idempotency_key": "pay-1"}
        p1 = httpx.post(f"{API_URL}/api/v1/settlements/{s2_id}/payments", headers=_hdr(adm_tok), json=p1_body)
        p1_rep = httpx.post(f"{API_URL}/api/v1/settlements/{s2_id}/payments", headers=_hdr(adm_tok), json=p1_body)
        assert p1.status_code == 200 and p1.json()["settlement"]["status"] == "PARTIALLY_PAID"
        assert p1.json()["settlement"]["remaining_amount"] == "52.000"
        assert p1_rep.status_code == 200 and p1_rep.json()["idempotent_replay"] is True

        # Overpayment blocked (409)
        assert httpx.post(f"{API_URL}/api/v1/settlements/{s2_id}/payments", headers=_hdr(adm_tok), json={"expected_version": 3, "amount": "60.000"}).status_code == 409
        # Cancel after payment blocked (409)
        assert httpx.post(f"{API_URL}/api/v1/settlements/{s2_id}/cancel", headers=_hdr(adm_tok), json={"expected_version": 3, "reason": "after pay"}).status_code == 409

        # Concurrent final payment: exactly one 200, one 409!
        def _race_pay(idem: str) -> int:
            return httpx.post(
                f"{API_URL}/api/v1/settlements/{s2_id}/payments",
                headers=_hdr(adm_tok),
                json={"expected_version": 3, "amount": "52.000", "payment_reference": "RCPT-002", "idempotency_key": idem},
                timeout=10.0,
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            fp1 = pool.submit(_race_pay, "pay-final-1")
            fp2 = pool.submit(_race_pay, "pay-final-2")
            pay_race = sorted([fp1.result(), fp2.result()])
        assert pay_race == [200, 409], pay_race

        det_final = httpx.get(f"{API_URL}/api/v1/settlements/{s2_id}", headers=_hdr(adm_tok)).json()
        assert det_final["status"] == "SETTLED" and det_final["paid_amount"] == "92.000" and det_final["remaining_amount"] == "0.000"
        assert len(det_final["payments"]) == 2 and len(det_final["audit_events"]) == 4

        _step('# 6. Branch & Tenant isolation')
        # 6. Branch & Tenant isolation
        assert httpx.get(f"{API_URL}/api/v1/settlements/{s2_id}", headers=_hdr(beta_tok)).status_code == 404
        assert httpx.get(f"{API_URL}/api/v1/settlements", headers=_hdr(beta_tok)).json()["total"] == 0
        # Grant settlements.read to alpha_sup_main on Branch A only -> reads s2_id, denied Branch B create
        g_sr = httpx.put(f"{API_URL}/api/v1/permissions/users/{sup_me['id']}", headers=_hdr(adm_tok), json={"permission_key": "settlements.read", "branch_id": br_a, "is_granted": True})
        assert g_sr.status_code == 200
        assert httpx.get(f"{API_URL}/api/v1/settlements/{s2_id}", headers=_hdr(sup_tok)).status_code == 200
        assert httpx.post(f"{API_URL}/api/v1/settlements", headers=_hdr(sup_tok), json={**c_body, "branch_id": br_b, "idempotency_key": "brb-deny"}).status_code == 403
        assert httpx.post(f"{API_URL}/api/v1/settlements/{s2_id}/payments", headers=_hdr(sup_tok), json={"expected_version": 4, "amount": "1.000"}).status_code == 403

        rls_proof = asyncio.run(_verify_rls_and_immutability(app_dsn_pg, fx["tenant_alpha_id"], fx["tenant_beta_id"], s2_id))
        print(json.dumps({
            "status": "S4_LIVE_PG_PASS",
            "eligible_preview_gross": prev_json["gross_sales_amount"],
            "create_race_codes": race_codes,
            "payment_race_codes": pay_race,
            "final_status": det_final["status"],
            "final_paid": det_final["paid_amount"],
            "final_remaining": det_final["remaining_amount"],
            "rls_and_audit": rls_proof,
        }, indent=2, ensure_ascii=False))
    except Exception:
        try:
            async def _dump_pg() -> None:
                c = await asyncpg.connect(_dsn('postgresql', 'postgres', creds['postgres']))
                try:
                    act = await c.fetch("SELECT pid, usename, state, wait_event_type, wait_event, query_start, left(query, 160) AS q FROM pg_stat_activity WHERE datname = $1 ORDER BY pid", PG_DB)
                    locks = await c.fetch("SELECT l.pid, l.locktype, l.mode, l.granted, c.relname FROM pg_locks l LEFT JOIN pg_class c ON c.oid = l.relation WHERE l.database = (SELECT oid FROM pg_database WHERE datname = $1)", PG_DB)
                    print('=== PG_STAT_ACTIVITY ===', file=sys.stderr)
                    for r in act: print(dict(r), file=sys.stderr)
                    print('=== PG_LOCKS ===', file=sys.stderr)
                    for r in locks: print(dict(r), file=sys.stderr)
                finally:
                    await c.close()
            asyncio.run(_dump_pg())
        except Exception as de:
            print(f'PG DUMP FAILED: {de}', file=sys.stderr)
        api_fh.flush()
        w_fh.flush()
        print('=== API LOG ===', file=sys.stderr)
        print(api_log.read_text(encoding='utf-8', errors='replace')[-5000:], file=sys.stderr)
        print('=== WORKER LOG ===', file=sys.stderr)
        print(w_log.read_text(encoding='utf-8', errors='replace')[-3000:], file=sys.stderr)
        raise
    finally:
        _terminate_tree(w_proc)
        _terminate_tree(api_proc)
        api_fh.close()
        w_fh.close()
        for lf in (api_log, w_log):
            try: lf.unlink(missing_ok=True)
            except OSError: pass


if __name__ == "__main__":
    main()
