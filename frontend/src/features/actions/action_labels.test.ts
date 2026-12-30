import { expect, it } from "vitest";
import { format_overdue_duration_ar } from "@/features/cashier/order_ops_constants";
import { age_label_ar, priority_label_ar } from "./action_feed_page";

it("states priority and age in words a manager reads", () => {
  expect(["88.00", "58.00", "12.00"].map(priority_label_ar)).toEqual(["أولوية عالية", "أولوية متوسطة", "أولوية عادية"]);
  expect([0.2, 5.4, 60].map(age_label_ar)).toEqual(["منذ 12 د", "منذ 5 س", "منذ 3 يوم"]);
});

it("shows long delays in hours and days", () => {
  expect([45, 125, 3600, 5400, 149_872].map(format_overdue_duration_ar)).toEqual([
    "متأخر 45 ث", "متأخر 2 د 5 ث", "متأخر 1 س", "متأخر 1 س 30 د", "متأخر 1 يوم 17 س",
  ]);
});
