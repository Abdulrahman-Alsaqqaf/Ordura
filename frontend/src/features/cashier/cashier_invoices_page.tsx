import { AlertCircle, AlertTriangle, Bell, BellOff, CheckCircle2, RefreshCw, ShieldAlert, WifiOff } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  OperationalOrderStatus,
  OrderOperationsStateDTO,
  OrderOpsQueueItemDTO,
} from "@/api/order_ops_types";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { CashierFinishedOrders } from "@/features/cashier/cashier_finished_orders";
import { CashierOrderBoard } from "@/features/cashier/cashier_order_board";
import { CashierOrderPanel } from "@/features/cashier/cashier_order_panel";
import { CashierStoppedOrders } from "@/features/cashier/cashier_stopped_orders";
import { CashierReasonDialog } from "@/features/cashier/cashier_reject_dialog";
import {
  type EvaluatedOpsAction,
  generate_idempotency_key,
  get_available_ops_actions,
  is_finished_order,
  map_order_ops_error_ar,
  OPERATIONAL_STATUS_META,
  play_new_order_chime,
  short_order_number,
} from "@/features/cashier/order_ops_constants";
import {
  ORDER_OPS_POLL_INTERVAL_MS,
  use_order_ops_detail_query,
  use_order_ops_queue_query,
  use_order_ops_transition_mutation,
  use_permissions_by_branch,
} from "@/features/cashier/use_order_ops_queries";
import { use_branches_query, use_order_detail_query } from "@/features/orders/use_orders_queries";
import { cn } from "@/lib/cn";
import { format_time_only_ar } from "@/lib/format_datetime";
import { count_ar, ORDER_FORMS } from "@/lib/plural_ar";

/** The API returns at most 100 rows, which is far more open orders than one kitchen holds. */
const BOARD_PAGE_SIZE = 100;
const FINISHED_PAGE_SIZE = 20;
const CHIME_REPEAT_MS = 12_000;
const UNACCEPTED_REMINDER_MS = 5 * 60_000;
const SUCCESS_VISIBLE_MS = 6_000;
const NO_IDS: ReadonlySet<string> = new Set();
const CHANGE_PERMISSIONS = ["orders.accept", "orders.reject", "orders.update_status"];

type Stage = "active" | "finished";

interface Feedback {
  readonly tone: "success" | "error";
  readonly messageAr: string;
  readonly isVersionConflict?: boolean;
}

function toggle_id(ids: ReadonlySet<string>, id: string, present: boolean): ReadonlySet<string> {
  const next = new Set(ids);
  if (present) next.add(id);
  else next.delete(id);
  return next;
}

/**
 * **ORDURA Cashier: the working board (`/cashier`)**
 *
 * Every open order is a ticket in one of three steps, and the next step is one tap on the ticket.
 *
 * - The operational lifecycle ends at `HANDED_TO_COURIER` (`DELIVERED` is excluded).
 * - Buttons come only from the Backend permissions of the order's own branch.
 * - An order nobody accepted in time alerts again every five minutes, and is never rejected automatically.
 * - Each tap sends one request with its own `idempotency_key`.
 */
