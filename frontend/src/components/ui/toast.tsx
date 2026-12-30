import { AlertCircle, AlertTriangle, CheckCircle2, Info, X } from "lucide-react";
import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { cn } from "@/lib/cn";

export type ToastTone = "success" | "error" | "warning" | "info" | "neutral";

export interface ToastOptions {
  readonly title: string;
  readonly description?: string;
  readonly tone?: ToastTone;
  readonly durationMs?: number;
}

interface ToastItem extends Required<Pick<ToastOptions, "title" | "tone">> {
  readonly id: number;
  readonly description?: string;
  readonly durationMs: number;
}

export interface ToastContextValue {
  readonly push_toast: (options: ToastOptions) => number;
  readonly dismiss_toast: (id: number) => void;
  readonly clear_toasts: () => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

const TONE_STYLES: Readonly<Record<ToastTone, { readonly wrapper: string; readonly icon: typeof Info }>> = {
  success: {
    wrapper:
      "border-[var(--color-status-success-border)] bg-[var(--color-bg-elevated)] text-[var(--color-text-primary)] [&_.toast-icon]:text-[var(--color-status-success-fg)]",
    icon: CheckCircle2,
  },
  error: {
    wrapper:
      "border-[var(--color-status-danger-border)] bg-[var(--color-bg-elevated)] text-[var(--color-text-primary)] [&_.toast-icon]:text-[var(--color-status-danger-fg)]",
    icon: AlertCircle,
  },
  warning: {
    wrapper:
      "border-[var(--color-status-warning-border)] bg-[var(--color-bg-elevated)] text-[var(--color-text-primary)] [&_.toast-icon]:text-[var(--color-status-warning-fg)]",
    icon: AlertTriangle,
  },
  info: {
    wrapper:
      "border-[var(--color-status-info-border)] bg-[var(--color-bg-elevated)] text-[var(--color-text-primary)] [&_.toast-icon]:text-[var(--color-status-info-fg)]",
    icon: Info,
  },
  neutral: {
    wrapper:
      "border-[var(--color-border-subtle)] bg-[var(--color-bg-elevated)] text-[var(--color-text-primary)] [&_.toast-icon]:text-[var(--color-text-secondary)]",
    icon: Info,
  },
};

export interface ToastProviderProps {
  readonly children: ReactNode;
  readonly maxVisible?: number;
}

/**
 * Zero-dependency accessible Toast / Notification system (`F5.2`).
 * Renders non-layout-shifting floating notifications in `bottom-start` (RTL-aware) with
 * `role="alert"` for errors and `role="status"` (`aria-live="polite"`) for all other tones.
 */
export function ToastProvider({ children, maxVisible = 4 }: ToastProviderProps) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const nextIdRef = useRef(1);
  const timersRef = useRef<Map<number, number>>(new Map());

  const dismiss_toast = useCallback((id: number) => {
    const timer = timersRef.current.get(id);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      timersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const clear_toasts = useCallback(() => {
    for (const timer of timersRef.current.values()) {
      window.clearTimeout(timer);
    }
    timersRef.current.clear();
    setToasts([]);
  }, []);

  const push_toast = useCallback(
    (options: ToastOptions) => {
      const id = nextIdRef.current;
      nextIdRef.current += 1;
      const durationMs = options.durationMs ?? 4500;
      const newToast: ToastItem = {
        id,
        title: options.title,
        description: options.description,
        tone: options.tone ?? "info",
        durationMs,
      };

      setToasts((prev) => [...prev, newToast].slice(-maxVisible));

      if (durationMs > 0) {
        const timer = window.setTimeout(() => {
          dismiss_toast(id);
        }, durationMs);
        timersRef.current.set(id, timer);
      }

      return id;
    },
    [dismiss_toast, maxVisible],
  );

  useEffect(
    () => () => {
      for (const timer of timersRef.current.values()) {
        window.clearTimeout(timer);
      }
      timersRef.current.clear();
    },
    [],
  );

  const contextValue = useMemo<ToastContextValue>(
    () => ({ push_toast, dismiss_toast, clear_toasts }),
    [push_toast, dismiss_toast, clear_toasts],
  );

  return (
    <ToastContext.Provider value={contextValue}>
      {children}
      {toasts.length > 0 ? (
        <div
          dir="rtl"
          aria-label="إشعارات النظام"
          className="pointer-events-none fixed bottom-4 start-4 z-[var(--primitive-z-toast)] flex w-[calc(100%-2rem)] max-w-sm flex-col gap-2.5"
        >
          {toasts.map((item) => {
            const style = TONE_STYLES[item.tone];
            const Icon = style.icon;
            return (
              <div
                key={item.id}
                role={item.tone === "error" ? "alert" : "status"}
                aria-live={item.tone === "error" ? "assertive" : "polite"}
                className={cn(
                  "animate-ordura-toast pointer-events-auto flex items-start gap-3 rounded-[var(--primitive-radius-lg)] border p-3.5 shadow-[var(--elevation-popover)]",
                  style.wrapper,
                )}
              >
                <Icon className="toast-icon mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <div className="min-w-0 flex-1 space-y-0.5">
                  <p className="m-0 text-sm font-semibold text-[var(--color-text-primary)]">
                    {item.title}
                  </p>
                  {item.description ? (
                    <p className="m-0 text-xs leading-relaxed text-[var(--color-text-secondary)]">
                      {item.description}
                    </p>
                  ) : null}
                </div>
                <button
                  type="button"
                  onClick={() => dismiss_toast(item.id)}
                  aria-label="إغلاق الإشعار"
                  className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-[var(--primitive-radius-sm)] text-[var(--color-text-muted)] transition-colors hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] cursor-pointer"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            );
          })}
        </div>
      ) : null}
    </ToastContext.Provider>
  );
}

export function use_toast(): ToastContextValue {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    throw new Error("use_toast must be used inside <ToastProvider>.");
  }
  return ctx;
}
