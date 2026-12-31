import { useMemo, useState } from "react";
import type { OrdersForecast } from "@/api/api_client";
import type { ForecastEvaluationSummaryDTO } from "@/api/api_types";
import { EmptyState } from "@/components/feedback/empty_state";
import { RollingNumber } from "@/components/ui/rolling_number";
import { SegmentedChoice } from "@/components/ui/segmented_choice";
import { format_datetime_ar } from "@/lib/format_datetime";
import { ForecastChart, forecast_chart_points } from "./forecast_chart";
import { type DemandEffect, format_forecast_weekday, format_orders_count, format_percent } from "./forecast_format";
import { forecast_model_label } from "./forecast_model_label";

const EFFECT_LABELS: Readonly<Record<DemandEffect["code"], string>> = {
  SATURDAY: "السبت", SUNDAY: "الأحد", MONDAY: "الاثنين", TUESDAY: "الثلاثاء", WEDNESDAY: "الأربعاء",
  THURSDAY: "الخميس", FRIDAY: "الجمعة", EARLY_MONTH: "أول أسبوع من الشهر", LATE_MONTH: "آخر أسبوع من الشهر",
  PUBLIC_HOLIDAY: "إجازة رسمية",
};
const EFFECT_ORDER = Object.keys(EFFECT_LABELS) as DemandEffect["code"][];
const PANEL = "rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-4 sm:p-6";

const signed_percent = (share: number) => {
  const value = Math.round(share * 100);
  return `${value > 0 ? "+" : value < 0 ? "−" : ""}${Math.abs(value)}%`;
};

export interface AccuracyViewProps {
  readonly forecast: OrdersForecast;
  readonly evaluation?: ForecastEvaluationSummaryDTO | null | undefined;
  readonly orders: number;
}

