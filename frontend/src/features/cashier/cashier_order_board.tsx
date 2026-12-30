import { AlertTriangle, Clock } from "lucide-react";
import { useEffect, useState } from "react";
import type { OperationalOrderStatus, OrderOpsQueueItemDTO } from "@/api/order_ops_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { Button } from "@/components/ui/button";
import {
  type EvaluatedOpsAction,
  format_elapsed_ar,
  format_overdue_duration_ar,
  short_order_number,
} from "@/features/cashier/order_ops_constants";
import { cn } from "@/lib/cn";
import { format_money, restaurant_amount } from "@/lib/format_money";
import { count_ar, ITEM_FORMS } from "@/lib/plural_ar";
import { use_view_transition_value } from "@/lib/use_view_transition_value";

const MAX_TICKET_LINES = 3;

export interface BoardLane {
  readonly id: "new" | "kitchen" | "ready";
  readonly titleAr: string;
  readonly emptyAr: string;
  readonly statuses: readonly OperationalOrderStatus[];
  readonly markClass: string;
}

export const BOARD_LANES: readonly BoardLane[] = [
  {
    id: "new",
    titleAr: "جديدة",
    emptyAr: "لا توجد طلبات جديدة. سيظهر الطلب هنا مع تنبيه صوتي فور وصوله.",
    statuses: ["PENDING_RESTAURANT"],
    markClass: "bg-[var(--primitive-orange-500)]",
  },
  {
    id: "kitchen",
    titleAr: "في المطبخ",
    emptyAr: "المطبخ فارغ. الطلب الذي تقبله ينتقل إلى هنا.",
    statuses: ["ACCEPTED", "PREPARING"],
    markClass: "bg-[var(--primitive-teal-500)]",
  },
  {
    id: "ready",
    titleAr: "جاهزة للمندوب",
    emptyAr: "لا توجد طلبات تنتظر المندوب.",
    statuses: ["READY_FOR_PICKUP"],
    markClass: "bg-[var(--primitive-emerald-600)]",
  },
];

/** What the cashier must know about time at this step, and whether the order is late. */
export function describe_order_time(
  item: Pick<
    OrderOpsQueueItemDTO,
    "operational_status" | "accept_deadline_at" | "accepted_at" | "preparing_started_at" | "ready_at" | "updated_at"
  >,
  nowMs: number,
): { readonly textAr: string; readonly tone: "urgent" | "late" | "calm" } {
  switch (item.operational_status) {
    case "PENDING_RESTAURANT": {
      const left = Math.floor((Date.parse(item.accept_deadline_at) - nowMs) / 1000);
      if (left <= 0) return { textAr: format_overdue_duration_ar(-left), tone: "late" };
      const clock = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
      return { textAr: `بقي ${clock} للقبول`, tone: "urgent" };
    }
    case "ACCEPTED":
      return { textAr: `قُبل منذ ${format_elapsed_ar(item.accepted_at ?? item.updated_at, nowMs)}`, tone: "calm" };
    case "PREPARING":
      return {
        textAr: `يُجهَّز منذ ${format_elapsed_ar(item.preparing_started_at ?? item.updated_at, nowMs)}`,
        tone: "calm",
      };
    default:
      return { textAr: `جاهز منذ ${format_elapsed_ar(item.ready_at ?? item.updated_at, nowMs)}`, tone: "calm" };
  }
}

