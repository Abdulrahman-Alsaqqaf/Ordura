import type { PlatformRestaurantDTO } from "@/api/api_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { Badge } from "@/components/ui/badge";
import { PlatformSection, PLATFORM_CARD } from "./platform_section";
import { use_platform_overview } from "./use_platform_queries";

/** The same links seen from the delivery app: which restaurants it serves, and which it does not. */
function group_by_app(restaurants: readonly PlatformRestaurantDTO[]) {
  const apps = new Map<string, { name: string; restaurants: { id: string; name: string; active: boolean }[] }>();
  for (const restaurant of restaurants) {
    for (const app of restaurant.apps) {
      const entry = apps.get(app.source_code) ?? { name: app.source_name, restaurants: [] };
      entry.restaurants.push({ id: restaurant.id, name: restaurant.name, active: app.is_active });
      apps.set(app.source_code, entry);
    }
  }
  return [...apps.entries()];
}

export function PlatformAppsPage() {
  const query = use_platform_overview();
  return (
    <PlatformSection title="تطبيقات التوصيل" description="المطاعم المربوطة بكل تطبيق توصيل." query={query}>
      {({ restaurants }) => {
        const apps = group_by_app(restaurants);
        if (apps.length === 0) {
          return <p className="m-0 text-sm text-[var(--color-text-secondary)]">لا يوجد تطبيق مربوط بعد.</p>;
        }
        return (
          <ul className="m-0 grid list-none gap-4 p-0 md:grid-cols-2">
            {apps.map(([code, app]) => {
              const missing = restaurants.filter((r) => !app.restaurants.some((linked) => linked.id === r.id));
              return (
                <li key={code} className={`${PLATFORM_CARD} grid content-start gap-4`}>
                  <div className="flex items-center gap-3">
                    <PartnerMonogram code={code} size="md" decorative />
                    <h2 className="m-0 min-w-0 flex-1 text-base font-bold text-[var(--color-text-primary)]">{app.name}</h2>
                    <span className="text-sm tabular-nums text-[var(--color-text-secondary)]">
                      {app.restaurants.filter((r) => r.active).length} من {restaurants.length} مطاعم
                    </span>
                  </div>
                  <ul className="m-0 list-none divide-y divide-[var(--color-border-subtle)] p-0">
                    {app.restaurants.map((restaurant) => (
                      <li key={restaurant.id} className="flex items-center justify-between gap-3 py-2 text-sm">
                        <span>{restaurant.name}</span>
                        <Badge variant={restaurant.active ? "success" : "warning"} dot>
                          {restaurant.active ? "متصل" : "موقوف"}
                        </Badge>
                      </li>
                    ))}
                  </ul>
                  {missing.length > 0 ? (
                    <p className="m-0 text-sm text-[var(--color-text-secondary)]">
                      غير مربوط به: {missing.map((r) => r.name).join("، ")}
                    </p>
                  ) : null}
                </li>
              );
            })}
          </ul>
        );
      }}
    </PlatformSection>
  );
}
