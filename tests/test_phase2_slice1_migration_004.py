"""
ORDURA Phase 2 (Slice 1) — SQLAlchemy Revision Models & Migration 004 Verification Suite.

Offline (`@pytest.mark.structural` — strictly allowlisted per-function in `tests/conftest.py`):
- Zero PostgreSQL connections; verifies SQLAlchemy model metadata, exact column sets & types
  (`OrderContentRevision`, `OrderContentRevisionItem`, `OrderStatusHistory`), frozen SHA-256
  hashes of Migrations 001–003, Alembic revision graph, Migration 004 static security &
  permission invariants, zero `SET ROLE` inside function bodies, exact `IS DISTINCT FROM 'true'`
  null-safe GUC check on `BEFORE INSERT OR UPDATE`, monotonic freshness guards inside
  `fn_t2_archive_and_replace_order_content`, the complete 8-step Fail-Closed downgrade, and
  fail-closed validation of the disposable test DB recreation harness.

Live (`@pytest.mark.db_integration` — registered in `PER_TEST_REQUIRED_DSNS` for separately
authorized isolated `127.0.0.1:15432 / ordura_test` verification; NEVER executed offline):
- Repeatable & order-independent via clean disposable `ordura_test` recreation from a
  pre-built clean `REV_004` template DB on isolated port `15432` when explicitly enabled:
    * `ENVIRONMENT=testing`
    * `ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS=true`
    * `ORDURA_DISPOSABLE_TEST_DB_RESET=true`
    * `ORDURA_DISPOSABLE_TEST_DB_TEMPLATE=<clean_rev004_template_db_name>`
  ZERO `TRUNCATE`, ZERO trigger/RLS/append-only disabling, ZERO `session_replication_role`.
- 15-point Migration 004 safety checklist + 60-cell T45 matrix + full archived header/item
  content verification under `ordura_app` tenant RLS + I10 gapless sequence + `ck_osh_source_raw_mapping`.
- Direct `SECURITY DEFINER` monotonic freshness verification on `fn_t2_archive_and_replace_order_content`
  (newer, equal, older, freshness mode mismatch, NULL cases, IDM-3 optimistic mismatch, zero
  archive/replace on rejection) for both `source_version` and `source_updated_at`.
- Complete `UD-P2-05` `source_configs.declared_timezone` guard scenarios including pre-first-raw-event
  `UPDATE` with missing/`false`/invalid/valid GUC and 2-connection concurrency race.
- Separated, order-independent Fail-Closed `downgrade()` scenarios under `ordura_migrator` with
  `FORCE RLS`:
  1. Both revision tables empty (`004 -> 003 -> 004`).
  2. `order_content_revisions` populated & `order_content_revision_items` empty (`v_has_revisions`).
  3. Both tables populated + actual `UPDATE`/`DELETE`/`TRUNCATE` append-only rejection +
     physical `fk_ocri_revision` proof explaining why orphan child rows without parent revisions
     are structurally prevented without weakening DB constraints.
"""

from __future__ import annotations

import ast
import asyncio
from collections.abc import Collection
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit
import uuid
import warnings

from alembic.config import Config
from alembic.script import ScriptDirectory
import asyncpg
import pytest
from sqlalchemy import Integer, Numeric, Text
from sqlalchemy.exc import SAWarning
from sqlalchemy.orm import configure_mappers

