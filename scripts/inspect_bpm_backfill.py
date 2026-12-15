"""
Read-Only Pre-003 Branch Partner Mappings Inspection & Readiness Gate (`F-01`, `F-02`).

Executes strictly between `alembic upgrade <rev_002>` and `alembic upgrade <rev_003>`
inside `BEGIN TRANSACTION READ ONLY` against the isolated PostgreSQL instance (`port != 5432`,
default `15432`) protected by `tests.db_guard`.

Why two read-only non-superuser connections are used (zero SUPERUSER, zero RLS bypass):
1. `ordura_migrator` (`READ ONLY`): verifies `alembic_version == <rev_002>`, reads
   `public.migration_bpm_integration_overrides` (which is `GRANT = NONE` for `ordura_app`),
   and confirms `0` dangling `migration_backfill_active` policies exist.
2. `ordura_app` (`READ ONLY` + `SET LOCAL ordura.is_platform_admin = 'true'`): reads
   `branch_partner_mappings`, `integrations`, `tenants`, `branches`, and `delivery_partners`
   under active `FORCE RLS` without creating any temporary migrator RLS bypass policy.

Reports:
- Exact `DISTINCT (tenant_id, source_id = delivery_partner_id)` pair breakdown (`match_count = 0`,
  `match_count = 1`, `match_count > 1`) and proposed deterministic backfill actions.
- All ambiguous (`match_count > 1`) BPM rows, candidate integrations, and registered overrides.
- Complete **Pre-003 Readiness Query** result (`ready_for_003: true/false`) checking:
  1. Unresolved `match_count > 1` rows without a valid override (`== 0`)
  2. Invalid/mismatched overrides (`== 0`)
  3. Blank `external_store_id` rows (`== 0`)
  4. Post-resolution duplicate `(resolved_integration_id, external_store_id)` pairs (`== 0`)
"""

import asyncio
from collections import defaultdict
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

import asyncpg

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tests.db_guard import (
    assert_safe_live_db,
    assert_safe_test_db_url,
    get_expected_isolated_port,
)

EXPECTED_REV_002 = "7a8b9c0d1e02"


def _normalize_dsn(url: str) -> str:
    return url.strip().replace("postgresql+asyncpg://", "postgresql://", 1)


def _require_env(name: str) -> str:
    val = os.environ.get(name, "").strip()
    if not val:
        raise RuntimeError(
            f"FAIL-CLOSED INSPECT: Required environment variable '{name}' is missing or empty."
        )
    return val


