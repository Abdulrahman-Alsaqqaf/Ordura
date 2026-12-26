import { ArrowRight, Clock, LogOut, ReceiptText } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, NavLink, Outlet } from "react-router-dom";
import { OrduraLogo } from "@/components/brand/ordura_logo";
import { ThemeToggle } from "@/components/brand/theme_toggle";
import { use_auth } from "@/features/auth/auth_context";
import { get_identity_scope_key, get_role_label_ar } from "@/features/auth/role_utils";
import { cn } from "@/lib/cn";
import { format_time_only_ar } from "@/lib/format_datetime";

const CASHIER_TABS = [
  { to: "/cashier", labelAr: "الطلبات والتشغيل", end: true },
  { to: "/cashier/exceptions", labelAr: "الملغاة والتنبيهات", end: false },
  { to: "/cashier/settlements", labelAr: "التسويات المالية", end: false },
] as const;

const CLOCK_REFRESH_MS = 15_000;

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
      className="hidden h-8 items-center gap-1.5 rounded-[var(--primitive-radius-sm)] border border-[var(--color-rail-border)] bg-[var(--color-rail-surface)] px-2.5 text-xs font-medium tabular-nums text-[var(--color-rail-fg)] sm:inline-flex"
    >
      <Clock className="h-3.5 w-3.5 text-[var(--color-rail-highlight)]" aria-hidden="true" />
      <span className="ltr-isolate font-mono">{format_time_only_ar(nowIso)}</span>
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

  return (
    <div
      dir="rtl"
      data-product="cashier"
      className="flex min-h-screen flex-col bg-[var(--color-bg-canvas)] overflow-x-clip"
    >
      <a
        href="#cashier-main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:start-2 focus:z-[var(--primitive-z-modal)] focus:rounded-[var(--primitive-radius-sm)] focus:bg-[var(--color-action-primary)] focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-[var(--color-action-primary-fg)]"
      >
        الانتقال إلى مساحة كاشير التوصيل
      </a>

      {/* Navy #0B2E3B Horizontal Command Header with Orange #F97316 Accent */}
      <header className="sticky top-0 z-[var(--primitive-z-sticky)] border-b-2 border-[var(--primitive-orange-500)] bg-[var(--color-rail-bg)] text-[var(--color-rail-fg)]">
        <div className="flex min-h-[3.5rem] flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-1.5 sm:px-5 xl:py-0">
          <div className="flex items-center gap-3 min-w-0">
            <OrduraLogo variant="app-mark" size="md" product="cashier" decorative />
            <div className="min-w-0 leading-tight">
              <p className="ltr-isolate m-0 truncate font-sans text-sm font-bold tracking-[0.06em] text-[var(--color-rail-fg)]">
                ORDURA Cashier
              </p>
              <p className="m-0 truncate text-xs text-[var(--color-rail-muted)]">
                {user?.tenant_name ?? "مطعم"} · {get_role_label_ar(user?.role)}
              </p>
            </div>
          </div>

          <nav
            aria-label="أقسام كاشير التوصيل"
            className="flex items-center gap-1 overflow-x-auto"
          >
            {CASHIER_TABS.map((tab) => (
              <NavLink
                key={tab.to}
                to={tab.to}
                end={tab.end}
                className={({ isActive }) =>
                  cn(
                    "inline-flex min-h-[3rem] items-center whitespace-nowrap border-b-2 px-2.5 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--primitive-orange-400)] sm:min-h-[3.5rem] sm:px-3 sm:text-sm",
                    isActive
                      ? "border-[var(--primitive-orange-400)] text-[var(--color-rail-highlight)]"
                      : "border-transparent text-[var(--color-rail-muted)] hover:text-[var(--color-rail-fg)]",
                  )
                }
              >
                {tab.labelAr}
              </NavLink>
            ))}
          </nav>

          <div className="flex shrink-0 items-center gap-2">
            <CashierLiveClock />

            {user?.role === "CASHIER" ? (
              <Link
                to="/catalog/pricing"
                className="inline-flex h-8 items-center gap-1.5 rounded-[var(--primitive-radius-sm)] border border-[var(--color-rail-border)] bg-[var(--color-rail-surface)] px-2.5 text-xs font-medium text-[var(--color-rail-fg)] transition-colors hover:bg-[var(--color-rail-hover)] whitespace-nowrap"
              >
                <span className="hidden sm:inline">التوفر والأسعار</span>
              </Link>
            ) : (
              <Link
                to="/orders"
                className="inline-flex h-8 items-center gap-1.5 rounded-[var(--primitive-radius-sm)] border border-[var(--color-rail-border)] bg-[var(--color-rail-surface)] px-2.5 text-xs font-medium text-[var(--color-rail-fg)] transition-colors hover:bg-[var(--color-rail-hover)] whitespace-nowrap"
              >
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="hidden sm:inline">إدارة المطعم</span>
              </Link>
            )}

            <ThemeToggle surface="rail" />

            <button
              type="button"
              onClick={() => void logout()}
              disabled={isLoggingOut}
              aria-label="تسجيل الخروج"
              className="inline-flex h-8 items-center gap-1.5 rounded-[var(--primitive-radius-sm)] border border-[var(--color-rail-border)] bg-[var(--color-rail-surface)] px-2.5 text-xs font-medium text-[var(--color-rail-fg)] transition-colors hover:bg-[var(--color-rail-hover)] disabled:opacity-50 cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="hidden md:inline">خروج</span>
            </button>
          </div>
        </div>
      </header>

      {/* Mandatory POS Separation Strip */}
      <div
        role="note"
        className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--color-border-brand)] bg-[var(--color-bg-brand-subtle)] px-4 py-2 text-xs font-semibold text-[var(--color-text-brand)] sm:px-5"
      >
        <span className="inline-flex items-center gap-1.5">
          <ReceiptText className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          طلبات شركات التوصيل فقط — منفصل تماماً عن نظام نقاط البيع (POS) والمبيعات المحلية.
        </span>
        <span className="text-xs font-medium">
          وضع التشغيل والتسويات المالية · المزامنة الصادرة مع الشركاء غير مفعّلة هنا
        </span>
      </div>

      <main id="cashier-main" tabIndex={-1} className="flex flex-1 flex-col outline-none">
        <Outlet key={identityScopeKey} />
      </main>
    </div>
  );
}
