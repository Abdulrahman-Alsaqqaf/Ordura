"""
Reusable 14-Point Live PostgreSQL Security, Integrity & Compatibility Suite
for ORDURA S1 (Dynamic Permissions) & S2 (Cashier Order Operations Lifecycle).

Preconditions:
- Isolated PostgreSQL 18.x running on `127.0.0.1:15432` / `ordura_test` migrated to head
  (`d4e5f6070808`) and seeded with `scripts/seed_phase2_mvp_fixtures.py`.
- Ephemeral credentials JSON path passed via `ORDURA_VERIFY_CREDS_FILE` (strictly outside Git).
- ZERO Docker required. ALL isolation, rollback, and history checks execute as REAL
  application users and `ordura_app` (`rolsuper=false, rolbypassrls=false`).

Usage:
  $env:ORDURA_VERIFY_CREDS_FILE="C:\\path\\to\\ephemeral_creds.json"
  python scripts/verify_s1_s2_live_pg.py
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Callable
from urllib.parse import quote_plus
import uuid

import asyncpg
import httpx
import psutil
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

REPO_ROOT = Path(__file__).resolve().parent.parent
PG_HOST = os.environ.get("ORDURA_VERIFY_PG_HOST", "127.0.0.1")
PG_PORT = int(os.environ.get("ORDURA_VERIFY_PG_PORT", "15432"))
PG_DB = os.environ.get("ORDURA_VERIFY_PG_DB", "ordura_test")
API_PORT = int(os.environ.get("ORDURA_VERIFY_API_PORT", "18030"))
API_URL = f"http://127.0.0.1:{API_PORT}"
ORIGIN = os.environ.get("ORDURA_VERIFY_ORIGIN", "http://localhost:5173")


def _creds_path() -> Path:
    raw = os.environ.get("ORDURA_VERIFY_CREDS_FILE", "").strip()
    if not raw:
        raise SystemExit(
            "ORDURA_VERIFY_CREDS_FILE is required (path to ephemeral JSON outside Git)."
        )
    path = Path(raw)
    if not path.is_file():
        raise SystemExit(f"Credentials JSON not found: {path}")
    return path


def _dsn(scheme: str, role: str, pw: str) -> str:
    return f"{scheme}://{role}:{quote_plus(pw)}@{PG_HOST}:{PG_PORT}/{PG_DB}"


def _encode_lp(parts: list[bytes]) -> bytes:
    return b"".join(f"{len(p)}:".encode("ascii") + p + b"\n" for p in parts)


def _sign_req(
    sender_id: str,
    secret: str,
    method: str,
    path: str,
    delivery_id: str,
    raw_body: bytes = b"",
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


def _wait_http_ok(url: str, timeout_s: float = 25.0) -> None:
    deadline = time.time() + timeout_s
    last_err = ""
    while time.time() < deadline:
        try:
            r = httpx.get(url, timeout=2.0)
            if r.status_code == 200:
                return
            last_err = f"{r.status_code} {r.text[:200]}"
        except Exception as exc:
            last_err = str(exc)
        time.sleep(0.25)
    raise RuntimeError(f"Service not healthy at {url}: {last_err}")


def _terminate_tree(proc: subprocess.Popen[str] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        p = psutil.Process(proc.pid)
        for child in p.children(recursive=True):
            try:
                child.terminate()
            except psutil.NoSuchProcess:
                pass
        p.terminate()
        try:
            p.wait(timeout=8)
        except psutil.TimeoutExpired:
            for child in p.children(recursive=True):
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    pass
            p.kill()
    except psutil.NoSuchProcess:
        pass


def _login(email: str, password: str) -> tuple[str, dict[str, Any]]:
    r = httpx.post(
        f"{API_URL}/api/v1/auth/login",
        json={"email": email, "password": password},
        timeout=10.0,
    )
    assert r.status_code == 200, f"Login failed for {email}: {r.status_code} {r.text}"
    tok = r.json()["access_token"]
    me = httpx.get(
        f"{API_URL}/api/v1/auth/me",
        headers={"Authorization": f"Bearer {tok}"},
        timeout=10.0,
    )
    assert me.status_code == 200, f"/me failed for {email}: {me.status_code} {me.text}"
    return tok, me.json()


def _hdr(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def _send_partner_a(
    secret: str,
    store_id: str,
    ref: str,
    *,
    step: str = "ORDER_CREATED",
    rev: int = 1,
    base_utc: datetime | None = None,
) -> str:
    b_utc = base_utc or (datetime.now(timezone.utc) - timedelta(seconds=12))
    occ_iso = (b_utc + timedelta(seconds=(rev - 1) * 2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    if step == "ORDER_CREATED":
        payload: dict[str, Any] = {
            "envelope": {
                "event_id": f"evt-{uuid.uuid4().hex}",
                "event_type": "ORDER_CREATED",
                "occurred_at": occ_iso,
                "channel": "delivery_app",
                "locale": "ar-SA",
            },
            "merchant": {
                "store_id": store_id,
                "brand_tag": "REM_VERIFY",
                "platform_region": "SA",
            },
            "order": {
                "order_ref": ref,
                "revision_seq": rev,
                "placed_at": b_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "status": "ORDER_CREATED",
                "currency": "YER",
                "totals": {
                    "total": "62.000",
                    "subtotal": "54.000",
                    "discount": "0.000",
                    "delivery_fee": "8.000",
                    "tax": "0.000",
                },
                "lines": [
                    {
                        "line_no": 1,
                        "external_item_id": "SKU-REM-01",
                        "item_name": "Burmah Meal",
                        "unit_price": "27.000",
                        "quantity": 2,
                        "line_total": "54.000",
                    }
                ],
                "fulfillment_mode": "DELIVERY",
                "is_scheduled": False,
            },
        }
    else:
        payload = {
            "envelope": {
                "event_id": f"evt-{uuid.uuid4().hex}",
                "event_type": "ORDER_STATUS_CHANGED",
                "occurred_at": occ_iso,
                "channel": "delivery_app",
            },
            "merchant": {"store_id": store_id},
            "order": {"order_ref": ref, "revision_seq": rev, "status": step},
        }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    path = "/api/v1/ingest/mock_partner_a"
    r = httpx.post(
        f"{API_URL}{path}",
        content=raw,
        headers=_sign_req("dev_alpha_a", secret, "POST", path, f"dlv-{uuid.uuid4().hex}", raw),
        timeout=10.0,
    )
    assert r.status_code == 202, f"Partner A {step} failed: {r.status_code} {r.text}"
    return str(r.json()["raw_event_id"])


def _send_partner_b(secret: str, store_id: str, ref: str) -> str:
    b_utc = datetime.now(timezone.utc) - timedelta(seconds=12)
    placed_local = (b_utc + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%S")
    payload = {
        "notice_id": f"ntc-{uuid.uuid4().hex}",
        "notice_kind": "TICKET_CREATE",
        "vendor_outlet_code": store_id,
        "ticket_no": ref,
        "state_code": "10_NEW",
        "created_local_time": placed_local,
        "last_modified_local_time": placed_local,
        "currency_code": "YER",
        "grand_total": "45.000",
        "items_subtotal": "38.000",
        "promo_discount": "0.000",
        "shipping_fee": "7.000",
        "vat_amount": "0.000",
        "basket": [
            {
                "pos": 1,
                "sku": "B-SKU-01",
                "title": "Shawarma Box",
                "unit_cost": "19.000",
                "qty": 2,
                "line_total": "38.000",
            }
        ],
        "service_channel": "REM_VERIFY_B",
        "pos_terminal_type": "CLOUD_SIM",
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    path = "/api/v1/ingest/mock_partner_b"
    r = httpx.post(
        f"{API_URL}{path}",
        content=raw,
        headers=_sign_req("dev_alpha_b", secret, "POST", path, f"dlv-{uuid.uuid4().hex}", raw),
        timeout=10.0,
    )
    assert r.status_code == 202, f"Partner B failed: {r.status_code} {r.text}"
    return str(r.json()["raw_event_id"])


def _wait_ingest_settled(
    sender_id: str, secret: str, raw_event_id: str, timeout_s: float = 25.0
) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    path = f"/api/v1/ingest/events/{raw_event_id}"
    while time.time() < deadline:
        r = httpx.get(
            f"{API_URL}{path}",
            headers=_sign_req(sender_id, secret, "GET", path, f"poll-{uuid.uuid4().hex}"),
            timeout=5.0,
        )
        assert r.status_code == 200, f"GET ingest event failed: {r.status_code} {r.text}"
        body = r.json()
        if body.get("derived_state") == "SETTLED":
            return body
        if body.get("derived_state") in ("FAILED", "REJECTED", "DEAD_LETTER"):
            raise AssertionError(f"Ingest failed for {raw_event_id}: {body}")
        time.sleep(0.25)
    raise AssertionError(f"Timed out waiting for SETTLED on {raw_event_id}")


async def _app_rls_cross_tenant_and_no_guc_checks(
    app_dsn_pg: str,
    tenant_alpha: str,
    tenant_beta: str,
    alpha_order_id: str,
    alpha_sup_id: str,
) -> dict[str, Any]:
    conn = await asyncpg.connect(app_dsn_pg)
    try:
        role_info = await conn.fetchrow(
            "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
        )
        assert role_info["current_user"] == "ordura_app"
        assert role_info["rolsuper"] is False and role_info["rolbypassrls"] is False

        no_guc = {
            "user_permissions": int(
                await conn.fetchval("SELECT count(*)::int FROM public.user_permissions")
            ),
            "order_operations_states": int(
                await conn.fetchval("SELECT count(*)::int FROM public.order_operations_states")
            ),
            "order_operation_events": int(
                await conn.fetchval("SELECT count(*)::int FROM public.order_operation_events")
            ),
            "orders": int(await conn.fetchval("SELECT count(*)::int FROM public.orders")),
        }
        assert all(v == 0 for v in no_guc.values()), f"No-GUC leak: {no_guc}"

        async with conn.transaction():
            await conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", tenant_beta)
            beta_sees = {
                "alpha_order": int(
                    await conn.fetchval(
                        "SELECT count(*)::int FROM public.orders WHERE id = $1::uuid",
                        alpha_order_id,
                    )
                ),
                "alpha_oos": int(
                    await conn.fetchval(
                        "SELECT count(*)::int FROM public.order_operations_states WHERE order_id = $1::uuid",
                        alpha_order_id,
                    )
                ),
                "alpha_ooe": int(
                    await conn.fetchval(
                        "SELECT count(*)::int FROM public.order_operation_events WHERE order_id = $1::uuid",
                        alpha_order_id,
                    )
                ),
                "alpha_user_perms": int(
                    await conn.fetchval(
                        "SELECT count(*)::int FROM public.user_permissions WHERE user_id = $1::uuid",
                        alpha_sup_id,
                    )
                ),
            }
            assert all(v == 0 for v in beta_sees.values()), f"Cross-tenant leak: {beta_sees}"

        async with conn.transaction():
            await conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", tenant_alpha)
            assert (
                int(
                    await conn.fetchval(
                        "SELECT count(*)::int FROM public.order_operations_states WHERE order_id = $1::uuid",
                        alpha_order_id,
                    )
                )
                == 1
            )
            privs = {
                p: bool(
                    await conn.fetchval(
                        "SELECT has_table_privilege(current_user, 'public.order_operation_events', $1)",
                        p,
                    )
                )
                for p in ("SELECT", "INSERT", "UPDATE", "DELETE")
            }
            assert privs == {"SELECT": True, "INSERT": True, "UPDATE": False, "DELETE": False}

            trg_cnt = int(
                await conn.fetchval(
                    "SELECT count(*)::int FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                    "WHERE c.relname='order_operation_events' AND t.tgname='trg_ooe_append_only' "
                    "AND NOT t.tgisinternal"
                )
            )
            assert trg_cnt == 1

            try:
                async with conn.transaction():
                    await conn.execute(
                        "UPDATE public.order_operation_events SET reason='x' WHERE order_id=$1::uuid",
                        alpha_order_id,
                    )
                raise AssertionError("ordura_app UPDATE should have failed!")
            except asyncpg.InsufficientPrivilegeError:
                update_denied = True

            try:
                async with conn.transaction():
                    await conn.execute(
                        "DELETE FROM public.order_operation_events WHERE order_id=$1::uuid",
                        alpha_order_id,
                    )
                raise AssertionError("ordura_app DELETE should have failed!")
            except asyncpg.InsufficientPrivilegeError:
                delete_denied = True

        return {
            "role": dict(role_info),
            "no_guc_counts": no_guc,
            "beta_guc_sees_alpha": beta_sees,
            "ooe_privileges": privs,
            "append_only_trigger_present": True,
            "ordura_app_update_denied": update_denied,
            "ordura_app_delete_denied": delete_denied,
        }
    finally:
        await conn.close()


async def _overlapping_retry(
    app_dsn_pg: str, tenant_id: str, order_id: str, send: Callable[[], httpx.Response]
) -> list[httpx.Response]:
    """Holds the order's row lock until two identical requests are both in flight, then lets them go."""
    conn = await asyncpg.connect(app_dsn_pg)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", tenant_id)
            await conn.fetchrow(
                "SELECT version FROM public.order_operations_states WHERE order_id = $1::uuid FOR UPDATE",
                order_id,
            )
            calls = [asyncio.create_task(asyncio.to_thread(send)) for _ in range(2)]
            await asyncio.sleep(1.5)
            assert not any(c.done() for c in calls), "Both requests must be waiting on the row lock"
        return list(await asyncio.gather(*calls))
    finally:
        await conn.close()


