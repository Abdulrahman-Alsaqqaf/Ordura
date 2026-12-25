import { RotateCcw, Search, Tag, X } from "lucide-react";
import type { FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import {
  CATALOG_PAGE_SIZE_OPTIONS,
  type CatalogFilterState,
  has_active_catalog_filters,
  MAX_CATALOG_CATEGORY_LENGTH,
  MAX_CATALOG_SEARCH_LENGTH,
  slice_unicode_code_points,
} from "@/features/catalog/catalog_filters";
import { cn } from "@/lib/cn";
import {
  bool_filter_to_select_value,
  select_value_to_bool_filter,
} from "@/lib/filter_utils";
import { trim_python_whitespace } from "@/lib/text_validation";

export interface CatalogFilterBarProps {
  readonly filters: CatalogFilterState;
  readonly searchInput: string;
  readonly categoryInput: string;
  readonly onSearchInputChange: (value: string) => void;
  readonly onCategoryInputChange: (value: string) => void;
  readonly onApplyCategory: () => void;
  readonly onClearCategory: () => void;
  readonly onUpdateFilters: (patch: Partial<CatalogFilterState>) => void;
  readonly onResetFilters: () => void;
  readonly currentPageCategories: readonly string[];
  readonly embedded?: boolean;
}

/**
 * Clean, flat search & filter strip (`F5.3.2-R1`).
 * Preserves exact `sm:grid-cols-12` responsive contract (`F3.2-MIN-2`), explicit category
 * application (Enter or Apply button), current-page-only datalist, and Unicode normalization.
 */
export function CatalogFilterBar({
  filters,
  searchInput,
  categoryInput,
  onSearchInputChange,
  onCategoryInputChange,
  onApplyCategory,
  onClearCategory,
  onUpdateFilters,
  onResetFilters,
  currentPageCategories,
  embedded = false,
}: CatalogFilterBarProps) {
  const activeFiltersExist =
    has_active_catalog_filters(filters) ||
    trim_python_whitespace(searchInput) !== "" ||
    trim_python_whitespace(categoryInput) !== "";

  const hasCustomPageSize = !(CATALOG_PAGE_SIZE_OPTIONS as readonly number[]).includes(
    filters.page_size,
  );
  const canClearCategory = filters.category !== null || categoryInput.trim() !== "";

  const handleCategorySubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    onApplyCategory();
  };

  return (
    <section
      aria-label="البحث والتصفية"
      className={cn(
        "space-y-3 p-4 sm:p-5",
        !embedded &&
          "rounded-[var(--comp-card-radius)] border border-[var(--color-border-subtle)] bg-[var(--comp-card-bg)] shadow-[var(--elevation-surface)]",
      )}
    >
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-12">
        {/* Debounced Search (300ms) across SKU, Arabic name, English name */}
        <div className="space-y-1.5 sm:col-span-12 lg:col-span-4">
          <Label htmlFor="catalog-filter-search">البحث في الأصناف</Label>
          <div className="relative">
            <Search
              className="pointer-events-none absolute top-1/2 start-3 h-4 w-4 -translate-y-1/2 text-[var(--color-text-muted)]"
              aria-hidden="true"
            />
            <Input
              id="catalog-filter-search"
              type="search"
              placeholder="ابحث بالاسم أو SKU"
              className={cn("ps-9", searchInput !== "" ? "pe-9" : "pe-3")}
              value={searchInput}
              onChange={(event) =>
                onSearchInputChange(
                  slice_unicode_code_points(event.target.value, MAX_CATALOG_SEARCH_LENGTH),
                )
              }
            />
            {searchInput !== "" ? (
              <button
                type="button"
                onClick={() => onSearchInputChange("")}
                aria-label="مسح نص البحث"
                className="absolute top-1/2 end-2.5 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-full text-[var(--color-text-muted)] transition-colors hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] cursor-pointer"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            ) : null}
          </div>
        </div>

        {/* Explicit Exact-Match Category Filter (Enter or Apply button) */}
        <form onSubmit={handleCategorySubmit} className="space-y-1.5 sm:col-span-12 lg:col-span-4">
          <Label htmlFor="catalog-filter-category">التصنيف (مطابقة تامة)</Label>
          <div className="flex items-center gap-2">
            <div className="relative flex-1 min-w-0">
              <Tag
                className="pointer-events-none absolute top-1/2 start-3 h-4 w-4 -translate-y-1/2 text-[var(--color-text-muted)]"
                aria-hidden="true"
              />
              <Input
                id="catalog-filter-category"
                type="text"
                list={
                  currentPageCategories.length > 0
                    ? "catalog-current-page-categories"
                    : undefined
                }
                placeholder="مثال: أكلات شعبية"
                aria-describedby="catalog-category-hint"
                className="ps-9 pe-3"
                value={categoryInput}
                onChange={(event) =>
                  onCategoryInputChange(
                    slice_unicode_code_points(
                      event.target.value,
                      MAX_CATALOG_CATEGORY_LENGTH,
                    ),
                  )
                }
              />
              {currentPageCategories.length > 0 ? (
                <datalist id="catalog-current-page-categories">
                  {currentPageCategories.map((cat) => (
                    <option key={cat} value={cat} />
                  ))}
                </datalist>
              ) : null}
            </div>
            <Button type="submit" variant="outline" size="sm" className="min-h-[40px] shrink-0">
              تطبيق
            </Button>
            {canClearCategory ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                aria-label="مسح فلتر التصنيف"
                onClick={onClearCategory}
                className="min-h-[40px] shrink-0 px-2"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </Button>
            ) : null}
          </div>
          <p
            id="catalog-category-hint"
            className="m-0 text-xs leading-snug text-[var(--color-text-muted)] [text-wrap:balance]"
          >
            من تصنيفات الصفحة الحالية فقط وليست قائمة تصنيفات كاملة من الخادم.
          </p>
        </form>

        {/* Active Status Filter (`is_active`) */}
        <div className="space-y-1.5 sm:col-span-6 lg:col-span-2">
          <Label htmlFor="catalog-filter-status">حالة التفعيل</Label>
          <Select
            id="catalog-filter-status"
            value={bool_filter_to_select_value(filters.is_active)}
            onChange={(event) =>
              onUpdateFilters({
                is_active: select_value_to_bool_filter(event.target.value),
                page: 1,
              })
            }
          >
            <option value="">الكل</option>
            <option value="true">نشط</option>
            <option value="false">غير نشط</option>
          </Select>
        </div>

        {/* Page Size Selector — Preserves every valid URL page_size (1..100) */}
        <div className="space-y-1.5 sm:col-span-6 lg:col-span-2">
          <Label htmlFor="catalog-filter-page-size">عدد العناصر بالصفحة</Label>
          <Select
            id="catalog-filter-page-size"
            value={String(filters.page_size)}
            onChange={(event) => {
              const parsed = Number.parseInt(event.target.value, 10);
              if (Number.isFinite(parsed) && parsed >= 1 && parsed <= 100) {
                onUpdateFilters({ page_size: parsed, page: 1 });
              }
            }}
          >
            {hasCustomPageSize ? (
              <option value={String(filters.page_size)}>
                {filters.page_size} (من الرابط)
              </option>
            ) : null}
            {CATALOG_PAGE_SIZE_OPTIONS.map((size) => (
              <option key={size} value={String(size)}>
                {size}
              </option>
            ))}
          </Select>
        </div>
      </div>

      {activeFiltersExist ? (
        <div className="flex justify-end border-t border-[var(--color-border-subtle)] pt-2.5">
          <Button variant="ghost" size="sm" onClick={onResetFilters}>
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            مسح الفلاتر
          </Button>
        </div>
      ) : null}
    </section>
  );
}
