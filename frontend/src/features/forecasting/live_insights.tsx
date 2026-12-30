import { Printer } from "lucide-react";
import { lazy, Suspense, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import {
  does_180d_window_overlap_synthetic_archive,
  resolve_insights_data_source,
  archive_window,
  trainingBranchId,
  trainingSlug,
} from "./connected_history";
import { useQuery } from "@tanstack/react-query";
import { use_api_client } from "@/app/api_client_context";
import { use_auth } from "@/features/auth/auth_context";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { DaypartForecastPanel } from "@/features/forecasting/daypart_forecast_panel";
import { ForecastQualityCard } from "@/features/forecasting/forecast_quality_card";
import { ForecastBoard } from "@/features/forecasting/forecast_board";
import { Skeleton } from "@/components/ui/skeleton";
import { MappingHealthPanel } from "@/features/forecasting/mapping_health_panel";
import { PartnerScorecardPanel } from "@/features/forecasting/partner_scorecard_panel";
import { build_insights_print_html, open_and_print_html } from "@/lib/print_document";

const PromoImpactPanel = lazy(() =>
  import("@/features/forecasting/promo_impact_panel").then((m) => ({ default: m.PromoImpactPanel })),
);

const labels: Record<string, string> = {
  STAR: "رائج وعالي القيمة", TRAFFIC_DRIVER: "كثير الطلب", HIGH_TICKET_NICHE: "مرتفع القيمة وأقل طلبًا",
  UNDERPERFORMER: "منخفض الأداء", INSUFFICIENT_DATA: "بيانات غير كافية",
};

type InsightsTabId = "forecast" | "dayparts" | "scorecard" | "mapping" | "promo_impact";

const TrainingHistory = lazy(() => import("./forecast_page").then(m => ({ default: m.ForecastPage })));

export function LiveInsights({ analytics = false }: { analytics?: boolean }) {
  const { user } = use_auth();
  const [params, setParams] = useSearchParams();
  const slug = trainingSlug(user);
  if (!slug) return <OperationalInsights analytics={analytics} />;
  const { source: selected, invalidSourceRequested } = resolve_insights_data_source(
    params.get("source"),
  );
  const sourceControl = (
    <div className="flex flex-wrap gap-2" role="group" aria-label="مصدر البيانات">
      {(["combined", "connected"] as const).map(source =>
        <button key={source} type="button" aria-pressed={selected === source}
          className="min-h-10 cursor-pointer rounded-[var(--primitive-radius-lg)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-4 text-sm font-medium text-[var(--color-text-secondary)] transition-colors hover:text-[var(--color-text-primary)] aria-pressed:border-transparent aria-pressed:bg-[var(--color-action-primary)] aria-pressed:font-semibold aria-pressed:text-[var(--color-action-primary-fg)]"
          onClick={() => setParams({ source })}>
          {source === "combined" ? "كل الطلبات" : "طلبات الكاشير فقط"}
        </button>)}
    </div>
  );
  return <div className="space-y-4">
    {invalidSourceRequested ? (
      <p
        role="status"
        data-testid="invalid-source-fallback-notice"
        className="rounded-md border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] px-3 py-2 text-xs text-[var(--color-status-warning-fg)]"
      >
        قيمة مصدر البيانات في الرابط غير معروفة — تم العرض تلقائيًا على المبيعات الحية المتصلة فقط دون دمج السجل التاريخي.
      </p>
    ) : null}
    {selected !== "training" ? <OperationalInsights analytics={analytics} combined={selected === "combined"} sourceControl={sourceControl} /> :
      <Suspense fallback={<p role="status">جارٍ تحميل السجل…</p>}>
        <TrainingHistory key={slug} analytics={analytics} />
      </Suspense>}
  </div>;
}

function OperationalInsights({ analytics, combined = false, sourceControl }: {
  analytics: boolean; combined?: boolean; sourceControl?: ReactNode;
}) {
  const { user } = use_auth();
  const client = use_api_client();
  const [selected, setSelected] = useState("");
  const [activeTab, setActiveTab] = useState<InsightsTabId>("forecast");
  const scope = [user?.tenant_id, user?.id, user?.role, user?.assigned_branch_ids];
  const enabled = !!user?.tenant_id && ["RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"].includes(user.role);
  const branches = useQuery({
    queryKey: ["insight-branches", ...scope],
    queryFn: ({ signal }) => client.list_branches({ signal }), enabled,
  });
  const active = branches.data?.filter(b => b.is_active && (user?.role === "RESTAURANT_ADMIN" ||
    user?.assigned_branch_ids?.includes(b.id))) ?? [];
  const branch = active.find(b => b.id === selected) ?? active[0];
  const scopedTrainingBranchId = trainingBranchId(user);
  const combinedRequested = Boolean(
    combined && branch && scopedTrainingBranchId && branch.id === scopedTrainingBranchId,
  );
  const report = useQuery({
    queryKey: ["item-insights", ...scope, branch?.id, combinedRequested],
    queryFn: ({ signal }) => client.get_item_insights!(branch!.id, { signal }, combinedRequested),
    enabled: enabled && !!branch && !!client.get_item_insights && activeTab === "forecast",
    retry: 1,
    refetchInterval: 120000,
  });
  const today = useQuery({
    queryKey: ["insights-today", ...scope, branch?.id, combinedRequested],
    queryFn: ({ signal }) => client.get_order_summary!(
      { branch_id: branch!.id, days: 1, include_training: combinedRequested }, { signal }),
    enabled: enabled && !!branch && !!client.get_order_summary && !!report.data?.orders_forecast,
    retry: 1,
    refetchInterval: 120000,
  });
  if (!enabled) return <p role="status">لا تتوفر صلاحية التحليل لهذا الحساب.</p>;
  if (branches.isError || (activeTab === "forecast" && report.isError)) {
    return <p role="alert">تعذّر تحميل سجل الفرع. تحقق من صلاحية عرض الطلبات وأعد المحاولة.</p>;
  }
  if (branches.isPending) return <p role="status">جارٍ تحميل الفروع…</p>;
  if (!branch) return <p role="status">لا يوجد فرع نشط متاح لحسابك.</p>;
  const data = report.data;
  const windowOverlapsArchive = data
    ? does_180d_window_overlap_synthetic_archive(data.through)
    : false;
  const board = data?.orders_forecast?.backtest?.length ? data.orders_forecast : null;
  const pageTitle = analytics ? "تحليل الأصناف" : "توقع الطلبات";

  const tabs: ReadonlyArray<{ id: InsightsTabId; label: string }> = [
    { id: "forecast", label: "توقع الطلبات" },
    { id: "dayparts", label: "فترات العمل والقنوات" },
    { id: "scorecard", label: "أداء الشركاء والمستحقات" },
    { id: "mapping", label: "صحة ربط الكتالوج" },
    { id: "promo_impact", label: "أثر العروض" },
  ];

  return <div className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="text-xl font-bold">{pageTitle}</h1>
        {board ? null : <Badge variant={combinedRequested ? "info" : "success"} data-testid="insights-source-badge">
          {combinedRequested ? "اختيار المصدر: سجل مشترك" : "بيانات حية متصلة"}
        </Badge>}
      </div>
      <div className="flex flex-wrap items-center gap-2">
      {sourceControl}
      {activeTab === "forecast" && data && (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            open_and_print_html(
              build_insights_print_html({
                title: pageTitle,
                branchName: branch.name,
                through: data.through,
                orders: data.orders,
                sourceLabel: !combinedRequested
                  ? "مبيعات الكاشير المتصلة"
                  : windowOverlapsArchive
                    ? `اختيار المصدر: السجل المشترك (يُضمّن السجل التاريخي ${archive_window().start}–${archive_window().end} عند استيفاء أهلية ربط الفرع وتقاطع النافذة)`
                    : "اختيار المصدر: السجل المشترك (بيانات حية فقط — نافذة التقرير خارج نطاق السجل التاريخي)",
                categoryLabels: labels,
                items: data.items,
              }),
            )
          }
        >
          <Printer className="h-4 w-4" aria-hidden="true" />
          طباعة / PDF
        </Button>
      )}
      </div>
    </div>

    <div className="flex flex-wrap items-end justify-between gap-3">
      {active.length > 1 ? <label className="grid max-w-sm gap-1">الفرع
        <select value={branch.id} onChange={e => setSelected(e.target.value)} className="min-h-11 rounded-md border bg-[var(--color-bg-surface)] px-3">
          {active.map(b => <option key={b.id} value={b.id}>{b.name}</option>)}
        </select>
      </label> : <p className="m-0 text-sm text-[var(--color-text-secondary)]">{branch.name}</p>}

      <div
        role="tablist"
        aria-label="أقسام التنبؤ والأداء"
        className="flex flex-wrap gap-1.5 rounded-lg border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-1"
      >
        {tabs.map((tab) => {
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
    </div>

    {activeTab === "dayparts" ? (
      <DaypartForecastPanel branchId={branch.id} includeTraining={combinedRequested} />
    ) : activeTab === "scorecard" ? (
      <PartnerScorecardPanel branchId={branch.id} includeTraining={combinedRequested} />
    ) : activeTab === "mapping" ? (
      <MappingHealthPanel branchId={branch.id} />
    ) : activeTab === "promo_impact" ? (
      <Suspense fallback={<p role="status">جارٍ تحميل أثر العروض…</p>}>
        <PromoImpactPanel branchId={branch.id} />
      </Suspense>
    ) : !data ? (
      <div role="status" className="space-y-4">
        <span className="sr-only">جارٍ تحليل الطلبات…</span>
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-72 w-full" />
        <Skeleton className="h-56 w-full" />
      </div>
    ) : board ? (
      <ForecastBoard
        forecast={board}
        items={data.items}
        evaluation={data.evaluation}
        orders={data.orders}
        todayOrders={today.data?.today_orders_count}
      />
    ) : <>
      <ForecastQualityCard
        evaluation={data.evaluation}
        isTrainingOverlay={combinedRequested && windowOverlapsArchive}
        sourceMode={
          combinedRequested && windowOverlapsArchive ? "combined_requested" : "live"
        }
      />
      {combinedRequested ? (
        windowOverlapsArchive ? (
          <p
            data-testid="combined-reconciliation-notice"
            className="text-xs leading-relaxed text-[var(--color-text-secondary)]"
          >
            سجل مشترك: يُضاف السجل التاريخي (<bdi dir="ltr">{archive_window().start}</bdi> ←{" "}
            <bdi dir="ltr">{archive_window().end}</bdi>) عند الأهلية إلى المبيعات الحية بتوقيت اليمن.
          </p>
        ) : (
          <p
            data-testid="combined-reconciliation-notice"
            className="text-xs leading-relaxed text-[var(--color-text-secondary)]"
          >
            سجل مشترك: نافذة التقرير الحالية خارج نطاق السجل التاريخي — النتائج من المبيعات الحية فقط بتوقيت اليمن.
          </p>
        )
      ) : null}
      <p data-testid="item-insights-orders-summary">
        آخر 180 يومًا حتى <bdi>{data.through}</bdi> · {data.orders}{" "}
        {combinedRequested && windowOverlapsArchive
          ? "طلبًا في نتائج التقرير (وفق أهلية المصدر المختار)."
          : "طلبًا مسلّمًا للمندوب بأصناف نشطة مرتبطة بالكتالوج."}
      </p>
      {!data.items.length && <p role="status">لا توجد مبيعات مرتبطة بأصناف هذا الفرع بعد.</p>}
      {data.items.map(item => <Card key={item.sku}>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
          <CardTitle>{item.name}</CardTitle>
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            {item.confidence_level === "INSUFFICIENT_DATA" ? (
              <Badge variant="warning">بيانات غير كافية</Badge>
            ) : item.wape !== null && item.wape !== undefined && item.mae !== null && item.mae !== undefined ? (
              <Badge variant="neutral">
                MAE {item.mae.toFixed(2)} · WAPE {(item.wape * 100).toFixed(1)}٪
              </Badge>
            ) : null}
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          <p>{labels[item.category]} · {item.sold} وحدة. آخر 30 يومًا {item.recent} مقابل {item.prior} في الشهر السابق.</p>
          {item.insufficient_data_reason ? (
            <p className="text-xs text-[var(--color-status-warning-fg)]">{item.insufficient_data_reason}</p>
          ) : null}
          {item.daily.length ? <div className="grid grid-cols-4 gap-3 sm:grid-cols-7">
            {item.daily.map((qty, i) => <div key={i} className="border-s ps-2">
              {new Date(Date.parse(data.through) + 86400000 * (i + 1)).toLocaleDateString("ar-YE", { day:"numeric", month:"short", timeZone:"Asia/Aden" })}
              <strong className="block text-lg">{qty}</strong>
            </div>)}
          </div> : <p>سجل البيع غير كافٍ لتوقع الأسبوع القادم.</p>}
          <h2 className="font-bold">توصية العرض</h2>
          <p>{item.advice || "لا توجد توصية حاليًا."}</p>
        </CardContent>
      </Card>)}
    </>}
  </div>;
}
