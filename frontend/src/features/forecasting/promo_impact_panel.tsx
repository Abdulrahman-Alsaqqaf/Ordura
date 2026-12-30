import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Lock, Percent, RefreshCw, ShieldCheck } from "lucide-react";
import { useEffect, useState } from "react";
import { is_api_error } from "@/api/api_error";
import { use_api_client } from "@/app/api_client_context";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { format_datetime_ar } from "@/lib/format_datetime";

export interface PromoImpactPanelProps {
  readonly branchId: string;
  readonly isDemoMode?: boolean;
}

/**
 * Lazy 5th tab inside **Forecast & Performance** (`/forecasting` & `/analytics`):
 * **«أثر العروض»** (`IE-PRO-005`, `Slice M3`).
 * - Compares actual `HANDED_TO_COURIER` performance against the immutable
 *   `Frozen Pre-Promo Baseline` stored in `promotion_baseline_snapshots`.
 * - Strictly non-causal disclosure (estimated uplift, NO A/B testing).
 * - Isolated error handling mentioning `Migration 017` if unapplied.
 */
function format_impact_disclaimer(text: string): string {
  return text.includes("بلا اختبارات A/B")
    ? "تقدير مقارن مع متوسط الأسابيع السابقة قبل العرض؛ ولا يُعدّ أثرًا سببيًا مؤكدًا."
    : text;
}

