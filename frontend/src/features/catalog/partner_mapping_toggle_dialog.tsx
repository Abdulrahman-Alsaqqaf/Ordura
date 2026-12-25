import {
  AlertCircle,
  Ban,
  Building2,
  CheckCircle2,
  Hash,
  Info,
  Loader2,
  Power,
  RefreshCw,
  Type,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { PartnerMappingDTO, TrustedStoreDTO } from "@/api/api_types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ModalDialog } from "@/components/ui/modal_dialog";
import {
  build_partner_mapping_update_payload,
  map_partner_mapping_error,
} from "@/features/catalog/partner_mapping_schema";
import {
  get_trusted_store_scope_key,
  is_trusted_store_eligible_for_mapping,
} from "@/features/catalog/trusted_stores_section";
import { use_update_partner_mapping_mutation } from "@/features/catalog/use_catalog_queries";

type ReactivationStoreEligibilityState = "eligible" | "ineligible" | "unavailable";

const REACTIVATION_STORE_UNAVAILABLE_MESSAGE_AR =
  "بيانات أهلية المتجر والفرع غير متاحة حالياً؛ لا يمكن إعادة تفعيل الربط قبل التحقق من نشاط المتجر والفرع معاً.";

function get_reactivation_ineligibility_message_ar(store: TrustedStoreDTO): string {
  if (!store.is_active && !store.branch_is_active) {
    return "المتجر الموثوق والفرع المرتبط به غير نشطَين حالياً؛ يشترط النظام نشاط المتجر والفرع معاً لإعادة تفعيل الربط.";
  }
  if (!store.is_active) {
    return "المتجر الموثوق غير نشط حالياً؛ يشترط النظام نشاط المتجر والفرع معاً لإعادة تفعيل الربط.";
  }
  return "الفرع المرتبط بهذا المتجر غير نشط حالياً؛ يشترط النظام نشاط المتجر والفرع معاً لإعادة تفعيل الربط.";
}

function format_nullable_key(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") {
    return "—";
  }
  return value;
}

export interface PartnerMappingToggleDialogProps {
  /** Controlled open state managed by the parent page. */
  readonly open: boolean;
  /** Target partner mapping DTO to deactivate or reactivate. */
  readonly mapping: PartnerMappingDTO | null;
  /** Trusted stores list supplied by parent (`GET /api/v1/catalog/stores`) for reactivation eligibility checks. */
  readonly stores: readonly TrustedStoreDTO[];
  /** True while trusted stores are loading or refetching. */
  readonly storesLoading?: boolean;
  /** True when trusted stores failed to load. */
  readonly storesError?: boolean;
  /** Optional retry callback for reloading trusted stores when metadata is unavailable. */
  readonly onRetryStores?: () => void;
  /** Controlled Radix Dialog open-state change callback. */
  readonly onOpenChange: (open: boolean) => void;
  /** Invoked after successful PATCH (`200`) with the updated `PartnerMappingDTO`. */
  readonly onSuccess: (updatedMapping: PartnerMappingDTO) => void;
}

/**
 * Confirmation dialog for Partner Mapping Activation & Deactivation
 * (`PATCH /api/v1/catalog/mappings/{mapping_id}` with strictly `{ is_active: boolean }` — Option A).
 *
 * - Deactivation (`is_active: true -> false`): ALWAYS allowed regardless of store, branch, or
 *   integration activity and regardless of `TrustedStoreDTO` metadata availability.
 * - Reactivation (`is_active: false -> true`): Strictly Fail-Closed on verified
 *   `store.is_active && store.branch_is_active` (`integration_is_active === false` is
 *   informational only and never blocks reactivation).
 */
