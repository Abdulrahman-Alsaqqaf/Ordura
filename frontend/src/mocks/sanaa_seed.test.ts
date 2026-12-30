import { simulateWindows } from "@/features/forecasting/training_settlements";
import { describe, expect, it } from "vitest";
import { demo_forecast } from "@/features/forecasting/demo_forecast";
import { sanaa_demo_catalog } from "@/features/forecasting/sanaa_demo_catalog";
import { MockApiClient } from "./mock_api_client";
import { create_sanaa_demo_dataset } from "./sanaa_seed";

describe("published Sanaa demo data", () => {
  it("peaks at lunch or dinner by cuisine and reconciles each restaurant's sales and channel assortment", () => {
    const { orders } = create_sanaa_demo_dataset();
    expect(new Set(orders.map(o => o.detail.id)).size).toBe(orders.length);
    expect(new Set(orders.map(o => o.detail.external_order_id)).size).toBe(orders.length);
    expect(new Set(demo_forecast.branches.map(b => b.history.reduce((a,v) => a+v,0))).size).toBe(7);
    for (const branch of demo_forecast.branches) {
      const volumes = new Map<string, number[]>();
      const gross = [0,0], counts = [0,0];
      const menu = sanaa_demo_catalog.find(r => r.tenantId === branch.tenantId)!;
      const channels = new Set<string>();
      let sales = 0;
      const periods = [0, 0, 0, 0];
      for (const { tenantId, detail } of orders) {
        if (tenantId !== branch.tenantId || detail.status === "CANCELLED") continue;
        const hour = new Date(detail.placed_at).getUTCHours() + 3;
        const period = hour < 12 ? 0 : hour < 16 ? 1 : hour < 19 ? 2 : 3;
        periods[period] = periods[period]! + 1;
        if (detail.status !== "DELIVERED") throw Error("Unfinished historical sale");
        const day = Math.floor((Date.parse(detail.placed_at)-Date.parse(demo_forecast.startDate))/86400000);
        const channel = detail.source_code === "mock_partner_a" ? 0 : 1;
        let subtotal = 0;
        for (const line of detail.items!) {
          const item = menu.items.find(i => i.name === line.item_name)!;
          subtotal += item.price_yer * line.quantity;
          const series = volumes.get(item.sku) ?? Array<number>(180).fill(0);
          series[day]! += line.quantity;
          volumes.set(item.sku, series);
          channels.add(detail.source_code + "/" + item.sku);
        }
        if (Number(detail.total_amount) - Number(detail.delivery_fee) !== subtotal) throw Error(detail.id);
        sales += subtotal;
        gross[channel]! += subtotal;
        counts[channel]!++;
      }
      for (const channel of [0,1]) {
        const rate = channel === 0 ? "10.00" : "15.00";
        const rows = simulateWindows(menu.slug, channel, channel === 0 ? 31 : 0, rate);
        expect(rows.reduce((sum,r) => sum+r.count,0)).toBe(counts[channel]);
        expect(rows.reduce((sum,r) => sum+r.gross,0)).toBe(gross[channel]! * 1000);
        expect(rows.reduce((sum,r) => sum+r.net,0)).toBe(gross[channel]! * (100-Number(rate))*10);
        expect(rows.every(r => r.net+r.fee === r.gross && r.paid + r.remaining === r.net)).toBe(true);
        expect(rows.filter(r => r.remaining > 0)).toHaveLength(1);
        expect(rows.at(-1)?.paid).toBe(0);
      }
      expect(channels.size).toBe(menu.items.length * 2);
      expect(sales).toBe(branch.salesYER);
      expect(branch.insights.map(i => i.sku).sort()).toEqual(menu.items.map(i => i.sku).sort());
      for (const insight of branch.insights) {
        const sold = volumes.get(insight.sku)!;
        const sum = (values: number[]) => values.reduce((a,b) => a+b,0);
        expect(insight.sold).toBe(sum(sold));
        expect(insight.recent).toBe(sum(sold.slice(-30)));
        expect(insight.prior).toBe(sum(sold.slice(-60,-30)));
        expect(insight.daily.every(n => Number.isFinite(n) && n >= 0)).toBe(true);
        expect(insight.daily).toHaveLength(7);
        expect(insight.advice).toBeTruthy();
        expect(insight.category).toBeTruthy();
      }
      const eveningPlaces = ["sanaa-pastry-pioneer", "sanaa-hazem", "sanaa-downtown"];
      expect(periods.indexOf(Math.max(...periods))).toBe(eveningPlaces.includes(menu.slug) ? 3 : 1);
      expect(Math.min(...periods)).toBeGreaterThan(0);
    }
  });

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
      expect(branch.forecast).toHaveLength(7);
      expect(branch.forecast.every(n => Number.isInteger(n) && n > 0 && n <= Math.max(...branch.history))).toBe(true);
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

it("shows no simulation wording in restaurant menus", () => {
  for (const item of sanaa_demo_catalog.flatMap(restaurant => restaurant.items)) {
    expect(`${item.sku} ${item.name} ${item.category}`).not.toMatch(/DEMO|تجريبي/);
  }
});
