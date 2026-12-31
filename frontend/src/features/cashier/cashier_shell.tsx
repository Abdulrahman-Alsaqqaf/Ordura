import { ArrowRight, BellRing, Clock, ListOrdered, Maximize, Minimize, Moon, PackageX, Sun, Tags } from "lucide-react";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Link, NavLink, Outlet } from "react-router-dom";
import { OrduraLogo } from "@/components/brand/ordura_logo";
import { RestaurantLogoBadge } from "@/components/brand/restaurant_logo_badge";
import { AccountMenu } from "@/components/layout/account_menu";
import { ActiveMarker } from "@/components/layout/active_marker";
import { DropdownMenuItem } from "@/components/ui/dropdown_menu";
import { use_toast } from "@/components/ui/toast";
import { use_auth } from "@/features/auth/auth_context";
import { get_identity_scope_key, get_role_label_ar } from "@/features/auth/role_utils";
import { CashierAvailabilityDrawer } from "@/features/cashier/cashier_availability_drawer";
import { use_my_permissions_query } from "@/features/cashier/use_order_ops_queries";
import { OutboundSyncHealthBanner } from "@/features/catalog/outbound_sync_health_banner";
import { cn } from "@/lib/cn";
import { use_page_motion } from "@/lib/use_page_motion";
import { format_time_only_ar } from "@/lib/format_datetime";
import { use_theme } from "@/lib/theme_provider";

const CASHIER_TABS = [
  { to: "/cashier", labelAr: "الطلبات", icon: ListOrdered, end: true },
  { to: "/cashier/exceptions", icon: BellRing, labelAr: "الملغاة والتنبيهات", end: false },
] as const;

const CLOCK_REFRESH_MS = 15_000;

/** Set once per device, so it lives in the account menu and the bar keeps only order work. */
function ThemeOption() {
  const { resolvedTheme, set_theme } = use_theme();
  const isDark = resolvedTheme === "dark";
  const ThemeIcon = isDark ? Sun : Moon;

  return (
    <DropdownMenuItem className="min-h-11" onClick={() => set_theme(isDark ? "light" : "dark")}>
      <ThemeIcon className="size-4 shrink-0" aria-hidden="true" />
      <span>{isDark ? "الوضع الفاتح" : "الوضع الداكن"}</span>
    </DropdownMenuItem>
  );
}

function subscribe_to_fullscreen(onChange: () => void): () => void {
  document.addEventListener("fullscreenchange", onChange);
  return () => document.removeEventListener("fullscreenchange", onChange);
}

/** Hides the browser around the order board. Not shown where the browser cannot do it, such as iPhone Safari. */
function FullscreenButton() {
  const { push_toast } = use_toast();
  const isFullscreen = useSyncExternalStore(subscribe_to_fullscreen, () => Boolean(document.fullscreenElement));
  if (!document.fullscreenEnabled) return null;
  const Icon = isFullscreen ? Minimize : Maximize;
  const label = isFullscreen ? "إنهاء ملء الشاشة" : "ملء الشاشة";

  const toggle = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch {
      push_toast({ title: "تعذّر تغيير وضع الشاشة", tone: "error" });
    }
  };

  return (
    <button
      type="button"
      onClick={() => void toggle()}
      aria-label={label}
      title={label}
      className="inline-flex min-h-11 min-w-11 cursor-pointer items-center justify-center gap-1.5 rounded-lg px-2.5 text-sm font-medium whitespace-nowrap text-[var(--color-rail-fg)] transition-colors hover:bg-[var(--color-rail-hover)]"
    >
      <Icon className="size-4 text-[var(--primitive-orange-400)]" aria-hidden="true" />
      <span className="hidden lg:inline">{label}</span>
    </button>
  );
}