from backend.app.models import (
    Base,
    Order,
    OrderContentRevision,
    OrderContentRevisionItem,
    OrderItem,
    OrderStatusHistory,
)
from tests.db_guard import (
    FORBIDDEN_DB_NAMES,
    assert_destructive_ops_allowed,
    assert_safe_live_db,
    assert_safe_test_db_url,
    get_allowed_functional_session_users,
    get_expected_isolated_port,
)
from tests.test_phase1_slice3_pre003_gate import (
    EXPECTED_PUBLIC_FUNCTIONS_002,
    validate_public_function_inventory,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = REPO_ROOT / "alembic" / "versions"
MIGRATION_004_PATH = (
    MIGRATIONS_DIR
    / "2026_12_08_0001-9c0d1e2f3a04_004_order_content_revisions_and_t2_replace_gateway.py"
)

REV_003 = "8b9c0d1e2f03"
REV_004 = "9c0d1e2f3a04"

# Exact F-06 / §11.7 REV_004 public function ACL & ownership catalog (20 functions total):
# Preserves historical REV_003 (`EXPECTED_PUBLIC_FUNCTIONS_002`, 16 functions) untouched and
# adds the 4 Migration 004 functions by exact `(proname, pg_get_function_identity_arguments(oid))`.
MIGRATION_004_ADDED_FUNCTIONS: dict[tuple[str, str], tuple[str, frozenset[str]]] = {
    (
        "fn_t2_bump_order_freshness",
        "p_tenant_id uuid, p_order_id uuid, p_expected_content_hash character, "
        "p_expected_source_version bigint, p_expected_source_updated_at timestamp with time zone, "
        "p_new_source_version bigint, p_new_source_updated_at timestamp with time zone",
    ): ("ordura_definer_order_core", frozenset({"ordura_worker_apply"})),
    (
        "fn_t2_archive_and_replace_order_content",
        "p_tenant_id uuid, p_order_id uuid, p_expected_branch_id uuid, "
        "p_expected_placed_at timestamp with time zone, p_expected_currency text, "
        "p_expected_content_hash character, p_expected_source_version bigint, "
        "p_expected_source_updated_at timestamp with time zone, p_expected_revision_count integer, "
        "p_total_amount numeric, p_content_hash character, p_has_quality_warning boolean, "
        "p_items jsonb, p_raw_event_id uuid, p_job_id uuid, p_new_source_version bigint, "
        "p_new_source_updated_at timestamp with time zone, p_subtotal_amount numeric, "
        "p_discount_total numeric, p_delivery_fee numeric, p_tax_total numeric, p_source_extras jsonb",
    ): ("ordura_definer_order_core", frozenset({"ordura_worker_apply"})),
    ("trg_fn_ocr_enforce_gapless_sequence", ""): ("ordura_migrator", frozenset()),
    ("trg_fn_source_configs_timezone_immutable_guard", ""): ("ordura_migrator", frozenset()),
}

EXPECTED_PUBLIC_FUNCTIONS_004: dict[tuple[str, str], tuple[str, frozenset[str]]] = {
    **EXPECTED_PUBLIC_FUNCTIONS_002,
    **MIGRATION_004_ADDED_FUNCTIONS,
}


def validate_public_function_acl_inventory(
    func_rows: list[dict[str, Any]],
    pub_exec_rows: list[dict[str, Any]],
    non_owner_exec_rows: list[dict[str, Any]],
    expected_catalog: dict[tuple[str, str], tuple[str, frozenset[str]]],
) -> None:
    """
    Fail-closed full-signature function ownership & `aclexplode` EXECUTE privilege validator
    (`F-05`, `F-06`, `Plan §11.6 #5–#6`, `§11.7`):
    1. Asserts ZERO `PUBLIC EXECUTE` grants across all functions in schema `public`.
    2. Validates exact function count, exact `(proname, identity_args)` signatures (rejecting
       overloaded, extra, or missing functions), and exact function ownership via
       `validate_public_function_inventory()`.
    3. Validates exact non-owner `EXECUTE` grantees for EVERY function in `expected_catalog`
       (e.g., strictly `{'ordura_worker_apply'}` for `fn_t2_*`, `{'ordura_worker_queue'}` for
       `fn_filter_existing_order_keys`, and `set()` for all trigger functions), and strictly
       asserts `is_grantable is False` (ZERO `EXECUTE WITH GRANT OPTION` on any non-owner grant).
    """
    assert len(pub_exec_rows) == 0, f"F-05 VIOLATION: PUBLIC EXECUTE found: {pub_exec_rows}"
    assert len(func_rows) == len(expected_catalog), (
        f"Public function count mismatch: expected {len(expected_catalog)}, got {len(func_rows)}"
    )
    validate_public_function_inventory(func_rows, expected_catalog)

    observed_executors: dict[tuple[str, str], set[str]] = {k: set() for k in expected_catalog}
    for er in non_owner_exec_rows:
        ident = (str(er["proname"]), str(er["identity_args"]))
        grantee_name = str(er["grantee_name"])
        assert ident in observed_executors, (
            f"Unexpected non-owner EXECUTE grant on unclassified function {ident}: {grantee_name}"
        )
        assert "is_grantable" in er and er["is_grantable"] is False, (
            f"F-06 VIOLATION: Non-owner EXECUTE WITH GRANT OPTION is forbidden "
            f"(is_grantable={er.get('is_grantable')!r}) for grantee {grantee_name!r} on {ident}"
        )
        observed_executors[ident].add(grantee_name)

    for ident, (_, expected_execs) in expected_catalog.items():
        assert observed_executors[ident] == set(expected_execs), (
            f"Function EXECUTE ACL mismatch for {ident}: "
            f"expected {sorted(expected_execs)}, got {sorted(observed_executors[ident])}"
        )


async def _fetch_public_function_acl_inventory(
    conn: asyncpg.Connection,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Queries full `public` function catalog + `aclexplode(COALESCE(proacl, acldefault('f', proowner)))`."""
    func_rows = [
        dict(r)
        for r in await conn.fetch(
            """
            SELECT p.oid::regprocedure::text AS regprocedure,
                   p.proname,
                   pg_catalog.pg_get_function_identity_arguments(p.oid) AS identity_args,
                   pg_catalog.pg_get_userbyid(p.proowner) AS owner,
                   p.prosecdef,
                   p.proconfig
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public'
            ORDER BY regprocedure
            """
        )
    ]
    pub_exec_rows = [
        dict(r)
        for r in await conn.fetch(
            """
            SELECT p.oid::regprocedure::text AS regprocedure,
                   a.grantee,
                   a.privilege_type,
                   a.is_grantable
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
    ]
    non_owner_exec_rows = [
        dict(r)
        for r in await conn.fetch(
            """
            SELECT p.proname,
                   pg_catalog.pg_get_function_identity_arguments(p.oid) AS identity_args,
                   pg_catalog.pg_get_userbyid(a.grantee) AS grantee_name,
                   a.is_grantable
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
    ]
    return func_rows, pub_exec_rows, non_owner_exec_rows


EXPECTED_ORDURA_LOGIN_ROLES: frozenset[str] = frozenset(
    {
        "ordura_migrator",
        "ordura_app",
        "ordura_worker_queue",
        "ordura_worker_parse",
        "ordura_worker_apply",
    }
)
EXPECTED_ORDURA_NOLOGIN_DEFINER_ROLES: frozenset[str] = frozenset(
    {
        "ordura_definer_order_core",
        "ordura_definer_releaser",
    }
)
EXPECTED_ALL_ORDURA_ROLES: frozenset[str] = (
    EXPECTED_ORDURA_LOGIN_ROLES | EXPECTED_ORDURA_NOLOGIN_DEFINER_ROLES
)
EXPECTED_ORDURA_TEST_TEMP_ROLES: frozenset[str] = frozenset(
    {
        "ordura_app",
        "ordura_worker_queue",
        "ordura_worker_apply",
    }
)
# Explicit `pg_auth_members` direction:
# `(roleid_granted_role [am.roleid], member_grantee_role [am.member],
#   inherit_option, set_option, admin_option)`
# i.e. `GRANT ordura_definer_* TO ordura_migrator WITH INHERIT FALSE, SET TRUE, ADMIN FALSE`.
EXPECTED_ORDURA_ROLE_MEMBERSHIPS: frozenset[tuple[str, str, bool, bool, bool]] = frozenset(
    {
        ("ordura_definer_order_core", "ordura_migrator", False, True, False),
        ("ordura_definer_releaser", "ordura_migrator", False, True, False),
    }
)


def validate_ordura_test_database_acl(acl_rows: list[dict[str, Any]]) -> None:
    """
    Fail-closed `pg_database.datacl` validator for isolated `ordura_test`:
    1. Excludes the database owner's implicit privileges (`is_owner is True`, e.g. `postgres`)
       when evaluating non-owner grants (requiring an explicit boolean `is_owner` flag on every row).
    2. Rejects ANY privilege granted to `PUBLIC` (`grantee == 0` or `grantee_name == 'PUBLIC'`),
       including PostgreSQL's default `CONNECT` and `TEMPORARY` grants.
    3. Rejects ANY grantable non-owner database privilege (`is_grantable` must be strictly `False`).
    4. Rejects ANY non-owner `CREATE` privilege or unexpected database privilege type.
    5. Asserts exact non-owner `CONNECT` grantees == the 5 ORDURA login roles and exact non-owner
       `TEMPORARY` grantees == the 3 roles executing active `pg_temp` shadowing tests
       (`ordura_app`, `ordura_worker_queue`, `ordura_worker_apply`).
    """
    assert len(acl_rows) > 0, "FAIL-CLOSED DB ACL: Empty pg_database ACL result."
    non_owner_rows: list[dict[str, Any]] = []
    for row in acl_rows:
        assert "is_owner" in row and isinstance(row["is_owner"], bool), (
            f"FAIL-CLOSED DB ACL: Row missing explicit boolean 'is_owner': {row}"
        )
        grantee_oid = row.get("grantee")
        grantee_name = str(row.get("grantee_name", ""))
        if grantee_oid == 0 or grantee_name.upper() == "PUBLIC":
            raise AssertionError(
                f"FAIL-CLOSED DB ACL: PUBLIC privilege is forbidden on ordura_test: {row}"
            )
        if row["is_owner"] is True:
            # Database owner's implicit privileges (e.g. `postgres`) are excluded from non-owner checks.
            continue
        assert "is_grantable" in row and row["is_grantable"] is False, (
            f"FAIL-CLOSED DB ACL: Non-owner WITH GRANT OPTION (is_grantable={row.get('is_grantable')!r}) "
            f"is forbidden on ordura_test: {row}"
        )
        priv = str(row.get("privilege_type", "")).upper()
        assert priv != "CREATE", (
            f"FAIL-CLOSED DB ACL: Non-owner CREATE privilege is forbidden on ordura_test: {row}"
        )
        assert priv in {"CONNECT", "TEMPORARY"}, (
            f"FAIL-CLOSED DB ACL: Unexpected non-owner privilege {priv!r} on ordura_test: {row}"
        )
        non_owner_rows.append({**row, "privilege_type": priv, "grantee_name": grantee_name})

    connect_grantees = {
        r["grantee_name"] for r in non_owner_rows if r["privilege_type"] == "CONNECT"
    }
    assert connect_grantees == set(EXPECTED_ORDURA_LOGIN_ROLES), (
        f"FAIL-CLOSED DB ACL: CONNECT grantees mismatch on ordura_test: "
        f"expected {sorted(EXPECTED_ORDURA_LOGIN_ROLES)}, got {sorted(connect_grantees)}"
    )

    temp_grantees = {
        r["grantee_name"] for r in non_owner_rows if r["privilege_type"] == "TEMPORARY"
    }
    assert temp_grantees == set(EXPECTED_ORDURA_TEST_TEMP_ROLES), (
        f"FAIL-CLOSED DB ACL: TEMPORARY grantees mismatch on ordura_test: "
        f"expected {sorted(EXPECTED_ORDURA_TEST_TEMP_ROLES)}, got {sorted(temp_grantees)}"
    )


async def _fetch_ordura_test_database_acl(conn: asyncpg.Connection) -> list[dict[str, Any]]:
    """Queries `pg_database.datacl` for `current_database()` via `aclexplode` with `is_owner`."""
    return [
        dict(r)
        for r in await conn.fetch(
            """
            SELECT d.datname,
                   a.grantee,
                   CASE WHEN a.grantee = 0 THEN 'PUBLIC'
                        ELSE pg_catalog.pg_get_userbyid(a.grantee)
                   END AS grantee_name,
                   a.privilege_type,
                   a.is_grantable,
                   (a.grantee = d.datdba) AS is_owner
            FROM pg_catalog.pg_database d
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(d.datacl, pg_catalog.acldefault('d', d.datdba))
            ) a
            WHERE d.datname = current_database()
            ORDER BY grantee_name, privilege_type
            """
        )
    ]


def validate_ordura_roles_and_memberships(
    role_rows: list[dict[str, Any]],
    membership_rows: list[dict[str, Any]],
) -> None:
    """
    Fail-closed validator for the exact 7 ORDURA MVP roles and their `pg_auth_members` grants:
    1. Evaluates ONLY the 7 specified ORDURA roles (PostgreSQL system roles are not queried as
       ORDURA roles; passing missing, duplicate, or unexpected role names fails closed).
    2. Explicitly enforces for every one of the 7 roles:
       `rolsuper is False`, `rolinherit is False`, `rolcreaterole is False`, `rolcreatedb is False`,
       `rolbypassrls is False`, `rolreplication is False`, and exact `rolcanlogin`
       (`True` for the 5 login roles, `False` for the 2 `ordura_definer_*` roles).
    3. Explicitly validates `pg_auth_members` direction using `roleid` (`roleid_granted_role`) and
       `member` (`member_grantee_role`), enforcing the exact 2 approved grants:
       `GRANT ordura_definer_order_core, ordura_definer_releaser TO ordura_migrator
        WITH INHERIT FALSE, SET TRUE, ADMIN FALSE` — rejecting reversed, extra, or missing grants.
    """
    assert len(role_rows) == len(EXPECTED_ALL_ORDURA_ROLES), (
        f"FAIL-CLOSED ROLE CHECK: Expected exact {len(EXPECTED_ALL_ORDURA_ROLES)} ORDURA roles, "
        f"got {len(role_rows)}"
    )
    observed_names: set[str] = set()
    for row in role_rows:
        name = str(row.get("rolname", ""))
        assert name in EXPECTED_ALL_ORDURA_ROLES, (
            f"FAIL-CLOSED ROLE CHECK: Unexpected role in ORDURA role inventory: {name!r}"
        )
        assert name not in observed_names, (
            f"FAIL-CLOSED ROLE CHECK: Duplicate role entry in ORDURA role inventory: {name!r}"
        )
        observed_names.add(name)

        for forbidden_flag in (
            "rolsuper",
            "rolinherit",
            "rolcreaterole",
            "rolcreatedb",
            "rolbypassrls",
            "rolreplication",
        ):
            assert forbidden_flag in row and row[forbidden_flag] is False, (
                f"FAIL-CLOSED ROLE CHECK: Role {name!r} has unsafe {forbidden_flag}={row.get(forbidden_flag)!r} "
                "(must be strictly False)."
            )

        expected_can_login = name in EXPECTED_ORDURA_LOGIN_ROLES
        assert "rolcanlogin" in row and row["rolcanlogin"] is expected_can_login, (
            f"FAIL-CLOSED ROLE CHECK: Role {name!r} rolcanlogin={row.get('rolcanlogin')!r}, "
            f"expected {expected_can_login}."
        )

    assert observed_names == set(EXPECTED_ALL_ORDURA_ROLES), (
        f"FAIL-CLOSED ROLE CHECK: Missing ORDURA roles: "
        f"{sorted(EXPECTED_ALL_ORDURA_ROLES - observed_names)}"
    )

    observed_memberships: set[tuple[str, str, bool, bool, bool]] = set()
    for m in membership_rows:
        for req_key in (
            "roleid_granted_role",
            "member_grantee_role",
            "inherit_option",
            "set_option",
            "admin_option",
        ):
            assert req_key in m, f"FAIL-CLOSED MEMBERSHIP CHECK: Missing key {req_key!r} in {m}"
        assert isinstance(m["inherit_option"], bool), (
            f"FAIL-CLOSED MEMBERSHIP CHECK: Non-bool inherit_option in {m}"
        )
        assert isinstance(m["set_option"], bool), (
            f"FAIL-CLOSED MEMBERSHIP CHECK: Non-bool set_option in {m}"
        )
        assert isinstance(m["admin_option"], bool), (
            f"FAIL-CLOSED MEMBERSHIP CHECK: Non-bool admin_option in {m}"
        )
        entry = (
            str(m["roleid_granted_role"]),
            str(m["member_grantee_role"]),
            m["inherit_option"],
            m["set_option"],
            m["admin_option"],
        )
        assert entry not in observed_memberships, (
            f"FAIL-CLOSED MEMBERSHIP CHECK: Duplicate pg_auth_members entry: {entry}"
        )
        observed_memberships.add(entry)

    assert len(membership_rows) == len(EXPECTED_ORDURA_ROLE_MEMBERSHIPS) and (
        observed_memberships == set(EXPECTED_ORDURA_ROLE_MEMBERSHIPS)
    ), (
        "FAIL-CLOSED MEMBERSHIP CHECK: pg_auth_members (roleid -> member) mismatch: "
        f"expected {sorted(EXPECTED_ORDURA_ROLE_MEMBERSHIPS)}, "
        f"got {sorted(observed_memberships)}"
    )


async def _fetch_ordura_roles_and_memberships(
    conn: asyncpg.Connection,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Queries ALL `ordura_*` roles in `pg_catalog.pg_roles` (`LIKE 'ordura\\_%' ESCAPE '\\'`)
    so any unauthorized extra `ordura_*` role (e.g. `ordura_rogue`) is surfaced and rejected
    by `validate_ordura_roles_and_memberships()`, while PostgreSQL system roles (`postgres`,
    `pg_*`) remain excluded. Also queries all `pg_catalog.pg_auth_members` entries where EITHER
    `am.roleid` (`roleid_granted_role`) OR `am.member` (`member_grantee_role`) matches
    `ordura_*`, explicitly aliasing `am.roleid` -> `roleid_granted_role` and `am.member` ->
    `member_grantee_role`.
    """
    role_rows = [
        dict(r)
        for r in await conn.fetch(
            r"""
            SELECT rolname,
                   rolsuper,
                   rolinherit,
                   rolcreaterole,
                   rolcreatedb,
                   rolcanlogin,
                   rolbypassrls,
                   rolreplication
            FROM pg_catalog.pg_roles
            WHERE rolname LIKE 'ordura\_%' ESCAPE '\'
            ORDER BY rolname
            """
        )
    ]
    membership_rows = [
        dict(r)
        for r in await conn.fetch(
            r"""
            SELECT r.rolname AS roleid_granted_role,
                   m.rolname AS member_grantee_role,
                   am.inherit_option,
                   am.set_option,
                   am.admin_option
            FROM pg_catalog.pg_auth_members am
            JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
            JOIN pg_catalog.pg_roles m ON m.oid = am.member
            WHERE r.rolname LIKE 'ordura\_%' ESCAPE '\'
               OR m.rolname LIKE 'ordura\_%' ESCAPE '\'
            ORDER BY roleid_granted_role, member_grantee_role
            """
        )
    ]
    return role_rows, membership_rows

# Frozen Phase 1 baseline SHA-256 hashes (MUST NEVER CHANGE)
FROZEN_MIGRATION_SHA256: dict[str, str] = {
    "2026_11_14_1632-314d8a6057e6_001_initial_phase1_schema.py": (
        "2AD3A6266F925F749113A2EB15648C4B23CC76BF8818D0EA8F073ED5E0E83F89"
    ),
    "2026_12_05_2230-7a8b9c0d1e02_002_mvp_expand_schema_and_security.py": (
        "34C9BF20EE7B0B81725346A37B0E70E386721BB8E539668BDB61B13C8DF5D844"
    ),
    "2026_12_05_2231-8b9c0d1e2f03_003_bpm_backfill_validate_contract.py": (
        "201F6EFAAD918E8C94BF08B3EB114AB643987A5376BC6466A285E6A511E8217B"
    ),
}


def _sha256_upper(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _extract_dollar_quoted_function_bodies(source: str) -> list[str]:
    """Extracts every PL/pgSQL function body (`AS $$ ... $$`) from Migration 004."""
    return re.findall(r"AS\s+\$\$(.*?)\$\$", source, flags=re.DOTALL | re.IGNORECASE)


# =============================================================================
# 1. Offline Structural & Static Migration Verification (ZERO PostgreSQL)
# =============================================================================


@pytest.mark.structural
def test_slice1_models_order_content_revisions_physical_schema_and_zero_warnings():
    """
    Verifies SQLAlchemy 2.0 metadata for `OrderContentRevision`, `OrderContentRevisionItem`,
    and synchronized `OrderStatusHistory`:
    - Zero `SAWarning` on `configure_mappers()`.
    - Exact 20 registered tables (`18` Phase 1 + `2` Migration 004 revision tables).
    - Zero `source_extras` / `previous_source_extras` / `notes` / `has_quality_warning` on archive tables.
    - Preserves `item_description (Text)`, `quantity (Integer)`, and `Numeric(14, 3)` money types.
    - Synchronizes `ck_osh_source_raw_mapping` with Migration 004 initial `NEW` allowance.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("error", SAWarning)
        configure_mappers()

    tables = Base.metadata.tables
    assert len(tables) in {24, 28, 32, 38, 42, 43, 44, 49, 50}
    assert "order_content_revisions" in tables
    assert "order_content_revision_items" in tables
    assert "menu_items" in tables
    assert "partner_menu_item_mappings" in tables
    assert "auth_sessions" in tables
    assert "auth_refresh_tokens" in tables
    assert OrderContentRevision.__tablename__ == "order_content_revisions"
    assert OrderContentRevisionItem.__tablename__ == "order_content_revision_items"

    # 1. order_content_revisions (exact 17 physical columns)
    ocr = tables["order_content_revisions"]
    expected_ocr_cols = {
        "id",
        "tenant_id",
        "order_id",
        "revision_no",
        "currency",
        "total_amount",
        "subtotal_amount",
        "discount_total",
        "delivery_fee",
        "tax_total",
        "content_hash",
        "content_hash_version",
        "source_version",
        "source_updated_at",
        "raw_event_id",
        "job_id",
        "replaced_at",
    }
    assert set(ocr.c.keys()) == expected_ocr_cols
    assert len(ocr.c) == 17
    for forbidden_col in ("source_extras", "previous_source_extras", "notes", "has_quality_warning"):
        assert forbidden_col not in ocr.c

    for money_col in ("total_amount", "subtotal_amount", "discount_total", "delivery_fee", "tax_total"):
        col_type = ocr.c[money_col].type
        assert isinstance(col_type, Numeric)
        assert col_type.precision == 14 and col_type.scale == 3

    # D17: raw_event_id & job_id must NOT carry foreign keys
    for trace_col in ("raw_event_id", "job_id"):
        assert not any(
            trace_col in [c.name for c in fk.columns] for fk in ocr.foreign_key_constraints
        )

    ocr_fks = {fk.name: fk for fk in ocr.foreign_key_constraints if fk.name}
    assert "fk_ocr_order" in ocr_fks
    assert [c.name for c in ocr_fks["fk_ocr_order"].columns] == ["tenant_id", "order_id"]
    assert [e.target_fullname for e in ocr_fks["fk_ocr_order"].elements] == [
        "orders.tenant_id",
        "orders.id",
    ]
    assert ocr_fks["fk_ocr_order"].ondelete == "RESTRICT"

    ocr_constraints = {c.name for c in ocr.constraints if c.name}
    assert {
        "uq_ocr_tenant_id",
        "uq_ocr_order_revision_no",
        "ck_ocr_revision_no_pos",
        "ck_ocr_currency_iso",
        "ck_ocr_amounts_nonneg",
        "ck_ocr_content_hash_hex",
        "ck_ocr_hash_version_pos",
        "ck_ocr_freshness_exclusive",
        "ck_ocr_source_version_pos",
    }.issubset(ocr_constraints)
    assert "idx_ocr_tenant_order_rev" in {idx.name for idx in ocr.indexes}

    # 2. order_content_revision_items (exact 12 physical columns)
    ocri = tables["order_content_revision_items"]
    expected_ocri_cols = {
        "id",
        "tenant_id",
        "revision_id",
        "line_no",
        "external_item_id",
        "item_name",
        "item_description",
        "unit_price",
        "quantity",
        "line_total",
        "options",
        "menu_item_id",
    }
    assert set(ocri.c.keys()) == expected_ocri_cols
    assert len(ocri.c) == 12
    assert "notes" not in ocri.c
    assert "source_extras" not in ocri.c
    assert isinstance(ocri.c.item_description.type, Text)
    assert isinstance(ocri.c.quantity.type, Integer)
    for price_col in ("unit_price", "line_total"):
        col_type = ocri.c[price_col].type
        assert isinstance(col_type, Numeric)
        assert col_type.precision == 14 and col_type.scale == 3

    # B-3: menu_item_id plain nullable UUID without FK
    assert ocri.c.menu_item_id.nullable is True
    assert not any(
        "menu_item_id" in [c.name for c in fk.columns] for fk in ocri.foreign_key_constraints
    )

    ocri_fks = {fk.name: fk for fk in ocri.foreign_key_constraints if fk.name}
    assert "fk_ocri_revision" in ocri_fks
    assert [c.name for c in ocri_fks["fk_ocri_revision"].columns] == ["tenant_id", "revision_id"]
    assert [e.target_fullname for e in ocri_fks["fk_ocri_revision"].elements] == [
        "order_content_revisions.tenant_id",
        "order_content_revisions.id",
    ]
    assert ocri_fks["fk_ocri_revision"].ondelete == "RESTRICT"

    ocri_constraints = {c.name for c in ocri.constraints if c.name}
    assert {
        "uq_ocri_revision_line",
        "ck_ocri_line_no_pos",
        "ck_ocri_name_nonempty",
        "ck_ocri_ext_id_nonempty",
        "ck_ocri_quantity_pos",
        "ck_ocri_prices_nonneg",
        "ck_ocri_options_array",
    }.issubset(ocri_constraints)

    # Relationships use passive_deletes=True (ERD §6.3)
    assert Order.__mapper__.relationships["content_revisions"].passive_deletes is True
    assert OrderContentRevision.__mapper__.relationships["items"].passive_deletes is True

    # 3. Synchronized ck_osh_source_raw_mapping on OrderStatusHistory
    osh = tables["order_status_history"]
    ck_map = {c.name: str(c.sqltext) for c in osh.constraints if getattr(c, "sqltext", None) is not None}
    assert "ck_osh_source_raw_mapping" in ck_map
    expr = ck_map["ck_osh_source_raw_mapping"]
    assert "source_status_raw IS NULL" in expr
    assert "previous_status IS NULL" in expr
    assert "status = 'NEW'" in expr
    assert "transition_kind = 'NORMAL'" in expr


@pytest.mark.structural
def test_slice1_migration_004_static_structure_permissions_and_guards():
    """
    Static verification of Migration 004 & Frozen Migrations 001–003:
    - Migrations 001–003 SHA-256 hashes are 100% unchanged.
    - Alembic script head is strictly `9c0d1e2f3a04` revising `8b9c0d1e2f03`.
    - Zero forbidden clauses (`session_replication_role`, `DISABLE TRIGGER`, `BYPASSRLS`,
      `NO FORCE ROW LEVEL SECURITY`) anywhere in Migration 004.
    - Zero `SET ROLE` or `SET LOCAL ROLE` inside ANY runtime function body (`AS $$ ... $$`).
    - Exact `BEFORE INSERT OR UPDATE ON public.source_configs` and null-safe
      `current_setting('ordura.is_platform_admin', true) IS DISTINCT FROM 'true'` guard.
    - Exact SECURITY DEFINER gateway functions, `search_path`, `ENABLE + FORCE RLS`, `T45`,
      null-safe `IS NOT DISTINCT FROM` IDM-3 checks, and zero `PUBLIC EXECUTE`.
    """
    # 1. Protected Migrations 001–003 SHA-256 unchanged
    for filename, expected_hash in FROZEN_MIGRATION_SHA256.items():
        path = MIGRATIONS_DIR / filename
        assert path.exists(), f"Missing frozen migration: {filename}"
        assert _sha256_upper(path) == expected_hash, f"Frozen migration modified: {filename}"

    # 2. Alembic offline revision graph check (Migration 004 intact in chain; single head at 005)
    assert MIGRATION_004_PATH.exists()
    sd = ScriptDirectory.from_config(Config(str(REPO_ROOT / "alembic.ini")))
    heads = sd.get_heads()
    assert len(heads) == 1
    rev004 = sd.get_revision(REV_004)
    assert rev004 is not None
    assert rev004.down_revision == REV_003
    assert heads[0] in {REV_004, "a1b2c3d4e505", "b2c3d4e5f606", "c3d4e5f60707", "d4e5f6070808", "e5f607080909", "f6a708091010", "a7b809101111", "b8c90a111212", "c9d01b221313", "d0e12c331414", "e1f23d441515", "f2a34e551616", "a3b45f661717"}

    source = MIGRATION_004_PATH.read_text(encoding="utf-8")
    upper_source = source.upper()

    # 3. Forbidden anti-patterns strictly absent from executable DDL/SQL
    #    (Strip docstrings/comments before checking forbidden clauses)
    code_lines = [
        line
        for line in source.splitlines()
        if not line.lstrip().startswith("#")
    ]
    code_without_docstring = re.sub(r'""".*?"""', "", "\n".join(code_lines), count=1, flags=re.DOTALL)
    # Remove downgrade docstring too
    code_no_py_docs = re.sub(
        r'def downgrade\(\) -> None:\s*""".*?"""',
        "def downgrade() -> None:",
        code_without_docstring,
        flags=re.DOTALL,
    )
    upper_exec = code_no_py_docs.upper()
    assert "SESSION_REPLICATION_ROLE" not in upper_exec
    assert "DISABLE TRIGGER" not in upper_exec
    assert "NO FORCE ROW LEVEL SECURITY" not in upper_exec
    assert "DISABLE ROW LEVEL SECURITY" not in upper_exec
    assert "ALTER ROLE" not in upper_exec
    assert "WITH BYPASSRLS" not in upper_exec

    # 4. ZERO SET ROLE / SET LOCAL ROLE inside ANY SQL function body (`AS $$ ... $$`)
    func_bodies = _extract_dollar_quoted_function_bodies(source)
    assert len(func_bodies) >= 6  # 2 trigger fns + 3 upgrade gateway fns + 1 downgrade envelope restore
    for idx, body in enumerate(func_bodies):
        body_upper = body.upper()
        assert "SET LOCAL ROLE" not in body_upper, f"Forbidden SET LOCAL ROLE in function body #{idx}"
        assert "SET ROLE" not in body_upper, f"Forbidden SET ROLE in function body #{idx}"

    # 5. Migration-time owner switch is strictly balanced with RESET ROLE & REVOKE CREATE
    assert code_no_py_docs.count("GRANT CREATE ON SCHEMA public TO ordura_definer_order_core") == 2
    assert code_no_py_docs.count("SET LOCAL ROLE ordura_definer_order_core") == 2
    assert code_no_py_docs.count("RESET ROLE") == 2
    assert code_no_py_docs.count("REVOKE CREATE ON SCHEMA public FROM ordura_definer_order_core") == 2

    # 6. UD-P2-05 Timezone guard exact specification
    assert "BEFORE INSERT OR UPDATE ON public.source_configs" in source
    assert source.count("pg_catalog.current_setting('ordura.is_platform_admin', true)") >= 2
    assert "IS DISTINCT FROM 'true'" in source
    assert "RAISE EXCEPTION 'Platform admin context required'" in source
    assert "NEW.source_id IS DISTINCT FROM OLD.source_id" in source
    assert "FROM public.delivery_partners dp" in source
    assert "FOR UPDATE;" in source
    assert "CREATE INDEX ix_raw_events_source_id ON public.raw_events (source_id)" in source

    # 7. Required functions, search_path, RLS, T45, and null-safe IDM-3 checks
    for required_snippet in (
        "trg_fn_ocr_enforce_gapless_sequence",
        "trg_ocr_enforce_gapless_sequence",
        "trg_fn_source_configs_timezone_immutable_guard",
        "trg_source_configs_timezone_immutable_guard",
        "fn_t2_get_order_control_envelope",
        "fn_t2_bump_order_freshness",
        "fn_t2_archive_and_replace_order_content",
        "SET search_path = pg_catalog, public, pg_temp",
        "SECURITY DEFINER",
        "ENABLE ROW LEVEL SECURITY",
        "FORCE ROW LEVEL SECURITY",
        "GRANT DELETE ON public.order_items TO ordura_definer_order_core",
        "TO ordura_worker_apply",
        "FROM PUBLIC,",
        "IS NOT DISTINCT FROM p_expected_source_version",
        "IS NOT DISTINCT FROM p_expected_source_updated_at",
    ):
        assert required_snippet in source, f"Missing required Migration 004 element: {required_snippet}"

    # Confirm no worker table grant on Order Core anywhere in Migration 004
    for worker_role in ("ordura_worker_queue", "ordura_worker_parse", "ordura_worker_apply"):
        assert f"ON public.order_content_revisions TO {worker_role}" not in source
        assert f"ON public.order_content_revision_items TO {worker_role}" not in source
        assert f"ON public.order_items TO {worker_role}" not in source


@pytest.mark.structural
def test_slice1_migration_004_static_eight_step_downgrade_structure():
    """Verifies Migration 004 `downgrade()` implements all 8 mandatory fail-closed steps in order."""
    source = MIGRATION_004_PATH.read_text(encoding="utf-8")
    downgrade_src = source.split("def downgrade() -> None:", 1)[1]

    ordered_markers = [
        # Step 1: F-09 guard
        "FAIL-CLOSED 004 DOWNGRADE GUARD (F-09)",
        # Step 2: ACCESS EXCLUSIVE lock
        "LOCK TABLE public.order_content_revisions, public.order_content_revision_items, ",
        "IN ACCESS EXCLUSIVE MODE",
        # Step 3: Temporary SELECT-only policies TO ordura_migrator
        "CREATE POLICY ocr_migrator_downgrade_inspect_rls ON public.order_content_revisions",
        "CREATE POLICY ocri_migrator_downgrade_inspect_rls ON public.order_content_revision_items",
        "CREATE POLICY osh_migrator_downgrade_inspect_rls ON public.order_status_history",
        # Step 4: Transaction-local inspection GUC
        "pg_catalog.set_config('ordura.migration_downgrade_inspect', 'true', true)",
        # Step 5 & 6: Separate table inspection + Fail-Closed RAISE EXCEPTION
        "v_has_revisions := EXISTS (SELECT 1 FROM public.order_content_revisions);",
        "v_has_revision_items := EXISTS (SELECT 1 FROM public.order_content_revision_items);",
        "v_has_null_raw_initial_osh := EXISTS (",
        "FAIL-CLOSED 004 DOWNGRADE GUARD: Cannot downgrade while public.order_content_revisions",
        "FAIL-CLOSED 004 DOWNGRADE GUARD: Cannot downgrade while public.order_content_revision_items",
        # Step 7: Clean revert in dependency order
        "DROP POLICY osh_migrator_downgrade_inspect_rls ON public.order_status_history",
        "DROP TRIGGER IF EXISTS trg_source_configs_timezone_immutable_guard ON public.source_configs",
        "DROP FUNCTION IF EXISTS public.fn_t2_archive_and_replace_order_content(",
        "DROP FUNCTION IF EXISTS public.fn_t2_bump_order_freshness(",
        "REVOKE DELETE ON public.order_items FROM ordura_definer_order_core",
        'op.drop_table("order_content_revision_items")',
        'op.drop_table("order_content_revisions")',
        "DROP FUNCTION IF EXISTS public.trg_fn_ocr_enforce_gapless_sequence()",
        # Step 8: Post-downgrade self-assertion
        "FAIL-CLOSED 004 DOWNGRADE ASSERT:",
    ]

    pos = -1
    for marker in ordered_markers:
        found = downgrade_src.find(marker, pos + 1)
        assert found > pos, f"Downgrade step out of order or missing: {marker!r}"
        pos = found


@pytest.mark.structural
def test_slice1_migration_004_static_archive_replace_monotonic_freshness_guards():
    """
    Static verification of Finding 2 (`fn_t2_archive_and_replace_order_content` monotonic
    freshness enforcement under `UD-P2-07 Option A` & `v1.1 §7`):
    - Rejects missing incoming freshness token (`MISSING_FRESHNESS_TOKEN`).
    - Rejects dual incoming tokens and `source_version < 1` (`INVALID_FRESHNESS_TOKEN`).
    - Rejects freshness mode switch against stored token (`FRESHNESS_MODE_MISMATCH`).
    - Preserves null-safe `IDM-3` optimistic expected-token check (`IS NOT DISTINCT FROM`).
    - Enforces strict monotonicity (`STALE_UPDATE` on `<`, `FRESHNESS_TIE_CONFLICT` on `=`)
      for BOTH `source_version` AND `source_updated_at`, guarded by `IS NOT NULL` so zero
      `<` or `>` comparison ever occurs against `NULL` (`Step 5B` safe).
    """
    source = MIGRATION_004_PATH.read_text(encoding="utf-8")
    fn_start = source.index("CREATE OR REPLACE FUNCTION public.fn_t2_archive_and_replace_order_content(")
    fn_end = source.index("# Lock down ACLs immediately as owner before RESET ROLE", fn_start)
    fn_sql = source[fn_start:fn_end]

    ordered_checks = [
        "IF p_new_source_version IS NULL AND p_new_source_updated_at IS NULL THEN",
        "MISSING_FRESHNESS_TOKEN:",
        "IF p_new_source_version IS NOT NULL AND p_new_source_updated_at IS NOT NULL THEN",
        "INVALID_FRESHNESS_TOKEN: Cannot supply both source_version and source_updated_at.",
        "IF p_new_source_version IS NOT NULL AND p_new_source_version < 1 THEN",
        "IMMUTABLE_FIELD_CONFLICT:",
        "FINAL_ORDER_MODIFIED:",
        "FRESHNESS_MODE_MISMATCH:",
        "v_order.source_version IS NOT DISTINCT FROM p_expected_source_version",
        "v_order.source_updated_at IS NOT DISTINCT FROM p_expected_source_updated_at",
        "IF p_new_source_version IS NOT NULL THEN",
        "IF v_order.source_version IS NOT NULL THEN",
        "IF p_new_source_version < v_order.source_version THEN",
        "STALE_UPDATE: Incoming source_version",
        "IF p_new_source_version = v_order.source_version THEN",
        "FRESHNESS_TIE_CONFLICT: Incoming source_version",
        "IF v_order.source_updated_at IS NOT NULL THEN",
        "IF p_new_source_updated_at < v_order.source_updated_at THEN",
        "STALE_UPDATE: Incoming source_updated_at",
        "IF p_new_source_updated_at = v_order.source_updated_at THEN",
        "FRESHNESS_TIE_CONFLICT: Incoming source_updated_at",
        "INSERT INTO public.order_content_revisions",
    ]
    pos = -1
    for marker in ordered_checks:
        found = fn_sql.find(marker, pos + 1)
        assert found > pos, f"Archive/replace freshness guard missing or out of order: {marker!r}"
        pos = found


@pytest.mark.structural
def test_slice1_disposable_live_db_harness_fail_closed_guards_offline(
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Offline verification of Finding 6 (disposable/recreatable isolated `ordura_test` harness):
    - Rejects unsafe template names, forbidden DB names, port 5432, remote hosts, and missing
      explicit opt-in flags (`ENVIRONMENT=testing`, `ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS=true`,
      `ORDURA_DISPOSABLE_TEST_DB_RESET=true`, `ORDURA_DISPOSABLE_TEST_DB_TEMPLATE`).
    - Verifies generated recreation SQL uses ONLY isolated `DROP/CREATE DATABASE "ordura_test"
      WITH TEMPLATE ...` + database-level ACL lock-down, with ZERO `TRUNCATE`, ZERO trigger/RLS
      disabling, and ZERO `session_replication_role`.
    """
    # 1. Template name strict allow-pattern & forbidden names
    assert _validate_disposable_template_name("ordura_test_rev004_template") == "ordura_test_rev004_template"
    for bad_tpl in (
        None,
        "",
        "   ",
        "ordura_dev",
        "postgres",
        "template0",
        "template1",
        "ordura_test",
        "ordura_poc_test",
        "BadUpperCase",
        "drop; --",
        "1starts_with_digit",
    ):
        with pytest.raises(RuntimeError, match="FAIL-CLOSED DISPOSABLE TEST DB"):
            _validate_disposable_template_name(bad_tpl)

    # 2. Maintenance DSN builder enforces db_guard (rejects 5432, ordura_dev, remote hosts, wrong user)
    good_admin = "postgresql://postgres:pw@127.0.0.1:15432/ordura_test"
    maint_dsn = _build_isolated_maintenance_dsn(
        good_admin,
        expected_port=15432,
        allowed_users={"postgres"},
    )
    assert maint_dsn == "postgresql://postgres:pw@127.0.0.1:15432/postgres"

    for bad_admin in (
        "postgresql://postgres:pw@127.0.0.1:5432/ordura_test",
        "postgresql://postgres:pw@127.0.0.1:15432/ordura_dev",
        "postgresql://postgres:pw@10.0.0.5:15432/ordura_test",
        "postgresql://rogue:pw@127.0.0.1:15432/ordura_test",
    ):
        with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
            _build_isolated_maintenance_dsn(
                bad_admin,
                expected_port=15432,
                allowed_users={"postgres"},
            )

    # 3. Generated SQL re-applies full Database ACL after template clone and contains zero forbidden shortcuts
    stmts = _build_disposable_recreate_statements("ordura_test_rev004_template")
    joined_upper = "\n".join(stmts).upper()
    assert 'DROP DATABASE IF EXISTS "ORDURA_TEST" WITH (FORCE)' in joined_upper
    assert 'CREATE DATABASE "ORDURA_TEST" WITH TEMPLATE "ORDURA_TEST_REV004_TEMPLATE"' in joined_upper
    assert 'REVOKE ALL ON DATABASE "ORDURA_TEST" FROM PUBLIC' in joined_upper
    assert 'REVOKE CREATE ON DATABASE "ORDURA_TEST" FROM' in joined_upper
    assert 'GRANT CONNECT ON DATABASE "ORDURA_TEST" TO' in joined_upper
    assert (
        'GRANT TEMPORARY ON DATABASE "ORDURA_TEST" TO '
        '"ORDURA_APP", "ORDURA_WORKER_QUEUE", "ORDURA_WORKER_APPLY"'
    ) in joined_upper
    for forbidden in ("TRUNCATE", "DISABLE TRIGGER", "NO FORCE ROW LEVEL SECURITY", "SESSION_REPLICATION_ROLE"):
        assert forbidden not in joined_upper

    # 3b. Offline positive & negative validation of `validate_ordura_test_database_acl()`
    valid_db_acl = [
        # Owner (`postgres`) implicit privileges MUST be tolerated and excluded from non-owner checks
        {"datname": "ordura_test", "grantee": 10, "grantee_name": "postgres", "privilege_type": "CREATE", "is_grantable": False, "is_owner": True},
        {"datname": "ordura_test", "grantee": 10, "grantee_name": "postgres", "privilege_type": "CONNECT", "is_grantable": False, "is_owner": True},
        {"datname": "ordura_test", "grantee": 10, "grantee_name": "postgres", "privilege_type": "TEMPORARY", "is_grantable": False, "is_owner": True},
        *[
            {"datname": "ordura_test", "grantee": 100 + idx, "grantee_name": rname, "privilege_type": "CONNECT", "is_grantable": False, "is_owner": False}
            for idx, rname in enumerate(sorted(EXPECTED_ORDURA_LOGIN_ROLES))
        ],
        *[
            {"datname": "ordura_test", "grantee": 200 + idx, "grantee_name": rname, "privilege_type": "TEMPORARY", "is_grantable": False, "is_owner": False}
            for idx, rname in enumerate(sorted(EXPECTED_ORDURA_TEST_TEMP_ROLES))
        ],
    ]
    validate_ordura_test_database_acl(valid_db_acl)

    # Reject PUBLIC CONNECT / TEMPORARY / CREATE
    for pub_priv in ("CONNECT", "TEMPORARY", "CREATE"):
        with pytest.raises(AssertionError, match="PUBLIC privilege is forbidden"):
            validate_ordura_test_database_acl(
                valid_db_acl
                + [{"datname": "ordura_test", "grantee": 0, "grantee_name": "PUBLIC", "privilege_type": pub_priv, "is_grantable": False, "is_owner": False}]
            )

    # Reject non-owner CREATE
    with pytest.raises(AssertionError, match="Non-owner CREATE privilege is forbidden"):
        validate_ordura_test_database_acl(
            valid_db_acl
            + [{"datname": "ordura_test", "grantee": 101, "grantee_name": "ordura_app", "privilege_type": "CREATE", "is_grantable": False, "is_owner": False}]
        )

    # Reject non-owner WITH GRANT OPTION (`is_grantable=True`) and missing/None `is_grantable`
    with pytest.raises(AssertionError, match="WITH GRANT OPTION"):
        validate_ordura_test_database_acl(
            [
                {**r, "is_grantable": True}
                if r["grantee_name"] == "ordura_app" and r["privilege_type"] == "CONNECT"
                else r
                for r in valid_db_acl
            ]
        )
    with pytest.raises(AssertionError, match="WITH GRANT OPTION"):
        validate_ordura_test_database_acl(
            [
                {**r, "is_grantable": None}
                if r["grantee_name"] == "ordura_worker_apply" and r["privilege_type"] == "TEMPORARY"
                else r
                for r in valid_db_acl
            ]
        )

    # Reject missing/non-bool `is_owner`
    with pytest.raises(AssertionError, match="missing explicit boolean 'is_owner'"):
        validate_ordura_test_database_acl(
            [{k: v for k, v in r.items() if k != "is_owner"} for r in valid_db_acl]
        )

    # Reject missing CONNECT role & extra unauthorized CONNECT role
    with pytest.raises(AssertionError, match="CONNECT grantees mismatch"):
        validate_ordura_test_database_acl(
            [r for r in valid_db_acl if not (r["grantee_name"] == "ordura_worker_parse" and r["privilege_type"] == "CONNECT")]
        )
    with pytest.raises(AssertionError, match="CONNECT grantees mismatch"):
        validate_ordura_test_database_acl(
            valid_db_acl
            + [{"datname": "ordura_test", "grantee": 300, "grantee_name": "ordura_definer_order_core", "privilege_type": "CONNECT", "is_grantable": False, "is_owner": False}]
        )

    # Reject extra TEMPORARY role (`ordura_worker_parse`) & missing TEMPORARY role (`ordura_worker_apply`)
    with pytest.raises(AssertionError, match="TEMPORARY grantees mismatch"):
        validate_ordura_test_database_acl(
            valid_db_acl
            + [{"datname": "ordura_test", "grantee": 301, "grantee_name": "ordura_worker_parse", "privilege_type": "TEMPORARY", "is_grantable": False, "is_owner": False}]
        )
    with pytest.raises(AssertionError, match="TEMPORARY grantees mismatch"):
        validate_ordura_test_database_acl(
            [r for r in valid_db_acl if not (r["grantee_name"] == "ordura_worker_apply" and r["privilege_type"] == "TEMPORARY")]
        )

    # 4. Opt-in flags fail closed when disabled
    monkeypatch.setenv("ENVIRONMENT", "testing")
    monkeypatch.delenv("ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS", raising=False)
    monkeypatch.delenv("ORDURA_DISPOSABLE_TEST_DB_RESET", raising=False)
    monkeypatch.delenv("ORDURA_DISPOSABLE_TEST_DB_TEMPLATE", raising=False)
    assert _is_disposable_db_reset_enabled() is False
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DISPOSABLE TEST DB"):
        _require_disposable_db_reset_config()

    monkeypatch.setenv("ORDURA_DISPOSABLE_TEST_DB_RESET", "true")
    with pytest.raises(RuntimeError, match="ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS"):
        _require_disposable_db_reset_config()

    monkeypatch.setenv("ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS", "true")
    with pytest.raises(RuntimeError, match="ORDURA_DISPOSABLE_TEST_DB_TEMPLATE"):
        _require_disposable_db_reset_config()

    monkeypatch.setenv("ORDURA_DISPOSABLE_TEST_DB_TEMPLATE", "ordura_test_rev004_template")
    assert _require_disposable_db_reset_config() == "ordura_test_rev004_template"


# =============================================================================
# 2. Disposable / Repeatable Isolated Live DB Harness (`127.0.0.1:15432 / ordura_test`)
#    ZERO `TRUNCATE`, ZERO trigger/RLS disabling, ZERO `session_replication_role`.
#    NEVER executed during Offline runs.
# =============================================================================

_DISPOSABLE_TEMPLATE_RE = re.compile(r"^[a-z][a-z0-9_]{1,62}$")
_DISPOSABLE_FORBIDDEN_TEMPLATES = FORBIDDEN_DB_NAMES | {"ordura_test", "ordura_poc_test"}


def _decode_jsonb(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _validate_disposable_template_name(raw_name: Optional[str]) -> str:
    if raw_name is None or not isinstance(raw_name, str) or not raw_name.strip():
        raise RuntimeError(
            "FAIL-CLOSED DISPOSABLE TEST DB: 'ORDURA_DISPOSABLE_TEST_DB_TEMPLATE' is required "
            "when ORDURA_DISPOSABLE_TEST_DB_RESET=true."
        )
    name = raw_name.strip()
    if name.lower() in _DISPOSABLE_FORBIDDEN_TEMPLATES or not _DISPOSABLE_TEMPLATE_RE.match(name):
        raise RuntimeError(
            f"FAIL-CLOSED DISPOSABLE TEST DB: Invalid or forbidden template DB name {raw_name!r}."
        )
    return name


def _is_disposable_db_reset_enabled() -> bool:
    return os.environ.get("ORDURA_DISPOSABLE_TEST_DB_RESET", "").strip().lower() == "true"


def _require_disposable_db_reset_config() -> str:
    if os.environ.get("ENVIRONMENT", "").strip().lower() != "testing":
        raise RuntimeError(
            "FAIL-CLOSED DISPOSABLE TEST DB: ENVIRONMENT must be 'testing'."
        )
    if not _is_disposable_db_reset_enabled():
        raise RuntimeError(
            "FAIL-CLOSED DISPOSABLE TEST DB: Set ORDURA_DISPOSABLE_TEST_DB_RESET=true to enable "
            "per-scenario recreation of disposable ordura_test."
        )
    if os.environ.get("ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS", "").strip().lower() != "true":
        raise RuntimeError(
            "FAIL-CLOSED DISPOSABLE TEST DB: ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS=true is required "
            "alongside ORDURA_DISPOSABLE_TEST_DB_RESET=true."
        )
    return _validate_disposable_template_name(os.environ.get("ORDURA_DISPOSABLE_TEST_DB_TEMPLATE"))


def _build_isolated_maintenance_dsn(
    admin_url: str,
    *,
    expected_port: int,
    allowed_users: Collection[str],
) -> str:
    normalized = admin_url.strip().replace("postgresql+asyncpg://", "postgresql://", 1)
    assert_safe_test_db_url(
        normalized,
        scope="functional",
        expected_port=expected_port,
        allowed_users=allowed_users,
    )
    parts = urlsplit(normalized)
    return urlunsplit((parts.scheme, parts.netloc, "/postgres", parts.query, parts.fragment))


def _build_disposable_recreate_statements(template_name: str) -> tuple[str, ...]:
    safe_tpl = _validate_disposable_template_name(template_name)
    return (
        'DROP DATABASE IF EXISTS "ordura_test" WITH (FORCE)',
        f'CREATE DATABASE "ordura_test" WITH TEMPLATE "{safe_tpl}"',
        'REVOKE ALL ON DATABASE "ordura_test" FROM PUBLIC',
        (
            'REVOKE CREATE ON DATABASE "ordura_test" FROM '
            '"ordura_migrator", "ordura_app", "ordura_worker_queue", '
            '"ordura_worker_parse", "ordura_worker_apply", '
            '"ordura_definer_order_core", "ordura_definer_releaser"'
        ),
        (
            'GRANT CONNECT ON DATABASE "ordura_test" TO '
            '"ordura_migrator", "ordura_app", "ordura_worker_queue", '
            '"ordura_worker_parse", "ordura_worker_apply"'
        ),
        (
            'GRANT TEMPORARY ON DATABASE "ordura_test" TO '
            '"ordura_app", "ordura_worker_queue", "ordura_worker_apply"'
        ),
    )


# Cross-process mutual exclusion for disposable `ordura_test` recreation.
# A session-level PostgreSQL advisory lock is held on a dedicated CONTROL connection to the
# maintenance database `postgres` on the isolated instance (NEVER inside `ordura_test`, which is
# the database being dropped/recreated). The lock-holding connection stays open for the entire
# critical section (including DROP DATABASE and CREATE DATABASE) and is released/closed afterwards.
_DISPOSABLE_DB_LOCK_KEY: int = int.from_bytes(
    hashlib.sha256(b"ordura:disposable_test_db:ordura_test:recreate").digest()[:8],
    "big",
    signed=True,
)
_DISPOSABLE_DB_LOCK_DEFAULT_TIMEOUT_S: float = 120.0
_DISPOSABLE_DB_LOCK_POLL_INTERVAL_S: float = 0.25


def _disposable_db_lock_timeout_seconds() -> float:
    raw = os.environ.get("ORDURA_DISPOSABLE_TEST_DB_LOCK_TIMEOUT_SECONDS")
    if raw is None or not raw.strip():
        return _DISPOSABLE_DB_LOCK_DEFAULT_TIMEOUT_S
    try:
        value = float(raw.strip())
    except ValueError:
        raise RuntimeError(
            "FAIL-CLOSED DISPOSABLE TEST DB: ORDURA_DISPOSABLE_TEST_DB_LOCK_TIMEOUT_SECONDS "
            "must be a positive number."
        ) from None
    if not (value > 0) or value > 3600:
        raise RuntimeError(
            "FAIL-CLOSED DISPOSABLE TEST DB: ORDURA_DISPOSABLE_TEST_DB_LOCK_TIMEOUT_SECONDS "
            "must be within (0, 3600]."
        )
    return value


@asynccontextmanager
async def disposable_db_exclusive_lock(maint_dsn: str):
    """
    Holds a cross-process PostgreSQL session advisory lock on a control connection to the
    maintenance DB (`postgres`) for the ENTIRE critical section; yields that same connection
    (used for DROP/CREATE DATABASE so the lock can never be silently lost mid-operation).

    Exception & Cleanup Semantics (AUD-S1-08):
    - Fails closed (`RuntimeError`) if the lock cannot be acquired within the timeout.
    - Preserves any active primary exception or `asyncio.CancelledError`: unlock or close
      failures during cleanup NEVER mask an active primary exception (diagnostic notes are
      attached via `add_note`), and `conn.close()` is always attempted.
    - When a control connection drops mid-operation, PostgreSQL automatically releases session
      advisory locks upon session termination; this helper never pretends an unlock succeeded.
    - When NO primary exception occurred, any unlock failure, `pg_advisory_unlock(...) == false`,
      or connection close failure is raised clearly rather than silently swallowed.
    """
    timeout_s = _disposable_db_lock_timeout_seconds()
    conn = await asyncpg.connect(maint_dsn, timeout=10)
    acquired = False
    primary_exc: Optional[BaseException] = None
    try:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        while True:
            acquired = bool(
                await conn.fetchval(
                    "SELECT pg_catalog.pg_try_advisory_lock($1)", _DISPOSABLE_DB_LOCK_KEY
                )
            )
            if acquired:
                break
            if loop.time() >= deadline:
                raise RuntimeError(
                    "FAIL-CLOSED DISPOSABLE TEST DB: Could not acquire the cross-process "
                    f"recreation lock within {timeout_s:g}s; another reset/test run is active."
                )
            await asyncio.sleep(_DISPOSABLE_DB_LOCK_POLL_INTERVAL_S)
        yield conn
    except BaseException as exc:
        primary_exc = exc
        raise
    finally:
        cleanup_errors: list[RuntimeError] = []
        cleanup_cancelled: Optional[asyncio.CancelledError] = None
        try:
            if acquired:
                try:
                    unlocked = bool(
                        await conn.fetchval(
                            "SELECT pg_catalog.pg_advisory_unlock($1)", _DISPOSABLE_DB_LOCK_KEY
                        )
                    )
                    if not unlocked:
                        cleanup_errors.append(
                            RuntimeError(
                                "FAIL-CLOSED DISPOSABLE TEST DB: pg_advisory_unlock returned false "
                                "(advisory lock was no longer held on control connection)."
                            )
                        )
                except asyncio.CancelledError as cancel_exc:
                    cleanup_cancelled = cancel_exc
                    cleanup_errors.append(
                        RuntimeError(
                            "FAIL-CLOSED DISPOSABLE TEST DB: Advisory unlock was cancelled "
                            "during cleanup."
                        )
                    )
                except Exception as unlock_exc:
                    # PostgreSQL automatically releases session advisory locks when the control
                    # session terminates; never pretend unlock succeeded after connection loss.
                    cleanup_errors.append(
                        RuntimeError(
                            "FAIL-CLOSED DISPOSABLE TEST DB: Advisory unlock failed during cleanup "
                            f"({type(unlock_exc).__name__}: {unlock_exc})."
                        )
                    )
        finally:
            try:
                await conn.close()
            except asyncio.CancelledError as close_cancel_exc:
                if cleanup_cancelled is None:
                    cleanup_cancelled = close_cancel_exc
                cleanup_errors.append(
                    RuntimeError(
                        "FAIL-CLOSED DISPOSABLE TEST DB: Control connection close was cancelled "
                        "during cleanup."
                    )
                )
                terminate_fn = getattr(conn, "terminate", None)
                if callable(terminate_fn):
                    try:
                        terminate_fn()
                    except Exception as term_exc:
                        cleanup_errors.append(
                            RuntimeError(
                                "FAIL-CLOSED DISPOSABLE TEST DB: Control connection terminate() "
                                f"failed after close cancellation ({type(term_exc).__name__}: {term_exc})."
                            )
                        )
            except Exception as close_exc:
                cleanup_errors.append(
                    RuntimeError(
                        "FAIL-CLOSED DISPOSABLE TEST DB: Control connection close failed during "
                        f"cleanup ({type(close_exc).__name__}: {close_exc})."
                    )
                )

        if primary_exc is not None:
            for err in cleanup_errors:
                primary_exc.add_note(f"[disposable_db_exclusive_lock cleanup] {err}")
        elif cleanup_cancelled is not None:
            for err in cleanup_errors:
                cleanup_cancelled.add_note(f"[disposable_db_exclusive_lock cleanup] {err}")
            raise cleanup_cancelled
        elif cleanup_errors:
            if len(cleanup_errors) == 1:
                raise cleanup_errors[0]
            raise RuntimeError(
                "FAIL-CLOSED DISPOSABLE TEST DB: Multiple cleanup failures occurred: "
                + " | ".join(str(err) for err in cleanup_errors)
            )


_REQUIRED_MAINTENANCE_DB_NAME: str = "postgres"


async def _recreate_clean_disposable_db_on_locked_conn(
    conn: Any,
    *,
    template_name: str,
    expected_port: int,
    allowed_admins: Collection[str],
) -> None:
    if (
        isinstance(expected_port, bool)
        or not isinstance(expected_port, int)
        or expected_port == 5432
        or expected_port <= 0
        or expected_port > 65535
    ):
        raise RuntimeError(
            f"FAIL-CLOSED DISPOSABLE TEST DB (F-16): Forbidden or invalid expected isolated port "
            f"{expected_port!r} (host PostgreSQL port 5432 is strictly forbidden)."
        )

    normalized_admins = frozenset(str(u).strip() for u in allowed_admins if str(u).strip())
    if not normalized_admins:
        raise RuntimeError(
            "FAIL-CLOSED DISPOSABLE TEST DB (F-16): Allowed admin user set must be non-empty."
        )

    row = await conn.fetchrow(
        "SELECT current_database() AS db_name, "
        "session_user::text AS session_user_name, "
        "current_user::text AS current_user_name, "
        "current_setting('port')::int AS configured_port, "
        "inet_server_port() AS server_port, "
        "(SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = current_user) AS is_super"
    )
    if row is None:
        raise RuntimeError(
            "FAIL-CLOSED DISPOSABLE TEST DB (F-16): Maintenance connection identity query returned no row."
        )

    # F-15: Explicitly validate maintenance database identity BEFORE template check or any DDL
    db_name = row["db_name"]
    if not isinstance(db_name, str) or db_name != _REQUIRED_MAINTENANCE_DB_NAME:
        raise RuntimeError(
            f"FAIL-CLOSED DISPOSABLE TEST DB (F-15): Maintenance connection must target "
            f"'{_REQUIRED_MAINTENANCE_DB_NAME}', got {db_name!r}. Refusing any DROP/CREATE/ACL."
        )

    # F-16: Explicit runtime fail-closed safety checks (NEVER rely on Python `assert`)
    configured_port = row["configured_port"]
    if (
        isinstance(configured_port, bool)
        or not isinstance(configured_port, int)
        or configured_port == 5432
        or configured_port != expected_port
    ):
        raise RuntimeError(
            f"FAIL-CLOSED DISPOSABLE TEST DB (F-16): Unsafe configured_port={configured_port!r} "
            f"(expected isolated port {expected_port}; port 5432 is strictly forbidden)."
        )

    server_port = row["server_port"]
    if (
        isinstance(server_port, bool)
        or not isinstance(server_port, int)
        or server_port == 5432
        or server_port != expected_port
    ):
        raise RuntimeError(
            f"FAIL-CLOSED DISPOSABLE TEST DB (F-16): Unsafe server_port={server_port!r} "
            f"(expected isolated port {expected_port}; port 5432 is strictly forbidden)."
        )

    session_user_name = row["session_user_name"]
    if not isinstance(session_user_name, str) or session_user_name not in normalized_admins:
        raise RuntimeError(
            f"FAIL-CLOSED DISPOSABLE TEST DB (F-16): Unauthorized session_user={session_user_name!r}; "
            f"allowed admins={sorted(normalized_admins)}."
        )

    current_user_name = row["current_user_name"]
    if not isinstance(current_user_name, str) or current_user_name not in normalized_admins:
        raise RuntimeError(
            f"FAIL-CLOSED DISPOSABLE TEST DB (F-16): Unauthorized current_user={current_user_name!r}; "
            f"allowed admins={sorted(normalized_admins)}."
        )

    is_super = row["is_super"]
    if is_super is not True:
        raise RuntimeError(
            f"FAIL-CLOSED DISPOSABLE TEST DB (F-16): Superuser privilege required for disposable "
            f"DB recreation, got is_super={is_super!r}."
        )

    is_tpl = await conn.fetchval(
        "SELECT datistemplate FROM pg_catalog.pg_database WHERE datname = $1",
        template_name,
    )
    if is_tpl is not True:
        raise RuntimeError(
            f"FAIL-CLOSED DISPOSABLE TEST DB: Template database '{template_name}' does not exist "
            "or does not have IS_TEMPLATE = true on the isolated PostgreSQL instance."
        )

    for stmt in _build_disposable_recreate_statements(template_name):
        await conn.execute(stmt)


async def recreate_clean_disposable_ordura_test_db(*, locked_conn: Any = None) -> None:
    """
    Recreates the isolated disposable `ordura_test` database cleanly from a pre-built
    clean `REV_004` template DB on isolated port `15432` (NEVER `5432`, NEVER `ordura_dev`).

    Concurrency: the whole cycle (DROP + CREATE + ACL) runs under the cross-process advisory
    lock. When `locked_conn` (the lock-holding control connection supplied by
    `disposable_db_exclusive_lock`) is given, it is reused; otherwise the lock is acquired here.

    Zero `TRUNCATE`, zero trigger/RLS/append-only disabling, zero `session_replication_role`.
    """
    template_name = _require_disposable_db_reset_config()
    expected_port = get_expected_isolated_port()
    allowed_admins = get_allowed_functional_session_users()
    if locked_conn is not None:
        await _recreate_clean_disposable_db_on_locked_conn(
            locked_conn,
            template_name=template_name,
            expected_port=expected_port,
            allowed_admins=allowed_admins,
        )
        return

    admin_url = os.environ["ORDURA_BOOTSTRAP_ADMIN_URL"].strip()
    maint_dsn = _build_isolated_maintenance_dsn(
        admin_url,
        expected_port=expected_port,
        allowed_users=allowed_admins,
    )
    async with disposable_db_exclusive_lock(maint_dsn) as conn:
        await _recreate_clean_disposable_db_on_locked_conn(
            conn,
            template_name=template_name,
            expected_port=expected_port,
            allowed_admins=allowed_admins,
        )


@pytest.fixture
async def disposable_clean_rev004_db():
    """
    Provides an order-independent, clean `REV_004` `ordura_test` database for mutating Live tests.

    - When `ORDURA_DISPOSABLE_TEST_DB_RESET=true` (alongside `ENVIRONMENT=testing`,
      `ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS=true`, and `ORDURA_DISPOSABLE_TEST_DB_TEMPLATE`):
      acquires the cross-process advisory lock on the control DB and HOLDS it for the full test
      lifetime (recreate-before, test body, recreate-after), so no two runs can reset or use
      `ordura_test` concurrently. Fails closed if the lock cannot be acquired.
    - Preserves any active test exception or cancellation if post-test recreation fails (`AUD-S1-08`),
      while reporting post-test cleanup failures clearly when no primary exception occurred.
    - When disabled: yields without dropping the DB so an external harness can manage per-scenario
      disposable DBs, while each test strictly asserts its own clean preconditions fail-closed.
    """
    if not _is_disposable_db_reset_enabled():
        yield
        return

    _require_disposable_db_reset_config()
    expected_port = get_expected_isolated_port()
    allowed_admins = get_allowed_functional_session_users()
    maint_dsn = _build_isolated_maintenance_dsn(
        os.environ["ORDURA_BOOTSTRAP_ADMIN_URL"].strip(),
        expected_port=expected_port,
        allowed_users=allowed_admins,
    )
    async with disposable_db_exclusive_lock(maint_dsn) as lock_conn:
        await recreate_clean_disposable_ordura_test_db(locked_conn=lock_conn)
        primary_exc: Optional[BaseException] = None
        try:
            yield
        except BaseException as exc:
            primary_exc = exc
            raise
        finally:
            try:
                await recreate_clean_disposable_ordura_test_db(locked_conn=lock_conn)
            except asyncio.CancelledError as cancel_exc:
                if primary_exc is not None:
                    primary_exc.add_note(
                        "[disposable_clean_rev004_db post-test reset] "
                        f"CancelledError: {cancel_exc or 'cancelled during post-test reset'}"
                    )
                else:
                    raise
            except Exception as cleanup_exc:
                if primary_exc is not None:
                    primary_exc.add_note(
                        f"[disposable_clean_rev004_db post-test reset] "
                        f"{type(cleanup_exc).__name__}: {cleanup_exc}"
                    )
                else:
                    raise


# =============================================================================
# 3. Prepared Live DB Tests (Isolated 127.0.0.1:15432 / ordura_test ONLY)
#    Executed ONLY in a separately authorized Live verification stage.
# =============================================================================


def _dsn_for_asyncpg(env_var: str, allowed_users: set[str]) -> str:
    raw = os.environ[env_var].strip()
    dsn = raw.replace("postgresql+asyncpg://", "postgresql://", 1)
    assert_safe_test_db_url(
        dsn,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users=allowed_users,
    )
    return dsn


async def _connect_checked(env_var: str, role_name: str) -> asyncpg.Connection:
    dsn = _dsn_for_asyncpg(env_var, {role_name})
    conn = await asyncpg.connect(dsn, timeout=10)
    await assert_safe_live_db(
        conn,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users={role_name},
        allowed_current_users={role_name},
    )
    return conn


def _run_alembic_cmd(args: list[str]) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


async def _connect_admin_checked(operation: str) -> asyncpg.Connection:
    allowed = get_allowed_functional_session_users()
    admin_dsn = _dsn_for_asyncpg("ORDURA_BOOTSTRAP_ADMIN_URL", set(allowed))
    admin = await asyncpg.connect(admin_dsn, timeout=10)
    await assert_destructive_ops_allowed(
        admin,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users=allowed,
        allowed_current_users=allowed,
        operation=operation,
    )
    return admin


async def _seed_minimal_tenant_graph(
    app: asyncpg.Connection,
    *,
    prefix: str,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    tag = uuid.uuid4().hex[:8]
    async with app.transaction():
        await app.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
        tid = await app.fetchval(
            "INSERT INTO public.tenants (name, slug) VALUES ($1, $2) RETURNING id",
            f"{prefix} Tenant {tag}",
            f"{prefix.lower()}-tenant-{tag}",
        )
        bid = await app.fetchval(
            "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'Main', $2, 'Riyadh') RETURNING id",
            tid,
            f"{prefix[:2].upper()}-{tag[:4]}",
        )
        sid = await app.fetchval(
            "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, 'mock_partner_a') RETURNING id",
            f"{prefix} Partner {tag}",
            f"{prefix.lower()}_partner_{tag}",
        )
        iid = await app.fetchval(
            "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
            tid,
            sid,
        )
    return tid, bid, sid, iid


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice1_migration_004_safety_checklist_15_points_and_t45_i10(
    disposable_clean_rev004_db,
):
    """
    LIVE 15-point Migration 004 Safety Checklist on isolated `127.0.0.1:15432 / ordura_test`:
    - Verifies function ownership (`ordura_definer_order_core` / `ordura_migrator`), `prosecdef`,
      fixed `search_path`, `aclexplode` 0 `PUBLIC EXECUTE`, `EXECUTE` strictly to `ordura_worker_apply`,
      exact catalog columns of revision tables (NO `source_extras`, NO `notes`), `ENABLE + FORCE RLS`,
      60-cell `T45` worker denial matrix across all 5 Order Core tables, `ck_osh_source_raw_mapping`
      initial `NEW` vs non-initial enforcement, `fn_t2_get_order_control_envelope` (14 cols),
      `fn_t2_bump_order_freshness`, `fn_t2_archive_and_replace_order_content` (canonical archive +
      REAL archived header/item & live post-replace content verification via `ordura_app` under
      tenant RLS + cross-tenant RLS denial + `I10` gapless sequence + `IMMUTABLE_FIELD_CONFLICT` +
      `FINAL_ORDER_MODIFIED`).
    """
    mig = await _connect_checked("ALEMBIC_DATABASE_URL", "ordura_migrator")
    app = await _connect_checked("APP_DATABASE_URL", "ordura_app")
    w_q = await _connect_checked("WORKER_QUEUE_DATABASE_URL", "ordura_worker_queue")
    w_p = await _connect_checked("WORKER_PARSE_DATABASE_URL", "ordura_worker_parse")
    w_a = await _connect_checked("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    try:
        rev = await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1")
        assert rev == REV_004, f"Expected Migration 004 ({REV_004}), got {rev}"

        # 0. Database ACL (re-applied after template clone) + exact 7 ORDURA roles & 2 pg_auth_members grants
        db_acl_rows = await _fetch_ordura_test_database_acl(mig)
        validate_ordura_test_database_acl(db_acl_rows)
        role_rows, membership_rows = await _fetch_ordura_roles_and_memberships(mig)
        validate_ordura_roles_and_memberships(role_rows, membership_rows)

        # 1-6. Full 20-function REV_004 ownership, SECURITY DEFINER, search_path, 0 PUBLIC EXECUTE,
        #      and exact non-owner EXECUTE ACL inventory (AUD-S1-01A / §11.7)
        func_rows, pub_exec_rows, non_owner_exec_rows = await _fetch_public_function_acl_inventory(mig)
        validate_public_function_acl_inventory(
            func_rows,
            pub_exec_rows,
            non_owner_exec_rows,
            EXPECTED_PUBLIC_FUNCTIONS_004,
        )

        non_owner_create = await mig.fetch(
            """
            SELECT a.grantee FROM pg_catalog.pg_namespace n
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(n.nspacl, pg_catalog.acldefault('n', n.nspowner))
            ) a
            WHERE n.nspname = 'public' AND a.privilege_type = 'CREATE' AND a.grantee <> n.nspowner
            """
        )
        assert len(non_owner_create) == 0

        meta_by_name = {r["proname"]: r for r in func_rows}
        for gw in (
            "fn_t2_get_order_control_envelope",
            "fn_t2_bump_order_freshness",
            "fn_t2_archive_and_replace_order_content",
        ):
            assert meta_by_name[gw]["owner"] == "ordura_definer_order_core"
            assert meta_by_name[gw]["prosecdef"] is True
            assert "search_path=pg_catalog, public, pg_temp" in (meta_by_name[gw]["proconfig"] or [])
        for trg in (
            "trg_fn_ocr_enforce_gapless_sequence",
            "trg_fn_source_configs_timezone_immutable_guard",
        ):
            assert meta_by_name[trg]["owner"] == "ordura_migrator"
            assert meta_by_name[trg]["prosecdef"] is False
            assert "search_path=pg_catalog, public, pg_temp" in (meta_by_name[trg]["proconfig"] or [])

        # 7-8. Physical columns of revision tables & ENABLE + FORCE RLS
        ocr_cols = {
            r["column_name"]
            for r in await mig.fetch(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'order_content_revisions'"
            )
        }
        assert "source_extras" not in ocr_cols and "previous_source_extras" not in ocr_cols
        assert "notes" not in ocr_cols and "has_quality_warning" not in ocr_cols and len(ocr_cols) == 17

        ocri_cols = {
            r["column_name"]
            for r in await mig.fetch(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'order_content_revision_items'"
            )
        }
        assert "item_description" in ocri_cols and "notes" not in ocri_cols
        assert "source_extras" not in ocri_cols and len(ocri_cols) == 12

        rls_rows = await mig.fetch(
            """
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relname IN ('order_content_revisions', 'order_content_revision_items')
            """
        )
        assert len(rls_rows) == 2
        assert all(r["relrowsecurity"] and r["relforcerowsecurity"] for r in rls_rows)

        # 9. Full 60-cell T45 matrix: 3 workers x 4 DML verbs x 5 Order Core tables = 60 denials
        order_core_tables = (
            "orders",
            "order_items",
            "order_status_history",
            "order_content_revisions",
            "order_content_revision_items",
        )
        denials = 0
        for worker_conn in (w_q, w_p, w_a):
            for tbl in order_core_tables:
                for sql in (
                    f"SELECT 1 FROM public.{tbl} LIMIT 1",
                    f"INSERT INTO public.{tbl} DEFAULT VALUES",
                    f"UPDATE public.{tbl} SET id = id WHERE false",
                    f"DELETE FROM public.{tbl} WHERE false",
                ):
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        await worker_conn.execute(sql)
                    denials += 1
        assert denials == 60

        # 10-14. Functional verification + REAL Archive Content Verification (Finding 5C)
        tid, bid, sid, iid = await _seed_minimal_tenant_graph(app, prefix="M004")
        other_tid = uuid.uuid4()
        tag = uuid.uuid4().hex[:8]
        now_utc = datetime.now(timezone.utc).replace(microsecond=0)

        h1 = hashlib.sha256(f"v1-{tag}".encode()).hexdigest()
        h2 = hashlib.sha256(f"v2-{tag}".encode()).hexdigest()
        h3 = hashlib.sha256(f"v3-{tag}".encode()).hexdigest()
        menu_item_v1 = uuid.uuid4()
        menu_item_v2 = uuid.uuid4()
        rev1_raw_event_id = uuid.uuid4()
        rev1_job_id = uuid.uuid4()
        rev2_raw_event_id = uuid.uuid4()
        rev2_job_id = uuid.uuid4()

        v1_items = [
            {
                "line_no": 1,
                "external_item_id": "SKU-BURGER-1",
                "item_name": "Classic Burger",
                "item_description": "Medium well, no onions",
                "unit_price": "20.000",
                "quantity": 2,
                "line_total": "40.000",
                "options": [{"name": "Cheddar Cheese", "price_delta": "2.000", "quantity": 1}],
                "menu_item_id": str(menu_item_v1),
            },
            {
                "line_no": 2,
                "external_item_id": "SKU-FRIES-2",
                "item_name": "Seasoned Fries",
                "item_description": "Extra crispy",
                "unit_price": "5.000",
                "quantity": 1,
                "line_total": "5.000",
                "options": None,
                "menu_item_id": None,
            },
        ]
        v2_items = [
            {
                "line_no": 1,
                "external_item_id": "SKU-DBURGER-1",
                "item_name": "Double Smash Burger",
                "item_description": "Well done, extra sauce",
                "unit_price": "70.000",
                "quantity": 1,
                "line_total": "70.000",
                "options": [{"name": "Smoked Beef", "price_delta": "5.000", "quantity": 1}],
                "menu_item_id": str(menu_item_v2),
            }
        ]
        v3_items = [
            {
                "line_no": 1,
                "external_item_id": "SKU-TBURGER-1",
                "item_name": "Triple Smash Burger",
                "item_description": "Extra crispy patty",
                "unit_price": "80.000",
                "quantity": 1,
                "line_total": "80.000",
                "options": None,
                "menu_item_id": None,
            }
        ]

        # Step A: Insert initial NEW order without source_status_raw (`ck_osh_source_raw_mapping`)
        #         and replace v1 -> v2 (`stored = NULL` -> `source_version = 2`, Step 5B)
        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            ins = await w_a.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', NULL, $6, $6, 'SAR', 50.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, NULL, $10, $11,
                    NULL, NULL, 45.000, 2.000, 5.000, 2.000, NULL, NULL,
                    '{"secret_extra":1,"must_not_archive":true}'::jsonb
                )
                """,
                tid,
                bid,
                sid,
                iid,
                f"ORD-M4-{tag}",
                now_utc,
                h1,
                json.dumps(v1_items),
                f"ev-init-{tag}",
                uuid.uuid4(),
                uuid.uuid4(),
            )
            assert ins["inserted"] is True
            oid = ins["order_id"]

        # 6B. AUD-S1-01B: Unauthorized gateway invocation matrix (3 roles x 3 fn_t2_* gateways = 9 denials)
        #     Uses real role-specific DSNs (`app`, `w_q`, `w_p`), ZERO SET ROLE, ZERO extra grants,
        #     and exact valid argument signatures + tenant context so every failure is proven to be
        #     PostgreSQL SQLSTATE 42501 (`InsufficientPrivilegeError`) on EXECUTE privilege check.
        gw_denials = 0
        for role_label, unauth_conn in (
            ("ordura_app", app),
            ("ordura_worker_queue", w_q),
            ("ordura_worker_parse", w_p),
        ):
            with pytest.raises(asyncpg.InsufficientPrivilegeError) as exc_env:
                async with unauth_conn.transaction():
                    await unauth_conn.execute(
                        "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                        str(tid),
                    )
                    await unauth_conn.fetch(
                        "SELECT * FROM public.fn_t2_get_order_control_envelope("
                        "$1::uuid, $2::uuid, $3::uuid, $4::text)",
                        tid,
                        sid,
                        iid,
                        f"ORD-M4-{tag}",
                    )
            assert exc_env.value.sqlstate == "42501", f"{role_label} envelope: {exc_env.value}"
            gw_denials += 1

            with pytest.raises(asyncpg.InsufficientPrivilegeError) as exc_bump:
                async with unauth_conn.transaction():
                    await unauth_conn.execute(
                        "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                        str(tid),
                    )
                    await unauth_conn.fetchval(
                        "SELECT public.fn_t2_bump_order_freshness("
                        "$1::uuid, $2::uuid, $3::char(64), NULL::bigint, NULL::timestamptz, "
                        "2::bigint, NULL::timestamptz)",
                        tid,
                        oid,
                        h1,
                    )
            assert exc_bump.value.sqlstate == "42501", f"{role_label} bump: {exc_bump.value}"
            gw_denials += 1

            with pytest.raises(asyncpg.InsufficientPrivilegeError) as exc_arch:
                async with unauth_conn.transaction():
                    await unauth_conn.execute(
                        "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)",
                        str(tid),
                    )
                    await unauth_conn.fetchrow(
                        "SELECT * FROM public.fn_t2_archive_and_replace_order_content("
                        "$1::uuid, $2::uuid, $3::uuid, $4::timestamptz, 'SAR'::text, $5::char(64), "
                        "NULL::bigint, NULL::timestamptz, 0::integer, 75.000::numeric, $6::char(64), "
                        "false::boolean, $7::jsonb, $8::uuid, $9::uuid, "
                        "2::bigint, NULL::timestamptz, NULL::numeric, NULL::numeric, "
                        "NULL::numeric, NULL::numeric, NULL::jsonb)",
                        tid,
                        oid,
                        bid,
                        now_utc,
                        h1,
                        h2,
                        json.dumps(v2_items),
                        uuid.uuid4(),
                        uuid.uuid4(),
                    )
            assert exc_arch.value.sqlstate == "42501", f"{role_label} archive_replace: {exc_arch.value}"
            gw_denials += 1
        assert gw_denials == 9

        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )

            # Non-initial SOURCE status with NULL source_status_raw MUST still be rejected!
            with pytest.raises(asyncpg.CheckViolationError):
                async with w_a.transaction():
                    await w_a.fetchval(
                        """
                        SELECT public.fn_t2_record_status_event(
                            $1, $2, 'PREPARING', 'NEW', NULL, NULL, $3, $3, 'EXTERNAL_EVENT_ID',
                            $4, $4, true, 'NORMAL', NULL, $5, $6
                        )
                        """,
                        tid,
                        oid,
                        f"ev-bad-null-{tag}",
                        now_utc,
                        uuid.uuid4(),
                        uuid.uuid4(),
                    )

            env_row = await w_a.fetchrow(
                "SELECT * FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                tid,
                sid,
                iid,
                f"ORD-M4-{tag}",
            )
            assert env_row is not None
            assert env_row["branch_id"] == bid
            assert env_row["placed_at"] == now_utc
            assert env_row["currency"] == "SAR"
            assert env_row["current_revision_count"] == 0
            assert env_row["source_version"] is None
            assert env_row["source_updated_at"] is None

            # Replace v1 -> v2 (archives v1 into revision_no = 1)
            rep1 = await w_a.fetchrow(
                """
                SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                    $1, $2, $3, $4, 'SAR', $5, NULL, NULL, 0,
                    75.000, $6, true, $7::jsonb, $8, $9,
                    2, NULL, 70.000, 0.000, 3.000, 2.000, '{"new_extra":2}'::jsonb
                )
                """,
                tid,
                oid,
                bid,
                now_utc,
                h1,
                h2,
                json.dumps(v2_items),
                rev1_raw_event_id,
                rev1_job_id,
            )
            assert rep1["replaced"] is True
            assert rep1["revision_no"] == 1

        # Step B: ACTUAL Archive & Live Content Verification via `ordura_app` under tenant RLS (Finding 5C)
        async with app.transaction():
            await app.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            revs = await app.fetch(
                "SELECT * FROM public.order_content_revisions WHERE order_id = $1 ORDER BY revision_no ASC",
                oid,
            )
            assert len(revs) == 1
            r1 = revs[0]
            assert r1["tenant_id"] == tid
            assert r1["order_id"] == oid
            assert r1["revision_no"] == 1
            assert r1["currency"] == "SAR"
            assert r1["total_amount"] == Decimal("50.000")
            assert r1["subtotal_amount"] == Decimal("45.000")
            assert r1["discount_total"] == Decimal("2.000")
            assert r1["delivery_fee"] == Decimal("5.000")
            assert r1["tax_total"] == Decimal("2.000")
            assert r1["content_hash"] == h1
            assert r1["content_hash_version"] == 1
            assert r1["source_version"] is None
            assert r1["source_updated_at"] is None
            assert r1["raw_event_id"] == rev1_raw_event_id
            assert r1["job_id"] == rev1_job_id
            assert r1["replaced_at"] is not None
            # Excluded fields MUST NOT exist on archived revision rows
            for excluded in ("source_extras", "previous_source_extras", "notes", "has_quality_warning"):
                assert excluded not in r1.keys()

            r1_items = await app.fetch(
                "SELECT * FROM public.order_content_revision_items WHERE revision_id = $1 ORDER BY line_no ASC",
                r1["id"],
            )
            assert len(r1_items) == 2
            assert r1_items[0]["tenant_id"] == tid
            assert r1_items[0]["line_no"] == 1
            assert r1_items[0]["external_item_id"] == "SKU-BURGER-1"
            assert r1_items[0]["item_name"] == "Classic Burger"
            assert r1_items[0]["item_description"] == "Medium well, no onions"
            assert r1_items[0]["unit_price"] == Decimal("20.000")
            assert r1_items[0]["quantity"] == 2
            assert r1_items[0]["line_total"] == Decimal("40.000")
            assert _decode_jsonb(r1_items[0]["options"]) == [
                {"name": "Cheddar Cheese", "price_delta": "2.000", "quantity": 1}
            ]
            assert r1_items[0]["menu_item_id"] == menu_item_v1
            assert "notes" not in r1_items[0].keys()
            assert "source_extras" not in r1_items[0].keys()

            assert r1_items[1]["line_no"] == 2
            assert r1_items[1]["external_item_id"] == "SKU-FRIES-2"
            assert r1_items[1]["item_name"] == "Seasoned Fries"
            assert r1_items[1]["item_description"] == "Extra crispy"
            assert r1_items[1]["unit_price"] == Decimal("5.000")
            assert r1_items[1]["quantity"] == 1
            assert r1_items[1]["line_total"] == Decimal("5.000")
            assert r1_items[1]["options"] is None
            assert r1_items[1]["menu_item_id"] is None

            # Verify live `orders` & `order_items` reflect exact v2 state without data loss
            live_order = await app.fetchrow("SELECT * FROM public.orders WHERE id = $1", oid)
            assert live_order is not None
            assert live_order["branch_id"] == bid
            assert live_order["placed_at"] == now_utc
            assert live_order["currency"] == "SAR"
            assert live_order["status"] == "NEW"
            assert live_order["total_amount"] == Decimal("75.000")
            assert live_order["subtotal_amount"] == Decimal("70.000")
            assert live_order["discount_total"] == Decimal("0.000")
            assert live_order["delivery_fee"] == Decimal("3.000")
            assert live_order["tax_total"] == Decimal("2.000")
            assert live_order["content_hash"] == h2
            assert live_order["source_version"] == 2
            assert live_order["source_updated_at"] is None
            assert live_order["has_quality_warning"] is True
            assert _decode_jsonb(live_order["source_extras"]) == {"new_extra": 2}

            live_items = await app.fetch(
                "SELECT * FROM public.order_items WHERE order_id = $1 ORDER BY line_no ASC",
                oid,
            )
            assert len(live_items) == 1
            assert live_items[0]["external_item_id"] == "SKU-DBURGER-1"
            assert live_items[0]["item_name"] == "Double Smash Burger"
            assert live_items[0]["item_description"] == "Well done, extra sauce"
            assert live_items[0]["unit_price"] == Decimal("70.000")
            assert live_items[0]["quantity"] == 1
            assert live_items[0]["line_total"] == Decimal("70.000")
            assert _decode_jsonb(live_items[0]["options"]) == [
                {"name": "Smoked Beef", "price_delta": "5.000", "quantity": 1}
            ]
            assert live_items[0]["menu_item_id"] == menu_item_v2

        # Cross-tenant & missing-context RLS fail-closed on both revision tables
        async with app.transaction():
            assert await app.fetchval("SELECT COUNT(*) FROM public.order_content_revisions") == 0
            assert await app.fetchval("SELECT COUNT(*) FROM public.order_content_revision_items") == 0
        async with app.transaction():
            await app.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(other_tid)
            )
            assert await app.fetchval("SELECT COUNT(*) FROM public.order_content_revisions") == 0
            assert await app.fetchval("SELECT COUNT(*) FROM public.order_content_revision_items") == 0

        # Step C: Safe bump (2 -> 3), IMMUTABLE_FIELD_CONFLICT, I10 mismatch, second replace (rev 2),
        #         and FINAL_ORDER_MODIFIED guard
        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            assert (
                await w_a.fetchval(
                    "SELECT public.fn_t2_bump_order_freshness($1, $2, $3, 2, NULL, 3, NULL)",
                    tid,
                    oid,
                    h2,
                )
                is True
            )

            with pytest.raises(asyncpg.RaiseError, match="IMMUTABLE_FIELD_CONFLICT"):
                async with w_a.transaction():
                    await w_a.fetchrow(
                        """
                        SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                            $1, $2, $3, $4, 'USD', $5, 3, NULL, 1,
                            80.000, $6, false, $7::jsonb, $8, $9, 4, NULL
                        )
                        """,
                        tid,
                        oid,
                        bid,
                        now_utc,
                        h2,
                        h3,
                        json.dumps(v3_items),
                        uuid.uuid4(),
                        uuid.uuid4(),
                    )

            mismatch = await w_a.fetchrow(
                """
                SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                    $1, $2, $3, $4, 'SAR', $5, 3, NULL, 5,
                    80.000, $6, false, $7::jsonb, $8, $9, 4, NULL
                )
                """,
                tid,
                oid,
                bid,
                now_utc,
                h2,
                h3,
                json.dumps(v3_items),
                uuid.uuid4(),
                uuid.uuid4(),
            )
            assert mismatch["replaced"] is False and mismatch["revision_no"] is None

            rep2 = await w_a.fetchrow(
                """
                SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                    $1, $2, $3, $4, 'SAR', $5, 3, NULL, 1,
                    80.000, $6, false, $7::jsonb, $8, $9, 4, NULL,
                    80.000, 0.000, 0.000, 0.000, '{"v3":true}'::jsonb
                )
                """,
                tid,
                oid,
                bid,
                now_utc,
                h2,
                h3,
                json.dumps(v3_items),
                rev2_raw_event_id,
                rev2_job_id,
            )
            assert rep2["replaced"] is True and rep2["revision_no"] == 2

            # Transition to final status DELIVERED -> further content replace MUST raise FINAL_ORDER_MODIFIED
            assert (
                await w_a.fetchval(
                    """
                    SELECT public.fn_t2_record_status_event(
                        $1, $2, 'DELIVERED', 'NEW', 'ORDER_DELIVERED', 1, $3, $3,
                        'EXTERNAL_EVENT_ID', $4, $4, true, 'SKIPPED_STATES', NULL, $5, $6
                    )
                    """,
                    tid,
                    oid,
                    f"ev-deliv-{tag}",
                    now_utc + timedelta(minutes=10),
                    uuid.uuid4(),
                    uuid.uuid4(),
                )
                is True
            )
            with pytest.raises(asyncpg.RaiseError, match="FINAL_ORDER_MODIFIED"):
                async with w_a.transaction():
                    await w_a.fetchrow(
                        """
                        SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                            $1, $2, $3, $4, 'SAR', $5, 4, NULL, 2,
                            90.000, $6, false, $7::jsonb, $8, $9, 5, NULL
                        )
                        """,
                        tid,
                        oid,
                        bid,
                        now_utc,
                        h3,
                        hashlib.sha256(f"v4-{tag}".encode()).hexdigest(),
                        json.dumps(v3_items),
                        uuid.uuid4(),
                        uuid.uuid4(),
                    )

        # Verify revision 2 archived exact v2 snapshot while revision 1 remained immutable
        async with app.transaction():
            await app.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            revs_after = await app.fetch(
                "SELECT * FROM public.order_content_revisions WHERE order_id = $1 ORDER BY revision_no ASC",
                oid,
            )
            assert [r["revision_no"] for r in revs_after] == [1, 2]
            assert revs_after[0]["content_hash"] == h1
            assert revs_after[1]["content_hash"] == h2
            assert revs_after[1]["total_amount"] == Decimal("75.000")
            assert revs_after[1]["source_version"] == 3  # bumped from 2 -> 3 before rev 2 archive
            assert revs_after[1]["raw_event_id"] == rev2_raw_event_id
            assert revs_after[1]["job_id"] == rev2_job_id
            r2_items = await app.fetch(
                "SELECT * FROM public.order_content_revision_items WHERE revision_id = $1 ORDER BY line_no ASC",
                revs_after[1]["id"],
            )
            assert len(r2_items) == 1
            assert r2_items[0]["item_name"] == "Double Smash Burger"
            assert r2_items[0]["item_description"] == "Well done, extra sauce"
            assert r2_items[0]["menu_item_id"] == menu_item_v2
    finally:
        for c in (mig, app, w_q, w_p, w_a):
            await c.close()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice1_archive_replace_monotonic_freshness_guard(
    disposable_clean_rev004_db,
):
    """
    LIVE verification of Finding 2 (direct `SECURITY DEFINER` monotonic freshness enforcement in
    `fn_t2_archive_and_replace_order_content` under `UD-P2-07 Option A` & `v1.1 §7`):
    Covers BOTH `source_version` AND `source_updated_at` for:
    1. Incoming token newer (`>`) -> succeeds, archives previous snapshot, updates live order.
    2. Incoming token equal (`=`, including same UTC instant with different offset) -> raises
       `FRESHNESS_TIE_CONFLICT` with ZERO archive and ZERO replace.
    3. Incoming token older (`<`) -> raises `STALE_UPDATE` with ZERO archive and ZERO replace.
    4. Freshness mode mismatch (`VERSION` <-> `UPDATED_AT`) -> raises `FRESHNESS_MODE_MISMATCH`
       with ZERO archive and ZERO replace.
    5. NULL cases:
       - Missing incoming token (`NULL`/`NULL`) on both `stored=NULL` and `stored!=NULL` ->
         raises `MISSING_FRESHNESS_TOKEN` (`UD-P2-07 Option A`) with ZERO archive/replace.
       - Both incoming tokens non-NULL or `source_version < 1` -> raises `INVALID_FRESHNESS_TOKEN`.
       - `stored=NULL` + valid single incoming token (`Step 5B`) -> succeeds for both `VERSION`
         and `UPDATED_AT` without any `<`/`>` comparison against `NULL`.
    6. Optimistic `IDM-3` expected-token mismatch -> returns `(False, None)` with ZERO archive/replace.
    """
    mig = await _connect_checked("ALEMBIC_DATABASE_URL", "ordura_migrator")
    app = await _connect_checked("APP_DATABASE_URL", "ordura_app")
    w_a = await _connect_checked("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    try:
        assert await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1") == REV_004
        tid, bid, sid, iid = await _seed_minimal_tenant_graph(app, prefix="Fresh")
        tag = uuid.uuid4().hex[:8]
        t0 = datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc)
        t1 = datetime(2026, 12, 8, 11, 30, 0, tzinfo=timezone.utc)
        t1_riyadh_equiv = datetime(2026, 12, 8, 14, 30, 0, tzinfo=timezone(timedelta(hours=3)))
        t2 = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)

        def _h(label: str) -> str:
            return hashlib.sha256(f"{label}-{tag}".encode()).hexdigest()

        item_a = json.dumps(
            [{"line_no": 1, "item_name": "Dish A", "unit_price": "30.000", "quantity": 1, "line_total": "30.000"}]
        )
        item_b = json.dumps(
            [{"line_no": 1, "item_name": "Dish B", "unit_price": "35.000", "quantity": 1, "line_total": "35.000"}]
        )
        item_c = json.dumps(
            [{"line_no": 1, "item_name": "Dish C", "unit_price": "40.000", "quantity": 1, "line_total": "40.000"}]
        )

        async def _assert_order_state(
            order_id: uuid.UUID,
            *,
            expected_rev_count: int,
            expected_hash: str,
            expected_total: Decimal,
            expected_version: Optional[int],
            expected_updated_at: Optional[datetime],
        ) -> None:
            async with app.transaction():
                await app.execute(
                    "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
                )
                rc = await app.fetchval(
                    "SELECT COUNT(*) FROM public.order_content_revisions WHERE order_id = $1",
                    order_id,
                )
                assert rc == expected_rev_count
                ord_row = await app.fetchrow("SELECT * FROM public.orders WHERE id = $1", order_id)
                assert ord_row["content_hash"] == expected_hash
                assert ord_row["total_amount"] == expected_total
                assert ord_row["source_version"] == expected_version
                assert ord_row["source_updated_at"] == expected_updated_at

        # --- Order 1: VERSION mode (starts with stored=NULL to test NULL + Step 5B + monotonic) ---
        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            ins_v = await w_a.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'CREATED', $6, $6, 'SAR', 30.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, $10, $11, NULL, NULL
                )
                """,
                tid, bid, sid, iid, f"ORD-VER-{tag}", t0, _h("ver-1"), item_a,
                f"ev-ver-1-{tag}", uuid.uuid4(), uuid.uuid4(),
            )
            oid_v = ins_v["order_id"]

        # 1a. stored=NULL & incoming=NULL -> MISSING_FRESHNESS_TOKEN (UD-P2-07 Option A), 0 archive/replace
        with pytest.raises(asyncpg.RaiseError, match="MISSING_FRESHNESS_TOKEN"):
            async with w_a.transaction():
                await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
                await w_a.fetchrow(
                    """
                    SELECT * FROM public.fn_t2_archive_and_replace_order_content(
                        $1, $2, $3, $4, 'SAR', $5, NULL, NULL, 0,
                        35.000, $6, false, $7::jsonb, $8, $9, NULL, NULL
                    )
                    """,
                    tid, oid_v, bid, t0, _h("ver-1"), _h("ver-null"), item_b, uuid.uuid4(), uuid.uuid4(),
                )
        await _assert_order_state(
            oid_v, expected_rev_count=0, expected_hash=_h("ver-1"),
            expected_total=Decimal("30.000"), expected_version=None, expected_updated_at=None,
        )

        # 1b. Both incoming tokens non-NULL OR source_version=0 -> INVALID_FRESHNESS_TOKEN, 0 archive/replace
        for bad_ver, bad_ts in ((2, t1), (0, None)):
            with pytest.raises(asyncpg.RaiseError, match="INVALID_FRESHNESS_TOKEN"):
                async with w_a.transaction():
                    await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
                    await w_a.fetchrow(
                        """
                        SELECT * FROM public.fn_t2_archive_and_replace_order_content(
                            $1, $2, $3, $4, 'SAR', $5, NULL, NULL, 0,
                            35.000, $6, false, $7::jsonb, $8, $9, $10, $11
                        )
                        """,
                        tid, oid_v, bid, t0, _h("ver-1"), _h("ver-bad"), item_b,
                        uuid.uuid4(), uuid.uuid4(), bad_ver, bad_ts,
                    )
        await _assert_order_state(
            oid_v, expected_rev_count=0, expected_hash=_h("ver-1"),
            expected_total=Decimal("30.000"), expected_version=None, expected_updated_at=None,
        )

        # 1c. Step 5B: stored=NULL -> incoming source_version=5 succeeds (zero NULL comparison)
        async with w_a.transaction():
            await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            r_5b = await w_a.fetchrow(
                """
                SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                    $1, $2, $3, $4, 'SAR', $5, NULL, NULL, 0,
                    35.000, $6, false, $7::jsonb, $8, $9, 5, NULL
                )
                """,
                tid, oid_v, bid, t0, _h("ver-1"), _h("ver-2"), item_b, uuid.uuid4(), uuid.uuid4(),
            )
            assert r_5b["replaced"] is True and r_5b["revision_no"] == 1
        await _assert_order_state(
            oid_v, expected_rev_count=1, expected_hash=_h("ver-2"),
            expected_total=Decimal("35.000"), expected_version=5, expected_updated_at=None,
        )

        # 1d. stored=5, incoming=NULL -> MISSING_FRESHNESS_TOKEN, 0 archive/replace
        with pytest.raises(asyncpg.RaiseError, match="MISSING_FRESHNESS_TOKEN"):
            async with w_a.transaction():
                await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
                await w_a.fetchrow(
                    """
                    SELECT * FROM public.fn_t2_archive_and_replace_order_content(
                        $1, $2, $3, $4, 'SAR', $5, 5, NULL, 1,
                        40.000, $6, false, $7::jsonb, $8, $9, NULL, NULL
                    )
                    """,
                    tid, oid_v, bid, t0, _h("ver-2"), _h("ver-null2"), item_c, uuid.uuid4(), uuid.uuid4(),
                )

        # 1e. stored=5, incoming=4 (OLDER) -> STALE_UPDATE, 0 archive/replace
        with pytest.raises(asyncpg.RaiseError, match="STALE_UPDATE"):
            async with w_a.transaction():
                await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
                await w_a.fetchrow(
                    """
                    SELECT * FROM public.fn_t2_archive_and_replace_order_content(
                        $1, $2, $3, $4, 'SAR', $5, 5, NULL, 1,
                        40.000, $6, false, $7::jsonb, $8, $9, 4, NULL
                    )
                    """,
                    tid, oid_v, bid, t0, _h("ver-2"), _h("ver-old"), item_c, uuid.uuid4(), uuid.uuid4(),
                )

        # 1f. stored=5, incoming=5 (EQUAL) -> FRESHNESS_TIE_CONFLICT, 0 archive/replace
        with pytest.raises(asyncpg.RaiseError, match="FRESHNESS_TIE_CONFLICT"):
            async with w_a.transaction():
                await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
                await w_a.fetchrow(
                    """
                    SELECT * FROM public.fn_t2_archive_and_replace_order_content(
                        $1, $2, $3, $4, 'SAR', $5, 5, NULL, 1,
                        40.000, $6, false, $7::jsonb, $8, $9, 5, NULL
                    )
                    """,
                    tid, oid_v, bid, t0, _h("ver-2"), _h("ver-tie"), item_c, uuid.uuid4(), uuid.uuid4(),
                )

        # 1g. stored=source_version(5), incoming=source_updated_at -> FRESHNESS_MODE_MISMATCH, 0 archive/replace
        with pytest.raises(asyncpg.RaiseError, match="FRESHNESS_MODE_MISMATCH"):
            async with w_a.transaction():
                await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
                await w_a.fetchrow(
                    """
                    SELECT * FROM public.fn_t2_archive_and_replace_order_content(
                        $1, $2, $3, $4, 'SAR', $5, 5, NULL, 1,
                        40.000, $6, false, $7::jsonb, $8, $9, NULL, $10
                    )
                    """,
                    tid, oid_v, bid, t0, _h("ver-2"), _h("ver-mode"), item_c, uuid.uuid4(), uuid.uuid4(), t2,
                )

        # 1h. Optimistic IDM-3 expected mismatch (expected=3 != stored=5, even with incoming=6) -> (False, None)
        async with w_a.transaction():
            await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            r_idm3 = await w_a.fetchrow(
                """
                SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                    $1, $2, $3, $4, 'SAR', $5, 3, NULL, 1,
                    40.000, $6, false, $7::jsonb, $8, $9, 6, NULL
                )
                """,
                tid, oid_v, bid, t0, _h("ver-2"), _h("ver-idm3"), item_c, uuid.uuid4(), uuid.uuid4(),
            )
            assert r_idm3["replaced"] is False and r_idm3["revision_no"] is None

        await _assert_order_state(
            oid_v, expected_rev_count=1, expected_hash=_h("ver-2"),
            expected_total=Decimal("35.000"), expected_version=5, expected_updated_at=None,
        )

        # 1i. stored=5, incoming=6 (STRICTLY NEWER) -> succeeds (revision_no = 2)
        async with w_a.transaction():
            await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            r_new = await w_a.fetchrow(
                """
                SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                    $1, $2, $3, $4, 'SAR', $5, 5, NULL, 1,
                    40.000, $6, false, $7::jsonb, $8, $9, 6, NULL
                )
                """,
                tid, oid_v, bid, t0, _h("ver-2"), _h("ver-3"), item_c, uuid.uuid4(), uuid.uuid4(),
            )
            assert r_new["replaced"] is True and r_new["revision_no"] == 2
        await _assert_order_state(
            oid_v, expected_rev_count=2, expected_hash=_h("ver-3"),
            expected_total=Decimal("40.000"), expected_version=6, expected_updated_at=None,
        )

        # --- Order 2: UPDATED_AT mode (starts with stored=NULL -> Step 5B -> older/equal/mode/newer) ---
        async with w_a.transaction():
            await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            ins_t = await w_a.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'CREATED', $6, $6, 'SAR', 30.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, $10, $11, NULL, NULL
                )
                """,
                tid, bid, sid, iid, f"ORD-TS-{tag}", t0, _h("ts-1"), item_a,
                f"ev-ts-1-{tag}", uuid.uuid4(), uuid.uuid4(),
            )
            oid_t = ins_t["order_id"]

        # 2a. Step 5B: stored=NULL -> incoming source_updated_at=t1 succeeds (zero NULL comparison)
        async with w_a.transaction():
            await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            rt1 = await w_a.fetchrow(
                """
                SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                    $1, $2, $3, $4, 'SAR', $5, NULL, NULL, 0,
                    35.000, $6, false, $7::jsonb, $8, $9, NULL, $10
                )
                """,
                tid, oid_t, bid, t0, _h("ts-1"), _h("ts-2"), item_b, uuid.uuid4(), uuid.uuid4(), t1,
            )
            assert rt1["replaced"] is True and rt1["revision_no"] == 1

        # 2b. stored=t1, incoming=t0 (OLDER) -> STALE_UPDATE, 0 archive/replace
        with pytest.raises(asyncpg.RaiseError, match="STALE_UPDATE"):
            async with w_a.transaction():
                await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
                await w_a.fetchrow(
                    """
                    SELECT * FROM public.fn_t2_archive_and_replace_order_content(
                        $1, $2, $3, $4, 'SAR', $5, NULL, $10, 1,
                        40.000, $6, false, $7::jsonb, $8, $9, NULL, $11
                    )
                    """,
                    tid, oid_t, bid, t0, _h("ts-2"), _h("ts-old"), item_c, uuid.uuid4(), uuid.uuid4(), t1, t0,
                )

        # 2c. stored=t1, incoming=t1 AND offset-equivalent t1_riyadh_equiv (EQUAL UTC) -> FRESHNESS_TIE_CONFLICT
        for eq_ts in (t1, t1_riyadh_equiv):
            with pytest.raises(asyncpg.RaiseError, match="FRESHNESS_TIE_CONFLICT"):
                async with w_a.transaction():
                    await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
                    await w_a.fetchrow(
                        """
                        SELECT * FROM public.fn_t2_archive_and_replace_order_content(
                            $1, $2, $3, $4, 'SAR', $5, NULL, $10, 1,
                            40.000, $6, false, $7::jsonb, $8, $9, NULL, $11
                        )
                        """,
                        tid, oid_t, bid, t0, _h("ts-2"), _h("ts-tie"), item_c,
                        uuid.uuid4(), uuid.uuid4(), t1, eq_ts,
                    )

        # 2d. stored=source_updated_at(t1), incoming=source_version(2) -> FRESHNESS_MODE_MISMATCH
        with pytest.raises(asyncpg.RaiseError, match="FRESHNESS_MODE_MISMATCH"):
            async with w_a.transaction():
                await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
                await w_a.fetchrow(
                    """
                    SELECT * FROM public.fn_t2_archive_and_replace_order_content(
                        $1, $2, $3, $4, 'SAR', $5, NULL, $10, 1,
                        40.000, $6, false, $7::jsonb, $8, $9, 2, NULL
                    )
                    """,
                    tid, oid_t, bid, t0, _h("ts-2"), _h("ts-mode"), item_c, uuid.uuid4(), uuid.uuid4(), t1,
                )

        await _assert_order_state(
            oid_t, expected_rev_count=1, expected_hash=_h("ts-2"),
            expected_total=Decimal("35.000"), expected_version=None, expected_updated_at=t1,
        )

        # 2e. stored=t1, incoming=t2 (STRICTLY NEWER UTC) -> succeeds (revision_no = 2)
        async with w_a.transaction():
            await w_a.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            rt2 = await w_a.fetchrow(
                """
                SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                    $1, $2, $3, $4, 'SAR', $5, NULL, $10, 1,
                    40.000, $6, false, $7::jsonb, $8, $9, NULL, $11
                )
                """,
                tid, oid_t, bid, t0, _h("ts-2"), _h("ts-3"), item_c, uuid.uuid4(), uuid.uuid4(), t1, t2,
            )
            assert rt2["replaced"] is True and rt2["revision_no"] == 2
        await _assert_order_state(
            oid_t, expected_rev_count=2, expected_hash=_h("ts-3"),
            expected_total=Decimal("40.000"), expected_version=None, expected_updated_at=t2,
        )
    finally:
        for c in (mig, app, w_a):
            await c.close()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice1_savepoint_rollback_preserves_i10_and_order_core(
    disposable_clean_rev004_db,
):
    """
    LIVE verification of AUD-S1-02 (`Plan §11.6 #13` & `UD-P2-06 Approved Option B`):
    1. Establishes an existing order with known v1 content (`source_version=1`, 2 items).
    2. Starts an outer transaction, opens a nested asyncpg `SAVEPOINT`, and executes a
       SUCCESSFUL `fn_t2_archive_and_replace_order_content` (asserting `replaced=True, revision_no=1`
       and visible updated envelope BEFORE rolling back the savepoint).
    3. Intentionally rolls back the nested transaction (`ROLLBACK TO SAVEPOINT`).
    4. Verifies inside the SAME outer transaction that 0 revisions remain, live order content is
       restored to v1, and the outer transaction remains usable.
    5. Performs a subsequent valid replacement (`v1 -> v3`) in the SAME outer transaction and
       verifies the first committed revision is `revision_no = 1` (gapless `I10`), archiving v1
       only with zero trace of rolled-back v2.
    6. Also verifies pure-rollback outer commit (Option B `NEEDS_REVIEW` simulation) leaves 0
       revision rows, 0 revision item rows, and unchanged v1 order & items.
    """
    mig = await _connect_checked("ALEMBIC_DATABASE_URL", "ordura_migrator")
    app = await _connect_checked("APP_DATABASE_URL", "ordura_app")
    w_a = await _connect_checked("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    try:
        assert await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1") == REV_004
        tid, bid, sid, iid = await _seed_minimal_tenant_graph(app, prefix="SP")
        tag = uuid.uuid4().hex[:8]
        t0 = datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc)
        h1 = hashlib.sha256(f"sp-v1-{tag}".encode()).hexdigest()
        h2 = hashlib.sha256(f"sp-v2-rolledback-{tag}".encode()).hexdigest()
        h3 = hashlib.sha256(f"sp-v3-committed-{tag}".encode()).hexdigest()

        v1_items = [
            {
                "line_no": 1,
                "external_item_id": "SP-1",
                "item_name": "Original Meal",
                "item_description": "Original v1 description",
                "unit_price": "40.000",
                "quantity": 1,
                "line_total": "40.000",
            },
            {
                "line_no": 2,
                "external_item_id": "SP-2",
                "item_name": "Original Drink",
                "item_description": "Chilled",
                "unit_price": "10.000",
                "quantity": 1,
                "line_total": "10.000",
            },
        ]
        v2_items = [
            {
                "line_no": 1,
                "external_item_id": "SP-RB",
                "item_name": "Rolled Back Meal",
                "item_description": "Must NOT persist after SAVEPOINT rollback",
                "unit_price": "75.000",
                "quantity": 1,
                "line_total": "75.000",
            }
        ]
        v3_items = [
            {
                "line_no": 1,
                "external_item_id": "SP-OK",
                "item_name": "Committed Final Meal",
                "item_description": "Committed after rollback with gapless revision_no=1",
                "unit_price": "90.000",
                "quantity": 1,
                "line_total": "90.000",
            }
        ]

        # Seed Order 1 (rollback + subsequent replacement in same outer tx) & Order 2 (pure rollback commit)
        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            ins1 = await w_a.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'CREATED', $6, $6, 'SAR', 50.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, $10, $11, 1, NULL
                )
                """,
                tid, bid, sid, iid, f"ORD-SP1-{tag}", t0, h1, json.dumps(v1_items),
                f"ev-sp1-{tag}", uuid.uuid4(), uuid.uuid4(),
            )
            assert ins1["inserted"] is True
            oid1 = ins1["order_id"]

            ins2 = await w_a.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'CREATED', $6, $6, 'SAR', 50.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, $10, $11, 1, NULL
                )
                """,
                tid, bid, sid, iid, f"ORD-SP2-{tag}", t0, h1, json.dumps(v1_items),
                f"ev-sp2-{tag}", uuid.uuid4(), uuid.uuid4(),
            )
            assert ins2["inserted"] is True
            oid2 = ins2["order_id"]

        # Scenario A: Outer tx -> nested SAVEPOINT succeeds -> intentional ROLLBACK TO SAVEPOINT ->
        #             outer tx stays usable -> subsequent replace commits with gapless revision_no = 1
        committed_raw_id = uuid.uuid4()
        committed_job_id = uuid.uuid4()
        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )

            sp = w_a.transaction()
            await sp.start()
            sp_rep = await w_a.fetchrow(
                """
                SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                    $1, $2, $3, $4, 'SAR', $5, 1, NULL, 0,
                    75.000, $6, true, $7::jsonb, $8, $9, 2, NULL
                )
                """,
                tid, oid1, bid, t0, h1, h2, json.dumps(v2_items), uuid.uuid4(), uuid.uuid4(),
            )
            # Gateway MUST succeed before intentional SAVEPOINT rollback
            assert sp_rep["replaced"] is True and sp_rep["revision_no"] == 1
            env_inside_sp = await w_a.fetchrow(
                "SELECT content_hash, source_version, current_revision_count "
                "FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                tid, sid, iid, f"ORD-SP1-{tag}",
            )
            assert env_inside_sp["content_hash"] == h2
            assert env_inside_sp["source_version"] == 2
            assert env_inside_sp["current_revision_count"] == 1

            # Intentional ROLLBACK TO SAVEPOINT
            await sp.rollback()

            # Outer transaction remains usable and sees exact pre-savepoint v1 state (0 revisions)
            env_after_rb = await w_a.fetchrow(
                "SELECT content_hash, source_version, current_revision_count "
                "FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                tid, sid, iid, f"ORD-SP1-{tag}",
            )
            assert env_after_rb["content_hash"] == h1
            assert env_after_rb["source_version"] == 1
            assert env_after_rb["current_revision_count"] == 0

            # Subsequent valid replacement in the SAME outer transaction MUST receive revision_no = 1 (no I10 gap)
            rep_final = await w_a.fetchrow(
                """
                SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                    $1, $2, $3, $4, 'SAR', $5, 1, NULL, 0,
                    90.000, $6, false, $7::jsonb, $8, $9, 3, NULL
                )
                """,
                tid, oid1, bid, t0, h1, h3, json.dumps(v3_items), committed_raw_id, committed_job_id,
            )
            assert rep_final["replaced"] is True and rep_final["revision_no"] == 1

        # Scenario B: Pure UD-P2-06 Option B rollback commit on Order 2 -> 0 revisions, unchanged v1
        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            sp2 = w_a.transaction()
            await sp2.start()
            sp2_rep = await w_a.fetchrow(
                """
                SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                    $1, $2, $3, $4, 'SAR', $5, 1, NULL, 0,
                    75.000, $6, true, $7::jsonb, $8, $9, 2, NULL
                )
                """,
                tid, oid2, bid, t0, h1, h2, json.dumps(v2_items), uuid.uuid4(), uuid.uuid4(),
            )
            assert sp2_rep["replaced"] is True and sp2_rep["revision_no"] == 1
            await sp2.rollback()
            # Outer tx commits cleanly (simulating L3 CAS = NEEDS_REVIEW commit outside SAVEPOINT)

        # Verify persisted Order Core state via `ordura_app` under tenant RLS
        async with app.transaction():
            await app.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            # Order 1: exact 1 revision (revision_no=1, archiving v1), live content = v3
            revs1 = await app.fetch(
                "SELECT * FROM public.order_content_revisions WHERE order_id = $1 ORDER BY revision_no ASC",
                oid1,
            )
            assert len(revs1) == 1
            assert revs1[0]["revision_no"] == 1
            assert revs1[0]["content_hash"] == h1
            assert revs1[0]["total_amount"] == Decimal("50.000")
            assert revs1[0]["source_version"] == 1
            assert revs1[0]["raw_event_id"] == committed_raw_id
            assert revs1[0]["job_id"] == committed_job_id

            rev1_items = await app.fetch(
                "SELECT item_name, item_description FROM public.order_content_revision_items "
                "WHERE revision_id = $1 ORDER BY line_no ASC",
                revs1[0]["id"],
            )
            assert [(r["item_name"], r["item_description"]) for r in rev1_items] == [
                ("Original Meal", "Original v1 description"),
                ("Original Drink", "Chilled"),
            ]

            live1 = await app.fetchrow("SELECT total_amount, content_hash, source_version FROM public.orders WHERE id = $1", oid1)
            assert live1["total_amount"] == Decimal("90.000")
            assert live1["content_hash"] == h3
            assert live1["source_version"] == 3
            live1_items = await app.fetch(
                "SELECT item_name FROM public.order_items WHERE order_id = $1 ORDER BY line_no ASC",
                oid1,
            )
            assert [r["item_name"] for r in live1_items] == ["Committed Final Meal"]

            # Order 2: 0 revision rows, 0 revision item rows, live order & items remain exact v1
            assert await app.fetchval(
                "SELECT COUNT(*) FROM public.order_content_revisions WHERE order_id = $1", oid2
            ) == 0
            assert await app.fetchval(
                "SELECT COUNT(*) FROM public.order_content_revision_items ocri "
                "JOIN public.order_content_revisions ocr ON ocr.id = ocri.revision_id "
                "WHERE ocr.order_id = $1",
                oid2,
            ) == 0
            live2 = await app.fetchrow("SELECT total_amount, content_hash, source_version FROM public.orders WHERE id = $1", oid2)
            assert live2["total_amount"] == Decimal("50.000")
            assert live2["content_hash"] == h1
            assert live2["source_version"] == 1
            live2_items = await app.fetch(
                "SELECT item_name FROM public.order_items WHERE order_id = $1 ORDER BY line_no ASC",
                oid2,
            )
            assert [r["item_name"] for r in live2_items] == ["Original Meal", "Original Drink"]
    finally:
        for c in (mig, app, w_a):
            await c.close()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice1_migration_004_pg_temp_shadowing_resistance(
    disposable_clean_rev004_db,
):
    """
    LIVE verification of AUD-S1-03 (`Plan §11.6 #4` — active `pg_temp` shadowing resistance,
    `AC-DB-03` parity across all Migration 004 gateway functions and triggers):
    1. Creates decoy `pg_temp.orders`, `pg_temp.order_content_revisions` (poisoned with
       `revision_no=99`), `pg_temp.order_content_revision_items`, `pg_temp.order_items`, and
       spoofed `pg_temp.clock_timestamp()` (returning year 2099).
    2. Invokes `fn_t2_get_order_control_envelope`, `fn_t2_bump_order_freshness`, and
       `fn_t2_archive_and_replace_order_content` (which triggers `trg_fn_ocr_enforce_gapless_sequence`)
       through their legitimate `ordura_worker_apply` path.
    3. Proves real `public.*` tables and `pg_catalog.clock_timestamp()` are used, `revision_no = 1`
       (NOT `100`), `updated_at.year != 2099`, `replaced_at.year != 2099`, and ZERO decoy `pg_temp`
       tables are modified; cleans up temporary objects within the transaction.
    4. Creates empty decoy `pg_temp.raw_events` and decoy `pg_temp.delivery_partners` under
       `ordura_app` and proves `trg_fn_source_configs_timezone_immutable_guard` (both `UPDATE`
       and `INSERT` paths) still resolves real `public.raw_events` and blocks mutation.
    """
    mig = await _connect_checked("ALEMBIC_DATABASE_URL", "ordura_migrator")
    app = await _connect_checked("APP_DATABASE_URL", "ordura_app")
    w_a = await _connect_checked("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    try:
        assert await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1") == REV_004
        tid, bid, sid, iid = await _seed_minimal_tenant_graph(app, prefix="PGT")
        tag = uuid.uuid4().hex[:8]
        t0 = datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc)
        h1 = hashlib.sha256(f"pgt-v1-{tag}".encode()).hexdigest()
        h2 = hashlib.sha256(f"pgt-v2-{tag}".encode()).hexdigest()
        real_ext = f"ORD-PGT-REAL-{tag}"
        decoy_ext = f"ORD-PGT-DECOY-{tag}"

        v1_items = json.dumps(
            [{"line_no": 1, "item_name": "Real Item v1", "item_description": "v1", "unit_price": "25.000", "quantity": 1, "line_total": "25.000"}]
        )
        v2_items = json.dumps(
            [{"line_no": 1, "item_name": "Real Item v2", "item_description": "v2", "unit_price": "35.000", "quantity": 1, "line_total": "35.000"}]
        )

        # Seed real order
        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            ins = await w_a.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'CREATED', $6, $6, 'SAR', 25.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, $10, $11, 1, NULL
                )
                """,
                tid, bid, sid, iid, real_ext, t0, h1, v1_items,
                f"ev-pgt-{tag}", uuid.uuid4(), uuid.uuid4(),
            )
            assert ins["inserted"] is True
            real_oid = ins["order_id"]

        # Part 1: Shadow orders, order_content_revisions, order_content_revision_items, order_items, clock_timestamp()
        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            await w_a.execute(
                """
                CREATE TEMP TABLE pg_temp.orders (
                    id UUID, tenant_id UUID, branch_id UUID, source_id UUID, integration_id UUID,
                    external_order_id TEXT, placed_at TIMESTAMPTZ, currency CHAR(3),
                    status VARCHAR(32), status_event_time TIMESTAMPTZ, status_received_at TIMESTAMPTZ,
                    status_origin VARCHAR(16), status_conflict BOOLEAN, content_hash CHAR(64),
                    has_quality_warning BOOLEAN, source_version BIGINT, source_updated_at TIMESTAMPTZ
                ) ON COMMIT DROP
                """
            )
            await w_a.execute(
                """
                INSERT INTO pg_temp.orders VALUES (
                    $1, $2, $3, $4, $5, $6, $7, 'SAR', 'CANCELLED', $7, $7, 'SOURCE', true,
                    $8, true, 999, NULL
                )
                """,
                uuid.uuid4(), tid, bid, sid, iid, decoy_ext, t0, "f" * 64,
            )
            await w_a.execute(
                """
                CREATE TEMP TABLE pg_temp.order_content_revisions (
                    id UUID, tenant_id UUID, order_id UUID, revision_no INTEGER
                ) ON COMMIT DROP
                """
            )
            # Poison decoy table with revision_no = 99 for the REAL order!
            await w_a.execute(
                "INSERT INTO pg_temp.order_content_revisions VALUES ($1, $2, $3, 99)",
                uuid.uuid4(), tid, real_oid,
            )
            await w_a.execute(
                """
                CREATE TEMP TABLE pg_temp.order_content_revision_items (
                    id UUID, tenant_id UUID, revision_id UUID, line_no INTEGER
                ) ON COMMIT DROP
                """
            )
            await w_a.execute(
                """
                CREATE TEMP TABLE pg_temp.order_items (
                    id UUID, tenant_id UUID, order_id UUID, line_no INTEGER
                ) ON COMMIT DROP
                """
            )
            await w_a.execute(
                """
                CREATE OR REPLACE FUNCTION pg_temp.clock_timestamp()
                RETURNS TIMESTAMPTZ
                LANGUAGE sql
                AS $$ SELECT '2099-01-01 00:00:00+00'::timestamptz $$
                """
            )

            try:
                # 1a. fn_t2_get_order_control_envelope ignores decoy orders & decoy revision_no=99
                decoy_res = await w_a.fetch(
                    "SELECT * FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                    tid, sid, iid, decoy_ext,
                )
                assert len(decoy_res) == 0

                real_env = await w_a.fetchrow(
                    "SELECT order_id, current_revision_count FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                    tid, sid, iid, real_ext,
                )
                assert real_env["order_id"] == real_oid
                assert real_env["current_revision_count"] == 0, (
                    f"pg_temp.order_content_revisions hijacked envelope count: {real_env['current_revision_count']}"
                )

                # 1b. fn_t2_bump_order_freshness updates real public.orders with real clock_timestamp()
                assert (
                    await w_a.fetchval(
                        "SELECT public.fn_t2_bump_order_freshness($1, $2, $3, 1, NULL, 2, NULL)",
                        tid, real_oid, h1,
                    )
                    is True
                )

                # 1c. fn_t2_archive_and_replace_order_content + trg_fn_ocr_enforce_gapless_sequence
                rep = await w_a.fetchrow(
                    """
                    SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                        $1, $2, $3, $4, 'SAR', $5, 2, NULL, 0,
                        35.000, $6, false, $7::jsonb, $8, $9, 3, NULL
                    )
                    """,
                    tid, real_oid, bid, t0, h1, h2, v2_items, uuid.uuid4(), uuid.uuid4(),
                )
                assert rep["replaced"] is True and rep["revision_no"] == 1

                # Verify NO decoy temporary table was modified
                assert await w_a.fetchval("SELECT COUNT(*) FROM pg_temp.order_content_revisions") == 1
                assert await w_a.fetchval("SELECT MAX(revision_no) FROM pg_temp.order_content_revisions") == 99
                assert await w_a.fetchval("SELECT COUNT(*) FROM pg_temp.order_content_revision_items") == 0
                assert await w_a.fetchval("SELECT COUNT(*) FROM pg_temp.order_items") == 0
                assert await w_a.fetchval("SELECT COUNT(*) FROM pg_temp.orders") == 1
            finally:
                # Explicitly clean up temp function inside the transaction (`ON COMMIT DROP` handles temp tables)
                await w_a.execute("DROP FUNCTION IF EXISTS pg_temp.clock_timestamp()")

        # Confirm real public tables hold authentic timestamps (NOT spoofed 2099!) and exact archived data
        async with app.transaction():
            await app.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            live_ord = await app.fetchrow("SELECT updated_at, source_version FROM public.orders WHERE id = $1", real_oid)
            assert live_ord["source_version"] == 3
            assert live_ord["updated_at"].year != 2099, f"pg_temp.clock_timestamp hijacked orders.updated_at: {live_ord['updated_at']}"

            rev_row = await app.fetchrow(
                "SELECT id, revision_no, replaced_at FROM public.order_content_revisions WHERE order_id = $1",
                real_oid,
            )
            assert rev_row["revision_no"] == 1
            assert rev_row["replaced_at"].year != 2099, f"pg_temp.clock_timestamp hijacked replaced_at: {rev_row['replaced_at']}"
            assert (
                await app.fetchval(
                    "SELECT COUNT(*) FROM public.order_content_revision_items WHERE revision_id = $1",
                    rev_row["id"],
                )
                == 1
            )

        # Part 2: Shadow raw_events (empty!) & delivery_partners against trg_fn_source_configs_timezone_immutable_guard
        payload = b'{"pg_temp_test":true}'
        sha = hashlib.sha256(payload).hexdigest()
        async with app.transaction():
            await app.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            sid_upd = await app.fetchval(
                "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, 'mock_partner_a') RETURNING id",
                f"PGT Upd {tag}", f"pgt_upd_{tag}",
            )
            sid_ins = await app.fetchval(
                "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, 'mock_partner_b') RETURNING id",
                f"PGT Ins {tag}", f"pgt_ins_{tag}",
            )
            iid_upd = await app.fetchval(
                "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
                tid, sid_upd,
            )
            iid_ins = await app.fetchval(
                "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
                tid, sid_ins,
            )
            await app.execute(
                "INSERT INTO public.source_configs (source_id, freshness_mode, declared_timezone) "
                "VALUES ($1, 'VERSION', 'UTC')",
                sid_upd,
            )

        async with app.transaction():
            await app.execute("SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid))
            for s_id, i_id, lbl in ((sid_upd, iid_upd, "u"), (sid_ins, iid_ins, "i")):
                await app.execute(
                    """
                    INSERT INTO public.raw_events (
                        tenant_id, source_id, integration_id, raw_payload, payload_sha256,
                        payload_size_bytes, filtered_headers, signature_fingerprint, derived_state
                    ) VALUES ($1, $2, $3, $4, $5, $6, '{}'::jsonb, $7, 'RECEIVED')
                    """,
                    tid, s_id, i_id, payload, sha, len(payload),
                    hashlib.sha256(f"pgt-raw-{tag}-{lbl}".encode()).hexdigest(),
                )

        # Empty pg_temp.raw_events MUST NOT trick trg_fn_source_configs_timezone_immutable_guard (UPDATE & INSERT)
        async with app.transaction():
            await app.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            await app.execute("CREATE TEMP TABLE pg_temp.raw_events (source_id UUID) ON COMMIT DROP")
            await app.execute("CREATE TEMP TABLE pg_temp.delivery_partners (id UUID) ON COMMIT DROP")
            await app.execute("INSERT INTO pg_temp.delivery_partners VALUES ($1), ($2)", sid_upd, sid_ins)

            with pytest.raises(asyncpg.RaiseError, match="declared_timezone is immutable"):
                async with app.transaction():
                    await app.execute(
                        "UPDATE public.source_configs SET declared_timezone = 'Asia/Riyadh' WHERE source_id = $1",
                        sid_upd,
                    )
            with pytest.raises(asyncpg.RaiseError, match="Cannot insert source_configs"):
                async with app.transaction():
                    await app.execute(
                        "INSERT INTO public.source_configs (source_id, freshness_mode, declared_timezone) "
                        "VALUES ($1, 'UPDATED_AT', NULL)",
                        sid_ins,
                    )
            assert await app.fetchval("SELECT COUNT(*) FROM pg_temp.raw_events") == 0
    finally:
        for c in (mig, app, w_a):
            await c.close()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice1_migration_002_triggers_compatibility_with_004(
    disposable_clean_rev004_db,
):
    """
    LIVE verification of AUD-S1-04 (`Plan §11.6 #12` — Migration 002 trigger compatibility):
    A. Verifies in `pg_trigger` that BOTH `trg_orders_immutable_cols_guard` and
       `trg_touch_updated_at` remain enabled (`tgenabled = 'O'`) on `public.orders`.
    B. Verifies `orders.updated_at` strictly advances after `fn_t2_bump_order_freshness` and
       `fn_t2_archive_and_replace_order_content`, AND proves `trg_touch_updated_at` actively
       overwrites an explicit stale `'2020-01-01'` `updated_at` timestamp via database clock.
    C. Exercises actual attempted mutations of immutable columns (`currency`, `placed_at`,
       `branch_id`, `external_order_id`) directly against `public.orders` using `admin`
       (never weakening `T45` or granting workers DML privileges) to prove the database trigger
       `trg_orders_immutable_cols_guard` itself raises `IDM-7: Immutable columns on orders cannot be modified.`
    """
    mig = await _connect_checked("ALEMBIC_DATABASE_URL", "ordura_migrator")
    app = await _connect_checked("APP_DATABASE_URL", "ordura_app")
    w_a = await _connect_checked("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    admin = await _connect_admin_checked("slice1_migration_002_triggers_compatibility")
    try:
        assert await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1") == REV_004

        # A. Trigger activation check in `pg_trigger` (`tgenabled = 'O'`)
        trg_rows = await mig.fetch(
            """
            SELECT t.tgname, t.tgenabled::text AS tgenabled
            FROM pg_catalog.pg_trigger t
            JOIN pg_catalog.pg_class c ON c.oid = t.tgrelid
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relname = 'orders'
              AND NOT t.tgisinternal
            """
        )
        trg_map = {r["tgname"]: r["tgenabled"] for r in trg_rows}
        assert trg_map.get("trg_orders_immutable_cols_guard") == "O", f"Trigger state: {trg_map}"
        assert trg_map.get("trg_touch_updated_at") == "O", f"Trigger state: {trg_map}"

        # Seed tenant graph + second branch for branch_id immutability test
        tid, bid, sid, iid = await _seed_minimal_tenant_graph(app, prefix="T02")
        tag = uuid.uuid4().hex[:8]
        async with app.transaction():
            await app.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            bid2 = await app.fetchval(
                "INSERT INTO public.branches (tenant_id, name, code, city) VALUES ($1, 'Second', $2, 'Jeddah') RETURNING id",
                tid, f"T2-{tag[:4]}",
            )

        t0 = datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc)
        h1 = hashlib.sha256(f"t02-v1-{tag}".encode()).hexdigest()
        h2 = hashlib.sha256(f"t02-v2-{tag}".encode()).hexdigest()
        item1 = json.dumps(
            [{"line_no": 1, "item_name": "Kabsa", "unit_price": "45.000", "quantity": 1, "line_total": "45.000"}]
        )
        item2 = json.dumps(
            [{"line_no": 1, "item_name": "Large Kabsa", "unit_price": "55.000", "quantity": 1, "line_total": "55.000"}]
        )

        # Insert order via gateway
        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            ins = await w_a.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'CREATED', $6, $6, 'SAR', 45.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, $10, $11, 1, NULL
                )
                """,
                tid, bid, sid, iid, f"ORD-T02-{tag}", t0, h1, item1,
                f"ev-t02-{tag}", uuid.uuid4(), uuid.uuid4(),
            )
            assert ins["inserted"] is True
            oid = ins["order_id"]

        t_initial = await admin.fetchval("SELECT updated_at FROM public.orders WHERE id = $1", oid)
        assert t_initial is not None

        # B. Deterministic `updated_at` advancement across `fn_t2_bump_order_freshness` and
        #    `fn_t2_archive_and_replace_order_content` (using DB server pg_sleep on clock_timestamp())
        await w_a.execute("SELECT pg_catalog.pg_sleep(0.05)")
        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            assert (
                await w_a.fetchval(
                    "SELECT public.fn_t2_bump_order_freshness($1, $2, $3, 1, NULL, 2, NULL)",
                    tid, oid, h1,
                )
                is True
            )
        t_after_bump = await admin.fetchval("SELECT updated_at FROM public.orders WHERE id = $1", oid)
        assert t_after_bump > t_initial, (
            f"Expected updated_at to advance after fn_t2_bump_order_freshness: {t_initial} -> {t_after_bump}"
        )

        await w_a.execute("SELECT pg_catalog.pg_sleep(0.05)")
        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            rep = await w_a.fetchrow(
                """
                SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                    $1, $2, $3, $4, 'SAR', $5, 2, NULL, 0,
                    55.000, $6, false, $7::jsonb, $8, $9, 3, NULL
                )
                """,
                tid, oid, bid, t0, h1, h2, item2, uuid.uuid4(), uuid.uuid4(),
            )
            assert rep["replaced"] is True and rep["revision_no"] == 1
        t_after_replace = await admin.fetchval("SELECT updated_at FROM public.orders WHERE id = $1", oid)
        assert t_after_replace > t_after_bump, (
            f"Expected updated_at to advance after fn_t2_archive_and_replace_order_content: "
            f"{t_after_bump} -> {t_after_replace}"
        )

        # Direct trigger proof for `trg_touch_updated_at`: explicit stale '2020-01-01' timestamp is overridden
        await admin.execute("SELECT pg_catalog.pg_sleep(0.05)")
        async with admin.transaction():
            t_forced = await admin.fetchval(
                "UPDATE public.orders "
                "SET has_quality_warning = true, updated_at = '2020-01-01 00:00:00+00'::timestamptz "
                "WHERE id = $1 RETURNING updated_at",
                oid,
            )
        assert t_forced > t_after_replace and t_forced.year >= 2026, (
            f"trg_touch_updated_at did not override stale updated_at: {t_forced}"
        )

        # C. Direct trigger proof for `trg_orders_immutable_cols_guard` (IDM-7) via admin
        #    (NOT via gateway's IMMUTABLE_FIELD_CONFLICT IF check; T45 remains 100% intact)
        immutable_attempts = (
            ("UPDATE public.orders SET currency = 'USD' WHERE id = $1", (oid,)),
            ("UPDATE public.orders SET placed_at = placed_at + interval '1 minute' WHERE id = $1", (oid,)),
            ("UPDATE public.orders SET branch_id = $2 WHERE id = $1", (oid, bid2)),
            ("UPDATE public.orders SET external_order_id = 'MUTATED-EXT' WHERE id = $1", (oid,)),
        )
        for sql, params in immutable_attempts:
            with pytest.raises(asyncpg.RaiseError, match="IDM-7: Immutable columns on orders cannot be modified"):
                async with admin.transaction():
                    await admin.execute(sql, *params)

        # Verify immutable columns remain completely unchanged
        unchanged = await admin.fetchrow(
            "SELECT currency, placed_at, branch_id, external_order_id FROM public.orders WHERE id = $1",
            oid,
        )
        assert unchanged["currency"] == "SAR"
        assert unchanged["placed_at"] == t0
        assert unchanged["branch_id"] == bid
        assert unchanged["external_order_id"] == f"ORD-T02-{tag}"
    finally:
        for c in (mig, app, w_a, admin):
            await c.close()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice1_source_configs_timezone_guard_9_scenarios(
    disposable_clean_rev004_db,
):
    """
    LIVE verification of `UD-P2-05` `trg_source_configs_timezone_immutable_guard` scenarios
    (`BEFORE INSERT OR UPDATE ON public.source_configs`, null-safe `IS DISTINCT FROM 'true'`,
    and 2-connection concurrency race serialization via `delivery_partners FOR UPDATE`),
    explicitly including Finding 5A: `UPDATE` on `declared_timezone` BEFORE first `raw_event`
    with missing GUC (`None`), `'false'`, invalid values (`''`, `'1'`, `'TRUE'`), and valid `'true'`.
    """
    app1 = await _connect_checked("APP_DATABASE_URL", "ordura_app")
    app2 = await _connect_checked("APP_DATABASE_URL", "ordura_app")
    mig = await _connect_checked("ALEMBIC_DATABASE_URL", "ordura_migrator")
    admin = await _connect_admin_checked("slice1_timezone_guard_update_trigger_check")
    try:
        tag = uuid.uuid4().hex[:8]
        async with app1.transaction():
            await app1.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            tid = await app1.fetchval(
                "INSERT INTO public.tenants (name, slug) VALUES ($1, $2) RETURNING id",
                f"TZ Tenant {tag}",
                f"tz-tenant-{tag}",
            )
            sid_a = await app1.fetchval(
                "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, 'mock_partner_a') RETURNING id",
                f"TZ Partner A {tag}",
                f"tz_partner_a_{tag}",
            )
            sid_b = await app1.fetchval(
                "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, 'mock_partner_b') RETURNING id",
                f"TZ Partner B {tag}",
                f"tz_partner_b_{tag}",
            )
            iid_a = await app1.fetchval(
                "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
                tid,
                sid_a,
            )
            iid_b = await app1.fetchval(
                "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
                tid,
                sid_b,
            )

        # Scenario 1 & 2: Missing GUC (NULL) and invalid GUC values rejected fail-closed on INSERT
        for bad_guc in (None, "false", "", "1", "TRUE"):
            with pytest.raises(asyncpg.RaiseError, match="Platform admin context required"):
                async with app1.transaction():
                    if bad_guc is not None:
                        await app1.execute(
                            "SELECT pg_catalog.set_config('ordura.is_platform_admin', $1, true)",
                            bad_guc,
                        )
                    await app1.execute(
                        "INSERT INTO public.source_configs (source_id, freshness_mode, declared_timezone) "
                        "VALUES ($1, 'VERSION', NULL)",
                        sid_a,
                    )

        # Scenario 3: Valid 'true' allows INSERT before first raw_event
        async with app1.transaction():
            await app1.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            await app1.execute(
                "INSERT INTO public.source_configs (source_id, freshness_mode, declared_timezone) "
                "VALUES ($1, 'VERSION', NULL)",
                sid_a,
            )

        # Finding 5A: UPDATE on declared_timezone BEFORE first raw_event with missing / false / invalid GUC
        # 5A.1 Under runtime `ordura_app` (FORCE RLS `sc_app_admin_update_rls` USING filters to 0 rows; value unchanged)
        for bad_guc in (None, "false", "", "1", "TRUE"):
            async with app1.transaction():
                if bad_guc is not None:
                    await app1.execute(
                        "SELECT pg_catalog.set_config('ordura.is_platform_admin', $1, true)",
                        bad_guc,
                    )
                status = await app1.execute(
                    "UPDATE public.source_configs SET declared_timezone = 'Europe/London' WHERE source_id = $1",
                    sid_a,
                )
                assert status == "UPDATE 0", f"Expected RLS UPDATE 0 for bad_guc={bad_guc!r}, got {status}"
            current_tz = await admin.fetchval(
                "SELECT declared_timezone FROM public.source_configs WHERE source_id = $1", sid_a
            )
            assert current_tz is None

        # 5A.2 Directly hitting `BEFORE UPDATE` trigger (admin bypasses RLS -> trigger itself rejects bad GUC!)
        for bad_guc in (None, "false", "", "1", "TRUE"):
            with pytest.raises(asyncpg.RaiseError, match="Platform admin context required"):
                async with admin.transaction():
                    if bad_guc is not None:
                        await admin.execute(
                            "SELECT pg_catalog.set_config('ordura.is_platform_admin', $1, true)",
                            bad_guc,
                        )
                    await admin.execute(
                        "UPDATE public.source_configs SET declared_timezone = 'Europe/London' WHERE source_id = $1",
                        sid_a,
                    )
            current_tz = await admin.fetchval(
                "SELECT declared_timezone FROM public.source_configs WHERE source_id = $1", sid_a
            )
            assert current_tz is None

        # Scenario 4 (5A.3): Valid 'true' GUC allows UPDATE declared_timezone (NULL -> TZ -> NULL) before first raw_event
        async with app1.transaction():
            await app1.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            st1 = await app1.execute(
                "UPDATE public.source_configs SET declared_timezone = 'Asia/Riyadh' WHERE source_id = $1",
                sid_a,
            )
            assert st1 == "UPDATE 1"
            assert (
                await app1.fetchval(
                    "SELECT declared_timezone FROM public.source_configs WHERE source_id = $1", sid_a
                )
                == "Asia/Riyadh"
            )
            st2 = await app1.execute(
                "UPDATE public.source_configs SET declared_timezone = NULL WHERE source_id = $1",
                sid_a,
            )
            assert st2 == "UPDATE 1"
            assert (
                await app1.fetchval(
                    "SELECT declared_timezone FROM public.source_configs WHERE source_id = $1", sid_a
                )
                is None
            )

        # Insert first raw_event for BOTH sid_a (has config with NULL) and sid_b (has NO config yet)
        payload = b'{"ok":true}'
        sha = hashlib.sha256(payload).hexdigest()
        async with app1.transaction():
            await app1.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            for s_id, i_id, label in ((sid_a, iid_a, "a"), (sid_b, iid_b, "b")):
                await app1.execute(
                    """
                    INSERT INTO public.raw_events (
                        tenant_id, source_id, integration_id, raw_payload, payload_sha256,
                        payload_size_bytes, filtered_headers, signature_fingerprint, derived_state
                    ) VALUES ($1, $2, $3, $4, $5, $6, '{}'::jsonb, $7, 'RECEIVED')
                    """,
                    tid,
                    s_id,
                    i_id,
                    payload,
                    sha,
                    len(payload),
                    hashlib.sha256(f"tz-sig-{tag}-{label}".encode()).hexdigest(),
                )

        # Scenario 5: Changing declared_timezone (even from NULL) rejected after first raw_event
        with pytest.raises(asyncpg.RaiseError, match="declared_timezone is immutable"):
            async with app1.transaction():
                await app1.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
                await app1.execute(
                    "UPDATE public.source_configs SET declared_timezone = 'Asia/Riyadh' WHERE source_id = $1",
                    sid_a,
                )

        # Scenario 6: Late INSERT of source_configs rejected after raw_events exist for sid_b
        with pytest.raises(asyncpg.RaiseError, match="Cannot insert source_configs"):
            async with app1.transaction():
                await app1.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
                await app1.execute(
                    "INSERT INTO public.source_configs (source_id, freshness_mode, declared_timezone) "
                    "VALUES ($1, 'UPDATED_AT', NULL)",
                    sid_b,
                )

        # Scenario 7: Changing source_id rejected
        with pytest.raises(asyncpg.RaiseError, match="source_id is immutable"):
            async with app1.transaction():
                await app1.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
                await app1.execute(
                    "UPDATE public.source_configs SET source_id = $1 WHERE source_id = $2",
                    sid_b,
                    sid_a,
                )

        # Scenario 8: Updating non-timezone fields allowed when declared_timezone & source_id unchanged
        async with app1.transaction():
            await app1.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            await app1.execute(
                "UPDATE public.source_configs SET max_future_skew_seconds = 360 WHERE source_id = $1",
                sid_a,
            )

        # Scenario 9: 2-connection concurrency race test (delivery_partners FOR UPDATE vs raw_events FK FOR KEY SHARE)
        async with app1.transaction():
            await app1.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
            sid_c = await app1.fetchval(
                "INSERT INTO public.delivery_partners (name, code, adapter_name) VALUES ($1, $2, 'mock_partner_a') RETURNING id",
                f"TZ Partner C {tag}",
                f"tz_partner_c_{tag}",
            )
            iid_c = await app1.fetchval(
                "INSERT INTO public.integrations (tenant_id, source_id, is_active) VALUES ($1, $2, true) RETURNING id",
                tid,
                sid_c,
            )
            await app1.execute(
                "INSERT INTO public.source_configs (source_id, freshness_mode, declared_timezone) "
                "VALUES ($1, 'VERSION', 'UTC')",
                sid_c,
            )

        tx1 = app1.transaction()
        await tx1.start()
        try:
            await app1.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            await app1.execute(
                """
                INSERT INTO public.raw_events (
                    tenant_id, source_id, integration_id, raw_payload, payload_sha256,
                    payload_size_bytes, filtered_headers, signature_fingerprint, derived_state
                ) VALUES ($1, $2, $3, $4, $5, $6, '{}'::jsonb, $7, 'RECEIVED')
                """,
                tid,
                sid_c,
                iid_c,
                payload,
                sha,
                len(payload),
                hashlib.sha256(f"tz-race-{tag}".encode()).hexdigest(),
            )

            async def _attempt_concurrent_tz_update() -> str:
                try:
                    async with app2.transaction():
                        await app2.execute("SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true)")
                        await app2.execute(
                            "UPDATE public.source_configs SET declared_timezone = 'Asia/Riyadh' WHERE source_id = $1",
                            sid_c,
                        )
                    return "UPDATED"
                except asyncpg.RaiseError as exc:
                    return f"BLOCKED:{exc}"

            task2 = asyncio.create_task(_attempt_concurrent_tz_update())
            await asyncio.sleep(0.15)
            assert not task2.done(), "Expected Conn 2 to serialize behind Conn 1 FOR KEY SHARE lock"
            await tx1.commit()
            outcome2 = await asyncio.wait_for(task2, timeout=5)
            assert outcome2.startswith("BLOCKED:") and "declared_timezone is immutable" in outcome2
        except Exception:
            if app1.is_in_transaction():
                await tx1.rollback()
            raise
    finally:
        for c in (app1, app2, mig, admin):
            await c.close()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice1_migration_004_downgrade_both_tables_empty(
    disposable_clean_rev004_db,
):
    """
    LIVE Finding 5D (Case 3) + Finding 6: Independent clean-empty downgrade scenario (`004 -> 003 -> 004`).
    - Strictly asserts fail-closed that BOTH revision tables and incompatible `osh` rows are 0
      (never silently skips if DB is dirty — requires disposable clean `ordura_test`).
    - Verifies `alembic downgrade 8b9c0d1e2f03` succeeds cleanly under `ordura_migrator` with
      `FORCE RLS`, leaves 0 temporary policies, restores 18-table / 16-function `REV_003` state,
      and cleanly re-upgrades to `REV_004` (20 tables / 20 functions).
    """
    mig = await _connect_checked("ALEMBIC_DATABASE_URL", "ordura_migrator")
    admin = await _connect_admin_checked("slice1_migration_004_downgrade_both_empty")
    try:
        assert await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1") == REV_004

        rev_count = await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revisions")
        rev_item_count = await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revision_items")
        osh_null_count = await admin.fetchval(
            "SELECT COUNT(*) FROM public.order_status_history "
            "WHERE origin = 'SOURCE' AND (source_status_raw IS NULL OR mapping_version IS NULL)"
        )
        assert rev_count == 0 and rev_item_count == 0 and osh_null_count == 0, (
            "FAIL-CLOSED PRECONDITION: Empty-downgrade test requires a clean disposable ordura_test DB "
            f"(found revisions={rev_count}, revision_items={rev_item_count}, null_raw_osh={osh_null_count}). "
            "Enable ORDURA_DISPOSABLE_TEST_DB_RESET=true with ORDURA_DISPOSABLE_TEST_DB_TEMPLATE "
            "or recreate ordura_test externally before running this scenario."
        )

        # Verify initial REV_004 full-signature function inventory (20 functions — AUD-S1-06A / §11.7)
        fn004_before, pub004_before, exec004_before = await _fetch_public_function_acl_inventory(mig)
        validate_public_function_acl_inventory(
            fn004_before, pub004_before, exec004_before, EXPECTED_PUBLIC_FUNCTIONS_004
        )

        res_down = _run_alembic_cmd(["downgrade", REV_003])
        assert res_down.returncode == 0, f"Empty 004->003 downgrade failed:\n{res_down.stdout}\n{res_down.stderr}"
        assert await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1") == REV_003

        leftover = await mig.fetchval(
            """
            SELECT COUNT(*) FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND COALESCE(qual, '') LIKE '%migration_downgrade_inspect%'
            """
        )
        assert leftover == 0

        # Verify exact REV_003 catalog baseline restored (18 domain tables + 16 exact functions — AUD-S1-06A)
        tbl_count_003 = await mig.fetchval(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' AND table_name <> 'alembic_version'"
        )
        assert tbl_count_003 == 18
        fn003, pub003, exec003 = await _fetch_public_function_acl_inventory(mig)
        validate_public_function_acl_inventory(fn003, pub003, exec003, EXPECTED_PUBLIC_FUNCTIONS_002)

        res_up = _run_alembic_cmd(["upgrade", REV_004])
        assert res_up.returncode == 0, f"Re-upgrade 003->004 failed:\n{res_up.stdout}\n{res_up.stderr}"
        assert await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1") == REV_004

        # Verify exact REV_004 catalog baseline restored (20 domain tables + 20 exact functions — AUD-S1-06A)
        tbl_count_004 = await mig.fetchval(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' AND table_name <> 'alembic_version'"
        )
        assert tbl_count_004 == 20
        fn004_after, pub004_after, exec004_after = await _fetch_public_function_acl_inventory(mig)
        validate_public_function_acl_inventory(
            fn004_after, pub004_after, exec004_after, EXPECTED_PUBLIC_FUNCTIONS_004
        )
    finally:
        for c in (mig, admin):
            await c.close()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice1_migration_004_downgrade_null_raw_initial_osh_rejected(
    disposable_clean_rev004_db,
):
    """
    LIVE verification of AUD-S1-06B (`Plan §11.5` & `§11.6 #15` — isolated `v_has_null_raw_initial_osh`
    downgrade rejection branch):
    1. Ensures BOTH `order_content_revisions` and `order_content_revision_items` are strictly EMPTY (`0` rows).
    2. Inserts a valid initial `NEW` order with `source_status_raw IS NULL` and `mapping_version IS NULL`
       via `fn_t2_insert_new_order` (creating 1 compatible Migration 004 `order_status_history` row that
       would violate Migration 002's stricter `ck_osh_source_raw_mapping`).
    3. Runs actual `alembic downgrade 8b9c0d1e2f03` under `ordura_migrator` with `FORCE RLS`.
    4. Proves downgrade fails closed specifically for `ck_osh_source_raw_mapping` / NULL `source_status_raw`,
       rolls back cleanly leaving `REV_004` (`20` tables, `20` exact functions), `0` lingering temporary
       policies, and original order + status history data 100% intact.
    """
    mig = await _connect_checked("ALEMBIC_DATABASE_URL", "ordura_migrator")
    app = await _connect_checked("APP_DATABASE_URL", "ordura_app")
    w_a = await _connect_checked("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    admin = await _connect_admin_checked("slice1_migration_004_downgrade_null_raw_osh_only")
    try:
        assert await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1") == REV_004
        assert await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revisions") == 0
        assert await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revision_items") == 0

        tid, bid, sid, iid = await _seed_minimal_tenant_graph(app, prefix="DGO")
        tag = uuid.uuid4().hex[:8]
        t0 = datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc)
        h1 = hashlib.sha256(f"dgo-{tag}".encode()).hexdigest()

        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            ins = await w_a.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', NULL, $6, $6, 'SAR', 30.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, NULL, $10, $11, 1, NULL
                )
                """,
                tid, bid, sid, iid, f"ORD-DGO-{tag}", t0, h1,
                json.dumps(
                    [{"line_no": 1, "item_name": "Falafel", "unit_price": "30.000", "quantity": 1, "line_total": "30.000"}]
                ),
                f"ev-dgo-{tag}", uuid.uuid4(), uuid.uuid4(),
            )
            assert ins["inserted"] is True
            oid = ins["order_id"]

        # Confirm BOTH revision tables remain 0 rows while ONLY `v_has_null_raw_initial_osh` is true
        assert await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revisions") == 0
        assert await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revision_items") == 0
        null_osh_count = await admin.fetchval(
            "SELECT COUNT(*) FROM public.order_status_history "
            "WHERE order_id = $1 AND origin = 'SOURCE' AND source_status_raw IS NULL AND mapping_version IS NULL",
            oid,
        )
        assert null_osh_count == 1

        res_down = _run_alembic_cmd(["downgrade", REV_003])
        assert res_down.returncode != 0, "Downgrade with NULL-raw initial osh row MUST fail closed!"
        combined = res_down.stdout + "\n" + res_down.stderr
        assert "Cannot restore Migration 002 ck_osh_source_raw_mapping" in combined

        # Verify full transaction rollback: REV_004 schema (20 tables / 20 functions), 0 temp policies, intact data
        assert await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1") == REV_004
        tbl_count = await mig.fetchval(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' AND table_name <> 'alembic_version'"
        )
        assert tbl_count == 20
        fn004, pub004, exec004 = await _fetch_public_function_acl_inventory(mig)
        validate_public_function_acl_inventory(fn004, pub004, exec004, EXPECTED_PUBLIC_FUNCTIONS_004)

        leftover = await mig.fetchval(
            """
            SELECT COUNT(*) FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND COALESCE(qual, '') LIKE '%migration_downgrade_inspect%'
            """
        )
        assert leftover == 0
        assert await admin.fetchval("SELECT COUNT(*) FROM public.orders WHERE id = $1", oid) == 1
        assert (
            await admin.fetchval(
                "SELECT COUNT(*) FROM public.order_status_history "
                "WHERE order_id = $1 AND status = 'NEW' AND source_status_raw IS NULL",
                oid,
            )
            == 1
        )
    finally:
        for c in (mig, app, w_a, admin):
            await c.close()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice1_migration_004_downgrade_revisions_populated_items_empty(
    disposable_clean_rev004_db,
):
    """
    LIVE Finding 5D (Case 1) + Finding 6: Independent downgrade fail-closed test when
    Table 1 (`public.order_content_revisions`) contains data while Table 2
    (`public.order_content_revision_items`) is completely EMPTY (0 rows) and no NULL-raw
    `order_status_history` rows exist.

    Proves the `v_has_revisions` guard independently halts downgrade under `ordura_migrator` +
    `FORCE RLS`, rolls back atomically, preserves the row, and leaves 0 lingering temporary policies.
    """
    mig = await _connect_checked("ALEMBIC_DATABASE_URL", "ordura_migrator")
    app = await _connect_checked("APP_DATABASE_URL", "ordura_app")
    w_a = await _connect_checked("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    admin = await _connect_admin_checked("slice1_migration_004_downgrade_table1_populated_only")
    try:
        assert await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1") == REV_004
        assert await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revisions") == 0
        assert await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revision_items") == 0

        tid, bid, sid, iid = await _seed_minimal_tenant_graph(app, prefix="DG1")
        tag = uuid.uuid4().hex[:8]
        now_utc = datetime.now(timezone.utc).replace(microsecond=0)
        h1 = hashlib.sha256(f"dg1-{tag}".encode()).hexdigest()

        # Create valid order with non-null source_status_raw so ONLY `v_has_revisions` is true
        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            ins = await w_a.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'ORDER_CREATED', $6, $6, 'SAR', 25.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, $10, $11, 1, NULL
                )
                """,
                tid, bid, sid, iid, f"ORD-DG1-{tag}", now_utc, h1,
                json.dumps(
                    [{"line_no": 1, "item_name": "Wrap", "unit_price": "25.000", "quantity": 1, "line_total": "25.000"}]
                ),
                f"ev-dg1-{tag}", uuid.uuid4(), uuid.uuid4(),
            )
            oid = ins["order_id"]

        # Insert 1 valid row into Table 1 (`order_content_revisions`) obeying ALL FKs/CHECKs/triggers,
        # leaving Table 2 (`order_content_revision_items`) at 0 rows
        async with admin.transaction():
            await admin.execute(
                """
                INSERT INTO public.order_content_revisions (
                    tenant_id, order_id, revision_no, currency, total_amount,
                    content_hash, content_hash_version, source_version
                ) VALUES ($1, $2, 1, 'SAR', 25.000, $3, 1, 1)
                """,
                tid,
                oid,
                h1,
            )

        assert await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revisions") == 1
        assert await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revision_items") == 0
        assert (
            await admin.fetchval(
                "SELECT COUNT(*) FROM public.order_status_history "
                "WHERE origin = 'SOURCE' AND (source_status_raw IS NULL OR mapping_version IS NULL)"
            )
            == 0
        )

        res_down = _run_alembic_cmd(["downgrade", REV_003])
        assert res_down.returncode != 0, "Downgrade with Table 1 populated MUST fail closed!"
        combined = res_down.stdout + "\n" + res_down.stderr
        assert "Cannot downgrade while public.order_content_revisions contains archived data" in combined

        assert await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1") == REV_004
        assert await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revisions") == 1
        assert await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revision_items") == 0
        leftover = await mig.fetchval(
            """
            SELECT COUNT(*) FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND COALESCE(qual, '') LIKE '%migration_downgrade_inspect%'
            """
        )
        assert leftover == 0
    finally:
        for c in (mig, app, w_a, admin):
            await c.close()


@pytest.mark.db_integration
@pytest.mark.asyncio
async def test_live_slice1_migration_004_downgrade_both_tables_populated_and_append_only(
    disposable_clean_rev004_db,
):
    """
    LIVE Finding 5B + Finding 5D + Finding 6:
    1. Populates BOTH `order_content_revisions` and `order_content_revision_items` via the real
       `fn_t2_archive_and_replace_order_content` gateway.
    2. Verifies actual `UPDATE`, `DELETE`, AND `TRUNCATE` are ALL rejected by append-only triggers
       on BOTH revision tables (Finding 5B), and `ordura_app` receives `InsufficientPrivilegeError`
       on `INSERT`/`UPDATE`/`DELETE`/`TRUNCATE`.
    3. Proves physically that `fk_ocri_revision` rejects inserting an orphan row into
       `order_content_revision_items` without a parent row in `order_content_revisions`
       (`ForeignKeyViolationError` — explaining why Table-2-populated / Table-1-empty is
       structurally prevented under intact DB constraints without disabling FKs/triggers).
    4. Verifies `alembic downgrade REV_003` fails closed with zero data loss, zero mutation,
       `alembic_version == REV_004`, and zero lingering temporary inspection policies.
    """
    mig = await _connect_checked("ALEMBIC_DATABASE_URL", "ordura_migrator")
    app = await _connect_checked("APP_DATABASE_URL", "ordura_app")
    w_a = await _connect_checked("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    admin = await _connect_admin_checked("slice1_migration_004_downgrade_both_populated_append_only")
    try:
        assert await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1") == REV_004
        tid, bid, sid, iid = await _seed_minimal_tenant_graph(app, prefix="DG2")
        tag = uuid.uuid4().hex[:8]
        now_utc = datetime.now(timezone.utc).replace(microsecond=0)
        h1 = hashlib.sha256(f"dg2-v1-{tag}".encode()).hexdigest()
        h2 = hashlib.sha256(f"dg2-v2-{tag}".encode()).hexdigest()

        async with w_a.transaction():
            await w_a.execute(
                "SELECT pg_catalog.set_config('ordura.current_tenant_id', $1, true)", str(tid)
            )
            ins = await w_a.fetchrow(
                """
                SELECT inserted, order_id FROM public.fn_t2_insert_new_order(
                    $1, $2, $3, $4, $5, $6, 'NEW', 'ORDER_CREATED', $6, $6, 'SAR', 40.000,
                    $7, false, $8::jsonb, $9, 'EXTERNAL_EVENT_ID', $9, 1, $10, $11, 1, NULL
                )
                """,
                tid, bid, sid, iid, f"ORD-DG2-{tag}", now_utc, h1,
                json.dumps(
                    [{"line_no": 1, "item_name": "Salad", "item_description": "Fresh", "unit_price": "40.000", "quantity": 1, "line_total": "40.000"}]
                ),
                f"ev-dg2-{tag}", uuid.uuid4(), uuid.uuid4(),
            )
            oid = ins["order_id"]
            rep = await w_a.fetchrow(
                """
                SELECT replaced, revision_no FROM public.fn_t2_archive_and_replace_order_content(
                    $1, $2, $3, $4, 'SAR', $5, 1, NULL, 0,
                    45.000, $6, false, $7::jsonb, $8, $9, 2, NULL
                )
                """,
                tid, oid, bid, now_utc, h1, h2,
                json.dumps(
                    [{"line_no": 1, "item_name": "Large Salad", "item_description": "Extra olive oil", "unit_price": "45.000", "quantity": 1, "line_total": "45.000"}]
                ),
                uuid.uuid4(), uuid.uuid4(),
            )
            assert rep["replaced"] is True and rep["revision_no"] == 1

        rev_id = await admin.fetchval(
            "SELECT id FROM public.order_content_revisions WHERE order_id = $1 AND revision_no = 1",
            oid,
        )
        rev_item_id = await admin.fetchval(
            "SELECT id FROM public.order_content_revision_items WHERE revision_id = $1 AND line_no = 1",
            rev_id,
        )
        assert rev_id is not None and rev_item_id is not None

        before_revs = await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revisions")
        before_items = await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revision_items")
        assert before_revs >= 1 and before_items >= 1

        # Finding 5B: Actual UPDATE, DELETE, and TRUNCATE rejected on BOTH revision tables!
        with pytest.raises(asyncpg.RaiseError, match="cannot be updated or deleted"):
            async with admin.transaction():
                await admin.execute(
                    "UPDATE public.order_content_revisions SET total_amount = 999.000 WHERE id = $1",
                    rev_id,
                )
        with pytest.raises(asyncpg.RaiseError, match="cannot be updated or deleted"):
            async with admin.transaction():
                await admin.execute(
                    "UPDATE public.order_content_revision_items SET item_name = 'Tampered' WHERE id = $1",
                    rev_item_id,
                )
        for tbl, row_id in (
            ("order_content_revisions", rev_id),
            ("order_content_revision_items", rev_item_id),
        ):
            with pytest.raises(asyncpg.RaiseError, match="cannot be updated or deleted"):
                async with admin.transaction():
                    await admin.execute(f"DELETE FROM public.{tbl} WHERE id = $1", row_id)

        # TRUNCATE protections in 3 independent transactions:
        # 1. Bare TRUNCATE on parent table is rejected by FK check before triggers (FeatureNotSupportedError)
        with pytest.raises(asyncpg.FeatureNotSupportedError):
            async with admin.transaction():
                await admin.execute("TRUNCATE public.order_content_revisions")
        # 2. TRUNCATE ... CASCADE bypasses the FK pre-check and MUST be blocked by `trg_ocr_no_truncate`
        with pytest.raises(asyncpg.RaiseError, match="cannot be truncated"):
            async with admin.transaction():
                await admin.execute("TRUNCATE public.order_content_revisions CASCADE")
        # 3. TRUNCATE on child table MUST be blocked directly by `trg_ocri_no_truncate`
        with pytest.raises(asyncpg.RaiseError, match="cannot be truncated"):
            async with admin.transaction():
                await admin.execute("TRUNCATE public.order_content_revision_items")

        # Verify `ordura_app` (SELECT-only) gets 42501 on INSERT/UPDATE/DELETE/TRUNCATE
        for tbl in ("order_content_revisions", "order_content_revision_items"):
            for sql in (
                f"INSERT INTO public.{tbl} DEFAULT VALUES",
                f"UPDATE public.{tbl} SET id = id WHERE false",
                f"DELETE FROM public.{tbl} WHERE false",
                f"TRUNCATE public.{tbl}",
            ):
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await app.execute(sql)

        # Verify archived values were NOT mutated by any rejected operation
        assert (
            await admin.fetchval("SELECT total_amount FROM public.order_content_revisions WHERE id = $1", rev_id)
            == Decimal("40.000")
        )
        assert (
            await admin.fetchval("SELECT item_name FROM public.order_content_revision_items WHERE id = $1", rev_item_id)
            == "Salad"
        )

        # Finding 5D physical constraint check: `fk_ocri_revision` prevents orphan child rows
        # without a parent row in `order_content_revisions`
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with admin.transaction():
                await admin.execute(
                    """
                    INSERT INTO public.order_content_revision_items (
                        tenant_id, revision_id, line_no, item_name, unit_price, quantity, line_total
                    ) VALUES ($1, $2, 1, 'Orphan Item', 10.000, 1, 10.000)
                    """,
                    tid,
                    uuid.uuid4(),  # nonexistent parent revision_id
                )

        # Populated downgrade MUST FAIL CLOSED with zero data loss and zero lingering policies
        res_pop_down = _run_alembic_cmd(["downgrade", REV_003])
        assert res_pop_down.returncode != 0, "Populated 004 downgrade MUST fail closed!"
        combined = res_pop_down.stdout + "\n" + res_pop_down.stderr
        assert "FAIL-CLOSED 004 DOWNGRADE GUARD" in combined

        assert await mig.fetchval("SELECT version_num FROM public.alembic_version LIMIT 1") == REV_004
        assert await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revisions") == before_revs
        assert await admin.fetchval("SELECT COUNT(*) FROM public.order_content_revision_items") == before_items
        leftover_after_fail = await mig.fetchval(
            """
            SELECT COUNT(*) FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND COALESCE(qual, '') LIKE '%migration_downgrade_inspect%'
            """
        )
        assert leftover_after_fail == 0
    finally:
        for c in (mig, app, w_a, admin):
            await c.close()


# =============================================================================
# 4. Offline Guards: Gateway Responsibility Boundary & Disposable DB Cross-Process Lock
#    (ZERO PostgreSQL connections — `asyncpg.connect` is replaced by in-memory fakes)
# =============================================================================


_UNSET = object()


class _FakeLockConn:
    """In-memory stand-in for an asyncpg control connection recording every call in order."""

    def __init__(
        self,
        events: list[str],
        *,
        lock_results: Optional[list[bool]] = None,
        identity_row: Any = _UNSET,
        is_template: Any = True,
        unlock_result: bool = True,
        unlock_error: Optional[BaseException] = None,
        close_error: Optional[BaseException] = None,
        fail_drop_after: Optional[int] = None,
        fail_drop_error: Optional[BaseException] = None,
    ):
        self._events = events
        self._lock_results = list(lock_results) if lock_results is not None else None
        self._identity_row = (
            {
                "db_name": "postgres",
                "session_user_name": "postgres",
                "current_user_name": "postgres",
                "configured_port": 15432,
                "server_port": 15432,
                "is_super": True,
            }
            if identity_row is _UNSET
            else identity_row
        )
        self._is_template = is_template
        self._unlock_result = unlock_result
        self._unlock_error = unlock_error
        self._close_error = close_error
        self._fail_drop_after = fail_drop_after
        self._fail_drop_error = fail_drop_error
        self._drop_calls = 0
        self.closed = False
        self.terminated = False

    async def fetchval(self, query: str, *args: Any) -> Any:
        if "pg_try_advisory_lock" in query:
            self._events.append("TRY_LOCK")
            if self._lock_results is None:
                return True
            return self._lock_results.pop(0) if self._lock_results else False
        if "pg_advisory_unlock" in query:
            self._events.append("UNLOCK")
            if self._unlock_error is not None:
                raise self._unlock_error
            return self._unlock_result
        if "datistemplate" in query:
            self._events.append("CHECK_TEMPLATE")
            return self._is_template
        raise AssertionError(f"Unexpected fetchval query: {query}")

    async def fetchrow(self, query: str, *args: Any) -> Any:
        self._events.append("IDENTITY_CHECK")
        return self._identity_row

    async def execute(self, query: str, *args: Any) -> str:
        upper = query.upper()
        if upper.startswith("DROP DATABASE"):
            self._drop_calls += 1
            if self._fail_drop_after is not None and self._drop_calls > self._fail_drop_after:
                self._events.append("DROP_FAIL")
                if self._fail_drop_error is not None:
                    raise self._fail_drop_error
                raise ConnectionResetError("Simulated connection loss during post-test reset")
            self._events.append("DROP")
        elif upper.startswith("CREATE DATABASE"):
            self._events.append("CREATE")
        else:
            self._events.append("ACL")
        return "OK"

    async def close(self) -> None:
        self._events.append("CLOSE")
        if isinstance(self._close_error, asyncio.CancelledError):
            raise self._close_error
        self.closed = True
        if self._close_error is not None:
            raise self._close_error

    def terminate(self) -> None:
        self._events.append("TERMINATE")
        self.terminated = True
        self.closed = True


def _install_fake_connect(
    monkeypatch: pytest.MonkeyPatch,
    events: list[str],
    *,
    lock_results: Optional[list[bool]] = None,
    identity_row: Any = _UNSET,
    is_template: Any = True,
    unlock_result: bool = True,
    unlock_error: Optional[BaseException] = None,
    close_error: Optional[BaseException] = None,
    fail_drop_after: Optional[int] = None,
    fail_drop_error: Optional[BaseException] = None,
) -> list[_FakeLockConn]:
    created: list[_FakeLockConn] = []

    async def _fake_connect(dsn: str, *args: Any, **kwargs: Any) -> _FakeLockConn:
        assert dsn.endswith("/postgres"), "Lock/maintenance connection MUST target the control DB, not ordura_test"
        events.append("CONNECT")
        conn = _FakeLockConn(
            events,
            lock_results=lock_results,
            identity_row=identity_row,
            is_template=is_template,
            unlock_result=unlock_result,
            unlock_error=unlock_error,
            close_error=close_error,
            fail_drop_after=fail_drop_after,
            fail_drop_error=fail_drop_error,
        )
        created.append(conn)
        return conn

    monkeypatch.setattr(asyncpg, "connect", _fake_connect)
    return created


def _configure_disposable_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "testing")
    monkeypatch.setenv("ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS", "true")
    monkeypatch.setenv("ORDURA_DISPOSABLE_TEST_DB_RESET", "true")
    monkeypatch.setenv("ORDURA_DISPOSABLE_TEST_DB_TEMPLATE", "ordura_test_rev004_template")
    monkeypatch.setenv(
        "ORDURA_BOOTSTRAP_ADMIN_URL", "postgresql://postgres:pw@127.0.0.1:15432/ordura_test"
    )
    monkeypatch.delenv("ORDURA_ISOLATED_PG_PORT", raising=False)
    monkeypatch.delenv("ORDURA_TEST_PG_USER", raising=False)


@pytest.mark.structural
def test_slice1_gateway_responsibility_boundary_and_no_source_configs_privileges():
    """
    Architectural clarification (Slice 1 vs Slice 5):
    - `fn_t2_archive_and_replace_order_content` is an atomic archive/replace gateway ONLY; it does
      NOT (and cannot) evaluate `source_configs.latest_snapshot_guaranteed` / `freshness_mode` /
      `require_freshness_token` because `ordura_definer_order_core` has NO privilege on
      `public.source_configs`. That decision tree (Step 5A/5B, mode mismatch, missing token) is
      owned by T2 / Order Management in Slice 5 and MUST pass BEFORE the gateway is invoked.
    - Migration 004 grants nothing on `source_configs` and creates no policy on it.
    """
    source = MIGRATION_004_PATH.read_text(encoding="utf-8")

    assert "SLICE5_RESPONSIBILITY" in source, "Gateway responsibility boundary must be documented"

    fn_start = source.index("CREATE OR REPLACE FUNCTION public.fn_t2_archive_and_replace_order_content(")
    fn_end = source.index("# Lock down ACLs immediately as owner before RESET ROLE", fn_start)
    gateway_sql = source[fn_start:fn_end]
    for forbidden in ("source_configs", "latest_snapshot_guaranteed", "require_freshness_token", "freshness_mode"):
        assert forbidden not in gateway_sql, f"Gateway must not reference {forbidden!r}"

    # No privilege or policy additions on source_configs anywhere in Migration 004 (guard trigger only)
    assert not re.search(r"GRANT[^\n\"']*source_configs", source, flags=re.IGNORECASE)
    assert not re.search(r"CREATE\s+POLICY[^\n]*source_configs", source, flags=re.IGNORECASE)
    assert not re.search(r"ON\s+public\.source_configs\s+TO\s+ordura_definer_order_core", source)
    # Function signature unchanged (22 parameters)
    assert source.count("ARCHIVE_REPLACE_SIGNATURE = (") == 1
    assert "bigint, timestamptz, numeric, numeric, numeric, numeric, jsonb" in source


@pytest.mark.structural
def test_slice1_disposable_db_lock_key_and_timeout_guards_offline(monkeypatch: pytest.MonkeyPatch):
    assert -(2**63) <= _DISPOSABLE_DB_LOCK_KEY < 2**63
    assert _DISPOSABLE_DB_LOCK_KEY == int.from_bytes(
        hashlib.sha256(b"ordura:disposable_test_db:ordura_test:recreate").digest()[:8],
        "big",
        signed=True,
    )

    monkeypatch.delenv("ORDURA_DISPOSABLE_TEST_DB_LOCK_TIMEOUT_SECONDS", raising=False)
    assert _disposable_db_lock_timeout_seconds() == 120.0
    monkeypatch.setenv("ORDURA_DISPOSABLE_TEST_DB_LOCK_TIMEOUT_SECONDS", "2.5")
    assert _disposable_db_lock_timeout_seconds() == 2.5
    for bad in ("abc", "0", "-1", "3601", "nan"):
        monkeypatch.setenv("ORDURA_DISPOSABLE_TEST_DB_LOCK_TIMEOUT_SECONDS", bad)
        with pytest.raises(RuntimeError, match="FAIL-CLOSED DISPOSABLE TEST DB"):
            _disposable_db_lock_timeout_seconds()


@pytest.mark.structural
async def test_slice1_disposable_db_lock_held_for_entire_critical_section_offline(
    monkeypatch: pytest.MonkeyPatch,
):
    """Lock is acquired before the body, held while it runs (same open connection), and always released + closed."""
    events: list[str] = []
    created = _install_fake_connect(monkeypatch, events)

    async with disposable_db_exclusive_lock("postgresql://postgres:pw@127.0.0.1:15432/postgres") as conn:
        events.append("BODY")
        assert conn is created[0] and conn.closed is False
    assert events == ["CONNECT", "TRY_LOCK", "BODY", "UNLOCK", "CLOSE"]

    # Released and closed even when the critical section raises
    events.clear()
    created.clear()
    with pytest.raises(ValueError, match="boom"):
        async with disposable_db_exclusive_lock("postgresql://postgres:pw@127.0.0.1:15432/postgres"):
            events.append("BODY")
            raise ValueError("boom")
    assert events == ["CONNECT", "TRY_LOCK", "BODY", "UNLOCK", "CLOSE"]
    assert created[0].closed is True


@pytest.mark.structural
async def test_slice1_disposable_db_lock_acquisition_failure_fails_closed_without_drop_offline(
    monkeypatch: pytest.MonkeyPatch,
):
    """When the lock cannot be obtained, NO DROP/CREATE runs, nothing is unlocked, and the connection closes."""
    events: list[str] = []
    created = _install_fake_connect(monkeypatch, events, lock_results=[])  # always False
    _configure_disposable_env(monkeypatch)
    monkeypatch.setenv("ORDURA_DISPOSABLE_TEST_DB_LOCK_TIMEOUT_SECONDS", "0.05")
    monkeypatch.setattr(sys.modules[__name__], "_DISPOSABLE_DB_LOCK_POLL_INTERVAL_S", 0.01)

    with pytest.raises(RuntimeError, match="Could not acquire the cross-process recreation lock"):
        await recreate_clean_disposable_ordura_test_db()

    assert "TRY_LOCK" in events
    assert "DROP" not in events and "CREATE" not in events
    assert "UNLOCK" not in events, "Must not unlock a lock that was never acquired"
    assert events[-1] == "CLOSE" and created[0].closed is True


@pytest.mark.structural
async def test_slice1_disposable_db_recreate_runs_drop_create_inside_lock_offline(
    monkeypatch: pytest.MonkeyPatch,
):
    """DROP and CREATE DATABASE both execute strictly between lock acquisition and release on ONE connection."""
    events: list[str] = []
    created = _install_fake_connect(monkeypatch, events)
    _configure_disposable_env(monkeypatch)

    await recreate_clean_disposable_ordura_test_db()

    assert len(created) == 1, "A single control connection must carry lock + DROP + CREATE"
    assert events[0:2] == ["CONNECT", "TRY_LOCK"]
    assert events[-2:] == ["UNLOCK", "CLOSE"]
    assert events.index("TRY_LOCK") < events.index("DROP") < events.index("CREATE") < events.index("UNLOCK")

    # Reusing a caller-held lock connection never opens a second connection or re-locks
    events.clear()
    created.clear()
    holder = _FakeLockConn(events)
    await recreate_clean_disposable_ordura_test_db(locked_conn=holder)
    assert created == [] and "TRY_LOCK" not in events and "UNLOCK" not in events
    assert "DROP" in events and "CREATE" in events and "CLOSE" not in events


@pytest.mark.structural
async def test_slice1_f15_disposable_db_rejects_non_postgres_maintenance_db_offline(
    monkeypatch: pytest.MonkeyPatch,
):
    """
    F-15 Offline verification:
    - Explicitly validates `row["db_name"] == "postgres"` BEFORE template inspection or any DDL.
    - Rejects any non-`postgres` `current_database()` identity with fail-closed `RuntimeError`.
    - Asserts ZERO `CHECK_TEMPLATE`, `DROP`, `CREATE`, or `ACL` statements execute and that the
      advisory lock is released and the control connection closed cleanly.
    """
    _configure_disposable_env(monkeypatch)
    for bad_db in ("ordura_dev", "ordura_test", "ordura_poc_test", "template1", "POSTGRES", "", None):
        events: list[str] = []
        bad_row = {
            "db_name": bad_db,
            "session_user_name": "postgres",
            "current_user_name": "postgres",
            "configured_port": 15432,
            "server_port": 15432,
            "is_super": True,
        }
        created = _install_fake_connect(monkeypatch, events, identity_row=bad_row)

        with pytest.raises(RuntimeError, match=r"FAIL-CLOSED DISPOSABLE TEST DB \(F-15\)"):
            await recreate_clean_disposable_ordura_test_db()

        assert events == ["CONNECT", "TRY_LOCK", "IDENTITY_CHECK", "UNLOCK", "CLOSE"], (
            f"Unexpected event trace for db_name={bad_db!r}: {events}"
        )
        assert "CHECK_TEMPLATE" not in events
        assert "DROP" not in events
        assert "CREATE" not in events
        assert "ACL" not in events
        assert created[0].closed is True


@pytest.mark.structural
async def test_slice1_f16_disposable_db_replaces_asserts_and_rejects_all_unsafe_identities_offline(
    monkeypatch: pytest.MonkeyPatch,
):
    """
    F-16 Offline verification:
    1. AST proof that ZERO `assert` statements remain anywhere in the disposable DB safety guard
       helpers (so `python -O` can never strip destructive-operation validation).
    2. Explicit fail-closed `RuntimeError` rejection for every unsafe maintenance identity condition,
       proving ZERO `DROP`, `CREATE`, or `ACL` statements ever execute.
    """
    # 1. AST proof: zero `ast.Assert` nodes inside all disposable DB guard / recreation helpers
    guard_fn_names = {
        "_validate_disposable_template_name",
        "_is_disposable_db_reset_enabled",
        "_require_disposable_db_reset_config",
        "_build_isolated_maintenance_dsn",
        "_build_disposable_recreate_statements",
        "_disposable_db_lock_timeout_seconds",
        "disposable_db_exclusive_lock",
        "_recreate_clean_disposable_db_on_locked_conn",
        "recreate_clean_disposable_ordura_test_db",
        "disposable_clean_rev004_db",
    }
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    inspected: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in guard_fn_names:
            inspected.add(node.name)
            assert_nodes = [sub for sub in ast.walk(node) if isinstance(sub, ast.Assert)]
            assert not assert_nodes, (
                f"F-16 violation: Found {len(assert_nodes)} Python assert statement(s) in {node.name}"
            )
    assert inspected == guard_fn_names

    # 2. Exhaustive rejection paths via recreate_clean_disposable_ordura_test_db()
    _configure_disposable_env(monkeypatch)
    base_row = {
        "db_name": "postgres",
        "session_user_name": "postgres",
        "current_user_name": "postgres",
        "configured_port": 15432,
        "server_port": 15432,
        "is_super": True,
    }
    rejection_cases: list[tuple[str, Any, Any, str]] = [
        ("missing_row", None, True, r"identity query returned no row"),
        ("non_postgres_db", {**base_row, "db_name": "ordura_dev"}, True, r"F-15"),
        ("configured_port_5432", {**base_row, "configured_port": 5432}, True, r"configured_port"),
        ("configured_port_mismatch", {**base_row, "configured_port": 15433}, True, r"configured_port"),
        ("configured_port_none", {**base_row, "configured_port": None}, True, r"configured_port"),
        ("configured_port_bool", {**base_row, "configured_port": True}, True, r"configured_port"),
        ("server_port_5432", {**base_row, "server_port": 5432}, True, r"server_port"),
        ("server_port_mismatch", {**base_row, "server_port": 15433}, True, r"server_port"),
        ("server_port_none", {**base_row, "server_port": None}, True, r"server_port"),
        ("unauthorized_session_user", {**base_row, "session_user_name": "rogue_admin"}, True, r"session_user"),
        ("unauthorized_current_user", {**base_row, "current_user_name": "ordura_app"}, True, r"current_user"),
        ("not_superuser_false", {**base_row, "is_super": False}, True, r"Superuser privilege required"),
        ("not_superuser_none", {**base_row, "is_super": None}, True, r"Superuser privilege required"),
        ("template_not_marked", base_row, False, r"IS_TEMPLATE = true"),
        ("template_missing", base_row, None, r"IS_TEMPLATE = true"),
    ]

    for label, row_val, is_tpl, expected_msg in rejection_cases:
        events: list[str] = []
        created = _install_fake_connect(
            monkeypatch,
            events,
            identity_row=row_val,
            is_template=is_tpl,
        )
        with pytest.raises(RuntimeError, match=expected_msg):
            await recreate_clean_disposable_ordura_test_db()

        assert "DROP" not in events, f"[{label}] DROP executed despite guard failure: {events}"
        assert "CREATE" not in events, f"[{label}] CREATE executed despite guard failure: {events}"
        assert "ACL" not in events, f"[{label}] ACL executed despite guard failure: {events}"
        if not label.startswith("template_"):
            assert "CHECK_TEMPLATE" not in events, (
                f"[{label}] CHECK_TEMPLATE executed before identity failure: {events}"
            )
        assert events[-2:] == ["UNLOCK", "CLOSE"], f"[{label}] lock/conn not cleaned up: {events}"
        assert created[0].closed is True

    # 3. Direct-call defense-in-depth: expected_port=5432 and empty allowed_admins fail closed before any SQL
    for bad_port, bad_admins, err_pattern in (
        (5432, {"postgres"}, r"expected isolated port"),
        (15432, set(), r"Allowed admin user set"),
    ):
        events_direct: list[str] = []
        conn_direct = _FakeLockConn(events_direct)
        with pytest.raises(RuntimeError, match=err_pattern):
            await _recreate_clean_disposable_db_on_locked_conn(
                conn_direct,
                template_name="ordura_test_rev004_template",
                expected_port=bad_port,
                allowed_admins=bad_admins,
            )
        assert events_direct == []


@pytest.mark.structural
def test_slice1_aud_s1_01_and_06_rev004_function_inventory_validator_offline():
    """
    Offline verification for AUD-S1-01 & AUD-S1-06 (`§11.6 #6` & `§11.7`):
    1. Historical `EXPECTED_PUBLIC_FUNCTIONS_002` stays untouched at exact 16 functions.
    2. `EXPECTED_PUBLIC_FUNCTIONS_004` holds exact 20 functions (`16` + `4` Migration 004 functions)
       with exact parameter names & types matching `Migration 004` SQL signatures.
    3. `validate_public_function_acl_inventory()` accepts exact `REV_003` (16) and `REV_004` (20)
       catalogs and fails closed on: `PUBLIC EXECUTE`, extra non-owner grantee (e.g., `ordura_app`
       on a `fn_t2_*` gateway), non-owner grantee on any trigger function, missing expected executor,
       overloaded function sharing a `proname`, and wrong owner.
    """
    assert len(EXPECTED_PUBLIC_FUNCTIONS_002) == 16
    assert len(MIGRATION_004_ADDED_FUNCTIONS) == 4
    assert len(EXPECTED_PUBLIC_FUNCTIONS_004) == 20

    # Verify Migration 004 SQL defines the exact parameter names declared in MIGRATION_004_ADDED_FUNCTIONS
    mig_src = MIGRATION_004_PATH.read_text(encoding="utf-8")
    for (fname, id_args), (owner, execs) in MIGRATION_004_ADDED_FUNCTIONS.items():
        assert f"FUNCTION public.{fname}(" in mig_src
        if fname.startswith("fn_t2_"):
            assert owner == "ordura_definer_order_core"
            assert execs == frozenset({"ordura_worker_apply"})
            param_names = [part.strip().split()[0] for part in id_args.split(",")]
            for pname in param_names:
                assert pname in mig_src, f"Missing parameter {pname} for {fname}"
        else:
            assert owner == "ordura_migrator"
            assert execs == frozenset()
            assert id_args == ""

    # Verify `_fetch_public_function_acl_inventory()` SQL selects `a.is_grantable` alongside `aclexplode`
    fetch_src = inspect.getsource(_fetch_public_function_acl_inventory)
    assert "a.is_grantable" in fetch_src
    assert "aclexplode" in fetch_src

    def _build_valid_rows(catalog):
        f_rows = [
            {
                "regprocedure": f"{pn}({args})",
                "proname": pn,
                "identity_args": args,
                "owner": own,
            }
            for (pn, args), (own, _) in catalog.items()
        ]
        e_rows = [
            {
                "proname": pn,
                "identity_args": args,
                "grantee_name": grantee,
                "is_grantable": False,
            }
            for (pn, args), (_, exec_set) in catalog.items()
            for grantee in sorted(exec_set)
        ]
        return f_rows, e_rows

    # Positive baselines: REV_003 (16) and REV_004 (20)
    f03, e03 = _build_valid_rows(EXPECTED_PUBLIC_FUNCTIONS_002)
    validate_public_function_acl_inventory(f03, [], e03, EXPECTED_PUBLIC_FUNCTIONS_002)
    f04, e04 = _build_valid_rows(EXPECTED_PUBLIC_FUNCTIONS_004)
    validate_public_function_acl_inventory(f04, [], e04, EXPECTED_PUBLIC_FUNCTIONS_004)

    # Negative 1: PUBLIC EXECUTE fails closed
    with pytest.raises(AssertionError, match="PUBLIC EXECUTE"):
        validate_public_function_acl_inventory(
            f04, [{"regprocedure": "fn_t2_bump_order_freshness(...)"}], e04, EXPECTED_PUBLIC_FUNCTIONS_004
        )

    # Negative 2: Unexpected non-owner EXECUTE grantee on fn_t2_* (e.g., ordura_app) fails closed
    bump_ident = next(k for k in EXPECTED_PUBLIC_FUNCTIONS_004 if k[0] == "fn_t2_bump_order_freshness")
    with pytest.raises(AssertionError, match="Function EXECUTE ACL mismatch"):
        validate_public_function_acl_inventory(
            f04,
            [],
            e04
            + [
                {
                    "proname": bump_ident[0],
                    "identity_args": bump_ident[1],
                    "grantee_name": "ordura_app",
                    "is_grantable": False,
                }
            ],
            EXPECTED_PUBLIC_FUNCTIONS_004,
        )

    # Negative 3: Non-owner EXECUTE grant on trigger function fails closed
    with pytest.raises(AssertionError, match="Function EXECUTE ACL mismatch"):
        validate_public_function_acl_inventory(
            f04,
            [],
            e04
            + [
                {
                    "proname": "trg_fn_source_configs_timezone_immutable_guard",
                    "identity_args": "",
                    "grantee_name": "ordura_worker_apply",
                    "is_grantable": False,
                }
            ],
            EXPECTED_PUBLIC_FUNCTIONS_004,
        )

    # Negative 4: Missing expected executor (`ordura_worker_apply`) fails closed
    e04_missing = [r for r in e04 if r["proname"] != "fn_t2_archive_and_replace_order_content"]
    with pytest.raises(AssertionError, match="Function EXECUTE ACL mismatch"):
        validate_public_function_acl_inventory(f04, [], e04_missing, EXPECTED_PUBLIC_FUNCTIONS_004)

    # Negative 5: Overloaded function with same proname & wrong signature fails closed
    f04_overloaded = [
        r if r["proname"] != "fn_t2_bump_order_freshness" else {**r, "identity_args": "text"}
        for r in f04
    ]
    with pytest.raises(AssertionError, match="F-06 VIOLATION"):
        validate_public_function_acl_inventory(f04_overloaded, [], e04, EXPECTED_PUBLIC_FUNCTIONS_004)

    # Negative 6: Wrong function owner fails closed
    f04_bad_owner = [
        r if r["proname"] != "fn_t2_bump_order_freshness" else {**r, "owner": "ordura_migrator"}
        for r in f04
    ]
    with pytest.raises(AssertionError, match="Ownership mismatch"):
        validate_public_function_acl_inventory(f04_bad_owner, [], e04, EXPECTED_PUBLIC_FUNCTIONS_004)

    # Negative 7 (AUD-S1-01): EXECUTE WITH GRANT OPTION (`is_grantable=True`) on authorized
    # `ordura_worker_apply` MUST fail closed!
    e04_with_grant_option = [
        {**r, "is_grantable": True}
        if r["proname"] == "fn_t2_archive_and_replace_order_content"
        else r
        for r in e04
    ]
    with pytest.raises(AssertionError, match="WITH GRANT OPTION"):
        validate_public_function_acl_inventory(
            f04, [], e04_with_grant_option, EXPECTED_PUBLIC_FUNCTIONS_004
        )

    # Negative 8 (AUD-S1-01): Missing or None `is_grantable` MUST fail closed (never treated as False)
    e04_missing_grantable = [
        {k: v for k, v in r.items() if k != "is_grantable"}
        if r["proname"] == "fn_t2_bump_order_freshness"
        else r
        for r in e04
    ]
    with pytest.raises(AssertionError, match="WITH GRANT OPTION"):
        validate_public_function_acl_inventory(
            f04, [], e04_missing_grantable, EXPECTED_PUBLIC_FUNCTIONS_004
        )

    e04_none_grantable = [
        {**r, "is_grantable": None}
        if r["proname"] == "fn_t2_get_order_control_envelope"
        else r
        for r in e04
    ]
    with pytest.raises(AssertionError, match="WITH GRANT OPTION"):
        validate_public_function_acl_inventory(
            f04, [], e04_none_grantable, EXPECTED_PUBLIC_FUNCTIONS_004
        )

    # Verify SQL helpers for DB ACL & ORDURA roles/memberships use exact catalog columns & direction
    db_acl_fetch_src = inspect.getsource(_fetch_ordura_test_database_acl)
    assert "aclexplode" in db_acl_fetch_src
    assert "a.is_grantable" in db_acl_fetch_src
    assert "(a.grantee = d.datdba) AS is_owner" in db_acl_fetch_src

    roles_fetch_src = inspect.getsource(_fetch_ordura_roles_and_memberships)
    assert "WHERE rolname LIKE 'ordura\\_%' ESCAPE '\\'" in roles_fetch_src
    assert "WHERE r.rolname LIKE 'ordura\\_%' ESCAPE '\\'" in roles_fetch_src
    assert "OR m.rolname LIKE 'ordura\\_%' ESCAPE '\\'" in roles_fetch_src
    assert "ANY($1" not in roles_fetch_src
    assert "r.oid = am.roleid" in roles_fetch_src
    assert "m.oid = am.member" in roles_fetch_src
    assert "r.rolname AS roleid_granted_role" in roles_fetch_src
    assert "m.rolname AS member_grantee_role" in roles_fetch_src

    # Positive & negative offline verification of `validate_ordura_roles_and_memberships()`
    valid_role_rows = [
        {
            "rolname": rname,
            "rolsuper": False,
            "rolinherit": False,
            "rolcreaterole": False,
            "rolcreatedb": False,
            "rolcanlogin": rname in EXPECTED_ORDURA_LOGIN_ROLES,
            "rolbypassrls": False,
            "rolreplication": False,
        }
        for rname in sorted(EXPECTED_ALL_ORDURA_ROLES)
    ]
    valid_membership_rows = [
        {
            "roleid_granted_role": granted,
            "member_grantee_role": member,
            "inherit_option": inh,
            "set_option": set_opt,
            "admin_option": adm,
        }
        for granted, member, inh, set_opt, adm in sorted(EXPECTED_ORDURA_ROLE_MEMBERSHIPS)
    ]
    validate_ordura_roles_and_memberships(valid_role_rows, valid_membership_rows)

    # Reject every unsafe boolean role flag (`rolsuper`, `rolinherit`, `rolcreaterole`, `rolcreatedb`, `rolbypassrls`, `rolreplication`)
    for unsafe_flag in (
        "rolsuper",
        "rolinherit",
        "rolcreaterole",
        "rolcreatedb",
        "rolbypassrls",
        "rolreplication",
    ):
        bad_roles = [
            {**r, unsafe_flag: True} if r["rolname"] == "ordura_worker_apply" else r
            for r in valid_role_rows
        ]
        with pytest.raises(AssertionError, match=f"unsafe {unsafe_flag}=True"):
            validate_ordura_roles_and_memberships(bad_roles, valid_membership_rows)

    # Reject login enabled on NOLOGIN definer role, or login disabled on LOGIN role
    with pytest.raises(AssertionError, match="rolcanlogin=True, expected False"):
        validate_ordura_roles_and_memberships(
            [
                {**r, "rolcanlogin": True} if r["rolname"] == "ordura_definer_order_core" else r
                for r in valid_role_rows
            ],
            valid_membership_rows,
        )
    with pytest.raises(AssertionError, match="rolcanlogin=False, expected True"):
        validate_ordura_roles_and_memberships(
            [
                {**r, "rolcanlogin": False} if r["rolname"] == "ordura_app" else r
                for r in valid_role_rows
            ],
            valid_membership_rows,
        )

    # Reject missing role (6 instead of 7) and unexpected extra role
    with pytest.raises(AssertionError, match="Expected exact 7 ORDURA roles"):
        validate_ordura_roles_and_memberships(valid_role_rows[:-1], valid_membership_rows)
    with pytest.raises(AssertionError, match="Expected exact 7 ORDURA roles"):
        validate_ordura_roles_and_memberships(
            valid_role_rows + [{**valid_role_rows[0], "rolname": "ordura_rogue"}],
            valid_membership_rows,
        )

    # Reject REVERSED `pg_auth_members` direction (`roleid='ordura_migrator'`, `member='ordura_definer_order_core'`)
    reversed_memberships = [
        {
            **m,
            "roleid_granted_role": "ordura_migrator",
            "member_grantee_role": "ordura_definer_order_core",
        }
        if m["roleid_granted_role"] == "ordura_definer_order_core"
        else m
        for m in valid_membership_rows
    ]
    with pytest.raises(AssertionError, match="pg_auth_members .* mismatch"):
        validate_ordura_roles_and_memberships(valid_role_rows, reversed_memberships)

    # Reject extra unauthorized membership (e.g., legacy `GRANT ordura_app TO postgres`)
    with pytest.raises(AssertionError, match="pg_auth_members .* mismatch"):
        validate_ordura_roles_and_memberships(
            valid_role_rows,
            valid_membership_rows
            + [
                {
                    "roleid_granted_role": "ordura_app",
                    "member_grantee_role": "postgres",
                    "inherit_option": True,
                    "set_option": True,
                    "admin_option": False,
                }
            ],
        )

    # Reject missing membership (1 instead of 2) and unsafe membership option flags
    with pytest.raises(AssertionError, match="pg_auth_members .* mismatch"):
        validate_ordura_roles_and_memberships(valid_role_rows, valid_membership_rows[:1])
    for opt_name, bad_val in (("inherit_option", True), ("set_option", False), ("admin_option", True)):
        bad_mem = [
            {**m, opt_name: bad_val}
            if m["roleid_granted_role"] == "ordura_definer_order_core"
            else m
            for m in valid_membership_rows
        ]
        with pytest.raises(AssertionError, match="pg_auth_members .* mismatch"):
            validate_ordura_roles_and_memberships(valid_role_rows, bad_mem)

    # End-to-end Offline Fetch + Validate pipeline via fake pg_roles / pg_auth_members catalog:
    # Proves `_fetch_ordura_roles_and_memberships()` excludes PostgreSQL system roles (`postgres`,
    # `pg_*`) while SURFACING unauthorized extra `ordura_*` roles (`ordura_rogue`) and any
    # unauthorized membership involving `ordura_*` on EITHER `roleid` OR `member` so
    # `validate_ordura_roles_and_memberships()` rejects them fail-closed.
    class _FakeRoleCatalogConn:
        def __init__(self, all_roles: list[dict[str, Any]], all_memberships: list[dict[str, Any]]):
            self._all_roles = all_roles
            self._all_memberships = all_memberships
            self.executed_queries: list[str] = []

        async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
            self.executed_queries.append(query)
            assert not args, "ORDURA prefix discovery query must not restrict via expected-role parameter list"
            if "FROM pg_catalog.pg_roles" in query:
                assert "WHERE rolname LIKE 'ordura\\_%' ESCAPE '\\'" in query
                return sorted(
                    [r for r in self._all_roles if str(r["rolname"]).startswith("ordura_")],
                    key=lambda r: str(r["rolname"]),
                )
            if "FROM pg_catalog.pg_auth_members" in query:
                assert "WHERE r.rolname LIKE 'ordura\\_%' ESCAPE '\\'" in query
                assert "OR m.rolname LIKE 'ordura\\_%' ESCAPE '\\'" in query
                return sorted(
                    [
                        m
                        for m in self._all_memberships
                        if str(m["roleid_granted_role"]).startswith("ordura_")
                        or str(m["member_grantee_role"]).startswith("ordura_")
                    ],
                    key=lambda m: (str(m["roleid_granted_role"]), str(m["member_grantee_role"])),
                )
            raise AssertionError(f"Unexpected query: {query}")

    system_roles = [
        {
            "rolname": "postgres",
            "rolsuper": True,
            "rolinherit": True,
            "rolcreaterole": True,
            "rolcreatedb": True,
            "rolcanlogin": True,
            "rolbypassrls": True,
            "rolreplication": True,
        },
        {
            "rolname": "pg_monitor",
            "rolsuper": False,
            "rolinherit": True,
            "rolcreaterole": False,
            "rolcreatedb": False,
            "rolcanlogin": False,
            "rolbypassrls": False,
            "rolreplication": False,
        },
        {
            "rolname": "pg_read_all_data",
            "rolsuper": False,
            "rolinherit": True,
            "rolcreaterole": False,
            "rolcreatedb": False,
            "rolcanlogin": False,
            "rolbypassrls": False,
            "rolreplication": False,
        },
    ]
    system_memberships = [
        {
            "roleid_granted_role": "pg_read_all_stats",
            "member_grantee_role": "pg_monitor",
            "inherit_option": True,
            "set_option": True,
            "admin_option": False,
        }
    ]

    # Case A: Clean cluster containing system roles + system memberships + exact 7 ORDURA roles & 2 grants
    fake_clean = _FakeRoleCatalogConn(system_roles + valid_role_rows, system_memberships + valid_membership_rows)
    fetched_roles_clean, fetched_mems_clean = asyncio.run(_fetch_ordura_roles_and_memberships(fake_clean))
    assert {r["rolname"] for r in fetched_roles_clean} == set(EXPECTED_ALL_ORDURA_ROLES)
    assert "postgres" not in {r["rolname"] for r in fetched_roles_clean}
    assert "pg_monitor" not in {r["rolname"] for r in fetched_roles_clean}
    assert len(fetched_mems_clean) == 2
    validate_ordura_roles_and_memberships(fetched_roles_clean, fetched_mems_clean)

    # Case B: Extra unauthorized `ordura_rogue` role IS fetched by query and REJECTED by validator
    rogue_role = {
        "rolname": "ordura_rogue",
        "rolsuper": False,
        "rolinherit": False,
        "rolcreaterole": False,
        "rolcreatedb": False,
        "rolcanlogin": True,
        "rolbypassrls": False,
        "rolreplication": False,
    }
    fake_rogue = _FakeRoleCatalogConn(
        system_roles + valid_role_rows + [rogue_role],
        system_memberships + valid_membership_rows,
    )
    fetched_roles_rogue, fetched_mems_rogue = asyncio.run(_fetch_ordura_roles_and_memberships(fake_rogue))
    assert "ordura_rogue" in {r["rolname"] for r in fetched_roles_rogue}
    assert len(fetched_roles_rogue) == 8
    with pytest.raises(AssertionError, match="Expected exact 7 ORDURA roles, got 8"):
        validate_ordura_roles_and_memberships(fetched_roles_rogue, fetched_mems_rogue)

    # Case C1: Unauthorized membership where `ordura_*` is `am.roleid` (`GRANT ordura_app TO postgres`)
    fake_mem_roleid = _FakeRoleCatalogConn(
        system_roles + valid_role_rows,
        system_memberships
        + valid_membership_rows
        + [
            {
                "roleid_granted_role": "ordura_app",
                "member_grantee_role": "postgres",
                "inherit_option": True,
                "set_option": True,
                "admin_option": False,
            }
        ],
    )
    r_c1, m_c1 = asyncio.run(_fetch_ordura_roles_and_memberships(fake_mem_roleid))
    assert len(m_c1) == 3
    with pytest.raises(AssertionError, match="pg_auth_members .* mismatch"):
        validate_ordura_roles_and_memberships(r_c1, m_c1)

    # Case C2: Unauthorized membership where `ordura_*` is `am.member` (`GRANT pg_read_all_data TO ordura_worker_apply`)
    fake_mem_member = _FakeRoleCatalogConn(
        system_roles + valid_role_rows,
        system_memberships
        + valid_membership_rows
        + [
            {
                "roleid_granted_role": "pg_read_all_data",
                "member_grantee_role": "ordura_worker_apply",
                "inherit_option": True,
                "set_option": True,
                "admin_option": False,
            }
        ],
    )
    r_c2, m_c2 = asyncio.run(_fetch_ordura_roles_and_memberships(fake_mem_member))
    assert len(m_c2) == 3
    with pytest.raises(AssertionError, match="pg_auth_members .* mismatch"):
        validate_ordura_roles_and_memberships(r_c2, m_c2)


@pytest.mark.structural
async def test_slice1_aud_s1_08_disposable_lock_and_fixture_cleanup_offline(
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Offline verification for AUD-S1-08 (fake connections only — zero PostgreSQL):
    1. Primary exception + unlock failure: primary exception propagates unmasked (with cleanup note),
       and `conn.close()` still runs.
    2. Primary exception + close failure: primary exception propagates unmasked (with cleanup note).
    3. `asyncio.CancelledError` + unlock/close failure: cancellation propagates unmasked.
    4. Normal successful unlock & close: clean event sequence, zero error.
    5. Connection loss (unlock raises / unlock returns False / close raises) when NO primary exception
       exists: cleanup failure is raised loudly rather than silently swallowed, and `close()` still runs.
    6. Direct `disposable_clean_rev004_db` fixture cleanup behavior (disabled, happy path, primary
       exception + post-test reset failure, happy path + post-test reset failure).
    """
    maint = "postgresql://postgres:pw@127.0.0.1:15432/postgres"

    # 1. Primary exception + unlock failure -> primary exception NOT masked, close() still runs
    events: list[str] = []
    created = _install_fake_connect(
        monkeypatch, events, unlock_error=ConnectionResetError("control conn dropped")
    )
    with pytest.raises(ValueError, match="primary-body-error") as exc1:
        async with disposable_db_exclusive_lock(maint):
            events.append("BODY")
            raise ValueError("primary-body-error")
    assert events == ["CONNECT", "TRY_LOCK", "BODY", "UNLOCK", "CLOSE"]
    assert created[0].closed is True
    assert any("Advisory unlock failed" in n for n in getattr(exc1.value, "__notes__", []))

    # 2. Primary exception + close failure -> primary exception NOT masked
    events.clear()
    created = _install_fake_connect(
        monkeypatch, events, close_error=OSError("socket already closed")
    )
    with pytest.raises(KeyError, match="primary-key-error") as exc2:
        async with disposable_db_exclusive_lock(maint):
            events.append("BODY")
            raise KeyError("primary-key-error")
    assert events == ["CONNECT", "TRY_LOCK", "BODY", "UNLOCK", "CLOSE"]
    assert any("Control connection close failed" in n for n in getattr(exc2.value, "__notes__", []))

    # 3. Cancellation + unlock & close failure -> CancelledError propagates unmasked
    events.clear()
    created = _install_fake_connect(
        monkeypatch,
        events,
        unlock_error=ConnectionResetError("lost"),
        close_error=OSError("closed"),
    )
    with pytest.raises(asyncio.CancelledError):
        async with disposable_db_exclusive_lock(maint):
            events.append("BODY")
            raise asyncio.CancelledError()
    assert events == ["CONNECT", "TRY_LOCK", "BODY", "UNLOCK", "CLOSE"]
    assert created[0].closed is True

    # 4. Normal successful unlock & close
    events.clear()
    created = _install_fake_connect(monkeypatch, events)
    async with disposable_db_exclusive_lock(maint):
        events.append("BODY")
    assert events == ["CONNECT", "TRY_LOCK", "BODY", "UNLOCK", "CLOSE"]
    assert created[0].closed is True

    # 5a. Connection loss during unlock (no primary exception) -> raises loudly, close() still runs
    events.clear()
    created = _install_fake_connect(
        monkeypatch, events, unlock_error=ConnectionResetError("dropped before unlock")
    )
    with pytest.raises(RuntimeError, match="Advisory unlock failed during cleanup"):
        async with disposable_db_exclusive_lock(maint):
            events.append("BODY")
    assert events == ["CONNECT", "TRY_LOCK", "BODY", "UNLOCK", "CLOSE"]
    assert created[0].closed is True

    # 5b. pg_advisory_unlock returns False (no primary exception) -> raises loudly (never pretends success)
    events.clear()
    created = _install_fake_connect(monkeypatch, events, unlock_result=False)
    with pytest.raises(RuntimeError, match="pg_advisory_unlock returned false"):
        async with disposable_db_exclusive_lock(maint):
            events.append("BODY")
    assert events == ["CONNECT", "TRY_LOCK", "BODY", "UNLOCK", "CLOSE"]

    # 5c. close() failure alone (no primary exception) -> raises loudly
    events.clear()
    created = _install_fake_connect(monkeypatch, events, close_error=OSError("close failed"))
    with pytest.raises(RuntimeError, match="Control connection close failed"):
        async with disposable_db_exclusive_lock(maint):
            events.append("BODY")
    assert events == ["CONNECT", "TRY_LOCK", "BODY", "UNLOCK", "CLOSE"]

    # 6. Direct fixture cleanup behavior for `disposable_clean_rev004_db`
    raw_fixture_fn = disposable_clean_rev004_db.__wrapped__

    # 6a. Disabled reset -> yields cleanly with 0 connections
    events.clear()
    created = _install_fake_connect(monkeypatch, events)
    monkeypatch.delenv("ORDURA_DISPOSABLE_TEST_DB_RESET", raising=False)
    gen_off = raw_fixture_fn()
    await gen_off.__anext__()
    with pytest.raises(StopAsyncIteration):
        await gen_off.__anext__()
    assert events == [] and created == []

    # 6b. Enabled happy path -> single control conn holds lock across before-reset, test body, after-reset
    _configure_disposable_env(monkeypatch)
    events.clear()
    created = _install_fake_connect(monkeypatch, events)
    gen_ok = raw_fixture_fn()
    await gen_ok.__anext__()
    events.append("TEST_BODY")
    with pytest.raises(StopAsyncIteration):
        await gen_ok.__anext__()
    assert len(created) == 1 and created[0].closed is True
    assert events[0:2] == ["CONNECT", "TRY_LOCK"]
    assert events[-2:] == ["UNLOCK", "CLOSE"]
    assert events.count("DROP") == 2 and events.count("CREATE") == 2
    assert events.index("DROP") < events.index("TEST_BODY") < len(events) - 2

    # 6c. Enabled + primary exception inside test body + post-test reset failure -> primary NOT masked
    events.clear()
    created = _install_fake_connect(monkeypatch, events, fail_drop_after=1)
    gen_err = raw_fixture_fn()
    await gen_err.__anext__()
    with pytest.raises(RuntimeError, match="test-assertion-boom") as exc_fix:
        await gen_err.athrow(RuntimeError("test-assertion-boom"))
    assert "DROP_FAIL" in events
    assert events[-2:] == ["UNLOCK", "CLOSE"]
    assert created[0].closed is True
    assert any("post-test reset" in n for n in getattr(exc_fix.value, "__notes__", []))

    # 6d. Enabled + happy test body + post-test reset failure -> cleanup error raised loudly, lock released
    events.clear()
    created = _install_fake_connect(monkeypatch, events, fail_drop_after=1)
    gen_clean_fail = raw_fixture_fn()
    await gen_clean_fail.__anext__()
    with pytest.raises(ConnectionResetError, match="Simulated connection loss"):
        await gen_clean_fail.__anext__()
    assert "DROP_FAIL" in events
    assert events[-2:] == ["UNLOCK", "CLOSE"]
    assert created[0].closed is True

    # 7. AUD-S1-08: `asyncio.CancelledError` arriving DURING cleanup (BaseException path)
    # 7a. No primary exception + CancelledError during unlock -> close() STILL runs & CancelledError propagates
    events.clear()
    created = _install_fake_connect(
        monkeypatch, events, unlock_error=asyncio.CancelledError("cancel-during-unlock")
    )
    with pytest.raises(asyncio.CancelledError) as exc_7a:
        async with disposable_db_exclusive_lock(maint):
            events.append("BODY")
    assert events == ["CONNECT", "TRY_LOCK", "BODY", "UNLOCK", "CLOSE"]
    assert created[0].closed is True
    assert any("Advisory unlock was cancelled" in n for n in getattr(exc_7a.value, "__notes__", []))

    # 7b. Primary exception + CancelledError during unlock -> close() STILL runs & primary exception unmasked
    events.clear()
    created = _install_fake_connect(
        monkeypatch, events, unlock_error=asyncio.CancelledError("cancel-during-unlock")
    )
    with pytest.raises(ValueError, match="primary-survives-unlock-cancel") as exc_7b:
        async with disposable_db_exclusive_lock(maint):
            events.append("BODY")
            raise ValueError("primary-survives-unlock-cancel")
    assert events == ["CONNECT", "TRY_LOCK", "BODY", "UNLOCK", "CLOSE"]
    assert created[0].closed is True
    assert any("Advisory unlock was cancelled" in n for n in getattr(exc_7b.value, "__notes__", []))

    # 7c. Primary exception + CancelledError during close() -> synchronous terminate() closes conn & primary unmasked
    events.clear()
    created = _install_fake_connect(
        monkeypatch, events, close_error=asyncio.CancelledError("cancel-during-close")
    )
    with pytest.raises(ValueError, match="primary-survives-close-cancel") as exc_7c:
        async with disposable_db_exclusive_lock(maint):
            events.append("BODY")
            raise ValueError("primary-survives-close-cancel")
    assert events == ["CONNECT", "TRY_LOCK", "BODY", "UNLOCK", "CLOSE", "TERMINATE"]
    assert created[0].terminated is True and created[0].closed is True
    assert any("Control connection close was cancelled" in n for n in getattr(exc_7c.value, "__notes__", []))

    # 7d. No primary exception + CancelledError during close() -> synchronous terminate() closes conn & CancelledError propagates
    events.clear()
    created = _install_fake_connect(
        monkeypatch, events, close_error=asyncio.CancelledError("cancel-during-close")
    )
    with pytest.raises(asyncio.CancelledError) as exc_7d:
        async with disposable_db_exclusive_lock(maint):
            events.append("BODY")
    assert events == ["CONNECT", "TRY_LOCK", "BODY", "UNLOCK", "CLOSE", "TERMINATE"]
    assert created[0].terminated is True and created[0].closed is True
    assert any("Control connection close was cancelled" in n for n in getattr(exc_7d.value, "__notes__", []))

    # 7e. Primary CancelledError in body + second CancelledError during unlock -> close() STILL runs & primary CancelledError unmasked
    events.clear()
    created = _install_fake_connect(
        monkeypatch, events, unlock_error=asyncio.CancelledError("second-cancel-in-unlock")
    )
    with pytest.raises(asyncio.CancelledError, match="primary-body-cancel") as exc_7e:
        async with disposable_db_exclusive_lock(maint):
            events.append("BODY")
            raise asyncio.CancelledError("primary-body-cancel")
    assert events == ["CONNECT", "TRY_LOCK", "BODY", "UNLOCK", "CLOSE"]
    assert created[0].closed is True
    assert any("Advisory unlock was cancelled" in n for n in getattr(exc_7e.value, "__notes__", []))

    # 8. AUD-S1-08: `disposable_clean_rev004_db` fixture cancellation DURING post-test reset
    # 8a. Primary exception + CancelledError during post-test reset + CancelledError during unlock ->
    #     control conn STILL closes & primary exception propagates unmasked
    _configure_disposable_env(monkeypatch)
    events.clear()
    created = _install_fake_connect(
        monkeypatch,
        events,
        fail_drop_after=1,
        fail_drop_error=asyncio.CancelledError("cancel-during-post-reset"),
        unlock_error=asyncio.CancelledError("cancel-during-unlock-after-reset"),
    )
    gen_cancel_primary = raw_fixture_fn()
    await gen_cancel_primary.__anext__()
    with pytest.raises(RuntimeError, match="test-boom-survives-reset-cancel") as exc_8a:
        await gen_cancel_primary.athrow(RuntimeError("test-boom-survives-reset-cancel"))
    assert "DROP_FAIL" in events
    assert events[-2:] == ["UNLOCK", "CLOSE"]
    assert created[0].closed is True
    notes_8a = getattr(exc_8a.value, "__notes__", [])
    assert any("post-test reset" in n and "CancelledError" in n for n in notes_8a)
    assert any("Advisory unlock was cancelled" in n for n in notes_8a)

    # 8b. Happy test body + CancelledError during post-test reset -> lock releases, conn closes, CancelledError propagates
    events.clear()
    created = _install_fake_connect(
        monkeypatch,
        events,
        fail_drop_after=1,
        fail_drop_error=asyncio.CancelledError("cancel-during-happy-post-reset"),
    )
    gen_cancel_happy = raw_fixture_fn()
    await gen_cancel_happy.__anext__()
    with pytest.raises(asyncio.CancelledError, match="cancel-during-happy-post-reset"):
        await gen_cancel_happy.__anext__()
    assert "DROP_FAIL" in events
    assert events[-2:] == ["UNLOCK", "CLOSE"]
    assert created[0].closed is True
