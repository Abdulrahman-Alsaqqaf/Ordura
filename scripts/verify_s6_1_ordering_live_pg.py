"""
Reusable Live PostgreSQL Verification Suite for ORDURA Slice S6.1:
Outbound Synchronization Consistency, Unified Version Ordering, Concurrent Worker Races,
Lease Expiry Fencing & Field-Level Reconciliation.

Preconditions:
- Isolated ORDURA PG 18.4 on `127.0.0.1:15432 / ordura_test` (Migrations 001..012, seeded).
- Isolated Partners PG 18.4 on `127.0.0.1:15433` (`partner_a_db` & `partner_b_db`).
- Creds passed via `ORDURA_VERIFY_CREDS_FILE` and `ORDURA_PARTNER_CREDS_FILE` (strictly outside Git).
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import secrets
import sys
import time
from typing import Any
from urllib.parse import quote_plus
import uuid
import subprocess

import asyncpg
import httpx
import psutil
from sqlalchemy.ext.asyncio import async_sessionmaker

REPO_ROOT = Path(__file__).resolve().parent.parent
PARTNERS_ROOT = Path(os.environ.get("ORDURA_PARTNERS_DIR", r"D:\Projects\Ordura\Ordura-Partners"))
PG_HOST = os.environ.get("ORDURA_VERIFY_PG_HOST", "127.0.0.1")
PG_PORT = int(os.environ.get("ORDURA_VERIFY_PG_PORT", "15432"))
PG_DB = os.environ.get("ORDURA_VERIFY_PG_DB", "ordura_test")
API_PORT = int(os.environ.get("ORDURA_VERIFY_API_PORT", "18075"))
BFF_PORT = int(os.environ.get("ORDURA_VERIFY_BFF_PORT", "18105"))
API_URL = f"http://127.0.0.1:{API_PORT}"
BFF_URL = f"http://127.0.0.1:{BFF_PORT}"

sys.path.insert(0, str(REPO_ROOT))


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


def _login(email: str, pw: str) -> str:
    r = httpx.post(f"{API_URL}/api/v1/auth/login", json={"email": email, "password": pw}, timeout=10.0)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


async def _run_s6_1_async(
    *,
    admin_url: str,
    wq_url: str,
    pa_db_url: str,
    pb_db_url: str,
    alpha_id: str,
    int_a: str,
    int_b: str,
    adm_tok: str,
    sync_token: str,
) -> dict[str, Any]:
    os.environ.setdefault("ENVIRONMENT", "testing")
    os.environ["OUTBOUND_SYNC_ENDPOINTS_JSON"] = json.dumps(
        {
            "mock_partner_a": {"base_url": BFF_URL, "sync_token": sync_token},
            "mock_partner_b": {"base_url": BFF_URL, "sync_token": sync_token},
        }
    )
    from backend.app.adapters.outbound.base import OutboundDispatchResult
    from backend.app.core.database import create_role_async_engine
    from backend.app.services.outbound_sync_service import default_outbound_sync_service
    from backend.app.workers.outbound_sync_worker import run_outbound_once

    hdr = {"Authorization": f"Bearer {adm_tok}"}
    wq_engine = create_role_async_engine(wq_url)
    wq_sf = async_sessionmaker(wq_engine, expire_on_commit=False)
    adm = await asyncpg.connect(admin_url)
    pa = await asyncpg.connect(pa_db_url)
    pb = await asyncpg.connect(pb_db_url)
    try:
        # Drain any pending events left over from prior verification scripts on the shared isolated DB.
        for _ in range(50):
            if await run_outbound_once(wq_sf, worker_id="s61-pre-drain") is None:
                break

        # Helper to create mapped item on BOTH Partner A & Partner B
        def _new_mapped_item(name: str) -> str:
            sku = f"S61-{uuid.uuid4().hex[:6].upper()}"
            ir = httpx.post(
                f"{API_URL}/api/v1/catalog/items",
                json={"internal_sku": sku, "canonical_name_ar": name, "category": "أطباق رئيسية"},
                headers=hdr,
                timeout=10.0,
            )
            assert ir.status_code == 201, ir.text
            iid = ir.json()["id"]
            for i_id, store_id, ext_id in (
                (int_a, "MOCK-A-STORE-101", f"A-{sku}"),
                (int_b, "MOCK-B-OUTLET-202", f"B-{sku}"),
            ):
                mr = httpx.post(
                    f"{API_URL}/api/v1/catalog/mappings",
                    json={
                        "integration_id": i_id,
                        "menu_item_id": iid,
                        "external_store_id": store_id,
                        "external_item_id": ext_id,
                        "match_method": "EXTERNAL_ID",
                    },
                    headers=hdr,
                    timeout=10.0,
                )
                assert mr.status_code == 201, mr.text
            return iid

        # 1. Cross-entity_type supersede (`MENU_ITEM v2` -> `AVAILABILITY v3` -> `PARTNER_PRICE v4`)
        item_sup = _new_mapped_item("صنف س6.1 توحيد الإصدارات")
        assert httpx.patch(
            f"{API_URL}/api/v1/catalog/items/{item_sup}/pricing",
            json={"base_price": "1200.000", "currency": "YER"},
            headers=hdr,
        ).status_code == 200
        assert httpx.patch(
            f"{API_URL}/api/v1/catalog/items/{item_sup}/availability",
            json={"is_available": False},
            headers=hdr,
        ).status_code == 200
        assert httpx.put(
            f"{API_URL}/api/v1/catalog/items/{item_sup}/partner-prices/{int_a}",
            json={"override_price": "1350.000", "currency": "YER", "is_override_locked": True, "is_available": True},
            headers=hdr,
        ).status_code == 200

        sup_rows = await adm.fetch(
            """
            SELECT entity_type, catalog_version, sync_status
            FROM public.outbound_sync_events
            WHERE tenant_id = $1::uuid AND integration_id = $2::uuid AND entity_id = $3::uuid
            ORDER BY catalog_version ASC
            """,
            alpha_id, int_a, item_sup,
        )
        # v2 (MENU_ITEM) and v3 (AVAILABILITY) MUST be SUPERSEDED by v4 (PARTNER_PRICE)!
        by_ver = {int(r["catalog_version"]): r["sync_status"] for r in sup_rows}
        assert by_ver[2] == "SUPERSEDED" and by_ver[3] == "SUPERSEDED" and by_ver[4] == "PENDING", by_ver

        # Drain v4 -> Partner A (override 1350.000) & v3 -> Partner B (base 1200.000, unavailable)
        for _ in range(20):
            if await run_outbound_once(wq_sf, worker_id="s61-drain") is None:
                break

        # 2. Real 2-worker race: MENU_ITEM v2 claimed by w1 -> AVAILABILITY v3 enqueued -> w2 defers v3
        #    -> w1 lease expires -> w2 marks v2 SUPERSEDED & dispatches v3 -> w1 late HTTP 200 APPLIED arrives!
        item_race = _new_mapped_item("صنف س6.1 سباق العاملين")
        assert httpx.patch(
            f"{API_URL}/api/v1/catalog/items/{item_race}/pricing",
            json={"base_price": "2000.000", "currency": "YER"},
            headers=hdr,
        ).status_code == 200

        # Worker 1 claims v2 (Partner A) and releases DB transaction BEFORE HTTP!
        async with wq_sf() as s_w1:
            ev_v2 = await default_outbound_sync_service.claim_next_due_event(
                s_w1, worker_id="s61-w1", lease_seconds=60
            )
            await s_w1.commit()
        assert ev_v2 is not None and ev_v2.catalog_version == 2 and ev_v2.entity_type == "MENU_ITEM", ev_v2
        target_int = str(ev_v2.integration_id)
        other_int = int_b if target_int == int_a else int_a

        # While v2 holds an active lease, enqueue AVAILABILITY v3!
        assert httpx.patch(
            f"{API_URL}/api/v1/catalog/items/{item_race}/availability",
            json={"is_available": False},
            headers=hdr,
        ).status_code == 200

        # Worker 2 attempts to claim while v2 has an active unexpired lease on `target_int`!
        # It may claim `other_int`'s v3 event, NEVER `target_int`'s v3!
        for _ in range(5):
            async with wq_sf() as s_chk:
                cand = await default_outbound_sync_service.claim_next_due_event(
                    s_chk, worker_id="s61-w2-check", lease_seconds=60
                )
                await s_chk.commit()
            if cand is None:
                break
            assert not (
                str(cand.entity_id) == item_race
                and str(cand.integration_id) == target_int
                and cand.catalog_version == 3
            ), f"In-flight serialization violated: claimed v3 while v2 lease active! {cand.id}"
            async with wq_sf() as s_fin:
                await default_outbound_sync_service.apply_dispatch_outcome(
                    s_fin,
                    event_id=cand.id,
                    result=OutboundDispatchResult(ok=True, http_status=200, retryable=False, ack_outcome="APPLIED"),
                    worker_id="s61-w2-check",
                )
                await s_fin.commit()

        # Simulate lease expiry on Worker 1's stalled v2!
        await adm.execute(
            "UPDATE public.outbound_sync_events SET locked_until = now() - interval '5 seconds' WHERE id = $1",
            ev_v2.id,
        )

        # Worker 2 runs real dispatch against live Partner BFF (PG 15433):
        # It must supersede expired v2 AND dispatch v3 -> SYNCED!
        w2_res = await run_outbound_once(wq_sf, worker_id="s61-w2")
        assert w2_res is not None and w2_res["status"] == "SYNCED" and w2_res["operation"] == "AVAILABILITY_UPDATE", w2_res

        v2_status_after_w2 = await adm.fetchval(
            "SELECT sync_status FROM public.outbound_sync_events WHERE id = $1", ev_v2.id
        )
        assert v2_status_after_w2 == "SUPERSEDED", f"Expected expired v2 SUPERSEDED, got {v2_status_after_w2}"

        # NOW Worker 1's late HTTP response (200 APPLIED!) finally returns!
        async with wq_sf() as s_late:
            await default_outbound_sync_service.apply_dispatch_outcome(
                s_late,
                event_id=ev_v2.id,
                result=OutboundDispatchResult(ok=True, http_status=200, retryable=False, ack_outcome="APPLIED"),
                worker_id="s61-w1",
            )
            await s_late.commit()

        v2_final = await adm.fetchval("SELECT sync_status FROM public.outbound_sync_events WHERE id = $1", ev_v2.id)
        assert v2_final == "SUPERSEDED", f"Late v2 overwrote SUPERSEDED: {v2_final}"

        # Verify direct stale apply_dispatch_outcome guard (even if row is still PROCESSING with matching worker_id!)
        ghost_id = uuid.uuid4()
        await adm.execute(
            """
            INSERT INTO public.outbound_sync_events (
                id, tenant_id, integration_id, source_code, entity_type, entity_id,
                operation, catalog_version, idempotency_key, correlation_id, payload,
                sync_status, locked_by, locked_until, max_attempts
            ) VALUES ($1,$2,$3,$4,'MENU_ITEM',$5,'PRICE_UPDATE',2,$6,'corr-ghost','{}'::jsonb,'PROCESSING','s61-ghost',now() + interval '30 seconds',5)
            """,
            ghost_id, uuid.UUID(alpha_id), uuid.UUID(target_int),
            "mock_partner_a" if target_int == int_a else "mock_partner_b",
            uuid.UUID(item_race), f"ghost-{uuid.uuid4().hex[:8]}",
        )
        async with wq_sf() as s_ghost:
            ghost_out = await default_outbound_sync_service.apply_dispatch_outcome(
                s_ghost,
                event_id=ghost_id,
                result=OutboundDispatchResult(ok=True, http_status=200, retryable=False, ack_outcome="STALE_VERSION_IGNORED"),
                worker_id="s61-ghost",
            )
            await s_ghost.commit()
        assert ghost_out is not None and ghost_out.sync_status == "SUPERSEDED"

        # Verify dashboard pricing API reflects SYNCED v3 (NEVER masked by late/ghost v2!)
        race_dto = httpx.get(
            f"{API_URL}/api/v1/catalog/items/{item_race}/pricing", headers=hdr, timeout=10.0
        ).json()
        tgt_partner = next(p for p in race_dto["partner_prices"] if p["integration_id"] == target_int)
        assert tgt_partner["sync_status"] == "SYNCED", tgt_partner
        assert tgt_partner["partner_confirmed_version"] == 3, tgt_partner

        # 3. Manual retry of stale FAILED v2 event when v3 exists MUST return 409 Conflict!
        stale_failed_id = uuid.uuid4()
        await adm.execute(
            """
            INSERT INTO public.outbound_sync_events (
                id, tenant_id, integration_id, source_code, entity_type, entity_id,
                operation, catalog_version, idempotency_key, correlation_id, payload,
                sync_status, max_attempts
            ) VALUES ($1,$2,$3,'mock_partner_a','MENU_ITEM',$4,'PRICE_UPDATE',2,$5,'corr-rf','{}'::jsonb,'FAILED',5)
            """,
            stale_failed_id, uuid.UUID(alpha_id), uuid.UUID(int_a), uuid.UUID(item_race),
            f"stale-fail-{uuid.uuid4().hex[:8]}",
        )
        retry_409 = httpx.post(f"{API_URL}/api/v1/catalog/sync/events/{stale_failed_id}/retry", headers=hdr, timeout=10.0)
        assert retry_409.status_code == 409, f"Expected 409 retrying stale event, got {retry_409.status_code} {retry_409.text}"

        # 4. Field-level Reconciliation drift test WITH EQUAL sync_version (`PRICE_MISMATCH` + `AVAILABILITY_MISMATCH`)
        item_rec = _new_mapped_item("صنف س6.1 مصالحة السعر والتوفر")
        assert httpx.patch(
            f"{API_URL}/api/v1/catalog/items/{item_rec}/pricing",
            json={"base_price": "3100.250", "currency": "YER"},
            headers=hdr,
        ).status_code == 200
        for _ in range(20):
            if await run_outbound_once(wq_sf, worker_id="s61-rec-drain") is None:
                break

        # First confirm clean match (0 drifts on item_rec for BOTH partners)
        rec_clean = httpx.post(f"{API_URL}/api/v1/catalog/sync/reconcile", json={}, headers=hdr, timeout=15.0).json()
        for run in rec_clean:
            bad = [d for d in run["drifts"] if d["entity_id"] == item_rec]
            assert not bad, f"Expected zero drift before tampering: {bad}"

        # Now tamper Partner A DB directly WITHOUT changing sync_version!
        await pa.execute(
            """
            UPDATE partner_catalog_items
            SET base_price_minor = 999000, is_available = false
            WHERE tenant_id = $1 AND canonical_menu_item_id = $2
            """,
            alpha_id, item_rec,
        )
        rec_tampered = httpx.post(f"{API_URL}/api/v1/catalog/sync/reconcile", json={}, headers=hdr, timeout=15.0).json()
        run_a = next(r for r in rec_tampered if r["integration_id"] == int_a)
        run_b = next(r for r in rec_tampered if r["integration_id"] == int_b)
        issues_a = sorted(d["issue"] for d in run_a["drifts"] if d["entity_id"] == item_rec)
        issues_b = [d["issue"] for d in run_b["drifts"] if d["entity_id"] == item_rec]
        assert issues_a == ["AVAILABILITY_MISMATCH", "PRICE_MISMATCH"], issues_a
        assert issues_b == [], issues_b

        # Verify Partner A DB still has item_sup synced v4 override=1350000 and Partner B has base=1200000 unavailable
        pa_sup = await pa.fetchrow(
            "SELECT channel_price_minor, sync_version FROM partner_catalog_items WHERE tenant_id = $1 AND canonical_menu_item_id = $2",
            alpha_id, item_sup,
        )
        pb_sup = await pb.fetchrow(
            "SELECT base_price_minor, is_available, sync_version FROM partner_catalog_items WHERE tenant_id = $1 AND canonical_menu_item_id = $2",
            alpha_id, item_sup,
        )
        assert int(pa_sup["channel_price_minor"]) == 1_350_000 and int(pa_sup["sync_version"]) == 4, dict(pa_sup)
        assert int(pb_sup["base_price_minor"]) == 1_200_000 and pb_sup["is_available"] is False and int(pb_sup["sync_version"]) == 3, dict(pb_sup)

        return {
            "status": "S6_1_LIVE_ORDERING_AND_RECONCILE_PASS",
            "cross_entity_type_superseded": by_ver,
            "in_flight_serialization_enforced": True,
            "expired_lease_superseded_and_v3_synced": True,
            "late_v2_200_fenced_and_state_preserved": True,
            "direct_ghost_stale_ack_fenced": True,
            "dashboard_api_shows_synced_v3": True,
            "stale_manual_retry_rejected_409": True,
            "equal_version_reconcile_issues_partner_a": issues_a,
            "equal_version_reconcile_issues_partner_b": issues_b,
            "partner_a_and_b_persisted_correctly": True,
        }
    finally:
        await adm.close()
        await pa.close()
        await pb.close()
        await wq_engine.dispose()


def main() -> None:
    o_data = json.loads(Path(os.environ["ORDURA_VERIFY_CREDS_FILE"]).read_text(encoding="utf-8"))
    p_data = json.loads(Path(os.environ["ORDURA_PARTNER_CREDS_FILE"]).read_text(encoding="utf-8"))
    creds, fx = o_data["creds"], o_data["fixtures"]
    p_info = p_data["info"]
    sync_token = f"s61tok_{secrets.token_hex(16)}"

    admin_url = _dsn("postgresql", "postgres", creds["postgres"])
    app_url = _dsn("postgresql+asyncpg", "ordura_app", creds["ordura_app"])
    wq_url = _dsn("postgresql+asyncpg", "ordura_worker_queue", creds["ordura_worker_queue"])
    wp_url = _dsn("postgresql+asyncpg", "ordura_worker_parse", creds["ordura_worker_parse"])
    wa_url = _dsn("postgresql+asyncpg", "ordura_worker_apply", creds["ordura_worker_apply"])

    bff_env = os.environ.copy()
    bff_env.update(
        {
            "PARTNER_BFF_MODE": "demo",
            "PARTNER_AUTO_MIGRATE": "true",
            "PARTNER_REQUIRE_PERSISTENT_DB": "true",
            "PARTNER_BFF_HOST": "127.0.0.1",
            "PARTNER_BFF_PORT": str(BFF_PORT),
            "PARTNER_A_DATABASE_URL": p_info["partner_a_db_url"],
            "PARTNER_B_DATABASE_URL": p_info["partner_b_db_url"],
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
            "PYTHONPATH": str(REPO_ROOT),
        }
    )

    bff_proc: subprocess.Popen[Any] | None = None
    api_proc: subprocess.Popen[Any] | None = None
    try:
        bff_proc = subprocess.Popen(
            ["node", "bff/server.ts"],
            cwd=str(PARTNERS_ROOT),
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

        adm_tok = _login("alpha_admin@ordura.example", creds["synthetic_seed_password"])
        result = asyncio.run(
            _run_s6_1_async(
                admin_url=admin_url,
                wq_url=wq_url,
                pa_db_url=p_info["partner_a_db_url"],
                pb_db_url=p_info["partner_b_db_url"],
                alpha_id=fx["tenant_alpha_id"],
                int_a=fx["int_alpha_a_id"],
                int_b=fx["int_alpha_b_id"],
                adm_tok=adm_tok,
                sync_token=sync_token,
            )
        )

        # Restart persistent Partner BFF and re-verify reconciliation still holds!
        _terminate_tree(bff_proc)
        time.sleep(0.5)
        bff_proc = subprocess.Popen(
            ["node", "bff/server.ts"],
            cwd=str(PARTNERS_ROOT),
            env=bff_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_http(f"{BFF_URL}/api/sim/health")
        rec_after = httpx.post(
            f"{API_URL}/api/v1/catalog/sync/reconcile",
            json={},
            headers={"Authorization": f"Bearer {adm_tok}"},
            timeout=15.0,
        ).json()
        result["reconcile_runs_after_partner_restart"] = len(rec_after)
        print(json.dumps(result, indent=2, ensure_ascii=False))
    finally:
        _terminate_tree(bff_proc)
        _terminate_tree(api_proc)


if __name__ == "__main__":
    main()
