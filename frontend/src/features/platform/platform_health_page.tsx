import { useQuery } from "@tanstack/react-query";
import { Activity, RefreshCw } from "lucide-react";
import { is_api_error } from "@/api/api_error";
import { use_api_client } from "@/app/api_client_context";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";

/**
 * Operational non-tenant health probe (`GET /api/v1/health`).
 * Safe for `PLATFORM_SUPER_ADMIN` — calls ZERO tenant endpoints.
 * Uses TanStack Query for automatic `AbortSignal` cancellation, race-safety, and explicit `ApiError` display.
 */
export function PlatformHealthPage() {
  const apiClient = use_api_client();
  const healthQuery = useQuery({
    queryKey: ["platform", "health"],
    queryFn: ({ signal }) => apiClient.get_health({ signal }),
    staleTime: 0,
    retry: false,
  });

  const health = healthQuery.data;
  const errorDescription = is_api_error(healthQuery.error)
    ? healthQuery.error.userMessageAr
    : "تعذّر الوصول إلى مسار فحص الصحة حالياً.";

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-3 border-b border-[var(--color-border-default)] pb-4">
        <div className="space-y-1">
          <h1 className="m-0 text-xl font-bold text-[var(--color-text-primary)]">صحة النظام</h1>
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">
            فحص حي غير مقيّد بمستأجر عبر{" "}
            <span className="ltr-isolate font-mono whitespace-nowrap">GET /api/v1/health</span>
          </p>
        </div>

        <Button
          variant="outline"
          size="sm"
          isLoading={healthQuery.isFetching}
          onClick={() => void healthQuery.refetch()}
        >
          {!healthQuery.isFetching ? <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> : null}
          إعادة الفحص
        </Button>
      </header>

      <section className="rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-5">
        {healthQuery.isError ? (
          <ErrorState
            title="تعذّر فحص صحة النظام"
            description={errorDescription}
            onRetry={() => void healthQuery.refetch()}
            isRetrying={healthQuery.isFetching}
          />
        ) : healthQuery.isPending || !health ? (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3" role="status" aria-label="جارٍ فحص الاتصال">
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <div className="space-y-1">
              <p className="m-0 text-xs text-[var(--color-text-muted)]">حالة الخدمة</p>
              <Badge
                variant={
                  health.status === "ok" || health.status === "healthy" ? "success" : "warning"
                }
                dot
              >
                <Activity className="h-3 w-3" aria-hidden="true" />
                <span className="ltr-isolate font-mono">{health.status}</span>
              </Badge>
            </div>
            <div className="space-y-1">
              <p className="m-0 text-xs text-[var(--color-text-muted)]">البيئة</p>
              <p className="m-0 text-sm font-semibold text-[var(--color-text-primary)]">
                <span className="ltr-isolate font-mono">{health.environment}</span>
              </p>
            </div>
            <div className="space-y-1">
              <p className="m-0 text-xs text-[var(--color-text-muted)]">اتصال قاعدة البيانات</p>
              <Badge variant={health.database.connected ? "success" : "danger"} dot>
                <span className="ltr-isolate font-mono">
                  {health.database.connected ? "connected" : "disconnected"}
                </span>
              </Badge>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
