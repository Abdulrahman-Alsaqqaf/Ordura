import { useMemo, useState, useSyncExternalStore } from "react";
import type { OrderTrendPointDTO } from "@/api/api_types";
import { Skeleton } from "@/components/ui/skeleton";
import { format_money } from "@/lib/format_money";
import { count_ar, ORDER_FORMS } from "@/lib/plural_ar";

export interface OrderTrendChartProps {
  readonly data: readonly OrderTrendPointDTO[];
  readonly loading?: boolean;
  readonly days: number;
  readonly metric?: TrendMetric;
  /** Orders the forecast expects by the end of today. */
  readonly expectedToday?: number | undefined;
}

export type TrendMetric = "orders" | "revenue";

function metric_value(point: OrderTrendPointDTO, metric: TrendMetric): number {
  return metric === "orders" ? point.orders_count : Number(point.revenue_yer);
}

/** A round top for the axis that splits into four even steps: 28, 44, 200,000. */
function axis_max(peak: number): number {
  if (peak <= 4) return 4;
  const unit = peak <= 100 ? 1 : 10 ** (Math.floor(Math.log10(peak / 4)) - 1) * 5;
  return Math.ceil(peak / 4 / unit) * 4 * unit;
}

/** 150,000 on the axis reads "150 ألف", which fits beside the bars. */
function axis_label(value: number, metric: TrendMetric): string {
  return metric === "revenue" && value >= 1000 ? `${(value / 1000).toLocaleString("en-US")} ألف` : value.toLocaleString("en-US");
}

function short_bucket_label(label: string, days: number): string {
  if (days === 1) {
    return label.slice(0, 5);
  }
  const match = /^\d{4}-(\d{2})-(\d{2})$/.exec(label);
  if (match) {
    return `${match[2]}/${match[1]}`;
  }
  return label;
}

const PHONE_QUERY = "(width < 40rem)";

function use_is_phone(): boolean {
  return useSyncExternalStore(
    (notify) => {
      const query = window.matchMedia?.(PHONE_QUERY);
      query?.addEventListener?.("change", notify);
      return () => query?.removeEventListener?.("change", notify);
    },
    () => window.matchMedia?.(PHONE_QUERY)?.matches ?? false,
  );
}

/** Friday is the day off in Sanaa and trades differently, so it carries its own colour. */
function is_friday(label: string): boolean {
  return new Date(`${label}T12:00:00Z`).getUTCDay() === 5;
}

/** Current hour in Yemen (UTC+3, no DST). */
function yemen_hour_now(): number {
  return (new Date().getUTCHours() + 3) % 24;
}

/**
 * The series always ends with today, which is still in progress: drawing it (or the hours that
 * have not happened yet) makes the curve look like sales collapsed.
 */
function completed_buckets(
  data: readonly OrderTrendPointDTO[],
  days: number,
): readonly OrderTrendPointDTO[] {
  if (days > 1) return data.slice(0, -1);
  const lastWithOrders = data.reduce((last, d, i) => (d.orders_count > 0 ? i : last), -1);
  return data.slice(0, Math.max(yemen_hour_now(), lastWithOrders) + 1);
}

