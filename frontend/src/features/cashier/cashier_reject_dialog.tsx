import { AlertTriangle } from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { ModalDialog } from "@/components/ui/modal_dialog";
import { Textarea } from "@/components/ui/textarea";
import type { OpsActionSpec } from "@/features/cashier/order_ops_constants";

export interface CashierReasonDialogProps {
  readonly open: boolean;
  readonly action: OpsActionSpec | null;
  readonly externalOrderId: string;
  readonly isSubmitting: boolean;
  readonly serverError: string | null;
  readonly onCancel: () => void;
  readonly onConfirm: (reason: string) => void;
}

const MAX_REASON_LENGTH = 500;

const PRESET_REASONS_AR: readonly string[] = [
  "نفاد أحد الأصناف المطلوبة",
  "ضغط مرتفع في المطبخ حالياً",
  "تعذّر التجهيز قبل انتهاء الوقت",
  "طلب مكرر أو بيانات غير مكتملة",
  "إغلاق مؤقت للفرع أو عطل تشغيلي",
];

export function CashierReasonDialog({
  open,
  action,
  externalOrderId,
  isSubmitting,
  serverError,
  onCancel,
  onConfirm,
}: CashierReasonDialogProps) {
  const [reason, setReason] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setReason("");
      setLocalError(null);
    }
  }, [open, action?.targetStatus]);

  const handleSubmit = () => {
    const trimmed = reason.trim();
    if (!trimmed) {
      setLocalError("يجب إدخال سبب واضح قبل تأكيد الإجراء.");
      return;
    }
    setLocalError(null);
    onConfirm(trimmed);
  };

  const displayError = localError ?? serverError;

  return (
    <ModalDialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) {
          onCancel();
        }
      }}
      title={action?.dialogTitleAr ?? action?.labelAr ?? "تأكيد الإجراء"}
      description={
        action?.dialogDescriptionAr ??
        "يُرجى كتابة سبب واضح لتوثيق هذا القرار في السجل الزمني."
      }
      headerIcon={<AlertTriangle className="h-5 w-5" aria-hidden="true" />}
      preventClose={isSubmitting}
      footer={
        <>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={isSubmitting}
            onClick={onCancel}
          >
            إلغاء
          </Button>
          <Button
            type="button"
            variant="destructive"
            size="sm"
            isLoading={isSubmitting}
            onClick={handleSubmit}
          >
            تأكيد {action?.labelAr ?? "الإجراء"}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <p className="m-0 text-xs text-[var(--color-text-secondary)]">
          رقم الطلب:{" "}
          <span className="ltr-isolate font-mono font-bold text-[var(--color-text-primary)]">
            {externalOrderId}
          </span>
        </p>

        <div className="space-y-1.5">
          <Label htmlFor="cashier-reason-preset">أسباب جاهزة (اختياري)</Label>
          <div className="flex flex-wrap gap-1.5">
            {PRESET_REASONS_AR.map((preset) => (
              <button
                key={preset}
                type="button"
                disabled={isSubmitting}
                onClick={() => {
                  setReason(preset);
                  if (localError) {
                    setLocalError(null);
                  }
                }}
                className="rounded-full border border-[var(--color-border-default)] bg-[var(--color-bg-subtle)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-brand-subtle)] cursor-pointer"
              >
                {preset}
              </button>
            ))}
          </div>
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="cashier-reason-input">السبب (إلزامي)</Label>
          <Textarea
            id="cashier-reason-input"
            value={reason}
            maxLength={MAX_REASON_LENGTH}
            rows={3}
            disabled={isSubmitting}
            autoFocus
            placeholder="مثال: نفاد الصنف الأساسي، أو عطل طارئ بالمطبخ..."
            onChange={(event) => {
              setReason(event.target.value);
              if (localError) {
                setLocalError(null);
              }
            }}
            aria-invalid={displayError ? true : undefined}
          />
          <p className="m-0 text-end text-xs tabular-nums text-[var(--color-text-muted)]">
            <span className="ltr-isolate font-mono">
              {reason.length} / {MAX_REASON_LENGTH}
            </span>
          </p>
        </div>

        {displayError ? (
          <div
            role="alert"
            className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] px-3 py-2 text-xs font-medium text-[var(--color-status-danger-fg)]"
          >
            {displayError}
          </div>
        ) : null}
      </div>
    </ModalDialog>
  );
}
