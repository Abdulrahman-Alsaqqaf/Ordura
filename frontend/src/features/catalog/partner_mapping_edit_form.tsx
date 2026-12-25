import { zodResolver } from "@hookform/resolvers/zod";
import { AlertCircle, Ban, Hash, Info, Loader2, RefreshCw, Type } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import type { PartnerMappingDTO, TrustedStoreDTO } from "@/api/api_types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { PartnerMappingCatalogItemPicker } from "@/features/catalog/partner_mapping_catalog_item_picker";
import {
  get_store_ineligibility_message_ar,
  type PartnerMappingFormLifecycleState,
} from "@/features/catalog/partner_mapping_create_form";
import {
  build_partner_mapping_update_payload,
  map_partner_mapping_error,
  partner_mapping_edit_form_schema,
  type PartnerMappingEditFormValues,
  partner_mapping_to_edit_values,
} from "@/features/catalog/partner_mapping_schema";
import {
  get_trusted_store_scope_key,
  is_trusted_store_eligible_for_mapping,
} from "@/features/catalog/trusted_stores_section";
import { use_update_partner_mapping_mutation } from "@/features/catalog/use_catalog_queries";

type EditStoreEligibilityState = "eligible" | "ineligible" | "unavailable";

const EDIT_STORE_UNAVAILABLE_MESSAGE_AR =
  "بيانات أهلية المتجر والفرع غير متاحة حالياً؛ لا يمكن تغيير الصنف الموحّد قبل التحقق من نشاط المتجر والفرع معاً (بينما يظل إيقاف الربط فقط متاحاً من الإجراء المخصص).";

function format_nullable_key(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") {
    return "—";
  }
  return value;
}

export interface PartnerMappingEditFormProps {
  readonly formId: string;
  readonly mapping: PartnerMappingDTO;
  readonly stores: readonly TrustedStoreDTO[];
  readonly storesLoading?: boolean;
  readonly storesError?: boolean;
  readonly onRetryStores?: () => void;
  readonly onStateChange: (state: PartnerMappingFormLifecycleState) => void;
  readonly onSuccess: (updatedMapping: PartnerMappingDTO) => void;
}

/**
 * Simplified Edit Partner Mapping Form (`PATCH /api/v1/catalog/mappings/{mapping_id}` — `menu_item_id` ONLY).
 *
 * Keeps immutable Option A identity read-only, enforces fail-closed 3-state store eligibility
 * (`eligible` | `ineligible` | `unavailable` + Retry), and submits diff-only `{ menu_item_id }`.
 */
