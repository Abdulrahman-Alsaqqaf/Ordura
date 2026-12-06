"""
ORDURA Phase 1 S1 Catalog Snapshot Capture & F-10/F-11 Separated Comparison Utility.

Implements `F-04`, `F-07`, `F-10`, and `F-11`:
- Captures complete PostgreSQL catalog snapshots including logical column metadata,
  exact physical column ordering (`pg_attribute.attnum` + `information_schema.columns.ordinal_position`),
  and full function ACL (`has_public_execute` + `non_owner_acl`) & `pg_default_acl`.
- Strictly validates and separates S1 comparison into 5 independent layers:
  0. `alembic_revision` (`F-10`): BOTH `s1_before["alembic_version"]` AND
     `s1_after["alembic_version"]` MUST equal `314d8a6057e6` (`EXPECTED_S1_ALEMBIC_REVISION`).
     Any mismatch or non-S1 revision fails closed.
  1. `ownership` (`F-07`): `pg_namespace.nspowner`, `pg_class.relowner`, `pg_proc.proowner`
     (ZERO exceptions allowed).
  2. `logical_structural_and_policies` (`F-04`, `F-10`): Logical column set (name, type,
     nullability, default — independent of physical `attnum`), constraints, indexes,
     triggers, RLS/FORCE RLS flags, policies, table grants, roles, and memberships.
  3. `physical_column_order` (`F-10`): Exact physical column sequence (`attnum` and
     `ordinal_position`) for EVERY table in `public`. NEVER silently ignored.
     - For `002 -> 001` (`allow_003_delivery_partner_attnum_shift=False`): requires
       `physical_column_order.exact_match == True`.
     - For `003 -> 002 -> 001` (`allow_003_delivery_partner_attnum_shift=True`): allows
       ONLY the single narrow, explicitly documented exception where
       `branch_partner_mappings.delivery_partner_id` was dropped in `003 upgrade()` and
       re-added in `003 downgrade()` (PostgreSQL appends the re-added column at the end of
       `pg_attribute`, while all other 7 columns of `branch_partner_mappings` retain their
       exact relative physical order and ALL other tables retain exact physical order).
     - Any other table or column order difference fails closed (`undeclared_diffs`).
  4. `retained_acl_and_function_hardening_layer` (`F-04`, `F-07`, `F-11`):
     Actively compares BOTH `func_acl_and_config` AND `pg_default_acl` between `s1_before`
     and `s1_after`, allowing ONLY the two exact security retainments declared in
     `Plan v1.4 §4.4 ب`:
     - `public.prevent_audit_log_mutation()` hardened to
       `proconfig = ['search_path=pg_catalog, public, pg_temp']`,
       `has_public_execute = False`, and empty `non_owner_acl`.
     - Global function `pg_default_acl` revocations (`objtype = 'f'`, `schema_name = '<GLOBAL>'`)
       for `ordura_migrator`, `ordura_definer_order_core`, and `ordura_definer_releaser`
       with exact owner-only ACL (`{<role>=X/<role>}`, zero PUBLIC or non-owner grants).
     - ANY other function ACL/`search_path` change or ANY other `pg_default_acl` addition,
       modification, or removal fails closed (`undeclared_acl_diffs`, causing
       `passes_s1_contract = False`).

Honest Verdict Contract (`F-10`, `F-11`):
- `full_structural_and_physical_match` is `True` ONLY when Revision, Ownership, Logical
  Structure & Policies, Physical Column Order, AND ACL contract ALL pass with zero
  undeclared differences and zero physical `attnum` shifts.
- When the declared `branch_partner_mappings.delivery_partner_id` `attnum` shift occurs,
  `full_structural_and_physical_match` is explicitly `False`.
"""

from __future__ import annotations

import json
from typing import Any

import asyncpg

from tests.db_guard import assert_safe_live_db, assert_safe_test_db_url

EXPECTED_S1_ALEMBIC_REVISION = "314d8a6057e6"

DECLARED_003_BPM_ATTNUM_TABLE = "branch_partner_mappings"
DECLARED_003_BPM_ATTNUM_COLUMN = "delivery_partner_id"

