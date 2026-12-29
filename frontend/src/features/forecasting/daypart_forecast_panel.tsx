import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Clock, Info, Layers, ShieldAlert, TrendingUp } from "lucide-react";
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

export interface DaypartForecastPanelProps {
  readonly branchId: string;
  readonly includeTraining?: boolean;
  readonly isDemoMode?: boolean;
}

function format_pct(val: number | null | undefined): string {
  if (val === null || val === undefined) {
    return "—";
  }
  return `${val.toFixed(1)}٪`;
}

function format_wape(val: number | null | undefined): string {
  if (val === null || val === undefined) {
    return "—";
  }
  return `${(val * 100).toFixed(1)}٪`;
}

/**
 * Strictly read-only, lazy-mounted Daypart Demand Forecasting & Channel Comparison tab
 * (`IE-DF-003` & `IE-DF-004`) inside Forecast & Performance.
 *
 * Isolation guarantees:
 * - Mounted ONLY when the user selects the «فترات العمل والقنوات» tab.
 * - Independent TanStack Query key (`retry: false`) with localized `403` / error UI so
 *   primary `/analytics`, `/forecasting`, and `/demo` views are never disrupted.
 * - Explicitly distinguishes synthetic/demo display summaries from real live forecasts.
 */
export function DaypartForecastPanel({
  branchId,
  includeTraining = false,
  isDemoMode = false,
}: DaypartForecastPanelProps) {
  const { user } = use_auth();
  const client = use_api_client();
  const [horizonDays, setHorizonDays] = useState<number>(7);

  const isCashier = user?.role === "CASHIER";
  const queryEnabled =
    !isCashier &&
    Boolean(user?.tenant_id) &&
    Boolean(branchId) &&
    Boolean(client.get_daypart_insights);

  const daypartQuery = useQuery({
    queryKey: [
      "m1-daypart-insights",
      user?.tenant_id,
      user?.id,
      branchId,
      horizonDays,
      includeTraining,
    ],
    queryFn: ({ signal }) =>
      client.get_daypart_insights!(
        { branch_id: branchId, horizon_days: horizonDays, include_training: includeTraining },
        { signal },
      ),
    enabled: queryEnabled,
    retry: false,
  });

  if (isCashier) {
    return (
      <Card data-testid="daypart-insights-forbidden">
        <CardContent className="flex items-start gap-3 p-5 text-sm">
          <ShieldAlert
            className="mt-0.5 h-5 w-5 shrink-0 text-[var(--color-status-warning-fg)]"
            aria-hidden="true"
          />
          <div className="space-y-1">
            <p className="m-0 font-bold text-[var(--color-text-primary)]">
              صلاحية تحليل الطلب مطلوبة لعرض فترات العمل والقنوات
            </p>
            <p className="m-0 text-[var(--color-text-secondary)]">
              تقتصر شاشة توقع فترات العمل ومقارنة القنوات على مدير المطعم ومشرف الفرع المخوّل بصلاحية{" "}
              <code>orders.read</code> ولا تُعرض لحساب الكاشير.
            </p>
          </div>
        </CardContent>
      </Card>
    );
  }

  if (daypartQuery.isPending) {
    return (
      <div className="space-y-3" aria-busy="true">
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-52 w-full" />
      </div>
    );
  }

  if (daypartQuery.isError) {
    const err = daypartQuery.error;
    if (is_api_error(err) && err.status === 403) {
      return (
        <Card data-testid="daypart-insights-forbidden">
          <CardContent className="flex items-start gap-3 p-5 text-sm">
            <ShieldAlert
              className="mt-0.5 h-5 w-5 shrink-0 text-[var(--color-status-warning-fg)]"
              aria-hidden="true"
            />
            <div className="space-y-1">
              <p className="m-0 font-bold text-[var(--color-text-primary)]">
                لا تملك صلاحية عرض توقعات فترات العمل لهذا الفرع
              </p>
              <p className="m-0 text-[var(--color-text-secondary)]">
                يتطلب هذا القسم صلاحية عرض الطلبات (<code>orders.read</code>) على الفرع المحدد.
              </p>
            </div>
          </CardContent>
        </Card>
      );
    }
    return (
      <ErrorState
        title="تعذّر تحميل توقعات فترات العمل ومقارنة القنوات"
        description="حدث خطأ أثناء تحليل فترات العمل أو توزيع الطلب حسب شركات التوصيل."
        onRetry={() => {
          void daypartQuery.refetch();
        }}
      />
    );
  }

  const data = daypartQuery.data;
  if (!data || data.dayparts.length === 0) {
    return (
      <EmptyState
        icon={<Clock className="h-6 w-6" aria-hidden="true" />}
        title="لا توجد بيانات فترات عمل متاحة بعد"
        description="ستظهر فترات العمل ومقارنة القنوات بمجرد تسجيل طلبات مؤهلة للفرع."
      />
    );
  }

  const showDemoOrTrainingBadge = isDemoMode || data.is_training_overlay;
  const cc = data.channel_comparison;
  const modeBadgeLabel = isDemoMode
    ? "تاريخ اصطناعي للعرض (SIM)"
    : data.is_training_overlay
      ? "سجل مشترك (أرشيف SIM + حي خارج الأرشيف)"
      : "بيانات حية متصلة";

  return (
    <div className="space-y-4" data-testid="daypart-forecast-panel">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="m-0 flex items-center gap-2 text-base font-bold text-[var(--color-text-primary)]">
              <Clock className="h-4 w-4 text-[var(--color-text-brand)]" aria-hidden="true" />
              توقع فترات العمل ومقارنة القنوات — {data.branch_name}
            </h2>
            <Badge
              variant={showDemoOrTrainingBadge ? "info" : "success"}
              data-testid="daypart-mode-badge"
            >
              {modeBadgeLabel}
            </Badge>
          </div>
          <p className="m-0 text-xs text-[var(--color-text-secondary)]">
            توقيت اليمن · النافذة:{" "}
            <bdi dir="ltr">{data.window_start}</bdi> ← <bdi dir="ltr">{data.window_end}</bdi> ·
            خط الأساس <code>{data.baseline_model}</code>
            {data.data_freshness_at
              ? ` · حداثة البيانات ${format_datetime_ar(data.data_freshness_at)}`
              : ""}
          </p>
        </div>

        <label className="flex items-center gap-2 text-xs font-medium text-[var(--color-text-secondary)]">
          <span>أفق التوقع</span>
          <select
            aria-label="أفق توقع فترات العمل"
            value={horizonDays}
            onChange={(e) => setHorizonDays(Number(e.target.value))}
            className="min-h-10 rounded-md border border-[var(--color-border-subtle)] bg-[var(--color-bg-surface)] px-3 text-sm text-[var(--color-text-primary)]"
          >
            <option value={7}>7 أيام قادمة</option>
            <option value={14}>14 يومًا قادمًا</option>
          </select>
        </label>
      </div>

      {showDemoOrTrainingBadge ? (
        <div
          role="status"
          data-testid="daypart-demo-disclaimer"
          className="flex items-start gap-2.5 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-warning-fg)]"
        >
          <Info className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <p className="m-0">
            <strong>
              {isDemoMode
                ? "تلخيص بيانات عرض اصطناعية (وضع /demo):"
                : "سجل مشترك بفصل زمني غير متداخل (أرشيف SIM + حي):"}
            </strong>{" "}
            {isDemoMode
              ? "الأرقام وتوزيع ساعات الطلب هنا تلخيص لبيانات عرض اصطناعية وليست قياسًا ميدانيًا فعليًا؛ يظهر التنبؤ الحي الحقيقي لفترات العمل عند الاتصال ببيانات المطعم الفعلية."
              : (
                <>
                  يعتمد السجل المشترك بتوقيت اليمن الأرشيف التاريخي الاصطناعي (SIM) خلال فترته الثابتة (
                  <bdi dir="ltr">{SYNTHETIC_ARCHIVE_START}</bdi> ← <bdi dir="ltr">{SYNTHETIC_ARCHIVE_END}</bdi>
                  ) ويضيف المبيعات الحية المتصلة خارجه فقط دون تداخل. الأرشيف الاصطناعي مرجع تحليلي لا يمثل مبيعات فعلية؛
                  ولعرض المبيعات الحية وحدها (بما فيها أي طلبات داخل فترة الأرشيف) اختر «مبيعات الكاشير».
                </>
              )}
          </p>
        </div>
      ) : null}

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {data.dayparts.map((dp) => {
          const isInactive = dp.status === "INACTIVE_WINDOW";
          const isInsufficient =
            dp.status === "INSUFFICIENT_DATA" ||
            (dp.status === "OK" &&
              (dp.next_day_forecast === null || dp.next_day_forecast === undefined));
          return (
            <Card key={dp.daypart_code} data-testid={`daypart-card-${dp.daypart_code}`}>
              <CardHeader className="space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <CardTitle className="text-base">
                    {dp.label_ar}{" "}
                    <span className="text-xs font-normal text-[var(--color-text-muted)]">
                      (<bdi dir="ltr">{dp.window_label_local}</bdi>)
                    </span>
                  </CardTitle>
                  {isInactive ? (
                    <Badge variant="neutral">فترة غير نشطة</Badge>
                  ) : isInsufficient ? (
                    <Badge variant="warning">بيانات غير كافية</Badge>
                  ) : (
                    <Badge variant="success">توقع نشط</Badge>
                  )}
                </div>
                <CardDescription>
                  الطلبات التاريخية:{" "}
                  <strong className="tabular-nums">{dp.observed_orders_count}</strong> (
                  {format_pct(dp.observed_order_share_pct)}) · أيام النشاط:{" "}
                  <strong className="tabular-nums">{dp.active_days_count}</strong>
                </CardDescription>
              </CardHeader>

              <CardContent className="space-y-3 text-sm">
                {isInactive || isInsufficient ? (
                  <div
                    role="status"
                    className="flex items-start gap-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-2.5 text-xs text-[var(--color-text-secondary)]"
                  >
                    <AlertTriangle
                      className="mt-0.5 h-4 w-4 shrink-0 text-[var(--color-status-warning-fg)]"
                      aria-hidden="true"
                    />
                    <p className="m-0">
                      {dp.insufficient_data_reason ??
                        (isInactive
                          ? "فترة غير نشطة — لا توجد طلبات مؤهلة في هذه النافذة."
                          : "لا تتوفر عينة كافية لتوليد توقع موثوق لهذه الفترة.")}
                    </p>
                  </div>
                ) : (
                  <>
                    <div className="grid grid-cols-2 gap-2.5">
                      <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-2.5">
                        <p className="m-0 text-xs text-[var(--color-text-secondary)]">
                          توقع اليوم القادم
                        </p>
                        <p className="m-0 mt-1 text-base font-bold tabular-nums text-[var(--color-text-primary)]">
                          {dp.next_day_forecast !== null && dp.next_day_forecast !== undefined
                            ? `${dp.next_day_forecast.toFixed(1)} طلب`
                            : "—"}
                        </p>
                      </div>

                      <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-2.5">
                        <p className="m-0 text-xs text-[var(--color-text-secondary)]">
                          إجمالي {data.horizon_days} أيام
                        </p>
                        <p className="m-0 mt-1 text-base font-bold tabular-nums text-[var(--color-text-primary)]">
                          {dp.horizon_forecast_total !== null &&
                          dp.horizon_forecast_total !== undefined
                            ? `${dp.horizon_forecast_total.toFixed(1)} طلب`
                            : "—"}
                        </p>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--color-text-secondary)]">
                      {dp.mae !== null &&
                      dp.mae !== undefined &&
                      dp.wape !== null &&
                      dp.wape !== undefined ? (
                        <Badge variant="neutral">
                          MAE {dp.mae.toFixed(2)} · WAPE {format_wape(dp.wape)}
                        </Badge>
                      ) : (
                        <Badge variant="warning">تقييم MAE/WAPE غير كافٍ</Badge>
                      )}
                      {dp.seven_day_forecast_total !== null &&
                      dp.seven_day_forecast_total !== undefined &&
                      data.horizon_days !== 7 ? (
                        <span className="tabular-nums">
                          7 أيام: {dp.seven_day_forecast_total.toFixed(1)}
                        </span>
                      ) : null}
                    </div>
                  </>
                )}

                {dp.top_items.length > 0 ? (
                  <div className="space-y-1.5 border-t border-[var(--color-border-subtle)] pt-2.5">
                    <p className="m-0 flex items-center gap-1.5 text-xs font-semibold text-[var(--color-text-primary)]">
                      <TrendingUp className="h-3.5 w-3.5 text-[var(--color-text-brand)]" aria-hidden="true" />
                      أبرز الأصناف في فترة {dp.label_ar}
                    </p>
                    <ul className="m-0 list-none space-y-1 p-0 text-xs">
                      {dp.top_items.map((it) => (
                        <li
                          key={it.sku}
                          className="flex items-center justify-between gap-2 text-[var(--color-text-secondary)]"
                        >
                          <span className="truncate font-medium text-[var(--color-text-primary)]">
                            {it.name}
                          </span>
                          <span className="shrink-0 tabular-nums">
                            {it.status === "OK" &&
                            it.horizon_forecast_total !== null &&
                            it.horizon_forecast_total !== undefined
                              ? `متوقع ${it.horizon_forecast_total.toFixed(1)} وحدة`
                              : `${it.observed_quantity} وحدة (تاريخي)`}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
              </CardContent>
            </Card>
          );
        })}
      </div>

      <Card data-testid="daypart-channel-comparison-card">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <Layers className="h-4 w-4 text-[var(--color-text-brand)]" aria-hidden="true" />
            مقارنة قنوات التوصيل حسب فترات العمل
          </CardTitle>
          <CardDescription>
            مقارنة حجم الطلبات ونسبة المشاركة ومتوسط النشاط اليومي للشركاء على نفس الفرع ونفس النافذة الزمنية (
            {cc.total_eligible_orders} طلبًا مؤهلًا).
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          {!cc.comparison_available ? (
            <div
              role="status"
              data-testid="daypart-channel-comparison-unavailable"
              className="flex items-start gap-2.5 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-3 text-xs text-[var(--color-status-warning-fg)]"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <p className="m-0">
                {cc.comparison_insufficient_reason ?? "بيانات غير كافية للمقارنة بين القنوات."}
              </p>
            </div>
          ) : (
            <>
              {cc.summary_insights_ar.length > 0 ? (
                <ul className="m-0 list-none space-y-1.5 p-0 text-xs">
                  {cc.summary_insights_ar.map((line, i) => (
                    <li
                      key={i}
                      className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-2.5 text-[var(--color-text-primary)]"
                    >
                      {line}
                    </li>
                  ))}
                </ul>
              ) : null}

              <div className="overflow-x-auto">
                <table className="w-full min-w-[680px] text-start text-xs sm:text-sm tabular-nums">
                  <thead>
                    <tr className="border-b border-[var(--color-border-subtle)] text-[var(--color-text-secondary)]">
                      <th className="py-2 pe-3 text-start font-semibold">الشريك</th>
                      <th className="py-2 px-2 text-end font-semibold">الطلبات</th>
                      <th className="py-2 px-2 text-end font-semibold">الحصة</th>
                      <th className="py-2 px-2 text-end font-semibold">متوسط/يوم نشط</th>
                      <th className="py-2 px-2 text-start font-semibold">فترة الذروة</th>
                      <th className="py-2 px-2 text-end font-semibold">الصباح</th>
                      <th className="py-2 px-2 text-end font-semibold">الغداء</th>
                      <th className="py-2 px-2 text-end font-semibold">العصر</th>
                      <th className="py-2 px-2 text-end font-semibold">العشاء</th>
                      <th className="py-2 ps-2 text-end font-semibold">آخر الليل</th>
                    </tr>
                  </thead>
                  <tbody>
                    {cc.channels.map((ch) => {
                      const byCode = new Map(ch.daypart_breakdown.map((d) => [d.daypart_code, d]));
                      return (
                        <tr
                          key={ch.partner_integration_id}
                          className="border-b border-[var(--color-border-subtle)] last:border-b-0"
                        >
                          <td className="py-2.5 pe-3 font-semibold text-[var(--color-text-primary)]">
                            {ch.partner_name}
                            <span className="block text-[11px] font-normal text-[var(--color-text-muted)]">
                              {ch.active_days_count} يوم نشاط
                            </span>
                          </td>
                          <td className="py-2.5 px-2 text-end font-bold">{ch.orders_count}</td>
                          <td className="py-2.5 px-2 text-end">{format_pct(ch.order_share_pct)}</td>
                          <td className="py-2.5 px-2 text-end">
                            {ch.avg_active_day_orders.toFixed(1)}
                          </td>
                          <td className="py-2.5 px-2 text-start">
                            {ch.peak_daypart_label_ar ?? "—"}
                          </td>
                          {(["MORNING", "LUNCH", "AFTERNOON", "DINNER", "LATE_NIGHT"] as const).map(
                            (code) => {
                              const cell = byCode.get(code);
                              return (
                                <td key={code} className="py-2.5 px-2 text-end">
                                  {cell ? (
                                    <>
                                      <span>{cell.orders_count}</span>
                                      <span className="block text-[11px] text-[var(--color-text-muted)]">
                                        {format_pct(cell.daypart_channel_share_pct)}
                                      </span>
                                    </>
                                  ) : (
                                    "0"
                                  )}
                                </td>
                              );
                            },
                          )}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
