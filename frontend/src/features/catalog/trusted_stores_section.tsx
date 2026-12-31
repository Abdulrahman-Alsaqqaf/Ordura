import {
  AlertCircle,
  Ban,
  Building2,
  CheckCircle2,
  ChevronDown,
  Filter,
  Info,
  Plus,
  RefreshCw,
  ShieldAlert,
  Store,
  X,
} from "lucide-react";
import { useId, useState } from "react";
import { is_api_error } from "@/api/api_error";
import type { TrustedStoreDTO } from "@/api/api_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { EmptyState } from "@/components/feedback/empty_state";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/cn";

/**
 * Authoritative Backend eligibility rule (`partner_mapping_service.py` / API Contract v2.3.0):
 * Creating a mapping or reactivating / remapping an existing mapping requires strictly:
 *   `store.is_active && store.branch_is_active`.
 *
 * `store.integration_is_active === false` is strictly informational and NEVER blocks
 * creating or updating mappings while the store and parent branch are active.
 */
export function is_trusted_store_eligible_for_mapping(store: TrustedStoreDTO): boolean {
  return store.is_active && store.branch_is_active;
}

/**
 * Deterministic scope lookup key matching `(integration_id, external_store_id)` across
 * `TrustedStoreDTO` and `PartnerMappingDTO` (UUID normalized lowercase; opaque store ID preserved).
 */
export function get_trusted_store_scope_key(
  integrationId: string,
  externalStoreId: string,
): string {
  return `${integrationId.trim().toLowerCase()}::${externalStoreId}`;
}

function get_ineligibility_reason_ar(store: TrustedStoreDTO): string {
  if (!store.is_active && !store.branch_is_active) {
    return "المتجر والفرع غير نشطَين؛ يقتصر الإجراء على الاستعراض وإيقاف الروابط القائمة فقط.";
  }
  if (!store.is_active) {
    return "المتجر غير نشط؛ يقتصر الإجراء على الاستعراض وإيقاف الروابط القائمة فقط.";
  }
  return "الفرع غير نشط؛ يقتصر الإجراء على الاستعراض وإيقاف الروابط القائمة فقط.";
}

function is_store_filter_selected(
  store: TrustedStoreDTO,
  selectedIntegrationId: string | null | undefined,
  selectedExternalStoreId: string | null | undefined,
): boolean {
  if (!selectedExternalStoreId) {
    return false;
  }
  if (store.external_store_id !== selectedExternalStoreId) {
    return false;
  }
  if (!selectedIntegrationId) {
    return true;
  }
  return store.integration_id.toLowerCase() === selectedIntegrationId.trim().toLowerCase();
}

export function TrustedStoresSectionSkeleton() {
  return (
    <div
      role="status"
      aria-label="جارٍ تحميل متاجر المطعم في التطبيقات"
      className="divide-y divide-[var(--color-border-subtle)]"
    >
      {Array.from({ length: 3 }).map((_, index) => (
        <div
          key={index}
          className="flex flex-col gap-3 p-4 lg:flex-row lg:items-center lg:justify-between"
        >
          <div className="space-y-1.5">
            <Skeleton className="h-4 w-44" />
            <Skeleton className="h-3.5 w-32" />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Skeleton className="h-6 w-24 rounded-full" />
            <Skeleton className="h-6 w-20 rounded-full" />
            <Skeleton className="h-8 w-24" />
          </div>
        </div>
      ))}
    </div>
  );
}

