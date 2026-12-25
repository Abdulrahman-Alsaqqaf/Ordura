import {
  AlertCircle,
  ChevronLeft,
  ChevronRight,
  Hash,
  Link2,
  MoreVertical,
  Pencil,
  Power,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Type,
} from "lucide-react";
import { Link } from "react-router-dom";
import { is_api_error } from "@/api/api_error";
import type { PartnerMappingDTO, TrustedStoreDTO } from "@/api/api_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { EmptyState } from "@/components/feedback/empty_state";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown_menu";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  MAX_PARTNER_MAPPING_PAGE_SIZE,
  PARTNER_MAPPING_PAGE_SIZE_OPTIONS,
} from "@/features/catalog/partner_mapping_filters";
import {
  get_trusted_store_scope_key,
  is_trusted_store_eligible_for_mapping,
} from "@/features/catalog/trusted_stores_section";
import { cn } from "@/lib/cn";

function format_nullable_key(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") {
    return "—";
  }
  return value;
}

export function PartnerMappingsTableSkeleton({ embedded = false }: { readonly embedded?: boolean } = {}) {
  return (
    <div
      className={cn(
        "space-y-3 p-4",
        !embedded &&
          "rounded-[var(--comp-card-radius)] border border-[var(--color-border-subtle)] bg-[var(--comp-card-bg)]",
      )}
      aria-label="جارٍ تحميل روابط أصناف الشركاء"
      role="status"
    >
      {Array.from({ length: 5 }).map((_, index) => (
        <div
          key={index}
          className="flex flex-col gap-2 border-b border-[var(--color-border-subtle)] pb-3 last:border-b-0 last:pb-0 sm:flex-row sm:items-center sm:justify-between"
        >
          <div className="space-y-1.5">
            <Skeleton className="h-4 w-48" />
            <Skeleton className="h-3.5 w-32" />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Skeleton className="h-6 w-24 rounded-full" />
            <Skeleton className="h-6 w-16 rounded-full" />
            <Skeleton className="h-8 w-8 rounded-[var(--comp-button-radius)]" />
          </div>
        </div>
      ))}
    </div>
  );
}

export interface PartnerMappingsTableProps {
  /** Authoritative Backend-ordered slice of `PartnerMappingDTO` items (zero client-side sorting). */
  readonly items: readonly PartnerMappingDTO[];
  /** Independent initial loading state (`mappingsQuery.isPending`). */
  readonly isLoading?: boolean;
  /** True while background refetching or retrying (`mappingsQuery.isFetching`). */
  readonly isFetching?: boolean;
  /** Independent error flag (`mappingsQuery.isError`). */
  readonly isError?: boolean;
  /** Error object for safe Arabic error presentation. */
  readonly error?: unknown;
  /** Triggered when the operator clicks Retry in the error panel. */
  readonly onRetry?: () => void;
  /** True when at least one non-default filter is active. */
  readonly hasActiveFilters?: boolean;
  /** Clears active filters (also used for 403/422 recovery). */
  readonly onResetFilters?: () => void;
  /** True when the signed-in `BRANCH_SUPERVISOR` has zero assigned branches. */
  readonly isZeroBranchSupervisor?: boolean;
  /** Server-reported current page (used to detect out-of-range page when `items.length === 0 && total > 0`). */
  readonly page?: number;
  /** Server-reported total matching records across all pages. */
  readonly total?: number;
  /** Server-reported total pages. */
  readonly totalPages?: number;
  /** Resets pagination back to page 1 when viewing an out-of-range page. */
  readonly onGoToFirstPage?: () => void;
  /** Optional read-only lookup map of `TrustedStoreDTO` indexed by `get_trusted_store_scope_key`. */
  readonly storeByScopeKey?: ReadonlyMap<string, TrustedStoreDTO>;
  /**
   * Controls visibility of row-level write action buttons (`RESTAURANT_ADMIN` only).
   * Defaults to `false` (fail-closed read-only).
   */
  readonly canWrite?: boolean;
  /** Invoked when the operator triggers Edit on a mapping row (opens U3 in `edit` mode). */
  readonly onEditMapping?: (mapping: PartnerMappingDTO) => void;
  /** Invoked when the operator triggers Deactivate/Reactivate on a mapping row (opens U4). */
  readonly onToggleMapping?: (mapping: PartnerMappingDTO) => void;
  readonly embedded?: boolean;
}

