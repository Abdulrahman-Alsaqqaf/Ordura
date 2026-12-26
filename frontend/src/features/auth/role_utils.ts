import { OFFICIAL_ROLES, type OfficialRole } from "@/features/auth/auth_constants";
import { sanitize_redirect_path } from "@/lib/rtl_utils";

export type RestaurantRole = "RESTAURANT_ADMIN" | "BRANCH_SUPERVISOR" | "CASHIER";

export interface IdentityScopeSubject {
  readonly id: string;
  readonly tenant_id?: string | null;
  readonly role: string;
}

/**
 * Stable composite identity scope key (`user.id`, `user.tenant_id`, `user.role`) used as
 * the central remount boundary in `AppShell` (`F4.6 / R3`).
 * Any change in user, tenant, or role produces a distinct key so mounted tenant page state
 * resets synchronously without transient cross-identity frames; identical tuples keep the
 * same key so same-identity drafts and dialogs stay intact across data refetches.
 */
export function get_identity_scope_key(
  user: IdentityScopeSubject | null | undefined,
): string {
  if (!user) {
    return "anonymous";
  }
  return `${user.id}::${user.tenant_id ?? "no-tenant"}::${user.role}`;
}

const OFFICIAL_ROLE_SET = new Set<string>(OFFICIAL_ROLES);

const ROLE_LABELS_AR: Readonly<Record<OfficialRole, string>> = {
  RESTAURANT_ADMIN: "مدير المطعم",
  BRANCH_SUPERVISOR: "مشرف فرع",
  CASHIER: "كاشير",
  PLATFORM_SUPER_ADMIN: "مدير المنصة",
};

const NON_DEEP_LINK_PATHS = new Set([
  "/",
  "/login",
  "/platform-unavailable",
  "/forbidden",
]);

export function is_official_role(role: string | null | undefined): role is OfficialRole {
  return typeof role === "string" && OFFICIAL_ROLE_SET.has(role);
}

export function is_restaurant_role(role: string | null | undefined): role is RestaurantRole {
  return role === "RESTAURANT_ADMIN" || role === "BRANCH_SUPERVISOR" || role === "CASHIER";
}

export function is_platform_super_admin(role: string | null | undefined): boolean {
  return role === "PLATFORM_SUPER_ADMIN";
}

/**
 * Strictly per Backend API Contract v2.3.0:
 * Catalog items & partner mappings write mutations (POST/PATCH) are restricted to RESTAURANT_ADMIN.
 */
export function can_write_catalog(role: string | null | undefined): boolean {
  return role === "RESTAURANT_ADMIN";
}

/**
 * Fail-closed default landing route per official role:
 * - RESTAURANT_ADMIN / BRANCH_SUPERVISOR -> /dashboard
 * - PLATFORM_SUPER_ADMIN -> /platform-unavailable
 * - Any unrecognized role -> /forbidden
 */
export function get_default_route_for_role(role: string | null | undefined): string {
  if (role === "CASHIER") {
    return "/cashier";
  }
  if (is_restaurant_role(role)) {
    return "/dashboard";
  }
  if (is_platform_super_admin(role)) {
    return "/platform-unavailable";
  }
  return "/forbidden";
}

export function get_role_label_ar(role: string | null | undefined): string {
  if (is_official_role(role)) {
    return ROLE_LABELS_AR[role];
  }
  return "دور غير معرّف";
}

/**
 * Resolves the post-login destination safely:
 * - PLATFORM_SUPER_ADMIN ALWAYS lands on /platform-unavailable (never tenant routes).
 * - Unrecognized roles ALWAYS land on /forbidden (fail-closed).
 * - Restaurant roles may resume a sanitized internal deep link, defaulting to /dashboard.
 */
export function resolve_post_login_redirect(
  role: string | null | undefined,
  requestedFrom?: string | null,
): string {
  if (is_platform_super_admin(role)) {
    return "/platform-unavailable";
  }
  if (!is_restaurant_role(role)) {
    return "/forbidden";
  }

  const defaultPath = get_default_route_for_role(role);
  const sanitized = sanitize_redirect_path(requestedFrom, defaultPath);
  const rawBasePath = sanitized.split(/[?#]/)[0] ?? sanitized;
  const normalizedBasePath = rawBasePath.toLowerCase().replace(/\/+$/, "") || "/";
  if (NON_DEEP_LINK_PATHS.has(normalizedBasePath)) {
    return defaultPath;
  }
  return sanitized;
}
