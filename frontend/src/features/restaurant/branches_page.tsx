import { Building2, RefreshCw } from "lucide-react";
import { Link } from "react-router-dom";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { use_branches_query } from "@/features/orders/use_orders_queries";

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
      <nav aria-label="أقسام الفروع والقنوات" className="flex items-center gap-1 border-b border-[var(--color-border-default)]">
        <span aria-current="page" className="border-b-2 border-[var(--color-action-primary)] px-3.5 py-2 text-sm font-semibold text-[var(--color-text-brand)]">
          الفروع
        </span>
        <Link to="/integrations" className="border-b-2 border-transparent px-3.5 py-2 text-sm font-medium text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]">
          تطبيقات التوصيل
        </Link>
      </nav>

      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div className="space-y-1">
          <h1 className="m-0 text-2xl font-bold leading-tight text-[var(--color-text-primary)]">
            الفروع
          </h1>
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">
            قائمة الفروع المصرّح بالوصول إليها وحالتها التشغيلية. للقراءة فقط.
          </p>
        </div>

        <Button
          variant="outline"
          size="sm"
          isLoading={branchesQuery.isFetching}
          onClick={() => void branchesQuery.refetch()}
        >
          {!branchesQuery.isFetching ? <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> : null}
          تحديث
        </Button>
      </header>

      <section className="overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)]">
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
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-start text-sm">
              <thead>
                <tr className="border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] text-xs font-semibold text-[var(--color-text-secondary)]">
                  <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                    رمز الفرع
                  </th>
                  <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                    اسم الفرع
                  </th>
                  <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                    المدينة
                  </th>
                  <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                    الحي
                  </th>
                  <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                    الحالة
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-border-subtle)]">
                {branches.map((branch) => (
                  <tr
                    key={branch.id}
                    className="transition-colors hover:bg-[var(--color-bg-canvas)]"
                  >
                    <td className="px-4 py-3.5 whitespace-nowrap">
                      <span className="ltr-isolate font-mono text-xs font-semibold text-[var(--color-text-brand)]">
                        {branch.code}
                      </span>
                    </td>
                    <td className="px-4 py-3.5 font-medium text-[var(--color-text-primary)]">
                      {branch.name}
                    </td>
                    <td className="px-4 py-3.5 text-[var(--color-text-secondary)]">
                      {branch.city}
                    </td>
                    <td className="px-4 py-3.5 text-[var(--color-text-secondary)]">
                      {branch.district ?? "—"}
                    </td>
                    <td className="px-4 py-3.5 whitespace-nowrap">
                      <Badge variant={branch.is_active ? "success" : "warning"} dot>
                        {branch.is_active ? "نشط" : "غير نشط"}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
