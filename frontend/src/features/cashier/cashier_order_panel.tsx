import { AlertTriangle, ChevronDown, ExternalLink, Printer, ShieldAlert, X } from "lucide-react";
import { type ReactNode, useEffect, useRef } from "react";
import { Link } from "react-router-dom";
import type { OrderDetailDTO } from "@/api/api_types";
import type { OrderOperationsDetailDTO, OrderOperationsStateDTO } from "@/api/order_ops_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { print_order_receipt, type ReceiptTemplateKind } from "@/features/cashier/cashier_print_receipt";
import { use_auth } from "@/features/auth/auth_context";
import {
  type EvaluatedOpsAction,
  OPERATIONAL_STATUS_META,
  OPERATIONAL_TERMINAL_STATUSES,
  WITHDRAWN_META,
  is_withdrawn_before_acceptance,
  short_order_number,
} from "@/features/cashier/order_ops_constants";
import { format_order_item_option_safe } from "@/features/orders/order_items_table";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money, restaurant_amount } from "@/lib/format_money";

const PRINT_TEMPLATES: ReadonlyArray<{ readonly kind: ReceiptTemplateKind; readonly labelAr: string }> = [
  { kind: "KITCHEN_TICKET", labelAr: "وصل المطبخ" },
  { kind: "COURIER_HANDOVER_SLIP", labelAr: "وصل المندوب" },
  { kind: "DETAILED_ADMIN_INVOICE", labelAr: "الفاتورة" },
];

function OrderLines({ order }: { readonly order: OrderDetailDTO }) {
  const money = { currency: order.currency };
  const items = order.items ?? [];
  const extras = [
    { labelAr: "المجموع الفرعي", amount: order.subtotal_amount },
    { labelAr: "الخصم", amount: order.discount_total },
    { labelAr: "الضريبة", amount: order.tax_total },
  ];
  // A subtotal equal to the total, or a zero discount, only adds noise at the counter.
  const adjusted = extras.slice(1).filter(({ amount }) => Number(amount) !== 0);

  return (
    <>
      {items.length === 0 ? (
        <p className="m-0 text-sm text-[var(--color-text-secondary)]">لا توجد أصناف مسجّلة لهذا الطلب.</p>
      ) : (
        <ul className="m-0 list-none space-y-3 p-0">
          {items.map((item) => {
            const options = (Array.isArray(item.options) ? item.options : [])
              .map((option) => format_order_item_option_safe(option, order.currency))
              .filter((label): label is string => label !== null);
            return (
              <li key={item.id} className="grid grid-cols-[1.75rem_minmax(0,1fr)_auto] gap-x-2 text-base">
                <span className="font-bold tabular-nums">{item.quantity}×</span>
                <span className="font-semibold">{item.item_name}</span>
                <span className="tabular-nums whitespace-nowrap">{format_money(item.line_total, money)}</span>
                {options.map((label, index) => (
                  <span key={index} className="col-start-2 text-sm text-[var(--color-text-secondary)]">
                    + {label}
                  </span>
                ))}
              </li>
            );
          })}
        </ul>
      )}
      <dl className="m-0 mt-4 space-y-1.5 border-t border-[var(--color-border-default)] pt-3 text-sm">
        {(adjusted.length > 0 ? [extras[0]!, ...adjusted] : []).map(({ labelAr, amount }) => (
          <div key={labelAr} className="flex justify-between gap-2 text-[var(--color-text-secondary)]">
            <dt>{labelAr}</dt>
            <dd className="m-0 tabular-nums">{format_money(amount, money)}</dd>
          </div>
        ))}
        <div className="flex justify-between gap-2 text-lg font-bold text-[var(--color-text-primary)]">
          <dt>الإجمالي</dt>
          <dd className="m-0 tabular-nums whitespace-nowrap">{format_money(restaurant_amount(order), money)}</dd>
        </div>
      </dl>
    </>
  );
}

export interface CashierOrderPanelProps {
  readonly ops: OrderOperationsStateDTO | null;
  readonly opsDetail: OrderOperationsDetailDTO | undefined;
  readonly isOpsError: boolean;
  readonly order: OrderDetailDTO | undefined;
  readonly isOrderError: boolean;
  readonly onRetryOrder: () => void;
  readonly actions: readonly EvaluatedOpsAction[];
  readonly arePermissionsPending: boolean;
  readonly isBusy: boolean;
  readonly feedback: ReactNode;
  readonly onAction: (action: EvaluatedOpsAction) => void;
  readonly onClose: () => void;
}

