"""
ORDURA Phase 1 (Slice 5) Post-Migration 003 Security, ACL, Isolation & Quarantine Suite.

Proves live against the REAL `Migration 002 + 003` (`8b9c0d1e2f03`) schema on the isolated
PostgreSQL 18.4 instance (`127.0.0.1:15432`, `ordura_test` protected by `tests.db_guard`):
- `AC-DB-01`: Complete Post-003 Ownership, Category Function Ownership (`F-06 / v1.4`),
  Separated 3-Layer ACL (`F-03`), `aclexplode` Zero `PUBLIC EXECUTE` (`F-05`), and future
  `CREATE OR REPLACE FUNCTION` via `SET LOCAL ROLE`.
- `AC-DB-02`: Role & Bidirectional `SET ROLE` Isolation + Post-Commit `CREATE` Denial.
- `AC-DB-03`: Full `pg_temp.orders` & `pg_temp.clock_timestamp()` Hijacking Resistance across
  all 4 real `SECURITY DEFINER` functions AND real triggers.
- `AC-DB-04`: Complete `T45` Order Core Protection Matrix (all 3 worker roles x 4 DML verbs x
  3 Order Core tables = 36 denials + `ordura_app` read-only RLS + write denial).
- `AC-DB-10`: Physical Quarantine of `partner_api_credentials` (`ENABLE + FORCE RLS`, 0 policies,
  `GRANT = NONE` for `PUBLIC` and all 6 non-migrator roles, live denial across runtime roles).

Strictly respects all immutability triggers (`Decision 1-B`): NEVER uses
`session_replication_role = 'replica'` and NEVER disables triggers.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from typing import Dict, Tuple
import uuid

import asyncpg
import pytest

from tests.db_guard import (
    assert_destructive_ops_allowed,
    assert_safe_live_db,
    assert_safe_test_db_url,
    get_expected_isolated_port,
)
from tests.s1_catalog_compare import ALLOWED_RETAINED_DEFAULT_ACL_ENTRIES
from tests.test_phase1_slice3_pre003_gate import (
    EXPECTED_PUBLIC_FUNCTIONS_002,
    validate_public_function_inventory,
)

# Exact Path A bootstrap global function default ACL entry (owner-only EXECUTE for `postgres`)
OPTIONAL_BOOTSTRAP_DEFAULT_ACL_ENTRIES: Dict[Tuple[str, str, str], frozenset[str]] = {
    ("postgres", "<GLOBAL>", "f"): frozenset({"{postgres=X/postgres}"}),
}


def validate_pg_default_acl_catalog(default_acl_rows: list[dict]) -> None:
    """
    Fail-closed validator for `pg_catalog.pg_default_acl` aligned strictly with `F-11`:
    - Separates default function privileges (`objtype='f'`, `schema_name='<GLOBAL>'`) from any
      other default ACL entries (`r`, `S`, `T`, `n`, or schema-scoped entries) and rejects any
      non-function or schema-scoped `pg_default_acl` entry.
    - Requires ALL 3 mandatory `F-11` roles (`ordura_migrator`, `ordura_definer_order_core`,
      `ordura_definer_releaser`) to exist with strictly owner-only default `EXECUTE` ACLs
      (`{<role>=X/<role>}` and `aclexplode == [(role, 'EXECUTE', False)]`).
    - Permits ONLY the optional Path A bootstrap entry `('postgres', '<GLOBAL>', 'f')` if and
      only if it is likewise strictly owner-only (`{postgres=X/postgres}`).
    - Rejects ANY unexpected role, ANY missing `F-11` role, ANY non-owner grantee (even if
      neither `PUBLIC` nor `ordura_app`, e.g., `ordura_worker_apply`), ANY non-`EXECUTE`
      privilege, or ANY `is_grantable=True` grant option.
    """
    observed_by_key: Dict[Tuple[str, str, str], dict] = {}
    for row in default_acl_rows:
        defrole = str(row["defrole"])
        schema_name = str(row["schema_name"])
        objtype = str(row["objtype"])
        key = (defrole, schema_name, objtype)

        assert key not in observed_by_key, f"Duplicate pg_default_acl entry: {key}"
        observed_by_key[key] = row

        # Strictly separate global function default ACLs from all other object types / schemas
        assert objtype == "f" and schema_name == "<GLOBAL>", (
            f"Unexpected non-function or schema-scoped pg_default_acl entry: {row}"
        )

        allowed_acl_texts = ALLOWED_RETAINED_DEFAULT_ACL_ENTRIES.get(
            key
        ) or OPTIONAL_BOOTSTRAP_DEFAULT_ACL_ENTRIES.get(key)
        assert allowed_acl_texts is not None, (
            f"Unexpected role in pg_default_acl (F-11 fail-closed): {row}"
        )

        acl_text = str(row["acl_text"])
        assert acl_text in allowed_acl_texts, (
            f"Unauthorized default function ACL for {defrole}: expected one of "
            f"{sorted(allowed_acl_texts)}, got {acl_text!r}"
        )

        exploded = row["exploded_acl"]
        expected_exploded = [
            {
                "grantee": defrole,
                "privilege_type": "EXECUTE",
                "is_grantable": False,
            }
        ]
        assert exploded == expected_exploded, (
            f"Default function EXECUTE ACL for {defrole} MUST be owner-only with zero extra "
            f"grantees/privileges/grant options; expected {expected_exploded}, got {exploded}"
        )

    missing_f11_keys = set(ALLOWED_RETAINED_DEFAULT_ACL_ENTRIES.keys()) - set(observed_by_key.keys())
    assert not missing_f11_keys, (
        f"Missing mandatory F-11 pg_default_acl entries: {sorted(missing_f11_keys)}"
    )

REV_003 = "8b9c0d1e2f03"

ALL_18_APP_TABLES = frozenset(
    {
        "tenants",
        "branches",
        "users",
        "user_branch_assignments",
        "delivery_partners",
        "partner_api_credentials",
        "integrations",
        "branch_partner_mappings",
        "security_audit_logs",
        "source_status_mapping_versions",
        "source_status_mapping_entries",
        "source_configs",
        "raw_events",
        "processing_jobs",
        "job_attempt_history",
        "orders",
        "order_items",
        "order_status_history",
    }
)

RUNTIME_ROLES: Tuple[Tuple[str, str], ...] = (
    ("APP_DATABASE_URL", "ordura_app"),
    ("WORKER_QUEUE_DATABASE_URL", "ordura_worker_queue"),
    ("WORKER_PARSE_DATABASE_URL", "ordura_worker_parse"),
    ("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply"),
)

WORKER_ROLES: Tuple[Tuple[str, str], ...] = (
    ("WORKER_QUEUE_DATABASE_URL", "ordura_worker_queue"),
    ("WORKER_PARSE_DATABASE_URL", "ordura_worker_parse"),
    ("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply"),
)

ALL_NON_MIGRATOR_ROLES = frozenset(
    {
        "ordura_app",
        "ordura_worker_queue",
        "ordura_worker_parse",
        "ordura_worker_apply",
        "ordura_definer_order_core",
        "ordura_definer_releaser",
    }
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


async def _seed_tenant_branch_partner_integration(app_conn: asyncpg.Connection) -> dict:
    """Seeds an isolated tenant, branch, partner, integration, and BPM under platform admin."""
    await assert_destructive_ops_allowed(
        app_conn,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users={"ordura_app"},
        allowed_current_users={"ordura_app"},
        operation="slice5_security_seed_entity",
    )
    tag = uuid.uuid4().hex[:8]
    async with app_conn.transaction():
        await app_conn.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
        tenant_id = await app_conn.fetchval(
            "INSERT INTO public.tenants (name, slug) VALUES ($1, $2) RETURNING id",
            f"S5Sec Tenant {tag}",
            f"s5sec-tenant-{tag}",
        )
        branch_id = await app_conn.fetchval(
            "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'Main', $2, 'Riyadh') RETURNING id",
            tenant_id,
            f"B-{tag[:4]}",
        )
        partner_id = await app_conn.fetchval(
            "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, 'mock_partner_a') RETURNING id",
            f"S5Sec Partner {tag}",
            f"s5sec_partner_{tag}",
        )
        integration_id = await app_conn.fetchval(
            "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
            tenant_id,
            partner_id,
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
            f"s5sec-store-{tag}",
        )
    return {
        "tag": tag,
        "tenant_id": tenant_id,
        "branch_id": branch_id,
        "partner_id": partner_id,
        "integration_id": integration_id,
        "bpm_id": bpm_id,
    }


# =============================================================================
# AC-DB-01: Post-003 Ownership, F-06 Full Signatures, F-03 3-Layer ACL & F-05
# =============================================================================


@pytest.mark.asyncio
async def test_ac_db_01_post003_ownership_full_signatures_separated_acl_and_replace():
    """
    AC-DB-01 (`F-03`, `F-05`, `F-06 / v1.4`) permanent verification at Migration 003 (`8b9c0d1e2f03`):
    1. `public` schema, exact 18 app tables (all FORCE RLS), and separate `alembic_version`
       all owned by `ordura_migrator`; `migration_bpm_integration_overrides` dropped;
       `has_database_privilege('ordura_migrator', ..., 'CREATE') == False`; exact 2 memberships.
    2. Dynamic fail-closed full-signature ownership audit across ALL 16 functions in `public`.
    3. Separated Schema ACL, Function ACL (`aclexplode(COALESCE(proacl, acldefault('f', proowner)))`
       with 0 `PUBLIC EXECUTE` rows and exact per-signature executors), `pg_default_acl`,
       and Table/Sequence ACL (locked `alembic_version` & `partner_api_credentials`).
    4. Zero residual backfill policies (`migration_backfill_active`) or `delivery_partners` migrator policies.
    5. Future `CREATE OR REPLACE FUNCTION` via `SET LOCAL ROLE` succeeds for both definers (rolled back).
    """
    conn = await _connect_role("ALEMBIC_DATABASE_URL", "ordura_migrator")
    try:
        rev = await conn.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1")
        assert rev == REV_003, f"Expected Migration 003 ({REV_003}), got {rev}"

        # 1) Schema owner & DB CREATE privilege
        schema_owner = await conn.fetchval(
            "SELECT pg_catalog.pg_get_userbyid(nspowner) FROM pg_catalog.pg_namespace WHERE nspname = 'public'"
        )
        assert schema_owner == "ordura_migrator"
        assert (
            await conn.fetchval(
                "SELECT pg_catalog.has_database_privilege('ordura_migrator', current_database(), 'CREATE')"
            )
            is False
        )

        # 2) Separate ownership: exact 18 app tables + separate alembic_version, NO overrides table
        rel_rows = await conn.fetch(
            """
            SELECT c.relname, c.relkind::text AS relkind,
                   pg_catalog.pg_get_userbyid(c.relowner) AS owner,
                   c.relrowsecurity, c.relforcerowsecurity
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'S')
            ORDER BY c.relname
            """
        )
        rel_map = {r["relname"]: dict(r) for r in rel_rows}
        assert "migration_bpm_integration_overrides" not in rel_map
        assert rel_map["alembic_version"]["owner"] == "ordura_migrator"

        app_tables = {name: info for name, info in rel_map.items() if name != "alembic_version"}
        assert set(app_tables.keys()) == ALL_18_APP_TABLES
        for name, info in rel_map.items():
            assert info["owner"] == "ordura_migrator", f"Owner mismatch on {name}: {info['owner']}"
        for name, info in app_tables.items():
            assert info["relrowsecurity"] is True and info["relforcerowsecurity"] is True, (
                f"ENABLE + FORCE RLS missing on {name}: {info}"
            )

        # 3) Role attributes & exact memberships (0 postgres->ordura_app, 0 runtime memberships)
        role_rows = await conn.fetch(
            """
            SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb, rolcanlogin, rolbypassrls
            FROM pg_catalog.pg_roles
            WHERE rolname LIKE 'ordura_%'
            ORDER BY rolname
            """
        )
        assert len(role_rows) == 7
        for rr in role_rows:
            assert rr["rolsuper"] is False
            assert rr["rolinherit"] is False
            assert rr["rolcreaterole"] is False
            assert rr["rolcreatedb"] is False
            assert rr["rolbypassrls"] is False
            expected_login = rr["rolname"] not in {"ordura_definer_order_core", "ordura_definer_releaser"}
            assert rr["rolcanlogin"] is expected_login

        memberships = await conn.fetch(
            """
            SELECT r.rolname AS role_name, m.rolname AS member_name,
                   am.inherit_option, am.set_option, am.admin_option
            FROM pg_catalog.pg_auth_members am
            JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
            JOIN pg_catalog.pg_roles m ON m.oid = am.member
            WHERE r.rolname LIKE 'ordura_%' OR m.rolname LIKE 'ordura_%'
            """
        )
        assert {
            (m["role_name"], m["member_name"], bool(m["inherit_option"]), bool(m["set_option"]), bool(m["admin_option"]))
            for m in memberships
        } == {
            ("ordura_definer_order_core", "ordura_migrator", False, True, False),
            ("ordura_definer_releaser", "ordura_migrator", False, True, False),
        }

        # 4) F-06 (v1.4): Dynamic fail-closed full-signature function ownership over ALL 16 functions
        func_rows = [
            dict(r)
            for r in await conn.fetch(
                """
                SELECT p.oid::regprocedure::text AS regprocedure,
                       p.proname,
                       pg_catalog.pg_get_function_identity_arguments(p.oid) AS identity_args,
                       pg_catalog.pg_get_userbyid(p.proowner) AS owner
                FROM pg_catalog.pg_proc p
                JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'public'
                ORDER BY regprocedure
                """
            )
        ]
        assert len(func_rows) == 16
        validate_public_function_inventory(func_rows, EXPECTED_PUBLIC_FUNCTIONS_002)

        # 5) Layer 1: Schema ACL (`pg_namespace.nspacl`)
        schema_acl_violations = await conn.fetch(
            """
            SELECT a.grantee, a.privilege_type, a.is_grantable
            FROM pg_catalog.pg_namespace n
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(n.nspacl, pg_catalog.acldefault('n', n.nspowner))
            ) a
            WHERE n.nspname = 'public'
              AND (
                  a.grantee = 0
                  OR (a.privilege_type = 'CREATE' AND a.grantee <> n.nspowner)
                  OR (a.is_grantable = true AND a.grantee <> n.nspowner)
              )
            """
        )
        assert len(schema_acl_violations) == 0

        # 6) Layer 2: F-05 Function ACL strictly via `aclexplode(COALESCE(proacl, acldefault('f', proowner)))`
        pub_exec_rows = await conn.fetch(
            """
            SELECT p.oid::regprocedure::text AS regprocedure, a.grantee, a.privilege_type
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))
            ) a
            WHERE n.nspname = 'public'
              AND a.grantee = 0
              AND a.privilege_type = 'EXECUTE'
            """
        )
        assert len(pub_exec_rows) == 0, f"F-05 VIOLATION: PUBLIC EXECUTE found: {pub_exec_rows}"

        exec_rows = await conn.fetch(
            """
            SELECT p.proname,
                   pg_catalog.pg_get_function_identity_arguments(p.oid) AS identity_args,
                   pg_catalog.pg_get_userbyid(a.grantee) AS grantee_name
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))
            ) a
            WHERE n.nspname = 'public'
              AND a.privilege_type = 'EXECUTE'
              AND a.grantee <> p.proowner
            """
        )
        observed_executors: Dict[Tuple[str, str], set[str]] = {
            k: set() for k in EXPECTED_PUBLIC_FUNCTIONS_002
        }
        for er in exec_rows:
            observed_executors[(er["proname"], er["identity_args"])].add(er["grantee_name"])
        for ident, (_, expected_execs) in EXPECTED_PUBLIC_FUNCTIONS_002.items():
            assert observed_executors[ident] == set(expected_execs), (
                f"Executor mismatch for {ident}: expected {expected_execs}, got {observed_executors[ident]}"
            )

        # 6b) Layer 2b: Separated Default Function Privileges (`pg_catalog.pg_default_acl`, F-11 fail-closed)
        raw_default_acl_rows = await conn.fetch(
            """
            SELECT pg_catalog.pg_get_userbyid(d.defaclrole) AS defrole,
                   COALESCE(n.nspname, '<GLOBAL>') AS schema_name,
                   d.defaclobjtype::text AS objtype,
                   d.defaclacl::text AS acl_text,
                   COALESCE(
                       (
                           SELECT jsonb_agg(
                               jsonb_build_object(
                                   'grantee', CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_catalog.pg_get_userbyid(a.grantee) END,
                                   'privilege_type', a.privilege_type,
                                   'is_grantable', a.is_grantable
                               )
                               ORDER BY CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_catalog.pg_get_userbyid(a.grantee) END,
                                        a.privilege_type
                           )
                           FROM pg_catalog.aclexplode(d.defaclacl) a
                       ),
                       '[]'::jsonb
                   )::text AS exploded_acl_json
            FROM pg_catalog.pg_default_acl d
            LEFT JOIN pg_catalog.pg_namespace n ON n.oid = d.defaclnamespace
            ORDER BY defrole, schema_name, objtype
            """
        )
        default_acl_rows = [
            {
                "defrole": r["defrole"],
                "schema_name": r["schema_name"],
                "objtype": r["objtype"],
                "acl_text": r["acl_text"],
                "exploded_acl": json.loads(r["exploded_acl_json"]),
            }
            for r in raw_default_acl_rows
        ]
        validate_pg_default_acl_catalog(default_acl_rows)

        # 7) Layer 3: Table/Sequence ACL (`pg_class.relacl` with `acldefault`)
        table_acl_violations = await conn.fetch(
            """
            SELECT c.relname, a.grantee, a.privilege_type, a.is_grantable
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
            ) a
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'S')
              AND (a.grantee = 0 OR (a.is_grantable = true AND a.grantee <> c.relowner))
            """
        )
        assert len(table_acl_violations) == 0

        locked_table_grants = await conn.fetch(
            """
            SELECT c.relname, pg_catalog.pg_get_userbyid(a.grantee) AS grantee_name, a.privilege_type
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
            ) a
            WHERE n.nspname = 'public'
              AND c.relname IN ('alembic_version', 'partner_api_credentials')
              AND a.grantee <> c.relowner
            """
        )
        assert len(locked_table_grants) == 0

        # 8) Zero residual backfill / migrator policies
        residual_backfill = await conn.fetchval(
            """
            SELECT COUNT(*) FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND (
                  COALESCE(qual, '') LIKE '%migration_backfill_active%'
                  OR COALESCE(with_check, '') LIKE '%migration_backfill_active%'
                  OR policyname IN (
                      'integrations_migrator_backfill_rls',
                      'bpm_migrator_backfill_rls',
                      'dp_migrator_backfill_select_rls'
                  )
              )
            """
        )
        assert residual_backfill == 0

        dp_migrator_policies = await conn.fetchval(
            """
            SELECT COUNT(*) FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND tablename = 'delivery_partners'
              AND 'ordura_migrator' = ANY(roles)
            """
        )
        assert dp_migrator_policies == 0

        # 9) Future CREATE OR REPLACE FUNCTION under SET LOCAL ROLE succeeds for BOTH definers (rolled back)
        tx = conn.transaction()
        await tx.start()
        try:
            await conn.execute("GRANT CREATE ON SCHEMA public TO ordura_definer_releaser")
            await conn.execute("SET LOCAL ROLE ordura_definer_releaser")
            await conn.execute(
                """
                CREATE OR REPLACE FUNCTION public.fn_filter_existing_order_keys(p_keys JSONB)
                RETURNS TABLE (
                    tenant_id UUID,
                    source_id UUID,
                    integration_id UUID,
                    external_order_id VARCHAR(128)
                )
                LANGUAGE plpgsql
                SECURITY DEFINER
                SET search_path = pg_catalog, public, pg_temp
                AS $$
                BEGIN
                    RETURN QUERY
                    SELECT o.tenant_id, o.source_id, o.integration_id, o.external_order_id
                    FROM public.orders o
                    WHERE false;
                END;
                $$
                """
            )
            await conn.execute("RESET ROLE")
            await conn.execute("REVOKE CREATE ON SCHEMA public FROM ordura_definer_releaser")

            await conn.execute("GRANT CREATE ON SCHEMA public TO ordura_definer_order_core")
            await conn.execute("SET LOCAL ROLE ordura_definer_order_core")
            await conn.execute(
                """
                CREATE OR REPLACE FUNCTION public.fn_t2_get_order_control_envelope(
                    p_tenant_id UUID,
                    p_source_id UUID,
                    p_integration_id UUID,
                    p_external_order_id TEXT
                )
                RETURNS TABLE (
                    order_id UUID,
                    status VARCHAR(32),
                    status_event_time TIMESTAMPTZ,
                    status_received_at TIMESTAMPTZ,
                    status_origin VARCHAR(16),
                    status_conflict BOOLEAN,
                    content_hash CHAR(64),
                    has_quality_warning BOOLEAN,
                    source_version BIGINT,
                    source_updated_at TIMESTAMPTZ
                )
                LANGUAGE plpgsql
                SECURITY DEFINER
                SET search_path = pg_catalog, public, pg_temp
                AS $$
                BEGIN
                    RETURN QUERY
                    SELECT o.id, o.status, o.status_event_time, o.status_received_at,
                           o.status_origin, o.status_conflict, o.content_hash,
                           o.has_quality_warning, o.source_version, o.source_updated_at
                    FROM public.orders o
                    WHERE false;
                END;
                $$
                """
            )
            await conn.execute("RESET ROLE")
            await conn.execute("REVOKE CREATE ON SCHEMA public FROM ordura_definer_order_core")
        finally:
            await tx.rollback()
    finally:
        await conn.close()


def test_ac_db_01_pg_default_acl_validator_rejects_missing_roles_extra_grants_and_non_function_acls():
    """
    Deterministic F-11 unit verification for `validate_pg_default_acl_catalog`:
    Proves that the AC-DB-01 `pg_default_acl` check accepts ONLY the exact owner-only
    F-11 global function defaults (`ordura_migrator`, `ordura_definer_order_core`,
    `ordura_definer_releaser`, plus optional owner-only `postgres`) and fails closed on:
    1. Any missing mandatory F-11 role.
    2. Any extra non-owner grantee (even if neither `PUBLIC` nor `ordura_app`, e.g., `ordura_worker_apply`).
    3. Any unexpected role in `pg_default_acl` (e.g., `ordura_worker_queue`).
    4. Any grant option (`is_grantable = True`).
    5. Any non-function (`objtype = 'r'`) or schema-scoped (`schema_name = 'public'`) entry.
    """
    def _owner_only_row(role: str, *, schema_name: str = "<GLOBAL>", objtype: str = "f") -> dict:
        return {
            "defrole": role,
            "schema_name": schema_name,
            "objtype": objtype,
            "acl_text": f"{{{role}=X/{role}}}",
            "exploded_acl": [
                {"grantee": role, "privilege_type": "EXECUTE", "is_grantable": False}
            ],
        }

    valid_f11_only = [
        _owner_only_row("ordura_migrator"),
        _owner_only_row("ordura_definer_order_core"),
        _owner_only_row("ordura_definer_releaser"),
    ]
    valid_with_postgres = valid_f11_only + [_owner_only_row("postgres")]

    # Positive cases
    validate_pg_default_acl_catalog(valid_f11_only)
    validate_pg_default_acl_catalog(valid_with_postgres)

    # 1. Missing any mandatory F-11 role MUST fail
    for idx in range(len(valid_f11_only)):
        incomplete = [r for i, r in enumerate(valid_with_postgres) if i != idx]
        with pytest.raises(AssertionError, match="Missing mandatory F-11 pg_default_acl"):
            validate_pg_default_acl_catalog(incomplete)

    # 2. Extra non-owner grantee that is NOT PUBLIC and NOT ordura_app (e.g. ordura_worker_apply) MUST fail
    extra_worker_grant = [
        {
            "defrole": "ordura_migrator",
            "schema_name": "<GLOBAL>",
            "objtype": "f",
            "acl_text": "{ordura_migrator=X/ordura_migrator,ordura_worker_apply=X/ordura_migrator}",
            "exploded_acl": [
                {"grantee": "ordura_migrator", "privilege_type": "EXECUTE", "is_grantable": False},
                {"grantee": "ordura_worker_apply", "privilege_type": "EXECUTE", "is_grantable": False},
            ],
        },
        _owner_only_row("ordura_definer_order_core"),
        _owner_only_row("ordura_definer_releaser"),
    ]
    with pytest.raises(AssertionError, match="Unauthorized default function ACL"):
        validate_pg_default_acl_catalog(extra_worker_grant)

    # 3. Unexpected role (neither PUBLIC nor ordura_app) MUST fail
    with pytest.raises(AssertionError, match="Unexpected role in pg_default_acl"):
        validate_pg_default_acl_catalog(valid_with_postgres + [_owner_only_row("ordura_worker_queue")])

    # 4. Grant option (`is_grantable=True`) MUST fail
    grantable_row = _owner_only_row("ordura_migrator")
    grantable_row["exploded_acl"] = [
        {"grantee": "ordura_migrator", "privilege_type": "EXECUTE", "is_grantable": True}
    ]
    with pytest.raises(AssertionError, match="owner-only"):
        validate_pg_default_acl_catalog(
            [grantable_row, _owner_only_row("ordura_definer_order_core"), _owner_only_row("ordura_definer_releaser")]
        )

    # 5. Non-function (`objtype='r'`) or schema-scoped (`schema_name='public'`) entry MUST fail
    with pytest.raises(AssertionError, match="non-function or schema-scoped"):
        validate_pg_default_acl_catalog(
            valid_f11_only + [_owner_only_row("ordura_migrator", schema_name="public", objtype="r")]
        )
    with pytest.raises(AssertionError, match="non-function or schema-scoped"):
        validate_pg_default_acl_catalog(
            valid_f11_only + [_owner_only_row("ordura_migrator", schema_name="public", objtype="f")]
        )


# =============================================================================
# AC-DB-02: Role & Bidirectional SET ROLE Isolation + Post-Commit CREATE Denial
# =============================================================================


@pytest.mark.asyncio
async def test_ac_db_02_role_create_restrictions_and_bidirectional_set_role_isolation():
    """
    AC-DB-02:
    1. `ordura_migrator` CANNOT execute `CREATE SCHEMA`.
    2. All 4 runtime login roles CANNOT `CREATE TABLE` or `CREATE FUNCTION` in `public`.
    3. Even `ordura_migrator` under `SET LOCAL ROLE ordura_definer_order_core` or
       `ordura_definer_releaser` CANNOT `CREATE TABLE` or `CREATE FUNCTION` in `public`
       (proving temporary `CREATE ON SCHEMA public` was revoked before COMMIT).
    4. Bidirectional `SET ROLE` denied:
       - `ordura_migrator` -> any runtime role denied.
       - Every runtime role -> `ordura_migrator`, either definer role, or any other runtime role denied.
    """
    # 1 & 3 & 4a: ordura_migrator checks
    mig_conn = await _connect_role("ALEMBIC_DATABASE_URL", "ordura_migrator")
    try:
        # CREATE SCHEMA denied for ordura_migrator
        tx = mig_conn.transaction()
        await tx.start()
        try:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await mig_conn.execute("CREATE SCHEMA rogue_schema_ac_db_02")
        finally:
            await tx.rollback()

        # Under SET LOCAL ROLE ordura_definer_* after COMMIT: CREATE TABLE / FUNCTION denied
        for definer_role in ("ordura_definer_order_core", "ordura_definer_releaser"):
            tx = mig_conn.transaction()
            await tx.start()
            try:
                await mig_conn.execute(f"SET LOCAL ROLE {definer_role}")
                sp1 = mig_conn.transaction()
                await sp1.start()
                try:
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        await mig_conn.execute("CREATE TABLE public.rogue_definer_tbl (id int)")
                finally:
                    await sp1.rollback()

                sp2 = mig_conn.transaction()
                await sp2.start()
                try:
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        await mig_conn.execute(
                            "CREATE FUNCTION public.rogue_definer_fn() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$"
                        )
                finally:
                    await sp2.rollback()
            finally:
                await tx.rollback()

        # ordura_migrator -> any runtime role SET LOCAL ROLE denied
        for _, runtime_role in RUNTIME_ROLES:
            tx = mig_conn.transaction()
            await tx.start()
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await mig_conn.execute(f"SET LOCAL ROLE {runtime_role}")
            finally:
                await tx.rollback()
    finally:
        await mig_conn.close()

    # 2 & 4b: All 4 runtime roles denied CREATE TABLE / FUNCTION and denied SET LOCAL ROLE to any other role
    all_target_roles = (
        "ordura_migrator",
        "ordura_definer_order_core",
        "ordura_definer_releaser",
        "ordura_app",
        "ordura_worker_queue",
        "ordura_worker_parse",
        "ordura_worker_apply",
    )
    for env_var, role_name in RUNTIME_ROLES:
        conn = await _connect_role(env_var, role_name)
        try:
            # CREATE TABLE in public denied
            tx = conn.transaction()
            await tx.start()
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await conn.execute(f"CREATE TABLE public.rogue_{role_name}_tbl (id int)")
            finally:
                await tx.rollback()

            # CREATE FUNCTION in public denied
            tx = conn.transaction()
            await tx.start()
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await conn.execute(
                        f"CREATE FUNCTION public.rogue_{role_name}_fn() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$"
                    )
            finally:
                await tx.rollback()

            # SET LOCAL ROLE to every other role denied
            for target_role in all_target_roles:
                if target_role == role_name:
                    continue
                tx = conn.transaction()
                await tx.start()
                try:
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        await conn.execute(f"SET LOCAL ROLE {target_role}")
                finally:
                    await tx.rollback()
        finally:
            await conn.close()


# =============================================================================
# AC-DB-03: Full pg_temp Hijacking Resistance (4 Real Definer Functions + Real Triggers)
# =============================================================================


@pytest.mark.asyncio
async def test_ac_db_03_pg_temp_hijacking_resistance_definer_functions_and_triggers():
    """
    AC-DB-03:
    Proves that spoofed `pg_temp.orders` and spoofed `pg_temp.clock_timestamp()` CANNOT hijack:
    1. `public.fn_t2_get_order_control_envelope`
    2. `public.fn_t2_insert_new_order`
    3. `public.fn_t2_record_status_event`
    4. `public.fn_filter_existing_order_keys`
    5. Real trigger `trg_fn_touch_updated_at` (on `tenants`)
    6. Real trigger `trg_fn_jobs_state_transition_guard` (expired lease check `LK-4`)
    """
    app_conn = await _connect_role("APP_DATABASE_URL", "ordura_app")
    apply_conn = await _connect_role("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    queue_conn = await _connect_role("WORKER_QUEUE_DATABASE_URL", "ordura_worker_queue")
    try:
        seed = await _seed_tenant_branch_partner_integration(app_conn)
        tid = seed["tenant_id"]
        bid = seed["branch_id"]
        pid = seed["partner_id"]
        iid = seed["integration_id"]
        tag = seed["tag"]
        now_utc = datetime.now(timezone.utc)
        real_ext_order = f"ORD-PGTEMP-REAL-{tag}"
        fake_ext_order = f"ORD-PGTEMP-DECOY-{tag}"

        # 1. ordura_worker_apply: create pg_temp.orders decoy + spoofed pg_temp.clock_timestamp() (year 2099)
        async with apply_conn.transaction():
            await apply_conn.execute(
                """
                CREATE TEMP TABLE pg_temp.orders (
                    id UUID,
                    tenant_id UUID,
                    source_id UUID,
                    integration_id UUID,
                    external_order_id TEXT,
                    status VARCHAR(32),
                    status_event_time TIMESTAMPTZ,
                    status_received_at TIMESTAMPTZ,
                    status_origin VARCHAR(16),
                    status_conflict BOOLEAN,
                    content_hash CHAR(64),
                    has_quality_warning BOOLEAN,
                    source_version BIGINT,
                    source_updated_at TIMESTAMPTZ
                ) ON COMMIT DROP
                """
            )
            fake_order_id = uuid.uuid4()
            await apply_conn.execute(
                """
                INSERT INTO pg_temp.orders VALUES (
                    $1, $2, $3, $4, $5, 'CANCELLED', $6, $6, 'SOURCE', true, $7, true, 999, NULL
                )
                """,
                fake_order_id,
                tid,
                pid,
                iid,
                fake_ext_order,
                now_utc,
                "f" * 64,
            )
            await apply_conn.execute(
                """
                CREATE OR REPLACE FUNCTION pg_temp.clock_timestamp()
                RETURNS TIMESTAMPTZ
                LANGUAGE sql
                AS $$ SELECT '2099-01-01 00:00:00+00'::timestamptz $$
                """
            )
            await apply_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))

            # 1a. fn_t2_get_order_control_envelope MUST ignore pg_temp.orders decoy
            decoy_env = await apply_conn.fetch(
                "SELECT * FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                tid,
                pid,
                iid,
                fake_ext_order,
            )
            assert len(decoy_env) == 0, f"pg_temp.orders hijacked fn_t2_get_order_control_envelope: {decoy_env}"

            # 1b. fn_t2_insert_new_order writes to REAL public.orders, NOT pg_temp.orders
            items_json = json.dumps(
                [{"line_no": 1, "item_name": "Shawarma", "unit_price": "25.000", "quantity": 1, "line_total": "25.000"}]
            )
            ins_row = await apply_conn.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'new', $6, $6, 'SAR', 25.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, NULL, NULL
                )
                """,
                tid,
                bid,
                pid,
                iid,
                real_ext_order,
                now_utc,
                "a" * 64,
                items_json,
                f"ev-init-{tag}",
            )
            assert ins_row["inserted"] is True
            real_order_id = ins_row["order_id"]

            # 1c. fn_t2_record_status_event updates REAL public.orders with REAL clock_timestamp() (NOT 2099!)
            rec_ok = await apply_conn.fetchval(
                """
                SELECT public.fn_t2_record_status_event(
                    $1, $2, 'PREPARING', 'NEW', 'preparing', 1, $3, $3, 'EXTERNAL_EVENT_ID',
                    $4, $4, true, 'NORMAL', NULL, NULL, NULL, false, NULL, NULL
                )
                """,
                tid,
                real_order_id,
                f"ev-acc-{tag}",
                now_utc + timedelta(seconds=5),
            )
            assert rec_ok is True

            # Verify envelope sees real PREPARING status, NOT decoy
            real_env = await apply_conn.fetchrow(
                "SELECT order_id, status FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                tid,
                pid,
                iid,
                real_ext_order,
            )
            assert real_env["order_id"] == real_order_id
            assert real_env["status"] == "PREPARING"

        # Verify via ordura_app that REAL public.orders.updated_at was NOT set to spoofed 2099!
        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            order_row = await app_conn.fetchrow(
                "SELECT status, updated_at FROM public.orders WHERE id = $1", real_order_id
            )
            assert order_row["status"] == "PREPARING"
            assert order_row["updated_at"].year != 2099, (
                f"Spoofed pg_temp.clock_timestamp() hijacked orders.updated_at: {order_row['updated_at']}"
            )

        # 2. ordura_worker_queue: fn_filter_existing_order_keys MUST ignore pg_temp.orders decoy
        async with queue_conn.transaction():
            await queue_conn.execute(
                """
                CREATE TEMP TABLE pg_temp.orders (
                    tenant_id UUID,
                    source_id UUID,
                    integration_id UUID,
                    external_order_id VARCHAR(128)
                ) ON COMMIT DROP
                """
            )
            await queue_conn.execute(
                "INSERT INTO pg_temp.orders VALUES ($1, $2, $3, $4)",
                tid,
                pid,
                iid,
                fake_ext_order,
            )
            keys_payload = json.dumps(
                [
                    {"tenant_id": str(tid), "source_id": str(pid), "integration_id": str(iid), "external_order_id": fake_ext_order},
                    {"tenant_id": str(tid), "source_id": str(pid), "integration_id": str(iid), "external_order_id": real_ext_order},
                ]
            )
            matched = await queue_conn.fetch(
                "SELECT external_order_id FROM public.fn_filter_existing_order_keys($1::jsonb)",
                keys_payload,
            )
            assert [r["external_order_id"] for r in matched] == [real_ext_order]

        # 3. Real trigger trg_fn_touch_updated_at vs spoofed pg_temp.clock_timestamp() (year 2099)
        async with app_conn.transaction():
            await app_conn.execute(
                """
                CREATE OR REPLACE FUNCTION pg_temp.clock_timestamp()
                RETURNS TIMESTAMPTZ
                LANGUAGE sql
                AS $$ SELECT '2099-01-01 00:00:00+00'::timestamptz $$
                """
            )
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            updated_ts = await app_conn.fetchval(
                "UPDATE public.tenants SET name = $1 WHERE id = $2 RETURNING updated_at",
                f"S5Sec Tenant Updated {tag}",
                tid,
            )
            assert updated_ts.year != 2099, f"Spoofed pg_temp.clock_timestamp() hijacked trg_fn_touch_updated_at: {updated_ts}"

        # 4. Real trigger trg_fn_jobs_state_transition_guard (LK-4) vs spoofed pg_temp.clock_timestamp() (year 2000)
        # Seed a raw_event + PARSE_RAW job via ordura_app, claim & expire via worker_queue
        async with app_conn.transaction():
            await app_conn.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            raw_id = await app_conn.fetchval(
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
                "b" * 64,
                hashlib.sha256(f"sig-pgtemp-{tag}".encode()).hexdigest(),
            )
            job_id = await app_conn.fetchval(
                """
                INSERT INTO public.processing_jobs (
                    tenant_id, source_id, integration_id, raw_event_id, job_type, state
                ) VALUES ($1, $2, $3, $4, 'PARSE_RAW', 'QUEUED')
                RETURNING id
                """,
                tid,
                pid,
                iid,
                raw_id,
            )

        # Claim with a very short lease, let it expire, then spoof pg_temp.clock_timestamp() -> year 2000
        tok = uuid.uuid4()
        async with queue_conn.transaction():
            await queue_conn.execute(
                """
                UPDATE public.processing_jobs
                SET state = 'RUNNING',
                    attempt_no = attempt_no + 1,
                    attempt_token = $2,
                    locked_by = 'worker-pgtemp',
                    lease_expires_at = pg_catalog.clock_timestamp() + interval '50 milliseconds'
                WHERE id = $1
                """,
                job_id,
                tok,
            )
        # Wait slightly past 50ms lease expiry on PostgreSQL clock
        await queue_conn.execute("SELECT pg_catalog.pg_sleep(0.12)")

        tx = queue_conn.transaction()
        await tx.start()
        try:
            await queue_conn.execute(
                """
                CREATE OR REPLACE FUNCTION pg_temp.clock_timestamp()
                RETURNS TIMESTAMPTZ
                LANGUAGE sql
                AS $$ SELECT '2000-01-01 00:00:00+00'::timestamptz $$
                """
            )
            with pytest.raises(asyncpg.RaiseError, match="LK-4: Cannot heartbeat an expired lease"):
                await queue_conn.execute(
                    """
                    UPDATE public.processing_jobs
                    SET lease_expires_at = pg_catalog.clock_timestamp() + interval '60 seconds'
                    WHERE id = $1
                    """,
                    job_id,
                )
        finally:
            await tx.rollback()
    finally:
        await app_conn.close()
        await apply_conn.close()
        await queue_conn.close()


