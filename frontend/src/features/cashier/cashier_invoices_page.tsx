import { ViewSwitch } from "@/components/ui/view_switch";
import {
  AlertCircle,
  AlertTriangle,
  Bell,
  BellOff,
  CheckCircle2,
  ClipboardList,
  Clock,
  ExternalLink,
  History,
  Printer,
  RefreshCw,
  ShieldAlert,
} from "lucide-react";
import { type KeyboardEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import type { OperationalOrderStatus } from "@/api/order_ops_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { CashierReasonDialog } from "@/features/cashier/cashier_reject_dialog";
import { print_order_receipt } from "@/features/cashier/cashier_print_receipt";
import {
  format_overdue_duration_ar,
  generate_idempotency_key,
  get_available_ops_actions,
  map_order_ops_error_ar,
  OPERATIONAL_ORDER_STATUSES,
  OPERATIONAL_STATUS_META,
  type OpsActionSpec,
  type OpsErrorNotice,
  play_new_order_chime,
} from "@/features/cashier/order_ops_constants";
import {
  ORDER_OPS_POLL_INTERVAL_MS,
  use_my_permissions_query,
  use_order_ops_detail_query,
  use_order_ops_queue_query,
  use_order_ops_transition_mutation,
} from "@/features/cashier/use_order_ops_queries";
import { format_order_item_option_safe } from "@/features/orders/order_items_table";
import { OrdersPagination } from "@/features/orders/orders_table";
import {
  use_branches_query,
  use_order_detail_query,
} from "@/features/orders/use_orders_queries";
import { cn } from "@/lib/cn";
import { format_datetime_ar, format_time_only_ar } from "@/lib/format_datetime";
import { format_money } from "@/lib/format_money";

const CASHIER_PAGE_SIZE = 20;

const ACTIVE_QUEUE_FILTER_OPTIONS: ReadonlyArray<{
  readonly value: OperationalOrderStatus | "";
  readonly labelAr: string;
}> = [
  { value: "", labelAr: "كل الحالات التشغيلية" },
  ...OPERATIONAL_ORDER_STATUSES.map((status) => ({
    value: status,
    labelAr: OPERATIONAL_STATUS_META[status].labelAr,
  })),
];

function OpsStatusBadge({ status }: { readonly status: OperationalOrderStatus }) {
  const meta = OPERATIONAL_STATUS_META[status];
  return (
    <Badge variant={meta.badgeVariant} dot>
      {meta.labelAr}
    </Badge>
  );
}

/**
 * **ORDURA Cashier — S3 Operational Order Console (`/cashier`)**
 *
 * Connected strictly to real S1 (`/api/v1/permissions/me`) and S2 (`/api/v1/order-ops/*`)
 * endpoints plus read-only order line-item details (`/api/v1/orders/:id`).
 *
 * Guarantees:
 * - Operational lifecycle ends strictly at `HANDED_TO_COURIER` (`DELIVERED` excluded).
 * - ZERO frontend default permission grants; unauthorized actions are hidden/disabled.
 * - Visual + Web Audio alerts for newly arriving `PENDING_RESTAURANT` orders.
 * - Prominent SLA overdue alert with ZERO auto-rejection.
 * - Single-flight mutations with unique `idempotency_key` preventing duplicate submissions.
 * - Clear Arabic feedback for `403`, `404`, `409` (conflict vs transition), and `422`.
 * - On-demand browser receipt printing (`window.open` + `print()`).
 */
export function CashierInvoicesPage() {
  const { user } = use_auth();
  const [cards, setCards] = useState(false);
  const [page, setPage] = useState(1);
  const [branchId, setBranchId] = useState("");
  const [statusFilter, setStatusFilter] = useState<OperationalOrderStatus | "">("");
  const [overdueOnly, setOverdueOnly] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [soundEnabled, setSoundEnabled] = useState(true);
  const [showFullPrecision, setShowFullPrecision] = useState(false);
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(null);
  const [newOrderAlertCount, setNewOrderAlertCount] = useState(0);
  const [feedbackBanner, setFeedbackBanner] = useState<{
    readonly tone: "success" | "error";
    readonly messageAr: string;
    readonly isVersionConflict?: boolean;
  } | null>(null);
  const [reasonDialogAction, setReasonDialogAction] = useState<OpsActionSpec | null>(null);
  const [reasonServerError, setReasonServerError] = useState<string | null>(null);

  const rowRefs = useRef<(HTMLTableRowElement | null)[]>([]);
  const seenPendingIdsRef = useRef<Set<string> | null>(null);
  const seenOverdueIdsRef = useRef<Set<string>>(new Set());
  const inFlightGuardRef = useRef(false);

  const isZeroBranchSupervisor =
    user?.role === "BRANCH_SUPERVISOR" && (user.assigned_branch_ids?.length ?? 0) === 0;

  const queueQueryParams = useMemo(
    () => ({
      page,
      page_size: CASHIER_PAGE_SIZE,
      ...(branchId ? { branch_id: branchId } : {}),
      ...(statusFilter ? { operational_status: statusFilter } : {}),
      ...(overdueOnly ? { overdue_only: true } : {}),
    }),
    [page, branchId, statusFilter, overdueOnly],
  );

  const queueQuery = use_order_ops_queue_query(queueQueryParams, {
    enabled: !isZeroBranchSupervisor,
    refetchIntervalMs: autoRefresh ? ORDER_OPS_POLL_INTERVAL_MS : false,
  });
  const branchesQuery = use_branches_query();

  const items = queueQuery.data?.items ?? [];
  const totalOrders = queueQuery.data?.total ?? 0;
  const totalPages = queueQuery.data?.total_pages ?? 1;

  // Keep selected order anchored to visible queue items
  useEffect(() => {
    if (items.length === 0) {
      setSelectedOrderId(null);
      return;
    }
    if (!selectedOrderId || !items.some((item) => item.order_id === selectedOrderId)) {
      setSelectedOrderId(items[0]!.order_id);
    }
  }, [items, selectedOrderId]);

  const selectedQueueItem = items.find((item) => item.order_id === selectedOrderId) ?? null;

  // Fetch real Backend dynamic permissions for the selected order's branch (or active filter branch)
  const permissionBranchId = selectedQueueItem?.branch_id ?? (branchId || undefined);
  const permissionsQuery = use_my_permissions_query(permissionBranchId, !isZeroBranchSupervisor);

  // Strictly null until Backend returns authoritative permissions (ZERO frontend default grants)
  const effectivePermissions = useMemo<ReadonlySet<string> | null>(() => {
    if (!permissionsQuery.data || permissionsQuery.isError) {
      return null;
    }
    return new Set(permissionsQuery.data.effective_permissions);
  }, [permissionsQuery.data, permissionsQuery.isError]);

  const opsDetailQuery = use_order_ops_detail_query(selectedOrderId ?? "");
  const orderDetailQuery = use_order_detail_query(selectedOrderId ?? "");
  const transitionMutation = use_order_ops_transition_mutation();

  // Detect newly arriving PENDING_RESTAURANT orders after initial snapshot
  useEffect(() => {
    if (!queueQuery.data) {
      return;
    }
    const currentPendingIds = queueQuery.data.items
      .filter((item) => item.operational_status === "PENDING_RESTAURANT")
      .map((item) => item.order_id);

    if (seenPendingIdsRef.current === null) {
      seenPendingIdsRef.current = new Set(currentPendingIds);
      return;
    }
    let arrived = 0;
    for (const id of currentPendingIds) {
      if (!seenPendingIdsRef.current.has(id)) {
        seenPendingIdsRef.current.add(id);
        arrived += 1;
      }
    }
    if (arrived > 0) {
      setNewOrderAlertCount((prev) => prev + arrived);
      if (soundEnabled) {
        play_new_order_chime();
      }
    }

    // Also chime once when any existing PENDING order crosses its SLA acceptance deadline
    let newlyOverdue = 0;
    for (const item of queueQuery.data.items) {
      if (item.is_acceptance_overdue && !seenOverdueIdsRef.current.has(item.order_id)) {
        seenOverdueIdsRef.current.add(item.order_id);
        newlyOverdue += 1;
      }
    }
    if (newlyOverdue > 0 && soundEnabled && arrived === 0) {
      play_new_order_chime();
    }
  }, [queueQuery.data, soundEnabled]);

  const activeOps = opsDetailQuery.data ?? selectedQueueItem;
  const orderDetail = orderDetailQuery.data;
  const activeActions = useMemo(() => {
    if (!activeOps) {
      return [];
    }
    return get_available_ops_actions(activeOps.operational_status, effectivePermissions);
  }, [activeOps, effectivePermissions]);

  const hasAnyMutatePermission =
    effectivePermissions !== null &&
    (effectivePermissions.has("orders.accept") ||
      effectivePermissions.has("orders.reject") ||
      effectivePermissions.has("orders.update_status"));

  const overdueCount = items.filter((item) => item.is_acceptance_overdue).length;
  const pendingCount = items.filter(
    (item) => item.operational_status === "PENDING_RESTAURANT",
  ).length;
  const preparingCount = items.filter(
    (item) => item.operational_status === "PREPARING",
  ).length;
  const handedCount = items.filter(
    (item) => item.operational_status === "HANDED_TO_COURIER",
  ).length;

  const moneyOptions = (currency: string) => ({
    currency,
    ...(showFullPrecision ? { fractionDigits: 3 as const } : {}),
  });

  const handleRefreshAll = useCallback(() => {
    void queueQuery.refetch();
    void permissionsQuery.refetch();
    if (selectedOrderId) {
      void opsDetailQuery.refetch();
      void orderDetailQuery.refetch();
    }
  }, [queueQuery, permissionsQuery, selectedOrderId, opsDetailQuery, orderDetailQuery]);

  const executeTransition = useCallback(
    async (spec: OpsActionSpec, reason?: string) => {
      if (!activeOps || inFlightGuardRef.current || transitionMutation.isPending) {
        return;
      }
      inFlightGuardRef.current = true;
      setFeedbackBanner(null);
      setReasonServerError(null);
      const idempotencyKey = generate_idempotency_key(`cashier-${spec.targetStatus.toLowerCase()}`);

      try {
        const res = await transitionMutation.mutateAsync({
          orderId: activeOps.order_id,
          payload: {
            target_status: spec.targetStatus,
            expected_version: activeOps.version,
            ...(reason ? { reason } : {}),
            idempotency_key: idempotencyKey,
          },
        });
        setReasonDialogAction(null);
        setFeedbackBanner({
          tone: "success",
          messageAr: res.idempotent_replay
            ? `تم تأكيد العملية مسبقاً (${OPERATIONAL_STATUS_META[res.state.operational_status].labelAr}).`
            : `تم تحديث حالة الطلب ${res.state.external_order_id} إلى "${OPERATIONAL_STATUS_META[res.state.operational_status].labelAr}".`,
        });
      } catch (error) {
        const notice: OpsErrorNotice = map_order_ops_error_ar(error);
        if (spec.requiresReason) {
          setReasonServerError(notice.messageAr);
        }
        setFeedbackBanner({
          tone: "error",
          messageAr: notice.messageAr,
          isVersionConflict: notice.isVersionConflict,
        });
      } finally {
        inFlightGuardRef.current = false;
      }
    },
    [activeOps, transitionMutation],
  );

  const handleActionClick = useCallback(
    (spec: OpsActionSpec) => {
      if (transitionMutation.isPending || inFlightGuardRef.current) {
        return;
      }
      setFeedbackBanner(null);
      setReasonServerError(null);
      if (spec.requiresReason) {
        setReasonDialogAction(spec);
        return;
      }
      void executeTransition(spec);
    },
    [executeTransition, transitionMutation.isPending],
  );

  // Keyboard shortcuts for fast Cashier operation (ignored inside form inputs/dialogs)
  useEffect(() => {
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (reasonDialogAction || transitionMutation.isPending) {
        return;
      }
      const target = event.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      if (
        tag === "input" ||
        tag === "textarea" ||
        tag === "select" ||
        target?.isContentEditable ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey
      ) {
        return;
      }
      const key = event.key.toUpperCase();
      const matched = activeActions.find(
        (act) => act.permitted && act.shortcutHint?.toUpperCase() === key,
      );
      if (matched) {
        event.preventDefault();
        handleActionClick(matched);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [activeActions, handleActionClick, reasonDialogAction, transitionMutation.isPending]);

  const moveSelectionToIndex = (nextIndex: number) => {
    const target = items[nextIndex];
    if (!target) {
      return;
    }
    setSelectedOrderId(target.order_id);
    setFeedbackBanner(null);
    rowRefs.current[nextIndex]?.focus();
  };

  const handleRowKeyDown = (event: KeyboardEvent<HTMLTableRowElement>, index: number) => {
    if (event.key === "ArrowDown" && index < items.length - 1) {
      event.preventDefault();
      moveSelectionToIndex(index + 1);
    } else if (event.key === "ArrowUp" && index > 0) {
      event.preventDefault();
      moveSelectionToIndex(index - 1);
    } else if (event.key === "Home" && items.length > 0) {
      event.preventDefault();
      moveSelectionToIndex(0);
    } else if (event.key === "End" && items.length > 0) {
      event.preventDefault();
      moveSelectionToIndex(items.length - 1);
    }
  };

  const selectedIndex = items.findIndex((item) => item.order_id === selectedOrderId);
  const queueErrorNotice = queueQuery.isError ? map_order_ops_error_ar(queueQuery.error) : null;
  const lastUpdatedIso = queueQuery.dataUpdatedAt
    ? new Date(queueQuery.dataUpdatedAt).toISOString()
    : null;

  return (
    <div className="grid flex-1 grid-cols-1 xl:grid-cols-[minmax(0,1.4fr)_25rem]">
      {/* MASTER: Operational Order Queue */}
      <section
        aria-label="قائمة طلبات التشغيل للكاشير"
        className="flex min-w-0 flex-col border-[var(--color-border-default)] bg-[var(--color-bg-surface)] xl:border-e"
      >
        {isZeroBranchSupervisor ? (
          <div
            role="status"
            className="flex items-start gap-2.5 border-b border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] px-4 py-2.5 text-xs text-[var(--color-status-warning-fg)]"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              لا توجد فروع مسندة لحسابك حالياً. تواصل مع مدير المطعم لإسناد فرع واحد على الأقل.
            </span>
          </div>
        ) : null}

        {/* New Order Visual Alert Banner */}
        {newOrderAlertCount > 0 ? (
          <div
            role="alert"
            aria-live="assertive"
            data-testid="new-order-alert-banner"
            className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--primitive-orange-500)] bg-[var(--color-bg-accent-subtle)] px-4 py-2 text-xs font-bold text-[var(--color-text-accent)]"
          >
            <span className="inline-flex items-center gap-2">
              <Bell className="h-4 w-4 shrink-0" aria-hidden="true" />
              وصل {newOrderAlertCount === 1 ? "طلب جديد" : `${newOrderAlertCount} طلبات جديدة`} بانتظار قبول المطعم!
            </span>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => setNewOrderAlertCount(0)}
              className="h-7 px-2 text-xs text-current"
            >
              تم الاطلاع
            </Button>
          </div>
        ) : null}

        {/* Compact Operational Counter Strip (click to filter) */}
        <div className="grid grid-cols-2 [&>button]:flex [&>button]:items-center [&>button]:justify-between [&>button]:gap-2 [&>button]:min-h-12 [&>button]:focus-visible:-outline-offset-2 border-b border-[var(--color-border-default)] bg-[var(--color-bg-canvas)] sm:grid-cols-4">
          <button
            aria-pressed={statusFilter === "PENDING_RESTAURANT"}
            type="button"
            onClick={() => {
              setStatusFilter("PENDING_RESTAURANT");
              setOverdueOnly(false);
              setPage(1);
            }}
            className={cn(
              "border-e border-b border-[var(--color-border-subtle)] px-3.5 py-2.5 text-start transition-colors hover:bg-[var(--color-bg-surface)] sm:border-b-0 cursor-pointer",
              statusFilter === "PENDING_RESTAURANT" && "bg-[var(--color-bg-accent-subtle)]",
            )}
          >
            <p className="m-0 text-xs font-semibold text-[var(--color-text-secondary)]">بانتظار القبول</p>
            <p className="m-0 text-lg font-bold tabular-nums text-[var(--color-text-accent)]">
              {queueQuery.isPending ? "—" : pendingCount}
            </p>
          </button>

          <button
            aria-pressed={overdueOnly}
            type="button"
            onClick={() => {
              setOverdueOnly((prev) => !prev);
              setStatusFilter("");
              setPage(1);
            }}
            className={cn(
              "border-b border-[var(--color-border-subtle)] px-3.5 py-2.5 text-start transition-colors hover:bg-[var(--color-bg-surface)] sm:border-e sm:border-b-0 cursor-pointer",
              overdueOnly && "bg-[var(--color-status-danger-bg)]",
            )}
          >
            <p className="m-0 text-xs font-semibold text-[var(--color-text-secondary)]">متأخرة في القبول</p>
            <p
              className={cn(
                "m-0 text-lg font-bold tabular-nums",
                overdueCount > 0
                  ? "text-[var(--color-status-danger-fg)]"
                  : "text-[var(--color-text-primary)]",
              )}
            >
              {queueQuery.isPending ? "—" : overdueCount}
            </p>
          </button>

          <button
            aria-pressed={statusFilter === "PREPARING"}
            type="button"
            onClick={() => {
              setStatusFilter("PREPARING");
              setOverdueOnly(false);
              setPage(1);
            }}
            className={cn(
              "border-e border-[var(--color-border-subtle)] px-3.5 py-2.5 text-start transition-colors hover:bg-[var(--color-bg-surface)] cursor-pointer",
              statusFilter === "PREPARING" && "bg-[var(--color-bg-brand-subtle)]",
            )}
          >
            <p className="m-0 text-xs font-semibold text-[var(--color-text-secondary)]">قيد التجهيز</p>
            <p className="m-0 text-lg font-bold tabular-nums text-[var(--color-text-brand)]">
              {queueQuery.isPending ? "—" : preparingCount}
            </p>
          </button>

          <button
            aria-pressed={statusFilter === "HANDED_TO_COURIER"}
            type="button"
            onClick={() => {
              setStatusFilter("HANDED_TO_COURIER");
              setOverdueOnly(false);
              setPage(1);
            }}
            className={cn(
              "px-3.5 py-2.5 text-start transition-colors hover:bg-[var(--color-bg-surface)] cursor-pointer",
              statusFilter === "HANDED_TO_COURIER" && "bg-[var(--color-bg-subtle)]",
            )}
          >
            <p className="m-0 text-xs font-semibold text-[var(--color-text-secondary)]">سُلّمت للمندوب</p>
            <p className="m-0 text-lg font-bold tabular-nums text-[var(--color-text-primary)]">
              {queueQuery.isPending ? "—" : handedCount}
            </p>
          </button>
        </div>

        {/* High-Speed Operational Toolbar */}
        <div className="flex flex-wrap items-center gap-2 border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-sidebar)] px-3.5 py-2.5">
          <Select
            aria-label="تصفية حسب الفرع"
            wrapperClassName="w-auto min-w-[7.75rem] flex-1 sm:flex-none"
            value={branchId}
            disabled={branchesQuery.isPending}
            onChange={(event) => {
              setBranchId(event.target.value);
              setPage(1);
            }}
            className="h-8 text-xs"
          >
            <option value="">كل الفروع</option>
            {(branchesQuery.data ?? []).map((branch) => (
              <option key={branch.id} value={branch.id}>
                {branch.name}
              </option>
            ))}
          </Select>

          <Select
            aria-label="تصفية حسب الحالة التشغيلية"
            wrapperClassName="w-auto min-w-[9rem] flex-1 sm:flex-none"
            value={statusFilter}
            onChange={(event) => {
              setStatusFilter(event.target.value as OperationalOrderStatus | "");
              setPage(1);
            }}
            className="h-8 text-xs"
          >
            {ACTIVE_QUEUE_FILTER_OPTIONS.map((opt) => (
              <option key={opt.value || "all"} value={opt.value}>
                {opt.labelAr}
              </option>
            ))}
          </Select>

          <Button
            type="button"
            variant={overdueOnly ? "destructive" : "outline"}
            size="sm"
            aria-pressed={overdueOnly}
            onClick={() => {
              setOverdueOnly((prev) => !prev);
              setPage(1);
            }}
            className="h-8 text-xs"
          >
            <Clock className="h-3.5 w-3.5" aria-hidden="true" />
            المتأخرة فقط
          </Button>

          <div className="ms-auto flex flex-wrap items-center gap-1.5">
            <Button
              type="button"
              variant={autoRefresh ? "primary" : "outline"}
              size="sm"
              aria-pressed={autoRefresh}
              onClick={() => setAutoRefresh((prev) => !prev)}
              className="h-8 text-xs"
            >
              تحديث تلقائي (5ث)
            </Button>

            <Button
              type="button"
              variant="outline"
              size="sm"
              aria-pressed={soundEnabled}
              aria-label={soundEnabled ? "كتم التنبيه الصوتي" : "تفعيل التنبيه الصوتي"}
              onClick={() => setSoundEnabled((prev) => !prev)}
              className="h-8 px-2"
            >
              {soundEnabled ? (
                <Bell className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <BellOff className="h-3.5 w-3.5 text-[var(--color-text-muted)]" aria-hidden="true" />
              )}
            </Button>

            <Button
              type="button"
              variant={showFullPrecision ? "primary" : "outline"}
              size="sm"
              aria-pressed={showFullPrecision}
              onClick={() => setShowFullPrecision((prev) => !prev)}
              className="h-8 text-xs"
            >
              {showFullPrecision ? "3 خانات ✓" : "3 خانات"}
            </Button>

            <Button
              type="button"
              variant="ghost"
              size="sm"
              aria-label="تحديث الطلبات"
              isLoading={queueQuery.isFetching}
              onClick={handleRefreshAll}
              className="h-8 px-2"
            >
              {!queueQuery.isFetching ? (
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              ) : null}
            </Button>
            <ViewSwitch cards={cards} onChange={setCards} className="hidden sm:inline-flex" />
          </div>
        </div>

        {/* Permissions / Polling Status Strip */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)] px-3.5 py-1.5 text-xs text-[var(--color-text-secondary)]">
          <span>
            {permissionsQuery.isPending
              ? "جارٍ التحقق من الصلاحيات الفعلية..."
              : permissionsQuery.isError
                ? "تعذّر جلب الصلاحيات — تم تعطيل أزرار التنفيذ لحين التحقق."
                : !hasAnyMutatePermission
                  ? "صلاحياتك الحالية: عرض فقط (لا تملك صلاحية قبول أو رفض أو تغيير حالة الطلبات)."
                  : "الصلاحيات مفعّلة وفق إعدادات المطعم والفرع."}
          </span>
          {lastUpdatedIso ? (
            <span className="tabular-nums text-[var(--color-text-muted)]">
              آخر تحديث: <span className="ltr-isolate font-mono">{format_time_only_ar(lastUpdatedIso)}</span>
            </span>
          ) : null}
        </div>

        {/* Queue Grid */}
        <div className="flex-1 overflow-x-auto">
          {queueQuery.isPending ? (
            <div className="space-y-2 p-4" role="status" aria-label="جارٍ تحميل طلبات الكاشير">
              {Array.from({ length: 6 }).map((_, idx) => (
                <Skeleton key={idx} className="h-11 w-full" />
              ))}
            </div>
          ) : queueErrorNotice ? (
            <div className="p-6">
              <ErrorState
                icon={
                  queueErrorNotice.status === 403 ? (
                    <ShieldAlert className="h-6 w-6" aria-hidden="true" />
                  ) : (
                    <AlertCircle className="h-6 w-6" aria-hidden="true" />
                  )
                }
                title={
                  queueErrorNotice.status === 403
                    ? "لا تملك صلاحية عرض طلبات الكاشير"
                    : "تعذّر تحميل قائمة الطلبات"
                }
                description={queueErrorNotice.messageAr}
                onRetry={handleRefreshAll}
                isRetrying={queueQuery.isFetching}
              />
            </div>
          ) : items.length === 0 ? (
            <div className="p-6">
              <EmptyState
                icon={<ClipboardList className="h-6 w-6" aria-hidden="true" />}
                title={
                  overdueOnly
                    ? "لا توجد طلبات متأخرة في القبول حالياً"
                    : "لا توجد طلبات تشغيل مطابقة"
                }
                description={
                  overdueOnly
                    ? "جميع الطلبات الجديدة ضمن مهلة القبول المحددة."
                    : "ستظهر الطلبات الجديدة تلقائياً فور وصولها من شركاء التوصيل."
                }
              />
            </div>
          ) : (
            <table
              role="grid"
              aria-label="جدول طلبات الكاشير التشغيلية"
              className="cashier-orders w-full border-collapse text-start text-xs"
              data-cards={cards}
            >
              <thead>
                <tr className="border-b border-[var(--color-border-default)] bg-[var(--color-bg-subtle)] font-semibold text-[var(--color-text-secondary)]">
                  <th scope="col" className="px-3 py-2.5 text-start whitespace-nowrap">
                    رقم الطلب
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-start whitespace-nowrap">
                    الحالة التشغيلية
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-start whitespace-nowrap">
                    مهلة القبول / التنبيه
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-end whitespace-nowrap">
                    الإصدار
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-end whitespace-nowrap">
                    آخر تحديث
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-border-subtle)]">
                {items.map((item, index) => {
                  const isSelected = item.order_id === selectedOrderId;
                  const isPending = item.operational_status === "PENDING_RESTAURANT";
                  const isTabStop = isSelected || (selectedIndex === -1 && index === 0);
                  return (
                    <tr
                      key={item.order_id}
                      ref={(el) => {
                        rowRefs.current[index] = el;
                      }}
                      tabIndex={isTabStop ? 0 : -1}
                      aria-selected={isSelected}
                      onClick={() => {
                        setSelectedOrderId(item.order_id);
                        setFeedbackBanner(null);
                      }}
                      onKeyDown={(event) => handleRowKeyDown(event, index)}
                      className={cn(
                        "cursor-pointer transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--color-focus-ring)]",
                        isSelected
                          ? "bg-[var(--color-bg-brand-subtle)]"
                          : item.is_acceptance_overdue
                            ? "bg-[var(--color-status-danger-bg)]/50 hover:bg-[var(--color-status-danger-bg)]"
                            : isPending
                              ? "bg-[var(--color-bg-accent-subtle)]/50 hover:bg-[var(--color-bg-accent-subtle)]"
                              : "hover:bg-[var(--color-bg-canvas)]",
                      )}
                    >
                      <td className="px-3 py-3 whitespace-nowrap">
                        <span className="ltr-isolate font-mono text-sm font-bold text-[var(--color-text-primary)]">
                          {item.external_order_id}
                        </span>
                      </td>
                      <td className="px-3 py-3">
                        <OpsStatusBadge status={item.operational_status} />
                      </td>
                      <td className={cn("px-3 py-3 whitespace-nowrap", !isPending && !item.is_acceptance_overdue && "max-sm:hidden")}>
                        {item.is_acceptance_overdue ? (
                          <Badge variant="danger" data-testid={`overdue-badge-${item.order_id}`}>
                            <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                            {format_overdue_duration_ar(item.overdue_seconds)}
                          </Badge>
                        ) : isPending ? (
                          <span className="inline-flex items-center gap-1 tabular-nums text-[var(--color-text-accent)]">
                            <Clock className="h-3 w-3" aria-hidden="true" />
                            قبل {format_time_only_ar(item.accept_deadline_at)}
                          </span>
                        ) : (
                          <span className="text-[var(--color-text-muted)]">—</span>
                        )}
                      </td>
                      <td className="px-3 py-3 text-end tabular-nums whitespace-nowrap text-[var(--color-text-secondary)]">
                        <span className="ltr-isolate font-mono">v{item.version}</span>
                      </td>
                      <td className="px-3 py-3 text-end tabular-nums whitespace-nowrap text-[var(--color-text-muted)]">
                        <span className="sm:hidden">آخر تحديث </span>
                        {format_time_only_ar(item.updated_at)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        {/* Server-Backed Pagination */}
        {!queueQuery.isPending && !queueQuery.isError && totalOrders > 0 ? (
          <div className="border-t border-[var(--color-border-default)] bg-[var(--color-bg-canvas)]/70 px-3.5 py-2.5">
            <OrdersPagination
              page={queueQuery.data?.page ?? page}
              pageSize={queueQuery.data?.page_size ?? CASHIER_PAGE_SIZE}
              total={totalOrders}
              totalPages={totalPages}
              isFetching={queueQuery.isFetching}
              onPageChange={(nextPage) => setPage(nextPage)}
            />
          </div>
        ) : null}
      </section>

      {/* DETAIL: Sticky Operational Order Inspector + Actions + Timeline */}
      <aside
        aria-label="تفاصيل وعمليات طلب الكاشير"
        className="flex min-w-0 flex-col bg-[var(--color-bg-sidebar)]"
      >
        {!selectedOrderId || !activeOps ? (
          <div className="flex flex-1 items-center justify-center p-6 text-center text-xs text-[var(--color-text-muted)]">
            اختر طلباً من قائمة التشغيل لمعاينة الأصناف وتنفيذ الإجراء المناسب.
          </div>
        ) : (
          <div className="xl:sticky xl:top-[3.5rem] max-h-[calc(100dvh-3.5rem)] overflow-y-auto">
            {/* Header */}
            <div className="flex items-start justify-between gap-2 border-b border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-4 py-3">
              <div className="min-w-0">
                <h1 className="m-0 text-sm font-bold text-[var(--color-text-primary)]">
                  لوحة عمليات الطلب
                </h1>
                <p className="ltr-isolate m-0 truncate font-mono text-xs text-[var(--color-text-muted)]">
                  {activeOps.external_order_id} · v{activeOps.version}
                </p>
              </div>
              <OpsStatusBadge status={activeOps.operational_status} />
            </div>

            <div className="space-y-3 p-3.5">
              {/* Inbound Partner Cancellation Warning Banner */}
              {orderDetail?.status === "CANCELLED" &&
              activeOps.operational_status !== "REJECTED" &&
              activeOps.operational_status !== "CANCELLED_EXCEPTION" ? (
                <div
                  role="alert"
                  data-testid="inbound-cancelled-warning"
                  className="flex items-start gap-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-3 text-xs font-semibold text-[var(--color-status-danger-fg)]"
                >
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>
                    تنبيه: تم إلغاء هذا الطلب من شركة التوصيل! يرجى إيقاف التجهيز فوراً وإثبات
                    الإلغاء الاستثنائي أو مراجعة المشرف.
                  </span>
                </div>
              ) : null}

              {/* SLA Overdue Warning */}
              {activeOps.is_acceptance_overdue ? (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-3 text-xs font-semibold text-[var(--color-status-danger-fg)]"
                >
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>
                    تنبيه تأخر في القبول ({format_overdue_duration_ar(activeOps.overdue_seconds)}) —
                    الطلب لا يُرفض تلقائياً ويلزم اتخاذ قرار يدوي.
                  </span>
                </div>
              ) : null}

              {/* Feedback Banner (Success / 403 / 404 / 409 Conflict / 422) */}
              {feedbackBanner ? (
                <div
                  role={feedbackBanner.tone === "error" ? "alert" : "status"}
                  aria-live="polite"
                  className={cn(
                    "space-y-2 rounded-[var(--primitive-radius-sm)] border p-3 text-xs font-medium",
                    feedbackBanner.tone === "success"
                      ? "border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] text-[var(--color-status-success-fg)]"
                      : "border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]",
                  )}
                >
                  <p className="m-0 flex items-start gap-2">
                    {feedbackBanner.tone === "success" ? (
                      <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    ) : (
                      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    )}
                    <span>{feedbackBanner.messageAr}</span>
                  </p>
                  {feedbackBanner.isVersionConflict ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={handleRefreshAll}
                      className="h-7 text-xs"
                    >
                      <RefreshCw className="h-3 w-3" aria-hidden="true" />
                      تحديث الحالة الحالية
                    </Button>
                  ) : null}
                </div>
              ) : null}

              {/* Operational Action Panel (Strictly Backend Permission-Gated) */}
              <div className="space-y-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-3">
                <p className="m-0 text-xs font-bold text-[var(--color-text-secondary)]">
                  الإجراءات المتاحة
                </p>

                {permissionsQuery.isPending ? (
                  <Skeleton className="h-9 w-full" />
                ) : activeActions.length === 0 ? (
                  <p className="m-0 text-xs text-[var(--color-text-muted)]">
                    هذا الطلب في حالة نهائية ({OPERATIONAL_STATUS_META[activeOps.operational_status].labelAr}) — لا توجد إجراءات لاحقة.
                  </p>
                ) : activeActions.every((act) => !act.permitted) ? (
                  <p
                    role="note"
                    className="m-0 flex items-center gap-1.5 text-xs text-[var(--color-text-muted)]"
                  >
                    <ShieldAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    لا تملك صلاحية تنفيذ الإجراءات التالية على هذا الفرع.
                  </p>
                ) : (
                  <div className="flex flex-wrap gap-2">
                    {activeActions
                      .filter((act) => act.permitted)
                      .map((act) => (
                        <Button
                          key={act.targetStatus}
                          type="button"
                          variant={act.buttonVariant}
                          size="sm"
                          disabled={transitionMutation.isPending || opsDetailQuery.isPending}
                          isLoading={
                            transitionMutation.isPending &&
                            transitionMutation.variables?.payload.target_status === act.targetStatus
                          }
                          onClick={() => handleActionClick(act)}
                          className="flex-1 min-w-[7.5rem]"
                        >
                          {act.labelAr}
                          {act.shortcutHint ? (
                            <span className="ltr-isolate ms-1 rounded border border-current/25 px-1 font-mono text-[10px] opacity-80">
                              {act.shortcutHint}
                            </span>
                          ) : null}
                        </Button>
                      ))}
                  </div>
                )}

                {activeOps.reason ? (
                  <p className="m-0 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] px-2.5 py-1.5 text-xs text-[var(--color-status-danger-fg)]">
                    <strong>سبب القرار:</strong> {activeOps.reason}
                  </p>
                ) : null}
              </div>

              {/* Order Line Items & Totals Card */}
              <div className="space-y-3 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 text-xs">
                {orderDetailQuery.isPending ? (
                  <div className="space-y-2">
                    <Skeleton className="h-4 w-32" />
                    <Skeleton className="h-24 w-full" />
                  </div>
                ) : orderDetailQuery.isError || !orderDetail ? (
                  <ErrorState
                    title="تعذّر تحميل تفاصيل الأصناف"
                    description="أعد المحاولة لجلب بنود الطلب والإجمالي."
                    onRetry={() => void orderDetailQuery.refetch()}
                  />
                ) : (
                  <>
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-2 font-semibold text-[var(--color-text-primary)]">
                        <PartnerMonogram
                          code={orderDetail.source_code}
                          name={orderDetail.source_name}
                          size="sm"
                        />
                        {orderDetail.source_name}
                      </span>
                      <span className="ltr-isolate font-mono text-[var(--color-text-muted)]">
                        {orderDetail.branch_code}
                      </span>
                    </div>

                    <div className="flex justify-between text-[var(--color-text-muted)]">
                      <span>وقت الطلب</span>
                      <span className="tabular-nums">
                        {format_datetime_ar(orderDetail.placed_at)}
                      </span>
                    </div>

                    <hr className="border-0 border-t border-dashed border-[var(--color-border-control)]" />

                    {(orderDetail.items ?? []).length === 0 ? (
                      <p className="m-0 py-2 text-center text-[var(--color-text-muted)]">
                        لا توجد بنود أصناف مسجّلة.
                      </p>
                    ) : (
                      <div className="space-y-2">
                        {(orderDetail.items ?? []).map((item) => {
                          const optionLabels = Array.isArray(item.options)
                            ? item.options
                                .map((opt) =>
                                  format_order_item_option_safe(opt, orderDetail.currency),
                                )
                                .filter((label): label is string => label !== null)
                            : [];
                          return (
                            <div key={item.id} className="space-y-0.5">
                              <div className="flex items-start justify-between gap-2">
                                <div className="min-w-0">
                                  <p className="m-0 font-semibold text-[var(--color-text-primary)]">
                                    {item.item_name}
                                  </p>
                                  <p className="m-0 tabular-nums text-[var(--color-text-muted)]">
                                    {item.quantity} ×{" "}
                                    {format_money(
                                      item.unit_price,
                                      moneyOptions(orderDetail.currency),
                                    )}
                                  </p>
                                </div>
                                <span className="font-semibold tabular-nums whitespace-nowrap text-[var(--color-text-primary)]">
                                  {format_money(
                                    item.line_total,
                                    moneyOptions(orderDetail.currency),
                                  )}
                                </span>
                              </div>
                              {optionLabels.length > 0 ? (
                                <ul className="m-0 list-none space-y-0.5 ps-3 text-[var(--color-text-secondary)]">
                                  {optionLabels.map((label, optIdx) => (
                                    <li key={`${item.id}-opt-${optIdx}`}>+ {label}</li>
                                  ))}
                                </ul>
                              ) : null}
                            </div>
                          );
                        })}
                      </div>
                    )}

                    <hr className="border-0 border-t border-dashed border-[var(--color-border-control)]" />

                    <dl className="m-0 space-y-1">
                      <div className="flex justify-between gap-2">
                        <dt className="text-[var(--color-text-secondary)]">المجموع الفرعي</dt>
                        <dd className="m-0 tabular-nums">
                          {format_money(
                            orderDetail.subtotal_amount,
                            moneyOptions(orderDetail.currency),
                          )}
                        </dd>
                      </div>
                      <div className="flex justify-between gap-2">
                        <dt className="text-[var(--color-text-secondary)]">الخصم</dt>
                        <dd className="m-0 tabular-nums">
                          {format_money(
                            orderDetail.discount_total,
                            moneyOptions(orderDetail.currency),
                          )}
                        </dd>
                      </div>
                      <div className="flex justify-between gap-2">
                        <dt className="text-[var(--color-text-secondary)]">رسوم التوصيل</dt>
                        <dd className="m-0 tabular-nums">
                          {format_money(
                            orderDetail.delivery_fee,
                            moneyOptions(orderDetail.currency),
                          )}
                        </dd>
                      </div>
                      <div className="flex justify-between gap-2">
                        <dt className="text-[var(--color-text-secondary)]">الضريبة</dt>
                        <dd className="m-0 tabular-nums text-[var(--color-text-muted)]">
                          {format_money(
                            orderDetail.tax_total,
                            moneyOptions(orderDetail.currency),
                          )}
                        </dd>
                      </div>
                      <div className="flex justify-between gap-2 border-t-2 border-[var(--color-text-primary)] pt-2 text-sm font-bold">
                        <dt>الإجمالي</dt>
                        <dd className="m-0 tabular-nums whitespace-nowrap">
                          {format_money(
                            orderDetail.total_amount,
                            moneyOptions(orderDetail.currency),
                          )}
                        </dd>
                      </div>
                    </dl>

                    <div className="flex flex-wrap gap-2 pt-1">
                      <div className="flex flex-wrap gap-1.5 w-full">
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={!opsDetailQuery.data}
                          onClick={() => {
                            if (opsDetailQuery.data) {
                              print_order_receipt(opsDetailQuery.data, orderDetail, "KITCHEN_TICKET");
                            }
                          }}
                          className="flex-1"
                        >
                          <Printer className="h-3.5 w-3.5" aria-hidden="true" />
                          وصل المطبخ
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={!opsDetailQuery.data}
                          onClick={() => {
                            if (opsDetailQuery.data) {
                              print_order_receipt(opsDetailQuery.data, orderDetail, "COURIER_HANDOVER_SLIP");
                            }
                          }}
                          className="flex-1"
                        >
                          <Printer className="h-3.5 w-3.5" aria-hidden="true" />
                          وصل المندوب
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={!opsDetailQuery.data}
                          onClick={() => {
                            if (opsDetailQuery.data) {
                              print_order_receipt(opsDetailQuery.data, orderDetail, "DETAILED_ADMIN_INVOICE");
                            }
                          }}
                          className="flex-1"
                        >
                          <Printer className="h-3.5 w-3.5" aria-hidden="true" />
                          فاتورة / PDF
                        </Button>
                      </div>

                      <Button asChild variant="ghost" size="sm" className="flex-1">
                        <Link to={`/orders/${encodeURIComponent(orderDetail.id)}`}>
                          <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                          تفاصيل الطلب
                        </Link>
                      </Button>
                    </div>
                  </>
                )}
              </div>

              {/* Append-Only Operational Timeline */}
              <div className="space-y-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-3.5 text-xs">
                <p className="m-0 flex items-center gap-1.5 font-bold text-[var(--color-text-primary)]">
                  <History className="h-3.5 w-3.5 text-[var(--color-text-brand)]" aria-hidden="true" />
                  السجل الزمني للعمليات
                </p>

                {opsDetailQuery.isPending ? (
                  <Skeleton className="h-16 w-full" />
                ) : opsDetailQuery.isError ? (
                  <p className="m-0 text-[var(--color-status-danger-fg)]">
                    تعذّر تحميل السجل الزمني للعمليات.
                  </p>
                ) : (opsDetailQuery.data?.events ?? []).length === 0 ? (
                  <p className="m-0 text-[var(--color-text-muted)]">لا توجد أحداث مسجّلة بعد.</p>
                ) : (
                  <ol className="m-0 list-none space-y-2 p-0">
                    {(opsDetailQuery.data?.events ?? []).map((ev) => (
                      <li
                        key={ev.id}
                        className="border-s-2 border-[var(--color-border-brand)] ps-2.5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-[var(--color-text-primary)]">
                            {OPERATIONAL_STATUS_META[ev.to_status].labelAr}
                          </span>
                          <span className="ltr-isolate font-mono text-[11px] text-[var(--color-text-muted)]">
                            v{ev.version_after}
                          </span>
                        </div>
                        <p className="m-0 tabular-nums text-[11px] text-[var(--color-text-muted)]">
                          {format_datetime_ar(ev.occurred_at)}
                        </p>
                        {ev.reason ? (
                          <p className="m-0 text-[11px] text-[var(--color-status-danger-fg)]">
                            السبب: {ev.reason}
                          </p>
                        ) : null}
                      </li>
                    ))}
                  </ol>
                )}
              </div>

              <div className="pb-2">
                <Badge variant="neutral">لوحة المفاتيح: ↑ / ↓ للتنقل · A قبول · R رفض · P تجهيز · D جاهز · H تسليم</Badge>
              </div>
            </div>
          </div>
        )}
      </aside>

      {/* Mandatory Reason Dialog for REJECTED / CANCELLED_EXCEPTION */}
      <CashierReasonDialog
        open={reasonDialogAction !== null}
        action={reasonDialogAction}
        externalOrderId={activeOps?.external_order_id ?? ""}
        isSubmitting={transitionMutation.isPending}
        serverError={reasonServerError}
        onCancel={() => {
          if (!transitionMutation.isPending) {
            setReasonDialogAction(null);
            setReasonServerError(null);
          }
        }}
        onConfirm={(reason) => {
          if (reasonDialogAction) {
            void executeTransition(reasonDialogAction, reason);
          }
        }}
      />
    </div>
  );
}
