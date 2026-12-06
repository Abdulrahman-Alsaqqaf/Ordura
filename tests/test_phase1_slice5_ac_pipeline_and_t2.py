"""
ORDURA Phase 1 (Slice 5) Post-Migration 003 Pipeline, T2, Releaser, Triggers & IDM-5 Suite.

Proves live against the REAL `Migration 002 + 003` (`8b9c0d1e2f03`) schema on the isolated
PostgreSQL 18.4 instance (`127.0.0.1:15432`, `ordura_test` protected by `tests.db_guard`):
- `AC-DB-05`: `ordura_definer_order_core` `FORCE RLS` & `rolbypassrls = false` (proven
  independently of the PL/pgSQL `IF` check), cross-tenant isolation, `IDM-1`, `IDM-2`, `IDM-3`,
  `SKIPPED_STATES`, and `status_conflict`.
- `AC-DB-06`: `ordura_definer_releaser` dynamic 4-column `SELECT` scan across all 29 columns
  of `public.orders`, `EXECUTE` restricted to `ordura_worker_queue`, `fn_filter_existing_order_keys`,
  `WAITING_FOR_ORDER -> QUEUED` (`WR-2` / `IDM-8` single-release limit), and Sweeper `WAITING_TIMEOUT`.
- `AC-DB-07`: **Explicit Proof Boundary (Plan v1.2):** Proves the **database contracts, SQL
  transaction semantics, locks (`L1 -> L2 -> L3 -> L4`), RLS, `AU-5` gate, `CAS = 0` rollback,
  and two-connection concurrency directly via live database tests** as `ordura_worker_apply`;
  does **NOT** claim to prove the full operational `Worker` runtime daemon (out of scope for Phase 1).
- `AC-DB-08`: Column-level isolation (`raw_payload`, `canonical_event`, `terminal_at`),
  `ck_jobs_last_outcome_values` rejecting `'LEASE_EXPIRED'`, role-bound `trg_jobs_state_transition_guard`,
  `LK-2`/`LK-4`/`LK-7`/`LF-3`, `trg_job_attempts_write_once_guard`, `IN-2` `raw_payload` purge,
  immutable column triggers (`IDM-7` `orders`, `integrations`, `users.tenant_id`),
  `trg_osh_actor_tenant_guard`, and `UPDATE`/`DELETE`/`TRUNCATE` blocked across all 4 append-only tables.
- `AC-DB-09`: **Explicit Proof Boundary (Plan v1.2):** Proves the **database contracts, `T1`/`T1r`
  RLS policies, and `IDM-5` uniqueness/concurrency behavior directly via live database tests** as
  `ordura_app`; does **NOT** claim to prove the full operational `Intake API` HTTP application flow
  (out of scope for Phase 1).

Strictly respects all immutability triggers (`Decision 1-B`): NEVER uses
`session_replication_role = 'replica'` and NEVER disables triggers.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import uuid

import asyncpg
import pytest

from tests.db_guard import (
    assert_destructive_ops_allowed,
    assert_safe_live_db,
    assert_safe_test_db_url,
    get_expected_isolated_port,
)


def _require_role_dsn(env_var: str, role_name: str) -> str:
    raw = os.environ.get(env_var, "").strip()
    if not raw:
        pytest.skip(f"{env_var} not set; skipping live Slice 5 DB test.")
    dsn = raw.replace("postgresql+asyncpg://", "postgresql://", 1)
    assert_safe_test_db_url(
        dsn,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users={role_name},
    )
    return dsn


async def _connect_role(env_var: str, role_name: str) -> asyncpg.Connection:
    dsn = _require_role_dsn(env_var, role_name)
    conn = await asyncpg.connect(dsn, timeout=10)
    await assert_safe_live_db(
        conn,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users={role_name},
        allowed_current_users={role_name},
    )
    return conn


def _hex64(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


async def _seed_pipeline_fixture(
    app_conn: asyncpg.Connection,
    *,
    integration_active: bool = True,
) -> dict:
    """Seeds tenant, branch, partner, source_config + mapping v1, integration, and BPM under platform admin."""
    await assert_destructive_ops_allowed(
        app_conn,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users={"ordura_app"},
        allowed_current_users={"ordura_app"},
        operation="slice5_pipeline_seed",
    )
    tag = uuid.uuid4().hex[:8]
    store_id = f"s5-store-{tag}"
    async with app_conn.transaction():
        await app_conn.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
        tenant_id = await app_conn.fetchval(
            "INSERT INTO public.tenants (name, slug) VALUES ($1, $2) RETURNING id",
            f"S5Pipe Tenant {tag}",
            f"s5pipe-tenant-{tag}",
        )
        branch_id = await app_conn.fetchval(
            "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'Main', $2, 'Riyadh') RETURNING id",
            tenant_id,
            f"P-{tag[:4]}",
        )
        partner_id = await app_conn.fetchval(
            "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, 'mock_partner_a') RETURNING id",
            f"S5Pipe Partner {tag}",
            f"s5pipe_p_{tag}",
        )
        await app_conn.execute(
            """
            INSERT INTO public.source_status_mapping_versions (source_id, mapping_version, notes)
            VALUES ($1, 1, 'v1 initial')
            """,
            partner_id,
        )
        await app_conn.execute(
            """
            INSERT INTO public.source_status_mapping_entries (source_id, mapping_version, source_status_raw, canonical_status)
            VALUES
                ($1, 1, 'placed', 'NEW'),
                ($1, 1, 'cooking', 'PREPARING'),
                ($1, 1, 'ready_pickup', 'READY')
            """,
            partner_id,
        )
        await app_conn.execute(
            """
            INSERT INTO public.source_configs (source_id, active_mapping_version, freshness_mode)
            VALUES ($1, 1, 'UPDATED_AT')
            """,
            partner_id,
        )
        integration_id = await app_conn.fetchval(
            "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, $3) RETURNING id",
            tenant_id,
            partner_id,
            integration_active,
        )
        bpm_id = await app_conn.fetchval(
            """
            INSERT INTO public.branch_partner_mappings (tenant_id, branch_id, integration_id, external_store_id, is_active)
            VALUES ($1, $2, $3, $4, true)
            RETURNING id
            """,
            tenant_id,
            branch_id,
            integration_id,
            store_id,
        )
    return {
        "tag": tag,
        "tenant_id": tenant_id,
        "branch_id": branch_id,
        "partner_id": partner_id,
        "integration_id": integration_id,
        "bpm_id": bpm_id,
        "store_id": store_id,
    }


async def _seed_raw_and_apply_jobs(
    app_conn: asyncpg.Connection,
    parse_conn: asyncpg.Connection,
    seed: dict,
    *,
    external_order_id: str,
    ordinals: list[int],
    payload_bytes: bytes = b'{"event":"order"}',
) -> tuple[uuid.UUID, list[uuid.UUID], str]:
    """Creates 1 raw_event (`T1`) via `ordura_app` and N `APPLY_EVENT` jobs via `ordura_worker_parse`."""
    tid = seed["tenant_id"]
    pid = seed["partner_id"]
    iid = seed["integration_id"]
    ordering_key = f"{tid}:{iid}:{external_order_id}"
    sig = _hex64(f"raw-{seed['tag']}-{external_order_id}-{uuid.uuid4().hex}")

    async with app_conn.transaction():
        await app_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
        raw_id = await app_conn.fetchval(
            """
            INSERT INTO public.raw_events (
                tenant_id, source_id, integration_id, raw_payload, payload_sha256,
                payload_size_bytes, filtered_headers, signature_fingerprint, derived_state
            ) VALUES ($1, $2, $3, $4, $5, $6, '{}'::jsonb, $7, 'RECEIVED')
            RETURNING id
            """,
            tid,
            pid,
            iid,
            payload_bytes,
            hashlib.sha256(payload_bytes).hexdigest(),
            len(payload_bytes),
            sig,
        )

    job_ids: list[uuid.UUID] = []
    async with parse_conn.transaction():
        await parse_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
        for ord_no in ordinals:
            ce = json.dumps({"kind": "ORDER_UPSERT" if ord_no == 0 else "STATUS_CHANGE", "external_order_id": external_order_id})
            jid = await parse_conn.fetchval(
                """
                INSERT INTO public.processing_jobs (
                    tenant_id, source_id, integration_id, raw_event_id,
                    job_type, event_ordinal, state, ordering_key, external_order_id, canonical_event
                ) VALUES ($1, $2, $3, $4, 'APPLY_EVENT', $5, 'QUEUED', $6, $7, $8::jsonb)
                RETURNING id
                """,
                tid,
                pid,
                iid,
                raw_id,
                ord_no,
                ordering_key,
                external_order_id,
                ce,
            )
            job_ids.append(jid)
    return raw_id, job_ids, ordering_key


async def _claim_job_with_attempt(
    queue_conn: asyncpg.Connection,
    job_id: uuid.UUID,
    tenant_id: uuid.UUID,
    *,
    worker_id: str = "worker-s5",
    lease_seconds: int = 60,
) -> tuple[uuid.UUID, int, uuid.UUID]:
    """Executes `TC` (QUEUED -> RUNNING + INSERT job_attempt_history) as `ordura_worker_queue`."""
    token = uuid.uuid4()
    async with queue_conn.transaction():
        attempt_no = await queue_conn.fetchval(
            """
            UPDATE public.processing_jobs
            SET state = 'RUNNING',
                attempt_no = attempt_no + 1,
                attempt_token = $2,
                locked_by = $3,
                lease_expires_at = pg_catalog.clock_timestamp() + ($4::text || ' seconds')::interval
            WHERE id = $1
            RETURNING attempt_no
            """,
            job_id,
            token,
            worker_id,
            str(lease_seconds),
        )
        assert attempt_no is not None, f"Failed to claim job {job_id}"
        attempt_id = await queue_conn.fetchval(
            """
            INSERT INTO public.job_attempt_history (tenant_id, job_id, attempt_no, attempt_token, worker_id)
            VALUES ($1, $2, $3, $4, $5)
            RETURNING id
            """,
            tenant_id,
            job_id,
            attempt_no,
            token,
            worker_id,
        )
    return token, int(attempt_no), attempt_id


# =============================================================================
# AC-DB-05: ordura_definer_order_core FORCE RLS (Independent of IF) & IDM-1/2/3
# =============================================================================


@pytest.mark.asyncio
async def test_ac_db_05_definer_force_rls_independent_of_if_and_idm_1_2_3():
    """
    AC-DB-05:
    1. Catalog proof: `orders`, `order_items`, `order_status_history` have `ENABLE + FORCE RLS`
       and `ordura_definer_order_core` has `rolsuper = false, rolbypassrls = false`.
    2. Independent behavioral `FORCE RLS` proof (bypassing the PL/pgSQL `IF` check by running
       directly under `SET LOCAL ROLE ordura_definer_order_core` in a rolled-back transaction):
       - Missing tenant context -> 0 rows visible.
       - Tenant B context -> Tenant A's order invisible & cross-tenant INSERT rejected by RLS.
    3. Definer function tenant mismatch check + `IDM-1` (`fn_t2_insert_new_order` idempotency),
       `IDM-3` (`uq_order_items_order_line`), `IDM-2` (`fn_t2_record_status_event` dedup),
       `SKIPPED_STATES` (`has_quality_warning = true`), and `status_conflict = true`.
    """
    mig_conn = await _connect_role("ALEMBIC_DATABASE_URL", "ordura_migrator")
    app_conn = await _connect_role("APP_DATABASE_URL", "ordura_app")
    apply_conn = await _connect_role("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    try:
        # 1. Catalog verification
        role_info = await mig_conn.fetchrow(
            "SELECT rolsuper, rolbypassrls, rolcanlogin FROM pg_catalog.pg_roles WHERE rolname = 'ordura_definer_order_core'"
        )
        assert role_info["rolsuper"] is False
        assert role_info["rolbypassrls"] is False
        assert role_info["rolcanlogin"] is False

        rls_rows = await mig_conn.fetch(
            """
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relname IN ('orders', 'order_items', 'order_status_history')
            """
        )
        assert len(rls_rows) == 3
        for r in rls_rows:
            assert r["relrowsecurity"] is True and r["relforcerowsecurity"] is True

        # Seed Tenant A and Tenant B
        seed_a = await _seed_pipeline_fixture(app_conn)
        seed_b = await _seed_pipeline_fixture(app_conn)
        now_utc = datetime.now(timezone.utc)
        items_ok = json.dumps(
            [
                {"line_no": 1, "item_name": "Kabsa", "unit_price": "40.000", "quantity": 1, "line_total": "40.000"},
                {"line_no": 2, "item_name": "Pepsi", "unit_price": "5.000", "quantity": 2, "line_total": "10.000"},
            ]
        )
        ext_a = f"ORD-AC05-A-{seed_a['tag']}"
        ext_b = f"ORD-AC05-B-{seed_b['tag']}"

        # 3a. Mismatched tenant context rejected by definer function
        tx_bad = apply_conn.transaction()
        await tx_bad.start()
        try:
            await apply_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(seed_b["tenant_id"]),
            )
            with pytest.raises(asyncpg.RaiseError, match="Unauthorized tenant context"):
                await apply_conn.fetch(
                    "SELECT * FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                    seed_a["tenant_id"],
                    seed_a["partner_id"],
                    seed_a["integration_id"],
                    ext_a,
                )
        finally:
            await tx_bad.rollback()

        # 3b. Insert Tenant A order & Tenant B order via fn_t2_insert_new_order
        async with apply_conn.transaction():
            await apply_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(seed_a["tenant_id"]),
            )
            res_a1 = await apply_conn.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'placed', $6, $6, 'SAR', 50.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, NULL, NULL
                )
                """,
                seed_a["tenant_id"],
                seed_a["branch_id"],
                seed_a["partner_id"],
                seed_a["integration_id"],
                ext_a,
                now_utc,
                _hex64(f"hash-a-{seed_a['tag']}"),
                items_ok,
                f"ev-a-new-{seed_a['tag']}",
            )
            assert res_a1["inserted"] is True
            order_a_id = res_a1["order_id"]

            # IDM-1 replay: exact same canonical key returns inserted=False & same order_id!
            res_a_dup = await apply_conn.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'placed', $6, $6, 'SAR', 50.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, NULL, NULL
                )
                """,
                seed_a["tenant_id"],
                seed_a["branch_id"],
                seed_a["partner_id"],
                seed_a["integration_id"],
                ext_a,
                now_utc,
                _hex64(f"hash-a-{seed_a['tag']}"),
                items_ok,
                f"ev-a-dup-{seed_a['tag']}",
            )
            assert res_a_dup["inserted"] is False
            assert res_a_dup["order_id"] == order_a_id

        async with apply_conn.transaction():
            await apply_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(seed_b["tenant_id"]),
            )
            res_b1 = await apply_conn.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'placed', $6, $6, 'SAR', 50.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, NULL, NULL
                )
                """,
                seed_b["tenant_id"],
                seed_b["branch_id"],
                seed_b["partner_id"],
                seed_b["integration_id"],
                ext_b,
                now_utc,
                _hex64(f"hash-b-{seed_b['tag']}"),
                items_ok,
                f"ev-b-new-{seed_b['tag']}",
            )
            assert res_b1["inserted"] is True
            order_b_id = res_b1["order_id"]

        # 2. Independent behavioral FORCE RLS proof on `ordura_definer_order_core` (NO IF guard in path!)
        tx_rls = mig_conn.transaction()
        await tx_rls.start()
        try:
            await mig_conn.execute("SET LOCAL ROLE ordura_definer_order_core")

            # 2a. Missing tenant context -> 0 rows
            assert (
                await mig_conn.fetchval(
                    "SELECT COUNT(*) FROM public.orders WHERE id = ANY($1::uuid[])",
                    [order_a_id, order_b_id],
                )
                == 0
            )

            # 2b. Tenant B context -> ONLY order_b_id visible; order_a_id invisible
            await mig_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(seed_b["tenant_id"]),
            )
            vis = await mig_conn.fetch(
                "SELECT id FROM public.orders WHERE id = ANY($1::uuid[])",
                [order_a_id, order_b_id],
            )
            assert [r["id"] for r in vis] == [order_b_id]

            # 2c. Cross-tenant INSERT (tenant_id = Tenant A under Tenant B context) blocked by FORCE RLS!
            sp = mig_conn.transaction()
            await sp.start()
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security policy"):
                    await mig_conn.execute(
                        """
                        INSERT INTO public.orders (
                            tenant_id, branch_id, source_id, integration_id, external_order_id,
                            placed_at, status, status_event_time, status_received_at, status_origin,
                            currency, total_amount, content_hash
                        ) VALUES ($1, $2, $3, $4, $5, $6, 'NEW', $6, $6, 'SOURCE', 'SAR', 10.000, $7)
                        """,
                        seed_a["tenant_id"],
                        seed_a["branch_id"],
                        seed_a["partner_id"],
                        seed_a["integration_id"],
                        f"ORD-RLS-CROSS-{seed_a['tag']}",
                        now_utc,
                        _hex64("cross-rls"),
                    )
            finally:
                await sp.rollback()
        finally:
            await tx_rls.rollback()

        # 3c. IDM-3: duplicate (order_id, line_no) rejected by uq_order_items_order_line
        dup_items = json.dumps(
            [
                {"line_no": 1, "item_name": "Item 1", "unit_price": "10.000", "quantity": 1, "line_total": "10.000"},
                {"line_no": 1, "item_name": "Dup Line 1", "unit_price": "10.000", "quantity": 1, "line_total": "10.000"},
            ]
        )
        tx_idm3 = apply_conn.transaction()
        await tx_idm3.start()
        try:
            await apply_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(seed_a["tenant_id"]),
            )
            with pytest.raises(asyncpg.UniqueViolationError) as exc_idm3:
                await apply_conn.fetchrow(
                    """
                    SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                        $1, $2, $3, $4, $5, $6, 'NEW', 'placed', $6, $6, 'SAR', 20.000,
                        $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, NULL, NULL
                    )
                    """,
                    seed_a["tenant_id"],
                    seed_a["branch_id"],
                    seed_a["partner_id"],
                    seed_a["integration_id"],
                    f"ORD-IDM3-{seed_a['tag']}",
                    now_utc,
                    _hex64("idm3"),
                    dup_items,
                    f"ev-idm3-{seed_a['tag']}",
                )
            assert exc_idm3.value.constraint_name == "uq_order_items_order_line"
        finally:
            await tx_idm3.rollback()

        # 3d. IDM-2 + SKIPPED_STATES + status_conflict via fn_t2_record_status_event
        dedup_skip = f"ev-skip-{seed_a['tag']}"
        async with apply_conn.transaction():
            await apply_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(seed_a["tenant_id"]),
            )
            ok_skip = await apply_conn.fetchval(
                """
                SELECT public.fn_t2_record_status_event(
                    $1, $2, 'READY', 'NEW', 'ready_pickup', 1, $3, $3, 'EXTERNAL_EVENT_ID',
                    $4, $4, true, 'SKIPPED_STATES', NULL, NULL, NULL, false, NULL, NULL
                )
                """,
                seed_a["tenant_id"],
                order_a_id,
                dedup_skip,
                now_utc + timedelta(seconds=10),
            )
            assert ok_skip is True

            # IDM-2 replay with same dedup_key returns False (0 duplicate history rows)
            dup_skip = await apply_conn.fetchval(
                """
                SELECT public.fn_t2_record_status_event(
                    $1, $2, 'READY', 'NEW', 'ready_pickup', 1, $3, $3, 'EXTERNAL_EVENT_ID',
                    $4, $4, true, 'SKIPPED_STATES', NULL, NULL, NULL, false, NULL, NULL
                )
                """,
                seed_a["tenant_id"],
                order_a_id,
                dedup_skip,
                now_utc + timedelta(seconds=10),
            )
            assert dup_skip is False

            # Conflict event (`applied=false`, `p_status_conflict=true`) marks status_conflict without changing status
            ok_conf = await apply_conn.fetchval(
                """
                SELECT public.fn_t2_record_status_event(
                    $1, $2, 'CANCELLED', 'READY', 'cancelled', 1, $3, $3, 'EXTERNAL_EVENT_ID',
                    $4, $4, false, NULL, 'CROSS_ORIGIN_FINAL_CONFLICT', NULL, NULL, true, NULL, NULL
                )
                """,
                seed_a["tenant_id"],
                order_a_id,
                f"ev-conf-{seed_a['tag']}",
                now_utc + timedelta(seconds=20),
            )
            assert ok_conf is True

            env = await apply_conn.fetchrow(
                "SELECT status, has_quality_warning, status_conflict FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                seed_a["tenant_id"],
                seed_a["partner_id"],
                seed_a["integration_id"],
                ext_a,
            )
            assert env["status"] == "READY"
            assert env["has_quality_warning"] is True
            assert env["status_conflict"] is True

        # Verify exact item & history counts via ordura_app
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(seed_a["tenant_id"]),
            )
            assert await app_conn.fetchval("SELECT COUNT(*) FROM public.order_items WHERE order_id = $1", order_a_id) == 2
            assert (
                await app_conn.fetchval("SELECT COUNT(*) FROM public.order_status_history WHERE order_id = $1", order_a_id)
                == 3
            )
    finally:
        await mig_conn.close()
        await app_conn.close()
        await apply_conn.close()


