import {
  AlertCircle,
  BookOpen,
  CheckCircle2,
  Plus,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { is_api_error } from "@/api/api_error";
import type { MenuItemDTO } from "@/api/api_types";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Button } from "@/components/ui/button";
import { Card, CardFooter } from "@/components/ui/card";
import { use_auth } from "@/features/auth/auth_context";
import { can_write_catalog } from "@/features/auth/role_utils";
import { CatalogFilterBar } from "@/features/catalog/catalog_filter_bar";
import {
  type CatalogFilterState,
  DEFAULT_CATALOG_FILTER_STATE,
  has_active_catalog_filters,
  MAX_CATALOG_CATEGORY_LENGTH,
  MAX_CATALOG_SEARCH_LENGTH,
  parse_catalog_search_params,
  sanitize_catalog_filter_text,
  serialize_catalog_filter_state,
  to_catalog_api_query,
} from "@/features/catalog/catalog_filters";
import { CatalogItemFormDialog } from "@/features/catalog/catalog_item_form_dialog";
import { CatalogItemToggleDialog } from "@/features/catalog/catalog_item_toggle_dialog";
import {
  CatalogItemsTable,
  CatalogPagination,
  CatalogTableSkeleton,
} from "@/features/catalog/catalog_items_table";
import { use_catalog_items_list_query } from "@/features/catalog/use_catalog_queries";
import { trim_python_whitespace } from "@/lib/text_validation";

const SEARCH_DEBOUNCE_MS = 300;

interface CatalogFeedbackBanner {
  readonly messageAr: string;
  readonly itemId?: string;
}