export interface TrustedStoresSectionProps {
  /** Authoritative Backend-ordered list of `TrustedStoreDTO` supplied by the parent page. */
  readonly stores: readonly TrustedStoreDTO[];
  /** Independent loading state for the stores query. */
  readonly isLoading: boolean;
  /** True while background refetching stores after initial data is present. */
  readonly isFetching?: boolean;
  /** Independent error flag; error UI remains self-contained and never hides the mappings table. */
  readonly isError: boolean;
  /** Error object from the stores query for safe Arabic error presentation. */
  readonly error?: unknown;
  /** Triggered when the operator clicks Retry in the error panel. */
  readonly onRetry?: () => void;
  /**
   * True strictly for `RESTAURANT_ADMIN` (`can_write_catalog(role)`).
   * Defaults to `false` (fail-closed read-only for `BRANCH_SUPERVISOR`).
   */
  readonly canWrite?: boolean;
  /** True when the signed-in `BRANCH_SUPERVISOR` has zero assigned branches. */
  readonly isZeroBranchSupervisor?: boolean;
  /** Currently active `integration_id` filter from URL state. */
  readonly selectedIntegrationId?: string | null;
  /** Currently active `external_store_id` filter from URL state. */
  readonly selectedExternalStoreId?: string | null;
  /** Filters the parent mappings table to this trusted store (`integration_id` + `external_store_id`). */
  readonly onFilterByStore?: (store: TrustedStoreDTO) => void;
  /** Clears the active store filter from the parent mappings table. */
  readonly onClearStoreFilter?: () => void;
  /**
   * Opens the Create Partner Mapping dialog pre-selected for this store.
   * Rendered strictly when `canWrite && is_trusted_store_eligible_for_mapping(store)`.
   */
  readonly onCreateMappingForStore?: (store: TrustedStoreDTO) => void;
}

/**
 * Collapsible section displaying trusted delivery partner stores (`TrustedStoreDTO[]`)
 * in authoritative Backend order without client-side sorting or internal API calls (`F5.3.3-R1`).
 *
 * Defaults to collapsed (`isExpanded = false`) so filters and the Partner Mappings table take
 * visual priority on page load. Preserves full WAI-ARIA disclosure keyboard interaction
 * (`Enter` / `Space`, `aria-expanded`, `aria-controls`) and exact store eligibility semantics.
 */