async def inspect_bpm_backfill(
    *,
    migrator_url: Optional[str] = None,
    app_url: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Runs the read-only BPM backfill inspection and Pre-003 Readiness Gate.
    Never mutates any row or schema object.
    """
    expected_port = get_expected_isolated_port()

    mig_dsn = _normalize_dsn(migrator_url or _require_env("ALEMBIC_DATABASE_URL"))
    app_dsn = _normalize_dsn(app_url or _require_env("APP_DATABASE_URL"))

    target_db_mig = assert_safe_test_db_url(
        mig_dsn,
        scope="functional",
        expected_port=expected_port,
        allowed_users={"ordura_migrator"},
    )
    target_db_app = assert_safe_test_db_url(
        app_dsn,
        scope="functional",
        expected_port=expected_port,
        allowed_users={"ordura_app"},
    )
    if target_db_mig != target_db_app:
        raise RuntimeError(
            f"FAIL-CLOSED INSPECT: Database mismatch between migrator ('{target_db_mig}') "
            f"and app ('{target_db_app}')."
        )

    # 1. Read migration state & overrides via `ordura_migrator` in READ ONLY transaction
    mig_conn = await asyncpg.connect(mig_dsn, timeout=10)
    try:
        mig_id = await assert_safe_live_db(
            mig_conn,
            scope="functional",
            expected_port=expected_port,
            allowed_users={"ordura_migrator"},
            allowed_current_users={"ordura_migrator"},
        )
        async with mig_conn.transaction(readonly=True):
            alembic_version = await mig_conn.fetchval(
                "SELECT version_num FROM public.alembic_version LIMIT 1"
            )
            overrides_table_exists = await mig_conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public'
                      AND c.relname = 'migration_bpm_integration_overrides'
                      AND c.relkind = 'r'
                )
                """
            )
            dangling_backfill_policies = await mig_conn.fetchval(
                """
                SELECT COUNT(*)
                FROM pg_catalog.pg_policies
                WHERE schemaname = 'public'
                  AND (
                      COALESCE(qual, '') LIKE '%migration_backfill_active%'
                      OR COALESCE(with_check, '') LIKE '%migration_backfill_active%'
                  )
                """
            )
            override_rows: List[Dict[str, Any]] = []
            if overrides_table_exists:
                rows = await mig_conn.fetch(
                    """
                    SELECT bpm_id::text AS bpm_id,
                           tenant_id::text AS tenant_id,
                           source_id::text AS source_id,
                           target_integration_id::text AS target_integration_id,
                           reviewed_by,
                           created_at
                    FROM public.migration_bpm_integration_overrides
                    ORDER BY created_at, bpm_id
                    """
                )
                override_rows = [dict(r) for r in rows]
    finally:
        await mig_conn.close()

    # 2. Read BPM & Integrations under FORCE RLS via `ordura_app` (platform admin) in READ ONLY tx
    app_conn = await asyncpg.connect(app_dsn, timeout=10)
    try:
        app_id = await assert_safe_live_db(
            app_conn,
            scope="functional",
            expected_port=expected_port,
            allowed_users={"ordura_app"},
            allowed_current_users={"ordura_app"},
        )
        async with app_conn.transaction(readonly=True):
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)"
            )
            bpm_rows = [
                dict(r)
                for r in await app_conn.fetch(
                    """
                    SELECT bpm.id::text AS bpm_id,
                           bpm.tenant_id::text AS tenant_id,
                           t.slug AS tenant_slug,
                           bpm.branch_id::text AS branch_id,
                           b.code AS branch_code,
                           bpm.delivery_partner_id::text AS source_id,
                           dp.code AS source_code,
                           bpm.integration_id::text AS integration_id,
                           bpm.external_store_id,
                           bpm.is_active
                    FROM public.branch_partner_mappings bpm
                    JOIN public.tenants t ON t.id = bpm.tenant_id
                    JOIN public.branches b ON b.id = bpm.branch_id
                    JOIN public.delivery_partners dp ON dp.id = bpm.delivery_partner_id
                    ORDER BY bpm.tenant_id, bpm.delivery_partner_id, bpm.id
                    """
                )
            ]
            integration_rows = [
                dict(r)
                for r in await app_conn.fetch(
                    """
                    SELECT id::text AS integration_id,
                           tenant_id::text AS tenant_id,
                           source_id::text AS source_id,
                           is_active,
                           created_at
                    FROM public.integrations
                    ORDER BY tenant_id, source_id, created_at, id
                    """
                )
            ]
    finally:
        await app_conn.close()

    # 3. Deterministic pair analysis & Pre-003 Readiness evaluation
    integrations_by_pair: Dict[tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    integration_by_id: Dict[str, Dict[str, Any]] = {}
    for integ in integration_rows:
        pair = (integ["tenant_id"], integ["source_id"])
        integrations_by_pair[pair].append(integ)
        integration_by_id[integ["integration_id"]] = integ

    overrides_by_bpm_id: Dict[str, Dict[str, Any]] = {
        ov["bpm_id"]: ov for ov in override_rows
    }

    pending_bpms = [r for r in bpm_rows if r["integration_id"] is None]
    bpms_by_pair: Dict[tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for row in pending_bpms:
        bpms_by_pair[(row["tenant_id"], row["source_id"])].append(row)

    pair_summaries: List[Dict[str, Any]] = []
    ambiguous_without_override: List[Dict[str, Any]] = []
    invalid_overrides: List[Dict[str, Any]] = []
    blank_external_store_ids: List[Dict[str, Any]] = []

    # Resolved `(target_key, external_store_id)` to detect post-003 uq_bpm_integration_store collisions.
    # For match_count == 0, all BPMs of the same `(tenant_id, source_id)` resolve to one synthetic key.
    resolved_store_occurrences: Dict[tuple[str, str], List[str]] = defaultdict(list)

    for row in bpm_rows:
        ext_store = row["external_store_id"] or ""
        if ext_store.strip() == "":
            blank_external_store_ids.append(
                {"bpm_id": row["bpm_id"], "tenant_id": row["tenant_id"], "source_id": row["source_id"]}
            )
        if row["integration_id"] is not None:
            resolved_store_occurrences[(row["integration_id"], ext_store)].append(row["bpm_id"])

    match_count_buckets = {"match_count_0": 0, "match_count_1": 0, "match_count_gt_1": 0}

    for (tenant_id, source_id), group in sorted(bpms_by_pair.items()):
        candidates = integrations_by_pair.get((tenant_id, source_id), [])
        match_count = len(candidates)
        any_active = any(bool(g["is_active"]) for g in group)

        if match_count == 0:
            match_count_buckets["match_count_0"] += 1
            proposed_action = (
                f"CREATE_SINGLE_INTEGRATION(is_active={any_active}) "
                f"AND LINK {len(group)} BPM row(s)"
            )
            synthetic_key = f"NEW_INTEGRATION::{tenant_id}::{source_id}"
            for g in group:
                resolved_store_occurrences[(synthetic_key, g["external_store_id"])].append(g["bpm_id"])
        elif match_count == 1:
            match_count_buckets["match_count_1"] += 1
            target_id = candidates[0]["integration_id"]
            proposed_action = f"LINK_EXISTING_INTEGRATION({target_id}) TO {len(group)} BPM row(s)"
            for g in group:
                resolved_store_occurrences[(target_id, g["external_store_id"])].append(g["bpm_id"])
        else:
            match_count_buckets["match_count_gt_1"] += 1
            proposed_action = "REQUIRE_EXPLICIT_OVERRIDES_PER_BPM_ROW"
            for g in group:
                ov = overrides_by_bpm_id.get(g["bpm_id"])
                if ov is None:
                    ambiguous_without_override.append(
                        {
                            "bpm_id": g["bpm_id"],
                            "tenant_id": tenant_id,
                            "source_id": source_id,
                            "branch_code": g["branch_code"],
                            "external_store_id": g["external_store_id"],
                            "candidate_integration_ids": [c["integration_id"] for c in candidates],
                        }
                    )
                else:
                    target = integration_by_id.get(ov["target_integration_id"])
                    if (
                        target is None
                        or target["tenant_id"] != tenant_id
                        or target["source_id"] != source_id
                    ):
                        invalid_overrides.append(
                            {
                                "bpm_id": g["bpm_id"],
                                "override_target_integration_id": ov["target_integration_id"],
                                "reason": "TARGET_INTEGRATION_TENANT_OR_SOURCE_MISMATCH",
                            }
                        )
                    else:
                        resolved_store_occurrences[
                            (ov["target_integration_id"], g["external_store_id"])
                        ].append(g["bpm_id"])

        pair_summaries.append(
            {
                "tenant_id": tenant_id,
                "tenant_slug": group[0]["tenant_slug"],
                "source_id": source_id,
                "source_code": group[0]["source_code"],
                "pending_bpm_count": len(group),
                "bool_or_is_active": any_active,
                "match_count": match_count,
                "candidate_integration_ids": [c["integration_id"] for c in candidates],
                "proposed_action": proposed_action,
            }
        )

    duplicate_resolved_stores = [
        {
            "resolved_integration_key": key[0],
            "external_store_id": key[1],
            "bpm_ids": bpm_ids,
        }
        for key, bpm_ids in sorted(resolved_store_occurrences.items())
        if len(bpm_ids) > 1
    ]

    readiness_checks = {
        "alembic_version_is_002": alembic_version == EXPECTED_REV_002,
        "overrides_table_exists": bool(overrides_table_exists),
        "dangling_backfill_policies_count": int(dangling_backfill_policies),
        "unresolved_ambiguous_bpm_count": len(ambiguous_without_override),
        "invalid_overrides_count": len(invalid_overrides),
        "blank_external_store_id_count": len(blank_external_store_ids),
        "duplicate_resolved_store_count": len(duplicate_resolved_stores),
    }

    ready_for_003 = (
        readiness_checks["alembic_version_is_002"]
        and readiness_checks["overrides_table_exists"]
        and readiness_checks["dangling_backfill_policies_count"] == 0
        and readiness_checks["unresolved_ambiguous_bpm_count"] == 0
        and readiness_checks["invalid_overrides_count"] == 0
        and readiness_checks["blank_external_store_id_count"] == 0
        and readiness_checks["duplicate_resolved_store_count"] == 0
    )

    return {
        "database": mig_id.database,
        "port": mig_id.server_port,
        "migrator_identity": {
            "session_user": mig_id.session_user,
            "current_user": mig_id.current_user,
        },
        "app_identity": {
            "session_user": app_id.session_user,
            "current_user": app_id.current_user,
        },
        "alembic_version": alembic_version,
        "total_bpm_rows": len(bpm_rows),
        "pending_bpm_rows_null_integration": len(pending_bpms),
        "total_existing_integrations": len(integration_rows),
        "registered_overrides_count": len(override_rows),
        "registered_overrides": override_rows,
        "match_count_summary": match_count_buckets,
        "distinct_pair_analysis": pair_summaries,
        "ambiguous_bpm_without_override": ambiguous_without_override,
        "invalid_overrides": invalid_overrides,
        "blank_external_store_ids": blank_external_store_ids,
        "duplicate_resolved_stores": duplicate_resolved_stores,
        "pre_003_readiness_query": {
            "checks": readiness_checks,
            "ready_for_003": ready_for_003,
        },
    }


def main() -> None:
    report = asyncio.run(inspect_bpm_backfill())
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
