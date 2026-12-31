import { Printer, UtensilsCrossed } from "lucide-react";
import { type CSSProperties, useState } from "react";
import type { OrdersForecast } from "@/api/api_client";
import type { DaypartForecastWindowDTO } from "@/api/api_types";
import { DishPhoto } from "@/components/brand/dish_photo";
import { Button } from "@/components/ui/button";
import { RollingNumber } from "@/components/ui/rolling_number";
import { smooth_path, use_width } from "@/lib/line_path";
import { build_preparation_print_html, open_and_print_html } from "@/lib/print_document";
import { dish_photo_url } from "@/lib/restaurant_media";
import { format_rial, round_rial } from "./sales_goal";
import {
  day_reason_ar, daypart_hours_ar, format_forecast_day, format_orders_count, type InsightItem, near_day_name, split_by_weight,
} from "./forecast_format";

type ForecastDay = OrdersForecast["days"][number];

const CHART_HEIGHT = 168;
const DRAW_MS = 1500;

export interface WeekViewProps {
  readonly forecast: OrdersForecast;
  readonly items: readonly InsightItem[];
  /** How the orders of a day usually spread; undefined until known. */
  readonly dayparts?: readonly DaypartForecastWindowDTO[] | undefined;
  /** Orders placed so far today; undefined while unknown. */
  readonly todayOrders?: number | undefined;
  /** Average sales of one order; null while unknown. */
  readonly orderValue?: number | null | undefined;
  readonly branchName: string;
}

/** Pick one of the coming seven days: how many orders, when they come, and what to prepare. */
export function WeekView({ forecast, items, dayparts, todayOrders, orderValue, branchName }: WeekViewProps) {
  const [selected, setSelected] = useState(0);
  const { days } = forecast;
  const index = Math.min(selected, days.length - 1);
  const day = days[index]!;
  const busiest = days.reduce((best, d) => (d.expected > best.expected ? d : best));
  const total = days.reduce((sum, d) => sum + d.expected, 0);

  return (
    <section
      data-testid="forecast-week"
      className="overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)]"
    >
      <h2 className="m-0 px-4 pt-4 text-lg leading-snug font-bold sm:px-6 sm:pt-5">
        {`نحو ${format_orders_count(total)} في سبعة أيام، وأكثرها ازدحامًا ${near_day_name(days.indexOf(busiest), busiest.date)}`}
      </h2>
      <p className="m-0 mt-1 px-4 text-sm text-[var(--color-text-secondary)] sm:px-6">
        اضغط على أي يوم لترى تفاصيله. المساحة المظللة حول الخط تبيّن أقل وأكثر عدد نتوقعه.
      </p>
      <WeekLine days={days} selected={index} onSelect={setSelected} />
      <div className="grid border-t border-[var(--color-border-default)] lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <div className="grid content-start gap-5 border-[var(--color-border-default)] p-4 max-lg:border-b sm:p-6 lg:border-e">
          {/* The big number counts up, so the change is announced once, in words. */}
          <p role="status" className="sr-only">{`${format_forecast_day(day.date)}: ${format_orders_count(day.expected)}`}</p>
          <div>
            <p className="m-0 text-sm text-[var(--color-text-secondary)]">
              {index < 2 ? `${near_day_name(index, day.date)}، ` : ""}{format_forecast_day(day.date)}
            </p>
            <p className="m-0 mt-1 text-5xl leading-none font-bold tabular-nums" data-testid="forecast-day-orders">
              <RollingNumber value={day.expected} format={String} />
              <span className="ms-2 text-lg font-semibold">{format_orders_count(day.expected).replace(/^[\d,]+ /, "")}</span>
            </p>
            <p className="m-0 mt-2.5 text-sm text-[var(--color-text-secondary)]">قد يقل إلى {day.low} أو يزيد إلى {day.high}</p>
            {orderValue ? (
              <p className="m-0 mt-1 text-sm">مبيعات متوقعة نحو <strong className="tabular-nums">{format_rial(round_rial(day.expected * orderValue))}</strong></p>
            ) : null}
          </div>
          {index === 0 && todayOrders !== undefined ? <TodayProgress done={todayOrders} expected={day.expected} /> : null}
          {day_reason_ar(day.date, forecast.effects) ? (
            <p key={day.date} className="animate-ordura-fade-in m-0 text-sm leading-relaxed">{day_reason_ar(day.date, forecast.effects)}</p>
          ) : null}
          {dayparts ? <DaySpread expected={day.expected} dayparts={dayparts} /> : null}
        </div>
        <DishesToPrepare
          items={items}
          dayIndex={index}
          dayName={index < 2 ? near_day_name(index, day.date) : `يوم ${near_day_name(index, day.date)}`}
          onPrint={() => open_and_print_html(build_preparation_print_html({ branchName, days, items }))}
        />
      </div>
    </section>
  );
}

