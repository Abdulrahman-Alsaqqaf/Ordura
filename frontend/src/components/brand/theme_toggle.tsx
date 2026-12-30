import { Moon, Sun } from "lucide-react";
import { cn } from "@/lib/cn";
import { use_theme } from "@/lib/theme_provider";

export interface ThemeToggleProps {
  readonly className?: string;
  /** Use `"rail"` when mounted inside a dark command bar/rail (e.g. CashierShell). */
  readonly surface?: "default" | "rail";
}

/**
 * Single compact icon toggle switching smoothly between Light and Dark themes (`Sun` / `Moon`).
 * Sized to match the adjacent notification bell button (`h-9 w-9`).
 */
export function ThemeToggle({ className, surface = "default" }: ThemeToggleProps) {
  const { resolvedTheme, set_theme } = use_theme();
  const isDark = resolvedTheme === "dark";
  const isRail = surface === "rail";
  const nextTheme = isDark ? "light" : "dark";
  const labelAr = isDark ? "التبديل إلى الوضع الفاتح" : "التبديل إلى الوضع الداكن";

  return (
    <button
      type="button"
      onClick={() => set_theme(nextTheme)}
      aria-label={labelAr}
      title={labelAr}
      aria-pressed={isDark}
      className={cn(
        "inline-flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded-[var(--primitive-radius-lg)] border transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-1",
        isRail
          ? "border-[var(--color-rail-border)] bg-[var(--color-rail-surface)] text-[var(--color-rail-fg)] hover:bg-[var(--color-rail-hover)] focus-visible:ring-[var(--color-rail-highlight)] focus-visible:ring-offset-[var(--color-rail-surface)]"
          : "border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)] focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-offset-[var(--color-bg-surface)]",
        className,
      )}
    >
      {isDark ? (
        <Moon className="h-4 w-4 shrink-0" aria-hidden="true" />
      ) : (
        <Sun className="h-4 w-4 shrink-0" aria-hidden="true" />
      )}
    </button>
  );
}
