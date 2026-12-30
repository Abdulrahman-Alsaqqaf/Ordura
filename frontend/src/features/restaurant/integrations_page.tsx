import { Radio, RefreshCw } from "lucide-react";
import { Link } from "react-router-dom";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { use_circuit_breakers_query } from "@/features/catalog/use_outbound_sync_queries";
import { use_performance_summary } from "@/features/restaurant/use_performance_summary";
import { use_active_integrations_query } from "@/features/orders/use_orders_queries";

/**
 * Read-only Active Delivery Partner Integrations directory (`GET /api/v1/integrations/active`).
 * Displays strictly the 5 safe allowlisted fields — zero secrets, zero credentials, zero management mutations.
 */
export function IntegrationsPage() {
  const integrationsQuery = use_active_integrations_query();
  const integrations = integrationsQuery.data ?? [];
  const summaryQuery = use_performance_summary();
  const breakersQuery = use_circuit_breakers_query();

  return (
    <div className="space-y-5">
      <nav aria-label="أقسام الفروع والتطبيقات" className="flex items-center gap-1 border-b border-[var(--color-border-default)]">
        <Link to="/branches" className="border-b-2 border-transparent px-3.5 py-2 text-sm font-medium text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]">
          الفروع
        </Link>
        <span aria-current="page" className="border-b-2 border-[var(--color-action-primary)] px-3.5 py-2 text-sm font-semibold text-[var(--color-text-brand)]">
          تطبيقات التوصيل
        </span>
      </nav>

      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div className="space-y-1">
          <h1 className="m-0 text-2xl font-bold leading-tight text-[var(--color-text-primary)]">
            تطبيقات التوصيل
          </h1>
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">
            التطبيقات التي تصلك منها الطلبات، وأداء كل تطبيق خلال آخر 30 يوماً.
          </p>
        </div>

        <Button
          variant="outline"
          size="sm"
          isLoading={integrationsQuery.isFetching}
          onClick={() => void integrationsQuery.refetch()}
        >
          {!integrationsQuery.isFetching ? (
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          ) : null}
          تحديث
        </Button>
      </header>

      <section aria-label="تطبيقات التوصيل المربوطة">
        {integrationsQuery.isPending ? (
          <div className="space-y-3 p-5" role="status" aria-label="جارٍ تحميل القنوات">
            {Array.from({ length: 3 }).map((_, index) => (
              <Skeleton key={index} className="h-10 w-full" />
            ))}
          </div>
        ) : integrationsQuery.isError ? (
          <div className="p-6">
            <ErrorState
              title="تعذّر تحميل التطبيقات"
              description="يرجى التحقق من الاتصال ثم إعادة المحاولة."
              onRetry={() => void integrationsQuery.refetch()}
              isRetrying={integrationsQuery.isFetching}
            />
          </div>
        ) : integrations.length === 0 ? (
          <div className="p-6">
            <EmptyState
              icon={<Radio className="h-6 w-6" aria-hidden="true" />}
              title="لا يوجد تطبيق مربوط"
              description="تواصل مع إدارة أوردورا لربط المطعم بتطبيقات التوصيل."
            />
          </div>
        ) : (
          <ul className="m-0 grid list-none gap-4 p-0 md:grid-cols-2">
            {integrations.map((integration) => {
              const share = summaryQuery.data?.partner_counts?.find(
                (partner) => partner.source_code === integration.source_code,
              );
              const breaker = breakersQuery.data?.find(
                (item) => item.integration_id === integration.integration_id,
              );
              const paused = breaker?.state === "OPEN";
              return (
                <li
                  key={integration.integration_id}
                  className="min-w-0 space-y-4 rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 sm:p-5"
                >
                  <div className="flex items-center gap-3">
                    <PartnerMonogram code={integration.source_code} name={integration.source_name} size="md" />
                    <h2 className="m-0 min-w-0 flex-1 text-base font-bold text-[var(--color-text-primary)]">
                      {integration.source_name}
                    </h2>
                    <Badge variant={paused ? "warning" : "success"} dot>
                      {paused ? "الإرسال متوقف مؤقتاً" : "متصل"}
                    </Badge>
                  </div>
                  <dl className="m-0 grid grid-cols-2 gap-3">
                    <div>
                      <dt className="text-xs text-[var(--color-text-secondary)]">طلبات 30 يوماً</dt>
                      <dd className="m-0 mt-0.5 font-bold tabular-nums">
                        {summaryQuery.data ? (share?.order_count ?? 0).toLocaleString("en-US") : "—"}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-xs text-[var(--color-text-secondary)]">حصته من طلباتك</dt>
                      <dd className="m-0 mt-0.5 font-bold tabular-nums">
                        {summaryQuery.data ? `${Math.round(share?.share_pct ?? 0)}%` : "—"}
                      </dd>
                    </div>
                  </dl>
                  <div className="flex flex-wrap gap-2 border-t border-[var(--color-border-subtle)] pt-4">
                    <Button asChild variant="outline" size="sm">
                      <Link to={`/orders?source_code=${encodeURIComponent(integration.source_code)}`}>طلباته</Link>
                    </Button>
                    <Button asChild variant="outline" size="sm">
                      <Link to="/catalog/mappings">ربط أصنافه</Link>
                    </Button>
                    <Button asChild variant="outline" size="sm">
                      <Link to="/catalog/sync">آخر التحديثات المرسلة</Link>
                    </Button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <p className="m-0 border-s-2 border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-4 py-3 text-xs leading-relaxed text-[var(--color-text-secondary)]">
        لإضافة تطبيق جديد أو إيقاف تطبيق، تواصل مع إدارة أوردورا.
      </p>
    </div>
  );
}
