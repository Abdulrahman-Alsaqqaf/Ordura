import { Radio, RefreshCw } from "lucide-react";
import { Link } from "react-router-dom";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { use_active_integrations_query } from "@/features/orders/use_orders_queries";

/**
 * Read-only Active Delivery Partner Integrations directory (`GET /api/v1/integrations/active`).
 * Displays strictly the 5 safe allowlisted fields — zero secrets, zero credentials, zero management mutations.
 */
export function IntegrationsPage() {
  const integrationsQuery = use_active_integrations_query();
  const integrations = integrationsQuery.data ?? [];

  return (
    <div className="space-y-5">
      <nav aria-label="أقسام الفروع والقنوات" className="flex items-center gap-1 border-b border-[var(--color-border-default)]">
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
            القنوات النشطة
          </h1>
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">
            شركات التوصيل المربوطة والنشطة لهذا المطعم.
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

      <section className="overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)]">
        {integrationsQuery.isPending ? (
          <div className="space-y-3 p-5" role="status" aria-label="جارٍ تحميل القنوات">
            {Array.from({ length: 3 }).map((_, index) => (
              <Skeleton key={index} className="h-10 w-full" />
            ))}
          </div>
        ) : integrationsQuery.isError ? (
          <div className="p-6">
            <ErrorState
              title="تعذّر تحميل القنوات النشطة"
              description="يرجى التحقق من الاتصال ثم إعادة المحاولة."
              onRetry={() => void integrationsQuery.refetch()}
              isRetrying={integrationsQuery.isFetching}
            />
          </div>
        ) : integrations.length === 0 ? (
          <div className="p-6">
            <EmptyState
              icon={<Radio className="h-6 w-6" aria-hidden="true" />}
              title="لا توجد قنوات توصيل نشطة"
              description="لم يتم تفعيل أي تكامل نشط مع شركات التوصيل لهذا المطعم حالياً."
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-start text-sm">
              <thead>
                <tr className="border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] text-xs font-semibold text-[var(--color-text-secondary)]">
                  <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                    شركة التوصيل
                  </th>
                  <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                    رمز المصدر
                  </th>
                  <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                    الحالة
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-border-subtle)]">
                {integrations.map((integration) => (
                  <tr
                    key={integration.integration_id}
                    className="transition-colors hover:bg-[var(--color-bg-canvas)]"
                  >
                    <td className="px-4 py-3.5">
                      <span className="inline-flex items-center gap-2.5 font-medium text-[var(--color-text-primary)]">
                        <PartnerMonogram
                          code={integration.source_code}
                          name={integration.source_name}
                          size="sm"
                        />
                        {integration.source_name}
                      </span>
                    </td>
                    <td className="px-4 py-3.5 whitespace-nowrap">
                      <span className="ltr-isolate font-mono text-xs text-[var(--color-text-secondary)]">
                        {integration.source_code}
                      </span>
                    </td>
                    <td className="px-4 py-3.5 whitespace-nowrap">
                      <Badge variant="success" dot>
                        نشط
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <p className="m-0 border-s-2 border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-4 py-3 text-xs leading-relaxed text-[var(--color-text-secondary)]">
        تتم إدارة إنشاء أو تعطيل القنوات من بوابة إدارة المنصة عند تفعيلها.
      </p>
    </div>
  );
}