function WeekLine({ days, selected, onSelect }: {
  readonly days: readonly ForecastDay[]; readonly selected: number; readonly onSelect: (index: number) => void;
}) {
  const [measured, widthRef] = use_width();
  const width = measured ?? 640;
  const floor = Math.min(...days.map((d) => d.low));
  const ceiling = Math.max(...days.map((d) => d.high), floor + 1);
  const x = (i: number) => ((i + 0.5) * width) / days.length;
  const y = (v: number) => 34 + (1 - (v - floor) / (ceiling - floor)) * (CHART_HEIGHT - 44);
  const line = smooth_path(days.map((d, i) => ({ x: x(i), y: y(d.expected) })));
  const band = `${smooth_path(days.map((d, i) => ({ x: x(i), y: y(d.high) })))}${smooth_path(
    days.map((d, i) => ({ x: x(i), y: y(d.low) })).reverse(),
  ).replace("M", "L")}Z`;

  return (
    <div ref={widthRef} dir="ltr" className="relative mx-1 mt-2 sm:mx-3">
      <span
        aria-hidden="true"
        className="forecast-pick absolute inset-y-0 left-0 bg-[var(--color-bg-brand-subtle)]"
        style={{ width: `${100 / days.length}%`, transform: `translateX(${selected * 100}%)` }}
      />
      {measured === null ? <div style={{ height: CHART_HEIGHT }} /> : (
        <svg aria-hidden="true" width="100%" height={CHART_HEIGHT} viewBox={`0 0 ${width} ${CHART_HEIGHT}`} className="trend-line relative block overflow-visible">
          <path d={band} className="trend-area" />
          <path d={line} pathLength={1} className="trend-path" />
          <circle r="5.5" className="trend-pen" style={{ offsetPath: `path("${line}")` }} />
          {days.map((d, i) => (
            <g key={d.date} style={{ transform: `translate(${x(i)}px, ${y(d.expected)}px)` }}>
              <g className="trend-mark" style={{ animationDelay: `${(i / Math.max(1, days.length - 1)) * DRAW_MS}ms` }}>
                <circle r={i === selected ? 7 : 4.5} className={i === selected ? "forecast-dot trend-dot trend-best" : "forecast-dot trend-dot"} />
                <text y={-15} textAnchor="middle" className="trend-value">{d.expected}</text>
              </g>
            </g>
          ))}
        </svg>
      )}
      <div role="group" aria-label="اختر يومًا" className="absolute inset-0 flex">
        {days.map((d, i) => (
          <button
            key={d.date}
            type="button"
            aria-pressed={i === selected}
            aria-label={`${i < 2 ? `${near_day_name(i, d.date)}، ` : ""}${format_forecast_day(d.date)}، ${format_orders_count(d.expected)}`}
            onClick={() => onSelect(i)}
            className="forecast-day-button min-w-0 flex-1 cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-inset"
          />
        ))}
      </div>
      <div aria-hidden="true" dir="ltr" className="relative flex pt-1 pb-3">
        {days.map((d, i) => (
          <span key={d.date} className={`flex-1 text-center text-[11px] sm:text-sm ${i === selected ? "font-bold text-[var(--color-text-brand)]" : "text-[var(--color-text-secondary)]"}`}>
            {near_day_name(i, d.date)}
          </span>
        ))}
      </div>
    </div>
  );
}

