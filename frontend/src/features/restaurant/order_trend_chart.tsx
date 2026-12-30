import { useMemo, useState, useSyncExternalStore } from "react";
import type { OrderTrendPointDTO } from "@/api/api_types";
import { Skeleton } from "@/components/ui/skeleton";
import { format_money } from "@/lib/format_money";

export interface OrderTrendChartProps {
  readonly data: readonly OrderTrendPointDTO[];
  readonly loading?: boolean;
  readonly days: number;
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
export function OrderTrendChart({ data, loading = false, days }: OrderTrendChartProps) {
  const visible = useMemo(() => completed_buckets(data, days), [data, days]);
  const today = days > 1 ? data[data.length - 1] : undefined;
  const [activeIndex, setActiveIndex] = useState<number | null>(null);

  // Narrower drawing on phones, so the curve fills the card and the labels stay readable.
  const chartWidth = use_is_phone() ? 340 : 640;
  const chartHeight = 220;
  const padTop = 18;
  const padBottom = 30;
  const padStart = 40;
  const padEnd = 16;
  const innerW = chartWidth - padStart - padEnd;
  const innerH = chartHeight - padTop - padBottom;

  const { maxVal, points, barWidth, tickIndices } = useMemo(() => {
    const safe = visible.length > 0 ? visible : [{ bucket_label: "—", orders_count: 0, revenue_yer: "0.000" }];
    const peak = Math.max(...safe.map((d) => d.orders_count), 1);
    const roundedMax = peak <= 4 ? 4 : Math.ceil(peak / 4) * 4;
    const slot = innerW / safe.length;
    const pts = safe.map((d, i) => ({
      x: padStart + slot * (i + 0.5),
      y: padTop + innerH - (d.orders_count / roundedMax) * innerH,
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
    };
  }, [visible, innerH, innerW]);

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
              {activePoint.item.orders_count.toLocaleString("en-US")} طلب
            </p>
            <p className="m-0 tabular-nums text-[11px] text-[var(--color-text-brand)]">
              {format_money(activePoint.item.revenue_yer, { currency: "YER" })}
            </p>
          </div>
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
                  {val}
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
              className="animate-ordura-rise"
              style={{ transformOrigin: `0 ${padTop + innerH}px`, animationDelay: `${idx * 8}ms` }}
              fill={
                days > 1 && is_friday(pt.item.bucket_label)
                  ? "var(--ordura-accent-500)"
                  : "var(--color-action-primary)"
              }
              opacity={activeIndex === null || activeIndex === idx ? 1 : 0.45}
            />
          ))}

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
            const zoneW = innerW / points.length;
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
          <span>{`اليوم حتى الآن: ${today.orders_count.toLocaleString("en-US")} (لم يكتمل بعد)`}</span>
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
