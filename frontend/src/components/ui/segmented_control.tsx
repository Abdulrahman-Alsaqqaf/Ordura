import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

export interface SegmentedOption<T extends string> {
  readonly value: T;
  readonly label: string;
  readonly icon?: ReactNode;
  readonly ariaLabel?: string;
  readonly disabled?: boolean;
}

export interface SegmentedControlProps<T extends string> {
  readonly options: readonly SegmentedOption<T>[];
  readonly value: T;
  readonly onChange: (value: T) => void;
  readonly ariaLabel: string;
  readonly size?: "sm" | "md";
  readonly className?: string;
}

/**
 * Accessible RTL-ready segmented toggle control (`F5.6 Wave 1`).
 * Uses native `<button type="button" aria-pressed>` inside `role="group"` so keyboard,
 * screen reader, and pointer semantics remain clean without custom tab-management hazards.
 */
export function SegmentedControl<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  size = "sm",
  className,
}: SegmentedControlProps<T>) {
  return (
    <div
      role="group"
      aria-label={ariaLabel}
      className={cn(
        "inline-flex items-center gap-0.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-0.5",
        className,
      )}
    >
      {options.map((option) => {
        const isActive = option.value === value;
        return (
          <button
            key={option.value}
            type="button"
            disabled={option.disabled}
            aria-pressed={isActive}
            aria-label={option.ariaLabel}
            onClick={() => {
              if (!isActive && !option.disabled) {
                onChange(option.value);
              }
            }}
            className={cn(
              "inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-[var(--primitive-radius-sm)] font-medium transition-[color,background-color,box-shadow] duration-[var(--primitive-duration-fast)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--color-bg-subtle)] disabled:pointer-events-none disabled:opacity-50 cursor-pointer",
              size === "sm" ? "min-h-[30px] px-2.5 text-xs" : "min-h-[36px] px-3 text-sm",
              isActive
                ? "bg-[var(--color-bg-surface)] text-[var(--color-text-brand)] font-semibold shadow-[var(--elevation-surface)]"
                : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]",
            )}
          >
            {option.icon ? (
              <span aria-hidden="true" className="inline-flex shrink-0 [&>svg]:h-3.5 [&>svg]:w-3.5">
                {option.icon}
              </span>
            ) : null}
            <span>{option.label}</span>
          </button>
        );
      })}
    </div>
  );
}
