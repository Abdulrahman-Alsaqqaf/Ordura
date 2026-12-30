import {
  AlertCircle,
  AlertTriangle,
  ClipboardList,
  LayoutGrid,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Table2,
} from "lucide-react";
import { trainingSlug } from "@/features/forecasting/connected_history";
import { useEffect, useMemo, useState } from "react";
import { useLocation, useSearchParams } from "react-router-dom";
import { is_api_error } from "@/api/api_error";
import type { OrdersSortBy, OrdersSortOrder } from "@/api/api_types";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Button } from "@/components/ui/button";
import { Card, CardFooter } from "@/components/ui/card";
import {
  SegmentedControl,
  type SegmentedOption,
} from "@/components/ui/segmented_control";
import { Select } from "@/components/ui/select";
import { use_auth } from "@/features/auth/auth_context";
import {
  DEFAULT_ORDERS_FILTER_STATE,
  get_date_range_error_ar,
  has_active_orders_filters,
  type OrdersFilterState,
  parse_orders_search_params,
  serialize_orders_filter_state,
  to_orders_api_query,
} from "@/features/orders/order_filters";
import { ORDERS_PAGE_SIZE_OPTIONS, ORDERS_SORT_OPTIONS } from "@/features/orders/order_labels";
import { OrdersCardGrid } from "@/features/orders/orders_card_grid";
import { OrdersFilterBar } from "@/features/orders/orders_filter_bar";
import {
  OrdersPagination,
  OrdersTable,
  OrdersTableSkeleton,
} from "@/features/orders/orders_table";
import {
  use_active_integrations_query,
  use_branches_query,
  use_orders_list_query,
} from "@/features/orders/use_orders_queries";
import { count_ar, ORDER_FORMS } from "@/lib/plural_ar";
import { trim_python_whitespace } from "@/lib/text_validation";

const SEARCH_DEBOUNCE_MS = 300;
type OrdersViewMode = "table" | "cards";

const ORDERS_VIEW_OPTIONS: readonly SegmentedOption<OrdersViewMode>[] = [
  { value: "table", label: "جدول", icon: <Table2 /> },
  { value: "cards", label: "بطاقات", icon: <LayoutGrid /> },
];

/**
 * Unified Commercial Orders List Page (`F5.6 Wave 3` — preserving `F5.4 Priority 1`).
 * - Minimal header outside the card (NO duplicate Mock/Live badge, NO KPI summary strip).
 * - Single unified `Card` integrating: Filters → Result count + `جدول | بطاقات` switcher + Refresh → Table/Cards → Pagination footer.
 * - Strictly read-only per ADR-001 & API Contract v2.3.0.
 */
