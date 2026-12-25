import { AlertCircle, Loader2, RefreshCw } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/cn";

export interface LoadingStateProps {
  readonly message?: string;
  readonly variant?: "inline" | "panel" | "skeleton";
  readonly rows?: number;
  readonly className?: string;
}

/**
 * Unified accessible loading presentation (`F5.2`).
 */
export function LoadingState({
  message = "جارٍ تحميل البيانات...",
  variant = "panel",
  rows = 3,
  className,
}: LoadingStateProps) {
  if (variant === "inline") {
    return (
      <span
        role="status"
        aria-live="polite"
        className={cn(
          "inline-flex items-center gap-2 text-xs font-medium text-[var(--color-text-secondary)]",
          className,
        )}
      >
        <Loader2
          className="h-3.5 w-3.5 shrink-0 animate-spin text-[var(--color-text-brand)]"
          aria-hidden="true"
        />
        <span>{message}</span>
      </span>
    );
  }

  if (variant === "skeleton") {
    return (
      <div
        role="status"
        aria-live="polite"
        aria-label={message}
        className={cn(
          "space-y-3 rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-5 shadow-[var(--comp-card-shadow)]",
          className,
        )}
      >
        {Array.from({ length: rows }).map((_, index) => (
          <div
            key={index}
            className="flex flex-col gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] p-3.5 sm:flex-row sm:items-center sm:justify-between"
          >
            <div className="space-y-2">
              <Skeleton className="h-4 w-44" />
              <Skeleton className="h-3 w-28" />
            </div>
            <Skeleton className="h-6 w-20 rounded-full" />
          </div>
        ))}
      </div>
    );
  }

  return (
    <div
      role="status"
      aria-live="polite"
      className={cn(
        "flex flex-col items-center justify-center gap-3 rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] px-6 py-10 text-center shadow-[var(--comp-card-shadow)]",
        className,
      )}
    >
      <Loader2
        className="h-6 w-6 animate-spin text-[var(--color-text-brand)]"
        aria-hidden="true"
      />
      <p className="m-0 text-sm font-medium text-[var(--color-text-secondary)]">{message}</p>
    </div>
  );
}

export interface ErrorStateProps {
  readonly title: string;
  readonly description?: string;
  readonly icon?: ReactNode;
  readonly onRetry?: () => void;
  readonly retryLabel?: string;
  readonly isRetrying?: boolean;
  readonly action?: ReactNode;
  readonly className?: string;
}

/**
 * Unified accessible error presentation with optional retry action (`F5.2`).
 */
export function ErrorState({
  title,
  description,
  icon,
  onRetry,
  retryLabel = "إعادة المحاولة",
  isRetrying = false,
  action,
  className,
}: ErrorStateProps) {
  return (
    <div
      role="alert"
      className={cn(
        "flex flex-col items-center justify-center gap-3 rounded-[var(--comp-card-radius)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)]/45 px-6 py-10 text-center",
        className,
      )}
    >
      <div className="flex h-12 w-12 items-center justify-center rounded-full border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]">
        {icon ?? <AlertCircle className="h-6 w-6" aria-hidden="true" />}
      </div>
      <div className="space-y-1">
        <h3 className="m-0 text-base font-semibold text-[var(--color-text-primary)]">{title}</h3>
        {description ? (
          <p className="m-0 max-w-md text-sm leading-relaxed text-[var(--color-text-secondary)]">
            {description}
          </p>
        ) : null}
      </div>
      {onRetry || action ? (
        <div className="mt-1 flex flex-wrap items-center justify-center gap-2">
          {onRetry ? (
            <Button
              variant="outline"
              size="sm"
              onClick={onRetry}
              isLoading={isRetrying}
            >
              {!isRetrying ? <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> : null}
              {retryLabel}
            </Button>
          ) : null}
          {action}
        </div>
      ) : null}
    </div>
  );
}