export function PartnerMappingToggleDialog({
  open,
  mapping,
  stores,
  storesLoading = false,
  storesError = false,
  onRetryStores,
  onOpenChange,
  onSuccess,
}: PartnerMappingToggleDialogProps) {
  const updateMutation = use_update_partner_mapping_mutation();
  const isSubmitting = updateMutation.isPending;

  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const errorBannerRef = useRef<HTMLDivElement | null>(null);
  const focusTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (focusTimerRef.current !== null) {
        window.clearTimeout(focusTimerRef.current);
      }
    };
  }, []);

  // Pin baseline mapping on open or target mapping ID change so background refetches
  // never flip the dialog mode or wipe active error feedback mid-confirmation.
  const targetMappingId = mapping?.id ?? null;
  const latestMappingRef = useRef(mapping);
  latestMappingRef.current = mapping;

  const [baselineMapping, setBaselineMapping] = useState<PartnerMappingDTO | null>(() =>
    open ? mapping : null,
  );

  useEffect(() => {
    if (!open) {
      setBaselineMapping(null);
      setErrorMessage(null);
      return;
    }
    setBaselineMapping(latestMappingRef.current);
    setErrorMessage(null);
  }, [open, targetMappingId]);

  const activeMapping = open
    ? baselineMapping && baselineMapping.id === targetMappingId
      ? baselineMapping
      : mapping
    : null;
  const isDialogOpen = open && activeMapping !== null;
  const isDeactivating = activeMapping?.is_active ?? false;

  // Lookup trusted store by composite `(integration_id, external_store_id)` for Reactivation checks
  const storeMeta = useMemo(() => {
    if (!activeMapping) {
      return undefined;
    }
    const targetScopeKey = get_trusted_store_scope_key(
      activeMapping.integration_id,
      activeMapping.external_store_id,
    );
    return stores.find(
      (store) =>
        get_trusted_store_scope_key(store.integration_id, store.external_store_id) ===
        targetScopeKey,
    );
  }, [activeMapping, stores]);

  // Eligibility applies STRICTLY to Reactivation (`is_active: false -> true`).
  const reactivationEligibility: ReactivationStoreEligibilityState = useMemo(() => {
    if (storesLoading || storesError || storeMeta === undefined) {
      return "unavailable";
    }
    return is_trusted_store_eligible_for_mapping(storeMeta) ? "eligible" : "ineligible";
  }, [storesLoading, storesError, storeMeta]);

  const isReactivationBlocked = !isDeactivating && reactivationEligibility !== "eligible";
  const confirmDisabled = isSubmitting || !activeMapping || isReactivationBlocked;

  const focusErrorBanner = () => {
    if (focusTimerRef.current !== null) {
      window.clearTimeout(focusTimerRef.current);
    }
    focusTimerRef.current = window.setTimeout(() => {
      focusTimerRef.current = null;
      errorBannerRef.current?.focus();
    }, 0);
  };

  const handleConfirm = async () => {
    if (!activeMapping || isSubmitting) {
      return;
    }
    setErrorMessage(null);

    if (!isDeactivating) {
      if (reactivationEligibility === "unavailable") {
        setErrorMessage(REACTIVATION_STORE_UNAVAILABLE_MESSAGE_AR);
        focusErrorBanner();
        return;
      }
      if (reactivationEligibility === "ineligible" && storeMeta) {
        setErrorMessage(get_reactivation_ineligibility_message_ar(storeMeta));
        focusErrorBanner();
        return;
      }
    }

    const diffPayload = build_partner_mapping_update_payload(activeMapping, {
      menu_item_id: activeMapping.menu_item_id,
      is_active: !activeMapping.is_active,
    });
    if (!diffPayload) {
      return;
    }

    try {
      const updated = await updateMutation.mutateAsync({
        mappingId: activeMapping.id,
        payload: diffPayload,
      });
      onOpenChange(false);
      onSuccess(updated);
    } catch (error) {
      const mapped = map_partner_mapping_error(error, "toggle");
      setErrorMessage(
        mapped.formError ??
          Object.values(mapped.fieldErrors)[0] ??
          "تعذّر تحديث حالة الربط. يرجى إعادة المحاولة.",
      );
      focusErrorBanner();
    }
  };

  const titleAr = isDeactivating ? "تأكيد إيقاف ربط الصنف" : "تأكيد إعادة تفعيل ربط الصنف";
  const descriptionAr = isDeactivating
    ? "سيُحوَّل الربط إلى غير نشط دون حذفه من السجل."
    : "سيعود الربط لمطابقة أصناف هذا المتجر مع الصنف الموحّد.";

  const isExternalId = activeMapping?.match_method === "EXTERNAL_ID";

  return (
    <ModalDialog
      open={isDialogOpen}
      onOpenChange={onOpenChange}
      title={titleAr}
      description={descriptionAr}
      headerIcon={<Power className="h-5 w-5" aria-hidden="true" />}
      preventClose={isSubmitting}
      maxWidthClassName="max-w-lg"
      footer={
        <>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={isSubmitting}
            onClick={() => onOpenChange(false)}
          >
            إلغاء
          </Button>
          <Button
            type="button"
            variant={isDeactivating ? "destructive" : "primary"}
            size="sm"
            disabled={confirmDisabled}
            onClick={() => {
              void handleConfirm();
            }}
          >
            {isSubmitting ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                {isDeactivating ? "جارٍ الإيقاف..." : "جارٍ التفعيل..."}
              </>
            ) : isDeactivating ? (
              <>
                <Power className="h-4 w-4" aria-hidden="true" />
                تأكيد الإيقاف
              </>
            ) : (
              <>
                <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                تأكيد إعادة التفعيل
              </>
            )}
          </Button>
        </>
      }
    >
      {activeMapping ? (
        <div className="space-y-3.5">
          {/* API / Guard Error Banner */}
          {errorMessage ? (
            <div
              ref={errorBannerRef}
              tabIndex={-1}
              role="alert"
              className="flex items-start gap-2.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-danger-fg)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)]"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <p className="m-0">{errorMessage}</p>
            </div>
          ) : null}

          {/* Clean Mapping Summary */}
          <dl className="m-0 grid grid-cols-1 gap-x-4 gap-y-2.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)]/40 p-3.5 text-xs sm:grid-cols-2">
            <div className="min-w-0 space-y-0.5">
              <dt className="text-[var(--color-text-muted)]">الشريك والمتجر</dt>
              <dd className="m-0 space-y-0.5">
                <span className="block font-semibold text-[var(--color-text-primary)]">
                  {activeMapping.source_name}{" "}
                  <span className="ltr-isolate font-mono font-normal text-[var(--color-text-muted)]">
                    ({activeMapping.source_code})
                  </span>
                </span>
                <div className="text-start">
                  <code className="ltr-isolate inline-block max-w-full break-all font-mono font-medium text-[var(--color-text-secondary)]">
                    {activeMapping.external_store_id}
                  </code>
                </div>
              </dd>
            </div>

            <div className="min-w-0 space-y-0.5">
              <dt className="text-[var(--color-text-muted)]">الفرع</dt>
              <dd className="m-0 space-y-0.5">
                <span className="flex items-center gap-1 font-semibold text-[var(--color-text-primary)]">
                  <Building2
                    className="h-3.5 w-3.5 shrink-0 text-[var(--color-text-muted)]"
                    aria-hidden="true"
                  />
                  <span>{activeMapping.branch_name}</span>
                </span>
                <div className="text-start">
                  <span className="ltr-isolate inline-block font-mono text-[var(--color-text-muted)]">
                    {activeMapping.branch_code}
                  </span>
                </div>
              </dd>
            </div>

            <div className="min-w-0 space-y-1 border-t border-[var(--color-border-subtle)] pt-2.5">
              <dt className="text-[var(--color-text-muted)]">طريقة المطابقة والمفتاح</dt>
              <dd className="m-0 space-y-1">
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
                    <code className="ltr-isolate inline-block max-w-full break-all font-mono font-semibold text-[var(--color-text-primary)]">
                      {format_nullable_key(activeMapping.external_item_id)}
                    </code>
                  </div>
                ) : (
                  <span className="block break-words font-medium text-[var(--color-text-primary)]">
                    {format_nullable_key(activeMapping.normalized_name_key)}
                  </span>
                )}
              </dd>
            </div>

            <div className="min-w-0 space-y-1 border-t border-[var(--color-border-subtle)] pt-2.5">
              <dt className="text-[var(--color-text-muted)]">الصنف الموحّد</dt>
              <dd className="m-0 space-y-1">
                <span className="block font-semibold text-[var(--color-text-primary)]">
                  {activeMapping.menu_item_name_ar}
                </span>
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="ltr-isolate font-mono text-[var(--color-text-muted)]">
                    {activeMapping.menu_item_sku}
                  </span>
                  <Badge
                    variant={activeMapping.menu_item_is_active ? "success" : "warning"}
                    dot
                  >
                    {activeMapping.menu_item_is_active ? "نشط" : "غير نشط"}
                  </Badge>
                </div>
              </dd>
            </div>
          </dl>

          {/* Operation-Specific Guidance & Eligibility Checks */}
          {isDeactivating ? (
            <div
              role="note"
              className="flex items-start gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-info-border)] bg-[var(--color-status-info-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-info-fg)]"
            >
              <Info className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <p className="m-0">
                إيقاف الربط لا يحذفه من النظام ويحافظ على سجل الطلبات التاريخية؛ ويمكن إيقاف الربط
                في أي وقت حتى إذا كان المتجر أو الفرع غير نشط حالياً.
              </p>
            </div>
          ) : reactivationEligibility === "unavailable" ? (
            storesLoading ? (
              <div
                role="status"
                aria-live="polite"
                className="flex items-center gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-info-border)] bg-[var(--color-status-info-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-info-fg)]"
              >
                <Loader2 className="h-4 w-4 shrink-0 animate-spin" aria-hidden="true" />
                <p className="m-0">
                  جارٍ تحميل بيانات المتجر الموثوق للتحقق من أهلية المتجر والفرع قبل السماح بإعادة
                  التفعيل...
                </p>
              </div>
            ) : (
              <div
                role="alert"
                className="flex flex-wrap items-start justify-between gap-2.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-danger-fg)]"
              >
                <div className="flex min-w-0 flex-1 items-start gap-2">
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <p className="m-0">
                    {storesError
                      ? `تعذّر تحميل بيانات المتاجر الموثوقة. ${REACTIVATION_STORE_UNAVAILABLE_MESSAGE_AR}`
                      : REACTIVATION_STORE_UNAVAILABLE_MESSAGE_AR}
                  </p>
                </div>
                {onRetryStores ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={storesLoading}
                    onClick={() => {
                      if (!storesLoading) {
                        onRetryStores();
                      }
                    }}
                    className="shrink-0"
                  >
                    <RefreshCw
                      className={storesLoading ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"}
                      aria-hidden="true"
                    />
                    إعادة تحميل المتاجر
                  </Button>
                ) : null}
              </div>
            )
          ) : reactivationEligibility === "ineligible" && storeMeta ? (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-warning-fg)]"
            >
              <Ban className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <p className="m-0">{get_reactivation_ineligibility_message_ar(storeMeta)}</p>
            </div>
          ) : (
            <div className="space-y-2.5">
              <div
                role="note"
                className="flex items-start gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-success-fg)]"
              >
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <p className="m-0">
                  المتجر الموثوق والفرع المرتبط به نشطان حالياً. بتأكيد إعادة التفعيل سيعود هذا
                  الربط للعمل فوراً للطلبات الواردة على هذا المتجر والمفتاح.
                </p>
              </div>

              {storeMeta && !storeMeta.integration_is_active ? (
                <div
                  role="note"
                  className="flex items-start gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-info-border)] bg-[var(--color-status-info-bg)] p-2.5 text-xs leading-relaxed text-[var(--color-status-info-fg)]"
                >
                  <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <p className="m-0">
                    تنبيه معلوماتي: التكامل غير نشط حالياً ولن يستقبل تحديثات الطلبات التلقائية
                    الجديدة حتى تفعيله، لكن إعادة تفعيل الربط متاحة بالكامل ما دام المتجر والفرع
                    نشطَين.
                  </p>
                </div>
              ) : null}

              {!activeMapping.menu_item_is_active ? (
                <div
                  role="note"
                  className="flex items-start gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-2.5 text-xs leading-relaxed text-[var(--color-status-warning-fg)]"
                >
                  <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <p className="m-0">
                    ملاحظة: الصنف الموحّد المرتبط غير نشط حالياً في الكتالوج، ويمكن إعادة تفعيل
                    الربط بشكل مستقل عنه وفق عقد النظام.
                  </p>
                </div>
              ) : null}
            </div>
          )}
        </div>
      ) : null}
    </ModalDialog>
  );
}
