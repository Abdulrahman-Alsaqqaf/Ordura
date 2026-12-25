import { forwardRef, type InputHTMLAttributes } from "react";
import { cn } from "@/lib/cn";

export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {}

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  { className, type = "text", ...props },
  ref,
) {
  return (
    <input
      ref={ref}
      type={type}
      className={cn(
        "flex h-[var(--comp-input-height)] w-full min-w-0 rounded-[var(--comp-input-radius)] border border-[var(--comp-input-border)] bg-[var(--comp-input-bg)] px-3.5 py-2 text-sm text-[var(--color-text-primary)] placeholder:text-[var(--color-text-muted)] transition-[color,background-color,border-color,box-shadow] duration-[var(--primitive-duration-fast)] hover:border-[var(--color-text-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--color-bg-surface)] disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:border-[var(--comp-input-border)] aria-[invalid=true]:border-[var(--color-action-destructive)] aria-[invalid=true]:hover:border-[var(--color-action-destructive)] aria-[invalid=true]:focus-visible:ring-[var(--color-action-destructive)]",
        className,
      )}
      {...props}
    />
  );
});
