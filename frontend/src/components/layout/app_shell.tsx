import * as Dialog from "@radix-ui/react-dialog";
import {
  Activity,
  BarChart3,
  BookOpen,
  Building2,
  ChevronDown,
  ChevronLeft,
  ClipboardList,
  Inbox,
  LayoutDashboard,
  Link2,
  LogOut,
  Menu,
  PanelRightClose,
  PanelRightOpen,
  Percent,
  Radio,
  ReceiptText,
  Tag,
  TrendingUp,
  Users,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { use_runtime_env } from "@/app/api_client_context";
import { OrduraLogo } from "@/components/brand/ordura_logo";
import { ThemeToggle } from "@/components/brand/theme_toggle";
import { PasswordDialog } from "@/features/auth/password_dialog";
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
import { get_identity_scope_key, get_role_label_ar } from "@/features/auth/role_utils";
import { cn } from "@/lib/cn";

const SIDEBAR_COLLAPSED_STORAGE_KEY = "ordura_sidebar_collapsed";

interface ShellNavItem {
  readonly to: string;
  readonly labelAr: string;
  readonly icon: typeof ClipboardList;
  readonly isComingSoon?: boolean;
}

interface BreadcrumbEntry {
  readonly labelAr: string;
  readonly to?: string;
}

const DAILY_OPS_NAV_ITEMS: readonly ShellNavItem[] = [
  { to: "/dashboard", labelAr: "نظرة عامة", icon: LayoutDashboard },
  { to: "/actions", labelAr: "مركز القرار", icon: Inbox },
  { to: "/orders", labelAr: "الطلبات", icon: ClipboardList },
];

const MENU_PRICING_NAV_ITEMS: readonly ShellNavItem[] = [
  { to: "/catalog/items", labelAr: "الأصناف", icon: BookOpen },
  { to: "/catalog/pricing", labelAr: "الأسعار والهوامش", icon: Tag },
  { to: "/catalog/promotions", labelAr: "العروض", icon: Percent },
  { to: "/catalog/mappings", labelAr: "ربط الشركاء", icon: Link2 },
  { to: "/catalog/sync", labelAr: "حالة المزامنة", icon: Activity },
];

const REPORTS_FORECAST_NAV_ITEMS: readonly ShellNavItem[] = [
  { to: "/forecasting", labelAr: "التنبؤ بالطلب", icon: TrendingUp },
  { to: "/analytics", labelAr: "تحليل الأصناف", icon: BarChart3 },
];

const FINANCE_ADMIN_BASE_NAV_ITEMS: readonly ShellNavItem[] = [
  { to: "/branches", labelAr: "الفروع", icon: Building2 },
  { to: "/integrations", labelAr: "تطبيقات التوصيل", icon: Radio },
  { to: "/settings/users", labelAr: "المستخدمون والصلاحيات", icon: Users },
];

const FINANCE_ADMIN_WITH_SETTLEMENTS_NAV_ITEMS: readonly ShellNavItem[] = [
  { to: "/cashier/settlements", labelAr: "مستحقات التوصيل", icon: ReceiptText },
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

function resolve_route_breadcrumbs(pathname: string): readonly BreadcrumbEntry[] {
  if (pathname === "/dashboard") {
    return [{ labelAr: "التشغيل اليومي" }, { labelAr: "نظرة عامة" }];
  }
  if (pathname === "/actions") {
    return [{ labelAr: "التشغيل اليومي" }, { labelAr: "مركز القرار" }];
  }
  if (pathname === "/orders") {
    return [{ labelAr: "التشغيل اليومي" }, { labelAr: "الطلبات" }];
  }
  if (pathname.startsWith("/orders/")) {
    return [
      { labelAr: "التشغيل اليومي" },
      { labelAr: "الطلبات", to: "/orders" },
      { labelAr: "تفاصيل الطلب" },
    ];
  }
  if (pathname === "/catalog/items") {
    return [{ labelAr: "القائمة والأسعار" }, { labelAr: "الأصناف" }];
  }
  if (pathname.startsWith("/catalog/items/")) {
    return [
      { labelAr: "القائمة والأسعار" },
      { labelAr: "الأصناف", to: "/catalog/items" },
      { labelAr: "تفاصيل الصنف" },
    ];
  }
  if (pathname === "/catalog/pricing") {
    return [{ labelAr: "القائمة والأسعار" }, { labelAr: "الأسعار والهوامش" }];
  }
  if (pathname === "/catalog/promotions") {
    return [{ labelAr: "القائمة والأسعار" }, { labelAr: "العروض" }];
  }
  if (pathname === "/catalog/mappings") {
    return [{ labelAr: "القائمة والأسعار" }, { labelAr: "ربط الشركاء" }];
  }
  if (pathname === "/catalog/sync") {
    return [{ labelAr: "القائمة والأسعار" }, { labelAr: "حالة المزامنة" }];
  }
  if (pathname === "/forecasting") {
    return [{ labelAr: "التقارير والتوقعات" }, { labelAr: "التنبؤ بالطلب" }];
  }
  if (pathname === "/analytics") {
    return [{ labelAr: "التقارير والتوقعات" }, { labelAr: "تحليل الأصناف" }];
  }
  if (pathname === "/branches") {
    return [{ labelAr: "المالية والإدارة" }, { labelAr: "الفروع" }];
  }
  if (pathname === "/integrations") {
    return [{ labelAr: "المالية والإدارة" }, { labelAr: "تطبيقات التوصيل" }];
  }
  if (pathname === "/settings/users") {
    return [{ labelAr: "المالية والإدارة" }, { labelAr: "المستخدمون والصلاحيات" }];
  }
  return [{ labelAr: "إدارة المطعم" }];
}

/**
 * **ORDURA Restaurant** Shell (`data-product="restaurant"` — Primary Teal #0B6670 + Background #F4F7F9).
 * - Balanced editorial navigation with crisp 1px hairlines (zero heavy shadows).
 * - Single clear restaurant tenant name in the topbar (removes F5.6 3× duplication).
 * - Direct link to independent **ORDURA Cashier** horizontal workspace (`/cashier`).
 * - Preserves Radix Dialog mobile drawer focus trap and central `<Outlet key={identityScopeKey} />`.
 */
export function AppShell() {
  const env = use_runtime_env();
  const { user, logout, isLoggingOut } = use_auth();
  const location = useLocation();

  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(() =>
    read_sidebar_collapsed(),
  );
  const [closedNavGroups, setClosedNavGroups] = useState<Record<string, boolean>>({});
  const openMenuButtonRef = useRef<HTMLButtonElement | null>(null);
  const closeMenuButtonRef = useRef<HTMLButtonElement | null>(null);

  const identityScopeKey = get_identity_scope_key(user);
  const breadcrumbs = useMemo(
    () => resolve_route_breadcrumbs(location.pathname),
    [location.pathname],
  );
  const currentCrumbLabel = breadcrumbs[breadcrumbs.length - 1]?.labelAr ?? env.appTitle;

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
  const branchSummaryText = isSupervisor
    ? assignedBranchCount > 0
      ? `الفروع المسندة: ${assignedBranchCount}`
      : "لا توجد فروع مسندة حالياً"
    : null;

  const renderNavSection = (
    groupId: string,
    titleAr: string,
    items: readonly ShellNavItem[],
    isCompactRail: boolean,
  ) => {
    const isGroupClosed = !isCompactRail && Boolean(closedNavGroups[groupId]);

    return (
      <div className="space-y-1">
        {isCompactRail ? (
          <div role="separator" className="mx-2 my-2 h-px bg-[var(--color-border-subtle)]" />
        ) : (
          <button
            type="button"
            aria-expanded={!isGroupClosed}
            onClick={() =>
              setClosedNavGroups((prev) => ({
                ...prev,
                [groupId]: !prev[groupId],
              }))
            }
            className="flex w-full items-center justify-between rounded-[var(--primitive-radius-sm)] px-2.5 py-1.5 text-xs font-semibold text-[var(--color-text-muted)] transition-colors hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] cursor-pointer"
          >
            <span>{titleAr}</span>
            <ChevronDown
              className={cn(
                "h-3.5 w-3.5 shrink-0 motion-safe:transition-transform motion-safe:duration-[var(--primitive-duration-fast)]",
                isGroupClosed && "rotate-90",
              )}
              aria-hidden="true"
            />
          </button>
        )}
        {!isGroupClosed
          ? items.map((item) => {
              const Icon = item.icon;
              const navLink = (
                <NavLink
                  key={item.to}
                  to={item.to}
                  aria-label={isCompactRail ? item.labelAr : undefined}
                  className={({ isActive }) =>
                    cn(
                      "group relative flex items-center rounded-[var(--primitive-radius-lg)] text-sm font-medium transition-colors duration-[var(--primitive-duration-fast)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--color-bg-sidebar)]",
                      isCompactRail
                        ? "mx-auto h-9 w-9 justify-center"
                        : "min-h-10 pointer-coarse:min-h-11 justify-between gap-2 px-2.5 py-1.5",
                      isActive
                        ? "bg-[var(--color-action-primary)] text-[var(--color-action-primary-fg)] font-semibold"
                        : "text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)]",
                    )
                  }
                >
                  <span
                    className={cn(
                      "flex items-center",
                      isCompactRail ? "justify-center" : "gap-2.5 min-w-0",
                    )}
                  >
                    <Icon className="h-[1.0625rem] w-[1.0625rem] shrink-0" aria-hidden="true" />
                    {!isCompactRail ? <span className="truncate">{item.labelAr}</span> : null}
                  </span>
                  {!isCompactRail && item.isComingSoon ? (
                    <span className="text-xs">قريباً</span>
                  ) : null}
                </NavLink>
              );

              return isCompactRail ? (
                <div key={item.to} className="flex justify-center">
                  <Tooltip
                    side="end"
                    content={item.isComingSoon ? `${item.labelAr} (قريباً)` : item.labelAr}
                  >
                    {navLink}
                  </Tooltip>
                </div>
              ) : (
                navLink
              );
            })
          : null}
      </div>
    );
  };

  const renderSidebarContent = (isMobileDrawer: boolean) => {
    const isCompactRail = !isMobileDrawer && sidebarCollapsed;

    return (
      <div className="flex h-full flex-col">
        {/* Brand header — concise product label (tenant name lives cleanly in topbar) */}
        <div
          className={cn(
            "flex h-[var(--comp-layout-header-height)] shrink-0 items-center border-b border-[var(--color-border-subtle)]",
            isCompactRail ? "justify-center px-2" : "justify-between px-4",
          )}
        >
          <div
            className={cn(
              "flex items-center min-w-0",
              isCompactRail ? "justify-center" : "gap-2.5",
            )}
          >
            <OrduraLogo variant="app-mark" size="md" product="restaurant" decorative />
            {!isCompactRail ? (
              <div className="min-w-0">
                <p className="ltr-isolate m-0 truncate font-sans text-sm font-bold tracking-[0.07em] text-[var(--color-text-primary)]">
                  {env.appTitle}
                </p>
                <p className="m-0 truncate text-xs font-semibold text-[var(--color-text-brand)]">
                  إدارة المطعم
                </p>
              </div>
            ) : null}
          </div>

          {isMobileDrawer ? (
            <button
              ref={closeMenuButtonRef}
              type="button"
              onClick={() => setMobileMenuOpen(false)}
              aria-label="إغلاق القائمة الجانبية"
              className="inline-flex h-10 w-10 items-center justify-center rounded-[var(--primitive-radius-sm)] text-[var(--color-text-muted)] transition-colors hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] lg:hidden cursor-pointer"
            >
              <X className="h-5 w-5" aria-hidden="true" />
            </button>
          ) : null}
        </div>

        {/* Navigation links */}
        <nav
          aria-label={isMobileDrawer ? "التنقل الرئيسي للجوال" : "التنقل الرئيسي"}
          className={cn(
            "flex-1 py-4",
            isCompactRail ? "space-y-2 overflow-visible px-2" : "space-y-5 overflow-y-auto px-3",
          )}
        >
          {user?.role === "CASHIER" ? (
            renderNavSection(
              "operations",
              "العمليات والكتالوج",
              CASHIER_ACCESSIBLE_NAV_ITEMS,
              isCompactRail,
            )
          ) : (
            <>
              {renderNavSection("daily_ops", "التشغيل اليومي", DAILY_OPS_NAV_ITEMS, isCompactRail)}
              {renderNavSection(
                "menu_pricing",
                "القائمة والأسعار",
                MENU_PRICING_NAV_ITEMS,
                isCompactRail,
              )}
              {renderNavSection(
                "reports_forecast",
                "التقارير والتوقعات",
                REPORTS_FORECAST_NAV_ITEMS,
                isCompactRail,
              )}
              {renderNavSection(
                "finance_admin",
                "المالية والإدارة",
                user?.role === "RESTAURANT_ADMIN"
                  ? FINANCE_ADMIN_WITH_SETTLEMENTS_NAV_ITEMS
                  : FINANCE_ADMIN_BASE_NAV_ITEMS,
                isCompactRail,
              )}
            </>
          )}
        </nav>

        {/* Product Switcher to Independent Cashier Workspace + Collapse Toggle */}
        <div
          className={cn(
            "shrink-0 border-t border-[var(--color-border-subtle)]",
            isCompactRail ? "space-y-2 p-2" : "space-y-2.5 p-3",
          )}
        >
          {isCompactRail ? (
            <div className="flex justify-center">
              <Tooltip side="end" content="واجهة كاشير التوصيل">
                <Link
                  to="/cashier"
                  aria-label="الانتقال إلى واجهة كاشير التوصيل"
                  className="inline-flex h-9 w-9 items-center justify-center rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-accent)] bg-[var(--color-bg-accent-subtle)] text-[var(--color-text-accent)] transition-colors hover:border-[var(--primitive-orange-500)]"
                >
                  <ReceiptText className="h-4 w-4" aria-hidden="true" />
                </Link>
              </Tooltip>
            </div>
          ) : (
            <Link
              to="/cashier"
              className="flex items-center justify-between gap-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-accent)] bg-[var(--color-bg-accent-subtle)] px-3 py-2 text-xs font-semibold text-[var(--color-text-accent)] transition-colors hover:border-[var(--primitive-orange-500)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)]"
            >
              <span className="flex items-center gap-2 min-w-0">
                <ReceiptText className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span className="truncate">كاشير التوصيل</span>
              </span>
              <ChevronLeft className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            </Link>
          )}

          {!isMobileDrawer ? (
            <Tooltip side="end" disabled={!isCompactRail} content="توسيع القائمة الجانبية">
              <button
                type="button"
                onClick={toggleSidebarCollapsed}
                aria-expanded={!isCompactRail}
                aria-label={isCompactRail ? "توسيع القائمة الجانبية" : "طي القائمة الجانبية"}
                className={cn(
                  "flex h-9 items-center rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-xs font-medium text-[var(--color-text-secondary)] transition-colors duration-[var(--primitive-duration-fast)] hover:border-[var(--color-border-control)] hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] cursor-pointer",
                  isCompactRail ? "mx-auto w-9 justify-center px-0" : "w-full justify-between px-3",
                )}
              >
                {isCompactRail ? (
                  <PanelRightOpen className="h-4 w-4 shrink-0" aria-hidden="true" />
                ) : (
                  <>
                    <span>طي القائمة الجانبية</span>
                    <PanelRightClose className="h-4 w-4 shrink-0" aria-hidden="true" />
                  </>
                )}
              </button>
            </Tooltip>
          ) : null}
        </div>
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
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:start-3 focus:z-[var(--primitive-z-modal)] focus:rounded-[var(--primitive-radius-sm)] focus:bg-[var(--color-action-primary)] focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-[var(--color-action-primary-fg)] focus:outline-none focus:ring-2 focus:ring-[var(--color-focus-ring)]"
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

      {/* Mobile Drawer — Radix Dialog for Focus Trap, Escape & Background Isolation */}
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
              روابط التنقل الرئيسية لعمليات المطعم والكتالوج الموحد.
            </Dialog.Description>
            {renderSidebarContent(true)}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>

      {/* Main Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-[var(--primitive-z-sticky)] border-b border-[var(--color-border-default)] bg-[var(--color-bg-surface)]">
          <div className="flex h-[var(--comp-layout-header-height)] items-center justify-between gap-2 px-3 sm:gap-3 sm:px-6">
            <div className="flex min-w-0 items-center gap-2.5 sm:gap-3">
              <button
                ref={openMenuButtonRef}
                type="button"
                onClick={() => setMobileMenuOpen(true)}
                aria-label="فتح القائمة الجانبية"
                aria-expanded={mobileMenuOpen}
                aria-controls="mobile-nav-drawer"
                className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-control)] bg-[var(--color-bg-surface)] text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-bg-subtle)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] lg:hidden cursor-pointer"
              >
                <Menu className="h-5 w-5" aria-hidden="true" />
              </button>

              <div className="flex min-w-0 flex-col">
                <div className="flex items-center gap-2 min-w-0">
                  <span className="truncate text-sm font-bold text-[var(--color-text-primary)] sm:hidden">
                    {currentCrumbLabel}
                  </span>
                  <span className="hidden truncate text-sm font-bold text-[var(--color-text-primary)] sm:inline">
                    {user?.tenant_name ?? env.appTitle}
                  </span>
                  {isSupervisor && assignedBranchCount === 0 ? (
                    <Badge variant="warning" dot>
                      بلا فروع مسندة
                    </Badge>
                  ) : null}
                </div>

                <nav
                  aria-label="مسار التنقل"
                  className="hidden items-center gap-1 text-xs text-[var(--color-text-muted)] sm:flex"
                >
                  {breadcrumbs.map((crumb, index) => {
                    const isLast = index === breadcrumbs.length - 1;
                    return (
                      <span
                        key={`${crumb.labelAr}-${index}`}
                        className="inline-flex items-center gap-1 min-w-0"
                      >
                        {index > 0 ? (
                          <ChevronLeft
                            className="h-3 w-3 shrink-0 text-[var(--color-text-muted)]"
                            aria-hidden="true"
                          />
                        ) : null}
                        {crumb.to && !isLast ? (
                          <Link
                            to={crumb.to}
                            className="truncate transition-colors hover:text-[var(--color-text-brand)]"
                          >
                            {crumb.labelAr}
                          </Link>
                        ) : (
                          <span
                            className={cn(
                              "truncate",
                              isLast ? "font-medium text-[var(--color-text-secondary)]" : undefined,
                            )}
                          >
                            {crumb.labelAr}
                          </span>
                        )}
                      </span>
                    );
                  })}
                </nav>
              </div>
            </div>

            <div className="flex shrink-0 items-center gap-2">
              <PasswordDialog />
              <ThemeToggle />

              <DropdownMenu>
                <DropdownMenuTrigger
                  aria-label="قائمة حساب المستخدم"
                  className="h-9 border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-1.5 text-sm text-[var(--color-text-primary)] transition-colors hover:border-[var(--color-border-control)] hover:bg-[var(--color-bg-subtle)] sm:px-2"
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
                    <div className="flex items-center gap-2.5 min-w-0">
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
          {/* Central identity-scope remount boundary for all tenant pages */}
          {import.meta.env.BASE_URL === "/demo/" && (
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-[var(--color-bg-brand-subtle)] px-3 py-1.5 text-xs">
              <span>وضع المعاينة · التعديلات مؤقتة ولا تؤثر على البيانات الحية</span>
              <a href="/" className="underline">العودة إلى المنصة المتصلة</a>
            </div>
          )}
          <Outlet key={identityScopeKey} />
        </main>
      </div>
    </div>
  );
}
