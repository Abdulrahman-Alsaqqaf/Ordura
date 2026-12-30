import { CheckCircle2, Info, Plus, RefreshCw, X } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import type {
  MenuItemDTO,
  PartnerMappingDTO,
  TrustedStoreDTO,
} from "@/api/api_types";
import { Button } from "@/components/ui/button";
import { Card, CardFooter } from "@/components/ui/card";
import { count_ar, LINK_FORMS } from "@/lib/plural_ar";
import { use_auth } from "@/features/auth/auth_context";
import {
  can_write_catalog,
  is_restaurant_role,
} from "@/features/auth/role_utils";
import {
  apply_partner_mapping_filter_patch,
  DEFAULT_PARTNER_MAPPING_FILTER_STATE,
  has_active_partner_mapping_filters,
  parse_partner_mapping_search_params,
  type PartnerMappingFilterState,
  serialize_partner_mapping_filter_state,
  to_partner_mappings_api_query,
} from "@/features/catalog/partner_mapping_filters";
import {
  type PartnerMappingConflictScope,
  PartnerMappingFormDialog,
} from "@/features/catalog/partner_mapping_form_dialog";
import { PartnerMappingToggleDialog } from "@/features/catalog/partner_mapping_toggle_dialog";
import { PartnerMappingsFilterBar } from "@/features/catalog/partner_mappings_filter_bar";
import {
  PartnerMappingsPagination,
  PartnerMappingsTable,
} from "@/features/catalog/partner_mappings_table";
import {
  get_trusted_store_scope_key,
  TrustedStoresSection,
} from "@/features/catalog/trusted_stores_section";
import {
  use_catalog_items_list_query,
  use_catalog_stores_query,
  use_partner_mappings_list_query,
} from "@/features/catalog/use_catalog_queries";

const EMPTY_STORES: readonly TrustedStoreDTO[] = [];
const EMPTY_MENU_ITEMS: readonly MenuItemDTO[] = [];
const EMPTY_MAPPINGS: readonly PartnerMappingDTO[] = [];
const FILTER_MENU_ITEMS_QUERY = { page: 1, page_size: 100 } as const;
const PARTNER_MAPPING_FILTER_PARAM_KEYS = new Set<string>([
  "page",
  "page_size",
  "integration_id",
  "branch_id",
  "external_store_id",
  "menu_item_id",
  "match_method",
  "is_active",
]);

function merge_filter_params_preserving_foreign_keys(
  currentSearchParams: URLSearchParams,
  nextState: PartnerMappingFilterState,
): URLSearchParams {
  const merged = new URLSearchParams();
  for (const [key, value] of currentSearchParams.entries()) {
    if (!PARTNER_MAPPING_FILTER_PARAM_KEYS.has(key)) {
      merged.append(key, value);
    }
  }
  const serializedFilters = serialize_partner_mapping_filter_state(nextState);
  for (const [key, value] of serializedFilters.entries()) {
    merged.append(key, value);
  }
  return merged;
}

interface PartnerMappingsFeedbackBanner {
  readonly tone: "success" | "info";
  readonly messageAr: string;
}

interface FormDialogState {
  readonly open: boolean;
  readonly mode: "create" | "edit";
  readonly mapping: PartnerMappingDTO | null;
  readonly preselectedStore: TrustedStoreDTO | null;
}

const CLOSED_FORM_DIALOG_STATE: FormDialogState = {
  open: false,
  mode: "create",
  mapping: null,
  preselectedStore: null,
};

function describe_mapping_key(mapping: PartnerMappingDTO): string {
  if (mapping.match_method === "EXTERNAL_ID") {
    return mapping.external_item_id ?? "—";
  }
  return mapping.normalized_name_key ?? "—";
}

