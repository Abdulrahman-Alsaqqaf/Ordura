import { AlertTriangle, Link2, Loader2 } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { PartnerMappingDTO, TrustedStoreDTO } from "@/api/api_types";
import { Button } from "@/components/ui/button";
import { ModalDialog } from "@/components/ui/modal_dialog";
import {
  type PartnerMappingConflictScope,
  PartnerMappingCreateForm,
  type PartnerMappingFormLifecycleState,
} from "@/features/catalog/partner_mapping_create_form";
import { PartnerMappingEditForm } from "@/features/catalog/partner_mapping_edit_form";
import { get_trusted_store_scope_key } from "@/features/catalog/trusted_stores_section";

export type { PartnerMappingConflictScope };

export interface PartnerMappingFormDialogProps {
  readonly open: boolean;
  readonly mode: "create" | "edit";
  /** Target mapping DTO when `mode === "edit"`. */
  readonly mapping?: PartnerMappingDTO | null;
  /** Optional pre-selected trusted store when opening in `mode === "create"`. */
  readonly preselectedStore?: TrustedStoreDTO | null;
  /** Trusted stores supplied by the parent page (`GET /api/v1/catalog/stores`). */
  readonly stores: readonly TrustedStoreDTO[];
  /** True while trusted stores are loading for the first time. */
  readonly storesLoading?: boolean;
  /** True when trusted stores failed to load. */
  readonly storesError?: boolean;
  /** Triggered to retry loading trusted stores when `storesError` is true. */
  readonly onRetryStores?: () => void;
  /** Controlled Radix Dialog open-state change handler. */
  readonly onOpenChange: (open: boolean) => void;
  /** Invoked after successful POST (`201`) or PATCH (`200`) with the saved DTO. */
  readonly onSuccess: (savedMapping: PartnerMappingDTO, mode: "create" | "edit") => void;
  /**
   * Optional Option A guidance callback invoked from the `409 Conflict` alert in Create mode
   * so the parent page can filter the table to the existing store/method scope.
   */
  readonly onLocateExistingMapping?: (scope: PartnerMappingConflictScope) => void;
}

const INITIAL_LIFECYCLE_STATE: PartnerMappingFormLifecycleState = {
  isDirty: false,
  isSubmitting: false,
  submitDisabled: true,
};

/**
 * Dialog Shell coordinating Create & Edit Partner Mapping workflows (`F4.6 / R6`).
 *
 * Responsibilities strictly scoped to dialog lifecycle & coordination:
 * - Renders primary `ModalDialog` and nested unsaved-changes confirmation `ModalDialog`.
 * - Pins Edit `baselineMapping` on open / identity change so background refetches never
 *   wipe unsaved edits (`F3.3-MIN-1`).
 * - Mounts `PartnerMappingCreateForm` or `PartnerMappingEditForm` while open, guarding close
 *   transitions against `isSubmitting` and `isDirty`.
 */