async def _app_rls_audit_check(app_dsn_pg: str, tenant_alpha: str) -> list[str]:
    conn = await asyncpg.connect(app_dsn_pg)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", tenant_alpha)
            rows = await conn.fetch(
                "SELECT DISTINCT action FROM public.security_audit_logs "
                "WHERE action = ANY($1::text[]) ORDER BY action",
                [
                    "PERMISSION_GRANTED",
                    "PERMISSION_DENIED",
                    "PERMISSION_REVOKED",
                    "ORDER_REJECTED",
                    "ORDER_CANCELLED_EXCEPTION",
                ],
            )
            return [str(r["action"]) for r in rows]
    finally:
        await conn.close()


async def _test_tx_rollback_on_event_insert_failure(
    app_dsn_sa: str,
    tenant_alpha: str,
    actor_user_id: str,
    order_id: str,
) -> dict[str, Any]:
    sys.path.insert(0, str(REPO_ROOT))
    os.environ.setdefault("ENVIRONMENT", "testing")
    from backend.app.core.database import create_role_async_engine
    from backend.app.core.rls import set_tenant_context
    from backend.app.models.order_ops_models import OrderOperationEvent, OrderOperationsState
    from backend.app.services.order_ops_service import default_order_ops_service

    t_uuid = uuid.UUID(tenant_alpha)
    o_uuid = uuid.UUID(order_id)
    a_uuid = uuid.UUID(actor_user_id)
    engine = create_role_async_engine(app_dsn_sa, testing=True)
    sf = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
    try:
        async with sf() as db_pre:
            await set_tenant_context(db_pre, t_uuid)
            st_pre = (
                await db_pre.execute(
                    select(OrderOperationsState).where(OrderOperationsState.order_id == o_uuid)
                )
            ).scalar_one()
            ev_pre = int(
                (
                    await db_pre.execute(
                        select(func.count(OrderOperationEvent.id)).where(
                            OrderOperationEvent.order_id == o_uuid
                        )
                    )
                ).scalar()
                or 0
            )
            assert st_pre.operational_status == "PENDING_RESTAURANT" and st_pre.version == 1

        fired = {"hit": False}

        def _corrupt_event_insert(conn, cursor, statement, parameters, context, executemany):  # type: ignore[no-untyped-def]
            if not fired["hit"] and "INSERT INTO order_operation_events" in statement:
                fired["hit"] = True
                if isinstance(parameters, dict):
                    new_p = dict(parameters)
                    for k, v in new_p.items():
                        if v == "ACCEPTED":
                            new_p[k] = "__FORCE_CK_FAIL__"
                    return statement, new_p
                if isinstance(parameters, (tuple, list)):
                    new_p = ["__FORCE_CK_FAIL__" if v == "ACCEPTED" else v for v in parameters]
                    return statement, (tuple(new_p) if isinstance(parameters, tuple) else new_p)
            return statement, parameters

        event.listen(engine.sync_engine, "before_cursor_execute", _corrupt_event_insert, retval=True)
        raised_db_error = False
        try:
            async with sf() as db_tx:
                await set_tenant_context(db_tx, t_uuid)
                try:
                    await default_order_ops_service.apply_transition(
                        db_tx,
                        tenant_id=t_uuid,
                        order_id=o_uuid,
                        actor_user_id=a_uuid,
                        target_status="ACCEPTED",
                        expected_version=1,
                        reason=None,
                        idempotency_key="tx-rollback-probe",
                        sla_seconds=300,
                    )
                    await db_tx.commit()
                except IntegrityError as exc:
                    assert "ck_ooe_to_status_values" in str(exc).lower() or "check" in str(exc).lower()
                    raised_db_error = True
                    await db_tx.rollback()
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _corrupt_event_insert)

        assert fired["hit"] is True and raised_db_error is True

        async with sf() as db_post:
            await set_tenant_context(db_post, t_uuid)
            st_post = (
                await db_post.execute(
                    select(OrderOperationsState).where(OrderOperationsState.order_id == o_uuid)
                )
            ).scalar_one()
            ev_post = int(
                (
                    await db_post.execute(
                        select(func.count(OrderOperationEvent.id)).where(
                            OrderOperationEvent.order_id == o_uuid
                        )
                    )
                ).scalar()
                or 0
            )
            assert st_post.operational_status == "PENDING_RESTAURANT"
            assert st_post.version == 1
            assert st_post.accepted_at is None
            assert ev_post == ev_pre

        return {
            "status": "PASS",
            "db_check_constraint_triggered": True,
            "state_after_rollback": st_post.operational_status,
            "version_after_rollback": st_post.version,
            "events_before": ev_pre,
            "events_after": ev_post,
        }
    finally:
        await engine.dispose()


