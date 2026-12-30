import { display_order_reference } from "@/lib/order_reference";
import { restaurant_amount } from "@/lib/format_money";
import { Building2, Clock, Eye, Package } from "lucide-react";
import { Link } from "react-router-dom";
import type { OrderSummaryDTO } from "@/api/api_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { Button } from "@/components/ui/button";
import { OrderFlagsBadges, OrderStatusBadge } from "@/features/orders/order_status_badge";
import { cn } from "@/lib/cn";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money } from "@/lib/format_money";

function format_compact_datetime(iso: string): string {
  return format_datetime_ar(iso).replace("، ", " ").replace(", ", " ");
}

export interface OrdersCardGridProps {
  readonly orders: readonly OrderSummaryDTO[];
  readonly returnSearch: string;
  readonly isFetching?: boolean;
  readonly embedded?: boolean;
}

/**
 * Strictly read-only operational card grid for Orders (`F5.6 Wave 3`).
 * Uses ONLY `OrderSummaryDTO` fields from API Contract v2.3.0 — zero mutation controls,
 * zero fabricated line items, zero invented metrics.
 */
export function OrdersCardGrid({
  orders,
  returnSearch,
  isFetching = false,
  embedded = false,
}: OrdersCardGridProps) {
  return (
    <div
      data-testid="orders-card-grid"
      className={cn(
        "grid grid-cols-1 gap-3.5 md:grid-cols-2 xl:grid-cols-3 transition-opacity duration-[var(--primitive-duration-fast)]",
        embedded && "p-4 sm:p-5",
        isFetching && "opacity-75",
      )}
    >
      {orders.map((order) => {
        const detailHref = `/orders/${encodeURIComponent(order.id)}`;
        return (
          <article
            key={order.id}
            className="flex flex-col justify-between gap-3 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-surface)] p-4 shadow-[var(--elevation-surface)] transition-[border-color,box-shadow] duration-[var(--primitive-duration-fast)] hover:border-[var(--color-border-brand)] hover:shadow-[var(--elevation-raised)]"
          >
            <div className="space-y-3">
              {/* Header: Partner monogram, order ID & canonical status */}
              <div className="flex items-start justify-between gap-2.5">
                <div className="flex min-w-0 items-center gap-2.5">
                  <PartnerMonogram code={order.source_code} name={order.source_name} size="md" />
                  <div className="min-w-0 space-y-0.5">
                    <Link
                      to={detailHref}
                      state={{ returnSearch }}
                      className="ltr-isolate inline-flex max-w-full items-center truncate rounded-[var(--primitive-radius-sm)] bg-[var(--color-bg-brand-subtle)]/75 px-2 py-0.5 font-mono text-xs font-semibold text-[var(--color-text-brand)] transition-colors hover:bg-[var(--color-bg-brand-subtle)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] whitespace-nowrap"
                    >
                      {display_order_reference(order.external_order_id)}
                    </Link>
                    <div className="text-xs leading-snug text-[var(--color-text-secondary)]">
                      <span className="font-medium text-[var(--color-text-primary)]">
                        {order.source_name}
                      </span>
                      <span className="ltr-isolate block truncate font-mono text-[var(--color-text-muted)]" title={order.source_code}>
                        {order.source_code}
                      </span>
                    </div>
                  </div>
                </div>
                <span className="shrink-0">
                  <OrderStatusBadge status={order.status} />
                </span>
              </div>

              {/* Quality warning / conflict flags when present */}
              <OrderFlagsBadges
                hasQualityWarning={order.has_quality_warning}
                statusConflict={order.status_conflict}
              />

              {/* Branch & timing summary */}
              <div className="flex items-start gap-2 text-xs text-[var(--color-text-secondary)]">
                <Building2
                  className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--color-text-brand)]"
                  aria-hidden="true"
                />
                <div className="min-w-0 leading-snug">
                  <span className="font-medium text-[var(--color-text-primary)]">
                    {order.branch_name}
                  </span>{" "}
                  <span className="ltr-isolate inline-block whitespace-nowrap font-mono text-[var(--color-text-muted)]">
                    ({order.branch_code})
                  </span>
                </div>
              </div>

              {/* Money, items count & independent timestamps */}
              <dl className="m-0 grid grid-cols-2 gap-2.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)]/75 p-3 text-xs">
                <div className="space-y-0.5">
                  <dt className="text-[var(--color-text-muted)]">الإجمالي</dt>
                  <dd className="m-0 text-sm font-bold tabular-nums whitespace-nowrap text-[var(--color-text-primary)]">
                    {format_money(restaurant_amount(order), { currency: order.currency })}
                  </dd>
                </div>
                <div className="space-y-0.5">
                  <dt className="text-[var(--color-text-muted)]">الأصناف</dt>
                  <dd className="m-0 inline-flex items-center gap-1 text-sm font-semibold tabular-nums text-[var(--color-text-primary)]">
                    <Package
                      className="h-3.5 w-3.5 text-[var(--color-text-muted)]"
                      aria-hidden="true"
                    />
                    {order.items_count} {order.items_count === 1 ? "صنف" : "أصناف"}
                  </dd>
                </div>
                <div className="space-y-0.5">
                  <dt className="inline-flex items-center gap-1 text-[var(--color-text-muted)]">
                    <Clock className="h-3 w-3 shrink-0" aria-hidden="true" />
                    وقت الطلب
                  </dt>
                  <dd className="m-0 tabular-nums whitespace-nowrap text-[var(--color-text-secondary)]">
                    {format_compact_datetime(order.placed_at)}
                  </dd>
                </div>
                <div className="space-y-0.5">
                  <dt className="inline-flex items-center gap-1 text-[var(--color-text-muted)]">
                    <Clock className="h-3 w-3 shrink-0" aria-hidden="true" />
                    آخر تحديث
                  </dt>
                  <dd className="m-0 tabular-nums whitespace-nowrap text-[var(--color-text-secondary)]">
                    {format_compact_datetime(order.status_event_time)}
                  </dd>
                </div>
              </dl>
            </div>

            {/* Read-only detail navigation */}
            <Button asChild variant="outline" size="sm" className="min-h-[38px] w-full">
              <Link
                to={detailHref}
                state={{ returnSearch }}
                aria-label={`عرض تفاصيل الطلب ${display_order_reference(order.external_order_id)}`}
              >
                <Eye className="h-4 w-4" aria-hidden="true" />
                عرض التفاصيل
              </Link>
            </Button>
          </article>
        );
      })}
    </div>
  );
}