function CashierLiveClock() {
  const [nowIso, setNowIso] = useState(() => new Date().toISOString());

  useEffect(() => {
    const timer = window.setInterval(() => {
      setNowIso(new Date().toISOString());
    }, CLOCK_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <span
      data-testid="cashier-live-clock"
      aria-label="الوقت الحالي"
      className="hidden h-8 items-center gap-1.5 px-2 text-base font-semibold tabular-nums text-[var(--color-rail-fg)] sm:inline-flex"
    >
      <Clock className="h-3.5 w-3.5 text-[var(--color-rail-highlight)]" aria-hidden="true" />
      <span className="ltr-isolate">{format_time_only_ar(nowIso)}</span>
    </span>
  );
}

/**
 * **ORDURA Cashier** Shell (`data-product="cashier"` — Navy #0B2E3B Topbar + Orange #F97316).
 * Intentionally uses a full-width horizontal command bar (NO Restaurant sidebar) to maximize
 * workspace density for delivery-order reconciliation.
 *
 * Security & API Contract boundary (`ADR-007` / `ADR-008` / Migration 011):
 * - Accessed by authorized tenant roles (`RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`, `CASHIER`)
 *   reusing their real tenant/branch-scoped JWT with Backend dynamic permissions.
 * - Explicitly isolated from local walk-in POS sales.
 */
export function CashierShell() {
  const { user } = use_auth();
  const mainRef = useRef<HTMLElement>(null);
  use_page_motion(mainRef);
  const identityScopeKey = get_identity_scope_key(user);
  const [availabilityOpen, setAvailabilityOpen] = useState(false);
  const permsQuery = use_my_permissions_query(undefined);
  const canManageInventory =
    !permsQuery.isError &&
    Boolean(permsQuery.data?.effective_permissions.includes("catalog.manage_inventory"));

  return (
    <div
      dir="rtl"
      data-product="cashier"
      className="flex min-h-dvh flex-col overflow-x-clip bg-[var(--color-bg-canvas)] lg:h-dvh"
    >
      <a
        href="#cashier-main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:start-2 focus:z-[var(--primitive-z-modal)] focus:rounded-[var(--primitive-radius-sm)] focus:bg-[var(--color-action-primary)] focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-[var(--color-action-primary-fg)]"
      >
        الانتقال إلى مساحة كاشير التوصيل
      </a>

      {/* Navy #0B2E3B Horizontal Command Header with Orange #F97316 Accent */}
      <header style={{ viewTransitionName: "cashier-header" }} className="sticky top-0 z-[var(--primitive-z-sticky)] border-b border-[var(--color-rail-border)] shadow-[var(--elevation-raised)] bg-[var(--color-rail-bg)] text-[var(--color-rail-fg)]">
        <div className="flex min-h-[3.5rem] flex-wrap items-center justify-between gap-x-2 gap-y-2 px-2 py-1.5 min-[380px]:gap-x-4 min-[380px]:px-4 sm:px-5 xl:py-0">
          <div className="flex flex-1 xl:flex-none items-center gap-2.5 min-w-0">
            <RestaurantLogoBadge name={user?.tenant_name} size="sm" className="max-[380px]:hidden" />
            <div className="min-w-0 leading-tight">
              <p className="m-0 truncate text-xs sm:text-sm font-bold text-[var(--color-rail-fg)]">
                {user?.tenant_name ?? "مطعم"}
              </p>
              <p className="m-0 truncate text-[11px] text-[var(--color-rail-muted)]">
                كاشير التوصيل، {get_role_label_ar(user?.role)}
              </p>
            </div>
          </div>

          <nav
            aria-label="أقسام كاشير التوصيل"
            className="relative isolate order-last flex w-full items-center gap-1 overflow-x-auto xl:order-none xl:w-auto"
          >
            {CASHIER_TABS.map((tab) => (
              <NavLink
                key={tab.to}
                to={tab.to}
                end={tab.end}
                className={({ isActive }) =>
                  cn(
                    "inline-flex min-h-11 flex-1 items-center justify-center gap-2 rounded-lg xl:flex-none max-sm:whitespace-normal max-sm:px-1 max-sm:text-center sm:whitespace-nowrap border px-2.5 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--primitive-orange-400)] focus-visible:ring-inset sm:px-3 sm:text-sm",
                    isActive
                      ? "border-transparent text-[var(--primitive-navy-950)]"
                      : "border-transparent hover:bg-[var(--color-rail-hover)] text-[var(--color-rail-muted)] hover:text-[var(--color-rail-fg)]",
                  )
                }
              >
                <tab.icon className="hidden size-4 shrink-0 sm:block" aria-hidden="true" />
                {tab.labelAr}
              </NavLink>
            ))}
            <ActiveMarker id="cashier" className="rounded-lg bg-[var(--primitive-orange-400)]" />
          </nav>

          <div className="flex shrink-0 items-center gap-1 sm:gap-2">
            <CashierLiveClock />
            <FullscreenButton />

            {canManageInventory ? (
              <button
                type="button"
                onClick={() => setAvailabilityOpen(true)}
                aria-label="إيقاف سريع للأصناف"
                className="inline-flex min-h-11 min-w-11 justify-center items-center gap-1.5 rounded-lg px-2.5 text-sm font-medium text-[var(--color-rail-fg)] transition-colors hover:bg-[var(--color-rail-hover)] whitespace-nowrap cursor-pointer"
              >
                <PackageX className="size-4 text-[var(--primitive-orange-400)]" aria-hidden="true" />
                <span className="hidden lg:inline">توفر الأصناف</span>
              </button>
            ) : null}

            {user?.role === "CASHIER" ? (
              <Link
                to="/catalog/pricing"
                aria-label="التوفر والأسعار"
                className="inline-flex min-h-11 min-w-11 justify-center items-center gap-1.5 rounded-lg px-2.5 text-sm font-medium text-[var(--color-rail-fg)] transition-colors hover:bg-[var(--color-rail-hover)] whitespace-nowrap"
              >
                <Tags className="size-4" aria-hidden="true" />
                <span className="hidden sm:inline">التوفر والأسعار</span>
              </Link>
            ) : (
              <Link
                to="/orders"
                aria-label="إدارة المطعم"
                className="inline-flex min-h-11 min-w-11 justify-center items-center gap-1.5 rounded-lg px-2.5 text-sm font-medium text-[var(--color-rail-fg)] transition-colors hover:bg-[var(--color-rail-hover)] whitespace-nowrap"
              >
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="hidden sm:inline">إدارة المطعم</span>
              </Link>
            )}

            <AccountMenu surface="rail">
              <ThemeOption />
            </AccountMenu>
          </div>
        </div>
      </header>

      <main ref={mainRef} id="cashier-main" tabIndex={-1} className="flex min-h-0 flex-1 flex-col outline-none lg:overflow-y-auto">
        <OutboundSyncHealthBanner compact />
        {import.meta.env.BASE_URL === "/demo/" && (
          <a href="/" className="mb-3 block text-sm underline">العودة إلى المنصة الرئيسية</a>
        )}
        <Outlet key={identityScopeKey} />
      </main>

      {/* Mandatory POS separation note. The platform signs here, never beside the restaurant's own logo. */}
      <footer style={{ viewTransitionName: "cashier-footer" }} className="flex items-center justify-between gap-4 border-t border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-4 py-1.5 text-xs text-[var(--color-text-secondary)] sm:px-5">
        <p role="note" className="m-0">
          هنا طلبات تطبيقات التوصيل فقط. طلبات الصالة تبقى في نظام المطعم.
        </p>
        <span className="flex shrink-0 items-center gap-1.5">
          <OrduraLogo variant="app-mark" size="sm" product="cashier" decorative />
          <span className="ltr-isolate hidden font-sans font-semibold tracking-wider text-[var(--color-text-muted)] sm:inline">
            ORDURA
          </span>
        </span>
      </footer>

      {canManageInventory ? (
        <CashierAvailabilityDrawer
          open={availabilityOpen}
          onOpenChange={setAvailabilityOpen}
        />
      ) : null}
    </div>
  );
}