def _test_auth_compatibility(email: str, password: str) -> dict[str, Any]:
    with httpx.Client() as c:
        r_login = c.post(
            f"{API_URL}/api/v1/auth/login",
            json={"email": email, "password": password},
            timeout=10.0,
        )
        assert r_login.status_code == 200, r_login.text
        tok1 = r_login.json()["access_token"]
        refresh_cookie = c.cookies.get("ordura_refresh_token")
        csrf_cookie = c.cookies.get("ordura_csrf_token")
        assert refresh_cookie and csrf_cookie

        r_me = c.get(f"{API_URL}/api/v1/auth/me", headers=_hdr(tok1), timeout=10.0)
        assert r_me.status_code == 200 and r_me.json()["email"] == email

        assert c.post(f"{API_URL}/api/v1/auth/refresh", headers={"Origin": ORIGIN}).status_code == 403

        r_ref = c.post(
            f"{API_URL}/api/v1/auth/refresh",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_cookie},
            timeout=10.0,
        )
        assert r_ref.status_code == 200
        tok2 = r_ref.json()["access_token"]
        assert tok2 and tok2 != tok1
        old_refresh = refresh_cookie
        new_csrf = c.cookies.get("ordura_csrf_token") or csrf_cookie

        assert (
            c.post(
                f"{API_URL}/api/v1/auth/logout",
                headers={"Origin": ORIGIN, "X-CSRF-Token": new_csrf},
                timeout=10.0,
            ).status_code
            == 200
        )

    with httpx.Client() as c2:
        c2.cookies.set("ordura_refresh_token", old_refresh)
        c2.cookies.set("ordura_csrf_token", csrf_cookie)
        assert (
            c2.post(
                f"{API_URL}/api/v1/auth/refresh",
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_cookie},
                timeout=10.0,
            ).status_code
            == 401
        )

    return {
        "status": "PASS",
        "login_and_me": 200,
        "refresh_missing_csrf": 403,
        "refresh_rotated": 200,
        "logout": 200,
        "revoked_cookie_rejected": 401,
    }


