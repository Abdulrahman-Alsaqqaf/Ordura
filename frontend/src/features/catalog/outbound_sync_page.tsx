import {
  Activity,
  AlertCircle,
  CheckCircle2,
  GitCompare,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
} from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { OutboundSyncStatus, PartnerSyncStateDTO } from "@/api/outbound_sync_types";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { use_my_permissions_query } from "@/features/cashier/use_order_ops_queries";
import {
  CIRCUIT_STATE_META,
  SYNC_STATUS_META,
  use_circuit_breakers_query,
  use_reconciliation_runs_query,
  use_sync_events_query,
  use_sync_mutations,
  use_sync_states_query,
} from "@/features/catalog/use_outbound_sync_queries";
import { use_items_pricing_query } from "@/features/catalog/use_catalog_s5_queries";
import { cn } from "@/lib/cn";
import { format_datetime_ar } from "@/lib/format_datetime";
import { count_ar, ITEM_FORMS } from "@/lib/plural_ar";

/** Counts what the app confirmed, so one line replaces a list of internal versions. */
function confirmed_label(states: readonly PartnerSyncStateDTO[]): string {
  if (states.length === 0) return "لم تُرسل إليه أي تعديلات بعد";
  const waiting = states.filter((state) => state.sync_status !== "SYNCED").length;
  return waiting === 0
    ? "وصلته كل التعديلات وأكّد استلامها"
    : `${waiting} من ${states.length} تعديلات لم يؤكدها بعد`;
}

/**
 * **ORDURA S6 — Outbound Catalog Synchronization Monitor (`/catalog/sync`)**
 *
 * Guarantees:
 * - Shows `SYNCED` strictly after real Partner HTTP acknowledgement (`partner_confirmed_version`).
 * - Shows `UNMAPPED` separately for items without an active `Catalog Mapping`.
 * - Surfaces Circuit Breaker state (`CLOSED` | `OPEN` | `HALF_OPEN`), retry/error details,
 *   manual retry (permission-gated), and live Reconciliation runs.
 */
