import { RotateCcw } from "lucide-react";
import { useMemo } from "react";
import type { MenuItemDTO, PartnerMatchMethod, TrustedStoreDTO } from "@/api/api_types";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { PARTNER_MATCH_METHODS } from "@/features/catalog/index";
import {
  apply_partner_mapping_filter_patch,
  DEFAULT_PARTNER_MAPPING_FILTER_STATE,
  has_active_partner_mapping_filters,
  MAX_PARTNER_MAPPING_PAGE_SIZE,
  PARTNER_MAPPING_PAGE_SIZE_OPTIONS,
  type PartnerMappingFilterState,
} from "@/features/catalog/partner_mapping_filters";
import {
  bool_filter_to_select_value,
  select_value_to_bool_filter,
} from "@/lib/filter_utils";
import { cn } from "@/lib/cn";

export interface PartnerMappingsFilterBarProps {
  /** Current URL-backed filter state parsed via `partner_mapping_filters.ts`. */
  readonly filters: PartnerMappingFilterState;
  /** Receives the next normalized `PartnerMappingFilterState` (with `page: 1` on filter changes). */
  readonly onFiltersChange: (nextState: PartnerMappingFilterState) => void;
  /** Optional explicit reset callback; defaults to restoring `DEFAULT_PARTNER_MAPPING_FILTER_STATE`. */
  readonly onResetFilters?: () => void;
  /** Trusted stores returned by `GET /api/v1/catalog/stores` to populate integration, branch, and store options. */
  readonly stores: readonly TrustedStoreDTO[];
  /** True while trusted stores are loading for the first time. */
  readonly storesLoading?: boolean;
  /** Canonical catalog items returned by `GET /api/v1/catalog/items` to populate `menu_item_id` options. */
  readonly menuItems: readonly MenuItemDTO[];
  /** True while canonical catalog items are loading for the first time. */
  readonly menuItemsLoading?: boolean;
  /** Total catalog items count reported by Backend (discloses >100 truncation transparently). */
  readonly menuItemsTotal?: number;
  readonly embedded?: boolean;
}

const MATCH_METHOD_LABELS_AR: Readonly<Record<PartnerMatchMethod, string>> = {
  EXTERNAL_ID: "بمعرّف الصنف",
  NORMALIZED_NAME: "باسم الصنف",
};

interface IntegrationOption {
  readonly id: string;
  readonly sourceName: string;
  readonly sourceCode: string;
  readonly isActive: boolean;
}

interface BranchOption {
  readonly id: string;
  readonly branchName: string;
  readonly branchCode: string;
  readonly isActive: boolean;
}

interface StoreOption {
  readonly externalStoreId: string;
  readonly label: string;
}

function is_partner_match_method(raw: string): raw is PartnerMatchMethod {
  return (PARTNER_MATCH_METHODS as readonly string[]).includes(raw);
}

/**
 * Simplified flat filter bar (`F5.3.3`) using F5.2 `<Select />` for all seven contract-supported
 * filter/pagination controls of `GET /api/v1/catalog/mappings`:
 * `integration_id`, `branch_id`, `external_store_id`, `menu_item_id`, `match_method`,
 * `is_active`, and `page_size` (`1..100`).
 *
 * Performs ZERO API calls internally and preserves unlisted URL values verbatim so displayed
 * controls and actual API query state never diverge.
 */
