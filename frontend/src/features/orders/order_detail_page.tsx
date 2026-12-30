import { display_order_reference } from "@/lib/order_reference";
import { restaurant_amount } from "@/lib/format_money";
import {
  AlertCircle,
  ArrowRight,
  Ban,
  ChevronDown,
  Clock,
  FileWarning,
  Printer,
  RefreshCw,
  ShieldAlert,
} from "lucide-react";
import { Link, useLocation, useParams } from "react-router-dom";
import { is_api_error } from "@/api/api_error";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { is_valid_uuid } from "@/features/orders/order_filters";
import { OrderItemsTable } from "@/features/orders/order_items_table";
import { ORDER_ORIGIN_LABELS_AR } from "@/features/orders/order_labels";
import { OrderFlagsBadges, OrderStatusBadge } from "@/features/orders/order_status_badge";
import { OrderStatusTimeline } from "@/features/orders/order_status_timeline";
import {
  use_order_detail_query,
  use_order_history_query,
} from "@/features/orders/use_orders_queries";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money } from "@/lib/format_money";
import {
  build_order_detail_print_html,
  open_and_print_html,
} from "@/lib/print_document";

interface OrderDetailLocationState {
  readonly returnSearch?: string;
}

const NOT_PROVIDED_BY_SOURCE_AR = "غير متاح من المصدر";

function safe_return_orders_href(state: unknown): string {
  const candidate = (state as OrderDetailLocationState | null)?.returnSearch;
  if (typeof candidate === "string" && candidate.startsWith("?")) {
    return `/orders${candidate}`;
  }
  return "/orders";
}

function format_optional_money_ar(
  amount: string | null | undefined,
  currency: string,
): string {
  if (amount === null || amount === undefined) {
    return NOT_PROVIDED_BY_SOURCE_AR;
  }
  return format_money(amount, {
    currency,
    emptyPlaceholder: NOT_PROVIDED_BY_SOURCE_AR,
  });
}

