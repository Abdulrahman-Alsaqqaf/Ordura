import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Building2, Info, Scale, ShieldAlert, Wallet } from "lucide-react";
import { useState } from "react";
import { is_api_error } from "@/api/api_error";
import { use_api_client } from "@/app/api_client_context";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import {
  SYNTHETIC_ARCHIVE_END,
  SYNTHETIC_ARCHIVE_START,
} from "@/features/forecasting/connected_history";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money } from "@/lib/format_money";

export interface PartnerScorecardPanelProps {
  readonly branchId: string;
  readonly includeTraining?: boolean;
  readonly isDemoMode?: boolean;
}

function format_rate_pct(rate: number | null | undefined): string {
  if (rate === null || rate === undefined) {
    return "—";
  }
  return `${(rate * 100).toFixed(1)}٪`;
}

/**
 * Partner Commercial Scorecard & Unsettled Balance Aging tab inside Forecast & Performance
 * (`IE-PAR-001/002/003`). Strictly read-only, permission-aware (`settlements.read`),
 * uses exact YER 3-decimal strings, and clearly labels estimated / training figures.
 */
export function PartnerScorecardPanel({
  branchId,
  includeTraining = false,
  isDemoMode = false,
}: PartnerScorecardPanelProps) {
  const { user } = use_auth();
  const client = use_api_client();
  const [days, setDays] = useState<number>(30);

  const isCashier = user?.role === "CASHIER";
  const queryEnabled =
    !isCashier &&
    Boolean(user?.tenant_id) &&
    Boolean(branchId) &&
    Boolean(client.get_partner_scorecard);

  const scorecardQuery = useQuery({
    queryKey: [
      "m1-partner-scorecard",
      user?.tenant_id,
      user?.id,
      branchId,
      days,
      includeTraining,
    ],
    queryFn: ({ signal }) =>
      client.get_partner_scorecard!(
        { branch_id: branchId, days, include_training: includeTraining },
        { signal },
      ),
    enabled: queryEnabled,
    retry: false,
  });

  if (isCashier) {
    return (
      <Card data-testid="partner-scorecard-forbidden">
        <CardContent className="flex items-start gap-3 p-5 text-sm">
          <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-[var(--color-status-warning-fg)]" aria-hidden="true" />
          <div className="space-y-1">
            <p className="m-0 font-bold text-[var(--color-text-primary)]">
              صلاحية التسويات مطلوبة لعرض بطاقة أداء الشركاء
            </p>
            <p className="m-0 text-[var(--color-text-secondary)]">
              تقتصر بطاقة الأداء التجاري وعمر المستحقات على مدير المطعم والمخولين بصلاحية قراءة التسويات (<code>settlements.read</code>) ولا تُعرض لحساب الكاشير.
            </p>
          </div>
        </CardContent>
      </Card>
    );
  }

  if (scorecardQuery.isPending) {
    return (
      <div className="space-y-3" aria-busy="true">
        <Skeleton className="h-28 w-full" />
        <Skeleton className="h-44 w-full" />
      </div>
    );
  }

  if (scorecardQuery.isError) {
    const err = scorecardQuery.error;
    if (is_api_error(err) && err.status === 403) {
      return (
        <Card data-testid="partner-scorecard-forbidden">
          <CardContent className="flex items-start gap-3 p-5 text-sm">
            <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-[var(--color-status-warning-fg)]" aria-hidden="true" />
            <div className="space-y-1">
              <p className="m-0 font-bold text-[var(--color-text-primary)]">
                لا تملك صلاحية عرض الأداء المالي للشركاء
              </p>
              <p className="m-0 text-[var(--color-text-secondary)]">
                يتطلب هذا القسم صلاحية قراءة التسويات (<code>settlements.read</code>) للفرع المحدد.
              </p>
            </div>
          </CardContent>
        </Card>
      );
    }
    return (
      <ErrorState
        title="تعذّر تحميل بطاقة أداء الشركاء والمستحقات"
        description="حدث خطأ أثناء قراءة المؤشرات التجارية أو أعمار المستحقات للفرع."
        onRetry={() => {
          void scorecardQuery.refetch();
        }}
      />
    );
  }

  const data = scorecardQuery.data;
  if (!data || data.partners.length === 0) {
    return (
      <EmptyState
        icon={<Building2 className="h-6 w-6" aria-hidden="true" />}
        title="لا توجد قنوات توصيل نشطة مرتبطة بهذا الفرع"
        description="اربط الفرع بشركات التوصيل أولًا لعرض المقارنة التجارية وعمر المستحقات غير المسوّاة."
      />
    );
  }

  const showTrainingNotice = isDemoMode || data.data_mode === "combined_training";
  const scorecardModeBadgeLabel = isDemoMode
    ? "تاريخ اصطناعي للعرض (SIM)"
    : data.data_mode === "combined_training"
      ? "سجل مشترك (أرشيف SIM + حي خارج الأرشيف)"
      : "بيانات حية متصلة";

  return (
    <div className="space-y-4" data-testid="partner-scorecard-panel">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="m-0 flex items-center gap-2 text-base font-bold text-[var(--color-text-primary)]">
              <Scale className="h-4 w-4 text-[var(--color-text-brand)]" aria-hidden="true" />
              أداء الشركاء التجاري وعمر المستحقات — {data.branch_name}
            </h2>
            <Badge
              variant={showTrainingNotice ? "info" : "success"}
              data-testid="scorecard-mode-badge"
            >
              {scorecardModeBadgeLabel}
            </Badge>
          </div>
          <p className="m-0 text-xs text-[var(--color-text-secondary)]">
            الفترة: <bdi dir="ltr">{data.window_start}</bdi> ← <bdi dir="ltr">{data.window_end}</bdi>{" "}
            (توقيت اليمن · آخر تحديث {format_datetime_ar(data.generated_at)})
          </p>
        </div>

        <label className="flex items-center gap-2 text-xs font-medium text-[var(--color-text-secondary)]">
          <span>فترة المقارنة</span>
          <select
            aria-label="فترة مقارنة الشركاء"
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            className="min-h-10 rounded-md border border-[var(--color-border-subtle)] bg-[var(--color-bg-surface)] px-3 text-sm text-[var(--color-text-primary)]"
          >
            <option value={30}>آخر 30 يومًا</option>
            <option value={90}>آخر 90 يومًا</option>
            <option value={180}>آخر 180 يومًا</option>
          </select>
        </label>
      </div>

      {showTrainingNotice ? (
        <div
          role="status"
          data-testid="scorecard-training-badge"
          className="flex items-start gap-2.5 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-warning-fg)]"
        >
          <Info className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <p className="m-0">
            <strong>
              {isDemoMode
                ? "تنبيه بيانات عرض اصطناعية (وضع /demo):"
                : "سجل مشترك بفصل زمني غير متداخل (أرشيف SIM + حي):"}
            </strong>{" "}
            {isDemoMode ? (
              <>
                تعتمد مؤشرات المقارنة أعلاه على بيانات عرض اصطناعية لا تمثل مبيعات أو تحويلات مالية فعلية. جدول{" "}
                <strong>عمر المستحقات غير المسوّاة</strong> أدناه يعتمد حصريًا على الطلبات الفعلية ودفتر التسويات ويستبعد تمامًا سجل{" "}
                <code>SIM</code>.
              </>
            ) : (
              <>
                تعتمد مؤشرات المقارنة التجارية أعلاه بتوقيت اليمن الأرشيف التاريخي الاصطناعي (SIM) خلال فترته الثابتة (
                <bdi dir="ltr">{SYNTHETIC_ARCHIVE_START}</bdi> ← <bdi dir="ltr">{SYNTHETIC_ARCHIVE_END}</bdi>
                ) وتضيف المبيعات الحية المتصلة خارجه فقط دون تداخل، ولا تمثل بيانات الأرشيف مبيعات أو تحويلات مالية فعلية. أما جدول{" "}
                <strong>عمر المستحقات غير المسوّاة</strong> أدناه فيعتمد حصريًا على الطلبات الفعلية ودفتر التسويات ويستبعد تمامًا سجل{" "}
                <code>SIM</code>.
              </>
            )}
          </p>
        </div>
      ) : null}

      <div className="grid gap-4 md:grid-cols-2">
        {data.partners.map((partner) => {
          const isUnavailable = partner.commission_status === "unavailable";
          return (
            <Card key={partner.partner_integration_id} data-testid={`scorecard-partner-${partner.partner_source_code}`}>
              <CardHeader className="space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <CardTitle className="text-base">{partner.partner_name}</CardTitle>
                  <Badge variant={isUnavailable ? "warning" : "info"}>
                    {isUnavailable
                      ? "صافي العائد: غير متوفر"
                      : `عمولة تقديرية ${partner.commission_rate ?? "—"}٪`}
                  </Badge>
                </div>
                <CardDescription>
                  الطلبات المؤهلة: <strong className="tabular-nums">{partner.eligible_orders_count}</strong> · الملغاة:{" "}
                  <strong className="tabular-nums">{partner.cancelled_orders_count}</strong>
                </CardDescription>
              </CardHeader>
              <CardContent className="grid grid-cols-2 gap-3 text-sm">
                <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-3">
                  <p className="m-0 text-xs text-[var(--color-text-secondary)]">مبيعات المطعم (دون التوصيل)</p>
                  <p className="m-0 mt-1 font-bold tabular-nums text-[var(--color-text-primary)]">
                    {format_money(partner.restaurant_sales_yer, { currency: data.currency })}
                  </p>
                </div>

                <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-3">
                  <p className="m-0 text-xs text-[var(--color-text-secondary)]">صافي العائد التقديري</p>
                  {isUnavailable ? (
                    <p className="m-0 mt-1 text-xs font-semibold text-[var(--color-status-warning-fg)]">
                      غير متوفر (لا يوجد اتفاق تسوية مفعّل)
                    </p>
                  ) : (
                    <>
                      <p className="m-0 mt-1 font-bold tabular-nums text-[var(--color-text-primary)]">
                        {format_money(partner.estimated_net_revenue_yer, { currency: data.currency })}
                      </p>
                      <p className="m-0 mt-0.5 text-[11px] tabular-nums text-[var(--color-text-muted)]">
                        عمولة تقديرية: {format_money(partner.estimated_commission_yer, { currency: data.currency })}
                      </p>
                    </>
                  )}
                </div>

                <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-3">
                  <p className="m-0 text-xs text-[var(--color-text-secondary)]">متوسط السلة (AOV)</p>
                  <p className="m-0 mt-1 font-bold tabular-nums text-[var(--color-text-primary)]">
                    {partner.aov_yer
                      ? format_money(partner.aov_yer, { currency: data.currency })
                      : "—"}
                  </p>
                </div>

                <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-3">
                  <p className="m-0 text-xs text-[var(--color-text-secondary)]">معدل الإلغاء</p>
                  <p className="m-0 mt-1 font-bold tabular-nums text-[var(--color-text-primary)]">
                    {format_rate_pct(partner.cancellation_rate)}
                  </p>
                  <p className="m-0 mt-0.5 text-[11px] tabular-nums text-[var(--color-text-muted)]">
                    البسط/المقام: {partner.cancellation_numerator} / {partner.cancellation_denominator}
                  </p>
                </div>
              </CardContent>
            </Card>
          );
        })}
      </div>

      <Card data-testid="scorecard-comparison-drivers">
        <CardHeader>
          <CardTitle className="text-base">تفسير الفروقات بين الشركاء</CardTitle>
          <CardDescription>
            مقارنة موضوعية مبنية على معايير العمولة، معدل الإلغاء، متوسط السلة، وتأخر المستحقات ضمن نفس الفرع والفترة.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-2.5 text-sm">
          {!data.comparison_available ? (
            <div className="flex items-start gap-2.5 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-3 text-xs text-[var(--color-status-warning-fg)]">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <p className="m-0">
                {data.comparison_insufficient_reason ??
                  "لا تتوفر عينة كافية للمقارنة العادلة بين الشركاء حاليًا."}
              </p>
            </div>
          ) : (
            <ul className="m-0 list-none space-y-2 p-0">
              {data.comparison_drivers.map((driver, idx) => (
                <li
                  key={`${driver.driver_code}-${idx}`}
                  className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-3"
                >
                  <p className="m-0 font-bold text-[var(--color-text-primary)]">{driver.title_ar}</p>
                  <p className="m-0 mt-1 text-xs leading-relaxed text-[var(--color-text-secondary)]">
                    {driver.summary_ar}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

      <Card data-testid="unsettled-balance-aging-card">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <Wallet className="h-4 w-4 text-[var(--color-text-brand)]" aria-hidden="true" />
            عمر المستحقات غير المسوّاة (Unsettled Balance Aging)
          </CardTitle>
          <CardDescription>
            يشمل الطلبات المؤهلة غير المدرجة في تسوية + المتبقي من التسويات المفتوحة (مسودة / معتمدة / مدفوعة جزئيًا) ويستبعد الملغاة وبيانات التدريب.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] text-start text-xs sm:text-sm tabular-nums">
              <thead>
                <tr className="border-b border-[var(--color-border-subtle)] text-[var(--color-text-secondary)]">
                  <th className="py-2 pe-3 text-start font-semibold">الشريك</th>
                  <th className="py-2 px-2 text-end font-semibold">0–7 أيام</th>
                  <th className="py-2 px-2 text-end font-semibold">8–15 يومًا</th>
                  <th className="py-2 px-2 text-end font-semibold">16–30 يومًا</th>
                  <th className="py-2 px-2 text-end font-semibold">أكثر من 30 يومًا</th>
                  <th className="py-2 px-2 text-end font-semibold">إجمالي غير مسوّى</th>
                  <th className="py-2 ps-2 text-end font-semibold">التسويات المفتوحة</th>
                </tr>
              </thead>
              <tbody>
                {data.partners.map((partner) => {
                  const ag = partner.unsettled_balance_aging;
                  return (
                    <tr
                      key={partner.partner_integration_id}
                      className="border-b border-[var(--color-border-subtle)] last:border-b-0"
                    >
                      <td className="py-2.5 pe-3 font-semibold text-[var(--color-text-primary)]">
                        {partner.partner_name}
                        <span className="block text-[11px] font-normal text-[var(--color-text-muted)]">
                          طلبات غير مفوترة: {ag.unclaimed_orders_count}
                        </span>
                      </td>
                      <td className="py-2.5 px-2 text-end">
                        {format_money(ag.bucket_0_7_days_yer, { currency: data.currency })}
                      </td>
                      <td className="py-2.5 px-2 text-end">
                        {format_money(ag.bucket_8_15_days_yer, { currency: data.currency })}
                      </td>
                      <td className="py-2.5 px-2 text-end">
                        {format_money(ag.bucket_16_30_days_yer, { currency: data.currency })}
                      </td>
                      <td className="py-2.5 px-2 text-end font-semibold text-[var(--color-status-danger-fg)]">
                        {format_money(ag.bucket_over_30_days_yer, { currency: data.currency })}
                      </td>
                      <td className="py-2.5 px-2 text-end font-bold text-[var(--color-text-primary)]">
                        {format_money(ag.total_unsettled_yer, { currency: data.currency })}
                      </td>
                      <td className="py-2.5 ps-2 text-end text-[var(--color-text-secondary)]">
                        {ag.open_settlements_count}
                        {ag.open_settlements_count > 0 ? (
                          <span className="block text-[11px] text-[var(--color-text-muted)]">
                            مسودة {ag.draft_settlements_count} · معتمدة {ag.approved_settlements_count} · جزئية {ag.partially_paid_settlements_count}
                          </span>
                        ) : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
