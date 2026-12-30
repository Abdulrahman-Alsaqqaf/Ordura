import * as Dialog from "@radix-ui/react-dialog";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  Bell,
  BookOpen,
  Building2,
  ChevronDown,
  ClipboardList,
  Inbox,
  LayoutDashboard,
  LogOut,
  Menu,
  PanelRightClose,
  PanelRightOpen,
  Percent,
  ReceiptText,
  Tag,
  TrendingUp,
  Users,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { use_api_client, use_runtime_env } from "@/app/api_client_context";
import { OrduraLogo } from "@/components/brand/ordura_logo";
import { RestaurantLogoBadge } from "@/components/brand/restaurant_logo_badge";
import { ThemeToggle } from "@/components/brand/theme_toggle";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown_menu";
import { Tooltip } from "@/components/ui/tooltip";
import { use_auth } from "@/features/auth/auth_context";
import { PasswordDialog } from "@/features/auth/password_dialog";
import { get_identity_scope_key, get_role_label_ar } from "@/features/auth/role_utils";
import {
  use_circuit_breakers_query,
  use_sync_events_query,
} from "@/features/catalog/use_outbound_sync_queries";
import { trainingBranchId } from "@/features/forecasting/connected_history";
import { use_branches_query } from "@/features/orders/use_orders_queries";
import { cn } from "@/lib/cn";

const SIDEBAR_COLLAPSED_STORAGE_KEY = "ordura_sidebar_collapsed";

interface ShellNavItem {
  readonly to: string;
  readonly labelAr: string;
  readonly icon: typeof ClipboardList;
  readonly badgeCount?: number;
  readonly end?: boolean;
}

const MENU_PRICING_NAV_ITEMS: readonly ShellNavItem[] = [
  { to: "/catalog/items", labelAr: "الأصناف", icon: BookOpen },
  { to: "/catalog/pricing", labelAr: "الأسعار والهوامش", icon: Tag },
  { to: "/catalog/promotions", labelAr: "العروض", icon: Percent },
  { to: "/catalog/sync", labelAr: "حالة المزامنة", icon: Activity },
];

const ANALYTICS_NAV_ITEMS: readonly ShellNavItem[] = [
  { to: "/forecasting", labelAr: "التوقعات والأداء", icon: TrendingUp },
];

const FINANCE_ADMIN_BASE_NAV_ITEMS: readonly ShellNavItem[] = [
  { to: "/branches", labelAr: "الفروع والتطبيقات", icon: Building2 },
  { to: "/settings/users", labelAr: "المستخدمون", icon: Users },
];

const FINANCE_ADMIN_WITH_SETTLEMENTS_NAV_ITEMS: readonly ShellNavItem[] = [
  { to: "/cashier/settlements", labelAr: "المستحقات", icon: ReceiptText },
  ...FINANCE_ADMIN_BASE_NAV_ITEMS,
];

const CASHIER_ACCESSIBLE_NAV_ITEMS: readonly ShellNavItem[] = [
  { to: "/catalog/pricing", labelAr: "الأسعار والتوفر", icon: Tag },
  { to: "/catalog/promotions", labelAr: "العروض", icon: Percent },
  { to: "/catalog/sync", labelAr: "مزامنة الشركاء", icon: Activity },
];

function read_sidebar_collapsed(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  try {
    return window.localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY) === "true";
  } catch {
    return false;
  }
}

function write_sidebar_collapsed(collapsed: boolean): void {
  if (typeof window === "undefined") {
    return;
  }
  try {
    window.localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, String(collapsed));
  } catch {
    // Storage may be restricted; keep in-memory state responsive.
  }
}

