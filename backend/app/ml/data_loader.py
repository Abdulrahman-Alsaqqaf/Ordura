"""
Analytics Data Loader Protocol & `REV_006` CSV-First Implementation (`WS-4B`).

Design (`ADR-005` & `CSV-First -> PostgreSQL Parity`):
- Defines a minimal, storage-agnostic `AnalyticsDataLoader` `Protocol` so a future
  `PostgresDataLoader` (running read-only `ordura_app` RLS queries against `ordura_dev`)
  can be plugged in with ZERO modifications to forecasting, menu intelligence, or
  promotional recommendation engines.
- `CsvDataLoader` enforces strict multi-tenant scoping (`tenant_id` mandatory, optional
  `branch_ids` filter for `BRANCH_SUPERVISOR` RBAC parity), converts UTC `placed_at`
  timestamps to `Asia/Aden` local calendar dates, preserves whole-integer `YER` amounts,
  separates valid demand (`status != 'CANCELLED'`) from cancellations, and tracks unmapped
  order items (`menu_item_id is None`).

Strict Guardrails:
- Python standard library ONLY (zero `pandas`, `numpy`, `SQLAlchemy`, `FastAPI`, `Pydantic`).
- Zero bare `assert` statements.
"""

from __future__ import annotations

import csv
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Protocol, Sequence, runtime_checkable

from backend.app.ml.contracts import (
    BranchRecord,
    MenuItemRecord,
    OrderItemRecord,
    OrderRecord,
    PartnerRecord,
    TenantAnalyticsDataset,
)
from backend.app.ml.synthetic.generator_config import resolve_aden_timezone


@runtime_checkable
class AnalyticsDataLoader(Protocol):
    """Storage-agnostic read-only analytics loader boundary (CSV today, PostgreSQL tomorrow)."""

    def list_tenant_ids(self) -> tuple[str, ...]:
        """Returns all available tenant UUID strings in deterministic order."""
        ...

    def load_tenant_dataset(
        self,
        tenant_id: str,
        *,
        branch_ids: Sequence[str] | None = None,
        start_local_date: date | None = None,
        end_local_date: date | None = None,
    ) -> TenantAnalyticsDataset:
        """
        Loads strictly single-tenant analytics records filtered optionally by `branch_ids`
        (for `BRANCH_SUPERVISOR` scope) and local `Asia/Aden` date bounds.
        """
        ...


def _parse_utc_iso(raw: str, *, context: str) -> datetime:
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError(f"Missing required UTC timestamp for {context}.")
    if cleaned.endswith(("Z", "z")):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"Timestamp for {context} must be timezone-aware, got {raw!r}.")
    return dt.astimezone(timezone.utc)


def _parse_whole_yer_int(raw: str, *, field_name: str, default_zero: bool = False) -> int:
    cleaned = raw.strip()
    if not cleaned:
        if default_zero:
            return 0
        raise ValueError(f"Missing required monetary value for {field_name}.")
    dec = Decimal(cleaned)
    if dec < 0 or dec != int(dec):
        raise ValueError(
            f"Monetary field '{field_name}' must be a non-negative whole integer YER amount, got {raw!r}."
        )
    return int(dec)


def _parse_bool(raw: str) -> bool:
    lowered = raw.strip().lower()
    if lowered in {"true", "1", "t", "yes"}:
        return True
    if lowered in {"false", "0", "f", "no"}:
        return False
    raise ValueError(f"Invalid boolean CSV cell: {raw!r}")