export function PromoImpactPanel({ branchId, isDemoMode = false }: PromoImpactPanelProps) {
  const { user } = use_auth();
  const client = use_api_client();
  const queryClient = useQueryClient();
  const isAdmin = user?.role === "RESTAURANT_ADMIN";

  const [selectedPromoId, setSelectedPromoId] = useState("");
  const [banner, setBanner] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  const promosQuery = useQuery({
    queryKey: ["m3-impact-promos", user?.tenant_id, user?.id],
    queryFn: ({ signal }) => client.list_promotions({ signal }),
    enabled: Boolean(user?.tenant_id),
    retry: false,
  });

  const promos = promosQuery.data ?? [];
  useEffect(() => {
    if (!selectedPromoId && promos.length > 0) {
      setSelectedPromoId(promos[0]!.id);
    }
  }, [promos, selectedPromoId]);

  const activePromoId = selectedPromoId || promos[0]?.id || "";

  const impactQuery = useQuery({
    queryKey: ["m3-promo-impact", user?.tenant_id, branchId, activePromoId],
    queryFn: ({ signal }) => client.get_promo_impact!(activePromoId, branchId, { signal }),
    enabled: Boolean(activePromoId && client.get_promo_impact),
    retry: false,
  });

  const freezeMutation = useMutation({
    mutationFn: () =>
      client.freeze_promo_baseline!(activePromoId, { branch_id: branchId }),
    onSuccess: (snap) => {
      void queryClient.invalidateQueries({ queryKey: ["m3-promo-impact"] });
      setBanner({
        tone: "success",
        text: snap.already_frozen
          ? "لقطة خط الأساس مجمّدة مسبقًا ولا يُعاد حسابها أو تعديلها."
          : "تم تجميد لقطة التوقع الأساسي قبل العرض بنجاح وحفظها بشكل غير قابل للتعديل.",
      });
    },
    onError: (err) => {
      setBanner({
        tone: "error",
        text: is_api_error(err) ? err.detail || "تعذّر تجميد لقطة خط الأساس." : "تعذّر تجميد لقطة خط الأساس.",
      });
    },
  });

  if (promosQuery.isPending) {
    return (
      <div className="space-y-3" aria-busy="true">
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-36 w-full" />
      </div>
    );
  }

  if (promosQuery.isError) {
    return (
      <ErrorState
        title="تعذّر تحميل قائمة العروض"
        description="تحقق من الاتصال ثم أعد المحاولة."
        onRetry={() => void promosQuery.refetch()}
      />
    );
  }

  if (promos.length === 0) {
    return (
      <EmptyState
        icon={<Percent className="h-6 w-6" aria-hidden="true" />}
        title="لا توجد عروض مسجّلة لقياس أثرها"
        description="أنشئ عرضًا من شاشة العروض ثم جمّد لقطة التوقع الأساسي قبل بدء الحملة."
      />
    );
  }

  const impact = impactQuery.data;

  return (
    <div className="space-y-4" data-testid="promo-impact-panel">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-surface)] p-3 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <Select
            aria-label="اختيار العرض لقياس الأثر"
            value={activePromoId}
            onChange={(e) => {
              setSelectedPromoId(e.target.value);
              setBanner(null);
            }}
            className="h-9 text-xs"
          >
            {promos.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title_ar}
              </option>
            ))}
          </Select>
          {isDemoMode ? <Badge variant="info">معاينة</Badge> : null}
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          isLoading={impactQuery.isFetching}
          onClick={() => void impactQuery.refetch()}
        >
          {!impactQuery.isFetching ? <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> : null}
          تحديث
        </Button>
      </div>

      {banner ? (
        <div
          role={banner.tone === "error" ? "alert" : "status"}
          className={
            "flex items-center gap-2 rounded-[var(--primitive-radius-sm)] border px-3 py-2 text-xs font-medium " +
            (banner.tone === "success"
              ? "border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] text-[var(--color-status-success-fg)]"
              : "border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]")
          }
        >
          {banner.tone === "success" ? (
            <ShieldCheck className="h-4 w-4 shrink-0" aria-hidden="true" />
          ) : (
            <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
          )}
          <span>{banner.text}</span>
        </div>
      ) : null}

      {impactQuery.isPending ? (
        <Skeleton className="h-40 w-full" />
      ) : impactQuery.isError ? (
        <ErrorState
          title="تعذّر تحميل قياس أثر العرض"
          description="تعذّر تحميل بيانات أثر العروض حاليًا."
          onRetry={() => void impactQuery.refetch()}
        />
      ) : impact ? (
        <Card>
          <CardHeader className="pb-2">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="space-y-1">
                <CardTitle className="text-base">{impact.promotion_title_ar}</CardTitle>
                <CardDescription className="text-xs">
                  نافذة العرض: {format_datetime_ar(impact.campaign_starts_at)} ←{" "}
                  {format_datetime_ar(impact.campaign_ends_at)}
                  {impact.is_campaign_ongoing ? " (جارية — أرقام جزئية)" : ""}
                </CardDescription>
              </div>
              <Badge
                variant={
                  impact.baseline_status === "OK"
                    ? "success"
                    : impact.baseline_status === "INSUFFICIENT_DATA"
                      ? "warning"
                      : "neutral"
                }
                dot
              >
                {impact.baseline_status === "OK"
                  ? "لقطة مجمّدة صالحة"
                  : impact.baseline_status === "INSUFFICIENT_DATA"
                    ? "بيانات غير كافية"
                    : "لم تُجمّد اللقطة بعد"}
              </Badge>
            </div>
          </CardHeader>
          <CardContent className="space-y-4 text-xs">
            <p
              data-testid="promo-causal-disclaimer"
              className="m-0 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-brand)] bg-[var(--color-bg-subtle)] p-2.5 font-medium text-[var(--color-text-primary)]"
            >
              {format_impact_disclaimer(impact.causal_disclaimer_ar)}
            </p>

            {impact.baseline_status === "BASELINE_NOT_FROZEN" ? (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] p-3">
                <p className="m-0 text-[var(--color-text-secondary)]">
                  لم تُحفظ قراءة ما قبل العرض بعد للمقارنة.
                </p>
                {isAdmin ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="primary"
                    isLoading={freezeMutation.isPending}
                    onClick={() => freezeMutation.mutate()}
                  >
                    {!freezeMutation.isPending ? <Lock className="h-3.5 w-3.5" aria-hidden="true" /> : null}
                    تجميد لقطة خط الأساس قبل العرض
                  </Button>
                ) : null}
              </div>
            ) : (
              <>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] p-3">
                    <p className="m-0 text-[11px] text-[var(--color-text-muted)]">الطلبات (الفعلي مقابل المجمّد)</p>
                    <p className="m-0 mt-1 text-lg font-bold tabular-nums">
                      {impact.actual_orders_handed_over ?? 0} /{" "}
                      {impact.baseline_snapshot?.baseline_orders_expected ?? "0.000"}
                    </p>
                    <p className="m-0 mt-1 text-[11px] font-semibold text-[var(--color-text-brand)] tabular-nums">
                      الزيادة المقدرة: {impact.estimated_orders_uplift ?? "—"}
                      {impact.estimated_orders_uplift_pct ? ` (${impact.estimated_orders_uplift_pct}%)` : ""}
                    </p>
                  </div>
                  <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] p-3">
                    <p className="m-0 text-[11px] text-[var(--color-text-muted)]">الإيراد (ر.ي دون رسوم التوصيل)</p>
                    <p className="m-0 mt-1 text-lg font-bold tabular-nums">
                      {impact.actual_revenue_yer ?? "0.000"} /{" "}
                      {impact.baseline_snapshot?.baseline_revenue_yer_expected ?? "0.000"}
                    </p>
                    <p className="m-0 mt-1 text-[11px] font-semibold text-[var(--color-text-brand)] tabular-nums">
                      الزيادة المقدرة: {impact.estimated_revenue_uplift_yer ?? "—"} ر.ي
                      {impact.estimated_revenue_uplift_pct ? ` (${impact.estimated_revenue_uplift_pct}%)` : ""}
                    </p>
                  </div>
                  <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] p-3">
                    <p className="m-0 text-[11px] text-[var(--color-text-muted)]">الوحدات المباعة</p>
                    <p className="m-0 mt-1 text-lg font-bold tabular-nums">
                      {impact.actual_units_sold ?? 0} /{" "}
                      {impact.baseline_snapshot?.baseline_units_expected ?? "0.000"}
                    </p>
                    <p className="m-0 mt-1 text-[11px] font-semibold text-[var(--color-text-brand)] tabular-nums">
                      الزيادة المقدرة: {impact.estimated_units_uplift ?? "—"}
                      {impact.estimated_units_uplift_pct ? ` (${impact.estimated_units_uplift_pct}%)` : ""}
                    </p>
                  </div>
                </div>

                {impact.baseline_snapshot ? (
                  <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--color-text-muted)]">
                    <Lock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>
                      لقطة غير قابلة للتعديل — النموذج:{" "}
                      <bdi dir="ltr">{impact.baseline_snapshot.baseline_model}</bdi> · تجمّدت في{" "}
                      {format_datetime_ar(impact.baseline_snapshot.frozen_at)}
                    </span>
                  </div>
                ) : null}
              </>
            )}

            <ul className="m-0 list-disc space-y-1 ps-5 text-[11px] text-[var(--color-text-secondary)]">
              {impact.limitations_ar.map((lim, idx) => (
                <li key={idx}>{format_impact_disclaimer(lim)}</li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
