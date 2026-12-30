import { RefreshCw } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";

export interface PageHeaderProps {
  readonly title: string;
  readonly description?: ReactNode;
  /** Small mark beside the title, e.g. a preview badge. */
  readonly badge?: ReactNode;
  /** Page-level controls. The primary action goes last, at the outer edge. */
  readonly actions?: ReactNode;
  readonly onRefresh?: () => void;
  readonly isRefreshing?: boolean;
  readonly refreshLabel?: string;
}

/** The one page heading: same size, same place and same refresh button on every page. */
export function PageHeader({
  title,
  description,
  badge,
  actions,
  onRefresh,
  isRefreshing = false,
  refreshLabel = "تحديث",
}: PageHeaderProps) {
  // With nothing else to show, the refresh button stays beside the title on phones.
  const refreshOnly = Boolean(onRefresh) && !actions;
  return (
    <header
      className={cn("flex items-start justify-between gap-x-6 gap-y-3", refreshOnly ? "max-sm:gap-x-3" : "flex-wrap")}
    >
      <div className="min-w-0 max-w-[70ch] space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="m-0 text-2xl leading-tight font-bold text-[var(--color-text-primary)]">{title}</h1>
          {badge}
        </div>
        {description ? (
          <p className="m-0 text-sm leading-relaxed text-[var(--color-text-secondary)]">{description}</p>
        ) : null}
      </div>
      {actions || onRefresh ? (
        <div className="flex shrink-0 flex-wrap items-center gap-2 max-sm:max-w-full">
          {onRefresh ? (
            <Button variant="outline" size="sm" isLoading={isRefreshing} onClick={onRefresh}>
              {!isRefreshing ? <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> : null}
              <span className={cn(refreshOnly && "max-sm:sr-only")}>{refreshLabel}</span>
            </Button>
          ) : null}
          {actions}
        </div>
      ) : null}
    </header>
  );
}