/**
 * Simplified Partner Mappings Management Page (`/catalog/mappings` — `F5.3.3`).
 *
 * Mirrors the calm operational hierarchy of `CatalogItemsListPage` (`F5.3.2-R1`) while
 * preserving API Contract v2.3.0 / Option A behavior, independent stores error isolation,
 * URL-synced Back/Forward filtering, `BRANCH_SUPERVISOR` read-only access, zero tenant
 * API calls for `PLATFORM_SUPER_ADMIN`, and central `AppShell` identity remount (`R3`).
 */
export function PartnerMappingsPage() {
  const { user } = use_auth();
  const [searchParams, setSearchParams] = useSearchParams();

  const isAllowedTenantUser = Boolean(user && is_restaurant_role(user.role));
  const canWrite = Boolean(user && can_write_catalog(user.role));
  const isReadOnlySupervisor = Boolean(isAllowedTenantUser && !canWrite);
  const isZeroBranchSupervisor = Boolean(
    user &&
      user.role === "BRANCH_SUPERVISOR" &&
      (user.assigned_branch_ids?.length ?? 0) === 0,
  );

  // URL-backed filter & pagination state (supports Back/Forward history navigation)
  const filters = useMemo(
    () => parse_partner_mapping_search_params(searchParams),
    [searchParams],
  );
  const mappingsApiQuery = useMemo(
    () => to_partner_mappings_api_query(filters),
    [filters],
  );

  // Local UI state for write dialogs (`RESTAURANT_ADMIN` only) and non-blocking feedback banner
  const [formDialogState, setFormDialogState] = useState<FormDialogState>(
    CLOSED_FORM_DIALOG_STATE,
  );
  const [toggleTarget, setToggleTarget] = useState<PartnerMappingDTO | null>(null);
  const [feedbackBanner, setFeedbackBanner] =
    useState<PartnerMappingsFeedbackBanner | null>(null);

  // Independent tenant queries — all gated by `isAllowedTenantUser` (zero calls for Platform Admin)
  const storesQuery = use_catalog_stores_query({}, isAllowedTenantUser);
  const mappingsQuery = use_partner_mappings_list_query(
    mappingsApiQuery,
    isAllowedTenantUser,
  );
  const menuItemsQuery = use_catalog_items_list_query(
    FILTER_MENU_ITEMS_QUERY,
    isAllowedTenantUser,
  );

  const stores = storesQuery.data ?? EMPTY_STORES;
  const menuItems = menuItemsQuery.data?.items ?? EMPTY_MENU_ITEMS;
  const menuItemsTotal = menuItemsQuery.data?.total;
  const mappings = mappingsQuery.data?.items ?? EMPTY_MAPPINGS;

  // Composite `(integration_id, external_store_id)` lookup map passed read-only to Table
  const storeByScopeKey = useMemo(() => {
    const map = new Map<string, TrustedStoreDTO>();
    for (const store of stores) {
      map.set(
        get_trusted_store_scope_key(store.integration_id, store.external_store_id),
        store,
      );
    }
    return map;
  }, [stores]);

  const commitFilters = (nextState: PartnerMappingFilterState) => {
    setSearchParams((prevParams) =>
      merge_filter_params_preserving_foreign_keys(prevParams, nextState),
    );
  };

  const handleFiltersChange = (nextState: PartnerMappingFilterState) => {
    commitFilters(nextState);
  };

  const handleResetFilters = () => {
    commitFilters(DEFAULT_PARTNER_MAPPING_FILTER_STATE);
  };

  const handlePageChange = (nextPage: number) => {
    commitFilters(apply_partner_mapping_filter_patch(filters, { page: nextPage }));
  };

  const handleGoToFirstPage = () => {
    handlePageChange(1);
  };

  // Select a Trusted Store using BOTH `integration_id` and `external_store_id` (composite identity)
  // so duplicate `external_store_id` values across different integrations stay disambiguated.
  const handleFilterByStore = (store: TrustedStoreDTO) => {
    const clearConflictingBranch =
      filters.branch_id !== null &&
      filters.branch_id.toLowerCase() !== store.branch_id.toLowerCase();

    commitFilters(
      apply_partner_mapping_filter_patch(filters, {
        integration_id: store.integration_id,
        external_store_id: store.external_store_id,
        ...(clearConflictingBranch ? { branch_id: null } : {}),
      }),
    );
  };

  const handleClearStoreFilter = () => {
    commitFilters(
      apply_partner_mapping_filter_patch(filters, {
        integration_id: null,
        external_store_id: null,
      }),
    );
  };

  // Option A 409 Conflict guidance callback:
  // Apply composite `integration_id + external_store_id + match_method` to URL while clearing
  // `is_active`, `menu_item_id`, and `branch_id` so even inactive existing rows surface immediately.
  const handleLocateExistingMapping = (scope: PartnerMappingConflictScope) => {
    commitFilters(
      apply_partner_mapping_filter_patch(filters, {
        integration_id: scope.integration_id,
        external_store_id: scope.external_store_id,
        match_method: scope.match_method,
        branch_id: null,
        menu_item_id: null,
        is_active: null,
      }),
    );
    setFeedbackBanner({
      tone: "info",
      messageAr: `تمت تصفية الجدول على المتجر «${scope.external_store_id}» (شاملاً الروابط النشطة وغير النشطة) لمراجعة الربط القائم وتعديله أو إعادة تفعيله.`,
    });
  };

  const handleRefreshAll = () => {
    void mappingsQuery.refetch();
    void storesQuery.refetch();
    if (menuItemsQuery.isError) {
      void menuItemsQuery.refetch();
    }
  };

  const handleRetryStores = () => {
    void storesQuery.refetch();
  };

  const openCreateDialog = (preselectedStore: TrustedStoreDTO | null = null) => {
    if (!canWrite) {
      return;
    }
    setFormDialogState({
      open: true,
      mode: "create",
      mapping: null,
      preselectedStore,
    });
  };

  const openEditDialog = (targetMapping: PartnerMappingDTO) => {
    if (!canWrite) {
      return;
    }
    setFormDialogState({
      open: true,
      mode: "edit",
      mapping: targetMapping,
      preselectedStore: null,
    });
  };

  const openToggleDialog = (targetMapping: PartnerMappingDTO) => {
    if (!canWrite) {
      return;
    }
    setToggleTarget(targetMapping);
  };

  const handleFormSuccess = (
    savedMapping: PartnerMappingDTO,
    mode: "create" | "edit",
  ) => {
    const keyLabel = describe_mapping_key(savedMapping);
    setFeedbackBanner({
      tone: "success",
      messageAr:
        mode === "create"
          ? `تم إنشاء ربط المفتاح «${keyLabel}» بالصنف «${savedMapping.menu_item_name_ar}» بنجاح.`
          : `تم تحديث الصنف الموحّد للربط «${keyLabel}» إلى «${savedMapping.menu_item_name_ar}» بنجاح.`,
    });
  };

  const handleToggleSuccess = (updatedMapping: PartnerMappingDTO) => {
    const keyLabel = describe_mapping_key(updatedMapping);
    setFeedbackBanner({
      tone: "success",
      messageAr: updatedMapping.is_active
        ? `تمت إعادة تفعيل ربط المفتاح «${keyLabel}» (${updatedMapping.source_name}) بنجاح.`
        : `تم إيقاف ربط المفتاح «${keyLabel}» (${updatedMapping.source_name}) بنجاح دون حذفه من السجل.`,
    });
  };

  const activeFilters = has_active_partner_mapping_filters(filters);
  const isRefreshingAny = mappingsQuery.isFetching || storesQuery.isFetching;
  const dialogStoresLoading = storesQuery.isPending || storesQuery.isFetching;
  const hasFreshResults =
    mappingsQuery.data !== undefined &&
    !mappingsQuery.isError &&
    !mappingsQuery.isPlaceholderData;

  return (
    <div className="space-y-5">
      {/* Minimal Page Header: title, concise description, single primary CTA */}
      <nav aria-label="أقسام المزامنة وربط الأصناف" className="flex items-center gap-1 border-b border-[var(--color-border-default)]">
        <Link to="/catalog/sync" className="border-b-2 border-transparent px-3.5 py-2 text-sm font-medium text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]">
          حالة المزامنة
        </Link>
        <span aria-current="page" className="border-b-2 border-[var(--color-action-primary)] px-3.5 py-2 text-sm font-semibold text-[var(--color-text-brand)]">
          ربط الأصناف
        </span>
      </nav>

      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div className="space-y-1">
          <h1 className="m-0 text-2xl font-bold leading-tight text-[var(--color-text-primary)]">
            ربط الأصناف بتطبيقات التوصيل
          </h1>
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">
            كل صنف في التطبيق مربوط بصنفه هنا، فتصل الأسعار والتوفر صحيحة وتُحسب المبيعات على الصنف الصحيح.
            {isReadOnlySupervisor ? " للقراءة فقط (مشرف فرع)." : ""}
          </p>
        </div>

        {canWrite ? (
          <Button
            type="button"
            variant="primary"
            size="md"
            onClick={() => openCreateDialog(null)}
            className="self-start sm:self-auto"
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            إنشاء ربط جديد
          </Button>
        ) : null}
      </header>

      {/* Operation / Option A Locate Feedback Banner */}
      {feedbackBanner ? (
        <div
          role="status"
          aria-live="polite"
          className={
            feedbackBanner.tone === "success"
              ? "flex flex-wrap items-center justify-between gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] px-4 py-3 text-xs font-medium text-[var(--color-status-success-fg)]"
              : "flex flex-wrap items-center justify-between gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-info-border)] bg-[var(--color-status-info-bg)] px-4 py-3 text-xs font-medium text-[var(--color-status-info-fg)]"
          }
        >
          <div className="flex min-w-0 flex-1 items-start gap-2">
            {feedbackBanner.tone === "success" ? (
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            ) : (
              <Info className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            )}
            <span>{feedbackBanner.messageAr}</span>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label="إغلاق الإشعار"
            onClick={() => setFeedbackBanner(null)}
            className="h-7 shrink-0 px-2 text-current"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
        </div>
      ) : null}

      {/* Section 1: Trusted Delivery Partner Stores — visually distinct & independently isolated */}
      <TrustedStoresSection
        stores={stores}
        isLoading={storesQuery.isPending}
        isFetching={storesQuery.isFetching}
        isError={storesQuery.isError}
        error={storesQuery.error}
        onRetry={handleRetryStores}
        canWrite={canWrite}
        isZeroBranchSupervisor={isZeroBranchSupervisor}
        selectedIntegrationId={filters.integration_id}
        selectedExternalStoreId={filters.external_store_id}
        onFilterByStore={handleFilterByStore}
        onClearStoreFilter={handleClearStoreFilter}
        onCreateMappingForStore={
          canWrite ? (store) => openCreateDialog(store) : undefined
        }
      />

      {/* Section 2: Unified Card — URL-Synced Filters, Quiet Utility Bar, Server-Ordered Table & Pagination (no overflow-hidden so DropdownMenu never clips) */}
      <section aria-label="قائمة وتصفية روابط الشركاء">
        <Card>
          <PartnerMappingsFilterBar
            embedded
            filters={filters}
            onFiltersChange={handleFiltersChange}
            onResetFilters={handleResetFilters}
            stores={stores}
            storesLoading={storesQuery.isPending}
            menuItems={menuItems}
            menuItemsLoading={menuItemsQuery.isPending}
            menuItemsTotal={menuItemsTotal}
          />

          {/* Integrated utility bar: fresh result count & subtle refresh trigger */}
          <div className="flex items-center justify-between gap-3 border-t border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)]/45 px-4 py-2.5 sm:px-5">
            <div className="min-h-[1.25rem]">
              {hasFreshResults ? (
                <span className="text-sm font-medium tabular-nums text-[var(--color-text-secondary)]">
                  {count_ar(mappingsQuery.data.total, LINK_FORMS)}
                </span>
              ) : null}
            </div>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              isLoading={isRefreshingAny}
              onClick={handleRefreshAll}
              className="text-[var(--color-text-secondary)]"
            >
              {!isRefreshingAny ? (
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              ) : null}
              {isRefreshingAny ? "جارٍ التحديث..." : "تحديث"}
            </Button>
          </div>

          {/* Placeholder data banner while updated filter/page request is in flight */}
          {!mappingsQuery.isPending &&
          !mappingsQuery.isError &&
          mappingsQuery.isPlaceholderData ? (
            <div
              role="status"
              aria-live="polite"
              className="flex items-center gap-2 border-t border-[var(--color-status-info-border)] bg-[var(--color-status-info-bg)] px-4 py-2.5 text-xs font-medium text-[var(--color-status-info-fg)] sm:px-5"
            >
              <RefreshCw
                className="h-3.5 w-3.5 shrink-0 animate-spin"
                aria-hidden="true"
              />
              <span>
                جارٍ تحديث جدول روابط الشركاء وفق معايير التصفية الحالية... البيانات المعروضة
                مؤقتة من الطلب السابق.
              </span>
            </div>
          ) : null}

          <div className="border-t border-[var(--color-border-subtle)]">
            <PartnerMappingsTable
              embedded
              items={mappings}
              isLoading={mappingsQuery.isPending}
              isFetching={mappingsQuery.isFetching}
              isError={mappingsQuery.isError}
              error={mappingsQuery.error}
              onRetry={() => void mappingsQuery.refetch()}
              hasActiveFilters={activeFilters}
              onResetFilters={handleResetFilters}
              isZeroBranchSupervisor={isZeroBranchSupervisor}
              page={mappingsQuery.data?.page ?? filters.page}
              total={mappingsQuery.data?.total ?? 0}
              totalPages={mappingsQuery.data?.total_pages ?? 1}
              onGoToFirstPage={handleGoToFirstPage}
              storeByScopeKey={storeByScopeKey}
              canWrite={canWrite}
              onEditMapping={canWrite ? openEditDialog : undefined}
              onToggleMapping={canWrite ? openToggleDialog : undefined}
            />
          </div>

          {!mappingsQuery.isPending &&
          !mappingsQuery.isError &&
          mappingsQuery.data &&
          mappingsQuery.data.total > 0 ? (
            <CardFooter className="py-3 sm:px-5">
              <PartnerMappingsPagination
                page={mappingsQuery.data.page}
                pageSize={mappingsQuery.data.page_size}
                total={mappingsQuery.data.total}
                totalPages={mappingsQuery.data.total_pages}
                itemsCount={mappingsQuery.data.items.length}
                isFetching={mappingsQuery.isFetching}
                onPageChange={handlePageChange}
              />
            </CardFooter>
          ) : null}
        </Card>
      </section>

      {/* Section 3: Write Dialogs — mounted strictly for `RESTAURANT_ADMIN` */}
      {canWrite ? (
        <>
          <PartnerMappingFormDialog
            open={formDialogState.open}
            mode={formDialogState.mode}
            mapping={formDialogState.mapping}
            preselectedStore={formDialogState.preselectedStore}
            stores={stores}
            storesLoading={dialogStoresLoading}
            storesError={storesQuery.isError}
            onRetryStores={handleRetryStores}
            onOpenChange={(nextOpen) =>
              setFormDialogState((prev) =>
                nextOpen ? { ...prev, open: true } : CLOSED_FORM_DIALOG_STATE,
              )
            }
            onSuccess={handleFormSuccess}
            onLocateExistingMapping={handleLocateExistingMapping}
          />

          <PartnerMappingToggleDialog
            open={toggleTarget !== null}
            mapping={toggleTarget}
            stores={stores}
            storesLoading={dialogStoresLoading}
            storesError={storesQuery.isError}
            onRetryStores={handleRetryStores}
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
