import { PageHeader } from "@/components/layout/page_header";
import { SectionTabs } from "@/components/layout/section_tabs";
import { BRANCH_SECTION_TABS } from "@/features/restaurant/branch_section_tabs";
import { Building2 } from "lucide-react";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import type { BranchSummaryDTO } from "@/api/api_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { use_branches_query } from "@/features/orders/use_orders_queries";
import { use_performance_summary } from "@/features/restaurant/use_performance_summary";
import { format_money } from "@/lib/format_money";
import { count_ar, ORDER_FORMS } from "@/lib/plural_ar";

function BranchCard({ branch }: { readonly branch: BranchSummaryDTO }) {
  const { data, isPending, isError } = use_performance_summary(branch.id);
  return (
    <li className="min-w-0 rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)]">
      <div className="flex items-start justify-between gap-3 p-4 sm:p-5">
        <div className="min-w-0">
          <h2 className="m-0 text-base font-bold text-[var(--color-text-primary)]">{branch.name}</h2>
          <p className="m-0 mt-0.5 text-sm text-[var(--color-text-secondary)]">
            {[branch.district, branch.city].filter(Boolean).join("، ")}
          </p>
          <p className="m-0 mt-0.5 text-xs text-[var(--color-text-muted)]">
            رمز الفرع <span className="ltr-isolate font-mono">{branch.code}</span>
          </p>
        </div>
        <Badge variant={branch.is_active ? "success" : "warning"} dot>
          {branch.is_active ? "نشط" : "غير نشط"}
        </Badge>
      </div>
      <div className="border-t border-[var(--color-border-subtle)] p-4 sm:p-5">
        {isError ? (
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">تعذّر تحميل أداء هذا الفرع.</p>
        ) : isPending || !data ? (
          <Skeleton className="h-24 w-full" />
        ) : (
          <>
            <dl className="m-0 grid grid-cols-2 gap-3 sm:grid-cols-3">
              {[
                ["طلبات اليوم", data.today_orders_count.toLocaleString("en-US")],
                ["طلبات 30 يوماً", data.period_orders_count.toLocaleString("en-US")],
                ["مبيعات 30 يوماً", format_money(data.period_revenue_yer, { currency: "YER" })],
              ].map(([label, value]) => (
                <div key={label}>
                  <dt className="text-xs text-[var(--color-text-secondary)]">{label}</dt>
                  <dd className="m-0 mt-0.5 font-bold tabular-nums text-[var(--color-text-primary)]">{value}</dd>
                </div>
              ))}
            </dl>
            <ul className="m-0 mt-4 list-none space-y-3 p-0">
              {(data.partner_counts ?? []).map((partner) => (
                <li key={partner.source_code} className="flex items-center gap-3">
                  <PartnerMonogram code={partner.source_code} name={partner.source_name} size="sm" />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap justify-between gap-x-3 text-xs">
                      <span className="font-semibold text-[var(--color-text-primary)]">{partner.source_name}</span>
                      <span className="tabular-nums text-[var(--color-text-secondary)]">
                        {`${count_ar(partner.order_count, ORDER_FORMS)} (${Math.round(partner.share_pct)}%)`}
                      </span>
                    </div>
                    <div className="mt-1.5 h-1.5 rounded-full bg-[var(--color-bg-subtle)]">
                      <div
                        className="animate-ordura-grow h-full rounded-full bg-[var(--color-action-primary)]"
                        style={{ width: `${Math.min(100, Math.max(0, partner.share_pct))}%` }}
                      />
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </li>
  );
}

/**
 * Read-only Restaurant Branches directory (`GET /api/v1/branches` — API Contract v2.3.0).
 */
export function BranchesPage() {
  const { user } = use_auth();
  const branchesQuery = use_branches_query();
  const branches = branchesQuery.data ?? [];
  const isZeroBranchSupervisor =
    user?.role === "BRANCH_SUPERVISOR" && (user.assigned_branch_ids?.length ?? 0) === 0;

  return (
    <div className="space-y-5">
      <SectionTabs label="أقسام الفروع والتطبيقات" tabs={BRANCH_SECTION_TABS} />

      <PageHeader
        title="الفروع"
        description="أداء كل فرع في تطبيقات التوصيل خلال آخر 30 يوماً."
        isRefreshing={branchesQuery.isFetching}
        onRefresh={() => void branchesQuery.refetch()}
      />

      <section aria-label="قائمة الفروع">
        {branchesQuery.isPending ? (
          <div className="space-y-3 p-5" role="status" aria-label="جارٍ تحميل الفروع">
            {Array.from({ length: 3 }).map((_, index) => (
              <Skeleton key={index} className="h-10 w-full" />
            ))}
          </div>
        ) : branchesQuery.isError ? (
          <div className="p-6">
            <ErrorState
              title="تعذّر تحميل قائمة الفروع"
              description="يرجى التحقق من الاتصال ثم إعادة المحاولة."
              onRetry={() => void branchesQuery.refetch()}
              isRetrying={branchesQuery.isFetching}
            />
          </div>
        ) : branches.length === 0 ? (
          <div className="p-6">
            <EmptyState
              icon={<Building2 className="h-6 w-6" aria-hidden="true" />}
              title={
                isZeroBranchSupervisor
                  ? "لا توجد فروع مسندة لحسابك"
                  : "لا توجد فروع مسجّلة حالياً"
              }
              description={
                isZeroBranchSupervisor
                  ? "تواصل مع مدير المطعم لإسناد فرع واحد على الأقل."
                  : "لم تُسجّل أي فروع لهذا المطعم بعد."
              }
            />
          </div>
        ) : (
          <ul className="m-0 grid list-none gap-4 p-0 lg:grid-cols-2">
            {branches.map((branch) => (
              <BranchCard key={branch.id} branch={branch} />
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