export function CatalogItemsListPage() {
  const { user } = use_auth();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();

  const filters = useMemo(
    () => parse_catalog_search_params(searchParams),
    [searchParams],
  );

  const [searchInput, setSearchInput] = useState(filters.search);
  const [categoryInput, setCategoryInput] = useState(filters.category ?? "");

  // Write modal state (`RESTAURANT_ADMIN` only)
  const [formDialogState, setFormDialogState] = useState<{
    readonly open: boolean;
    readonly mode: "create" | "edit";
    readonly item: MenuItemDTO | null;
  }>({ open: false, mode: "create", item: null });
  const [toggleTarget, setToggleTarget] = useState<MenuItemDTO | null>(null);
  const [feedbackBanner, setFeedbackBanner] = useState<CatalogFeedbackBanner | null>(null);

  // Keep local inputs aligned when URL search params change (e.g. Back/Forward or Reset)
  useEffect(() => {
    setSearchInput(filters.search);
  }, [filters.search]);

  useEffect(() => {
    setCategoryInput(filters.category ?? "");
  }, [filters.category]);

  // Debounce search text updates (300ms) into URL using `replace: true`.
  // Normalize & sanitize before comparing against `filters.search` (F3.2-MIN-1).
  useEffect(() => {
    const sanitizedInput = sanitize_catalog_filter_text(
      searchInput,
      MAX_CATALOG_SEARCH_LENGTH,
    );
    const trimmedUrl = trim_python_whitespace(filters.search);
    if (sanitizedInput === trimmedUrl) {
      return;
    }

    const timer = window.setTimeout(() => {
      const nextState: CatalogFilterState = {
        ...filters,
        search: sanitizedInput,
        page: 1,
      };
      setSearchParams(serialize_catalog_filter_state(nextState), { replace: true });
    }, SEARCH_DEBOUNCE_MS);

    return () => window.clearTimeout(timer);
  }, [searchInput, filters, setSearchParams]);

  const apiQuery = useMemo(() => to_catalog_api_query(filters), [filters]);
  const catalogQuery = use_catalog_items_list_query(apiQuery);

  // Deduplicated non-null categories visible on the CURRENT page ONLY
  const currentPageCategories = useMemo(() => {
    const items = catalogQuery.data?.items ?? [];
    const seen = new Set<string>();
    const list: string[] = [];
    for (const item of items) {
      if (item.category && !seen.has(item.category)) {
        seen.add(item.category);
        list.push(item.category);
      }
    }
    return list;
  }, [catalogQuery.data?.items]);

  const updateFilters = (patch: Partial<CatalogFilterState>) => {
    const nextState: CatalogFilterState = {
      ...filters,
      ...patch,
    };
    setSearchParams(serialize_catalog_filter_state(nextState));
  };

  const applyCategoryFilter = () => {
    const cleaned = sanitize_catalog_filter_text(
      categoryInput,
      MAX_CATALOG_CATEGORY_LENGTH,
    ).trim();
    const nextCategory = cleaned === "" ? null : cleaned;
    setCategoryInput(nextCategory ?? "");
    if (nextCategory === filters.category) {
      return;
    }
    updateFilters({ category: nextCategory, page: 1 });
  };

  const clearCategoryFilter = () => {
    setCategoryInput("");
    if (filters.category !== null) {
      updateFilters({ category: null, page: 1 });
    }
  };

  const selectCategoryFromRow = (category: string) => {
    setCategoryInput(category);
    if (category === filters.category && filters.page === 1) {
      return;
    }
    updateFilters({ category, page: 1 });
  };

  const resetFilters = () => {
    setSearchInput("");
    setCategoryInput("");
    setSearchParams(serialize_catalog_filter_state(DEFAULT_CATALOG_FILTER_STATE));
  };

  const canWrite = Boolean(user && can_write_catalog(user.role));
  const isCatalogReadOnlySupervisor = Boolean(user && !can_write_catalog(user.role));
  const activeFilters = has_active_catalog_filters(filters);
  const errorStatus = is_api_error(catalogQuery.error) ? catalogQuery.error.status : null;
  const isOutOfRangePage =
    catalogQuery.data !== undefined &&
    catalogQuery.data.items.length === 0 &&
    catalogQuery.data.total > 0 &&
    catalogQuery.data.page > Math.max(1, catalogQuery.data.total_pages);
  const hasFreshResults =
    catalogQuery.data !== undefined &&
    !catalogQuery.isError &&
    !catalogQuery.isPlaceholderData;

  const openCreateDialog = () => {
    if (!canWrite) return;
    setFormDialogState({ open: true, mode: "create", item: null });
  };

  const openEditDialog = (targetItem: MenuItemDTO) => {
    if (!canWrite) return;
    setFormDialogState({ open: true, mode: "edit", item: targetItem });
  };

  const openToggleDialog = (targetItem: MenuItemDTO) => {
    if (!canWrite) return;
    setToggleTarget(targetItem);
  };

  const handleFormSuccess = (savedItem: MenuItemDTO, mode: "create" | "edit") => {
    setFeedbackBanner({
      messageAr:
        mode === "create"
          ? `تم إنشاء الصنف «${savedItem.canonical_name_ar}» بنجاح.`
          : `تم تحديث بيانات الصنف «${savedItem.canonical_name_ar}» بنجاح.`,
      itemId: savedItem.id,
    });
  };

  const handleToggleSuccess = (updatedItem: MenuItemDTO) => {
    setFeedbackBanner({
      messageAr: updatedItem.is_active
        ? `تم تفعيل الصنف «${updatedItem.canonical_name_ar}» بنجاح.`
        : `تم إيقاف الصنف «${updatedItem.canonical_name_ar}» بنجاح.`,
      itemId: updatedItem.id,
    });
  };

  return (
    <div className="space-y-5">
      {/* Minimal Page Header: title, short description, single primary CTA */}
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div className="space-y-1">
          <h1 className="m-0 text-2xl font-bold leading-tight text-[var(--color-text-primary)]">
            أصناف الكتالوج الموحد
          </h1>
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">
            المرجع المركزي لأصناف المطعم وإدارتها اليومية.
            {isCatalogReadOnlySupervisor ? " للقراءة فقط (مشرف فرع)." : ""}
          </p>
        </div>

        {canWrite ? (
          <Button
            variant="primary"
            size="md"
            onClick={openCreateDialog}
            className="self-start sm:self-auto"
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            إضافة صنف جديد
          </Button>
        ) : null}
      </header>

      {/* Mutation Success Feedback Banner */}
      {feedbackBanner ? (
        <div
          role="status"
          aria-live="polite"
          className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] px-4 py-3 text-xs font-medium text-[var(--color-status-success-fg)]"
        >
          <div className="flex flex-wrap items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{feedbackBanner.messageAr}</span>
            {feedbackBanner.itemId ? (
              <Link
                to={`/catalog/items/${encodeURIComponent(feedbackBanner.itemId)}`}
                state={{ returnSearch: location.search }}
                className="underline hover:opacity-80"
              >
                عرض التفاصيل
              </Link>
            ) : null}
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label="إغلاق الإشعار"
            onClick={() => setFeedbackBanner(null)}
            className="h-7 px-2 text-current"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
        </div>
      ) : null}

      {/* Unified Catalog Data Surface Card (no overflow-hidden so DropdownMenu never clips) */}
      <Card>
        <CatalogFilterBar
          embedded
          filters={filters}
          searchInput={searchInput}
          categoryInput={categoryInput}
          onSearchInputChange={setSearchInput}
          onCategoryInputChange={setCategoryInput}
          onApplyCategory={applyCategoryFilter}
          onClearCategory={clearCategoryFilter}
          onUpdateFilters={updateFilters}
          onResetFilters={resetFilters}
          currentPageCategories={currentPageCategories}
        />

        {/* Integrated utility line: result count & quiet refresh */}
        <div className="flex items-center justify-between gap-3 border-t border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)]/45 px-4 py-2.5 sm:px-5">
          <div className="min-h-[1.25rem]">
            {hasFreshResults ? (
              <span className="text-sm font-medium tabular-nums text-[var(--color-text-secondary)]">
                {catalogQuery.data.total} صنف
              </span>
            ) : null}
          </div>
          <Button
            variant="ghost"
            size="sm"
            isLoading={catalogQuery.isFetching}
            onClick={() => void catalogQuery.refetch()}
            className="text-[var(--color-text-secondary)]"
          >
            {!catalogQuery.isFetching ? (
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            ) : null}
            {catalogQuery.isFetching ? "جارٍ التحديث..." : "تحديث"}
          </Button>
        </div>

        {/* Placeholder data indicator while updated filter/page query is in flight */}
        {!catalogQuery.isPending && !catalogQuery.isError && catalogQuery.isPlaceholderData ? (
          <div
            role="status"
            aria-live="polite"
            className="flex items-center gap-2 border-t border-[var(--color-status-info-border)] bg-[var(--color-status-info-bg)] px-4 py-2.5 text-xs font-medium text-[var(--color-status-info-fg)] sm:px-5"
          >
            <RefreshCw className="h-3.5 w-3.5 animate-spin shrink-0" aria-hidden="true" />
            <span>
              جارٍ تحديث قائمة الأصناف وفق معايير التصفية الحالية... البيانات المعروضة مؤقتة من
              الطلب السابق.
            </span>
          </div>
        ) : null}

        {/* Main Catalog Table & States */}
        <div className="border-t border-[var(--color-border-subtle)]">
          {catalogQuery.isPending ? (
            <CatalogTableSkeleton embedded />
          ) : catalogQuery.isError ? (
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
                    ? "غير مصرّح بالوصول إلى أصناف الكتالوج"
                    : errorStatus === 422
                      ? "معاملات التصفية غير صالحة"
                      : "تعذّر تحميل أصناف الكتالوج"
                }
                description={
                  is_api_error(catalogQuery.error)
                    ? catalogQuery.error.userMessageAr
                    : "حدث خطأ غير متوقع أثناء جلب أصناف الكتالوج. يرجى إعادة المحاولة."
                }
                onRetry={() => void catalogQuery.refetch()}
                isRetrying={catalogQuery.isFetching}
                action={
                  errorStatus === 422 || activeFilters ? (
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
                description={`طلبت عرض الصفحة ${catalogQuery.data.page}، بينما يبلغ إجمالي الصفحات المتاحة ${Math.max(1, catalogQuery.data.total_pages)} لإجمالي ${catalogQuery.data.total} صنف.`}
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
          ) : catalogQuery.data.items.length === 0 ? (
            <div className="p-4 sm:p-6">
              <EmptyState
                icon={<BookOpen className="h-6 w-6" aria-hidden="true" />}
                title={
                  activeFilters
                    ? "لا توجد أصناف مطابقة لمعايير البحث أو التصفية"
                    : "لا توجد أصناف مسجّلة في الكتالوج حتى الآن"
                }
                description={
                  activeFilters
                    ? "جرّب تعديل نص البحث أو مسح الفلاتر لعرض جميع أصناف المطعم."
                    : "لم تُسجَّل أي أصناف موحدة لهذا المطعم بعد."
                }
                action={
                  activeFilters ? (
                    <Button variant="outline" size="sm" onClick={resetFilters}>
                      <RotateCcw className="h-4 w-4" aria-hidden="true" />
                      مسح الفلاتر
                    </Button>
                  ) : canWrite ? (
                    <Button variant="primary" size="sm" onClick={openCreateDialog}>
                      <Plus className="h-4 w-4" aria-hidden="true" />
                      إضافة أول صنف
                    </Button>
                  ) : undefined
                }
              />
            </div>
          ) : (
            <CatalogItemsTable
              embedded
              items={catalogQuery.data.items}
              returnSearch={location.search}
              isFetching={catalogQuery.isFetching}
              canWrite={canWrite}
              onSelectCategory={selectCategoryFromRow}
              onEditItem={canWrite ? openEditDialog : undefined}
              onToggleActiveItem={canWrite ? openToggleDialog : undefined}
            />
          )}
        </div>

        {/* Integrated Pagination Footer */}
        {!catalogQuery.isPending &&
        !catalogQuery.isError &&
        catalogQuery.data.total > 0 &&
        (isOutOfRangePage || catalogQuery.data.items.length > 0) ? (
          <CardFooter className="py-3 sm:px-5">
            <CatalogPagination
              page={catalogQuery.data.page}
              pageSize={catalogQuery.data.page_size}
              total={catalogQuery.data.total}
              totalPages={catalogQuery.data.total_pages}
              isFetching={catalogQuery.isFetching}
              onPageChange={(nextPage) => updateFilters({ page: nextPage })}
            />
          </CardFooter>
        ) : null}
      </Card>

      {canWrite ? (
        <>
          <CatalogItemFormDialog
            open={formDialogState.open}
            mode={formDialogState.mode}
            item={formDialogState.item}
            currentPageCategories={currentPageCategories}
            onOpenChange={(nextOpen) =>
              setFormDialogState((prev) => ({
                ...prev,
                open: nextOpen,
                item: nextOpen ? prev.item : null,
              }))
            }
            onSuccess={handleFormSuccess}
          />
          <CatalogItemToggleDialog
            item={toggleTarget}
            onOpenChange={(nextOpen) => {
              if (!nextOpen) {
                setToggleTarget(null);
              }
            }}
            onSuccess={handleToggleSuccess}
          />
        </>
      ) : null}
    </div>
  );
}
