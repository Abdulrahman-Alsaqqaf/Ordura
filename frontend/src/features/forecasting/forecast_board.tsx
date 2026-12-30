import { useMemo, useState } from "react";
import type { ItemInsights, OrdersForecast } from "@/api/api_client";
import type { ForecastEvaluationSummaryDTO } from "@/api/api_types";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { format_datetime_ar } from "@/lib/format_datetime";
import { ForecastChart, forecast_chart_points } from "./forecast_chart";
import { format_forecast_day, format_forecast_weekday, format_orders_count, format_percent } from "./forecast_format";
import { forecast_model_label } from "./forecast_model_label";

type Item = ItemInsights["items"][number];
type Effect = NonNullable<OrdersForecast["effects"]>[number];

const EFFECT_LABELS: Readonly<Record<Effect["code"], string>> = {
  SATURDAY: "السبت", SUNDAY: "الأحد", MONDAY: "الاثنين", TUESDAY: "الثلاثاء", WEDNESDAY: "الأربعاء",
  THURSDAY: "الخميس", FRIDAY: "الجمعة", EARLY_MONTH: "أول أسبوع من الشهر", LATE_MONTH: "آخر أسبوع من الشهر",
  PUBLIC_HOLIDAY: "إجازة رسمية",
};
const EFFECT_ORDER = Object.keys(EFFECT_LABELS) as Effect["code"][];
/** A change smaller than this between two 30-day totals is ordinary variation. */
const NOTABLE_CHANGE = 0.15;

const change_of = (item: Item) => (item.prior > 0 ? item.recent / item.prior - 1 : null);
const signed_percent = (share: number) => {
  const value = Math.round(share * 100);
  return `${value > 0 ? "+" : value < 0 ? "−" : ""}${Math.abs(value)}%`;
};

export interface ForecastBoardProps {
  readonly forecast: OrdersForecast;
  readonly items: readonly Item[];
  readonly evaluation?: ForecastEvaluationSummaryDTO | null;
  readonly orders: number;
  /** Orders placed so far today; undefined while unknown. */
  readonly todayOrders?: number;
}

