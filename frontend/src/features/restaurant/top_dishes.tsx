import { UtensilsCrossed } from "lucide-react";
import { Link } from "react-router-dom";
import type { ItemInsights } from "@/api/api_client";
import { DishPhoto } from "@/components/brand/dish_photo";
import { dish_photo_url } from "@/lib/restaurant_media";

const SHOWN = 5;
/** Smaller moves than this are ordinary noise between two months. */
const NOTABLE_CHANGE = 10;

function monthly_change(recent: number, prior: number): { readonly text: string; readonly tone: string } {
  const change = prior >= 10 ? Math.round(((recent - prior) / prior) * 100) : 0;
  if (Math.abs(change) < NOTABLE_CHANGE) return { text: "ثابت", tone: "text-[var(--color-text-secondary)]" };
  return change > 0
    ? { text: `زاد ${change}%`, tone: "text-[var(--color-status-success-fg)]" }
    : { text: `نقص ${-change}%`, tone: "text-[var(--color-status-danger-fg)]" };
}

/** The dishes that sold most in the last 30 days, and whether each is rising or falling. */
export function TopDishes({ items }: { readonly items: ItemInsights["items"] }) {
  const top = [...items].filter((item) => item.recent > 0).sort((a, b) => b.recent - a.recent).slice(0, SHOWN);
  if (top.length < 3) return null;
  return (
    <section
      aria-label="الأصناف الأكثر طلبًا"
      className="min-w-0 rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-4 sm:p-5"
    >
      <div className="mb-4 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 className="m-0 text-base font-bold text-[var(--color-text-primary)]">الأكثر طلبًا</h2>
        <p className="m-0 text-xs text-[var(--color-text-secondary)]">آخر 30 يومًا مقارنة بالـ30 يومًا قبلها</p>
      </div>
      <ol className="top-dishes m-0 list-none p-0">
        {top.map((item, index) => {
          const change = monthly_change(item.recent, item.prior);
          return (
            <li key={item.sku} style={{ animationDelay: `${index * 60}ms` }}>
              <Link to={`/catalog/items?search=${encodeURIComponent(item.name)}`} className="group block min-w-0">
                <span className="top-dish-photo">
                  {dish_photo_url(item.name) ? (
                    <DishPhoto name={item.name} className="h-full w-full rounded-none" />
                  ) : (
                    <UtensilsCrossed className="h-6 w-6 text-[var(--color-text-muted)]" aria-hidden="true" />
                  )}
                </span>
                <span className="mt-2.5 line-clamp-2 text-sm leading-snug font-semibold text-[var(--color-text-primary)] group-hover:underline">
                  {item.name}
                </span>
                <span className="mt-1 flex flex-wrap items-baseline gap-x-2 text-xs tabular-nums text-[var(--color-text-secondary)]">
                  {`بيع ${item.recent.toLocaleString("en-US")}`}
                  <span className={`font-semibold ${change.tone}`}>{change.text}</span>
                </span>
              </Link>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
