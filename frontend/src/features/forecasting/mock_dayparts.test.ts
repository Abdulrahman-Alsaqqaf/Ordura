import { expect, it } from "vitest";
import { MockApiClient } from "@/mocks/mock_api_client";

it("MockApiClient.get_daypart_insights reconciles channel totals and avoids contradictory 180-vs-14 messages", async () => {
  const { create_sanaa_demo_dataset } = await import("@/mocks/sanaa_seed");
  const dataset = create_sanaa_demo_dataset();
  const account = dataset.accounts.find((a) => a.user.role === "RESTAURANT_ADMIN")!;
  const branch = dataset.branches.find((b) => b.tenantId === account.user.tenant_id)!;
  const client = new MockApiClient({ dataset, initialUser: account.user });

  const res = await client.get_daypart_insights({
    branch_id: branch.branch.id,
    horizon_days: 7,
    include_training: true,
  });

  expect(res.timezone).toBe("Asia/Aden");
  expect(res.dayparts.map((d) => d.daypart_code)).toEqual([
    "MORNING",
    "LUNCH",
    "AFTERNOON",
    "DINNER",
    "LATE_NIGHT",
  ]);
  // LATE_NIGHT must remain INACTIVE_WINDOW (zero fabricated late-night orders)
  const lateNight = res.dayparts.find((d) => d.daypart_code === "LATE_NIGHT")!;
  expect(lateNight.status).toBe("INACTIVE_WINDOW");
  expect(lateNight.observed_orders_count).toBe(0);

  // Channel totals must match total_eligible_orders & daypart sum exactly
  const dpSum = res.dayparts.reduce((acc, d) => acc + d.observed_orders_count, 0);
  const chSum = res.channel_comparison.channels.reduce((acc, c) => acc + c.orders_count, 0);
  expect(dpSum).toBe(res.total_eligible_orders);
  expect(chSum).toBe(res.total_eligible_orders);

  // Never emit contradictory "يحتوي 180 أيام نشاط فقط؛ يتطلب ... 14" message
  for (const dp of res.dayparts) {
    if (dp.active_days_count >= 14 && dp.insufficient_data_reason) {
      expect(dp.insufficient_data_reason).not.toMatch(/أيام نشاط فقط/);
    }
  }
});
