import type { ActionFeedItemDTO } from "@/api/api_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { RollingNumber } from "@/components/ui/rolling_number";
import { hour_ar } from "@/lib/hour_ar";
import { use_width } from "@/lib/line_path";
import { count_ar, ORDER_FORMS } from "@/lib/plural_ar";

type Evidence = NonNullable<ActionFeedItemDTO["evidence"]>;

const H = 190;
const PAD = { top: 26, bottom: 26, side: 12 };
const TICKS = [6, 12, 18, 24];
const plain = (value: number) => Math.round(value).toLocaleString("en-US");

/** The day as two rising lines: solid for what arrived, dotted for what was expected hour by hour. */
function DayLine({ evidence }: { readonly evidence: Evidence }) {
  const [measured, widthRef] = use_width();
  const width = measured ?? 420;
  const hours = evidence.hours ?? [];
  const first = hours[0];
  const last = hours[hours.length - 1];
  if (!first || !last || evidence.at_hour == null) return null;
  const now = Math.max(evidence.at_hour, first.hour);
  const current = evidence.current ?? 0;
  const top = Math.max(last.expected, current, 1) * 1.05;
  const x = (hour: number) => PAD.side + ((hour - first.hour) * (width - 2 * PAD.side)) / (last.hour - first.hour);
  const y = (value: number) => PAD.top + (1 - value / top) * (H - PAD.top - PAD.bottom);
  const path = (points: readonly (readonly [number, number])[]) =>
    points.map(([hour, value], i) => `${i ? "L" : "M"}${x(hour).toFixed(1)},${y(value).toFixed(1)}`).join("");
  const arrived = path([
    ...hours.flatMap((point) => (point.orders == null || point.hour >= now ? [] : [[point.hour, point.orders] as const])),
    [now, current],
  ]);
  const late = x(now) > width * 0.75;

  return (
    <div>
      <div ref={widthRef} dir="ltr">
        {measured === null ? (
          <div style={{ height: H }} />
        ) : (
          <svg
            width="100%"
            height={H}
            viewBox={`0 0 ${width} ${H}`}
            role="img"
            aria-label={`وصل ${count_ar(current, ORDER_FORMS)} حتى الآن، والمتوقع نحو ${plain(evidence.usual ?? 0)}`}
            className="trend-line block"
          >
            <path d={`${arrived}L${x(now).toFixed(1)},${y(0)}L${x(first.hour)},${y(0)}Z`} className="trend-area" />
            <line x1={PAD.side} x2={width - PAD.side} y1={y(0)} y2={y(0)} className="trend-grid" />
            <line x1={x(now)} x2={x(now)} y1={PAD.top - 8} y2={y(0)} className="trend-grid" />
            <path d={path(hours.map((point) => [point.hour, point.expected] as const))} className="trend-expected today-expected" />
            <path d={arrived} pathLength={1} className="trend-path" />
            <circle r="5.5" className="trend-pen" style={{ offsetPath: `path("${arrived}")` }} />
            <g className="trend-late">
              <circle cx={x(now)} cy={y(current)} r="6.5" className="trend-dot trend-best" />
              <text x={x(now)} y={PAD.top - 13} textAnchor={late ? "end" : "middle"} className="trend-axis">الآن</text>
            </g>
            {TICKS.map((hour) => (
              <text
                key={hour}
                x={x(hour)}
                y={H - 7}
                direction="rtl"
                textAnchor={hour === first.hour ? "end" : hour === last.hour ? "start" : "middle"}
                className="trend-axis"
              >
                {hour_ar(hour % 24)}
              </text>
            ))}
          </svg>
        )}
      </div>
      <p className="m-0 mt-1 flex flex-wrap gap-x-5 gap-y-1 text-xs text-[var(--color-text-secondary)]">
        <span className="flex items-center gap-2">
          <svg width="20" height="4" aria-hidden="true"><path d="M0 2H20" className="trend-expected" style={{ strokeDasharray: "none" }} /></svg>
          ما وصلك
        </span>
        <span className="flex items-center gap-2">
          <svg width="20" height="4" aria-hidden="true"><path d="M0 2H20" className="trend-expected today-expected" /></svg>
          المتوقع
        </span>
      </p>
    </div>
  );
}

/** Today against the forecast: the count, the line of the day, and which app or dish the gap came from. */
export function TodayFigure({ evidence }: { readonly evidence: Evidence }) {
  const current = Math.round(evidence.current ?? 0);
  const words = count_ar(current, ORDER_FORMS);
  const rest = words.replace(/^[\d,.]+\s*/, "");
  const apps = evidence.apps ?? [];
  const dishes = evidence.dishes ?? [];
  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-1">
        <p className="m-0 flex items-baseline gap-2 font-bold">
          {rest === words ? null : (
            <span className="text-5xl leading-none tabular-nums"><RollingNumber value={current} format={plain} /></span>
          )}
          <span className="text-lg">{rest}</span>
        </p>
        <p className="m-0 text-sm text-[var(--color-text-secondary)]">
          المتوقع حتى الآن نحو <strong className="text-[var(--color-text-primary)]">{plain(evidence.usual ?? 0)}</strong>
        </p>
      </div>
      <DayLine evidence={evidence} />
      {apps.length > 0 ? (
        <ul className="m-0 grid list-none gap-x-5 gap-y-2 border-t border-[var(--color-border-default)] p-0 pt-3 text-sm sm:grid-cols-2">
          {apps.map((app) => (
            <li key={app.code} className="flex items-center gap-2.5">
              <PartnerMonogram code={app.code} size="sm" />
              <span className="font-semibold">{`${app.name}: ${plain(app.orders)}`}</span>
              <span className="text-xs text-[var(--color-text-secondary)]">{`المتوقع ${plain(app.expected)}`}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {dishes.length > 0 ? (
        <p className="m-0 text-sm text-[var(--color-text-secondary)]">
          {"أكثر ما طُلب اليوم: "}
          <span className="font-semibold text-[var(--color-text-primary)]">
            {dishes.map((dish) => `${dish.name} (${plain(dish.quantity ?? 0)})`).join("، ")}
          </span>
        </p>
      ) : null}
    </div>
  );
}
