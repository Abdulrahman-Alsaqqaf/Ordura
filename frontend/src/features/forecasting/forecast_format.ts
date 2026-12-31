import type { ItemInsights, OrdersForecast } from "@/api/api_client";
import { hour_ar } from "@/lib/hour_ar";
import { count_ar, ORDER_FORMS } from "@/lib/plural_ar";

export type InsightItem = ItemInsights["items"][number];
export type DemandEffect = NonNullable<OrdersForecast["effects"]>[number];

const dayFormat = new Intl.DateTimeFormat("ar-YE-u-nu-latn", {
  weekday: "long", day: "numeric", month: "long", timeZone: "UTC",
});
const weekdayFormat = new Intl.DateTimeFormat("ar-YE-u-nu-latn", { weekday: "long", timeZone: "UTC" });

export const format_forecast_day = (iso: string) => dayFormat.format(Date.parse(iso));
export const format_forecast_weekday = (iso: string) => weekdayFormat.format(Date.parse(iso));
export const format_percent = (share: number, digits = 0) => `${(share * 100).toFixed(digits)}%`;

export const format_orders_count = (count: number) => count_ar(count, ORDER_FORMS);

/** The hours a part of the day covers; the stored end hour is its last full hour. */
export const daypart_hours_ar = (d: { readonly start_hour_local: number; readonly end_hour_local: number }) =>
  `${hour_ar(d.start_hour_local)} إلى ${hour_ar((d.end_hour_local + 1) % 24)}`;

/** The first forecast day is today. */
export const near_day_name = (index: number, iso: string) =>
  index === 0 ? "اليوم" : index === 1 ? "غدًا" : format_forecast_weekday(iso);

const WEEKDAY_CODES = ["SUNDAY", "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY"] as const;
/** A smaller difference from an ordinary day is not worth a sentence. */
const NOTABLE_EFFECT = 0.05;

/** Why this day is expected to be busier or calmer, from what the model learned; null when it learned nothing. */
export function day_reason_ar(iso: string, effects: readonly DemandEffect[] | null | undefined): string | null {
  if (!effects?.length) return null;
  const date = new Date(`${iso}T00:00:00Z`);
  const change_of = (code: DemandEffect["code"]) => effects.find((e) => e.code === code)?.change ?? 0;
  const weekday = change_of(WEEKDAY_CODES[date.getUTCDay()]!);
  const name = format_forecast_weekday(iso);
  const parts = [
    Math.abs(weekday) >= NOTABLE_EFFECT
      ? `يوم ${name} ${weekday > 0 ? "أعلى" : "أقل"} من اليوم المعتاد بنحو ${format_percent(Math.abs(weekday))}`
      : `يوم ${name} قريب من اليوم المعتاد`,
  ];
  const day = date.getUTCDate();
  const daysInMonth = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 0)).getUTCDate();
  const month = day <= 7 ? change_of("EARLY_MONTH") : day > daysInMonth - 7 ? change_of("LATE_MONTH") : 0;
  if (Math.abs(month) >= NOTABLE_EFFECT) {
    parts.push(`${day <= 7 ? "أول" : "آخر"} الشهر ${month > 0 ? "يزيد" : "يخفض"} الطلبات بنحو ${format_percent(Math.abs(month))}`);
  }
  return `${parts.join("، و")}.`;
}

/** Splits a whole number by weights so that the parts always add up to it. */
export function split_by_weight(total: number, weights: readonly number[]): readonly number[] {
  const sum = weights.reduce((a, b) => a + b, 0);
  if (sum <= 0) return weights.map(() => 0);
  const exact = weights.map((w) => (total * w) / sum);
  const parts = exact.map(Math.floor);
  const order = exact.map((v, i) => [v - parts[i]!, i] as const).sort((a, b) => b[0] - a[0]);
  let left = total - parts.reduce((a, b) => a + b, 0);
  for (const [, i] of order) {
    if (left <= 0) break;
    parts[i]! += 1;
    left -= 1;
  }
  return parts;
}
