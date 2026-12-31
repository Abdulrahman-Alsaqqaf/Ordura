import { display_order_reference } from "@/lib/order_reference";
import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  AlertTriangle,
  ClipboardList,
  RefreshCw,
} from "lucide-react";
import { type ReactNode, useState } from "react";
import { Link } from "react-router-dom";
import { use_api_client } from "@/app/api_client_context";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Button } from "@/components/ui/button";
import { RollingNumber } from "@/components/ui/rolling_number";
import { SegmentedChoice } from "@/components/ui/segmented_choice";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import {
  use_circuit_breakers_query,
  use_sync_events_query,
} from "@/features/catalog/use_outbound_sync_queries";
import { TodayBrief } from "@/features/actions/today_brief";
import { trainingBranchId, trainingSlug } from "@/features/forecasting/connected_history";
import { OrderFlagsBadges, OrderStatusBadge } from "@/features/orders/order_status_badge";
import {
  use_active_integrations_query,
  use_branches_query,
  use_orders_list_query,
  use_orders_summary_query,
} from "@/features/orders/use_orders_queries";
import { cn } from "@/lib/cn";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money, restaurant_amount } from "@/lib/format_money";
import { count_ar, ORDER_FORMS } from "@/lib/plural_ar";
import { relative_time_ar } from "@/lib/relative_time";
import { DECISIONS_REFRESH_MS } from "@/lib/refresh";
import { ChannelBreakdown } from "./channel_breakdown";
import { OrderTrendChart, type TrendMetric } from "./order_trend_chart";
import { PeriodChange } from "./period_change";
import { TopDishes } from "./top_dishes";
import { use_arrivals } from "./use_arrivals";

const PERIOD_OPTIONS: readonly { value: number; label: string }[] = [
  { value: 1, label: "اليوم" },
  { value: 7, label: "آخر 7 أيام" },
  { value: 30, label: "آخر 30 يومًا" },
];

const TREND_METRICS = [
  { value: "orders", label: "الطلبات" },
  { value: "revenue", label: "المبيعات" },
] as const;

const RECENT_ORDERS_PAGE_SIZE = 6;
const LIVE_REFRESH_MS = 30_000;

const TODAY_FORMAT = new Intl.DateTimeFormat("ar-YE-u-nu-latn", {
  weekday: "long",
  day: "numeric",
  month: "long",
  timeZone: "Asia/Aden",
});

const format_count = (value: number) => value.toLocaleString("en-US");
const format_riyals = (value: number) => format_money(`${value}.000`, { currency: "YER" });

function open_recommendations_label(count: number): string {
  if (count === 1) return "توصية مفتوحة";
  if (count === 2) return "توصيتان مفتوحتان";
  return count <= 10 ? `${count} توصيات مفتوحة` : `${count} توصية مفتوحة`;
}

interface KpiValueProps {
  readonly testId: string;
  readonly isPending: boolean;
  readonly isError: boolean;
  readonly className?: string | undefined;
  readonly children: ReactNode;
}

function KpiValue({ testId, isPending, isError, className, children }: KpiValueProps) {
  if (isPending) return <Skeleton className="mt-2 h-8 w-24" />;
  if (isError) return <p className="m-0 mt-1 text-2xl font-bold text-[var(--color-text-secondary)]">—</p>;
  return (
    <p
      data-testid={testId}
      className={cn(
        "m-0 mt-1 text-2xl leading-tight font-bold whitespace-nowrap tabular-nums text-[var(--color-text-primary)] sm:text-3xl",
        className,
      )}
    >
      {children}
    </p>
  );
}

/**
 * **ORDURA Restaurant** dashboard (`/dashboard`).
 * Figures come from `GET /api/v1/orders/summary`, which counts every matching order, and refresh
 * on their own while the page is open.
 */
