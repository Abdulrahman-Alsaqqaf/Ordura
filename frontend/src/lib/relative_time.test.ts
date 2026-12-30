import { expect, it } from "vitest";
import { relative_time_ar } from "./relative_time";

it.each([
  [20, "الآن"],
  [60, "قبل دقيقة"],
  [5 * 60, "قبل 5 دقائق"],
  [45 * 60, "قبل 45 دقيقة"],
  [2 * 3600, "قبل ساعتين"],
  [23 * 3600, "قبل 23 ساعة"],
  [3 * 86400, "قبل 3 أيام"],
])("says %i seconds as %s", (seconds, words) => {
  const now = Date.parse("2026-12-31T12:00:00Z");
  expect(relative_time_ar(new Date(now - seconds * 1000).toISOString(), now)).toBe(words);
});
