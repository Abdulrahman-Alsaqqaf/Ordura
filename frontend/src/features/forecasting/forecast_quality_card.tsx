import { AlertTriangle, Award, CheckCircle2, Clock, LineChart } from "lucide-react";
import type { ForecastEvaluationSummaryDTO } from "@/api/api_types";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { forecast_model_label } from "@/features/forecasting/forecast_model_label";
import { format_datetime_ar } from "@/lib/format_datetime";

const CONFIDENCE_META: Readonly<
  Record<
    string,
    { readonly labelAr: string; readonly variant: "success" | "info" | "warning" | "neutral" }
  >
> = {
  HIGH: { labelAr: "ثقة مرتفعة", variant: "success" },
  MEDIUM: { labelAr: "ثقة متوسطة", variant: "info" },
  LOW: { labelAr: "ثقة منخفضة", variant: "warning" },
  INSUFFICIENT_DATA: { labelAr: "بيانات غير كافية", variant: "warning" },
};

export interface ForecastQualityCardProps {
  readonly evaluation?: ForecastEvaluationSummaryDTO | null;
  readonly isTrainingOverlay?: boolean;
  readonly sourceMode?: "live" | "training" | "combined" | "combined_requested";
}

function format_wape_pct(wape: number | null | undefined): string {
  if (wape === null || wape === undefined || Number.isNaN(wape)) {
    return "—";
  }
  return `${(wape * 100).toFixed(1)}٪`;
}

function format_mae(mae: number | null | undefined): string {
  if (mae === null || mae === undefined || Number.isNaN(mae)) {
    return "—";
  }
  return `${mae.toFixed(2)} وحدة/يوم`;
}

/**
 * Displays out-of-sample forecast quality (`MAE` / `WAPE` — strictly never `MAPE`),
 * champion vs mandatory `SeasonalNaive(7)` baseline comparison, `Asia/Aden` data freshness,
 * and explicit `INSUFFICIENT_DATA` status with reason (`IE-DF-001/005/006`).
 */
