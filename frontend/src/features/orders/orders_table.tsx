import { display_order_reference } from "@/lib/order_reference";
import { restaurant_amount } from "@/lib/format_money";
import {
  Building2,
  ChevronLeft,
  ChevronRight,
  Clock,
  Eye,
  Package,
  Store,
} from "lucide-react";
import { Link } from "react-router-dom";
import type { OrderSummaryDTO } from "@/api/api_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { OrderFlagsBadges, OrderStatusBadge } from "@/features/orders/order_status_badge";
import { cn } from "@/lib/cn";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money } from "@/lib/format_money";

function format_compact_datetime(iso: string): string {
  const formatted = format_datetime_ar(iso);
  return formatted.replace("، ", " ").replace(", ", " ");
}

export function OrdersTableSkeleton({ embedded = false }: { readonly embedded?: boolean } = {}) {
  return (
    <div
      aria-label="جارٍ تحميل الطلبات"
      role="status"
      className={cn(
        "space-y-3 p-4",
        !embedded &&
          "rounded-[var(--comp-card-radius)] border border-[var(--color-border-subtle)] bg-[var(--comp-card-bg)]",
      )}
    >
      {Array.from({ length: 5 }).map((_, index) => (
        <div
          key={`row-skel-${index}`}
          className="flex flex-col gap-2 border-b border-[var(--color-border-subtle)] pb-3 last:border-b-0 last:pb-0 sm:flex-row sm:items-center sm:justify-between"
        >
          <div className="space-y-1.5">
            <Skeleton className="h-4 w-36" />
            <Skeleton className="h-3.5 w-48" />
          </div>
          <div className="flex items-center gap-3">
            <Skeleton className="h-6 w-24 rounded-full" />
            <Skeleton className="h-5 w-20" />
          </div>
        </div>
      ))}
    </div>
  );
}

export interface OrdersTableProps {
  readonly orders: readonly OrderSummaryDTO[];
  readonly returnSearch: string;
  readonly isFetching?: boolean;
  readonly embedded?: boolean;
}

/**
 * Reorganized 6-column Orders table (`F5.4 Priority 1` + `F5.6 Wave 3` PartnerMonogram & unified Card)
 * guaranteeing ZERO horizontal overflow natively at `1024px`, `1280px`, and `1440px`,
 * while preserving ALL 9 order fields & actions:
 * 1. الطلب والشريك (`external_order_id`, `source_name`, `source_code`, `PartnerMonogram`)
 * 2. الفرع (`branch_name`, `branch_code` nowrap)
 * 3. الحالة (`status`, quality warning, status conflict)
 * 4. الإجمالي والأصناف (`total_amount`, `items_count`)
 * 5. الوقت (`placed_at`, `status_event_time`)
 * 6. التفاصيل (accessible link button)
 *
 * Mobile & Tablet (`< 1024px`): full-fidelity card grid preserving ALL 9 fields & touch targets.
 */