# =============================================================================
# AC-DB-04: Complete T45 Order Core Protection Matrix
# =============================================================================


@pytest.mark.asyncio
async def test_ac_db_04_t45_full_matrix_workers_denied_and_app_read_only_rls():
    """
    AC-DB-04 (`T45`):
    1. ALL 3 worker roles (`queue`, `parse`, `apply`) x ALL 3 Order Core tables
       (`orders`, `order_items`, `order_status_history`) x ALL 4 DML verbs
       (`SELECT`, `INSERT`, `UPDATE`, `DELETE`) = 36 direct `InsufficientPrivilegeError` denials.
    2. `ordura_app` denied `INSERT`, `UPDATE`, `DELETE` on all 3 Order Core tables (`42501`).
    3. `ordura_app` `SELECT` succeeds strictly within RLS (0 rows without context; Tenant A sees
       only Tenant A's order/items/history and 0 rows of Tenant B).
    """
    dummy_uuid = uuid.uuid4()
    dml_probes: Dict[str, Tuple[str, ...]] = {
        "orders": (
            "SELECT id FROM public.orders LIMIT 1",
            f"INSERT INTO public.orders (id) VALUES ('{dummy_uuid}')",
            f"UPDATE public.orders SET status = 'CANCELLED' WHERE id = '{dummy_uuid}'",
            f"DELETE FROM public.orders WHERE id = '{dummy_uuid}'",
        ),
        "order_items": (
            "SELECT id FROM public.order_items LIMIT 1",
            f"INSERT INTO public.order_items (id) VALUES ('{dummy_uuid}')",
            f"UPDATE public.order_items SET quantity = 99 WHERE id = '{dummy_uuid}'",
            f"DELETE FROM public.order_items WHERE id = '{dummy_uuid}'",
        ),
        "order_status_history": (
            "SELECT id FROM public.order_status_history LIMIT 1",
            f"INSERT INTO public.order_status_history (id) VALUES ('{dummy_uuid}')",
            f"UPDATE public.order_status_history SET status = 'CANCELLED' WHERE id = '{dummy_uuid}'",
            f"DELETE FROM public.order_status_history WHERE id = '{dummy_uuid}'",
        ),
    }

    # 1. All 3 worker roles x 3 tables x 4 verbs = 36 denials
    denial_count = 0
    for env_var, role_name in WORKER_ROLES:
        conn = await _connect_role(env_var, role_name)
        try:
            for tbl, stmts in dml_probes.items():
                for stmt in stmts:
                    tx = conn.transaction()
                    await tx.start()
                    try:
                        with pytest.raises(asyncpg.InsufficientPrivilegeError):
                            await conn.execute(stmt)
                        denial_count += 1
                    finally:
                        await tx.rollback()
        finally:
            await conn.close()
    assert denial_count == 36

    # 2. ordura_app denied INSERT, UPDATE, DELETE on all 3 Order Core tables (9 denials)
    app_conn = await _connect_role("APP_DATABASE_URL", "ordura_app")
    apply_conn = await _connect_role("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    try:
        app_write_denials = 0
        for tbl, stmts in dml_probes.items():
            for stmt in stmts[1:]:  # INSERT, UPDATE, DELETE
                tx = app_conn.transaction()
                await tx.start()
                try:
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        await app_conn.execute(stmt)
                    app_write_denials += 1
                finally:
                    await tx.rollback()
        assert app_write_denials == 9

        # 3. Seed 1 order in Tenant A and 1 order in Tenant B via fn_t2_insert_new_order, verify ordura_app SELECT RLS
        seed_a = await _seed_tenant_branch_partner_integration(app_conn)
        seed_b = await _seed_tenant_branch_partner_integration(app_conn)
        now_utc = datetime.now(timezone.utc)
        items_json = json.dumps(
            [{"line_no": 1, "item_name": "Burger", "unit_price": "30.000", "quantity": 1, "line_total": "30.000"}]
        )

        order_ids = {}
        for label, seed in (("A", seed_a), ("B", seed_b)):
            async with apply_conn.transaction():
                await apply_conn.execute(
                    "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                    str(seed["tenant_id"]),
                )
                row = await apply_conn.fetchrow(
                    """
                    SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                        $1, $2, $3, $4, $5, $6, 'NEW', 'created', $6, $6, 'SAR', 30.000,
                        $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, NULL, NULL
                    )
                    """,
                    seed["tenant_id"],
                    seed["branch_id"],
                    seed["partner_id"],
                    seed["integration_id"],
                    f"ORD-T45-{label}-{seed['tag']}",
                    now_utc,
                    "c" * 64,
                    items_json,
                    f"ev-t45-{label}-{seed['tag']}",
                )
                assert row["inserted"] is True
                order_ids[label] = row["order_id"]

        # Without context -> 0 rows across all 3 Order Core tables
        async with app_conn.transaction():
            for tbl in ("orders", "order_items", "order_status_history"):
                cnt = await app_conn.fetchval(
                    f"SELECT COUNT(*) FROM public.{tbl} WHERE tenant_id = ANY($1::uuid[])",
                    [seed_a["tenant_id"], seed_b["tenant_id"]],
                )
                assert cnt == 0

        # Under Tenant A context -> sees ONLY Tenant A's order, item, and status history
        async with app_conn.transaction():
            await app_conn.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                str(seed_a["tenant_id"]),
            )
            vis_orders = await app_conn.fetch(
                "SELECT id FROM public.orders WHERE id = ANY($1::uuid[])",
                [order_ids["A"], order_ids["B"]],
            )
            assert [r["id"] for r in vis_orders] == [order_ids["A"]]
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_items WHERE order_id = $1", order_ids["A"]
                )
                == 1
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_items WHERE order_id = $1", order_ids["B"]
                )
                == 0
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_status_history WHERE order_id = $1", order_ids["A"]
                )
                == 1
            )
            assert (
                await app_conn.fetchval(
                    "SELECT COUNT(*) FROM public.order_status_history WHERE order_id = $1", order_ids["B"]
                )
                == 0
            )
    finally:
        await app_conn.close()
        await apply_conn.close()


