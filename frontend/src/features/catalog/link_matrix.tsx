import { Check, Link2 } from "lucide-react";
import { useMemo, useState } from "react";
import type { PartnerMappingDTO } from "@/api/api_types";
import type { MenuItemPricingDetailDTO } from "@/api/catalog_s5_types";
import { DishPhoto } from "@/components/brand/dish_photo";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { Button } from "@/components/ui/button";
import { SegmentedChoice } from "@/components/ui/segmented_choice";
import type { DeliveryApp } from "@/features/catalog/item_links";
import type { LinkTarget } from "@/features/catalog/link_item_dialog";
import { cn } from "@/lib/cn";
import { count_ar, ITEM_FORMS } from "@/lib/plural_ar";

export interface LinkMatrixProps {
  readonly items: readonly MenuItemPricingDetailDTO[];
  readonly apps: readonly DeliveryApp[];
  readonly links: readonly PartnerMappingDTO[];
  readonly canWrite: boolean;
  readonly onLink: (target: LinkTarget) => void;
}

const store_key = (integrationId: string, storeId: string) => `${integrationId}:${storeId}`;

export function link_target_item(item: MenuItemPricingDetailDTO): LinkTarget["item"] {
  return { id: item.id, name: item.canonical_name_ar, sku: item.internal_sku, hasPrice: Number(item.base_price) > 0 };
}

/** One row a dish, one column an app: a tick where it is sold, a button where it is missing. */
export function LinkMatrix({ items, apps, links, canWrite, onLink }: LinkMatrixProps) {
  const [onlyMissing, setOnlyMissing] = useState(false);
  const rows = useMemo(() => {
    const byItem = new Map<string, PartnerMappingDTO[]>();
    for (const link of links) {
      if (link.is_active) byItem.set(link.menu_item_id, [...(byItem.get(link.menu_item_id) ?? []), link]);
    }
    return items
      .filter((item) => item.is_active)
      .map((item) => {
        const linked = new Set(
          (byItem.get(item.id) ?? []).map((link) => store_key(link.integration_id, link.external_store_id)),
        );
        return {
          item,
          cells: apps.map((app) => ({
            app,
            missing: app.stores.filter((s) => !linked.has(store_key(s.integration_id, s.external_store_id))),
          })),
        };
      });
  }, [items, apps, links]);

  const incomplete = rows.filter((row) => row.cells.some((cell) => cell.missing.length));
  const shown = onlyMissing && incomplete.length ? incomplete : rows;

  return (
    <section
      aria-labelledby="link-matrix-title"
      className="rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--comp-card-bg)]"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--color-border-subtle)] px-4 py-3">
        <h2 id="link-matrix-title" className="m-0 text-base font-bold">
          {incomplete.length
            ? `غير مربوط في كل التطبيقات: ${count_ar(incomplete.length, ITEM_FORMS)} من ${rows.length}`
            : "كل أصنافك مربوطة في كل التطبيقات"}
        </h2>
        {incomplete.length ? (
          <SegmentedChoice
            label="الأصناف المعروضة"
            value={onlyMissing ? "missing" : "all"}
            options={[
              { value: "all", label: "الكل" },
              { value: "missing", label: "الناقصة" },
            ]}
            onChange={(value) => setOnlyMissing(value === "missing")}
          />
        ) : null}
      </div>
      <table className="w-full border-collapse text-sm max-md:block">
        <thead className="max-md:sr-only">
          <tr className="border-b border-[var(--color-border-subtle)] text-xs text-[var(--color-text-secondary)]">
            <th scope="col" className="px-4 py-2.5 text-start font-semibold">
              الصنف
            </th>
            {apps.map((app) => (
              <th key={app.integrationId} scope="col" className="w-48 px-4 py-2.5 text-start font-semibold">
                <span className="inline-flex items-center gap-2 text-sm text-[var(--color-text-primary)]">
                  <PartnerMonogram code={app.code} size="sm" />
                  {app.name}
                </span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-[var(--color-border-subtle)] max-md:block">
          {shown.map(({ item, cells }) => (
            <tr key={item.id} className="max-md:flex max-md:flex-wrap max-md:gap-x-4 max-md:gap-y-2 max-md:px-4 max-md:py-3">
              <th scope="row" className="px-4 py-2.5 text-start font-normal max-md:w-full max-md:p-0">
                <span className="flex items-center gap-3">
                  <DishPhoto name={item.canonical_name_ar} imageUrl={item.image_url} className="size-10" />
                  <span className="font-semibold break-words text-[var(--color-text-primary)]">{item.canonical_name_ar}</span>
                </span>
              </th>
              {cells.map(({ app, missing }) => (
                <td key={app.integrationId} className="px-4 py-2.5 max-md:flex max-md:items-center max-md:gap-2 max-md:p-0">
                  <span className="md:hidden">
                    <PartnerMonogram code={app.code} name={app.name} decorative={false} size="sm" className={cn(missing.length && "opacity-40 grayscale")} />
                  </span>
                  {missing.length === 0 ? (
                    <span className="inline-flex items-center gap-1.5 text-[var(--color-status-success-fg)]">
                      <Check className="size-4 animate-ordura-fade-in" aria-hidden="true" />
                      مربوط
                    </span>
                  ) : canWrite ? (
                    <Button
                      size="sm"
                      variant="outline"
                      aria-label={`اربط ${item.canonical_name_ar} في ${app.name}`}
                      onClick={() => onLink({ item: link_target_item(item), app, stores: missing })}
                    >
                      <Link2 className="size-4" aria-hidden="true" />
                      {missing.length < app.stores.length ? `اربط ${missing.length} من فروعه` : "اربط"}
                    </Button>
                  ) : (
                    <span className="text-[var(--color-status-warning-fg)]">غير مربوط</span>
                  )}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
