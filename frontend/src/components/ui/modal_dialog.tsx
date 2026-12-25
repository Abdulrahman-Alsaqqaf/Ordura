import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { type ReactNode, useEffect, useRef } from "react";
import { cn } from "@/lib/cn";

export interface ModalDialogProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly title: string;
  readonly description: string;
  readonly children: ReactNode;
  readonly footer?: ReactNode;
  readonly headerIcon?: ReactNode;
  readonly preventClose?: boolean;
  readonly maxWidthClassName?: string;
}

/**
 * Thin RTL composition wrapper directly over `@radix-ui/react-dialog`.
 * Focus trapping, focus restoration, background inert/scroll lock, and LIFO nested-dialog
 * dismissal are delegated natively to Radix Dialog without custom stack or focus layers.
 * Visual presentation (`F5.6 Wave 1`): mobile bottom sheet (< sm), centered elevated dialog (sm+),
 * optional header icon chip, and calm footer strip.
 */
export function ModalDialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  headerIcon,
  preventClose = false,
  maxWidthClassName = "max-w-lg",
}: ModalDialogProps) {
  // Capture the active element synchronously on open transition (before Radix FocusScope moves
  // focus into the portal) so Radix's native `onCloseAutoFocus` (which runs in a 0ms timeout on
  // unmount) restores focus cleanly when used as a controlled dialog without `<Dialog.Trigger>`.
  const prevOpenRef = useRef(false);
  const returnFocusRef = useRef<HTMLElement | null>(null);

  if (open && !prevOpenRef.current) {
    if (typeof document !== "undefined" && document.activeElement instanceof HTMLElement) {
      returnFocusRef.current = document.activeElement;
    }
  }

  useEffect(() => {
    prevOpenRef.current = open;
  }, [open]);

  const handleOpenChange = (nextOpen: boolean) => {
    if (!nextOpen && preventClose) {
      return;
    }
    onOpenChange(nextOpen);
  };

  return (
    <Dialog.Root open={open} onOpenChange={handleOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="animate-ordura-fade-in fixed inset-0 z-[var(--primitive-z-modal)] bg-[var(--color-bg-overlay)] backdrop-blur-[2px]" />
        <Dialog.Content
          dir="rtl"
          onCloseAutoFocus={(event) => {
            const target = returnFocusRef.current;
            returnFocusRef.current = null;
            if (target && target.isConnected) {
              event.preventDefault();
              target.focus();
            }
          }}
          onEscapeKeyDown={(event) => {
            if (preventClose) {
              event.preventDefault();
            }
          }}
          onPointerDownOutside={(event) => {
            if (preventClose) {
              event.preventDefault();
            }
          }}
          onInteractOutside={(event) => {
            if (preventClose) {
              event.preventDefault();
            }
          }}
          className={cn(
            "animate-ordura-scale-in fixed inset-x-0 bottom-0 z-[var(--primitive-z-modal)] flex max-h-[92dvh] w-full flex-col overflow-hidden rounded-t-[var(--primitive-radius-xl)] border border-b-0 border-[var(--color-border-subtle)] bg-[var(--color-bg-elevated)] text-start shadow-[var(--elevation-dialog)] focus:outline-none sm:inset-x-auto sm:top-1/2 sm:bottom-auto sm:left-1/2 sm:max-h-[calc(100dvh-2rem)] sm:w-[calc(100%-2rem)] sm:-translate-x-1/2 sm:-translate-y-1/2 sm:rounded-[var(--comp-card-radius)] sm:border-b",
            maxWidthClassName,
          )}
        >
          <div className="flex items-start justify-between gap-3 border-b border-[var(--color-border-subtle)] px-5 py-4">
            <div className="flex min-w-0 items-start gap-3">
              {headerIcon ? (
                <div
                  aria-hidden="true"
                  className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[var(--primitive-radius-md)] border border-[var(--color-border-brand)] bg-[var(--color-bg-brand-subtle)] text-[var(--color-text-brand)] [&>svg]:h-5 [&>svg]:w-5"
                >
                  {headerIcon}
                </div>
              ) : null}
              <div className="min-w-0 space-y-1">
                <Dialog.Title className="m-0 text-base font-bold text-[var(--color-text-primary)]">
                  {title}
                </Dialog.Title>
                <Dialog.Description className="m-0 text-xs leading-relaxed text-[var(--color-text-secondary)]">
                  {description}
                </Dialog.Description>
              </div>
            </div>

            <Dialog.Close asChild>
              <button
                type="button"
                disabled={preventClose}
                aria-label="إغلاق النافذة"
                className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-[var(--primitive-radius-sm)] text-[var(--color-text-muted)] transition-colors hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--color-bg-elevated)] disabled:pointer-events-none disabled:opacity-40 sm:h-8 sm:w-8 cursor-pointer"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </Dialog.Close>
          </div>

          <div className="overflow-y-auto px-5 py-4">{children}</div>

          {footer ? (
            <div className="flex flex-wrap items-center justify-end gap-2 border-t border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)]/70 px-5 py-3.5">
              {footer}
            </div>
          ) : null}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
