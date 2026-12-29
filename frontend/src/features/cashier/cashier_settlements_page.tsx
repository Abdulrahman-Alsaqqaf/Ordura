import {
  AlertCircle,
  CheckCircle2,
  ClipboardList,
  History,
  Landmark,
  Plus,
  Printer,
  RefreshCw,
  ShieldAlert,
  Wallet,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { SettlementAgreements } from "./settlement_agreements";
import type { SettlementPeriodType, SettlementStatus } from "@/api/settlement_types";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ModalDialog } from "@/components/ui/modal_dialog";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { generate_idempotency_key } from "@/features/cashier/order_ops_constants";
import {
  aden_day, due_label, format_micro_decimal,
  compute_preview_due_and_diff,
  map_settlement_error_ar,
  parse_decimal_micro,
  print_settlement_statement,
  SETTLEMENT_EVENT_LABELS_AR,
  SETTLEMENT_PERIOD_LABELS_AR,
  SETTLEMENT_PERIOD_TYPES,
  SETTLEMENT_STATUS_META,
  SETTLEMENT_STATUSES,
} from "@/features/cashier/settlement_constants";
import { use_my_permissions_query } from "@/features/cashier/use_order_ops_queries";
import {
  use_eligible_settlement_orders_query,
  use_receivables,
  use_settlement_detail_query,
  use_settlement_mutations,
  use_settlements_list_query,
} from "@/features/cashier/use_settlement_queries";
import { OrdersPagination } from "@/features/orders/orders_table";
import {
  use_active_integrations_query,
  use_branches_query,
} from "@/features/orders/use_orders_queries";
import { cn } from "@/lib/cn";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money } from "@/lib/format_money";

const PAGE_SIZE = 20;

function default_period_range(type: SettlementPeriodType): { start: string; end: string } {
  const now = new Date(aden_day(Date.now()));
  const y = now.getUTCFullYear();
  const m = now.getUTCMonth();
  if (type === "MONTHLY") {
    const start = new Date(Date.UTC(y, m, 1)).toISOString().slice(0, 10);
    const end = new Date(Date.UTC(y, m + 1, 1)).toISOString().slice(0, 10);
    return { start, end };
  }
  const day = now.getUTCDate();
  if (day <= 15) {
    return {
      start: new Date(Date.UTC(y, m, 1)).toISOString().slice(0, 10),
      end: new Date(Date.UTC(y, m, 16)).toISOString().slice(0, 10),
    };
  }
  return {
    start: new Date(Date.UTC(y, m, 16)).toISOString().slice(0, 10),
    end: new Date(Date.UTC(y, m + 1, 1)).toISOString().slice(0, 10),
  };
}

function aden_midnight(dateStr: string): string {
  return `${dateStr}T00:00:00+03:00`;
}

