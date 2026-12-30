import { MapPin } from "lucide-react";
import { useState } from "react";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { RestaurantLogoBadge } from "@/components/brand/restaurant_logo_badge";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { get_role_label_ar } from "@/features/auth/role_utils";
import { PlatformSection, PLATFORM_CARD } from "./platform_section";
import { use_platform_overview } from "./use_platform_queries";

export function PlatformRestaurantsPage() {
  const query = use_platform_overview();
  const [search, setSearch] = useState("");
  const term = search.trim();
  return (
    <PlatformSection
      title="المطاعم والفروع"
      description="فروع كل مطعم وتطبيقات التوصيل المربوطة به وعدد مستخدميه."
      query={query}
    >
      {({ restaurants }) => {
        const shown = restaurants.filter(
          (r) => r.name.includes(term) || r.branches.some((b) => `${b.name} ${b.district ?? ""}`.includes(term)),
        );
        return (
          <>
            <Input
              type="search"
              aria-label="البحث عن مطعم أو فرع أو منطقة"
              placeholder="ابحث عن مطعم أو فرع أو منطقة"
              className="max-w-md"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
            {shown.length === 0 ? (
              <p className="m-0 text-sm text-[var(--color-text-secondary)]">لا يوجد مطعم يطابق البحث.</p>
            ) : (
              <ul className="m-0 grid list-none gap-4 p-0 md:grid-cols-2 xl:grid-cols-3">
                {shown.map((restaurant) => (
                  <li key={restaurant.id} className={`${PLATFORM_CARD} grid content-start gap-4`}>
                    <div className="flex items-center justify-between gap-3">
                      <RestaurantLogoBadge name={restaurant.name} size="lg" className="h-14 w-14" />
                      <h2 className="m-0 min-w-0 flex-1 text-base font-bold text-[var(--color-text-primary)]">
                        {restaurant.name}
                      </h2>
                      <Badge variant={restaurant.is_active ? "success" : "warning"} dot>
                        {restaurant.is_active ? "يعمل" : "موقوف"}
                      </Badge>
                    </div>
                    <ul className="m-0 grid list-none gap-2 p-0">
                      {restaurant.branches.map((branch) => (
                        <li key={branch.id} className="flex items-center gap-2 text-sm text-[var(--color-text-primary)]">
                          <MapPin className="h-4 w-4 shrink-0 text-[var(--color-text-secondary)]" aria-hidden="true" />
                          <span className="min-w-0 flex-1">
                            {branch.name}
                            {branch.district ? (
                              <span className="block text-xs text-[var(--color-text-secondary)]">{branch.district}</span>
                            ) : null}
                          </span>
                          {!branch.is_active ? <Badge variant="warning">موقوف</Badge> : null}
                        </li>
                      ))}
                    </ul>
                    <div className="flex flex-wrap gap-3">
                      {restaurant.apps.map((app) => (
                        <span key={app.source_code} className="inline-flex items-center gap-1.5 text-sm">
                          <PartnerMonogram code={app.source_code} size="sm" decorative />
                          {app.source_name}
                          {!app.is_active ? <Badge variant="warning">موقوف</Badge> : null}
                        </span>
                      ))}
                    </div>
                    <dl className="m-0 grid grid-cols-2 gap-x-4 gap-y-2 border-t border-[var(--color-border-subtle)] pt-3 text-sm">
                      {Object.entries(restaurant.active_users_by_role).map(([role, count]) => (
                        <div key={role} className="flex justify-between gap-2">
                          <dt className="text-[var(--color-text-secondary)]">{get_role_label_ar(role)}</dt>
                          <dd className="m-0 font-semibold tabular-nums">{count}</dd>
                        </div>
                      ))}
                    </dl>
                  </li>
                ))}
              </ul>
            )}
          </>
        );
      }}
    </PlatformSection>
  );
}
