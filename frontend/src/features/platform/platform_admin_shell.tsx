import {
  Activity,
  Building2,
  Layers,
  Network,
  ShieldCheck,
} from "lucide-react";
import { useRef } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { OrduraLogo } from "@/components/brand/ordura_logo";
import { ThemeToggle } from "@/components/brand/theme_toggle";
import { AccountMenu } from "@/components/layout/account_menu";
import { ActiveMarker } from "@/components/layout/active_marker";
import { use_auth } from "@/features/auth/auth_context";
import { get_identity_scope_key } from "@/features/auth/role_utils";
import { cn } from "@/lib/cn";
import { use_page_motion } from "@/lib/use_page_motion";

const PLATFORM_NAV_ITEMS = [
  { to: "/platform", labelAr: "نظرة عامة", icon: Layers, end: true },
  { to: "/platform/restaurants", labelAr: "المطاعم والفروع", icon: Building2, end: false },
  { to: "/platform/apps", labelAr: "تطبيقات التوصيل", icon: Network, end: false },
  { to: "/platform/audit", labelAr: "سجل الأمان", icon: ShieldCheck, end: false },
  { to: "/platform/health", labelAr: "صحة النظام", icon: Activity, end: false },
] as const;

/**
 * **ORDURA Platform Admin** Shell (`data-product="admin"` — Navy #0B2E3B Rail + Teal #14B8A6).
 * Strictly accessible to `PLATFORM_SUPER_ADMIN` only and never calls restaurant APIs.
 */
export function PlatformAdminShell() {
  const { user } = use_auth();
  const mainRef = useRef<HTMLElement>(null);
  use_page_motion(mainRef);
  const identityScopeKey = get_identity_scope_key(user);

  return (
    <div
      dir="rtl"
      data-product="admin"
      className="flex min-h-screen flex-col bg-[var(--color-bg-canvas)] lg:grid lg:grid-cols-[14.5rem_minmax(0,1fr)] overflow-x-clip"
    >
      <a
        href="#platform-main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:start-2 focus:z-[var(--primitive-z-modal)] focus:rounded-[var(--primitive-radius-sm)] focus:bg-[var(--color-action-primary)] focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-[var(--color-action-primary-fg)]"
      >
        الانتقال إلى محتوى إدارة المنصة
      </a>

      {/* Enterprise Dark Rail (converts cleanly to horizontal bar below lg) */}
      <aside
        aria-label="تنقل إدارة المنصة"
        className="flex flex-col border-b border-[var(--color-rail-border)] bg-[var(--color-rail-bg)] text-[var(--color-rail-fg)] lg:sticky lg:top-0 lg:h-screen lg:border-b-0 lg:border-e"
      >
        <div className="flex h-[3.5rem] shrink-0 items-center justify-between gap-2.5 border-b border-[var(--color-rail-border)] px-4">
          <div className="flex items-center gap-2.5 min-w-0">
            <OrduraLogo variant="app-mark" size="md" product="admin" decorative />
            <div className="min-w-0 leading-tight">
              <p className="ltr-isolate m-0 truncate font-sans text-sm font-bold tracking-[0.06em] text-[var(--color-rail-fg)]">
                ORDURA
              </p>
              <p className="m-0 truncate text-xs font-semibold text-[var(--color-rail-subtitle-admin)]">
                إدارة المنصة
              </p>
            </div>
          </div>
        </div>

        <nav
          aria-label="أقسام بوابة إدارة المنصة"
          className="relative isolate grid grid-cols-3 gap-1 px-2 py-2 sm:flex sm:flex-wrap sm:px-3 lg:flex-1 lg:flex-col lg:flex-nowrap lg:gap-2 lg:overflow-y-auto lg:py-4"
        >
          {PLATFORM_NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  cn(
                    "inline-flex min-h-11 shrink-0 items-center gap-1 rounded-[var(--primitive-radius-lg)] px-1 py-2 text-xs font-medium max-sm:flex-col max-sm:text-center sm:gap-2.5 sm:whitespace-nowrap sm:px-3 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--primitive-teal-400)] lg:text-sm",
                    isActive
                      ? "font-semibold text-[var(--primitive-navy-950)]"
                      : "text-[var(--color-rail-muted)] hover:bg-[var(--color-rail-surface)] hover:text-[var(--color-rail-fg)]",
                  )
                }
              >
                <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{item.labelAr}</span>
              </NavLink>
            );
          })}
          <ActiveMarker
            id="platform"
            className="rounded-[var(--primitive-radius-lg)] bg-[var(--ordura-primary-500)]"
          />
        </nav>
      </aside>

      {/* Main Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-[var(--primitive-z-sticky)] flex h-[3.5rem] items-center justify-between gap-3 border-b border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-4 sm:px-6">
          <div className="flex min-w-0 items-center gap-2.5">
            <span className="truncate text-sm font-bold text-[var(--color-text-primary)]">
              إدارة منصة أوردورا
            </span>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            <ThemeToggle />
            <AccountMenu />
          </div>
        </header>

        <main
          ref={mainRef}
          id="platform-main"
          tabIndex={-1}
          className="mx-auto w-full max-w-[var(--comp-layout-max-width)] flex-1 px-4 py-6 outline-none sm:px-6"
        >
          <Outlet key={identityScopeKey} />
        </main>
      </div>
    </div>
  );
}