export function OrdersTable({
  orders,
  returnSearch,
  isFetching = false,
  embedded = false,
}: OrdersTableProps) {
  return (
    <div
      className={cn(
        "transition-opacity duration-[var(--primitive-duration-fast)]",
        isFetching && "opacity-75",
      )}
    >
      {/* Desktop Table View (>= 1024px) — 6 compact operational columns, zero overflow */}
      <div
        className={cn(
          "hidden lg:block",
          !embedded &&
            "rounded-[var(--comp-card-radius)] border border-[var(--color-border-subtle)] bg-[var(--comp-card-bg)]",
        )}
      >
        <table className="w-full table-auto border-collapse text-start text-sm">
          <thead>
            <tr className="border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)]/55 text-xs font-semibold text-[var(--color-text-secondary)]">
              <th
                scope="col"
                className={cn(
                  "px-2.5 py-3 text-start whitespace-nowrap xl:px-3.5",
                  !embedded && "first:rounded-ts-[var(--comp-card-radius)]",
                )}
              >
                الطلب والشريك
              </th>
              <th scope="col" className="px-2.5 py-3 text-start whitespace-nowrap xl:px-3.5">
                الفرع
              </th>
              <th scope="col" className="px-2.5 py-3 text-start whitespace-nowrap xl:px-3.5">
                الحالة
              </th>
              <th scope="col" className="px-2.5 py-3 text-start whitespace-nowrap xl:px-3.5">
                الإجمالي
              </th>
              <th scope="col" className="px-2.5 py-3 text-start whitespace-nowrap xl:px-3.5">
                الوقت
              </th>
              <th
                scope="col"
                className={cn(
                  "px-2.5 py-3 text-end whitespace-nowrap xl:px-3.5",
                  !embedded && "last:rounded-te-[var(--comp-card-radius)]",
                )}
              >
                التفاصيل
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--color-border-subtle)]">
            {orders.map((order) => {
              const detailHref = `/orders/${encodeURIComponent(order.id)}`;
              return (
                <tr
                  key={order.id}
                  className="transition-colors duration-[var(--primitive-duration-fast)] hover:bg-[var(--color-bg-canvas)]/70"
                >
                  {/* 1. Order ID + Delivery Partner */}
                  <td className="px-2.5 py-3 align-middle xl:px-3.5">
                    <div className="flex min-w-0 items-center gap-2.5">
                      <PartnerMonogram
                        code={order.source_code}
                        name={order.source_name}
                        size="sm"
                        className="hidden xl:inline-flex"
                      />
                      <div className="min-w-0 space-y-1">
                        <div className="text-start">
                          <Link
                            to={detailHref}
                            state={{ returnSearch }}
                            className="ltr-isolate inline-flex items-center rounded-[var(--primitive-radius-sm)] bg-[var(--color-bg-brand-subtle)]/70 px-2 py-0.5 font-mono text-xs font-semibold text-[var(--color-text-brand)] transition-colors hover:bg-[var(--color-bg-brand-subtle)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] whitespace-nowrap"
                          >
                            {display_order_reference(order.external_order_id)}
                          </Link>
                        </div>
                        <div className="text-xs leading-snug text-[var(--color-text-secondary)]">
                          <span className="font-medium text-[var(--color-text-primary)]">
                            {order.source_name}
                          </span>
                          <span className="hidden text-[var(--color-text-muted)] xl:inline">
                            {" "}
                            (<span className="ltr-isolate font-mono">{order.source_code}</span>)
                          </span>
                        </div>
                      </div>
                    </div>
                  </td>

                  {/* 2. Branch */}
                  <td className="px-2.5 py-3 align-middle xl:px-3.5">
                    <div className="min-w-0 space-y-0.5 leading-snug">
                      <p className="m-0 text-xs font-medium text-[var(--color-text-primary)] xl:text-sm">
                        {order.branch_name}
                      </p>
                      <div className="text-start">
                        <span className="ltr-isolate inline-block whitespace-nowrap font-mono text-xs text-[var(--color-text-muted)]">
                          {order.branch_code}
                        </span>
                      </div>
                    </div>
                  </td>

                  {/* 3. Status & Flags */}
                  <td className="px-2.5 py-3 align-middle xl:px-3.5">
                    <div className="flex flex-col items-start gap-1">
                      <OrderStatusBadge status={order.status} />
                      <OrderFlagsBadges
                        hasQualityWarning={order.has_quality_warning}
                        statusConflict={order.status_conflict}
                      />
                    </div>
                  </td>

                  {/* 4. Total Amount & Items Count */}
                  <td className="px-2.5 py-3 align-middle whitespace-nowrap xl:px-3.5">
                    <div className="space-y-0.5 tabular-nums">
                      <span className="block text-xs font-bold text-[var(--color-text-primary)] xl:text-sm">
                        {format_money(restaurant_amount(order), { currency: order.currency })}
                      </span>
                      <span className="block text-xs text-[var(--color-text-muted)]">
                        {order.items_count} {order.items_count === 1 ? "صنف" : "أصناف"}
                      </span>
                    </div>
                  </td>

                  {/* 5. Placed Time & Last Status Event Time */}
                  <td className="px-2.5 py-3 align-middle xl:px-3.5">
                    <div className="space-y-0.5 text-xs tabular-nums leading-snug">
                      <span className="block font-medium text-[var(--color-text-primary)] whitespace-nowrap">
                        {format_compact_datetime(order.placed_at)}
                      </span>
                      <span className="block text-[var(--color-text-muted)] whitespace-nowrap">
                        تحديث: {format_compact_datetime(order.status_event_time)}
                      </span>
                    </div>
                  </td>

                  {/* 6. Accessible Details Action */}
                  <td className="px-2.5 py-3 align-middle text-end whitespace-nowrap xl:px-3.5">
                    <Button asChild variant="outline" size="sm">
                      <Link
                        to={detailHref}
                        state={{ returnSearch }}
                        aria-label={`عرض تفاصيل الطلب ${display_order_reference(order.external_order_id)}`}
                      >
                        <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                        عرض
                      </Link>
                    </Button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* Mobile & Tablet Full-Fidelity Card Grid (< 1024px) */}
      <div className={cn("grid grid-cols-1 gap-3 md:grid-cols-2 lg:hidden", embedded && "p-4")}>
        {orders.map((order) => {
          const detailHref = `/orders/${encodeURIComponent(order.id)}`;
          return (
            <Card key={order.id} className="overflow-hidden">
              <CardContent className="space-y-3 pt-4 pb-4">
                {/* Card Top: Partner Monogram, External Order ID & Status */}
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <PartnerMonogram
                      code={order.source_code}
                      name={order.source_name}
                      size="sm"
                    />
                    <Link
                      to={detailHref}
                      state={{ returnSearch }}
                      className="ltr-isolate inline-flex max-w-full items-center truncate rounded-[var(--primitive-radius-sm)] bg-[var(--color-bg-brand-subtle)]/75 px-2 py-0.5 font-mono text-sm font-semibold text-[var(--color-text-brand)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)]"
                    >
                      {display_order_reference(order.external_order_id)}
                    </Link>
                  </div>
                  <OrderStatusBadge status={order.status} />
                </div>

                {/* Quality / Conflict Flags */}
                <OrderFlagsBadges
                  hasQualityWarning={order.has_quality_warning}
                  statusConflict={order.status_conflict}
                />

                {/* Partner & Branch Metadata */}
                <div className="grid grid-cols-1 gap-2 text-xs">
                  <div className="flex items-start gap-2">
                    <Store
                      className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--color-text-brand)]"
                      aria-hidden="true"
                    />
                    <div className="min-w-0">
                      <span className="font-medium text-[var(--color-text-primary)]">
                        {order.source_name}
                      </span>{" "}
                      <span className="text-[var(--color-text-muted)]">
                        (<span className="ltr-isolate font-mono">{order.source_code}</span>)
                      </span>
                    </div>
                  </div>

                  <div className="flex items-start gap-2">
                    <Building2
                      className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--color-text-brand)]"
                      aria-hidden="true"
                    />
                    <div className="min-w-0">
                      <span className="font-medium text-[var(--color-text-primary)]">
                        {order.branch_name}
                      </span>{" "}
                      <span className="text-[var(--color-text-muted)]">
                        (<span className="ltr-isolate font-mono">{order.branch_code}</span>)
                      </span>
                    </div>
                  </div>
                </div>

                {/* Financials, Items & Timestamps Box (preserves ALL 9 columns) */}
                <dl className="m-0 grid grid-cols-2 gap-2.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)] p-3 text-xs">
                  <div className="space-y-0.5">
                    <dt className="text-[var(--color-text-muted)]">الإجمالي</dt>
                    <dd className="m-0 text-sm font-bold tabular-nums text-[var(--color-text-primary)] whitespace-nowrap">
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
                      {order.items_count}
                    </dd>
                  </div>
                  <div className="space-y-0.5">
                    <dt className="inline-flex items-center gap-1 text-[var(--color-text-muted)]">
                      <Clock className="h-3 w-3 shrink-0" aria-hidden="true" />
                      وقت الطلب
                    </dt>
                    <dd className="m-0 tabular-nums text-[var(--color-text-secondary)]">
                      {format_datetime_ar(order.placed_at)}
                    </dd>
                  </div>
                  <div className="space-y-0.5">
                    <dt className="inline-flex items-center gap-1 text-[var(--color-text-muted)]">
                      <Clock className="h-3 w-3 shrink-0" aria-hidden="true" />
                      آخر تحديث حالة
                    </dt>
                    <dd className="m-0 tabular-nums text-[var(--color-text-secondary)]">
                      {format_datetime_ar(order.status_event_time)}
                    </dd>
                  </div>
                </dl>

                {/* Touch-friendly Action */}
                <Button asChild variant="outline" size="sm" className="min-h-[40px] w-full">
                  <Link
                    to={detailHref}
                    state={{ returnSearch }}
                    aria-label={`عرض تفاصيل الطلب ${display_order_reference(order.external_order_id)}`}
                  >
                    <Eye className="h-4 w-4" aria-hidden="true" />
                    عرض التفاصيل
                  </Link>
                </Button>
              </CardContent>
            </Card>
          );
        })}
      </div>
    </div>
  );
}

