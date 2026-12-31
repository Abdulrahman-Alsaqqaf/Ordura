import { zodResolver } from "@hookform/resolvers/zod";
import { AlertCircle, AlertTriangle, BookOpen } from "lucide-react";
import { useEffect, useId, useMemo, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import type { MenuItemDTO, UnlinkedOrderItemDTO } from "@/api/api_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ModalDialog } from "@/components/ui/modal_dialog";
import {
  build_catalog_create_payload,
  build_catalog_update_payload,
  type CatalogFormFieldName,
  catalog_item_form_schema,
  type CatalogItemFormValues,
  DEFAULT_CATALOG_ITEM_FORM_VALUES,
  map_catalog_mutation_error,
  menu_item_to_form_values,
} from "@/features/catalog/catalog_item_schema";
import {
  use_create_catalog_item_mutation,
  use_update_catalog_item_mutation,
} from "@/features/catalog/use_catalog_queries";
import { link_error_ar, suggest_item_code, use_delivery_apps, use_link_item } from "@/features/catalog/item_links";
import { use_catalog_s5_mutations } from "@/features/catalog/use_catalog_s5_queries";
import { parse_price_input } from "@/features/catalog/price_input";

export interface CatalogItemFormDialogProps {
  readonly open: boolean;
  readonly mode: "create" | "edit";
  readonly item?: MenuItemDTO | null;
  readonly currentPageCategories?: readonly string[];
  readonly onOpenChange: (open: boolean) => void;
  /** Create only: a dish an app already sells, to be added here and linked to that app. */
  readonly soldInApp?: UnlinkedOrderItemDTO | null;
  /** `problem` says what is left to do when the dish was saved but a later step failed. */
  readonly onSuccess: (savedItem: MenuItemDTO, mode: "create" | "edit", problem?: string) => void;
}

/**
 * Simplified Create/Edit Catalog Item dialog (`F5.3.2-R1`).
 * - Flat layout without redundant fieldsets or required/optional badges.
 * - `is_active` toggle shown only when editing; new items are created active by default.
 * - Preserves all Contract v2.3.0 validation, diff-only PATCH, error mapping, and discard guard.
 */
export function CatalogItemFormDialog({
  open,
  mode,
  item = null,
  currentPageCategories = [],
  soldInApp = null,
  onOpenChange,
  onSuccess,
}: CatalogItemFormDialogProps) {
  const updatePricing = use_catalog_s5_mutations().updatePricing;
  const formId = useId();
  const datalistId = useId();

  const createMutation = use_create_catalog_item_mutation();
  const updateMutation = use_update_catalog_item_mutation();
  const linkMutation = use_link_item();
  const [finishing, setFinishing] = useState(false);
  const isSubmitting = createMutation.isPending || updateMutation.isPending || finishing;

  const { apps } = use_delivery_apps(open && mode === "create");
  const [priceInput, setPriceInput] = useState("");
  const [priceError, setPriceError] = useState<string | null>(null);
  const [skippedApps, setSkippedApps] = useState<ReadonlySet<string>>(new Set());
  const price = parse_price_input(priceInput);

  const [formError, setFormError] = useState<string | null>(null);
  const [confirmDiscardOpen, setConfirmDiscardOpen] = useState(false);

  const targetItemId = mode === "edit" ? (item?.id ?? null) : null;
  const [baselineItem, setBaselineItem] = useState<MenuItemDTO | null>(() =>
    open && mode === "edit" ? item : null,
  );
  const activeEditItem = mode === "edit" ? (baselineItem ?? item) : null;

  const initialValues = useMemo<CatalogItemFormValues>(
    () =>
      mode === "edit" && activeEditItem
        ? menu_item_to_form_values(activeEditItem)
        : DEFAULT_CATALOG_ITEM_FORM_VALUES,
    [mode, activeEditItem],
  );

  const {
    register,
    control,
    handleSubmit,
    reset,
    getValues,
    setValue,
    setError,
    setFocus,
    formState: { errors, isDirty },
  } = useForm<CatalogItemFormValues>({
    resolver: zodResolver(catalog_item_form_schema),
    defaultValues: initialValues,
  });

  // F3.3-MIN-1: Reset form ONLY when the dialog transitions open or switches mode/item identity.
  useEffect(() => {
    if (!open) {
      setBaselineItem(null);
      return;
    }
    const nextBaseline = mode === "edit" ? item : null;
    setBaselineItem(nextBaseline);
    reset(
      nextBaseline
        ? menu_item_to_form_values(nextBaseline)
        : { ...DEFAULT_CATALOG_ITEM_FORM_VALUES, canonical_name_ar: soldInApp?.item_name ?? "" },
    );
    setPriceInput(soldInApp ? String(Number(soldInApp.unit_price)) : "");
    setPriceError(null);
    setSkippedApps(new Set());
    setFormError(null);
    setConfirmDiscardOpen(false);
  }, [open, mode, targetItemId, reset]);

  const watchedValues = useWatch({ control }) as CatalogItemFormValues;

  const pendingUpdatePayload = useMemo(() => {
    if (mode !== "edit" || !activeEditItem) {
      return null;
    }
    return build_catalog_update_payload(activeEditItem, {
      internal_sku: watchedValues.internal_sku ?? initialValues.internal_sku,
      canonical_name_ar: watchedValues.canonical_name_ar ?? initialValues.canonical_name_ar,
      canonical_name_en: watchedValues.canonical_name_en ?? initialValues.canonical_name_en,
      category: watchedValues.category ?? initialValues.category,
      is_active: watchedValues.is_active ?? initialValues.is_active,
    });
  }, [mode, activeEditItem, watchedValues, initialValues]);

  const hasUnsavedChanges = mode === "edit" ? pendingUpdatePayload !== null : isDirty || priceInput !== "";
  const submitDisabled = isSubmitting || (mode === "edit" && pendingUpdatePayload === null);

  const handleDialogOpenChange = (nextOpen: boolean) => {
    if (nextOpen) {
      onOpenChange(true);
      return;
    }
    if (isSubmitting) {
      return;
    }
    if (hasUnsavedChanges) {
      setConfirmDiscardOpen(true);
      return;
    }
    onOpenChange(false);
  };

  const handleConfirmDiscard = () => {
    setConfirmDiscardOpen(false);
    onOpenChange(false);
  };

  /**
   * Links first and the price last: saving the price is what sends the dish to its linked apps.
   * The dish is already saved here, so a failure is reported as work left to do.
   */
  const finish_new_item = async (created: MenuItemDTO, newPrice: string): Promise<string | undefined> => {
    const problems: string[] = [];
    for (const app of apps.filter((entry) => !skippedApps.has(entry.integrationId))) {
      const sold = soldInApp?.integration_id === app.integrationId ? soldInApp : null;
      try {
        await linkMutation.mutateAsync({
          itemId: created.id,
          stores: app.stores,
          appItemId: sold ? (sold.external_item_id ?? null) : created.internal_sku,
          appItemName: sold?.item_name ?? created.canonical_name_ar,
          sendToApp: false,
        });
      } catch (error) {
        problems.push(`لم يُربط في ${app.name}: ${link_error_ar(error)}`);
      }
    }
    try {
      await updatePricing.mutateAsync({ id: created.id, payload: { base_price: newPrice } });
    } catch {
      problems.push("لم يُحفظ السعر. حدّده من صفحة الأسعار.");
    }
    return problems.length ? problems.join(" ") : undefined;
  };

  const onSubmit = async (values: CatalogItemFormValues) => {
    setFormError(null);

    try {
      if (mode === "create") {
        const payload = build_catalog_create_payload(values);
        const created = await createMutation.mutateAsync(payload);
        let problem: string | undefined;
        if (price) {
          setFinishing(true);
          problem = await finish_new_item(created, price);
          setFinishing(false);
        }
        setConfirmDiscardOpen(false);
        onOpenChange(false);
        onSuccess(created, "create", problem);
        return;
      }

      if (!activeEditItem) {
        return;
      }

      const diffPayload = build_catalog_update_payload(activeEditItem, values);
      if (!diffPayload) {
        setFormError("لم يتم إجراء أي تعديل على بيانات الصنف لحفظه.");
        return;
      }

      const updated = await updateMutation.mutateAsync({
        menuItemId: activeEditItem.id,
        payload: diffPayload,
      });
      setConfirmDiscardOpen(false);
      onOpenChange(false);
      onSuccess(updated, "edit");
    } catch (error) {
      const mapped = map_catalog_mutation_error(error);
      let firstErrorField: CatalogFormFieldName | null = null;

      for (const [field, message] of Object.entries(mapped.fieldErrors)) {
        if (message) {
          const typedField = field as CatalogFormFieldName;
          setError(typedField, { type: "server", message });
          if (firstErrorField === null) {
            firstErrorField = typedField;
          }
        }
      }

      if (firstErrorField) {
        setFocus(firstErrorField);
      }

      setFormError(mapped.formError);
    }
  };

  const titleAr = mode === "create" ? "إضافة صنف جديد" : "تعديل بيانات الصنف";
  const descriptionAr =
    mode === "create"
      ? "اكتب اسمه وسعره، واختر التطبيقات التي يُباع فيها."
      : "عدّل الحقول المطلوبة ثم احفظ التغييرات.";

  return (
    <>
      <ModalDialog
        open={open}
        onOpenChange={handleDialogOpenChange}
        title={titleAr}
        description={descriptionAr}
        headerIcon={<BookOpen className="h-5 w-5" aria-hidden="true" />}
        preventClose={isSubmitting}
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={isSubmitting}
              onClick={() => handleDialogOpenChange(false)}
            >
              إلغاء
            </Button>
            <Button
              type="submit"
              form={formId}
              variant="primary"
              size="sm"
              isLoading={isSubmitting}
              disabled={submitDisabled}
            >
              {isSubmitting
                ? "جارٍ الحفظ..."
                : mode === "create"
                  ? "حفظ الصنف"
                  : "حفظ التعديلات"}
            </Button>
          </>
        }
      >
        <form
          id={formId}
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            if (mode === "create") {
              if (priceInput.trim() && !price) {
                setPriceError("اكتب السعر رقمًا أكبر من صفر.");
                return;
              }
              if (!getValues("internal_sku").trim()) {
                setValue("internal_sku", suggest_item_code(getValues("canonical_name_en")));
              }
            }
            void handleSubmit(onSubmit)(event);
          }}
          className="space-y-4"
        >
          {formError ? (
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-danger-fg)]"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <p className="m-0">{formError}</p>
            </div>
          ) : null}

          {/* 1. Arabic name */}
          <div className="space-y-1.5">
            <Label htmlFor={`${formId}-name-ar`}>
              اسم الصنف بالعربية{" "}
              <span className="text-[var(--color-status-danger-fg)]" aria-hidden="true">
                *
              </span>
            </Label>
            <Input
              id={`${formId}-name-ar`}
              type="text"
              dir="rtl"
              placeholder="مثال: برجر لحم كلاسيك"
              disabled={isSubmitting}
              aria-invalid={Boolean(errors.canonical_name_ar)}
              aria-describedby={errors.canonical_name_ar ? `${formId}-name-ar-error` : undefined}
              {...register("canonical_name_ar")}
            />
            {errors.canonical_name_ar ? (
              <p
                id={`${formId}-name-ar-error`}
                role="alert"
                className="m-0 text-xs text-[var(--color-status-danger-fg)]"
              >
                {errors.canonical_name_ar.message}
              </p>
            ) : null}
          </div>

          {mode === "create" ? (
            <div className="space-y-3">
              <div className="space-y-1.5">
                <Label htmlFor={`${formId}-price`}>السعر بالريال</Label>
                <Input
                  id={`${formId}-price`}
                  inputMode="decimal"
                  autoComplete="off"
                  placeholder="1500"
                  value={priceInput}
                  disabled={isSubmitting}
                  aria-invalid={Boolean(priceError)}
                  aria-describedby={`${formId}-price-hint`}
                  onChange={(event) => {
                    setPriceInput(event.target.value);
                    setPriceError(null);
                  }}
                />
                <p
                  id={`${formId}-price-hint`}
                  role={priceError ? "alert" : undefined}
                  className={
                    priceError
                      ? "m-0 text-xs text-[var(--color-status-danger-fg)]"
                      : "m-0 text-xs text-[var(--color-text-muted)]"
                  }
                >
                  {priceError ?? (price ? "سعر واحد لكل التطبيقات. تستطيع تغييره لكل تطبيق من صفحة الأسعار." : "بلا سعر يُحفظ الصنف هنا فقط ولا يصل إلى التطبيقات.")}
                </p>
              </div>
              {price && apps.length ? (
                <fieldset className="animate-ordura-panel m-0 border-0 p-0" disabled={isSubmitting}>
                  <legend className="mb-1.5 p-0 text-sm font-medium text-[var(--color-text-primary)]">
                    يُباع في
                  </legend>
                  <div className="grid gap-2 sm:grid-cols-2">
                    {apps.map((app) => (
                      <label
                        key={app.integrationId}
                        className="flex cursor-pointer items-center gap-2.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-default)] px-3 py-2 text-sm font-semibold transition-colors has-checked:border-[var(--color-action-primary)] has-checked:bg-[var(--color-bg-brand-subtle)]"
                      >
                        <input
                          type="checkbox"
                          checked={!skippedApps.has(app.integrationId)}
                          onChange={(event) => {
                            const next = new Set(skippedApps);
                            if (event.target.checked) next.delete(app.integrationId);
                            else next.add(app.integrationId);
                            setSkippedApps(next);
                          }}
                          className="size-4 accent-[var(--color-action-primary)]"
                        />
                        <PartnerMonogram code={app.code} size="sm" />
                        {app.name}
                      </label>
                    ))}
                  </div>
                </fieldset>
              ) : null}
            </div>
          ) : null}

          {/* 2. English name (optional) */}
          <div className="space-y-1.5">
            <Label htmlFor={`${formId}-name-en`}>اسم الصنف بالإنجليزية</Label>
            <Input
              id={`${formId}-name-en`}
              type="text"
              dir="ltr"
              placeholder="Classic Beef Burger"
              className="text-left"
              disabled={isSubmitting}
              aria-invalid={Boolean(errors.canonical_name_en)}
              aria-describedby={errors.canonical_name_en ? `${formId}-name-en-error` : undefined}
              {...register("canonical_name_en")}
            />
            {errors.canonical_name_en ? (
              <p
                id={`${formId}-name-en-error`}
                role="alert"
                className="m-0 text-xs text-[var(--color-status-danger-fg)]"
              >
                {errors.canonical_name_en.message}
              </p>
            ) : null}
          </div>

          {/* 3. Internal SKU */}
          <div className="space-y-1.5">
            <Label htmlFor={`${formId}-sku`}>
              رمز الصنف
              {mode === "edit" ? (
                <span className="text-[var(--color-status-danger-fg)]" aria-hidden="true">
                  {" *"}
                </span>
              ) : null}
            </Label>
            <Input
              id={`${formId}-sku`}
              type="text"
              dir="ltr"
              autoComplete="off"
              placeholder="SKU-BRG-001"
              className="font-mono text-left"
              disabled={isSubmitting}
              aria-invalid={Boolean(errors.internal_sku)}
              aria-describedby={errors.internal_sku ? `${formId}-sku-error` : `${formId}-sku-hint`}
              {...register("internal_sku")}
            />
            {errors.internal_sku ? (
              <p
                id={`${formId}-sku-error`}
                role="alert"
                className="m-0 text-xs text-[var(--color-status-danger-fg)]"
              >
                {errors.internal_sku.message}
              </p>
            ) : (
              <p
                id={`${formId}-sku-hint`}
                className="m-0 text-xs text-[var(--color-text-muted)]"
              >
                {mode === "create"
                  ? "اختياري. اتركه فارغًا وننشئ له رمزًا."
                  : "لا يتكرر بين أصناف المطعم."}
              </p>
            )}
          </div>

          {/* 4. Category (optional) */}
          <div className="space-y-1.5">
            <Label htmlFor={`${formId}-category`}>التصنيف</Label>
            <Input
              id={`${formId}-category`}
              type="text"
              dir="rtl"
              list={currentPageCategories.length > 0 ? datalistId : undefined}
              placeholder="مثال: البرجر"
              disabled={isSubmitting}
              aria-invalid={Boolean(errors.category)}
              aria-describedby={errors.category ? `${formId}-category-error` : undefined}
              {...register("category")}
            />
            {currentPageCategories.length > 0 ? (
              <datalist id={datalistId}>
                {currentPageCategories.map((cat) => (
                  <option key={cat} value={cat} />
                ))}
              </datalist>
            ) : null}
            {errors.category ? (
              <p
                id={`${formId}-category-error`}
                role="alert"
                className="m-0 text-xs text-[var(--color-status-danger-fg)]"
              >
                {errors.category.message}
              </p>
            ) : null}
          </div>

          {/* 5. Status toggle — shown only during Edit */}
          {mode === "edit" ? (
            <label
              htmlFor={`${formId}-is-active`}
              className="flex cursor-pointer items-center gap-2.5 border-t border-[var(--color-border-subtle)] pt-3.5 text-sm"
            >
              <input
                id={`${formId}-is-active`}
                type="checkbox"
                disabled={isSubmitting}
                className="h-4 w-4 rounded border-[var(--color-border-control)] accent-[var(--color-action-primary)]"
                {...register("is_active")}
              />
              <span className="font-medium text-[var(--color-text-primary)]">
                الصنف نشط
              </span>
            </label>
          ) : null}
        </form>
      </ModalDialog>

      {/* Nested Radix Dialog for unsaved-changes confirmation */}
      <ModalDialog
        open={confirmDiscardOpen}
        onOpenChange={setConfirmDiscardOpen}
        title="تجاهل التغييرات غير المحفوظة؟"
        description="لديك تعديلات لم تُحفظ بعد في نموذج الصنف."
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