/** Orders per day (or per hour today) as plain SVG bars, with hover and keyboard readout. */
export function OrderTrendChart({
  data,
  loading = false,
  days,
  metric = "orders",
  expectedToday,
}: OrderTrendChartProps) {
  const visible = useMemo(() => completed_buckets(data, days), [data, days]);
  const today = days > 1 ? data[data.length - 1] : undefined;
  const [activeIndex, setActiveIndex] = useState<number | null>(null);

  // Narrower drawing on phones, so the curve fills the card and the labels stay readable.
  const chartWidth = use_is_phone() ? 340 : 640;
  const chartHeight = 220;
  const padTop = 18;
  const padBottom = 30;
  const padStart = 52;
  const padEnd = 16;
  const innerW = chartWidth - padStart - padEnd;
  const innerH = chartHeight - padTop - padBottom;

  const expected = metric === "orders" && today ? expectedToday : undefined;
  const { maxVal, points, barWidth, tickIndices, todayX, y_of } = useMemo(() => {
    const safe = visible.length > 0 ? visible : [{ bucket_label: "—", orders_count: 0, revenue_yer: "0.000" }];
    const todayValue = today ? metric_value(today, metric) : 0;
    const roundedMax = axis_max(Math.max(...safe.map((d) => metric_value(d, metric)), todayValue, expected ?? 0, 1));
    const y_of = (value: number) => padTop + innerH - (value / roundedMax) * innerH;
    // Today keeps its own place after the finished days.
    const slot = innerW / (safe.length + (today ? 1 : 0));
    const pts = safe.map((d, i) => ({
      x: padStart + slot * (i + 0.5),
      y: y_of(metric_value(d, metric)),
      item: d,
    }));

    const desiredTicks = Math.min(safe.length, 6);
    const ticks: number[] = [];
    if (desiredTicks <= 1) {
      ticks.push(0);
    } else {
      for (let t = 0; t < desiredTicks; t++) {
        ticks.push(Math.round((t * (safe.length - 1)) / (desiredTicks - 1)));
      }
    }

    return {
      maxVal: roundedMax,
      points: pts,
      barWidth: Math.min(slot * 0.72, 44),
      tickIndices: Array.from(new Set(ticks)),
      todayX: padStart + slot * (safe.length + 0.5),
      y_of,
    };
  }, [visible, innerH, innerW, metric, today, expected]);

  if (loading) {
    return <Skeleton className="h-[220px] w-full rounded-[var(--primitive-radius-lg)]" />;
  }

  const totalInChart = data.reduce((sum, d) => sum + d.orders_count, 0);
  const peakPoint = visible.reduce<OrderTrendPointDTO | null>(
    (best, curr) => (!best || curr.orders_count > best.orders_count ? curr : best),
    null,
  );
  const activePoint = activeIndex !== null ? points[activeIndex] : null;
  const gridSteps = [0, 0.25, 0.5, 0.75, 1];

  return (
    <div className="space-y-3" data-testid="order-trend-chart">
      <div className="relative" dir="ltr">
        {activePoint ? (
          <div
            role="status"
            dir="rtl"
            style={{
              left: `${Math.min(Math.max((activePoint.x / chartWidth) * 100, 14), 86)}%`,
            }}
            className="pointer-events-none absolute top-0 z-10 -translate-x-1/2 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-default)] bg-[var(--color-bg-elevated)] px-2.5 py-1.5 text-xs shadow-[var(--elevation-popover)]"
          >
            <p className="m-0 font-mono text-[11px] font-semibold text-[var(--color-text-secondary)]">
              {short_bucket_label(activePoint.item.bucket_label, days)}
            </p>
            <p className="m-0 font-bold tabular-nums text-[var(--color-text-primary)]">
              {count_ar(activePoint.item.orders_count, ORDER_FORMS)}
            </p>
            <p className="m-0 tabular-nums text-[11px] text-[var(--color-text-brand)]">
              {format_money(activePoint.item.revenue_yer, { currency: "YER" })}
            </p>
          </div>
        ) : null}

        {days === 1 && totalInChart === 0 ? (
          <p
            dir="rtl"
            className="absolute inset-x-0 top-[38%] m-0 text-center text-sm text-[var(--color-text-secondary)]"
          >
            {expectedToday
              ? `لم يصل طلب اليوم بعد، ونتوقع نحو ${count_ar(expectedToday, ORDER_FORMS)}.`
              : "لم يصل طلب اليوم بعد."}
          </p>
        ) : null}

        <svg
          viewBox={`0 0 ${chartWidth} ${chartHeight}`}
          role="img"
          aria-label={`حركة الطلبات خلال ${days === 1 ? "اليوم" : (days === 7 ? "آخر 7 أيام" : `آخر ${days} يومًا`)} بإجمالي ${totalInChart} طلبًا${peakPoint ? `، وأعلى قيمة ${peakPoint.orders_count} طلبًا` : ""}`}
          className="h-[220px] w-full overflow-visible"
          onMouseLeave={() => setActiveIndex(null)}
        >
          {gridSteps.map((ratio) => {
            const y = padTop + innerH - ratio * innerH;
            const val = Math.round(ratio * maxVal);
            return (
              <g key={ratio}>
                <line
                  x1={padStart}
                  x2={chartWidth - padEnd}
                  y1={y}
                  y2={y}
                  stroke="var(--color-border-subtle)"
                  strokeWidth="1"
                />
                <text
                  x={padStart - 8}
                  y={y + 4}
                  textAnchor="end"
                  fill="var(--color-text-muted)"
                  fontSize="10"
                  className="tabular-nums font-mono"
                >
                  {axis_label(val, metric)}
                </text>
              </g>
            );
          })}

          {points.map((pt, idx) => (
            <rect
              key={`bar-${pt.item.bucket_label}-${idx}`}
              x={pt.x - barWidth / 2}
              y={pt.y}
              width={barWidth}
              height={padTop + innerH - pt.y}
              rx="1.5"
              className="trend-bar animate-ordura-rise"
              style={{ transformOrigin: `0 ${padTop + innerH}px`, animationDelay: `${idx * 8}ms` }}
              fill={
                days > 1 && is_friday(pt.item.bucket_label)
                  ? "var(--ordura-accent-500)"
                  : "var(--color-action-primary)"
              }
              opacity={activeIndex === null || activeIndex === idx ? 1 : 0.45}
            />
          ))}

          {today ? (
            <g data-testid="today-bar">
              {expected ? (
                <rect
                  x={todayX - barWidth / 2}
                  y={y_of(expected)}
                  width={barWidth}
                  height={padTop + innerH - y_of(expected)}
                  rx="1.5"
                  fill="none"
                  stroke="var(--color-action-primary)"
                  strokeWidth="1.25"
                  strokeDasharray="3 2.5"
                  className="animate-ordura-fade-in"
                />
              ) : null}
              <rect
                x={todayX - barWidth / 2}
                y={y_of(metric_value(today, metric))}
                width={barWidth}
                height={padTop + innerH - y_of(metric_value(today, metric))}
                rx="1.5"
                fill="var(--color-action-primary)"
                opacity="0.55"
                className="trend-bar animate-ordura-rise"
                style={{ transformOrigin: `0 ${padTop + innerH}px`, animationDelay: "260ms" }}
              />
            </g>
          ) : null}

          {tickIndices.map((idx) => {
            const pt = points[idx];
            if (!pt) return null;
            return (
              <text
                key={`tick-${idx}`}
                x={pt.x}
                y={chartHeight - 8}
                textAnchor="middle"
                fill="var(--color-text-muted)"
                fontSize="10"
                className="font-mono"
              >
                {short_bucket_label(pt.item.bucket_label, days)}
              </text>
            );
          })}

          {/* Invisible hit zones for smooth hover & keyboard focus */}
          {points.map((pt, idx) => {
            const zoneW = innerW / (points.length + (today ? 1 : 0));
            return (
              <rect
                key={`hit-${pt.item.bucket_label}-${idx}`}
                x={pt.x - zoneW / 2}
                y={padTop}
                width={Math.max(zoneW, 8)}
                height={innerH}
                fill="transparent"
                tabIndex={0}
                aria-label={`${short_bucket_label(pt.item.bucket_label, days)}: ${pt.item.orders_count} طلب`}
                className="cursor-pointer outline-none"
                onMouseEnter={() => setActiveIndex(idx)}
                onFocus={() => setActiveIndex(idx)}
                onBlur={() => setActiveIndex(null)}
              />
            );
          })}
        </svg>
      </div>

      {today ? (
        <p className="m-0 flex flex-wrap items-center gap-x-5 gap-y-1 text-xs tabular-nums text-[var(--color-text-secondary)]">
          <span className="flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className="size-2.5 rounded-[2px] border border-dashed border-[var(--color-action-primary)]"
            />
            {metric === "revenue"
              ? `اليوم حتى الآن: ${format_money(today.revenue_yer, { currency: "YER" })}`
              : expected
                ? `اليوم حتى الآن: ${today.orders_count.toLocaleString("en-US")} من نحو ${count_ar(expected, ORDER_FORMS)} نتوقعها`
                : `اليوم حتى الآن: ${today.orders_count.toLocaleString("en-US")} (لم يكتمل بعد)`}
          </span>
          <span className="flex items-center gap-1.5">
            <span aria-hidden="true" className="size-2 rounded-[2px] bg-[var(--ordura-accent-500)]" />
            أيام الجمعة
          </span>
        </p>
      ) : null}

      <p className="sr-only">
        ملخص الحركة: إجمالي {totalInChart} طلبًا خلال {days === 1 ? "اليوم" : (days === 7 ? "آخر 7 أيام" : `آخر ${days} يومًا`)}.
        {peakPoint ? ` أعلى نقطة: ${peakPoint.orders_count} طلبًا في ${peakPoint.bucket_label}.` : ""}
      </p>
    </div>
  );
}
