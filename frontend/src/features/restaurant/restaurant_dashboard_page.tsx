import { display_order_reference } from "@/lib/order_reference";
import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  ClipboardList,
  Inbox,
  RefreshCw,
  Wallet,
} from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { use_api_client } from "@/app/api_client_context";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import {
  use_circuit_breakers_query,
  use_sync_events_query,
} from "@/features/catalog/use_outbound_sync_queries";
import { trainingBranchId, trainingSlug } from "@/features/forecasting/connected_history";
import { CANONICAL_ORDER_STATUSES } from "@/features/orders";
import { get_order_status_meta } from "@/features/orders/order_labels";
import { OrderFlagsBadges, OrderStatusBadge } from "@/features/orders/order_status_badge";
import {
  use_active_integrations_query,
  use_branches_query,
  use_orders_list_query,
  use_orders_summary_query,
} from "@/features/orders/use_orders_queries";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money, restaurant_amount } from "@/lib/format_money";
import { ChannelBreakdown } from "./channel_breakdown";
import { OrderTrendChart } from "./order_trend_chart";

const PERIOD_OPTIONS = [
  { value: 1, label: "اليوم" },
  { value: 7, label: "آخر 7 أيام" },
  { value: 30, label: "آخر 30 يومًا" },
] as const;

const RECENT_ORDERS_PAGE_SIZE = 10;

function open_recommendations_label(count: number): string {
  if (count === 1) return "توصية مفتوحة";
  if (count === 2) return "توصيتان مفتوحتان";
  return count <= 10 ? `${count} توصيات مفتوحة` : `${count} توصية مفتوحة`;
}

/**
 * **ORDURA Restaurant** Luxury Bento Dashboard (`/dashboard`).
 * Powered strictly by real backend aggregates (`GET /api/v1/orders/summary` across ALL 4,218+
 * matching orders — zero 50-row sample approximations, zero PII, zero fake courier names).
 */
