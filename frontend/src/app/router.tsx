import { lazy, type ReactNode, Suspense, useMemo } from "react";
import { Navigate,
  createBrowserRouter,
  type RouteObject,
  RouterProvider,
} from "react-router-dom";
import {
  AuthLoadingScreen,
  ForbiddenScreen,
  NotFoundScreen,
} from "@/components/feedback/status_screens";
import { LaunchScreen } from "@/features/auth/launch_screen";
import { use_auth } from "@/features/auth/auth_context";
import { get_default_route_for_role } from "@/features/auth/role_utils";
import {
  RequireAuth,
  RequireGuest,
  MovedSettlementsRedirect,
  RequireRole,
  RootRedirect,
} from "@/features/auth/route_guards";

const LoginPage = lazy(() =>
  import("@/features/auth/login_page").then((mod) => ({ default: mod.LoginPage })),
);
const AppShell = lazy(() =>
  import("@/components/layout/app_shell").then((mod) => ({ default: mod.AppShell })),
);
const RestaurantDashboardPage = lazy(() =>
  import("@/features/restaurant/restaurant_dashboard_page").then((mod) => ({
    default: mod.RestaurantDashboardPage,
  })),
);
const BranchesPage = lazy(() =>
  import("@/features/restaurant/branches_page").then((mod) => ({
    default: mod.BranchesPage,
  })),
);
const IntegrationsPage = lazy(() =>
  import("@/features/restaurant/integrations_page").then((mod) => ({
    default: mod.IntegrationsPage,
  })),
);
const OrdersListPage = lazy(() =>
  import("@/features/orders/orders_list_page").then((mod) => ({
    default: mod.OrdersListPage,
  })),
);
const OrderDetailPage = lazy(() =>
  import("@/features/orders/order_detail_page").then((mod) => ({
    default: mod.OrderDetailPage,
  })),
);
const CatalogItemsListPage = lazy(() =>
  import("@/features/catalog/catalog_items_list_page").then((mod) => ({
    default: mod.CatalogItemsListPage,
  })),
);
const CatalogItemDetailPage = lazy(() =>
  import("@/features/catalog/catalog_item_detail_page").then((mod) => ({
    default: mod.CatalogItemDetailPage,
  })),
);
const PartnerMappingsPage = lazy(() =>
  import("@/features/catalog/partner_mappings_page").then((mod) => ({
    default: mod.PartnerMappingsPage,
  })),
);
const CatalogPricingPage = lazy(() =>
  import("@/features/catalog/catalog_pricing_page").then((mod) => ({
    default: mod.CatalogPricingPage,
  })),
);
const PromotionsPage = lazy(() =>
  import("@/features/catalog/promotions_page").then((mod) => ({
    default: mod.PromotionsPage,
  })),
);
const OutboundSyncPage = lazy(() =>
  import("@/features/catalog/outbound_sync_page").then((mod) => ({
    default: mod.OutboundSyncPage,
  })),
);
const UsersPermissionsPage = lazy(() =>
  import("@/features/restaurant/users_permissions_page").then((mod) => ({
    default: mod.UsersPermissionsPage,
  })),
);
const ActionFeedPage = lazy(() =>
  import("@/features/actions/action_feed_page").then((mod) => ({
    default: mod.ActionFeedPage,
  })),
);
const ForecastPage = lazy(() =>
  import("@/features/forecasting/forecast_page").then((mod) => ({ default: mod.ForecastPage })),
);

const CashierShell = lazy(() =>
  import("@/features/cashier/cashier_shell").then((mod) => ({
    default: mod.CashierShell,
  })),
);
const CashierInvoicesPage = lazy(() =>
  import("@/features/cashier/cashier_invoices_page").then((mod) => ({
    default: mod.CashierInvoicesPage,
  })),
);
const CashierExceptionsPage = lazy(() =>
  import("@/features/cashier/cashier_exceptions_page").then((mod) => ({
    default: mod.CashierExceptionsPage,
  })),
);
const CashierSettlementsPage = lazy(() =>
  import("@/features/cashier/cashier_settlements_page").then((mod) => ({
    default: mod.CashierSettlementsPage,
  })),
);