# =============================================================================
# AC-DB-06: Releaser 4-Key Column Scan, Execute Restriction & WAITING Lifecycle
# =============================================================================


@pytest.mark.asyncio
async def test_ac_db_06_releaser_4_key_dynamic_column_scan_and_waiting_lifecycle():
    """
    AC-DB-06:
    1. Dynamic scan across ALL 29 columns of `public.orders`: `ordura_definer_releaser`
       has `SELECT` on EXACTLY 4 columns (`tenant_id, source_id, integration_id, external_order_id`).
    2. `EXECUTE` on `public.fn_filter_existing_order_keys(jsonb)` restricted strictly to
       `ordura_worker_queue` (denied for `ordura_app`, `ordura_worker_parse`, `ordura_worker_apply`).
    3. Live `fn_filter_existing_order_keys` returns ONLY existing order keys.
    4. Full `WAITING_FOR_ORDER -> QUEUED` lifecycle (`release_count 0 -> 1`, `released_at IS NOT NULL`),
       2nd release blocked (`WR-2`/`IDM-8`), and Sweeper `WAITING_FOR_ORDER -> NEEDS_REVIEW (WAITING_TIMEOUT)`
       enforcing `expires_at < clock_timestamp()`.
    """
    mig_conn = await _connect_role("ALEMBIC_DATABASE_URL", "ordura_migrator")
    app_conn = await _connect_role("APP_DATABASE_URL", "ordura_app")
    queue_conn = await _connect_role("WORKER_QUEUE_DATABASE_URL", "ordura_worker_queue")
    parse_conn = await _connect_role("WORKER_PARSE_DATABASE_URL", "ordura_worker_parse")
    apply_conn = await _connect_role("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    try:
        # 1. Dynamic scan across ALL 29 columns of public.orders
        col_privs = await mig_conn.fetch(
            """
            SELECT a.attname,
                   pg_catalog.has_column_privilege(
                       'ordura_definer_releaser', 'public.orders', a.attname, 'SELECT'
                   ) AS can_select
            FROM pg_catalog.pg_attribute a
            JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relname = 'orders'
              AND a.attnum > 0
              AND NOT a.attisdropped
            ORDER BY a.attnum
            """
        )
        assert len(col_privs) == 29
        readable = {r["attname"] for r in col_privs if r["can_select"]}
        assert readable == {"tenant_id", "source_id", "integration_id", "external_order_id"}, (
            f"Releaser column leak detected: {readable}"
        )

        # 2. EXECUTE denied for ordura_app, ordura_worker_parse, ordura_worker_apply
        for bad_conn in (app_conn, parse_conn, apply_conn):
            tx = bad_conn.transaction()
            await tx.start()
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await bad_conn.fetch("SELECT * FROM public.fn_filter_existing_order_keys('[]'::jsonb)")
            finally:
                await tx.rollback()

        # 3. Live fn_filter_existing_order_keys + WAITING_FOR_ORDER lifecycle
        seed = await _seed_pipeline_fixture(app_conn)
        tid, bid, pid, iid = seed["tenant_id"], seed["branch_id"], seed["partner_id"], seed["integration_id"]
        ext_existing = f"ORD-REL-EXIST-{seed['tag']}"
        ext_missing = f"ORD-REL-MISS-{seed['tag']}"

        _, [job_rel_id, job_sweep_id], _ = await _seed_raw_and_apply_jobs(
            app_conn, parse_conn, seed, external_order_id=ext_existing, ordinals=[0, 1]
        )

        # Put job_rel_id into WAITING_FOR_ORDER (expires in 24h) as ordura_worker_apply
        tok1, _, att1 = await _claim_job_with_attempt(queue_conn, job_rel_id, tid)
        async with apply_conn.transaction():
            await apply_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            await apply_conn.execute("SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(tok1))
            await apply_conn.execute(
                """
                UPDATE public.processing_jobs
                SET state = 'WAITING_FOR_ORDER',
                    expires_at = pg_catalog.clock_timestamp() + interval '24 hours',
                    attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                    last_outcome = 'ORDER_NOT_FOUND', reason_code = 'ORDER_NOT_FOUND'
                WHERE id = $1 AND attempt_token = $2
                """,
                job_rel_id,
                tok1,
            )
            await apply_conn.execute(
                """
                UPDATE public.job_attempt_history
                SET finished_at = pg_catalog.clock_timestamp(), outcome = 'WAITING'
                WHERE id = $1
                """,
                att1,
            )

        # Before order arrives: fn_filter_existing_order_keys returns 0 rows
        keys_json = json.dumps(
            [
                {"tenant_id": str(tid), "source_id": str(pid), "integration_id": str(iid), "external_order_id": ext_existing},
                {"tenant_id": str(tid), "source_id": str(pid), "integration_id": str(iid), "external_order_id": ext_missing},
            ]
        )
        assert len(await queue_conn.fetch("SELECT * FROM public.fn_filter_existing_order_keys($1::jsonb)", keys_json)) == 0

        # Order arrives via fn_t2_insert_new_order
        now_utc = datetime.now(timezone.utc)
        async with apply_conn.transaction():
            await apply_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            await apply_conn.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'placed', $6, $6, 'SAR', 15.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, NULL, NULL
                )
                """,
                tid,
                bid,
                pid,
                iid,
                ext_existing,
                now_utc,
                _hex64(f"rel-{seed['tag']}"),
                json.dumps([{"line_no": 1, "item_name": "Tea", "unit_price": "15.000", "quantity": 1, "line_total": "15.000"}]),
                f"ev-rel-{seed['tag']}",
            )

        # Now fn_filter_existing_order_keys returns ONLY ext_existing!
        matched = await queue_conn.fetch("SELECT external_order_id FROM public.fn_filter_existing_order_keys($1::jsonb)", keys_json)
        assert [r["external_order_id"] for r in matched] == [ext_existing]

        # Releaser transitions WAITING_FOR_ORDER -> QUEUED (release_count 0 -> 1, released_at NOT NULL)
        async with queue_conn.transaction():
            rel_row = await queue_conn.fetchrow(
                """
                UPDATE public.processing_jobs
                SET state = 'QUEUED',
                    release_count = 1,
                    released_at = pg_catalog.clock_timestamp(),
                    expires_at = NULL,
                    run_at = pg_catalog.clock_timestamp()
                WHERE id = $1 AND state = 'WAITING_FOR_ORDER' AND release_count = 0
                RETURNING state, release_count, released_at
                """,
                job_rel_id,
            )
            assert rel_row["state"] == "QUEUED"
            assert rel_row["release_count"] == 1
            assert rel_row["released_at"] is not None

        # Re-claim & put back into WAITING_FOR_ORDER -> prove 2nd release is BLOCKED (WR-2/IDM-8)!
        tok2, _, att2 = await _claim_job_with_attempt(queue_conn, job_rel_id, tid)
        async with apply_conn.transaction():
            await apply_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            await apply_conn.execute("SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(tok2))
            await apply_conn.execute(
                """
                UPDATE public.processing_jobs
                SET state = 'WAITING_FOR_ORDER',
                    expires_at = pg_catalog.clock_timestamp() + interval '24 hours',
                    attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL
                WHERE id = $1 AND attempt_token = $2
                """,
                job_rel_id,
                tok2,
            )
            await apply_conn.execute(
                "UPDATE public.job_attempt_history SET finished_at = pg_catalog.clock_timestamp(), outcome = 'WAITING' WHERE id = $1",
                att2,
            )

        # Attempting 2nd release by ordura_worker_queue: RLS blocks (0 rows because release_count = 1 and not expired!)
        async with queue_conn.transaction():
            res_second = await queue_conn.execute(
                """
                UPDATE public.processing_jobs
                SET state = 'QUEUED', release_count = 1, released_at = pg_catalog.clock_timestamp(), expires_at = NULL
                WHERE id = $1
                """,
                job_rel_id,
            )
            assert res_second == "UPDATE 0"

        # Sweeper: job_sweep_id put into WAITING_FOR_ORDER with short expires_at (100ms)
        tok_s, _, att_s = await _claim_job_with_attempt(queue_conn, job_sweep_id, tid)
        async with apply_conn.transaction():
            await apply_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            await apply_conn.execute("SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(tok_s))
            await apply_conn.execute(
                """
                UPDATE public.processing_jobs
                SET state = 'WAITING_FOR_ORDER',
                    expires_at = pg_catalog.clock_timestamp() + interval '100 milliseconds',
                    attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL
                WHERE id = $1 AND attempt_token = $2
                """,
                job_sweep_id,
                tok_s,
            )
            await apply_conn.execute(
                "UPDATE public.job_attempt_history SET finished_at = pg_catalog.clock_timestamp(), outcome = 'WAITING' WHERE id = $1",
                att_s,
            )

        # Sweeper BEFORE expires_at MUST fail (trigger guard)
        tx_early = queue_conn.transaction()
        await tx_early.start()
        try:
            with pytest.raises(asyncpg.RaiseError, match="Sweeper cannot expire WAITING_FOR_ORDER job before expires_at"):
                await queue_conn.execute(
                    """
                    UPDATE public.processing_jobs
                    SET state = 'NEEDS_REVIEW', expires_at = NULL,
                        last_outcome = 'NEEDS_REVIEW', reason_code = 'WAITING_TIMEOUT'
                    WHERE id = $1
                    """,
                    job_sweep_id,
                )
        finally:
            await tx_early.rollback()

        # Wait past expires_at -> Sweeper succeeds!
        await queue_conn.execute("SELECT pg_catalog.pg_sleep(0.16)")
        async with queue_conn.transaction():
            swept = await queue_conn.fetchrow(
                """
                UPDATE public.processing_jobs
                SET state = 'NEEDS_REVIEW', expires_at = NULL,
                    last_outcome = 'NEEDS_REVIEW', reason_code = 'WAITING_TIMEOUT'
                WHERE id = $1 AND state = 'WAITING_FOR_ORDER' AND expires_at < pg_catalog.clock_timestamp()
                RETURNING state, last_outcome, reason_code
                """,
                job_sweep_id,
            )
            assert swept["state"] == "NEEDS_REVIEW"
            assert swept["last_outcome"] == "NEEDS_REVIEW"
            assert swept["reason_code"] == "WAITING_TIMEOUT"
    finally:
        await mig_conn.close()
        await app_conn.close()
        await queue_conn.close()
        await parse_conn.close()
        await apply_conn.close()


# =============================================================================
# AC-DB-07: T2 Database Transaction Contracts, AU-5 Halt, CAS=0 Rollback & L1/L4 Concurrency
# =============================================================================


@pytest.mark.asyncio
async def test_ac_db_07_t2_db_transaction_contract_au5_halt_cas_rollback_and_l1_l4_concurrency():
    """
    AC-DB-07 (Database Contract & Live Concurrency Verification — Plan v1.2):
    Explicitly proves the database contracts, transaction sequencing, RLS, lock order
    (`L1 -> L2 -> L3 -> L4`), and two-connection concurrency directly via live database tests
    as `ordura_worker_apply`; does NOT claim full operational `Worker` runtime execution.

    1. Full `T2` SQL sequence: `SET LOCAL -> AU-5 -> Branch Resolver -> Status Mapper (MP-3)
       -> L1 -> L2 -> L3 CAS + job_attempt_history -> L4 raw_events FOR UPDATE + derive -> COMMIT`.
    2. `AU-5` early halt on inactive integration BEFORE `Order Core` (`0` Order Core writes).
    3. `CAS = 0` atomic `ROLLBACK` completely erasing `Order Core` writes (`LK-2`, `TX-1`).
    4. Real 2-connection concurrency sharing identical `ordering_key` (`L1`) and identical
       `raw_event_id` (`L4`) with genuine lock overlap -> ZERO deadlocks (`TX-3`).
    """
    app_conn = await _connect_role("APP_DATABASE_URL", "ordura_app")
    queue_conn = await _connect_role("WORKER_QUEUE_DATABASE_URL", "ordura_worker_queue")
    parse_conn = await _connect_role("WORKER_PARSE_DATABASE_URL", "ordura_worker_parse")
    apply_conn1 = await _connect_role("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    apply_conn2 = await _connect_role("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    try:
        # 1. Full T2 SQL sequence on active integration
        seed = await _seed_pipeline_fixture(app_conn, integration_active=True)
        tid, bid, pid, iid = seed["tenant_id"], seed["branch_id"], seed["partner_id"], seed["integration_id"]
        ext_ok = f"ORD-T2-OK-{seed['tag']}"
        raw_id, [job_id], ord_key = await _seed_raw_and_apply_jobs(
            app_conn, parse_conn, seed, external_order_id=ext_ok, ordinals=[0]
        )
        tok, _, att_id = await _claim_job_with_attempt(queue_conn, job_id, tid)
        now_utc = datetime.now(timezone.utc)

        async with apply_conn1.transaction():
            # Step 1: SET LOCAL tenant & active_attempt_token
            await apply_conn1.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            await apply_conn1.execute("SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(tok))

            # Step 2: AU-5 Integration ownership & active check under RLS
            integ = await apply_conn1.fetchrow(
                "SELECT id, tenant_id, source_id, is_active FROM public.integrations WHERE id = $1", iid
            )
            assert integ is not None and integ["tenant_id"] == tid and integ["source_id"] == pid and integ["is_active"] is True

            # Step 4: Branch Resolver under RLS (`bpm_worker_apply_select_rls` + `branches_worker_apply_select_rls`)
            resolved_branch = await apply_conn1.fetchval(
                """
                SELECT b.id
                FROM public.branch_partner_mappings bpm
                JOIN public.branches b ON b.tenant_id = bpm.tenant_id AND b.id = bpm.branch_id
                WHERE bpm.integration_id = $1 AND bpm.external_store_id = $2 AND bpm.is_active = true
                """,
                iid,
                seed["store_id"],
            )
            assert resolved_branch == bid

            # Step 5: Status Mapper single-query MP-3
            mp = await apply_conn1.fetchrow(
                """
                SELECT sc.active_mapping_version, e.canonical_status
                FROM public.source_configs sc
                JOIN public.source_status_mapping_entries e
                  ON e.source_id = sc.source_id AND e.mapping_version = sc.active_mapping_version
                WHERE sc.source_id = $1 AND e.source_status_raw = 'placed'
                """,
                pid,
            )
            assert mp["active_mapping_version"] == 1 and mp["canonical_status"] == "NEW"

            # Step 6: L1 advisory xact lock on ordering_key
            await apply_conn1.execute("SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended($1, 0))", ord_key)

            # Step 7: L2 Order Core via SECURITY DEFINER
            env0 = await apply_conn1.fetch(
                "SELECT * FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                tid,
                pid,
                iid,
                ext_ok,
            )
            assert len(env0) == 0
            ins = await apply_conn1.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, $7, 'placed', $6, $6, 'SAR', 42.000,
                    $8, false, $9::jsonb, $10, 'EXTERNAL_EVENT_ID', $10, $11, $12, $13
                )
                """,
                tid,
                resolved_branch,
                pid,
                iid,
                ext_ok,
                now_utc,
                mp["canonical_status"],
                _hex64(f"t2-ok-{seed['tag']}"),
                json.dumps([{"line_no": 1, "item_name": "Wrap", "unit_price": "42.000", "quantity": 1, "line_total": "42.000"}]),
                f"ev-t2-ok-{seed['tag']}",
                mp["active_mapping_version"],
                raw_id,
                job_id,
            )
            assert ins["inserted"] is True
            created_order_id = ins["order_id"]

            # Step 8: L3 CAS UPDATE on processing_jobs + Write-Once close on job_attempt_history
            cas_id = await apply_conn1.fetchval(
                """
                UPDATE public.processing_jobs
                SET state = 'SUCCEEDED', attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                    mapping_version_used = $3, last_outcome = 'CREATED', order_id = $4,
                    terminal_at = pg_catalog.clock_timestamp()
                WHERE id = $1 AND attempt_token = $2 AND state = 'RUNNING'
                  AND lease_expires_at > pg_catalog.clock_timestamp()
                RETURNING id
                """,
                job_id,
                tok,
                mp["active_mapping_version"],
                created_order_id,
            )
            assert cas_id == job_id
            await apply_conn1.execute(
                """
                UPDATE public.job_attempt_history
                SET finished_at = pg_catalog.clock_timestamp(), outcome = 'SUCCEEDED', mapping_version_used = $2
                WHERE id = $1
                """,
                att_id,
                mp["active_mapping_version"],
            )

            # Step 9: L4 SELECT raw_events FOR UPDATE + derive
            locked_raw = await apply_conn1.fetchval(
                "SELECT id FROM public.raw_events WHERE id = $1 FOR UPDATE", raw_id
            )
            assert locked_raw == raw_id
            await apply_conn1.execute(
                """
                UPDATE public.raw_events
                SET derived_state = 'SETTLED', succeeded_jobs_count = succeeded_jobs_count + 1
                WHERE id = $1
                """,
                raw_id,
            )

        # Verify committed T2 state via ordura_app
        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            assert await app_conn.fetchval("SELECT derived_state FROM public.raw_events WHERE id = $1", raw_id) == "SETTLED"
            assert await app_conn.fetchval("SELECT succeeded_jobs_count FROM public.raw_events WHERE id = $1", raw_id) == 1
            assert await app_conn.fetchval("SELECT status FROM public.orders WHERE id = $1", created_order_id) == "NEW"

        # 2. AU-5 early halt on inactive integration BEFORE Order Core (0 Order Core writes!)
        seed_inact = await _seed_pipeline_fixture(app_conn, integration_active=False)
        ext_inact = f"ORD-T2-AU5-{seed_inact['tag']}"
        raw_inact, [job_inact], _ = await _seed_raw_and_apply_jobs(
            app_conn, parse_conn, seed_inact, external_order_id=ext_inact, ordinals=[0]
        )
        tok_in, _, att_in = await _claim_job_with_attempt(queue_conn, job_inact, seed_inact["tenant_id"])

        async with apply_conn1.transaction():
            await apply_conn1.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(seed_inact["tenant_id"]),
            )
            await apply_conn1.execute(
                "SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)",
                str(tok_in),
            )
            integ_in = await apply_conn1.fetchrow(
                "SELECT is_active FROM public.integrations WHERE id = $1", seed_inact["integration_id"]
            )
            assert integ_in["is_active"] is False  # AU-5 halt -> skip L2 Order Core!
            await apply_conn1.execute(
                """
                UPDATE public.processing_jobs
                SET state = 'REJECTED', attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                    last_outcome = 'REJECTED_CONFLICT', reason_code = 'INTEGRATION_INACTIVE',
                    terminal_at = pg_catalog.clock_timestamp()
                WHERE id = $1 AND attempt_token = $2 AND state = 'RUNNING'
                """,
                job_inact,
                tok_in,
            )
            await apply_conn1.execute(
                "UPDATE public.job_attempt_history SET finished_at = pg_catalog.clock_timestamp(), outcome = 'REJECTED', error_code = 'INTEGRATION_INACTIVE' WHERE id = $1",
                att_in,
            )
            await apply_conn1.fetchval("SELECT id FROM public.raw_events WHERE id = $1 FOR UPDATE", raw_inact)
            await apply_conn1.execute(
                """
                UPDATE public.raw_events
                SET derived_state = 'REJECTED', final_reason = 'INTEGRATION_INACTIVE',
                    rejected_jobs_count = rejected_jobs_count + 1
                WHERE id = $1
                """,
                raw_inact,
            )

        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(seed_inact["tenant_id"]),
            )
            assert await app_conn.fetchval("SELECT COUNT(*) FROM public.orders WHERE tenant_id = $1", seed_inact["tenant_id"]) == 0
            assert await app_conn.fetchval("SELECT derived_state FROM public.raw_events WHERE id = $1", raw_inact) == "REJECTED"

        # 3. CAS = 0 atomic ROLLBACK completely erasing Order Core writes (LK-2, TX-1)
        ext_cas0 = f"ORD-T2-CAS0-{seed['tag']}"
        raw_c0, [job_c0], ord_key_c0 = await _seed_raw_and_apply_jobs(
            app_conn, parse_conn, seed, external_order_id=ext_cas0, ordinals=[0]
        )
        tok_c0, _, _ = await _claim_job_with_attempt(queue_conn, job_c0, tid)
        stale_token = uuid.uuid4()

        tx_c0 = apply_conn1.transaction()
        await tx_c0.start()
        try:
            await apply_conn1.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            await apply_conn1.execute("SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(tok_c0))
            await apply_conn1.execute("SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended($1, 0))", ord_key_c0)
            ins_c0 = await apply_conn1.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'placed', $6, $6, 'SAR', 11.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, $10, $11
                )
                """,
                tid,
                bid,
                pid,
                iid,
                ext_cas0,
                now_utc,
                _hex64(f"cas0-{seed['tag']}"),
                json.dumps([{"line_no": 1, "item_name": "Coffee", "unit_price": "11.000", "quantity": 1, "line_total": "11.000"}]),
                f"ev-cas0-{seed['tag']}",
                raw_c0,
                job_c0,
            )
            assert ins_c0["inserted"] is True

            # Simulated CAS=0 (stale attempt_token!) -> MUST ROLLBACK entire transaction!
            cas_rows = await apply_conn1.fetchval(
                """
                UPDATE public.processing_jobs
                SET state = 'SUCCEEDED', attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                    last_outcome = 'CREATED', order_id = $3, terminal_at = pg_catalog.clock_timestamp()
                WHERE id = $1 AND attempt_token = $2 AND state = 'RUNNING'
                RETURNING id
                """,
                job_c0,
                stale_token,
                ins_c0["order_id"],
            )
            assert cas_rows is None
            await tx_c0.rollback()
        except Exception:
            await tx_c0.rollback()
            raise

        # Confirm ZERO Order Core trace persisted after CAS=0 rollback
        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.orders WHERE external_order_id = $1", ext_cas0
                )
                == 0
            )

        # 4. Real 2-connection concurrency on identical ordering_key (L1) & identical raw_event_id (L4)
        ext_conc = f"ORD-T2-CONC-{seed['tag']}"
        raw_conc, [job_c1, job_c2], ord_key_conc = await _seed_raw_and_apply_jobs(
            app_conn, parse_conn, seed, external_order_id=ext_conc, ordinals=[0, 1]
        )
        tok_c1, _, att_c1 = await _claim_job_with_attempt(queue_conn, job_c1, tid, worker_id="w-conc-1")
        tok_c2, _, att_c2 = await _claim_job_with_attempt(queue_conn, job_c2, tid, worker_id="w-conc-2")

        tx1_holding_l1 = asyncio.Event()
        tx2_started_l1 = asyncio.Event()
        timeline: list[str] = []

        async def _worker_tx1() -> uuid.UUID:
            async with apply_conn1.transaction():
                await apply_conn1.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
                await apply_conn1.execute("SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(tok_c1))
                await apply_conn1.execute("SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended($1, 0))", ord_key_conc)
                timeline.append("tx1_acquired_L1")
                tx1_holding_l1.set()
                await tx2_started_l1.wait()
                await asyncio.sleep(0.08)  # Ensure tx2 is genuinely blocked waiting on L1 in PostgreSQL!

                ins_r = await apply_conn1.fetchrow(
                    """
                    SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                        $1, $2, $3, $4, $5, $6, 'NEW', 'placed', $6, $6, 'SAR', 60.000,
                        $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, $10, $11
                    )
                    """,
                    tid,
                    bid,
                    pid,
                    iid,
                    ext_conc,
                    now_utc,
                    _hex64(f"conc-{seed['tag']}"),
                    json.dumps([{"line_no": 1, "item_name": "Combo", "unit_price": "60.000", "quantity": 1, "line_total": "60.000"}]),
                    f"ev-conc-1-{seed['tag']}",
                    raw_conc,
                    job_c1,
                )
                assert ins_r["inserted"] is True
                await apply_conn1.execute(
                    """
                    UPDATE public.processing_jobs
                    SET state = 'SUCCEEDED', attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                        mapping_version_used = 1, last_outcome = 'CREATED', order_id = $3,
                        terminal_at = pg_catalog.clock_timestamp()
                    WHERE id = $1 AND attempt_token = $2
                    """,
                    job_c1,
                    tok_c1,
                    ins_r["order_id"],
                )
                await apply_conn1.execute(
                    "UPDATE public.job_attempt_history SET finished_at = pg_catalog.clock_timestamp(), outcome = 'SUCCEEDED', mapping_version_used = 1 WHERE id = $1",
                    att_c1,
                )
                await apply_conn1.fetchval("SELECT id FROM public.raw_events WHERE id = $1 FOR UPDATE", raw_conc)
                await apply_conn1.execute(
                    "UPDATE public.raw_events SET derived_state = 'PARSED', succeeded_jobs_count = succeeded_jobs_count + 1 WHERE id = $1",
                    raw_conc,
                )
                timeline.append("tx1_committing")
                return ins_r["order_id"]

        async def _worker_tx2() -> None:
            await tx1_holding_l1.wait()
            async with apply_conn2.transaction():
                await apply_conn2.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
                await apply_conn2.execute("SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(tok_c2))
                tx2_started_l1.set()
                # Blocks cleanly on L1 until tx1 commits (TX-3: L1 -> L2 -> L3 -> L4, ZERO deadlock!)
                await apply_conn2.execute("SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended($1, 0))", ord_key_conc)
                timeline.append("tx2_acquired_L1")

                env_row = await apply_conn2.fetchrow(
                    "SELECT order_id, status FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                    tid,
                    pid,
                    iid,
                    ext_conc,
                )
                assert env_row is not None and env_row["status"] == "NEW"
                rec_ok = await apply_conn2.fetchval(
                    """
                    SELECT public.fn_t2_record_status_event(
                        $1, $2, 'PREPARING', 'NEW', 'cooking', 1, $3, $3, 'EXTERNAL_EVENT_ID',
                        $4, $4, true, 'NORMAL', NULL, $5, $6, false, NULL, NULL
                    )
                    """,
                    tid,
                    env_row["order_id"],
                    f"ev-conc-2-{seed['tag']}",
                    now_utc + timedelta(seconds=5),
                    raw_conc,
                    job_c2,
                )
                assert rec_ok is True
                await apply_conn2.execute(
                    """
                    UPDATE public.processing_jobs
                    SET state = 'SUCCEEDED', attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                        mapping_version_used = 1, last_outcome = 'STATUS_APPLIED', order_id = $3,
                        terminal_at = pg_catalog.clock_timestamp()
                    WHERE id = $1 AND attempt_token = $2
                    """,
                    job_c2,
                    tok_c2,
                    env_row["order_id"],
                )
                await apply_conn2.execute(
                    "UPDATE public.job_attempt_history SET finished_at = pg_catalog.clock_timestamp(), outcome = 'SUCCEEDED', mapping_version_used = 1 WHERE id = $1",
                    att_c2,
                )
                await apply_conn2.fetchval("SELECT id FROM public.raw_events WHERE id = $1 FOR UPDATE", raw_conc)
                await apply_conn2.execute(
                    "UPDATE public.raw_events SET derived_state = 'SETTLED', succeeded_jobs_count = succeeded_jobs_count + 1 WHERE id = $1",
                    raw_conc,
                )
                timeline.append("tx2_committing")

        conc_order_id, _ = await asyncio.gather(_worker_tx1(), _worker_tx2())
        assert timeline == ["tx1_acquired_L1", "tx1_committing", "tx2_acquired_L1", "tx2_committing"]

        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            assert await app_conn.fetchval("SELECT status FROM public.orders WHERE id = $1", conc_order_id) == "PREPARING"
            assert await app_conn.fetchval("SELECT derived_state FROM public.raw_events WHERE id = $1", raw_conc) == "SETTLED"
            assert await app_conn.fetchval("SELECT succeeded_jobs_count FROM public.raw_events WHERE id = $1", raw_conc) == 2
    finally:
        await app_conn.close()
        await queue_conn.close()
        await parse_conn.close()
        await apply_conn1.close()
        await apply_conn2.close()


# =============================================================================
# AC-DB-08: Column Isolation, CHECK Constraints & All 11 Triggers
# =============================================================================


@pytest.mark.asyncio
async def test_ac_db_08_column_isolation_check_constraints_and_all_triggers():
    """
    AC-DB-08:
    1. Column-level isolation (`raw_payload`, `canonical_event`, `terminal_at`).
    2. `ck_jobs_last_outcome_values` rejects `'LEASE_EXPIRED'` on INSERT & UPDATE.
    3. Role-bound `trg_jobs_state_transition_guard` (`LK-2`, `LK-4`, `LK-7` `RETRIES_EXHAUSTED`, `LF-3`).
    4. `trg_job_attempts_write_once_guard` (forged INSERT outside RUNNING + closed-row UPDATE).
    5. `IN-2` `raw_payload` immutable except single purge to NULL with `payload_purged_at`.
    6. Immutable column guards (`IDM-7` `orders`, `integrations`, `users.tenant_id`) + `trg_osh_actor_tenant_guard`.
    7. `UPDATE`, `DELETE`, and `TRUNCATE` blocked across ALL 4 append-only tables.
    """
    app_conn = await _connect_role("APP_DATABASE_URL", "ordura_app")
    queue_conn = await _connect_role("WORKER_QUEUE_DATABASE_URL", "ordura_worker_queue")
    parse_conn = await _connect_role("WORKER_PARSE_DATABASE_URL", "ordura_worker_parse")
    apply_conn = await _connect_role("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    admin_conn = await _connect_role("ORDURA_BOOTSTRAP_ADMIN_URL", "postgres")
    try:
        # 1. Column-level isolation
        for conn, forbidden_sql in (
            (queue_conn, "SELECT raw_payload FROM public.raw_events LIMIT 1"),
            (queue_conn, "SELECT canonical_event FROM public.processing_jobs LIMIT 1"),
            (queue_conn, "UPDATE public.processing_jobs SET terminal_at = pg_catalog.clock_timestamp() WHERE false"),
            (apply_conn, "SELECT raw_payload FROM public.raw_events LIMIT 1"),
        ):
            tx = conn.transaction()
            await tx.start()
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await conn.execute(forbidden_sql)
            finally:
                await tx.rollback()

        # Allowed column reads succeed
        await queue_conn.fetch("SELECT id, derived_state FROM public.raw_events LIMIT 1")
        await queue_conn.fetch("SELECT id, state FROM public.processing_jobs LIMIT 1")

        # Seed fixture & jobs for trigger / CHECK verification
        seed = await _seed_pipeline_fixture(app_conn)
        tid, bid, pid, iid = seed["tenant_id"], seed["branch_id"], seed["partner_id"], seed["integration_id"]
        ext_id = f"ORD-AC08-{seed['tag']}"
        raw_id, [job_lk_id, job_done_id], ord_key = await _seed_raw_and_apply_jobs(
            app_conn, parse_conn, seed, external_order_id=ext_id, ordinals=[0, 1]
        )

        # 2. ck_jobs_last_outcome_values rejects 'LEASE_EXPIRED' on BOTH INSERT and UPDATE
        tx_chk = parse_conn.transaction()
        await tx_chk.start()
        try:
            await parse_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            with pytest.raises(asyncpg.CheckViolationError) as exc_ins_chk:
                await parse_conn.execute(
                    """
                    INSERT INTO public.processing_jobs (
                        tenant_id, source_id, integration_id, raw_event_id, job_type, event_ordinal,
                        state, ordering_key, external_order_id, canonical_event, last_outcome
                    ) VALUES ($1, $2, $3, $4, 'APPLY_EVENT', 99, 'QUEUED', $5, $6, '{"k":1}'::jsonb, 'LEASE_EXPIRED')
                    """,
                    tid,
                    pid,
                    iid,
                    raw_id,
                    ord_key,
                    ext_id,
                )
            assert exc_ins_chk.value.constraint_name == "ck_jobs_last_outcome_values"
        finally:
            await tx_chk.rollback()

        # 3a. Forged INSERT into job_attempt_history while parent job is QUEUED (not RUNNING) rejected
        tx_forge = queue_conn.transaction()
        await tx_forge.start()
        try:
            with pytest.raises(asyncpg.RaiseError, match="Job attempt INSERT must match active RUNNING parent job"):
                await queue_conn.execute(
                    """
                    INSERT INTO public.job_attempt_history (tenant_id, job_id, attempt_no, attempt_token, worker_id)
                    VALUES ($1, $2, 1, $3, 'forged-worker')
                    """,
                    tid,
                    job_lk_id,
                    uuid.uuid4(),
                )
        finally:
            await tx_forge.rollback()

        # 3b. Role-bound guard: ordura_worker_parse CANNOT claim TC (QUEUED -> RUNNING)
        tx_bad_tc = parse_conn.transaction()
        await tx_bad_tc.start()
        try:
            await parse_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await parse_conn.execute(
                    "UPDATE public.processing_jobs SET state = 'RUNNING', attempt_no = 1 WHERE id = $1",
                    job_lk_id,
                )
        finally:
            await tx_bad_tc.rollback()

        # 3c. LK-2 fencing violation & LK-7 5-retry exhaustion (RETRIES_EXHAUSTED)
        for retry_idx in range(1, 5):
            tok_r, _, att_r = await _claim_job_with_attempt(queue_conn, job_lk_id, tid, worker_id=f"w-r{retry_idx}")
            if retry_idx == 1:
                # Wrong active_attempt_token -> LK-2 fencing violation!
                tx_f = apply_conn.transaction()
                await tx_f.start()
                try:
                    await apply_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
                    await apply_conn.execute("SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(uuid.uuid4()))
                    with pytest.raises(asyncpg.RaiseError, match="LK-2: Fencing violation"):
                        await apply_conn.execute(
                            """
                            UPDATE public.processing_jobs
                            SET state = 'SUCCEEDED', attempt_token = NULL, locked_by = NULL,
                                lease_expires_at = NULL, last_outcome = 'CREATED',
                                terminal_at = pg_catalog.clock_timestamp()
                            WHERE id = $1
                            """,
                            job_lk_id,
                        )
                finally:
                    await tx_f.rollback()

                # UPDATE with last_outcome='LEASE_EXPIRED' rejected at BOTH layers:
                # Layer A: BEFORE UPDATE trigger rejects RUNNING -> QUEUED with non-TRANSIENT_ERROR
                tx_u = queue_conn.transaction()
                await tx_u.start()
                try:
                    await queue_conn.execute("SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(tok_r))
                    with pytest.raises(asyncpg.RaiseError, match="RUNNING -> QUEUED requires last_outcome = TRANSIENT_ERROR"):
                        await queue_conn.execute(
                            """
                            UPDATE public.processing_jobs
                            SET state = 'QUEUED', failed_attempts = failed_attempts + 1,
                                attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                                last_outcome = 'LEASE_EXPIRED'
                            WHERE id = $1
                            """,
                            job_lk_id,
                        )
                finally:
                    await tx_u.rollback()

                # Layer B: RUNNING -> SUCCEEDED passes trigger and hits `ck_jobs_last_outcome_values` CHECK directly!
                tx_u_chk = apply_conn.transaction()
                await tx_u_chk.start()
                try:
                    await apply_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
                    await apply_conn.execute("SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(tok_r))
                    with pytest.raises(asyncpg.CheckViolationError) as exc_upd_chk:
                        await apply_conn.execute(
                            """
                            UPDATE public.processing_jobs
                            SET state = 'SUCCEEDED', attempt_token = NULL, locked_by = NULL,
                                lease_expires_at = NULL, last_outcome = 'LEASE_EXPIRED',
                                terminal_at = pg_catalog.clock_timestamp()
                            WHERE id = $1
                            """,
                            job_lk_id,
                        )
                    assert exc_upd_chk.value.constraint_name == "ck_jobs_last_outcome_values"
                finally:
                    await tx_u_chk.rollback()

            # Legitimate transient retry requeue (`TF`) by ordura_worker_queue (failed_attempts 1..4)
            async with queue_conn.transaction():
                await queue_conn.execute("SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(tok_r))
                await queue_conn.execute(
                    """
                    UPDATE public.processing_jobs
                    SET state = 'QUEUED', failed_attempts = failed_attempts + 1,
                        attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                        last_outcome = 'TRANSIENT_ERROR', reason_code = 'LOCK_TIMEOUT',
                        run_at = pg_catalog.clock_timestamp()
                    WHERE id = $1
                    """,
                    job_lk_id,
                )
                await queue_conn.execute(
                    "UPDATE public.job_attempt_history SET finished_at = pg_catalog.clock_timestamp(), outcome = 'TRANSIENT_ERROR', error_code = 'LOCK_TIMEOUT' WHERE id = $1",
                    att_r,
                )

        # 5th failure: attempting RUNNING -> QUEUED MUST raise LK-7!
        tok_5, _, att_5 = await _claim_job_with_attempt(queue_conn, job_lk_id, tid, worker_id="w-r5")
        tx_lk7 = queue_conn.transaction()
        await tx_lk7.start()
        try:
            await queue_conn.execute("SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(tok_5))
            with pytest.raises(asyncpg.RaiseError, match="LK-7: Jobs reaching 5 failed_attempts"):
                await queue_conn.execute(
                    """
                    UPDATE public.processing_jobs
                    SET state = 'QUEUED', failed_attempts = failed_attempts + 1,
                        attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                        last_outcome = 'TRANSIENT_ERROR', reason_code = 'LOCK_TIMEOUT'
                    WHERE id = $1
                    """,
                    job_lk_id,
                )
        finally:
            await tx_lk7.rollback()

        # Legitimate 5th failure -> NEEDS_REVIEW (RETRIES_EXHAUSTED) succeeds!
        async with queue_conn.transaction():
            await queue_conn.execute("SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(tok_5))
            exhausted = await queue_conn.fetchrow(
                """
                UPDATE public.processing_jobs
                SET state = 'NEEDS_REVIEW', failed_attempts = failed_attempts + 1,
                    attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                    last_outcome = 'NEEDS_REVIEW', reason_code = 'RETRIES_EXHAUSTED'
                WHERE id = $1
                RETURNING state, failed_attempts, reason_code
                """,
                job_lk_id,
            )
            assert exhausted["state"] == "NEEDS_REVIEW"
            assert exhausted["failed_attempts"] == 5
            assert exhausted["reason_code"] == "RETRIES_EXHAUSTED"
            # Per Ingestion Pipeline v0.3.1.1: job becomes NEEDS_REVIEW/RETRIES_EXHAUSTED,
            # while the 5th attempt itself closed with outcome='TRANSIENT_ERROR' (worker_queue RLS!)
            await queue_conn.execute(
                "UPDATE public.job_attempt_history SET finished_at = pg_catalog.clock_timestamp(), outcome = 'TRANSIENT_ERROR', error_code = 'LOCK_TIMEOUT' WHERE id = $1",
                att_5,
            )

        # Closed job_attempt_history row cannot be updated again (jah_open_only_restrictive_rls -> 0 rows)
        async with queue_conn.transaction():
            res_closed = await queue_conn.execute(
                "UPDATE public.job_attempt_history SET error_code = 'TAMPERED' WHERE id = $1", att_5
            )
            assert res_closed == "UPDATE 0"

        # Complete job_done_id -> SUCCEEDED to test LF-3 terminal immutability
        tok_d, _, att_d = await _claim_job_with_attempt(queue_conn, job_done_id, tid, worker_id="w-done")
        async with apply_conn.transaction():
            await apply_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            await apply_conn.execute("SELECT pg_catalog.set_config('ordura.active_attempt_token', $1, true)", str(tok_d))
            await apply_conn.execute(
                """
                UPDATE public.processing_jobs
                SET state = 'SUCCEEDED', attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                    last_outcome = 'DUPLICATE_IGNORED', terminal_at = pg_catalog.clock_timestamp()
                WHERE id = $1
                """,
                job_done_id,
            )
            await apply_conn.execute(
                "UPDATE public.job_attempt_history SET finished_at = pg_catalog.clock_timestamp(), outcome = 'SUCCEEDED' WHERE id = $1",
                att_d,
            )

        # Runtime role blocked on terminal SUCCEEDED by RESTRICTIVE RLS (0 rows)
        async with queue_conn.transaction():
            assert (
                await queue_conn.execute(
                    "UPDATE public.processing_jobs SET state = 'QUEUED' WHERE id = $1", job_done_id
                )
                == "UPDATE 0"
            )

        # 5, 6 & 7: Trigger defense-in-depth inside ONE clean rolled-back superuser transaction
        # (No other connections hold open transactions, so TRUNCATE lock probes complete immediately!)
        tx_adm = admin_conn.transaction()
        await tx_adm.start()
        try:
            # LF-3 trigger on SUCCEEDED job
            sp = admin_conn.transaction()
            await sp.start()
            try:
                with pytest.raises(asyncpg.RaiseError, match="LF-3: Terminal job state SUCCEEDED cannot transition"):
                    await admin_conn.execute(
                        "UPDATE public.processing_jobs SET state = 'QUEUED', terminal_at = NULL WHERE id = $1",
                        job_done_id,
                    )
            finally:
                await sp.rollback()

            # Closed job_attempt_history trigger
            sp = admin_conn.transaction()
            await sp.start()
            try:
                with pytest.raises(asyncpg.RaiseError, match="Closed job_attempt_history row is immutable"):
                    await admin_conn.execute(
                        "UPDATE public.job_attempt_history SET error_code = 'TAMPERED' WHERE id = $1", att_5
                    )
            finally:
                await sp.rollback()

            # IN-2 raw_payload mutation blocked; single purge to NULL with payload_purged_at succeeds
            sp = admin_conn.transaction()
            await sp.start()
            try:
                with pytest.raises(asyncpg.RaiseError, match="IN-2: raw_payload is immutable"):
                    await admin_conn.execute(
                        "UPDATE public.raw_events SET raw_payload = $2 WHERE id = $1", raw_id, b'{"tampered":true}'
                    )
            finally:
                await sp.rollback()

            await admin_conn.execute(
                "UPDATE public.raw_events SET raw_payload = NULL, payload_purged_at = pg_catalog.clock_timestamp() WHERE id = $1",
                raw_id,
            )

            # integrations immutable columns guard
            sp = admin_conn.transaction()
            await sp.start()
            try:
                with pytest.raises(asyncpg.RaiseError, match="Immutable columns on integrations"):
                    await admin_conn.execute(
                        "UPDATE public.integrations SET source_id = $2 WHERE id = $1", iid, uuid.uuid4()
                    )
            finally:
                await sp.rollback()

            # users.tenant_id immutable guard + trg_osh_actor_tenant_guard
            other_tenant = await admin_conn.fetchval(
                "INSERT INTO public.tenants (name, slug) VALUES ('Other T', $1) RETURNING id",
                f"other-t-{seed['tag']}",
            )
            u_tenant = await admin_conn.fetchval(
                """
                INSERT INTO public.users (tenant_id, email, hashed_password, full_name, role)
                VALUES ($1, $2, 'h', 'Staff', 'RESTAURANT_ADMIN') RETURNING id
                """,
                tid,
                f"staff-{seed['tag']}@test.local",
            )
            u_super = await admin_conn.fetchval(
                """
                INSERT INTO public.users (tenant_id, email, hashed_password, full_name, role)
                VALUES (NULL, $1, 'h', 'Super', 'PLATFORM_SUPER_ADMIN') RETURNING id
                """,
                f"super-{seed['tag']}@test.local",
            )
            u_other = await admin_conn.fetchval(
                """
                INSERT INTO public.users (tenant_id, email, hashed_password, full_name, role)
                VALUES ($1, $2, 'h', 'Other Staff', 'RESTAURANT_ADMIN') RETURNING id
                """,
                other_tenant,
                f"other-{seed['tag']}@test.local",
            )

            sp = admin_conn.transaction()
            await sp.start()
            try:
                with pytest.raises(asyncpg.RaiseError, match="User tenant_id is immutable"):
                    await admin_conn.execute(
                        "UPDATE public.users SET tenant_id = $2 WHERE id = $1", u_tenant, other_tenant
                    )
            finally:
                await sp.rollback()

            # Seed an order + osh + audit log inside this rolled-back tx to test IDM-7, actor guard & all 4 append-only tables
            now_utc = datetime.now(timezone.utc)
            ord_id = await admin_conn.fetchval(
                """
                INSERT INTO public.orders (
                    tenant_id, branch_id, source_id, integration_id, external_order_id,
                    placed_at, status, status_event_time, status_received_at, status_origin,
                    currency, total_amount, content_hash
                ) VALUES ($1, $2, $3, $4, $5, $6, 'NEW', $6, $6, 'SOURCE', 'SAR', 10.000, $7)
                RETURNING id
                """,
                tid,
                bid,
                pid,
                iid,
                f"ORD-TRG-{seed['tag']}",
                now_utc,
                _hex64("trg-ord"),
            )

            # IDM-7 orders immutable columns guard
            sp = admin_conn.transaction()
            await sp.start()
            try:
                with pytest.raises(asyncpg.RaiseError, match="IDM-7: Immutable columns on orders"):
                    await admin_conn.execute("UPDATE public.orders SET currency = 'USD' WHERE id = $1", ord_id)
            finally:
                await sp.rollback()

            # trg_osh_actor_tenant_guard rejects PLATFORM_SUPER_ADMIN and cross-tenant STAFF actor
            for bad_actor, expected_err in (
                (u_super, "PLATFORM_SUPER_ADMIN cannot record origin=STAFF"),
                (u_other, "STAFF actor_user_id does not belong to order tenant_id"),
            ):
                sp = admin_conn.transaction()
                await sp.start()
                try:
                    with pytest.raises(asyncpg.RaiseError, match=expected_err):
                        await admin_conn.execute(
                            """
                            INSERT INTO public.order_status_history (
                                tenant_id, order_id, origin, actor_user_id, status, dedup_key,
                                dedup_key_type, event_time, clock_skew_ms, applied, transition_kind
                            ) VALUES ($1, $2, 'STAFF', $3, 'PREPARING', $4, 'FALLBACK_FINGERPRINT', $5, 0, true, 'NORMAL')
                            """,
                            tid,
                            ord_id,
                            bad_actor,
                            f"fp-{uuid.uuid4().hex}",
                            now_utc,
                        )
                finally:
                    await sp.rollback()

            # Insert valid rows in order_status_history & security_audit_logs so UPDATE/DELETE hit rows
            osh_id = await admin_conn.fetchval(
                """
                INSERT INTO public.order_status_history (
                    tenant_id, order_id, origin, actor_user_id, status, dedup_key,
                    dedup_key_type, event_time, clock_skew_ms, applied, transition_kind
                ) VALUES ($1, $2, 'STAFF', $3, 'PREPARING', $4, 'FALLBACK_FINGERPRINT', $5, 0, true, 'NORMAL')
                RETURNING id
                """,
                tid,
                ord_id,
                u_tenant,
                f"fp-ok-{seed['tag']}",
                now_utc,
            )
            audit_id = await admin_conn.fetchval(
                """
                INSERT INTO public.security_audit_logs (
                    tenant_id, actor_type, actor_id, resource_type, action, status
                ) VALUES ($1, 'SYSTEM', 'ac08', 'AUDIT', 'TEST', 'SUCCESS')
                RETURNING id
                """,
                tid,
            )
            ssmv_id = await admin_conn.fetchval(
                "SELECT id FROM public.source_status_mapping_versions WHERE source_id = $1 LIMIT 1", pid
            )
            ssme_id = await admin_conn.fetchval(
                "SELECT id FROM public.source_status_mapping_entries WHERE source_id = $1 LIMIT 1", pid
            )

            # 7. UPDATE, DELETE, and TRUNCATE blocked on ALL 4 append-only tables!
            append_only_targets = (
                ("security_audit_logs", "action = 'X'", audit_id, "immutable and cannot be updated or deleted"),
                ("source_status_mapping_versions", "notes = 'X'", ssmv_id, "Append-only table"),
                ("source_status_mapping_entries", "canonical_status = 'CANCELLED'", ssme_id, "Append-only table"),
                ("order_status_history", "status = 'CANCELLED'", osh_id, "Append-only table"),
            )
            for tbl, set_expr, row_id, expected_msg in append_only_targets:
                for stmt, msg in (
                    (f"UPDATE public.{tbl} SET {set_expr} WHERE id = $1", expected_msg),
                    (f"DELETE FROM public.{tbl} WHERE id = $1", expected_msg),
                    (f"TRUNCATE TABLE public.{tbl} CASCADE", "cannot be truncated"),
                ):
                    sp = admin_conn.transaction()
                    await sp.start()
                    try:
                        with pytest.raises(asyncpg.RaiseError, match=msg):
                            if "$1" in stmt:
                                await admin_conn.execute(stmt, row_id)
                            else:
                                await admin_conn.execute(stmt)
                    finally:
                        await sp.rollback()
        finally:
            await tx_adm.rollback()
    finally:
        await app_conn.close()
        await queue_conn.close()
        await parse_conn.close()
        await apply_conn.close()
        await admin_conn.close()


# =============================================================================
# AC-DB-09: T1/T1r RLS Contracts & 10-Way Concurrent IDM-5 Deduplication
# =============================================================================


@pytest.mark.asyncio
async def test_ac_db_09_t1_t1r_rls_contracts_and_10_concurrent_idm5_dedup():
    """
    AC-DB-09 (Database Contract & Live Concurrency Verification — Plan v1.2):
    Explicitly proves the `T1`/`T1r` RLS policies and `IDM-5` uniqueness/concurrency contracts
    directly via live database transactions as `ordura_app`; does NOT claim to prove the full
    operational `Intake API` HTTP application flow (out of scope for Phase 1).

    1. Positive `T1` (`RECEIVED` + `PARSE_RAW/QUEUED`) and positive `T1r`
       (`REJECTED/MALFORMED_JSON` + `PARSE_RAW/REJECTED/MALFORMED_JSON/terminal_at`) succeed.
    2. Pure RLS rejections on `ordura_app` (EVERY row 100% valid against all table CHECK
       constraints so PostgreSQL proves rejection strictly via RLS `42501` /
       `InsufficientPrivilegeError` — NEVER conflated with `CheckViolationError`):
       - `2a`: `APPLY_EVENT` insert blocked strictly by RLS (`42501`).
       - `2b-1`: CHECK-valid `PARSE_RAW + QUEUED` with non-NULL `reason_code` (`'UNEXPECTED_INTAKE_REASON'`)
         blocked strictly by `jobs_app_insert_t1_rls` (`42501`).
       - `2b-2`: CHECK-valid `PARSE_RAW + REJECTED + terminal_at` with non-`MALFORMED_JSON`
         `reason_code` (`'UNAPPROVED_T1R_REASON'`) blocked strictly by `jobs_app_insert_t1r_rls` (`42501`).
       - `2c`: CHECK-valid `raw_payload IS NULL` (with `payload_purged_at`) blocked strictly by RLS (`42501`).
       - `2d`: Cross-tenant `raw_events` insert blocked strictly by RLS (`42501`).
    3. Explicitly separated CHECK constraint proof (NOT mixed with RLS):
       - Under superuser `postgres` (bypassing RLS in a rolled-back transaction so table CHECK
         is isolated from `ordura_app` RLS), `PARSE_RAW + QUEUED + reason_code='MALFORMED_JSON'`
         is rejected strictly by `ck_jobs_malformed_json_rejected` (`CheckViolationError`, `23514`).
    4. 10 concurrent live `ordura_app` transactions attempting `T1` intake with identical
       `(integration_id, signature_fingerprint)` produce EXACTLY `COUNT(raw_events) = 1`
       and `COUNT(processing_jobs) = 1` (`IDM-5`).
    """
    app_dsn = _require_role_dsn("APP_DATABASE_URL", "ordura_app")
    app_conn = await _connect_role("APP_DATABASE_URL", "ordura_app")
    admin_conn = await _connect_role("ORDURA_BOOTSTRAP_ADMIN_URL", "postgres")
    try:
        seed_a = await _seed_pipeline_fixture(app_conn)
        seed_b = await _seed_pipeline_fixture(app_conn)
        tid, pid, iid = seed_a["tenant_id"], seed_a["partner_id"], seed_a["integration_id"]

        # 1a. Positive T1
        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            raw_t1 = await app_conn.fetchval(
                """
                INSERT INTO public.raw_events (
                    tenant_id, source_id, integration_id, raw_payload, payload_sha256,
                    payload_size_bytes, filtered_headers, signature_fingerprint, derived_state
                ) VALUES ($1, $2, $3, $4, $5, 2, '{}'::jsonb, $6, 'RECEIVED')
                RETURNING id
                """,
                tid,
                pid,
                iid,
                b"{}",
                hashlib.sha256(b"{}").hexdigest(),
                _hex64(f"t1-{seed_a['tag']}"),
            )
            job_t1 = await app_conn.fetchval(
                """
                INSERT INTO public.processing_jobs (
                    tenant_id, source_id, integration_id, raw_event_id, job_type, state
                ) VALUES ($1, $2, $3, $4, 'PARSE_RAW', 'QUEUED')
                RETURNING id
                """,
                tid,
                pid,
                iid,
                raw_t1,
            )
            assert job_t1 is not None

        # 1b. Positive T1r (MALFORMED_JSON rejected at intake)
        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            raw_t1r = await app_conn.fetchval(
                """
                INSERT INTO public.raw_events (
                    tenant_id, source_id, integration_id, raw_payload, payload_sha256,
                    payload_size_bytes, filtered_headers, signature_fingerprint,
                    derived_state, final_reason
                ) VALUES ($1, $2, $3, $4, $5, 3, '{}'::jsonb, $6, 'REJECTED', 'MALFORMED_JSON')
                RETURNING id
                """,
                tid,
                pid,
                iid,
                b"{!!",
                hashlib.sha256(b"{!!").hexdigest(),
                _hex64(f"t1r-{seed_a['tag']}"),
            )
            job_t1r = await app_conn.fetchval(
                """
                INSERT INTO public.processing_jobs (
                    tenant_id, source_id, integration_id, raw_event_id, job_type, state,
                    reason_code, last_outcome, terminal_at
                ) VALUES ($1, $2, $3, $4, 'PARSE_RAW', 'REJECTED', 'MALFORMED_JSON', 'REJECTED_PARSE', pg_catalog.clock_timestamp())
                RETURNING id
                """,
                tid,
                pid,
                iid,
                raw_t1r,
            )
            assert job_t1r is not None

        # 2. Pure RLS rejections on ordura_app (strictly InsufficientPrivilegeError / SQLSTATE 42501)
        # All payloads below satisfy EVERY table CHECK constraint and use a fresh uncommitted raw_event
        # (`raw_neg_id`) with zero existing PARSE_RAW jobs so rejection proves RLS alone.
        tx_neg = app_conn.transaction()
        await tx_neg.start()
        try:
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            raw_neg_id = await app_conn.fetchval(
                """
                INSERT INTO public.raw_events (
                    tenant_id, source_id, integration_id, raw_payload, payload_sha256,
                    payload_size_bytes, filtered_headers, signature_fingerprint, derived_state
                ) VALUES ($1, $2, $3, $4, $5, 2, '{}'::jsonb, $6, 'RECEIVED')
                RETURNING id
                """,
                tid,
                pid,
                iid,
                b"{}",
                hashlib.sha256(b"{}").hexdigest(),
                _hex64(f"rls-neg-parent-{seed_a['tag']}"),
            )

            # 2a. APPLY_EVENT forbidden for ordura_app strictly by RLS (`42501`)
            sp = app_conn.transaction()
            await sp.start()
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security policy") as exc_2a:
                    await app_conn.execute(
                        """
                        INSERT INTO public.processing_jobs (
                            tenant_id, source_id, integration_id, raw_event_id, job_type, event_ordinal,
                            state, ordering_key, external_order_id, canonical_event
                        ) VALUES ($1, $2, $3, $4, 'APPLY_EVENT', 0, 'QUEUED', 'k', 'ord', '{}'::jsonb)
                        """,
                        tid,
                        pid,
                        iid,
                        raw_neg_id,
                    )
                assert exc_2a.value.sqlstate == "42501"
            finally:
                await sp.rollback()

            # 2b-1. CHECK-valid PARSE_RAW + QUEUED with non-NULL reason_code rejected strictly by T1 RLS (`42501`)
            # Satisfies all 13 CHECK constraints (reason_code <> 'MALFORMED_JSON', terminal_at IS NULL, etc.)
            # while violating `jobs_app_insert_t1_rls` (`reason_code IS NULL`) and `jobs_app_insert_t1r_rls` (`state = 'REJECTED'`).
            sp = app_conn.transaction()
            await sp.start()
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security policy") as exc_2b1:
                    await app_conn.execute(
                        """
                        INSERT INTO public.processing_jobs (
                            tenant_id, source_id, integration_id, raw_event_id, job_type, state, reason_code
                        ) VALUES ($1, $2, $3, $4, 'PARSE_RAW', 'QUEUED', 'UNEXPECTED_INTAKE_REASON')
                        """,
                        tid,
                        pid,
                        iid,
                        raw_neg_id,
                    )
                assert exc_2b1.value.sqlstate == "42501"
            finally:
                await sp.rollback()

            # 2b-2. CHECK-valid PARSE_RAW + REJECTED + terminal_at with non-MALFORMED_JSON reason_code
            # rejected strictly by T1r RLS (`42501`): satisfies all 13 CHECK constraints while violating
            # `jobs_app_insert_t1r_rls` (`reason_code = 'MALFORMED_JSON'`) and `jobs_app_insert_t1_rls` (`state = 'QUEUED'`).
            sp = app_conn.transaction()
            await sp.start()
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security policy") as exc_2b2:
                    await app_conn.execute(
                        """
                        INSERT INTO public.processing_jobs (
                            tenant_id, source_id, integration_id, raw_event_id, job_type, state,
                            reason_code, last_outcome, terminal_at
                        ) VALUES (
                            $1, $2, $3, $4, 'PARSE_RAW', 'REJECTED',
                            'UNAPPROVED_T1R_REASON', 'REJECTED_PARSE', pg_catalog.clock_timestamp()
                        )
                        """,
                        tid,
                        pid,
                        iid,
                        raw_neg_id,
                    )
                assert exc_2b2.value.sqlstate == "42501"
            finally:
                await sp.rollback()

            # 2c. CHECK-valid raw_payload IS NULL (with payload_purged_at) forbidden at intake strictly by RLS (`42501`)
            sp = app_conn.transaction()
            await sp.start()
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security policy") as exc_2c:
                    await app_conn.execute(
                        """
                        INSERT INTO public.raw_events (
                            tenant_id, source_id, integration_id, raw_payload, payload_sha256,
                            payload_size_bytes, filtered_headers, signature_fingerprint,
                            derived_state, payload_purged_at
                        ) VALUES ($1, $2, $3, NULL, $4, 0, '{}'::jsonb, $5, 'RECEIVED', pg_catalog.clock_timestamp())
                        """,
                        tid,
                        pid,
                        iid,
                        _hex64("empty"),
                        _hex64(f"null-payload-{seed_a['tag']}"),
                    )
                assert exc_2c.value.sqlstate == "42501"
            finally:
                await sp.rollback()

            # 2d. Cross-tenant raw_events insert forbidden strictly by RLS (`42501`)
            sp = app_conn.transaction()
            await sp.start()
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security policy") as exc_2d:
                    await app_conn.execute(
                        """
                        INSERT INTO public.raw_events (
                            tenant_id, source_id, integration_id, raw_payload, payload_sha256,
                            payload_size_bytes, filtered_headers, signature_fingerprint, derived_state
                        ) VALUES ($1, $2, $3, $4, $5, 2, '{}'::jsonb, $6, 'RECEIVED')
                        """,
                        seed_b["tenant_id"],
                        seed_b["partner_id"],
                        seed_b["integration_id"],
                        b"{}",
                        hashlib.sha256(b"{}").hexdigest(),
                        _hex64(f"cross-{seed_a['tag']}"),
                    )
                assert exc_2d.value.sqlstate == "42501"
            finally:
                await sp.rollback()
        finally:
            await tx_neg.rollback()

        # 3. Explicitly separated CHECK constraint proof (NOT mixed with RLS assertions):
        # Run under superuser `postgres` (bypassing RLS in a rolled-back transaction) so table-level
        # `ck_jobs_malformed_json_rejected` (`23514`) is proven independently of `ordura_app` RLS.
        tx_chk = admin_conn.transaction()
        await tx_chk.start()
        try:
            raw_chk_id = await admin_conn.fetchval(
                """
                INSERT INTO public.raw_events (
                    tenant_id, source_id, integration_id, raw_payload, payload_sha256,
                    payload_size_bytes, filtered_headers, signature_fingerprint, derived_state
                ) VALUES ($1, $2, $3, $4, $5, 2, '{}'::jsonb, $6, 'RECEIVED')
                RETURNING id
                """,
                tid,
                pid,
                iid,
                b"{}",
                hashlib.sha256(b"{}").hexdigest(),
                _hex64(f"chk-malformed-parent-{seed_a['tag']}"),
            )
            with pytest.raises(asyncpg.CheckViolationError) as exc_chk:
                await admin_conn.execute(
                    """
                    INSERT INTO public.processing_jobs (
                        tenant_id, source_id, integration_id, raw_event_id, job_type, state, reason_code
                    ) VALUES ($1, $2, $3, $4, 'PARSE_RAW', 'QUEUED', 'MALFORMED_JSON')
                    """,
                    tid,
                    pid,
                    iid,
                    raw_chk_id,
                )
            assert exc_chk.value.sqlstate == "23514"
            assert exc_chk.value.constraint_name == "ck_jobs_malformed_json_rejected"
        finally:
            await tx_chk.rollback()

        # 4. 10 concurrent live `ordura_app` transactions competing on identical IDM-5 signature
        shared_sig = _hex64(f"idm5-concurrent-10-{seed_a['tag']}")
        payload_10 = b'{"order":"concurrent-10"}'
        payload_sha = hashlib.sha256(payload_10).hexdigest()
        barrier = asyncio.Barrier(10)

        async def _concurrent_t1_attempt() -> bool:
            c = await asyncpg.connect(app_dsn, timeout=10)
            try:
                await assert_safe_live_db(
                    c,
                    scope="functional",
                    expected_port=get_expected_isolated_port(),
                    allowed_users={"ordura_app"},
                    allowed_current_users={"ordura_app"},
                )
                await barrier.wait()
                async with c.transaction():
                    await c.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
                    inserted_raw_id = await c.fetchval(
                        """
                        INSERT INTO public.raw_events (
                            tenant_id, source_id, integration_id, raw_payload, payload_sha256,
                            payload_size_bytes, filtered_headers, signature_fingerprint, derived_state
                        ) VALUES ($1, $2, $3, $4, $5, $6, '{}'::jsonb, $7, 'RECEIVED')
                        ON CONFLICT ON CONSTRAINT uq_raw_events_integration_sig DO NOTHING
                        RETURNING id
                        """,
                        tid,
                        pid,
                        iid,
                        payload_10,
                        payload_sha,
                        len(payload_10),
                        shared_sig,
                    )
                    if inserted_raw_id is None:
                        return False
                    await c.execute(
                        """
                        INSERT INTO public.processing_jobs (
                            tenant_id, source_id, integration_id, raw_event_id, job_type, state
                        ) VALUES ($1, $2, $3, $4, 'PARSE_RAW', 'QUEUED')
                        """,
                        tid,
                        pid,
                        iid,
                        inserted_raw_id,
                    )
                    return True
            finally:
                await c.close()

        outcomes = await asyncio.gather(*(_concurrent_t1_attempt() for _ in range(10)))
        assert sum(1 for won in outcomes if won) == 1
        assert sum(1 for won in outcomes if not won) == 9

        # Verify exact counts: COUNT(raw_events) = 1 AND COUNT(processing_jobs) = 1
        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            raw_ids = await app_conn.fetch(
                "SELECT id FROM public.raw_events WHERE integration_id = $1 AND signature_fingerprint = $2",
                iid,
                shared_sig,
            )
            assert len(raw_ids) == 1
            job_cnt = await app_conn.fetchval(
                "SELECT COUNT(*) FROM public.processing_jobs WHERE raw_event_id = $1",
                raw_ids[0]["id"],
            )
            assert job_cnt == 1
    finally:
        await app_conn.close()
        await admin_conn.close()
