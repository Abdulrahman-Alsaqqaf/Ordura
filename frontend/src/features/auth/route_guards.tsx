import { Navigate, Outlet, useLocation } from "react-router-dom";
import { AuthLoadingScreen, ForbiddenScreen } from "@/components/feedback/status_screens";
import { LaunchScreen } from "@/features/auth/launch_screen";
import type { OfficialRole } from "@/features/auth/auth_constants";
import { use_auth } from "@/features/auth/auth_context";
import {
  get_default_route_for_role,
  is_official_role,
  is_platform_super_admin,
  resolve_post_login_redirect,
} from "@/features/auth/role_utils";

export interface LoginRedirectState {
  readonly from?: string;
  readonly reason?: "session_expired" | "logged_out" | null;
}

function SessionBootstrapScreen() {
  const { retry_bootstrap } = use_auth();
  return retry_bootstrap ? (
    <LaunchScreen
      message="تعذر الاتصال بالخادم. نعيد المحاولة تلقائيًا."
      onRetry={retry_bootstrap}
    />
  ) : (
    <LaunchScreen />
  );
}

/**
 * Root route `/` dispatcher:
 * - Bootstrapping -> full-page RTL loading state
 * - Unauthenticated -> /login
 * - RESTAURANT_ADMIN | BRANCH_SUPERVISOR -> /dashboard
 * - PLATFORM_SUPER_ADMIN -> /platform
 * - Unknown role (fail-closed) -> /forbidden
 */
export function RootRedirect() {
  const { status, user, notice } = use_auth();

  if (status === "bootstrapping") {
    return <SessionBootstrapScreen />;
  }

  if (status !== "authenticated" || !user) {
    const state: LoginRedirectState = { reason: notice };
    return <Navigate to="/login" state={state} replace />;
  }

  return <Navigate to={get_default_route_for_role(user.role)} replace />;
}

/**
 * Protects routes that require an authenticated session.
 * Never flashes protected children or triggers tenant queries during bootstrap.
 */
export function RequireAuth() {
  const { status, user, notice, isLoggingOut } = use_auth();
  const location = useLocation();

  if (status === "bootstrapping") {
    return <SessionBootstrapScreen />;
  }

  // Unmount protected routes immediately once logout begins so no mounted page can
  // initiate new protected API requests while POST /auth/logout is in flight.
  if (isLoggingOut) {
    return <AuthLoadingScreen message="جارٍ تسجيل الخروج..." />;
  }

  if (status !== "authenticated" || !user) {
    const requestedPath = `${location.pathname}${location.search}${location.hash}`;
    const state: LoginRedirectState = {
      from: notice === "logged_out" ? undefined : requestedPath,
      reason: notice,
    };
    return <Navigate to="/login" state={state} replace />;
  }

  return <Outlet />;
}

/**
 * Protects guest-only routes (such as `/login`), redirecting already-authenticated
 * users directly to their role's default destination.
 */
export function RequireGuest() {
  const { status, user } = use_auth();
  const location = useLocation();

  if (status === "bootstrapping") {
    return <SessionBootstrapScreen />;
  }

  if (status === "authenticated" && user) {
    const state = (location.state as LoginRedirectState | null) ?? null;
    const destination = resolve_post_login_redirect(user.role, state?.from);
    return <Navigate to={destination} replace />;
  }

  return <Outlet />;
}

/** The page left the cashier screen. Old links open it for managers and take a cashier back to the orders. */
export function MovedSettlementsRedirect() {
  const { user } = use_auth();
  return <Navigate to={user?.role === "CASHIER" ? "/cashier" : "/settlements"} replace />;
}

export interface RequireRoleProps {
  readonly allowedRoles: readonly OfficialRole[];
  readonly redirectPlatformAdmin?: boolean;
}

/**
 * Role Guard enforcing the 3 official ORDURA roles (fail-closed on unrecognized roles).
 * When `redirectPlatformAdmin` is enabled (restaurant routes), PLATFORM_SUPER_ADMIN is
 * redirected immediately to `/platform` without invoking any tenant API.
 */
export function RequireRole({
  allowedRoles,
  redirectPlatformAdmin = false,
}: RequireRoleProps) {
  const { status, user, logout, isLoggingOut } = use_auth();

  if (status === "bootstrapping") {
    return <SessionBootstrapScreen />;
  }

  if (status !== "authenticated" || !user) {
    return <Navigate to="/login" replace />;
  }

  if (redirectPlatformAdmin && is_platform_super_admin(user.role)) {
    return <Navigate to="/platform" replace />;
  }

  if (!is_official_role(user.role) || !allowedRoles.includes(user.role)) {
    const defaultHref = get_default_route_for_role(user.role);
    // MIN-2: Pass null for unrecognized roles so ForbiddenScreen omits the circular home link.
    const safeHomeHref = defaultHref === "/forbidden" ? null : defaultHref;
    return (
      <ForbiddenScreen
        homeHref={safeHomeHref}
        onLogout={() => {
          void logout();
        }}
        isLoggingOut={isLoggingOut}
      />
    );
  }

  return <Outlet />;
}
