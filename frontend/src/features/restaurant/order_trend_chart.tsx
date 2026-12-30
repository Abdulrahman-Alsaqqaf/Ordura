import { useId, useMemo, useState, useSyncExternalStore } from "react";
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

/**
 * Clean, responsive, token-driven Emerald Area Chart (pure SVG, zero heavy chart deps).
 * Follows `ui-ux-pro-max` a11y rules: keyboard focusable points, interactive hover/focus tooltip,
 * and concise screen-reader summary.
 */
export function OrderTrendChart({ data, loading = false, days }: OrderTrendChartProps) {
  const gradId = useId().replace(/:/g, "");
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

  const { maxVal, points, linePath, areaPath, tickIndices } = useMemo(() => {
    const safe = visible.length > 0 ? visible : [{ bucket_label: "—", orders_count: 0, revenue_yer: "0.000" }];
    const peak = Math.max(...safe.map((d) => d.orders_count), 1);
    const roundedMax = peak <= 4 ? 4 : Math.ceil(peak / 4) * 4;
    const stepX = safe.length > 1 ? innerW / (safe.length - 1) : 0;

    const pts = safe.map((d, i) => {
      const x = safe.length > 1 ? padStart + i * stepX : padStart + innerW / 2;
      const y = padTop + innerH - (d.orders_count / roundedMax) * innerH;
      return { x, y, item: d };
    });

    // Smooth cubic curve (Catmull-like midpoint bezier)
    let path = "";
    if (pts.length === 1) {
      path = `M ${pts[0]!.x} ${pts[0]!.y}`;
    } else {
      path = `M ${pts[0]!.x.toFixed(1)} ${pts[0]!.y.toFixed(1)}`;
      for (let i = 0; i < pts.length - 1; i++) {
        const curr = pts[i]!;
        const next = pts[i + 1]!;
        const cx = ((curr.x + next.x) / 2).toFixed(1);
        path += ` C ${cx} ${curr.y.toFixed(1)}, ${cx} ${next.y.toFixed(1)}, ${next.x.toFixed(1)} ${next.y.toFixed(1)}`;
      }
    }

    const baseLineY = (padTop + innerH).toFixed(1);
    const area = `${path} L ${pts[pts.length - 1]!.x.toFixed(1)} ${baseLineY} L ${pts[0]!.x.toFixed(1)} ${baseLineY} Z`;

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
      linePath: path,
      areaPath: area,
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
          aria-label={`منحنى حركة الطلبات خلال ${days === 1 ? "اليوم" : (days === 7 ? "آخر 7 أيام" : `آخر ${days} يومًا`)} بإجمالي ${totalInChart} طلبًا${peakPoint ? `، وأعلى قيمة ${peakPoint.orders_count} طلبًا` : ""}`}
          className="h-[220px] w-full overflow-visible"
          onMouseLeave={() => setActiveIndex(null)}
        >
          <defs>
            <linearGradient id={gradId} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" stopColor="var(--color-action-primary)" stopOpacity="0.24" />
              <stop offset="100%" stopColor="var(--color-action-primary)" stopOpacity="0.01" />
            </linearGradient>
          </defs>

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
                  strokeDasharray={ratio === 0 ? undefined : "3 4"}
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

          <path d={areaPath} className="animate-ordura-fade-in" fill={`url(#${gradId})`} />
          <path
            d={linePath}
            pathLength={1}
            className="animate-ordura-draw"
            fill="none"
            stroke="var(--color-action-primary)"
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          />

          {activePoint ? (
            <>
              <line
                x1={activePoint.x}
                x2={activePoint.x}
                y1={padTop}
                y2={padTop + innerH}
                stroke="var(--color-border-brand)"
                strokeWidth="1"
                strokeDasharray="3 3"
              />
              <circle
                cx={activePoint.x}
                cy={activePoint.y}
                r="5"
                fill="var(--color-bg-surface)"
                stroke="var(--color-action-primary)"
                strokeWidth="2.5"
              />
            </>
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
            const zoneW = points.length > 1 ? innerW / (points.length - 1) : innerW;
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
        <p className="m-0 text-xs tabular-nums text-[var(--color-text-secondary)]">
          {`اليوم حتى الآن: ${today.orders_count.toLocaleString("en-US")} (لم يكتمل بعد)`}
        </p>
      ) : null}

      <p className="sr-only">
        ملخص الحركة: إجمالي {totalInChart} طلبًا خلال {days === 1 ? "اليوم" : (days === 7 ? "آخر 7 أيام" : `آخر ${days} يومًا`)}.
        {peakPoint ? ` أعلى نقطة: ${peakPoint.orders_count} طلبًا في ${peakPoint.bucket_label}.` : ""}
      </p>
    </div>
  );
}