/** How far the forecast can be trusted: tested on days it had not seen, and what it learned. */
export function AccuracyView({ forecast, evaluation, orders }: AccuracyViewProps) {
  const [pastDays, setPastDays] = useState(35);
  const points = useMemo(() => forecast_chart_points(forecast, pastDays), [forecast, pastDays]);
  if (!forecast.backtest?.length) {
    return <EmptyState title="لم نختبر التوقع بعد" description="نحتاج سجلًا أطول لنقارن التوقع بما حدث فعلًا." />;
  }
  // Shares of error mean little to an owner; the same figures in orders a day do.
  const average = forecast.backtest.reduce((sum, d) => sum + d.actual, 0) / forecast.backtest.length;
  const last = forecast.backtest.at(-1)!;
  const errors = [
    { label: "توقع المنصة", value: Math.round(forecast.wape * average), color: "var(--color-action-primary)" },
    { label: "لو اعتمدت على أرقام الأسبوع السابق", value: Math.round(forecast.baseline_wape * average), color: "var(--color-border-control)" },
  ];
  const better = errors[0]!.value < errors[1]!.value;

  return (
    <div className="space-y-5">
      <section className={PANEL} data-testid="forecast-accuracy">
        <div className="grid gap-x-12 gap-y-6 md:grid-cols-2 md:items-end">
          <div>
            <h2 className="m-0 text-sm font-medium text-[var(--color-text-secondary)]">الفرق المعتاد بين توقعنا وما وصل في اليوم</h2>
            <p className="m-0 mt-1 text-5xl leading-none font-bold tabular-nums">
              <RollingNumber value={errors[0]!.value} format={String} />
              <span className="ms-2 text-lg font-semibold">{format_orders_count(errors[0]!.value).replace(/^[\d,]+ /, "")}</span>
            </p>
            <p className="m-0 mt-3 text-sm leading-relaxed text-[var(--color-text-secondary)]">
              يصلك نحو {format_orders_count(Math.round(average))} في اليوم. مثال: يوم {format_forecast_weekday(last.date)} توقعنا {last.predicted} ووصل {last.actual}.
            </p>
          </div>
          {better ? (
            <div>
            <h3 className="m-0 mb-3 text-sm font-bold">كم يخطئ كل توقع في اليوم؟ الأقل أفضل</h3>
            <ul className="m-0 list-none space-y-3 p-0 text-sm">
              {errors.map((e, i) => (
                <li key={e.label}>
                  <span className="flex justify-between gap-3"><span>{e.label}</span><strong className="tabular-nums">{e.value}</strong></span>
                  <span aria-hidden="true" className="mt-1 block h-3 bg-[var(--color-bg-subtle)]">
                    <span className="forecast-bar block h-full" style={{ width: `${(100 * e.value) / errors[1]!.value}%`, background: e.color, animationDelay: `${i * 120}ms` }} />
                  </span>
                </li>
              ))}
            </ul>
            </div>
          ) : null}
        </div>
        <div className="mt-7 mb-4 flex flex-wrap items-center justify-between gap-3 border-t border-[var(--color-border-subtle)] pt-5">
          <h3 className="m-0 text-base font-bold">ما توقعناه وما وصل فعلًا</h3>
          <SegmentedChoice
            label="مدة الرسم"
            options={[{ value: 35, label: "5 أسابيع" }, { value: 90, label: "3 أشهر" }]}
            value={pastDays}
            onChange={setPastDays}
          />
        </div>
        <ForecastChart key={pastDays} points={points} />
      </section>

      {forecast.effects?.length ? <DemandEffects effects={forecast.effects} /> : null}

      <details className={`${PANEL} text-sm`} data-testid="forecast-method">
        <summary className="cursor-pointer font-medium">تفاصيل الحساب للمختصين</summary>
        <div className="mt-3 max-w-3xl space-y-3 leading-relaxed text-[var(--color-text-secondary)]">
          <p className="m-0">
            الطريقة المستخدمة: {forecast_model_label(forecast.model)}
            {forecast.is_machine_learning ? "، وهي نموذج تعلم آلي (Ridge Regression)" : ""}. اختيرت لأنها كانت الأدق على سجل هذا الفرع
            ({format_orders_count(orders)} في 180 يومًا).
          </p>
          <p className="m-0">
            الاختبار على {forecast.evaluated_days} يومًا: ثلاث جولات، كل منها 30 يومًا. في كل جولة يتعلم النموذج من الأيام السابقة فقط، ثم يتوقع الأيام التالية ونقارنها بما حدث.
            المساحة الملونة تشمل العدد الفعلي في نحو 8 أيام من كل 10.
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

function DemandEffects({ effects }: { readonly effects: readonly DemandEffect[] }) {
  const rows = [...effects].sort((a, b) => EFFECT_ORDER.indexOf(a.code) - EFFECT_ORDER.indexOf(b.code));
  const scale = Math.max(0.05, ...rows.map((e) => Math.abs(e.change)));
  const strongest = rows.reduce((best, e) => (e.change > best.change ? e : best));
  return (
    <section className={PANEL} data-testid="demand-effects">
      <h2 className="m-0 text-lg leading-snug font-bold">
        {strongest.change > 0 ? `${EFFECT_LABELS[strongest.code]} أكثر ما يرفع طلباتك` : "ما الذي يغيّر طلباتك؟"}
      </h2>
      <p className="m-0 mt-1 mb-5 text-sm text-[var(--color-text-secondary)]">كم يزيد كل يوم أو يقل عن يومك المعتاد، حسب سجل طلباتك.</p>
      <ul className="m-0 grid list-none gap-x-12 gap-y-1.5 p-0 text-sm md:grid-flow-col md:grid-cols-2" style={{ gridTemplateRows: `repeat(${Math.ceil(rows.length / 2)}, auto)` }}>
        {rows.map((e, i) => {
          const width = `${(100 * Math.abs(e.change)) / scale}%`;
          const delay = { animationDelay: `${i * 50}ms` };
          return (
            <li key={e.code} className="grid grid-cols-[8.5rem_1fr_3rem] items-center gap-2">
              <span>{EFFECT_LABELS[e.code]}</span>
              <span aria-hidden="true" className="grid h-4 grid-cols-2">
                <span className="flex justify-end border-e border-[var(--color-text-muted)]">
                  {e.change < 0 ? <span className="forecast-bar h-4 bg-[var(--color-border-control)]" style={{ width, transformOrigin: "left", ...delay }} /> : null}
                </span>
                <span>{e.change > 0 ? <span className="forecast-bar block h-4 bg-[var(--color-action-primary)]" style={{ width, ...delay }} /> : null}</span>
              </span>
              <bdi dir="ltr" className="text-end font-semibold tabular-nums">{signed_percent(e.change)}</bdi>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
