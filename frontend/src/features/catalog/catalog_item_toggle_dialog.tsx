import { AlertCircle, Power } from "lucide-react";
import { useEffect, useState } from "react";
import type { MenuItemDTO } from "@/api/api_types";
import { Button } from "@/components/ui/button";
import { ModalDialog } from "@/components/ui/modal_dialog";
import { map_catalog_mutation_error } from "@/features/catalog/catalog_item_schema";
import { use_update_catalog_item_mutation } from "@/features/catalog/use_catalog_queries";

export interface CatalogItemToggleDialogProps {
  readonly item: MenuItemDTO | null;
  readonly onOpenChange: (open: boolean) => void;
  readonly onSuccess: (updatedItem: MenuItemDTO) => void;
}

export function CatalogItemToggleDialog({
  item,
  onOpenChange,
  onSuccess,
}: CatalogItemToggleDialogProps) {
  const updateMutation = use_update_catalog_item_mutation();
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useEffect(() => {
    if (item !== null) {
      setErrorMessage(null);
    }
  }, [item]);

  const isOpen = item !== null;
  const isDeactivating = item?.is_active ?? false;
  const isSubmitting = updateMutation.isPending;

  const handleConfirm = async () => {
    if (!item) {
      return;
    }
    setErrorMessage(null);

    try {
      const updated = await updateMutation.mutateAsync({
        menuItemId: item.id,
        payload: { is_active: !item.is_active },
      });
      onOpenChange(false);
      onSuccess(updated);
    } catch (error) {
      const mapped = map_catalog_mutation_error(error);
      setErrorMessage(
        mapped.formError ??
          Object.values(mapped.fieldErrors)[0] ??
          "تعذّر تحديث حالة الصنف. يرجى إعادة المحاولة.",
      );
    }
  };

  const titleAr = isDeactivating ? "تأكيد إيقاف الصنف" : "تأكيد تفعيل الصنف";
  const descriptionAr = isDeactivating
    ? "سيُحوَّل الصنف إلى غير نشط دون حذفه من الكتالوج."
    : "سيعود الصنف إلى الحالة النشطة ضمن أصناف الكتالوج.";

  return (
    <ModalDialog
      open={isOpen}
      onOpenChange={onOpenChange}
      title={titleAr}
      description={descriptionAr}
      headerIcon={<Power className="h-5 w-5" aria-hidden="true" />}
      preventClose={isSubmitting}
      maxWidthClassName="max-w-md"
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
            isLoading={isSubmitting}
            disabled={isSubmitting}
            onClick={() => {
              void handleConfirm();
            }}
          >
            {isSubmitting
              ? "جارٍ التحديث..."
              : isDeactivating
                ? "تأكيد الإيقاف"
                : "تأكيد التفعيل"}
          </Button>
        </>
      }
    >
      {item ? (
        <div className="space-y-3">
          {errorMessage ? (
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-danger-fg)]"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <p className="m-0">{errorMessage}</p>
            </div>
          ) : null}

          <div className="space-y-1 text-sm">
            <p className="m-0 font-semibold text-[var(--color-text-primary)]">
              {item.canonical_name_ar}
            </p>
            <p className="m-0 text-xs text-[var(--color-text-muted)]">
              SKU:{" "}
              <span className="ltr-isolate font-mono font-semibold text-[var(--color-text-secondary)]">
                {item.internal_sku}
              </span>
            </p>
          </div>

          {isDeactivating ? (
            <p className="m-0 text-xs leading-relaxed text-[var(--color-text-secondary)]">
              إيقاف الصنف لا يحذفه ويحافظ على سجل الطلبات التاريخية؛ يمكنك إعادة تفعيله في أي وقت.
            </p>
          ) : null}
        </div>
      ) : null}
    </ModalDialog>
  );
}
