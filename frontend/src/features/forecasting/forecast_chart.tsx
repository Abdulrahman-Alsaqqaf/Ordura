import { useEffect, useRef, useState } from "react";
import type { OrdersForecast } from "@/api/api_client";
import { format_forecast_day } from "./forecast_format";

const H = 260;
const PAD = { top: 14, bottom: 28, start: 34, end: 10 };

export interface ForecastChartPoint {
  readonly date: string;
  readonly actual: number | null;
  readonly predicted: number;
  readonly low: number | null;
  readonly high: number | null;
}

/** Past days (predicted before the model saw them) followed by the coming days. */
export function forecast_chart_points(forecast: OrdersForecast, pastDays: number): readonly ForecastChartPoint[] {
  return [
    ...(forecast.backtest ?? []).slice(-pastDays).map((d) => ({ ...d, low: null, high: null })),
    ...forecast.days.map((d) => ({ date: d.date, actual: null, predicted: d.expected, low: d.low, high: d.high })),
  ];
}

export function ForecastChart({ points }: { readonly points: readonly ForecastChartPoint[] }) {
  const [active, setActive] = useState<number | null>(null);
  const frame = useRef<HTMLDivElement>(null);
  const [W, setWidth] = useState(720);
  // Drawn at its real width, so the text stays readable on a phone.
  useEffect(() => {
    if (!frame.current || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry && entry.contentRect.width > 0) setWidth(Math.round(entry.contentRect.width));
    });
    observer.observe(frame.current);
    return () => observer.disconnect();
  }, []);
  const peak = Math.max(4, ...points.flatMap((p) => [p.actual ?? 0, p.predicted, p.high ?? 0]));
  const step = [1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000].find((s) => peak / s <= 5) ?? peak;
  const top = Math.ceil(peak / step) * step;
  const x = (i: number) => PAD.start + (i * (W - PAD.start - PAD.end)) / Math.max(1, points.length - 1);
  const y = (v: number) => PAD.top + (1 - v / top) * (H - PAD.top - PAD.bottom);
  const line = (values: readonly (readonly [number, number])[]) =>
    values.map(([i, v], n) => `${n ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join(" ");
  const actual = points.flatMap((p, i) => (p.actual === null ? [] : [[i, p.actual] as const]));
  const future = points.flatMap((p, i) => (p.low === null || p.high === null ? [] : [{ i, low: p.low, high: p.high }]));
  const firstFuture = future[0]?.i ?? points.length;
  const band = future.length
    ? `${line(future.map((p) => [p.i, p.high] as const))} ${line([...future].reverse().map((p) => [p.i, p.low] as const)).replace("M", "L")} Z`
    : "";
  const ticks = points.map((_, i) => i).filter((i) => (points.length - 1 - i) % Math.ceil(points.length / (W < 480 ? 4 : 7)) === 0);
  const point = active === null ? undefined : points[active];
  const move = (delta: number) =>
    setActive((i) => Math.min(points.length - 1, Math.max(0, (i ?? firstFuture) + delta)));

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-x-5 gap-y-1 text-xs text-[var(--color-text-secondary)]">
        <span className="inline-flex items-center gap-2">
          <svg width="20" height="4" aria-hidden="true"><path d="M0 2H20" stroke="var(--color-action-primary)" strokeWidth="2.5" /></svg>
          ما وصل فعلًا
        </span>
        <span className="inline-flex items-center gap-2">
          <svg width="20" height="4" aria-hidden="true"><path d="M0 2H20" stroke="var(--color-action-accent)" strokeWidth="2.5" strokeDasharray="5 3" /></svg>
          ما توقعناه
        </span>
        <span className="inline-flex items-center gap-2">
          <span aria-hidden="true" className="h-3 w-5 rounded-sm bg-[var(--color-action-accent)] opacity-20" />
          أقل وأكثر عدد نتوقعه للأيام القادمة
        </span>
      </div>
      <div ref={frame} className="relative" dir="ltr">
        {point && active !== null ? (
          <div
            dir="rtl"
            role="status"
            style={{ left: `${Math.min(82, Math.max(18, (x(active) / W) * 100))}%` }}
            className="pointer-events-none absolute top-0 z-10 -translate-x-1/2 whitespace-nowrap rounded-[var(--primitive-radius-md)] border border-[var(--color-border-default)] bg-[var(--color-bg-elevated)] px-3 py-2 text-xs shadow-[var(--elevation-popover)]"
          >
            <p className="m-0 text-[var(--color-text-secondary)]">{format_forecast_day(point.date)}</p>
            {point.actual !== null ? <p className="m-0 font-bold">وصل {point.actual}</p> : null}
            <p className="m-0 font-bold">توقعنا {point.predicted}</p>
            {point.low !== null ? <p className="m-0">من {point.low} إلى {point.high}</p> : null}
          </div>
        ) : null}
        <svg
          viewBox={`0 0 ${W} ${H}`}
          role="img"
          tabIndex={0}
          aria-label="الطلبات الفعلية مقابل التوقع لكل يوم، ثم توقع الأيام السبعة القادمة. استخدم السهمين للتنقل بين الأيام."
          className="block h-auto w-full rounded-sm outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)]"
          onKeyDown={(e) => {
            if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
            e.preventDefault();
            move(e.key === "ArrowRight" ? 1 : -1);
          }}
          onBlur={() => setActive(null)}
          onPointerLeave={() => setActive(null)}
          onPointerMove={(e) => {
            const box = e.currentTarget.getBoundingClientRect();
            const at = ((e.clientX - box.left) / box.width) * W;
            const i = Math.round(((at - PAD.start) / (W - PAD.start - PAD.end)) * (points.length - 1));
            setActive(Math.min(points.length - 1, Math.max(0, i)));
          }}
        >
          {Array.from({ length: Math.round(top / step) + 1 }, (_, n) => n * step).map((v) => (
            <g key={v}>
              <line x1={PAD.start} x2={W - PAD.end} y1={y(v)} y2={y(v)} stroke="var(--color-border-subtle)" />
              <text x={PAD.start - 8} y={y(v) + 4} textAnchor="end" fontSize="12" fill="var(--color-text-muted)">{v}</text>
            </g>
          ))}
          {future.length ? (
            <>
              <rect x={x(firstFuture - 0.5)} y={PAD.top} width={W - PAD.end - x(firstFuture - 0.5)} height={H - PAD.top - PAD.bottom} fill="var(--color-bg-subtle)" />
              <path d={band} fill="var(--color-action-accent)" opacity="0.2" />
            </>
          ) : null}
          <path d={line(actual)} pathLength={1} className="animate-ordura-draw" fill="none" stroke="var(--color-action-primary)" strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round" />
          <path d={line(points.map((p, i) => [i, p.predicted] as const))} fill="none" stroke="var(--color-action-accent)" strokeWidth="2" strokeDasharray="5 4" strokeLinejoin="round" />
          {ticks.map((i) => (
            <text key={i} x={x(i)} y={H - 8} textAnchor={i === points.length - 1 ? "end" : "middle"} fontSize="12" fill="var(--color-text-muted)">
              {`${Number(points[i]!.date.slice(8))}/${Number(points[i]!.date.slice(5, 7))}`}
            </text>
          ))}
          {point && active !== null ? (
            <>
              <line x1={x(active)} x2={x(active)} y1={PAD.top} y2={H - PAD.bottom} stroke="var(--color-text-muted)" />
              <circle cx={x(active)} cy={y(point.predicted)} r="4.5" fill="var(--color-action-accent)" stroke="var(--color-bg-surface)" strokeWidth="2" />
              {point.actual !== null ? <circle cx={x(active)} cy={y(point.actual)} r="4.5" fill="var(--color-action-primary)" stroke="var(--color-bg-surface)" strokeWidth="2" /> : null}
            </>
          ) : null}
        </svg>
      </div>
    </div>
  );
}
