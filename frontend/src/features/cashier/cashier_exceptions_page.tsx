import { PageHeader } from "@/components/layout/page_header";
import { restaurant_amount } from "@/lib/format_money";
import { AlertTriangle, Eye } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { OrderFlagsBadges, OrderStatusBadge } from "@/features/orders/order_status_badge";
import { OrdersPagination } from "@/features/orders/orders_table";
import { use_orders_list_query } from "@/features/orders/use_orders_queries";
import { cn } from "@/lib/cn";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money } from "@/lib/format_money";

type ExceptionMode = "cancelled" | "quality" | "conflict";
const EXCEPTIONS_PAGE_SIZE = 20;

/**
 * **ORDURA Cashier** — Cancelled Orders & Data Flags Watch (`/cashier/exceptions`).
 * Strictly backed by existing `v2.3.0` query params (`status=CANCELLED`, `has_quality_warning`, `status_conflict`)
 * with real server pagination and direct read-only drill-down to `/orders/:id`.
 */
export function CashierExceptionsPage() {
  const [mode, setMode] = useState<ExceptionMode>("cancelled");
  const [page, setPage] = useState(1);
  // The full order page belongs to the managers' side.
  const canOpenOrders = use_auth().user?.role !== "CASHIER";

  const query = use_orders_list_query(
    {
      page,
      page_size: EXCEPTIONS_PAGE_SIZE,
      sort_by: "placed_at",
      sort_order: "desc",
      ...(mode === "cancelled"
        ? { status: ["CANCELLED"] }
        : mode === "quality"
          ? { has_quality_warning: true }
          : { status_conflict: true }),
    },
    true,
  );

  const orders = query.data?.items ?? [];
  const totalOrders = query.data?.total ?? 0;
  const totalPages = query.data?.total_pages ?? 1;

  const handleModeChange = (nextMode: ExceptionMode) => {
    setMode(nextMode);
    setPage(1);
  };

  return (
    <div className="mx-auto w-full max-w-[var(--comp-layout-max-width)] space-y-4 p-4 sm:p-5">
      <PageHeader
        title="الملغاة والتنبيهات"
        description="الطلبات الملغاة، والطلبات التي وصلت ببيانات ناقصة أو بحالة تختلف بين المطعم والتطبيق."
        isRefreshing={query.isFetching}
        onRefresh={() => void query.refetch()}
        actions={
          <div
            role="group"
            aria-label="نوع التنبيه"
            className="inline-flex rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-subtle)] p-0.5"
          >
            {(
              [
                { id: "cancelled", label: "ملغاة" },
                { id: "quality", label: "بيانات ناقصة" },
                { id: "conflict", label: "حالة مختلفة" },
              ] as const
            ).map((tab) => (
              <button
                key={tab.id}
                type="button"
                aria-pressed={mode === tab.id}
                onClick={() => handleModeChange(tab.id)}
                className={cn(
                  "rounded-[var(--primitive-radius-sm)] px-3 py-1.5 text-xs font-semibold transition-colors cursor-pointer",
                  mode === tab.id
                    ? "bg-[var(--color-bg-surface)] text-[var(--color-text-primary)]"
                    : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]",
                )}
              >
                {tab.label}
              </button>
            ))}
          </div>
        }
      />

      <section className="overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)]">
        {query.isPending ? (
          <div className="space-y-2 p-4" role="status" aria-label="جارٍ تحميل التنبيهات">
            {Array.from({ length: 4 }).map((_, index) => (
              <Skeleton key={index} className="h-9 w-full" />
            ))}
          </div>
        ) : query.isError ? (
          <div className="p-6">
            <ErrorState
              title="تعذّر تحميل قائمة التنبيهات"
              description="أعد المحاولة لجلب البيانات."
              onRetry={() => void query.refetch()}
            />
          </div>
        ) : orders.length === 0 ? (
          <div className="p-6">
            <EmptyState
              icon={<AlertTriangle className="h-6 w-6" aria-hidden="true" />}
              title="لا توجد حالات في هذا التصنيف"
              description="كل الطلبات سليمة هنا، ولا يلزمك أي إجراء."
            />
          </div>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-start text-xs">
                <thead>
                  <tr className="border-b border-[var(--color-border-default)] bg-[var(--color-bg-subtle)] font-semibold text-[var(--color-text-secondary)]">
                    <th scope="col" className="px-3.5 py-2.5 text-start whitespace-nowrap">
                      رقم الطلب
                    </th>
                    <th scope="col" className="px-3.5 py-2.5 text-start whitespace-nowrap">
                      الشريك
                    </th>
                    <th scope="col" className="px-3.5 py-2.5 text-start whitespace-nowrap">
                      الفرع
                    </th>
                    <th scope="col" className="px-3.5 py-2.5 text-start whitespace-nowrap">
                      الحالة والتنبيهات
                    </th>
                    <th scope="col" className="px-3.5 py-2.5 text-end whitespace-nowrap">
                      الإجمالي
                    </th>
                    <th scope="col" className="px-3.5 py-2.5 text-end whitespace-nowrap">
                      الوقت
                    </th>
                    {canOpenOrders ? (
                      <th scope="col" className="px-3.5 py-2.5 text-end whitespace-nowrap">
                        التفاصيل
                      </th>
                    ) : null}
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--color-border-subtle)]">
                  {orders.map((order) => (
                    <tr key={order.id} className="hover:bg-[var(--color-bg-canvas)]">
                      <td className="px-3.5 py-2.5 whitespace-nowrap">
                        {canOpenOrders ? (
                          <Link
                            to={`/orders/${encodeURIComponent(order.id)}`}
                            className="ltr-isolate font-bold text-[var(--color-text-brand)] hover:underline"
                          >
                            {order.external_order_id}
                          </Link>
                        ) : (
                          <span className="ltr-isolate font-bold">{order.external_order_id}</span>
                        )}
                      </td>
                      <td className="px-3.5 py-2.5 whitespace-nowrap">
                        <span className="inline-flex items-center gap-1.5">
                          <PartnerMonogram code={order.source_code} name={order.source_name} size="sm" />
                          {order.source_name}
                        </span>
                      </td>
                      <td className="px-3.5 py-2.5 whitespace-nowrap">{order.branch_name}</td>
                      <td className="px-3.5 py-2.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <OrderStatusBadge status={order.status} />
                          <OrderFlagsBadges
                            hasQualityWarning={order.has_quality_warning}
                            statusConflict={order.status_conflict}
                          />
                        </div>
                      </td>
                      <td className="px-3.5 py-2.5 text-end font-bold tabular-nums whitespace-nowrap">
                        {format_money(restaurant_amount(order), { currency: order.currency })}
                      </td>
                      <td className="px-3.5 py-2.5 text-end tabular-nums whitespace-nowrap text-[var(--color-text-muted)]">
                        {format_datetime_ar(order.placed_at)}
                      </td>
                      {canOpenOrders ? (
                        <td className="px-3.5 py-2.5 text-end whitespace-nowrap">
                          <Button asChild variant="outline" size="sm">
                            <Link
                              to={`/orders/${encodeURIComponent(order.id)}`}
                              aria-label={`عرض تفاصيل الطلب ${order.external_order_id}`}
                            >
                              <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                              عرض
                            </Link>
                          </Button>
                        </td>
                      ) : null}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {totalOrders > 0 ? (
              <div className="border-t border-[var(--color-border-default)] bg-[var(--color-bg-canvas)]/70 px-3.5 py-2.5">
                <OrdersPagination
                  page={query.data?.page ?? page}
                  pageSize={query.data?.page_size ?? EXCEPTIONS_PAGE_SIZE}
                  total={totalOrders}
                  totalPages={totalPages}
                  isFetching={query.isFetching}
                  onPageChange={(nextPage) => setPage(nextPage)}
                />
              </div>
            ) : null}
          </>
        )}
      </section>
    </div>
  );
}