def main() -> None:
    if PG_PORT == 5432 or PG_DB.lower() == "ordura_dev":
        raise SystemExit("REFUSING to run against development DB/port 5432!")

    data = json.loads(_creds_path().read_text(encoding="utf-8"))
    creds = data["creds"]
    fx = data["fixtures"]
    py_exe = sys.executable

    app_dsn_pg = _dsn("postgresql", "ordura_app", creds["ordura_app"])
    app_dsn_sa = _dsn("postgresql+asyncpg", "ordura_app", creds["ordura_app"])
    wq_dsn = _dsn("postgresql+asyncpg", "ordura_worker_queue", creds["ordura_worker_queue"])
    wp_dsn = _dsn("postgresql+asyncpg", "ordura_worker_parse", creds["ordura_worker_parse"])
    wa_dsn = _dsn("postgresql+asyncpg", "ordura_worker_apply", creds["ordura_worker_apply"])

    mock_creds_json = json.dumps(
        {
            "dev_alpha_a": {
                "tenant_id": fx["tenant_alpha_id"],
                "integration_id": fx["int_alpha_a_id"],
                "source_code": "mock_partner_a",
                "dev_secret": creds["partner_a_alpha_secret"],
            },
            "dev_alpha_b": {
                "tenant_id": fx["tenant_alpha_id"],
                "integration_id": fx["int_alpha_b_id"],
                "source_code": "mock_partner_b",
                "dev_secret": creds["partner_b_alpha_secret"],
            },
            "dev_beta_a": {
                "tenant_id": fx["tenant_beta_id"],
                "integration_id": fx["int_beta_a_id"],
                "source_code": "mock_partner_a",
                "dev_secret": creds["partner_a_beta_secret"],
            },
        }
    )

    base_env = os.environ.copy()
    base_env.update(
        {
            "ENVIRONMENT": "testing",
            "DEBUG": "false",
            "SECRET_KEY": creds["secret_key"],
            "JWT_SECRET_KEY": creds["jwt_secret_key"],
            "PARTNER_KEY_PEPPER_V1": creds["partner_key_pepper_v1"],
            "CORS_ORIGINS": ORIGIN,
            "PYTHONPATH": str(REPO_ROOT),
        }
    )
    api_env = {
        **base_env,
        "APP_DATABASE_URL": app_dsn_sa,
        "ALLOW_DEV_MOCK_PARTNER_AUTH": "true",
        "DEV_MOCK_PARTNER_CREDENTIALS_JSON": mock_creds_json,
        "ORDER_OPS_ACCEPT_SLA_SECONDS": "300",
    }
    worker_env = {
        **base_env,
        "WORKER_QUEUE_DATABASE_URL": wq_dsn,
        "WORKER_PARSE_DATABASE_URL": wp_dsn,
        "WORKER_APPLY_DATABASE_URL": wa_dsn,
        "WORKER_REAPER_INTERVAL_SECONDS": "2",
    }

    api_proc: subprocess.Popen[str] | None = None
    w_proc: subprocess.Popen[str] | None = None
    report: dict[str, Any] = {}
    try:
        api_proc = subprocess.Popen(
            [
                py_exe,
                "-m",
                "uvicorn",
                "backend.app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(API_PORT),
                "--log-level",
                "warning",
            ],
            cwd=str(REPO_ROOT),
            env=api_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        w_proc = subprocess.Popen(
            [
                py_exe,
                "-m",
                "backend.app.workers",
                "--worker-id",
                "s1s2-verify-w1",
                "--poll-interval",
                "0.2",
                "--log-level",
                "WARNING",
            ],
            cwd=str(REPO_ROOT),
            env=worker_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        _wait_http_ok(f"{API_URL}/health")

        pw = creds["synthetic_seed_password"]
        super_tok, _ = _login("platform_super_admin@ordura.example", pw)
        alpha_adm_tok, alpha_adm_me = _login("alpha_admin@ordura.example", pw)
        alpha_sup_tok, alpha_sup_me = _login("alpha_sup_main@ordura.example", pw)
        beta_adm_tok, _ = _login("beta_admin@ordura.example", pw)
        alpha_adm_id = alpha_adm_me["id"]
        alpha_sup_id = alpha_sup_me["id"]

        br_body = httpx.get(f"{API_URL}/api/v1/branches", headers=_hdr(alpha_adm_tok)).json()
        br_list = br_body["items"] if isinstance(br_body, dict) and "items" in br_body else br_body
        br_map = {b["code"]: b["id"] for b in br_list}
        br_a, br_b = br_map["ALP-RYD-01"], br_map["ALP-RYD-02"]

        report["12_existing_auth_compatibility"] = _test_auth_compatibility(
            "alpha_admin@ordura.example", pw
        )

        base_utc_a = datetime.now(timezone.utc) - timedelta(seconds=15)
        ref_a_main = f"VER-A1-{uuid.uuid4().hex[:6]}"
        ref_a_rej = f"VER-A2-{uuid.uuid4().hex[:6]}"
        ref_a_can = f"VER-A3-{uuid.uuid4().hex[:6]}"
        ref_a_brb = f"VER-AB-{uuid.uuid4().hex[:6]}"
        ref_a_race = f"VER-AR-{uuid.uuid4().hex[:6]}"
        ref_a_rb = f"VER-RB-{uuid.uuid4().hex[:6]}"
        ref_b_main = f"VER-B1-{uuid.uuid4().hex[:6]}"

        ev_a1 = _send_partner_a(
            creds["partner_a_alpha_secret"],
            "MOCK-A-STORE-101",
            ref_a_main,
            step="ORDER_CREATED",
            rev=1,
            base_utc=base_utc_a,
        )
        _wait_ingest_settled("dev_alpha_a", creds["partner_a_alpha_secret"], ev_a1)
        ev_a1_s2 = _send_partner_a(
            creds["partner_a_alpha_secret"],
            "MOCK-A-STORE-101",
            ref_a_main,
            step="STORE_ACCEPTED",
            rev=2,
            base_utc=base_utc_a,
        )
        _wait_ingest_settled("dev_alpha_a", creds["partner_a_alpha_secret"], ev_a1_s2)
        ev_b1 = _send_partner_b(creds["partner_b_alpha_secret"], "MOCK-B-OUTLET-202", ref_b_main)
        _wait_ingest_settled("dev_alpha_b", creds["partner_b_alpha_secret"], ev_b1)

        for store, ref in (
            ("MOCK-A-STORE-101", ref_a_rej),
            ("MOCK-A-STORE-101", ref_a_can),
            ("MOCK-A-STORE-102", ref_a_brb),
            ("MOCK-A-STORE-101", ref_a_race),
            ("MOCK-A-STORE-101", ref_a_rb),
        ):
            ev = _send_partner_a(creds["partner_a_alpha_secret"], store, ref)
            _wait_ingest_settled("dev_alpha_a", creds["partner_a_alpha_secret"], ev)

        ord_body = httpx.get(
            f"{API_URL}/api/v1/orders?page_size=50", headers=_hdr(alpha_adm_tok)
        ).json()
        ord_map = {o["external_order_id"]: o for o in ord_body["items"]}
        o_main = ord_map[ref_a_main]["id"]
        o_rej = ord_map[ref_a_rej]["id"]
        o_can = ord_map[ref_a_can]["id"]
        o_brb = ord_map[ref_a_brb]["id"]
        o_race = ord_map[ref_a_race]["id"]
        o_rb = ord_map[ref_a_rb]["id"]
        o_b1 = ord_map[ref_b_main]["id"]

        h_in = httpx.get(f"{API_URL}/api/v1/orders/{o_main}/history", headers=_hdr(alpha_adm_tok))
        assert h_in.status_code == 200
        in_statuses = [e.get("new_status") or e.get("to_status") or e.get("status") for e in h_in.json()]
        assert "NEW" in in_statuses and "PENDING_CONFIRMATION" in in_statuses
        report["11_existing_ingestion_compatibility"] = {
            "status": "PASS",
            "partner_a_settled": True,
            "partner_b_settled": True,
            "inbound_history_statuses": in_statuses,
            "partner_b_order_id": o_b1,
        }

        q_adm = httpx.get(
            f"{API_URL}/api/v1/order-ops/queue?page_size=50", headers=_hdr(alpha_adm_tok)
        )
        assert q_adm.status_code == 200 and q_adm.json()["total"] >= 7

        assert httpx.get(f"{API_URL}/api/v1/order-ops/queue", headers=_hdr(alpha_sup_tok)).status_code == 200
        assert httpx.get(f"{API_URL}/api/v1/order-ops/{o_main}", headers=_hdr(alpha_sup_tok)).status_code == 200
        assert (
            httpx.post(
                f"{API_URL}/api/v1/order-ops/{o_main}/transitions",
                headers=_hdr(alpha_sup_tok),
                json={"target_status": "ACCEPTED", "expected_version": 1},
            ).status_code
            == 403
        )
        report["01_read_without_accept"] = {"status": "PASS", "queue": 200, "detail": 200, "accept": 403}

        assert (
            httpx.put(
                f"{API_URL}/api/v1/permissions/users/{alpha_sup_id}",
                headers=_hdr(alpha_adm_tok),
                json={"permission_key": "orders.accept", "branch_id": br_b, "is_granted": True},
            ).status_code
            == 403
        )
        r_g_acc = httpx.put(
            f"{API_URL}/api/v1/permissions/users/{alpha_sup_id}",
            headers=_hdr(alpha_adm_tok),
            json={"permission_key": "orders.accept", "branch_id": br_a, "is_granted": True},
        )
        assert r_g_acc.status_code == 200
        g_acc_id = r_g_acc.json()["id"]
        q_sup = httpx.get(
            f"{API_URL}/api/v1/order-ops/queue?page_size=50", headers=_hdr(alpha_sup_tok)
        ).json()
        assert o_main in {i["order_id"] for i in q_sup["items"]}
        assert o_brb not in {i["order_id"] for i in q_sup["items"]}
        assert httpx.get(f"{API_URL}/api/v1/order-ops/{o_brb}", headers=_hdr(alpha_sup_tok)).status_code == 403
        assert (
            httpx.post(
                f"{API_URL}/api/v1/order-ops/{o_brb}/transitions",
                headers=_hdr(alpha_sup_tok),
                json={"target_status": "ACCEPTED", "expected_version": 1},
            ).status_code
            == 403
        )
        r_deny = httpx.put(
            f"{API_URL}/api/v1/permissions/users/{alpha_sup_id}",
            headers=_hdr(alpha_adm_tok),
            json={"permission_key": "orders.read", "branch_id": br_a, "is_granted": False},
        )
        assert r_deny.status_code == 200
        assert httpx.get(f"{API_URL}/api/v1/order-ops/queue", headers=_hdr(alpha_sup_tok)).status_code == 403
        assert (
            httpx.delete(
                f"{API_URL}/api/v1/permissions/users/{alpha_sup_id}/{r_deny.json()['id']}",
                headers=_hdr(alpha_adm_tok),
            ).status_code
            == 204
        )
        report["02_branch_a_vs_branch_b"] = {"status": "PASS"}

        def _race(tok: str, key: str) -> int:
            return httpx.post(
                f"{API_URL}/api/v1/order-ops/{o_race}/transitions",
                headers=_hdr(tok),
                json={"target_status": "ACCEPTED", "expected_version": 1, "idempotency_key": key},
                timeout=10.0,
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_race, alpha_adm_tok, f"race-1-{uuid.uuid4().hex[:6]}")
            f2 = pool.submit(_race, alpha_sup_tok, f"race-2-{uuid.uuid4().hex[:6]}")
            race_codes = sorted([f1.result(), f2.result()])
        assert race_codes == [200, 409]
        race_det = httpx.get(f"{API_URL}/api/v1/order-ops/{o_race}", headers=_hdr(alpha_adm_tok)).json()
        assert race_det["version"] == 3 and race_det["operational_status"] == "PREPARING"
        assert [e["to_status"] for e in race_det["events"]][-2:] == ["ACCEPTED", "PREPARING"]
        assert sum(1 for e in race_det["events"] if e["to_status"] == "ACCEPTED") == 1
        report["04_concurrent_accept"] = {"status": "PASS", "http_codes": race_codes}

        idem_key = f"idem-acc-{uuid.uuid4().hex[:8]}"
        r_acc1 = httpx.post(
            f"{API_URL}/api/v1/order-ops/{o_main}/transitions",
            headers=_hdr(alpha_sup_tok),
            json={"target_status": "ACCEPTED", "expected_version": 1, "idempotency_key": idem_key},
        )
        r_acc2 = httpx.post(
            f"{API_URL}/api/v1/order-ops/{o_main}/transitions",
            headers=_hdr(alpha_sup_tok),
            json={"target_status": "ACCEPTED", "expected_version": 1, "idempotency_key": idem_key},
        )
        assert r_acc1.status_code == 200 and r_acc1.json()["idempotent_replay"] is False
        assert r_acc2.status_code == 200 and r_acc2.json()["idempotent_replay"] is True
        report["05_idempotent_repeated_accept"] = {"status": "PASS"}

        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_rej}/transitions", headers=_hdr(alpha_adm_tok), json={"target_status": "PREPARING", "expected_version": 1}).status_code == 409
        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_main}/transitions", headers=_hdr(alpha_adm_tok), json={"target_status": "HANDED_TO_COURIER", "expected_version": 3}).status_code == 409
        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_rej}/transitions", headers=_hdr(alpha_adm_tok), json={"target_status": "PENDING_RESTAURANT", "expected_version": 1}).status_code == 409
        for tgt, v in (("READY_FOR_PICKUP", 3), ("HANDED_TO_COURIER", 4)):
            assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_main}/transitions", headers=_hdr(alpha_adm_tok), json={"target_status": tgt, "expected_version": v}).status_code == 200
        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_main}/transitions", headers=_hdr(alpha_adm_tok), json={"target_status": "CANCELLED_EXCEPTION", "expected_version": 5, "reason": "late"}).status_code == 409
        report["06_invalid_transition_rejection"] = {"status": "PASS"}

        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_rej}/transitions", headers=_hdr(alpha_adm_tok), json={"target_status": "REJECTED", "expected_version": 1}).status_code == 422
        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_rej}/transitions", headers=_hdr(alpha_adm_tok), json={"target_status": "REJECTED", "expected_version": 1, "reason": ""}).status_code == 422
        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_rej}/transitions", headers=_hdr(alpha_adm_tok), json={"target_status": "REJECTED", "expected_version": 1, "reason": "   "}).status_code == 422
        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_rej}/transitions", headers=_hdr(alpha_adm_tok), json={"target_status": "REJECTED", "expected_version": 1, "reason": "نفاد الصنف"}).status_code == 200
        report["07_mandatory_rejection_reason"] = {"status": "PASS"}

        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_can}/transitions", headers=_hdr(alpha_adm_tok), json={"target_status": "CANCELLED_EXCEPTION", "expected_version": 1, "reason": "early"}).status_code == 409
        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_can}/transitions", headers=_hdr(alpha_sup_tok), json={"target_status": "ACCEPTED", "expected_version": 1}).status_code == 200
        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_can}/transitions", headers=_hdr(alpha_sup_tok), json={"target_status": "CANCELLED_EXCEPTION", "expected_version": 3, "reason": "no perm"}).status_code == 403
        r_g_rej = httpx.put(f"{API_URL}/api/v1/permissions/users/{alpha_sup_id}", headers=_hdr(alpha_adm_tok), json={"permission_key": "orders.reject", "branch_id": br_a, "is_granted": True})
        assert r_g_rej.status_code == 200
        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_can}/transitions", headers=_hdr(alpha_sup_tok), json={"target_status": "CANCELLED_EXCEPTION", "expected_version": 3}).status_code == 422
        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_can}/transitions", headers=_hdr(alpha_sup_tok), json={"target_status": "CANCELLED_EXCEPTION", "expected_version": 3, "reason": "انقطاع الكهرباء"}).status_code == 200
        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_can}/transitions", headers=_hdr(alpha_adm_tok), json={"target_status": "ACCEPTED", "expected_version": 4}).status_code == 409
        assert httpx.delete(f"{API_URL}/api/v1/permissions/users/{alpha_sup_id}/{r_g_rej.json()['id']}", headers=_hdr(alpha_adm_tok)).status_code == 204
        report["08_cancellation_permission_and_policy"] = {"status": "PASS"}

        report["09_tx_rollback_on_event_insert_failure"] = asyncio.run(
            _test_tx_rollback_on_event_insert_failure(app_dsn_sa, fx["tenant_alpha_id"], alpha_adm_id, o_rb)
        )

        assert httpx.get(f"{API_URL}/api/v1/permissions", headers=_hdr(super_tok)).status_code == 403
        assert httpx.get(f"{API_URL}/api/v1/order-ops/queue", headers=_hdr(super_tok)).status_code == 403
        assert httpx.get(f"{API_URL}/api/v1/permissions/users/{alpha_sup_id}", headers=_hdr(beta_adm_tok)).status_code == 404
        assert httpx.get(f"{API_URL}/api/v1/order-ops/queue", headers=_hdr(beta_adm_tok)).json()["total"] == 0
        assert httpx.get(f"{API_URL}/api/v1/order-ops/{o_main}", headers=_hdr(beta_adm_tok)).status_code == 404
        assert httpx.post(f"{API_URL}/api/v1/order-ops/{o_main}/transitions", headers=_hdr(beta_adm_tok), json={"target_status": "ACCEPTED", "expected_version": 1}).status_code == 404
        assert httpx.get(f"{API_URL}/api/v1/orders/{o_main}", headers=_hdr(beta_adm_tok)).status_code == 404
        rls_proof = asyncio.run(
            _app_rls_cross_tenant_and_no_guc_checks(
                app_dsn_pg, fx["tenant_alpha_id"], fx["tenant_beta_id"], o_main, alpha_sup_id
            )
        )
        report["03_cross_tenant_denial"] = {"status": "PASS", "ordura_app_rls": rls_proof}

        det_main = httpx.get(f"{API_URL}/api/v1/order-ops/{o_main}", headers=_hdr(alpha_adm_tok)).json()
        assert [e["version_after"] for e in det_main["events"]] == [1, 2, 3, 4, 5]
        in_main_after = httpx.get(f"{API_URL}/api/v1/orders/{o_main}", headers=_hdr(alpha_adm_tok)).json()
        assert in_main_after["status"] == "OUT_FOR_DELIVERY"  # handed over by the cashier
        assert httpx.delete(f"{API_URL}/api/v1/permissions/users/{alpha_sup_id}/{g_acc_id}", headers=_hdr(alpha_adm_tok)).status_code == 204
        audits = asyncio.run(_app_rls_audit_check(app_dsn_pg, fx["tenant_alpha_id"]))
        assert {
            "PERMISSION_GRANTED",
            "PERMISSION_DENIED",
            "PERMISSION_REVOKED",
            "ORDER_REJECTED",
            "ORDER_CANCELLED_EXCEPTION",
        }.issubset(set(audits))
        report["10_status_history_integrity"] = {"status": "PASS", "security_audit_actions_via_rls": audits}

        retry_key = f"idem-overlap-{uuid.uuid4().hex[:8]}"

        def _ready(target: str = "READY_FOR_PICKUP") -> httpx.Response:
            return httpx.post(
                f"{API_URL}/api/v1/order-ops/{o_race}/transitions",
                headers=_hdr(alpha_adm_tok),
                json={"target_status": target, "expected_version": 3, "idempotency_key": retry_key},
                timeout=15.0,
            )

        overlap = asyncio.run(_overlapping_retry(app_dsn_pg, fx["tenant_alpha_id"], o_race, _ready))
        assert [r.status_code for r in overlap] == [200, 200], [r.text for r in overlap]
        assert sorted(r.json()["idempotent_replay"] for r in overlap) == [False, True]
        ready_det = httpx.get(f"{API_URL}/api/v1/order-ops/{o_race}", headers=_hdr(alpha_adm_tok)).json()
        assert ready_det["version"] == 4
        assert sum(1 for e in ready_det["events"] if e["to_status"] == "READY_FOR_PICKUP") == 1
        assert _ready("HANDED_TO_COURIER").status_code == 409
        report["13_overlapping_retry_and_key_reuse"] = {"status": "PASS", "http_codes": [200, 200, 409]}

        # The restaurant rejected `o_rej`, yet the app delivers it. The app also withdraws `o_brb`, still pending.
        for store, ref, step in (
            ("MOCK-A-STORE-101", ref_a_rej, "DELIVERED_TO_CUSTOMER"),
            ("MOCK-A-STORE-102", ref_a_brb, "ORDER_CANCELLED"),
        ):
            ev = _send_partner_a(creds["partner_a_alpha_secret"], store, ref, step=step, rev=2)
            _wait_ingest_settled("dev_alpha_a", creds["partner_a_alpha_secret"], ev)

        def _get(path: str) -> dict[str, Any]:
            r = httpx.get(f"{API_URL}/api/v1/{path}", headers=_hdr(alpha_adm_tok), timeout=10.0)
            assert r.status_code == 200, f"{path}: {r.status_code} {r.text}"
            return r.json()

        conflicts = {o["id"] for o in _get("orders?page_size=100&status_conflict=true")["items"]}
        assert o_rej in conflicts and o_brb not in conflicts
        assert _get(f"orders/{o_rej}")["status_conflict"] is True
        agreeing = {o["id"] for o in _get("orders?page_size=100&status_conflict=false")["items"]}
        assert not conflicts & agreeing
        assert len(conflicts | agreeing) == _get("orders?page_size=1")["total"]
        active = _get("order-ops/queue?stage=active&page_size=100")
        assert o_brb not in {i["order_id"] for i in active["items"]}
        overdue = _get("order-ops/queue?overdue_only=true&page_size=100")
        assert o_brb not in {i["order_id"] for i in overdue["items"]}
        report["14_conflict_flag_and_withdrawn_orders"] = {"status": "PASS", "conflicts": len(conflicts)}

        print(json.dumps(report, indent=2, ensure_ascii=False))
    finally:
        _terminate_tree(w_proc)
        _terminate_tree(api_proc)


if __name__ == "__main__":
    main()