function resolve_header_breadcrumb(pathname: string): {
  readonly group?: string;
  readonly page: string;
} {
  if (pathname === "/dashboard") return { group: "التشغيل اليومي", page: "نظرة عامة" };
  if (pathname === "/actions") return { group: "التشغيل اليومي", page: "مركز القرار" };
  if (pathname === "/orders") return { group: "التشغيل اليومي", page: "الطلبات" };
  if (pathname.startsWith("/orders/")) return { group: "الطلبات", page: "تفاصيل الطلب" };
  if (pathname === "/catalog/items") return { group: "القائمة والأسعار", page: "الأصناف" };
  if (pathname.startsWith("/catalog/items/")) return { group: "الأصناف", page: "تفاصيل الصنف" };
  if (pathname === "/catalog/pricing") return { group: "القائمة والأسعار", page: "الأسعار والهوامش" };
  if (pathname === "/catalog/promotions") return { group: "القائمة والأسعار", page: "العروض" };
  if (pathname === "/catalog/sync") return { group: "القائمة والأسعار", page: "حالة المزامنة" };
  if (pathname === "/catalog/mappings") return { group: "القائمة والأسعار", page: "ربط الشركاء" };
  if (pathname === "/forecasting" || pathname === "/analytics") {
    return { group: "التحليلات", page: "التوقعات والأداء" };
  }
  if (pathname === "/branches") return { group: "المالية والإدارة", page: "الفروع" };
  if (pathname === "/integrations") return { group: "المالية والإدارة", page: "تطبيقات التوصيل" };
  if (pathname === "/settings/users") return { group: "المالية والإدارة", page: "المستخدمون" };
  return { page: "نظرة عامة" };
}

function is_item_route_active(pathname: string, itemTo: string): boolean {
  if (itemTo === "/catalog/sync") {
    return pathname === "/catalog/sync" || pathname === "/catalog/mappings";
  }
  if (itemTo === "/branches") {
    return pathname === "/branches" || pathname === "/integrations";
  }
  if (itemTo === "/forecasting") {
    return pathname === "/forecasting" || pathname === "/analytics";
  }
  return pathname === itemTo || (itemTo !== "/" && pathname.startsWith(`${itemTo}/`));
}

/**
 * **ORDURA Restaurant** Luxury Editorial Shell (`data-product="restaurant"`).
 * - Stripe/Foodics-inspired calm surfaces with crisp `1px` borders and soft elevation.
 * - `RestaurantLogoBadge` + restaurant name + current branch badge in topbar (no redundant title).
 * - Collapse/expand icon placed cleanly at the top edge of the sidebar.
 * - 4 clean, compact business groups including `كاشير التوصيل` inside `التشغيل اليومي`.
 * - Quiet notification bell dot replaces loud full-width red error banners.
 */
