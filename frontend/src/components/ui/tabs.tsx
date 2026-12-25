import {
  createContext,
  type KeyboardEvent,
  type ReactNode,
  useContext,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { cn } from "@/lib/cn";

export type TabsVariant = "underline" | "segmented";

interface TabsContextValue {
  readonly activeValue: string;
  readonly onValueChange: (next: string) => void;
  readonly baseId: string;
  readonly variant: TabsVariant;
}

const TabsContext = createContext<TabsContextValue | null>(null);

function use_tabs_context(): TabsContextValue {
  const ctx = useContext(TabsContext);
  if (!ctx) {
    throw new Error("Tabs subcomponents must be rendered inside <Tabs>.");
  }
  return ctx;
}

export interface TabsProps {
  readonly value?: string;
  readonly defaultValue?: string;
  readonly onValueChange?: (next: string) => void;
  readonly variant?: TabsVariant;
  readonly children: ReactNode;
  readonly className?: string;
}

/**
 * Accessible WAI-ARIA Tabs primitive with RTL ArrowLeft/ArrowRight + Home/End keyboard navigation (`F5.2`).
 */
export function Tabs({
  value,
  defaultValue = "",
  onValueChange,
  variant = "underline",
  children,
  className,
}: TabsProps) {
  const baseId = useId();
  const [internalValue, setInternalValue] = useState(defaultValue);
  const activeValue = value !== undefined ? value : internalValue;

  const handleChange = (next: string) => {
    if (value === undefined) {
      setInternalValue(next);
    }
    onValueChange?.(next);
  };

  const contextValue = useMemo<TabsContextValue>(
    () => ({ activeValue, onValueChange: handleChange, baseId, variant }),
    [activeValue, baseId, variant],
  );

  return (
    <TabsContext.Provider value={contextValue}>
      <div className={cn("space-y-4", className)}>{children}</div>
    </TabsContext.Provider>
  );
}

export interface TabsListProps {
  readonly "aria-label"?: string;
  readonly children: ReactNode;
  readonly className?: string;
}

export function TabsList({ children, className, ...props }: TabsListProps) {
  const { variant } = use_tabs_context();
  const listRef = useRef<HTMLDivElement | null>(null);

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!listRef.current) {
      return;
    }
    const tabs = Array.from(
      listRef.current.querySelectorAll<HTMLButtonElement>('[role="tab"]:not([disabled])'),
    );
    if (tabs.length === 0) {
      return;
    }
    const isRtl =
      typeof document !== "undefined" &&
      (listRef.current.closest("[dir]")?.getAttribute("dir") ?? document.documentElement.dir) ===
        "rtl";
    const currentIndex = tabs.findIndex((tab) => tab === document.activeElement);
    if (currentIndex === -1) {
      return;
    }

    let nextIndex: number | null = null;
    if (event.key === "ArrowLeft") {
      nextIndex = isRtl
        ? (currentIndex + 1) % tabs.length
        : (currentIndex - 1 + tabs.length) % tabs.length;
    } else if (event.key === "ArrowRight") {
      nextIndex = isRtl
        ? (currentIndex - 1 + tabs.length) % tabs.length
        : (currentIndex + 1) % tabs.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = tabs.length - 1;
    }

    if (nextIndex !== null) {
      event.preventDefault();
      tabs[nextIndex]?.focus();
      tabs[nextIndex]?.click();
    }
  };

  return (
    <div
      ref={listRef}
      role="tablist"
      onKeyDown={handleKeyDown}
      className={cn(
        variant === "underline"
          ? "flex items-center gap-1 overflow-x-auto border-b border-[var(--color-border-subtle)]"
          : "inline-flex items-center gap-1 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-control)] bg-[var(--color-bg-subtle)] p-1",
        className,
      )}
      {...props}
    >
      {children}
    </div>
  );
}

export interface TabsTriggerProps {
  readonly value: string;
  readonly disabled?: boolean;
  readonly children: ReactNode;
  readonly className?: string;
}

export function TabsTrigger({
  value,
  disabled = false,
  children,
  className,
}: TabsTriggerProps) {
  const { activeValue, onValueChange, baseId, variant } = use_tabs_context();
  const isSelected = activeValue === value;

  return (
    <button
      id={`${baseId}-tab-${value}`}
      type="button"
      role="tab"
      aria-selected={isSelected}
      aria-controls={`${baseId}-panel-${value}`}
      tabIndex={isSelected ? 0 : -1}
      disabled={disabled}
      onClick={() => onValueChange(value)}
      className={cn(
        "inline-flex items-center justify-center gap-2 whitespace-nowrap px-3.5 py-2 text-sm font-medium transition-colors duration-[var(--primitive-duration-fast)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--color-bg-surface)] disabled:pointer-events-none disabled:opacity-50 cursor-pointer",
        variant === "underline"
          ? cn(
              "border-b-2 -mb-px rounded-t-[var(--primitive-radius-sm)]",
              isSelected
                ? "border-[var(--color-action-primary)] text-[var(--color-text-brand)] font-semibold"
                : "border-transparent text-[var(--color-text-secondary)] hover:border-[var(--color-border-default)] hover:text-[var(--color-text-primary)]",
            )
          : cn(
              "rounded-[var(--primitive-radius-sm)]",
              isSelected
                ? "bg-[var(--color-bg-surface)] text-[var(--color-text-brand)] shadow-[var(--elevation-surface)] font-semibold"
                : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]",
            ),
        className,
      )}
    >
      {children}
    </button>
  );
}

export interface TabsContentProps {
  readonly value: string;
  readonly children: ReactNode;
  readonly className?: string;
}

export function TabsContent({ value, children, className }: TabsContentProps) {
  const { activeValue, baseId } = use_tabs_context();
  if (activeValue !== value) {
    return null;
  }

  return (
    <div
      id={`${baseId}-panel-${value}`}
      role="tabpanel"
      aria-labelledby={`${baseId}-tab-${value}`}
      tabIndex={0}
      className={cn("outline-none", className)}
    >
      {children}
    </div>
  );
}