export function CashierSettlementsPage() {
  const [page, setPage] = useState(1);
  const [branchFilter, setBranchFilter] = useState("");
  const [integrationFilter, setIntegrationFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState<SettlementStatus | "">("");
  const [periodFilter, setPeriodFilter] = useState<SettlementPeriodType | "">("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [banner, setBanner] = useState<{
    readonly tone: "success" | "error";
    readonly messageAr: string;
    readonly isVersionConflict?: boolean;
  } | null>(null);

  // Create settlement modal state
  const [createOpen, setCreateOpen] = useState(false);
  const [cBranchId, setCBranchId] = useState("");
  const [cIntegrationId, setCIntegrationId] = useState("");
  const [cPeriodType, setCPeriodType] = useState<SettlementPeriodType>("MONTHLY");
  const initialRange = default_period_range("MONTHLY");
  const [cStart, setCStart] = useState(initialRange.start);
  const [cEnd, setCEnd] = useState(initialRange.end);
  const [cDeductions, setCDeductions] = useState("0.000");
  const [cAdjustment, setCAdjustment] = useState("0.000");
  const [cNotes, setCNotes] = useState("");
  const [cError, setCError] = useState<string | null>(null);
  const [previewEnabled, setPreviewEnabled] = useState(false);

  // Payment modal state
  const [payOpen, setPayOpen] = useState(false);
  const [payAmount, setPayAmount] = useState("");
  const [payRef, setPayRef] = useState("");
  const [payNotes, setPayNotes] = useState("");
  const [payError, setPayError] = useState<string | null>(null);

  // Cancel modal state
  const [cancelOpen, setCancelOpen] = useState(false);
  const [cancelReason, setCancelReason] = useState("");
  const [cancelError, setCancelError] = useState<string | null>(null);

  const branchesQuery = use_branches_query();
  const integrationsQuery = use_active_integrations_query();
  const branches = branchesQuery.data ?? [];
  const integrations = integrationsQuery.data ?? [];

  const balances = use_receivables(branchFilter, integrationFilter);
  const listQuery = use_settlements_list_query({
    page,
    page_size: PAGE_SIZE,
    ...(branchFilter ? { branch_id: branchFilter } : {}),
    ...(integrationFilter ? { integration_id: integrationFilter } : {}),
    ...(statusFilter ? { status: statusFilter } : {}),
    ...(periodFilter ? { period_type: periodFilter } : {}),
  });
  const items = listQuery.data?.items ?? [];

  useEffect(() => {
    if (items.length === 0) {
      setSelectedId(null);
      return;
    }
    if (!selectedId || !items.some((s) => s.id === selectedId)) {
      setSelectedId(items[0]!.id);
    }
  }, [items, selectedId]);

  const detailQuery = use_settlement_detail_query(selectedId ?? "");
  const activeSettlement = detailQuery.data ?? null;

  const permBranchId = activeSettlement?.branch_id ?? (branchFilter || undefined);
  const permissionsQuery = use_my_permissions_query(permBranchId);
  const perms = useMemo(
    () =>
      permissionsQuery.data && !permissionsQuery.isError
        ? new Set(permissionsQuery.data.effective_permissions)
        : null,
    [permissionsQuery.data, permissionsQuery.isError],
  );

  // Also check tenant-level create permission when no settlement is selected yet
  const tenantPermsQuery = use_my_permissions_query(undefined);
  const canCreateAny =
    tenantPermsQuery.data?.effective_permissions.includes("settlements.create") ?? false;
  const canApprove = perms?.has("settlements.approve") ?? false;
  const canPay = perms?.has("settlements.record_payment") ?? false;
  const canCancel =
    (perms?.has("settlements.approve") ?? false) || (perms?.has("settlements.create") ?? false);

  const branchName = (id: string) => branches.find((b) => b.id === id)?.name ?? (id ?? "").slice(0, 8);
  const partnerName = (intId: string) =>
    integrations.find((i) => i.integration_id === intId)?.source_name ?? (intId ?? "").slice(0, 8);

  const eligibleQueryParams =
    createOpen && previewEnabled && cBranchId && cIntegrationId && cStart && cEnd
      ? {
          branch_id: cBranchId,
          integration_id: cIntegrationId,
          period_start: aden_midnight(cStart),
          period_end: aden_midnight(cEnd),
        }
      : null;
  const eligibleQuery = use_eligible_settlement_orders_query(eligibleQueryParams, previewEnabled);
  const previewCalc = compute_preview_due_and_diff(
    eligibleQuery.data?.gross_sales_amount ?? "0.000",
    cDeductions,
    cAdjustment,
  );

  const { createMutation, approveMutation, paymentMutation, cancelMutation } =
    use_settlement_mutations();
  const isBusy =
    createMutation.isPending ||
    approveMutation.isPending ||
    paymentMutation.isPending ||
    cancelMutation.isPending;

  const openCreateModal = () => {
    const r = default_period_range(cPeriodType);
    setCBranchId(branchFilter || branches[0]?.id || "");
    setCIntegrationId(integrationFilter || integrations[0]?.integration_id || "");
    setCStart(r.start);
    setCEnd(r.end);
    setCDeductions("0.000");
    setCAdjustment("0.000");
    setCNotes("");
    setCError(null);
    setPreviewEnabled(false);
    setCreateOpen(true);
  };

  const handleCreateSubmit = async () => {
    if (!cBranchId || !cIntegrationId) {
      setCError("اختر الفرع وقناة شريك التوصيل أولاً.");
      return;
    }
    if (!eligibleQuery.data || eligibleQuery.data.orders_count === 0) {
      setCError("عاين الطلبات المؤهلة أولاً وتأكد من وجود طلبات مسلّمة للمندوب ضمن الفترة.");
      return;
    }
    if (!previewCalc.valid) {
      setCError(previewCalc.errorAr ?? "قيم مالية غير صالحة.");
      return;
    }
    const adjMicro = parse_decimal_micro(cAdjustment) ?? 0n;
    if (adjMicro !== 0n && !cNotes.trim()) {
      setCError("يجب إدخال ملاحظة توضح سبب التعديل اليدوي عند إدخال قيمة غير صفرية.");
      return;
    }
    setCError(null);
    try {
      const res = await createMutation.mutateAsync({
        branch_id: cBranchId,
        integration_id: cIntegrationId,
        period_type: cPeriodType,
        period_start: aden_midnight(cStart),
        period_end: aden_midnight(cEnd),
        ...(eligibleQuery.data.currency ? { currency: eligibleQuery.data.currency } : {}),
        partner_deductions_amount: cDeductions.trim() || "0.000",
        manual_adjustment_amount: cAdjustment.trim() || "0.000",
        ...(cNotes.trim() ? { notes: cNotes.trim() } : {}),
        idempotency_key: generate_idempotency_key("stl-create"),
      });
      setCreateOpen(false);
      setSelectedId(res.settlement.id);
      setBanner({
        tone: "success",
        messageAr: `تم إنشاء مسودة التسوية لعدد ${res.settlement.orders_count} طلب بمبلغ مستحق ${format_money(res.settlement.due_amount, { currency: res.settlement.currency, fractionDigits: 3 })}.`,
      });
    } catch (err) {
      setCError(map_settlement_error_ar(err).messageAr);
    }
  };

  const handleApprove = async () => {
    if (!activeSettlement || isBusy) return;
    setBanner(null);
    try {
      const res = await approveMutation.mutateAsync({
        id: activeSettlement.id,
        payload: {
          expected_version: activeSettlement.version,
          idempotency_key: generate_idempotency_key("stl-approve"),
        },
      });
      setBanner({
        tone: "success",
        messageAr: `تم اعتماد التسوية (v${res.settlement.version}) وأصبحت جاهزة لتسجيل الدفعات.`,
      });
    } catch (err) {
      const n = map_settlement_error_ar(err);
      setBanner({ tone: "error", messageAr: n.messageAr, isVersionConflict: n.isVersionConflict });
    }
  };

  const handleRecordPayment = async () => {
    if (!activeSettlement || isBusy) return;
    const amtMicro = parse_decimal_micro(payAmount);
    const remMicro = parse_decimal_micro(activeSettlement.remaining_amount) ?? 0n;
    if (amtMicro === null || amtMicro <= 0n) {
      setPayError("أدخل مبلغ دفعة أكبر من 0.000 بحد أقصى 3 خانات عشرية.");
      return;
    }
    if (amtMicro > remMicro) {
      setPayError("مبلغ الدفعة يتجاوز المتبقي المستحق؛ الدفع الزائد غير مسموح.");
      return;
    }
    setPayError(null);
    try {
      const res = await paymentMutation.mutateAsync({
        id: activeSettlement.id,
        payload: {
          expected_version: activeSettlement.version,
          amount: payAmount.trim(),
          ...(payRef.trim() ? { payment_reference: payRef.trim() } : {}),
          ...(payNotes.trim() ? { notes: payNotes.trim() } : {}),
          idempotency_key: generate_idempotency_key("stl-pay"),
        },
      });
      setPayOpen(false);
      setBanner({
        tone: "success",
        messageAr: `تم تسجيل الدفعة بنجاح — الحالة الحالية: ${SETTLEMENT_STATUS_META[res.settlement.status].labelAr}.`,
      });
    } catch (err) {
      setPayError(map_settlement_error_ar(err).messageAr);
    }
  };

  const handleCancelSettlement = async () => {
    if (!activeSettlement || isBusy) return;
    if (!cancelReason.trim()) {
      setCancelError("يجب إدخال سبب واضح لإلغاء التسوية.");
      return;
    }
    setCancelError(null);
    try {
      await cancelMutation.mutateAsync({
        id: activeSettlement.id,
        payload: {
          expected_version: activeSettlement.version,
          reason: cancelReason.trim(),
          idempotency_key: generate_idempotency_key("stl-cancel"),
        },
      });
      setCancelOpen(false);
      setBanner({
        tone: "success",
        messageAr: "تم إلغاء التسوية وتحرير الطلبات المرتبطة بها لإمكانية إدراجها لاحقاً.",
      });
    } catch (err) {
      setCancelError(map_settlement_error_ar(err).messageAr);
    }
  };

  const listError = listQuery.isError ? map_settlement_error_ar(listQuery.error) : null;

  return (
    <div className="grid flex-1 grid-cols-1 xl:grid-cols-[minmax(0,1.25fr)_30rem]">
      {/* MASTER: Settlements Ledger List */}
      <section
        aria-label="قائمة تسويات شركات التوصيل"
        className="flex min-w-0 flex-col border-[var(--color-border-default)] bg-[var(--color-bg-surface)] xl:border-e"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--color-border-default)] px-4 py-3">
          <div>
            <h1 className="m-0 flex items-center gap-2 text-lg font-bold text-[var(--color-text-primary)]">
              <Landmark className="h-5 w-5 text-[var(--color-text-brand)]" aria-hidden="true" />
              التسويات المالية لشركات التوصيل
            </h1>
            <p className="m-0 text-xs text-[var(--color-text-secondary)]">
              أرصدة الكشوف المعتمدة لكل الفترات ضمن الفرع والشركة المحدّدين. سجّل التحويل عند استلامه فقط.
            </p>
          </div>
          {canCreateAny ? (
            <Button type="button" variant="primary" size="sm" onClick={openCreateModal}>
              <Plus className="h-4 w-4" aria-hidden="true" />
              إنشاء تسوية جديدة
            </Button>
          ) : null}
        </div>

        {canCreateAny && <SettlementAgreements channels={integrations} />}
        {balances.isError ? <p role="alert">تعذر التحقق من إجمالي الأرصدة.</p> :
          balances.data && (
            <div className="grid gap-2 p-3 sm:grid-cols-2" aria-label="أرصدة الشركات">
              {!balances.data.length && <span>لا توجد كشوف معتمدة بعد.</span>}
              {balances.data.map((g) => {
                const money = (n: bigint) => format_money(format_micro_decimal(n), {
                  currency: g.currency, fractionDigits: n % 1000n ? 3 : 0,
                });
                return (
                  <section key={g.integration + g.currency} className="rounded-lg border border-[var(--color-border-default)] p-3 text-sm">
                    <strong>{partnerName(g.integration)}</strong>
                    <div className="my-1 font-bold text-[var(--color-text-brand)]">المتبقي {money(g.remaining)}</div>
                    <div>المستلم {money(g.paid)}</div>
                    <small>{g.next ? due_label(g.next) : "سُدّدت الكشوف المعتمدة"}</small>
                  </section>
                );
              })}
            </div>
          )}

        {/* Filter Bar */}
        <div className="flex flex-wrap items-center gap-2 border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-sidebar)] px-4 py-2.5">
          <Select
            aria-label="تصفية التسويات حسب الفرع"
            wrapperClassName="w-auto min-w-[8.5rem] flex-1 sm:flex-none"
            value={branchFilter}
            onChange={(e) => {
              setBranchFilter(e.target.value);
              setPage(1);
            }}
            className="h-8 text-xs"
          >
            <option value="">كل الفروع</option>
            {branches.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </Select>

          <Select
            aria-label="تصفية التسويات حسب الشريك"
            wrapperClassName="w-auto min-w-[9rem] flex-1 sm:flex-none"
            value={integrationFilter}
            onChange={(e) => {
              setIntegrationFilter(e.target.value);
              setPage(1);
            }}
            className="h-8 text-xs"
          >
            <option value="">كل الشركاء</option>
            {integrations.map((i) => (
              <option key={i.integration_id} value={i.integration_id}>
                {i.source_name}
              </option>
            ))}
          </Select>

          <Select
            aria-label="تصفية التسويات حسب الحالة"
            wrapperClassName="w-auto min-w-[8.5rem] flex-1 sm:flex-none"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value as SettlementStatus | "");
              setPage(1);
            }}
            className="h-8 text-xs"
          >
            <option value="">كل الحالات</option>
            {SETTLEMENT_STATUSES.map((s) => (
              <option key={s} value={s}>
                {SETTLEMENT_STATUS_META[s].labelAr}
              </option>
            ))}
          </Select>

          <Select
            aria-label="تصفية حسب نوع الفترة"
            wrapperClassName="w-auto min-w-[8rem] flex-1 sm:flex-none"
            value={periodFilter}
            onChange={(e) => {
              setPeriodFilter(e.target.value as SettlementPeriodType | "");
              setPage(1);
            }}
            className="h-8 text-xs"
          >
            <option value="">كل الفترات</option>
            {SETTLEMENT_PERIOD_TYPES.map((p) => (
              <option key={p} value={p}>
                {SETTLEMENT_PERIOD_LABELS_AR[p]}
              </option>
            ))}
          </Select>

          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label="تحديث التسويات"
            isLoading={listQuery.isFetching}
            onClick={() => {
              void listQuery.refetch();
              if (selectedId) void detailQuery.refetch();
            }}
            className="ms-auto h-8 px-2"
          >
            {!listQuery.isFetching ? <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> : null}
          </Button>
        </div>

        <div className="flex-1 overflow-x-auto">
          {listQuery.isPending ? (
            <div className="space-y-2 p-4">
              {Array.from({ length: 5 }).map((_, i) => (
                <Skeleton key={i} className="h-11 w-full" />
              ))}
            </div>
          ) : listError ? (
            <div className="p-6">
              <ErrorState
                icon={
                  listError.status === 403 ? (
                    <ShieldAlert className="h-6 w-6" aria-hidden="true" />
                  ) : (
                    <AlertCircle className="h-6 w-6" aria-hidden="true" />
                  )
                }
                title={
                  listError.status === 403
                    ? "لا تملك صلاحية عرض التسويات المالية"
                    : "تعذّر تحميل التسويات"
                }
                description={listError.messageAr}
                onRetry={() => void listQuery.refetch()}
              />
            </div>
          ) : items.length === 0 ? (
            <div className="p-6">
              <EmptyState
                icon={<ClipboardList className="h-6 w-6" aria-hidden="true" />}
                title="لا توجد تسويات مسجّلة حالياً"
                description="أنشئ مسودة تسوية جديدة لتجميع طلبات التسليم للمندوب ضمن فترة محددة."
                action={
                  canCreateAny ? (
                    <Button type="button" variant="primary" size="sm" onClick={openCreateModal}>
                      إنشاء تسوية جديدة
                    </Button>
                  ) : undefined
                }
              />
            </div>
          ) : (
            <table className="w-full border-collapse text-start text-xs">
              <thead>
                <tr className="border-b border-[var(--color-border-default)] bg-[var(--color-bg-subtle)] font-semibold text-[var(--color-text-secondary)]">
                  <th scope="col" className="px-3 py-2.5 text-start whitespace-nowrap">
                    الشريك / الفرع
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-start whitespace-nowrap">
                    الفترة
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-start whitespace-nowrap">
                    الحالة
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-end whitespace-nowrap">
                    المستحق
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-end whitespace-nowrap">
                    المتبقي
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-border-subtle)]">
                {items.map((st) => {
                  const selected = st.id === selectedId;
                  return (
                    <tr
                      key={st.id}
                      onClick={() => {
                        setSelectedId(st.id);
                        setBanner(null);
                      }}
                      className={cn(
                        "cursor-pointer transition-colors",
                        selected
                          ? "bg-[var(--color-bg-brand-subtle)]"
                          : "hover:bg-[var(--color-bg-canvas)]",
                      )}
                    >
                      <td className="px-3 py-3">
                        <p className="m-0 font-semibold text-[var(--color-text-primary)]">
                          {partnerName(st.integration_id)}
                        </p>
                        <p className="m-0 text-[var(--color-text-muted)]">
                          {branchName(st.branch_id)} · {st.orders_count} طلب
                        </p>
                      </td>
                      <td className="px-3 py-3 whitespace-nowrap">
                        <p className="m-0 font-medium">{SETTLEMENT_PERIOD_LABELS_AR[st.period_type]}</p>
                        <p className="ltr-isolate m-0 font-mono text-[11px] text-[var(--color-text-muted)]">
                          {aden_day(Date.parse(st.period_start))} ← {aden_day(Date.parse(st.period_end) - 1)}
                        </p>
                      </td>
                      <td className="px-3 py-3">
                        <Badge variant={SETTLEMENT_STATUS_META[st.status].badgeVariant} dot>
                          {SETTLEMENT_STATUS_META[st.status].labelAr}
                        </Badge>
                      </td>
                      <td className="px-3 py-3 text-end font-semibold tabular-nums whitespace-nowrap">
                        {format_money(st.due_amount, { currency: st.currency, fractionDigits: 3 })}
                      </td>
                      <td className="px-3 py-3 text-end font-bold tabular-nums whitespace-nowrap text-[var(--color-text-accent)]">
                        {format_money(st.remaining_amount, {
                          currency: st.currency,
                          fractionDigits: 3,
                        })}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        {!listQuery.isPending && !listQuery.isError && (listQuery.data?.total ?? 0) > 0 ? (
          <div className="border-t border-[var(--color-border-default)] px-4 py-2.5">
            <OrdersPagination
              page={listQuery.data?.page ?? page}
              pageSize={listQuery.data?.page_size ?? PAGE_SIZE}
              total={listQuery.data?.total ?? 0}
              totalPages={listQuery.data?.total_pages ?? 1}
              isFetching={listQuery.isFetching}
              onPageChange={setPage}
            />
          </div>
        ) : null}
      </section>

      {/* DETAIL: Settlement Statement, Payments & Audit Trail */}
      {listError?.status === 403 ? null : (
      <aside
        aria-label="تفاصيل كشف التسوية"
        className="flex min-w-0 flex-col bg-[var(--color-bg-sidebar)]"
      >
        {!selectedId || detailQuery.isPending ? (
          <div className="flex flex-1 items-center justify-center p-6 text-center text-xs text-[var(--color-text-muted)]">
            {detailQuery.isPending && selectedId ? (
              <Skeleton className="h-48 w-full" />
            ) : (
              "اختر تسوية من القائمة لمراجعة الطلبات والدفعات والسجل المالي."
            )}
          </div>
        ) : detailQuery.isError || !activeSettlement ? (
          <div className="p-5">
            <ErrorState
              title="تعذّر تحميل تفاصيل التسوية"
              description={map_settlement_error_ar(detailQuery.error).messageAr}
              onRetry={() => void detailQuery.refetch()}
            />
          </div>
        ) : (
          <div className="max-h-[calc(100dvh-3.5rem)] space-y-3 overflow-y-auto p-3.5 xl:sticky xl:top-[3.5rem]">
            <div className="flex items-start justify-between gap-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-3">
              <div>
                <h2 className="m-0 text-sm font-bold text-[var(--color-text-primary)]">
                  {partnerName(activeSettlement.integration_id)}
                </h2>
                <p className="ltr-isolate m-0 font-mono text-xs text-[var(--color-text-muted)]">
                  {branchName(activeSettlement.branch_id)} · v{activeSettlement.version}
                </p>
              </div>
              <Badge variant={SETTLEMENT_STATUS_META[activeSettlement.status].badgeVariant} dot>
                {SETTLEMENT_STATUS_META[activeSettlement.status].labelAr}
              </Badge>
            </div>

            {banner ? (
              <div
                role={banner.tone === "error" ? "alert" : "status"}
                className={cn(
                  "space-y-2 rounded-[var(--primitive-radius-sm)] border p-3 text-xs font-medium",
                  banner.tone === "success"
                    ? "border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] text-[var(--color-status-success-fg)]"
                    : "border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]",
                )}
              >
                <p className="m-0 flex items-start gap-2">
                  {banner.tone === "success" ? (
                    <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  ) : (
                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  )}
                  <span>{banner.messageAr}</span>
                </p>
                {banner.isVersionConflict ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => void detailQuery.refetch()}
                  >
                    تحديث البيانات
                  </Button>
                ) : null}
              </div>
            ) : null}

            {activeSettlement.notes && <p className="text-sm">{activeSettlement.notes}</p>}
            <p className="text-sm">استقطاعات الشركة {format_money(activeSettlement.partner_deductions_amount, {
              currency: activeSettlement.currency, fractionDigits: 3,
            })}</p>
            <div className="grid grid-cols-2 gap-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-3 text-xs">
              <div>
                <p className="m-0 text-[var(--color-text-muted)]">إجمالي المبيعات</p>
                <p className="m-0 font-bold tabular-nums">
                  {format_money(activeSettlement.gross_sales_amount, {
                    currency: activeSettlement.currency,
                    fractionDigits: 3,
                  })}
                </p>
              </div>
              <div>
                <p className="m-0 text-[var(--color-text-muted)]">
                  الرصيد الأولي (قبل العمولات غير المحسومة)
                </p>
                <p className="m-0 font-bold tabular-nums text-[var(--color-text-brand)]">
                  {format_money(activeSettlement.due_amount, {
                    currency: activeSettlement.currency,
                    fractionDigits: 3,
                  })}
                </p>
              </div>
              <div>
                <p className="m-0 text-[var(--color-text-muted)]">المدفوع</p>
                <p className="m-0 font-bold tabular-nums text-[var(--color-status-success-fg)]">
                  {format_money(activeSettlement.paid_amount, {
                    currency: activeSettlement.currency,
                    fractionDigits: 3,
                  })}
                </p>
              </div>
              <div>
                <p className="m-0 text-[var(--color-text-muted)]">المتبقي</p>
                <p className="m-0 font-bold tabular-nums text-[var(--color-text-accent)]">
                  {format_money(activeSettlement.remaining_amount, {
                    currency: activeSettlement.currency,
                    fractionDigits: 3,
                  })}
                </p>
              </div>
              <div className="col-span-2 border-t border-[var(--color-border-subtle)] pt-2">
                <p className="m-0 text-[var(--color-text-muted)]">
                  فارق التسويات اليدوية الموثّقة
                </p>
                <p className="ltr-isolate m-0 inline-block font-bold tabular-nums">
                  {format_money(activeSettlement.difference_amount, {
                    currency: activeSettlement.currency,
                    fractionDigits: 3,
                  })}
                </p>
              </div>
            </div>

            {/* Action Bar */}
            <div className="flex flex-wrap gap-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-3">
              {activeSettlement.status === "DRAFT" && canApprove ? (
                <Button
                  type="button"
                  variant="primary"
                  size="sm"
                  isLoading={approveMutation.isPending}
                  disabled={isBusy}
                  onClick={() => void handleApprove()}
                >
                  اعتماد التسوية
                </Button>
              ) : null}

              {(activeSettlement.status === "APPROVED" ||
                activeSettlement.status === "PARTIALLY_PAID") &&
              canPay ? (
                <>
                <span className="text-sm">{due_label(activeSettlement.period_end)}</span>
                <Button
                  type="button"
                  variant="primary"
                  size="sm"
                  disabled={isBusy}
                  onClick={() => {
                    setPayAmount("");
                    setPayRef("");
                    setPayNotes("");
                    setPayError(null);
                    setPayOpen(true);
                  }}
                >
                  <Wallet className="h-3.5 w-3.5" aria-hidden="true" />
                  تسجيل دفعة مستلمة
                </Button>
                </>
              ) : null}

              {(activeSettlement.status === "DRAFT" || activeSettlement.status === "APPROVED") &&
              (parse_decimal_micro(activeSettlement.paid_amount) ?? 0n) === 0n &&
              canCancel ? (
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  disabled={isBusy}
                  onClick={() => {
                    setCancelReason("");
                    setCancelError(null);
                    setCancelOpen(true);
                  }}
                >
                  إلغاء التسوية
                </Button>
              ) : null}

              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() =>
                  print_settlement_statement(activeSettlement, {
                    branchName: branchName(activeSettlement.branch_id),
                    partnerName: partnerName(activeSettlement.integration_id),
                  })
                }
              >
                <Printer className="h-3.5 w-3.5" aria-hidden="true" />
                طباعة / PDF
              </Button>
            </div>

            {/* Claimed Orders */}
            <div className="space-y-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-3 text-xs">
              <p className="m-0 font-bold">الطلبات الداخلة في التسوية ({activeSettlement.orders.length})</p>
              <div className="divide-y divide-[var(--color-border-subtle)]">
                {activeSettlement.orders.map((o) => (
                  <div key={o.id} className="flex items-center justify-between gap-2 py-1.5">
                    <div>
                      <span className="ltr-isolate font-mono font-semibold">{o.order_external_id}</span>
                      {!o.is_active ? (
                        <Badge variant="neutral" className="ms-1.5">
                          محرّر
                        </Badge>
                      ) : null}
                    </div>
                    <span className="tabular-nums font-medium">
                      {format_money(o.order_total_amount, {
                        currency: o.currency,
                        fractionDigits: 3,
                      })}
                    </span>
                  </div>
                ))}
              </div>
            </div>

            {/* Payments History */}
            <div className="space-y-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-3 text-xs">
              <p className="m-0 font-bold">سجل الدفعات ({activeSettlement.payments.length})</p>
              {activeSettlement.payments.length === 0 ? (
                <p className="m-0 text-[var(--color-text-muted)]">لا توجد دفعات مسجّلة بعد.</p>
              ) : (
                <div className="divide-y divide-[var(--color-border-subtle)]">
                  {activeSettlement.payments.map((p) => (
                    <div key={p.id} className="space-y-0.5 py-1.5">
                      <div className="flex justify-between font-semibold">
                        <span className="tabular-nums">
                          {format_money(p.amount, { currency: p.currency, fractionDigits: 3 })}
                        </span>
                        <span className="tabular-nums text-[var(--color-text-muted)]">
                          {format_datetime_ar(p.paid_at)}
                        </span>
                      </div>
                      {p.payment_reference ? (
                        <p className="ltr-isolate m-0 font-mono text-[11px] text-[var(--color-text-secondary)]">
                          مرجع: {p.payment_reference}
                        </p>
                      ) : null}
                      {p.notes ? <p className="m-0 text-[11px] text-[var(--color-text-muted)]">{p.notes}</p> : null}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Append-Only Financial Audit Trail */}
            <div className="space-y-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-3 text-xs">
              <p className="m-0 flex items-center gap-1.5 font-bold">
                <History className="h-3.5 w-3.5 text-[var(--color-text-brand)]" aria-hidden="true" />
                السجل المالي غير القابل للتعديل
              </p>
              <ol className="m-0 list-none space-y-2 p-0">
                {activeSettlement.audit_events.map((ev) => (
                  <li key={ev.id} className="border-s-2 border-[var(--color-border-brand)] ps-2.5">
                    <div className="flex justify-between gap-2 font-semibold">
                      <span>{SETTLEMENT_EVENT_LABELS_AR[ev.event_type]}</span>
                      <span className="ltr-isolate font-mono text-[11px] text-[var(--color-text-muted)]">
                        v{ev.version_after}
                      </span>
                    </div>
                    <p className="m-0 tabular-nums text-[11px] text-[var(--color-text-muted)]">
                      {format_datetime_ar(ev.occurred_at)}
                    </p>
                    {ev.reason ? (
                      <p className="m-0 text-[11px] text-[var(--color-text-secondary)]">{ev.reason}</p>
                    ) : null}
                  </li>
                ))}
              </ol>
            </div>
          </div>
        )}
      </aside>
      )}

      {/* CREATE SETTLEMENT MODAL */}
      <ModalDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        title="إنشاء مسودة تسوية جديدة"
        description="تجميع طلبات التسليم للمندوب غير المسوّاة ضمن فترة محددة، دون افتراض نسب عمولة تلقائية."
        preventClose={createMutation.isPending}
        maxWidthClassName="max-w-xl"
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={createMutation.isPending}
              onClick={() => setCreateOpen(false)}
            >
              إلغاء
            </Button>
            <Button
              type="button"
              variant="primary"
              size="sm"
              isLoading={createMutation.isPending}
              onClick={() => void handleCreateSubmit()}
            >
              إنشاء مسودة التسوية
            </Button>
          </>
        }
      >
        <div className="space-y-3 text-xs">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="stl-branch">الفرع</Label>
              <Select
                id="stl-branch"
                value={cBranchId}
                onChange={(e) => {
                  setCBranchId(e.target.value);
                  setPreviewEnabled(false);
                }}
              >
                <option value="">اختر الفرع</option>
                {branches.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name}
                  </option>
                ))}
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="stl-partner">شريك التوصيل</Label>
              <Select
                id="stl-partner"
                value={cIntegrationId}
                onChange={(e) => {
                  setCIntegrationId(e.target.value);
                  setPreviewEnabled(false);
                }}
              >
                <option value="">اختر الشريك</option>
                {integrations.map((i) => (
                  <option key={i.integration_id} value={i.integration_id}>
                    {i.source_name}
                  </option>
                ))}
              </Select>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="space-y-1">
              <Label htmlFor="stl-period-type">دورية التسوية</Label>
              <Select
                id="stl-period-type"
                value={cPeriodType}
                onChange={(e) => {
                  const pt = e.target.value as SettlementPeriodType;
                  setCPeriodType(pt);
                  if (pt !== "CUSTOM") {
                    const r = default_period_range(pt);
                    setCStart(r.start);
                    setCEnd(r.end);
                  }
                  setPreviewEnabled(false);
                }}
              >
                {SETTLEMENT_PERIOD_TYPES.map((pt) => (
                  <option key={pt} value={pt}>
                    {SETTLEMENT_PERIOD_LABELS_AR[pt]}
                  </option>
                ))}
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="stl-start">من تاريخ (توقيت صنعاء)</Label>
              <Input
                id="stl-start"
                type="date"
                value={cStart}
                onChange={(e) => {
                  setCStart(e.target.value);
                  setPreviewEnabled(false);
                }}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="stl-end">حتى بداية يوم (غير مشمول، توقيت صنعاء)</Label>
              <Input
                id="stl-end"
                type="date"
                value={cEnd}
                onChange={(e) => {
                  setCEnd(e.target.value);
                  setPreviewEnabled(false);
                }}
              />
            </div>
          </div>

          <Button
            type="button"
            variant="outline"
            size="sm"
            isLoading={eligibleQuery.isFetching}
            onClick={() => {
              setCError(null);
              setPreviewEnabled(true);
              if (eligibleQueryParams) void eligibleQuery.refetch();
            }}
          >
            معاينة الطلبات المؤهلة
          </Button>

          {eligibleQuery.data ? (
            <div className="space-y-1 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-brand)] bg-[var(--color-bg-brand-subtle)] p-2.5">
              <p className="m-0 font-bold tabular-nums">
                الطلبات المؤهلة: {eligibleQuery.data.orders_count} · مبيعات المطعم دون رسوم التوصيل:{" "}
                {eligibleQuery.data.currency
                  ? format_money(eligibleQuery.data.gross_sales_amount, {
                      currency: eligibleQuery.data.currency,
                      fractionDigits: 3,
                    })
                  : "0.000"}
              </p>
              {(eligibleQuery.data.excluded_cancelled_count ?? 0) > 0 ? (
                <p className="m-0 text-[var(--color-status-danger-fg)]">
                  تم استبعاد {eligibleQuery.data.excluded_cancelled_count} طلب بسبب إلغاء وارد من
                  شريك التوصيل.
                </p>
              ) : null}
            </div>
          ) : null}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="stl-ded">تسوية/استقطاع يدوي موثّق (اختياري، 0.000 افتراضياً)</Label>
              <Input
                id="stl-ded"
                dir="ltr"
                value={cDeductions}
                onChange={(e) => setCDeductions(e.target.value)}
                className="font-mono text-left"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="stl-adj">تعديل يدوي (±)</Label>
              <Input
                id="stl-adj"
                dir="ltr"
                value={cAdjustment}
                onChange={(e) => setCAdjustment(e.target.value)}
                className="font-mono text-left"
              />
            </div>
          </div>

          {eligibleQuery.data && previewCalc.valid ? (
            <p className="m-0 tabular-nums text-[var(--color-text-secondary)]">
              المستحق المحسوب:{" "}
              <strong className="ltr-isolate font-mono">{previewCalc.dueStr}</strong> · الفروقات:{" "}
              <strong className="ltr-isolate font-mono">{previewCalc.diffStr}</strong>
            </p>
          ) : null}

          <div className="space-y-1">
            <Label htmlFor="stl-notes">ملاحظات (إلزامية عند وجود تعديل يدوي)</Label>
            <Textarea
              id="stl-notes"
              rows={2}
              value={cNotes}
              onChange={(e) => setCNotes(e.target.value)}
              placeholder="مثال: تسوية كشف الشريك للنصف الأول من الشهر..."
            />
          </div>

          {cError ? (
            <div
              role="alert"
              className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] px-3 py-2 text-[var(--color-status-danger-fg)]"
            >
              {cError}
            </div>
          ) : null}
        </div>
      </ModalDialog>

      {/* RECORD PAYMENT MODAL */}
      <ModalDialog
        open={payOpen}
        onOpenChange={setPayOpen}
        title="تسجيل دفعة تسوية"
        description="سجّل المبلغ الذي وصل إلى المطعم فعليًا. هذا الإجراء لا ينفّذ تحويلًا ماليًا."
        preventClose={paymentMutation.isPending}
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={paymentMutation.isPending}
              onClick={() => setPayOpen(false)}
            >
              إلغاء
            </Button>
            <Button
              type="button"
              variant="primary"
              size="sm"
              isLoading={paymentMutation.isPending}
              onClick={() => void handleRecordPayment()}
            >
              تأكيد تسجيل الدفعة
            </Button>
          </>
        }
      >
        <div className="space-y-3 text-xs">
          <div className="space-y-1">
            <Label htmlFor="stl-pay-amt">
              مبلغ الدفعة (المتبقي:{" "}
              {activeSettlement
                ? format_money(activeSettlement.remaining_amount, {
                    currency: activeSettlement.currency,
                    fractionDigits: 3,
                  })
                : "—"}
              )
            </Label>
            <Input
              id="stl-pay-amt"
              dir="ltr"
              value={payAmount}
              onChange={(e) => setPayAmount(e.target.value)}
              className="font-mono text-left"
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="stl-pay-ref">مرجع الإيصال (اختياري، دون أرقام حسابات سرية)</Label>
            <Input id="stl-pay-ref" value={payRef} onChange={(e) => setPayRef(e.target.value)} />
          </div>
          <div className="space-y-1">
            <Label htmlFor="stl-pay-notes">ملاحظات</Label>
            <Textarea id="stl-pay-notes" rows={2} value={payNotes} onChange={(e) => setPayNotes(e.target.value)} />
          </div>
          {payError ? (
            <div
              role="alert"
              className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] px-3 py-2 text-[var(--color-status-danger-fg)]"
            >
              {payError}
            </div>
          ) : null}
        </div>
      </ModalDialog>

      {/* CANCEL SETTLEMENT MODAL */}
      <ModalDialog
        open={cancelOpen}
        onOpenChange={setCancelOpen}
        title="إلغاء التسوية"
        description="يتاح الإلغاء فقط قبل تسجيل أي دفعة، وسيُحرّر الطلبات لإدراجها في تسوية بديلة."
        preventClose={cancelMutation.isPending}
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={cancelMutation.isPending}
              onClick={() => setCancelOpen(false)}
            >
              تراجع
            </Button>
            <Button
              type="button"
              variant="destructive"
              size="sm"
              isLoading={cancelMutation.isPending}
              onClick={() => void handleCancelSettlement()}
            >
              تأكيد الإلغاء
            </Button>
          </>
        }
      >
        <div className="space-y-3 text-xs">
          <div className="space-y-1">
            <Label htmlFor="stl-cancel-reason">سبب الإلغاء (إلزامي)</Label>
            <Textarea
              id="stl-cancel-reason"
              rows={3}
              value={cancelReason}
              onChange={(e) => setCancelReason(e.target.value)}
            />
          </div>
          {cancelError ? (
            <div
              role="alert"
              className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] px-3 py-2 text-[var(--color-status-danger-fg)]"
            >
              {cancelError}
            </div>
          ) : null}
        </div>
      </ModalDialog>
    </div>
  );
}
