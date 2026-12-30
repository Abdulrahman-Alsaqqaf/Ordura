import { count_ar, ORDER_FORMS } from "@/lib/plural_ar";
import { CheckCircle2, AlertTriangle, ArrowLeft } from "lucide-react";
import { Link } from "react-router-dom";
import type { OrderPartnerCountDTO } from "@/api/api_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { Skeleton } from "@/components/ui/skeleton";

export interface ChannelBreakdownProps {
  readonly partners: readonly OrderPartnerCountDTO[];
  /** Orders inside the selected period; partner shares are computed against this number. */
  readonly periodOrders: number;
  readonly periodLabel: string;
  readonly loading: boolean;
  readonly selected: string | null;
  readonly onSelect: (code: string | null) => void;
  readonly syncIssueCount?: number;
}

/**
 * Refined white luxury card displaying partner shares of the selected period (وصّلي / لقمة)
 * with Emerald progress bars and a calm outbound sync status footer linking to `/catalog/sync`.
 */
export function ChannelBreakdown({
  partners,
  periodOrders,
  periodLabel,
  loading,
  selected,
  onSelect,
  syncIssueCount = 0,
}: ChannelBreakdownProps) {
  return (
    <section
      aria-label="الطلبات حسب شركة التوصيل"
      className="flex min-w-0 flex-col rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-5 shadow-[var(--elevation-raised)] sm:p-6"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="space-y-0.5">
          <h2 className="m-0 text-base font-bold text-[var(--color-text-primary)]">
            قنوات التوصيل
          </h2>
          <p className="m-0 text-xs text-[var(--color-text-secondary)]">
            {`توزيع طلبات ${periodLabel} (${periodOrders.toLocaleString("en-US")}) · اضغط للتصفية`}
          </p>
        </div>
      </div>

      <div className="mt-5 flex-1 space-y-3">
        {loading ? (
          <div className="space-y-3">
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
          </div>
        ) : partners.length === 0 ? (
          <p className="m-0 py-6 text-center text-sm text-[var(--color-text-muted)]">
            لا توجد طلبات في هذه الفترة.
          </p>
        ) : (
          partners.map((channel) => {
            const isSelected = selected === channel.source_code;
            const widthPct = Math.min(Math.max(channel.share_pct, 0), 100);
            return (
              <button
                key={channel.source_code}
                type="button"
                aria-pressed={isSelected}
                onClick={() => onSelect(isSelected ? null : channel.source_code)}
                className={
                  "flex w-full cursor-pointer items-center gap-3 rounded-[var(--primitive-radius-lg)] border p-3 text-start transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] " +
                  (isSelected
                    ? "border-[var(--color-border-brand)] bg-[var(--color-bg-brand-subtle)]"
                    : "border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)]/60 hover:border-[var(--color-border-default)] hover:bg-[var(--color-bg-subtle)]/70")
                }
              >
                <PartnerMonogram code={channel.source_code} name={channel.source_name} size="md" />
                <div className="min-w-0 flex-1 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
                    <span className="font-semibold text-[var(--color-text-primary)]">
                      {channel.source_name}
                    </span>
                    <span className="tabular-nums text-xs font-semibold text-[var(--color-text-secondary)]">
                      <strong className="text-sm text-[var(--color-text-primary)]">
                        {count_ar(channel.order_count, ORDER_FORMS)}
                      </strong>{" "}
                      · {channel.share_pct}%
                    </span>
                  </div>
                  <div className="h-2 overflow-hidden rounded-full bg-[var(--color-bg-subtle)]">
                    <div
                      className="animate-ordura-grow h-full rounded-full bg-[var(--color-action-primary)] motion-safe:transition-[width] motion-safe:duration-300"
                      style={{ width: `${widthPct}%` }}
                    />
                  </div>
                </div>
              </button>
            );
          })
        )}
      </div>

      {/* Calm Sync Status Footer */}
      <Link
        to="/catalog/sync"
        className="mt-5 flex items-center justify-between gap-2 border-t border-[var(--color-border-subtle)] pt-3.5 text-xs transition-colors hover:text-[var(--color-text-brand)]"
      >
        {syncIssueCount > 0 ? (
          <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--color-status-warning-fg)]">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            {syncIssueCount} تحديث مزامنة بحاجة لمراجعة
          </span>
        ) : (
          <span className="inline-flex items-center gap-1.5 font-medium text-[var(--color-status-success-fg)]">
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            المزامنة متصلة ونشطة
          </span>
        )}
        <span className="inline-flex items-center gap-1 font-semibold text-[var(--color-text-brand)]">
          حالة المزامنة
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
        </span>
      </Link>
    </section>
  );
}
