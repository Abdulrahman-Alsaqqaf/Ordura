import type { OrdersForecast } from "@/api/api_client";
import type { OrderSummaryStatsDTO } from "@/api/api_types";
import { format_money } from "@/lib/format_money";

export type SalesDays = OrderSummaryStatsDTO["trend_series"];
type ForecastDays = OrdersForecast["days"];

const DAY_MS = 86_400_000;
const iso_day = (ms: number) => new Date(ms).toISOString().slice(0, 10);
const ms_of = (iso: string) => Date.parse(`${iso}T00:00:00Z`);

export const format_rial = (value: number) => format_money(`${Math.round(value)}.000`, { currency: "YER" });
/** An expected amount is not known to the rial, so it is not written as if it were. */
export const round_rial = (value: number) => {
  const step = value >= 1_000_000 ? 10_000 : value >= 100_000 ? 1_000 : 100;
  return Math.round(value / step) * step;
};

/** Average sales of one order over the last 30 finished days; null without sales. */
export function rials_per_order(sales: SalesDays | undefined): number | null {
  const days = sales?.slice(-31, -1) ?? [];
  const orders = days.reduce((sum, d) => sum + d.orders_count, 0);
  const rials = days.reduce((sum, d) => sum + Number(d.revenue_yer), 0);
  return orders > 0 && rials > 0 ? rials / orders : null;
}

export interface MonthSales {
  readonly today: string;
  /** Sales added up from the first of the month, one value a day, today included. */
  readonly sold: readonly number[];
  /** The same for every day of the month, with the coming days as forecast. */
  readonly expected: readonly number[];
  /** The whole of the month before; null when its first days are not known. */
  readonly previous: number | null;
  readonly orderValue: number;
  /** Orders on an ordinary day. */
  readonly usualOrders: number;
}

/**
 * Sales so far, and where the month is heading: the forecast orders of each coming day times the average
 * order. Days after the seven-day forecast take the forecast of their weekday.
 */
export function month_sales(sales: SalesDays | undefined, forecast: ForecastDays | undefined): MonthSales | null {
  const orderValue = rials_per_order(sales);
  const last = sales?.at(-1);
  if (!sales || !last || orderValue === null) return null;
  const today = last.bucket_label;
  const month = today.slice(0, 7);
  const byWeekday = new Map(forecast?.map((d) => [new Date(ms_of(d.date)).getUTCDay(), d.expected]));
  const recent = sales.slice(-31, -1);
  const usual = recent.reduce((sum, d) => sum + d.orders_count, 0) / recent.length;
  const coming = (ms: number) => (byWeekday.get(new Date(ms).getUTCDay()) ?? usual) * orderValue;

  const sold: number[] = [];
  const expected: number[] = [];
  let soldSum = 0;
  let expectedSum = 0;
  for (const day of sales.filter((d) => d.bucket_label.startsWith(month))) {
    const amount = Number(day.revenue_yer);
    soldSum += amount;
    sold.push(soldSum);
    // Today is not over: it still counts for at least what it is expected to bring.
    expectedSum += day === last ? Math.max(amount, coming(ms_of(today))) : amount;
    expected.push(expectedSum);
  }
  for (let ms = ms_of(today) + DAY_MS; iso_day(ms).startsWith(month); ms += DAY_MS) {
    expectedSum += coming(ms);
    expected.push(expectedSum);
  }

  const previousMonth = iso_day(ms_of(`${month}-01`) - DAY_MS).slice(0, 7);
  const before = sales.filter((d) => d.bucket_label.startsWith(previousMonth));
  const sum = before.reduce((total, d) => total + Number(d.revenue_yer), 0);
  const previous = before[0]?.bucket_label.endsWith("-01") && sum > 0 ? sum : null;
  return { today, sold, expected, previous, orderValue, usualOrders: usual };
}

export interface GoalOutlook {
  readonly state: "REACHED" | "ON_TRACK" | "SHORT";
  /** Day of the month on which the goal is, or should be, reached; null when it is not quite. */
  readonly day: number | null;
  readonly sold: number;
  readonly expected: number;
  /** Expected shortfall at the end of the month; 0 when the goal is within reach. */
  readonly gap: number;
  /** Orders a day, above the forecast, that close the gap; today counts as a day. */
  readonly extraOrders: number;
}

const CLOSE_ENOUGH = 0.01;

export function goal_outlook(month: MonthSales, goal: number): GoalOutlook {
  const sold = month.sold.at(-1) ?? 0;
  const expected = month.expected.at(-1) ?? 0;
  const reached = sold >= goal;
  const index = (reached ? month.sold : month.expected).findIndex((v) => v >= goal);
  // A forecast that misses by a hair is not a shortfall.
  const gap = goal - expected > goal * CLOSE_ENOUGH ? goal - expected : 0;
  const daysLeft = month.expected.length - month.sold.length + 1;
  return {
    state: reached ? "REACHED" : gap === 0 ? "ON_TRACK" : "SHORT",
    day: index < 0 ? null : index + 1,
    sold, expected, gap,
    extraOrders: Math.ceil(gap / month.orderValue / daysLeft),
  };
}

const round_goal = (value: number) => {
  const step = value >= 1_000_000 ? 50_000 : 10_000;
  return Math.max(step, Math.round(value / step) * step);
};

/** Goals worth offering: like last month, a little more, and ambitious. */
export function goal_choices(month: MonthSales): readonly { readonly label: string; readonly value: number }[] {
  const base = month.previous ?? month.expected.at(-1) ?? 0;
  const like = month.previous === null ? "مثل المتوقع هذا الشهر" : "مثل الشهر الماضي";
  return [[like, 1], ["أعلى بـ10%", 1.1], ["أعلى بـ20%", 1.2]].map(([label, by]) => ({ label: label as string, value: round_goal(base * (by as number)) }));
}