export function TrustedStoresSection({
  stores,
  isLoading,
  isFetching = false,
  isError,
  error,
  onRetry,
  canWrite = false,
  isZeroBranchSupervisor = false,
  selectedIntegrationId = null,
  selectedExternalStoreId = null,
  onFilterByStore,
  onClearStoreFilter,
  onCreateMappingForStore,
}: TrustedStoresSectionProps) {
  const headingId = useId();
  const panelId = useId();
  const [isExpanded, setIsExpanded] = useState(false);

  const errorStatus = is_api_error(error) ? error.status : null;
  const eligibleCount = stores.reduce(
    (count, store) => count + (is_trusted_store_eligible_for_mapping(store) ? 1 : 0),
    0,
  );
  const hasSelectedStore = Boolean(
    selectedExternalStoreId &&
      stores.some((store) =>
        is_store_filter_selected(store, selectedIntegrationId, selectedExternalStoreId),
      ),
  );

  return (
    <section
      aria-labelledby={headingId}
      className="overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--color-border-subtle)] bg-[var(--comp-card-bg)] shadow-[var(--elevation-surface)]"
    >
      {/* Collapsible Header Bar (default: collapsed) */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
        <h2 id={headingId} className="m-0 min-w-0 flex-1">
          <button
            type="button"
            aria-expanded={isExpanded}
            aria-controls={panelId}
            onClick={() => setIsExpanded((prev) => !prev)}
            className="flex w-full min-w-0 items-center justify-between gap-3 rounded-[var(--primitive-radius-md)] py-0.5 text-start transition-colors duration-[var(--primitive-duration-fast)] hover:bg-[var(--color-bg-subtle)]/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--comp-card-bg)] cursor-pointer"
          >
            <span className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1">
              <Store
                className="h-4 w-4 shrink-0 text-[var(--color-text-brand)]"
                aria-hidden="true"
              />
              <span className="text-sm font-semibold text-[var(--color-text-primary)]">
                متاجر المطعم في التطبيقات
              </span>

              {!isLoading && !isError ? (
                <span className="text-xs font-normal tabular-nums text-[var(--color-text-secondary)]">
                  {stores.length} متجر، {eligibleCount} مؤهل للربط
                </span>
              ) : isLoading ? (
                <span className="inline-flex items-center gap-1 text-xs font-normal text-[var(--color-text-muted)]">
                  <RefreshCw className="h-3 w-3 animate-spin" aria-hidden="true" />
                  <span>جارٍ التحميل...</span>
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 text-xs font-medium text-[var(--color-status-danger-fg)]">
                  <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>تعذّر التحميل</span>
                </span>
              )}

              {!isExpanded && !isLoading && !isError && hasSelectedStore ? (
                <Badge variant="brand" className="whitespace-nowrap">
                  متجر محدد
                </Badge>
              ) : null}

              {!isLoading && !isError && isFetching ? (
                <span
                  role="status"
                  aria-live="polite"
                  className="inline-flex items-center gap-1 text-xs font-normal text-[var(--color-text-muted)]"
                >
                  <RefreshCw className="h-3 w-3 animate-spin" aria-hidden="true" />
                  <span>جارٍ التحديث...</span>
                </span>
              ) : null}
            </span>

            <span className="inline-flex shrink-0 items-center gap-1.5 text-xs font-medium text-[var(--color-text-secondary)]">
              <span>{isExpanded ? "إخفاء" : "عرض"}</span>
              <ChevronDown
                className={cn(
                  "h-4 w-4 text-[var(--color-text-muted)] motion-safe:transition-transform motion-safe:duration-[var(--primitive-duration-fast)]",
                  isExpanded && "rotate-180",
                )}
                aria-hidden="true"
              />
            </span>
          </button>
        </h2>

        {!isLoading && !isError && hasSelectedStore && onClearStoreFilter ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onClearStoreFilter}
            className="shrink-0"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
            إلغاء تصفية المتجر
          </Button>
        ) : null}

        {!isExpanded && isError && onRetry ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={isFetching}
            onClick={() => {
              if (!isFetching) {
                onRetry();
              }
            }}
            className="shrink-0"
          >
            <RefreshCw
              className={isFetching ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"}
              aria-hidden="true"
            />
            {isFetching ? "جارٍ إعادة المحاولة..." : "إعادة المحاولة"}
          </Button>
        ) : null}
      </div>

      {/* Collapsible Content Panel */}
      {isExpanded ? (
        <div id={panelId} className="border-t border-[var(--color-border-subtle)]">
          <p className="m-0 border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)]/35 px-4 py-2.5 text-xs text-[var(--color-text-muted)]">
            أهلية إنشاء أو تعديل الروابط تعتمد على نشاط{" "}
            <strong className="font-semibold text-[var(--color-text-secondary)]">
              المتجر والفرع
            </strong>{" "}
            معاً؛ حالة التكامل معلوماتية فقط.
          </p>

          {/* Independent Section States: Loading / Error / Empty / Success */}
          {isLoading ? (
            <TrustedStoresSectionSkeleton />
          ) : isError ? (
            <div
              role="alert"
              className="flex flex-col items-start justify-between gap-4 bg-[var(--color-status-danger-bg)]/45 p-4 sm:flex-row sm:items-center"
            >
              <div className="flex items-start gap-3">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]">
                  {errorStatus === 403 ? (
                    <ShieldAlert className="h-5 w-5" aria-hidden="true" />
                  ) : (
                    <AlertCircle className="h-5 w-5" aria-hidden="true" />
                  )}
                </div>
                <div className="space-y-0.5">
                  <h3 className="m-0 text-sm font-semibold text-[var(--color-text-primary)]">
                    {errorStatus === 403
                      ? "غير مصرّح بالوصول إلى قائمة متاجر المطعم في التطبيقات"
                      : "تعذّر تحميل متاجر المطعم في التطبيقات"}
                  </h3>
                  <p className="m-0 text-xs leading-relaxed text-[var(--color-text-secondary)]">
                    {is_api_error(error)
                      ? error.userMessageAr
                      : "حدث خطأ غير متوقع أثناء جلب متاجر المطعم في التطبيقات. يرجى إعادة المحاولة."}
                  </p>
                  <p className="m-0 text-xs text-[var(--color-text-muted)]">
                    يمكنك مواصلة استعراض جدول روابط الشركاء أدناه بشكل مستقل.
                  </p>
                </div>
              </div>

              {onRetry ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={isFetching}
                  onClick={() => {
                    if (!isFetching) {
                      onRetry();
                    }
                  }}
                  className="shrink-0"
                >
                  <RefreshCw
                    className={isFetching ? "h-4 w-4 animate-spin" : "h-4 w-4"}
                    aria-hidden="true"
                  />
                  {isFetching ? "جارٍ إعادة المحاولة..." : "إعادة المحاولة"}
                </Button>
              ) : null}
            </div>
          ) : stores.length === 0 ? (
            <div className="p-4">
              <EmptyState
                icon={<Store className="h-6 w-6" aria-hidden="true" />}
                title={
                  isZeroBranchSupervisor
                    ? "لا توجد متاجر ضمن نطاق صلاحياتك"
                    : "لا توجد متاجر مسجّلة حالياً"
                }
                description={
                  isZeroBranchSupervisor
                    ? "لا توجد فروع مسندة لحسابك حالياً، لذا لا تظهر أي متاجر مرتبطة بشركات التوصيل."
                    : "لم تُسجَّل متاجر لشركات التوصيل مرتبطة بفروع هذا المطعم حتى الآن."
                }
              />
            </div>
          ) : (
            <div
              className={cn(
                "divide-y divide-[var(--color-border-subtle)]",
                isFetching && "opacity-80 transition-opacity",
              )}
            >
              {stores.map((store) => {
                const isEligible = is_trusted_store_eligible_for_mapping(store);
                const isSelected = is_store_filter_selected(
                  store,
                  selectedIntegrationId,
                  selectedExternalStoreId,
                );
                const showInformationalIntegrationNotice =
                  isEligible && !store.integration_is_active;
                const showFilterAction = Boolean(onFilterByStore);
                const showCreateAction = Boolean(
                  canWrite && isEligible && onCreateMappingForStore,
                );

                return (
                  <div
                    key={store.id}
                    className={cn(
                      "px-4 py-3.5 transition-colors duration-[var(--primitive-duration-fast)]",
                      isSelected
                        ? "border-s-2 border-s-[var(--color-border-brand)] bg-[var(--color-bg-brand-subtle)]/40"
                        : "hover:bg-[var(--color-bg-canvas)]/55",
                    )}
                  >
                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,0.8fr)_minmax(0,1.25fr)_15.5rem] xl:items-center">
                      {/* Partner & External Store */}
                      <div className="flex min-w-0 items-start gap-2.5">
                        <PartnerMonogram
                          code={store.source_code}
                          name={store.source_name}
                          size="sm"
                          className="mt-0.5"
                        />
                        <div className="min-w-0 space-y-0.5">
                          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                            <span className="text-sm font-semibold text-[var(--color-text-primary)]">
                              {store.source_name}
                            </span>
                            <span className="ltr-isolate font-mono text-xs text-[var(--color-text-muted)]">
                              ({store.source_code})
                            </span>
                          </div>
                          <div className="text-start">
                            <code className="ltr-isolate inline-block max-w-full break-all font-mono text-xs font-medium text-[var(--color-text-secondary)]">
                              {store.external_store_id}
                            </code>
                          </div>
                        </div>
                      </div>

                      {/* Linked Restaurant Branch */}
                      <div className="flex min-w-0 items-start gap-1.5 text-xs">
                        <Building2
                          className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--color-text-muted)]"
                          aria-hidden="true"
                        />
                        <div className="min-w-0 space-y-0.5">
                          <span className="block font-medium text-[var(--color-text-primary)]">
                            {store.branch_name}
                          </span>
                          <div className="text-start">
                            <span className="ltr-isolate inline-block font-mono text-xs text-[var(--color-text-muted)]">
                              {store.branch_code}
                            </span>
                          </div>
                        </div>
                      </div>

                      {/* Independent Status Indicators (eligibility + store + branch + integration) */}
                      <div
                        aria-label="حالات المتجر والفرع والتكامل"
                        className="flex flex-wrap items-center gap-1.5"
                      >
                        {isEligible ? (
                          <Badge variant="brand" className="whitespace-nowrap">
                            <CheckCircle2 className="h-3 w-3 shrink-0" aria-hidden="true" />
                            مؤهل للربط
                          </Badge>
                        ) : (
                          <Badge variant="warning" className="whitespace-nowrap">
                            <Ban className="h-3 w-3 shrink-0" aria-hidden="true" />
                            غير مؤهل للإنشاء
                          </Badge>
                        )}
                        <Badge
                          variant={store.is_active ? "success" : "neutral"}
                          dot
                          className="whitespace-nowrap"
                        >
                          المتجر: {store.is_active ? "نشط" : "غير نشط"}
                        </Badge>
                        <Badge
                          variant={store.branch_is_active ? "success" : "warning"}
                          dot
                          className="whitespace-nowrap"
                        >
                          الفرع: {store.branch_is_active ? "نشط" : "غير نشط"}
                        </Badge>
                        <Badge
                          variant={store.integration_is_active ? "success" : "info"}
                          dot
                          className="whitespace-nowrap"
                        >
                          التكامل: {store.integration_is_active ? "نشط" : "غير نشط (معلوماتي)"}
                        </Badge>
                      </div>

                      {/* Store Actions (`P3-B2`: single-line buttons on xl+/1440px, roomy wrap on tablet/1024px) */}
                      {showFilterAction || showCreateAction ? (
                        <div className="flex flex-wrap items-center gap-2 md:col-span-2 md:justify-end xl:col-span-1 xl:flex-nowrap">
                          {showFilterAction ? (
                            <Button
                              variant={isSelected ? "secondary" : "outline"}
                              size="sm"
                              aria-pressed={isSelected}
                              aria-label={
                                isSelected && onClearStoreFilter
                                  ? `إلغاء تصفية المتجر ${store.external_store_id}، ${store.source_name}`
                                  : isSelected
                                    ? `متجر محدد ${store.external_store_id}، ${store.source_name}`
                                    : `تصفية الروابط للمتجر ${store.external_store_id}، ${store.source_name}`
                              }
                              onClick={() => {
                                if (isSelected && onClearStoreFilter) {
                                  onClearStoreFilter();
                                } else {
                                  onFilterByStore?.(store);
                                }
                              }}
                              className="min-h-[36px] whitespace-nowrap"
                            >
                              <Filter className="h-3.5 w-3.5" aria-hidden="true" />
                              {isSelected && onClearStoreFilter
                                ? "إلغاء التصفية"
                                : isSelected
                                  ? "متجر محدد"
                                  : "تصفية الروابط"}
                            </Button>
                          ) : null}

                          {showCreateAction ? (
                            <Button
                              variant="primary"
                              size="sm"
                              aria-label={`إضافة ربط للمتجر ${store.external_store_id}، ${store.source_name}`}
                              onClick={() => onCreateMappingForStore?.(store)}
                              className="min-h-[36px] whitespace-nowrap"
                            >
                              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                              إضافة ربط
                            </Button>
                          ) : null}
                        </div>
                      ) : null}
                    </div>

                    {/* Single-line contextual operational note ONLY when relevant */}
                    {showInformationalIntegrationNotice ? (
                      <p
                        role="note"
                        className="m-0 mt-2 flex items-center gap-1.5 text-xs text-[var(--color-status-info-fg)]"
                      >
                        <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span>
                          التكامل غير نشط حالياً (معلومة فقط). إنشاء وتعديل الروابط متاح ما دام
                          المتجر والفرع نشطَين.
                        </span>
                      </p>
                    ) : !isEligible ? (
                      <p
                        role="note"
                        className="m-0 mt-2 flex items-center gap-1.5 text-xs text-[var(--color-status-warning-fg)]"
                      >
                        <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span>{get_ineligibility_reason_ar(store)}</span>
                      </p>
                    ) : null}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : null}
    </section>
  );
}
