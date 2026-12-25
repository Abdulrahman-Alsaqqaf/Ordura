import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { ModalDialog } from "@/components/ui/modal_dialog";

export type ConfirmationDialogTone = "primary" | "destructive" | "warning";

export interface ConfirmationDialogProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly title: string;
  readonly description: string;
  readonly confirmLabel?: string;
  readonly cancelLabel?: string;
  readonly tone?: ConfirmationDialogTone;
  readonly isPending?: boolean;
  readonly onConfirm: () => void;
  readonly children?: ReactNode;
}

/**
 * Reusable Confirmation Dialog composition built directly over `ModalDialog` (`Radix Dialog`, `F5.2`).
 * Blocks dismissal while `isPending` is true and delegates focus trap/restoration natively.
 */
export function ConfirmationDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel = "تأكيد",
  cancelLabel = "إلغاء",
  tone = "primary",
  isPending = false,
  onConfirm,
  children,
}: ConfirmationDialogProps) {
  return (
    <ModalDialog
      open={open}
      onOpenChange={onOpenChange}
      title={title}
      description={description}
      preventClose={isPending}
      maxWidthClassName="max-w-md"
      footer={
        <>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={isPending}
            onClick={() => onOpenChange(false)}
          >
            {cancelLabel}
          </Button>
          <Button
            type="button"
            variant={tone === "destructive" ? "destructive" : "primary"}
            size="sm"
            isLoading={isPending}
            onClick={onConfirm}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      {children ?? (
        <p className="m-0 text-sm leading-relaxed text-[var(--color-text-secondary)]">
          يرجى التأكيد قبل متابعة تنفيذ هذا الإجراء.
        </p>
      )}
    </ModalDialog>
  );
}
