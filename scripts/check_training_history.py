"""Run with python -m scripts.check_training_history. No DB or external requests."""
import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
import os
import secrets
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch, MagicMock
from uuid import UUID, uuid4

os.environ["ENVIRONMENT"] = "testing"
for key in ("SECRET_KEY", "JWT_SECRET_KEY", "PARTNER_KEY_PEPPER_V1"):
    os.environ[key] = secrets.token_urlsafe(48)

from backend.app.api.v1.item_insights import _analyze
from backend.app.schemas.order import OrderListFilterParams, TenantDashboardPrincipal
from backend.app.services import training_history as training
from backend.app.services.order_query_service import OrderQueryService, OrderNotFoundError


async def check():
    training.yemen_today = lambda: date(2026, 12, 29)  # freeze the rolling archive at its first window
    training.utc_now = lambda: datetime(2026, 12, 28, 21, tzinfo=timezone.utc)  # midnight in Yemen
    start_d, end_d = training.archive_date_bounds()
    assert (start_d, end_d) == (date(2026, 7, 2), date(2026, 12, 28))
    seen = set()
    service = OrderQueryService()
    for tid, (slug, bid) in training.SCOPES.items():
        principal = TenantDashboardPrincipal(
            user_id=uuid4(), tenant_id=UUID(tid), email="manager@example.org", role="RESTAURANT_ADMIN")
        rows = training.samples(principal.tenant_id)
        assert not seen.intersection(rows)
        seen.update(rows)
        first = next(row for row in rows.values() if len(row.lines) > 1)
        branch = SimpleNamespace(id=UUID(bid), code="B", name=slug)
        partners = [SimpleNamespace(code=c, id=uuid4(), name=c) for c in training.CODES]
        scope = (branch, {p.code: p for p in partners})
        assert len(training.history(first)) == 6
        assert len(training.detail(first, scope).items) == len(first.lines)
        report = _analyze([], tid, bid, dict(name=slug, city="Sanaa", code="B"),
                          date(2026, 7, 2), date(2026, 12, 28), rows.values())
        assert report["orders"] == len(rows)
        assert sum(i["sold"] for i in report["items"]) == sum(q for r in rows.values() for _, q in r.lines)
        assert await training.scope(None, principal, uuid4()) is None
        cashier = SimpleNamespace(tenant_id=UUID(tid), role="CASHIER")
        assert await training.scope(None, cashier) is None
        db = MagicMock()
        db.scalar = AsyncMock(return_value=branch)
        db.execute = AsyncMock()
        result = db.execute.return_value = MagicMock()
        result.all.return_value = partners
        result.mappings.return_value.one_or_none.return_value = None
        live = [training.summary(first, scope).model_copy(update={
            "id": uuid4(), "external_order_id": f"LIVE-{i}", "status": "NEW"
        }) for i in range(2)]
        result.scalar_one.return_value = 2
        result.mappings.return_value.all.return_value = [x.model_dump() for x in live]
        with patch("backend.app.services.order_query_service._ensure_tenant_read_context", new=AsyncMock()):
            normal = await service.list_orders(db, principal)
            assert normal.total == 2
            page = await service.list_orders(db, principal, include_training=True)
            assert page.total == len(rows) + 2
            lookup = await service.get_order_detail(db, principal, first.id)
            assert lookup.external_order_id == first.external_order_id
            assert len(await service.get_order_status_history(db, principal, first.id)) == 6
            foreign = next(k for k in training.SCOPES if k != tid)
            other_id = next(iter(training.samples(UUID(foreign))))
            try:
                await service.get_order_detail(db, principal, other_id)
            except OrderNotFoundError:
                pass
            else:
                raise AssertionError("Cross-tenant SIM disclosure")
            result.scalar_one.return_value = 0
            result.mappings.return_value.all.return_value = []
            query = OrderListFilterParams(search=first.external_order_id)
            found = await service.list_orders(db, principal, query, include_training=True)
            assert found.total == 1 and found.items[0].id == first.id
            # Verify sort_by=total_amount compares restaurant subtotal (excluding delivery_fee)
            max_sim = max(rows.values(), key=lambda r: r.total_amount)
            live_higher = training.summary(max_sim, scope).model_copy(update={
                "id": uuid4(), "external_order_id": "LIVE-SUBTOTAL-TOP",
                "total_amount": Decimal(max_sim.total_amount - 550 + 100), "delivery_fee": Decimal("0.000"),
            })
            result.scalar_one.return_value = 1
            result.mappings.return_value.all.return_value = [live_higher.model_dump()]
            by_amount = await service.list_orders(
                db, principal,
                OrderListFilterParams(sort_by="total_amount", sort_order="desc", page=1, page_size=5),
                include_training=True,
            )
            assert by_amount.items[0].external_order_id == "LIVE-SUBTOTAL-TOP"
        print(slug, len(rows), len(report["items"]))
    assert len(seen) == 23161


if __name__ == "__main__":
    asyncio.run(check())