export function PartnerMappingFormDialog({
  open,
  mode,
  mapping = null,
  preselectedStore = null,
  stores,
  storesLoading = false,
  storesError = false,
  onRetryStores,
  onOpenChange,
  onSuccess,
  onLocateExistingMapping,
}: PartnerMappingFormDialogProps) {
  const formId = useId();
  const [confirmDiscardOpen, setConfirmDiscardOpen] = useState(false);
  const [formState, setFormState] = useState<PartnerMappingFormLifecycleState>(
    INITIAL_LIFECYCLE_STATE,
  );

  // Pin edit baseline ONLY when opening or switching mode/mapping ID (F3.3-MIN-1):
  // background refetches of `mappingsQuery` or `storesQuery` MUST NEVER wipe unsaved edits.
  const targetMappingId = mode === "edit" ? (mapping?.id ?? null) : null;
  const preselectedStoreKey =
    mode === "create" && preselectedStore
      ? get_trusted_store_scope_key(
          preselectedStore.integration_id,
          preselectedStore.external_store_id,
        )
      : null;

  const latestMappingRef = useRef(mapping);
  latestMappingRef.current = mapping;

  const [baselineMapping, setBaselineMapping] = useState<PartnerMappingDTO | null>(() =>
    open && mode === "edit" ? mapping : null,
  );
  const activeEditMapping = mode === "edit" ? (baselineMapping ?? mapping) : null;

  useEffect(() => {
    if (!open) {
      setBaselineMapping(null);
      setConfirmDiscardOpen(false);
      setFormState(INITIAL_LIFECYCLE_STATE);
      return;
    }

    setConfirmDiscardOpen(false);
    setFormState(INITIAL_LIFECYCLE_STATE);
    setBaselineMapping(mode === "edit" ? latestMappingRef.current : null);
  }, [open, mode, targetMappingId, preselectedStoreKey]);

  const handleFormStateChange = useCallback((next: PartnerMappingFormLifecycleState) => {
    setFormState((prev) =>
      prev.isDirty === next.isDirty &&
      prev.isSubmitting === next.isSubmitting &&
      prev.submitDisabled === next.submitDisabled
        ? prev
        : next,
    );
  }, []);

  const handleDialogOpenChange = (nextOpen: boolean) => {
    if (nextOpen) {
      onOpenChange(true);
      return;
    }
    if (formState.isSubmitting) {
      return;
    }
    if (formState.isDirty) {
      setConfirmDiscardOpen(true);
      return;
    }
    onOpenChange(false);
  };

  const handleConfirmDiscard = () => {
    setConfirmDiscardOpen(false);
    onOpenChange(false);
  };

  const handleCreateSuccess = (created: PartnerMappingDTO) => {
    setConfirmDiscardOpen(false);
    onOpenChange(false);
    onSuccess(created, "create");
  };

  const handleEditSuccess = (updated: PartnerMappingDTO) => {
    setConfirmDiscardOpen(false);
    onOpenChange(false);
    onSuccess(updated, "edit");
  };

  const handleLocateExistingScope = (scope: PartnerMappingConflictScope) => {
    if (!onLocateExistingMapping) {
      return;
    }
    setConfirmDiscardOpen(false);
    onOpenChange(false);
    onLocateExistingMapping(scope);
  };

  const titleAr = mode === "create" ? "إنشاء ربط جديد" : "تعديل الصنف الموحّد";
  const descriptionAr =
    mode === "create"
      ? "اربط صنف شركة التوصيل داخل متجر موثوق بأحد أصناف الكتالوج الموحد."
      : "يمكنك تغيير الصنف الموحد فقط؛ تبقى بيانات المتجر ومفتاح المطابقة ثابتة.";

  const formSessionKey =
    mode === "create"
      ? `create::${preselectedStoreKey ?? "none"}`
      : `edit::${targetMappingId ?? "none"}`;

  return (
    <>
      <ModalDialog
        open={open}
        onOpenChange={handleDialogOpenChange}
        title={titleAr}
        description={descriptionAr}
        headerIcon={<Link2 className="h-5 w-5" aria-hidden="true" />}
        preventClose={formState.isSubmitting}
        maxWidthClassName={mode === "create" ? "max-w-2xl" : "max-w-xl"}
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={formState.isSubmitting}
              onClick={() => handleDialogOpenChange(false)}
            >
              إلغاء
            </Button>
            <Button
              type="submit"
              form={formId}
              variant="primary"
              size="sm"
              disabled={formState.submitDisabled}
            >
              {formState.isSubmitting ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  جارٍ الحفظ...
                </>
              ) : mode === "create" ? (
                "حفظ الربط"
              ) : (
                "حفظ التعديل"
              )}
            </Button>
          </>
        }
      >
        {open ? (
          mode === "create" ? (
            <PartnerMappingCreateForm
              key={formSessionKey}
              formId={formId}
              preselectedStore={preselectedStore}
              stores={stores}
              storesLoading={storesLoading}
              storesError={storesError}
              onRetryStores={onRetryStores}
              onStateChange={handleFormStateChange}
              onSuccess={handleCreateSuccess}
              onLocateExistingMapping={
                onLocateExistingMapping ? handleLocateExistingScope : undefined
              }
            />
          ) : activeEditMapping ? (
            <PartnerMappingEditForm
              key={formSessionKey}
              formId={formId}
              mapping={activeEditMapping}
              stores={stores}
              storesLoading={storesLoading}
              storesError={storesError}
              onRetryStores={onRetryStores}
              onStateChange={handleFormStateChange}
              onSuccess={handleEditSuccess}
            />
          ) : null
        ) : null}
      </ModalDialog>

      {/* Nested Radix Dialog for unsaved-changes confirmation (native LIFO Escape & focus handling) */}
      <ModalDialog
        open={confirmDiscardOpen}
        onOpenChange={setConfirmDiscardOpen}
        title="تجاهل التغييرات غير المحفوظة؟"
        description="لديك تعديلات لم تُحفظ بعد في نموذج ربط الصنف. هل ترغب في تجاهلها وإغلاق النافذة؟"
        headerIcon={<AlertTriangle className="h-5 w-5" aria-hidden="true" />}
        maxWidthClassName="max-w-md"
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setConfirmDiscardOpen(false)}
            >
              متابعة التعديل
            </Button>
            <Button
              type="button"
              variant="destructive"
              size="sm"
              onClick={handleConfirmDiscard}
            >
              تجاهل وإغلاق
            </Button>
          </>
        }
      >
        <p className="m-0 text-sm text-[var(--color-text-secondary)]">
          ستُفقد المدخلات الحالية عند الإغلاق ولن يتم إرسال أي تغييرات إلى الخادم.
        </p>
      </ModalDialog>
    </>
  );
}
