"""
Read-Only PostgreSQL Implementation of `AnalyticsDataLoader` (`WS-4B` / `Step 3C`).

Architecture & Security Guardrails:
- Lives intentionally inside `backend/app/services/` (OUTSIDE `backend/app/ml/**`) so
  `backend/app/ml/**` stays 100% pure Python stdlib with ZERO `SQLAlchemy` or `asyncpg`
  imports (`DEC-03` & `WS-4` isolation boundary).
- Implements the exact `AnalyticsDataLoader` `Protocol` defined in `backend/app/ml/data_loader.py`,
  returning identical `TenantAnalyticsDataset` dataclass contracts.
- Connects as ordura_app exclusively to ordura_test at 127.0.0.1:15432.
  Credentials come from ORDURA_ANALYTICS_TEST_DATABASE_URL in the caller's environment.
- Inside EVERY query transaction sets:
  * `SET LOCAL TRANSACTION READ ONLY`
  * `SET LOCAL statement_timeout = '5000ms'`
  * `SET LOCAL ordura.is_platform_admin = 'false'` (except `list_tenant_ids`)
  * `SET LOCAL ordura.current_tenant_id = '<tenant_uuid>'`
- Queries ONLY WS-4 allowlisted tables: `tenants`, `branches`, `delivery_partners`,
  integrations, menu_items, orders, order_operations_states, order_items, order_status_history.
  NEVER queries restricted ingestion queue, auth, source configuration, or security audit tables.
- Zero bare `assert` statements (`python -O` safe) and never prints passwords or raw DSNs.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
import os
from typing import Any, AsyncIterator, Sequence
from urllib.parse import urlsplit
import uuid

import asyncpg

from backend.app.ml.contracts import (
    BranchRecord,
    MenuItemRecord,
    OrderItemRecord,
    OrderRecord,
    PartnerRecord,
    TenantAnalyticsDataset,
)
from backend.app.ml.synthetic.generator_config import resolve_aden_timezone
from tests.db_guard import assert_safe_live_db, assert_safe_test_db_url


ANALYTICS_TEST_DATABASE_URL_ENV = "ORDURA_ANALYTICS_TEST_DATABASE_URL"
ANALYTICS_TEST_PORT = 15432
ANALYTICS_TEST_DATABASE = "ordura_test"
ANALYTICS_TEST_HOST = "127.0.0.1"
ANALYTICS_ROLES = frozenset({"ordura_app"})

WS4_ALLOWED_TABLES: frozenset[str] = frozenset(
    {
        "tenants",
        "branches",
        "delivery_partners",
        "integrations",
        "menu_items",
        "orders",
        "order_operations_states",
        "order_items",
        "order_status_history",
    }
)
DEFAULT_STATEMENT_TIMEOUT_MS: int = 5000


def _to_asyncpg_dsn(url: str) -> str:
    if url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + url[len("postgresql+asyncpg://") :]
    return url


def _decimal_to_whole_yer_int(val: Any, *, field_name: str, default_zero: bool = False) -> int:
    if val is None:
        if default_zero:
            return 0
        raise ValueError(f"Missing required monetary column '{field_name}'.")
    dec = Decimal(str(val))
    if dec < 0 or dec != int(dec):
        raise ValueError(
            f"Monetary column '{field_name}' contains non-whole YER value: {val!r}."
        )
    return int(dec)


def _resolve_readonly_app_dsn(app_database_url: str | None = None) -> str:
    if os.environ.get("ENVIRONMENT") != "testing":
        raise RuntimeError("PostgreSQL analytics requires ENVIRONMENT=testing.")
    raw_url = (
        app_database_url
        if app_database_url is not None
        else os.environ.get(ANALYTICS_TEST_DATABASE_URL_ENV, "")
    ).strip()
    if not raw_url:
        raise RuntimeError(f"Set {ANALYTICS_TEST_DATABASE_URL_ENV} to the isolated analytics DSN.")
    parsed = urlsplit(raw_url)
    if (
        parsed.scheme not in {"postgresql", "postgresql+asyncpg"}
        or parsed.hostname != ANALYTICS_TEST_HOST
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeError("Analytics requires a plain PostgreSQL URL for 127.0.0.1.")
    assert_safe_test_db_url(
        raw_url,
        scope="functional",
        allowed_users=ANALYTICS_ROLES,
        expected_port=ANALYTICS_TEST_PORT,
        allowed_names={ANALYTICS_TEST_DATABASE},
    )
    return _to_asyncpg_dsn(raw_url)


class PostgresAnalyticsDataLoader:
    """
    Read-only PostgreSQL adapter implementing `AnalyticsDataLoader` strictly via `ordura_app`
    with `SET LOCAL TRANSACTION READ ONLY`, `statement_timeout = 5000ms`, and `FORCE RLS`.
    """

    def __init__(
        self,
        *,
        app_database_url: str | None = None,
        statement_timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS,
    ) -> None:
        if (
            isinstance(statement_timeout_ms, bool)
            or not isinstance(statement_timeout_ms, int)
            or statement_timeout_ms < 500
            or statement_timeout_ms > 60000
        ):
            raise ValueError(
                f"statement_timeout_ms must be an integer in 500..60000, got {statement_timeout_ms!r}."
            )
        self._dsn = _resolve_readonly_app_dsn(app_database_url)
        self._statement_timeout_ms = statement_timeout_ms
        self._aden_tz = resolve_aden_timezone()

    @asynccontextmanager
    async def _validated_connection(self) -> AsyncIterator[asyncpg.Connection]:
        conn = await asyncpg.connect(self._dsn)
        try:
            await assert_safe_live_db(
                conn,
                scope="functional",
                allowed_users=ANALYTICS_ROLES,
                allowed_current_users=ANALYTICS_ROLES,
                expected_port=ANALYTICS_TEST_PORT,
                allowed_names={ANALYTICS_TEST_DATABASE},
            )
            identity_is_safe = await conn.fetchval(
                "SELECT inet_server_addr() = '127.0.0.1'::inet AND NOT rolsuper AND NOT rolbypassrls "
                "FROM pg_catalog.pg_roles WHERE rolname = current_user"
            )
            if identity_is_safe is not True:
                raise RuntimeError("PostgreSQL analytics requires a local role constrained by RLS.")
            yield conn
        finally:
            await conn.close()

    async def _list_tenant_ids_async(self) -> tuple[str, ...]:
        async with self._validated_connection() as conn:
            async with conn.transaction(isolation="repeatable_read", readonly=True):
                await conn.execute(
                    "SELECT set_config('statement_timeout', $1, true)",
                    f"{self._statement_timeout_ms}ms",
                )
                await conn.execute("SELECT set_config('ordura.is_platform_admin', 'true', true)")
                rows = await conn.fetch(
                    "SELECT id FROM public.tenants WHERE is_active = true ORDER BY id::text ASC"
                )
                return tuple(str(r["id"]) for r in rows)

    def list_tenant_ids(self) -> tuple[str, ...]:
        """Returns all active tenant UUID strings in deterministic order (READ ONLY)."""
        return asyncio.run(self._list_tenant_ids_async())

    async def _load_tenant_dataset_async(
        self,
        tenant_id: str,
        *,
        branch_ids: Sequence[str] | None = None,
        start_local_date: date | None = None,
        end_local_date: date | None = None,
    ) -> TenantAnalyticsDataset:
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ValueError("tenant_id must be a non-empty UUID string.")
        try:
            tenant_uuid = uuid.UUID(tenant_id.strip())
        except ValueError as exc:
            raise ValueError(f"Invalid tenant_id UUID: {tenant_id!r}") from exc
        tid_str = str(tenant_uuid)

        allowed_branch_set: set[str] | None = None
        branch_filter_tuple: tuple[str, ...] | None = None
        if branch_ids is not None:
            deduped = tuple(sorted({str(uuid.UUID(str(b).strip())) for b in branch_ids if str(b).strip()}))
            if not deduped:
                raise ValueError("branch_ids filter was provided but resolved to an empty set.")
            allowed_branch_set = set(deduped)
            branch_filter_tuple = deduped

        async with self._validated_connection() as conn:
            async with conn.transaction(isolation="repeatable_read", readonly=True):
                await conn.execute(
                    "SELECT set_config('statement_timeout', $1, true)",
                    f"{self._statement_timeout_ms}ms",
                )
                await conn.execute("SELECT set_config('ordura.is_platform_admin', 'false', true)")
                await conn.execute(
                    "SELECT set_config('ordura.current_tenant_id', $1, true)",
                    tid_str,
                )

                # 1. Tenant metadata (RLS enforces id = current_tenant_id)
                tenant_row = await conn.fetchrow(
                    "SELECT id, name, slug FROM public.tenants WHERE id = $1::uuid",
                    tenant_uuid,
                )
                if tenant_row is None:
                    raise ValueError(f"Tenant not found or inaccessible under RLS: {tid_str}")

                # 2. Branches (strictly tenant-scoped under RLS; fail-closed on foreign branch_ids)
                branch_rows = await conn.fetch(
                    """
                    SELECT id, tenant_id, name, code, city, is_active
                    FROM public.branches
                    ORDER BY code ASC, id::text ASC
                    """
                )
                all_tenant_branches: dict[str, BranchRecord] = {
                    str(r["id"]): BranchRecord(
                        branch_id=str(r["id"]),
                        tenant_id=str(r["tenant_id"]),
                        name=str(r["name"]),
                        code=str(r["code"]),
                        city=str(r["city"]),
                        is_active=bool(r["is_active"]),
                    )
                    for r in branch_rows
                }

                if allowed_branch_set is not None:
                    unauthorized = sorted(allowed_branch_set - set(all_tenant_branches.keys()))
                    if unauthorized:
                        raise ValueError(
                            f"Unauthorized or cross-tenant branch_ids {unauthorized} for tenant {tid_str}."
                        )
                    branches = {
                        bid: rec
                        for bid, rec in all_tenant_branches.items()
                        if bid in allowed_branch_set
                    }
                else:
                    branches = all_tenant_branches

                # 3. Delivery partners (filtered strictly via tenant's integrations join)
                partner_rows = await conn.fetch(
                    """
                    SELECT DISTINCT dp.id, dp.name, dp.code
                    FROM public.delivery_partners dp
                    JOIN public.integrations i ON i.source_id = dp.id
                    ORDER BY dp.code ASC
                    """
                )
                partners: dict[str, PartnerRecord] = {
                    str(r["id"]): PartnerRecord(
                        source_id=str(r["id"]),
                        name=str(r["name"]),
                        code=str(r["code"]),
                    )
                    for r in partner_rows
                }

                # 4. Canonical menu items (strictly tenant-scoped under RLS)
                menu_rows = await conn.fetch(
                    """
                    SELECT id, tenant_id, internal_sku, canonical_name_ar,
                           canonical_name_en, category, is_active
                    FROM public.menu_items
                    ORDER BY internal_sku ASC, id::text ASC
                    """
                )
                menu_items: dict[str, MenuItemRecord] = {
                    str(r["id"]): MenuItemRecord(
                        menu_item_id=str(r["id"]),
                        tenant_id=str(r["tenant_id"]),
                        internal_sku=str(r["internal_sku"]),
                        canonical_name_ar=str(r["canonical_name_ar"]),
                        canonical_name_en=(
                            str(r["canonical_name_en"]).strip()
                            if r["canonical_name_en"] is not None and str(r["canonical_name_en"]).strip()
                            else None
                        ),
                        category=(
                            str(r["category"]).strip()
                            if r["category"] is not None and str(r["category"]).strip()
                            else None
                        ),
                        is_active=bool(r["is_active"]),
                    )
                    for r in menu_rows
                }

                # Join the cashier state by the same tenant and order identity.
                branch_uuids = (
                    [uuid.UUID(b) for b in sorted(allowed_branch_set)]
                    if allowed_branch_set is not None
                    else None
                )
                order_rows = await conn.fetch(
                    """
                    SELECT o.id, o.tenant_id, o.branch_id, o.source_id, o.integration_id,
                           o.external_order_id, o.placed_at, o.status, o.currency,
                           o.total_amount, o.subtotal_amount, o.discount_total,
                           o.delivery_fee, o.tax_total, o.has_quality_warning,
                           ops.operational_status
                    FROM public.orders AS o
                    LEFT JOIN public.order_operations_states AS ops
                      ON ops.tenant_id = o.tenant_id AND ops.order_id = o.id
                    WHERE o.tenant_id = $1::uuid
                      AND ($2::uuid[] IS NULL OR o.branch_id = ANY($2::uuid[]))
                    ORDER BY o.placed_at ASC, o.external_order_id ASC, o.id::text ASC
                    """,
                    tenant_uuid,
                    branch_uuids,
                )

                matched_orders: dict[str, tuple[Any, datetime, date]] = {}
                matched_order_uuids: list[uuid.UUID] = []
                for r in order_rows:
                    placed_utc = r["placed_at"].astimezone(timezone.utc)
                    local_day = placed_utc.astimezone(self._aden_tz).date()
                    if start_local_date is not None and local_day < start_local_date:
                        continue
                    if end_local_date is not None and local_day > end_local_date:
                        continue
                    oid_str = str(r["id"])
                    matched_orders[oid_str] = (r, placed_utc, local_day)
                    matched_order_uuids.append(uuid.UUID(oid_str))

                # 6. Order Items (strictly tenant-scoped under RLS for matched orders)
                items_by_order: dict[str, list[OrderItemRecord]] = defaultdict(list)
                if matched_order_uuids:
                    item_rows = await conn.fetch(
                        """
                        SELECT id, tenant_id, order_id, line_no, external_item_id,
                               item_name, unit_price, quantity, line_total, menu_item_id
                        FROM public.order_items
                        WHERE order_id = ANY($1::uuid[])
                        ORDER BY order_id::text ASC, line_no ASC
                        """,
                        matched_order_uuids,
                    )
                    for ir in item_rows:
                        oid_str = str(ir["order_id"])
                        mid = str(ir["menu_item_id"]) if ir["menu_item_id"] is not None else None
                        items_by_order[oid_str].append(
                            OrderItemRecord(
                                item_id=str(ir["id"]),
                                tenant_id=str(ir["tenant_id"]),
                                order_id=oid_str,
                                line_no=int(ir["line_no"]),
                                external_item_id=(
                                    str(ir["external_item_id"]).strip()
                                    if ir["external_item_id"] is not None
                                    and str(ir["external_item_id"]).strip()
                                    else None
                                ),
                                item_name=str(ir["item_name"]),
                                unit_price_yer=_decimal_to_whole_yer_int(
                                    ir["unit_price"], field_name="order_items.unit_price"
                                ),
                                quantity=int(ir["quantity"]),
                                line_total_yer=_decimal_to_whole_yer_int(
                                    ir["line_total"], field_name="order_items.line_total"
                                ),
                                menu_item_id=mid,
                            )
                        )

                orders_list: list[OrderRecord] = []
                for oid_str, (r, placed_utc, local_day) in matched_orders.items():
                    sorted_items = tuple(sorted(items_by_order[oid_str], key=lambda x: x.line_no))
                    if not sorted_items:
                        raise ValueError(f"Order {oid_str} has zero order_items in PostgreSQL.")
                    orders_list.append(
                        OrderRecord(
                            order_id=oid_str,
                            tenant_id=str(r["tenant_id"]),
                            branch_id=str(r["branch_id"]),
                            source_id=str(r["source_id"]),
                            integration_id=str(r["integration_id"]),
                            external_order_id=str(r["external_order_id"]),
                            placed_at_utc=placed_utc,
                            local_date=local_day,
                            status=str(r["status"]),
                            currency=str(r["currency"]).strip(),
                            total_amount_yer=_decimal_to_whole_yer_int(
                                r["total_amount"], field_name="orders.total_amount"
                            ),
                            subtotal_amount_yer=_decimal_to_whole_yer_int(
                                r["subtotal_amount"],
                                field_name="orders.subtotal_amount",
                                default_zero=True,
                            ),
                            discount_total_yer=_decimal_to_whole_yer_int(
                                r["discount_total"],
                                field_name="orders.discount_total",
                                default_zero=True,
                            ),
                            delivery_fee_yer=_decimal_to_whole_yer_int(
                                r["delivery_fee"],
                                field_name="orders.delivery_fee",
                                default_zero=True,
                            ),
                            tax_total_yer=_decimal_to_whole_yer_int(
                                r["tax_total"],
                                field_name="orders.tax_total",
                                default_zero=True,
                            ),
                            has_quality_warning=bool(r["has_quality_warning"]),
                            items=sorted_items,
                            operational_status=r["operational_status"],
                            cashier_lifecycle=True,
                        )
                    )

                orders_list.sort(key=lambda o: (o.placed_at_utc, o.external_order_id, o.order_id))

                if start_local_date is not None and end_local_date is not None:
                    resolved_start, resolved_end = start_local_date, end_local_date
                elif orders_list:
                    resolved_start = start_local_date or min(o.local_date for o in orders_list)
                    resolved_end = end_local_date or max(o.local_date for o in orders_list)
                else:
                    fallback_day = start_local_date or end_local_date or date(2026, 12, 24)
                    resolved_start = fallback_day
                    resolved_end = fallback_day

                return TenantAnalyticsDataset(
                    tenant_id=tid_str,
                    tenant_name=str(tenant_row["name"]),
                    tenant_slug=str(tenant_row["slug"]),
                    branch_ids_filter=branch_filter_tuple,
                    start_local_date=resolved_start,
                    end_local_date=resolved_end,
                    branches=branches,
                    partners=partners,
                    menu_items=menu_items,
                    orders=tuple(orders_list),
                )

    def load_tenant_dataset(
        self,
        tenant_id: str,
        *,
        branch_ids: Sequence[str] | None = None,
        start_local_date: date | None = None,
        end_local_date: date | None = None,
    ) -> TenantAnalyticsDataset:
        """Loads strictly single-tenant analytics records under PostgreSQL FORCE RLS (READ ONLY)."""
        return asyncio.run(
            self._load_tenant_dataset_async(
                tenant_id,
                branch_ids=branch_ids,
                start_local_date=start_local_date,
                end_local_date=end_local_date,
            )
        )

    async def _verify_live_rls_isolation_async(
        self,
        tenant_id: str,
        other_tenant_ids: Sequence[str],
    ) -> dict[str, Any]:
        """
        Read-only live RLS proof: under `ordura.current_tenant_id = tenant_id`, verifies that
        ZERO rows belonging to `other_tenant_ids` are visible across WS-4 allowlisted tables.
        """
        other_uuids = [uuid.UUID(x) for x in other_tenant_ids]
        async with self._validated_connection() as conn:
            async with conn.transaction(isolation="repeatable_read", readonly=True):
                await conn.execute(
                    "SELECT set_config('statement_timeout', $1, true)",
                    f"{self._statement_timeout_ms}ms",
                )
                await conn.execute("SELECT set_config('ordura.is_platform_admin', 'false', true)")
                await conn.execute(
                    "SELECT set_config('ordura.current_tenant_id', $1, true)",
                    str(uuid.UUID(tenant_id)),
                )
                leaked_counts = {
                    "tenants": int(
                        await conn.fetchval(
                            "SELECT COUNT(*) FROM public.tenants WHERE id = ANY($1::uuid[])",
                            other_uuids,
                        )
                    ),
                    "branches": int(
                        await conn.fetchval(
                            "SELECT COUNT(*) FROM public.branches WHERE tenant_id = ANY($1::uuid[])",
                            other_uuids,
                        )
                    ),
                    "integrations": int(
                        await conn.fetchval(
                            "SELECT COUNT(*) FROM public.integrations WHERE tenant_id = ANY($1::uuid[])",
                            other_uuids,
                        )
                    ),
                    "menu_items": int(
                        await conn.fetchval(
                            "SELECT COUNT(*) FROM public.menu_items WHERE tenant_id = ANY($1::uuid[])",
                            other_uuids,
                        )
                    ),
                    "orders": int(
                        await conn.fetchval(
                            "SELECT COUNT(*) FROM public.orders WHERE tenant_id = ANY($1::uuid[])",
                            other_uuids,
                        )
                    ),
                    "order_operations_states": int(
                        await conn.fetchval(
                            "SELECT COUNT(*) FROM public.order_operations_states WHERE tenant_id = ANY($1::uuid[])",
                            other_uuids,
                        )
                    ),
                    "order_items": int(
                        await conn.fetchval(
                            "SELECT COUNT(*) FROM public.order_items WHERE tenant_id = ANY($1::uuid[])",
                            other_uuids,
                        )
                    ),
                    "order_status_history": int(
                        await conn.fetchval(
                            "SELECT COUNT(*) FROM public.order_status_history WHERE tenant_id = ANY($1::uuid[])",
                            other_uuids,
                        )
                    ),
                }
                total_leaked = sum(leaked_counts.values())
                if total_leaked != 0:
                    raise RuntimeError(
                        f"LIVE RLS ISOLATION FAILURE for tenant {tenant_id}: {leaked_counts}"
                    )
                return {
                    "tenant_id": tenant_id,
                    "other_tenants_checked": list(other_tenant_ids),
                    "leaked_counts_by_table": leaked_counts,
                    "total_leaked": total_leaked,
                    "rls_isolated": True,
                }

    def verify_live_rls_isolation(
        self,
        tenant_id: str,
        other_tenant_ids: Sequence[str],
    ) -> dict[str, Any]:
        """Executes live read-only RLS cross-tenant visibility proof for `tenant_id`."""
        return asyncio.run(self._verify_live_rls_isolation_async(tenant_id, other_tenant_ids))


__all__ = [
    "DEFAULT_STATEMENT_TIMEOUT_MS",
    "PostgresAnalyticsDataLoader",
    "WS4_ALLOWED_TABLES",
]
