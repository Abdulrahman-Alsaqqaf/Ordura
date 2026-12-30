import { lazy, Suspense, useState } from "react";
import { Download } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { DaypartForecastPanel } from "@/features/forecasting/daypart_forecast_panel";
import { ForecastQualityCard } from "@/features/forecasting/forecast_quality_card";
import { MappingHealthPanel } from "@/features/forecasting/mapping_health_panel";
import { PartnerScorecardPanel } from "@/features/forecasting/partner_scorecard_panel";
import { demo_forecast } from "./demo_forecast";

const PromoImpactPanel = lazy(() =>
  import("@/features/forecasting/promo_impact_panel").then((m) => ({ default: m.PromoImpactPanel })),
);
import { use_runtime_env } from "@/app/api_client_context";
import { use_auth } from "@/features/auth/auth_context";
import { summarizeDay, YEMEN_DAYPARTS } from "./demand_profile";
import { sanaa_demo_catalog } from "./sanaa_demo_catalog";
import { trainingSlug } from "./connected_history";

const dateFormat = new Intl.DateTimeFormat("ar-YE", {
  day: "numeric",
  month: "short",
  timeZone: "Asia/Aden",
});
const numberFormat = new Intl.NumberFormat("ar-YE");

function dayAt(offset: number): Date {
  const day = new Date(demo_forecast.startDate);
  day.setUTCDate(day.getUTCDate() + offset);
  return day;
}