export function ForecastQualityCard({
  evaluation,
  isTrainingOverlay = false,
  sourceMode,
}: ForecastQualityCardProps) {
  if (!evaluation) {
    return null;
  }

  const effectiveSourceMode = sourceMode ?? (isTrainingOverlay ? "combined_requested" : "live");

  const isInsufficient =
    evaluation.status === "INSUFFICIENT_DATA" ||
    evaluation.confidence_level === "INSUFFICIENT_DATA";
  const confMeta =
    CONFIDENCE_META[evaluation.confidence_level] ?? CONFIDENCE_META.INSUFFICIENT_DATA!;

  const freshnessLabel = evaluation.data_freshness_at
    ? format_datetime_ar(evaluation.data_freshness_at)
    : "غير متوفر";

  return (
    <Card data-testid="forecast-quality-card">
      <CardHeader className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <LineChart className="h-4 w-4 text-[var(--color-text-brand)]" aria-hidden="true" />
            <CardTitle className="text-base">جودة التوقعات</CardTitle>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant={confMeta.variant}>{confMeta.labelAr}</Badge>
            {evaluation.beats_baseline === true ? (
              <Badge variant="success">
                <Award className="h-3 w-3" aria-hidden="true" />
                متفوق على خط الأساس
              </Badge>
            ) : evaluation.beats_baseline === false ? (
              <Badge variant="neutral">
                <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                خط الأساس المعتمد
              </Badge>
            ) : null}
            {effectiveSourceMode === "training" ? (
              <Badge variant="info" data-testid="forecast-quality-source-badge">
                سجل تاريخي للمعاينة
              </Badge>
            ) : effectiveSourceMode === "combined" ? (
              <Badge variant="info" data-testid="forecast-quality-source-badge">
                سجل مشترك
              </Badge>
            ) : effectiveSourceMode === "combined_requested" ? (
              <Badge variant="info" data-testid="forecast-quality-source-badge">
                اختيار المصدر: سجل مشترك
              </Badge>
            ) : (
              <Badge variant="success" data-testid="forecast-quality-source-badge">
                بيانات حية متصلة
              </Badge>
            )}
          </div>
        </div>
        <CardDescription>
          تقييم دوري لدقة التوقعات مقارنةً بالأنماط السابقة لمبيعات الفرع.
        </CardDescription>
      </CardHeader>

      <CardContent className="space-y-3 text-sm">
        {isInsufficient ? (
          <div
            role="status"
            data-testid="forecast-insufficient-banner"
            className="flex items-start gap-2.5 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-warning-fg)]"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <div className="space-y-1">
              <p className="m-0 font-bold">بيانات غير كافية للتقييم الكامل</p>
              <p className="m-0">
                {evaluation.insufficient_data_reason ??
                  "لا تتوفر بيانات تاريخية كافية لحساب دقة التوقعات بدقة؛ يُعتمد المتوسط الأسبوعي السابق مؤقتًا."}
              </p>
            </div>
          </div>
        ) : null}

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-3">
            <p className="m-0 flex items-center gap-1 text-xs text-[var(--color-text-secondary)]">
              <Clock className="h-3.5 w-3.5" aria-hidden="true" />
              حداثة البيانات (توقيت اليمن)
            </p>
            <p className="m-0 mt-1 font-bold tabular-nums text-[var(--color-text-primary)]">
              {freshnessLabel}
            </p>
            <p className="m-0 mt-0.5 text-[11px] tabular-nums text-[var(--color-text-muted)]">
              نقاط التقييم: {evaluation.evaluated_points}
            </p>
          </div>

          <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-3">
            <p className="m-0 text-xs text-[var(--color-text-secondary)]">حالة الاعتماد</p>
            <p className="m-0 mt-1 font-bold text-[var(--color-text-primary)]">
              {confMeta.labelAr}
            </p>
            <p className="m-0 mt-0.5 text-[11px] text-[var(--color-text-muted)]">
              {evaluation.beats_baseline === true
                ? "تفوق التوقع المعتمد على المقارنة الأسبوعية."
                : "يُراجع الأداء تلقائيًا مع كل طلب جديد."}
            </p>
          </div>
        </div>

        <details
          data-testid="forecast-quality-technical-details"
          className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)] px-3 py-2 text-xs"
        >
          <summary className="cursor-pointer select-none font-semibold text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]">
            تفاصيل الدقة الفنية
          </summary>
          <div className="mt-3 space-y-3">
            <p className="m-0 text-[11px] leading-relaxed text-[var(--color-text-muted)]">
              تقييم خارج العينة عبر 3 نوافذ متدرجة مقارنةً بخط الأساس الإلزامي{" "}
              <bdi dir="ltr">{evaluation.baseline_model}</bdi> — يُستخدم مقياس WAPE بدلًا من MAPE لتفادي تشوّه أيام الطلب الصفري.
            </p>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-3">
                <p className="m-0 text-xs text-[var(--color-text-secondary)]">النموذج الفائز</p>
                <p className="m-0 mt-1 font-bold text-[var(--color-text-primary)]">
                  {forecast_model_label(evaluation.winning_model)}
                </p>
                <p className="m-0 mt-0.5 text-[11px] text-[var(--color-text-muted)]">
                  خط الأساس: <bdi dir="ltr">{evaluation.baseline_model}</bdi>
                </p>
              </div>

              <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-3">
                <p className="m-0 text-xs text-[var(--color-text-secondary)]">متوسط الخطأ المطلق (MAE)</p>
                <p className="m-0 mt-1 font-bold tabular-nums text-[var(--color-text-primary)]">
                  {format_mae(evaluation.mae)}
                </p>
                {evaluation.baseline_mae !== null && evaluation.baseline_mae !== undefined ? (
                  <p className="m-0 mt-0.5 text-[11px] tabular-nums text-[var(--color-text-muted)]">
                    خط الأساس: {format_mae(evaluation.baseline_mae)}
                  </p>
                ) : null}
              </div>

              <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-3">
                <p className="m-0 text-xs text-[var(--color-text-secondary)]">نسبة الخطأ الموزون (WAPE)</p>
                <p className="m-0 mt-1 font-bold tabular-nums text-[var(--color-text-primary)]">
                  {format_wape_pct(evaluation.wape)}
                </p>
                {evaluation.baseline_wape !== null && evaluation.baseline_wape !== undefined ? (
                  <p className="m-0 mt-0.5 text-[11px] tabular-nums text-[var(--color-text-muted)]">
                    خط الأساس: {format_wape_pct(evaluation.baseline_wape)}
                  </p>
                ) : null}
              </div>
            </div>
          </div>
        </details>

        {evaluation.rationale && !isInsufficient ? (
          <p className="m-0 text-xs text-[var(--color-text-secondary)]">{evaluation.rationale}</p>
        ) : null}
      </CardContent>
    </Card>
  );
}