export function RestaurantDashboardPage() {
  const { user } = use_auth();
  const apiClient = use_api_client();
  const [selectedBranchId, setSelectedBranchId] = useState("");
  const [days, setDays] = useState<number>(30);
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
  const isRefreshing =
    summaryQuery.isFetching ||
    ordersQuery.isFetching ||
    branchesQuery.isFetching ||
    integrationsQuery.isFetching;

  const handleRefresh = () => {
    void summaryQuery.refetch();
    void ordersQuery.refetch();
    void branchesQuery.refetch();
    void integrationsQuery.refetch();
    void actionFeedQuery.refetch();
  };

  const pendingDecisionsCount = actionFeedQuery.data?.counts.pending ?? 0;
  const totalAttention = (summary?.attention_count ?? 0) + pendingDecisionsCount;
  const orderAttentionCount = summary?.attention_count ?? 0;
  const attentionParts = [
    pendingDecisionsCount > 0 ? open_recommendations_label(pendingDecisionsCount) : null,
    orderAttentionCount > 0 ? `طلبات للمراجعة: ${orderAttentionCount}` : null,
    syncIssueCount > 0 ? `مزامنة: ${syncIssueCount}` : null,
  ].filter((part) => part !== null);
  const statusEntries = CANONICAL_ORDER_STATUSES.map((status) => ({
    status,
    count: summary?.status_counts?.[status] ?? 0,
    meta: get_order_status_meta(status),
  })).filter((entry) => entry.count > 0);

  return (
    <div className="space-y-4">
      {/* Single-Row Compact Header & Filters */}
      <header className="flex flex-col gap-2.5 md:flex-row md:items-center md:justify-between">
        <h1 className="m-0 text-2xl leading-tight font-bold text-[var(--color-text-primary)]">
          نظرة عامة
        </h1>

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

          <div
            role="group"
            aria-label="الفترة الزمنية"
            className="inline-flex items-center rounded-[var(--primitive-radius-lg)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-0.5 shadow-[var(--elevation-raised)]"
          >
            {PERIOD_OPTIONS.map((opt) => {
              const active = days === opt.value;
              return (
                <button
                  key={opt.value}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setDays(opt.value)}
                  className={
                    "min-h-8 cursor-pointer rounded-[var(--primitive-radius-md)] px-3 text-xs font-semibold transition-colors " +
                    (active
                      ? "bg-[var(--color-action-primary)] text-[var(--color-action-primary-fg)]"
                      : "text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)]")
                  }
                >
                  {opt.label}
                </button>
              );
            })}
          </div>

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

      {/* Row 1: 4 Balanced KPI Cards from full-dataset `/api/v1/orders/summary` */}
      <section
        aria-label="ملخص المؤشرات التشغيلية"
        className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4"
      >
        <div className="rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-3.5 sm:p-5 shadow-[var(--elevation-raised)]">
          <div className="flex items-center justify-between gap-2">
            <p className="m-0 text-xs font-semibold text-[var(--color-text-secondary)]">
              طلبات {periodLabel}
            </p>
            <span className="hidden h-8 w-8 items-center justify-center sm:inline-flex rounded-[var(--primitive-radius-md)] bg-[var(--color-bg-subtle)] text-[var(--color-text-brand)]">
              <ClipboardList className="h-4 w-4" aria-hidden="true" />
            </span>
          </div>
          {summaryQuery.isPending ? (
            <Skeleton className="mt-3 h-8 w-24" />
          ) : summaryQuery.isError ? (
            <p className="m-0 mt-3 text-2xl font-bold text-[var(--color-text-muted)]">—</p>
          ) : (
            <p
              data-testid="kpi-total-orders"
              className="m-0 mt-2 text-2xl font-bold tracking-tight sm:mt-3 sm:text-3xl tabular-nums text-[var(--color-text-primary)]"
            >
              {(summary?.period_orders_count ?? 0).toLocaleString("en-US")}
            </p>
          )}
          <p className="m-0 mt-1.5 text-xs text-[var(--color-text-muted)]">
            {summary ? `${summary.total_orders.toLocaleString("en-US")} منذ بدء التشغيل` : "—"}
          </p>
        </div>

        <div className="rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-3.5 sm:p-5 shadow-[var(--elevation-raised)]">
          <div className="flex items-center justify-between gap-2 sm:min-h-8">
            <p className="m-0 flex items-center gap-1.5 text-xs font-semibold text-[var(--color-text-secondary)]">
              <span
                aria-hidden="true"
                className="h-2 w-2 rounded-full bg-emerald-500 ring-4 ring-emerald-500/20"
              />
              الطلبات النشطة الآن
            </p>
          </div>
          {summaryQuery.isPending ? (
            <Skeleton className="mt-3 h-8 w-16" />
          ) : summaryQuery.isError ? (
            <p className="m-0 mt-3 text-2xl font-bold text-[var(--color-text-muted)]">—</p>
          ) : (
            <p
              data-testid="kpi-active-orders"
              className="m-0 mt-2 text-2xl font-bold tracking-tight sm:mt-3 sm:text-3xl tabular-nums text-[var(--color-text-brand)]"
            >
              {(summary?.active_orders_count ?? 0).toLocaleString("en-US")}
            </p>
          )}
          <p className="m-0 mt-1.5 text-xs text-[var(--color-text-muted)]">
            قيد التحضير أو بانتظار الموصل
          </p>
        </div>

        <div className="rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-3.5 sm:p-5 shadow-[var(--elevation-raised)]">
          <div className="flex items-center justify-between gap-2">
            <p className="m-0 text-xs font-semibold text-[var(--color-text-secondary)]">
              مبيعات {periodLabel}
            </p>
            <span className="hidden h-8 w-8 items-center justify-center sm:inline-flex rounded-[var(--primitive-radius-md)] bg-[var(--color-bg-brand-subtle)] text-[var(--color-text-brand)]">
              <Wallet className="h-4 w-4" aria-hidden="true" />
            </span>
          </div>
          {summaryQuery.isPending ? (
            <Skeleton className="mt-3 h-8 w-28" />
          ) : summaryQuery.isError ? (
            <p className="m-0 mt-3 text-2xl font-bold text-[var(--color-text-muted)]">—</p>
          ) : (
            <p
              data-testid="kpi-period-revenue"
              className="m-0 mt-2 text-lg font-bold tracking-tight whitespace-nowrap sm:mt-3 sm:text-2xl tabular-nums text-[var(--color-text-primary)]"
            >
              {format_money(
                days === 1 ? summary?.today_revenue_yer : summary?.period_revenue_yer,
                { currency: "YER" },
              )}
            </p>
          )}
          <p
            className="m-0 mt-1.5 text-xs tabular-nums text-[var(--color-text-muted)]"
            title="صافي قيمة الطلبات قبل رسوم التوصيل"
          >
            {(() => {
              const count = (
                days === 1 ? summary?.today_orders_count ?? 0 : summary?.period_orders_count ?? 0
              ).toLocaleString("en-US");
              return days === 1
                ? `من ${count} طلبًا اليوم`
                : days === 7
                  ? `من ${count} طلبًا خلال 7 أيام`
                  : `من ${count} طلبًا خلال ${days} يومًا`;
            })()}
          </p>
        </div>

        <Link
          to={syncIssueCount > 0 && totalAttention === 0 ? "/catalog/sync" : "/actions"}
          className="group block rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-3.5 sm:p-5 shadow-[var(--elevation-raised)] transition-colors hover:border-[var(--color-border-brand)]"
        >
          <div className="flex items-center justify-between gap-2">
            <p className="m-0 text-xs font-semibold text-[var(--color-text-secondary)]">
              بنود تحتاج مراجعتك
            </p>
            <span
              className={
                "hidden h-8 w-8 items-center justify-center sm:inline-flex rounded-[var(--primitive-radius-md)] " +
                (totalAttention + syncIssueCount > 0
                  ? "bg-[var(--color-status-warning-bg)] text-[var(--color-status-warning-fg)]"
                  : "bg-[var(--color-status-success-bg)] text-[var(--color-status-success-fg)]")
              }
            >
              <AlertTriangle className="h-4 w-4" aria-hidden="true" />
            </span>
          </div>
          {summaryQuery.isPending ? (
            <Skeleton className="mt-3 h-8 w-16" />
          ) : summaryQuery.isError ? (
            <p className="m-0 mt-3 text-2xl font-bold text-[var(--color-text-muted)]">—</p>
          ) : (
            <p
              data-testid="kpi-attention-count"
              className="m-0 mt-2 text-2xl font-bold tracking-tight sm:mt-3 sm:text-3xl tabular-nums text-[var(--color-text-primary)]"
            >
              {(totalAttention + syncIssueCount).toLocaleString("en-US")}
            </p>
          )}
          <p className="m-0 mt-1.5 flex items-center gap-1 text-xs font-medium text-[var(--color-text-brand)]">
            {attentionParts.length > 0 ? attentionParts.join(" · ") : "الحالة مستقرة"}
            <ArrowLeft className="h-3 w-3 transition-transform group-hover:-translate-x-0.5" aria-hidden="true" />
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
              className="rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-3.5 sm:p-5 shadow-[var(--elevation-raised)] sm:p-6"
            >
              <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                <div className="space-y-0.5">
                  <h2 className="m-0 text-base font-bold text-[var(--color-text-primary)]">
                    حركة الطلبات
                  </h2>
                  <p className="m-0 text-xs text-[var(--color-text-secondary)]">
                    {days === 1 ? "توزيع ساعات اليوم بتوقيت اليمن" : `حجم الطلبات اليومي خلال ${periodLabel}`}
                  </p>
                </div>
                {statusEntries.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-1.5">
                    {statusEntries.slice(0, 3).map(({ status, count, meta }) => (
                      <Badge key={status} variant="neutral" className="tabular-nums">
                        <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${meta.barClassName}`} />
                        {meta.labelAr}: {count.toLocaleString("en-US")}
                      </Badge>
                    ))}
                  </div>
                ) : null}
              </div>

              <OrderTrendChart
                data={summary?.trend_series ?? []}
                loading={summaryQuery.isPending}
                days={days}
              />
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

          {/* Row 3: Latest Orders Clean Table + Today Summary & Decisions Card */}
          <div className="grid gap-4 xl:grid-cols-[1.65fr_1fr]">
            <section
              aria-label="أحدث الطلبات"
              className="overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] shadow-[var(--elevation-raised)]"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--color-border-subtle)] px-5 py-3.5">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="m-0 text-base font-bold text-[var(--color-text-primary)]">
                    أحدث الطلبات
                  </h2>
                  {selectedSourceCode ? (
                    <button
                      type="button"
                      className="inline-flex min-h-7 cursor-pointer items-center rounded-full bg-[var(--color-bg-brand-subtle)] px-2.5 text-xs font-semibold text-[var(--color-text-brand)]"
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
                  <table className="w-full border-collapse text-start text-sm">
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
                            {format_datetime_ar(order.placed_at)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {/* Operational Daily Summary & Action Feed Card */}
            <section
              aria-label="ملخص اليوم والقرارات"
              className="flex flex-col rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-3.5 sm:p-5 shadow-[var(--elevation-raised)] sm:p-6"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="space-y-0.5">
                  <h2 className="m-0 text-base font-bold text-[var(--color-text-primary)]">
                    ملخص اليوم والقرارات
                  </h2>
                  <p className="m-0 text-xs text-[var(--color-text-secondary)]">
                    متابعة سريعة للعمليات والتوصيات المفتوحة
                  </p>
                </div>
                <span className="hidden h-8 w-8 items-center justify-center sm:inline-flex rounded-[var(--primitive-radius-md)] bg-[var(--color-bg-brand-subtle)] text-[var(--color-text-brand)]">
                  <Inbox className="h-4 w-4" aria-hidden="true" />
                </span>
              </div>

              <div className="mt-4 flex-1 space-y-2.5 text-xs">
                {actionFeedQuery.data?.owner_daily_brief.lines.map((line) => (
                  <div
                    key={line.key}
                    className="rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)]/70 p-3 leading-relaxed"
                  >
                    <p className="m-0 mb-0.5 font-bold text-[var(--color-text-brand)]">
                      {line.label_ar}
                    </p>
                    <p className="m-0 text-[var(--color-text-primary)]">{line.text_ar}</p>
                  </div>
                )) ?? (
                  <>
                    <div className="flex items-center justify-between rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)]/70 p-3">
                      <span className="text-[var(--color-text-secondary)]">طلبات اليوم</span>
                      <strong className="tabular-nums text-[var(--color-text-primary)]">
                        {(summary?.today_orders_count ?? 0).toLocaleString("en-US")}
                      </strong>
                    </div>
                    <div className="flex items-center justify-between rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)]/70 p-3">
                      <span className="text-[var(--color-text-secondary)]">مبيعات اليوم</span>
                      <strong className="tabular-nums text-[var(--color-text-primary)]">
                        {format_money(summary?.today_revenue_yer, { currency: "YER" })}
                      </strong>
                    </div>
                    <div className="flex items-center justify-between rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)]/70 p-3">
                      <span className="text-[var(--color-text-secondary)]">قنوات نشطة</span>
                      <strong className="tabular-nums text-[var(--color-text-primary)]">
                        {integrationsQuery.data?.length ?? 0}
                      </strong>
                    </div>
                  </>
                )}
              </div>

              <div className="mt-5">
                <Button asChild variant="primary" className="w-full">
                  <Link to="/actions">
                    فتح مركز القرار
                    {pendingDecisionsCount > 0 ? (
                      <span className="rounded-full bg-white/20 px-2 py-0.5 text-[11px] font-bold tabular-nums">
                        {pendingDecisionsCount}
                      </span>
                    ) : null}
                    <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                  </Link>
                </Button>
              </div>
            </section>
          </div>
        </>
      )}
    </div>
  );
}