function downloadHistory(label: string, start: number, history: number[]): void {
  const rows = history.map((count, index) => `${label},${dayAt(start + index).toISOString().slice(0, 10)},${count}`);
  const content = new Blob(["\uFEFF", ["branch,date,synthetic_orders", ...rows].join("\r\n")], {
    type: "text/csv;charset=utf-8",
  });
  const url = URL.createObjectURL(content);
  const link = document.createElement("a");
  link.href = url;
  link.download = `ordura_synthetic_demand_${history.length}_days.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function ForecastPage({ analytics = false }: { analytics?: boolean }) {
  const { user } = use_auth();
  const env = use_runtime_env();
  const [days, setDays] = useState(180);
  const [sku, setSku] = useState("");
  const showM1DemoTabs = env.dataMode !== "live";
  const [activeTab, setActiveTab] = useState<"forecast" | "dayparts" | "scorecard" | "mapping" | "promo_impact">("forecast");
  const branchIndex = env.dataMode === "live"
    ? sanaa_demo_catalog.findIndex(r => r.slug === trainingSlug(user))
    : sanaa_demo_catalog.findIndex(r => r.tenantId === user?.tenant_id &&
    (user.role === "RESTAURANT_ADMIN" ||
      (user.role === "BRANCH_SUPERVISOR" && user.assigned_branch_ids?.includes(r.branchId))));
  const restaurant = sanaa_demo_catalog[branchIndex];
  const branch = demo_forecast.branches.find(b => b.tenantId === restaurant?.tenantId);
  if (!restaurant || !branch) return <p role="status">لا يوجد سجل تحليلي متاح لهذا الحساب.</p>;
  const insight = branch.insights.find(i => i.sku === sku) ?? branch.insights[0];
  const classifications: Record<string, string> = {
    STAR: "رائج وعالي القيمة", TRAFFIC_DRIVER: "كثير الطلب", HIGH_TICKET_NICHE: "مرتفع القيمة وأقل طلبًا",
    UNDERPERFORMER: "منخفض الأداء", INSUFFICIENT_DATA: "بيانات غير كافية",
  };
  const actions: Record<string, string> = {
    NO_PROMO_NEEDED: "حافظ على السعر", PROMOTION_REVIEW: "راجع عرضًا مؤقتًا",
    VISIBILITY_CAMPAIGN: "أبرز الصنف في القائمة", INSUFFICIENT_DATA: "انتظر بيانات إضافية",
  };
  const history = branch.history.slice(-days);
  const startOffset = branch.history.length - history.length;

  const menu = restaurant.items;
  const daily = history.map((count, day) => summarizeDay(branch.baskets[startOffset + day]!, count, menu));
  const units = menu.map((_, i) => daily.reduce((n, d) => n + d.units[i]!, 0));
  const sources = [0, 1].map(i => daily.reduce((n, d) => n + d.channels[i]!.orders, 0));
  const cancelled = daily.reduce((n, d) => n + d.cancelled, 0);
  const hours = Array.from({ length: 24 }, (_, i) => daily.reduce((n, d) => n + d.hours[i]!, 0));
  const peak = hours.indexOf(Math.max(...hours));
  const demand = history.reduce((sum, count) => sum + count, 0);
  const total = branch.forecast.reduce((sum, count) => sum + count, 0);
  const projection = analytics ? [] : branch.forecast;
  const scale = Math.max(1, ...history, ...projection);
  const sales = menu.reduce((sum, item, i) => sum + units[i]! * item.price_yer, 0);
  const selectClass = "min-h-10 rounded-md border border-[var(--color-border-subtle)] bg-[var(--color-bg-surface)] px-3 text-[var(--color-text-primary)]";

  const archiveStartIso = demo_forecast.startDate;
  const archiveEndIso = dayAt(branch.history.length - 1).toISOString().slice(0, 10);

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-bold text-[var(--color-text-primary)]">{analytics ? "تحليل الطلبات" : "التنبؤ بالطلب"}</h1>
            <Badge variant="info" data-testid="synthetic-history-badge">
              {showM1DemoTabs ? "تاريخ اصطناعي للعرض (SIM)" : "تاريخ اصطناعي (SIM)"}
            </Badge>
          </div>
          <p className="text-sm text-[var(--color-text-secondary)]">
            سجل تاريخي اصطناعي ثابت (<bdi dir="ltr">{archiveStartIso}</bdi> ← <bdi dir="ltr">{archiveEndIso}</bdi>) لمعرفة ساعات الازدحام وتوزيع الفترات. {!analytics && "التوقع المرجعي للأسبوع التالي يعتمد على آخر سبعة أيام من السجل التاريخي ولا يمثل قياسًا ميدانيًا حديثًا."}
          </p>
        </div>
        <Button variant="outline" onClick={() => downloadHistory(branch.label, startOffset, history)}>
          <Download className="size-4" aria-hidden="true" /> تنزيل سجل الفرع CSV
        </Button>
      </header>

      {showM1DemoTabs ? (
        <div
          role="tablist"
          aria-label="أقسام التنبؤ والأداء"
          className="flex flex-wrap gap-1.5 rounded-lg border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-1 w-fit"
        >
          {(
            [
              { id: "forecast", label: "التنبؤ وجودة النماذج" },
              { id: "dayparts", label: "فترات العمل والقنوات" },
              { id: "scorecard", label: "أداء الشركاء والمستحقات" },
              { id: "mapping", label: "صحة ربط الكتالوج" },
              { id: "promo_impact", label: "أثر العروض" },
            ] as const
          ).map((tab) => {
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={isActive}
                onClick={() => setActiveTab(tab.id)}
                className={
                  "min-h-10 rounded-md px-3 text-xs sm:text-sm font-semibold transition-colors cursor-pointer " +
                  (isActive
                    ? "bg-[var(--color-action-primary)] text-[var(--color-action-primary-fg)]"
                    : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]")
                }
              >
                {tab.label}
              </button>
            );
          })}
        </div>
      ) : null}

      {showM1DemoTabs && activeTab === "dayparts" ? (
        <DaypartForecastPanel branchId={restaurant.branchId} includeTraining isDemoMode />
      ) : showM1DemoTabs && activeTab === "scorecard" ? (
        <PartnerScorecardPanel branchId={restaurant.branchId} includeTraining isDemoMode />
      ) : showM1DemoTabs && activeTab === "mapping" ? (
        <MappingHealthPanel branchId={restaurant.branchId} />
      ) : showM1DemoTabs && activeTab === "promo_impact" ? (
        <Suspense fallback={<p role="status">جارٍ تحميل أثر العروض…</p>}>
          <PromoImpactPanel branchId={restaurant.branchId} isDemoMode />
        </Suspense>
      ) : (
        <>
      <ForecastQualityCard
        isTrainingOverlay
        sourceMode="training"
        evaluation={{
          status: "INSUFFICIENT_DATA",
          winning_model: demo_forecast.model,
          baseline_model: "SeasonalNaive(7)",
          mae: null,
          wape: null,
          baseline_mae: null,
          baseline_wape: null,
          beats_baseline: null,
          evaluated_points: 0,
          confidence_level: "INSUFFICIENT_DATA",
          insufficient_data_reason:
            "وضع العرض الساكن يعرض خط الأساس SeasonalNaive(7) لبيانات المحاكاة؛ تظهر قيم MAE وWAPE الحقيقية خارج العينة في الاتصال الحي بـ GET /api/v1/insights/items.",
          data_freshness_at: dayAt(branch.history.length - 1).toISOString(),
          rationale: null,
        }}
      />

      {analytics && env.dataMode === "live" && <Card>
        <CardHeader>
          <CardTitle>سجل المحاكاة · {restaurant.name}</CardTitle>
          <CardDescription>طلبات مسلّمة في المحاكاة دون رسوم التوصيل. لا تُضاف إلى رصيد الكاشير.</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="max-h-72 overflow-auto">
            <table className="w-full text-start text-sm tabular-nums">
              <thead className="sticky top-0 bg-[var(--color-bg-surface)]">
                <tr>{["اليوم", "وصّلي", "لقمة", "ملغي", "المبيعات"].map(label =>
                  <th key={label} className="py-2 text-start">{label}</th>)}</tr>
              </thead>
              <tbody>{history.map((count, offset) => {
                const day = startOffset + offset;
                const row = daily[offset]!;
                const wassali = row.channels[0]!.orders;
                return <tr key={day} className="border-t border-[var(--color-border-subtle)]">
                  <td className="py-2">{dateFormat.format(dayAt(day))}</td>
                  <td>{wassali}</td><td>{count - wassali}</td><td>{row.cancelled}</td>
                  <td>{numberFormat.format(row.sales)}</td>
                </tr>;
              }).reverse()}</tbody>
            </table>
          </div>
        </CardContent>
      </Card>}

      {insight && <Card>
        <CardHeader>
          <CardTitle>أداء الصنف وتوقع الكمية</CardTitle>
          <CardDescription>تحليل 180 يومًا حتى {dateFormat.format(dayAt(179))} وتوقع الوحدات للأسبوع التالي للمحاكاة</CardDescription>
          <label className="grid gap-1 text-sm sm:max-w-sm">الصنف
            <select className={selectClass + " w-full min-w-0"} value={insight.sku ?? ""} onChange={event => setSku(event.target.value)}>
              {menu.map(item => <option key={item.id} value={item.sku}>{item.name}</option>)}
            </select>
          </label>
        </CardHeader>
        <CardContent className="space-y-4 text-sm" aria-live="polite">
          <p>{classifications[insight.category]} · {insight.sold} وحدة خلال الفترة الكاملة. آخر 30 يومًا {insight.recent} وحدة مقابل {insight.prior} في الثلاثين السابقة.</p>
          <div className="grid grid-cols-4 gap-2 sm:grid-cols-7">
            {insight.daily.map((qty, index) => <div key={index} className="border-s border-[var(--color-border-subtle)] ps-2">
              <span className="text-xs">{dateFormat.format(dayAt(branch.history.length + index))}</span>
              <strong className="block text-lg tabular-nums">{numberFormat.format(qty)}</strong>
            </div>)}
          </div>
          <p>نموذج الصنف <bdi>{insight.model}</bdi></p>
          <div className="space-y-1 border-t border-[var(--color-border-subtle)] pt-3">
            <h2 className="font-bold">توصية العرض · {actions[insight.action] ?? "للمراجعة"}</h2>
            <p className="leading-7">{insight.advice || "لا تتوفر توصية لهذا الصنف."}</p>
          </div>
        </CardContent>
      </Card>}
      <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(16rem,1fr)]">
        <Card>
          <CardHeader>
            <CardTitle>الطلبات اليومية</CardTitle>
            <CardDescription>{!analytics && "السجل باللون الأخضر والتوقع بالبرتقالي."} لا تشمل الأعداد الطلبات الملغاة.</CardDescription>
            <div className="flex flex-wrap gap-3 pt-2 text-sm">
              <p className="my-auto font-semibold">{branch.label}</p>
              <label className="grid flex-1 gap-1">
                فترة السجل
                <select className={selectClass} value={days} onChange={(event) => setDays(Number(event.target.value))}>
                  {[30, 90, 180].map((value) => <option key={value} value={value}>{value} يومًا</option>)}
                </select>
              </label>
            </div>
          </CardHeader>
          <CardContent>
            <figure>
              <div className="flex h-44 items-end sm:gap-px border-b border-[var(--color-border-subtle)]" dir="ltr" aria-hidden="true">
                {history.map((count, index) => (
                  <span key={index} className="min-w-0 flex-1 bg-[var(--color-action-primary)]" style={{ height: `${100 * count / scale}%` }} />
                ))}
                {projection.map((count, index) => (
                  <span key={index} className="min-w-0 flex-1 bg-[var(--color-action-accent)]" style={{ height: `${100 * count / scale}%` }} />
                ))}
              </div>
              <figcaption dir="ltr" className="mt-2 flex justify-between text-xs text-[var(--color-text-secondary)]">
                <span>{dateFormat.format(dayAt(startOffset))}</span>
                <span>{dateFormat.format(dayAt(branch.history.length + projection.length - 1))}</span>
              </figcaption>
            </figure>
            <section className="mt-5 border-t border-[var(--color-border-subtle)] pt-4 text-sm" data-testid="forecast-page-dayparts">
              <h2 className="font-bold" aria-live="polite">ساعة الذروة بتوقيت اليمن · <bdi dir="ltr">{peak}:00 – {peak + 1}:00</bdi></h2>
              <p className="mt-1 text-[var(--color-text-secondary)]">{numberFormat.format(demand)} طلبًا خلال الفترة المختارة</p>
              {YEMEN_DAYPARTS.map((spec) => {
                const count = spec.hours.reduce((sum, h) => sum + (hours[h] ?? 0), 0);
                const percent = Math.round(100 * count / Math.max(1, demand));
                return <div key={spec.code} className="mt-2 flex items-center gap-3 tabular-nums" data-testid={`forecast-page-daypart-${spec.code}`}>
                  <span className="w-36 shrink-0">
                    {spec.label_ar}{" "}
                    <span className="text-xs text-[var(--color-text-muted)]">
                      (<bdi dir="ltr">{spec.window_label_local}</bdi>)
                    </span>
                  </span>
                  <div className="h-2 flex-1 overflow-hidden rounded bg-[var(--color-border-subtle)]">
                    <div className="h-full bg-[var(--color-action-primary)]" style={{ width: percent + "%" }} />
                  </div>
                  {count === 0 ? (
                    <span className="w-24 text-end text-xs text-[var(--color-text-muted)]">فترة غير نشطة</span>
                  ) : (
                    <span className="w-24 text-end">{numberFormat.format(percent)}٪</span>
                  )}
                </div>;
              })}
            </section>
          </CardContent>
        </Card>

        {analytics ? <Card>
          <CardHeader>
            <CardTitle>قيمة الأصناف المطلوبة</CardTitle>
            <CardDescription>دون الإلغاءات ورسوم التوصيل، وقبل خصم العمولة.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <p className="text-xl font-bold tabular-nums">{numberFormat.format(sales)} ر.ي</p>
            <table className="w-full text-sm">
              <thead><tr><th className="text-start">الصنف</th><th className="text-end">الكمية</th><th className="text-end">المبيعات (ر.ي)</th></tr></thead>
              <tbody>{menu.map((item, i) => (
                <tr key={item.sku} className="border-b border-[var(--color-border-subtle)]">
                  <th scope="row" className="py-2 text-start font-normal">{item.name}</th>
                  <td className="text-end tabular-nums">{numberFormat.format(units[i]!)}</td>
                  <td className="text-end tabular-nums">{numberFormat.format(units[i]! * item.price_yer)}</td>
                </tr>
              ))}</tbody>
            </table>
            <h2 className="font-bold">طلبات شركات التوصيل</h2>
            {["وصّلي", "لقمة", "الطلبات الملغاة من الشركتين"].map((name, i) => (
              <div key={name} className="flex justify-between text-sm"><span>{name}</span>
                <span>{numberFormat.format(sources[i] ?? cancelled)}</span>
              </div>
            ))}
          </CardContent>
        </Card> : <Card>
          <CardHeader>
            <CardTitle>توقع الأيام السبعة التالية</CardTitle>
            <CardDescription>نموذج الأسبوع السابق <bdi>{demo_forecast.model}</bdi></CardDescription>
          </CardHeader>
          <CardContent>
            <p className="pb-3 text-lg font-bold">{numberFormat.format(total)} طلبًا متوقعًا</p>
            <table className="w-full text-sm">
              <thead className="text-[var(--color-text-secondary)]">
                <tr><th scope="col" className="text-start">اليوم</th><th scope="col" className="text-end">الطلبات</th></tr>
              </thead>
              <tbody>
                {branch.forecast.map((count, index) => (
                  <tr key={index} className="border-b border-[var(--color-border-subtle)]">
                    <th scope="row" className="py-2 text-start font-normal">{dateFormat.format(dayAt(branch.history.length + index))}</th>
                    <td className="text-end tabular-nums">{numberFormat.format(count)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>}
      </div>
        </>
      )}
    </div>
  );
}
