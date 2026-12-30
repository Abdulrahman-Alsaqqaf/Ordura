import type { UseQueryResult } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import type { ReactNode } from "react";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";

export interface PlatformSectionProps<T> {
  readonly title: string;
  readonly description: string;
  readonly query: UseQueryResult<T>;
  readonly children: (data: T) => ReactNode;
}

/** Page heading with a refresh button, and one loading and error state for every platform page. */
export function PlatformSection<T>({ title, description, query, children }: PlatformSectionProps<T>) {
  return (
    <div className="grid min-w-0 gap-5">
      <header className="flex flex-wrap items-end justify-between gap-3 border-b border-[var(--color-border-default)] pb-4">
        <div className="space-y-1">
          <h1 className="m-0 text-2xl font-bold text-[var(--color-text-primary)]">{title}</h1>
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">{description}</p>
        </div>
        <Button variant="outline" size="sm" isLoading={query.isFetching} onClick={() => void query.refetch()}>
          {!query.isFetching ? <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> : null}
          تحديث
        </Button>
      </header>
      {query.isError ? (
        <ErrorState
          title="تعذّر تحميل البيانات"
          description="تحقق من الاتصال ثم أعد المحاولة."
          onRetry={() => void query.refetch()}
          isRetrying={query.isFetching}
        />
      ) : query.data === undefined ? (
        <div className="grid gap-4 md:grid-cols-2" role="status" aria-label="جارٍ التحميل">
          {[0, 1, 2, 3].map((key) => (
            <Skeleton key={key} className="h-28 w-full" />
          ))}
        </div>
      ) : (
        children(query.data)
      )}
    </div>
  );
}

export const PLATFORM_CARD =
  "min-w-0 rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 sm:p-5";