/** What to expect, how far it can be trusted, why, and what to prepare. The first forecast day is today. */
export function ForecastBoard({ forecast, items, evaluation, orders, todayOrders }: ForecastBoardProps) {
  const [pastDays, setPastDays] = useState(35);
  const points = useMemo(() => forecast_chart_points(forecast, pastDays), [forecast, pastDays]);
  const [today, tomorrow] = forecast.days;
  const week = forecast.days.reduce((sum, d) => sum + d.expected, 0);
  const busiest = forecast.days.reduce((best, d) => (d.expected > best.expected ? d : best));
  const better = forecast.wape < forecast.baseline_wape;
  if (!today || !tomorrow) return null;

  return (
    <div className="space-y-5" data-testid="forecast-board">
      <section aria-label="ملخص التوقع" className="grid gap-6 border-y border-[var(--color-border-default)] py-5 sm:grid-cols-[1.3fr_1fr_1fr] sm:gap-8">
        <div>
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">غدًا، {format_forecast_day(tomorrow.date)}</p>
          <p className="m-0 mt-1 text-4xl font-bold">{format_orders_count(tomorrow.expected)}</p>
          <p className="m-0 mt-1 text-sm text-[var(--color-text-secondary)]">الأرجح بين {tomorrow.low} و{tomorrow.high}</p>
        </div>
        <div>
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">اليوم</p>
          {todayOrders === undefined ? (
            <p className="m-0 mt-1 text-2xl font-bold">{today.expected} متوقعة</p>
          ) : (
            <>
              <p className="m-0 mt-1 text-2xl font-bold">
                {todayOrders} <span className="text-base font-normal">من {today.expected} متوقعة</span>
              </p>
              <div
                role="progressbar"
                aria-label="طلبات اليوم من المتوقع"
                aria-valuemin={0}
                aria-valuemax={today.expected}
                aria-valuenow={Math.min(todayOrders, today.expected)}
                className="mt-3 h-2 overflow-hidden rounded-full bg-[var(--color-bg-brand-subtle)]"
              >
                <div
                  className="animate-ordura-grow h-full rounded-full bg-[var(--color-action-primary)]"
                  style={{ width: `${Math.min(100, (100 * todayOrders) / Math.max(1, today.expected))}%` }}
                />
              </div>
            </>
          )}
        </div>
        <div>
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">الأيام السبعة القادمة</p>
          <p className="m-0 mt-1 text-2xl font-bold">{format_orders_count(week)}</p>
          <p className="m-0 mt-1 text-sm text-[var(--color-text-secondary)]">
            أكثرها ازدحامًا {format_forecast_weekday(busiest.date)} بنحو {busiest.expected}
          </p>
        </div>
      </section>

      <Card data-testid="forecast-accuracy">
        <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
          <div className="space-y-1.5">
            <CardTitle>هل يصيب التوقع؟</CardTitle>
            <CardDescription>
              اختبرناه على {forecast.evaluated_days} يومًا لم يرها عند التعلم. كان الخطأ نحو{" "}
              {format_orders_count(Math.round(forecast.wape * 100))} من كل 100
              {better ? `، مقابل ${Math.round(forecast.baseline_wape * 100)} لو كررنا أرقام الأسبوع السابق.` : "."}
            </CardDescription>
          </div>
          <div role="group" aria-label="مدة الرسم" className="flex gap-1">
            {[[35, "5 أسابيع"], [90, "3 أشهر"]].map(([days, label]) => (
              <Button key={days} type="button" size="sm" variant={pastDays === days ? "primary" : "outline"}
                aria-pressed={pastDays === days} onClick={() => setPastDays(days as number)}>{label}</Button>
            ))}
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <ForecastChart points={points} />
          <details className="text-sm">
            <summary className="cursor-pointer font-medium text-[var(--color-text-brand)]">أرقام الأيام السبعة القادمة</summary>
            <table className="mt-2 w-full max-w-md tabular-nums">
              <thead className="text-xs text-[var(--color-text-secondary)]">
                <tr><th scope="col" className="text-start font-normal">اليوم</th><th scope="col" className="text-start font-normal">المتوقع</th><th scope="col" className="text-start font-normal">النطاق</th></tr>
              </thead>
              <tbody>
                {forecast.days.map((d) => (
                  <tr key={d.date} className="border-t border-[var(--color-border-subtle)]">
                    <th scope="row" className="py-2 text-start font-normal">{format_forecast_day(d.date)}</th>
                    <td className="font-bold">{d.expected}</td>
                    <td>من {d.low} إلى {d.high}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </CardContent>
      </Card>

      <div className={forecast.effects?.length ? "grid items-start gap-5 lg:grid-cols-[2fr_3fr]" : ""}>
        {forecast.effects?.length ? <DemandEffects effects={forecast.effects} /> : null}
        <PreparationList items={items} />
      </div>

      <Advice items={items} />

      <details className="rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 text-sm" data-testid="forecast-method">
        <summary className="cursor-pointer font-medium">كيف حسبنا التوقع</summary>
        <div className="mt-3 max-w-3xl space-y-3 leading-relaxed text-[var(--color-text-secondary)]">
          <p className="m-0">
            الطريقة المستخدمة: {forecast_model_label(forecast.model)}
            {forecast.is_machine_learning ? "، وهي نموذج تعلم آلي (Ridge Regression)" : ""}. اختيرت لأنها كانت الأدق على سجل هذا الفرع
            ({format_orders_count(orders)} في 180 يومًا).
          </p>
          <p className="m-0">
            الاختبار: ثلاث جولات، كل منها 30 يومًا. في كل جولة يتعلم النموذج من الأيام السابقة فقط، ثم يتوقع الأيام التالية ونقارنها بما حدث.
            النطاق المرجح يغطي الخطأ في 8 أيام من كل 10.
          </p>
          <table className="tabular-nums text-[var(--color-text-primary)]">
            <thead className="text-xs text-[var(--color-text-secondary)]">
              <tr><th className="pe-8 text-start font-normal">نسبة الخطأ (WAPE)</th><th scope="col" className="pe-8 text-start font-normal">الطريقة المستخدمة</th><th scope="col" className="text-start font-normal">تكرار الأسبوع السابق</th></tr>
            </thead>
            <tbody>
              <tr className="border-t border-[var(--color-border-subtle)]"><th scope="row" className="py-1.5 pe-8 text-start font-normal">طلبات اليوم</th><td>{format_percent(forecast.wape, 1)}</td><td>{format_percent(forecast.baseline_wape, 1)}</td></tr>
              {typeof evaluation?.wape === "number" && typeof evaluation.baseline_wape === "number" ? (
                <tr className="border-t border-[var(--color-border-subtle)]"><th scope="row" className="py-1.5 pe-8 text-start font-normal">كمية كل صنف</th><td>{format_percent(evaluation.wape, 1)}</td><td>{format_percent(evaluation.baseline_wape, 1)}</td></tr>
              ) : null}
            </tbody>
          </table>
          <p className="m-0">توقع كل صنف وحده أصعب من توقع مجموع الطلبات، لأن كمياته اليومية صغيرة.</p>
          {evaluation?.data_freshness_at ? <p className="m-0">آخر طلب دخل في الحساب: {format_datetime_ar(evaluation.data_freshness_at)}.</p> : null}
        </div>
      </details>
    </div>
  );
}

function DemandEffects({ effects }: { readonly effects: readonly Effect[] }) {
  const rows = [...effects].sort((a, b) => EFFECT_ORDER.indexOf(a.code) - EFFECT_ORDER.indexOf(b.code));
  const scale = Math.max(0.05, ...rows.map((e) => Math.abs(e.change)));
  return (
    <Card data-testid="demand-effects">
      <CardHeader>
        <CardTitle>ما الذي يغيّر طلباتك؟</CardTitle>
        <CardDescription>ما تعلمه النموذج من سجلك، مقارنة بيوم متوسط.</CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="m-0 list-none space-y-1 p-0 text-sm">
          {rows.map((e) => {
            const width = `${(100 * Math.abs(e.change)) / scale}%`;
            return (
              <li key={e.code} className={`grid grid-cols-[8.5rem_1fr_3rem] items-center gap-2 ${e.code === "EARLY_MONTH" ? "mt-3 border-t border-[var(--color-border-subtle)] pt-3" : ""}`}>
                <span>{EFFECT_LABELS[e.code]}</span>
                <span aria-hidden="true" className="grid h-4 grid-cols-2">
                  <span className="flex justify-end border-e border-[var(--color-text-muted)]">
                    {e.change < 0 ? <span className="h-4 rounded-s bg-[var(--color-text-muted)] opacity-60" style={{ width }} /> : null}
                  </span>
                  <span>{e.change > 0 ? <span className="block h-4 rounded-e bg-[var(--color-action-primary)]" style={{ width }} /> : null}</span>
                </span>
                <bdi dir="ltr" className="text-end font-semibold tabular-nums">{signed_percent(e.change)}</bdi>
              </li>
            );
          })}
        </ul>
      </CardContent>
    </Card>
  );
}

function PreparationList({ items }: { readonly items: readonly Item[] }) {
  const rows = items
    .filter((i) => i.daily.length > 1)
    .map((i) => ({ item: i, week: i.daily.reduce((a, b) => a + b, 0), change: change_of(i) }))
    .sort((a, b) => b.week - a.week);
  const missing = items.length - rows.length;
  return (
    <Card data-testid="preparation-list">
      <CardHeader>
        <CardTitle>ماذا تجهّز؟</CardTitle>
        <CardDescription>الكمية المتوقعة من كل صنف، بالوحدة.</CardDescription>
      </CardHeader>
      <CardContent>
        {rows.length ? (
          <table className="w-full text-sm tabular-nums">
            <thead className="text-xs text-[var(--color-text-secondary)]">
              <tr>
                <th scope="col" className="text-start font-normal">الصنف</th>
                <th scope="col" className="px-2 text-end font-normal">اليوم</th>
                <th scope="col" className="px-2 text-end font-normal">غدًا</th>
                <th scope="col" className="px-2 text-end font-normal">7 أيام</th>
                <th scope="col" className="hidden text-end font-normal sm:table-cell">تغيّر المبيعات في 30 يومًا</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(({ item, week, change }) => (
                <tr key={item.sku} className="border-t border-[var(--color-border-subtle)]">
                  <th scope="row" className="py-2.5 text-start font-medium">{item.name}</th>
                  <td className="px-2 text-end">{Math.round(item.daily[0]!)}</td>
                  <td className="px-2 text-end font-bold">{Math.round(item.daily[1]!)}</td>
                  <td className="px-2 text-end">{Math.round(week)}</td>
                  <td className="hidden text-end sm:table-cell">{change === null ? "—" : <bdi dir="ltr">{signed_percent(change)}</bdi>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
        {missing > 0 ? (
          <p className="m-0 mt-3 text-xs text-[var(--color-text-secondary)]">
            أصناف بلا مبيعات حديثة كافية للتوقع: {items.filter((i) => i.daily.length <= 1).map((i) => i.name).join("، ")}
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}

function Advice({ items }: { readonly items: readonly Item[] }) {
  const notable = items.filter((i) => i.advice && (i.action !== "NO_PROMO_NEEDED" || (change_of(i) ?? 0) < -NOTABLE_CHANGE));
  const steady = items.length - notable.length;
  return (
    <section className="space-y-3" data-testid="item-advice">
      <h2 className="m-0 text-base font-semibold">أصناف تحتاج انتباهك</h2>
      {notable.length ? (
        <ul className="m-0 list-none divide-y divide-[var(--color-border-subtle)] border-y border-[var(--color-border-subtle)] p-0 text-sm">
          {notable.map((i) => (
            <li key={i.sku} className="grid gap-1 py-3 sm:grid-cols-[16rem_1fr] sm:gap-4">
              <span className="font-semibold">{i.name}</span>
              <span className="leading-relaxed text-[var(--color-text-secondary)]">{i.advice}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {steady > 0 ? (
        <p className="m-0 text-sm text-[var(--color-text-secondary)]">
          {notable.length ? "بقية الأصناف لا تحتاج خصمًا الآن." : "لا يوجد تراجع ملحوظ، ولا تحتاج الأصناف خصمًا الآن."}
        </p>
      ) : null}
    </section>
  );
}
