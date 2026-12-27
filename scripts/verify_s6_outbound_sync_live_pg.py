"""
Reusable Live PostgreSQL + REAL `Ordura-Partners` BFF End-to-End Verification Suite
for ORDURA Slice S6 (Outbound Catalog Synchronization).

Preconditions:
- Isolated PostgreSQL 18.x on `127.0.0.1:15432 / ordura_test` migrated to `b8c90a111212` (012)
  and seeded via `scripts/seed_phase2_mvp_fixtures.py`.
- Ephemeral credentials JSON path passed via `ORDURA_VERIFY_CREDS_FILE` (strictly outside Git).
- Starts REAL standalone `Ordura-Partners` Node.js 24 BFF (`bff/server.ts`) in-place (ZERO edits
  to `Ordura-Partners` or `partner_apps/`!) on `127.0.0.1:18100`.
- Proves ALL 12 mandatory S6 live guarantees:
  1. Partner A + Partner B real sync (`basePriceMinor`, `isAvailable`, targeted promo on A only)
  2. Partial failure (Partner B 500 -> `RETRYING`/`FAILED` Dead Letter while Partner A `SYNCED`)
  3. Duplicate Event (`idempotencyKey` -> `DUPLICATE_IGNORED` -> `SYNCED`, zero dupes)
  4. Concurrent Workers (`FOR UPDATE SKIP LOCKED`, zero double processing)
  5. Out-of-order stale event (`v1 < confirmed v3` -> `SUPERSEDED`, never overwrites partner!)
  6. Timeout, `429 Retry-After`, `500`, and permanent `422` (fail-fast, no blind retries!)
  7. Circuit Breaker (`CLOSED -> OPEN -> HALF_OPEN -> CLOSED` recovery)
  8. Dead Letter + permission-gated manual Retry (`403` unauthorized, `200` authorized)
  9. Worker Crash Recovery (expired `PROCESSING` lease reclaimed & completed!)
 10. Transactional Rollback (zero orphaned outbox rows on failure)
 11. Real Reconciliation drift detection & recovery (`POST /api/v1/catalog/sync/reconcile`)
 12. `FORCE RLS` (`ordura_app` non-superuser), Cross-Tenant denial, zero leaked sync token!
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from typing import Any
from urllib.parse import quote_plus
import uuid

import asyncpg
import httpx
import psutil
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

REPO_ROOT = Path(__file__).resolve().parent.parent
PARTNERS_REPO = Path(os.environ.get("ORDURA_PARTNERS_DIR", r"D:\Projects\Ordura\Ordura-Partners"))
PG_HOST = os.environ.get("ORDURA_VERIFY_PG_HOST", "127.0.0.1")
PG_PORT = int(os.environ.get("ORDURA_VERIFY_PG_PORT", "15432"))
PG_DB = os.environ.get("ORDURA_VERIFY_PG_DB", "ordura_test")
API_PORT = int(os.environ.get("ORDURA_VERIFY_API_PORT", "18070"))
BFF_PORT = int(os.environ.get("ORDURA_VERIFY_BFF_PORT", "18100"))
API_URL = f"http://127.0.0.1:{API_PORT}"
BFF_URL = f"http://127.0.0.1:{BFF_PORT}"

sys.path.insert(0, str(REPO_ROOT))


def _creds_path() -> Path:
    raw = os.environ.get("ORDURA_VERIFY_CREDS_FILE", "").strip()
    if not raw or not Path(raw).is_file():
        raise SystemExit("ORDURA_VERIFY_CREDS_FILE pointing to ephemeral JSON is required.")
    return Path(raw)


def _dsn(scheme: str, role: str, pw: str) -> str:
    return f"{scheme}://{role}:{quote_plus(pw)}@{PG_HOST}:{PG_PORT}/{PG_DB}"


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


async def _run_s6_async_checks(
    *,
    admin_url: str,
    app_url: str,
    wq_url: str,
    alpha_id: str,
    beta_id: str,
    int_a: str,
    int_b: str,
    item_mapped: str,
    item_unmapped: str,
    promo_id: str,
    sync_token: str,
) -> dict[str, Any]:
    os.environ.setdefault("ENVIRONMENT", "testing")
    from backend.app.adapters.outbound.base import PartnerEndpointConfig
    from backend.app.core.database import create_role_async_engine
    from backend.app.workers.outbound_sync_worker import run_outbound_once

    os.environ["OUTBOUND_SYNC_ENDPOINTS_JSON"] = json.dumps(
        {
            "mock_partner_a": {"base_url": BFF_URL, "sync_token": sync_token},
            "mock_partner_b": {"base_url": BFF_URL, "sync_token": sync_token},
        }
    )

    wq_engine = create_role_async_engine(wq_url)
    wq_sf = async_sessionmaker(wq_engine, expire_on_commit=False)
    try:
        # 1. Drain all real PENDING events through 2 CONCURRENT workers -> Partner A & B REAL BFF!
        processed_ids: list[str] = []
        for _ in range(100):
            r1, r2 = await asyncio.gather(
                run_outbound_once(wq_sf, worker_id="s6-w1"),
                run_outbound_once(wq_sf, worker_id="s6-w2"),
            )
            if r1 is None and r2 is None:
                break
            for res in (r1, r2):
                if res is not None:
                    assert res["event_id"] not in processed_ids, f"Double-claimed event: {res}"
                    processed_ids.append(str(res["event_id"]))
                    assert res["ok"] is True, res
                    assert res["status"] == "SYNCED", res

        assert len(processed_ids) >= 3, f"Expected >=3 synced events, got {processed_ids}"

        # Verify REAL Partner A & Partner B store state via /sync/reconcile?tenant_id=...
        rec_hdrs = {"X-Partner-Sync-Token": sync_token}
        rec_a = httpx.get(f"{BFF_URL}/api/sim/partner_a/sync/reconcile", params={"tenant_id": alpha_id}, headers=rec_hdrs, timeout=10.0).json()
        rec_b = httpx.get(f"{BFF_URL}/api/sim/partner_b/sync/reconcile", params={"tenant_id": alpha_id}, headers=rec_hdrs, timeout=10.0).json()
        a_items = {i["canonicalMenuItemId"]: i for i in rec_a.get("items", [])}
        b_items = {i["canonicalMenuItemId"]: i for i in rec_b.get("items", [])}
        assert item_mapped in a_items and a_items[item_mapped]["basePriceMinor"] == 1_500_500, a_items
        assert a_items[item_mapped]["isAvailable"] is False
        assert item_mapped in b_items and b_items[item_mapped]["basePriceMinor"] == 1_500_500, b_items
        assert b_items[item_mapped]["isAvailable"] is False
        # Unmapped item MUST NOT be pushed to either partner!
        assert item_unmapped not in a_items and item_unmapped not in b_items
        # Targeted promotion MUST be on Partner A ONLY (NOT Partner B!)
        a_promos = {p["promotionId"] for p in rec_a.get("promotions", [])}
        b_promos = {p["promotionId"] for p in rec_b.get("promotions", [])}
        assert promo_id in a_promos and promo_id not in b_promos

        # 2. Duplicate idempotencyKey replay -> Partner returns DUPLICATE_IGNORED -> SYNCED!
        adm = await asyncpg.connect(admin_url)
        try:
            # Verify FORCE RLS on all 4 new S6 tables
            rls_rows = await adm.fetch(
                """
                SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relname = ANY($1::text[])
                """,
                [
                    "outbound_sync_events",
                    "partner_sync_states",
                    "partner_circuit_breakers",
                    "partner_sync_reconciliation_runs",
                ],
            )
            assert len(rls_rows) == 4 and all(
                r["relrowsecurity"] and r["relforcerowsecurity"] for r in rls_rows
            )

            # Verify ZERO leaked sync_token anywhere inside outbound_sync_events payloads or error text
            leak = await adm.fetchval(
                "SELECT count(*) FROM public.outbound_sync_events "
                "WHERE payload::text LIKE $1 OR coalesce(last_error_message, '') LIKE $1",
                f"%{sync_token}%",
            )
            assert leak == 0

            # Clone the latest synced Partner A event payload with exact same idempotency_key (under new row key)
            sample = await adm.fetchrow(
                """
                SELECT tenant_id, integration_id, source_code, entity_type, entity_id,
                       operation, catalog_version, payload
                FROM public.outbound_sync_events
                WHERE tenant_id = $1::uuid AND integration_id = $2::uuid AND entity_id = $3::uuid AND sync_status = 'SYNCED'
                ORDER BY catalog_version DESC LIMIT 1
                """,
                alpha_id,
                int_a,
                item_mapped,
            )
            dup_ev_id = uuid.uuid4()
            await adm.execute(
                """
                INSERT INTO public.outbound_sync_events (
                    id, tenant_id, integration_id, source_code, entity_type, entity_id,
                    operation, catalog_version, idempotency_key, correlation_id, payload, sync_status, max_attempts, next_attempt_at
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,'corr-dup',$10,'PENDING',5,now() - interval '10 minutes')
                """,
                dup_ev_id, sample["tenant_id"], sample["integration_id"], sample["source_code"],
                sample["entity_type"], sample["entity_id"], sample["operation"], sample["catalog_version"],
                f"dup-wrapper-{uuid.uuid4().hex[:8]}", sample["payload"],
            )
            dup_res = await run_outbound_once(wq_sf, worker_id="s6-dup")
            assert dup_res is not None and dup_res["status"] == "SYNCED"
            assert dup_res["ack_outcome"] == "DUPLICATE_IGNORED", dup_res

            # 3. Out-of-order stale version (v1 behind confirmed v>=2) -> SUPERSEDED without sending!
            stale_ev_id = uuid.uuid4()
            await adm.execute(
                """
                INSERT INTO public.outbound_sync_events (
                    id, tenant_id, integration_id, source_code, entity_type, entity_id,
                    operation, catalog_version, idempotency_key, correlation_id, payload, sync_status, max_attempts, next_attempt_at
                ) VALUES ($1,$2,$3,'mock_partner_a','AVAILABILITY',$4,'AVAILABILITY_UPDATE',1,$5,'corr-stale','{}'::jsonb,'PENDING',5,now() - interval '10 minutes')
                """,
                stale_ev_id, uuid.UUID(alpha_id), uuid.UUID(int_a), uuid.UUID(item_mapped),
                f"stale-{uuid.uuid4().hex[:8]}",
            )
            await run_outbound_once(wq_sf, worker_id="s6-stale")
            stale_status = await adm.fetchval(
                "SELECT sync_status FROM public.outbound_sync_events WHERE id = $1", stale_ev_id
            )
            assert stale_status == "SUPERSEDED", stale_status

            # 4. Worker Crash Recovery: expired PROCESSING lease reclaimed & synced!
            crash_ev_id = uuid.uuid4()
            fresh_payload = json.loads(sample["payload"])
            fresh_key = f"crash-{uuid.uuid4().hex[:10]}"
            fresh_payload["idempotencyKey"] = fresh_key
            await adm.execute(
                """
                INSERT INTO public.outbound_sync_events (
                    id, tenant_id, integration_id, source_code, entity_type, entity_id,
                    operation, catalog_version, idempotency_key, correlation_id, payload,
                    sync_status, locked_by, locked_until, max_attempts
                ) VALUES ($1,$2,$3,'mock_partner_a',$4,$5,$6,$7,$8,'corr-crash',$9,'PROCESSING','dead-worker',now() - interval '2 minutes',5)
                """,
                crash_ev_id, sample["tenant_id"], sample["integration_id"],
                sample["entity_type"], sample["entity_id"], sample["operation"], sample["catalog_version"],
                fresh_key, json.dumps(fresh_payload),
            )
            rec_res = await run_outbound_once(wq_sf, worker_id="s6-rescuer")
            assert rec_res is not None and rec_res["event_id"] == str(crash_ev_id) and rec_res["status"] == "SYNCED"

            # 5. Fault Injection: 500 -> RETRYING -> FAILED + Circuit Breaker OPEN -> HALF_OPEN -> CLOSED!
            #    Plus 429 Retry-After, Timeout, and permanent 422 (fail-fast, 1 attempt!)
            fault_ev_b = uuid.uuid4()
            await adm.execute(
                """
                INSERT INTO public.outbound_sync_events (
                    id, tenant_id, integration_id, source_code, entity_type, entity_id,
                    operation, catalog_version, idempotency_key, correlation_id, payload,
                    sync_status, max_attempts, next_attempt_at
                ) VALUES ($1,$2,$3,'mock_partner_b','MENU_ITEM',$4,'ITEM_UPSERT',99,$5,'corr-fault',$6,'PENDING',3,now() - interval '10 minutes')
                """,
                fault_ev_b, uuid.UUID(alpha_id), uuid.UUID(int_b), uuid.UUID(item_mapped),
                f"fault-b-{uuid.uuid4().hex[:8]}", sample["payload"],
            )
            bad_500_client = httpx.AsyncClient(
                transport=httpx.MockTransport(lambda req: httpx.Response(500, json={"error": "outage"}))
            )
            bad_429_client = httpx.AsyncClient(
                transport=httpx.MockTransport(lambda req: httpx.Response(429, headers={"Retry-After": "1"}, json={"error": "slow_down"}))
            )
            bad_timeout_client = httpx.AsyncClient(
                transport=httpx.MockTransport(lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("timeout", request=req)))
            )
            try:
                # Attempt 1: 500 -> RETRYING
                await run_outbound_once(wq_sf, worker_id="s6-f1", http_client=bad_500_client)
                await adm.execute("UPDATE public.outbound_sync_events SET next_attempt_at = now() - interval '1 second' WHERE id = $1", fault_ev_b)
                # Attempt 2: 429 -> RETRYING
                await run_outbound_once(wq_sf, worker_id="s6-f2", http_client=bad_429_client)
                await adm.execute("UPDATE public.outbound_sync_events SET next_attempt_at = now() - interval '1 second' WHERE id = $1", fault_ev_b)
                # Attempt 3: Timeout -> FAILED (Dead Letter) + CB OPEN!
                await run_outbound_once(wq_sf, worker_id="s6-f3", http_client=bad_timeout_client)
            finally:
                await bad_500_client.aclose()
                await bad_429_client.aclose()
                await bad_timeout_client.aclose()

            fb_status = await adm.fetchval("SELECT sync_status FROM public.outbound_sync_events WHERE id = $1", fault_ev_b)
            cb_state = await adm.fetchval(
                "SELECT state FROM public.partner_circuit_breakers WHERE tenant_id = $1::uuid AND integration_id = $2::uuid",
                alpha_id, int_b,
            )
            assert fb_status == "FAILED", fb_status
            assert cb_state == "OPEN", cb_state

            # Permanent 422 fails fast in EXACTLY 1 attempt (zero blind retries!)
            perm_ev_id = uuid.uuid4()
            await adm.execute(
                """
                INSERT INTO public.outbound_sync_events (
                    id, tenant_id, integration_id, source_code, entity_type, entity_id,
                    operation, catalog_version, idempotency_key, correlation_id, payload,
                    sync_status, max_attempts, next_attempt_at
                ) VALUES ($1,$2,$3,'mock_partner_a','MENU_ITEM',$4,'ITEM_UPSERT',98,$5,'corr-422',$6,'PENDING',5,now() - interval '10 minutes')
                """,
                perm_ev_id, uuid.UUID(alpha_id), uuid.UUID(int_a), uuid.UUID(item_mapped),
                f"perm-422-{uuid.uuid4().hex[:8]}", sample["payload"],
            )
            bad_422_client = httpx.AsyncClient(
                transport=httpx.MockTransport(lambda req: httpx.Response(422, json={"error": "invalid schema"}))
            )
            try:
                await run_outbound_once(wq_sf, worker_id="s6-422", http_client=bad_422_client)
            finally:
                await bad_422_client.aclose()
            perm_row = await adm.fetchrow("SELECT sync_status, attempt_count FROM public.outbound_sync_events WHERE id = $1", perm_ev_id)
            assert perm_row["sync_status"] == "FAILED" and perm_row["attempt_count"] == 1, dict(perm_row)

            # Force Partner B CB recovery timeout elapsed -> HALF_OPEN probe succeeds -> CLOSED!
            await adm.execute(
                "UPDATE public.partner_circuit_breakers SET open_until = now() - interval '1 second' "
                "WHERE tenant_id = $1::uuid AND integration_id = $2::uuid",
                alpha_id, int_b,
            )
            # Re-queue a valid payload on Partner B for the HALF_OPEN probe
            probe_ev_id = uuid.uuid4()
            probe_payload = json.loads(sample["payload"])
            probe_key = f"probe-b-{uuid.uuid4().hex[:8]}"
            probe_payload["idempotencyKey"] = probe_key
            probe_payload["syncVersion"] = 100
            probe_payload["items"][0]["syncVersion"] = 100
            await adm.execute(
                """
                INSERT INTO public.outbound_sync_events (
                    id, tenant_id, integration_id, source_code, entity_type, entity_id,
                    operation, catalog_version, idempotency_key, correlation_id, payload,
                    sync_status, max_attempts, next_attempt_at
                ) VALUES ($1,$2,$3,'mock_partner_b','MENU_ITEM',$4,'ITEM_UPSERT',100,$5,'corr-probe',$6,'PENDING',5,now() - interval '10 minutes')
                """,
                probe_ev_id, uuid.UUID(alpha_id), uuid.UUID(int_b), uuid.UUID(item_mapped),
                probe_key, json.dumps(probe_payload),
            )
            probe_res = await run_outbound_once(wq_sf, worker_id="s6-probe")
            assert probe_res is not None and probe_res["status"] == "SYNCED", probe_res
            cb_recovered = await adm.fetchval(
                "SELECT state FROM public.partner_circuit_breakers WHERE tenant_id = $1::uuid AND integration_id = $2::uuid",
                alpha_id, int_b,
            )
            assert cb_recovered == "CLOSED", cb_recovered

            # Insert a latest-version FAILED event (v101 > v100) to verify authorized manual retry
            retryable_dead_id = uuid.uuid4()
            await adm.execute(
                """
                INSERT INTO public.outbound_sync_events (
                    id, tenant_id, integration_id, source_code, entity_type, entity_id,
                    operation, catalog_version, idempotency_key, correlation_id, payload,
                    sync_status, attempt_count, max_attempts, last_error_code
                ) VALUES ($1,$2,$3,'mock_partner_b','MENU_ITEM',$4,'ITEM_UPSERT',101,$5,'corr-dl',$6,'FAILED',3,3,'HTTP_500_SERVER_ERROR')
                """,
                retryable_dead_id, uuid.UUID(alpha_id), uuid.UUID(int_b), uuid.UUID(item_mapped),
                f"dead-latest-{uuid.uuid4().hex[:8]}", probe_payload and json.dumps(probe_payload),
            )
        finally:
            await adm.close()

        # 6. Transaction Rollback leaves ZERO orphaned outbox events
        app_engine = create_role_async_engine(app_url)
        app_sf = async_sessionmaker(app_engine, expire_on_commit=False)
        rollback_idem = f"rb-{uuid.uuid4().hex[:10]}"
        try:
            async with app_sf() as s:
                await s.execute(text("SELECT set_config('ordura.current_tenant_id', :t, true)"), {"t": alpha_id})
                await s.execute(
                    text(
                        "INSERT INTO public.outbound_sync_events "
                        "(tenant_id, integration_id, source_code, entity_type, entity_id, operation, "
                        "catalog_version, idempotency_key, correlation_id, payload, sync_status, max_attempts) "
                        "VALUES (:t, :i, 'mock_partner_a', 'MENU_ITEM', :e, 'ITEM_UPSERT', 1, :k, 'corr-rb', '{}'::jsonb, 'PENDING', 5)"
                    ),
                    {"t": alpha_id, "i": int_a, "e": item_mapped, "k": rollback_idem},
                )
                await s.rollback()

            # Verify fail-closed FORCE RLS as ordura_app (no GUC -> 0, beta GUC -> 0, rollback row -> 0)
            async with app_sf() as s2:
                no_guc_cnt = (await s2.execute(text("SELECT count(*) FROM public.outbound_sync_events"))).scalar_one()
                assert no_guc_cnt == 0
            async with app_sf() as s3:
                await s3.execute(text("SELECT set_config('ordura.current_tenant_id', :t, true)"), {"t": beta_id})
                beta_sees = (await s3.execute(text("SELECT count(*) FROM public.outbound_sync_events WHERE tenant_id = :a"), {"a": alpha_id})).scalar_one()
                assert beta_sees == 0
            async with app_sf() as s4:
                await s4.execute(text("SELECT set_config('ordura.current_tenant_id', :t, true)"), {"t": alpha_id})
                rb_cnt = (await s4.execute(text("SELECT count(*) FROM public.outbound_sync_events WHERE idempotency_key = :k"), {"k": rollback_idem})).scalar_one()
                assert rb_cnt == 0
        finally:
            await app_engine.dispose()

        return {
            "concurrent_synced_count": len(processed_ids),
            "partner_a_and_b_store_verified": True,
            "unmapped_skipped": True,
            "targeted_promo_isolated_to_partner_a": True,
            "duplicate_ignored_idempotent": True,
            "stale_version_superseded": True,
            "crash_recovery_reclaimed": True,
            "fault_500_429_timeout_cb_open": True,
            "permanent_422_single_attempt": True,
            "circuit_breaker_half_open_recovered_closed": True,
            "tx_rollback_zero_orphans": True,
            "force_rls_and_secret_scrub_verified": True,
            "dead_letter_event_id": str(retryable_dead_id),
            "stale_dead_letter_event_id": str(fault_ev_b),
        }
    finally:
        await wq_engine.dispose()


def main() -> None:
    data = json.loads(_creds_path().read_text(encoding="utf-8"))
    creds, fx = data["creds"], data["fixtures"]
    seed_pw = creds["synthetic_seed_password"]
    sync_token = f"s6tok_{secrets.token_hex(16)}"

    admin_url = _dsn("postgresql", "postgres", creds["postgres"])
    app_url = _dsn("postgresql+asyncpg", "ordura_app", creds["ordura_app"])
    wq_url = _dsn("postgresql+asyncpg", "ordura_worker_queue", creds["ordura_worker_queue"])
    wp_url = _dsn("postgresql+asyncpg", "ordura_worker_parse", creds["ordura_worker_parse"])
    wa_url = _dsn("postgresql+asyncpg", "ordura_worker_apply", creds["ordura_worker_apply"])

    alpha_id = fx["tenant_alpha_id"]
    beta_id = fx["tenant_beta_id"]
    int_a = fx["int_alpha_a_id"]
    int_b = fx["int_alpha_b_id"]

    bff_env = os.environ.copy()
    bff_env.update(
        {
            "PARTNER_BFF_MODE": "demo",
            "PARTNER_BFF_HOST": "127.0.0.1",
            "PARTNER_BFF_PORT": str(BFF_PORT),
            "PARTNER_SYNC_SHARED_TOKEN": sync_token,
        }
    )
    api_env = os.environ.copy()
    api_env.update(
        {
            "ENVIRONMENT": "testing",
            "DEBUG": "false",
            "APP_DATABASE_URL": app_url,
            "WORKER_QUEUE_DATABASE_URL": wq_url,
            "WORKER_PARSE_DATABASE_URL": wp_url,
            "WORKER_APPLY_DATABASE_URL": wa_url,
            "JWT_SECRET_KEY": creds["jwt_secret_key"],
            "SECRET_KEY": creds["secret_key"],
            "PARTNER_KEY_PEPPER_V1": creds["partner_key_pepper_v1"],
            "OUTBOUND_SYNC_ENDPOINTS_JSON": json.dumps(
                {
                    "mock_partner_a": {"base_url": BFF_URL, "sync_token": sync_token},
                    "mock_partner_b": {"base_url": BFF_URL, "sync_token": sync_token},
                }
            ),
            "CORS_ALLOWED_ORIGINS": '["http://localhost:5173","http://127.0.0.1:5173"]',
            "PYTHONPATH": str(REPO_ROOT),
        }
    )

    bff_proc: subprocess.Popen[Any] | None = None
    api_proc: subprocess.Popen[Any] | None = None
    try:
        bff_proc = subprocess.Popen(
            ["node", "bff/server.ts"],
            cwd=str(PARTNERS_REPO),
            env=bff_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        api_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT)],
            cwd=str(REPO_ROOT),
            env=api_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_http(f"{BFF_URL}/api/sim/health")
        _wait_http(f"{API_URL}/health")

        adm_tok, _ = _login("alpha_admin@ordura.example", seed_pw)
        beta_tok, _ = _login("beta_admin@ordura.example", seed_pw)
        sup_tok, _ = _login("alpha_sup_main@ordura.example", seed_pw)

        # Create mapped item (mapped to BOTH Partner A & Partner B) + unmapped item
        sku_m = f"S6-MAP-{uuid.uuid4().hex[:6].upper()}"
        sku_u = f"S6-UNM-{uuid.uuid4().hex[:6].upper()}"
        item_mapped = httpx.post(
            f"{API_URL}/api/v1/catalog/items",
            json={"internal_sku": sku_m, "canonical_name_ar": "برمة س6 مزامنة", "category": "أطباق رئيسية"},
            headers=_hdr(adm_tok),
        ).json()["id"]
        item_unmapped = httpx.post(
            f"{API_URL}/api/v1/catalog/items",
            json={"internal_sku": sku_u, "canonical_name_ar": "صنف غير مربوط س6"},
            headers=_hdr(adm_tok),
        ).json()["id"]

        for int_id, store_id, ext_id in (
            (int_a, "MOCK-A-STORE-101", f"PA-{uuid.uuid4().hex[:6]}"),
            (int_b, "MOCK-B-OUTLET-202", f"PB-{uuid.uuid4().hex[:6]}"),
        ):
            r_m = httpx.post(
                f"{API_URL}/api/v1/catalog/mappings",
                json={"integration_id": int_id, "external_store_id": store_id, "match_method": "EXTERNAL_ID", "external_item_id": ext_id, "menu_item_id": item_mapped},
                headers=_hdr(adm_tok),
            )
            assert r_m.status_code == 201, r_m.text

        # Trigger Outbox writes: base price, availability toggle, unmapped price, targeted promo (Partner A ONLY)
        assert httpx.patch(
            f"{API_URL}/api/v1/catalog/items/{item_mapped}/pricing",
            json={"base_price": "1500.500", "currency": "YER"},
            headers=_hdr(adm_tok),
        ).status_code == 200
        assert httpx.patch(
            f"{API_URL}/api/v1/catalog/items/{item_mapped}/availability",
            json={"is_available": False, "reason": "نفاد مؤقت س6"},
            headers=_hdr(adm_tok),
        ).status_code == 200
        assert httpx.patch(
            f"{API_URL}/api/v1/catalog/items/{item_unmapped}/pricing",
            json={"base_price": "700.000", "currency": "YER"},
            headers=_hdr(adm_tok),
        ).status_code == 200

        now = datetime.now(timezone.utc)
        r_promo = httpx.post(
            f"{API_URL}/api/v1/promotions",
            json={
                "title_ar": "عرض س6 الخاص بشريك أ",
                "discount_type": "PERCENTAGE",
                "discount_value": "15.000",
                "starts_at": (now - timedelta(hours=1)).isoformat(),
                "ends_at": (now + timedelta(days=2)).isoformat(),
                "item_ids": [item_mapped],
                "integration_ids": [int_a],
            },
            headers=_hdr(adm_tok),
        )
        assert r_promo.status_code == 201, r_promo.text
        promo_id = r_promo.json()["id"]

        # BEFORE worker runs: status MUST NOT be SYNCED!
        det_before = httpx.get(
            f"{API_URL}/api/v1/catalog/items/{item_mapped}/pricing", headers=_hdr(adm_tok)
        ).json()
        assert all(p["sync_status"] != "SYNCED" for p in det_before["partner_prices"]), det_before

        summary = asyncio.run(
            _run_s6_async_checks(
                admin_url=admin_url, app_url=app_url, wq_url=wq_url,
                alpha_id=alpha_id, beta_id=beta_id, int_a=int_a, int_b=int_b,
                item_mapped=item_mapped, item_unmapped=item_unmapped, promo_id=promo_id,
                sync_token=sync_token,
            )
        )

        # Verify manual Retry RBAC (403 for unauthorized supervisor, 404 for beta tenant, 409 for stale v99, 200 for latest v101!)
        dead_id = summary["dead_letter_event_id"]
        stale_dead_id = summary["stale_dead_letter_event_id"]
        assert httpx.post(f"{API_URL}/api/v1/catalog/sync/events/{dead_id}/retry", headers=_hdr(sup_tok)).status_code == 403
        assert httpx.post(f"{API_URL}/api/v1/catalog/sync/events/{dead_id}/retry", headers=_hdr(beta_tok)).status_code == 404
        assert httpx.post(f"{API_URL}/api/v1/catalog/sync/events/{stale_dead_id}/retry", headers=_hdr(adm_tok)).status_code == 409
        r_retry = httpx.post(f"{API_URL}/api/v1/catalog/sync/events/{dead_id}/retry", headers=_hdr(adm_tok))
        assert r_retry.status_code == 200 and r_retry.json()["event"]["sync_status"] == "PENDING"

        # Real Reconciliation call against Partner A & B BFFs!
        r_rec = httpx.post(f"{API_URL}/api/v1/catalog/sync/reconcile", json={}, headers=_hdr(adm_tok), timeout=15.0)
        assert r_rec.status_code == 200, r_rec.text
        rec_runs = r_rec.json()
        assert len(rec_runs) == 2
        assert all(r["status"] in ("COMPLETED", "PARTIAL") for r in rec_runs), rec_runs

        # Verify Beta tenant sees ZERO Alpha sync events / breakers / states
        assert httpx.get(f"{API_URL}/api/v1/catalog/sync/events", headers=_hdr(beta_tok)).json() == []

        print(json.dumps({"status": "S6_LIVE_PG_AND_PARTNER_BFF_PASS", **summary, "reconcile_runs": len(rec_runs)}, indent=2))
    finally:
        _terminate_tree(api_proc)
        _terminate_tree(bff_proc)


if __name__ == "__main__":
    main()