class CsvDataLoader:
    """
    Pure stdlib `REV_006` CSV implementation of `AnalyticsDataLoader`.

    Reads `tenants.csv`, `branches.csv`, `delivery_partners.csv`, `menu_items.csv`,
    `orders.csv`, and `order_items.csv` directly from `data_dir` without ever reading
    any ground-truth sidecar file (`ground_truth_manifest.json` or `synthetic_anomaly_labels.csv`).
    """

    def __init__(self, data_dir: Path | str) -> None:
        self._data_dir = Path(data_dir)
        if not self._data_dir.is_dir():
            raise FileNotFoundError(f"CSV dataset directory does not exist: {self._data_dir}")
        self._aden_tz = resolve_aden_timezone()

    @property
    def data_dir(self) -> Path:
        return self._data_dir

    def _read_csv_rows(self, filename: str) -> list[dict[str, str]]:
        path = self._data_dir / filename
        if not path.is_file():
            raise FileNotFoundError(f"Required REV_006 CSV file missing: {path}")
        with path.open("r", encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))

    def list_tenant_ids(self) -> tuple[str, ...]:
        rows = self._read_csv_rows("tenants.csv")
        return tuple(sorted(r["id"] for r in rows if _parse_bool(r["is_active"])))

    def load_tenant_dataset(
        self,
        tenant_id: str,
        *,
        branch_ids: Sequence[str] | None = None,
        start_local_date: date | None = None,
        end_local_date: date | None = None,
    ) -> TenantAnalyticsDataset:
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ValueError("tenant_id must be a non-empty UUID string.")

        tenant_rows = [r for r in self._read_csv_rows("tenants.csv") if r["id"] == tenant_id]
        if not tenant_rows:
            raise ValueError(f"Tenant not found in tenants.csv: {tenant_id}")
        tenant_meta = tenant_rows[0]

        allowed_branch_set: set[str] | None = None
        branch_filter_tuple: tuple[str, ...] | None = None
        if branch_ids is not None:
            deduped = tuple(sorted({str(bid).strip() for bid in branch_ids if str(bid).strip()}))
            if not deduped:
                raise ValueError("branch_ids filter was provided but resolved to an empty set.")
            allowed_branch_set = set(deduped)
            branch_filter_tuple = deduped

        # 1. Load tenant-scoped branches (fail-closed if caller requests cross-tenant branch)
        all_tenant_branches: dict[str, BranchRecord] = {}
        for r in self._read_csv_rows("branches.csv"):
            if r["tenant_id"] != tenant_id:
                continue
            b_rec = BranchRecord(
                branch_id=r["id"],
                tenant_id=r["tenant_id"],
                name=r["name"],
                code=r["code"],
                city=r["city"],
                is_active=_parse_bool(r["is_active"]),
            )
            all_tenant_branches[b_rec.branch_id] = b_rec

        if allowed_branch_set is not None:
            unauthorized = sorted(allowed_branch_set - set(all_tenant_branches.keys()))
            if unauthorized:
                raise ValueError(
                    f"Unauthorized or cross-tenant branch_ids {unauthorized} for tenant {tenant_id}."
                )
            branches = {
                bid: rec for bid, rec in all_tenant_branches.items() if bid in allowed_branch_set
            }
        else:
            branches = all_tenant_branches

        # 2. Load global delivery partner registry
        partners: dict[str, PartnerRecord] = {}
        for r in self._read_csv_rows("delivery_partners.csv"):
            p_rec = PartnerRecord(
                source_id=r["id"],
                name=r["name"],
                code=r["code"],
            )
            partners[p_rec.source_id] = p_rec

        # 3. Load strictly tenant-scoped canonical menu catalog
        menu_items: dict[str, MenuItemRecord] = {}
        for r in self._read_csv_rows("menu_items.csv"):
            if r["tenant_id"] != tenant_id:
                continue
            m_rec = MenuItemRecord(
                menu_item_id=r["id"],
                tenant_id=r["tenant_id"],
                internal_sku=r["internal_sku"],
                canonical_name_ar=r["canonical_name_ar"],
                canonical_name_en=r["canonical_name_en"].strip() or None,
                category=r["category"].strip() or None,
                is_active=_parse_bool(r["is_active"]),
            )
            menu_items[m_rec.menu_item_id] = m_rec

        # 4. Pre-scan strictly tenant-scoped order headers filtered by branch & local Asia/Aden date
        raw_orders_by_id: dict[str, tuple[dict[str, str], datetime, date]] = {}
        for r in self._read_csv_rows("orders.csv"):
            if r["tenant_id"] != tenant_id:
                continue
            if r["branch_id"] not in branches:
                continue
            placed_utc = _parse_utc_iso(r["placed_at"], context=f"orders.placed_at ({r['id']})")
            local_day = placed_utc.astimezone(self._aden_tz).date()
            if start_local_date is not None and local_day < start_local_date:
                continue
            if end_local_date is not None and local_day > end_local_date:
                continue
            raw_orders_by_id[r["id"]] = (r, placed_utc, local_day)

        # 5. Load order items belonging strictly to matched tenant orders
        items_by_order: dict[str, list[OrderItemRecord]] = {oid: [] for oid in raw_orders_by_id}
        for r in self._read_csv_rows("order_items.csv"):
            if r["tenant_id"] != tenant_id:
                continue
            oid = r["order_id"]
            if oid not in items_by_order:
                continue
            mid = r["menu_item_id"].strip() or None
            if mid is not None and mid not in menu_items:
                raise ValueError(
                    f"Order item {r['id']} references menu_item_id {mid} not owned by tenant {tenant_id}."
                )
            items_by_order[oid].append(
                OrderItemRecord(
                    item_id=r["id"],
                    tenant_id=r["tenant_id"],
                    order_id=oid,
                    line_no=int(r["line_no"]),
                    external_item_id=r["external_item_id"].strip() or None,
                    item_name=r["item_name"],
                    unit_price_yer=_parse_whole_yer_int(r["unit_price"], field_name="unit_price"),
                    quantity=int(r["quantity"]),
                    line_total_yer=_parse_whole_yer_int(r["line_total"], field_name="line_total"),
                    menu_item_id=mid,
                )
            )

        # 6. Assemble deterministic sorted OrderRecord tuple
        orders_list: list[OrderRecord] = []
        for oid, (r, placed_utc, local_day) in raw_orders_by_id.items():
            sorted_items = tuple(sorted(items_by_order[oid], key=lambda x: x.line_no))
            if not sorted_items:
                raise ValueError(f"Order {oid} has zero line items in order_items.csv.")
            orders_list.append(
                OrderRecord(
                    order_id=oid,
                    tenant_id=r["tenant_id"],
                    branch_id=r["branch_id"],
                    source_id=r["source_id"],
                    integration_id=r["integration_id"],
                    external_order_id=r["external_order_id"],
                    placed_at_utc=placed_utc,
                    local_date=local_day,
                    status=r["status"],
                    currency=r["currency"],
                    total_amount_yer=_parse_whole_yer_int(
                        r["total_amount"], field_name="total_amount"
                    ),
                    subtotal_amount_yer=_parse_whole_yer_int(
                        r["subtotal_amount"], field_name="subtotal_amount", default_zero=True
                    ),
                    discount_total_yer=_parse_whole_yer_int(
                        r["discount_total"], field_name="discount_total", default_zero=True
                    ),
                    delivery_fee_yer=_parse_whole_yer_int(
                        r["delivery_fee"], field_name="delivery_fee", default_zero=True
                    ),
                    tax_total_yer=_parse_whole_yer_int(
                        r["tax_total"], field_name="tax_total", default_zero=True
                    ),
                    has_quality_warning=_parse_bool(r["has_quality_warning"]),
                    items=sorted_items,
                )
            )

        orders_list.sort(key=lambda o: (o.placed_at_utc, o.order_id))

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
            tenant_id=tenant_id,
            tenant_name=tenant_meta["name"],
            tenant_slug=tenant_meta["slug"],
            branch_ids_filter=branch_filter_tuple,
            start_local_date=resolved_start,
            end_local_date=resolved_end,
            branches=branches,
            partners=partners,
            menu_items=menu_items,
            orders=tuple(orders_list),
        )


__all__ = [
    "AnalyticsDataLoader",
    "CsvDataLoader",
]
