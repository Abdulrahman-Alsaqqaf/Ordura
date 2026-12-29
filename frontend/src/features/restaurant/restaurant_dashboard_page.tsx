import { restaurant_amount } from "@/lib/format_money";
import { useState } from "react";
import { ChannelBreakdown } from "./channel_breakdown";
import { Activity, Store, AlertCircle, AlertTriangle, ArrowLeft, ClipboardList, RefreshCw } from "lucide-react";
import { Link } from "react-router-dom";
import { OutboundSyncHealthBanner } from "@/features/catalog/outbound_sync_health_banner";
import { trainingSlug } from "@/features/forecasting/connected_history";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { CANONICAL_ORDER_STATUSES } from "@/features/orders";
import { get_order_status_meta } from "@/features/orders/order_labels";
import { OrderFlagsBadges, OrderStatusBadge } from "@/features/orders/order_status_badge";
import {
  use_active_integrations_query,
  use_branches_query,
  use_orders_list_query,
} from "@/features/orders/use_orders_queries";
import { format_money } from "@/lib/format_money";

const DASHBOARD_ORDERS_QUERY = {
  page: 1,
  page_size: 50,
  sort_by: "placed_at",
  sort_order: "desc",
} as const;

/**
 * **ORDURA Restaurant** Overview Dashboard (`/dashboard`).
 * Strictly grounded in `API Contract v2.3.0`:
 * - Uses ONLY `GET /api/v1/orders`, `GET /api/v1/branches`, and `GET /api/v1/integrations/active`.
 * - Shares unified status colors with `OrderStatusBadge` via `ORDER_STATUS_META`.
 * - Surfaces supporting query errors explicitly (never silent `0 / 0` counts).
 * - ZERO fabricated BI metrics, prep times, ratings (`OD-05`), or forecasting (`Phase 5`).
 */
