import { describe, expect, it } from "vitest";
import { demo_forecast } from "@/features/forecasting/demo_forecast";
import { sanaa_demo_catalog } from "@/features/forecasting/sanaa_demo_catalog";
import { MockApiClient } from "./mock_api_client";
import { create_sanaa_demo_dataset } from "./sanaa_seed";

describe("published Sanaa demo data", () => {
  it("uses the same restaurant, daily order counts, and menu prices in checkout fixtures and forecasting", async () => {
    const dataset = create_sanaa_demo_dataset();
    const counted = new Map<string, number>();
    for (const order of dataset.orders) {
      if (order.detail.status === "CANCELLED") continue;
      const key = `${order.tenantId}/${order.detail.placed_at.slice(0, 10)}`;
      counted.set(key, (counted.get(key) ?? 0) + 1);
    }
    expect(dataset.branches.map((entry) => entry.branch.id)).toEqual(sanaa_demo_catalog.map((entry) => entry.branchId));
    expect(dataset.menuItems).toHaveLength(sanaa_demo_catalog.reduce((total, restaurant) => total + restaurant.items.length, 0));
    const start = Date.parse(demo_forecast.startDate);
    for (const branch of demo_forecast.branches) {
      expect(branch.history).toHaveLength(180);
      expect(branch.forecast).toEqual(branch.history.slice(-7));
      expect(branch.history).toEqual(branch.history.map((_, day) => {
        const date = new Date(start + 86400000 * day).toISOString().slice(0, 10);
        return counted.get(`${branch.tenantId}/${date}`);
      }));
    }
    const account = dataset.accounts.find((entry) => entry.user.tenant_id === sanaa_demo_catalog[0]!.tenantId)!;
    const client = new MockApiClient({ dataset, initialUser: account.user });
    const prices = await client.list_items_pricing();
    expect(prices.map((entry) => [entry.id, entry.base_price])).toEqual(
      sanaa_demo_catalog[0]!.items.map((entry) => [entry.id, entry.price_yer.toFixed(3)]),
    );
  });
});
