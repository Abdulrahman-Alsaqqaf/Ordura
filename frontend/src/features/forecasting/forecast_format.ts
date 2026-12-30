import { count_ar, ORDER_FORMS } from "@/lib/plural_ar";

const dayFormat = new Intl.DateTimeFormat("ar-YE-u-nu-latn", {
  weekday: "long", day: "numeric", month: "long", timeZone: "UTC",
});
const weekdayFormat = new Intl.DateTimeFormat("ar-YE-u-nu-latn", { weekday: "long", timeZone: "UTC" });

export const format_forecast_day = (iso: string) => dayFormat.format(Date.parse(iso));
export const format_forecast_weekday = (iso: string) => weekdayFormat.format(Date.parse(iso));
export const format_percent = (share: number, digits = 0) => `${(share * 100).toFixed(digits)}%`;

export const format_orders_count = (count: number) => count_ar(count, ORDER_FORMS);