const PlatformAdminShell = lazy(() =>
  import("@/features/platform/platform_admin_shell").then((mod) => ({
    default: mod.PlatformAdminShell,
  })),
);
const PlatformOverviewPage = lazy(() =>
  import("@/features/platform/platform_overview_page").then((mod) => ({
    default: mod.PlatformOverviewPage,
  })),
);
const PlatformRestaurantsPage = lazy(() =>
  import("@/features/platform/platform_restaurants_page").then((mod) => ({
    default: mod.PlatformRestaurantsPage,
  })),
);
const PlatformAppsPage = lazy(() =>
  import("@/features/platform/platform_apps_page").then((mod) => ({
    default: mod.PlatformAppsPage,
  })),
);
const PlatformAuditPage = lazy(() =>
  import("@/features/platform/platform_audit_page").then((mod) => ({
    default: mod.PlatformAuditPage,
  })),
);
const PlatformHealthPage = lazy(() =>
  import("@/features/platform/platform_health_page").then((mod) => ({
    default: mod.PlatformHealthPage,
  })),
);

function with_route_suspense(element: ReactNode) {
  return (
    <Suspense fallback={<AuthLoadingScreen message="جارٍ تحميل الصفحة..." />}>
      {element}
    </Suspense>
  );
}

function ForbiddenRouteView() {
  const { user, logout, isLoggingOut } = use_auth();
  const defaultHref = get_default_route_for_role(user?.role);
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

function NotFoundRouteView() {
  const { user, logout, isLoggingOut } = use_auth();
  const defaultHref = get_default_route_for_role(user?.role);
  const safeHomeHref = defaultHref === "/forbidden" ? null : defaultHref;

  return (
    <NotFoundScreen
      homeHref={safeHomeHref}
      onLogout={
        safeHomeHref === null
          ? () => {
              void logout();
            }
          : undefined
      }
      isLoggingOut={isLoggingOut}
    />
  );
}

export function create_app_routes(): RouteObject[] {
  return [
    {
      path: "/",
      element: <RootRedirect />,
    },
    {
      element: <RequireGuest />,
      children: [
        {
          path: "/login",
          element: (
            <Suspense fallback={<LaunchScreen />}>
              <LoginPage />
            </Suspense>
          ),
        },
      ],
    },
    {
      element: <RequireAuth />,
      children: [
        /* Product 3: ORDURA Platform Admin (PLATFORM_SUPER_ADMIN only — zero tenant APIs) */
        {
          element: <RequireRole allowedRoles={["PLATFORM_SUPER_ADMIN"]} />,
          children: [
            {
              element: with_route_suspense(<PlatformAdminShell />),
              children: [
                {
                  path: "/platform",
                  element: with_route_suspense(<PlatformOverviewPage />),
                },
                {
                  path: "/platform/restaurants",
                  element: with_route_suspense(<PlatformRestaurantsPage />),
                },
                {
                  path: "/platform/apps",
                  element: with_route_suspense(<PlatformAppsPage />),
                },
                {
                  path: "/platform/audit",
                  element: with_route_suspense(<PlatformAuditPage />),
                },
                ...[
                  ["/platform-unavailable", "/platform"],
                  ["/platform/tenants", "/platform/restaurants"],
                  ["/platform/integrations", "/platform/apps"],
                  ["/platform/queue", "/platform/health"],
                ].map(([path, to]) => ({ path, element: <Navigate to={to!} replace /> })),
                {
                  path: "/platform/health",
                  element: with_route_suspense(<PlatformHealthPage />),
                },
              ],
            },
          ],
        },

        /* Product 2: ORDURA Cashier (independent horizontal shell; tenant roles incl. CASHIER) */
        {
          element: (
            <RequireRole
              allowedRoles={["RESTAURANT_ADMIN", "BRANCH_SUPERVISOR", "CASHIER"]}
              redirectPlatformAdmin
            />
          ),
          children: [
            {
              path: "/cashier",
              element: with_route_suspense(<CashierShell />),
              children: [
                {
                  index: true,
                  element: with_route_suspense(<CashierInvoicesPage />),
                },
                {
                  path: "exceptions",
                  element: with_route_suspense(<CashierExceptionsPage />),
                },
                {
                  path: "settlements",
                  element: <MovedSettlementsRedirect />,
                },
              ],
            },
          ],
        },

        /* S5 Pricing/Availability/Promotions (also reachable by CASHIER with dynamic perms) */
        {
          element: (
            <RequireRole
              allowedRoles={["RESTAURANT_ADMIN", "BRANCH_SUPERVISOR", "CASHIER"]}
              redirectPlatformAdmin
            />
          ),
          children: [
            {
              element: with_route_suspense(<AppShell />),
              children: [
                {
                  path: "/catalog/pricing",
                  element: with_route_suspense(<CatalogPricingPage />),
                },
                {
                  path: "/catalog/promotions",
                  element: with_route_suspense(<PromotionsPage />),
                },
                {
                  path: "/catalog/sync",
                  element: with_route_suspense(<OutboundSyncPage />),
                },
              ],
            },
          ],
        },

        /* Product 1: ORDURA Restaurant (editorial sidebar shell) */
        {
          element: (
            <RequireRole
              allowedRoles={["RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"]}
              redirectPlatformAdmin
            />
          ),
          children: [
            {
              element: with_route_suspense(<AppShell />),
              children: [
                {
                  path: "/dashboard",
                  element: with_route_suspense(<RestaurantDashboardPage />),
                },
                {
                  path: "/actions",
                  element: with_route_suspense(<ActionFeedPage />),
                },
                {
                  path: "/orders",
                  element: with_route_suspense(<OrdersListPage />),
                },
                {
                  path: "/orders/:orderId",
                  element: with_route_suspense(<OrderDetailPage />),
                },
                {
                  path: "/catalog/items",
                  element: with_route_suspense(<CatalogItemsListPage />),
                },
                {
                  path: "/catalog/items/:menuItemId",
                  element: with_route_suspense(<CatalogItemDetailPage />),
                },
                {
                  path: "/catalog/mappings",
                  element: with_route_suspense(<PartnerMappingsPage />),
                },
                {
                  path: "/settings/users",
                  element: with_route_suspense(<UsersPermissionsPage />),
                },
                {
                  path: "/settlements",
                  element: with_route_suspense(<CashierSettlementsPage />),
                },
                {
                  path: "/branches",
                  element: with_route_suspense(<BranchesPage />),
                },
                {
                  path: "/integrations",
                  element: with_route_suspense(<IntegrationsPage />),
                },
                {
                  path: "/analytics",
                  element: <Navigate to="/forecasting/performance" replace />,
                },
                {
                  path: "/forecasting",
                  element: with_route_suspense(<ForecastPage />),
                  // One page: the branch and the loaded numbers stay when the view changes.
                  children: [{ index: true, element: null }, { path: "goal", element: null }, { path: "performance", element: null }, { path: "accuracy", element: null }],
                },
              ],
            },
          ],
        },

        {
          path: "/forbidden",
          element: <ForbiddenRouteView />,
        },
        {
          path: "*",
          element: <NotFoundRouteView />,
        },
      ],
    },
  ];
}

export function AppRouter() {
  const router = useMemo(() => createBrowserRouter(create_app_routes(), {
    basename: import.meta.env.BASE_URL.replace(/\/$/, "") || "/",
  }), []);
  return <RouterProvider router={router} />;
}
