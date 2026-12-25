import { zodResolver } from "@hookform/resolvers/zod";
import {
  AlertCircle,
  Ban,
  Building2,
  Hash,
  Info,
  Loader2,
  RefreshCw,
  Store,
  Type,
} from "lucide-react";
import { type KeyboardEvent, useEffect, useMemo, useRef, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import type {
  PartnerMappingDTO,
  PartnerMatchMethod,
  TrustedStoreDTO,
} from "@/api/api_types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { normalize_catalog_uuid } from "@/features/catalog/catalog_filters";
import { PartnerMappingCatalogItemPicker } from "@/features/catalog/partner_mapping_catalog_item_picker";
import {
  build_partner_mapping_create_payload,
  DEFAULT_PARTNER_MAPPING_CREATE_VALUES,
  map_partner_mapping_error,
  MAX_EXTERNAL_ITEM_ID_LENGTH,
  MAX_NORMALIZED_NAME_KEY_LENGTH,
  MAX_RAW_ITEM_NAME_INPUT_LENGTH,
  partner_mapping_create_form_schema,
  type PartnerMappingCreateFormValues,
  type PartnerMappingFormFieldName,
} from "@/features/catalog/partner_mapping_schema";
import {
  get_trusted_store_scope_key,
  is_trusted_store_eligible_for_mapping,
} from "@/features/catalog/trusted_stores_section";
import { use_create_partner_mapping_mutation } from "@/features/catalog/use_catalog_queries";
import { cn } from "@/lib/cn";

export interface PartnerMappingConflictScope {
  readonly integration_id: string;
  readonly external_store_id: string;
  readonly match_method: PartnerMatchMethod;
}

export interface PartnerMappingFormLifecycleState {
  readonly isDirty: boolean;
  readonly isSubmitting: boolean;
  readonly submitDisabled: boolean;
}

export interface PartnerMappingCreateFormProps {
  readonly formId: string;
  readonly preselectedStore?: TrustedStoreDTO | null;
  readonly stores: readonly TrustedStoreDTO[];
  readonly storesLoading?: boolean;
  readonly storesError?: boolean;
  readonly onRetryStores?: () => void;
  readonly onStateChange: (state: PartnerMappingFormLifecycleState) => void;
  readonly onSuccess: (createdMapping: PartnerMappingDTO) => void;
  readonly onLocateExistingMapping?: (scope: PartnerMappingConflictScope) => void;
}

export function get_store_ineligibility_message_ar(store: TrustedStoreDTO): string {
  if (!store.is_active && !store.branch_is_active) {
    return "المتجر الموثوق والفرع المرتبط به غير نشطَين حالياً؛ يشترط النظام نشاط المتجر والفرع معاً لإنشاء الربط أو تغيير الصنف الموحّد.";
  }
  if (!store.is_active) {
    return "المتجر الموثوق غير نشط حالياً؛ يشترط النظام نشاط المتجر والفرع معاً لإنشاء الربط أو تغيير الصنف الموحّد.";
  }
  return "الفرع المرتبط بهذا المتجر غير نشط حالياً؛ يشترط النظام نشاط المتجر والفرع معاً لإنشاء الربط أو تغيير الصنف الموحّد.";
}

function StepHeading({
  step,
  title,
}: {
  readonly step: number;
  readonly title: string;
}) {
  return (
    <div className="flex items-center gap-2">
      <span
        aria-hidden="true"
        className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[var(--color-bg-brand-subtle)] text-xs font-semibold tabular-nums text-[var(--color-text-brand)]"
      >
        {step}
      </span>
      <span className="text-sm font-semibold text-[var(--color-text-primary)]">{title}</span>
    </div>
  );
}

/**
 * Progressive 5-step Create Partner Mapping Form (`POST /api/v1/catalog/mappings` — `F5.3.3`):
 * 1. Delivery partner (`integration_id`) filter narrowing Step 2
 * 2. Trusted external store (composite `integration_id::external_store_id`)
 * 3. Resolved branch & eligibility status (read-only)
 * 4. Canonical catalog item (`menu_item_id`) via searchable `<Select />`
 * 5. Match method (`EXTERNAL_ID` | `NORMALIZED_NAME`) & strictly the matching input field
 *
 * Preserves verbatim `raw_item_name` (ZERO client Arabic fuzzy normalization) and Option A
 * HTTP `409 Conflict` guidance without parsing Backend `detail`.
 */
export function PartnerMappingCreateForm({
  formId,
  preselectedStore = null,
  stores,
  storesLoading = false,
  storesError = false,
  onRetryStores,
  onStateChange,
  onSuccess,
  onLocateExistingMapping,
}: PartnerMappingCreateFormProps) {
  const formErrorRef = useRef<HTMLDivElement | null>(null);
  const storeSelectRef = useRef<HTMLSelectElement | null>(null);
  const menuItemSelectRef = useRef<HTMLSelectElement | null>(null);
  const externalIdRadioRef = useRef<HTMLButtonElement | null>(null);
  const normalizedNameRadioRef = useRef<HTMLButtonElement | null>(null);

  const createMutation = use_create_partner_mapping_mutation();
  const isSubmitting = createMutation.isPending;

  const [formError, setFormError] = useState<string | null>(null);
  const [lastErrorStatus, setLastErrorStatus] = useState<number | null>(null);

  const canPreselect =
    preselectedStore !== null && is_trusted_store_eligible_for_mapping(preselectedStore);

  // Visual Step 1 partner filter (defaults to preselected store's integration; never drops composite identity)
  const [selectedPartnerFilter, setSelectedPartnerFilter] = useState<string>(() =>
    canPreselect ? preselectedStore.integration_id.toLowerCase() : "",
  );

  const storeByScopeKey = useMemo(() => {
    const map = new Map<string, TrustedStoreDTO>();
    for (const store of stores) {
      map.set(get_trusted_store_scope_key(store.integration_id, store.external_store_id), store);
    }
    return map;
  }, [stores]);

  const partnerOptions = useMemo(() => {
    const seen = new Set<string>();
    const list: Array<{
      readonly integrationId: string;
      readonly sourceName: string;
      readonly sourceCode: string;
      readonly integrationIsActive: boolean;
    }> = [];
    for (const store of stores) {
      const id = store.integration_id.toLowerCase();
      if (!seen.has(id)) {
        seen.add(id);
        list.push({
          integrationId: id,
          sourceName: store.source_name,
          sourceCode: store.source_code,
          integrationIsActive: store.integration_is_active,
        });
      }
    }
    return list;
  }, [stores]);

  const filteredStores = useMemo(() => {
    if (!selectedPartnerFilter) {
      return stores;
    }
    return stores.filter(
      (store) => store.integration_id.toLowerCase() === selectedPartnerFilter,
    );
  }, [stores, selectedPartnerFilter]);

  const eligibleStoresCount = useMemo(
    () => stores.reduce((acc, s) => acc + (is_trusted_store_eligible_for_mapping(s) ? 1 : 0), 0),
    [stores],
  );

  const createForm = useForm<PartnerMappingCreateFormValues>({
    resolver: zodResolver(partner_mapping_create_form_schema),
    defaultValues: {
      ...DEFAULT_PARTNER_MAPPING_CREATE_VALUES,
      integration_id: canPreselect ? preselectedStore.integration_id : "",
      external_store_id: canPreselect ? preselectedStore.external_store_id : "",
    },
  });

  const watchedCreate = useWatch({ control: createForm.control });
  const createIntegrationId = watchedCreate.integration_id ?? "";
  const createExternalStoreId = watchedCreate.external_store_id ?? "";
  const createMatchMethod: PartnerMatchMethod =
    watchedCreate.match_method === "NORMALIZED_NAME" ? "NORMALIZED_NAME" : "EXTERNAL_ID";
  const createMenuItemId = watchedCreate.menu_item_id ?? "";

  const selectedCreateStoreKey =
    createIntegrationId !== "" && createExternalStoreId !== ""
      ? get_trusted_store_scope_key(createIntegrationId, createExternalStoreId)
      : "";
  const selectedCreateStore =
    selectedCreateStoreKey !== "" ? storeByScopeKey.get(selectedCreateStoreKey) : undefined;
  const isSelectedCreateStoreEligible =
    selectedCreateStore !== undefined &&
    is_trusted_store_eligible_for_mapping(selectedCreateStore);
  const isSelectedCreateStoreIneligible =
    selectedCreateStore !== undefined && !isSelectedCreateStoreEligible;

  const isDirty = createForm.formState.isDirty;
  const submitDisabled =
    isSubmitting ||
    (selectedCreateStoreKey !== "" && !isSelectedCreateStoreEligible) ||
    (!storesLoading && eligibleStoresCount === 0);

  useEffect(() => {
    onStateChange({ isDirty, isSubmitting, submitDisabled });
  }, [isDirty, isSubmitting, submitDisabled, onStateChange]);

  const focusFormErrorBanner = () => {
    window.setTimeout(() => {
      formErrorRef.current?.focus();
    }, 0);
  };

  const handlePartnerFilterChange = (nextIntegrationId: string) => {
    setFormError(null);
    setLastErrorStatus(null);
    setSelectedPartnerFilter(nextIntegrationId);

    // Clear selected store if it belongs to a different partner
    if (
      nextIntegrationId &&
      createIntegrationId &&
      createIntegrationId.toLowerCase() !== nextIntegrationId
    ) {
      createForm.setValue("integration_id", "", { shouldDirty: true, shouldValidate: true });
      createForm.setValue("external_store_id", "", { shouldDirty: true, shouldValidate: true });
    }
  };

  const handleStoreCompositeChange = (compositeKey: string) => {
    setFormError(null);
    setLastErrorStatus(null);
    if (!compositeKey) {
      createForm.setValue("integration_id", "", { shouldDirty: true, shouldValidate: true });
      createForm.setValue("external_store_id", "", { shouldDirty: true, shouldValidate: true });
      return;
    }
    const matched = storeByScopeKey.get(compositeKey);
    if (!matched) {
      return;
    }
    // Keep Step 1 partner filter synced when power users select Step 2 directly
    setSelectedPartnerFilter(matched.integration_id.toLowerCase());
    createForm.setValue("integration_id", matched.integration_id, {
      shouldDirty: true,
      shouldValidate: true,
    });
    createForm.setValue("external_store_id", matched.external_store_id, {
      shouldDirty: true,
      shouldValidate: true,
    });
    createForm.clearErrors(["integration_id", "external_store_id"]);
  };

  const handleMatchMethodChange = (nextMethod: PartnerMatchMethod) => {
    if (nextMethod === createMatchMethod) {
      return;
    }
    setFormError(null);
    setLastErrorStatus(null);
    createForm.setValue("match_method", nextMethod, { shouldDirty: true });
    createForm.clearErrors(["external_item_id", "raw_item_name"]);
  };

  // WAI-ARIA Radio Group keyboard navigation: Arrow keys cycle with RTL support + Home/End + focus move
  const handleMatchMethodKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (isSubmitting) {
      return;
    }
    let nextMethod: PartnerMatchMethod | null = null;
    if (
      event.key === "ArrowLeft" ||
      event.key === "ArrowRight" ||
      event.key === "ArrowUp" ||
      event.key === "ArrowDown"
    ) {
      nextMethod = createMatchMethod === "EXTERNAL_ID" ? "NORMALIZED_NAME" : "EXTERNAL_ID";
    } else if (event.key === "Home") {
      nextMethod = "EXTERNAL_ID";
    } else if (event.key === "End") {
      nextMethod = "NORMALIZED_NAME";
    }

    if (nextMethod === null) {
      return;
    }

    event.preventDefault();
    handleMatchMethodChange(nextMethod);
    const targetRef =
      nextMethod === "EXTERNAL_ID" ? externalIdRadioRef : normalizedNameRadioRef;
    targetRef.current?.focus();
  };

  const handleCatalogItemSelectionChange = (normalizedMenuItemId: string) => {
    setFormError(null);
    setLastErrorStatus(null);
    createForm.setValue("menu_item_id", normalizedMenuItemId, {
      shouldDirty: true,
      shouldValidate: true,
    });
    createForm.clearErrors("menu_item_id");
  };

  const onCreateSubmit = async (values: PartnerMappingCreateFormValues) => {
    setFormError(null);
    setLastErrorStatus(null);

    const scopeKey = get_trusted_store_scope_key(values.integration_id, values.external_store_id);
    const resolvedStore = storeByScopeKey.get(scopeKey);
    if (!resolvedStore) {
      setFormError(
        "بيانات المتجر الموثوق المختار غير متاحة حالياً؛ يرجى إعادة تحميل المتاجر والتحقق من أهلية المتجر والفرع.",
      );
      focusFormErrorBanner();
      return;
    }
    if (!is_trusted_store_eligible_for_mapping(resolvedStore)) {
      setFormError(get_store_ineligibility_message_ar(resolvedStore));
      focusFormErrorBanner();
      return;
    }

    try {
      const payload = build_partner_mapping_create_payload({
        ...values,
        is_active: true,
      });
      const created = await createMutation.mutateAsync(payload);
      onSuccess(created);
    } catch (error) {
      const mapped = map_partner_mapping_error(error, "create");
      setLastErrorStatus(mapped.status);
      let firstErrorField: PartnerMappingFormFieldName | null = null;

      for (const [field, message] of Object.entries(mapped.fieldErrors)) {
        if (message) {
          const typedField = field as PartnerMappingFormFieldName;
          createForm.setError(typedField, { type: "server", message });
          if (firstErrorField === null) {
            firstErrorField = typedField;
          }
        }
      }

      if (firstErrorField === "integration_id" || firstErrorField === "external_store_id") {
        storeSelectRef.current?.focus();
      } else if (firstErrorField === "menu_item_id") {
        menuItemSelectRef.current?.focus();
      } else if (firstErrorField) {
        createForm.setFocus(firstErrorField);
      } else if (mapped.formError) {
        focusFormErrorBanner();
      }
      setFormError(mapped.formError);
    }
  };

  const handleLocateExistingScope = () => {
    if (!onLocateExistingMapping || !createIntegrationId || !createExternalStoreId) {
      return;
    }
    onLocateExistingMapping({
      integration_id: normalize_catalog_uuid(createIntegrationId),
      external_store_id: createExternalStoreId,
      match_method: createMatchMethod,
    });
  };

  const storeFieldError =
    createForm.formState.errors.integration_id?.message ??
    createForm.formState.errors.external_store_id?.message;
  const menuItemFieldError = createForm.formState.errors.menu_item_id?.message;
  const externalItemError = createForm.formState.errors.external_item_id?.message;
  const rawItemNameError = createForm.formState.errors.raw_item_name?.message;

  const canShowLocateAction =
    lastErrorStatus === 409 &&
    Boolean(onLocateExistingMapping) &&
    createIntegrationId !== "" &&
    createExternalStoreId !== "";

  return (
    <form
      id={formId}
      noValidate
      onSubmit={(event) => {
        void createForm.handleSubmit(onCreateSubmit, (fieldErrors) => {
          if (fieldErrors.integration_id || fieldErrors.external_store_id) {
            storeSelectRef.current?.focus();
          } else if (fieldErrors.external_item_id) {
            createForm.setFocus("external_item_id");
          } else if (fieldErrors.raw_item_name) {
            createForm.setFocus("raw_item_name");
          } else if (fieldErrors.menu_item_id) {
            menuItemSelectRef.current?.focus();
          }
        })(event);
      }}
      className="space-y-4"
    >
      {/* Form-Level API / Option A 409 Conflict Alert Banner */}
      {formError ? (
        <div
          ref={formErrorRef}
          tabIndex={-1}
          role="alert"
          className="space-y-2.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-danger-fg)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)]"
        >
          <div className="flex items-start gap-2.5">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <p className="m-0">{formError}</p>
          </div>
          {canShowLocateAction ? (
            <div className="flex justify-end">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={handleLocateExistingScope}
              >
                مراجعة الروابط القائمة لهذا المتجر
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* STEP 1 & 2: Delivery Partner + Trusted External Store */}
      <div className="space-y-3.5">
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 sm:items-start">
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <StepHeading step={1} title="شركة التوصيل" />
              {storesLoading ? (
                <span className="inline-flex items-center gap-1 text-xs text-[var(--color-text-muted)]">
                  <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                  جارٍ التحميل...
                </span>
              ) : null}
            </div>

            {storesError ? (
              <div
                role="alert"
                className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-3 text-xs text-[var(--color-status-danger-fg)] sm:col-span-2"
              >
                <span>تعذّر تحميل قائمة المتاجر الموثوقة.</span>
                {onRetryStores ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={storesLoading}
                    onClick={onRetryStores}
                  >
                    <RefreshCw
                      className={storesLoading ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"}
                      aria-hidden="true"
                    />
                    إعادة المحاولة
                  </Button>
                ) : null}
              </div>
            ) : (
              <div>
                <Label htmlFor={`${formId}-partner`} className="sr-only">
                  شركة التوصيل
                </Label>
                <Select
                  id={`${formId}-partner`}
                  value={selectedPartnerFilter}
                  disabled={isSubmitting || (storesLoading && stores.length === 0)}
                  onChange={(event) => handlePartnerFilterChange(event.target.value)}
                >
                  <option value="">جميع شركات التوصيل</option>
                  {partnerOptions.map((partner) => (
                    <option key={partner.integrationId} value={partner.integrationId}>
                      {partner.sourceName} ({partner.sourceCode})
                      {!partner.integrationIsActive ? " — التكامل غير نشط" : ""}
                    </option>
                  ))}
                </Select>
              </div>
            )}
          </div>

          {/* STEP 2: Trusted Store Selector (composite identity preserved) */}
          {!storesError ? (
            <div className="space-y-1.5">
              <StepHeading step={2} title="المتجر الخارجي" />
              <div className="space-y-1">
                <Label htmlFor={`${formId}-store`} className="sr-only">
                  المتجر الموثوق
                </Label>
                <Select
                  ref={storeSelectRef}
                  id={`${formId}-store`}
                  value={selectedCreateStoreKey}
                  disabled={isSubmitting || (storesLoading && stores.length === 0)}
                  aria-invalid={Boolean(storeFieldError)}
                  aria-describedby={storeFieldError ? `${formId}-store-error` : undefined}
                  onChange={(event) => handleStoreCompositeChange(event.target.value)}
                >
                  <option value="">
                    {storesLoading && stores.length === 0
                      ? "جارٍ تحميل المتاجر الموثوقة..."
                      : "اختر متجراً موثوقاً مؤهلاً..."}
                  </option>
                  {filteredStores.map((store) => {
                    const scopeKey = get_trusted_store_scope_key(
                      store.integration_id,
                      store.external_store_id,
                    );
                    const isEligible = is_trusted_store_eligible_for_mapping(store);
                    const statusSuffix = !isEligible
                      ? " [غير مؤهل: المتجر أو الفرع غير نشط]"
                      : !store.integration_is_active
                        ? " [التكامل غير نشط — معلوماتي]"
                        : "";

                    return (
                      <option key={scopeKey} value={scopeKey} disabled={!isEligible}>
                        {store.source_name} ({store.source_code}) — {store.branch_name} (
                        {store.branch_code}) — {store.external_store_id}
                        {statusSuffix}
                      </option>
                    );
                  })}
                </Select>
                {storeFieldError ? (
                  <p
                    id={`${formId}-store-error`}
                    role="alert"
                    className="m-0 text-xs text-[var(--color-status-danger-fg)]"
                  >
                    {storeFieldError}
                  </p>
                ) : null}
              </div>
            </div>
          ) : null}
        </div>

        {!storesLoading && !storesError && stores.length === 0 ? (
          <div
            role="note"
            className="flex items-start gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-2.5 text-xs text-[var(--color-status-warning-fg)]"
          >
            <Store className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <p className="m-0">
              لا توجد متاجر موثوقة مسجّلة لهذا المطعم حالياً، لذا لا يمكن إنشاء ربط جديد.
            </p>
          </div>
        ) : !storesLoading && !storesError && stores.length > 0 && eligibleStoresCount === 0 ? (
          <div
            role="note"
            className="flex items-start gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-2.5 text-xs text-[var(--color-status-warning-fg)]"
          >
            <Ban className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <p className="m-0">
              لا توجد متاجر موثوقة مؤهلة للإنشاء حالياً؛ يجب أن يكون المتجر والفرع نشطَين معاً.
            </p>
          </div>
        ) : null}

        {/* STEP 3: Auto-Resolved Linked Branch & Eligibility */}
        <div className="space-y-1.5 border-t border-[var(--color-border-subtle)] pt-3">
          <StepHeading step={3} title="الفرع المرتبط" />
          {selectedCreateStore ? (
            <div className="space-y-2 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)]/40 px-3 py-2.5">
                <div className="flex items-center gap-2 text-[var(--color-text-primary)]">
                  <Building2
                    className="h-4 w-4 shrink-0 text-[var(--color-text-muted)]"
                    aria-hidden="true"
                  />
                  <span className="font-semibold">{selectedCreateStore.branch_name}</span>
                  <span className="ltr-isolate font-mono text-[var(--color-text-muted)]">
                    ({selectedCreateStore.branch_code})
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge variant={selectedCreateStore.is_active ? "success" : "neutral"} dot>
                    المتجر: {selectedCreateStore.is_active ? "نشط" : "غير نشط"}
                  </Badge>
                  <Badge variant={selectedCreateStore.branch_is_active ? "success" : "warning"} dot>
                    الفرع: {selectedCreateStore.branch_is_active ? "نشط" : "غير نشط"}
                  </Badge>
                </div>
              </div>

              {isSelectedCreateStoreEligible && !selectedCreateStore.integration_is_active ? (
                <p
                  role="note"
                  className="m-0 flex items-start gap-1.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-info-border)] bg-[var(--color-status-info-bg)] p-2.5 text-xs leading-relaxed text-[var(--color-status-info-fg)]"
                >
                  <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>
                    التكامل غير نشط حالياً (معلومة تشغيلية فقط) — لن يمنع إنشاء الربط ما دام
                    المتجر والفرع نشطَين.
                  </span>
                </p>
              ) : isSelectedCreateStoreIneligible ? (
                <p
                  role="alert"
                  className="m-0 flex items-start gap-1.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-2.5 text-xs leading-relaxed text-[var(--color-status-warning-fg)]"
                >
                  <Ban className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{get_store_ineligibility_message_ar(selectedCreateStore)}</span>
                </p>
              ) : null}
            </div>
          ) : (
            <p className="m-0 text-xs text-[var(--color-text-muted)]">
              سيظهر فرع المطعم المرتبط تلقائياً بعد اختيار المتجر الخارجي.
            </p>
          )}
        </div>
      </div>

      {/* STEP 4: Canonical Catalog Item Picker */}
      <div className="space-y-2 border-t border-[var(--color-border-subtle)] pt-3">
        <StepHeading step={4} title="الصنف الموحد" />
        <PartnerMappingCatalogItemPicker
          formId={formId}
          enabled={true}
          value={createMenuItemId}
          onChange={handleCatalogItemSelectionChange}
          disabled={isSubmitting}
          error={menuItemFieldError}
          placeholderOptionLabel="اختر صنفاً من الكتالوج الموحّد..."
          selectRef={menuItemSelectRef}
        />
      </div>

      {/* STEP 5: Match Method & Strictly Required Dependent Key */}
      <div className="space-y-2.5 border-t border-[var(--color-border-subtle)] pt-3">
        <StepHeading step={5} title="طريقة المطابقة وقيمة المفتاح" />

        <fieldset className="space-y-2 border-0 p-0">
          <legend className="sr-only">اختيار طريقة المطابقة</legend>
          <div
            role="radiogroup"
            aria-label="اختيار طريقة المطابقة"
            className="grid grid-cols-1 gap-2 sm:grid-cols-2"
          >
            <button
              ref={externalIdRadioRef}
              type="button"
              role="radio"
              aria-checked={createMatchMethod === "EXTERNAL_ID"}
              tabIndex={createMatchMethod === "EXTERNAL_ID" ? 0 : -1}
              disabled={isSubmitting}
              onClick={() => handleMatchMethodChange("EXTERNAL_ID")}
              onKeyDown={handleMatchMethodKeyDown}
              className={cn(
                "flex items-start gap-2.5 rounded-[var(--primitive-radius-md)] border p-3 text-start transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer",
                createMatchMethod === "EXTERNAL_ID"
                  ? "border-[var(--color-action-primary)] bg-[var(--color-bg-brand-subtle)] text-[var(--color-text-primary)]"
                  : "border-[var(--color-border-control)] bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-canvas)]",
              )}
            >
              <Hash
                className="mt-0.5 h-4 w-4 shrink-0 text-[var(--color-text-brand)]"
                aria-hidden="true"
              />
              <span className="space-y-0.5">
                <span className="block text-xs font-semibold text-[var(--color-text-primary)]">
                  معرّف خارجي (EXTERNAL_ID)
                </span>
                <span className="block text-xs leading-relaxed text-[var(--color-text-secondary)]">
                  مطابقة بالمعرّف الدقيق للصنف لدى الشريك.
                </span>
              </span>
            </button>

            <button
              ref={normalizedNameRadioRef}
              type="button"
              role="radio"
              aria-checked={createMatchMethod === "NORMALIZED_NAME"}
              tabIndex={createMatchMethod === "NORMALIZED_NAME" ? 0 : -1}
              disabled={isSubmitting}
              onClick={() => handleMatchMethodChange("NORMALIZED_NAME")}
              onKeyDown={handleMatchMethodKeyDown}
              className={cn(
                "flex items-start gap-2.5 rounded-[var(--primitive-radius-md)] border p-3 text-start transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer",
                createMatchMethod === "NORMALIZED_NAME"
                  ? "border-[var(--color-action-primary)] bg-[var(--color-bg-brand-subtle)] text-[var(--color-text-primary)]"
                  : "border-[var(--color-border-control)] bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-canvas)]",
              )}
            >
              <Type
                className="mt-0.5 h-4 w-4 shrink-0 text-[var(--color-text-brand)]"
                aria-hidden="true"
              />
              <span className="space-y-0.5">
                <span className="block text-xs font-semibold text-[var(--color-text-primary)]">
                  اسم مطبّع (NORMALIZED_NAME)
                </span>
                <span className="block text-xs leading-relaxed text-[var(--color-text-secondary)]">
                  يُرسَل اسم الصنف الخام ويتولى الخادم توليد المفتاح.
                </span>
              </span>
            </button>
          </div>
        </fieldset>

        {/* Render STRICTLY the single input matching `createMatchMethod` */}
        {createMatchMethod === "EXTERNAL_ID" ? (
          <div className="space-y-1.5">
            <Label htmlFor={`${formId}-external-item-id`}>
              معرّف الصنف الخارجي لدى الشريك{" "}
              <span className="text-[var(--color-status-danger-fg)]" aria-hidden="true">
                *
              </span>
            </Label>
            <Input
              id={`${formId}-external-item-id`}
              type="text"
              dir="ltr"
              autoComplete="off"
              placeholder="0042-BRG"
              className="font-mono text-left"
              disabled={isSubmitting}
              aria-invalid={Boolean(externalItemError)}
              aria-describedby={
                externalItemError
                  ? `${formId}-external-item-id-error`
                  : `${formId}-external-item-id-hint`
              }
              {...createForm.register("external_item_id")}
            />
            {externalItemError ? (
              <p
                id={`${formId}-external-item-id-error`}
                role="alert"
                className="m-0 text-xs text-[var(--color-status-danger-fg)]"
              >
                {externalItemError}
              </p>
            ) : (
              <p
                id={`${formId}-external-item-id-hint`}
                className="m-0 text-xs leading-relaxed text-[var(--color-text-muted)]"
              >
                يحفظ الأصفار البادئة وحالة الأحرف كما هي (الحد الأقصى{" "}
                {MAX_EXTERNAL_ITEM_ID_LENGTH} حرفاً).
              </p>
            )}
          </div>
        ) : (
          <div className="space-y-1.5">
            <Label htmlFor={`${formId}-raw-item-name`}>
              اسم الصنف الخام لدى الشريك{" "}
              <span className="text-[var(--color-status-danger-fg)]" aria-hidden="true">
                *
              </span>
            </Label>
            <Input
              id={`${formId}-raw-item-name`}
              type="text"
              dir="rtl"
              autoComplete="off"
              placeholder="مثال: برجر لحم كلاسيك"
              disabled={isSubmitting}
              aria-invalid={Boolean(rawItemNameError)}
              aria-describedby={
                rawItemNameError
                  ? `${formId}-raw-item-name-error`
                  : `${formId}-raw-item-name-hint`
              }
              {...createForm.register("raw_item_name")}
            />
            {rawItemNameError ? (
              <p
                id={`${formId}-raw-item-name-error`}
                role="alert"
                className="m-0 text-xs text-[var(--color-status-danger-fg)]"
              >
                {rawItemNameError}
              </p>
            ) : (
              <p
                id={`${formId}-raw-item-name-hint`}
                className="m-0 text-xs leading-relaxed text-[var(--color-text-muted)]"
              >
                يُرسل كما أدخلته دون تعديل عربي تلقائي (الحد الأقصى{" "}
                {MAX_RAW_ITEM_NAME_INPUT_LENGTH} حرفاً، و{MAX_NORMALIZED_NAME_KEY_LENGTH} بعد
                إزالة المسافات الزائدة).
              </p>
            )}
          </div>
        )}
      </div>
    </form>
  );
}
