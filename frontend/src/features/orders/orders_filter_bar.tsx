import {
  ChevronDown,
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
} from "@/api/api_types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { CANONICAL_ORDER_STATUSES } from "@/features/orders/index";
import {
  active_day_preset,
  DAY_PRESET_OPTIONS,
  day_preset_range,
  has_active_orders_filters,
  iso_offset_to_local_datetime_input,
  local_datetime_input_to_iso_offset,
  MAX_ORDERS_SEARCH_LENGTH,
  type OrdersFilterState,
} from "@/features/orders/order_filters";
import {
  get_order_status_meta,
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

function pill_class(selected: boolean): string {
  return cn(
    "inline-flex min-h-[34px] items-center gap-1.5 rounded-[var(--comp-badge-radius)] border px-3 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] cursor-pointer",
    selected
      ? "border-[var(--color-action-primary)] bg-[var(--color-action-primary)] text-[var(--color-action-primary-fg)]"
      : "border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)] hover:border-[var(--color-border-brand)] hover:text-[var(--color-text-primary)]",
  );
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
  const dayPreset = active_day_preset(filters);
  const activeAdvancedCount =
    (filters.placed_from && !dayPreset ? 1 : 0) +
    (filters.placed_to && !dayPreset ? 1 : 0) +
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
  // A restaurant with one branch has nothing to choose, so the branch list only takes room.
  const showBranchFilter = branches.length !== 1 || filters.branch_id !== null;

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
      ? matchedBranch.name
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

  if (dayPreset) {
    activeChips.push({
      key: "day",
      label: DAY_PRESET_OPTIONS.find(({ value }) => value === dayPreset)!.labelAr,
      removeAriaLabel: "إزالة فلتر اليوم",
      onRemove: () => onUpdateFilters({ placed_from: null, placed_to: null, page: 1 }),
    });
  }

  if (filters.placed_from && !dayPreset) {
    activeChips.push({
      key: "placed_from",
      label: `من: ${format_datetime_ar(filters.placed_from)}`,
      removeAriaLabel: "إزالة فلتر وقت الطلب من",
      onRemove: () => onUpdateFilters({ placed_from: null, page: 1 }),
    });
  }

  if (filters.placed_to && !dayPreset) {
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
    <div className={cn("space-y-3", embedded ? "p-4" : "py-4")}>
      <div className="flex flex-wrap items-center gap-2">
        <div className="min-w-0 flex-1 basis-52">
          <Label htmlFor="orders-filter-search" className="sr-only">
            البحث برقم الطلب
          </Label>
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
                    placeholder="ابحث برقم الطلب"
                    className={cn(
                      "text-sm text-left pl-9 placeholder:text-right",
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

        {showFilterBody ? (
          <>
            <div className="min-w-0 flex-1 basis-40 sm:max-w-56">
              <Label htmlFor="orders-filter-source" className="sr-only">
                شركة التوصيل
              </Label>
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
                  <option value="">جميع التطبيقات</option>
                  {hasUnlistedSourceCode && filters.source_code ? (
                    <option value={filters.source_code}>
                      {filters.source_code} (من الرابط)
                    </option>
                  ) : null}
                  {hasUrlSourceId && filters.source_id ? (
                    <option value={URL_SOURCE_ID_SENTINEL}>
                      {matchedSourceIdIntegration
                        ? `${matchedSourceIdIntegration.source_name} (من الرابط)`
                        : `تطبيق من الرابط (${filters.source_id.slice(0, 8)}…)`}
                    </option>
                  ) : null}
                  {integrations.map((integration) => (
                    <option key={integration.integration_id} value={integration.source_code}>
                      {integration.source_name}
                    </option>
                  ))}
                </Select>
            </div>
            {showBranchFilter ? (
              <div className="min-w-0 flex-1 basis-40 sm:max-w-56">
                <Label htmlFor="orders-filter-branch" className="sr-only">
                  الفرع
                </Label>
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
                      {branch.name}
                      {!branch.is_active ? " (غير نشط)" : ""}
                    </option>
                  ))}
                </Select>
              </div>
            ) : null}
            <Button
              type="button"
              variant="outline"
              size="sm"
              aria-expanded={advancedOpen}
              aria-controls="orders-advanced-filters"
              onClick={() => setAdvancedOpen((prev) => !prev)}
              className="min-h-[40px]"
            >
              <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
              فلاتر متقدمة
              {activeAdvancedCount > 0 ? (
                <Badge variant="brand" className="px-1.5 py-0 tabular-nums">
                  {activeAdvancedCount}
                </Badge>
              ) : null}
            </Button>
          </>
        ) : null}

        {isMobileViewport ? (
          <Button
            type="button"
            variant={mobilePanelOpen ? "secondary" : "outline"}
            size="sm"
            aria-expanded={mobilePanelOpen}
            aria-controls="orders-filter-body"
            onClick={() => setMobilePanelOpen((prev) => !prev)}
            className="min-h-[40px]"
          >
            {mobilePanelOpen ? "إخفاء الفلاتر" : "إظهار الفلاتر"}
            <ChevronDown
              className={cn("h-3.5 w-3.5 transition-transform", mobilePanelOpen && "rotate-180")}
              aria-hidden="true"
            />
          </Button>
        ) : null}
        {activeFiltersExist ? (
          <Button variant="ghost" size="sm" onClick={onResetFilters} className="min-h-[40px]">
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            مسح الفلاتر
          </Button>
        ) : null}
      </div>

        {showFilterBody ? (
          <div id="orders-filter-body" className="space-y-3">
            <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
              <div role="group" aria-label="تصفية حسب اليوم" className="flex flex-wrap items-center gap-1.5">
                {DAY_PRESET_OPTIONS.map((option) => {
                  const selected = dayPreset === option.value;
                  return (
                    <button
                      key={option.value}
                      type="button"
                      aria-pressed={selected}
                      onClick={() =>
                        onUpdateFilters({
                          ...(selected
                            ? { placed_from: null, placed_to: null }
                            : day_preset_range(option.value)),
                          page: 1,
                        })
                      }
                      className={pill_class(selected)}
                    >
                      {option.labelAr}
                    </button>
                  );
                })}
              </div>
              <div role="group" aria-label="تصفية حسب حالة الطلب" className="flex flex-wrap items-center gap-1.5">
                {CANONICAL_ORDER_STATUSES.map((statusCode) => {
                  const meta = get_order_status_meta(statusCode);
                  const selected = filters.status.includes(statusCode);
                  return (
                    <button
                      key={statusCode}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => toggleStatus(statusCode)}
                      className={pill_class(selected)}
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

          </div>
        ) : null}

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