function OrderDetailSkeleton() {
  return (
    <div className="space-y-5" role="status" aria-label="جارٍ تحميل تفاصيل الطلب">
      <Card>
        <CardContent className="flex flex-col gap-4 pt-5 pb-5 sm:flex-row sm:items-center sm:justify-between">
          <div className="space-y-2.5">
            <Skeleton className="h-7 w-56" />
            <Skeleton className="h-4 w-72" />
          </div>
          <Skeleton className="h-16 w-44 rounded-[var(--primitive-radius-md)]" />
        </CardContent>
      </Card>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardContent className="space-y-3 pt-6">
            <Skeleton className="h-5 w-48" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-3/4" />
          </CardContent>
        </Card>
        <Card>
          <CardContent className="space-y-3 pt-6">
            <Skeleton className="h-5 w-36" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-2/3" />
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

export function OrderDetailPage() {
  const { orderId = "" } = useParams<{ orderId: string }>();
  const location = useLocation();
  const backToOrdersHref = safe_return_orders_href(location.state);

  const hasValidOrderId = is_valid_uuid(orderId);
  const detailQuery = use_order_detail_query(orderId);
  const historyQuery = use_order_history_query(orderId, hasValidOrderId);

  const handleRefreshAll = () => {
    void detailQuery.refetch();
    if (hasValidOrderId) {
      void historyQuery.refetch();
    }
  };

  if (detailQuery.isPending) {
    return (
      <div className="space-y-4">
        <Button asChild variant="ghost" size="sm">
          <Link to={backToOrdersHref}>
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
            العودة إلى قائمة الطلبات
          </Link>
        </Button>
        <OrderDetailSkeleton />
      </div>
    );
  }

  if (detailQuery.isError) {
    const status = is_api_error(detailQuery.error) ? detailQuery.error.status : null;
    const isForbidden = status === 403;
    const isNotFound = status === 404;
    const isValidation = status === 422;

    const titleAr = isForbidden
      ? "غير مصرّح بالوصول إلى هذا الطلب"
      : isNotFound
        ? "الطلب غير موجود"
        : isValidation
          ? "معرّف الطلب غير صالح"
          : "تعذّر تحميل تفاصيل الطلب";

    const descriptionAr = isForbidden
      ? "هذا الطلب تابع لفرع خارج نطاق صلاحياتك المسندة. يرجى التواصل مع مدير المطعم إذا كنت تحتاج للوصول إليه."
      : isNotFound
        ? "الطلب المطلوب غير موجود أو لا ينتمي إلى نطاق مطعمك الحالي."
        : isValidation
          ? "رابط الطلب غير صالح أو غير مكتمل. يرجى العودة إلى قائمة الطلبات والمحاولة مجدداً."
          : is_api_error(detailQuery.error)
            ? detailQuery.error.userMessageAr
            : "حدث خطأ غير متوقع أثناء جلب تفاصيل الطلب.";

    return (
      <div className="space-y-4">
        <Button asChild variant="ghost" size="sm">
          <Link to={backToOrdersHref}>
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
            العودة إلى قائمة الطلبات
          </Link>
        </Button>

        <div
          role="alert"
          className="flex flex-col items-center justify-center gap-3 rounded-[var(--comp-card-radius)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)]/45 px-6 py-10 text-center"
        >
          <div className="flex h-12 w-12 items-center justify-center rounded-full border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]">
            {isForbidden ? (
              <ShieldAlert className="h-6 w-6" aria-hidden="true" />
            ) : isNotFound || isValidation ? (
              <FileWarning className="h-6 w-6" aria-hidden="true" />
            ) : (
              <AlertCircle className="h-6 w-6" aria-hidden="true" />
            )}
          </div>
          <div className="space-y-1">
            <h1 className="m-0 text-lg font-bold text-[var(--color-text-primary)]">{titleAr}</h1>
            <p className="m-0 max-w-md text-sm leading-relaxed text-[var(--color-text-secondary)]">
              {descriptionAr}
            </p>
          </div>
          <div className="mt-1 flex flex-wrap items-center justify-center gap-2">
            <Button asChild variant="primary" size="sm">
              <Link to={backToOrdersHref}>
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
                العودة إلى قائمة الطلبات
              </Link>
            </Button>
            {!isForbidden && !isNotFound && !isValidation ? (
              <Button
                variant="outline"
                size="sm"
                onClick={handleRefreshAll}
                isLoading={detailQuery.isFetching || historyQuery.isFetching}
              >
                {!(detailQuery.isFetching || historyQuery.isFetching) ? (
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                ) : null}
                إعادة المحاولة
              </Button>
            ) : null}
          </div>
        </div>
      </div>
    );
  }

  const order = detailQuery.data;
  const isCancelled =
    order.status === "CANCELLED" ||
    order.cancelled_at != null ||
    order.cancel_reason_raw != null;
  const isRefreshing = detailQuery.isFetching || historyQuery.isFetching;

  return (
    <div className="space-y-5">
      {/* Top Action Bar (Read-only back navigation & refresh only) */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Button asChild variant="ghost" size="sm" className="min-h-[38px]">
          <Link to={backToOrdersHref}>
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
            العودة إلى قائمة الطلبات
          </Link>
        </Button>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() =>
              open_and_print_html(
                build_order_detail_print_html(order, historyQuery.data ?? []),
              )
            }
            className="min-h-[38px]"
          >
            <Printer className="h-4 w-4" aria-hidden="true" />
            طباعة / PDF
          </Button>
          <Button
            variant="outline"
            size="sm"
            isLoading={isRefreshing}
            onClick={handleRefreshAll}
            className="min-h-[38px]"
          >
            {!isRefreshing ? <RefreshCw className="h-4 w-4" aria-hidden="true" /> : null}
            {isRefreshing ? "جارٍ التحديث..." : "تحديث"}
          </Button>
        </div>
      </div>

      {/* Calm Commercial Order Header */}
      <header className="flex flex-col gap-3 border-b border-[var(--color-border-subtle)] pb-5 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 space-y-2">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="m-0 text-2xl font-bold leading-snug text-[var(--color-text-primary)]">
              تفاصيل الطلب{" "}
              <span className="ltr-isolate font-mono text-[var(--color-text-brand)]">
                {display_order_reference(order.external_order_id)}
              </span>
            </h1>
            <OrderStatusBadge status={order.status} />
          </div>

          <OrderFlagsBadges
            hasQualityWarning={order.has_quality_warning}
            statusConflict={order.status_conflict}
          />

          <p className="m-0 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-[var(--color-text-secondary)]">
            <span className="inline-flex items-center gap-2 font-medium text-[var(--color-text-primary)]">
              <PartnerMonogram code={order.source_code} name={order.source_name} size="sm" />
              {order.source_name}
            </span>
            <span aria-hidden="true" className="text-[var(--color-text-muted)]">·</span>
            <span>{order.branch_name}</span>
            <span aria-hidden="true" className="text-[var(--color-text-muted)]">·</span>
            <span className="tabular-nums">{order.items_count} أصناف</span>
            <span aria-hidden="true" className="text-[var(--color-text-muted)]">·</span>
            <span className="text-[var(--color-text-muted)]">للقراءة فقط</span>
          </p>
        </div>

        <div className="shrink-0 text-start sm:text-end">
          <p className="m-0 text-xs font-medium text-[var(--color-text-muted)]">
            الإجمالي النهائي
          </p>
          <p className="m-0 mt-0.5 text-2xl font-bold leading-tight tabular-nums text-[var(--color-text-primary)]">
            {format_money(restaurant_amount(order), { currency: order.currency })}
          </p>
        </div>
      </header>

      {/* Cancellation Banner (shown when cancelled_at / cancel_reason_raw / CANCELLED) */}
      {isCancelled ? (
        <div
          role="status"
          className="flex items-start gap-3 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-4 text-sm text-[var(--color-status-danger-fg)]"
        >
          <Ban className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <div className="space-y-1">
            <p className="m-0 font-semibold">بيانات إلغاء الطلب</p>
            <p className="m-0 text-xs">
              <strong>وقت الإلغاء: </strong>
              <span className="tabular-nums">
                {order.cancelled_at
                  ? format_datetime_ar(order.cancelled_at)
                  : NOT_PROVIDED_BY_SOURCE_AR}
              </span>
            </p>
            <p className="m-0 text-xs">
              <strong>سبب الإلغاء من شركة التوصيل: </strong>
              <span className="ltr-isolate font-mono">
                {order.cancel_reason_raw ?? NOT_PROVIDED_BY_SOURCE_AR}
              </span>
            </p>
          </div>
        </div>
      ) : null}

      {/* Summary Grid: Operational Timestamps & Financial Breakdown (`P3-B5`: xl:grid-cols-3 avoids 1024px money wrap) */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
        <Card className="xl:col-span-2">
          <CardHeader className="pb-4">
            <CardTitle>بيانات المصدر والطوابع الزمنية</CardTitle>
            <CardDescription>
              سجل أوقات الطلب كما وردت من شركة التوصيل وعند وصولها.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <dl className="m-0 grid grid-cols-1 divide-y divide-[var(--color-border-subtle)] overflow-hidden rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-surface)] text-sm sm:grid-cols-2 sm:divide-y-0">
              <div className="space-y-1 px-4 py-3 sm:border-e sm:border-b sm:border-[var(--color-border-subtle)]">
                <dt className="text-xs text-[var(--color-text-muted)]">وقت إنشاء الطلب</dt>
                <dd className="m-0 inline-flex items-center gap-1.5 tabular-nums font-semibold text-[var(--color-text-primary)]">
                  <Clock className="h-3.5 w-3.5 text-[var(--color-text-brand)]" aria-hidden="true" />
                  {format_datetime_ar(order.placed_at)}
                </dd>
              </div>
              <div className="space-y-1 px-4 py-3 sm:border-b sm:border-[var(--color-border-subtle)]">
                <dt className="text-xs text-[var(--color-text-muted)]">وقت وصول الطلب للمنصة</dt>
                <dd className="m-0 tabular-nums font-medium text-[var(--color-text-secondary)]">
                  {format_datetime_ar(order.received_at)}
                </dd>
              </div>
              <div className="space-y-1 px-4 py-3 sm:border-e sm:border-b sm:border-[var(--color-border-subtle)]">
                <dt className="text-xs text-[var(--color-text-muted)]">وقت آخر حالة من الشركة</dt>
                <dd className="m-0 tabular-nums font-semibold text-[var(--color-text-primary)]">
                  {format_datetime_ar(order.status_event_time)}
                </dd>
              </div>
              <div className="space-y-1 px-4 py-3 sm:border-b sm:border-[var(--color-border-subtle)]">
                <dt className="text-xs text-[var(--color-text-muted)]">وقت وصول آخر حالة</dt>
                <dd className="m-0 tabular-nums font-medium text-[var(--color-text-secondary)]">
                  {format_datetime_ar(order.status_received_at)}
                </dd>
              </div>
              <div className="space-y-1 px-4 py-3 sm:border-e sm:border-b sm:border-[var(--color-border-subtle)]">
                <dt className="text-xs text-[var(--color-text-muted)]">آخر تحديث في السجل</dt>
                <dd className="m-0 tabular-nums font-medium text-[var(--color-text-secondary)]">
                  {format_datetime_ar(order.updated_at)}
                </dd>
              </div>
              <div className="space-y-1 px-4 py-3 sm:border-b sm:border-[var(--color-border-subtle)]">
                <dt className="text-xs text-[var(--color-text-muted)]">آخر تحديث لدى شركة التوصيل</dt>
                <dd className="m-0 tabular-nums font-medium text-[var(--color-text-secondary)]">
                  {order.source_updated_at
                    ? format_datetime_ar(order.source_updated_at)
                    : NOT_PROVIDED_BY_SOURCE_AR}
                </dd>
              </div>
              <div className="space-y-1 px-4 py-3 sm:col-span-2">
                <dt className="text-xs text-[var(--color-text-muted)]">مصدر الحالة الحالية</dt>
                <dd className="m-0 font-medium text-[var(--color-text-primary)]">
                  {ORDER_ORIGIN_LABELS_AR[order.status_origin]}
                </dd>
              </div>
            </dl>

            {/* Collapsed-by-default technical details (Option A) */}
            <details className="group border-t border-[var(--color-border-subtle)]/70 pt-3">
              <summary className="inline-flex cursor-pointer list-none items-center gap-1 rounded-[var(--primitive-radius-sm)] text-xs font-medium text-[var(--color-text-muted)] select-none hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] [&::-webkit-details-marker]:hidden">
                <ChevronDown
                  className="h-3.5 w-3.5 shrink-0 transition-transform group-open:rotate-180"
                  aria-hidden="true"
                />
                تفاصيل تقنية (للدعم الفني)
              </summary>
              <dl className="m-0 mt-2.5 grid grid-cols-1 gap-x-4 gap-y-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)] px-3.5 py-3 text-xs sm:grid-cols-2">
                <div className="sm:col-span-2">
                  <dt className="inline text-[var(--color-text-muted)]">المعرّف المرجعي للطلب: </dt>
                  <dd className="m-0 inline break-all text-[var(--color-text-secondary)]">
                    <span className="ltr-isolate font-mono">{order.id}</span>
                  </dd>
                </div>
                <div>
                  <dt className="inline text-[var(--color-text-muted)]">رمز شركة التوصيل: </dt>
                  <dd className="m-0 inline text-[var(--color-text-secondary)]">
                    <span className="ltr-isolate font-mono">{order.source_code}</span>
                  </dd>
                </div>
                <div>
                  <dt className="inline text-[var(--color-text-muted)]">رمز الفرع: </dt>
                  <dd className="m-0 inline text-[var(--color-text-secondary)]">
                    <span className="ltr-isolate font-mono">{order.branch_code}</span>
                  </dd>
                </div>
                <div>
                  <dt className="inline text-[var(--color-text-muted)]">الحالة الخام وإصدار المصدر: </dt>
                  <dd className="m-0 inline text-[var(--color-text-secondary)]">
                    <span className="ltr-isolate font-mono break-all">
                      {order.source_status_raw ?? "—"}
                    </span>
                    {order.source_version != null ? (
                      <span className="ltr-isolate font-mono whitespace-nowrap">
                        {` · v${order.source_version}`}
                      </span>
                    ) : null}
                  </dd>
                </div>
                <div>
                  <dt className="inline text-[var(--color-text-muted)]">رمز مصدر الحالة: </dt>
                  <dd className="m-0 inline text-[var(--color-text-secondary)]">
                    <span className="ltr-isolate font-mono">{order.status_origin}</span>
                  </dd>
                </div>
                <div className="sm:col-span-2">
                  <dt className="block text-[var(--color-text-muted)] mb-1">أسماء حقول الوقت:</dt>
                  <dd className="m-0 flex flex-wrap gap-x-3 gap-y-1 text-[var(--color-text-secondary)]">
                    <span className="ltr-isolate font-mono">placed_at</span>
                    <span className="ltr-isolate font-mono">received_at</span>
                    <span className="ltr-isolate font-mono">status_event_time</span>
                    <span className="ltr-isolate font-mono">status_received_at</span>
                    <span className="ltr-isolate font-mono">updated_at</span>
                    <span className="ltr-isolate font-mono">source_updated_at</span>
                  </dd>
                </div>
              </dl>
            </details>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-4">
            <CardTitle>التفصيل المالي</CardTitle>
            <CardDescription>
              المبالغ كما وردت من شركة التوصيل ({order.currency}).
            </CardDescription>
          </CardHeader>
          <CardContent>
            <dl className="m-0 space-y-2.5 text-sm">
              <div className="flex items-center justify-between gap-2 rounded-[var(--primitive-radius-sm)] px-2 py-1.5 hover:bg-[var(--color-bg-canvas)]">
                <dt className="text-[var(--color-text-secondary)]">المجموع الفرعي</dt>
                <dd className="m-0 text-end tabular-nums whitespace-nowrap font-medium text-[var(--color-text-primary)]">
                  {format_optional_money_ar(order.subtotal_amount, order.currency)}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-2 rounded-[var(--primitive-radius-sm)] px-2 py-1.5 hover:bg-[var(--color-bg-canvas)]">
                <dt className="text-[var(--color-text-secondary)]">إجمالي الخصم</dt>
                <dd className="m-0 text-end tabular-nums whitespace-nowrap font-medium text-[var(--color-text-primary)]">
                  {format_optional_money_ar(order.discount_total, order.currency)}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-2 rounded-[var(--primitive-radius-sm)] px-2 py-1.5 hover:bg-[var(--color-bg-canvas)]">
                <dt className="text-[var(--color-text-secondary)]">الضريبة</dt>
                <dd className="m-0 text-end tabular-nums whitespace-nowrap font-medium text-[var(--color-text-primary)]">
                  {format_optional_money_ar(order.tax_total, order.currency)}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-brand)] bg-[var(--color-bg-brand-subtle)]/50 px-3 py-2.5 font-bold">
                <dt className="text-[var(--color-text-primary)]">الإجمالي النهائي</dt>
                <dd className="m-0 text-end text-base tabular-nums whitespace-nowrap text-[var(--color-text-brand)]">
                  {format_money(restaurant_amount(order), { currency: order.currency })}
                </dd>
              </div>
            </dl>
          </CardContent>
        </Card>
      </div>

      {/* Line Items Snapshot (OrderItemDTO[], zero menu_item_id) */}
      <OrderItemsTable items={order.items ?? []} currency={order.currency} />

      {/* Append-Only Status History Timeline (OrderStatusHistoryEntryDTO[]) */}
      <OrderStatusTimeline
        entries={historyQuery.data}
        isPending={historyQuery.isPending}
        isError={historyQuery.isError}
        error={historyQuery.error}
        onRetry={() => void historyQuery.refetch()}
      />
    </div>
  );
}
