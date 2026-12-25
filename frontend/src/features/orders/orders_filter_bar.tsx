import {
  ChevronDown,
  Filter,
  RotateCcw,
  Search,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import type {
  ActiveIntegrationSummaryDTO,
  BranchSummaryDTO,
  CanonicalOrderStatus,
  OrdersSortBy,
  OrdersSortOrder,
} from "@/api/api_types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { CANONICAL_ORDER_STATUSES } from "@/features/orders/index";
import {
  has_active_orders_filters,
  iso_offset_to_local_datetime_input,
  local_datetime_input_to_iso_offset,
  MAX_ORDERS_SEARCH_LENGTH,
  type OrdersFilterState,
} from "@/features/orders/order_filters";
import {
  get_order_status_meta,
  ORDERS_PAGE_SIZE_OPTIONS,
  ORDERS_SORT_BY_OPTIONS,
  ORDERS_SORT_ORDER_OPTIONS,
} from "@/features/orders/order_labels";
import { cn } from "@/lib/cn";
import {
  bool_filter_to_select_value,
  select_value_to_bool_filter,
} from "@/lib/filter_utils";
import { format_datetime_ar } from "@/lib/format_datetime";
import { trim_python_whitespace } from "@/lib/text_validation";

export interface OrdersFilterBarProps {
  readonly filters: OrdersFilterState;
  readonly searchInput: string;
  readonly onSearchInputChange: (value: string) => void;
  readonly onUpdateFilters: (patch: Partial<OrdersFilterState>) => void;
  readonly onResetFilters: () => void;
  readonly branches: readonly BranchSummaryDTO[];
  readonly branchesLoading: boolean;
  readonly integrations: readonly ActiveIntegrationSummaryDTO[];
  readonly integrationsLoading: boolean;
  readonly dateRangeError: string | null;
  readonly embedded?: boolean;
}

const URL_SOURCE_ID_SENTINEL = "__url_source_id__";
const MOBILE_BREAKPOINT_QUERY = "(max-width: 767px)";

interface ActiveFilterChip {
  readonly key: string;
  readonly label: string;
  readonly removeAriaLabel: string;
  readonly onRemove: () => void;
}

function get_status_dot_class(status: CanonicalOrderStatus): string {
  switch (status) {
    case "NEW":
    case "OUT_FOR_DELIVERY":
      return "bg-[var(--color-status-info-fg)]";
    case "PENDING_CONFIRMATION":
      return "bg-[var(--color-status-warning-fg)]";
    case "PREPARING":
      return "bg-[var(--color-text-accent)]";
    case "READY":
      return "bg-[var(--color-text-brand)]";
    case "DELIVERED":
      return "bg-[var(--color-status-success-fg)]";
    case "CANCELLED":
      return "bg-[var(--color-status-danger-fg)]";
  }
}

function read_is_mobile_viewport(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  try {
    return window.matchMedia(MOBILE_BREAKPOINT_QUERY).matches;
  } catch {
    return false;
  }
}

export function OrdersFilterBar({
  filters,
  searchInput,
  onSearchInputChange,
  onUpdateFilters,
  onResetFilters,
  branches,
  branchesLoading,
  integrations,
  integrationsLoading,
  dateRangeError,
  embedded = false,
}: OrdersFilterBarProps) {
  const activeAdvancedCount =
    (filters.placed_from ? 1 : 0) +
    (filters.placed_to ? 1 : 0) +
    (filters.has_quality_warning !== null ? 1 : 0) +
    (filters.status_conflict !== null ? 1 : 0);

  const [isMobileViewport, setIsMobileViewport] = useState<boolean>(read_is_mobile_viewport);
  const [mobilePanelOpen, setMobilePanelOpen] = useState<boolean>(
    () => Boolean(dateRangeError),
  );
  const [advancedOpen, setAdvancedOpen] = useState<boolean>(
    () => activeAdvancedCount > 0 || Boolean(dateRangeError),
  );

  // Sync mobile viewport state cleanly without breaking desktop or jsdom tests
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return;
    }
    const mql = window.matchMedia(MOBILE_BREAKPOINT_QUERY);
    const handleChange = () => setIsMobileViewport(mql.matches);
    handleChange();
    if (typeof mql.addEventListener === "function") {
      mql.addEventListener("change", handleChange);
      return () => mql.removeEventListener("change", handleChange);
    }
    return undefined;
  }, []);

  // Auto-open advanced filters when URL params or validation error require visibility
  useEffect(() => {
    if (activeAdvancedCount > 0 || dateRangeError) {
      setAdvancedOpen(true);
    }
  }, [activeAdvancedCount, dateRangeError]);

  // Auto-open mobile filter panel if a date-range validation alert needs immediate visibility
  useEffect(() => {
    if (dateRangeError && isMobileViewport) {
      setMobilePanelOpen(true);
    }
  }, [dateRangeError, isMobileViewport]);

  const activeFiltersExist =
    has_active_orders_filters(filters) || trim_python_whitespace(searchInput) !== "";
  const hasUnlistedBranchId =
    filters.branch_id !== null &&
    !branches.some((branch) => branch.id === filters.branch_id);
  const hasUnlistedSourceCode =
    filters.source_code !== null &&
    !integrations.some((integration) => integration.source_code === filters.source_code);
  const hasUrlSourceId = filters.source_code === null && filters.source_id !== null;
  const matchedSourceIdIntegration = hasUrlSourceId
    ? integrations.find((integration) => integration.source_id === filters.source_id)
    : undefined;
  const sourceSelectValue = filters.source_code
    ? filters.source_code
    : hasUrlSourceId
      ? URL_SOURCE_ID_SENTINEL
      : "";
  const hasCustomPageSize = !(ORDERS_PAGE_SIZE_OPTIONS as readonly number[]).includes(
    filters.page_size,
  );

  const toggleStatus = (target: CanonicalOrderStatus) => {
    const exists = filters.status.includes(target);
    const nextStatuses = exists
      ? filters.status.filter((item) => item !== target)
      : [...filters.status, target];
    onUpdateFilters({ status: nextStatuses, page: 1 });
  };

  // Build transparent active filter chips (display-only summaries + individual removal)
  const activeChips: ActiveFilterChip[] = [];

  if (trim_python_whitespace(filters.search) !== "") {
    activeChips.push({
      key: "search",
      label: `بحث: ${filters.search}`,
      removeAriaLabel: "إزالة فلتر البحث برقم الطلب الخارجي",
      onRemove: () => {
        onSearchInputChange("");
        onUpdateFilters({ search: "", page: 1 });
      },
    });
  }

  if (filters.branch_id) {
    const matchedBranch = branches.find((b) => b.id === filters.branch_id);
    const branchLabel = matchedBranch
      ? `${matchedBranch.name} (${matchedBranch.code})`
      : `${filters.branch_id.slice(0, 8)}…`;
    activeChips.push({
      key: "branch",
      label: `الفرع: ${branchLabel}`,
      removeAriaLabel: "إزالة فلتر الفرع",
      onRemove: () => onUpdateFilters({ branch_id: null, page: 1 }),
    });
  }

  if (filters.source_code) {
    const matchedSource = integrations.find(
      (i) => i.source_code === filters.source_code,
    );
    activeChips.push({
      key: "source_code",
      label: `الشريك: ${matchedSource ? matchedSource.source_name : filters.source_code}`,
      removeAriaLabel: "إزالة تصفية الشريك",
      onRemove: () => onUpdateFilters({ source_code: null, source_id: null, page: 1 }),
    });
  } else if (filters.source_id) {
    activeChips.push({
      key: "source_id",
      label: `الشريك: ${
        matchedSourceIdIntegration
          ? matchedSourceIdIntegration.source_name
          : `${filters.source_id.slice(0, 8)}…`
      }`,
      removeAriaLabel: "إزالة تصفية معرّف الشريك",
      onRemove: () => onUpdateFilters({ source_code: null, source_id: null, page: 1 }),
    });
  }

  for (const statusCode of filters.status) {
    const meta = get_order_status_meta(statusCode);
    activeChips.push({
      key: `status-${statusCode}`,
      label: `الحالة: ${meta.labelAr}`,
      removeAriaLabel: `إزالة حالة ${meta.labelAr}`,
      onRemove: () =>
        onUpdateFilters({
          status: filters.status.filter((s) => s !== statusCode),
          page: 1,
        }),
    });
  }

  if (filters.placed_from) {
    activeChips.push({
      key: "placed_from",
      label: `من: ${format_datetime_ar(filters.placed_from)}`,
      removeAriaLabel: "إزالة فلتر وقت الطلب من",
      onRemove: () => onUpdateFilters({ placed_from: null, page: 1 }),
    });
  }

  if (filters.placed_to) {
    activeChips.push({
      key: "placed_to",
      label: `إلى: ${format_datetime_ar(filters.placed_to)}`,
      removeAriaLabel: "إزالة فلتر وقت الطلب إلى",
      onRemove: () => onUpdateFilters({ placed_to: null, page: 1 }),
    });
  }

  if (filters.has_quality_warning !== null) {
    activeChips.push({
      key: "quality",
      label: `تنبيه جودة: ${filters.has_quality_warning ? "نعم" : "لا"}`,
      removeAriaLabel: "إزالة فلتر تنبيه الجودة",
      onRemove: () => onUpdateFilters({ has_quality_warning: null, page: 1 }),
    });
  }

  if (filters.status_conflict !== null) {
    activeChips.push({
      key: "conflict",
      label: `تعارض حالة: ${filters.status_conflict ? "نعم" : "لا"}`,
      removeAriaLabel: "إزالة فلتر تعارض الحالة",
      onRemove: () => onUpdateFilters({ status_conflict: null, page: 1 }),
    });
  }

  const showFilterBody = !isMobileViewport || mobilePanelOpen;

  const innerContent = (
    <div className={cn("space-y-4", embedded ? "p-4 sm:p-5" : "pt-4 pb-4 sm:pt-5 sm:pb-5")}>
        {/* Header Bar: Title, Mobile Drawer Toggle, Advanced Toggle & Reset */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[var(--primitive-radius-md)] border border-[var(--color-border-brand)] bg-[var(--color-bg-brand-subtle)] text-[var(--color-text-brand)]">
              <Filter className="h-4 w-4" aria-hidden="true" />
            </span>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-semibold text-[var(--color-text-primary)]">
                البحث والتصفية
              </span>
              {activeChips.length > 0 ? (
                <Badge variant="brand" dot className="tabular-nums">
                  {activeChips.length} نشط
                </Badge>
              ) : null}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {activeFiltersExist ? (
              <Button variant="ghost" size="sm" onClick={onResetFilters}>
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                مسح الفلاتر
              </Button>
            ) : null}

            {showFilterBody ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                aria-expanded={advancedOpen}
                aria-controls="orders-advanced-filters"
                onClick={() => setAdvancedOpen((prev) => !prev)}
              >
                <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                <span>فلاتر متقدمة</span>
                {activeAdvancedCount > 0 ? (
                  <Badge variant="brand" className="px-1.5 py-0 tabular-nums">
                    {activeAdvancedCount}
                  </Badge>
                ) : null}
                <ChevronDown
                  className={cn(
                    "h-3.5 w-3.5 transition-transform duration-[var(--primitive-duration-fast)]",
                    advancedOpen && "rotate-180",
                  )}
                  aria-hidden="true"
                />
              </Button>
            ) : null}

            {/* Mobile-only collapse toggle for the entire filter body */}
            {isMobileViewport ? (
              <Button
                type="button"
                variant={mobilePanelOpen ? "secondary" : "outline"}
                size="sm"
                aria-expanded={mobilePanelOpen}
                aria-controls="orders-filter-body"
                onClick={() => setMobilePanelOpen((prev) => !prev)}
                className="min-h-[38px]"
              >
                <span>{mobilePanelOpen ? "إخفاء الفلاتر" : "إظهار الفلاتر"}</span>
                <ChevronDown
                  className={cn(
                    "h-3.5 w-3.5 transition-transform duration-[var(--primitive-duration-fast)]",
                    mobilePanelOpen && "rotate-180",
                  )}
                  aria-hidden="true"
                />
              </Button>
            ) : null}
          </div>
        </div>

        {/* Active Filter Chips Row (visible even when mobile body is collapsed!) */}
        {activeChips.length > 0 ? (
          <div
            aria-label="الفلاتر النشطة"
            className="flex flex-wrap items-center gap-1.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)] px-3 py-2"
          >
            <span className="text-xs font-medium text-[var(--color-text-muted)] me-1">
              الفلاتر النشطة:
            </span>
            {activeChips.map((chip) => (
              <span
                key={chip.key}
                className="inline-flex max-w-full items-center gap-1 rounded-[var(--comp-badge-radius)] border border-[var(--color-border-brand)] bg-[var(--color-bg-brand-subtle)] ps-2.5 pe-1 py-0.5 text-xs font-medium text-[var(--color-text-brand)]"
              >
                <span className="truncate max-w-[200px] sm:max-w-none">{chip.label}</span>
                <button
                  type="button"
                  onClick={chip.onRemove}
                  aria-label={chip.removeAriaLabel}
                  className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[var(--color-text-brand)] transition-colors hover:bg-[var(--color-bg-surface)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] cursor-pointer"
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              </span>
            ))}
          </div>
        ) : null}

        {/* Filter Controls Body */}
        {showFilterBody ? (
          <div id="orders-filter-body" className="space-y-4">
            {/* Row 1: Priority Operational Filters — Search, Branch, Source */}
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-12">
              <div className="space-y-1.5 md:col-span-2 lg:col-span-4">
                <Label htmlFor="orders-filter-search">البحث برقم الطلب الخارجي</Label>
                <div className="relative" dir="ltr">
                  <Search
                    className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-[var(--color-text-muted)]"
                    aria-hidden="true"
                  />
                  <Input
                    id="orders-filter-search"
                    type="search"
                    dir="ltr"
                    maxLength={MAX_ORDERS_SEARCH_LENGTH}
                    placeholder="ORD-2026-1001"
                    className={cn(
                      "font-mono text-sm text-left pl-9",
                      searchInput !== "" ? "pr-9" : "pr-3",
                    )}
                    value={searchInput}
                    onChange={(event) => onSearchInputChange(event.target.value)}
                  />
                  {searchInput !== "" ? (
                    <button
                      type="button"
                      onClick={() => onSearchInputChange("")}
                      aria-label="مسح نص البحث"
                      className="absolute top-1/2 right-2.5 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-full text-[var(--color-text-muted)] transition-colors hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] cursor-pointer"
                    >
                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  ) : null}
                </div>
              </div>

              <div className="space-y-1.5 lg:col-span-4">
                <Label htmlFor="orders-filter-branch">الفرع</Label>
                <Select
                  id="orders-filter-branch"
                  value={filters.branch_id ?? ""}
                  disabled={branchesLoading}
                  onChange={(event) =>
                    onUpdateFilters({
                      branch_id: event.target.value || null,
                      page: 1,
                    })
                  }
                >
                  <option value="">جميع الفروع</option>
                  {hasUnlistedBranchId && filters.branch_id ? (
                    <option value={filters.branch_id}>
                      فرع من الرابط ({filters.branch_id.slice(0, 8)}…)
                    </option>
                  ) : null}
                  {branches.map((branch) => (
                    <option key={branch.id} value={branch.id}>
                      {branch.name} ({branch.code})
                      {!branch.is_active ? " — غير نشط" : ""}
                    </option>
                  ))}
                </Select>
              </div>

              <div className="space-y-1.5 lg:col-span-4">
                <Label htmlFor="orders-filter-source">شركة التوصيل</Label>
                <Select
                  id="orders-filter-source"
                  value={sourceSelectValue}
                  disabled={integrationsLoading}
                  onChange={(event) => {
                    const nextValue = event.target.value;
                    if (nextValue === URL_SOURCE_ID_SENTINEL) {
                      return;
                    }
                    onUpdateFilters({
                      source_code: nextValue || null,
                      // Contract v2.3.0: source_code and source_id are mutually exclusive
                      source_id: null,
                      page: 1,
                    });
                  }}
                >
                  <option value="">جميع المصادر</option>
                  {hasUnlistedSourceCode && filters.source_code ? (
                    <option value={filters.source_code}>
                      {filters.source_code} (مصدر من الرابط)
                    </option>
                  ) : null}
                  {hasUrlSourceId && filters.source_id ? (
                    <option value={URL_SOURCE_ID_SENTINEL}>
                      {matchedSourceIdIntegration
                        ? `${matchedSourceIdIntegration.source_name} (بالمعرّف من الرابط)`
                        : `مصدر محدد بالمعرّف (${filters.source_id.slice(0, 8)}…)`}
                    </option>
                  ) : null}
                  {integrations.map((integration) => (
                    <option key={integration.integration_id} value={integration.source_code}>
                      {integration.source_name}
                    </option>
                  ))}
                </Select>
              </div>
            </div>

            {/* Row 2: Multi-select Canonical Status Pills (repeated ?status=... params) */}
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-semibold text-[var(--color-text-secondary)]">
                  حالة الطلب (اختيار متعدد)
                </span>
                {filters.status.length > 0 ? (
                  <span className="text-xs tabular-nums text-[var(--color-text-muted)]">
                    {filters.status.length} محدد
                  </span>
                ) : null}
              </div>
              <div
                role="group"
                aria-label="تصفية حسب حالة الطلب"
                className="flex flex-wrap items-center gap-2"
              >
                {CANONICAL_ORDER_STATUSES.map((statusCode) => {
                  const meta = get_order_status_meta(statusCode);
                  const selected = filters.status.includes(statusCode);
                  return (
                    <button
                      key={statusCode}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => toggleStatus(statusCode)}
                      className={cn(
                        "inline-flex min-h-[34px] items-center gap-1.5 rounded-[var(--comp-badge-radius)] border px-3 py-1.5 text-xs font-medium transition-colors duration-[var(--primitive-duration-fast)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--color-bg-surface)] cursor-pointer",
                        selected
                          ? "border-[var(--color-action-primary)] bg-[var(--color-action-primary)] text-[var(--color-action-primary-fg)] shadow-[var(--elevation-surface)]"
                          : "border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)] hover:border-[var(--color-border-brand)] hover:bg-[var(--color-bg-brand-subtle)]/60 hover:text-[var(--color-text-primary)]",
                      )}
                    >
                      <span
                        aria-hidden="true"
                        className={cn(
                          "h-1.5 w-1.5 shrink-0 rounded-full",
                          selected ? "bg-current" : get_status_dot_class(statusCode),
                        )}
                      />
                      {meta.labelAr}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Collapsible Advanced Filters: TIMESTAMPTZ Date Range & Data Integrity Flags */}
            {advancedOpen ? (
              <div
                id="orders-advanced-filters"
                className="space-y-3 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)] p-3.5 sm:p-4"
              >
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
                  <div className="space-y-1.5 lg:col-span-2">
                    <Label htmlFor="orders-filter-placed-from">وقت الطلب من</Label>
                    <Input
                      id="orders-filter-placed-from"
                      type="datetime-local"
                      dir="ltr"
                      className="text-left"
                      aria-invalid={Boolean(dateRangeError)}
                      aria-describedby={
                        dateRangeError ? "orders-date-range-error" : undefined
                      }
                      value={iso_offset_to_local_datetime_input(filters.placed_from)}
                      onChange={(event) =>
                        onUpdateFilters({
                          placed_from: local_datetime_input_to_iso_offset(event.target.value),
                          page: 1,
                        })
                      }
                    />
                  </div>

                  <div className="space-y-1.5 lg:col-span-2">
                    <Label htmlFor="orders-filter-placed-to">وقت الطلب إلى</Label>
                    <Input
                      id="orders-filter-placed-to"
                      type="datetime-local"
                      dir="ltr"
                      className="text-left"
                      aria-invalid={Boolean(dateRangeError)}
                      aria-describedby={
                        dateRangeError ? "orders-date-range-error" : undefined
                      }
                      value={iso_offset_to_local_datetime_input(filters.placed_to)}
                      onChange={(event) =>
                        onUpdateFilters({
                          placed_to: local_datetime_input_to_iso_offset(event.target.value),
                          page: 1,
                        })
                      }
                    />
                  </div>

                  <div className="space-y-1.5">
                    <Label htmlFor="orders-filter-quality">تنبيه جودة</Label>
                    <Select
                      id="orders-filter-quality"
                      value={bool_filter_to_select_value(filters.has_quality_warning)}
                      onChange={(event) =>
                        onUpdateFilters({
                          has_quality_warning: select_value_to_bool_filter(
                            event.target.value,
                          ),
                          page: 1,
                        })
                      }
                    >
                      <option value="">الكل</option>
                      <option value="true">نعم (يوجد تنبيه)</option>
                      <option value="false">لا (سليم)</option>
                    </Select>
                  </div>

                  <div className="space-y-1.5">
                    <Label htmlFor="orders-filter-conflict">تعارض حالة</Label>
                    <Select
                      id="orders-filter-conflict"
                      value={bool_filter_to_select_value(filters.status_conflict)}
                      onChange={(event) =>
                        onUpdateFilters({
                          status_conflict: select_value_to_bool_filter(
                            event.target.value,
                          ),
                          page: 1,
                        })
                      }
                    >
                      <option value="">الكل</option>
                      <option value="true">نعم (يوجد تعارض)</option>
                      <option value="false">لا (بلا تعارض)</option>
                    </Select>
                  </div>
                </div>

                {dateRangeError ? (
                  <p
                    id="orders-date-range-error"
                    role="alert"
                    className="m-0 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] px-3 py-2 text-xs font-medium text-[var(--color-status-danger-fg)]"
                  >
                    {dateRangeError}
                  </p>
                ) : null}
              </div>
            ) : dateRangeError ? (
              <p
                id="orders-date-range-error"
                role="alert"
                className="m-0 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] px-3 py-2 text-xs font-medium text-[var(--color-status-danger-fg)]"
              >
                {dateRangeError}
              </p>
            ) : null}

            {/* Row 3: Compact Display & Sorting Controls */}
            <div className="grid grid-cols-1 gap-3 border-t border-[var(--color-border-subtle)] pt-3.5 sm:grid-cols-3">
              <div className="space-y-1.5">
                <Label htmlFor="orders-sort-by">الترتيب حسب</Label>
                <Select
                  id="orders-sort-by"
                  value={filters.sort_by}
                  onChange={(event) =>
                    onUpdateFilters({
                      sort_by: event.target.value as OrdersSortBy,
                      page: 1,
                    })
                  }
                >
                  {ORDERS_SORT_BY_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.labelAr}
                    </option>
                  ))}
                </Select>
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="orders-sort-order">اتجاه الترتيب</Label>
                <Select
                  id="orders-sort-order"
                  value={filters.sort_order}
                  onChange={(event) =>
                    onUpdateFilters({
                      sort_order: event.target.value as OrdersSortOrder,
                      page: 1,
                    })
                  }
                >
                  {ORDERS_SORT_ORDER_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.labelAr}
                    </option>
                  ))}
                </Select>
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="orders-page-size">عدد الطلبات في الصفحة</Label>
                <Select
                  id="orders-page-size"
                  value={String(filters.page_size)}
                  onChange={(event) =>
                    onUpdateFilters({
                      page_size: Number.parseInt(event.target.value, 10),
                      page: 1,
                    })
                  }
                >
                  {hasCustomPageSize ? (
                    <option value={String(filters.page_size)}>
                      {filters.page_size} طلب (من الرابط)
                    </option>
                  ) : null}
                  {ORDERS_PAGE_SIZE_OPTIONS.map((size) => (
                    <option key={size} value={String(size)}>
                      {size} طلب
                    </option>
                  ))}
                </Select>
              </div>
            </div>
          </div>
        ) : null}
    </div>
  );

  if (embedded) {
    return innerContent;
  }

  return (
    <Card className="overflow-hidden">
      <CardContent className="p-0">{innerContent}</CardContent>
    </Card>
  );
}
