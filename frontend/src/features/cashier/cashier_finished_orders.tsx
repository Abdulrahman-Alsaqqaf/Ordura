import type { OperationalOrderStatus, OrderOpsQueueItemDTO, PaginatedOrderOpsResponse } from "@/api/order_ops_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { Badge } from "@/components/ui/badge";
import { order_value_ar } from "@/features/cashier/cashier_order_board";
import {
  is_withdrawn_before_acceptance,
  OPERATIONAL_STATUS_META,
  short_order_number,
  summarize_lines_ar,
  WITHDRAWN_META,
} from "@/features/cashier/order_ops_constants";
import { OrdersPagination } from "@/features/orders/orders_table";
import { cn } from "@/lib/cn";
import { format_queue_time } from "@/lib/format_datetime";

const FINISHED_FILTERS: ReadonlyArray<{ readonly value: OperationalOrderStatus | ""; readonly labelAr: string }> = [
  { value: "", labelAr: "الكل" },
  { value: "HANDED_TO_COURIER", labelAr: "سُلّمت للمندوب" },
  { value: "REJECTED", labelAr: "مرفوضة" },
  { value: "CANCELLED_EXCEPTION", labelAr: "ملغاة" },
];

export interface CashierFinishedOrdersProps {
  readonly queue: PaginatedOrderOpsResponse;
  readonly items: readonly OrderOpsQueueItemDTO[];
  readonly status: OperationalOrderStatus | "";
  readonly openOrderId: string | null;
  readonly isFetching: boolean;
  readonly onStatusChange: (status: OperationalOrderStatus | "") => void;
  readonly onPageChange: (page: number) => void;
  readonly onOpen: (orderId: string) => void;
}

export function CashierFinishedOrders({
  queue,
  items,
  status,
  openOrderId,
  isFetching,
  onStatusChange,
  onPageChange,
  onOpen,
}: CashierFinishedOrdersProps) {
  return (
    <div className="min-w-0 flex-1 space-y-3 p-3 sm:p-4 lg:overflow-y-auto">
      <div role="group" aria-label="نتيجة الطلب" className="flex flex-wrap gap-2">
        {FINISHED_FILTERS.map((filter) => (
          <button
            key={filter.value || "all"}
            type="button"
            aria-pressed={status === filter.value}
            onClick={() => onStatusChange(filter.value)}
            className={cn(
              "min-h-11 cursor-pointer rounded-full border px-4 text-sm font-semibold",
              status === filter.value
                ? "border-[var(--color-action-primary)] bg-[var(--color-bg-brand-subtle)] text-[var(--color-text-brand)]"
                : "border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)]",
            )}
          >
            {filter.labelAr}
          </button>
        ))}
      </div>

      {items.length === 0 ? (
        <p className="m-0 rounded-[var(--primitive-radius-md)] border border-dashed border-[var(--color-border-default)] px-4 py-10 text-center text-sm text-[var(--color-text-secondary)]">
          لا توجد طلبات منتهية هنا بعد.
        </p>
      ) : (
        <>
          <ul className="m-0 list-none divide-y divide-[var(--color-border-subtle)] overflow-hidden rounded-[var(--primitive-radius-md)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-0">
            {items.map((item) => (
              <li key={item.order_id}>
                <button
                  type="button"
                  aria-expanded={item.order_id === openOrderId}
                  aria-label={`تفاصيل الطلب ${item.external_order_id}`}
                  onClick={() => onOpen(item.order_id)}
                  className={cn(
                    "grid w-full cursor-pointer grid-cols-[auto_1fr_auto] items-center gap-x-4 gap-y-1 px-4 py-3 text-start text-sm focus-visible:-outline-offset-2 md:grid-cols-[4.5rem_minmax(8rem,1fr)_minmax(0,2fr)_7rem_9rem]",
                    item.order_id === openOrderId
                      ? "bg-[var(--color-bg-brand-subtle)]"
                      : "hover:bg-[var(--color-bg-canvas)]",
                  )}
                >
                  <span className="ltr-isolate text-xl font-bold tabular-nums text-[var(--color-text-primary)]">
                    {short_order_number(item.external_order_id)}
                  </span>
                  <span className="flex min-w-0 items-center gap-2 text-[var(--color-text-secondary)]">
                    {item.source_code ? <PartnerMonogram code={item.source_code} size="sm" decorative /> : null}
                    <span className="truncate">{format_queue_time(item.updated_at)}</span>
                  </span>
                  <span className="truncate text-[var(--color-text-primary)] max-md:order-last max-md:col-span-3">
                    {summarize_lines_ar(item.lines ?? [])}
                  </span>
                  <span className="font-bold tabular-nums whitespace-nowrap max-md:hidden">{order_value_ar(item)}</span>
                  <span className="justify-self-end">
                    {is_withdrawn_before_acceptance(item) ? (
                      <Badge variant={WITHDRAWN_META.badgeVariant} dot>
                        {WITHDRAWN_META.shortLabelAr}
                      </Badge>
                    ) : (
                      <Badge variant={OPERATIONAL_STATUS_META[item.operational_status].badgeVariant} dot>
                        {OPERATIONAL_STATUS_META[item.operational_status].shortLabelAr}
                      </Badge>
                    )}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          <OrdersPagination
            page={queue.page}
            pageSize={queue.page_size}
            total={queue.total}
            totalPages={queue.total_pages}
            isFetching={isFetching}
            onPageChange={onPageChange}
          />
        </>
      )}
    </div>
  );
}