export function RestaurantDashboardPage() {
  const { user } = use_auth();
  const apiClient = use_api_client();
  const [selectedBranchId, setSelectedBranchId] = useState("");
  const [days, setDays] = useState<number>(30);
  const [metric, setMetric] = useState<TrendMetric>("orders");
  const [trendPartner, setTrendPartner] = useState("");
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [selectedSourceCode, setSelectedSourceCode] = useState<string | null>(null);

  const isTrainingAdmin = Boolean(trainingSlug(user));
  const scopedTrainingBranchId = trainingBranchId(user);
  const branchesQuery = use_branches_query();
  const integrationsQuery = use_active_integrations_query();
  const branches = branchesQuery.data ?? [];

  const activeBranchFilter = selectedBranchId || undefined;
  const includeTraining = Boolean(
    isTrainingAdmin &&
      (!activeBranchFilter ||
        (scopedTrainingBranchId && activeBranchFilter === scopedTrainingBranchId)),
  );

  const summaryQuery = use_orders_summary_query(
    {
      ...(activeBranchFilter ? { branch_id: activeBranchFilter } : {}),
      days,
      ...(includeTraining ? { include_training: true } : {}),
    },
    true,
    LIVE_REFRESH_MS,
  );

  const ordersQuery = use_orders_list_query(
    {
      page: 1,
      page_size: RECENT_ORDERS_PAGE_SIZE,
      sort_by: "placed_at",
      sort_order: "desc",
      ...(activeBranchFilter ? { branch_id: activeBranchFilter } : {}),
      ...(selectedSourceCode ? { source_code: selectedSourceCode } : {}),
      ...(includeTraining ? { include_training: true } : {}),
    },
    true,
    LIVE_REFRESH_MS,
  );

  const breakersQuery = use_circuit_breakers_query({ refetchIntervalMs: 60_000 });
  const failedEventsQuery = use_sync_events_query(
    { sync_status: "FAILED" },
    { refetchIntervalMs: 60_000 },
  );

  const decisionBranchId = activeBranchFilter || branches[0]?.id || "";
  const feedIncludeTraining = Boolean(
    isTrainingAdmin && scopedTrainingBranchId && decisionBranchId === scopedTrainingBranchId,
  );
  const actionFeedQuery = useQuery({
    queryKey: ["dashboard-action-summary", user?.tenant_id, user?.id, decisionBranchId, feedIncludeTraining],
    queryFn: ({ signal }) =>
      apiClient.get_action_feed!(
        {
          branch_id: decisionBranchId,
          ...(feedIncludeTraining ? { include_training: true } : {}),
        },
        { signal },
      ),
    enabled:
      Boolean(decisionBranchId) &&
      Boolean(apiClient.get_action_feed) &&
      (user?.role === "RESTAURANT_ADMIN" || user?.role === "BRANCH_SUPERVISOR"),
    refetchInterval: DECISIONS_REFRESH_MS,
    retry: false,
    staleTime: 60_000,
  });

  const isZeroBranchSupervisor =
    user?.role === "BRANCH_SUPERVISOR" && (user.assigned_branch_ids?.length ?? 0) === 0;

  const summary = summaryQuery.data;
  const recentOrders = ordersQuery.data?.items ?? [];
  const openBreakersCount = (breakersQuery.data ?? []).filter(
    (cb) => cb.state === "OPEN" || cb.state === "HALF_OPEN",
  ).length;
  const failedEventsCount = (failedEventsQuery.data ?? []).length;
  const syncIssueCount = openBreakersCount + failedEventsCount;

  // A partner without orders in the period leaves the breakdown, but its filter stays active.
  const selectedPartnerName =
    summary?.partner_counts?.find((p) => p.source_code === selectedSourceCode)?.source_name ??
    recentOrders.find((o) => o.source_code === selectedSourceCode)?.source_name ??
    "شركة محددة";
  const periodLabel = PERIOD_OPTIONS.find((opt) => opt.value === days)!.label;
  const hasMetadataError = branchesQuery.isError || integrationsQuery.isError;

  const handleRefresh = () => {
    setIsRefreshing(true);
    void Promise.allSettled(
      [summaryQuery, ordersQuery, branchesQuery, integrationsQuery, actionFeedQuery].map((query) => query.refetch()),
    ).then(() => setIsRefreshing(false));
  };

  const pendingDecisionsCount = actionFeedQuery.data?.counts.pending ?? 0;
  const totalAttention = (summary?.attention_count ?? 0) + pendingDecisionsCount;
  const orderAttentionCount = summary?.attention_count ?? 0;
  const attentionParts = [
    pendingDecisionsCount > 0 ? open_recommendations_label(pendingDecisionsCount) : null,
    orderAttentionCount > 0 ? `طلبات للمراجعة: ${orderAttentionCount}` : null,
    syncIssueCount > 0 ? `تعديلات لم تصل: ${syncIssueCount}` : null,
  ].filter((part) => part !== null);
  const cancelledCount = summary?.status_counts?.CANCELLED ?? 0;

  // One branch decides both the forecast for today and the best sellers.
  const activeBranches = branches.filter((branch) => branch.is_active);
  const insightBranchId = activeBranchFilter ?? (activeBranches.length === 1 ? activeBranches[0]!.id : undefined);
  const insightsWithHistory = Boolean(isTrainingAdmin && insightBranchId === scopedTrainingBranchId);
  const insightsQuery = useQuery({
    queryKey: ["dashboard-item-insights", user?.tenant_id, user?.id, insightBranchId, insightsWithHistory],
    queryFn: ({ signal }) => apiClient.get_item_insights!(insightBranchId!, { signal }, insightsWithHistory),
    enabled: Boolean(insightBranchId && apiClient.get_item_insights),
    retry: 1,
    staleTime: 10 * 60_000,
  });
  const todayLabel = new Date(Date.now() + 3 * 3_600_000).toISOString().slice(0, 10); // Yemen is UTC+3
  const expectedToday = insightsQuery.data?.orders_forecast?.days.find((day) => day.date === todayLabel)?.expected;

  const arrivedIds = use_arrivals(
    recentOrders.map((order) => order.id),
    `${selectedBranchId}|${selectedSourceCode ?? ""}`,
    ordersQuery.isSuccess && !ordersQuery.isPlaceholderData,
  );
  const latestOrderAt = selectedSourceCode ? undefined : recentOrders[0]?.placed_at;
  const comparison =
    summary && summary.previous_orders_count != null && summary.previous_orders_count > 0
      ? { orders: summary.previous_orders_count, revenue: summary.previous_revenue_yer ?? "0.000", days: summary.days }
      : null;
  // In a fixed order: the busiest company changes with the period, its button should not move.
  const trendPartners = (summary?.partner_counts ?? [])
    .filter((partner) => partner.trend_series?.length)
    .sort((a, b) => a.source_code.localeCompare(b.source_code));
  const trendPartnerRow = trendPartners.find((partner) => partner.source_code === trendPartner);
  const revenue = days === 1 ? summary?.today_revenue_yer : summary?.period_revenue_yer;

  return (
    <div className="space-y-4">
      {/* Single-Row Compact Header & Filters */}
      <header className="flex flex-col gap-2.5 md:flex-row md:items-center md:justify-between">
        <div>
          <h1 className="m-0 text-2xl leading-tight font-bold text-[var(--color-text-primary)]">
            نظرة عامة
          </h1>
          <p className="m-0 mt-1 text-sm text-[var(--color-text-secondary)]">
            {TODAY_FORMAT.format(new Date())}
            {latestOrderAt ? `، آخر طلب وصل ${relative_time_ar(latestOrderAt)}` : ""}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {branches.length > 0 ? (
            <Select
              aria-label="تصفية حسب الفرع"
              wrapperClassName="w-auto min-w-[10.5rem]"
              value={selectedBranchId}
              onChange={(e) => setSelectedBranchId(e.target.value)}
              className="h-9 text-xs"
            >
              <option value="">كل الفروع</option>
              {branches.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </Select>
          ) : null}

          <SegmentedChoice label="الفترة الزمنية" options={PERIOD_OPTIONS} value={days} onChange={setDays} />

          <Button
            variant="outline"
            size="sm"
            isLoading={isRefreshing}
            onClick={handleRefresh}
          >
            {!isRefreshing ? <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> : null}
            تحديث
          </Button>
        </div>
      </header>

      {isZeroBranchSupervisor ? (
        <div
          role="status"
          className="flex items-start gap-2.5 rounded-[var(--primitive-radius-lg)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-3.5 text-sm text-[var(--color-status-warning-fg)]"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <p className="m-0 leading-relaxed">
            لا توجد فروع مسندة لحسابك حالياً. تواصل مع مدير المطعم لإسناد فرع واحد على الأقل
            لعرض بيانات التشغيل.
          </p>
        </div>
      ) : null}

      {hasMetadataError ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--primitive-radius-lg)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] px-4 py-2.5 text-xs text-[var(--color-status-warning-fg)]"
        >
          <span>
            تعذّر تحميل بيانات{" "}
            {branchesQuery.isError && integrationsQuery.isError
              ? "الفروع والقنوات النشطة"
              : branchesQuery.isError
                ? "الفروع"
                : "القنوات النشطة"}
            ؛ القيم المتأثرة معروضة كـ «—» حتى إعادة المحاولة.
          </span>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              if (branchesQuery.isError) void branchesQuery.refetch();
              if (integrationsQuery.isError) void integrationsQuery.refetch();
            }}
            className="h-7 px-2 text-xs text-current"
          >
            إعادة المحاولة
          </Button>
        </div>
      ) : null}

      {/* One strip: the money first, then the counts that explain it. */}
      <section
        aria-label="ملخص المؤشرات التشغيلية"
        className="grid grid-cols-2 gap-px overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-border)] xl:grid-cols-[1.7fr_1fr_1fr_1.3fr]"
      >
        <div className="col-span-2 bg-[var(--comp-card-bg)] p-4 sm:p-5 xl:col-span-1">
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">مبيعات {periodLabel}</p>
          <KpiValue
            testId="kpi-period-revenue"
            isPending={summaryQuery.isPending}
            isError={summaryQuery.isError}
            className="text-3xl sm:text-4xl"
          >
            <RollingNumber value={Math.round(Number(revenue ?? 0))} format={format_riyals} />
          </KpiValue>
          <p className="m-0 mt-1 text-xs tabular-nums text-[var(--color-text-secondary)]">
            {comparison ? (
              <PeriodChange
                current={Number(revenue)}
                previous={Number(comparison.revenue)}
                previousOrders={comparison.orders}
                previousText={format_money(comparison.revenue, { currency: "YER" })}
                days={comparison.days}
              />
            ) : (
              "دون رسوم التوصيل"
            )}
          </p>
        </div>

        <div className="bg-[var(--comp-card-bg)] p-4 sm:p-5">
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">طلبات {periodLabel}</p>
          <KpiValue testId="kpi-total-orders" isPending={summaryQuery.isPending} isError={summaryQuery.isError}>
            <RollingNumber value={summary?.period_orders_count ?? 0} format={format_count} />
          </KpiValue>
          <p className="m-0 mt-1 text-xs tabular-nums text-[var(--color-text-secondary)]">
            {comparison ? (
              <PeriodChange
                current={summary?.period_orders_count ?? 0}
                previous={comparison.orders}
                previousOrders={comparison.orders}
                previousText={count_ar(comparison.orders, ORDER_FORMS)}
                days={comparison.days}
              />
            ) : summary ? (
              `${format_count(summary.total_orders)} منذ بدء التشغيل`
            ) : (
              "—"
            )}
            {cancelledCount > 0 ? `، والملغى ${format_count(cancelledCount)}` : null}
          </p>
        </div>

        <Link
          to="/cashier"
          className="group block bg-[var(--comp-card-bg)] p-4 transition-colors hover:bg-[var(--color-bg-canvas)] sm:p-5"
        >
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">طلبات لم تُسلَّم بعد</p>
          <KpiValue testId="kpi-active-orders" isPending={summaryQuery.isPending} isError={summaryQuery.isError}>
            <RollingNumber value={summary?.active_orders_count ?? 0} format={format_count} />
          </KpiValue>
          <p className="m-0 mt-1 text-xs text-[var(--color-text-secondary)] group-hover:underline">
            {(summary?.active_orders_count ?? 0) > 0 ? "افتح شاشة الكاشير" : "كل الطلبات سُلّمت"}
          </p>
        </Link>

        <Link
          to={syncIssueCount > 0 && totalAttention === 0 ? "/catalog/sync" : "/actions"}
          className="group col-span-2 block bg-[var(--comp-card-bg)] p-4 transition-colors hover:bg-[var(--color-bg-canvas)] sm:p-5 xl:col-span-1"
        >
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">بنود تحتاج مراجعتك</p>
          <KpiValue
            testId="kpi-attention-count"
            isPending={summaryQuery.isPending}
            isError={summaryQuery.isError}
            className={totalAttention + syncIssueCount > 0 ? "text-[var(--color-text-accent)]" : undefined}
          >
            <RollingNumber value={totalAttention + syncIssueCount} format={format_count} />
          </KpiValue>
          <p className="m-0 mt-1 text-xs text-[var(--color-text-secondary)] group-hover:underline">
            {attentionParts.length > 0 ? attentionParts.join("، ") : "لا شيء ينتظرك"}
          </p>
        </Link>
      </section>

      {summaryQuery.isError ? (
        <ErrorState
          icon={<AlertCircle className="h-6 w-6" aria-hidden="true" />}
          title="تعذّر تحميل بيانات لوحة التشغيل"
          description="تحقق من اتصال الخدمة ثم أعد المحاولة."
          onRetry={handleRefresh}
          isRetrying={isRefreshing}
        />
      ) : (
        <>
          {/* Row 2: Asymmetric Bento — Order Trend Area Chart + White Partner Breakdown */}
          <div className="grid gap-4 xl:grid-cols-[1.65fr_1fr]">
            <section
              aria-label="حركة الطلبات"
              className="rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-3.5 sm:p-5 "
            >
              <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                <div className="space-y-0.5">
                  <h2 className="m-0 text-base font-bold text-[var(--color-text-primary)]">
                    حركة الطلبات
                  </h2>
                  <p className="m-0 text-xs text-[var(--color-text-secondary)]">
                    {`${metric === "orders" ? "عدد الطلبات" : "المبيعات بآلاف الريالات"} في كل ${days === 1 ? "ساعة" : "يوم"}`}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {trendPartners.length > 1 ? (
                    <SegmentedChoice
                      label="شركة التوصيل في الرسم"
                      options={[
                        { value: "", label: "كل الشركات" },
                        ...trendPartners.map((partner) => ({ value: partner.source_code, label: partner.source_name })),
                      ]}
                      value={trendPartnerRow?.source_code ?? ""}
                      onChange={setTrendPartner}
                    />
                  ) : null}
                  <SegmentedChoice
                    label="ما يعرضه الرسم"
                    options={TREND_METRICS}
                    value={metric}
                    onChange={setMetric}
                  />
                </div>
              </div>

              <OrderTrendChart
                data={trendPartnerRow?.trend_series ?? summary?.trend_series ?? []}
                loading={summaryQuery.isPending}
                days={summary?.days ?? days}
                metric={metric}
                expectedToday={trendPartnerRow ? undefined : expectedToday}
              />
            </section>

            <section
              aria-label="ملخص اليوم والقرارات"
              className="flex flex-col rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-4 sm:p-5"
            >
              <h2 className="m-0 mb-3 text-base font-bold text-[var(--color-text-primary)]">موجز اليوم</h2>
              {actionFeedQuery.data ? (
                <TodayBrief brief={actionFeedQuery.data.owner_daily_brief} className="flex-1" />
              ) : (
                <dl className="m-0 flex-1 divide-y divide-[var(--color-border-subtle)] text-sm">
                  {[
                    ["طلبات اليوم", (summary?.today_orders_count ?? 0).toLocaleString("en-US")],
                    ["مبيعات اليوم", format_money(summary?.today_revenue_yer, { currency: "YER" })],
                    ["تطبيقات مرتبطة", String(integrationsQuery.data?.length ?? 0)],
                  ].map(([label, value]) => (
                    <div key={label} className="flex justify-between gap-4 py-2.5 first:pt-0">
                      <dt className="text-[var(--color-text-secondary)]">{label}</dt>
                      <dd className="m-0 font-semibold tabular-nums text-[var(--color-text-primary)]">{value}</dd>
                    </div>
                  ))}
                </dl>
              )}
              <Button asChild variant="outline" className="mt-4 self-start">
                <Link to="/actions">
                  فتح مركز القرار{pendingDecisionsCount > 0 ? ` (${pendingDecisionsCount})` : ""}
                </Link>
              </Button>
            </section>
          </div>

          {insightsQuery.data ? <TopDishes items={insightsQuery.data.items} /> : null}

          {/* Row 3: Latest Orders Clean Table + Today Summary & Decisions Card */}
          <div className="grid gap-4 xl:grid-cols-[1.65fr_1fr]">
            <section
              aria-label="أحدث الطلبات"
              className="overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)]"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--color-border-subtle)] px-5 py-3.5">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="m-0 text-base font-bold text-[var(--color-text-primary)]">
                    أحدث الطلبات
                  </h2>
                  {selectedSourceCode ? (
                    <button
                      type="button"
                      className="inline-flex min-h-7 cursor-pointer items-center rounded-[var(--primitive-radius-sm)] bg-[var(--color-bg-brand-subtle)] px-2 text-xs font-semibold text-[var(--color-text-brand)]"
                      aria-label="إلغاء تصفية الشركة"
                      onClick={() => setSelectedSourceCode(null)}
                    >
                      {selectedPartnerName} ×
                    </button>
                  ) : null}
                </div>
                <Link
                  to="/orders"
                  className="text-xs font-semibold text-[var(--color-text-brand)] hover:underline"
                >
                  عرض جميع الطلبات
                </Link>
              </div>

              {ordersQuery.isPending ? (
                <div className="space-y-3 p-5" aria-label="جارٍ تحميل الطلبات" role="status">
                  {Array.from({ length: 5 }).map((_, i) => (
                    <Skeleton key={i} className="h-10 w-full" />
                  ))}
                </div>
              ) : recentOrders.length === 0 ? (
                <div className="p-6">
                  <EmptyState
                    icon={<ClipboardList className="h-6 w-6" aria-hidden="true" />}
                    title="لا توجد طلبات مطابقة"
                    description="ستظهر أحدث الطلبات الواردة من شركات التوصيل هنا فور وصولها."
                  />
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="recent-orders w-full border-collapse text-start text-sm">
                    <thead>
                      <tr className="border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)]/70 text-xs font-semibold text-[var(--color-text-secondary)]">
                        <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                          رقم الطلب
                        </th>
                        <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                          شركة التوصيل
                        </th>
                        <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                          حالة التسليم للموصل
                        </th>
                        <th scope="col" className="px-4 py-3 text-end whitespace-nowrap">
                          القيمة
                        </th>
                        <th scope="col" className="px-4 py-3 text-end whitespace-nowrap">
                          الوقت
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--color-border-subtle)]">
                      {recentOrders.map((order) => (
                        <tr
                          key={order.id}
                          data-arrived={arrivedIds.has(order.id) || undefined}
                          className="transition-colors hover:bg-[var(--color-bg-canvas)]"
                        >
                          <td className="px-4 py-3 whitespace-nowrap">
                            <Link
                              to={`/orders/${encodeURIComponent(order.id)}`}
                              className="ltr-isolate font-mono text-xs font-semibold text-[var(--color-text-brand)] hover:underline"
                            >
                              {display_order_reference(order.external_order_id)}
                            </Link>
                          </td>
                          <td className="px-4 py-3 whitespace-nowrap">
                            <span className="inline-flex items-center gap-2 text-xs text-[var(--color-text-primary)]">
                              <PartnerMonogram
                                code={order.source_code}
                                name={order.source_name}
                                size="sm"
                              />
                              {order.source_name}
                            </span>
                          </td>
                          <td className="px-4 py-3">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <OrderStatusBadge status={order.status} />
                              <OrderFlagsBadges
                                hasQualityWarning={order.has_quality_warning}
                                statusConflict={order.status_conflict}
                              />
                            </div>
                          </td>
                          <td className="px-4 py-3 text-end text-xs font-bold tabular-nums whitespace-nowrap text-[var(--color-text-primary)]">
                            {format_money(restaurant_amount(order), { currency: order.currency })}
                          </td>
                          <td className="px-4 py-3 text-end text-xs tabular-nums whitespace-nowrap text-[var(--color-text-secondary)]">
                            <time dateTime={order.placed_at} title={format_datetime_ar(order.placed_at)}>
                              {relative_time_ar(order.placed_at)}
                            </time>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            <ChannelBreakdown
              partners={summary?.partner_counts ?? []}
              periodOrders={summary?.period_orders_count ?? 0}
              periodLabel={periodLabel}
              loading={summaryQuery.isPending}
              selected={selectedSourceCode}
              onSelect={setSelectedSourceCode}
              syncIssueCount={syncIssueCount}
            />
          </div>
        </>
      )}
    </div>
  );
}