export interface OrdersPaginationProps {
  readonly page: number;
  readonly pageSize: number;
  readonly total: number;
  readonly totalPages: number;
  readonly isFetching: boolean;
  readonly onPageChange: (nextPage: number) => void;
}

export function OrdersPagination({
  page,
  pageSize,
  total,
  totalPages,
  isFetching,
  onPageChange,
}: OrdersPaginationProps) {
  if (total <= 0) {
    return null;
  }

  const effectiveTotalPages = Math.max(1, totalPages);
  const isOutOfRange = page > effectiveTotalPages;
  const rawStart = (page - 1) * pageSize + 1;
  const endItem = Math.min(page * pageSize, total);
  const startItem = isOutOfRange ? 0 : Math.min(rawStart, endItem);
  const previousPage = isOutOfRange
    ? effectiveTotalPages
    : Math.max(1, page - 1);

  return (
    <nav
      aria-label="التنقل بين صفحات الطلبات"
      className="flex flex-col items-stretch justify-between gap-3 text-xs text-[var(--color-text-secondary)] sm:flex-row sm:items-center w-full"
    >
      <p className="m-0 text-center tabular-nums sm:text-start">
        {isOutOfRange ? (
          <>
            لا توجد عناصر في الصفحة{" "}
            <strong className="text-[var(--color-text-primary)]">{page}</strong> من إجمالي{" "}
            <strong className="text-[var(--color-text-primary)]">{total}</strong> طلب
          </>
        ) : (
          <>
            عرض{" "}
            <strong className="text-[var(--color-text-primary)]">
              {startItem}–{endItem}
            </strong>{" "}
            من إجمالي <strong className="text-[var(--color-text-primary)]">{total}</strong> طلب
            {" · "}
            <span>{`صفحة ${page} من ${effectiveTotalPages}`}</span>
          </>
        )}
      </p>

      <div className="flex items-center justify-center gap-2 sm:justify-end">
        <Button
          variant="outline"
          size="sm"
          disabled={page <= 1 || isFetching}
          onClick={() => onPageChange(previousPage)}
          className="min-h-[38px]"
        >
          <ChevronRight className="h-4 w-4" aria-hidden="true" />
          السابق
        </Button>

        <Button
          variant="outline"
          size="sm"
          disabled={page >= effectiveTotalPages || isFetching}
          onClick={() => onPageChange(page + 1)}
          className="min-h-[38px]"
        >
          التالي
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />
        </Button>
      </div>
    </nav>
  );
}
