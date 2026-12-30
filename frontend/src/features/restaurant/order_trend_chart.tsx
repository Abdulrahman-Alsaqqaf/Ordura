import { type CSSProperties, type KeyboardEvent, type PointerEvent, type SVGProps, useCallback, useState } from "react";
import type { OrderTrendPointDTO } from "@/api/api_types";
import { Skeleton } from "@/components/ui/skeleton";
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

const HEIGHT = 280;
/** How long the line takes to draw itself; numbers appear as it reaches them. */
const DRAW_MS = 1500;
const PAD = { top: 46, right: 26, bottom: 34, left: 40 };
const BASE_Y = HEIGHT - PAD.bottom;

/** The real width of the drawing, so text in it is never stretched; null until it is known. */
function use_width(): readonly [number | null, (node: HTMLDivElement | null) => (() => void) | undefined] {
  const [width, setWidth] = useState<number | null>(null);
  const ref = useCallback((node: HTMLDivElement | null) => {
    if (!node) return undefined;
    setWidth(node.clientWidth || 640);
    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(() => setWidth(node.clientWidth || 640));
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return [width, ref];
}

/** A round top for the axis that splits into three even steps: 30, 45, 150,000. */
function axis_top(peak: number): number {
  const rough = peak / 3;
  const power = 10 ** Math.floor(Math.log10(Math.max(rough, 1)));
  const step = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((unit) => unit * power >= rough && (power >= 10 || unit % 1 === 0));
  return (step ?? 10) * power * 3;
}

interface Point {
  readonly x: number;
  readonly y: number;
}

/** A soft line that never rises above or dips below the days it joins (monotone cubic). */
function smooth_path(points: readonly Point[]): string {
  const first = points[0];
  if (!first) return "";
  const slopes = points.slice(1).map((to, i) => (to.y - points[i]!.y) / (to.x - points[i]!.x));
  const tangents = points.map((_, i) => {
    const before = slopes[i - 1] ?? slopes[i] ?? 0;
    const after = slopes[i] ?? before;
    return before * after <= 0 ? 0 : (2 * before * after) / (before + after);
  });
  let path = `M${first.x.toFixed(1)},${first.y.toFixed(1)}`;
  for (let i = 1; i < points.length; i++) {
    const from = points[i - 1]!;
    const to = points[i]!;
    const third = (to.x - from.x) / 3;
    path += `C${(from.x + third).toFixed(1)},${(from.y + tangents[i - 1]! * third).toFixed(1)} ${(to.x - third).toFixed(1)},${(to.y - tangents[i]! * third).toFixed(1)} ${to.x.toFixed(1)},${to.y.toFixed(1)}`;
  }
  return path;
}

/** When the pen gets to each point, as a share of the way. */
function arrival_shares(points: readonly Point[]): readonly number[] {
  let way = 0;
  const ways = points.map((point, i) => {
    const from = points[i - 1];
    way += from ? Math.hypot(point.x - from.x, point.y - from.y) : 0;
    return way;
  });
  return ways.map((passed) => (way > 0 ? passed / way : 0));
}

const move_to = (x: number, y: number): CSSProperties => ({ transform: `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)` });
const wait = (ms: number) => ({ animationDelay: `${Math.round(ms)}ms` }) satisfies CSSProperties;

/** `d` as a style too: browsers that can animate it glide between filters. */
const path_props = (d: string) => ({ d, style: { d: `path("${d}")` } }) as SVGProps<SVGPathElement>;

/** From the first order to the current hour; hours that have not happened are not shown. */
function hours_so_far(data: readonly OrderTrendPointDTO[]): readonly OrderTrendPointDTO[] {
  const first = data.findIndex((point) => point.orders_count > 0);
  if (first === -1) return [];
  const lastWithOrders = data.reduce((last, point, hour) => (point.orders_count > 0 ? hour : last), first);
  return data.slice(first, Math.max(yemen_hour_now(), lastWithOrders) + 1);
}

function point_name(point: OrderTrendPointDTO, days: number): string {
  return days === 1
    ? `الساعة ${hour_ar(Number(point.bucket_label.slice(0, 2)))}`
    : FULL_DAY.format(day_date(point.bucket_label));
}

/** Orders or sales as one line: the days that ended, then a dashed step to what today should reach. */
export function OrderTrendChart({ data, loading = false, days, metric = "orders", expectedToday }: OrderTrendChartProps) {
  const [measured, widthRef] = use_width();
  const width = measured ?? 640;
  const [active, setActive] = useState<number | null>(null);
  if (loading) return <Skeleton className="h-[310px] w-full rounded-[var(--primitive-radius-lg)]" />;

  const shown = days === 1 ? hours_so_far(data) : data;
  const today = data[data.length - 1];
  if (!today || shown.length === 0) {
    return (
      <p className="m-0 py-24 text-center text-sm text-[var(--color-text-secondary)]">
        {expectedToday
          ? `لم يصل طلب اليوم بعد، ونتوقع نحو ${count_ar(expectedToday, ORDER_FORMS)}.`
          : "لم يصل طلب اليوم بعد."}
      </p>
    );
  }

  const expected = days > 1 && metric === "orders" ? expectedToday : undefined;
  const values = shown.map((point) => metric_value(point, metric));
  // Today is still going: joined to the line it would look like sales collapsed.
  const finished = days > 1 ? values.slice(0, -1) : values;
  const top = axis_top(Math.max(...values, expected ?? 0, 3));
  const x_of = (index: number) =>
    shown.length === 1
      ? width / 2
      : PAD.left + (index / (shown.length - 1)) * (width - PAD.left - PAD.right);
  const y_of = (value: number) => BASE_Y - (value / top) * (BASE_Y - PAD.top);

  const line = finished.map((value, index) => ({ x: x_of(index), y: y_of(value) }));
  const linePath = smooth_path(line);
  const last = line[line.length - 1];
  const todayX = x_of(shown.length - 1);
  const highest = finished.indexOf(Math.max(...finished));
  const lowest = finished.indexOf(Math.min(...finished));
  const labelled = finished.length <= 8 ? finished.map((_, index) => index) : [highest, lowest];
  const mean = finished.reduce((sum, value) => sum + value, 0) / Math.max(finished.length, 1);

  const names = Math.max(2, Math.floor((width - PAD.left - PAD.right) / (days > 7 ? 74 : 58)));
  const every = Math.max(1, Math.ceil(shown.length / names));
  const name_of = (index: number): string => {
    const point = shown[index]!;
    if (days === 1) return hour_ar(Number(point.bucket_label.slice(0, 2)));
    if (index === shown.length - 1) return "اليوم";
    const date = day_date(point.bucket_label);
    return days <= 7 ? WEEKDAYS[weekday_index(date)]! : SHORT_DAY.format(date);
  };

  const sentence = days > 1 ? (takeaway(data.slice(0, -1), metric) ?? "لا طلبات في الأيام السابقة") : null;
  const arrivals = arrival_shares(line);

  const activeIndex = active !== null && active < shown.length ? active : null;
  const activePoint = activeIndex === null ? null : shown[activeIndex]!;

  const follow = (event: PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const share = (event.clientX - box.left - PAD.left) / (width - PAD.left - PAD.right);
    setActive(Math.min(Math.max(Math.round(share * (shown.length - 1)), 0), shown.length - 1));
  };
  const step = (event: KeyboardEvent<SVGSVGElement>) => {
    const move = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (move === 0) return;
    event.preventDefault();
    setActive(Math.min(Math.max((activeIndex ?? shown.length - 1) + move, 0), shown.length - 1));
  };

  return (
    <div data-testid="order-trend-chart">
      {sentence ? (
        <p
          key={sentence}
          className="animate-ordura-fade-in m-0 mb-2 text-lg leading-snug font-bold tabular-nums text-[var(--color-text-primary)]"
        >
          {sentence}
        </p>
      ) : null}

      <div ref={widthRef} dir="ltr" className="relative" style={{ minHeight: HEIGHT }}>
        {measured === null ? null : (
        <svg
          key={days}
          width="100%"
          height={HEIGHT}
          viewBox={`0 0 ${width} ${HEIGHT}`}
          role="img"
          tabIndex={0}
          aria-label="رسم خطي، تنقّل بين الأيام بسهمي اليمين واليسار"
          className="trend-line block touch-pan-y overflow-visible rounded-[var(--primitive-radius-sm)]"
          onPointerMove={follow}
          onPointerDown={follow}
          onPointerLeave={() => setActive(null)}
          onKeyDown={step}
          onBlur={() => setActive(null)}
        >
          {[0, 1, 2, 3].map((part) => (
            <g key={part}>
              <line x1={PAD.left} x2={width - PAD.right} y1={y_of((top / 3) * part)} y2={y_of((top / 3) * part)} className="trend-grid" />
              <text x={PAD.left - 10} y={y_of((top / 3) * part) + 4} textAnchor="end" className="trend-axis">
                {short_value((top / 3) * part, metric)}
              </text>
            </g>
          ))}

          {days > 1 && finished.length > 8 ? (
            <g className="trend-glide" style={move_to(0, y_of(mean))}>
              <line x1={PAD.left} x2={width - PAD.right} className="trend-mean trend-late" />
            </g>
          ) : null}

          {line.length > 1 ? (
            <>
              <path
                {...path_props(`${linePath}L${last!.x.toFixed(1)},${BASE_Y}L${line[0]!.x.toFixed(1)},${BASE_Y}Z`)}
                className="trend-area"
              />
              <path {...path_props(linePath)} pathLength={1} className="trend-path" />
              <circle r="5.5" className="trend-pen" style={{ offsetPath: `path("${linePath}")` }} />
            </>
          ) : null}

          {expected && last ? (
            <g className="trend-late">
              <line x1={last.x} y1={last.y} x2={todayX} y2={y_of(expected)} className="trend-expected" />
              <circle cx={todayX} cy={y_of(expected)} r="5" className="trend-pulse" />
              <circle cx={todayX} cy={y_of(expected)} r="5" className="trend-hollow" />
              <text x={todayX} y={y_of(expected) + (y_of(expected) > last.y ? 24 : -13)} textAnchor="middle" className="trend-value">
                {short_value(expected, metric)}
              </text>
            </g>
          ) : null}

          {labelled.map((index) => {
            const isMonth = finished.length > 8;
            const below = isMonth && index === lowest && lowest !== highest;
            return (
              <g key={index} className="trend-glide" style={move_to(line[index]!.x, line[index]!.y)}>
                <g className="trend-mark" style={wait(arrivals[index]! * DRAW_MS)}>
                  <circle r="4.5" className={isMonth && index === highest ? "trend-dot trend-best" : "trend-dot"} />
                  <text y={below ? 22 : -13} textAnchor="middle" className="trend-value">
                    {short_value(finished[index]!, metric)}
                  </text>
                  {isMonth && days > 1 && index === highest ? (
                    <text y={-30} textAnchor="middle" direction="rtl" className="trend-axis">
                      {WEEKDAYS[weekday_index(day_date(shown[index]!.bucket_label))]}
                    </text>
                  ) : null}
                </g>
              </g>
            );
          })}

          {shown.map((point, index) =>
            (shown.length - 1 - index) % every === 0 ? (
              <text key={point.bucket_label} x={x_of(index)} y={HEIGHT - 8} textAnchor="middle" direction="rtl" className="trend-axis">
                {name_of(index)}
              </text>
            ) : null,
          )}

          {activeIndex !== null ? (
            <g pointerEvents="none">
              <g className="trend-follow" style={move_to(x_of(activeIndex), 0)}>
                <line y1={PAD.top - 12} y2={BASE_Y} className="trend-cursor" />
              </g>
              <circle r="6.5" className="trend-dot trend-follow" style={move_to(x_of(activeIndex), y_of(values[activeIndex]!))} />
            </g>
          ) : null}
        </svg>
        )}

        {activePoint && activeIndex !== null ? (
          <div
            dir="rtl"
            className="trend-follow pointer-events-none absolute top-0 left-0 z-10 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-default)] bg-[var(--color-bg-elevated)] px-3 py-2 text-xs whitespace-nowrap shadow-[var(--elevation-popover)]"
            style={{
              transform:
                x_of(activeIndex) > width / 2
                  ? `translateX(calc(${x_of(activeIndex) - 14}px - 100%))`
                  : `translateX(calc(${x_of(activeIndex) + 14}px - 0%))`,
            }}
          >
            <p className="m-0 text-[var(--color-text-secondary)]">{point_name(activePoint, days)}</p>
            <p className="m-0 mt-0.5 text-sm font-bold tabular-nums text-[var(--color-text-primary)]">
              {orders_text(activePoint.orders_count)}
            </p>
            <p className="m-0 mt-0.5 tabular-nums text-[var(--color-text-primary)]">
              {format_money(activePoint.revenue_yer, { currency: "YER" })}
            </p>
          </div>
        ) : null}
      </div>

      <p role="status" className="sr-only">
        {activePoint
          ? `${point_name(activePoint, days)}: ${orders_text(activePoint.orders_count)}، مبيعات ${format_money(activePoint.revenue_yer, { currency: "YER" })}`
          : ""}
      </p>
      {days > 1 ? (
        <p className="m-0 mt-2 flex flex-wrap items-center gap-x-5 gap-y-1 text-xs tabular-nums text-[var(--color-text-secondary)]">
          {finished.length > 8 ? (
            <span className="flex items-center gap-1.5">
              <span aria-hidden="true" className="w-5 border-t-2 border-dashed border-[var(--ordura-accent-500)]" />
              المعدل
            </span>
          ) : null}
          {expected
            ? `اليوم حتى الآن ${today.orders_count.toLocaleString("en-US")} من نحو ${count_ar(expected, ORDER_FORMS)} نتوقعها.`
            : metric === "revenue"
              ? `مبيعات اليوم حتى الآن ${format_money(today.revenue_yer, { currency: "YER" })}.`
              : `اليوم حتى الآن: ${orders_text(today.orders_count)}.`}
        </p>
      ) : null}
    </div>
  );
}
