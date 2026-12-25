import {
  CheckCircle2,
  ChevronDown,
  Clock,
  History,
  SkipForward,
  XCircle,
} from "lucide-react";
import type { OrderStatusHistoryEntryDTO } from "@/api/api_types";
import { is_api_error } from "@/api/api_error";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  format_clock_skew_ar,
  get_order_status_meta,
  ORDER_IGNORED_REASON_LABELS_AR,
  ORDER_ORIGIN_LABELS_AR,
  ORDER_TRANSITION_KIND_LABELS_AR,
} from "@/features/orders/order_labels";
import { OrderStatusBadge } from "@/features/orders/order_status_badge";
import { format_datetime_ar } from "@/lib/format_datetime";

function format_clock_skew_ms_code(clockSkewMs: number): string {
  if (clockSkewMs === 0) {
    return "0 ms";
  }
  const absMs = Math.abs(clockSkewMs);
  const sign = clockSkewMs > 0 ? "+" : "-";
  return `${sign}${absMs} ms`;
}

function ClockSkewDisplay({ clockSkewMs }: { readonly clockSkewMs: number }) {
  if (clockSkewMs === 0) {
    return <span title="0 ms">{format_clock_skew_ar(0)}</span>;
  }
  const absMs = Math.abs(clockSkewMs);
  const sign = clockSkewMs > 0 ? "+" : "-";
  const msTooltip = `${sign}${absMs} ms`;
  if (absMs >= 1000) {
    const seconds = (absMs / 1000).toFixed(absMs % 1000 === 0 ? 0 : 1);
    return (
      <span title={msTooltip}>
        <span className="ltr-isolate">{sign}{seconds}</span>{" "}
        <span>ثانية</span>
      </span>
    );
  }
  return (
    <span title={msTooltip}>
      <span className="ltr-isolate">{sign}{absMs}</span>{" "}
      <span>مللي ثانية</span>
    </span>
  );
}

export interface OrderStatusTimelineProps {
  readonly entries: readonly OrderStatusHistoryEntryDTO[] | undefined;
  readonly isPending: boolean;
  readonly isError: boolean;
  readonly error: unknown;
  readonly onRetry: () => void;
}

