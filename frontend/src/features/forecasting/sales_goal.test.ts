import { expect, it } from "vitest";
import { goal_choices, goal_outlook, month_sales, rials_per_order } from "./sales_goal";

/** Ten orders of 1,000 rials every day, ending on the given day. */
const sales = (last: string, days = 62) => Array.from({ length: days }, (_, i) => ({
  bucket_label: new Date(Date.parse(last) - (days - 1 - i) * 86_400_000).toISOString().slice(0, 10), orders_count: 10, revenue_yer: "10000.000",
}));
const forecast = (first: string, expected: number) => Array.from({ length: 7 }, (_, i) => ({
  date: new Date(Date.parse(first) + i * 86_400_000).toISOString().slice(0, 10), expected, low: 0, high: 99,
}));

it("adds the sales so far to the forecast of every day left in the month", () => {
  const month = month_sales(sales("2027-01-10"), forecast("2027-01-10", 20))!;
  expect(month.sold).toHaveLength(10);
  expect(month.expected).toHaveLength(31);
  expect(month.sold.at(-1)).toBe(100_000);
  // Nine finished days, then today and 21 days at twenty orders.
  expect(month.expected.at(-1)).toBe(90_000 + 22 * 20_000);
  expect(month.previous).toBe(310_000);
});

it("works on the first and the last day of a month, and without a forecast", () => {
  expect(month_sales(sales("2027-01-01"), undefined)!.expected.at(-1)).toBe(310_000);
  const last = month_sales(sales("2026-12-31"), forecast("2026-12-31", 14))!;
  expect(last.expected.at(-1)).toBe(314_000);
  expect(last.previous).toBe(300_000);
  expect(goal_outlook(last, 320_000)).toMatchObject({ state: "SHORT", gap: 6_000, extraOrders: 6 });
});

it("tells reached, on the way and short apart", () => {
  const month = month_sales(sales("2027-01-10"), forecast("2027-01-10", 10))!;
  expect(goal_outlook(month, 100_000)).toMatchObject({ state: "REACHED", day: 10, gap: 0 });
  expect(goal_outlook(month, 305_000)).toMatchObject({ state: "ON_TRACK", day: 31, gap: 0, extraOrders: 0 });
  expect(goal_outlook(month, 311_000)).toMatchObject({ state: "ON_TRACK", day: null, gap: 0 });
  expect(goal_outlook(month, 354_000)).toMatchObject({ state: "SHORT", day: null, gap: 44_000, extraOrders: 2 });
});

it("claims nothing it does not know", () => {
  expect(rials_per_order([])).toBeNull();
  expect(month_sales(undefined, undefined)).toBeNull();
  const short = month_sales(sales("2027-01-10", 20), undefined)!;
  expect(short.previous).toBeNull();
  expect(goal_choices(short)[0]!.label).toBe("مثل المتوقع هذا الشهر");
});