# Exact single clean 001 (S1) -> 002 -> 003 -> 002 -> 001 physical attnum transition bounds (F-10):
# - Clean S1 `branch_partner_mappings` has 8 columns at attnums 1..8 with `delivery_partner_id` at 4.
# - 002 adds `integration_id` (attnum 9); 003 up drops `delivery_partner_id` (attnum 4);
#   003 down re-adds `delivery_partner_id` (attnum 10); 002 down drops `integration_id` (attnum 9).
# - In PostgreSQL, `information_schema.columns.ordinal_position` equals `pg_attribute.attnum`.
# - Any other before/after attnum or ordinal_position (e.g. 19->21, 4->9, 4->11, 4->99) MUST FAIL!
EXPECTED_S1_BPM_REST_COLUMNS = [
    "id",
    "tenant_id",
    "branch_id",
    "external_store_id",
    "is_active",
    "created_at",
    "updated_at",
]
EXPECTED_S1_BPM_REST_ATTNUMS = [1, 2, 3, 5, 6, 7, 8]
EXPECTED_S1_BPM_DP_BEFORE_ATTNUM = 4
EXPECTED_S1_BPM_DP_BEFORE_ORDINAL = 4
EXPECTED_S1_BPM_DP_AFTER_ATTNUM = 10
EXPECTED_S1_BPM_DP_AFTER_ORDINAL = 10

ALLOWED_RETAINED_FUNCTION_REGPROC = "prevent_audit_log_mutation()"
ALLOWED_RETAINED_FUNCTION_PROCONFIG = ["search_path=pg_catalog, public, pg_temp"]

# Exact approved retained pg_default_acl entries from Plan v1.4 §4.4 ب & Migration 002 §1:
# key = (defrole, schema_name, objtype) -> exact set of allowed hardened owner-only acl_text values
ALLOWED_RETAINED_DEFAULT_ACL_ENTRIES: dict[tuple[str, str, str], frozenset[str]] = {
    ("ordura_migrator", "<GLOBAL>", "f"): frozenset(
        {"{ordura_migrator=X/ordura_migrator}"}
    ),
    ("ordura_definer_order_core", "<GLOBAL>", "f"): frozenset(
        {"{ordura_definer_order_core=X/ordura_definer_order_core}"}
    ),
    ("ordura_definer_releaser", "<GLOBAL>", "f"): frozenset(
        {"{ordura_definer_releaser=X/ordura_definer_releaser}"}
    ),
}

LOGICAL_COLUMN_FIELDS = (
    "table_name",
    "column_name",
    "data_type",
    "is_nullable",
    "column_default",
)


