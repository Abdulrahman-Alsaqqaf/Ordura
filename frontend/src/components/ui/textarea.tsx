import { forwardRef, type TextareaHTMLAttributes } from "react";
import { cn } from "@/lib/cn";

export interface TextareaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {}

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(function Textarea(
  { className, rows = 3, ...props },
  ref,
) {
  return (
    <textarea
      ref={ref}
      rows={rows}
      className={cn(
        "flex min-h-[5.5rem] w-full min-w-0 resize-y rounded-[var(--comp-input-radius)] border border-[var(--comp-input-border)] bg-[var(--comp-input-bg)] px-3 py-2 text-sm leading-relaxed text-[var(--color-text-primary)] placeholder:text-[var(--color-text-muted)] transition-colors duration-[var(--primitive-duration-fast)] hover:border-[var(--color-text-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--color-bg-surface)] disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:border-[var(--comp-input-border)] aria-[invalid=true]:border-[var(--color-action-destructive)] aria-[invalid=true]:hover:border-[var(--color-action-destructive)] aria-[invalid=true]:focus-visible:ring-[var(--color-action-destructive)]",
        className,
      )}
      {...props}
    />
  );
});