export function CashierInvoicesPage() {
  const { user } = use_auth();
  const [stage, setStage] = useState<Stage>("active");
  const [finishedStatus, setFinishedStatus] = useState<OperationalOrderStatus | "">("");
  const [finishedPage, setFinishedPage] = useState(1);
  const [branchId, setBranchId] = useState("");
  const [soundEnabled, setSoundEnabled] = useState(true);
  const [openOrderId, setOpenOrderId] = useState<string | null>(null);
  const [newOrderIds, setNewOrderIds] = useState<ReadonlySet<string>>(NO_IDS);
  /** When the cashier last answered the reminder about each order that nobody accepted. */
  const [remindedAt, setRemindedAt] = useState<ReadonlyMap<string, number>>(new Map());
  const [busyOrderIds, setBusyOrderIds] = useState<ReadonlySet<string>>(NO_IDS);
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const [reasonRequest, setReasonRequest] = useState<{
    readonly order: OrderOperationsStateDTO;
    readonly action: EvaluatedOpsAction;
  } | null>(null);
  const [reasonError, setReasonError] = useState<string | null>(null);

  const seenPendingRef = useRef<Set<string> | null>(null);
  const inFlightRef = useRef(new Set<string>());

  const hasNoBranch =
    (user?.role === "BRANCH_SUPERVISOR" || user?.role === "CASHIER") && (user.assigned_branch_ids?.length ?? 0) === 0;
  const branchFilter = branchId ? { branch_id: branchId } : {};

  // The board keeps polling behind the finished list and in a background tab, so orders still ring there.
  const boardQuery = use_order_ops_queue_query(
    { page: 1, page_size: BOARD_PAGE_SIZE, stage: "active", ...branchFilter },
    { enabled: !hasNoBranch, pollInBackground: true },
  );
  const finishedQuery = use_order_ops_queue_query(
    {
      page: finishedPage,
      page_size: FINISHED_PAGE_SIZE,
      stage: "finished",
      ...(finishedStatus ? { operational_status: finishedStatus } : {}),
      ...branchFilter,
    },
    { enabled: !hasNoBranch && stage === "finished" },
  );
  const shownQuery = stage === "active" ? boardQuery : finishedQuery;
  const branchesQuery = use_branches_query();
  const branches = branchesQuery.data ?? [];
  const hasSeveralBranches = branches.length > 1;

  const openItems = useMemo(
    () => (boardQuery.data?.items ?? []).filter((item) => !is_finished_order(item)),
    [boardQuery.data],
  );
  // Orders the delivery app cancelled while the kitchen was on them. They never mix with the lanes.
  const boardItems = useMemo(() => openItems.filter((item) => !item.cancelled_by_partner), [openItems]);
  const stoppedItems = useMemo(() => openItems.filter((item) => item.cancelled_by_partner), [openItems]);
  const finishedItems = useMemo(
    () => (finishedQuery.data?.items ?? []).filter(is_finished_order),
    [finishedQuery.data],
  );

  const opsDetailQuery = use_order_ops_detail_query(openOrderId ?? "");
  const orderDetailQuery = use_order_detail_query(openOrderId ?? "", true, ORDER_OPS_POLL_INTERVAL_MS);
  const transitionMutation = use_order_ops_transition_mutation();

  const openQueueItem = [...openItems, ...finishedItems].find((item) => item.order_id === openOrderId);
  // The queue and the detail are polled apart, so the higher version is the current one.
  const openOps =
    opsDetailQuery.data && opsDetailQuery.data.version >= (openQueueItem?.version ?? 0)
      ? opsDetailQuery.data
      : (openQueueItem ?? null);

  const permissionBranchIds = useMemo(
    () =>
      [...new Set([...openItems.map((item) => item.branch_id), ...(openOps ? [openOps.branch_id] : [])])].sort(),
    [openItems, openOps],
  );
  const permissions = use_permissions_by_branch(permissionBranchIds);

  const actions_for = useCallback(
    (order: OrderOperationsStateDTO, cancelledByPartner: boolean): EvaluatedOpsAction[] => {
      const actions = get_available_ops_actions(
        order.operational_status,
        permissions.byBranch.get(order.branch_id) ?? null,
      );
      return cancelledByPartner ? actions.filter((action) => action.targetStatus === "CANCELLED_EXCEPTION") : actions;
    },
    [permissions.byBranch],
  );
  const openActions = useMemo(
    () => (openOps ? actions_for(openOps, orderDetailQuery.data?.status === "CANCELLED") : []),
    [openOps, orderDetailQuery.data?.status, actions_for],
  );

  const canChangeOrders = [...permissions.byBranch.values()].some((keys) =>
    CHANGE_PERMISSIONS.some((key) => keys.has(key)),
  );

  // Mark orders that arrive after the first load, and forget them once someone decides.
  useEffect(() => {
    if (!boardQuery.data) return;
    const pending = boardItems
      .filter((item) => item.operational_status === "PENDING_RESTAURANT")
      .map((item) => item.order_id);
    const seen = seenPendingRef.current;
    seenPendingRef.current = new Set([...(seen ?? []), ...pending]);
    const arrived = seen ? pending.filter((id) => !seen.has(id)) : [];
    setNewOrderIds((previous) => {
      const next = [...previous].filter((id) => pending.includes(id)).concat(arrived);
      return next.length === previous.size && arrived.length === 0 ? previous : new Set(next);
    });
  }, [boardItems, boardQuery.data]);

  // Every poll moves `dataUpdatedAt`, so an answered reminder comes back on time.
  const unacceptedItems = boardItems.filter(
    (item) =>
      item.operational_status === "PENDING_RESTAURANT" &&
      item.is_acceptance_overdue &&
      item.order_id !== openOrderId &&
      boardQuery.dataUpdatedAt - (remindedAt.get(item.order_id) ?? 0) >= UNACCEPTED_REMINDER_MS,
  );
  const unacceptedIds = new Set(unacceptedItems.map((item) => item.order_id));
  const freshCount = [...newOrderIds].filter((id) => !unacceptedIds.has(id)).length;

  const snooze_reminders = (orderIds: readonly string[]) => {
    const now = Date.now();
    setRemindedAt((previous) => new Map([...previous, ...orderIds.map((id) => [id, now] as const)]));
    setNewOrderIds((ids) => new Set([...ids].filter((id) => !orderIds.includes(id))));
  };

  // Ring until the new or unaccepted orders are opened, decided, or acknowledged.
  const isRinging = soundEnabled && (newOrderIds.size > 0 || unacceptedItems.length > 0);
  useEffect(() => {
    if (!isRinging) return;
    play_new_order_chime();
    const timer = window.setInterval(play_new_order_chime, CHIME_REPEAT_MS);
    return () => window.clearInterval(timer);
  }, [isRinging]);

  useEffect(() => {
    if (feedback?.tone !== "success") return;
    const timer = window.setTimeout(() => setFeedback(null), SUCCESS_VISIBLE_MS);
    return () => window.clearTimeout(timer);
  }, [feedback]);

  const open_order = (orderId: string) => {
    setOpenOrderId(orderId);
    setFeedback(null);
    snooze_reminders([orderId]);
  };

  const close_order = useCallback(() => {
    setOpenOrderId((orderId) => {
      if (orderId) {
        // Give the focus back to the ticket that opened the panel.
        window.setTimeout(() =>
          document.querySelector<HTMLElement>(`[data-testid="ticket-${orderId}"] button`)?.focus(),
        );
      }
      return null;
    });
    setFeedback(null);
  }, []);

  const change_stage = (next: Stage) => {
    setStage(next);
    setOpenOrderId(null);
    setFeedback(null);
  };

  const refresh_all = () => {
    void shownQuery.refetch();
    if (openOrderId) {
      void opsDetailQuery.refetch();
      void orderDetailQuery.refetch();
    }
  };

  const { mutateAsync } = transitionMutation;
  const run_transition = useCallback(
    async (order: OrderOperationsStateDTO, action: EvaluatedOpsAction, reason?: string) => {
      const orderId = order.order_id;
      if (inFlightRef.current.has(orderId)) return;
      inFlightRef.current.add(orderId);
      setBusyOrderIds((ids) => toggle_id(ids, orderId, true));
      setFeedback(null);
      setReasonError(null);
      try {
        const { state } = await mutateAsync({
          orderId,
          payload: {
            target_status: action.targetStatus,
            expected_version: order.version,
            ...(reason ? { reason } : {}),
            idempotency_key: generate_idempotency_key(`cashier-${action.targetStatus.toLowerCase()}`),
          },
        });
        setReasonRequest(null);
        setFeedback({
          tone: "success",
          messageAr: `الطلب ${short_order_number(state.external_order_id)}: ${OPERATIONAL_STATUS_META[state.operational_status].labelAr}.`,
        });
      } catch (error) {
        const notice = map_order_ops_error_ar(error);
        if (action.requiresReason) setReasonError(notice.messageAr);
        setFeedback({
          tone: "error",
          messageAr: `الطلب ${short_order_number(order.external_order_id)}: ${notice.messageAr}`,
          isVersionConflict: notice.isVersionConflict,
        });
      } finally {
        inFlightRef.current.delete(orderId);
        setBusyOrderIds((ids) => toggle_id(ids, orderId, false));
      }
    },
    [mutateAsync],
  );

  const start_action = useCallback(
    (order: OrderOperationsStateDTO, action: EvaluatedOpsAction) => {
      if (inFlightRef.current.has(order.order_id)) return;
      if (action.requiresReason) {
        setFeedback(null);
        setReasonError(null);
        setReasonRequest({ order, action });
        return;
      }
      void run_transition(order, action);
    },
    [run_transition],
  );

  // Letter shortcuts act on the open order only, never on a ticket nobody chose.
  useEffect(() => {
    if (!openOps || reasonRequest) return;
    const on_key_down = (event: globalThis.KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (
        event.repeat ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey ||
        target?.closest("input, textarea, select, [contenteditable], [role='dialog']")
      ) {
        return;
      }
      if (event.key === "Escape") {
        close_order();
        return;
      }
      const action = openActions.find(
        (candidate) => candidate.permitted && candidate.shortcutHint === event.key.toUpperCase(),
      );
      if (action) {
        event.preventDefault();
        start_action(openOps, action);
      }
    };
    window.addEventListener("keydown", on_key_down);
    return () => window.removeEventListener("keydown", on_key_down);
  }, [openOps, openActions, reasonRequest, start_action, close_order]);

  const feedbackNote = feedback ? (
    <div
      role={feedback.tone === "error" ? "alert" : "status"}
      className={cn(
        "flex flex-wrap items-center gap-2 rounded-[var(--primitive-radius-sm)] px-3 py-2.5 text-sm font-semibold",
        feedback.tone === "success"
          ? "bg-[var(--color-status-success-bg)] text-[var(--color-status-success-fg)]"
          : "bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]",
      )}
    >
      {feedback.tone === "success" ? (
        <CheckCircle2 className="size-4 shrink-0" aria-hidden="true" />
      ) : (
        <AlertCircle className="size-4 shrink-0" aria-hidden="true" />
      )}
      <span className="min-w-0 flex-1">{feedback.messageAr}</span>
      {feedback.isVersionConflict ? (
        <Button variant="outline" size="sm" onClick={refresh_all}>
          تحديث حالة الطلب
        </Button>
      ) : null}
    </div>
  ) : null;

  const boardCount = boardQuery.data ? boardItems.length : null;
  const hiddenOrders = (boardQuery.data?.total ?? 0) - (boardQuery.data?.items.length ?? 0);
  const loadError = shownQuery.isError && !shownQuery.data ? map_order_ops_error_ar(shownQuery.error) : null;
  const lastUpdated = shownQuery.dataUpdatedAt
    ? format_time_only_ar(new Date(shownQuery.dataUpdatedAt).toISOString())
    : null;

  return (
    <div className="flex min-h-0 flex-1">
      <section aria-label="طلبات التوصيل" className="flex min-h-0 min-w-0 flex-1 flex-col">
        <h1 className="sr-only">طلبات التوصيل</h1>
        <div className="flex flex-wrap items-center gap-2 border-b border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-2 sm:px-4">
          <div
            role="group"
            aria-label="عرض الطلبات"
            className="flex rounded-[var(--primitive-radius-md)] bg-[var(--color-bg-subtle)] p-1"
          >
            {(["active", "finished"] as const).map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={stage === value}
                onClick={() => change_stage(value)}
                className={cn(
                  "min-h-10 cursor-pointer rounded-[var(--primitive-radius-sm)] px-4 text-sm font-semibold",
                  stage === value
                    ? "bg-[var(--color-bg-surface)] text-[var(--color-text-primary)] shadow-[var(--elevation-raised)]"
                    : "text-[var(--color-text-secondary)]",
                )}
              >
                {value === "active" ? `الجارية${boardCount === null ? "" : ` ${boardCount}`}` : "المنتهية"}
              </button>
            ))}
          </div>

          {hasSeveralBranches ? (
            <Select
              aria-label="الفرع"
              wrapperClassName="w-auto min-w-[9rem]"
              value={branchId}
              onChange={(event) => {
                setBranchId(event.target.value);
                setFinishedPage(1);
                setOpenOrderId(null);
                // Another branch's waiting orders are not new arrivals.
                seenPendingRef.current = null;
                setNewOrderIds(NO_IDS);
              }}
            >
              <option value="">كل الفروع</option>
              {branches.map((branch) => (
                <option key={branch.id} value={branch.id}>
                  {branch.name}
                </option>
              ))}
            </Select>
          ) : null}

          <div className="ms-auto flex items-center gap-1">
            {lastUpdated ? (
              <span className="hidden text-sm tabular-nums text-[var(--color-text-secondary)] sm:inline">
                آخر تحديث {lastUpdated}
              </span>
            ) : null}
            <Button
              variant="ghost"
              size="icon"
              aria-label="تحديث الطلبات"
              title="تحديث الطلبات"
              onClick={refresh_all}
              className="size-11"
            >
              <RefreshCw className="size-4" aria-hidden="true" />
            </Button>
            <Button
              variant="ghost"
              aria-pressed={soundEnabled}
              onClick={() => setSoundEnabled((enabled) => !enabled)}
              className="min-h-11 px-3"
            >
              {soundEnabled ? (
                <Bell className="size-4" aria-hidden="true" />
              ) : (
                <BellOff className="size-4 text-[var(--color-status-danger-fg)]" aria-hidden="true" />
              )}
              {soundEnabled ? "الصوت يعمل" : "الصوت مغلق"}
            </Button>
          </div>
        </div>

        <div className="space-y-2 px-3 empty:hidden sm:px-4 [&>*]:mt-3">
          {hasNoBranch ? (
            <p
              role="status"
              className="mb-0 flex items-start gap-2 rounded-[var(--primitive-radius-sm)] bg-[var(--color-status-warning-bg)] px-3 py-2.5 text-sm text-[var(--color-status-warning-fg)]"
            >
              <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              لا توجد فروع مسندة لحسابك. اطلب من مدير المطعم إسناد فرع إليك.
            </p>
          ) : null}
          {unacceptedItems.length > 0 ? (
            <div
              role="alert"
              data-testid="unaccepted-order-banner"
              className="flex flex-wrap items-center justify-between gap-x-3 rounded-[var(--primitive-radius-sm)] bg-[var(--color-status-danger-bg)] py-1.5 ps-4 pe-1.5 text-base font-bold text-[var(--color-status-danger-fg)]"
            >
              {unacceptedItems.length === 1
                ? `الطلب ${short_order_number(unacceptedItems[0]!.external_order_id)} لم يُقبل بعد، اقبله أو ارفضه`
                : `طلبات لم تُقبل بعد: ${unacceptedItems.length}، اقبلها أو ارفضها`}
              <span className="ms-auto flex">
                {stage === "active" ? null : (
                  <Button
                    variant="ghost"
                    onClick={() => change_stage("active")}
                    className="min-h-11 text-current hover:bg-black/10"
                  >
                    عرض الطلبات
                  </Button>
                )}
                <Button
                  variant="ghost"
                  onClick={() => snooze_reminders([...unacceptedIds])}
                  className="min-h-11 text-current hover:bg-black/10"
                >
                  ذكّرني بعد 5 دقائق
                </Button>
              </span>
            </div>
          ) : null}
          {freshCount > 0 ? (
            <div
              role="alert"
              data-testid="new-order-alert-banner"
              className="flex items-center justify-between gap-3 rounded-[var(--primitive-radius-sm)] bg-[var(--primitive-orange-400)] py-1.5 ps-4 pe-1.5 text-base font-bold text-[var(--primitive-navy-950)]"
            >
              {freshCount === 1 ? "وصل طلب جديد" : `وصلت طلبات جديدة: ${freshCount}`}
              <Button
                variant="ghost"
                onClick={() => {
                  setNewOrderIds(NO_IDS);
                  if (stage !== "active") change_stage("active");
                }}
                className="min-h-11 text-current hover:bg-black/10"
              >
                {stage === "active" ? "شاهدته" : "عرض الطلبات"}
              </Button>
            </div>
          ) : null}
          {shownQuery.isError && shownQuery.data ? (
            <p
              role="alert"
              className="mb-0 flex items-center gap-2 rounded-[var(--primitive-radius-sm)] bg-[var(--color-status-danger-bg)] px-3 py-2.5 text-sm font-semibold text-[var(--color-status-danger-fg)]"
            >
              <WifiOff className="size-4 shrink-0" aria-hidden="true" />
              انقطع الاتصال، فقد لا تظهر الطلبات الجديدة. نعيد المحاولة تلقائياً.
            </p>
          ) : null}
          {permissions.isError ? (
            <p className="mb-0 text-sm text-[var(--color-status-danger-fg)]">
              تعذّر التحقق من صلاحياتك، فأوقفنا أزرار تغيير الحالة.
            </p>
          ) : boardItems.length > 0 && !permissions.isPending && !canChangeOrders ? (
            <p className="mb-0 text-sm text-[var(--color-text-secondary)]">
              حسابك للعرض فقط. لا يمكنك قبول الطلبات أو تغيير حالتها.
            </p>
          ) : null}
          {stage === "active" && hiddenOrders > 0 ? (
            <p className="mb-0 text-sm text-[var(--color-text-secondary)]">
              تعرض اللوحة أقدم الطلبات أولاً. ينتظر بعدها {count_ar(hiddenOrders, ORDER_FORMS)}.
            </p>
          ) : null}
          {openOrderId ? null : feedbackNote}
        </div>

        {stage === "active" && !loadError && stoppedItems.length > 0 ? (
          <CashierStoppedOrders
            items={stoppedItems}
            busyOrderIds={busyOrderIds}
            stop_action_for={(item) => actions_for(item, true).find((action) => action.permitted) ?? null}
            onOpen={open_order}
            onStopped={(item, action) => void run_transition(item, action, "ألغته شركة التوصيل")}
          />
        ) : null}

        {hasNoBranch ? null : loadError ? (
          <div className="p-6">
            <ErrorState
              icon={
                loadError.status === 403 ? (
                  <ShieldAlert className="size-6" aria-hidden="true" />
                ) : (
                  <AlertCircle className="size-6" aria-hidden="true" />
                )
              }
              title={loadError.status === 403 ? "لا تملك صلاحية عرض طلبات الكاشير" : "تعذّر تحميل الطلبات"}
              description={loadError.messageAr}
              onRetry={refresh_all}
              isRetrying={shownQuery.isFetching}
            />
          </div>
        ) : !shownQuery.data ? (
          <div role="status" aria-label="جارٍ تحميل طلبات الكاشير" className="grid gap-4 p-4 lg:grid-cols-3">
            {[0, 1, 2].map((index) => (
              <Skeleton key={index} className="h-52 w-full" />
            ))}
          </div>
        ) : stage === "active" ? (
          <CashierOrderBoard
            items={boardItems}
            openOrderId={openOrderId}
            newOrderIds={newOrderIds}
            busyOrderIds={busyOrderIds}
            branchNames={
              hasSeveralBranches && !branchId ? new Map(branches.map((branch) => [branch.id, branch.name])) : null
            }
            actions_for={(item: OrderOpsQueueItemDTO) => actions_for(item, item.cancelled_by_partner ?? false)}
            onOpen={open_order}
            onAction={start_action}
          />
        ) : (
          <CashierFinishedOrders
            queue={shownQuery.data}
            items={finishedItems}
            status={finishedStatus}
            openOrderId={openOrderId}
            isFetching={finishedQuery.isFetching}
            onStatusChange={(status) => {
              setFinishedStatus(status);
              setFinishedPage(1);
            }}
            onPageChange={setFinishedPage}
            onOpen={open_order}
          />
        )}
      </section>

      {openOrderId ? (
        <CashierOrderPanel
          ops={openOps}
          opsDetail={opsDetailQuery.data}
          isOpsError={opsDetailQuery.isError}
          order={orderDetailQuery.data}
          isOrderError={orderDetailQuery.isError}
          onRetryOrder={() => void orderDetailQuery.refetch()}
          actions={openActions}
          arePermissionsPending={permissions.isPending}
          isBusy={busyOrderIds.has(openOrderId)}
          feedback={feedbackNote}
          onAction={(action) => openOps && start_action(openOps, action)}
          onClose={close_order}
        />
      ) : null}

      <CashierReasonDialog
        open={reasonRequest !== null}
        action={reasonRequest?.action ?? null}
        externalOrderId={reasonRequest?.order.external_order_id ?? ""}
        isSubmitting={reasonRequest !== null && busyOrderIds.has(reasonRequest.order.order_id)}
        serverError={reasonError}
        onCancel={() => {
          setReasonRequest(null);
          setReasonError(null);
        }}
        onConfirm={(reason) => {
          if (reasonRequest) void run_transition(reasonRequest.order, reasonRequest.action, reason);
        }}
      />
    </div>
  );
}