/**
 * Simplified 7-column operational table (`F5.3.3`):
 * شركة التوصيل · المتجر الخارجي · فرع المطعم · الصنف الموحد · طريقة المطابقة · حالة الربط · الإجراءات.
 *
 * Preserves authoritative Backend order verbatim:
 * `(is_active DESC, source_code ASC, external_store_id ASC, match_method ASC, id ASC)`.
 * Desktop table container stays `overflow-visible` so `<DropdownMenu />` never clips;
 * the last 2 rows open upward when `items.length > 2`. DELETE does not exist in Contract v2.3.0.
 */
export function PartnerMappingsTable({
  items,
  isLoading = false,
  isFetching = false,
  isError = false,
  error,
  onRetry,
  hasActiveFilters = false,
  onResetFilters,
  isZeroBranchSupervisor = false,
  page = 1,
  total = 0,
  totalPages = 1,
  onGoToFirstPage,
  storeByScopeKey,
  canWrite = false,
  onEditMapping,
  onToggleMapping,
  embedded = false,
}: PartnerMappingsTableProps) {
  const showActionsColumn = Boolean(canWrite && (onEditMapping || onToggleMapping));
  const errorStatus = is_api_error(error) ? error.status : null;
  const effectiveTotalPages = Math.max(1, totalPages);
  const isOutOfRangePage =
    !isLoading && !isError && items.length === 0 && total > 0 && page > totalPages;

  if (isLoading) {
    return <PartnerMappingsTableSkeleton embedded={embedded} />;
  }

  if (isError) {
    return (
      <div
        role="alert"
        className={cn(
          "flex flex-col items-center gap-3 px-6 py-10 text-center",
          !embedded &&
            "rounded-[var(--comp-card-radius)] border border-[var(--color-border-subtle)] bg-[var(--comp-card-bg)]",
        )}
      >
        <div className="flex h-12 w-12 items-center justify-center rounded-full bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]">
          {errorStatus === 403 ? (
            <ShieldAlert className="h-6 w-6" aria-hidden="true" />
          ) : (
            <AlertCircle className="h-6 w-6" aria-hidden="true" />
          )}
        </div>
        <div className="space-y-1">
          <h2 className="m-0 text-base font-semibold text-[var(--color-text-primary)]">
            {errorStatus === 403
              ? "غير مصرّح بالوصول إلى روابط الشركاء وفق الفلتر المحدد"
              : errorStatus === 422
                ? "معاملات تصفية الروابط غير صالحة"
                : "تعذّر تحميل روابط الشركاء"}
          </h2>
          <p className="m-0 max-w-md text-sm leading-relaxed text-[var(--color-text-secondary)]">
            {is_api_error(error)
              ? error.userMessageAr
              : "حدث خطأ غير متوقع أثناء جلب روابط الشركاء. يرجى إعادة المحاولة."}
          </p>
        </div>
        <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
          {(errorStatus === 403 || errorStatus === 422 || hasActiveFilters) &&
          onResetFilters ? (
            <Button variant="primary" size="sm" onClick={onResetFilters}>
              <RotateCcw className="h-4 w-4" aria-hidden="true" />
              إعادة تعيين الفلاتر
            </Button>
          ) : null}
          {onRetry ? (
            <Button
              variant="outline"
              size="sm"
              disabled={isFetching}
              onClick={() => {
                if (!isFetching) {
                  onRetry();
                }
              }}
            >
              <RefreshCw
                className={isFetching ? "h-4 w-4 animate-spin" : "h-4 w-4"}
                aria-hidden="true"
              />
              {isFetching ? "جارٍ إعادة المحاولة..." : "إعادة المحاولة"}
            </Button>
          ) : null}
        </div>
      </div>
    );
  }

  if (isOutOfRangePage) {
    return (
      <div className={cn(embedded && "p-4 sm:p-6")}>
        <EmptyState
          icon={<AlertCircle className="h-6 w-6" aria-hidden="true" />}
          title="الصفحة المطلوبة خارج نطاق النتائج"
          description={`طلبت عرض الصفحة ${page}، بينما يبلغ إجمالي الصفحات المتاحة ${effectiveTotalPages} لإجمالي ${total} ربط.`}
          action={
            onGoToFirstPage ? (
              <Button variant="primary" size="sm" onClick={onGoToFirstPage}>
                <RotateCcw className="h-4 w-4" aria-hidden="true" />
                العودة إلى الصفحة الأولى
              </Button>
            ) : undefined
          }
        />
      </div>
    );
  }

  if (items.length === 0) {
    return (
      <div className={cn(embedded && "p-4 sm:p-6")}>
        <EmptyState
          icon={<Link2 className="h-6 w-6" aria-hidden="true" />}
          title={
            hasActiveFilters
              ? "لا توجد روابط مطابقة لمعايير التصفية الحالية"
              : isZeroBranchSupervisor
                ? "لا توجد روابط ضمن نطاق صلاحياتك"
                : "لا توجد روابط مسجّلة حتى الآن"
          }
          description={
            hasActiveFilters
              ? "جرّب تعديل معايير التصفية أو إعادة ضبط الفلاتر لعرض جميع الروابط المتاحة."
              : isZeroBranchSupervisor
                ? "لا توجد فروع مسندة لحسابك حالياً، لذا لا تظهر أي روابط شركاء."
                : "لم تُسجَّل أي روابط بين أصناف شركات التوصيل وأصناف الكتالوج الموحد بعد."
          }
          action={
            hasActiveFilters && onResetFilters ? (
              <Button variant="outline" size="sm" onClick={onResetFilters}>
                <RotateCcw className="h-4 w-4" aria-hidden="true" />
                إعادة ضبط الفلاتر
              </Button>
            ) : undefined
          }
        />
      </div>
    );
  }

  return (
    <div
      className={cn(
        "transition-opacity duration-[var(--primitive-duration-fast)]",
        isFetching && "opacity-75",
      )}
    >
      {/* Desktop Table View (>= 1280px) — intentionally overflow-visible so DropdownMenu never clips */}
      <div
        className={cn(
          "hidden xl:block",
          !embedded &&
            "rounded-[var(--comp-card-radius)] border border-[var(--color-border-subtle)] bg-[var(--comp-card-bg)]",
        )}
      >
        <table className="w-full border-collapse text-start text-sm">
          <thead>
            <tr className="border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)]/55 text-xs font-semibold text-[var(--color-text-secondary)]">
              <th
                scope="col"
                className={cn(
                  "px-3.5 py-3 text-start whitespace-nowrap",
                  !embedded && "first:rounded-ts-[var(--comp-card-radius)]",
                )}
              >
                شركة التوصيل
              </th>
              <th scope="col" className="px-3.5 py-3 text-start whitespace-nowrap">
                المتجر الخارجي
              </th>
              <th scope="col" className="px-3.5 py-3 text-start whitespace-nowrap">
                فرع المطعم
              </th>
              <th scope="col" className="px-3.5 py-3 text-start">
                الصنف الموحد
              </th>
              <th scope="col" className="px-3.5 py-3 text-start whitespace-nowrap">
                طريقة المطابقة
              </th>
              <th scope="col" className="px-3.5 py-3 text-start whitespace-nowrap">
                حالة الربط
              </th>
              {showActionsColumn ? (
                <th
                  scope="col"
                  className="px-3.5 py-3 text-end whitespace-nowrap last:rounded-te-[var(--comp-card-radius)]"
                >
                  الإجراءات
                </th>
              ) : null}
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--color-border-subtle)]">
            {items.map((mapping, index) => {
              const isExternalId = mapping.match_method === "EXTERNAL_ID";
              const mappingKeyLabel = isExternalId
                ? format_nullable_key(mapping.external_item_id)
                : format_nullable_key(mapping.normalized_name_key);
              const storeMeta = storeByScopeKey?.get(
                get_trusted_store_scope_key(
                  mapping.integration_id,
                  mapping.external_store_id,
                ),
              );
              const storeIneligible =
                storeMeta !== undefined && !is_trusted_store_eligible_for_mapping(storeMeta);
              const catalogDetailHref = `/catalog/items/${encodeURIComponent(mapping.menu_item_id)}`;
              const openMenuUpward = items.length > 2 && index >= items.length - 2;

              return (
                <tr
                  key={mapping.id}
                  className="transition-colors duration-[var(--primitive-duration-fast)] hover:bg-[var(--color-bg-canvas)]/70"
                >
                  {/* 1. Delivery Partner */}
                  <td className="px-3.5 py-3 align-middle">
                    <div className="flex min-w-0 items-center gap-2.5">
                      <PartnerMonogram
                        code={mapping.source_code}
                        name={mapping.source_name}
                        size="sm"
                      />
                      <div className="min-w-0">
                        <span className="block font-semibold leading-snug text-[var(--color-text-primary)]">
                          {mapping.source_name}
                        </span>
                        <div className="text-start">
                          <span className="ltr-isolate inline-block font-mono text-xs text-[var(--color-text-muted)]">
                            {mapping.source_code}
                          </span>
                        </div>
                      </div>
                    </div>
                  </td>

                  {/* 2. External Store */}
                  <td className="px-3.5 py-3 align-middle">
                    <div className="text-start">
                      <code className="ltr-isolate inline-block max-w-full break-all font-mono text-xs font-semibold text-[var(--color-text-primary)]">
                        {mapping.external_store_id}
                      </code>
                    </div>
                    {storeIneligible ? (
                      <span className="mt-1 block text-xs font-medium text-[var(--color-status-warning-fg)]">
                        المتجر/الفرع غير نشط
                      </span>
                    ) : storeMeta && !storeMeta.integration_is_active ? (
                      <span className="mt-1 block text-xs text-[var(--color-status-info-fg)]">
                        تكامل غير نشط
                      </span>
                    ) : null}
                  </td>

                  {/* 3. Restaurant Branch */}
                  <td className="px-3.5 py-3 align-middle">
                    <span className="block text-sm font-medium leading-snug text-[var(--color-text-primary)]">
                      {mapping.branch_name}
                    </span>
                    <div className="text-start">
                      <span className="ltr-isolate inline-block font-mono text-xs text-[var(--color-text-muted)]">
                        {mapping.branch_code}
                      </span>
                    </div>
                  </td>

                  {/* 4. Canonical Menu Item */}
                  <td className="px-3.5 py-3 align-middle">
                    <Link
                      to={catalogDetailHref}
                      className="block font-semibold leading-snug text-[var(--color-text-brand)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] rounded-[var(--primitive-radius-sm)]"
                    >
                      {mapping.menu_item_name_ar}
                    </Link>
                    <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs">
                      <span className="ltr-isolate font-mono text-[var(--color-text-muted)]">
                        {mapping.menu_item_sku}
                      </span>
                      {!mapping.menu_item_is_active ? (
                        <span className="font-medium text-[var(--color-status-warning-fg)]">
                          (صنف غير نشط)
                        </span>
                      ) : null}
                    </div>
                  </td>

                  {/* 5. Match Method & Key */}
                  <td className="px-3.5 py-3 align-middle">
                    <div className="space-y-1">
                      {isExternalId ? (
                        <Badge variant="accent" className="whitespace-nowrap">
                          <Hash className="h-3 w-3 shrink-0" aria-hidden="true" />
                          EXTERNAL_ID
                        </Badge>
                      ) : (
                        <Badge variant="info" className="whitespace-nowrap">
                          <Type className="h-3 w-3 shrink-0" aria-hidden="true" />
                          NORMALIZED_NAME
                        </Badge>
                      )}
                      {isExternalId ? (
                        <div className="text-start">
                          <code className="ltr-isolate inline-block max-w-[190px] break-all font-mono text-xs font-semibold text-[var(--color-text-primary)]">
                            {format_nullable_key(mapping.external_item_id)}
                          </code>
                        </div>
                      ) : (
                        <span className="block max-w-[190px] break-words text-xs font-medium text-[var(--color-text-primary)]">
                          {format_nullable_key(mapping.normalized_name_key)}
                        </span>
                      )}
                    </div>
                  </td>

                  {/* 6. Mapping Status */}
                  <td className="px-3.5 py-3 align-middle whitespace-nowrap">
                    <Badge variant={mapping.is_active ? "success" : "neutral"} dot>
                      {mapping.is_active ? "نشط" : "غير نشط"}
                    </Badge>
                  </td>

                  {/* 7. Actions Menu (`⋮`) */}
                  {showActionsColumn ? (
                    <td className="px-3.5 py-3 align-middle text-end whitespace-nowrap">
                      <DropdownMenu>
                        <DropdownMenuTrigger
                          aria-label={`إجراءات الربط ${mappingKeyLabel} — ${mapping.source_name}`}
                          className="inline-flex h-8 w-8 items-center justify-center rounded-[var(--comp-button-radius)] text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)]"
                        >
                          <MoreVertical className="h-4 w-4" aria-hidden="true" />
                        </DropdownMenuTrigger>
                        <DropdownMenuContent
                          align="end"
                          className={cn(
                            "min-w-[12.5rem]",
                            openMenuUpward && "top-auto bottom-full mt-0 mb-2",
                          )}
                        >
                          {onEditMapping ? (
                            <DropdownMenuItem
                              aria-label={`تعديل الصنف الموحّد للربط ${mappingKeyLabel} — ${mapping.source_name}`}
                              onClick={() => onEditMapping(mapping)}
                            >
                              <Pencil
                                className="h-3.5 w-3.5 text-[var(--color-text-secondary)]"
                                aria-hidden="true"
                              />
                              تعديل الصنف
                            </DropdownMenuItem>
                          ) : null}
                          {onEditMapping && onToggleMapping ? <DropdownMenuSeparator /> : null}
                          {onToggleMapping ? (
                            <DropdownMenuItem
                              aria-label={
                                mapping.is_active
                                  ? `إيقاف الربط ${mappingKeyLabel} — ${mapping.source_name}`
                                  : `إعادة تفعيل الربط ${mappingKeyLabel} — ${mapping.source_name}`
                              }
                              onClick={() => onToggleMapping(mapping)}
                            >
                              <Power
                                className={cn(
                                  "h-3.5 w-3.5",
                                  mapping.is_active
                                    ? "text-[var(--color-text-secondary)]"
                                    : "text-[var(--color-text-brand)]",
                                )}
                                aria-hidden="true"
                              />
                              {mapping.is_active ? "إيقاف" : "إعادة تفعيل"}
                            </DropdownMenuItem>
                          ) : null}
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </td>
                  ) : null}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* Tablet & Mobile Clean Card Grid (< 1280px) */}
      <div className={cn("grid grid-cols-1 gap-3 md:grid-cols-2 xl:hidden", embedded && "p-4")}>
        {items.map((mapping) => {
          const isExternalId = mapping.match_method === "EXTERNAL_ID";
          const mappingKeyLabel = isExternalId
            ? format_nullable_key(mapping.external_item_id)
            : format_nullable_key(mapping.normalized_name_key);
          const storeMeta = storeByScopeKey?.get(
            get_trusted_store_scope_key(mapping.integration_id, mapping.external_store_id),
          );
          const storeIneligible =
            storeMeta !== undefined && !is_trusted_store_eligible_for_mapping(storeMeta);
          const catalogDetailHref = `/catalog/items/${encodeURIComponent(mapping.menu_item_id)}`;

          return (
            <div
              key={mapping.id}
              className="flex flex-col gap-3 rounded-[var(--comp-card-radius)] border border-[var(--color-border-subtle)] bg-[var(--comp-card-bg)] p-4"
            >
              {/* Header: Canonical Item + Mapping Status */}
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0 space-y-0.5">
                  <Link
                    to={catalogDetailHref}
                    className="block break-words font-semibold leading-snug text-[var(--color-text-brand)] hover:underline"
                  >
                    {mapping.menu_item_name_ar}
                  </Link>
                  <div className="flex flex-wrap items-center gap-x-2 text-xs text-[var(--color-text-muted)]">
                    <span className="ltr-isolate font-mono font-medium">
                      {mapping.menu_item_sku}
                    </span>
                    {!mapping.menu_item_is_active ? (
                      <span className="font-medium text-[var(--color-status-warning-fg)]">
                        (صنف غير نشط)
                      </span>
                    ) : null}
                  </div>
                </div>
                <Badge
                  variant={mapping.is_active ? "success" : "neutral"}
                  dot
                  className="shrink-0 whitespace-nowrap"
                >
                  {mapping.is_active ? "نشط" : "غير نشط"}
                </Badge>
              </div>

              {/* Match Method & Key */}
              <div className="flex flex-wrap items-center gap-2 border-t border-[var(--color-border-subtle)] pt-2.5">
                {isExternalId ? (
                  <Badge variant="accent" className="whitespace-nowrap">
                    <Hash className="h-3 w-3 shrink-0" aria-hidden="true" />
                    EXTERNAL_ID
                  </Badge>
                ) : (
                  <Badge variant="info" className="whitespace-nowrap">
                    <Type className="h-3 w-3 shrink-0" aria-hidden="true" />
                    NORMALIZED_NAME
                  </Badge>
                )}
                {isExternalId ? (
                  <code className="ltr-isolate break-all font-mono text-xs font-semibold text-[var(--color-text-primary)]">
                    {format_nullable_key(mapping.external_item_id)}
                  </code>
                ) : (
                  <span className="break-words text-xs font-medium text-[var(--color-text-primary)]">
                    {format_nullable_key(mapping.normalized_name_key)}
                  </span>
                )}
              </div>

              {/* Partner, Store, Branch */}
              <div className="grid grid-cols-1 gap-2 border-t border-[var(--color-border-subtle)] pt-2.5 text-xs sm:grid-cols-2">
                <div className="min-w-0 space-y-0.5">
                  <span className="block text-[var(--color-text-muted)]">الشريك والمتجر</span>
                  <div className="flex items-center gap-2">
                    <PartnerMonogram
                      code={mapping.source_code}
                      name={mapping.source_name}
                      size="sm"
                    />
                    <span className="block font-medium text-[var(--color-text-primary)]">
                      {mapping.source_name}{" "}
                      <span className="ltr-isolate font-mono text-[var(--color-text-muted)]">
                        ({mapping.source_code})
                      </span>
                    </span>
                  </div>
                  <div className="text-start">
                    <code className="ltr-isolate inline-block max-w-full break-all font-mono font-semibold text-[var(--color-text-secondary)]">
                      {mapping.external_store_id}
                    </code>
                  </div>
                </div>

                <div className="min-w-0 space-y-0.5">
                  <span className="block text-[var(--color-text-muted)]">فرع المطعم</span>
                  <span className="block font-medium text-[var(--color-text-primary)]">
                    {mapping.branch_name}
                  </span>
                  <div className="text-start">
                    <span className="ltr-isolate inline-block font-mono text-[var(--color-text-muted)]">
                      {mapping.branch_code}
                    </span>
                  </div>
                </div>
              </div>

              {storeIneligible ? (
                <p className="m-0 text-xs font-medium text-[var(--color-status-warning-fg)]">
                  المتجر أو الفرع غير نشط حالياً.
                </p>
              ) : storeMeta && !storeMeta.integration_is_active ? (
                <p className="m-0 text-xs text-[var(--color-status-info-fg)]">
                  التكامل غير نشط (معلومة تشغيلية فقط).
                </p>
              ) : null}

              {showActionsColumn ? (
                <div className="flex flex-wrap items-center gap-2 border-t border-[var(--color-border-subtle)] pt-3">
                  {onEditMapping ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => onEditMapping(mapping)}
                      aria-label={`تعديل الصنف الموحّد للربط ${mappingKeyLabel} — ${mapping.source_name}`}
                      className="min-h-[38px] flex-1"
                    >
                      <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                      تعديل الصنف
                    </Button>
                  ) : null}
                  {onToggleMapping ? (
                    <Button
                      type="button"
                      variant={mapping.is_active ? "ghost" : "outline"}
                      size="sm"
                      onClick={() => onToggleMapping(mapping)}
                      aria-label={
                        mapping.is_active
                          ? `إيقاف الربط ${mappingKeyLabel} — ${mapping.source_name}`
                          : `إعادة تفعيل الربط ${mappingKeyLabel} — ${mapping.source_name}`
                      }
                      className="min-h-[38px]"
                    >
                      <Power className="h-3.5 w-3.5" aria-hidden="true" />
                      {mapping.is_active ? "إيقاف" : "إعادة تفعيل"}
                    </Button>
                  ) : null}
                </div>
              ) : null}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export interface PartnerMappingsPaginationProps {
  /** Server-reported 1-based current page (`PaginatedPartnerMappingsResponse.page`). */
  readonly page: number;
  /** Server-reported page size (`PaginatedPartnerMappingsResponse.page_size`). */
  readonly pageSize: number;
  /** Server-reported total matching records (`PaginatedPartnerMappingsResponse.total`). */
  readonly total: number;
  /** Server-reported total pages (`PaginatedPartnerMappingsResponse.total_pages`). */
  readonly totalPages: number;
  /** Actual length of `items` on the current page (keeps display strictly aligned with server response). */
  readonly itemsCount?: number;
  /** True while fetching next/previous page. */
  readonly isFetching: boolean;
  /** Updates ONLY the `page` parameter while preserving all active filters and `page_size`. */
  readonly onPageChange: (nextPage: number) => void;
  /** Optional callback to render an inline `page_size` selector when used independently of FilterBar. */
  readonly onPageSizeChange?: (nextPageSize: number) => void;
}

/**
 * Server-authoritative pagination bar driven strictly by Backend `{ total, page, page_size, total_pages }`.
 * Never recomputes `total_pages` independently against server metadata.
 */
export function PartnerMappingsPagination({
  page,
  pageSize,
  total,
  totalPages,
  itemsCount,
  isFetching,
  onPageChange,
  onPageSizeChange,
}: PartnerMappingsPaginationProps) {
  if (total <= 0) {
    return null;
  }

  const effectiveTotalPages = Math.max(1, totalPages);
  const isOutOfRange = page > totalPages;
  const isEmptyInRangePage = !isOutOfRange && itemsCount === 0;
  const rawStart = (page - 1) * pageSize + 1;
  const computedEnd =
    itemsCount !== undefined && itemsCount > 0
      ? Math.min(rawStart + itemsCount - 1, total)
      : Math.min(page * pageSize, total);
  const startItem = isOutOfRange || isEmptyInRangePage ? 0 : Math.min(rawStart, computedEnd);
  const previousPage = isOutOfRange ? effectiveTotalPages : Math.max(1, page - 1);
  const hasCustomPageSize = !(PARTNER_MAPPING_PAGE_SIZE_OPTIONS as readonly number[]).includes(
    pageSize,
  );

  return (
    <nav
      aria-label="التنقل بين صفحات روابط الشركاء"
      className="flex w-full flex-col items-stretch justify-between gap-3 text-xs text-[var(--color-text-secondary)] sm:flex-row sm:items-center"
    >
      <p className="m-0 text-center tabular-nums sm:text-start">
        {isOutOfRange ? (
          <>
            الصفحة <strong className="text-[var(--color-text-primary)]">{page}</strong> خارج نطاق
            النتائج · إجمالي الصفحات المتاحة{" "}
            <strong className="text-[var(--color-text-primary)]">{effectiveTotalPages}</strong>{" "}
            لإجمالي <strong className="text-[var(--color-text-primary)]">{total}</strong> ربط
          </>
        ) : isEmptyInRangePage ? (
          <>
            لا توجد عناصر معروضة في الصفحة{" "}
            <strong className="text-[var(--color-text-primary)]">{page}</strong> من{" "}
            <strong className="text-[var(--color-text-primary)]">{effectiveTotalPages}</strong>
            {" · "}إجمالي <strong className="text-[var(--color-text-primary)]">{total}</strong>{" "}
            ربط
          </>
        ) : (
          <>
            عرض{" "}
            <strong className="text-[var(--color-text-primary)]">
              {startItem}–{computedEnd}
            </strong>{" "}
            من إجمالي <strong className="text-[var(--color-text-primary)]">{total}</strong> ربط
            {" · "}صفحة{" "}
            <strong className="text-[var(--color-text-primary)]">{page}</strong> من{" "}
            <strong className="text-[var(--color-text-primary)]">{effectiveTotalPages}</strong>
          </>
        )}
      </p>

      <div className="flex flex-wrap items-center justify-center gap-2 sm:justify-end">
        {onPageSizeChange ? (
          <div className="inline-flex items-center gap-1.5">
            <span className="text-[var(--color-text-muted)]">الحجم:</span>
            <Select
              aria-label="عدد العناصر بالصفحة"
              wrapperClassName="w-24"
              className="h-[var(--comp-button-height-sm)] text-xs"
              value={String(pageSize)}
              disabled={isFetching}
              onChange={(event) => {
                const parsed = Number.parseInt(event.target.value, 10);
                if (
                  Number.isSafeInteger(parsed) &&
                  parsed >= 1 &&
                  parsed <= MAX_PARTNER_MAPPING_PAGE_SIZE
                ) {
                  onPageSizeChange(parsed);
                }
              }}
            >
              {hasCustomPageSize ? (
                <option value={String(pageSize)}>{pageSize} (من الرابط)</option>
              ) : null}
              {PARTNER_MAPPING_PAGE_SIZE_OPTIONS.map((size) => (
                <option key={size} value={String(size)}>
                  {size}
                </option>
              ))}
            </Select>
          </div>
        ) : null}

        <Button
          variant="outline"
          size="sm"
          disabled={page <= 1 || isFetching}
          onClick={() => onPageChange(previousPage)}
          className="min-h-[38px]"
        >
          <ChevronRight className="h-4 w-4" aria-hidden="true" />
          السابق
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={page >= effectiveTotalPages || isFetching}
          onClick={() => onPageChange(Math.min(effectiveTotalPages, page + 1))}
          className="min-h-[38px]"
        >
          التالي
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />
        </Button>
      </div>
    </nav>
  );
}
