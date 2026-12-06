"""
ORDURA Phase 1 (Slice 4) Migration 003 & Round-Trip Verification Suite.

IMPORTANT EXECUTION GATE:
- Authored for explicit developer review BEFORE running Migration 003.
- Strictly disabled by default (`ORDURA_ALLOW_SLICE4_003_TESTS != '1'`) so routine
  pytest runs NEVER accidentally execute Migration 003 or any downgrade cycle.
- Once explicit developer approval is granted, runs EXCLUSIVELY against the isolated
  PostgreSQL 18.4 instance (`port != 5432`, default `15432`, database `ordura_test`)
  protected by `tests.db_guard` and invoking Alembic in separate explicit revision
  steps (`alembic upgrade 7a8b9c0d1e02` / `alembic upgrade 8b9c0d1e2f03`) — NEVER
  `alembic upgrade head`.

Covers all 5 planned Slice 4 scenarios (`Plan v1.4 §10, §13, AC-DB-11` + `F-08..F-10`):
1. `match_count = 0`: single `Integration` created per `(tenant_id, source_id)` with
   `bool_or(bpm.is_active)` (both `True` and `False` cases) and all branches linked.
2. `match_count = 1`: single pre-existing `Integration` reused deterministically for all
   branches without creating duplicates.
3. `match_count > 1` without overrides: `003` aborts cleanly at Validate Gate while
   `002` (`7a8b9c0d1e02`) remains committed, companion `match_count = 0` writes roll back
   atomically, `migration_bpm_integration_overrides` remains intact, and 0 temporary
   backfill policies leak.
4. Negative `F-02` physical FKs + partial override abort + complete valid overrides
   (mapping two branches to two distinct integrations — proving no `MIN(id)`/`LIMIT 1`)
   -> `inspect_bpm_backfill` `ready_for_003 == True` -> `003` succeeds cleanly with full
   Contract & `OD-02`/`OD-03` checks.
5. Full round-trip `003 -> 002 -> 001` (`F-04`, `F-07`, `F-10` separated S1 logical vs
   physical `attnum` comparison) -> re-upgrade `001 -> 002` -> `inspect_bpm_backfill` ->
   re-upgrade `002 -> 003`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

import asyncpg
import pytest

from scripts.inspect_bpm_backfill import EXPECTED_REV_002, inspect_bpm_backfill
from tests.db_guard import (
    assert_destructive_ops_allowed,
    assert_safe_live_db,
    assert_safe_test_db_url,
    get_allowed_functional_session_users,
    get_expected_isolated_port,
)
from tests.s1_catalog_compare import (
    DECLARED_003_BPM_ATTNUM_COLUMN,
    DECLARED_003_BPM_ATTNUM_TABLE,
    capture_s1_catalog_snapshot,
    compare_s1_snapshots,
)

SLICE4_ENABLED = os.environ.get("ORDURA_ALLOW_SLICE4_003_TESTS") == "1"
pytestmark = pytest.mark.skipif(
    not SLICE4_ENABLED,
    reason=(
        "Slice 4 Migration 003 tests are authored for review only and disabled until "
        "explicit developer approval (set ORDURA_ALLOW_SLICE4_003_TESTS=1 only after approval)."
    ),
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REV_001 = "314d8a6057e6"
REV_002 = EXPECTED_REV_002  # "7a8b9c0d1e02"
REV_003 = "8b9c0d1e2f03"


def _require_dsn(env_var: str, allowed_users: set[str]) -> str:
    raw = os.environ.get(env_var, "").strip()
    if not raw:
        raise RuntimeError(f"Required environment variable '{env_var}' is missing for Slice 4 test.")
    dsn = raw.replace("postgresql+asyncpg://", "postgresql://", 1)
    assert_safe_test_db_url(
        dsn,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users=allowed_users,
    )
    return dsn


async def _connect_guarded(env_var: str, role_name: str) -> asyncpg.Connection:
    dsn = _require_dsn(env_var, {role_name})
    conn = await asyncpg.connect(dsn, timeout=10)
    await assert_safe_live_db(
        conn,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users={role_name},
        allowed_current_users={role_name},
    )
    return conn


async def _connect_admin_destructive(operation: str) -> asyncpg.Connection:
    allowed = get_allowed_functional_session_users()
    dsn = _require_dsn("ORDURA_BOOTSTRAP_ADMIN_URL", allowed)
    conn = await asyncpg.connect(dsn, timeout=10)
    await assert_destructive_ops_allowed(
        conn,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users=allowed,
        allowed_current_users=allowed,
        operation=operation,
    )
    return conn


def _run_alembic_step(args: list[str], migrator_dsn: str) -> subprocess.CompletedProcess[str]:
    """
    Runs a single explicit Alembic revision command as `ordura_migrator` (`F-01`, `F-08`).
    Explicitly forbids `head` targets in Slice 4 tests.
    """
    assert "head" not in args, "Slice 4 tests MUST NEVER invoke `alembic upgrade head`!"
    env = os.environ.copy()
    env["ALEMBIC_DATABASE_URL"] = migrator_dsn
    env["ENVIRONMENT"] = "testing"
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


async def _get_current_revision(mig_conn: asyncpg.Connection) -> str:
    return str(await mig_conn.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1"))


async def _ensure_at_revision_002(mig_dsn: str) -> None:
    conn = await _connect_guarded("ALEMBIC_DATABASE_URL", "ordura_migrator")
    try:
        rev = await _get_current_revision(conn)
    finally:
        await conn.close()

    if rev == REV_003:
        proc = _run_alembic_step(["downgrade", REV_002], mig_dsn)
        assert proc.returncode == 0, proc.stdout + proc.stderr
    elif rev == REV_001:
        proc = _run_alembic_step(["upgrade", REV_002], mig_dsn)
        assert proc.returncode == 0, proc.stdout + proc.stderr
    elif rev != REV_002:
        raise AssertionError(f"Unexpected starting revision for Slice 4: {rev}")


async def _cleanup_synthetic_rows(
    admin_conn: asyncpg.Connection,
    tenant_ids: list[uuid.UUID],
    partner_ids: list[uuid.UUID],
) -> None:
    if not tenant_ids and not partner_ids:
        return
    async with admin_conn.transaction():
        has_overrides = await admin_conn.fetchval(
            "SELECT to_regclass('public.migration_bpm_integration_overrides') IS NOT NULL"
        )
        if tenant_ids:
            if has_overrides:
                await admin_conn.execute(
                    "DELETE FROM public.migration_bpm_integration_overrides WHERE tenant_id = ANY($1::uuid[])",
                    tenant_ids,
                )
            await admin_conn.execute(
                "DELETE FROM public.branch_partner_mappings WHERE tenant_id = ANY($1::uuid[])",
                tenant_ids,
            )
            has_integrations = await admin_conn.fetchval(
                "SELECT to_regclass('public.integrations') IS NOT NULL"
            )
            if has_integrations:
                await admin_conn.execute(
                    "DELETE FROM public.integrations WHERE tenant_id = ANY($1::uuid[])",
                    tenant_ids,
                )
            await admin_conn.execute(
                "DELETE FROM public.branches WHERE tenant_id = ANY($1::uuid[])",
                tenant_ids,
            )
            await admin_conn.execute(
                "DELETE FROM public.tenants WHERE id = ANY($1::uuid[])",
                tenant_ids,
            )
        if partner_ids:
            await admin_conn.execute(
                "DELETE FROM public.delivery_partners WHERE id = ANY($1::uuid[])",
                partner_ids,
            )


async def _assert_003_contract_invariants(mig_conn: asyncpg.Connection) -> None:
    """Asserts all post-003 Contract schema, constraint, policy, and OD-02/OD-03 invariants."""
    assert await _get_current_revision(mig_conn) == REV_003

    # 1. integration_id is NOT NULL; delivery_partner_id is dropped
    bpm_cols = {
        r["column_name"]: r["is_nullable"]
        for r in await mig_conn.fetch(
            """
            SELECT column_name, is_nullable
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'branch_partner_mappings'
            """
        )
    }
    assert bpm_cols.get("integration_id") == "NO"
    assert "delivery_partner_id" not in bpm_cols

    # 2. migration_bpm_integration_overrides table and temporary uq_bpm_id_tenant_partner dropped
    assert (
        await mig_conn.fetchval(
            "SELECT to_regclass('public.migration_bpm_integration_overrides') IS NULL"
        )
        is True
    )

    # 3. fk_bpm_integration validated; new Contract constraints exist; legacy 001 constraints dropped
    con_rows = {
        r["conname"]: (r["contype"], bool(r["convalidated"]), r["condef"])
        for r in await mig_conn.fetch(
            """
            SELECT con.conname, con.contype::text AS contype, con.convalidated,
                   pg_catalog.pg_get_constraintdef(con.oid) AS condef
            FROM pg_catalog.pg_constraint con
            JOIN pg_catalog.pg_class c ON c.oid = con.conrelid
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relname = 'branch_partner_mappings'
            """
        )
    }
    assert con_rows["fk_bpm_integration"][1] is True
    assert "uq_bpm_integration_store" in con_rows
    assert "ck_bpm_ext_store_nonempty" in con_rows
    assert "uq_bpm_id_tenant_partner" not in con_rows
    assert "uq_branch_partner_external_store" not in con_rows
    assert "uq_branch_partner_branch_partner" not in con_rows

    # OD-02 & OD-03 remain strictly open (no UNIQUE(branch_id, integration_id), no global external_store_id unique)
    unique_defs = [def_ for ctype, _, def_ in con_rows.values() if ctype == "u"]
    assert not any("branch_id, integration_id" in d for d in unique_defs)
    assert not any("source_id, external_store_id" in d for d in unique_defs)

    # 4. idx_bpm_integration_lookup exists; legacy active single-branch partial unique index dropped
    idx_names = {
        r["indexname"]
        for r in await mig_conn.fetch(
            """
            SELECT indexname FROM pg_catalog.pg_indexes
            WHERE schemaname = 'public' AND tablename = 'branch_partner_mappings'
            """
        )
    }
    assert "idx_bpm_integration_lookup" in idx_names
    assert "uq_branch_partner_active_tenant" not in idx_names
    assert "ix_branch_partner_mappings_delivery_partner_id" not in idx_names

    # 5. Policies tightened (no current_partner_id), worker_apply SELECT policy present, 0 backfill policies
    bpm_policies = {
        r["policyname"]: (r["qual"] or "", r["with_check"] or "")
        for r in await mig_conn.fetch(
            """
            SELECT policyname, qual, with_check
            FROM pg_catalog.pg_policies
            WHERE schemaname = 'public' AND tablename = 'branch_partner_mappings'
            """
        )
    }
    assert "bpm_tenant_isolation_policy" in bpm_policies
    assert "current_partner_id" not in bpm_policies["bpm_tenant_isolation_policy"][0]
    assert "bpm_worker_apply_select_rls" in bpm_policies

    backfill_policy_count = await mig_conn.fetchval(
        """
        SELECT COUNT(*) FROM pg_catalog.pg_policies
        WHERE schemaname = 'public'
          AND (
              COALESCE(qual, '') LIKE '%migration_backfill_active%'
              OR COALESCE(with_check, '') LIKE '%migration_backfill_active%'
          )
        """
    )
    assert backfill_policy_count == 0


# =============================================================================
# Scenario 5 (MUST RUN FIRST ON PRISTINE CLEAN S1 AT 314d8a6057e6):
# Clean S1 -> 001->002 -> Pre-003 Inspect -> 002->003 -> 003->002 -> 002->001
# -> Strict F-10 (exact 4->10) + F-11 + F-12 S1 Diff -> Re-Upgrade 001->002->003
# =============================================================================


@pytest.mark.asyncio
async def test_slice4_003_scenario5_roundtrip_003_002_001_f10_s1_diff_and_reupgrade_002_003():
    """
    Scenario 5 (`F-04`, `F-07`, `F-10`, `F-11`, `F-12`, `F-13`):
    MUST execute on a pristine clean `S1` database (`314d8a6057e6` post-Bootstrap,
    ZERO prior `002`/`003` cycles, `branch_partner_mappings.delivery_partner_id` at
    `attnum == 4, ordinal_position == 4`):
    1. Capture original pristine `S1` snapshot at `314d8a6057e6`.
    2. Upgrade `001 -> 002` (separate CLI step), seed populated `bpm_rt`, run Pre-003
       `inspect_bpm_backfill` (`ready_for_003 == True`), then upgrade `002 -> 003`.
    3. Downgrade `003 -> 002` on populated data:
       - Verify `delivery_partner_id` restored deterministically (`== p_rt`),
         `integrations` row preserved, `migration_bpm_integration_overrides` recreated EMPTY,
         and `dp_migrator_backfill_select_rls` disappeared both in `pg_policies` AND behaviorally.
    4. Downgrade `002 -> 001` and compare against original pristine `S1` via F-10/F-11/F-12:
       - `alembic_revision.exact_match == True` (`314d8a6057e6`)
       - `ownership.exact_match == True`
       - `logical_structural_and_policies.exact_match == True`
       - `physical_column_order.exact_match == False` with ONLY the single exact F-10 exception
         (`branch_partner_mappings.delivery_partner_id`: `attnum 4 -> 10`, `ordinal_position 4 -> 10`)
       - `retained_acl_and_function_hardening_layer`: exact 4 declared retainments (`undeclared_acl_diffs == {}`)
       - `full_structural_and_physical_match == False`, `passes_s1_contract == True`
       - Strict mode (`allow_003_delivery_partner_attnum_shift=False`) FAILS closed.
    5. Re-upgrade `001 -> 002` -> `inspect_bpm_backfill` -> `002 -> 003` in separate CLI steps.
    """
    port = get_expected_isolated_port()
    mig_dsn = _require_dsn("ALEMBIC_DATABASE_URL", {"ordura_migrator"})
    app_dsn = _require_dsn("APP_DATABASE_URL", {"ordura_app"})

    admin_conn = await _connect_admin_destructive("slice4_scenario5_roundtrip_cleanup")
    tag = uuid.uuid4().hex[:8]
    tenant_ids: list[uuid.UUID] = []
    partner_ids: list[uuid.UUID] = []

    try:
        # 1. Capture ORIGINAL pristine S1 baseline at 314d8a6057e6 (before any 002/003 cycle!)
        s1_before = await capture_s1_catalog_snapshot(mig_dsn, expected_port=port)
        assert s1_before["alembic_version"] == REV_001, (
            f"Scenario 5 MUST start on a pristine clean S1 DB at {REV_001}, "
            f"got {s1_before['alembic_version']}."
        )
        dp_before = next(
            c
            for c in s1_before["structural_and_policies"]["columns"]
            if c["table_name"] == DECLARED_003_BPM_ATTNUM_TABLE
            and c["column_name"] == DECLARED_003_BPM_ATTNUM_COLUMN
        )
        assert dp_before["attnum"] == 4 and dp_before["ordinal_position"] == 4, (
            f"Expected pristine clean S1 delivery_partner_id at attnum=4, got {dp_before}"
        )
        audit_fn_before = next(
            f
            for f in s1_before["acl_and_function_hardening_layer"]["func_acl_and_config"]
            if f["regprocedure"] == "prevent_audit_log_mutation()"
        )
        assert audit_fn_before["has_public_execute"] is True and audit_fn_before["proconfig"] is None, (
            f"Expected pristine pre-002 S1 prevent_audit_log_mutation(), got {audit_fn_before}"
        )

        # 2. Separate step upgrade 001 -> 002, seed live BPM row, run Pre-003 inspection, then 002 -> 003
        up_002 = _run_alembic_step(["upgrade", REV_002], mig_dsn)
        assert up_002.returncode == 0, up_002.stdout + up_002.stderr

        app_conn = await _connect_guarded("APP_DATABASE_URL", "ordura_app")
        try:
            async with app_conn.transaction():
                await app_conn.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
                t_rt = await app_conn.fetchval(
                    "INSERT INTO public.tenants (name, slug) VALUES ($1, $2) RETURNING id",
                    f"S4RT {tag}", f"s4rt-{tag}",
                )
                tenant_ids.append(t_rt)
                p_rt = await app_conn.fetchval(
                    "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, $3) RETURNING id",
                    f"S4RT Partner {tag}", f"s4rt_p_{tag}", "mock_partner_a",
                )
                partner_ids.append(p_rt)
                b_rt = await app_conn.fetchval(
                    "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'BRT', 'BRT', 'Riyadh') RETURNING id",
                    t_rt,
                )
                bpm_rt = await app_conn.fetchval(
                    """
                    INSERT INTO public.branch_partner_mappings (tenant_id, branch_id, delivery_partner_id, external_store_id, is_active)
                    VALUES ($1, $2, $3, $4, true)
                    RETURNING id
                    """,
                    t_rt, b_rt, p_rt, f"s4rt-store-{tag}",
                )
        finally:
            await app_conn.close()

        pre_003_inspect = await inspect_bpm_backfill(migrator_url=mig_dsn, app_url=app_dsn)
        assert pre_003_inspect["alembic_version"] == REV_002
        assert pre_003_inspect["pre_003_readiness_query"]["ready_for_003"] is True

        up_003 = _run_alembic_step(["upgrade", REV_003], mig_dsn)
        assert up_003.returncode == 0, up_003.stdout + up_003.stderr

        # 3. Downgrade 003 -> 002 on populated data and verify deterministic restoration + F-13 cleanup
        down_002 = _run_alembic_step(["downgrade", REV_002], mig_dsn)
        assert down_002.returncode == 0, down_002.stdout + down_002.stderr

        mig_conn = await _connect_guarded("ALEMBIC_DATABASE_URL", "ordura_migrator")
        app_conn = await _connect_guarded("APP_DATABASE_URL", "ordura_app")
        try:
            assert await _get_current_revision(mig_conn) == REV_002
            assert await mig_conn.fetchval("SELECT COUNT(*) FROM public.migration_bpm_integration_overrides") == 0
            assert (
                await mig_conn.fetchval(
                    """
                    SELECT COUNT(*) FROM pg_catalog.pg_policies
                    WHERE schemaname = 'public'
                      AND (
                          COALESCE(qual, '') LIKE '%migration_backfill_active%'
                          OR COALESCE(with_check, '') LIKE '%migration_backfill_active%'
                          OR (
                              tablename IN ('integrations', 'branch_partner_mappings', 'delivery_partners')
                              AND policyname IN (
                                  'integrations_migrator_backfill_rls',
                                  'bpm_migrator_backfill_rls',
                                  'dp_migrator_backfill_select_rls'
                              )
                          )
                      )
                    """
                )
                == 0
            )
            assert (
                await mig_conn.fetchval(
                    """
                    SELECT COUNT(*) FROM pg_catalog.pg_policies
                    WHERE schemaname = 'public'
                      AND tablename = 'delivery_partners'
                      AND 'ordura_migrator' = ANY(roles)
                    """
                )
                == 0
            )
            async with mig_conn.transaction():
                await mig_conn.execute("SELECT pg_catalog.set_config('ordura.migration_backfill_active', 'true', true)")
                assert (
                    await mig_conn.fetchval(
                        "SELECT COUNT(*) FROM public.delivery_partners WHERE id = $1", p_rt
                    )
                    == 0
                )
            async with app_conn.transaction():
                await app_conn.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
                restored_dp = await app_conn.fetchval(
                    "SELECT delivery_partner_id FROM public.branch_partner_mappings WHERE id = $1",
                    bpm_rt,
                )
                assert restored_dp == p_rt
                preserved_ints = await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.integrations WHERE tenant_id = $1 AND source_id = $2",
                    t_rt, p_rt,
                )
                assert preserved_ints == 1
        finally:
            await app_conn.close()
            await mig_conn.close()

        # 4. Downgrade 002 -> 001 and compare against pristine S1 using tightened F-10/F-11/F-12 comparator
        down_001_after = _run_alembic_step(["downgrade", REV_001], mig_dsn)
        assert down_001_after.returncode == 0, down_001_after.stdout + down_001_after.stderr

        s1_after = await capture_s1_catalog_snapshot(mig_dsn, expected_port=port)
        assert s1_after["alembic_version"] == REV_001

        strict_diff = compare_s1_snapshots(
            s1_before, s1_after, allow_003_delivery_partner_attnum_shift=False
        )
        assert strict_diff["passes_s1_contract"] is False
        assert DECLARED_003_BPM_ATTNUM_TABLE in strict_diff["physical_column_order"]["undeclared_diffs"]

        f10_diff = compare_s1_snapshots(
            s1_before, s1_after, allow_003_delivery_partner_attnum_shift=True
        )
        assert f10_diff["alembic_revision"]["exact_match"] is True
        assert f10_diff["ownership"]["exact_match"] is True
        assert f10_diff["logical_structural_and_policies"]["exact_match"] is True
        assert f10_diff["physical_column_order"]["exact_match"] is False
        assert f10_diff["physical_column_order"]["undeclared_diffs"] == {}
        assert len(f10_diff["physical_column_order"]["declared_attnum_exceptions"]) == 1
        exc = f10_diff["physical_column_order"]["declared_attnum_exceptions"][0]
        assert exc["table_name"] == DECLARED_003_BPM_ATTNUM_TABLE
        assert exc["column_name"] == DECLARED_003_BPM_ATTNUM_COLUMN
        assert exc["before_attnum"] == 4
        assert exc["after_attnum"] == 10
        assert exc["before_ordinal_position"] == 4
        assert exc["after_ordinal_position"] == 10
        acl_layer = f10_diff["retained_acl_and_function_hardening_layer"]
        assert acl_layer["exact_match"] is False
        assert len(acl_layer["declared_retained_changes"]) == 4
        assert acl_layer["undeclared_acl_diffs"] == {}
        assert f10_diff["full_structural_and_physical_match"] is False
        assert f10_diff["passes_s1_contract"] is True
        assert (
            f10_diff["verdict_label"]
            == "LOGICAL_MATCH_ONLY__DECLARED_BPM_DELIVERY_PARTNER_ATTNUM_SHIFT_AND_ACL_RETAINMENTS"
        )

        evidence_out = os.environ.get("ORDURA_SLICE4_S1_EVIDENCE_OUT", "").strip()
        if evidence_out:
            Path(evidence_out).write_text(
                json.dumps(
                    {
                        "strict_diff_summary": {
                            "passes_s1_contract": strict_diff["passes_s1_contract"],
                            "full_structural_and_physical_match": strict_diff["full_structural_and_physical_match"],
                            "verdict_label": strict_diff["verdict_label"],
                            "undeclared_physical_tables": sorted(
                                strict_diff["physical_column_order"]["undeclared_diffs"].keys()
                            ),
                        },
                        "f10_f11_f12_contract_diff": f10_diff,
                    },
                    indent=2,
                    default=str,
                ),
                encoding="utf-8",
            )

        # 5. Re-upgrade 001 -> 002 -> Pre-003 inspect -> 002 -> 003 in separate CLI steps
        reup_002 = _run_alembic_step(["upgrade", REV_002], mig_dsn)
        assert reup_002.returncode == 0, reup_002.stdout + reup_002.stderr

        reup_inspect = await inspect_bpm_backfill(migrator_url=mig_dsn, app_url=app_dsn)
        assert reup_inspect["pre_003_readiness_query"]["ready_for_003"] is True

        reup_003 = _run_alembic_step(["upgrade", REV_003], mig_dsn)
        assert reup_003.returncode == 0, reup_003.stdout + reup_003.stderr

        mig_conn = await _connect_guarded("ALEMBIC_DATABASE_URL", "ordura_migrator")
        try:
            await _assert_003_contract_invariants(mig_conn)
        finally:
            await mig_conn.close()
    finally:
        await _cleanup_synthetic_rows(admin_conn, tenant_ids, partner_ids)
        await admin_conn.close()


# =============================================================================
# Scenario 1: match_count = 0 -> Create 1 Integration & Link All Branches
# =============================================================================


@pytest.mark.asyncio
async def test_slice4_003_scenario1_match_count_0_single_integration_and_all_branches_linked():
    """
    Scenario 1:
    - Pair A (T_A, P1): match_count = 0, 3 branches (false, true, false) -> 1 Integration (is_active=True).
    - Pair B (T_B, P1): match_count = 0, 2 branches (false, false) -> 1 Integration (is_active=False).
    - All branches per pair share the exact single created Integration.
    """
    mig_dsn = _require_dsn("ALEMBIC_DATABASE_URL", {"ordura_migrator"})
    app_dsn = _require_dsn("APP_DATABASE_URL", {"ordura_app"})
    await _ensure_at_revision_002(mig_dsn)

    app_conn = await _connect_guarded("APP_DATABASE_URL", "ordura_app")
    mig_conn = await _connect_guarded("ALEMBIC_DATABASE_URL", "ordura_migrator")
    admin_conn = await _connect_admin_destructive("slice4_scenario1_cleanup")
    tag = uuid.uuid4().hex[:8]
    tenant_ids: list[uuid.UUID] = []
    partner_ids: list[uuid.UUID] = []

    try:
        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            t_a = await app_conn.fetchval(
                "INSERT INTO public.tenants (name, slug) VALUES ($1, $2) RETURNING id",
                f"S4M0 A {tag}", f"s4m0-a-{tag}",
            )
            t_b = await app_conn.fetchval(
                "INSERT INTO public.tenants (name, slug) VALUES ($1, $2) RETURNING id",
                f"S4M0 B {tag}", f"s4m0-b-{tag}",
            )
            tenant_ids.extend([t_a, t_b])

            p1 = await app_conn.fetchval(
                "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, $3) RETURNING id",
                f"S4 Partner1 {tag}", f"s4_p1_{tag}", "mock_partner_a",
            )
            partner_ids.append(p1)

            ba1 = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'BA1', 'BA1', 'Riyadh') RETURNING id",
                t_a,
            )
            ba2 = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'BA2', 'BA2', 'Riyadh') RETURNING id",
                t_a,
            )
            ba3 = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'BA3', 'BA3', 'Jeddah') RETURNING id",
                t_a,
            )
            bb1 = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'BB1', 'BB1', 'Dammam') RETURNING id",
                t_b,
            )
            bb2 = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'BB2', 'BB2', 'Khobar') RETURNING id",
                t_b,
            )

            # Pair A: mixed false/true/false -> bool_or == True
            await app_conn.execute(
                """
                INSERT INTO public.branch_partner_mappings (tenant_id, branch_id, delivery_partner_id, external_store_id, is_active)
                VALUES
                    ($1, $2, $5, $6, false),
                    ($1, $3, $5, $7, true),
                    ($1, $4, $5, $8, false)
                """,
                t_a, ba1, ba2, ba3, p1, f"s4a1-{tag}", f"s4a2-{tag}", f"s4a3-{tag}",
            )
            # Pair B: all false -> bool_or == False
            await app_conn.execute(
                """
                INSERT INTO public.branch_partner_mappings (tenant_id, branch_id, delivery_partner_id, external_store_id, is_active)
                VALUES
                    ($1, $2, $4, $5, false),
                    ($1, $3, $4, $6, false)
                """,
                t_b, bb1, bb2, p1, f"s4b1-{tag}", f"s4b2-{tag}",
            )

        pre_report = await inspect_bpm_backfill(migrator_url=mig_dsn, app_url=app_dsn)
        assert pre_report["match_count_summary"]["match_count_0"] >= 2
        assert pre_report["match_count_summary"]["match_count_gt_1"] == 0
        assert pre_report["pre_003_readiness_query"]["ready_for_003"] is True

        proc = _run_alembic_step(["upgrade", REV_003], mig_dsn)
        assert proc.returncode == 0, proc.stdout + proc.stderr

        await _assert_003_contract_invariants(mig_conn)

        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")

            # Pair A assertions
            ints_a = await app_conn.fetch(
                "SELECT id, is_active FROM public.integrations WHERE tenant_id = $1 AND source_id = $2",
                t_a, p1,
            )
            assert len(ints_a) == 1
            assert ints_a[0]["is_active"] is True
            bpms_a = await app_conn.fetch(
                "SELECT branch_id, integration_id FROM public.branch_partner_mappings WHERE tenant_id = $1",
                t_a,
            )
            assert len(bpms_a) == 3
            assert {r["integration_id"] for r in bpms_a} == {ints_a[0]["id"]}

            # Pair B assertions
            ints_b = await app_conn.fetch(
                "SELECT id, is_active FROM public.integrations WHERE tenant_id = $1 AND source_id = $2",
                t_b, p1,
            )
            assert len(ints_b) == 1
            assert ints_b[0]["is_active"] is False
            bpms_b = await app_conn.fetch(
                "SELECT branch_id, integration_id FROM public.branch_partner_mappings WHERE tenant_id = $1",
                t_b,
            )
            assert len(bpms_b) == 2
            assert {r["integration_id"] for r in bpms_b} == {ints_b[0]["id"]}
    finally:
        await _cleanup_synthetic_rows(admin_conn, tenant_ids, partner_ids)
        await app_conn.close()
        await mig_conn.close()
        await admin_conn.close()


# =============================================================================
# Scenario 2: match_count = 1 -> Reuse Existing Integration Without Duplicates
# =============================================================================


@pytest.mark.asyncio
async def test_slice4_003_scenario2_match_count_1_reuses_existing_integration_without_duplicates():
    """
    Scenario 2:
    - Pair C (T_C, P2): 1 pre-existing Integration `I_existing`, 2 pending BPM rows.
    - Migration 003 MUST reuse `I_existing` (same UUID & created_at, zero duplicates)
      and link BOTH branches to `I_existing.id`.
    """
    mig_dsn = _require_dsn("ALEMBIC_DATABASE_URL", {"ordura_migrator"})
    app_dsn = _require_dsn("APP_DATABASE_URL", {"ordura_app"})
    await _ensure_at_revision_002(mig_dsn)

    app_conn = await _connect_guarded("APP_DATABASE_URL", "ordura_app")
    mig_conn = await _connect_guarded("ALEMBIC_DATABASE_URL", "ordura_migrator")
    admin_conn = await _connect_admin_destructive("slice4_scenario2_cleanup")
    tag = uuid.uuid4().hex[:8]
    tenant_ids: list[uuid.UUID] = []
    partner_ids: list[uuid.UUID] = []

    try:
        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            t_c = await app_conn.fetchval(
                "INSERT INTO public.tenants (name, slug) VALUES ($1, $2) RETURNING id",
                f"S4M1 C {tag}", f"s4m1-c-{tag}",
            )
            tenant_ids.append(t_c)
            p2 = await app_conn.fetchval(
                "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, $3) RETURNING id",
                f"S4 Partner2 {tag}", f"s4_p2_{tag}", "mock_partner_b",
            )
            partner_ids.append(p2)

            bc1 = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'BC1', 'BC1', 'Riyadh') RETURNING id",
                t_c,
            )
            bc2 = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'BC2', 'BC2', 'Jeddah') RETURNING id",
                t_c,
            )
            existing_int = await app_conn.fetchrow(
                """
                INSERT INTO public.integrations (tenant_id, source_id, is_active)
                VALUES ($1, $2, true)
                RETURNING id, created_at
                """,
                t_c, p2,
            )
            await app_conn.execute(
                """
                INSERT INTO public.branch_partner_mappings (tenant_id, branch_id, delivery_partner_id, external_store_id, is_active)
                VALUES
                    ($1, $2, $4, $5, true),
                    ($1, $3, $4, $6, false)
                """,
                t_c, bc1, bc2, p2, f"s4c1-{tag}", f"s4c2-{tag}",
            )

        pre_report = await inspect_bpm_backfill(migrator_url=mig_dsn, app_url=app_dsn)
        assert pre_report["match_count_summary"]["match_count_1"] >= 1
        assert pre_report["pre_003_readiness_query"]["ready_for_003"] is True

        proc = _run_alembic_step(["upgrade", REV_003], mig_dsn)
        assert proc.returncode == 0, proc.stdout + proc.stderr

        await _assert_003_contract_invariants(mig_conn)

        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            ints_c = await app_conn.fetch(
                "SELECT id, created_at FROM public.integrations WHERE tenant_id = $1 AND source_id = $2",
                t_c, p2,
            )
            assert len(ints_c) == 1
            assert ints_c[0]["id"] == existing_int["id"]
            assert ints_c[0]["created_at"] == existing_int["created_at"]

            bpms_c = await app_conn.fetch(
                "SELECT branch_id, integration_id FROM public.branch_partner_mappings WHERE tenant_id = $1",
                t_c,
            )
            assert len(bpms_c) == 2
            assert {r["integration_id"] for r in bpms_c} == {existing_int["id"]}
    finally:
        await _cleanup_synthetic_rows(admin_conn, tenant_ids, partner_ids)
        await app_conn.close()
        await mig_conn.close()
        await admin_conn.close()


# =============================================================================
# Scenarios 3 & 4: match_count > 1 Failure Preserving 002 -> Valid Override -> 003 Success
# =============================================================================


@pytest.mark.asyncio
async def test_slice4_003_scenario3_and_4_match_count_gt_1_fails_003_keeps_002_then_valid_override_succeeds():
    """
    Scenarios 3 & 4:
    1. Pair D (T_D, P1) has match_count = 2 (`I_d1`, `I_d2`) with 2 BPM rows (`bpm_d1`, `bpm_d2`)
       and 0 overrides, PLUS companion Pair E (T_E, P1) with match_count = 0 (`bpm_e1`).
    2. Running `alembic upgrade 8b9c0d1e2f03` MUST FAIL cleanly at Validate Gate:
       - `alembic_version` remains `7a8b9c0d1e02` (002 stays committed).
       - `migration_bpm_integration_overrides` stays intact.
       - Companion Pair E rolls back atomically (0 leaked integrations, `integration_id IS NULL`).
       - 0 `migration_backfill_active` policies remain.
    3. Verifies negative F-02 composite FKs AND partial override (1 of 2 rows) STILL aborting 003.
    4. Inserts complete valid overrides (`bpm_d1 -> I_d1`, `bpm_d2 -> I_d2`) -> Readiness `True`
       -> `alembic upgrade 8b9c0d1e2f03` succeeds and honors BOTH distinct target integrations.
    """
    mig_dsn = _require_dsn("ALEMBIC_DATABASE_URL", {"ordura_migrator"})
    app_dsn = _require_dsn("APP_DATABASE_URL", {"ordura_app"})
    await _ensure_at_revision_002(mig_dsn)

    app_conn = await _connect_guarded("APP_DATABASE_URL", "ordura_app")
    mig_conn = await _connect_guarded("ALEMBIC_DATABASE_URL", "ordura_migrator")
    admin_conn = await _connect_admin_destructive("slice4_scenario3_4_cleanup")
    tag = uuid.uuid4().hex[:8]
    tenant_ids: list[uuid.UUID] = []
    partner_ids: list[uuid.UUID] = []

    try:
        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            t_d = await app_conn.fetchval(
                "INSERT INTO public.tenants (name, slug) VALUES ($1, $2) RETURNING id",
                f"S4GT1 D {tag}", f"s4gt1-d-{tag}",
            )
            t_e = await app_conn.fetchval(
                "INSERT INTO public.tenants (name, slug) VALUES ($1, $2) RETURNING id",
                f"S4COMP E {tag}", f"s4comp-e-{tag}",
            )
            tenant_ids.extend([t_d, t_e])

            p1 = await app_conn.fetchval(
                "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, $3) RETURNING id",
                f"S4 PartnerD {tag}", f"s4_pd_{tag}", "mock_partner_a",
            )
            p_other = await app_conn.fetchval(
                "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, $3) RETURNING id",
                f"S4 PartnerOther {tag}", f"s4_po_{tag}", "mock_partner_b",
            )
            partner_ids.extend([p1, p_other])

            bd1 = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'BD1', 'BD1', 'Riyadh') RETURNING id",
                t_d,
            )
            bd2 = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'BD2', 'BD2', 'Jeddah') RETURNING id",
                t_d,
            )
            be1 = await app_conn.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'BE1', 'BE1', 'Dammam') RETURNING id",
                t_e,
            )

            # Pair D: 2 pre-existing integrations (match_count = 2) + unrelated integration on p_other for F-02 negative FK #2
            i_d1 = await app_conn.fetchval(
                "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
                t_d, p1,
            )
            i_d2 = await app_conn.fetchval(
                "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
                t_d, p1,
            )
            i_other_source = await app_conn.fetchval(
                "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
                t_d, p_other,
            )
            bpm_d1 = await app_conn.fetchval(
                """
                INSERT INTO public.branch_partner_mappings (tenant_id, branch_id, delivery_partner_id, external_store_id, is_active)
                VALUES ($1, $2, $3, $4, true)
                RETURNING id
                """,
                t_d, bd1, p1, f"s4d1-{tag}",
            )
            bpm_d2 = await app_conn.fetchval(
                """
                INSERT INTO public.branch_partner_mappings (tenant_id, branch_id, delivery_partner_id, external_store_id, is_active)
                VALUES ($1, $2, $3, $4, false)
                RETURNING id
                """,
                t_d, bd2, p1, f"s4d2-{tag}",
            )

            # Companion Pair E: match_count = 0 (must roll back cleanly when 003 aborts!)
            bpm_e1 = await app_conn.fetchval(
                """
                INSERT INTO public.branch_partner_mappings (tenant_id, branch_id, delivery_partner_id, external_store_id, is_active)
                VALUES ($1, $2, $3, $4, true)
                RETURNING id
                """,
                t_e, be1, p1, f"s4e1-{tag}",
            )

        # Pre-check reports ready_for_003 == False (2 unresolved rows)
        pre_fail_report = await inspect_bpm_backfill(migrator_url=mig_dsn, app_url=app_dsn)
        assert pre_fail_report["match_count_summary"]["match_count_gt_1"] >= 1
        assert pre_fail_report["pre_003_readiness_query"]["checks"]["unresolved_ambiguous_bpm_count"] == 2
        assert pre_fail_report["pre_003_readiness_query"]["ready_for_003"] is False

        # Scenario 3: 003 MUST fail cleanly while 002 remains committed!
        fail_proc = _run_alembic_step(["upgrade", REV_003], mig_dsn)
        fail_out = fail_proc.stdout + "\n" + fail_proc.stderr
        assert fail_proc.returncode != 0
        assert "003 VALIDATE GATE FAILED: 2 branch_partner_mappings row(s) still have integration_id IS NULL" in fail_out

        # Confirm 002 stays committed + atomic rollback of companion Pair E + 0 backfill policies
        assert await _get_current_revision(mig_conn) == REV_002
        assert (
            await mig_conn.fetchval(
                "SELECT to_regclass('public.migration_bpm_integration_overrides') IS NOT NULL"
            )
            is True
        )
        assert (
            await mig_conn.fetchval(
                """
                SELECT COUNT(*) FROM pg_catalog.pg_policies
                WHERE schemaname = 'public'
                  AND (COALESCE(qual, '') LIKE '%migration_backfill_active%'
                       OR COALESCE(with_check, '') LIKE '%migration_backfill_active%')
                """
            )
            == 0
        )
        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            null_check = await app_conn.fetch(
                "SELECT id, integration_id FROM public.branch_partner_mappings WHERE id = ANY($1::uuid[])",
                [bpm_d1, bpm_d2, bpm_e1],
            )
            assert len(null_check) == 3
            assert all(r["integration_id"] is None for r in null_check)
            leaked_e_ints = await app_conn.fetchval(
                "SELECT COUNT(*) FROM public.integrations WHERE tenant_id = $1",
                t_e,
            )
            assert leaked_e_ints == 0

        # Scenario 4a: Negative F-02 composite FK checks before valid insertion
        with pytest.raises(asyncpg.ForeignKeyViolationError) as fk1_exc:
            await mig_conn.execute(
                """
                INSERT INTO public.migration_bpm_integration_overrides
                    (bpm_id, tenant_id, source_id, target_integration_id, reviewed_by)
                VALUES ($1, $2, $3, $4, 'slice4_reviewer')
                """,
                bpm_d1, t_e, p1, i_d1,
            )
        assert fk1_exc.value.constraint_name == "fk_mig_override_bpm_identity"

        with pytest.raises(asyncpg.ForeignKeyViolationError) as fk2_exc:
            await mig_conn.execute(
                """
                INSERT INTO public.migration_bpm_integration_overrides
                    (bpm_id, tenant_id, source_id, target_integration_id, reviewed_by)
                VALUES ($1, $2, $3, $4, 'slice4_reviewer')
                """,
                bpm_d1, t_d, p1, i_other_source,
            )
        assert fk2_exc.value.constraint_name == "fk_mig_override_target_integration"

        # Scenario 4b: Partial override (1 of 2 rows) STILL aborts 003 cleanly
        await mig_conn.execute(
            """
            INSERT INTO public.migration_bpm_integration_overrides
                (bpm_id, tenant_id, source_id, target_integration_id, reviewed_by)
            VALUES ($1, $2, $3, $4, 'slice4_reviewer')
            """,
            bpm_d1, t_d, p1, i_d1,
        )
        partial_report = await inspect_bpm_backfill(migrator_url=mig_dsn, app_url=app_dsn)
        assert partial_report["pre_003_readiness_query"]["checks"]["unresolved_ambiguous_bpm_count"] == 1
        assert partial_report["pre_003_readiness_query"]["ready_for_003"] is False

        partial_proc = _run_alembic_step(["upgrade", REV_003], mig_dsn)
        assert partial_proc.returncode != 0
        assert "1 branch_partner_mappings row(s) still have integration_id IS NULL" in (
            partial_proc.stdout + partial_proc.stderr
        )
        assert await _get_current_revision(mig_conn) == REV_002

        # Scenario 4c: Insert second valid override targeting distinct `i_d2` -> ready_for_003 == True -> 003 succeeds!
        await mig_conn.execute(
            """
            INSERT INTO public.migration_bpm_integration_overrides
                (bpm_id, tenant_id, source_id, target_integration_id, reviewed_by)
            VALUES ($1, $2, $3, $4, 'slice4_reviewer')
            """,
            bpm_d2, t_d, p1, i_d2,
        )
        ready_report = await inspect_bpm_backfill(migrator_url=mig_dsn, app_url=app_dsn)
        assert ready_report["pre_003_readiness_query"]["checks"]["unresolved_ambiguous_bpm_count"] == 0
        assert ready_report["pre_003_readiness_query"]["ready_for_003"] is True

        ok_proc = _run_alembic_step(["upgrade", REV_003], mig_dsn)
        assert ok_proc.returncode == 0, ok_proc.stdout + ok_proc.stderr

        await _assert_003_contract_invariants(mig_conn)

        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            resolved_d = {
                r["id"]: r["integration_id"]
                for r in await app_conn.fetch(
                    "SELECT id, integration_id FROM public.branch_partner_mappings WHERE id = ANY($1::uuid[])",
                    [bpm_d1, bpm_d2],
                )
            }
            assert resolved_d[bpm_d1] == i_d1
            assert resolved_d[bpm_d2] == i_d2

            ints_e = await app_conn.fetch(
                "SELECT id, is_active FROM public.integrations WHERE tenant_id = $1 AND source_id = $2",
                t_e, p1,
            )
            assert len(ints_e) == 1 and ints_e[0]["is_active"] is True
            bpm_e_int = await app_conn.fetchval(
                "SELECT integration_id FROM public.branch_partner_mappings WHERE id = $1",
                bpm_e1,
            )
            assert bpm_e_int == ints_e[0]["id"]
    finally:
        await _cleanup_synthetic_rows(admin_conn, tenant_ids, partner_ids)
        await app_conn.close()
        await mig_conn.close()
        await admin_conn.close()


# =============================================================================
# F-13: delivery_partners Temporary SELECT-Only Backfill Policy GUC Gate Proof
# =============================================================================


@pytest.mark.asyncio
async def test_slice4_f13_delivery_partners_backfill_select_policy_guc_gate():
    """
    F-13 Verification:
    - Under normal state (no backfill policy): `ordura_migrator` sees 0 rows in
      `public.delivery_partners` under FORCE RLS even when `ordura.migration_backfill_active = 'true'`.
    - Inside a rolled-back transaction creating the exact temporary `dp_migrator_backfill_select_rls`
      (`FOR SELECT TO ordura_migrator USING (current_setting('ordura.migration_backfill_active', true) = 'true')`):
      1. GUC absent/unset -> `ordura_migrator` sees 0 rows.
      2. GUC = `'false'` -> `ordura_migrator` sees 0 rows.
      3. GUC = `'true'` -> `ordura_migrator` CAN read the seeded `delivery_partners` row (required for
         FK validation in `003 downgrade()`), while `INSERT` remains blocked by RLS (`FOR SELECT` only).
    - After rollback/drop: policy disappears completely and `ordura_migrator` again sees 0 rows.
    """
    app_conn = await _connect_guarded("APP_DATABASE_URL", "ordura_app")
    mig_conn = await _connect_guarded("ALEMBIC_DATABASE_URL", "ordura_migrator")
    admin_conn = await _connect_admin_destructive("slice4_f13_dp_policy_guc_cleanup")
    tag = uuid.uuid4().hex[:8]
    partner_ids: list[uuid.UUID] = []

    try:
        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            p_f13 = await app_conn.fetchval(
                "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, $3) RETURNING id",
                f"F13 Partner {tag}",
                f"f13_partner_{tag}",
                "mock_partner_a",
            )
            partner_ids.append(p_f13)

        # 1. Baseline without temporary policy: ordura_migrator sees 0 rows regardless of GUC
        async with mig_conn.transaction():
            assert (
                await mig_conn.fetchval("SELECT COUNT(*) FROM public.delivery_partners WHERE id = $1", p_f13)
                == 0
            )
            await mig_conn.execute("SELECT pg_catalog.set_config('ordura.migration_backfill_active', 'true', true)")
            assert (
                await mig_conn.fetchval("SELECT COUNT(*) FROM public.delivery_partners WHERE id = $1", p_f13)
                == 0
            )

        # 2. Temporary dp_migrator_backfill_select_rls inside a strictly rolled-back transaction
        tx = mig_conn.transaction()
        await tx.start()
        try:
            await mig_conn.execute(
                """
                CREATE POLICY dp_migrator_backfill_select_rls ON public.delivery_partners
                FOR SELECT TO ordura_migrator
                USING (pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true')
                """
            )

            # Negative case A: GUC absent -> 0 rows visible
            assert (
                await mig_conn.fetchval("SELECT COUNT(*) FROM public.delivery_partners WHERE id = $1", p_f13)
                == 0
            )

            # Negative case B: GUC = 'false' -> 0 rows visible
            await mig_conn.execute("SELECT pg_catalog.set_config('ordura.migration_backfill_active', 'false', true)")
            assert (
                await mig_conn.fetchval("SELECT COUNT(*) FROM public.delivery_partners WHERE id = $1", p_f13)
                == 0
            )

            # Positive case: GUC = 'true' -> seeded row visible for FK validation
            await mig_conn.execute("SELECT pg_catalog.set_config('ordura.migration_backfill_active', 'true', true)")
            visible_id = await mig_conn.fetchval(
                "SELECT id FROM public.delivery_partners WHERE id = $1", p_f13
            )
            assert visible_id == p_f13

            # Least-privilege proof: FOR SELECT policy MUST NOT permit INSERT by ordura_migrator
            sp = mig_conn.transaction()
            await sp.start()
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await mig_conn.execute(
                        """
                        INSERT INTO public.delivery_partners (name, code, adapter_name)
                        VALUES ($1, $2, 'mock_partner_a')
                        """,
                        f"F13 Forbidden {tag}",
                        f"f13_forbidden_{tag}",
                    )
            finally:
                await sp.rollback()
        finally:
            await tx.rollback()

        # 3. Verify policy disappeared after rollback and ordura_migrator again sees 0 rows
        remaining = await mig_conn.fetchval(
            """
            SELECT COUNT(*) FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND tablename = 'delivery_partners'
              AND (policyname = 'dp_migrator_backfill_select_rls' OR 'ordura_migrator' = ANY(roles))
            """
        )
        assert remaining == 0
        async with mig_conn.transaction():
            await mig_conn.execute("SELECT pg_catalog.set_config('ordura.migration_backfill_active', 'true', true)")
            assert (
                await mig_conn.fetchval("SELECT COUNT(*) FROM public.delivery_partners WHERE id = $1", p_f13)
                == 0
            )
    finally:
        await _cleanup_synthetic_rows(admin_conn, [], partner_ids)
        await app_conn.close()
        await mig_conn.close()
        await admin_conn.close()
