import { Info, Loader2, RefreshCw, Search } from "lucide-react";
import { type RefObject, useEffect, useMemo, useState } from "react";
import type { MenuItemDTO } from "@/api/api_types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import {
  MAX_CATALOG_SEARCH_LENGTH,
  normalize_catalog_uuid,
  slice_unicode_code_points,
} from "@/features/catalog/catalog_filters";
import { use_catalog_items_list_query } from "@/features/catalog/use_catalog_queries";

const ITEM_SEARCH_DEBOUNCE_MS = 300;
const CATALOG_ITEMS_SELECTOR_PAGE_SIZE = 100;

export interface BaselineCatalogItemOption {
  readonly id: string;
  readonly sku: string;
  readonly nameAr: string;
  readonly isActive: boolean;
}

export interface PartnerMappingCatalogItemPickerProps {
  readonly formId: string;
  readonly enabled: boolean;
  readonly value: string;
  readonly onChange: (normalizedMenuItemId: string) => void;
  readonly disabled?: boolean;
  readonly error?: string;
  /** Empty placeholder `<option>` rendered in Create mode; omitted in Edit mode. */
  readonly placeholderOptionLabel?: string;
  /** Currently linked item pinned with `[الحالي]` in Edit mode. */
  readonly baselineItem?: BaselineCatalogItemOption | null;
  readonly selectRef?: RefObject<HTMLSelectElement | null>;
}

/**
 * Searchable canonical catalog menu item selector (`menu_item_id`) shared by
 * `PartnerMappingCreateForm` and `PartnerMappingEditForm` (`F5.3.3` using F5.2 `<Select />`).
 *
 * - Supports >100 tenant catalog items via debounced `GET /api/v1/catalog/items?search=...`.
 * - Preserves the selected item (and Edit baseline item) across live searches and displays
 *   an informational warning when linking to an inactive catalog item.
 */