export function RestaurantDashboardPage() {
  const { user } = use_auth();
  const ordersQuery = use_orders_list_query(trainingSlug(user)
    ? { ...DASHBOARD_ORDERS_QUERY, include_training: true } : DASHBOARD_ORDERS_QUERY, true);
  const branchesQuery = use_branches_query();
  const integrationsQuery = use_active_integrations_query();

  const isZeroBranchSupervisor =
    user?.role === "BRANCH_SUPERVISOR" && (user.assigned_branch_ids?.length ?? 0) === 0;

  const orders = ordersQuery.data?.items ?? [];
  const [source, setSource] = useState<string | null>(null);
  const selectedChannel = orders.find((order) => order.source_code === source);
  const recentOrders = selectedChannel ? orders.filter((order) => order.source_code === source) : orders;
  const totalOrders = ordersQuery.data?.total ?? 0;
  const isPartialSample = totalOrders > orders.length;

  const activeOrdersCount = orders.filter(
    (order) => order.status !== "DELIVERED" && order.status !== "CANCELLED",
  ).length;
  const attentionCount = orders.filter(
    (order) => order.has_quality_warning || order.status_conflict,
  ).length;

  const branches = branchesQuery.data ?? [];
  const activeBranchesCount = branches.filter((branch) => branch.is_active).length;
  const integrations = integrationsQuery.data ?? [];
  const hasMetadataError = branchesQuery.isError || integrationsQuery.isError;

  const statusCounts = CANONICAL_ORDER_STATUSES.map((status) => ({
    status,
    count: orders.filter((order) => order.status === status).length,
    meta: get_order_status_meta(status),
  })).filter((entry) => entry.count > 0);

  const isLoading = ordersQuery.isPending;
  const isRefreshing =
    ordersQuery.isFetching || branchesQuery.isFetching || integrationsQuery.isFetching;

  const handleRefresh = () => {
    void ordersQuery.refetch();
    void branchesQuery.refetch();
    void integrationsQuery.refetch();
  };

  return (
    <div className="space-y-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div className="space-y-1">
          <h1 className="m-0 text-2xl font-bold leading-tight text-[var(--color-text-primary)]">
            نظرة عامة على التشغيل
          </h1>
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">
            ملخص الطلبات والفروع والقنوات النشطة.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            isLoading={isRefreshing}
            onClick={handleRefresh}
          >
            {!isRefreshing ? <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> : null}
            تحديث
          </Button>
          <Button asChild variant="primary" size="sm">
            <Link to="/orders">
              الطلبات الموحدة
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </Button>
        </div>
      </header>
      <OutboundSyncHealthBanner />
      {trainingSlug(user) && (
        <Link to="/analytics" className="block rounded-lg border border-[var(--color-border-subtle)] p-4 text-sm">
          <strong className="underline">تحليل السجل المشترك وتوقع الطلب</strong>
          <span className="mt-1 block">الإجمالي يشمل الطلبات المتصلة وسجل التدريب المسلّم. طلبات SIM للعرض فقط ولا تدخل في الأرصدة.</span>
        </Link>
      )}

      {isZeroBranchSupervisor ? (
        <div
          role="status"
          className="flex items-start gap-2.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-3.5 text-sm text-[var(--color-status-warning-fg)]"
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
          className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] px-4 py-2.5 text-xs text-[var(--color-status-warning-fg)]"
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

      {/* Open Hairline Metric Strip (Zero floating shadow cards) */}
      <section
        aria-label="ملخص المؤشرات التشغيلية"
        className="grid grid-cols-2 overflow-hidden rounded-[var(--comp-card-radius)] shadow-[var(--elevation-raised)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] xl:grid-cols-4"
      >
        <div className="min-w-0 space-y-1 px-3 py-4 sm:px-5 border-e border-b border-[var(--color-border-subtle)] xl:border-b-0">
          <p className="m-0 flex items-center gap-2 text-sm font-semibold text-[var(--color-text-secondary)]">
            <ClipboardList aria-hidden="true" className="size-4 shrink-0" />
            إجمالي الطلبات
          </p>
          {isLoading ? (
            <Skeleton className="h-7 w-16" />
          ) : ordersQuery.isError ? (
            <p className="m-0 text-2xl font-bold text-[var(--color-text-muted)]">—</p>
          ) : (
            <p className="m-0 text-2xl font-bold tabular-nums text-[var(--color-text-primary)]">
              {totalOrders}
            </p>
          )}
          <p className="m-0 text-xs text-[var(--color-text-secondary)]">
            {ordersQuery.isError
              ? "تعذّر جلب العدد"
              : isPartialSample
                ? `معروض آخر ${orders.length} طلب`
                : "ضمن نطاق صلاحياتك"}
          </p>
        </div>

        <div className="min-w-0 space-y-1 px-3 py-4 sm:px-5 border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-brand-subtle)] xl:border-e xl:border-b-0">
          <p className="m-0 flex items-center gap-2 text-sm font-semibold text-[var(--color-text-secondary)]">
            <Activity aria-hidden="true" className="size-4 shrink-0" />
            طلبات نشطة حالياً
          </p>
          {isLoading ? (
            <Skeleton className="h-7 w-16" />
          ) : ordersQuery.isError ? (
            <p className="m-0 text-2xl font-bold text-[var(--color-text-muted)]">—</p>
          ) : (
            <p className="m-0 text-2xl font-bold tabular-nums text-[var(--color-text-brand)]">
              {activeOrdersCount}
            </p>
          )}
          <p className="m-0 text-xs text-[var(--color-text-secondary)]">
            غير مسلّمة وغير ملغاة {isPartialSample ? "(في العينة)" : ""}
          </p>
        </div>

        <div className="min-w-0 space-y-1 px-3 py-4 sm:px-5 border-e border-[var(--color-border-subtle)]">
          <p className="m-0 flex items-center gap-2 text-sm font-semibold text-[var(--color-text-secondary)]">
            <AlertTriangle aria-hidden="true" className="size-4 shrink-0" />
            تنبيهات جودة أو تعارض
          </p>
          {isLoading ? (
            <Skeleton className="h-7 w-16" />
          ) : ordersQuery.isError ? (
            <p className="m-0 text-2xl font-bold text-[var(--color-text-muted)]">—</p>
          ) : (
            <p className="m-0 text-2xl font-bold tabular-nums text-[var(--color-text-accent)]">
              {attentionCount}
            </p>
          )}
          <p className="m-0 text-xs text-[var(--color-text-secondary)]">
            طلبات تحمل تحذير جودة أو تعارض حالة
          </p>
        </div>

        <div className="min-w-0 space-y-1 px-3 py-4 sm:px-5">
          <p className="m-0 flex items-center gap-2 text-sm font-semibold text-[var(--color-text-secondary)]">
            <Store aria-hidden="true" className="size-4 shrink-0" />
            الفروع والقنوات
          </p>
          {branchesQuery.isPending ? (
            <Skeleton className="h-7 w-24" />
          ) : branchesQuery.isError ? (
            <p className="m-0 text-2xl font-bold text-[var(--color-text-muted)]">—</p>
          ) : (
            <p className="m-0 text-2xl font-bold tabular-nums text-[var(--color-text-primary)]">
              {activeBranchesCount}
              <span className="text-sm font-medium text-[var(--color-text-muted)]">
                {" "}
                / {branches.length} فرع
              </span>
            </p>
          )}
          <p className="m-0 text-xs text-[var(--color-text-secondary)] tabular-nums">
            {integrationsQuery.isPending
              ? "جارٍ تحميل القنوات..."
              : integrationsQuery.isError
                ? "تعذّر تحميل القنوات النشطة"
                : `${integrations.length} قنوات توصيل نشطة`}
          </p>
        </div>
      </section>

      {ordersQuery.isError ? (
        <ErrorState
          icon={<AlertCircle className="h-6 w-6" aria-hidden="true" />}
          title="تعذّر تحميل بيانات نظرة عامة"
          description="تحقق من اتصال الخدمة ثم أعد المحاولة."
          onRetry={handleRefresh}
          isRetrying={ordersQuery.isFetching}
        />
      ) : (
        <>
          <div className="grid gap-4 xl:grid-cols-[1fr_1.4fr]">
            <ChannelBreakdown
              orders={orders}
              selected={source}
              onSelect={setSource}
              partial={isPartialSample}
              loading={isLoading}
            />
            <section
              aria-label="توزيع حالات الطلبات"
              className="rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)]"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--color-border-subtle)] px-5 py-3.5">
                <h2 className="m-0 text-base font-bold text-[var(--color-text-primary)]">
                  توزيع الحالات الرسمية
                </h2>
                {isPartialSample ? (
                  <Badge variant="neutral">محسوب من أحدث {orders.length} طلب</Badge>
                ) : null}
              </div>

              <div className="space-y-4 p-5">
                {isLoading ? (
                  <Skeleton className="h-3 w-full rounded-full" />
                ) : statusCounts.length === 0 ? (
                  <p className="m-0 text-sm text-[var(--color-text-muted)]">
                    لا توجد طلبات مسجّلة لعرض التوزيع حتى الآن.
                  </p>
                ) : (
                  <>
                    <div
                      role="img"
                      aria-label={statusCounts
                        .map((item) => `${item.meta.labelAr}: ${item.count}`)
                        .join("، ")}
                      className="flex h-3 w-full gap-0.5 overflow-hidden rounded-full bg-[var(--color-bg-subtle)]"
                    >
                      {statusCounts.map(({ status, count, meta }) => (
                        <div
                          key={status}
                          title={`${meta.labelAr}: ${count}`}
                          style={{ flexGrow: count }}
                          className={meta.barClassName}
                        />
                      ))}
                    </div>
                    <div className="grid sm:grid-cols-2 gap-x-5 gap-y-3 text-sm text-[var(--color-text-secondary)]">
                      {statusCounts.map(({ status, count, meta }) => (
                        <span key={status} className="inline-flex items-center gap-1.5">
                          <span
                            aria-hidden="true"
                            className={`h-2.5 w-2.5 rounded-[3px] ${meta.barClassName}`}
                          />
                          <span>{meta.labelAr}</span>
                          <strong className="ms-auto tabular-nums text-[var(--color-text-primary)]">
                            {count}
                          </strong>
                        </span>
                      ))}
                    </div>
                  </>
                )}
              </div>
            </section>
          </div>

          {/* Latest Orders Flat Hairline Table */}
          <section
            aria-label="أحدث الطلبات"
            className="overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)]"
          >
            <div className="flex items-center justify-between gap-2 border-b border-[var(--color-border-subtle)] px-5 py-3.5">
              <h2 className="m-0 text-base font-bold text-[var(--color-text-primary)]">
                أحدث الطلبات الواردة
                {selectedChannel && (
                  <button
                    type="button"
                    className="ms-2 min-h-10 cursor-pointer rounded-xl bg-[var(--color-bg-brand-subtle)] px-3 text-sm text-[var(--color-text-brand)]"
                    aria-label="إلغاء تصفية الشركة"
                    onClick={() => setSource(null)}
                  >
                    {selectedChannel.source_name} ×
                  </button>
                )}
              </h2>
              <Link
                to="/orders"
                className="text-xs font-semibold text-[var(--color-text-brand)] hover:underline"
              >
                عرض جميع الطلبات
              </Link>
            </div>

            {isLoading ? (
              <div className="space-y-3 p-5">
                {Array.from({ length: 4 }).map((_, index) => (
                  <Skeleton key={index} className="h-9 w-full" />
                ))}
              </div>
            ) : orders.length === 0 ? (
              <div className="p-6">
                <EmptyState
                  icon={<ClipboardList className="h-6 w-6" aria-hidden="true" />}
                  title="لا توجد طلبات مسجّلة حتى الآن"
                  description="ستظهر أحدث الطلبات هنا بمجرد استقبالها عبر قنوات التوصيل النشطة."
                />
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="recent-orders w-full border-collapse text-start text-sm">
                  <thead>
                    <tr className="border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] text-xs font-semibold text-[var(--color-text-secondary)]">
                      <th scope="col" className="px-4 py-2.5 text-start whitespace-nowrap">
                        الطلب
                      </th>
                      <th scope="col" className="px-4 py-2.5 text-start whitespace-nowrap">
                        الشريك
                      </th>
                      <th scope="col" className="px-4 py-2.5 text-start whitespace-nowrap">
                        الفرع
                      </th>
                      <th scope="col" className="px-4 py-2.5 text-start whitespace-nowrap">
                        الحالة
                      </th>
                      <th scope="col" className="px-4 py-2.5 text-end whitespace-nowrap">
                        الإجمالي
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--color-border-subtle)]">
                    {recentOrders.slice(0, 6).map((order) => (
                      <tr
                        key={order.id}
                        className="transition-colors hover:bg-[var(--color-bg-canvas)]"
                      >
                        <td className="px-4 py-3 whitespace-nowrap">
                          <Link
                            to={`/orders/${encodeURIComponent(order.id)}`}
                            className="ltr-isolate font-mono text-xs font-semibold text-[var(--color-text-brand)] hover:underline"
                          >
                            {order.external_order_id.startsWith("SIM-") && "تدريب · "}{order.external_order_id}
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
                        <td className="px-4 py-3 text-xs text-[var(--color-text-secondary)] whitespace-nowrap">
                          {order.branch_name}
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
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <p className="m-0 border-s-2 border-[var(--color-border-brand)] bg-[var(--color-bg-surface)] px-4 py-3 text-xs leading-relaxed text-[var(--color-text-secondary)]">
            تقتصر هذه الصفحة على بيانات الطلبات والفروع والقنوات المتاحة حالياً؛ لا تشمل أوقات
            التحضير أو التقييمات أو التنبؤات.
          </p>
        </>
      )}
    </div>
  );
}
