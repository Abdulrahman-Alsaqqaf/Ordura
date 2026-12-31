import { Link2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import type { MenuItemDTO } from "@/api/api_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  use_all_links_query,
  use_delivery_apps,
  use_unlinked_order_items_query,
} from "@/features/catalog/item_links";
import { LinkItemDialog, type LinkTarget } from "@/features/catalog/link_item_dialog";
import { link_target_item } from "@/features/catalog/link_matrix";
import { use_items_pricing_query } from "@/features/catalog/use_catalog_s5_queries";
import { SYNC_STATUS_META } from "@/features/catalog/use_outbound_sync_queries";
import { format_money } from "@/lib/format_money";

/** What each delivery app shows for this dish: its price there, and whether the app has received it. */
export function ItemAppsSection({
  item,
  canWrite,
  onMessage,
}: {
  readonly item: MenuItemDTO;
  readonly canWrite: boolean;
  readonly onMessage: (message: string) => void;
}) {
  const pricing = use_items_pricing_query();
  const apps = use_delivery_apps();
  const links = use_all_links_query();
  const sold = use_unlinked_order_items_query(canWrite);
  const [target, setTarget] = useState<LinkTarget | null>(null);
  const price = pricing.data?.find((entry) => entry.id === item.id);

  if (pricing.isError || apps.isError || links.isError) return null;
  if (pricing.isPending || apps.isPending || links.isPending) return <Skeleton className="h-28 w-full" />;
  if (!price || !apps.apps.length) return null;

  const linkedStores = new Set(
    links.data
      .filter((link) => link.is_active && link.menu_item_id === item.id)
      .map((link) => `${link.integration_id}:${link.external_store_id}`),
  );

  return (
    <section aria-label="الصنف في التطبيقات" className="space-y-2">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="m-0 text-base font-bold">في التطبيقات</h2>
        <Link
          to="/catalog/pricing"
          className="text-sm font-semibold text-[var(--color-text-brand)] underline underline-offset-4"
        >
          تعديل السعر والتوفر
        </Link>
      </div>
      <ul className="m-0 grid list-none gap-3 p-0 sm:grid-cols-2 lg:grid-cols-3">
        {apps.apps.map((app) => {
          const missing = app.stores.filter((s) => !linkedStores.has(`${s.integration_id}:${s.external_store_id}`));
          const here = price.partner_prices.find((entry) => entry.integration_id === app.integrationId);
          const linked = missing.length === 0;
          const sync = here && here.sync_status !== "LOCAL_SAVED" ? SYNC_STATUS_META[here.sync_status] : undefined;
          return (
            <li
              key={app.integrationId}
              className="flex items-center gap-3 rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--comp-card-bg)] p-3.5"
            >
              <PartnerMonogram code={app.code} className={linked ? undefined : "opacity-40 grayscale"} />
              <div className="min-w-0 flex-1">
                <p className="m-0 text-sm font-bold">{app.name}</p>
                {linked ? (
                  <p className="m-0 text-sm tabular-nums text-[var(--color-text-secondary)]">
                    {format_money(here?.effective_price ?? price.base_price, { currency: price.currency })}
                  </p>
                ) : (
                  <p className="m-0 text-xs text-[var(--color-status-warning-fg)]">
                    {missing.length < app.stores.length ? `ناقص في ${missing.length} من فروعه` : "غير مربوط"}
                  </p>
                )}
              </div>
              {linked ? (
                sync ? (
                  <Badge variant={sync.variant} dot>
                    {sync.labelAr}
                  </Badge>
                ) : null
              ) : canWrite && item.is_active ? (
                <Button
                  size="sm"
                  aria-label={`اربط ${item.canonical_name_ar} في ${app.name}`}
                  onClick={() => setTarget({ item: link_target_item(price), app, stores: missing })}
                >
                  <Link2 className="size-4" aria-hidden="true" />
                  اربط
                </Button>
              ) : null}
            </li>
          );
        })}
      </ul>
      {canWrite ? (
        <LinkItemDialog
          target={target}
          soldUnlinked={sold.data ?? []}
          onClose={() => setTarget(null)}
          onLinked={onMessage}
        />
      ) : null}
    </section>
  );
}