export function PartnerMappingCatalogItemPicker({
  formId,
  enabled,
  value,
  onChange,
  disabled = false,
  error,
  placeholderOptionLabel,
  baselineItem = null,
  selectRef,
}: PartnerMappingCatalogItemPickerProps) {
  const [itemSearchInput, setItemSearchInput] = useState("");
  const [debouncedItemSearch, setDebouncedItemSearch] = useState("");
  const [selectedMenuItemSnapshot, setSelectedMenuItemSnapshot] = useState<MenuItemDTO | null>(
    null,
  );

  useEffect(() => {
    if (!enabled) {
      return;
    }
    const trimmed = itemSearchInput.trim();
    if (trimmed === debouncedItemSearch) {
      return;
    }
    const timer = window.setTimeout(() => {
      setDebouncedItemSearch(trimmed);
    }, ITEM_SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [enabled, itemSearchInput, debouncedItemSearch]);

  const catalogItemsQuery = use_catalog_items_list_query(
    {
      page: 1,
      page_size: CATALOG_ITEMS_SELECTOR_PAGE_SIZE,
      ...(debouncedItemSearch !== "" ? { search: debouncedItemSearch } : {}),
    },
    enabled,
  );

  const fetchedCatalogItems = catalogItemsQuery.data?.items ?? [];
  const totalCatalogItems = catalogItemsQuery.data?.total;

  // Build deduplicated menu item options that ALWAYS retain the Edit baseline and the
  // currently selected item even across live search queries or >100 catalog items.
  const menuItemOptions = useMemo(() => {
    const list: Array<{
      readonly id: string;
      readonly sku: string;
      readonly nameAr: string;
      readonly isActive: boolean;
      readonly isCurrentBaseline?: boolean;
    }> = [];
    const seen = new Set<string>();

    if (baselineItem) {
      const baseId = normalize_catalog_uuid(baselineItem.id);
      seen.add(baseId);
      list.push({
        id: baseId,
        sku: baselineItem.sku,
        nameAr: baselineItem.nameAr,
        isActive: baselineItem.isActive,
        isCurrentBaseline: true,
      });
    }

    if (
      selectedMenuItemSnapshot &&
      value !== "" &&
      normalize_catalog_uuid(selectedMenuItemSnapshot.id) === normalize_catalog_uuid(value)
    ) {
      const snapId = normalize_catalog_uuid(selectedMenuItemSnapshot.id);
      if (!seen.has(snapId)) {
        seen.add(snapId);
        list.push({
          id: snapId,
          sku: selectedMenuItemSnapshot.internal_sku,
          nameAr: selectedMenuItemSnapshot.canonical_name_ar,
          isActive: selectedMenuItemSnapshot.is_active,
        });
      }
    }

    for (const item of fetchedCatalogItems) {
      const normalizedId = normalize_catalog_uuid(item.id);
      if (seen.has(normalizedId)) {
        continue;
      }
      seen.add(normalizedId);
      list.push({
        id: normalizedId,
        sku: item.internal_sku,
        nameAr: item.canonical_name_ar,
        isActive: item.is_active,
      });
    }

    return list;
  }, [baselineItem, selectedMenuItemSnapshot, value, fetchedCatalogItems]);

  const selectedMenuItemOption = useMemo(() => {
    if (!value) {
      return undefined;
    }
    const normalizedTarget = normalize_catalog_uuid(value);
    return menuItemOptions.find((option) => option.id === normalizedTarget);
  }, [value, menuItemOptions]);

  const handleSelectChange = (nextItemId: string) => {
    const normalized = nextItemId ? normalize_catalog_uuid(nextItemId) : "";
    const matchedItem = fetchedCatalogItems.find(
      (item) => normalize_catalog_uuid(item.id) === normalized,
    );
    if (matchedItem) {
      setSelectedMenuItemSnapshot(matchedItem);
    }
    onChange(normalized);
  };

  return (
    <div className="space-y-2.5">
      <div className="space-y-1.5">
        <Label htmlFor={`${formId}-item-search`} className="text-xs font-medium text-[var(--color-text-secondary)]">
          البحث في أصناف الكتالوج الموحّد (اختياري)
        </Label>
        <div className="relative">
          <Search
            className="pointer-events-none absolute top-1/2 start-3 h-4 w-4 -translate-y-1/2 text-[var(--color-text-muted)]"
            aria-hidden="true"
          />
          <Input
            id={`${formId}-item-search`}
            type="search"
            dir="rtl"
            placeholder="ابحث بالرمز (SKU) أو الاسم العربي أو الإنجليزي"
            className="ps-9 pe-3"
            disabled={disabled}
            value={itemSearchInput}
            onChange={(event) =>
              setItemSearchInput(
                slice_unicode_code_points(event.target.value, MAX_CATALOG_SEARCH_LENGTH),
              )
            }
          />
        </div>
      </div>

      <div className="space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <Label htmlFor={`${formId}-menu-item`}>
            الصنف الموحّد المستهدف{" "}
            <span className="text-[var(--color-status-danger-fg)]" aria-hidden="true">
              *
            </span>
          </Label>
          {catalogItemsQuery.isFetching ? (
            <span className="inline-flex items-center gap-1 text-xs text-[var(--color-text-muted)]">
              <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
              جارٍ تحديث الأصناف...
            </span>
          ) : null}
        </div>

        {catalogItemsQuery.isError ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-2.5 text-xs text-[var(--color-status-danger-fg)]"
          >
            <span>تعذّر تحميل أصناف الكتالوج الموحّد.</span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={catalogItemsQuery.isFetching}
              onClick={() => void catalogItemsQuery.refetch()}
            >
              <RefreshCw
                className={
                  catalogItemsQuery.isFetching ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"
                }
                aria-hidden="true"
              />
              إعادة المحاولة
            </Button>
          </div>
        ) : (
          <Select
            ref={selectRef}
            id={`${formId}-menu-item`}
            value={value ? normalize_catalog_uuid(value) : ""}
            disabled={disabled || (catalogItemsQuery.isPending && menuItemOptions.length === 0)}
            aria-invalid={Boolean(error)}
            aria-describedby={error ? `${formId}-menu-item-error` : `${formId}-menu-item-hint`}
            onChange={(event) => handleSelectChange(event.target.value)}
          >
            {placeholderOptionLabel !== undefined ? (
              <option value="">
                {catalogItemsQuery.isPending && menuItemOptions.length === 0
                  ? "جارٍ تحميل أصناف الكتالوج..."
                  : placeholderOptionLabel}
              </option>
            ) : null}
            {menuItemOptions.map((option) => (
              <option key={option.id} value={option.id}>
                {option.nameAr} ({option.sku})
                {!option.isActive ? " — غير نشط" : ""}
                {option.isCurrentBaseline ? " [الحالي]" : ""}
              </option>
            ))}
          </Select>
        )}

        {error ? (
          <p
            id={`${formId}-menu-item-error`}
            role="alert"
            className="m-0 text-xs text-[var(--color-status-danger-fg)]"
          >
            {error}
          </p>
        ) : (
          <p
            id={`${formId}-menu-item-hint`}
            className="m-0 text-xs leading-relaxed text-[var(--color-text-muted)]"
          >
            {totalCatalogItems !== undefined && totalCatalogItems > fetchedCatalogItems.length
              ? `تُعرض أول ${fetchedCatalogItems.length} نتيجة من إجمالي ${totalCatalogItems} صنف؛ استخدم البحث أعلاه للوصول لبقية الأصناف.`
              : !catalogItemsQuery.isPending &&
                  !catalogItemsQuery.isError &&
                  fetchedCatalogItems.length === 0
                ? debouncedItemSearch !== ""
                  ? "لا توجد أصناف مطابقة لنص البحث الحالي."
                  : "لا توجد أصناف مسجّلة في الكتالوج الموحّد حتى الآن."
                : "يُسمح بالربط مع أي صنف في الكتالوج (يظهر تنبيه إذا كان غير نشط)."}
          </p>
        )}

        {selectedMenuItemOption && !selectedMenuItemOption.isActive ? (
          <p
            role="note"
            className="m-0 flex items-start gap-1.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-2.5 text-xs leading-relaxed text-[var(--color-status-warning-fg)]"
          >
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>
              تنبيه: الصنف الموحّد المختار غير نشط حالياً في الكتالوج، لكن النظام يسمح بربطه بشكل
              مستقل عن حالة تفعيل الربط.
            </span>
          </p>
        ) : null}
      </div>
    </div>
  );
}
