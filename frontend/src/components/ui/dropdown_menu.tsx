import {
  type ButtonHTMLAttributes,
  createContext,
  type KeyboardEvent,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { cn } from "@/lib/cn";

interface DropdownContextValue {
  readonly open: boolean;
  readonly menuId: string;
  readonly setOpen: (next: boolean) => void;
  readonly closeAndRestoreFocus: () => void;
  readonly triggerRef: React.RefObject<HTMLButtonElement | null>;
}

const DropdownContext = createContext<DropdownContextValue | null>(null);

function use_dropdown_context(): DropdownContextValue {
  const ctx = useContext(DropdownContext);
  if (!ctx) {
    throw new Error("DropdownMenu subcomponents must be rendered inside <DropdownMenu>.");
  }
  return ctx;
}

export interface DropdownMenuProps {
  readonly children: ReactNode;
  readonly className?: string;
}

/**
 * Lightweight zero-dependency accessible dropdown menu (`F5.2`).
 * Supports `aria-haspopup="menu"`, `Escape`, outside-click close, Arrow/Home/End roving
 * focus, and reliable focus restoration back to the trigger button.
 */
export function DropdownMenu({ children, className }: DropdownMenuProps) {
  const menuId = useId();
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);

  const closeAndRestoreFocus = useCallback(() => {
    setOpen(false);
    triggerRef.current?.focus();
  }, []);

  useEffect(() => {
    if (!open) {
      return undefined;
    }
    const handlePointerDown = (event: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const handleEscape = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeAndRestoreFocus();
      }
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleEscape);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleEscape);
    };
  }, [open, closeAndRestoreFocus]);

  const value = useMemo<DropdownContextValue>(
    () => ({ open, menuId, setOpen, closeAndRestoreFocus, triggerRef }),
    [open, menuId, closeAndRestoreFocus],
  );

  return (
    <DropdownContext.Provider value={value}>
      <div ref={containerRef} className={cn("relative inline-flex", className)}>
        {children}
      </div>
    </DropdownContext.Provider>
  );
}

export interface DropdownMenuTriggerProps extends ButtonHTMLAttributes<HTMLButtonElement> {}

export function DropdownMenuTrigger({
  className,
  onClick,
  onKeyDown,
  children,
  ...props
}: DropdownMenuTriggerProps) {
  const { open, menuId, setOpen, triggerRef } = use_dropdown_context();

  return (
    <button
      ref={triggerRef}
      type="button"
      aria-haspopup="menu"
      aria-expanded={open}
      aria-controls={open ? menuId : undefined}
      onClick={(event) => {
        setOpen(!open);
        onClick?.(event);
      }}
      onKeyDown={(event: KeyboardEvent<HTMLButtonElement>) => {
        if ((event.key === "ArrowDown" || event.key === "ArrowUp") && !open) {
          event.preventDefault();
          setOpen(true);
        }
        onKeyDown?.(event);
      }}
      className={cn(
        "inline-flex items-center gap-2 rounded-[var(--comp-button-radius)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--color-bg-surface)] cursor-pointer",
        className,
      )}
      {...props}
    >
      {children}
    </button>
  );
}

export interface DropdownMenuContentProps {
  readonly children: ReactNode;
  readonly align?: "start" | "end";
  readonly className?: string;
}

export function DropdownMenuContent({
  children,
  align = "end",
  className,
}: DropdownMenuContentProps) {
  const { open, menuId } = use_dropdown_context();
  const menuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open || !menuRef.current) {
      return;
    }
    const items = menuRef.current.querySelectorAll<HTMLButtonElement>(
      '[role="menuitem"]:not([disabled])',
    );
    items[0]?.focus();
  }, [open]);

  if (!open) {
    return null;
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!menuRef.current) {
      return;
    }
    const items = Array.from(
      menuRef.current.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not([disabled])'),
    );
    if (items.length === 0) {
      return;
    }
    const currentIndex = items.findIndex((el) => el === document.activeElement);
    if (event.key === "ArrowDown") {
      event.preventDefault();
      items[(currentIndex + 1 + items.length) % items.length]?.focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      items[(currentIndex - 1 + items.length) % items.length]?.focus();
    } else if (event.key === "Home") {
      event.preventDefault();
      items[0]?.focus();
    } else if (event.key === "End") {
      event.preventDefault();
      items[items.length - 1]?.focus();
    }
  };

  return (
    <div
      ref={menuRef}
      id={menuId}
      role="menu"
      dir="rtl"
      onKeyDown={handleKeyDown}
      className={cn(
        "animate-ordura-menu absolute top-full z-[var(--primitive-z-toast)] mt-2 min-w-[14rem] max-w-[calc(100vw-2rem)] rounded-[var(--primitive-radius-lg)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-elevated)] p-1.5 text-start shadow-[var(--elevation-popover)]",
        align === "end" ? "end-0" : "start-0",
        className,
      )}
    >
      {children}
    </div>
  );
}

export interface DropdownMenuItemProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  readonly tone?: "default" | "destructive";
  readonly closeOnSelect?: boolean;
}

export function DropdownMenuItem({
  tone = "default",
  closeOnSelect = true,
  className,
  onClick,
  children,
  ...props
}: DropdownMenuItemProps) {
  const { setOpen } = use_dropdown_context();

  return (
    <button
      type="button"
      role="menuitem"
      onClick={(event) => {
        onClick?.(event);
        if (closeOnSelect) {
          setOpen(false);
        }
      }}
      className={cn(
        "flex w-full items-center gap-2 rounded-[var(--primitive-radius-md)] px-3 py-2 text-start text-sm font-medium transition-colors duration-[var(--primitive-duration-fast)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] disabled:pointer-events-none disabled:opacity-50 cursor-pointer",
        tone === "destructive"
          ? "text-[var(--color-status-danger-fg)] hover:bg-[var(--color-status-danger-bg)] focus-visible:bg-[var(--color-status-danger-bg)]"
          : "text-[var(--color-text-primary)] hover:bg-[var(--color-bg-subtle)] focus-visible:bg-[var(--color-bg-subtle)]",
        className,
      )}
      {...props}
    >
      {children}
    </button>
  );
}

export function DropdownMenuSeparator() {
  return <div role="separator" className="my-1.5 h-px bg-[var(--color-border-subtle)]" />;
}
