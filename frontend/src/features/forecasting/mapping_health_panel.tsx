import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, CheckCircle2, Link2, ShieldAlert } from "lucide-react";
import { Link } from "react-router-dom";
import { is_api_error } from "@/api/api_error";
import { use_api_client } from "@/app/api_client_context";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { format_datetime_ar } from "@/lib/format_datetime";

export interface MappingHealthPanelProps {
  readonly branchId?: string;
}

/**
 * Strictly read-only Catalog Mapping Health panel inside Forecast & Performance (`IE-CAT-001`).
 * Displays targeted active items coverage per partner and lists unmapped items with a direct
 * link to `/catalog/mappings` (zero catalog mutation actions from here).
 */
export function MappingHealthPanel({ branchId }: MappingHealthPanelProps) {
  const { user } = use_auth();
  const client = use_api_client();

  const isCashier = user?.role === "CASHIER";
  const queryEnabled =
    !isCashier && Boolean(user?.tenant_id) && Boolean(client.get_catalog_mapping_health);

  const healthQuery = useQuery({
    queryKey: ["m1-catalog-mapping-health", user?.tenant_id, user?.id, branchId ?? "all"],
    queryFn: ({ signal }) =>
      client.get_catalog_mapping_health!(branchId, { signal }),
    enabled: queryEnabled,
    retry: false,
  });

  if (isCashier) {
    return (
      <Card data-testid="mapping-health-forbidden">
        <CardContent className="flex items-start gap-3 p-5 text-sm">
          <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-[var(--color-status-warning-fg)]" aria-hidden="true" />
          <p className="m-0 text-[var(--color-text-secondary)]">
            تقرير صحة ربط الكتالوج متاح لمدير المطعم ومشرف الفرع فقط.
          </p>
        </CardContent>
      </Card>
    );
  }

  if (healthQuery.isPending) {
    return (
      <div className="space-y-3" aria-busy="true">
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-44 w-full" />
      </div>
    );
  }

  if (healthQuery.isError) {
    const err = healthQuery.error;
    if (is_api_error(err) && err.status === 403) {
      return (
        <Card data-testid="mapping-health-forbidden">
          <CardContent className="flex items-start gap-3 p-5 text-sm">
            <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-[var(--color-status-warning-fg)]" aria-hidden="true" />
            <p className="m-0 text-[var(--color-text-secondary)]">
              لا تملك صلاحية عرض صحة ربط الكتالوج لهذا الفرع.
            </p>
          </CardContent>
        </Card>
      );
    }
    return (
      <ErrorState
        title="تعذّر تحميل صحة ربط الكتالوج"
        description="حدث خطأ أثناء فحص تغطية ربط الأصناف النشطة مع شركات التوصيل."
        onRetry={() => {
          void healthQuery.refetch();
        }}
      />
    );
  }

  const data = healthQuery.data;
  if (!data || data.channels.length === 0) {
    return (
      <EmptyState
        icon={<Link2 className="h-6 w-6" aria-hidden="true" />}
        title="لا توجد قنوات فروع مربوطة بعد"
        description="أضف ربط الفرع بشركات التوصيل أولًا لعرض حالة ربط الأصناف النشطة."
      />
    );
  }

  const allUnmapped = data.channels.flatMap((ch) => ch.unmapped_items);

  return (
    <div className="space-y-4" data-testid="mapping-health-panel">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <h2 className="m-0 flex items-center gap-2 text-base font-bold text-[var(--color-text-primary)]">
            <Link2 className="h-4 w-4 text-[var(--color-text-brand)]" aria-hidden="true" />
            صحة ربط الكتالوج والأصناف غير المربوطة
          </h2>
          <p className="m-0 text-xs text-[var(--color-text-secondary)]">
            يشمل المقام الأصناف النشطة المستهدفة لكل شريك فقط (آخر فحص: {format_datetime_ar(data.generated_at)}).
          </p>
        </div>

        <Button asChild variant="primary" size="sm">
          <Link to="/catalog/mappings">
            الانتقال لربط الأصناف
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </Button>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        {data.channels.map((ch) => {
          const mappedPct =
            ch.targeted_active_items_count > 0
              ? Math.round((ch.mapped_items_count / ch.targeted_active_items_count) * 100)
              : 100;
          const unmappedPct = (ch.unmapped_rate * 100).toFixed(1);
          const isHealthy = ch.unmapped_items_count === 0;

          return (
            <Card key={`${ch.branch_id}-${ch.partner_integration_id}`}>
              <CardHeader className="space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <CardTitle className="text-base">
                    {ch.partner_name}، {ch.branch_name}
                  </CardTitle>
                  <Badge variant={isHealthy ? "success" : "warning"}>
                    {isHealthy ? "مكتمل الربط" : `${ch.unmapped_items_count} غير مربوط (${unmappedPct}٪)`}
                  </Badge>
                </div>
                <CardDescription>
                  مربوط: <strong className="tabular-nums">{ch.mapped_items_count}</strong> من{" "}
                  <strong className="tabular-nums">{ch.targeted_active_items_count}</strong> صنف نشط مستهدف
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-2">
                <div className="h-2 w-full overflow-hidden rounded bg-[var(--color-border-subtle)]">
                  <div
                    className="h-full bg-[var(--color-action-primary)] transition-all"
                    style={{ width: `${mappedPct}%` }}
                  />
                </div>
                <p className="m-0 text-xs tabular-nums text-[var(--color-text-secondary)]">
                  نسبة التغطية: {mappedPct}٪، نسبة غير المربوط: {unmappedPct}٪
                </p>
              </CardContent>
            </Card>
          );
        })}
      </div>

      {allUnmapped.length === 0 ? (
        <Card data-testid="mapping-health-all-mapped">
          <CardContent className="flex items-center gap-3 p-5 text-sm text-[var(--color-status-success-fg)]">
            <CheckCircle2 className="h-5 w-5 shrink-0" aria-hidden="true" />
            <p className="m-0 font-semibold">
              جميع الأصناف النشطة المستهدفة مربوطة بالكامل مع شركات التوصيل، والباقي 0 أصناف غير مربوطة.
            </p>
          </CardContent>
        </Card>
      ) : (
        <Card data-testid="mapping-health-unmapped-list">
          <CardHeader>
            <CardTitle className="text-base">
              الأصناف المطلوب ربطها ({allUnmapped.length})
            </CardTitle>
            <CardDescription>
              عرض للقراءة فقط. استخدم زر «الانتقال لربط الأصناف» لفتح شاشة ربط الشركاء وإتمام الربط.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[540px] text-start text-xs sm:text-sm">
                <thead>
                  <tr className="border-b border-[var(--color-border-subtle)] text-[var(--color-text-secondary)]">
                    <th className="py-2 pe-3 text-start font-semibold">الصنف</th>
                    <th className="py-2 px-2 text-start font-semibold">SKU</th>
                    <th className="py-2 px-2 text-start font-semibold">التصنيف</th>
                    <th className="py-2 px-2 text-start font-semibold">الشريك</th>
                    <th className="py-2 ps-2 text-end font-semibold">الإجراء</th>
                  </tr>
                </thead>
                <tbody>
                  {allUnmapped.map((item) => (
                    <tr
                      key={`${item.branch_id}-${item.partner_integration_id}-${item.item_id}`}
                      className="border-b border-[var(--color-border-subtle)] last:border-b-0"
                    >
                      <td className="py-2.5 pe-3 font-medium text-[var(--color-text-primary)]">
                        {item.name}
                      </td>
                      <td className="py-2.5 px-2 font-mono text-xs text-[var(--color-text-secondary)]">
                        <bdi dir="ltr">{item.sku}</bdi>
                      </td>
                      <td className="py-2.5 px-2 text-[var(--color-text-secondary)]">
                        {item.category ?? "—"}
                      </td>
                      <td className="py-2.5 px-2 text-[var(--color-text-secondary)]">
                        {item.partner_name}
                      </td>
                      <td className="py-2.5 ps-2 text-end">
                        <Link
                          to={`/catalog/mappings?integration_id=${encodeURIComponent(item.partner_integration_id)}`}
                          className="text-xs font-semibold text-[var(--color-text-brand)] underline underline-offset-4"
                        >
                          ربط الصنف
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
