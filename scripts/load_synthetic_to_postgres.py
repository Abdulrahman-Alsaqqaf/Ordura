"""
ORDURA `REV_006` Synthetic Dataset PostgreSQL Loader (Strictly via `ordura_app` + `T45` Gateway).

Loads the deterministic 180-day Yemeni synthetic CSV dataset (`scratch/synthetic_rev006_180d`)
into the local bare-metal development database `ordura_dev @ 127.0.0.1:5432` while strictly
respecting every least-privilege PostgreSQL security invariant:
- Guarded fail-closed by `scripts/dev_db_guard.py` (`ENVIRONMENT=development`, `127.0.0.1:5432`,
  `ordura_dev` ONLY — NEVER touches port `15432` or `ordura_test`).
- Fail-closed non-empty check: refuses to overwrite or mutate existing tenants/orders (NEVER
  truncates or deletes application data).
- Stage 1 (`APP_DATABASE_URL` / `ordura_app`):
  * Platform-admin context: `tenants`, `delivery_partners`, `source_status_mapping_versions` (v1),
    `source_status_mapping_entries` (all 7 states per partner), and `source_configs`
    (`mock_partner_a`: `VERSION`, `declared_timezone=NULL`; `mock_partner_b`: `UPDATED_AT`,
    `declared_timezone='Asia/Aden'`) BEFORE any `raw_events` (`UD-P2-05`).
  * Single-tenant RLS context: `branches`, `integrations`, `branch_partner_mappings`,
    `menu_items` (strictly using `Migration 005` column-level `GRANT INSERT` without `id`), and
    `partner_menu_item_mappings` (mapping CSV `menu_item_id -> DB gen_random_uuid()` via
    `(tenant_id, internal_sku)`).
- Stage 2 (`WORKER_APPLY_DATABASE_URL` / `ordura_worker_apply`):
  * Loads all orders, order items, and status history events strictly via `T45` `SECURITY DEFINER`
    gateways (`public.fn_t2_insert_new_order` + `public.fn_t2_record_status_event`) in tenant-scoped
    transactions (`SET LOCAL ordura.current_tenant_id = '<tenant_uuid>'`).
- Stage 3 (`APP_DATABASE_URL` / `ordura_app`, `SET LOCAL TRANSACTION READ ONLY`):
  * Post-load verification of exact row counts across all 10 tables + config/mapping tables,
    zero fractional YER amounts, exact `content_hash v1` parity, and live cross-tenant RLS isolation.

Zero hardcoded secrets; never prints passwords or raw DSNs.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
import csv
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Mapping, Sequence
import uuid

import asyncpg
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.ml.synthetic.domain_generator import (  # noqa: E402
    PARTNER_A_RAW_STATUS_BY_CANONICAL,
    PARTNER_B_RAW_STATUS_BY_CANONICAL,
)
from scripts.dev_db_guard import (  # noqa: E402
    DEV_REQUIRED_DATABASE,
    DEV_REQUIRED_ENVIRONMENT,
    DEV_REQUIRED_PORT,
    assert_development_environment,
    assert_safe_dev_db_url,
    assert_safe_live_dev_db,
    redact_dsn_text,
)

DEFAULT_DATA_DIR = Path("scratch/synthetic_rev006_180d")
DEFAULT_BATCH_SIZE = 200

REQUIRED_CSV_FILES: tuple[str, ...] = (
    "tenants.csv",
    "branches.csv",
    "delivery_partners.csv",
    "integrations.csv",
    "branch_partner_mappings.csv",
    "menu_items.csv",
    "partner_menu_item_mappings.csv",
    "orders.csv",
    "order_items.csv",
    "order_status_history.csv",
)


def _to_asyncpg_dsn(url: str) -> str:
    if url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + url[len("postgresql+asyncpg://") :]
    return url


def _parse_utc_ts(raw: str) -> datetime:
    cleaned = raw.strip()
    if cleaned.endswith(("Z", "z")):
        cleaned = cleaned[:-1] + "+00:00"
    return datetime.fromisoformat(cleaned).astimezone(timezone.utc)


def _parse_opt_utc_ts(raw: str) -> datetime | None:
    cleaned = raw.strip()
    return _parse_utc_ts(cleaned) if cleaned else None


def _parse_bool(raw: str) -> bool:
    val = raw.strip().lower()
    if val == "true":
        return True
    if val == "false":
        return False
    raise ValueError(f"Invalid boolean CSV value: {raw!r}")


def _parse_whole_yer_decimal(raw: str, *, allow_empty: bool = False) -> Decimal | None:
    cleaned = raw.strip()
    if not cleaned:
        if allow_empty:
            return None
        raise ValueError("Empty non-nullable monetary value in CSV.")
    dec = Decimal(cleaned)
    if dec < 0 or dec != int(dec):
        raise ValueError(f"Monetary value must be non-negative whole YER integer, got {raw!r}.")
    return dec.quantize(Decimal("0.001"))


def _read_csv_rows(data_dir: Path, filename: str) -> list[dict[str, str]]:
    path = data_dir / filename
    if not path.is_file():
        raise FileNotFoundError(f"Missing required synthetic CSV file: {path}")
    with path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _resolve_loader_dsns(
    *,
    env_file: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[str, str]:
    """
    Loads `.env` (non-overriding) and validates `ENVIRONMENT=development`, `APP_DATABASE_URL`
    (`ordura_app`), and `WORKER_APPLY_DATABASE_URL` (`ordura_worker_apply`) strictly against
    `ordura_dev @ 127.0.0.1:5432` via `scripts/dev_db_guard.py`.
    """
    if env is None:
        dotenv_path = env_file if env_file is not None else (REPO_ROOT / ".env")
        if dotenv_path.is_file():
            load_dotenv(dotenv_path=dotenv_path, override=False)
        source: Mapping[str, str] = os.environ
    else:
        source = env

    assert_development_environment(env=source)

    app_url = assert_safe_dev_db_url(
        source.get("APP_DATABASE_URL"),
        allowed_users={"ordura_app"},
        allow_maintenance_db=False,
        env=source,
    )
    worker_apply_url = assert_safe_dev_db_url(
        source.get("WORKER_APPLY_DATABASE_URL"),
        allowed_users={"ordura_worker_apply"},
        allow_maintenance_db=False,
        env=source,
    )
    return _to_asyncpg_dsn(app_url), _to_asyncpg_dsn(worker_apply_url)


async def _load_synthetic_to_postgres_async(
    data_dir: Path,
    *,
    dry_run: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
    env_file: Path | None = None,
) -> dict[str, Any]:
    if batch_size < 1 or batch_size > 2000:
        raise ValueError(f"batch_size must be in 1..2000, got {batch_size}.")
    if not data_dir.is_dir():
        raise FileNotFoundError(f"Synthetic CSV directory not found: {data_dir}")

    app_dsn, worker_apply_dsn = _resolve_loader_dsns(env_file=env_file)

    # Read all 10 CSV files upfront to validate completeness before opening DB connections
    tables: dict[str, list[dict[str, str]]] = {
        fn: _read_csv_rows(data_dir, fn) for fn in REQUIRED_CSV_FILES
    }
    csv_counts = {fn[:-4]: len(rows) for fn, rows in tables.items()}

    if dry_run:
        return {
            "status": "DRY_RUN_VALID",
            "target_environment": DEV_REQUIRED_ENVIRONMENT,
            "target_host": "127.0.0.1",
            "target_port": DEV_REQUIRED_PORT,
            "target_database": DEV_REQUIRED_DATABASE,
            "roles_validated": ["ordura_app", "ordura_worker_apply"],
            "batch_size": batch_size,
            "csv_row_counts": csv_counts,
            "planned_source_configs": {
                "mock_partner_a": {"freshness_mode": "VERSION", "declared_timezone": None},
                "mock_partner_b": {"freshness_mode": "UPDATED_AT", "declared_timezone": "Asia/Aden"},
            },
            "t45_gateways": [
                "public.fn_t2_insert_new_order",
                "public.fn_t2_record_status_event",
            ],
        }

    t_start = time.monotonic()

    # =========================================================================
    # Preflight Non-Empty Guard + Stage 1 (`ordura_app`)
    # =========================================================================
    csv_to_db_menu_item_id: dict[str, uuid.UUID] = {}
    csv_to_db_partner_id: dict[str, uuid.UUID] = {}

    app_conn = await asyncpg.connect(app_dsn)
    try:
        await assert_safe_live_dev_db(app_conn, allowed_users={"ordura_app"})

        # Fail-closed check: refuse if target tenants or orders already exist in ordura_dev
        async with app_conn.transaction(readonly=True):
            await app_conn.execute("SELECT set_config('ordura.is_platform_admin', 'true', true)")
            existing_tenants = await app_conn.fetchval("SELECT COUNT(*) FROM public.tenants")
            existing_orders = await app_conn.fetchval("SELECT COUNT(*) FROM public.orders")
            if int(existing_tenants) > 0 or int(existing_orders) > 0:
                raise RuntimeError(
                    "FAIL-CLOSED LOADER GUARD: Target ordura_dev is NOT empty "
                    f"(existing tenants={existing_tenants}, orders={existing_orders}). "
                    "Refusing to overwrite or duplicate existing data."
                )

        # Stage 1 Atomic Transaction: Platform dimensions + Tenant dimensions + Catalog
        async with app_conn.transaction():
            await app_conn.execute("SELECT set_config('ordura.is_platform_admin', 'true', true)")

            # 1.1 Tenants (exact CSV UUIDs preserved)
            for tr in tables["tenants.csv"]:
                await app_conn.execute(
                    """
                    INSERT INTO public.tenants (id, name, slug, commercial_registration, is_active)
                    VALUES ($1::uuid, $2, $3, $4, $5)
                    """,
                    uuid.UUID(tr["id"]),
                    tr["name"],
                    tr["slug"],
                    tr["commercial_registration"].strip() or None,
                    _parse_bool(tr["is_active"]),
                )

            # 1.2 Delivery Partners + Mapping Versions v1 + Mapping Entries + SourceConfigs (`UD-P2-05`)
            partner_configs = {
                "mock_partner_a": {
                    "freshness_mode": "VERSION",
                    "require_freshness_token": True,
                    "latest_snapshot_guaranteed": True,
                    "declared_timezone": None,
                    "status_map": PARTNER_A_RAW_STATUS_BY_CANONICAL,
                },
                "mock_partner_b": {
                    "freshness_mode": "UPDATED_AT",
                    "require_freshness_token": False,
                    "latest_snapshot_guaranteed": True,
                    "declared_timezone": "Asia/Aden",
                    "status_map": PARTNER_B_RAW_STATUS_BY_CANONICAL,
                },
            }

            for pr in tables["delivery_partners.csv"]:
                p_uuid = uuid.UUID(pr["id"])
                p_code = pr["code"]
                if p_code not in partner_configs:
                    raise ValueError(f"Unexpected delivery partner code in CSV: {p_code!r}")
                await app_conn.execute(
                    """
                    INSERT INTO public.delivery_partners (id, name, code, adapter_name, is_active)
                    VALUES ($1::uuid, $2, $3, $4, $5)
                    """,
                    p_uuid,
                    pr["name"],
                    p_code,
                    pr["adapter_name"],
                    _parse_bool(pr["is_active"]),
                )
                csv_to_db_partner_id[pr["id"]] = p_uuid

                cfg = partner_configs[p_code]
                await app_conn.execute(
                    """
                    INSERT INTO public.source_status_mapping_versions (
                        source_id, mapping_version, published_by_user_id, notes
                    ) VALUES ($1::uuid, 1, NULL, $2)
                    """,
                    p_uuid,
                    f"Synthetic REV_006 Yemeni dataset v1 ({p_code})",
                )
                for canonical_status, raw_status in cfg["status_map"].items():
                    await app_conn.execute(
                        """
                        INSERT INTO public.source_status_mapping_entries (
                            source_id, mapping_version, source_status_raw, canonical_status
                        ) VALUES ($1::uuid, 1, $2, $3)
                        """,
                        p_uuid,
                        raw_status,
                        canonical_status,
                    )
                await app_conn.execute(
                    """
                    INSERT INTO public.source_configs (
                        source_id,
                        active_mapping_version,
                        freshness_mode,
                        require_freshness_token,
                        latest_snapshot_guaranteed,
                        declared_timezone
                    ) VALUES ($1::uuid, 1, $2, $3, $4, $5)
                    """,
                    p_uuid,
                    cfg["freshness_mode"],
                    cfg["require_freshness_token"],
                    cfg["latest_snapshot_guaranteed"],
                    cfg["declared_timezone"],
                )

            # Drop platform-admin privilege before strict single-tenant RLS inserts
            await app_conn.execute("SELECT set_config('ordura.is_platform_admin', 'false', true)")

            branches_by_tenant: dict[str, list[dict[str, str]]] = defaultdict(list)
            for r in tables["branches.csv"]:
                branches_by_tenant[r["tenant_id"]].append(r)

            integrations_by_tenant: dict[str, list[dict[str, str]]] = defaultdict(list)
            for r in tables["integrations.csv"]:
                integrations_by_tenant[r["tenant_id"]].append(r)

            bpm_by_tenant: dict[str, list[dict[str, str]]] = defaultdict(list)
            for r in tables["branch_partner_mappings.csv"]:
                bpm_by_tenant[r["tenant_id"]].append(r)

            menu_by_tenant: dict[str, list[dict[str, str]]] = defaultdict(list)
            for r in tables["menu_items.csv"]:
                menu_by_tenant[r["tenant_id"]].append(r)

            pmim_by_tenant: dict[str, list[dict[str, str]]] = defaultdict(list)
            for r in tables["partner_menu_item_mappings.csv"]:
                pmim_by_tenant[r["tenant_id"]].append(r)

            for tr in tables["tenants.csv"]:
                tid_str = tr["id"]
                tid = uuid.UUID(tid_str)
                await app_conn.execute(
                    "SELECT set_config('ordura.current_tenant_id', $1, true)", tid_str
                )

                # 1.3 Branches (exact CSV UUIDs preserved)
                for br in branches_by_tenant[tid_str]:
                    await app_conn.execute(
                        """
                        INSERT INTO public.branches (
                            id, tenant_id, name, code, city, district,
                            latitude, longitude, phone, is_active
                        ) VALUES ($1::uuid, $2::uuid, $3, $4, $5, $6, $7, $8, $9, $10)
                        """,
                        uuid.UUID(br["id"]),
                        tid,
                        br["name"],
                        br["code"],
                        br["city"],
                        br["district"].strip() or None,
                        Decimal(br["latitude"]) if br["latitude"].strip() else None,
                        Decimal(br["longitude"]) if br["longitude"].strip() else None,
                        br["phone"].strip() or None,
                        _parse_bool(br["is_active"]),
                    )

                # 1.4 Integrations (exact CSV UUIDs preserved)
                for ir in integrations_by_tenant[tid_str]:
                    await app_conn.execute(
                        """
                        INSERT INTO public.integrations (
                            id, tenant_id, source_id, is_active, clock_skew_suspected
                        ) VALUES ($1::uuid, $2::uuid, $3::uuid, $4, $5)
                        """,
                        uuid.UUID(ir["id"]),
                        tid,
                        csv_to_db_partner_id[ir["source_id"]],
                        _parse_bool(ir["is_active"]),
                        _parse_bool(ir["clock_skew_suspected"]),
                    )

                # 1.5 Branch Partner Mappings (exact CSV UUIDs preserved)
                for bpm in bpm_by_tenant[tid_str]:
                    await app_conn.execute(
                        """
                        INSERT INTO public.branch_partner_mappings (
                            id, tenant_id, branch_id, integration_id, external_store_id, is_active
                        ) VALUES ($1::uuid, $2::uuid, $3::uuid, $4::uuid, $5, $6)
                        """,
                        uuid.UUID(bpm["id"]),
                        tid,
                        uuid.UUID(bpm["branch_id"]),
                        uuid.UUID(bpm["integration_id"]),
                        bpm["external_store_id"],
                        _parse_bool(bpm["is_active"]),
                    )

                # 1.6 Menu Items (STRICT Migration 005 column-level GRANT INSERT — DB generates `id`)
                for mr in menu_by_tenant[tid_str]:
                    db_mid = await app_conn.fetchval(
                        """
                        INSERT INTO public.menu_items (
                            tenant_id, internal_sku, canonical_name_ar,
                            canonical_name_en, category, is_active
                        ) VALUES ($1::uuid, $2, $3, $4, $5, $6)
                        RETURNING id
                        """,
                        tid,
                        mr["internal_sku"],
                        mr["canonical_name_ar"],
                        mr["canonical_name_en"].strip() or None,
                        mr["category"].strip() or None,
                        _parse_bool(mr["is_active"]),
                    )
                    csv_to_db_menu_item_id[mr["id"]] = uuid.UUID(str(db_mid))

                # 1.7 Partner Menu Item Mappings (STRICT Migration 005 column-level GRANT INSERT)
                for pm in pmim_by_tenant[tid_str]:
                    await app_conn.execute(
                        """
                        INSERT INTO public.partner_menu_item_mappings (
                            tenant_id, integration_id, external_store_id,
                            external_item_id, normalized_name_key,
                            menu_item_id, match_method, is_active
                        ) VALUES ($1::uuid, $2::uuid, $3, $4, $5, $6::uuid, $7, $8)
                        """,
                        tid,
                        uuid.UUID(pm["integration_id"]),
                        pm["external_store_id"],
                        pm["external_item_id"].strip() or None,
                        pm["normalized_name_key"].strip() or None,
                        csv_to_db_menu_item_id[pm["menu_item_id"]],
                        pm["match_method"],
                        _parse_bool(pm["is_active"]),
                    )
    finally:
        await app_conn.close()

    # =========================================================================
    # Stage 2 (`ordura_worker_apply` — STRICTLY via `T45` SECURITY DEFINER Gateways)
    # =========================================================================
    items_by_order_csv_id: dict[str, list[dict[str, str]]] = defaultdict(list)
    for ir in tables["order_items.csv"]:
        items_by_order_csv_id[ir["order_id"]].append(ir)

    osh_by_order_csv_id: dict[str, list[dict[str, str]]] = defaultdict(list)
    for sr in tables["order_status_history.csv"]:
        osh_by_order_csv_id[sr["order_id"]].append(sr)

    orders_by_tenant: dict[str, list[dict[str, str]]] = defaultdict(list)
    for o in tables["orders.csv"]:
        orders_by_tenant[o["tenant_id"]].append(o)

    insert_order_sql = """
        SELECT inserted, order_id
        FROM public.fn_t2_insert_new_order(
            $1::uuid, $2::uuid, $3::uuid, $4::uuid, $5::text,
            $6::timestamptz, $7::text, $8::text, $9::timestamptz, $10::timestamptz,
            $11::text, $12::numeric, $13::char(64), $14::boolean, $15::jsonb,
            $16::text, $17::text, $18::text, $19::integer, $20::uuid, $21::uuid,
            $22::bigint, $23::timestamptz, $24::numeric, $25::numeric, $26::numeric,
            $27::numeric, $28::timestamptz, $29::text, $30::jsonb
        )
    """
    record_status_sql = """
        SELECT public.fn_t2_record_status_event(
            $1::uuid, $2::uuid, $3::text, $4::text, $5::text,
            $6::integer, $7::text, $8::text, $9::text, $10::timestamptz,
            $11::timestamptz, $12::boolean, $13::text, $14::text,
            $15::uuid, $16::uuid, $17::boolean, $18::timestamptz, $19::text
        )
    """

    orders_inserted = 0
    status_events_recorded = 0

    worker_conn = await asyncpg.connect(worker_apply_dsn)
    try:
        await assert_safe_live_dev_db(worker_conn, allowed_users={"ordura_worker_apply"})
        insert_stmt = await worker_conn.prepare(insert_order_sql)
        status_stmt = await worker_conn.prepare(record_status_sql)

        for tid_str, tenant_orders in orders_by_tenant.items():
            tid = uuid.UUID(tid_str)
            for batch_start in range(0, len(tenant_orders), batch_size):
                batch = tenant_orders[batch_start : batch_start + batch_size]
                async with worker_conn.transaction():
                    await worker_conn.execute(
                        "SELECT set_config('ordura.current_tenant_id', $1, true)", tid_str
                    )
                    for o in batch:
                        csv_oid = o["id"]
                        o_items = sorted(
                            items_by_order_csv_id[csv_oid], key=lambda x: int(x["line_no"])
                        )
                        o_osh = osh_by_order_csv_id[csv_oid]
                        if not o_items or not o_osh:
                            raise RuntimeError(f"Order {csv_oid} missing items or status history.")

                        initial_osh = o_osh[0]
                        if initial_osh["status"] != "NEW" or initial_osh["previous_status"] != "":
                            raise RuntimeError(
                                f"Order {csv_oid} initial status history row must be NEW."
                            )

                        items_payload: list[dict[str, Any]] = []
                        for item in o_items:
                            raw_opts = item["options"].strip()
                            parsed_opts = json.loads(raw_opts) if raw_opts else None
                            csv_mid = item["menu_item_id"].strip()
                            db_mid_str = (
                                str(csv_to_db_menu_item_id[csv_mid]) if csv_mid else None
                            )
                            u_dec = _parse_whole_yer_decimal(item["unit_price"])
                            l_dec = _parse_whole_yer_decimal(item["line_total"])
                            items_payload.append(
                                {
                                    "line_no": int(item["line_no"]),
                                    "external_item_id": item["external_item_id"].strip() or None,
                                    "item_name": item["item_name"],
                                    "item_description": item["item_description"] or None,
                                    "unit_price": f"{u_dec:.3f}",
                                    "quantity": int(item["quantity"]),
                                    "line_total": f"{l_dec:.3f}",
                                    "options": parsed_opts,
                                    "menu_item_id": db_mid_str,
                                }
                            )

                        items_json = json.dumps(
                            items_payload, separators=(",", ":"), ensure_ascii=False
                        )
                        src_extras_json = o["source_extras"].strip() or None

                        res_row = await insert_stmt.fetchrow(
                            tid,
                            uuid.UUID(o["branch_id"]),
                            csv_to_db_partner_id[o["source_id"]],
                            uuid.UUID(o["integration_id"]),
                            o["external_order_id"],
                            _parse_utc_ts(o["placed_at"]),
                            initial_osh["status"],
                            initial_osh["source_status_raw"].strip() or None,
                            _parse_utc_ts(initial_osh["event_time"]),
                            _parse_utc_ts(initial_osh["received_at"]),
                            o["currency"],
                            _parse_whole_yer_decimal(o["total_amount"]),
                            o["content_hash"],
                            False,  # has_quality_warning updated by SKIPPED_STATES step below
                            items_json,
                            initial_osh["dedup_key"],
                            initial_osh["dedup_key_type"],
                            initial_osh["external_event_id"].strip() or None,
                            int(initial_osh["mapping_version"]),
                            None,  # raw_event_id
                            None,  # job_id
                            int(o["source_version"]) if o["source_version"].strip() else None,
                            _parse_opt_utc_ts(o["source_updated_at"]),
                            _parse_whole_yer_decimal(o["subtotal_amount"], allow_empty=True),
                            _parse_whole_yer_decimal(o["discount_total"], allow_empty=True),
                            _parse_whole_yer_decimal(o["delivery_fee"], allow_empty=True),
                            _parse_whole_yer_decimal(o["tax_total"], allow_empty=True),
                            None,  # cancelled_at populated on CANCELLED transition
                            None,  # cancel_reason_raw populated on CANCELLED transition
                            src_extras_json,
                        )
                        if res_row is None or not bool(res_row["inserted"]):
                            raise RuntimeError(
                                f"fn_t2_insert_new_order did not insert order {o['external_order_id']}."
                            )
                        db_order_id = uuid.UUID(str(res_row["order_id"]))
                        orders_inserted += 1
                        status_events_recorded += 1

                        order_cancelled_at = _parse_opt_utc_ts(o["cancelled_at"])
                        order_cancel_reason = o["cancel_reason_raw"].strip() or None

                        for sr in o_osh[1:]:
                            is_applied = _parse_bool(sr["applied"])
                            is_cancel_step = is_applied and sr["status"] == "CANCELLED"
                            ok = await status_stmt.fetchval(
                                tid,
                                db_order_id,
                                sr["status"],
                                sr["previous_status"].strip() or None,
                                sr["source_status_raw"].strip() or None,
                                int(sr["mapping_version"]),
                                sr["external_event_id"].strip() or None,
                                sr["dedup_key"],
                                sr["dedup_key_type"],
                                _parse_utc_ts(sr["event_time"]),
                                _parse_utc_ts(sr["received_at"]),
                                is_applied,
                                sr["transition_kind"].strip() or None,
                                sr["ignored_reason"].strip() or None,
                                None,  # raw_event_id
                                None,  # job_id
                                False,  # status_conflict
                                order_cancelled_at if is_cancel_step else None,
                                order_cancel_reason if is_cancel_step else None,
                            )
                            if not bool(ok):
                                raise RuntimeError(
                                    f"fn_t2_record_status_event returned false on "
                                    f"order {o['external_order_id']} status {sr['status']}."
                                )
                            status_events_recorded += 1
    finally:
        await worker_conn.close()

    # =========================================================================
    # Stage 3 (Read-Only Verification via `ordura_app` + Live RLS Proof)
    # =========================================================================
    db_counts: dict[str, int] = defaultdict(int)
    fractional_yer_violations = 0
    rls_isolation_checks: dict[str, Any] = {}
    db_content_hashes: set[str] = set()
    db_cancelled_orders = 0
    db_quality_warnings = 0
    db_unmapped_items = 0

    verify_conn = await asyncpg.connect(app_dsn)
    try:
        await assert_safe_live_dev_db(verify_conn, allowed_users={"ordura_app"})

        # Global platform tables check
        async with verify_conn.transaction(readonly=True):
            await verify_conn.execute("SELECT set_config('ordura.is_platform_admin', 'true', true)")
            db_counts["tenants"] = int(await verify_conn.fetchval("SELECT COUNT(*) FROM public.tenants"))
            db_counts["delivery_partners"] = int(
                await verify_conn.fetchval("SELECT COUNT(*) FROM public.delivery_partners")
            )
            db_counts["source_configs"] = int(
                await verify_conn.fetchval("SELECT COUNT(*) FROM public.source_configs")
            )
            db_counts["source_status_mapping_versions"] = int(
                await verify_conn.fetchval(
                    "SELECT COUNT(*) FROM public.source_status_mapping_versions"
                )
            )
            db_counts["source_status_mapping_entries"] = int(
                await verify_conn.fetchval(
                    "SELECT COUNT(*) FROM public.source_status_mapping_entries"
                )
            )

        # Tenant-scoped tables & Live Multi-Tenant RLS Proof
        tenant_ids_list = [tr["id"] for tr in tables["tenants.csv"]]
        for tid_str in tenant_ids_list:
            other_tids = [uuid.UUID(x) for x in tenant_ids_list if x != tid_str]
            async with verify_conn.transaction(readonly=True):
                await verify_conn.execute(
                    "SELECT set_config('ordura.is_platform_admin', 'false', true)"
                )
                await verify_conn.execute(
                    "SELECT set_config('ordura.current_tenant_id', $1, true)", tid_str
                )

                for tbl in (
                    "branches",
                    "integrations",
                    "branch_partner_mappings",
                    "menu_items",
                    "partner_menu_item_mappings",
                    "orders",
                    "order_items",
                    "order_status_history",
                ):
                    cnt = int(await verify_conn.fetchval(f"SELECT COUNT(*) FROM public.{tbl}"))
                    db_counts[tbl] += cnt

                # Verify zero cross-tenant rows visible under strict single-tenant RLS
                cross_tenant_visible = int(
                    await verify_conn.fetchval(
                        """
                        SELECT
                            (SELECT COUNT(*) FROM public.tenants WHERE id = ANY($1::uuid[]))
                          + (SELECT COUNT(*) FROM public.branches WHERE tenant_id = ANY($1::uuid[]))
                          + (SELECT COUNT(*) FROM public.menu_items WHERE tenant_id = ANY($1::uuid[]))
                          + (SELECT COUNT(*) FROM public.orders WHERE tenant_id = ANY($1::uuid[]))
                          + (SELECT COUNT(*) FROM public.order_items WHERE tenant_id = ANY($1::uuid[]))
                          + (SELECT COUNT(*) FROM public.order_status_history WHERE tenant_id = ANY($1::uuid[]))
                        """,
                        other_tids,
                    )
                )
                if cross_tenant_visible != 0:
                    raise RuntimeError(
                        f"LIVE RLS FAILURE: {cross_tenant_visible} cross-tenant rows visible under {tid_str}!"
                    )
                rls_isolation_checks[tid_str] = {
                    "cross_tenant_rows_visible": cross_tenant_visible,
                    "rls_isolated": True,
                }

                # Verify zero fractional YER amounts in orders & order_items
                frac_orders = int(
                    await verify_conn.fetchval(
                        """
                        SELECT COUNT(*) FROM public.orders
                        WHERE (total_amount % 1) <> 0
                           OR (subtotal_amount IS NOT NULL AND (subtotal_amount % 1) <> 0)
                           OR (discount_total IS NOT NULL AND (discount_total % 1) <> 0)
                           OR (delivery_fee IS NOT NULL AND (delivery_fee % 1) <> 0)
                           OR (tax_total IS NOT NULL AND (tax_total % 1) <> 0)
                        """
                    )
                )
                frac_items = int(
                    await verify_conn.fetchval(
                        """
                        SELECT COUNT(*) FROM public.order_items
                        WHERE (unit_price % 1) <> 0 OR (line_total % 1) <> 0
                        """
                    )
                )
                fractional_yer_violations += frac_orders + frac_items

                db_cancelled_orders += int(
                    await verify_conn.fetchval(
                        "SELECT COUNT(*) FROM public.orders WHERE status = 'CANCELLED'"
                    )
                )
                db_quality_warnings += int(
                    await verify_conn.fetchval(
                        "SELECT COUNT(*) FROM public.orders WHERE has_quality_warning = true"
                    )
                )
                db_unmapped_items += int(
                    await verify_conn.fetchval(
                        "SELECT COUNT(*) FROM public.order_items WHERE menu_item_id IS NULL"
                    )
                )
                hash_rows = await verify_conn.fetch("SELECT content_hash FROM public.orders")
                for hr in hash_rows:
                    db_content_hashes.add(str(hr["content_hash"]).strip())
    finally:
        await verify_conn.close()

    # Assert 100% CSV-vs-DB count & hash parity
    count_mismatches = {
        tbl: {"csv": csv_counts[tbl], "db": db_counts[tbl]}
        for tbl in csv_counts
        if csv_counts[tbl] != db_counts[tbl]
    }
    if count_mismatches:
        raise RuntimeError(f"Post-load CSV-vs-DB count mismatch: {count_mismatches}")
    if fractional_yer_violations != 0:
        raise RuntimeError(
            f"Found {fractional_yer_violations} fractional YER monetary values in PostgreSQL!"
        )

    csv_content_hashes = {o["content_hash"] for o in tables["orders.csv"]}
    if db_content_hashes != csv_content_hashes:
        raise RuntimeError(
            f"content_hash v1 set mismatch: csv={len(csv_content_hashes)} vs db={len(db_content_hashes)}"
        )

    elapsed_sec = round(time.monotonic() - t_start, 2)
    return {
        "status": "LOADED_AND_VERIFIED",
        "target_database": DEV_REQUIRED_DATABASE,
        "target_port": DEV_REQUIRED_PORT,
        "elapsed_seconds": elapsed_sec,
        "orders_inserted_via_t45": orders_inserted,
        "status_events_recorded_via_t45": status_events_recorded,
        "csv_row_counts": csv_counts,
        "db_row_counts": dict(db_counts),
        "menu_items_uuid_mapped_count": len(csv_to_db_menu_item_id),
        "content_hash_v1_exact_parity": True,
        "fractional_yer_violations": fractional_yer_violations,
        "db_cancelled_orders": db_cancelled_orders,
        "db_quality_warnings": db_quality_warnings,
        "db_unmapped_items": db_unmapped_items,
        "live_rls_isolation": rls_isolation_checks,
    }


def load_csv_dataset_to_postgres(
    data_dir: Path | str = DEFAULT_DATA_DIR,
    *,
    dry_run: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
    env_file: Path | None = None,
) -> dict[str, Any]:
    """Synchronous entrypoint for loading a REV_006 CSV dataset directory into `ordura_dev`."""
    return asyncio.run(
        _load_synthetic_to_postgres_async(
            Path(data_dir),
            dry_run=dry_run,
            batch_size=batch_size,
            env_file=env_file,
        )
    )


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Load deterministic REV_006 synthetic CSV dataset into local ordura_dev @ 127.0.0.1:5432 "
            "strictly via ordura_app + T45 SECURITY DEFINER gateways (ordura_worker_apply)."
        )
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=f"Input REV_006 CSV directory (default: {DEFAULT_DATA_DIR.as_posix()}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate .env, dev_db_guard, and CSV completeness with ZERO database connections.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help=f"Orders per ordura_worker_apply transaction batch (default: {DEFAULT_BATCH_SIZE}).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(list(argv) if argv is not None else None)
    try:
        report = load_csv_dataset_to_postgres(
            args.data_dir,
            dry_run=args.dry_run,
            batch_size=args.batch_size,
        )
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(
            json.dumps(
                {
                    "status": "ERROR",
                    "detail": redact_dsn_text(f"{type(exc).__name__}: {exc}"),
                },
                indent=2,
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
