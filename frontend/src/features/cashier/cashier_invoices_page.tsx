import {
  AlertCircle,
  AlertTriangle,
  Ban,
  ClipboardList,
  ExternalLink,
  RefreshCw,
  Search,
} from "lucide-react";
import { type KeyboardEvent, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import type { CanonicalOrderStatus } from "@/api/api_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { CANONICAL_ORDER_STATUSES } from "@/features/orders";
import { format_order_item_option_safe } from "@/features/orders/order_items_table";
import { get_order_status_meta, ORDER_ORIGIN_LABELS_AR } from "@/features/orders/order_labels";
import { OrderFlagsBadges, OrderStatusBadge } from "@/features/orders/order_status_badge";
import { OrdersPagination } from "@/features/orders/orders_table";
import {
  use_active_integrations_query,
  use_branches_query,
  use_order_detail_query,
  use_orders_list_query,
} from "@/features/orders/use_orders_queries";
import { cn } from "@/lib/cn";
import { format_datetime_ar, format_time_only_ar } from "@/lib/format_datetime";
import { format_money, sum_money_strings } from "@/lib/format_money";
import { trim_python_whitespace } from "@/lib/text_validation";

const CASHIER_PAGE_SIZE = 20;
const SEARCH_DEBOUNCE_MS = 300;

/**
 * **ORDURA Cashier** — High-Density Master-Detail Delivery Order Invoices (`/cashier`).
 * - Backed strictly by read-only `API Contract v2.3.0` endpoints (`/orders`, `/orders/:id`, `/branches`, `/integrations/active`).
 * - Full server-backed pagination (zero silent truncation past 50 orders), 300ms debounced search,
 *   WAI-ARIA `grid` with roving `tabIndex` & synchronized DOM focus, and complete read-only receipt details.
 * - Zero fabricated payment methods, commissions, settlements, print actions, or mutating actions.
 */
export function CashierInvoicesPage() {
  const { user } = use_auth();
  const [page, setPage] = useState(1);
  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [branchId, setBranchId] = useState("");
  const [sourceCode, setSourceCode] = useState("");
  const [statusFilter, setStatusFilter] = useState<CanonicalOrderStatus | "">("");
  const [showFullPrecision, setShowFullPrecision] = useState(false);
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(null);
  const rowRefs = useRef<(HTMLTableRowElement | null)[]>([]);

  const isZeroBranchSupervisor =
    user?.role === "BRANCH_SUPERVISOR" && (user.assigned_branch_ids?.length ?? 0) === 0;

  // Debounce external_order_id search to avoid firing an API request per keystroke.
  useEffect(() => {
    const trimmed = trim_python_whitespace(searchInput);
    if (trimmed === debouncedSearch) {
      return;
    }
    const timer = window.setTimeout(() => {
      setDebouncedSearch(trimmed);
      setPage(1);
    }, SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [searchInput, debouncedSearch]);

  const queryParams = useMemo(
    () => ({
      page,
      page_size: CASHIER_PAGE_SIZE,
      sort_by: "placed_at" as const,
      sort_order: "desc" as const,
      ...(debouncedSearch ? { search: debouncedSearch } : {}),
      ...(branchId ? { branch_id: branchId } : {}),
      ...(sourceCode ? { source_code: sourceCode } : {}),
      ...(statusFilter ? { status: [statusFilter] } : {}),
    }),
    [page, debouncedSearch, branchId, sourceCode, statusFilter],
  );

  const ordersQuery = use_orders_list_query(queryParams, true);
  const branchesQuery = use_branches_query();
  const integrationsQuery = use_active_integrations_query();

  const orders = ordersQuery.data?.items ?? [];
  const totalOrders = ordersQuery.data?.total ?? 0;
  const totalPages = ordersQuery.data?.total_pages ?? 1;
  const isPartialSample = totalOrders > orders.length;
  const isOutOfRangePage =
    ordersQuery.data !== undefined &&
    orders.length === 0 &&
    totalOrders > 0 &&
    ordersQuery.data.page > Math.max(1, totalPages);

  // Keep selected order synced to visible list without stale cross-filter selection.
  useEffect(() => {
    if (orders.length === 0) {
      setSelectedOrderId(null);
      return;
    }
    if (!selectedOrderId || !orders.some((item) => item.id === selectedOrderId)) {
      setSelectedOrderId(orders[0]!.id);
    }
  }, [orders, selectedOrderId]);

  const detailQuery = use_order_detail_query(selectedOrderId ?? "");
  const moneyOptions = (currency: string) => ({
    currency,
    ...(showFullPrecision ? { fractionDigits: 3 as const } : {}),
  });

  // Exact BigInt sums per currency group — distinguish 0 orders ("—"), 1 currency, and mixed currencies.
  const uniqueCurrencies = useMemo(
    () => Array.from(new Set(orders.map((order) => order.currency))),
    [orders],
  );
  const deliveredOrders = orders.filter((order) => order.status === "DELIVERED");
  const activeOrders = orders.filter(
    (order) => order.status !== "DELIVERED" && order.status !== "CANCELLED",
  );
  const cancelledCount = orders.filter((order) => order.status === "CANCELLED").length;

  const formatPageSum = (subset: readonly (typeof orders)[number][]) => {
    if (orders.length === 0 || uniqueCurrencies.length === 0) {
      return "—";
    }
    if (uniqueCurrencies.length > 1) {
      return "عملات متعددة";
    }
    return format_money(
      sum_money_strings(subset.map((order) => order.total_amount)),
      moneyOptions(uniqueCurrencies[0]!),
    );
  };

  const hasFreshOrders =
    ordersQuery.data !== undefined &&
    !ordersQuery.isError &&
    !ordersQuery.isPlaceholderData;
  const summaryScopeSuffix = isPartialSample ? "(في الصفحة الحالية)" : "";

  const moveSelectionToIndex = (nextIndex: number) => {
    const target = orders[nextIndex];
    if (!target) {
      return;
    }
    setSelectedOrderId(target.id);
    rowRefs.current[nextIndex]?.focus();
  };

  const handleRowKeyDown = (event: KeyboardEvent<HTMLTableRowElement>, index: number) => {
    if (event.key === "ArrowDown" && index < orders.length - 1) {
      event.preventDefault();
      moveSelectionToIndex(index + 1);
    } else if (event.key === "ArrowUp" && index > 0) {
      event.preventDefault();
      moveSelectionToIndex(index - 1);
    } else if (event.key === "Home" && orders.length > 0) {
      event.preventDefault();
      moveSelectionToIndex(0);
    } else if (event.key === "End" && orders.length > 0) {
      event.preventDefault();
      moveSelectionToIndex(orders.length - 1);
    }
  };

  const selectedIndex = orders.findIndex((item) => item.id === selectedOrderId);
  const detail = detailQuery.data;

  return (
    <div className="grid flex-1 grid-cols-1 xl:grid-cols-[minmax(0,1.45fr)_25rem]">
      {/* MASTER: High-Density Delivery Orders Ledger */}
      <section
        aria-label="دفتر فواتير طلبات التوصيل"
        className="flex min-w-0 flex-col border-[var(--color-border-default)] bg-[var(--color-bg-surface)] xl:border-e"
      >
        {isZeroBranchSupervisor ? (
          <div
            role="status"
            className="flex items-start gap-2.5 border-b border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] px-4 py-2.5 text-xs text-[var(--color-status-warning-fg)]"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              لا توجد فروع مسندة لحسابك حالياً. تواصل مع مدير المطعم لإسناد فرع واحد على الأقل
              لعرض فواتير التوصيل.
            </span>
          </div>
        ) : null}

        {branchesQuery.isError || integrationsQuery.isError ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] px-4 py-2 text-xs text-[var(--color-status-warning-fg)]"
          >
            <span>تعذّر تحميل بعض قوائم التصفية (الفروع أو القنوات النشطة).</span>
            <Button
              type="button"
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

        {/* Compact Summary Strip (strictly derived from loaded v2.3.0 orders) */}
        <div className="grid grid-cols-2 border-b border-[var(--color-border-default)] bg-[var(--color-bg-canvas)] xl:grid-cols-4">
          <div className="border-e border-b border-[var(--color-border-subtle)] px-3.5 py-2.5 xl:border-b-0">
            <p className="m-0 text-xs text-[var(--color-text-muted)]">
              المسلّمة {summaryScopeSuffix}
            </p>
            <p className="m-0 text-base font-bold tabular-nums text-[var(--color-text-primary)]">
              {!hasFreshOrders ? "—" : formatPageSum(deliveredOrders)}
            </p>
          </div>
          <div className="border-b border-[var(--color-border-subtle)] px-3.5 py-2.5 xl:border-e xl:border-b-0">
            <p className="m-0 text-xs text-[var(--color-text-muted)]">
              الجارية {summaryScopeSuffix}
            </p>
            <p className="m-0 text-base font-bold tabular-nums text-[var(--color-text-brand)]">
              {!hasFreshOrders ? "—" : formatPageSum(activeOrders)}
            </p>
          </div>
          <div className="border-e border-[var(--color-border-subtle)] px-3.5 py-2.5">
            <p className="m-0 text-xs text-[var(--color-text-muted)]">
              ملغاة {summaryScopeSuffix}
            </p>
            <p className="m-0 text-base font-bold tabular-nums text-[var(--color-status-danger-fg)]">
              {!hasFreshOrders ? "—" : cancelledCount}
            </p>
          </div>
          <div className="px-3.5 py-2.5">
            <p className="m-0 text-xs text-[var(--color-text-muted)]">مبيعات POS المحلية</p>
            <p className="m-0 text-xs font-semibold text-[var(--color-text-secondary)]">
              خارج النطاق (منفصل)
            </p>
          </div>
        </div>

        {/* Tight Operational Filter Strip */}
        <div className="flex flex-wrap items-center gap-2 border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-sidebar)] px-3.5 py-2.5">
          <div className="relative min-w-[11rem] flex-1" dir="ltr">
            <Search
              className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-[var(--color-text-muted)]"
              aria-hidden="true"
            />
            <Input
              aria-label="بحث برقم طلب التوصيل"
              type="search"
              dir="ltr"
              placeholder="ORD-2026-1001"
              value={searchInput}
              onChange={(event) => setSearchInput(event.target.value)}
              className="h-8 pl-8 pr-2.5 text-left font-mono text-xs"
            />
          </div>

          <Select
            aria-label="تصفية حسب الفرع"
            wrapperClassName="w-auto min-w-[8.75rem] flex-1 sm:flex-none"
            value={branchId}
            disabled={branchesQuery.isPending}
            onChange={(event) => {
              setBranchId(event.target.value);
              setPage(1);
            }}
            className="h-8 text-xs"
          >
            <option value="">كل الفروع</option>
            {(branchesQuery.data ?? []).map((branch) => (
              <option key={branch.id} value={branch.id}>
                {branch.name}
              </option>
            ))}
          </Select>

          <Select
            aria-label="تصفية حسب شركة التوصيل"
            wrapperClassName="w-auto min-w-[8.75rem] flex-1 sm:flex-none"
            value={sourceCode}
            disabled={integrationsQuery.isPending}
            onChange={(event) => {
              setSourceCode(event.target.value);
              setPage(1);
            }}
            className="h-8 text-xs"
          >
            <option value="">كل الشركاء</option>
            {(integrationsQuery.data ?? []).map((integration) => (
              <option key={integration.integration_id} value={integration.source_code}>
                {integration.source_name}
              </option>
            ))}
          </Select>

          <Select
            aria-label="تصفية حسب الحالة"
            wrapperClassName="w-auto min-w-[8rem] flex-1 sm:flex-none"
            value={statusFilter}
            onChange={(event) => {
              setStatusFilter(event.target.value as CanonicalOrderStatus | "");
              setPage(1);
            }}
            className="h-8 text-xs"
          >
            <option value="">كل الحالات</option>
            {CANONICAL_ORDER_STATUSES.map((status) => (
              <option key={status} value={status}>
                {get_order_status_meta(status).labelAr}
              </option>
            ))}
          </Select>

          <Button
            type="button"
            variant={showFullPrecision ? "primary" : "outline"}
            size="sm"
            aria-pressed={showFullPrecision}
            onClick={() => setShowFullPrecision((prev) => !prev)}
            className="h-8 text-xs"
          >
            {showFullPrecision ? "3 خانات عشرية ✓" : "3 خانات عشرية"}
          </Button>

          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label="تحديث الفواتير"
            isLoading={ordersQuery.isFetching}
            onClick={() => {
              void ordersQuery.refetch();
              if (branchesQuery.isError) void branchesQuery.refetch();
              if (integrationsQuery.isError) void integrationsQuery.refetch();
              if (selectedOrderId) void detailQuery.refetch();
            }}
            className="h-8 px-2"
          >
            {!ordersQuery.isFetching ? <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> : null}
          </Button>
        </div>

        {/* Partial / Updating Status Notice */}
        {ordersQuery.isPlaceholderData ? (
          <div
            role="status"
            aria-live="polite"
            className="flex items-center gap-2 border-b border-[var(--color-status-info-border)] bg-[var(--color-status-info-bg)] px-3.5 py-2 text-xs text-[var(--color-status-info-fg)]"
          >
            <RefreshCw className="h-3.5 w-3.5 animate-spin shrink-0" aria-hidden="true" />
            <span>جارٍ تحديث قائمة الفواتير...</span>
          </div>
        ) : isPartialSample ? (
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)] px-3.5 py-1.5 text-xs text-[var(--color-text-secondary)]">
            <span className="tabular-nums">
              عرض {orders.length} من إجمالي {totalOrders} طلب — الإجماليات أعلاه للصفحة الحالية فقط.
            </span>
          </div>
        ) : null}

        {/* Ledger Grid */}
        <div className="flex-1 overflow-x-auto">
          {ordersQuery.isPending ? (
            <div className="space-y-2 p-4" role="status" aria-label="جارٍ تحميل فواتير التوصيل">
              {Array.from({ length: 6 }).map((_, index) => (
                <Skeleton key={index} className="h-9 w-full" />
              ))}
            </div>
          ) : ordersQuery.isError ? (
            <div className="p-6">
              <ErrorState
                icon={<AlertCircle className="h-6 w-6" aria-hidden="true" />}
                title="تعذّر تحميل فواتير التوصيل"
                description="يرجى التحقق من الاتصال ثم إعادة المحاولة."
                onRetry={() => void ordersQuery.refetch()}
                isRetrying={ordersQuery.isFetching}
              />
            </div>
          ) : isOutOfRangePage ? (
            <div className="p-6">
              <EmptyState
                icon={<AlertCircle className="h-6 w-6" aria-hidden="true" />}
                title="الصفحة المطلوبة خارج نطاق النتائج"
                description={`إجمالي الصفحات المتاحة ${Math.max(1, totalPages)} لإجمالي ${totalOrders} طلب.`}
                action={
                  <Button variant="primary" size="sm" onClick={() => setPage(1)}>
                    العودة إلى الصفحة الأولى
                  </Button>
                }
              />
            </div>
          ) : orders.length === 0 ? (
            <div className="p-6">
              <EmptyState
                icon={<ClipboardList className="h-6 w-6" aria-hidden="true" />}
                title={
                  isZeroBranchSupervisor
                    ? "لا توجد طلبات متاحة لعدم إسناد فروع"
                    : "لا توجد طلبات توصيل مطابقة"
                }
                description={
                  isZeroBranchSupervisor
                    ? "ستظهر فواتير التوصيل بعد إسناد فرع واحد على الأقل لحسابك."
                    : "جرّب تغيير معايير البحث أو التصفية لعرض الفواتير المتاحة."
                }
              />
            </div>
          ) : (
            <table
              role="grid"
              aria-label="جدول فواتير طلبات التوصيل"
              className="w-full border-collapse text-start text-xs"
            >
              <thead>
                <tr className="border-b border-[var(--color-border-default)] bg-[var(--color-bg-subtle)] font-semibold text-[var(--color-text-secondary)]">
                  <th scope="col" className="px-3 py-2 text-start whitespace-nowrap">
                    رقم الطلب
                  </th>
                  <th scope="col" className="px-3 py-2 text-start whitespace-nowrap">
                    الشريك
                  </th>
                  <th scope="col" className="px-3 py-2 text-start whitespace-nowrap">
                    الفرع
                  </th>
                  <th scope="col" className="px-3 py-2 text-start whitespace-nowrap">
                    الحالة
                  </th>
                  <th scope="col" className="px-3 py-2 text-end whitespace-nowrap">
                    الإجمالي
                  </th>
                  <th scope="col" className="px-3 py-2 text-end whitespace-nowrap">
                    الوقت
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-border-subtle)]">
                {orders.map((order, index) => {
                  const isSelected = order.id === selectedOrderId;
                  const isTabStop = isSelected || (selectedIndex === -1 && index === 0);
                  return (
                    <tr
                      key={order.id}
                      ref={(el) => {
                        rowRefs.current[index] = el;
                      }}
                      tabIndex={isTabStop ? 0 : -1}
                      aria-selected={isSelected}
                      onClick={() => setSelectedOrderId(order.id)}
                      onKeyDown={(event) => handleRowKeyDown(event, index)}
                      className={cn(
                        "cursor-pointer transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--color-focus-ring)]",
                        isSelected
                          ? "bg-[var(--color-bg-brand-subtle)]"
                          : "hover:bg-[var(--color-bg-canvas)]",
                      )}
                    >
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        <span className="ltr-isolate font-mono font-bold text-[var(--color-text-primary)]">
                          {order.external_order_id}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        <span className="inline-flex items-center gap-1.5 text-[var(--color-text-primary)]">
                          <PartnerMonogram
                            code={order.source_code}
                            name={order.source_name}
                            size="sm"
                            className="h-6 w-6"
                          />
                          <span>{order.source_name}</span>
                        </span>
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        <span className="ltr-isolate font-mono text-[var(--color-text-secondary)]">
                          {order.branch_code}
                        </span>
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="flex flex-wrap items-center gap-1">
                          <OrderStatusBadge status={order.status} />
                          <OrderFlagsBadges
                            hasQualityWarning={order.has_quality_warning}
                            statusConflict={order.status_conflict}
                          />
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-end font-bold tabular-nums whitespace-nowrap text-[var(--color-text-primary)]">
                        {format_money(order.total_amount, moneyOptions(order.currency))}
                      </td>
                      <td className="px-3 py-2.5 text-end tabular-nums whitespace-nowrap text-[var(--color-text-muted)]">
                        {format_time_only_ar(order.placed_at)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        {/* Real Server-Backed Pagination Footer */}
        {!ordersQuery.isPending && !ordersQuery.isError && totalOrders > 0 ? (
          <div className="border-t border-[var(--color-border-default)] bg-[var(--color-bg-canvas)]/70 px-3.5 py-2.5">
            <OrdersPagination
              page={ordersQuery.data?.page ?? page}
              pageSize={ordersQuery.data?.page_size ?? CASHIER_PAGE_SIZE}
              total={totalOrders}
              totalPages={totalPages}
              isFetching={ordersQuery.isFetching}
              onPageChange={(nextPage) => setPage(nextPage)}
            />
          </div>
        ) : null}
      </section>

      {/* DETAIL: Sticky Thermal-Receipt-Style Invoice Inspector */}
      <aside
        aria-label="تفاصيل فاتورة طلب التوصيل"
        className="flex min-w-0 flex-col bg-[var(--color-bg-sidebar)]"
      >
        {!selectedOrderId ? (
          <div className="flex flex-1 items-center justify-center p-6 text-center text-xs text-[var(--color-text-muted)]">
            اختر طلباً من الدفتر لمعاينة تفاصيل الفاتورة.
          </div>
        ) : detailQuery.isPending ? (
          <div className="space-y-3 p-5" role="status" aria-label="جارٍ تحميل تفاصيل الفاتورة">
            <Skeleton className="h-6 w-40" />
            <Skeleton className="h-44 w-full" />
          </div>
        ) : detailQuery.isError || !detail ? (
          <div className="p-5">
            <ErrorState
              title="تعذّر تحميل تفاصيل الفاتورة"
              description="أعد المحاولة لجلب بنود الطلب."
              onRetry={() => void detailQuery.refetch()}
            />
          </div>
        ) : (
          <div className="xl:sticky xl:top-[3.5rem]">
            <div className="flex items-center justify-between gap-2 border-b border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-4 py-3">
              <div className="min-w-0">
                <h1 className="m-0 text-sm font-bold text-[var(--color-text-primary)]">
                  إيصال طلب توصيل
                </h1>
                <p className="ltr-isolate m-0 truncate font-mono text-xs text-[var(--color-text-muted)]">
                  {detail.external_order_id}
                </p>
              </div>
              <OrderStatusBadge status={detail.status} />
            </div>

            <div className="m-3.5 space-y-3 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-2 font-semibold text-[var(--color-text-primary)]">
                  <PartnerMonogram
                    code={detail.source_code}
                    name={detail.source_name}
                    size="sm"
                  />
                  {detail.source_name}
                </span>
                <span className="ltr-isolate font-mono text-[var(--color-text-muted)]">
                  {detail.branch_code}
                </span>
              </div>

              <OrderFlagsBadges
                hasQualityWarning={detail.has_quality_warning}
                statusConflict={detail.status_conflict}
              />

              <div className="space-y-1 text-[var(--color-text-muted)]">
                <div className="flex justify-between gap-2">
                  <span>وقت الطلب</span>
                  <span className="tabular-nums">{format_datetime_ar(detail.placed_at)}</span>
                </div>
                <div className="flex justify-between gap-2">
                  <span>مصدر الحالة</span>
                  <span className="text-[var(--color-text-secondary)]">
                    {ORDER_ORIGIN_LABELS_AR[detail.status_origin]}
                  </span>
                </div>
              </div>

              <hr className="border-0 border-t border-dashed border-[var(--color-border-control)]" />

              {/* Line Items with defensive options display */}
              {(detail.items ?? []).length === 0 ? (
                <p className="m-0 py-2 text-center text-[var(--color-text-muted)]">
                  لا توجد بنود أصناف مسجّلة في لقطة هذا الطلب.
                </p>
              ) : (
                <div className="space-y-2.5">
                  {(detail.items ?? []).map((item) => {
                    const optionLabels = Array.isArray(item.options)
                      ? item.options
                          .map((opt) => format_order_item_option_safe(opt, detail.currency))
                          .filter((label): label is string => label !== null)
                      : [];
                    return (
                      <div key={item.id} className="space-y-1">
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <p className="m-0 font-semibold text-[var(--color-text-primary)]">
                              {item.item_name}
                            </p>
                            <p className="m-0 tabular-nums text-[var(--color-text-muted)]">
                              {item.quantity} ×{" "}
                              {format_money(item.unit_price, moneyOptions(detail.currency))}
                            </p>
                          </div>
                          <span className="font-semibold tabular-nums whitespace-nowrap text-[var(--color-text-primary)]">
                            {format_money(item.line_total, moneyOptions(detail.currency))}
                          </span>
                        </div>
                        {optionLabels.length > 0 ? (
                          <ul className="m-0 list-none space-y-0.5 ps-3 text-[var(--color-text-secondary)]">
                            {optionLabels.map((label, optIndex) => (
                              <li key={`${item.id}-opt-${optIndex}`}>+ {label}</li>
                            ))}
                          </ul>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              )}

              <hr className="border-0 border-t border-dashed border-[var(--color-border-control)]" />

              {/* Financial Breakdown (strictly from OrderDetailDTO) */}
              <dl className="m-0 space-y-1.5">
                <div className="flex justify-between gap-2">
                  <dt className="text-[var(--color-text-secondary)]">المجموع الفرعي</dt>
                  <dd className="m-0 tabular-nums">
                    {format_money(detail.subtotal_amount, {
                      ...moneyOptions(detail.currency),
                      emptyPlaceholder: "غير متاح من المصدر",
                    })}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-[var(--color-text-secondary)]">الخصم</dt>
                  <dd className="m-0 tabular-nums">
                    {format_money(detail.discount_total, {
                      ...moneyOptions(detail.currency),
                      emptyPlaceholder: "غير متاح من المصدر",
                    })}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-[var(--color-text-secondary)]">رسوم التوصيل</dt>
                  <dd className="m-0 tabular-nums">
                    {format_money(detail.delivery_fee, {
                      ...moneyOptions(detail.currency),
                      emptyPlaceholder: "غير متاح من المصدر",
                    })}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-[var(--color-text-secondary)]">الضريبة</dt>
                  <dd className="m-0 tabular-nums text-[var(--color-text-muted)]">
                    {format_money(detail.tax_total, {
                      ...moneyOptions(detail.currency),
                      emptyPlaceholder: "غير متاح من المصدر",
                    })}
                  </dd>
                </div>
                <div className="flex justify-between gap-2 border-t-2 border-[var(--color-text-primary)] pt-2 text-sm font-bold">
                  <dt>الإجمالي من المصدر</dt>
                  <dd className="m-0 tabular-nums whitespace-nowrap">
                    {format_money(detail.total_amount, moneyOptions(detail.currency))}
                  </dd>
                </div>
              </dl>

              {detail.status === "CANCELLED" ||
              detail.cancelled_at != null ||
              detail.cancel_reason_raw != null ? (
                <div className="space-y-1 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-2.5 text-[var(--color-status-danger-fg)]">
                  <p className="m-0 flex items-center gap-1.5 font-bold">
                    <Ban className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    بيانات الإلغاء
                  </p>
                  <p className="m-0 tabular-nums">
                    <strong>وقت الإلغاء:</strong>{" "}
                    {detail.cancelled_at
                      ? format_datetime_ar(detail.cancelled_at)
                      : "غير متاح من المصدر"}
                  </p>
                  <p className="m-0">
                    <strong>السبب:</strong>{" "}
                    <span className="ltr-isolate font-mono">
                      {detail.cancel_reason_raw ?? "غير متاح من المصدر"}
                    </span>
                  </p>
                </div>
              ) : null}

              <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)] p-2.5 text-[var(--color-text-secondary)]">
                <p className="m-0 leading-relaxed">
                  <strong>طريقة الدفع / عمولة الشريك / صافي التسوية:</strong> غير متاحة حالياً.
                </p>
              </div>

              <Button asChild variant="outline" size="sm" className="w-full">
                <Link to={`/orders/${encodeURIComponent(detail.id)}`}>
                  <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                  فتح تفاصيل الطلب والسجل الزمني
                </Link>
              </Button>
            </div>

            <div className="px-4 pb-4">
              <Badge variant="neutral">تنقّل بلوحة المفاتيح: ↑ / ↓ / Home / End</Badge>
            </div>
          </div>
        )}
      </aside>
    </div>
  );
}
