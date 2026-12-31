import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useLocation } from "react-router-dom";
import { use_api_client } from "@/app/api_client_context";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { PageHeader } from "@/components/layout/page_header";
import { SectionTabs } from "@/components/layout/section_tabs";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { AccuracyView } from "./accuracy_view";
import { trainingBranchId } from "./connected_history";
import { GoalView } from "./goal_view";
import { PerformanceView } from "./performance_view";
import { rials_per_order } from "./sales_goal";
import { WeekView } from "./week_view";

const TABS = [
  { to: "/forecasting", labelAr: "الأيام القادمة" },
  { to: "/forecasting/goal", labelAr: "هدف المبيعات" },
  { to: "/forecasting/performance", labelAr: "الأداء" },
  { to: "/forecasting/accuracy", labelAr: "دقة التوقع" },
] as const;

const REFRESH_MS = 120_000;
/** This month and the whole of the one before, whatever their lengths. */
const SALES_DAYS = 62;

/** Four questions, one page each: what is coming, will we reach the goal, how did we do, and can the forecast be trusted. */
export function ForecastPage() {
  const { user } = use_auth();
  const client = use_api_client();
  const { pathname } = useLocation();
  const [selected, setSelected] = useState("");
  const scope = [user?.tenant_id, user?.id, user?.role, user?.assigned_branch_ids];
  const enabled = Boolean(user?.tenant_id) && ["RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"].includes(user!.role);

  const branches = useQuery({
    queryKey: ["insight-branches", ...scope],
    queryFn: ({ signal }) => client.list_branches({ signal }),
    enabled,
  });
  const active = branches.data?.filter(
    (b) => b.is_active && (user?.role === "RESTAURANT_ADMIN" || user?.assigned_branch_ids?.includes(b.id)),
  ) ?? [];
  const branch = active.find((b) => b.id === selected) ?? active[0];
  const includeHistory = Boolean(branch) && branch!.id === trainingBranchId(user);
  const report = useQuery({
    queryKey: ["item-insights", ...scope, branch?.id, includeHistory],
    queryFn: ({ signal }) => client.get_item_insights!(branch!.id, { signal }, includeHistory),
    enabled: enabled && !!branch && !!client.get_item_insights,
    retry: 1,
    refetchInterval: REFRESH_MS,
  });
  const dayparts = useQuery({
    queryKey: ["daypart-insights", ...scope, branch?.id, includeHistory],
    queryFn: ({ signal }) =>
      client.get_daypart_insights!({ branch_id: branch!.id, horizon_days: 7, include_training: includeHistory }, { signal }),
    enabled: enabled && !!branch && !!client.get_daypart_insights,
    retry: false,
  });
  const sales = useQuery({
    queryKey: ["insights-sales", ...scope, branch?.id, includeHistory],
    queryFn: ({ signal }) =>
      client.get_order_summary!({ branch_id: branch!.id, days: SALES_DAYS, include_training: includeHistory }, { signal }),
    enabled: enabled && !!branch && !!client.get_order_summary,
    retry: 1,
    refetchInterval: REFRESH_MS,
  });

  const forecast = report.data?.orders_forecast;
  const view = pathname.endsWith("/goal") ? "goal" : pathname.endsWith("/performance") ? "performance" : pathname.endsWith("/accuracy") ? "accuracy" : "week";

  const content = () => {
    if (!enabled) return <EmptyState title="لا تتوفر هذه الصفحة لحسابك" description="التوقعات لمدير المطعم ومشرف الفرع." />;
    if (branches.isError || report.isError) {
      return (
        <ErrorState
          title="تعذّر تحميل التوقعات"
          description="أعد المحاولة. إذا تكرر ذلك فتأكد أن حسابك يستطيع عرض الطلبات."
          onRetry={() => void (branches.isError ? branches : report).refetch()}
        />
      );
    }
    if (branches.isSuccess && !branch) return <EmptyState title="لا يوجد فرع نشط متاح لحسابك" />;
    if (view === "performance" && branch) {
      return <PerformanceView key={branch.id} branchId={branch.id} includeHistory={includeHistory} items={report.data?.items} dayparts={dayparts.data} />;
    }
    if (!report.data || !branch) {
      return (
        <div role="status" className="space-y-4">
          <span className="sr-only">جارٍ تحميل التوقعات…</span>
          <Skeleton className="h-56 w-full" />
          <Skeleton className="h-72 w-full" />
        </div>
      );
    }
    if (view === "goal") {
      return <GoalView key={branch.id} branchId={branch.id} forecast={forecast?.days} sales={sales.data?.trend_series} failed={sales.isError} onRetry={() => void sales.refetch()} />;
    }
    if (!forecast?.days.length) {
      return <EmptyState title="لا يكفي السجل للتوقع بعد" description="يظهر التوقع هنا بعد أن يجمع الفرع طلبات أيام أكثر." />;
    }
    return view === "accuracy" ? (
      <AccuracyView forecast={forecast} />
    ) : (
      <WeekView
        key={branch.id}
        forecast={forecast}
        items={report.data.items}
        dayparts={dayparts.data?.dayparts}
        todayOrders={sales.data?.today_orders_count}
        orderValue={rials_per_order(sales.data?.trend_series)}
        branchName={branch.name}
      />
    );
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title="التوقعات والأداء"
        actions={active.length > 1 ? (
          <Select aria-label="الفرع" wrapperClassName="w-44" className="h-9 text-xs" value={branch?.id} onChange={(e) => setSelected(e.target.value)}>
            {active.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
          </Select>
        ) : null}
      />
      <SectionTabs label="أقسام التوقعات والأداء" tabs={TABS} />
      <div key={view} className="animate-ordura-fade-in">{content()}</div>
    </div>
  );
}
