"""Verify cashier demand and tenant isolation against the isolated ordura_test database.

Set ENVIRONMENT=testing and ORDURA_ANALYTICS_TEST_DATABASE_URL in the caller's
environment. If no cashier cancellation exists, a pending demo order is used
inside a transaction that always rolls back.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
import sys
from unittest.mock import patch
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app.ml.contracts import TenantAnalyticsDataset
from backend.app.ml.features import build_branch_daily_series, build_branch_item_daily_series
from backend.app.services.ml_postgres_loader import PostgresAnalyticsDataLoader


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def verify_totals(dataset: TenantAnalyticsDataset) -> None:
    completed = [
        order for order in dataset.orders
        if order.operational_status == "HANDED_TO_COURIER" and order.status != "CANCELLED"
    ]
    cancellations = [
        order for order in dataset.orders
        if order.operational_status == "CANCELLED_EXCEPTION" or order.status == "CANCELLED"
    ]
    require(list(dataset.valid_demand_orders) == completed, "Unexpected eligible orders.")
    require(list(dataset.cancelled_orders) == cancellations, "Unexpected cancellations.")
    branch_points = [point for series in build_branch_daily_series(dataset) for point in series.points]
    require(sum(point.order_count for point in branch_points) == len(completed), "Branch count mismatch.")
    require(
        sum(point.sales_value_yer for point in branch_points) == sum(order.total_amount_yer for order in completed),
        "Branch sales mismatch.",
    )
    require(
        sum(point.cancelled_order_count for point in branch_points) == len(cancellations),
        "Branch cancellation count mismatch.",
    )
    item_points = [point for series in build_branch_item_daily_series(dataset) for point in series.points]
    require(
        sum(point.item_quantity for point in item_points)
        == sum(item.quantity for order in completed for item in order.items if item.menu_item_id is not None),
        "Item quantity mismatch.",
    )


async def verify_rollback_cancellation(
    loader: PostgresAnalyticsDataLoader, tenant_id: str, order_id: str
) -> None:
    async with loader._validated_connection() as conn:
        transaction = conn.transaction(isolation="repeatable_read")
        await transaction.start()
        try:
            await conn.execute("SELECT set_config('ordura.is_platform_admin', 'false', true)")
            await conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", tenant_id)
            result = await conn.execute(
                """
                UPDATE public.order_operations_states
                SET operational_status = 'CANCELLED_EXCEPTION',
                    cancelled_exception_at = clock_timestamp(),
                    reason = 'Temporary analytics verification fixture'
                WHERE tenant_id = $1 AND order_id = $2
                  AND operational_status = 'PENDING_RESTAURANT'
                """,
                UUID(tenant_id), UUID(order_id),
            )
            require(result == "UPDATE 1", "Expected exactly one pending demo order.")

            @asynccontextmanager
            async def fixture_connection():
                yield conn

            # Run the reader's real SELECT against the uncommitted fixture.
            with patch.object(loader, "_validated_connection", fixture_connection):
                dataset = await loader._load_tenant_dataset_async(tenant_id)
            fixture = next(order for order in dataset.orders if order.order_id == order_id)
            require(fixture.operational_status == "CANCELLED_EXCEPTION", "Cashier cancellation was not read.")
            require(fixture.is_cancelled and not fixture.is_valid_demand, "Cashier cancellation counted as demand.")
            verify_totals(dataset)
        finally:
            await transaction.rollback()

    restored = await loader._load_tenant_dataset_async(tenant_id)
    order = next(order for order in restored.orders if order.order_id == order_id)
    require(order.operational_status == "PENDING_RESTAURANT", "Cancellation fixture did not roll back.")


async def verify_without_tenant(loader: PostgresAnalyticsDataLoader) -> None:
    async with loader._validated_connection() as conn:
        async with conn.transaction(readonly=True):
            await conn.execute("SELECT set_config('ordura.is_platform_admin', 'false', true)")
            await conn.execute("SELECT set_config('ordura.current_tenant_id', '', true)")
            visible = await conn.fetchval(
                "SELECT (SELECT COUNT(*) FROM public.orders) "
                "+ (SELECT COUNT(*) FROM public.order_operations_states)"
            )
            require(visible == 0, "Orders were visible without a tenant context.")


def main() -> None:
    loader = PostgresAnalyticsDataLoader()
    asyncio.run(verify_without_tenant(loader))
    tenants = loader.list_tenant_ids()
    require(len(tenants) >= 2, "At least two active tenants are required.")
    datasets = {tenant: loader.load_tenant_dataset(tenant) for tenant in tenants}
    require(sum(bool(dataset.orders) for dataset in datasets.values()) >= 2, "Two tenants must have orders.")
    for tenant_id, dataset in datasets.items():
        verify_totals(dataset)
        proof = loader.verify_live_rls_isolation(tenant_id, [other for other in tenants if other != tenant_id])
        require(proof["total_leaked"] == 0, "Foreign tenant rows were visible.")
    first, second = [dataset for dataset in datasets.values() if dataset.orders][:2]
    foreign_branch = next(iter(second.branches))
    try:
        loader.load_tenant_dataset(first.tenant_id, branch_ids=[foreign_branch])
    except ValueError as exc:
        require("branch" in str(exc).lower(), "Expected a foreign branch rejection.")
    else:
        raise RuntimeError("A foreign branch was accepted.")

    orders = [order for dataset in datasets.values() for order in dataset.orders]
    rejected = [order for order in orders if order.operational_status == "REJECTED"]
    completed = [
        order for order in orders
        if order.operational_status == "HANDED_TO_COURIER" and order.status != "CANCELLED"
    ]
    require(bool(rejected) and all(not order.is_valid_demand for order in rejected), "Rejection proof missing.")
    require(bool(completed) and all(order.is_valid_demand for order in completed), "Handover proof missing.")
    inbound_cancelled = replace(completed[0], status="CANCELLED")
    require(not inbound_cancelled.is_valid_demand, "Inbound cancellation must override a handover.")

    if not any(order.operational_status == "CANCELLED_EXCEPTION" for order in orders):
        pending = next((order for order in orders if order.operational_status == "PENDING_RESTAURANT"), None)
        require(pending is not None, "A cancelled or pending demo order is required.")
        asyncio.run(verify_rollback_cancellation(loader, pending.tenant_id, pending.order_id))

    print(
        f"PASS: {len(tenants)} tenants, {len(rejected)} rejected, {len(completed)} handed over; "
        "cashier cancellation, rollup totals and cross-tenant isolation verified."
    )


if __name__ == "__main__":
    main()
