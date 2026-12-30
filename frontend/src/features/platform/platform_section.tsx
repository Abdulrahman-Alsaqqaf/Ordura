import { PageHeader } from "@/components/layout/page_header";
import type { UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { ErrorState } from "@/components/feedback/feedback_states";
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
      <PageHeader
        title={title}
        description={description}
        isRefreshing={query.isFetching}
        onRefresh={() => void query.refetch()}
      />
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
