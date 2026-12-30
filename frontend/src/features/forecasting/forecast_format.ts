const dayFormat = new Intl.DateTimeFormat("ar-YE-u-nu-latn", {
  weekday: "long", day: "numeric", month: "long", timeZone: "UTC",
});
const weekdayFormat = new Intl.DateTimeFormat("ar-YE-u-nu-latn", { weekday: "long", timeZone: "UTC" });

export const format_forecast_day = (iso: string) => dayFormat.format(Date.parse(iso));
export const format_forecast_weekday = (iso: string) => weekdayFormat.format(Date.parse(iso));
export const format_percent = (share: number, digits = 0) => `${(share * 100).toFixed(digits)}%`;

/** Arabic counts 3 to 10 (and 103 to 110) with the plural, larger numbers with the singular. */
export function format_orders_count(count: number): string {
  const rest = count % 100;
  if (count === 1) return "طلب واحد";
  if (count === 2) return "طلبان";
  return `${count.toLocaleString("en-US")} ${rest >= 3 && rest <= 10 ? "طلبات" : "طلبًا"}`;
}
