import { Monitor, Moon, Sun } from "lucide-react";
import { cn } from "@/lib/cn";
import { type ThemeMode, use_theme } from "@/lib/theme_provider";

interface ThemeOption {
  readonly value: ThemeMode;
  readonly labelAr: string;
  readonly ariaLabelAr: string;
  readonly icon: typeof Sun;
}

const THEME_OPTIONS: readonly ThemeOption[] = [
  { value: "light", labelAr: "فاتح", ariaLabelAr: "المظهر الفاتح", icon: Sun },
  { value: "dark", labelAr: "داكن", ariaLabelAr: "المظهر الداكن", icon: Moon },
  { value: "system", labelAr: "النظام", ariaLabelAr: "تلقائي حسب النظام", icon: Monitor },
];

export interface ThemeToggleProps {
  readonly className?: string;
  /** Use `"rail"` when mounted inside a dark command bar/rail (e.g. CashierShell) to keep >= 4.5:1 contrast in Light & Dark modes. */
  readonly surface?: "default" | "rail";
}

/**
 * Compact segmented control exposing `Light / Dark / System` theme selection (`F5.1`).
 * Uses purely semantic design tokens so it adapts cleanly across both themes, dark rails, and RTL.
 */
export function ThemeToggle({ className, surface = "default" }: ThemeToggleProps) {
  const { theme, set_theme } = use_theme();
  const isRail = surface === "rail";

  return (
    <div
      role="group"
      aria-label="اختيار مظهر الواجهة"
      className={cn(
        "inline-flex items-center gap-0.5 rounded-[var(--primitive-radius-md)] border p-0.5",
        isRail
          ? "border-[var(--color-rail-border)] bg-[var(--color-rail-surface)]"
          : "border-[var(--color-border-control)] bg-[var(--color-bg-subtle)]",
        className,
      )}
    >
      {THEME_OPTIONS.map((option) => {
        const Icon = option.icon;
        const isActive = theme === option.value;
        return (
          <button
            key={option.value}
            type="button"
            onClick={() => set_theme(option.value)}
            aria-label={option.ariaLabelAr}
            aria-pressed={isActive}
            title={option.ariaLabelAr}
            className={cn(
              "inline-flex h-7 items-center gap-1 rounded-[var(--primitive-radius-sm)] px-2 text-xs font-medium transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-1 cursor-pointer",
              isRail
                ? cn(
                    "focus-visible:ring-[var(--color-rail-highlight)] focus-visible:ring-offset-[var(--color-rail-surface)]",
                    isActive
                      ? "bg-[var(--color-rail-bg)] text-[var(--color-rail-highlight)] ring-1 ring-[var(--color-rail-border)]"
                      : "text-[var(--color-rail-muted)] hover:bg-[var(--color-rail-hover)] hover:text-[var(--color-rail-fg)]",
                  )
                : cn(
                    "focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-offset-[var(--color-bg-subtle)]",
                    isActive
                      ? "bg-[var(--color-bg-surface)] text-[var(--color-text-brand)] shadow-[var(--elevation-surface)]"
                      : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]",
                  ),
            )}
          >
            <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="hidden sm:inline">{option.labelAr}</span>
          </button>
        );
      })}
    </div>
  );
}
