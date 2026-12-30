import { type CSSProperties, useState } from "react";
import type { OrderTrendPointDTO } from "@/api/api_types";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/cn";
import { format_money } from "@/lib/format_money";
import { hour_ar } from "@/lib/hour_ar";
import { count_ar, ORDER_FORMS } from "@/lib/plural_ar";

export type TrendMetric = "orders" | "revenue";

export interface OrderTrendChartProps {
  /** Finished days (or hours) in order, ending with today, which is still in progress. */
  readonly data: readonly OrderTrendPointDTO[];
  readonly loading?: boolean;
  readonly days: number;
  readonly metric?: TrendMetric;
  /** Orders the forecast expects by the end of today. */
  readonly expectedToday?: number | undefined;
}

const WEEKDAYS = ["السبت", "الأحد", "الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة"] as const;
const SHADES = 5;

const day_format = (options: Intl.DateTimeFormatOptions) =>
  new Intl.DateTimeFormat("ar-YE-u-nu-latn", { ...options, timeZone: "UTC" });
const FULL_DAY = day_format({ weekday: "long", day: "numeric", month: "long" });
const SHORT_DAY = day_format({ day: "numeric", month: "long" });

const day_date = (label: string) => new Date(`${label}T12:00:00Z`);
/** Saturday opens the week in Yemen. */
const weekday_index = (date: Date) => (date.getUTCDay() + 1) % 7;

const metric_value = (point: OrderTrendPointDTO, metric: TrendMetric) =>
  metric === "orders" ? point.orders_count : Number(point.revenue_yer);

/** Sales are written in thousands of riyals, so a number stays short enough to read at a glance. */
function short_value(value: number, metric: TrendMetric): string {
  if (metric === "orders") return value.toLocaleString("en-US");
  const thousands = value / 1000;
  return thousands.toLocaleString("en-US", { maximumFractionDigits: thousands < 10 ? 1 : 0 });
}

const orders_text = (count: number) => (count === 0 ? "لا طلبات" : count_ar(count, ORDER_FORMS));

/** Current hour in Yemen (UTC+3, no DST). */
const yemen_hour_now = () => (new Date().getUTCHours() + 3) % 24;

/** The one sentence the picture is there to show. */
function takeaway(finished: readonly OrderTrendPointDTO[], metric: TrendMetric): string | null {
  if (finished.length === 0) return null;
  const total = finished.reduce((sum, point) => sum + metric_value(point, metric), 0);
  if (total === 0) return null;
  const mean = total / finished.length;
  const typical =
    metric === "orders"
      ? orders_text(Math.max(1, Math.round(mean)))
      : format_money(`${Math.round(mean / 100) * 100}.000`, { currency: "YER" });
  const intro = `المعدل ${typical} في اليوم`;

  if (finished.length < 14) {
    const best = finished.reduce((top, point) => (metric_value(point, metric) > metric_value(top, metric) ? point : top));
    return `${intro}، وأعلى يوم ${WEEKDAYS[weekday_index(day_date(best.bucket_label))]}`;
  }
  const sums = WEEKDAYS.map(() => ({ sum: 0, count: 0 }));
  for (const point of finished) {
    const day = sums[weekday_index(day_date(point.bucket_label))]!;
    day.sum += metric_value(point, metric);
    day.count += 1;
  }
  const means = sums.map((day) => (day.count > 0 ? day.sum / day.count : 0));
  return `${intro}، وأقوى أيام الأسبوع ${WEEKDAYS[means.indexOf(Math.max(...means))]}`;
}

interface MarkProps {
  readonly point: OrderTrendPointDTO;
  readonly metric: TrendMetric;
  readonly onRead: (point: OrderTrendPointDTO | null) => void;
}

const read_handlers = ({ point, onRead }: Pick<MarkProps, "point" | "onRead">) => ({
  tabIndex: 0,
  onMouseEnter: () => onRead(point),
  onMouseLeave: () => onRead(null),
  onFocus: () => onRead(point),
  onBlur: () => onRead(null),
});

