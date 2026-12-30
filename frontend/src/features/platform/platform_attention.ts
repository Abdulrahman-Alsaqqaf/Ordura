import type { PlatformRestaurantDTO } from "@/api/api_types";

/** What the platform team has to fix for a restaurant before it can receive orders everywhere. */
export function restaurant_issues(restaurant: PlatformRestaurantDTO): string[] {
  if (!restaurant.is_active) return ["المطعم موقوف"];
  const issues: string[] = [];
  const stoppedBranches = restaurant.branches.filter((branch) => !branch.is_active);
  if (restaurant.branches.length === 0) issues.push("لا يوجد له فرع");
  for (const branch of stoppedBranches) issues.push(`${branch.name} موقوف`);
  if (restaurant.apps.length === 0) issues.push("غير مربوط بأي تطبيق توصيل");
  for (const app of restaurant.apps.filter((item) => !item.is_active)) issues.push(`الربط مع ${app.source_name} موقوف`);
  if (!restaurant.active_users_by_role.RESTAURANT_ADMIN) issues.push("لا يوجد له مدير");
  if (!restaurant.active_users_by_role.CASHIER) issues.push("لا يوجد له كاشير");
  return issues;
}
