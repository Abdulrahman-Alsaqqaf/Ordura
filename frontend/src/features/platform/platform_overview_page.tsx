import { CheckCircle2, TriangleAlert } from "lucide-react";
import { Link } from "react-router-dom";
import { PasswordResetRequests } from "@/features/auth/password_reset_requests";
import { PlatformSection, PLATFORM_CARD } from "./platform_section";
import { restaurant_issues } from "./platform_attention";
import { use_platform_overview } from "./use_platform_queries";

/** Landing page of `PLATFORM_SUPER_ADMIN`: size of the network and the restaurants that need work. */
export function PlatformOverviewPage() {
  const query = use_platform_overview();
  return (
    <PlatformSection
      title="نظرة عامة على المنصة"
      description="المطاعم المشتركة في أوردورا وجاهزيتها لاستقبال الطلبات."
      query={query}
    >
      {({ restaurants }) => {
        const apps = new Set(restaurants.flatMap((r) => r.apps.filter((a) => a.is_active).map((a) => a.source_code)));
        const users = restaurants.reduce(
          (sum, r) => sum + Object.values(r.active_users_by_role).reduce((a, b) => a + b, 0),
          0,
        );
        const attention = restaurants
          .map((restaurant) => ({ restaurant, issues: restaurant_issues(restaurant) }))
          .filter(({ issues }) => issues.length > 0);
        const figures = [
          { label: "المطاعم", value: restaurants.length, to: "/platform/restaurants" },
          { label: "الفروع", value: restaurants.reduce((sum, r) => sum + r.branches.length, 0), to: "/platform/restaurants" },
          { label: "تطبيقات التوصيل", value: apps.size, to: "/platform/apps" },
          { label: "المستخدمون النشطون", value: users, to: "/platform/restaurants" },
        ];
        return (
          <>
            <ul className="m-0 grid list-none grid-cols-2 gap-px overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-border)] p-0 lg:grid-cols-4">
              {figures.map((figure) => (
                <li key={figure.label}>
                  <Link to={figure.to} className="block bg-[var(--comp-card-bg)] p-4 transition-colors hover:bg-[var(--color-bg-canvas)] sm:p-5">
                    <span className="block text-sm text-[var(--color-text-secondary)]">{figure.label}</span>
                    <span className="mt-1 block text-3xl font-bold tabular-nums text-[var(--color-text-primary)]">
                      {figure.value.toLocaleString("en-US")}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
            <PasswordResetRequests />
            <section className={PLATFORM_CARD} aria-labelledby="platform-attention">
              <h2 id="platform-attention" className="m-0 text-base font-bold text-[var(--color-text-primary)]">
                مطاعم تحتاج إلى متابعة
              </h2>
              {attention.length === 0 ? (
                <p className="m-0 mt-3 flex items-center gap-2 text-sm text-[var(--color-text-secondary)]">
                  <CheckCircle2 className="h-4 w-4 text-[var(--color-status-success-fg)]" aria-hidden="true" />
                  كل المطاعم مربوطة ولديها فرع يعمل ومدير وكاشير.
                </p>
              ) : (
                <ul className="m-0 mt-3 list-none divide-y divide-[var(--color-border-subtle)] p-0">
                  {attention.map(({ restaurant, issues }) => (
                    <li key={restaurant.id} className="flex items-start gap-2.5 py-3">
                      <TriangleAlert
                        className="mt-0.5 h-4 w-4 shrink-0 text-[var(--color-status-warning-fg)]"
                        aria-hidden="true"
                      />
                      <div>
                        <p className="m-0 text-sm font-semibold text-[var(--color-text-primary)]">{restaurant.name}</p>
                        <p className="m-0 mt-0.5 text-sm text-[var(--color-text-secondary)]">{issues.join("، ")}</p>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <p className="m-0 text-sm text-[var(--color-text-secondary)]">
              طلبات المطاعم ومبيعاتها خاصة بكل مطعم ولا تظهر لإدارة المنصة.
            </p>
          </>
        );
      }}
    </PlatformSection>
  );
}