function TodayProgress({ done, expected }: { readonly done: number; readonly expected: number }) {
  return (
    <div>
      <p className="m-0 mb-2 text-sm"><strong>وصل حتى الآن {done}</strong> من نحو {expected} متوقعة</p>
      <div
        role="progressbar"
        aria-label="طلبات اليوم من المتوقع"
        aria-valuemin={0}
        aria-valuemax={expected}
        aria-valuenow={Math.min(done, expected)}
        className="h-2.5 overflow-hidden rounded-sm bg-[var(--color-bg-subtle)]"
      >
        <div
          className="animate-ordura-grow h-full bg-[var(--color-action-primary)]"
          style={{ width: `${Math.min(100, (100 * done) / Math.max(1, expected))}%` }}
        />
      </div>
    </div>
  );
}

/** The day's orders shared over its periods, the way this branch's orders usually spread. */
function DaySpread({ expected, dayparts }: { readonly expected: number; readonly dayparts: readonly DaypartForecastWindowDTO[] }) {
  const open = dayparts.filter((d) => d.observed_orders_count > 0);
  const counts = split_by_weight(expected, open.map((d) => d.observed_orders_count));
  const top = Math.max(1, ...counts);
  if (!open.length) return null;
  return (
    <div data-testid="forecast-day-spread">
      <h3 className="m-0 mb-3 text-sm font-bold">متى تصل الطلبات؟</h3>
      <ul className="m-0 list-none space-y-2.5 p-0 text-sm">
        {open.map((d, i) => (
          <li key={d.daypart_code} className="grid grid-cols-[8rem_minmax(0,1fr)_1.75rem] items-center gap-3">
            <span className="leading-snug">
              {d.label_ar}
              <span className="block text-xs text-[var(--color-text-secondary)]">{daypart_hours_ar(d)}</span>
            </span>
            <span aria-hidden="true" className="h-4 bg-[var(--color-bg-subtle)]">
              <span
                className={`forecast-bar block h-full ${counts[i] === top ? "bg-[var(--ordura-accent-500)]" : "bg-[var(--color-action-primary)]"}`}
                style={{ width: `${(100 * counts[i]!) / top}%`, animationDelay: `${i * 70}ms` } as CSSProperties}
              />
            </span>
            <span className="text-end font-bold tabular-nums"><RollingNumber value={counts[i]!} format={String} /></span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function DishesToPrepare({ items, dayIndex, dayName, onPrint }: {
  readonly items: readonly InsightItem[]; readonly dayIndex: number; readonly dayName: string; readonly onPrint: () => void;
}) {
  const known = items
    .filter((i) => i.daily.length > dayIndex)
    .map((item) => ({ item, week: item.daily.reduce((a, b) => a + b, 0) }))
    .sort((a, b) => b.week - a.week);
  const unknown = items.filter((i) => i.daily.length <= dayIndex);
  return (
    <div className="p-4 sm:p-6" data-testid="preparation-list">
      <div className="mb-4 flex items-center justify-between gap-3">
        <div>
          <h3 className="m-0 text-base font-bold">{`جهّز ${dayName}`}</h3>
          {known.length ? <p className="m-0 mt-0.5 text-sm text-[var(--color-text-secondary)]">الرقم هو العدد المتوقع بيعه من كل صنف.</p> : null}
        </div>
        {known.length ? (
          <Button type="button" variant="outline" size="sm" onClick={onPrint}>
            <Printer className="h-4 w-4" aria-hidden="true" />
            اطبع قائمة الأسبوع
          </Button>
        ) : null}
      </div>
      {known.length ? (
        <ul className="forecast-dishes m-0 list-none p-0">
          {known.map(({ item }, i) => (
            <li key={item.sku} style={{ animationDelay: `${i * 60}ms` }}>
              <span className="top-dish-photo">
                {dish_photo_url(item.name)
                  ? <DishPhoto name={item.name} className="h-full w-full rounded-none" />
                  : <UtensilsCrossed className="h-6 w-6 text-[var(--color-text-muted)]" aria-hidden="true" />}
              </span>
              <span className="mt-2 flex items-start justify-between gap-2">
                <span className="line-clamp-2 text-sm leading-snug">{item.name}</span>
                <strong className="text-2xl leading-none tabular-nums">
                  <RollingNumber value={Math.round(item.daily[dayIndex]!)} format={String} />
                </strong>
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {unknown.length ? (
        <p className="m-0 mt-4 text-xs leading-relaxed text-[var(--color-text-secondary)]">
          {`مبيعاتها قليلة ولا يمكن توقعها بعد: ${unknown.map((i) => i.name).join("، ")}`}
        </p>
      ) : null}
    </div>
  );
}