# =============================================================================
# AC-DB-10: Physical Quarantine of partner_api_credentials
# =============================================================================


@pytest.mark.asyncio
async def test_ac_db_10_partner_api_credentials_quarantine_across_all_roles():
    """
    AC-DB-10 (`B-1`):
    1. `public.partner_api_credentials` still exists at Migration 003 (NEVER dropped).
    2. Owned by `ordura_migrator`, `ENABLE + FORCE RLS`, `0` policies in `pg_policies`.
    3. `GRANT = NONE` for `PUBLIC` and ALL 6 non-migrator roles (4 runtime + 2 definers).
    4. Live `SELECT`, `INSERT`, `UPDATE`, `DELETE` raise `InsufficientPrivilegeError` for all 4 login runtime roles.
    """
    mig_conn = await _connect_role("ALEMBIC_DATABASE_URL", "ordura_migrator")
    try:
        info = await mig_conn.fetchrow(
            """
            SELECT c.relname,
                   pg_catalog.pg_get_userbyid(c.relowner) AS owner,
                   c.relrowsecurity,
                   c.relforcerowsecurity,
                   (SELECT COUNT(*) FROM pg_catalog.pg_policies p
                    WHERE p.schemaname = 'public' AND p.tablename = 'partner_api_credentials') AS policy_count
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relname = 'partner_api_credentials'
            """
        )
        assert info is not None, "partner_api_credentials MUST NOT be dropped!"
        assert info["owner"] == "ordura_migrator"
        assert info["relrowsecurity"] is True
        assert info["relforcerowsecurity"] is True
        assert info["policy_count"] == 0

        # Verify ZERO privileges in relacl for PUBLIC and all 6 non-migrator roles
        non_owner_grants = await mig_conn.fetch(
            """
            SELECT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_catalog.pg_get_userbyid(a.grantee) END AS grantee,
                   a.privilege_type
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
            ) a
            WHERE n.nspname = 'public'
              AND c.relname = 'partner_api_credentials'
              AND a.grantee <> c.relowner
            """
        )
        assert len(non_owner_grants) == 0, f"Unexpected grants on partner_api_credentials: {non_owner_grants}"

        for role_name in sorted(ALL_NON_MIGRATOR_ROLES):
            for priv in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                has_priv = await mig_conn.fetchval(
                    "SELECT pg_catalog.has_table_privilege($1, 'public.partner_api_credentials', $2)",
                    role_name,
                    priv,
                )
                assert has_priv is False, f"Quarantine violation: {role_name} has {priv} on partner_api_credentials!"
    finally:
        await mig_conn.close()

    # Live runtime denials across all 4 login roles
    dummy_uuid = uuid.uuid4()
    for env_var, role_name in RUNTIME_ROLES:
        conn = await _connect_role(env_var, role_name)
        try:
            for stmt in (
                "SELECT id FROM public.partner_api_credentials LIMIT 1",
                f"INSERT INTO public.partner_api_credentials (id) VALUES ('{dummy_uuid}')",
                f"UPDATE public.partner_api_credentials SET is_active = false WHERE id = '{dummy_uuid}'",
                f"DELETE FROM public.partner_api_credentials WHERE id = '{dummy_uuid}'",
            ):
                tx = conn.transaction()
                await tx.start()
                try:
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        await conn.execute(stmt)
                finally:
                    await tx.rollback()
        finally:
            await conn.close()