export function PartnerMappingsFilterBar({
  filters,
  onFiltersChange,
  onResetFilters,
  stores,
  storesLoading = false,
  menuItems,
  menuItemsLoading = false,
  menuItemsTotal,
  embedded = false,
}: PartnerMappingsFilterBarProps) {
  const integrationOptions = useMemo<readonly IntegrationOption[]>(() => {
    const seen = new Set<string>();
    const list: IntegrationOption[] = [];
    for (const store of stores) {
      const normalizedId = store.integration_id.toLowerCase();
      if (!seen.has(normalizedId)) {
        seen.add(normalizedId);
        list.push({
          id: normalizedId,
          sourceName: store.source_name,
          sourceCode: store.source_code,
          isActive: store.integration_is_active,
        });
      }
    }
    return list;
  }, [stores]);

  const branchOptions = useMemo<readonly BranchOption[]>(() => {
    const seen = new Set<string>();
    const list: BranchOption[] = [];
    for (const store of stores) {
      const normalizedId = store.branch_id.toLowerCase();
      if (!seen.has(normalizedId)) {
        seen.add(normalizedId);
        list.push({
          id: normalizedId,
          branchName: store.branch_name,
          branchCode: store.branch_code,
          isActive: store.branch_is_active,
        });
      }
    }
    return list;
  }, [stores]);

  const storeOptions = useMemo<readonly StoreOption[]>(() => {
    const matchingStores = stores.filter((store) => {
      if (
        filters.integration_id !== null &&
        store.integration_id.toLowerCase() !== filters.integration_id.toLowerCase()
      ) {
        return false;
      }
      if (
        filters.branch_id !== null &&
        store.branch_id.toLowerCase() !== filters.branch_id.toLowerCase()
      ) {
        return false;
      }
      return true;
    });

    const sourceNamesByStoreId = new Map<string, Set<string>>();
    for (const store of matchingStores) {
      let names = sourceNamesByStoreId.get(store.external_store_id);
      if (!names) {
        names = new Set<string>();
        sourceNamesByStoreId.set(store.external_store_id, names);
      }
      names.add(store.source_name);
    }

    const seen = new Set<string>();
    const list: StoreOption[] = [];
    for (const store of matchingStores) {
      if (seen.has(store.external_store_id)) {
        continue;
      }
      seen.add(store.external_store_id);
      const sources = sourceNamesByStoreId.get(store.external_store_id);
      const label =
        sources && sources.size === 1
          ? `${store.external_store_id} — ${store.source_name}`
          : store.external_store_id;
      list.push({
        externalStoreId: store.external_store_id,
        label,
      });
    }
    return list;
  }, [stores, filters.integration_id, filters.branch_id]);

  const normalizedIntegrationFilter = filters.integration_id?.toLowerCase() ?? "";
  const normalizedBranchFilter = filters.branch_id?.toLowerCase() ?? "";
  const normalizedMenuItemFilter = filters.menu_item_id?.toLowerCase() ?? "";

  const hasUnlistedIntegration =
    normalizedIntegrationFilter !== "" &&
    !integrationOptions.some((option) => option.id === normalizedIntegrationFilter);
  const hasUnlistedBranch =
    normalizedBranchFilter !== "" &&
    !branchOptions.some((option) => option.id === normalizedBranchFilter);
  const hasUnlistedStore =
    filters.external_store_id !== null &&
    filters.external_store_id !== "" &&
    !storeOptions.some((option) => option.externalStoreId === filters.external_store_id);
  const hasUnlistedMenuItem =
    normalizedMenuItemFilter !== "" &&
    !menuItems.some((item) => item.id.toLowerCase() === normalizedMenuItemFilter);

  const hasCustomPageSize = !(PARTNER_MAPPING_PAGE_SIZE_OPTIONS as readonly number[]).includes(
    filters.page_size,
  );
  const activeFiltersExist = has_active_partner_mapping_filters(filters);
  const menuItemsTruncated =
    menuItemsTotal !== undefined && menuItemsTotal > menuItems.length && menuItems.length > 0;

  const updateFilter = (patch: Partial<PartnerMappingFilterState>) => {
    onFiltersChange(apply_partner_mapping_filter_patch(filters, patch));
  };

  const handleReset = () => {
    if (onResetFilters) {
      onResetFilters();
      return;
    }
    onFiltersChange(DEFAULT_PARTNER_MAPPING_FILTER_STATE);
  };

  const secondaryFiltersActive = Boolean(
    filters.branch_id || filters.external_store_id || filters.match_method,
  );

  return (
    <div
      role="search"
      aria-label="تصفية الروابط"
      className={cn(
        "space-y-3 p-4 sm:p-5",
        !embedded &&
          "rounded-[var(--comp-card-radius)] border border-[var(--color-border-subtle)] bg-[var(--comp-card-bg)] shadow-[var(--elevation-surface)]",
      )}
    >
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {/* 1. Integration Filter (`integration_id`) */}
        <div className="space-y-1.5">
          <Label htmlFor="mappings-filter-integration" className="text-xs font-medium text-[var(--color-text-secondary)]">
            شركة التوصيل
          </Label>
          <Select
            id="mappings-filter-integration"
            value={normalizedIntegrationFilter}
            disabled={storesLoading && stores.length === 0 && !hasUnlistedIntegration}
            onChange={(event) =>
              updateFilter({
                integration_id: event.target.value || null,
              })
            }
          >
            <option value="">جميع التطبيقات</option>
            {hasUnlistedIntegration ? (
              <option value={normalizedIntegrationFilter}>
                تطبيق من الرابط ({normalizedIntegrationFilter.slice(0, 8)}…)
              </option>
            ) : null}
            {integrationOptions.map((option) => (
              <option key={option.id} value={option.id}>
                {option.sourceName}
                {!option.isActive ? " (غير نشط)" : ""}
              </option>
            ))}
          </Select>
        </div>

        {/* 4. Target Canonical Catalog Item Filter (`menu_item_id`) */}
        <div className="space-y-1.5">
          <Label htmlFor="mappings-filter-menu-item" className="text-xs font-medium text-[var(--color-text-secondary)]">
            الصنف
          </Label>
          <Select
            id="mappings-filter-menu-item"
            value={normalizedMenuItemFilter}
            disabled={menuItemsLoading && menuItems.length === 0 && !hasUnlistedMenuItem}
            aria-describedby={menuItemsTruncated ? "mappings-filter-menu-item-hint" : undefined}
            onChange={(event) =>
              updateFilter({
                menu_item_id: event.target.value || null,
              })
            }
          >
            <option value="">جميع الأصناف</option>
            {hasUnlistedMenuItem ? (
              <option value={normalizedMenuItemFilter}>
                صنف من الرابط ({normalizedMenuItemFilter.slice(0, 8)}…)
              </option>
            ) : null}
            {menuItems.map((item) => {
              const normalizedItemId = item.id.toLowerCase();
              return (
                <option key={normalizedItemId} value={normalizedItemId}>
                  {item.canonical_name_ar}
                  {!item.is_active ? " (غير نشط)" : ""}
                </option>
              );
            })}
          </Select>
          {menuItemsTruncated ? (
            <p
              id="mappings-filter-menu-item-hint"
              className="m-0 text-xs text-[var(--color-text-muted)]"
            >
              تُعرض أول {menuItems.length} صنف من إجمالي {menuItemsTotal} في القائمة.
            </p>
          ) : null}
        </div>

        {/* 6. Mapping Active Status Filter (`is_active`) */}
        <div className="space-y-1.5">
          <Label htmlFor="mappings-filter-status" className="text-xs font-medium text-[var(--color-text-secondary)]">
            حالة الربط
          </Label>
          <Select
            id="mappings-filter-status"
            value={bool_filter_to_select_value(filters.is_active)}
            onChange={(event) =>
              updateFilter({
                is_active: select_value_to_bool_filter(event.target.value),
              })
            }
          >
            <option value="">الكل</option>
            <option value="true">نشط فقط</option>
            <option value="false">غير نشط فقط</option>
          </Select>
        </div>

        {/* Reset action aligned cleanly on the filter row when active */}
        {activeFiltersExist ? (
          <div className="flex items-end ">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={handleReset}
              className="min-h-[var(--comp-input-height)] w-full sm:w-auto"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              إعادة ضبط الفلاتر
            </Button>
          </div>
        ) : null}
      </div>
      <details open={secondaryFiltersActive || undefined}>
        <summary className="w-fit cursor-pointer text-xs font-semibold text-[var(--color-text-brand)]">
          فلاتر إضافية
        </summary>
        <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {/* 2. Branch Filter (`branch_id`) */}
        <div className="space-y-1.5">
          <Label htmlFor="mappings-filter-branch" className="text-xs font-medium text-[var(--color-text-secondary)]">
            الفرع
          </Label>
          <Select
            id="mappings-filter-branch"
            value={normalizedBranchFilter}
            disabled={storesLoading && stores.length === 0 && !hasUnlistedBranch}
            onChange={(event) =>
              updateFilter({
                branch_id: event.target.value || null,
              })
            }
          >
            <option value="">جميع الفروع</option>
            {hasUnlistedBranch ? (
              <option value={normalizedBranchFilter}>
                فرع من الرابط ({normalizedBranchFilter.slice(0, 8)}…)
              </option>
            ) : null}
            {branchOptions.map((option) => (
              <option key={option.id} value={option.id}>
                {option.branchName}
                {!option.isActive ? " (غير نشط)" : ""}
              </option>
            ))}
          </Select>
        </div>

        {/* 3. Trusted Store Filter (`external_store_id`) */}
        <div className="space-y-1.5">
          <Label htmlFor="mappings-filter-store" className="text-xs font-medium text-[var(--color-text-secondary)]">
            المتجر في التطبيق
          </Label>
          <Select
            id="mappings-filter-store"
            value={filters.external_store_id ?? ""}
            disabled={storesLoading && stores.length === 0 && !hasUnlistedStore}
            onChange={(event) =>
              updateFilter({
                external_store_id: event.target.value || null,
              })
            }
          >
            <option value="">جميع المتاجر</option>
            {hasUnlistedStore && filters.external_store_id ? (
              <option value={filters.external_store_id}>
                {filters.external_store_id} (من الرابط)
              </option>
            ) : null}
            {storeOptions.map((option) => (
              <option key={option.externalStoreId} value={option.externalStoreId}>
                {option.label}
              </option>
            ))}
          </Select>
        </div>

        {/* 5. Match Method Filter (`match_method`) */}
        <div className="space-y-1.5">
          <Label htmlFor="mappings-filter-match-method" className="text-xs font-medium text-[var(--color-text-secondary)]">
            طريقة المطابقة
          </Label>
          <Select
            id="mappings-filter-match-method"
            value={filters.match_method ?? ""}
            onChange={(event) => {
              const raw = event.target.value;
              updateFilter({
                match_method: is_partner_match_method(raw) ? raw : null,
              });
            }}
          >
            <option value="">جميع الطرق</option>
            {PARTNER_MATCH_METHODS.map((method) => (
              <option key={method} value={method}>
                {MATCH_METHOD_LABELS_AR[method]}
              </option>
            ))}
          </Select>
        </div>

        {/* 7. Page Size Selector (`page_size` — preserves every valid URL value 1..100) */}
        <div className="space-y-1.5">
          <Label htmlFor="mappings-filter-page-size" className="text-xs font-medium text-[var(--color-text-secondary)]">
            عدد العناصر بالصفحة
          </Label>
          <Select
            id="mappings-filter-page-size"
            value={String(filters.page_size)}
            onChange={(event) => {
              const parsed = Number.parseInt(event.target.value, 10);
              if (
                Number.isSafeInteger(parsed) &&
                parsed >= 1 &&
                parsed <= MAX_PARTNER_MAPPING_PAGE_SIZE
              ) {
                updateFilter({ page_size: parsed });
              }
            }}
          >
            {hasCustomPageSize ? (
              <option value={String(filters.page_size)}>
                {filters.page_size} (من الرابط)
              </option>
            ) : null}
            {PARTNER_MAPPING_PAGE_SIZE_OPTIONS.map((size) => (
              <option key={size} value={String(size)}>
                {size}
              </option>
            ))}
          </Select>
        </div>

        </div>
      </details>
    </div>
  );
}
