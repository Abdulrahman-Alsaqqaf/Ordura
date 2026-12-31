import { OctagonX } from "lucide-react";
import type { OrderOpsQueueItemDTO } from "@/api/order_ops_types";
import { Button } from "@/components/ui/button";
import { type EvaluatedOpsAction, short_order_number, summarize_lines_ar } from "@/features/cashier/order_ops_constants";

export interface CashierStoppedOrdersProps {
  readonly items: readonly OrderOpsQueueItemDTO[];
  readonly busyOrderIds: ReadonlySet<string>;
  readonly stop_action_for: (item: OrderOpsQueueItemDTO) => EvaluatedOpsAction | null;
  readonly onOpen: (orderId: string) => void;
  readonly onStopped: (item: OrderOpsQueueItemDTO, action: EvaluatedOpsAction) => void;
}

/** Orders the kitchen must stop, above the board so they never look like orders to prepare. */
export function CashierStoppedOrders({ items, busyOrderIds, stop_action_for, onOpen, onStopped }: CashierStoppedOrdersProps) {
  return (
    <section
      role="alert"
      aria-label="طلبات أوقفوا تجهيزها"
      className="mx-3 mt-3 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] sm:mx-4"
    >
      <h2 className="m-0 flex items-center gap-2 px-3 pt-2.5 text-base font-bold text-[var(--color-status-danger-fg)]">
        <OctagonX className="size-5 shrink-0" aria-hidden="true" />
        ألغتها شركة التوصيل، أوقفوا التجهيز
      </h2>
      <ul className="m-0 list-none divide-y divide-[var(--color-status-danger-border)] px-3 pb-1">
        {items.map((item) => {
          const action = stop_action_for(item);
          return (
            <li key={item.order_id} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-2">
              <button
                type="button"
                onClick={() => onOpen(item.order_id)}
                aria-label={`تفاصيل الطلب ${item.external_order_id}`}
                className="min-h-11 cursor-pointer text-xl font-bold tabular-nums text-[var(--color-text-primary)]"
              >
                <span className="ltr-isolate">{short_order_number(item.external_order_id)}</span>
              </button>
              <span className="min-w-0 flex-1 text-sm text-[var(--color-text-primary)]">
                {[item.source_name, summarize_lines_ar(item.lines ?? [])].filter(Boolean).join("، ")}
              </span>
              {action ? (
                <Button
                  variant="outline"
                  isLoading={busyOrderIds.has(item.order_id)}
                  onClick={() => onStopped(item, action)}
                  className="min-h-11 bg-[var(--color-bg-surface)] px-4 text-sm font-semibold"
                >
                  أوقفنا التجهيز
                </Button>
              ) : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