export function OrdersListPage() {
  const { user } = use_auth();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const [viewMode, setViewMode] = useState<OrdersViewMode>("table");

  const filters = useMemo(
    () => parse_orders_search_params(searchParams),
    [searchParams],
  );
  const connectedOnly = searchParams.get("source") === "connected";

  const [searchInput, setSearchInput] = useState(filters.search);

  // Keep local search input aligned when URL search params change (e.g. reset / browser back)
  useEffect(() => {
    setSearchInput(filters.search);
  }, [filters.search]);

  // Debounce external_order_id search updates into URL search params
  useEffect(() => {
    const trimmedInput = trim_python_whitespace(searchInput);
    const trimmedUrl = trim_python_whitespace(filters.search);
    if (trimmedInput === trimmedUrl) {
      return;
    }

    const timer = window.setTimeout(() => {
      const nextState: OrdersFilterState = {
        ...filters,
        search: trimmedInput,
        page: 1,
      };
      const params = serialize_orders_filter_state(nextState);
      if (connectedOnly) params.set("source", "connected");
      setSearchParams(params, { replace: true });
    }, SEARCH_DEBOUNCE_MS);

    return () => window.clearTimeout(timer);
  }, [searchInput, filters, connectedOnly, setSearchParams]);

  const dateRangeError = useMemo(
    () => get_date_range_error_ar(filters.placed_from, filters.placed_to),
    [filters.placed_from, filters.placed_to],
  );

  const apiQuery = useMemo(() => to_orders_api_query(filters), [filters]);

  const branchesQuery = use_branches_query();
  const integrationsQuery = use_active_integrations_query();
  const training = !!trainingSlug(user);
  const ordersQuery = use_orders_list_query(training && !connectedOnly
    ? { ...apiQuery, include_training: true } : apiQuery, dateRangeError === null);

  const updateFilters = (patch: Partial<OrdersFilterState>) => {
    const nextState: OrdersFilterState = {
      ...filters,
      ...patch,
    };
    const params = serialize_orders_filter_state(nextState);
    if (connectedOnly) params.set("source", "connected");
    setSearchParams(params);
  };

  const resetFilters = () => {
    setSearchInput("");
    const params = serialize_orders_filter_state(DEFAULT_ORDERS_FILTER_STATE);
    if (connectedOnly) params.set("source", "connected");
    setSearchParams(params);
  };

  const isZeroBranchSupervisor =
    user?.role === "BRANCH_SUPERVISOR" && (user.assigned_branch_ids?.length ?? 0) === 0;
  const activeFilters = has_active_orders_filters(filters);
  const errorStatus = is_api_error(ordersQuery.error) ? ordersQuery.error.status : null;
  const isOutOfRangePage =
    ordersQuery.data !== undefined &&
    ordersQuery.data.items.length === 0 &&
    ordersQuery.data.total > 0 &&
    ordersQuery.data.page > Math.max(1, ordersQuery.data.total_pages);
  const hasFreshResults =
    dateRangeError === null &&
    ordersQuery.data !== undefined &&
    !ordersQuery.isError &&
    !ordersQuery.isPlaceholderData;

  return (
    <div className="space-y-5">
      {/* Minimal Page Header: title & concise description only */}
      <header className="space-y-1">
        <h1 className="m-0 text-2xl font-bold leading-tight text-[var(--color-text-primary)]">
          الطلبات
        </h1>
        <p className="m-0 text-sm text-[var(--color-text-secondary)]">
          كل طلبات المطعم من تطبيقات التوصيل في مكان واحد. قبول الطلبات وتجهيزها يتم من شاشة الكاشير.
        </p>
      </header>

      {/* Zero-Branch Supervisor Notice */}
      {isZeroBranchSupervisor ? (
        <div
          role="status"
          className="flex items-start gap-3 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-4 text-sm text-[var(--color-status-warning-fg)]"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <p className="m-0 leading-relaxed">
            لا توجد فروع مسندة لحسابك حالياً. يرجى التواصل مع مدير المطعم لإسناد فرع واحد على الأقل
            لعرض بيانات الطلبات المرتبطة.
          </p>
        </div>
      ) : null}

      {/* Non-blocking warning if supporting filter lists failed to load */}
      {branchesQuery.isError || integrationsQuery.isError ? (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] px-4 py-2.5 text-xs text-[var(--color-status-warning-fg)]"
        >
          <span>تعذّر تحميل بعض قوائم التصفية المساندة (الفروع أو الشركاء النشطين).</span>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              if (branchesQuery.isError) void branchesQuery.refetch();
              if (integrationsQuery.isError) void integrationsQuery.refetch();
            }}
          >
            إعادة المحاولة
          </Button>
        </div>
      ) : null}

      {/* Unified Orders Data Surface Card: Filters → Toolbar → Table/Cards → Pagination */}
      <Card className="overflow-hidden">
        <OrdersFilterBar
          embedded
          filters={filters}
          searchInput={searchInput}
          onSearchInputChange={setSearchInput}
          onUpdateFilters={updateFilters}
          onResetFilters={resetFilters}
          branches={branchesQuery.data ?? []}
          branchesLoading={branchesQuery.isLoading}
          integrations={integrationsQuery.data ?? []}
          integrationsLoading={integrationsQuery.isLoading}
          dateRangeError={dateRangeError}
        />

        {/* Integrated Toolbar: Fresh count, Table/Cards switcher (lg+), Refresh */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)]/45 px-4 py-2.5 sm:px-5">
          <div className="min-h-[1.25rem]">
            {hasFreshResults ? (
              <span className="text-sm font-medium tabular-nums text-[var(--color-text-secondary)]">
                {count_ar(ordersQuery.data.total, ORDER_FORMS)}
              </span>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {training ? (
              <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--color-text-secondary)]">
                <input
                  type="checkbox"
                  checked={connectedOnly}
                  onChange={(event) => {
                    const params = serialize_orders_filter_state({ ...filters, page: 1 });
                    if (event.target.checked) params.set("source", "connected");
                    setSearchParams(params);
                  }}
                />
                طلبات الكاشير فقط
              </label>
            ) : null}
            <Select
              aria-label="ترتيب الطلبات"
              wrapperClassName="w-auto min-w-[9.5rem]"
              className="h-8 text-xs"
              value={`${filters.sort_by}:${filters.sort_order}`}
              onChange={(event) => {
                const [sort_by, sort_order] = event.target.value.split(":") as [
                  OrdersSortBy,
                  OrdersSortOrder,
                ];
                updateFilters({ sort_by, sort_order, page: 1 });
              }}
            >
              {ORDERS_SORT_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.labelAr}
                </option>
              ))}
            </Select>
            <Select
              aria-label="عدد الطلبات في الصفحة"
              wrapperClassName="w-auto min-w-[6.5rem]"
              className="h-8 text-xs"
              value={String(filters.page_size)}
              onChange={(event) =>
                updateFilters({ page_size: Number.parseInt(event.target.value, 10), page: 1 })
              }
            >
              {[...new Set([...ORDERS_PAGE_SIZE_OPTIONS, filters.page_size])]
                .sort((a, b) => a - b)
                .map((size) => (
                  <option key={size} value={String(size)}>
                    {`${size} في الصفحة`}
                  </option>
                ))}
            </Select>
            <SegmentedControl
              ariaLabel="طريقة عرض الطلبات"
              options={ORDERS_VIEW_OPTIONS}
              value={viewMode}
              onChange={setViewMode}
              className="hidden lg:inline-flex"
            />
            <Button
              variant="ghost"
              size="sm"
              isLoading={ordersQuery.isFetching}
              onClick={() => void ordersQuery.refetch()}
              disabled={dateRangeError !== null}
              className="text-[var(--color-text-secondary)]"
            >
              {!ordersQuery.isFetching ? (
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              ) : null}
              {ordersQuery.isFetching ? "جارٍ التحديث..." : "تحديث"}
            </Button>
          </div>
        </div>

        {/* Placeholder data indicator while updated filter/page query is in flight */}
        {dateRangeError === null &&
        !ordersQuery.isPending &&
        !ordersQuery.isError &&
        ordersQuery.isPlaceholderData ? (
          <div
            role="status"
            aria-live="polite"
            className="flex items-center gap-2 border-t border-[var(--color-status-info-border)] bg-[var(--color-status-info-bg)] px-4 py-2.5 text-xs font-medium text-[var(--color-status-info-fg)] sm:px-5"
          >
            <RefreshCw className="h-3.5 w-3.5 animate-spin shrink-0" aria-hidden="true" />
            <span>
              جارٍ تحديث النتائج وفق معايير التصفية الحالية... البيانات المعروضة مؤقتة من الطلب
              السابق.
            </span>
          </div>
        ) : null}

        {/* Main Orders Content States */}
        <div className="border-t border-[var(--color-border-subtle)]">
          {dateRangeError ? (
            <div className="p-4 sm:p-6">
              <EmptyState
                icon={<AlertCircle className="h-6 w-6" aria-hidden="true" />}
                title="نطاق التاريخ والوقت غير صالح"
                description={dateRangeError}
                action={
                  <Button variant="outline" size="sm" onClick={resetFilters}>
                    <RotateCcw className="h-4 w-4" aria-hidden="true" />
                    إعادة تعيين الفلاتر
                  </Button>
                }
              />
            </div>
          ) : ordersQuery.isPending ? (
            <OrdersTableSkeleton embedded />
          ) : ordersQuery.isError ? (
            <div className="p-4 sm:p-6">
              <ErrorState
                icon={
                  errorStatus === 403 ? (
                    <ShieldAlert className="h-6 w-6" aria-hidden="true" />
                  ) : (
                    <AlertCircle className="h-6 w-6" aria-hidden="true" />
                  )
                }
                title={
                  errorStatus === 403
                    ? "الفرع المحدد غير مصرّح بالوصول إليه"
                    : errorStatus === 422
                      ? "معاملات التصفية غير صالحة"
                      : "تعذّر تحميل قائمة الطلبات"
                }
                description={
                  errorStatus === 403
                    ? "الفرع المحدد في الفلتر خارج نطاق صلاحياتك أو غير تابع لمطعمك. يمكنك إعادة تعيين الفلاتر للعودة إلى نطاقك المصرّح به."
                    : is_api_error(ordersQuery.error)
                      ? ordersQuery.error.userMessageAr
                      : "حدث خطأ غير متوقع أثناء جلب الطلبات. يرجى إعادة المحاولة."
                }
                onRetry={() => void ordersQuery.refetch()}
                isRetrying={ordersQuery.isFetching}
                action={
                  errorStatus === 403 || errorStatus === 422 || activeFilters ? (
                    <Button variant="primary" size="sm" onClick={resetFilters}>
                      <RotateCcw className="h-4 w-4" aria-hidden="true" />
                      إعادة تعيين الفلاتر
                    </Button>
                  ) : null
                }
              />
            </div>
          ) : isOutOfRangePage ? (
            <div className="p-4 sm:p-6">
              <EmptyState
                icon={<AlertCircle className="h-6 w-6" aria-hidden="true" />}
                title="الصفحة المطلوبة خارج نطاق النتائج"
                description={`طلبت عرض الصفحة ${ordersQuery.data.page}، بينما يبلغ إجمالي الصفحات المتاحة ${Math.max(1, ordersQuery.data.total_pages)} لإجمالي ${ordersQuery.data.total} طلب.`}
                action={
                  <Button
                    variant="primary"
                    size="sm"
                    onClick={() => updateFilters({ page: 1 })}
                  >
                    <RotateCcw className="h-4 w-4" aria-hidden="true" />
                    العودة إلى الصفحة الأولى
                  </Button>
                }
              />
            </div>
          ) : ordersQuery.data.items.length === 0 ? (
            <div className="p-4 sm:p-6">
              <EmptyState
                icon={<ClipboardList className="h-6 w-6" aria-hidden="true" />}
                title={
                  isZeroBranchSupervisor
                    ? "لا توجد طلبات متاحة لعدم إسناد فروع"
                    : activeFilters
                      ? "لا توجد طلبات مطابقة لمعايير التصفية"
                      : "لا توجد طلبات مسجّلة حتى الآن"
                }
                description={
                  isZeroBranchSupervisor
                    ? "ستظهر الطلبات هنا تلقائياً بعد قيام مدير المطعم بإسناد فرع واحد على الأقل لحسابك."
                    : activeFilters
                      ? "جرّب تعديل أو مسح بعض الفلاتر لعرض جميع الطلبات المتاحة ضمن نطاقك."
                      : "لم يتم استقبال أي طلبات عبر تطبيقات التوصيل المربوطة بعد."
                }
                action={
                  activeFilters ? (
                    <Button variant="outline" size="sm" onClick={resetFilters}>
                      <RotateCcw className="h-4 w-4" aria-hidden="true" />
                      مسح الفلاتر
                    </Button>
                  ) : undefined
                }
              />
            </div>
          ) : viewMode === "cards" ? (
            <OrdersCardGrid
              embedded
              orders={ordersQuery.data.items}
              returnSearch={location.search}
              isFetching={ordersQuery.isFetching}
            />
          ) : (
            <OrdersTable
              embedded
              orders={ordersQuery.data.items}
              returnSearch={location.search}
              isFetching={ordersQuery.isFetching}
            />
          )}
        </div>

        {/* Integrated Pagination Footer */}
        {dateRangeError === null &&
        !ordersQuery.isPending &&
        !ordersQuery.isError &&
        ordersQuery.data.total > 0 &&
        (isOutOfRangePage || ordersQuery.data.items.length > 0) ? (
          <CardFooter className="py-3 sm:px-5">
            <OrdersPagination
              page={ordersQuery.data.page}
              pageSize={ordersQuery.data.page_size}
              total={ordersQuery.data.total}
              totalPages={ordersQuery.data.total_pages}
              isFetching={ordersQuery.isFetching}
              onPageChange={(nextPage) => updateFilters({ page: nextPage })}
            />
          </CardFooter>
        ) : null}
      </Card>
    </div>
  );
}
