"""Authenticated branch-scoped WS4 insights for the last 180 local dates."""
import asyncio
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, require_tenant_dashboard_user
from backend.app.ml.contracts import (
    BranchRecord, MenuItemRecord, OrderItemRecord, OrderRecord, PartnerRecord, TenantAnalyticsDataset,
)
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.permission_service import PermissionDeniedError, default_permission_service
from backend.app.ml.item_insights import summarize_items

router = APIRouter()
ADEN = timezone(timedelta(hours=3))
_capacity = asyncio.Semaphore(1)


@router.get("/items")
async def item_insights(
    branch_id: UUID,
    include_training: bool = False,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if principal.role not in {"RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"}:
        raise HTTPException(403, "Restaurant dashboard role required")
    try:
        await default_permission_service.assert_has_permission(
            db, tenant_id=principal.tenant_id, user_id=principal.user_id, role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids, permission_key="orders.read",
            branch_id=branch_id,
        )
    except PermissionDeniedError as exc:
        raise HTTPException(403, "Branch access denied") from exc
    end = datetime.now(ADEN).date()
    start = end - timedelta(days=179)
    args = {"tenant": principal.tenant_id, "branch": branch_id}
    branch = (await db.execute(text("""
        SELECT name, code, city FROM branches
        WHERE tenant_id=:tenant AND id=:branch AND is_active
    """), args)).mappings().one_or_none()
    if not branch:
        raise HTTPException(403, "Branch access denied")
    if _capacity.locked():
        raise HTTPException(503, "Analytics busy", headers={"Retry-After": "5"})
    async with _capacity:
        rows = (await db.execute(text("""
            SELECT o.id, o.placed_at, o.source_id, o.integration_id, o.status,
                   i.id AS line_id, i.line_no, i.quantity, i.unit_price, i.line_total,
                   m.id AS menu_id, m.internal_sku, m.canonical_name_ar, m.category
            FROM orders o
            JOIN order_operations_states s ON s.order_id=o.id AND s.tenant_id=o.tenant_id
            JOIN order_items i ON i.order_id=o.id AND i.tenant_id=o.tenant_id
            JOIN menu_items m ON m.id=i.menu_item_id AND m.tenant_id=i.tenant_id
            WHERE o.tenant_id=:tenant AND o.branch_id=:branch AND o.currency='YER'
              AND o.placed_at >= :start AND o.placed_at <= :now
              AND s.operational_status='HANDED_TO_COURIER' AND o.status <> 'CANCELLED'
              AND m.is_active
            ORDER BY o.placed_at, o.id, i.line_no LIMIT 12001
        """), {**args, "start": datetime.combine(start, datetime.min.time(), ADEN),
               "now": datetime.now(ADEN)})).mappings().all()
        if len(rows) > 12000 or len({r["menu_id"] for r in rows}) > 150:
            raise HTTPException(422, "Branch exceeds interactive analysis capacity")
        archive = ()
        if include_training:
            from backend.app.services import training_history as training
            if await training.scope(db, principal, branch_id):
                archive = training.samples(principal.tenant_id).values()
        return await asyncio.to_thread(_analyze, rows, str(principal.tenant_id), str(branch_id),
                                       branch, start, end, archive)


def _analyze(rows, tenant, bid, branch, start, end, archive=()):
    menu, partners, grouped = {}, {}, defaultdict(list)
    for r in rows:
        mid, source = str(r["menu_id"]), str(r["source_id"])
        menu[mid] = MenuItemRecord(mid, tenant, r["internal_sku"], r["canonical_name_ar"], None, r["category"], True)
        partners[source] = PartnerRecord(source, source, source)
        grouped[str(r["id"])].append(r)
    orders = []
    for oid, lines in grouped.items():
        first = lines[0]
        items = tuple(OrderItemRecord(
            str(r["line_id"]), tenant, oid, r["line_no"], None, r["canonical_name_ar"],
            round(r["unit_price"]), r["quantity"], round(r["line_total"]), str(r["menu_id"]),
        ) for r in lines)
        total = sum(i.line_total_yer for i in items)
        placed = first["placed_at"]
        orders.append(OrderRecord(
            oid, tenant, bid, str(first["source_id"]), str(first["integration_id"]), oid,
            placed.astimezone(timezone.utc), placed.astimezone(ADEN).date(), first["status"],
            "YER", total, total, 0, 0, 0, False, items, "HANDED_TO_COURIER", True,
        ))
    # Keep a single series per SKU even when the connected catalog uses different UUIDs.
    by_sku = {m.internal_sku: mid for mid, m in menu.items()}
    for row in archive:
        local = row.placed_at.astimezone(ADEN).date()
        if not start <= local <= end:
            continue
        oid, source = str(row.id), row.source_code
        partners.setdefault(source, PartnerRecord(source, source, source))
        lines = []
        for n, (m, qty) in enumerate(row.lines, 1):
            mid = by_sku.setdefault(m["sku"], m["id"])
            if mid not in menu:
                menu[mid] = MenuItemRecord(mid, tenant, m["sku"], m["name"], None, m["category"], True)
            lines.append(OrderItemRecord(
                f"{oid}-{n}", tenant, oid, n, m["sku"], m["name"], m["price_yer"],
                qty, qty * m["price_yer"], mid))
        orders.append(OrderRecord(
            oid, tenant, bid, source, source, row.external_order_id, row.placed_at, local, "DELIVERED",
            "YER", row.total_amount, row.total_amount-550, 0, 550, 0, False, tuple(lines),
            "HANDED_TO_COURIER", True))
    dataset = TenantAnalyticsDataset(
        tenant, branch["name"], tenant, (bid,), start, end,
        {bid: BranchRecord(bid, tenant, branch["name"], branch["code"], branch["city"], True)},
        partners, menu, tuple(orders),
    )
    return {"through": end.isoformat(), "orders": len(orders),
            "items": summarize_items(dataset) if orders else []}