/** Every day is a square in its week: the number is written, and busier days are darker. */
function MonthGrid({
  data,
  metric,
  onRead,
}: Omit<MarkProps, "point"> & { readonly data: readonly OrderTrendPointDTO[] }) {
  const finished = data.slice(0, -1).map((point) => metric_value(point, metric));
  // By rank, so one exceptional day does not wash out all the others.
  const shade_of = (value: number) =>
    Math.floor((finished.filter((other) => other < value).length / finished.length) * SHADES);
  const offset = weekday_index(day_date(data[0]!.bucket_label));
  const weeks: (OrderTrendPointDTO | null)[][] = [];
  data.forEach((point, index) => {
    const slot = index + offset;
    (weeks[Math.floor(slot / 7)] ??= Array<OrderTrendPointDTO | null>(7).fill(null))[slot % 7] = point;
  });

  return (
    <table className="month-grid">
      <thead>
        <tr>
          <th scope="col">أسبوع</th>
          {WEEKDAYS.map((name) => (
            <th key={name} scope="col">
              {name}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {weeks.map((week, row) => {
          const known = week.findIndex((point) => point !== null);
          const start = day_date(week[known]!.bucket_label);
          start.setUTCDate(start.getUTCDate() - known);
          return (
            <tr key={row}>
              <th scope="row">{SHORT_DAY.format(start)}</th>
              {week.map((point, column) => {
                if (!point) return <td key={column} />;
                const isToday = point === data[data.length - 1];
                const value = metric_value(point, metric);
                return (
                  <td key={column}>
                    <div
                      {...read_handlers({ point, onRead })}
                      aria-label={`${FULL_DAY.format(day_date(point.bucket_label))}: ${orders_text(point.orders_count)}`}
                      className={isToday ? "month-day month-today" : "month-day"}
                      {...(isToday ? {} : { "data-shade": shade_of(value) })}
                      style={{ animationDelay: `${(row * 7 + column) * 12}ms` }}
                    >
                      {isToday ? <small>اليوم</small> : null}
                      {short_value(value, metric)}
                    </div>
                  </td>
                );
              })}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

interface Bar {
  readonly point: OrderTrendPointDTO;
  readonly label: string;
  readonly name: string;
  readonly expected?: number | undefined;
}

/** Wide bars with the number on top, read from the right like the rest of the page. */
function Bars({ bars, metric, onRead }: Omit<MarkProps, "point"> & { readonly bars: readonly Bar[] }) {
  const top = Math.max(...bars.map((bar) => Math.max(metric_value(bar.point, metric), bar.expected ?? 0)), 1);
  const share = (value: number) => `${(value / top) * 100}%`;
  return (
    <ol className="trend-bars">
      {bars.map(({ point, label, name, expected }, index) => {
        const value = metric_value(point, metric);
        return (
          <li key={point.bucket_label} {...read_handlers({ point, onRead })} aria-label={`${name}: ${orders_text(point.orders_count)}`}>
            <div className="trend-track">
              {expected ? <div className="trend-expected" style={{ height: share(expected) }} /> : null}
              <div
                className="trend-fill"
                style={{ height: share(value), "--delay": `${index * 40}ms` } as CSSProperties}
              >
                <span>{value > 0 || bars.length <= 8 ? short_value(value, metric) : ""}</span>
              </div>
            </div>
            <span className={cn("trend-name", label === "اليوم" && "font-bold text-[var(--color-text-primary)]")}>
              {label}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function day_bars(data: readonly OrderTrendPointDTO[], expectedToday: number | undefined): readonly Bar[] {
  return data.map((point, index) => {
    const isToday = index === data.length - 1;
    const date = day_date(point.bucket_label);
    return {
      point,
      label: isToday ? "اليوم" : WEEKDAYS[weekday_index(date)]!,
      name: FULL_DAY.format(date),
      expected: isToday ? expectedToday : undefined,
    };
  });
}

/** From the first order to the current hour; hours that have not happened are not shown. */
function hour_bars(data: readonly OrderTrendPointDTO[]): readonly Bar[] {
  const withOrders = data.flatMap((point, hour) => (point.orders_count > 0 ? [hour] : []));
  if (withOrders.length === 0) return [];
  const first = withOrders[0]!;
  const last = Math.max(yemen_hour_now(), withOrders[withOrders.length - 1]!);
  const step = last - first > 9 ? 3 : 1;
  return data.slice(first, last + 1).map((point, index) => ({
    point,
    label: index % step === 0 ? hour_ar(first + index) : "",
    name: hour_ar(first + index),
  }));
}

/** How orders or sales moved: squares by week for a month, bars for a week or for today's hours. */
export function OrderTrendChart({ data, loading = false, days, metric = "orders", expectedToday }: OrderTrendChartProps) {
  const [read, setRead] = useState<OrderTrendPointDTO | null>(null);
  if (loading) return <Skeleton className="h-[260px] w-full rounded-[var(--primitive-radius-lg)]" />;

  const today = data[data.length - 1];
  const expected = metric === "orders" ? expectedToday : undefined;
  const bars = days === 1 ? hour_bars(data) : day_bars(data, expected);

  if (!today || bars.length === 0) {
    return (
      <p className="m-0 py-20 text-center text-sm text-[var(--color-text-secondary)]">
        {expectedToday
          ? `لم يصل طلب اليوم بعد، ونتوقع نحو ${count_ar(expectedToday, ORDER_FORMS)}.`
          : "لم يصل طلب اليوم بعد."}
      </p>
    );
  }

  const isMonth = days > 7;
  const reading = read
    ? `${days === 1 ? `الساعة ${hour_ar(Number(read.bucket_label.slice(0, 2)))}` : FULL_DAY.format(day_date(read.bucket_label))}: ${orders_text(read.orders_count)}، مبيعات ${format_money(read.revenue_yer, { currency: "YER" })}`
    : days === 1
      ? "ضع المؤشر على أي ساعة لترى مبيعاتها."
      : expected
        ? `اليوم حتى الآن ${today.orders_count.toLocaleString("en-US")} من نحو ${count_ar(expected, ORDER_FORMS)} نتوقعها.`
        : metric === "revenue"
          ? `مبيعات اليوم حتى الآن ${format_money(today.revenue_yer, { currency: "YER" })}.`
          : `اليوم حتى الآن: ${orders_text(today.orders_count)}.`;

  return (
    <div data-testid="order-trend-chart">
      {days > 1 ? (
        <p className="m-0 mb-4 text-lg leading-snug font-bold tabular-nums text-[var(--color-text-primary)]">
          {takeaway(data.slice(0, -1), metric)}
        </p>
      ) : null}
      {isMonth ? (
        <MonthGrid key={metric} data={data} metric={metric} onRead={setRead} />
      ) : (
        <Bars key={days} bars={bars} metric={metric} onRead={setRead} />
      )}
      <p role="status" className="m-0 mt-3 text-xs tabular-nums text-[var(--color-text-secondary)]">
        {reading}
      </p>
    </div>
  );
}
