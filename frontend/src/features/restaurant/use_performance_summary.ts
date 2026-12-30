import { use_auth } from "@/features/auth/auth_context";
import { trainingBranchId } from "@/features/forecasting/connected_history";
import { use_orders_summary_query } from "@/features/orders/use_orders_queries";

export const PERFORMANCE_DAYS = 30;

/** The same numbers as the dashboard, for one branch or for the whole restaurant. */
export function use_performance_summary(branchId?: string) {
  const { user } = use_auth();
  const historyBranch = trainingBranchId(user);
  const withHistory = Boolean(historyBranch && (!branchId || branchId === historyBranch));
  return use_orders_summary_query({
    days: PERFORMANCE_DAYS,
    ...(branchId ? { branch_id: branchId } : {}),
    ...(withHistory ? { include_training: true } : {}),
  });
}
