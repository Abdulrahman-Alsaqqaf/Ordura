import { PageHeader } from "@/components/layout/page_header";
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
import { ViewSwitch } from "@/components/ui/view_switch";
import { Card, CardFooter } from "@/components/ui/card";
import { use_auth } from "@/features/auth/auth_context";
import { can_write_catalog } from "@/features/auth/role_utils";
import { CatalogFilterBar } from "@/features/catalog/catalog_filter_bar";
import {
  type CatalogFilterState,
  DEFAULT_CATALOG_FILTER_STATE,
  has_active_catalog_filters,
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
import { use_unlinked_order_items_query } from "@/features/catalog/item_links";
import { use_items_pricing_query } from "@/features/catalog/use_catalog_s5_queries";
import { use_catalog_items_list_query } from "@/features/catalog/use_catalog_queries";
import { count_ar, ITEM_FORMS } from "@/lib/plural_ar";
import { trim_python_whitespace } from "@/lib/text_validation";

const SEARCH_DEBOUNCE_MS = 300;

interface CatalogFeedbackBanner {
  readonly messageAr: string;
  readonly itemId?: string;
  readonly problem?: string;
}

export function CatalogItemsListPage() {
  const { user } = use_auth();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();

  const filters = useMemo(
    () => parse_catalog_search_params(searchParams),
    [searchParams],
  );

  const [cards, setCards] = useState(false);
  const [searchInput, setSearchInput] = useState(filters.search);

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

  // The pricing list holds the whole menu, so it gives every category and the price of each row.
  // It is optional here: without it the page still works, with this page's categories and no price.
  const pricingQuery = use_items_pricing_query();
  const pricing = useMemo(
    () => new Map((pricingQuery.data ?? []).map((item) => [item.id, item])),
    [pricingQuery.data],
  );
  const categories = useMemo(() => {
    const source = pricingQuery.data?.length ? pricingQuery.data : (catalogQuery.data?.items ?? []);
    return [...new Set(source.flatMap((item) => (item.category ? [item.category] : [])))].sort(
      (a, b) => a.localeCompare(b, "ar"),
    );
  }, [pricingQuery.data, catalogQuery.data?.items]);

  const updateFilters = (patch: Partial<CatalogFilterState>) => {
    const nextState: CatalogFilterState = {
      ...filters,
      ...patch,
    };
    setSearchParams(serialize_catalog_filter_state(nextState));
  };

  const selectCategoryFromRow = (category: string) => {
    if (category === filters.category && filters.page === 1) {
      return;
    }
    updateFilters({ category, page: 1 });
  };

  const resetFilters = () => {
    setSearchInput("");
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

  const handleFormSuccess = (savedItem: MenuItemDTO, mode: "create" | "edit", problem?: string) => {
    setFeedbackBanner({
      problem,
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

  const soldUnlinked = use_unlinked_order_items_query(Boolean(user)).data ?? [];
  const missingLinks = (pricingQuery.data ?? []).filter(
    (item) => item.is_active && item.partner_prices.some((app) => !app.is_mapped),
  ).length;

  return (
    <div className="space-y-5">
      <PageHeader
        title="قائمة الأصناف"
        description={`كل ما يبيعه المطعم وسعره. أي تعديل هنا يصل إلى تطبيقات التوصيل المربوطة.${isCatalogReadOnlySupervisor ? " للقراءة فقط (مشرف فرع)." : ""}`}
        actions={
          canWrite ? (
            <Button variant="primary" size="sm" onClick={openCreateDialog}>
              <Plus className="h-4 w-4" aria-hidden="true" />
              إضافة صنف جديد
            </Button>
          ) : null
        }
      />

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
            {feedbackBanner.problem ? (
              <strong className="basis-full text-[var(--color-status-warning-fg)]">{feedbackBanner.problem}</strong>
            ) : null}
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

      {soldUnlinked.length || missingLinks ? (
        <div className="animate-ordura-panel flex flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] px-4 py-2.5 text-sm text-[var(--color-status-warning-fg)]">
          <span>
            {soldUnlinked.length
              ? `في طلباتك أصناف لم تُربط بهذه القائمة: ${count_ar(soldUnlinked.length, ITEM_FORMS)}.`
              : `أصناف لم تُربط بكل التطبيقات: ${count_ar(missingLinks, ITEM_FORMS)}.`}
          </span>
          <Link to="/catalog/mappings" className="font-semibold underline underline-offset-4">
            اربطها الآن
          </Link>
        </div>
      ) : null}

      {/* Unified Catalog Data Surface Card (no overflow-hidden so DropdownMenu never clips) */}
      <Card>
        <CatalogFilterBar
          embedded
          filters={filters}
          searchInput={searchInput}
          onSearchInputChange={setSearchInput}
          onUpdateFilters={updateFilters}
          onResetFilters={resetFilters}
          categories={categories}
        />

        {/* Integrated utility line: result count & quiet refresh */}
        <div className="flex items-center justify-between gap-3 border-t border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)]/45 px-4 py-2.5 sm:px-5">
          <div className="min-h-[1.25rem]">
            {hasFreshResults ? (
              <span className="text-sm font-medium tabular-nums text-[var(--color-text-secondary)]">
                {count_ar(catalogQuery.data.total, ITEM_FORMS)}
              </span>
            ) : null}
          </div>
          <div className="flex items-center gap-2">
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
            <ViewSwitch cards={cards} onChange={setCards} className="hidden lg:inline-flex" />
          </div>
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
                    ? "غير مصرّح بالوصول إلى أصناف القائمة"
                    : errorStatus === 422
                      ? "معاملات التصفية غير صالحة"
                      : "تعذّر تحميل أصناف القائمة"
                }
                description={
                  is_api_error(catalogQuery.error)
                    ? catalogQuery.error.userMessageAr
                    : "حدث خطأ غير متوقع أثناء جلب أصناف القائمة. يرجى إعادة المحاولة."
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
                    : "لا توجد أصناف مسجّلة في القائمة حتى الآن"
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
              cards={cards}
              embedded
              items={catalogQuery.data.items}
              pricing={pricing}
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
            currentPageCategories={categories}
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