/** One order in full. It sits beside the board on a wide screen and covers it on a phone. */
export function CashierOrderPanel({
  ops,
  opsDetail,
  isOpsError,
  order,
  isOrderError,
  onRetryOrder,
  actions,
  arePermissionsPending,
  isBusy,
  feedback,
  onAction,
  onClose,
}: CashierOrderPanelProps) {
  const headingRef = useRef<HTMLHeadingElement>(null);
  const orderId = ops?.order_id;
  useEffect(() => {
    headingRef.current?.focus();
  }, [orderId]);

  const permitted = actions.filter((action) => action.permitted);
  const isWithdrawn =
    ops !== null &&
    is_withdrawn_before_acceptance({ ...ops, cancelled_by_partner: order?.status === "CANCELLED" });
  const isTerminal = isWithdrawn || (ops !== null && OPERATIONAL_TERMINAL_STATUSES.has(ops.operational_status));
  // The full order page belongs to the managers' side.
  const canOpenOrderPage = use_auth().user?.role !== "CASHIER";
  const status = ops
    ? { ...OPERATIONAL_STATUS_META[ops.operational_status], ...(isWithdrawn ? WITHDRAWN_META : {}) }
    : null;

  return (
    <aside
      aria-label="تفاصيل وعمليات طلب الكاشير"
      className="animate-ordura-panel flex min-h-0 flex-col border-[var(--color-border-default)] bg-[var(--color-bg-surface)] max-lg:fixed max-lg:inset-0 max-lg:z-[var(--primitive-z-overlay)] lg:w-[23rem] lg:shrink-0 lg:border-s xl:w-[26rem]"
    >
      <header className="flex items-start gap-3 border-b border-[var(--color-border-default)] px-4 py-3">
        <div className="min-w-0 flex-1">
          <h2 ref={headingRef} tabIndex={-1} className="m-0 text-2xl leading-tight font-bold outline-none">
            طلب{" "}
            <span className="ltr-isolate tabular-nums">{ops ? short_order_number(ops.external_order_id) : "…"}</span>
          </h2>
          <p className="ltr-isolate m-0 truncate text-end text-sm text-[var(--color-text-secondary)]">
            {ops?.external_order_id}
          </p>
        </div>
        {status ? (
          <Badge variant={status.badgeVariant} dot className="mt-1">
            {status.shortLabelAr}
          </Badge>
        ) : null}
        <Button variant="ghost" size="icon" aria-label="إغلاق التفاصيل" onClick={onClose}>
          <X className="size-5" aria-hidden="true" />
        </Button>
      </header>

      <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4">
        {order?.status === "CANCELLED" && !isTerminal ? (
          <div
            role="alert"
            data-testid="inbound-cancelled-warning"
            className="flex items-start gap-2 rounded-[var(--primitive-radius-sm)] bg-[var(--color-status-danger-bg)] p-3 text-sm font-semibold text-[var(--color-status-danger-fg)]"
          >
            <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            ألغى تطبيق التوصيل هذا الطلب. أوقف التجهيز ثم سجّل الإلغاء من الزر في الأسفل.
          </div>
        ) : null}
        {ops?.is_acceptance_overdue && !isWithdrawn ? (
          <p className="m-0 rounded-[var(--primitive-radius-sm)] bg-[var(--color-status-danger-bg)] p-3 text-sm font-semibold text-[var(--color-status-danger-fg)]">
            انتهت مهلة القبول. الطلب لا يُرفض تلقائياً، فاقبله أو ارفضه.
          </p>
        ) : null}
        {ops?.reason ? (
          <p className="m-0 rounded-[var(--primitive-radius-sm)] bg-[var(--color-status-danger-bg)] p-3 text-sm text-[var(--color-status-danger-fg)]">
            <strong>السبب:</strong> {ops.reason}
          </p>
        ) : null}

        {isOrderError ? (
          <ErrorState
            title="تعذّر تحميل أصناف الطلب"
            description="أعد المحاولة لعرض الأصناف والإجمالي."
            onRetry={onRetryOrder}
          />
        ) : !order ? (
          <div className="space-y-3" role="status" aria-label="جارٍ تحميل تفاصيل الطلب">
            <Skeleton className="h-7 w-40" />
            <Skeleton className="h-28 w-full" />
          </div>
        ) : (
          <>
            <div className="flex items-center gap-2.5 text-sm">
              <PartnerMonogram code={order.source_code} name={order.source_name} />
              <div>
                <p className="m-0 font-semibold">{order.source_name}</p>
                <p className="m-0 text-[var(--color-text-secondary)]">
                  {order.branch_name}، {format_datetime_ar(order.placed_at)}
                </p>
              </div>
            </div>
            <div>
              <OrderLines order={order} />
            </div>
            <div className="grid grid-cols-3 gap-2">
              {PRINT_TEMPLATES.map(({ kind, labelAr }) => (
                <Button
                  key={kind}
                  variant="outline"
                  disabled={!opsDetail}
                  aria-label={`طباعة ${labelAr}`}
                  onClick={() => opsDetail && print_order_receipt(opsDetail, order, kind)}
                  className="h-auto min-h-14 flex-col gap-1 px-1 text-xs"
                >
                  <Printer className="size-4" aria-hidden="true" />
                  {labelAr}
                </Button>
              ))}
            </div>
          </>
        )}

        <details className="group border-t border-[var(--color-border-default)] pt-2 text-sm">
          <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between font-semibold">
            سجل الطلب
            <ChevronDown className="size-4 group-open:rotate-180" aria-hidden="true" />
          </summary>
          {isOpsError ? (
            <p className="m-0 text-[var(--color-status-danger-fg)]">تعذّر تحميل السجل.</p>
          ) : (
            <ol className="m-0 list-none space-y-2.5 p-0">
              {(opsDetail?.events ?? []).map((event) => (
                <li key={event.id} className="flex flex-wrap justify-between gap-x-3">
                  <span className="font-medium">{OPERATIONAL_STATUS_META[event.to_status].labelAr}</span>
                  <span className="tabular-nums text-[var(--color-text-secondary)]">
                    {format_datetime_ar(event.occurred_at)}
                  </span>
                  {event.reason ? (
                    <span className="w-full text-[var(--color-text-secondary)]">السبب: {event.reason}</span>
                  ) : null}
                </li>
              ))}
            </ol>
          )}
          {ops && canOpenOrderPage ? (
            <Link
              to={`/orders/${encodeURIComponent(ops.order_id)}`}
              className="mt-2 inline-flex min-h-11 items-center gap-1.5 font-semibold text-[var(--color-text-brand)]"
            >
              <ExternalLink className="size-4" aria-hidden="true" />
              صفحة الطلب الكاملة
            </Link>
          ) : null}
        </details>
      </div>

      <footer className="flex flex-col gap-3 border-t border-[var(--color-border-default)] p-4">
        {feedback}
        {!ops || arePermissionsPending ? (
          <Skeleton className="h-12 w-full" />
        ) : isTerminal ? (
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">
            {isWithdrawn
              ? "ألغته شركة التوصيل قبل قبوله، ولا يلزمه أي إجراء."
              : `انتهى هذا الطلب (${status?.labelAr}) ولا يلزمه أي إجراء.`}
          </p>
        ) : permitted.length === 0 ? (
          <p role="note" className="m-0 flex items-center gap-2 text-sm text-[var(--color-text-secondary)]">
            <ShieldAlert className="size-4 shrink-0" aria-hidden="true" />
            لا تملك صلاحية تغيير حالة هذا الطلب.
          </p>
        ) : (
          <div className="flex gap-2">
            {permitted.map((action) => (
              <Button
                key={action.targetStatus}
                variant={action.requiresReason ? "outline" : "primary"}
                disabled={isBusy}
                onClick={() => onAction(action)}
                className={
                  action.requiresReason
                    ? "h-12 text-[var(--color-status-danger-fg)] only:flex-1"
                    : "h-12 flex-1 text-base font-semibold"
                }
              >
                {action.labelAr}
                {action.shortcutHint ? (
                  <kbd className="ltr-isolate rounded border border-current/30 px-1.5 font-sans text-xs max-lg:hidden">
                    {action.shortcutHint}
                  </kbd>
                ) : null}
              </Button>
            ))}
          </div>
        )}
      </footer>
    </aside>
  );
}