export function AppShell() {
  const env = use_runtime_env();
  const apiClient = use_api_client();
  const { user, logout, isLoggingOut } = use_auth();
  const location = useLocation();

  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(() =>
    read_sidebar_collapsed(),
  );
  const openMenuButtonRef = useRef<HTMLButtonElement | null>(null);
  const closeMenuButtonRef = useRef<HTMLButtonElement | null>(null);

  const identityScopeKey = get_identity_scope_key(user);
  const isTenantManager =
    user?.role === "RESTAURANT_ADMIN" || user?.role === "BRANCH_SUPERVISOR";

  const branchesQuery = use_branches_query(isTenantManager);
  const breakersQuery = use_circuit_breakers_query({ refetchIntervalMs: 60_000 });
  const failedEventsQuery = use_sync_events_query(
    { sync_status: "FAILED" },
    { refetchIntervalMs: 60_000 },
  );

  const firstActiveBranchId =
    (branchesQuery.data ?? []).find((b) => b.is_active)?.id ??
    branchesQuery.data?.[0]?.id ??
    "";
  const scopedTrainingBranchId = trainingBranchId(user);
  const actionIncludeTraining = Boolean(
    scopedTrainingBranchId && firstActiveBranchId === scopedTrainingBranchId,
  );
  const actionFeedBadgeQuery = useQuery({
    queryKey: ["shell-action-count", user?.tenant_id, user?.id, firstActiveBranchId, actionIncludeTraining],
    queryFn: ({ signal }) =>
      apiClient.get_action_feed!(
        {
          branch_id: firstActiveBranchId,
          ...(actionIncludeTraining ? { include_training: true } : {}),
        },
        { signal },
      ),
    enabled:
      isTenantManager && Boolean(firstActiveBranchId) && Boolean(apiClient.get_action_feed),
    retry: false,
    staleTime: 60_000,
  });

  const pendingDecisionsCount = actionFeedBadgeQuery.data?.counts.pending ?? 0;
  const openBreakersCount = (breakersQuery.data ?? []).filter(
    (cb) => cb.state === "OPEN" || cb.state === "HALF_OPEN",
  ).length;
  const failedEventsCount = (failedEventsQuery.data ?? []).length;
  const syncIssueCount = openBreakersCount + failedEventsCount;

  const dailyOpsItems = useMemo<readonly ShellNavItem[]>(
    () => [
      { to: "/dashboard", labelAr: "نظرة عامة", icon: LayoutDashboard },
      {
        to: "/actions",
        labelAr: "مركز القرار",
        icon: Inbox,
        ...(pendingDecisionsCount > 0 ? { badgeCount: pendingDecisionsCount } : {}),
      },
      { to: "/orders", labelAr: "الطلبات", icon: ClipboardList },
      { to: "/cashier", labelAr: "كاشير التوصيل", icon: ReceiptText },
    ],
    [pendingDecisionsCount],
  );

  useEffect(() => {
    setMobileMenuOpen(false);
  }, [location.pathname, identityScopeKey]);

  useEffect(() => {
    if (!mobileMenuOpen) {
      return undefined;
    }
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, [mobileMenuOpen]);

  const toggleSidebarCollapsed = () => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      write_sidebar_collapsed(next);
      return next;
    });
  };

  const handleLogout = () => {
    void logout();
  };

  const isSupervisor = user?.role === "BRANCH_SUPERVISOR";
  const assignedBranchCount = user?.assigned_branch_ids?.length ?? 0;
  const roleLabel = get_role_label_ar(user?.role);
  const branches = branchesQuery.data ?? [];
  const currentBranchLabel =
    isSupervisor && assignedBranchCount === 0
      ? "بلا فروع مسندة"
      : branches.length === 1
        ? branches[0]!.name
        : branches.length > 1
          ? `${branches.filter((b) => b.is_active).length} فروع نشطة`
          : null;
  const branchSummaryText = isSupervisor
    ? assignedBranchCount > 0
      ? `الفروع المسندة: ${assignedBranchCount}`
      : "لا توجد فروع مسندة حالياً"
    : null;

  const crumb = useMemo(() => resolve_header_breadcrumb(location.pathname), [location.pathname]);

  const bellTarget = syncIssueCount > 0 ? "/catalog/sync" : "/actions";
  const bellLabel =
    syncIssueCount > 0
      ? `التنبيهات (${syncIssueCount} تنبيه مزامنة)`
      : pendingDecisionsCount > 0
        ? `التنبيهات (${pendingDecisionsCount} توصية قرار)`
        : "التنبيهات ومركز القرار";

  const renderNavSection = (
    titleAr: string,
    items: readonly ShellNavItem[],
    isCompactRail: boolean,
  ) => (
    <div className="space-y-0.5">
      {isCompactRail ? (
        <div role="separator" className="mx-2 my-1.5 h-px bg-[var(--color-border-subtle)]" />
      ) : (
        <p className="m-0 px-2.5 pb-0.5 text-[11px] font-semibold tracking-wide text-[var(--color-text-muted)]">
          {titleAr}
        </p>
      )}
      {items.map((item) => {
        const Icon = item.icon;
        const active = is_item_route_active(location.pathname, item.to);
        const navLink = (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            aria-label={isCompactRail ? item.labelAr : undefined}
            aria-current={active ? "page" : undefined}
            className={cn(
              "group relative flex items-center rounded-[var(--primitive-radius-lg)] text-[13px] font-medium transition-colors duration-[var(--primitive-duration-fast)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--color-bg-sidebar)]",
              isCompactRail
                ? "mx-auto h-9 w-9 justify-center"
                : "min-h-8 pointer-coarse:min-h-10 justify-between gap-2 px-2.5 py-1.5",
              active
                ? "bg-[var(--color-bg-brand-subtle)] text-[var(--color-text-brand)] font-semibold"
                : "text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)]",
            )}
          >
            <span
              className={cn(
                "flex items-center",
                isCompactRail ? "justify-center" : "gap-2.5 min-w-0",
              )}
            >
              <Icon
                className={cn(
                  "h-[1.0625rem] w-[1.0625rem] shrink-0",
                  active ? "text-[var(--color-text-brand)]" : "text-[var(--color-text-muted)] group-hover:text-[var(--color-text-primary)]",
                )}
                aria-hidden="true"
              />
              {!isCompactRail ? <span className="truncate">{item.labelAr}</span> : null}
            </span>
            {!isCompactRail && item.badgeCount && item.badgeCount > 0 ? (
              <span className="inline-flex min-w-5 items-center justify-center rounded-full bg-[var(--color-bg-surface)] px-1.5 py-0.5 text-[11px] font-bold tabular-nums text-[var(--color-text-brand)] border border-[var(--color-border-brand)]">
                {item.badgeCount}
              </span>
            ) : null}
          </NavLink>
        );

        return isCompactRail ? (
          <div key={item.to} className="flex justify-center">
            <Tooltip side="end" content={item.labelAr}>
              {navLink}
            </Tooltip>
          </div>
        ) : (
          navLink
        );
      })}
    </div>
  );

  const renderSidebarContent = (isMobileDrawer: boolean) => {
    const isCompactRail = !isMobileDrawer && sidebarCollapsed;

    return (
      <div className="flex h-full flex-col">
        {/* Brand Header + Iconic Collapse Toggle at the Top Edge */}
        <div
          className={cn(
            "flex h-[var(--comp-layout-header-height)] shrink-0 items-center border-b border-[var(--color-border-subtle)]",
            isCompactRail ? "justify-center px-2" : "justify-between gap-2 px-3.5",
          )}
        >
          <div className="flex min-w-0 items-center gap-2.5">
            {isCompactRail ? (
              <Tooltip side="end" content="توسيع القائمة الجانبية">
                <button
                  type="button"
                  onClick={toggleSidebarCollapsed}
                  aria-expanded="false"
                  aria-label="توسيع القائمة الجانبية"
                  className="inline-flex h-9 w-9 cursor-pointer items-center justify-center rounded-[var(--primitive-radius-md)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)]"
                >
                  <PanelRightOpen className="h-4 w-4" aria-hidden="true" />
                </button>
              </Tooltip>
            ) : (
              <>
                <RestaurantLogoBadge name={user?.tenant_name} size="md" />
                <div className="min-w-0 leading-tight">
                  <p className="m-0 truncate text-sm font-bold text-[var(--color-text-primary)]">
                    {user?.tenant_name ?? env.appTitle}
                  </p>
                  {currentBranchLabel ? (
                    <p
                      className={cn(
                        "m-0 truncate text-[11px] font-medium",
                        isSupervisor && assignedBranchCount === 0
                          ? "text-[var(--color-status-warning-fg)]"
                          : "text-[var(--color-text-muted)]",
                      )}
                    >
                      {currentBranchLabel}
                    </p>
                  ) : null}
                </div>
              </>
            )}
          </div>

          {!isMobileDrawer && !isCompactRail ? (
            <button
              type="button"
              onClick={toggleSidebarCollapsed}
              aria-expanded="true"
              aria-label="طي القائمة الجانبية"
              title="طي القائمة الجانبية"
              className="inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-[var(--primitive-radius-md)] text-[var(--color-text-muted)] transition-colors hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)]"
            >
              <PanelRightClose className="h-4 w-4" aria-hidden="true" />
            </button>
          ) : null}

          {isMobileDrawer ? (
            <button
              ref={closeMenuButtonRef}
              type="button"
              onClick={() => setMobileMenuOpen(false)}
              aria-label="إغلاق القائمة الجانبية"
              className="inline-flex h-9 w-9 cursor-pointer items-center justify-center rounded-[var(--primitive-radius-md)] text-[var(--color-text-muted)] transition-colors hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)] lg:hidden"
            >
              <X className="h-5 w-5" aria-hidden="true" />
            </button>
          ) : null}
        </div>

        {/* 4 Clean Business Groups (Compact vertical rhythm — zero scrollbar on 768px–900px laptops) */}
        <nav
          aria-label={isMobileDrawer ? "التنقل الرئيسي للجوال" : "التنقل الرئيسي"}
          className={cn(
            "flex-1 py-2.5",
            isCompactRail ? "space-y-1.5 overflow-visible px-2" : "space-y-3 overflow-y-auto px-2.5",
          )}
        >
          {user?.role === "CASHIER" ? (
            renderNavSection("القائمة والأسعار", CASHIER_ACCESSIBLE_NAV_ITEMS, isCompactRail)
          ) : (
            <>
              {renderNavSection("التشغيل اليومي", dailyOpsItems, isCompactRail)}
              {renderNavSection("القائمة والأسعار", MENU_PRICING_NAV_ITEMS, isCompactRail)}
              {renderNavSection("التحليلات", ANALYTICS_NAV_ITEMS, isCompactRail)}
              {renderNavSection(
                "المالية والإدارة",
                user?.role === "RESTAURANT_ADMIN"
                  ? FINANCE_ADMIN_WITH_SETTLEMENTS_NAV_ITEMS
                  : FINANCE_ADMIN_BASE_NAV_ITEMS,
                isCompactRail,
              )}
            </>
          )}
        </nav>

        {/* Subtle Brand Footer inside Sidebar */}
        {!isCompactRail ? (
          <div className="shrink-0 border-t border-[var(--color-border-subtle)] px-3.5 py-2.5">
            <div className="flex items-center gap-2 opacity-80">
              <OrduraLogo variant="app-mark" size="sm" product="restaurant" decorative />
              <span className="ltr-isolate font-sans text-xs font-semibold tracking-wider text-[var(--color-text-muted)]">
                ORDURA
              </span>
            </div>
          </div>
        ) : null}
      </div>
    );
  };

  return (
    <div
      dir="rtl"
      data-product="restaurant"
      className="flex min-h-screen bg-[var(--color-bg-canvas)] overflow-x-clip"
    >
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:start-3 focus:z-[var(--primitive-z-modal)] focus:rounded-[var(--primitive-radius-md)] focus:bg-[var(--color-action-primary)] focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-[var(--color-action-primary-fg)] focus:outline-none focus:ring-2 focus:ring-[var(--color-focus-ring)]"
      >
        الانتقال إلى المحتوى الرئيسي
      </a>

      {/* Desktop Collapsible Sidebar */}
      <aside
        aria-label="القائمة الجانبية"
        data-collapsed={sidebarCollapsed ? "true" : "false"}
        className={cn(
          "hidden lg:sticky lg:top-0 lg:flex lg:h-screen lg:shrink-0 lg:flex-col border-e border-[var(--color-border-default)] bg-[var(--color-bg-sidebar)] transition-[width] duration-[var(--primitive-duration-normal)] ease-[var(--primitive-ease-standard)]",
          sidebarCollapsed ? "lg:w-[4.25rem]" : "lg:w-[var(--comp-layout-sidebar-width)]",
        )}
      >
        {renderSidebarContent(false)}
      </aside>

      {/* Mobile Drawer */}
      <Dialog.Root open={mobileMenuOpen} onOpenChange={setMobileMenuOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-[var(--primitive-z-overlay)] bg-[var(--color-bg-overlay)] lg:hidden" />
          <Dialog.Content
            id="mobile-nav-drawer"
            dir="rtl"
            aria-modal="true"
            aria-label="القائمة الجانبية للجوال"
            onOpenAutoFocus={(event) => {
              event.preventDefault();
              closeMenuButtonRef.current?.focus();
            }}
            onCloseAutoFocus={(event) => {
              const trigger = openMenuButtonRef.current;
              if (trigger && trigger.isConnected) {
                event.preventDefault();
                trigger.focus();
              }
            }}
            className="fixed inset-y-0 start-0 z-[var(--primitive-z-modal)] flex h-full w-72 max-w-[85vw] flex-col border-e border-[var(--color-border-default)] bg-[var(--color-bg-sidebar)] shadow-[var(--elevation-popover)] focus:outline-none lg:hidden"
          >
            <Dialog.Title className="sr-only">القائمة الجانبية للجوال</Dialog.Title>
            <Dialog.Description className="sr-only">
              روابط التنقل الرئيسية لإدارة المطعم والقائمة والتقارير.
            </Dialog.Description>
            {renderSidebarContent(true)}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>

      {/* Main Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-[var(--primitive-z-sticky)] border-b border-[var(--color-border-default)] bg-[var(--color-bg-surface)]/95 backdrop-blur-sm">
          <div className="flex h-[var(--comp-layout-header-height)] items-center justify-between gap-2 px-3 sm:gap-3 sm:px-6">
            {/* Start Side: Mobile Menu + Restaurant Logo, Name & Current Branch Badge */}
            <div className="flex min-w-0 items-center gap-2.5 sm:gap-3">
              <button
                ref={openMenuButtonRef}
                type="button"
                onClick={() => setMobileMenuOpen(true)}
                aria-label="فتح القائمة الجانبية"
                aria-expanded={mobileMenuOpen}
                aria-controls="mobile-nav-drawer"
                className="inline-flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded-[var(--primitive-radius-md)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-bg-subtle)] lg:hidden"
              >
                <Menu className="h-5 w-5" aria-hidden="true" />
              </button>

              {sidebarCollapsed ? (
                <div className="hidden lg:flex lg:min-w-0 lg:items-center lg:gap-2">
                  <RestaurantLogoBadge name={user?.tenant_name} size="sm" />
                  <span className="truncate text-sm font-bold text-[var(--color-text-primary)]">
                    {user?.tenant_name ?? env.appTitle}
                  </span>
                </div>
              ) : (
                <nav
                  aria-label="مسار الصفحة"
                  className="hidden min-w-0 items-center gap-1.5 text-xs lg:flex"
                >
                  {crumb.group ? (
                    <>
                      <span className="truncate text-[var(--color-text-muted)]">{crumb.group}</span>
                      <span aria-hidden="true" className="text-[var(--color-text-muted)]">/</span>
                    </>
                  ) : null}
                  <span className="truncate font-semibold text-[var(--color-text-primary)]">
                    {crumb.page}
                  </span>
                </nav>
              )}
              <span className="truncate text-sm font-bold text-[var(--color-text-primary)] lg:hidden">
                {crumb.page}
              </span>
            </div>

            {/* End Side: Theme Toggle + Calm Alerts Bell + Account Menu */}
            <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
              <ThemeToggle />

              {isTenantManager ? (
                <Link
                  to={bellTarget}
                  aria-label={bellLabel}
                  title={bellLabel}
                  className="relative inline-flex h-9 w-9 items-center justify-center rounded-[var(--primitive-radius-lg)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)]"
                >
                  <Bell className="h-4 w-4" aria-hidden="true" />
                  {syncIssueCount > 0 || pendingDecisionsCount > 0 ? (
                    <span
                      aria-hidden="true"
                      className={cn(
                        "absolute top-2 end-2 h-2 w-2 rounded-full ring-2 ring-[var(--color-bg-surface)]",
                        syncIssueCount > 0 ? "bg-amber-500" : "bg-[var(--color-action-primary)]",
                      )}
                    />
                  ) : null}
                </Link>
              ) : null}

              <PasswordDialog />

              <DropdownMenu>
                <DropdownMenuTrigger
                  aria-label="قائمة حساب المستخدم"
                  className="h-9 rounded-[var(--primitive-radius-lg)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-1.5 text-sm text-[var(--color-text-primary)] transition-colors hover:border-[var(--color-border-control)] hover:bg-[var(--color-bg-subtle)] sm:px-2"
                >
                  <Avatar name={user?.full_name} size="sm" tone="brand" />
                  <span className="hidden max-w-[8.5rem] truncate text-xs font-semibold xl:inline">
                    {user?.full_name ?? "—"}
                  </span>
                  <ChevronDown
                    className="hidden h-3.5 w-3.5 shrink-0 text-[var(--color-text-muted)] sm:inline"
                    aria-hidden="true"
                  />
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-64">
                  <div className="space-y-1.5 px-2.5 py-2">
                    <div className="flex min-w-0 items-center gap-2.5">
                      <Avatar name={user?.full_name} size="sm" tone="brand" />
                      <div className="min-w-0 flex-1">
                        <p className="m-0 truncate text-sm font-semibold text-[var(--color-text-primary)]">
                          {user?.full_name ?? "—"}
                        </p>
                        <p
                          dir="ltr"
                          title={user?.email ?? undefined}
                          className="m-0 truncate text-right font-mono text-xs text-[var(--color-text-muted)]"
                        >
                          {user?.email ?? ""}
                        </p>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 pt-1">
                      <Badge variant="brand" dot>
                        {roleLabel}
                      </Badge>
                      {isSupervisor && assignedBranchCount === 0 ? (
                        <Badge variant="warning" dot>
                          بلا فروع مسندة
                        </Badge>
                      ) : branchSummaryText ? (
                        <Badge variant="neutral">{branchSummaryText}</Badge>
                      ) : null}
                    </div>
                  </div>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    tone="destructive"
                    disabled={isLoggingOut}
                    onClick={handleLogout}
                  >
                    <LogOut className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{isLoggingOut ? "جارٍ الخروج..." : "تسجيل الخروج"}</span>
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          </div>
        </header>

        <main
          id="main-content"
          tabIndex={-1}
          className="mx-auto w-full max-w-[var(--comp-layout-max-width)] flex-1 px-4 py-6 outline-none sm:px-6"
        >
          {import.meta.env.BASE_URL === "/demo/" && (
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-[var(--primitive-radius-lg)] border border-[var(--color-border-brand)] bg-[var(--color-bg-brand-subtle)] px-3.5 py-2 text-xs">
              <span>وضع المعاينة · التعديلات مؤقتة ولا تؤثر على البيانات الحية</span>
              <a href="/" className="font-semibold text-[var(--color-text-brand)] underline">
                العودة إلى المنصة المتصلة
              </a>
            </div>
          )}
          <Outlet key={identityScopeKey} />
        </main>
      </div>
    </div>
  );
}