export function use_now_ms(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

export function order_value_ar(item: OrderOpsQueueItemDTO): string {
  if (!item.total_amount) return "—";
  return format_money(
    restaurant_amount({ total_amount: item.total_amount, delivery_fee: item.delivery_fee ?? null }),
    { currency: item.currency ?? "YER" },
  );
}

interface OrderTicketProps {
  readonly item: OrderOpsQueueItemDTO;
  readonly nowMs: number;
  readonly actions: readonly EvaluatedOpsAction[];
  readonly isOpen: boolean;
  readonly isNew: boolean;
  readonly isBusy: boolean;
  readonly branchName: string | null;
  readonly onOpen: () => void;
  readonly onAction: (action: EvaluatedOpsAction) => void;
}

function OrderTicket({ item, nowMs, actions, isOpen, isNew, isBusy, branchName, onOpen, onAction }: OrderTicketProps) {
  const time = describe_order_time(item, nowMs);
  const lines = item.lines ?? [];
  const hiddenLines = lines.length - MAX_TICKET_LINES;
  const permitted = actions.filter((action) => action.permitted);
  const primary = permitted.find((action) => !action.requiresReason);
  // Cancelling after acceptance is rare and final, so it stays inside the order details.
  const secondary = permitted.find(
    (action) => action.requiresReason && (action.targetStatus === "REJECTED" || item.cancelled_by_partner),
  );

  return (
    <article
      aria-label={`طلب ${item.external_order_id}`}
      data-testid={`ticket-${item.order_id}`}
      style={{ viewTransitionName: `ticket-${item.order_id}` }}
      className={cn(
        "@container relative rounded-[var(--primitive-radius-md)] border bg-[var(--color-bg-surface)] shadow-[var(--elevation-raised)]",
        isOpen
          ? "border-[var(--color-action-primary)] ring-1 ring-[var(--color-action-primary)]"
          : time.tone === "late" || item.cancelled_by_partner
            ? "border-[var(--color-status-danger-border)]"
            : "border-[var(--color-border-default)] hover:border-[var(--color-border-control)]",
        isNew && !isOpen && "ring-2 ring-[var(--primitive-orange-400)]",
      )}
    >
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5 px-3 pt-2.5">
        <button
          type="button"
          onClick={onOpen}
          aria-expanded={isOpen}
          aria-label={`تفاصيل الطلب ${item.external_order_id}`}
          className="cursor-pointer text-start after:absolute after:inset-0 after:rounded-[var(--primitive-radius-md)] focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-[var(--color-focus-ring)]"
        >
          <span className="ltr-isolate text-xl leading-none font-bold tabular-nums text-[var(--color-text-primary)]">
            {short_order_number(item.external_order_id)}
          </span>
        </button>
        <p
          data-testid={`ticket-time-${item.order_id}`}
          className={cn(
            "m-0 flex items-center gap-1 text-xs font-semibold tabular-nums @max-[17rem]:order-last @max-[17rem]:basis-full",
            time.tone === "late"
              ? "text-[var(--color-status-danger-fg)]"
              : time.tone === "urgent"
                ? "text-[var(--color-text-accent)]"
                : "text-[var(--color-text-secondary)]",
          )}
        >
          {time.tone === "late" ? (
            <AlertTriangle className="size-4 shrink-0" aria-hidden="true" />
          ) : (
            <Clock className="size-4 shrink-0" aria-hidden="true" />
          )}
          {time.textAr}
        </p>
        <span className="ms-auto flex min-w-0 items-center gap-1.5 text-xs text-[var(--color-text-secondary)]">
          <span className="truncate">{[item.source_name, branchName].filter(Boolean).join("، ")}</span>
          {item.source_code ? <PartnerMonogram code={item.source_code} size="sm" decorative /> : null}
        </span>
      </div>

      {item.cancelled_by_partner ? (
        <p className="m-0 mt-2 bg-[var(--color-status-danger-bg)] px-3 py-1.5 text-sm font-semibold text-[var(--color-status-danger-fg)]">
          ألغاه تطبيق التوصيل. أوقف التجهيز.
        </p>
      ) : null}

      <ul className="m-0 mt-2 list-none space-y-0.5 px-3 text-sm text-[var(--color-text-primary)]">
        {lines.slice(0, MAX_TICKET_LINES).map((line, index) => (
          <li key={`${line.item_name}-${index}`} className="flex gap-1.5 leading-snug">
            <span className="min-w-5 shrink-0 font-bold tabular-nums">{line.quantity}×</span>
            <span className="min-w-0 break-words">{line.item_name}</span>
          </li>
        ))}
        {hiddenLines > 0 ? (
          <li className="ps-6.5 text-xs text-[var(--color-text-secondary)]">
            و{count_ar(hiddenLines, ITEM_FORMS).replace("صنف واحد", "صنف آخر")}
          </li>
        ) : null}
      </ul>

      <div className="flex flex-wrap items-center gap-2 px-3 pt-2 pb-2.5">
        <span className="me-auto text-sm font-bold tabular-nums whitespace-nowrap text-[var(--color-text-primary)]">
          {order_value_ar(item)}
        </span>
        <div className="flex flex-wrap gap-2">
          {secondary ? (
            <Button
              variant="outline"
              disabled={isBusy}
              onClick={() => onAction(secondary)}
              className="relative z-10 min-h-10 px-3 text-sm text-[var(--color-status-danger-fg)]"
            >
              {secondary.targetStatus === "REJECTED" ? "رفض" : "إلغاء الطلب"}
            </Button>
          ) : null}
          {/* Accepting is the urgent step, so only new orders get the filled button. */}
          {primary ? (
            <Button
              isLoading={isBusy}
              variant={item.operational_status === "PENDING_RESTAURANT" ? "primary" : "outline"}
              onClick={() => onAction(primary)}
              className="relative z-10 min-h-10 px-3.5 text-sm font-semibold not-disabled:border-[var(--color-border-control)]"
            >
              {primary.labelAr}
            </Button>
          ) : null}
        </div>
      </div>
    </article>
  );
}

export interface CashierOrderBoardProps {
  readonly items: readonly OrderOpsQueueItemDTO[];
  readonly openOrderId: string | null;
  readonly newOrderIds: ReadonlySet<string>;
  readonly busyOrderIds: ReadonlySet<string>;
  readonly branchNames: ReadonlyMap<string, string> | null;
  readonly actions_for: (item: OrderOpsQueueItemDTO) => readonly EvaluatedOpsAction[];
  readonly onOpen: (orderId: string) => void;
  readonly onAction: (item: OrderOpsQueueItemDTO, action: EvaluatedOpsAction) => void;
}

/** The three steps of a delivery order side by side. Phones show one step at a time. */
export function CashierOrderBoard({
  items: latestItems,
  openOrderId,
  newOrderIds,
  busyOrderIds,
  branchNames,
  actions_for,
  onOpen,
  onAction,
}: CashierOrderBoardProps) {
  const nowMs = use_now_ms();
  // An order that changes step travels to its new lane instead of jumping there.
  const items = use_view_transition_value(
    latestItems,
    latestItems.map((item) => `${item.order_id}:${item.operational_status}`).join(),
  );
  const [phoneLane, setPhoneLane] = useState<BoardLane["id"]>("new");
  const lanes = BOARD_LANES.map((lane) => ({
    ...lane,
    orders: items.filter((item) => lane.statuses.includes(item.operational_status)),
  }));

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <div role="group" aria-label="مرحلة الطلب" className="grid grid-cols-3 gap-1 px-3 pt-3 lg:hidden">
        {lanes.map((lane) => (
          <button
            key={lane.id}
            type="button"
            aria-pressed={phoneLane === lane.id}
            onClick={() => setPhoneLane(lane.id)}
            className={cn(
              "flex min-h-14 cursor-pointer flex-col items-center justify-center rounded-[var(--primitive-radius-md)] border text-sm font-semibold transition-colors",
              phoneLane === lane.id
                ? "border-[var(--color-action-primary)] bg-[var(--color-bg-surface)] text-[var(--color-text-primary)]"
                : "border-transparent text-[var(--color-text-secondary)]",
            )}
          >
            <span className="text-lg leading-tight font-bold tabular-nums">{lane.orders.length}</span>
            {lane.titleAr}
          </button>
        ))}
      </div>

      <div className="grid min-h-0 flex-1 gap-4 p-3 sm:p-4 lg:grid-cols-3">
        {lanes.map((lane) => (
          <section
            key={lane.id}
            aria-labelledby={`lane-${lane.id}`}
            className={cn("min-h-0 flex-col lg:flex", phoneLane === lane.id ? "flex" : "hidden")}
          >
            <h2
              id={`lane-${lane.id}`}
              className="m-0 hidden items-center gap-2.5 pb-3 text-lg font-bold text-[var(--color-text-primary)] lg:flex"
            >
              <span className={cn("h-5 w-1.5 rounded-full", lane.markClass)} aria-hidden="true" />
              {lane.titleAr}
              <span className="tabular-nums text-[var(--color-text-secondary)]">{lane.orders.length}</span>
            </h2>
            {lane.orders.length === 0 ? (
              <p className="m-0 rounded-[var(--primitive-radius-md)] border border-dashed border-[var(--color-border-default)] px-4 py-8 text-center text-sm leading-relaxed text-[var(--color-text-secondary)]">
                {lane.emptyAr}
              </p>
            ) : (
              <div className="-mx-1 grid min-h-0 flex-1 auto-rows-max grid-cols-[repeat(auto-fill,minmax(min(16rem,100%),1fr))] content-start items-start gap-2 px-1 pt-0.5 pb-2 lg:overflow-y-auto">
                {lane.orders.map((item) => (
                  <OrderTicket
                    key={item.order_id}
                    item={item}
                    nowMs={nowMs}
                    actions={actions_for(item)}
                    isOpen={item.order_id === openOrderId}
                    isNew={newOrderIds.has(item.order_id)}
                    isBusy={busyOrderIds.has(item.order_id)}
                    branchName={branchNames?.get(item.branch_id) ?? null}
                    onOpen={() => onOpen(item.order_id)}
                    onAction={(action) => onAction(item, action)}
                  />
                ))}
              </div>
            )}
          </section>
        ))}
      </div>
    </div>
  );
}
