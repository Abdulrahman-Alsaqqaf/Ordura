import { ChevronDown } from "lucide-react";
import { forwardRef, type SelectHTMLAttributes } from "react";
import { cn } from "@/lib/cn";

export interface SelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  readonly wrapperClassName?: string;
}

/**
 * Unified, token-driven native `<select>` wrapper (`F5.2`).
 * Preserves native mobile pickers, keyboard type-ahead, screen-reader semantics, and
 * `userEvent.selectOptions` compatibility while fixing inconsistent browser arrows in RTL
 * and dark-surface styling across Light & Dark themes.
 */
export const Select = forwardRef<HTMLSelectElement, SelectProps>(function Select(
  { className, wrapperClassName, children, disabled, ...props },
  ref,
) {
  return (
    <div className={cn("relative w-full min-w-0", wrapperClassName)}>
      <select
        ref={ref}
        disabled={disabled}
        className={cn(
          "flex h-[var(--comp-input-height)] w-full min-w-0 appearance-none rounded-[var(--comp-input-radius)] border border-[var(--comp-input-border)] bg-[var(--comp-input-bg)] ps-3 pe-9 py-2 text-sm text-[var(--color-text-primary)] transition-colors duration-[var(--primitive-duration-fast)] hover:border-[var(--color-text-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--color-bg-surface)] disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:border-[var(--comp-input-border)] aria-[invalid=true]:border-[var(--color-action-destructive)] aria-[invalid=true]:hover:border-[var(--color-action-destructive)] aria-[invalid=true]:focus-visible:ring-[var(--color-action-destructive)] cursor-pointer [&>option]:bg-[var(--color-bg-elevated)] [&>option]:text-[var(--color-text-primary)]",
          className,
        )}
        {...props}
      >
        {children}
      </select>
      <ChevronDown
        aria-hidden="true"
        className={cn(
          "pointer-events-none absolute top-1/2 end-3 h-4 w-4 -translate-y-1/2 text-[var(--color-text-muted)]",
          disabled && "opacity-50",
        )}
      />
    </div>
  );
});