export function OrderStatusTimeline({
  entries,
  isPending,
  isError,
  error,
  onRetry,
}: OrderStatusTimelineProps) {
  return (
    <Card>
      <CardHeader className="pb-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle>الخط الزمني لحالات الطلب</CardTitle>
            <CardDescription>
              سجل تراكمي لجميع الأحداث الواردة بترتيب زمني حتمي، شاملاً الانتقالات المطبّقة
              والأحداث المسجّلة دون تغيير الحالة النهائية.
            </CardDescription>
          </div>
          {entries ? (
            <Badge variant="brand" className="tabular-nums">
              {entries.length} حدث
            </Badge>
          ) : null}
        </div>
      </CardHeader>

      <CardContent>
        {isPending ? (
          <div className="space-y-3" role="status" aria-label="جارٍ تحميل الخط الزمني">
            {Array.from({ length: 3 }).map((_, index) => (
              <div
                key={index}
                className="space-y-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] p-4"
              >
                <Skeleton className="h-4 w-44" />
                <Skeleton className="h-3.5 w-72" />
              </div>
            ))}
          </div>
        ) : isError ? (
          <ErrorState
            title="تعذّر تحميل الخط الزمني"
            description={
              is_api_error(error)
                ? error.userMessageAr
                : "تعذّر تحميل الخط الزمني لحالات الطلب."
            }
            onRetry={onRetry}
            retryLabel="إعادة محاولة تحميل الخط الزمني"
            className="py-7"
          />
        ) : !entries || entries.length === 0 ? (
          <EmptyState
            icon={<History className="h-5 w-5" aria-hidden="true" />}
            title="لا توجد أحداث مسجّلة بعد"
            description="لم تُسجّل انتقالات حالة في سجل هذا الطلب حتى الآن."
          />
        ) : (
          <ol className="relative m-0 list-none space-y-4 border-s-2 border-[var(--color-border-subtle)] ps-6">
            {entries.map((entry) => {
              const previousLabel = entry.previous_status
                ? get_order_status_meta(entry.previous_status).labelAr
                : null;
              const isApplied = entry.applied;

              return (
                <li key={entry.id} className="relative">
                  {/* Timeline node dot */}
                  <span
                    aria-hidden="true"
                    className={
                      isApplied
                        ? "absolute -start-[33px] top-3.5 flex h-4 w-4 items-center justify-center rounded-full border-2 border-[var(--color-bg-surface)] bg-[var(--color-action-primary)] shadow-[var(--elevation-surface)]"
                        : "absolute -start-[33px] top-3.5 flex h-4 w-4 items-center justify-center rounded-full border-2 border-[var(--color-bg-surface)] bg-[var(--color-status-danger-fg)] shadow-[var(--elevation-surface)]"
                    }
                  />

                  <div
                    className={
                      isApplied
                        ? "space-y-3 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)]/55 p-4"
                        : "space-y-3 rounded-[var(--primitive-radius-md)] border border-dashed border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)]/45 p-4"
                    }
                  >
                    {/* Top row: transition & applied status badges */}
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        {previousLabel ? (
                          <span className="text-xs font-medium text-[var(--color-text-muted)]">
                            {previousLabel} ←
                          </span>
                        ) : null}
                        <OrderStatusBadge status={entry.status} />

                        {isApplied ? (
                          <Badge variant="success">
                            <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                            مطبّق
                          </Badge>
                        ) : (
                          <Badge variant="danger">
                            <XCircle className="h-3 w-3" aria-hidden="true" />
                            مسجّل دون تطبيق
                          </Badge>
                        )}

                        {entry.transition_kind ? (
                          <Badge
                            variant={
                              entry.transition_kind === "SKIPPED_STATES"
                                ? "warning"
                                : "neutral"
                            }
                          >
                            {entry.transition_kind === "SKIPPED_STATES" ? (
                              <SkipForward className="h-3 w-3" aria-hidden="true" />
                            ) : null}
                            {ORDER_TRANSITION_KIND_LABELS_AR[entry.transition_kind]}
                          </Badge>
                        ) : null}
                      </div>

                      <span className="text-xs font-medium text-[var(--color-text-muted)]">
                        {ORDER_ORIGIN_LABELS_AR[entry.origin]}
                      </span>
                    </div>

                    {/* Ignored reason explanation (for applied=false events) */}
                    {!isApplied && entry.ignored_reason ? (
                      <div className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] px-3 py-2 text-xs text-[var(--color-status-danger-fg)]">
                        <strong>سبب عدم التطبيق: </strong>
                        {ORDER_IGNORED_REASON_LABELS_AR[entry.ignored_reason]}
                      </div>
                    ) : null}

                    {/* Timestamps */}
                    <dl className="m-0 grid grid-cols-1 gap-x-4 gap-y-2 text-xs sm:grid-cols-3">
                      <div>
                        <dt className="inline text-[var(--color-text-muted)]">وقت الحدث: </dt>
                        <dd className="m-0 inline tabular-nums font-medium text-[var(--color-text-primary)]">
                          {format_datetime_ar(entry.event_time)}
                        </dd>
                      </div>
                      <div>
                        <dt className="inline text-[var(--color-text-muted)]">وقت الاستلام: </dt>
                        <dd className="m-0 inline tabular-nums text-[var(--color-text-secondary)]">
                          {format_datetime_ar(entry.received_at)}
                        </dd>
                      </div>
                      <div className="flex items-center gap-1">
                        <Clock className="h-3 w-3 shrink-0 text-[var(--color-text-muted)]" aria-hidden="true" />
                        <dt className="inline text-[var(--color-text-muted)]">انحراف الساعة: </dt>
                        <dd className="m-0 inline tabular-nums text-[var(--color-text-secondary)]">
                          <ClockSkewDisplay clockSkewMs={entry.clock_skew_ms} />
                        </dd>
                      </div>
                    </dl>

                    {/* Collapsed-by-default technical details (Option A) */}
                    <details className="group border-t border-[var(--color-border-subtle)]/70 pt-2">
                      <summary className="inline-flex cursor-pointer list-none items-center gap-1 rounded-[var(--primitive-radius-sm)] text-xs font-medium text-[var(--color-text-muted)] select-none hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] [&::-webkit-details-marker]:hidden">
                        <ChevronDown
                          className="h-3.5 w-3.5 shrink-0 transition-transform group-open:rotate-180"
                          aria-hidden="true"
                        />
                        تفاصيل الحدث التقنية
                      </summary>
                      <dl className="m-0 mt-2.5 grid grid-cols-1 gap-x-4 gap-y-1.5 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-surface)] px-3 py-2 text-xs sm:grid-cols-2">
                        <div>
                          <dt className="inline text-[var(--color-text-muted)]">الحالة الخام وإصدار التعيين: </dt>
                          <dd className="m-0 inline text-[var(--color-text-secondary)]">
                            <span className="ltr-isolate font-mono">
                              {entry.source_status_raw ?? "—"}
                              {entry.mapping_version != null
                                ? ` (v${entry.mapping_version})`
                                : ""}
                            </span>
                          </dd>
                        </div>
                        <div>
                          <dt className="inline text-[var(--color-text-muted)]">انحراف الساعة الدقيق: </dt>
                          <dd className="m-0 inline tabular-nums text-[var(--color-text-secondary)]">
                            <span className="ltr-isolate font-mono">
                              {format_clock_skew_ms_code(entry.clock_skew_ms)}
                            </span>
                          </dd>
                        </div>
                        <div>
                          <dt className="inline text-[var(--color-text-muted)]">رمز مصدر الحدث: </dt>
                          <dd className="m-0 inline text-[var(--color-text-secondary)]">
                            <span className="ltr-isolate font-mono">{entry.origin}</span>
                          </dd>
                        </div>
                        {!isApplied && entry.ignored_reason ? (
                          <div>
                            <dt className="inline text-[var(--color-text-muted)]">رمز سبب عدم التطبيق: </dt>
                            <dd className="m-0 inline text-[var(--color-text-secondary)]">
                              <span className="ltr-isolate font-mono">{entry.ignored_reason}</span>
                            </dd>
                          </div>
                        ) : null}
                      </dl>
                    </details>
                  </div>
                </li>
              );
            })}
          </ol>
        )}
      </CardContent>
    </Card>
  );
}
