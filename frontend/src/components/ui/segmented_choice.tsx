import { cn } from "@/lib/cn";

interface SegmentedChoiceProps<T extends string | number> {
  readonly label: string;
  readonly options: readonly { readonly value: T; readonly label: string }[];
  readonly value: T;
  readonly onChange: (value: T) => void;
}

/** A few exclusive choices side by side; the filled one is current. */
export function SegmentedChoice<T extends string | number>({ label, options, value, onChange }: SegmentedChoiceProps<T>) {
  return (
    <div
      role="group"
      aria-label={label}
      className="inline-flex items-center rounded-[var(--primitive-radius-lg)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-0.5"
    >
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={option.value === value}
          onClick={() => onChange(option.value)}
          className={cn(
            "min-h-8 cursor-pointer rounded-[var(--primitive-radius-md)] px-3 text-xs font-semibold whitespace-nowrap transition-colors",
            option.value === value
              ? "bg-[var(--color-action-primary)] text-[var(--color-action-primary-fg)]"
              : "text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)]",
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
