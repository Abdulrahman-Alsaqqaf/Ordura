import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { use_api_client } from "@/app/api_client_context";
import { use_auth } from "@/features/auth/auth_context";
import { catalog_query_keys } from "@/features/catalog/catalog_query_keys";
import { count_ar, ITEM_FORMS } from "@/lib/plural_ar";

/** Dishes on the menu that a delivery app does not know yet, grouped by app. Silent when nothing is missing. */
export function UnmappedItemsNotice() {
  const { user } = use_auth();
  const client = use_api_client();
  const health = useQuery({
    // Under the mappings key, so creating a link refreshes it.
    queryKey: [...catalog_query_keys.mappings_root(), "unmapped", user?.tenant_id, user?.id],
    queryFn: ({ signal }) => client.get_catalog_mapping_health!(undefined, { signal }),
    enabled: Boolean(user?.tenant_id) && Boolean(client.get_catalog_mapping_health),
    retry: false,
  });
  const missing = health.data?.channels.filter((c) => c.unmapped_items_count > 0) ?? [];
  if (!missing.length) return null;
  return (
    <section
      data-testid="unmapped-items"
      className="rounded-[var(--comp-card-radius)] border border-[var(--color-status-warning-border)] bg-[var(--comp-card-bg)] p-4 text-sm"
    >
      <h2 className="m-0 mb-2 text-base font-bold">أصناف لم تُربط بعد</h2>
      <ul className="m-0 list-none space-y-1.5 p-0">
        {missing.map((c) => (
          <li key={`${c.branch_id}-${c.partner_integration_id}`}>
            <Link
              to={`/catalog/mappings?integration_id=${encodeURIComponent(c.partner_integration_id)}`}
              className="font-semibold text-[var(--color-text-brand)] underline underline-offset-4"
            >
              {`${c.partner_name}: ${count_ar(c.unmapped_items_count, ITEM_FORMS)}`}
            </Link>{" "}
            <span className="text-[var(--color-text-secondary)]">{c.unmapped_items.map((i) => i.name).join("، ")}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