export function PartnerMappingEditForm({
  formId,
  mapping,
  stores,
  storesLoading = false,
  storesError = false,
  onRetryStores,
  onStateChange,
  onSuccess,
}: PartnerMappingEditFormProps) {
  const formErrorRef = useRef<HTMLDivElement | null>(null);
  const menuItemSelectRef = useRef<HTMLSelectElement | null>(null);

  const updateMutation = use_update_partner_mapping_mutation();
  const isSubmitting = updateMutation.isPending;

  const [formError, setFormError] = useState<string | null>(null);

  const editStoreMeta = useMemo(() => {
    const targetKey = get_trusted_store_scope_key(
      mapping.integration_id,
      mapping.external_store_id,
    );
    return stores.find(
      (store) =>
        get_trusted_store_scope_key(store.integration_id, store.external_store_id) === targetKey,
    );
  }, [mapping.integration_id, mapping.external_store_id, stores]);

  const editStoreEligibility: EditStoreEligibilityState = useMemo(() => {
    if (editStoreMeta === undefined) {
      return "unavailable";
    }
    return is_trusted_store_eligible_for_mapping(editStoreMeta) ? "eligible" : "ineligible";
  }, [editStoreMeta]);

  const isEditBlockedByStoreEligibility = editStoreEligibility !== "eligible";

  const editForm = useForm<PartnerMappingEditFormValues>({
    resolver: zodResolver(partner_mapping_edit_form_schema),
    defaultValues: partner_mapping_to_edit_values(mapping),
  });

  const watchedEdit = useWatch({ control: editForm.control });
  const activeMenuItemId = watchedEdit.menu_item_id ?? mapping.menu_item_id;

  // Diff-only payload: strictly `menu_item_id` ONLY (`is_active` preserved untouched!)
  const pendingEditPayload = useMemo(
    () =>
      build_partner_mapping_update_payload(mapping, {
        menu_item_id: activeMenuItemId,
        is_active: mapping.is_active,
      }),
    [mapping, activeMenuItemId],
  );

  const isDirty = pendingEditPayload !== null;
  const submitDisabled =
    isSubmitting || pendingEditPayload === null || isEditBlockedByStoreEligibility;

  useEffect(() => {
    onStateChange({ isDirty, isSubmitting, submitDisabled });
  }, [isDirty, isSubmitting, submitDisabled, onStateChange]);

  const focusFormErrorBanner = () => {
    window.setTimeout(() => {
      formErrorRef.current?.focus();
    }, 0);
  };

  const handleCatalogItemSelectionChange = (normalizedMenuItemId: string) => {
    setFormError(null);
    editForm.setValue("menu_item_id", normalizedMenuItemId, {
      shouldDirty: true,
      shouldValidate: true,
    });
    editForm.clearErrors("menu_item_id");
  };

  const onEditSubmit = async (values: PartnerMappingEditFormValues) => {
    setFormError(null);

    if (editStoreEligibility === "unavailable") {
      setFormError(EDIT_STORE_UNAVAILABLE_MESSAGE_AR);
      focusFormErrorBanner();
      return;
    }

    if (editStoreEligibility === "ineligible" && editStoreMeta) {
      setFormError(get_store_ineligibility_message_ar(editStoreMeta));
      focusFormErrorBanner();
      return;
    }

    const diffPayload = build_partner_mapping_update_payload(mapping, {
      menu_item_id: values.menu_item_id,
      is_active: mapping.is_active,
    });
    if (!diffPayload) {
      setFormError("لم يتم تغيير الصنف الموحّد لحفظ التعديل.");
      focusFormErrorBanner();
      return;
    }

    try {
      const updated = await updateMutation.mutateAsync({
        mappingId: mapping.id,
        payload: diffPayload,
      });
      onSuccess(updated);
    } catch (error) {
      const mapped = map_partner_mapping_error(error, "update");

      if (mapped.fieldErrors.menu_item_id) {
        editForm.setError("menu_item_id", {
          type: "server",
          message: mapped.fieldErrors.menu_item_id,
        });
        menuItemSelectRef.current?.focus();
      } else if (mapped.formError) {
        focusFormErrorBanner();
      }
      setFormError(mapped.formError);
    }
  };

  const baselineItem = useMemo(
    () => ({
      id: mapping.menu_item_id,
      sku: mapping.menu_item_sku,
      nameAr: mapping.menu_item_name_ar,
      isActive: mapping.menu_item_is_active,
    }),
    [
      mapping.menu_item_id,
      mapping.menu_item_sku,
      mapping.menu_item_name_ar,
      mapping.menu_item_is_active,
    ],
  );

  const menuItemFieldError = editForm.formState.errors.menu_item_id?.message;

  return (
    <form
      id={formId}
      noValidate
      onSubmit={(event) => {
        void editForm.handleSubmit(onEditSubmit, (fieldErrors) => {
          if (fieldErrors.menu_item_id) {
            menuItemSelectRef.current?.focus();
          }
        })(event);
      }}
      className="space-y-4"
    >
      {/* Form-Level API Alert Banner */}
      {formError ? (
        <div
          ref={formErrorRef}
          tabIndex={-1}
          role="alert"
          className="flex items-start gap-2.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-danger-fg)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)]"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <p className="m-0">{formError}</p>
        </div>
      ) : null}

      {/* Immutable Read-Only Mapping Summary */}
      <dl className="m-0 grid grid-cols-1 gap-x-4 gap-y-3 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)]/40 p-3.5 text-xs sm:grid-cols-2">
        <div className="min-w-0 space-y-0.5">
          <dt className="text-[var(--color-text-muted)]">شركة التوصيل</dt>
          <dd className="m-0 font-semibold text-[var(--color-text-primary)]">
            {mapping.source_name}{" "}
            <span className="ltr-isolate font-mono font-normal text-[var(--color-text-muted)]">
              ({mapping.source_code})
            </span>
          </dd>
        </div>

        <div className="min-w-0 space-y-0.5">
          <dt className="text-[var(--color-text-muted)]">الفرع</dt>
          <dd className="m-0 font-semibold text-[var(--color-text-primary)]">
            {mapping.branch_name}{" "}
            <span className="ltr-isolate font-mono font-normal text-[var(--color-text-muted)]">
              ({mapping.branch_code})
            </span>
          </dd>
        </div>

        <div className="min-w-0 space-y-0.5">
          <dt className="text-[var(--color-text-muted)]">المتجر الخارجي</dt>
          <dd className="m-0 text-start">
            <code className="ltr-isolate inline-block max-w-full break-all font-mono font-semibold text-[var(--color-text-primary)]">
              {mapping.external_store_id}
            </code>
          </dd>
        </div>

        <div className="min-w-0 space-y-1">
          <dt className="text-[var(--color-text-muted)]">طريقة المطابقة والمفتاح</dt>
          <dd className="m-0 space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              {mapping.match_method === "EXTERNAL_ID" ? (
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
              <Badge variant={mapping.is_active ? "success" : "neutral"} dot>
                {mapping.is_active ? "نشط" : "غير نشط"}
              </Badge>
            </div>
            {mapping.match_method === "EXTERNAL_ID" ? (
              <div className="text-start">
                <code className="ltr-isolate inline-block max-w-full break-all font-mono font-semibold text-[var(--color-text-primary)]">
                  {format_nullable_key(mapping.external_item_id)}
                </code>
              </div>
            ) : (
              <span className="block break-words font-medium text-[var(--color-text-primary)]">
                {format_nullable_key(mapping.normalized_name_key)}
              </span>
            )}
          </dd>
        </div>
      </dl>

      {/* Fail-Closed 3-State Store Eligibility Feedback */}
      {editStoreEligibility === "unavailable" ? (
        storesLoading ? (
          <div
            role="status"
            aria-live="polite"
            className="flex items-center gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-info-border)] bg-[var(--color-status-info-bg)] p-2.5 text-xs leading-relaxed text-[var(--color-status-info-fg)]"
          >
            <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden="true" />
            <p className="m-0">
              جارٍ تحميل بيانات المتجر الموثوق للتحقق من أهلية المتجر والفرع قبل السماح بتعديل
              الصنف الموحّد...
            </p>
          </div>
        ) : (
          <div
            role="alert"
            className="flex flex-wrap items-start justify-between gap-2.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-2.5 text-xs leading-relaxed text-[var(--color-status-danger-fg)]"
          >
            <div className="flex min-w-0 flex-1 items-start gap-2">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <p className="m-0">
                {storesError
                  ? `تعذّر تحميل بيانات المتاجر الموثوقة. ${EDIT_STORE_UNAVAILABLE_MESSAGE_AR}`
                  : EDIT_STORE_UNAVAILABLE_MESSAGE_AR}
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
      ) : editStoreEligibility === "ineligible" && editStoreMeta ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-2.5 text-xs leading-relaxed text-[var(--color-status-warning-fg)]"
        >
          <Ban className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <p className="m-0">
            {get_store_ineligibility_message_ar(editStoreMeta)} يمكنك إيقاف الربط فقط عبر إجراء
            الإيقاف المخصص.
          </p>
        </div>
      ) : editStoreMeta && !editStoreMeta.integration_is_active ? (
        <div
          role="note"
          className="flex items-start gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-info-border)] bg-[var(--color-status-info-bg)] p-2.5 text-xs leading-relaxed text-[var(--color-status-info-fg)]"
        >
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <p className="m-0">
            التكامل غير نشط حالياً (معلومة تشغيلية فقط) — يمكنك تعديل الصنف الموحّد ما دام المتجر
            والفرع نشطَين.
          </p>
        </div>
      ) : null}

      {/* Canonical Catalog Item Picker (`menu_item_id`) */}
      <div className="border-t border-[var(--color-border-subtle)] pt-4">
        <PartnerMappingCatalogItemPicker
          formId={formId}
          enabled={true}
          value={activeMenuItemId}
          onChange={handleCatalogItemSelectionChange}
          disabled={isSubmitting || isEditBlockedByStoreEligibility}
          error={menuItemFieldError}
          baselineItem={baselineItem}
          selectRef={menuItemSelectRef}
        />
      </div>

      {pendingEditPayload === null && !isEditBlockedByStoreEligibility ? (
        <p className="m-0 text-xs text-[var(--color-text-muted)]">
          لم يتم تغيير الصنف الموحّد حتى الآن.
        </p>
      ) : null}
    </form>
  );
}
