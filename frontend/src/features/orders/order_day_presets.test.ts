import { expect, it } from "vitest";
import { active_day_preset, day_preset_range } from "@/features/orders/order_filters";

// 22:30 UTC on 29 December is already 01:30 on 30 December in Sanaa.
const LATE_NIGHT = new Date("2026-12-29T22:30:00Z");

it("starts today at midnight in Sanaa, not in UTC", () => {
  expect(day_preset_range("today", LATE_NIGHT)).toEqual({ placed_from: "2026-12-30T00:00:00+03:00", placed_to: null });
});

it("covers the whole of yesterday and seven days including today", () => {
  expect(day_preset_range("yesterday", LATE_NIGHT)).toEqual({
    placed_from: "2026-12-29T00:00:00+03:00",
    placed_to: "2026-12-29T23:59:59+03:00",
  });
  expect(day_preset_range("last7", LATE_NIGHT).placed_from).toBe("2026-12-24T00:00:00+03:00");
});

it("marks a preset only while its exact range is applied", () => {
  expect(active_day_preset(day_preset_range("yesterday", LATE_NIGHT), LATE_NIGHT)).toBe("yesterday");
  expect(active_day_preset({ placed_from: "2026-12-01T00:00:00+03:00", placed_to: null }, LATE_NIGHT)).toBeNull();
});