export function OutboundSyncPage() {
  const { user } = use_auth();
  const canSeeMappings = user?.role === "RESTAURANT_ADMIN" || user?.role === "BRANCH_SUPERVISOR";
  const [statusFilter, setStatusFilter] = useState<OutboundSyncStatus | "">("");
  const [banner, setBanner] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  const permsQuery = use_my_permissions_query(undefined);
  const eventsQuery = use_sync_events_query({ sync_status: statusFilter });
  const statesQuery = use_sync_states_query();
  const breakersQuery = use_circuit_breakers_query();
  const runsQuery = use_reconciliation_runs_query();
  const itemsQuery = use_items_pricing_query(canSeeMappings);
  const itemNames = useMemo(
    () => new Map((itemsQuery.data ?? []).map((item) => [item.id, item.canonical_name_ar])),
    [itemsQuery.data],
  );
  const mutations = use_sync_mutations();

  const perms = useMemo(
    () =>
      permsQuery.data && !permsQuery.isError
        ? new Set(permsQuery.data.effective_permissions)
        : null,
    [permsQuery.data, permsQuery.isError],
  );
  const canManagePrices = perms?.has("catalog.manage_prices") ?? false;
  const canManageInventory = perms?.has("catalog.manage_inventory") ?? false;
  const canManagePromotions = perms?.has("catalog.manage_promotions") ?? false;
  const canUpdateOrders = perms?.has("orders.update_status") ?? false;

  const events = eventsQuery.data ?? [];
  const states = statesQuery.data ?? [];
  const breakers = breakersQuery.data ?? [];
  const runs = runsQuery.data ?? [];

  const handleRetry = async (eventId: string) => {
    setBanner(null);
    try {
      await mutations.retryEvent.mutateAsync(eventId);
      setBanner({ tone: "success", text: "سيُرسل التحديث إلى التطبيق من جديد خلال لحظات." });
    } catch {
      setBanner({ tone: "error", text: "تعذّرت إعادة الإرسال. حدّث الصفحة ثم حاول مرة أخرى." });
    }
  };

  const handleReconcile = async () => {
    setBanner(null);
    try {
      const result = await mutations.runReconcile.mutateAsync(undefined);
      const drifted = result.reduce(
        (acc, r) => acc + r.drifted_items_count + r.drifted_promotions_count,
        0,
      );
      setBanner({
        tone: "success",
        text: drifted > 0
          ? `اكتملت المقارنة. وجدنا ${drifted} من الاختلافات، وتفاصيلها في سجل المقارنات أسفل الصفحة.`
          : "اكتملت المقارنة. القائمة والأسعار في التطبيقات مطابقة لما هنا.",
      });
    } catch {
      setBanner({ tone: "error", text: "تعذّرت المقارنة مع التطبيقات الآن. حاول بعد دقائق." });
    }
  };

  const canRetryEvent = (op: string, entityType: string) => {
    if (entityType === "ORDER_STATUS") return canUpdateOrders;
    if (op === "AVAILABILITY_UPDATE") return canManageInventory;
    if (entityType === "PROMOTION") return canManagePromotions;
    return canManagePrices;
  };

  return (
    <div className="mx-auto w-full max-w-[var(--comp-layout-max-width)] space-y-4 p-4 sm:p-5">
      {canSeeMappings ? (
        <nav aria-label="أقسام المزامنة وربط الأصناف" className="flex items-center gap-1 border-b border-[var(--color-border-default)]">
          <span aria-current="page" className="border-b-2 border-[var(--color-action-primary)] px-3.5 py-2 text-sm font-semibold text-[var(--color-text-brand)]">
            حالة المزامنة
          </span>
          <Link to="/catalog/mappings" className="border-b-2 border-transparent px-3.5 py-2 text-sm font-medium text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]">
            ربط الأصناف
          </Link>
        </nav>
      ) : null}

      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="m-0 flex items-center gap-2 text-xl font-bold text-[var(--color-text-primary)]">
            <Activity className="h-5 w-5 text-[var(--color-text-brand)]" aria-hidden="true" />
            المزامنة مع تطبيقات التوصيل
          </h1>
          <p className="m-0 text-xs text-[var(--color-text-secondary)]">
            كل تعديل على الأصناف والأسعار والعروض وحالات الطلبات يصل إلى التطبيقات تلقائياً، ويظهر هنا
            إن أكّد التطبيق استلامه.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canManagePrices ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              isLoading={mutations.runReconcile.isPending}
              onClick={() => void handleReconcile()}
            >
              <GitCompare className="h-4 w-4" aria-hidden="true" />
              قارن مع التطبيقات الآن
            </Button>
          ) : null}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            isLoading={eventsQuery.isFetching}
            onClick={() => {
              void eventsQuery.refetch();
              void statesQuery.refetch();
              void breakersQuery.refetch();
              void runsQuery.refetch();
            }}
          >
            {!eventsQuery.isFetching ? <RefreshCw className="h-4 w-4" aria-hidden="true" /> : null}
            تحديث
          </Button>
        </div>
      </header>

      {banner ? (
        <div
          role={banner.tone === "error" ? "alert" : "status"}
          className={cn(
            "flex items-center gap-2 rounded-[var(--primitive-radius-sm)] border px-3 py-2 text-xs font-medium",
            banner.tone === "success"
              ? "border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] text-[var(--color-status-success-fg)]"
              : "border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]",
          )}
        >
          {banner.tone === "success" ? (
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          ) : (
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          )}
          <span>{banner.text}</span>
        </div>
      ) : null}

      {/* Circuit Breakers Strip */}
      {breakers.length > 0 ? (
        <section aria-label="حالات الإيقاف المؤقت للمزامنة" className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {breakers.map((cb) => {
            const meta = CIRCUIT_STATE_META[cb.state] ?? { labelAr: cb.state, variant: "warning" as const };
            return (
              <div
                key={cb.id}
                className="rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-3.5 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-bold text-[var(--color-text-primary)]">{cb.source_name}</span>
                  <Badge variant={meta.variant} dot>
                    {meta.labelAr}
                  </Badge>
                </div>
                <p className="m-0 mt-1.5 text-[var(--color-text-secondary)]">
                  {confirmed_label(states.filter((s) => s.integration_id === cb.integration_id))}
                </p>
                {cb.consecutive_failures > 0 ? (
                  <p className="m-0 mt-0.5 text-[var(--color-status-danger-fg)]">
                    فشلت آخر {cb.consecutive_failures} من محاولات الإرسال
                  </p>
                ) : null}
                {cb.last_success_at ? (
                  <p className="m-0 mt-0.5 tabular-nums text-[var(--color-text-muted)]">
                    آخر إرسال ناجح: {format_datetime_ar(cb.last_success_at)}
                  </p>
                ) : null}
              </div>
            );
          })}
        </section>
      ) : null}

      {/* Outbox Events Table */}
      <section className="overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)]">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--color-border-default)] bg-[var(--color-bg-subtle)] px-4 py-2.5">
          <h2 className="m-0 text-sm font-bold">آخر التحديثات المرسلة</h2>
          <Select
            aria-label="تصفية حسب حالة المزامنة"
            wrapperClassName="w-auto min-w-[11rem]"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as OutboundSyncStatus | "")}
            className="h-8 text-xs"
          >
            <option value="">كل الحالات</option>
            {(["PENDING", "PROCESSING", "SYNCED", "RETRYING", "FAILED", "UNMAPPED", "SUPERSEDED"] as const).map(
              (st) => (
                <option key={st} value={st}>
                  {SYNC_STATUS_META[st]?.labelAr ?? st}
                </option>
              ),
            )}
          </Select>
        </div>

        {eventsQuery.isPending ? (
          <div className="space-y-2 p-4">
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
          </div>
        ) : eventsQuery.isError ? (
          <div className="p-6">
            <ErrorState
              title="تعذّر تحميل التحديثات"
              description="أعد المحاولة لجلب البيانات."
              onRetry={() => void eventsQuery.refetch()}
            />
          </div>
        ) : events.length === 0 ? (
          <div className="p-6">
            <EmptyState
              icon={<Activity className="h-6 w-6" aria-hidden="true" />}
              title="لم يُرسل أي تحديث بعد"
              description="عدّل سعر صنف أو توفره وسيظهر إرساله إلى التطبيقات هنا."
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-start text-xs">
              <thead>
                <tr className="border-b border-[var(--color-border-default)] text-[var(--color-text-secondary)]">
                  <th className="px-3 py-2 text-start">التحديث</th>
                  <th className="px-3 py-2 text-start">الحالة</th>
                  <th className="px-3 py-2 text-start">النتيجة</th>
                  <th className="px-3 py-2 text-start">إجراء</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-border-subtle)]">
                {events.map((ev) => {
                  const meta = SYNC_STATUS_META[ev.sync_status] ?? {
                    labelAr: ev.sync_status,
                    variant: "neutral" as const,
                  };
                  const opLabel =
                    ev.operation === "ORDER_STATUS_UPDATE"
                      ? "تحديث حالة الطلب"
                      : ev.operation === "PRICE_UPDATE"
                        ? "تحديث السعر"
                        : ev.operation === "AVAILABILITY_UPDATE"
                          ? "تحديث التوفر"
                          : ev.operation === "PROMOTION_UPSERT"
                            ? "نشر/تعديل عرض"
                            : ev.operation === "PROMOTION_EXPIRE"
                              ? "إيقاف عرض"
                              : "مزامنة صنف";
                  const allowRetry =
                    (ev.sync_status === "FAILED" || ev.sync_status === "RETRYING") &&
                    canRetryEvent(ev.operation, ev.entity_type);
                  return (
                    <tr key={ev.id}>
                      <td className="px-3 py-2.5">
                        <p className="m-0 font-semibold text-[var(--color-text-primary)]">
                          {itemNames.has(ev.entity_id)
                            ? `${opLabel}: ${itemNames.get(ev.entity_id)}`
                            : opLabel}
                        </p>
                        <p className="m-0 text-[var(--color-text-secondary)]">
                          {(breakersQuery.data ?? []).find((cb) => cb.integration_id === ev.integration_id)?.source_name ?? ev.source_code}
                        </p>
                      </td>
                      <td className="px-3 py-2.5">
                        <Badge variant={meta.variant} dot>
                          {meta.labelAr}
                        </Badge>
                      </td>
                      <td className="px-3 py-2.5">
                        {ev.synced_at ? (
                          <span className="tabular-nums text-[var(--color-status-success-fg)]">
                            {format_datetime_ar(ev.synced_at)}
                          </span>
                        ) : ev.last_error_message ? (
                          <span className="text-[var(--color-status-danger-fg)]">
                            {ev.last_error_message}
                            {` (المحاولة ${ev.attempt_count} من ${ev.max_attempts})`}
                          </span>
                        ) : (
                          <span className="text-[var(--color-text-muted)]">—</span>
                        )}
                      </td>
                      <td className="px-3 py-2.5">
                        {allowRetry ? (
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            isLoading={mutations.retryEvent.isPending}
                            onClick={() => void handleRetry(ev.id)}
                          >
                            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                            إعادة المحاولة
                          </Button>
                        ) : ev.sync_status === "UNMAPPED" ? (
                          <span className="text-[11px] text-[var(--color-status-warning-fg)]">
                            اربط الصنف أولاً
                          </span>
                        ) : (
                          <span className="text-[var(--color-text-muted)]">—</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Reconciliation runs */}
      <div>
        <section className="overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)]">
          <div className="border-b border-[var(--color-border-default)] bg-[var(--color-bg-subtle)] px-4 py-2.5">
            <h2 className="m-0 text-sm font-bold">سجل المقارنات مع التطبيقات</h2>
          </div>
          {runs.length === 0 ? (
            <p className="m-0 p-4 text-xs text-[var(--color-text-muted)]">
              لم تُجرَ أي مقارنة بعد. اضغط «قارن مع التطبيقات الآن» للتأكد من تطابق القائمة والأسعار.
            </p>
          ) : (
            <div className="divide-y divide-[var(--color-border-subtle)] text-xs">
              {runs.slice(0, 10).map((r) => (
                <div key={r.id} className="space-y-1 px-4 py-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold">{r.source_name}</span>
                    <Badge
                      variant={
                        r.status === "COMPLETED"
                          ? "success"
                          : r.status === "PARTIAL"
                            ? "warning"
                            : "danger"
                      }
                    >
                      {r.status === "COMPLETED"
                        ? "متطابق"
                        : r.status === "PARTIAL"
                          ? "اختلافات مكتشفة"
                          : "لم تكتمل"}
                    </Badge>
                  </div>
                  <p className="m-0 text-[11px] text-[var(--color-text-muted)]">
                    {`${count_ar(r.checked_items_count, ITEM_FORMS)}، منها ${r.drifted_items_count} مختلف. العروض ${r.checked_promotions_count}، منها ${r.drifted_promotions_count} مختلف. `}
                    {format_datetime_ar(r.created_at)}
                  </p>
                  {r.error_message ? (
                    <p className="m-0 flex items-center gap-1 text-[11px] text-[var(--color-status-danger-fg)]">
                      <ShieldAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      {r.error_message}
                    </p>
                  ) : null}
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