async def capture_s1_catalog_snapshot(
    dsn: str,
    *,
    expected_port: int,
    expected_user: str = "ordura_migrator",
) -> dict[str, Any]:
    """Captures a live PostgreSQL catalog snapshot including physical `attnum` & full function ACL."""
    normalized_dsn = dsn.replace("postgresql+asyncpg://", "postgresql://", 1)
    assert_safe_test_db_url(
        normalized_dsn,
        scope="functional",
        expected_port=expected_port,
        allowed_users={expected_user},
    )
    conn = await asyncpg.connect(normalized_dsn, timeout=10)
    try:
        await assert_safe_live_db(
            conn,
            scope="functional",
            expected_port=expected_port,
            allowed_users={expected_user},
            allowed_current_users={expected_user},
        )

        nsp_owner = await conn.fetchval(
            "SELECT pg_catalog.pg_get_userbyid(nspowner) "
            "FROM pg_catalog.pg_namespace WHERE nspname = 'public'"
        )
        rel_owners = [
            dict(r)
            for r in await conn.fetch(
                """
                SELECT c.relname, c.relkind::text AS relkind,
                       pg_catalog.pg_get_userbyid(c.relowner) AS owner
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'S')
                ORDER BY c.relkind, c.relname
                """
            )
        ]
        proc_owners = [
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
        # Capture BOTH logical metadata AND exact physical `attnum` + `ordinal_position` (F-10)
        columns = [
            dict(r)
            for r in await conn.fetch(
                """
                SELECT col.table_name,
                       col.column_name,
                       col.data_type,
                       col.is_nullable,
                       col.column_default,
                       att.attnum::integer AS attnum,
                       col.ordinal_position::integer AS ordinal_position
                FROM information_schema.columns col
                JOIN pg_catalog.pg_namespace n ON n.nspname = col.table_schema
                JOIN pg_catalog.pg_class c ON c.relnamespace = n.oid AND c.relname = col.table_name
                JOIN pg_catalog.pg_attribute att
                  ON att.attrelid = c.oid
                 AND att.attname = col.column_name
                 AND att.attnum > 0
                 AND NOT att.attisdropped
                WHERE col.table_schema = 'public'
                ORDER BY col.table_name, att.attnum
                """
            )
        ]
        constraints = [
            dict(r)
            for r in await conn.fetch(
                """
                SELECT c.relname AS table_name, con.conname, con.contype::text AS contype,
                       pg_catalog.pg_get_constraintdef(con.oid) AS condef
                FROM pg_catalog.pg_constraint con
                JOIN pg_catalog.pg_class c ON c.oid = con.conrelid
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public'
                ORDER BY c.relname, con.conname
                """
            )
        ]
        indexes = [
            dict(r)
            for r in await conn.fetch(
                """
                SELECT tablename, indexname, indexdef
                FROM pg_catalog.pg_indexes
                WHERE schemaname = 'public'
                ORDER BY tablename, indexname
                """
            )
        ]
        triggers = [
            dict(r)
            for r in await conn.fetch(
                """
                SELECT c.relname AS table_name, t.tgname, pg_catalog.pg_get_triggerdef(t.oid) AS tgdef
                FROM pg_catalog.pg_trigger t
                JOIN pg_catalog.pg_class c ON c.oid = t.tgrelid
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND NOT t.tgisinternal
                ORDER BY c.relname, t.tgname
                """
            )
        ]
        rls_flags = [
            dict(r)
            for r in await conn.fetch(
                """
                SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
                ORDER BY c.relname
                """
            )
        ]
        policies = [
            dict(r)
            for r in await conn.fetch(
                """
                SELECT tablename, policyname, permissive, roles::text[] AS roles, cmd, qual, with_check
                FROM pg_catalog.pg_policies
                WHERE schemaname = 'public'
                ORDER BY tablename, policyname
                """
            )
        ]
        table_grants = [
            dict(r)
            for r in await conn.fetch(
                """
                SELECT c.relname AS table_name,
                       CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_catalog.pg_get_userbyid(a.grantee) END AS grantee,
                       a.privilege_type,
                       a.is_grantable
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                CROSS JOIN LATERAL pg_catalog.aclexplode(
                    COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
                ) a
                WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'S')
                  AND a.grantee <> c.relowner
                ORDER BY c.relname, grantee, a.privilege_type
                """
            )
        ]
        # Capture BOTH has_public_execute AND full non-owner function ACL entries (F-11)
        raw_func_rows = await conn.fetch(
            """
            SELECT p.oid::regprocedure::text AS regprocedure,
                   p.proconfig,
                   EXISTS (
                       SELECT 1
                       FROM pg_catalog.aclexplode(
                           COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))
                       ) a
                       WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE'
                   ) AS has_public_execute,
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
                           FROM pg_catalog.aclexplode(
                               COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))
                           ) a
                           WHERE a.grantee <> p.proowner
                       ),
                       '[]'::jsonb
                   )::text AS non_owner_acl_json
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public'
            ORDER BY regprocedure
            """
        )
        func_acl_and_config = [
            {
                "regprocedure": r["regprocedure"],
                "proconfig": list(r["proconfig"]) if r["proconfig"] is not None else None,
                "has_public_execute": bool(r["has_public_execute"]),
                "non_owner_acl": json.loads(r["non_owner_acl_json"]),
            }
            for r in raw_func_rows
        ]
        roles = [
            dict(r)
            for r in await conn.fetch(
                """
                SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb, rolcanlogin, rolbypassrls
                FROM pg_catalog.pg_roles
                WHERE rolname LIKE 'ordura_%'
                ORDER BY rolname
                """
            )
        ]
        memberships = [
            dict(r)
            for r in await conn.fetch(
                """
                SELECT r.rolname AS role_name, m.rolname AS member_name,
                       am.inherit_option, am.set_option, am.admin_option
                FROM pg_catalog.pg_auth_members am
                JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
                JOIN pg_catalog.pg_roles m ON m.oid = am.member
                WHERE r.rolname LIKE 'ordura_%' OR m.rolname LIKE 'ordura_%'
                ORDER BY r.rolname, m.rolname
                """
            )
        ]
        default_acls = [
            dict(r)
            for r in await conn.fetch(
                """
                SELECT pg_catalog.pg_get_userbyid(d.defaclrole) AS defrole,
                       COALESCE(n.nspname, '<GLOBAL>') AS schema_name,
                       d.defaclobjtype::text AS objtype,
                       d.defaclacl::text AS acl_text
                FROM pg_catalog.pg_default_acl d
                LEFT JOIN pg_catalog.pg_namespace n ON n.oid = d.defaclnamespace
                ORDER BY defrole, schema_name, objtype
                """
            )
        ]

        return {
            "alembic_version": await conn.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1"),
            "ownership": {
                "pg_namespace_nspowner_public": nsp_owner,
                "pg_class_relowner": rel_owners,
                "pg_proc_proowner": proc_owners,
            },
            "structural_and_policies": {
                "columns": columns,
                "constraints": constraints,
                "indexes": indexes,
                "triggers": triggers,
                "rls_flags": rls_flags,
                "policies": policies,
                "table_grants": table_grants,
                "roles": roles,
                "memberships": memberships,
            },
            "acl_and_function_hardening_layer": {
                "func_acl_and_config": func_acl_and_config,
                "pg_default_acl": default_acls,
            },
        }
    finally:
        await conn.close()


def _extract_logical_columns(columns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    logical = [{field: col.get(field) for field in LOGICAL_COLUMN_FIELDS} for col in columns]
    return sorted(logical, key=lambda item: (item["table_name"], item["column_name"]))


def _group_physical_columns_by_table(columns: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for col in columns:
        tbl = col["table_name"]
        grouped.setdefault(tbl, []).append(
            {
                "column_name": col["column_name"],
                "ordinal_position": col.get("ordinal_position"),
                "attnum": col.get("attnum"),
            }
        )
    for tbl, entries in grouped.items():
        if all(e["attnum"] is not None for e in entries):
            entries.sort(key=lambda e: int(e["attnum"]))
        elif all(e["ordinal_position"] is not None for e in entries):
            entries.sort(key=lambda e: int(e["ordinal_position"]))
        for idx, entry in enumerate(entries, start=1):
            if entry["ordinal_position"] is None:
                entry["ordinal_position"] = idx
    return grouped


def _normalize_func_acl_row(row: dict[str, Any]) -> dict[str, Any]:
    proconfig = list(row["proconfig"]) if row.get("proconfig") is not None else None
    has_pub = bool(row.get("has_public_execute", False))
    non_owner_acl = row.get("non_owner_acl")
    if non_owner_acl is not None:
        normalized_acl = sorted(
            [
                {
                    "grantee": str(item["grantee"]),
                    "privilege_type": str(item["privilege_type"]),
                    "is_grantable": bool(item.get("is_grantable", False)),
                }
                for item in non_owner_acl
            ],
            key=lambda x: (x["grantee"], x["privilege_type"], x["is_grantable"]),
        )
    else:
        normalized_acl = None
    return {
        "regprocedure": str(row["regprocedure"]),
        "proconfig": proconfig,
        "has_public_execute": has_pub,
        "non_owner_acl": normalized_acl,
    }


def _compare_acl_and_function_hardening_layer(
    before_layer: dict[str, Any],
    after_layer: dict[str, Any],
) -> dict[str, Any]:
    """
    F-11 Fail-Closed ACL & Function Hardening Comparison.

    Compares BOTH `func_acl_and_config` and `pg_default_acl` between `s1_before` and `s1_after`.
    Accepts ONLY the two exact retained security hardenings defined in `Plan v1.4 §4.4 ب`:
    1. `prevent_audit_log_mutation()` hardened to
       `proconfig == ['search_path=pg_catalog, public, pg_temp']`,
       `has_public_execute == False`, and empty `non_owner_acl` (never regressed).
    2. Global function `pg_default_acl` revocations (`objtype='f'`, `schema_name='<GLOBAL>'`)
       for `ordura_migrator`, `ordura_definer_order_core`, and `ordura_definer_releaser`
       with exact owner-only `acl_text`.

    Rejects ANY other function ACL/`search_path` change or ANY other `pg_default_acl`
    addition, modification, or removal into `undeclared_acl_diffs`.
    """
    declared_retained_changes: list[dict[str, Any]] = []
    undeclared_acl_diffs: dict[str, Any] = {}

    # A. Compare `func_acl_and_config` keyed by full signature `regprocedure`
    before_funcs_raw = before_layer.get("func_acl_and_config", [])
    after_funcs_raw = after_layer.get("func_acl_and_config", [])
    before_funcs = {str(r["regprocedure"]): _normalize_func_acl_row(r) for r in before_funcs_raw}
    after_funcs = {str(r["regprocedure"]): _normalize_func_acl_row(r) for r in after_funcs_raw}

    func_undeclared: dict[str, Any] = {}
    for regproc in sorted(set(before_funcs.keys()) | set(after_funcs.keys())):
        b_row = before_funcs.get(regproc)
        a_row = after_funcs.get(regproc)
        if b_row == a_row:
            continue

        # Only `prevent_audit_log_mutation()` may transition to its exact hardened state
        is_allowed_audit_hardening = (
            regproc == ALLOWED_RETAINED_FUNCTION_REGPROC
            and b_row is not None
            and a_row is not None
            and a_row["proconfig"] == ALLOWED_RETAINED_FUNCTION_PROCONFIG
            and a_row["has_public_execute"] is False
            and (a_row["non_owner_acl"] is None or a_row["non_owner_acl"] == [])
        )
        if is_allowed_audit_hardening:
            declared_retained_changes.append(
                {
                    "change_id": "F-11-PREVENT-AUDIT-LOG-MUTATION-HARDENING",
                    "object_type": "function_acl_and_config",
                    "regprocedure": regproc,
                    "before": b_row,
                    "after": a_row,
                    "reason": (
                        "Declared S1 downgrade security retainment (Plan v1.4 §4.4 ب): "
                        "prevent_audit_log_mutation() retains fixed search_path "
                        "('pg_catalog, public, pg_temp') and zero PUBLIC/non-owner EXECUTE."
                    ),
                }
            )
        else:
            func_undeclared[regproc] = {"before": b_row, "after": a_row}

    if func_undeclared:
        undeclared_acl_diffs["func_acl_and_config"] = func_undeclared

    # B. Compare `pg_default_acl` keyed by (defrole, schema_name, objtype)
    before_dacl_raw = before_layer.get("pg_default_acl", [])
    after_dacl_raw = after_layer.get("pg_default_acl", [])
    before_dacl = {
        (str(r["defrole"]), str(r["schema_name"]), str(r["objtype"])): str(r["acl_text"])
        for r in before_dacl_raw
    }
    after_dacl = {
        (str(r["defrole"]), str(r["schema_name"]), str(r["objtype"])): str(r["acl_text"])
        for r in after_dacl_raw
    }

    dacl_undeclared: dict[str, Any] = {}
    for key in sorted(set(before_dacl.keys()) | set(after_dacl.keys())):
        b_acl = before_dacl.get(key)
        a_acl = after_dacl.get(key)
        if b_acl == a_acl:
            continue

        allowed_acls = ALLOWED_RETAINED_DEFAULT_ACL_ENTRIES.get(key)
        if allowed_acls is not None and a_acl is not None and a_acl in allowed_acls:
            declared_retained_changes.append(
                {
                    "change_id": "F-11-RETAINED-PG-DEFAULT-ACL-REVOCATION",
                    "object_type": "pg_default_acl",
                    "defrole": key[0],
                    "schema_name": key[1],
                    "objtype": key[2],
                    "before_acl_text": b_acl,
                    "after_acl_text": a_acl,
                    "reason": (
                        "Declared S1 downgrade security retainment (Plan v1.4 §4.4 ب): "
                        "global function default PUBLIC EXECUTE revocation for migrator/definer role."
                    ),
                }
            )
        else:
            key_str = f"{key[0]}|{key[1]}|{key[2]}"
            dacl_undeclared[key_str] = {
                "defrole": key[0],
                "schema_name": key[1],
                "objtype": key[2],
                "before_acl_text": b_acl,
                "after_acl_text": a_acl,
            }

    if dacl_undeclared:
        undeclared_acl_diffs["pg_default_acl"] = dacl_undeclared

    acl_exact = len(declared_retained_changes) == 0 and len(undeclared_acl_diffs) == 0
    return {
        "exact_match": acl_exact,
        "declared_retained_changes": declared_retained_changes,
        "undeclared_acl_diffs": undeclared_acl_diffs,
        "func_acl_and_config_before": before_funcs_raw,
        "func_acl_and_config_after": after_funcs_raw,
        "pg_default_acl_before": before_dacl_raw,
        "pg_default_acl_after": after_dacl_raw,
    }


def compare_s1_snapshots(
    s1_before: dict[str, Any],
    s1_after: dict[str, Any],
    *,
    allow_003_delivery_partner_attnum_shift: bool = False,
) -> dict[str, Any]:
    """
    Compares two S1 snapshots (`F-04`, `F-07`, `F-10`, `F-11`, `F-12`) with strict separation between:
    0. Alembic Revision Validation (`F-10`, `F-12`): BOTH snapshots MUST equal the non-overridable
       constant `EXPECTED_S1_ALEMBIC_REVISION` (`314d8a6057e6`). Callers cannot override it.
    1. Ownership (`pg_namespace.nspowner`, `pg_class.relowner`, `pg_proc.proowner`) — ZERO exceptions.
    2. Logical Structure & Policies (column definitions sorted by `(table_name, column_name)`).
    3. Physical Column Order (`attnum` / `ordinal_position`) — explicitly audited per table,
       with ONLY the narrow documented exception for `branch_partner_mappings.delivery_partner_id`
       when `allow_003_delivery_partner_attnum_shift=True` (`003 -> 002 -> 001`).
    4. Retained ACL & Function Hardening Layer (`F-11`): actively compares `func_acl_and_config`
       and `pg_default_acl`, allowing ONLY the declared `Plan v1.4 §4.4 ب` retainments and
       failing `passes_s1_contract` on ANY undeclared ACL/`search_path`/`pg_default_acl` diff.
    """
    # 0. Alembic Revision Validation (F-10, F-12 — strictly locked to EXPECTED_S1_ALEMBIC_REVISION)
    rev_before = s1_before.get("alembic_version")
    rev_after = s1_after.get("alembic_version")
    revision_diffs: dict[str, Any] = {}
    if rev_before != EXPECTED_S1_ALEMBIC_REVISION:
        revision_diffs["before_not_expected_s1"] = {
            "expected": EXPECTED_S1_ALEMBIC_REVISION,
            "actual": rev_before,
        }
    if rev_after != EXPECTED_S1_ALEMBIC_REVISION:
        revision_diffs["after_not_expected_s1"] = {
            "expected": EXPECTED_S1_ALEMBIC_REVISION,
            "actual": rev_after,
        }
    if rev_before != rev_after:
        revision_diffs["before_vs_after_mismatch"] = {
            "before": rev_before,
            "after": rev_after,
        }
    revision_valid = len(revision_diffs) == 0

    # 1. Ownership Layer (F-07 — zero exceptions)
    ownership_diffs: dict[str, Any] = {}
    for key in s1_before["ownership"]:
        if s1_before["ownership"][key] != s1_after["ownership"][key]:
            ownership_diffs[key] = {
                "before": s1_before["ownership"][key],
                "after": s1_after["ownership"][key],
            }
    ownership_exact = len(ownership_diffs) == 0

    # 2. Logical Structure & Policies Layer (F-04, F-10 — excludes physical attnum order)
    logical_diffs: dict[str, Any] = {}
    before_logical_cols = _extract_logical_columns(s1_before["structural_and_policies"]["columns"])
    after_logical_cols = _extract_logical_columns(s1_after["structural_and_policies"]["columns"])
    if before_logical_cols != after_logical_cols:
        logical_diffs["columns_logical"] = {
            "before": before_logical_cols,
            "after": after_logical_cols,
        }
    for key in (
        "constraints",
        "indexes",
        "triggers",
        "rls_flags",
        "policies",
        "table_grants",
        "roles",
        "memberships",
    ):
        if s1_before["structural_and_policies"][key] != s1_after["structural_and_policies"][key]:
            logical_diffs[key] = {
                "before": s1_before["structural_and_policies"][key],
                "after": s1_after["structural_and_policies"][key],
            }
    logical_exact = len(logical_diffs) == 0

    # 3. Physical Column Order Layer (`attnum` & `ordinal_position` — F-10)
    before_phys = _group_physical_columns_by_table(s1_before["structural_and_policies"]["columns"])
    after_phys = _group_physical_columns_by_table(s1_after["structural_and_policies"]["columns"])

    all_tables = sorted(set(before_phys.keys()) | set(after_phys.keys()))
    declared_attnum_exceptions: list[dict[str, Any]] = []
    undeclared_physical_diffs: dict[str, Any] = {}

    for tbl in all_tables:
        b_list = before_phys.get(tbl, [])
        a_list = after_phys.get(tbl, [])
        if b_list == a_list:
            continue

        if (
            allow_003_delivery_partner_attnum_shift
            and tbl == DECLARED_003_BPM_ATTNUM_TABLE
            and [e["column_name"] for e in b_list if e["column_name"] != DECLARED_003_BPM_ATTNUM_COLUMN]
            == EXPECTED_S1_BPM_REST_COLUMNS
            and [e["column_name"] for e in a_list if e["column_name"] != DECLARED_003_BPM_ATTNUM_COLUMN]
            == EXPECTED_S1_BPM_REST_COLUMNS
            and len(b_list) == len(EXPECTED_S1_BPM_REST_COLUMNS) + 1
            and len(a_list) == len(EXPECTED_S1_BPM_REST_COLUMNS) + 1
            and a_list[-1]["column_name"] == DECLARED_003_BPM_ATTNUM_COLUMN
        ):
            b_dp = next(e for e in b_list if e["column_name"] == DECLARED_003_BPM_ATTNUM_COLUMN)
            a_dp = a_list[-1]
            b_rest_attnums = [
                e["attnum"] for e in b_list if e["column_name"] != DECLARED_003_BPM_ATTNUM_COLUMN
            ]
            a_rest_attnums = [
                e["attnum"] for e in a_list if e["column_name"] != DECLARED_003_BPM_ATTNUM_COLUMN
            ]
            b_rest_ordinals = [
                e["ordinal_position"] for e in b_list if e["column_name"] != DECLARED_003_BPM_ATTNUM_COLUMN
            ]
            a_rest_ordinals = [
                e["ordinal_position"] for e in a_list if e["column_name"] != DECLARED_003_BPM_ATTNUM_COLUMN
            ]
            # Strict F-10 single clean round-trip bounds: NEVER accept arbitrary attnum jumps!
            if (
                b_rest_attnums == EXPECTED_S1_BPM_REST_ATTNUMS
                and a_rest_attnums == EXPECTED_S1_BPM_REST_ATTNUMS
                and b_rest_ordinals == EXPECTED_S1_BPM_REST_ATTNUMS
                and a_rest_ordinals == EXPECTED_S1_BPM_REST_ATTNUMS
                and b_dp["attnum"] == EXPECTED_S1_BPM_DP_BEFORE_ATTNUM
                and b_dp["ordinal_position"] == EXPECTED_S1_BPM_DP_BEFORE_ORDINAL
                and a_dp["attnum"] == EXPECTED_S1_BPM_DP_AFTER_ATTNUM
                and a_dp["ordinal_position"] == EXPECTED_S1_BPM_DP_AFTER_ORDINAL
            ):
                declared_attnum_exceptions.append(
                    {
                        "exception_id": "F-10-BPM-DELIVERY-PARTNER-ATTNUM-SHIFT",
                        "table_name": DECLARED_003_BPM_ATTNUM_TABLE,
                        "column_name": DECLARED_003_BPM_ATTNUM_COLUMN,
                        "before_ordinal_position": b_dp["ordinal_position"],
                        "after_ordinal_position": a_dp["ordinal_position"],
                        "before_attnum": b_dp["attnum"],
                        "after_attnum": a_dp["attnum"],
                        "reason": (
                            "Exact single clean 001->002->003->002->001 PostgreSQL physical attnum "
                            "shift (4 -> 10) after DROP COLUMN delivery_partner_id in 003 upgrade() "
                            "and ADD COLUMN delivery_partner_id in 003 downgrade() (with integration_id "
                            "occupying retired slot 9). All other 7 columns preserve exact attnums "
                            "[1, 2, 3, 5, 6, 7, 8]; logical schema is identical."
                        ),
                    }
                )
                continue

        undeclared_physical_diffs[tbl] = {
            "before": b_list,
            "after": a_list,
        }

    physical_exact = len(declared_attnum_exceptions) == 0 and len(undeclared_physical_diffs) == 0

    # 4. Retained ACL & Function Hardening Layer (F-11 — actively compared!)
    acl_report = _compare_acl_and_function_hardening_layer(
        s1_before["acl_and_function_hardening_layer"],
        s1_after["acl_and_function_hardening_layer"],
    )
    acl_exact = acl_report["exact_match"]
    acl_contract_valid = len(acl_report["undeclared_acl_diffs"]) == 0

    full_structural_and_physical_match = (
        revision_valid
        and ownership_exact
        and logical_exact
        and physical_exact
        and acl_contract_valid
    )
    passes_s1_contract = (
        revision_valid
        and ownership_exact
        and logical_exact
        and len(undeclared_physical_diffs) == 0
        and (physical_exact or allow_003_delivery_partner_attnum_shift)
        and acl_contract_valid
    )

    if not passes_s1_contract:
        verdict_label = "FAILED_UNDECLARED_DRIFT"
    elif full_structural_and_physical_match and acl_exact:
        verdict_label = "EXACT_LOGICAL_AND_PHYSICAL_MATCH"
    elif full_structural_and_physical_match:
        verdict_label = "EXACT_LOGICAL_AND_PHYSICAL_MATCH_WITH_DECLARED_ACL_RETAINMENTS"
    elif acl_exact:
        verdict_label = "LOGICAL_MATCH_ONLY__DECLARED_BPM_DELIVERY_PARTNER_ATTNUM_SHIFT"
    else:
        verdict_label = (
            "LOGICAL_MATCH_ONLY__DECLARED_BPM_DELIVERY_PARTNER_ATTNUM_SHIFT_AND_ACL_RETAINMENTS"
        )

    return {
        "alembic_version_before": rev_before,
        "alembic_version_after": rev_after,
        "alembic_revision": {
            "expected_s1_revision": EXPECTED_S1_ALEMBIC_REVISION,
            "before": rev_before,
            "after": rev_after,
            "exact_match": revision_valid,
            "diffs": revision_diffs,
        },
        "allow_003_delivery_partner_attnum_shift": allow_003_delivery_partner_attnum_shift,
        "ownership": {
            "exact_match": ownership_exact,
            "diffs": ownership_diffs,
        },
        "logical_structural_and_policies": {
            "exact_match": logical_exact,
            "diffs": logical_diffs,
        },
        "physical_column_order": {
            "exact_match": physical_exact,
            "declared_attnum_exceptions": declared_attnum_exceptions,
            "undeclared_diffs": undeclared_physical_diffs,
        },
        "retained_acl_and_function_hardening_layer": acl_report,
        "full_structural_and_physical_match": full_structural_and_physical_match,
        "passes_s1_contract": passes_s1_contract,
        "verdict_label": verdict_label,
    }
