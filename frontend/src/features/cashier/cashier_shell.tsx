import { Maximize, Minimize, ArrowRight, BellRing, Clock, ListOrdered, LogOut, PackageX, Tags, Wallet } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, NavLink, Outlet } from "react-router-dom";
import { OrduraLogo } from "@/components/brand/ordura_logo";
import { RestaurantLogoBadge } from "@/components/brand/restaurant_logo_badge";
import { ThemeToggle } from "@/components/brand/theme_toggle";
import { PasswordDialog } from "@/features/auth/password_dialog";
import { use_auth } from "@/features/auth/auth_context";
import { get_identity_scope_key, get_role_label_ar } from "@/features/auth/role_utils";
import { CashierAvailabilityDrawer } from "@/features/cashier/cashier_availability_drawer";
import { use_my_permissions_query } from "@/features/cashier/use_order_ops_queries";
import { OutboundSyncHealthBanner } from "@/features/catalog/outbound_sync_health_banner";
import { cn } from "@/lib/cn";
import { format_time_only_ar } from "@/lib/format_datetime";

const CASHIER_TABS = [
  { to: "/cashier", labelAr: "الطلبات", icon: ListOrdered, end: true },
  { to: "/cashier/exceptions", icon: BellRing, labelAr: "الملغاة والتنبيهات", end: false },
  { to: "/cashier/settlements", icon: Wallet, labelAr: "المستحقات", end: false },
] as const;

const CLOCK_REFRESH_MS = 15_000;

function FullscreenButton() {
  const [active, setActive] = useState(Boolean(document.fullscreenElement));
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const update = () => setActive(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", update);
    return () => document.removeEventListener("fullscreenchange", update);
  }, []);

  if (!document.fullscreenEnabled) return null;
  const label = active ? "إنهاء ملء الشاشة" : "ملء الشاشة";
  const Icon = active ? Minimize : Maximize;
  return (
    <>
      <button
        type="button"
        aria-label={label}
        title={label}
        className="hidden size-11 cursor-pointer items-center justify-center rounded-lg hover:bg-[var(--color-rail-hover)] sm:inline-flex"
        onClick={async () => {
          setFailed(false);
          try {
            if (document.fullscreenElement) await document.exitFullscreen();
            else await document.documentElement.requestFullscreen();
          } catch {
            setFailed(true);
          }
        }}
      >
        <Icon aria-hidden="true" className="size-4" />
      </button>
      {failed && <span role="alert" className="text-xs">تعذّر تغيير وضع الشاشة</span>}
    </>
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
  const { user, logout, isLoggingOut } = use_auth();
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
      <header className="sticky top-0 z-[var(--primitive-z-sticky)] border-b border-[var(--color-rail-border)] shadow-[var(--elevation-raised)] bg-[var(--color-rail-bg)] text-[var(--color-rail-fg)]">
        <div className="flex min-h-[3.5rem] flex-wrap items-center justify-between gap-x-2 gap-y-2 px-2 py-1.5 min-[380px]:gap-x-4 min-[380px]:px-4 sm:px-5 xl:py-0">
          <div className="flex flex-1 xl:flex-none items-center gap-2.5 min-w-0">
            <RestaurantLogoBadge name={user?.tenant_name} size="sm" className="max-[380px]:hidden" />
            <OrduraLogo variant="app-mark" size="md" product="cashier" className="hidden sm:inline-flex" decorative />
            <div className="min-w-0 leading-tight">
              <p className="m-0 truncate text-xs sm:text-sm font-bold text-[var(--color-rail-fg)]">
                {user?.tenant_name ?? "مطعم"}
              </p>
              <p className="m-0 truncate text-[11px] text-[var(--color-rail-muted)]">
                كاشير التوصيل · {get_role_label_ar(user?.role)}
              </p>
            </div>
          </div>

          <nav
            aria-label="أقسام كاشير التوصيل"
            className="order-last flex w-full items-center gap-1 overflow-x-auto xl:order-none xl:w-auto"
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
                      ? "border-transparent bg-[var(--primitive-orange-400)] text-[var(--primitive-navy-950)]"
                      : "border-transparent hover:bg-[var(--color-rail-hover)] text-[var(--color-rail-muted)] hover:text-[var(--color-rail-fg)]",
                  )
                }
              >
                <tab.icon className="hidden size-4 shrink-0 sm:block" aria-hidden="true" />
                {tab.labelAr}
              </NavLink>
            ))}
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

            <PasswordDialog />
            <ThemeToggle surface="rail" />

            <button
              type="button"
              onClick={() => void logout()}
              disabled={isLoggingOut}
              aria-label="تسجيل الخروج"
              className="inline-flex min-h-11 min-w-11 justify-center items-center gap-1.5 rounded-lg px-2.5 text-sm font-medium text-[var(--color-rail-fg)] transition-colors hover:bg-[var(--color-rail-hover)] disabled:opacity-50 cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="hidden md:inline">خروج</span>
            </button>
          </div>
        </div>
      </header>

      <main id="cashier-main" tabIndex={-1} className="flex min-h-0 flex-1 flex-col outline-none lg:overflow-y-auto">
        <OutboundSyncHealthBanner compact />
        {import.meta.env.BASE_URL === "/demo/" && (
          <a href="/" className="mb-3 block text-sm underline">العودة إلى المنصة الرئيسية</a>
        )}
        <Outlet key={identityScopeKey} />
      </main>

      {/* Mandatory POS separation note */}
      <p
        role="note"
        className="m-0 border-t border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-4 py-1.5 text-center text-xs text-[var(--color-text-secondary)]"
      >
        هنا طلبات تطبيقات التوصيل فقط. طلبات الصالة تبقى في نظام المطعم.
      </p>

      {canManageInventory ? (
        <CashierAvailabilityDrawer
          open={availabilityOpen}
          onOpenChange={setAvailabilityOpen}
        />
      ) : null}
    </div>
  );
}
