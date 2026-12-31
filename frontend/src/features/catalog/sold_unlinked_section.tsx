import { AlertCircle, Plus } from "lucide-react";
import { useState } from "react";
import type { TrustedStoreDTO, UnlinkedOrderItemDTO } from "@/api/api_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { link_error_ar, use_link_item } from "@/features/catalog/item_links";
import { format_money } from "@/lib/format_money";
import { count_ar, ITEM_FORMS, ORDER_FORMS } from "@/lib/plural_ar";

export interface MenuChoice {
  readonly id: string;
  readonly name: string;
  readonly hasPrice: boolean;
}

export interface SoldUnlinkedSectionProps {
  readonly rows: readonly UnlinkedOrderItemDTO[];
  readonly menu: readonly MenuChoice[];
  readonly stores: readonly TrustedStoreDTO[];
  readonly canWrite: boolean;
  readonly onAddToMenu: (row: UnlinkedOrderItemDTO) => void;
  readonly onLinked: (message: string) => void;
}

const row_key = (row: UnlinkedOrderItemDTO) =>
  [row.integration_id, row.branch_id, row.external_item_id ?? row.item_name].join(":");

function SoldRow({ row, menu, stores, canWrite, onAddToMenu, onLinked }: Omit<SoldUnlinkedSectionProps, "rows"> & { readonly row: UnlinkedOrderItemDTO }) {
  const link = use_link_item();
  const [picked, setPicked] = useState(row.suggested_menu_item_id ?? "");
  const [error, setError] = useState<string | null>(null);
  const store = stores.find(
    (s) => s.integration_id === row.integration_id && s.external_store_id === row.external_store_id,
  );
  const item = menu.find((entry) => entry.id === picked);

  const submit = async () => {
    if (!item || !store) return;
    setError(null);
    try {
      await link.mutateAsync({
        itemId: item.id,
        stores: [store],
        appItemId: row.external_item_id ?? null,
        appItemName: row.item_name,
        sendToApp: item.hasPrice && Boolean(row.external_item_id),
      });
      onLinked(`رُبط «${row.item_name}» في ${row.partner_name} بصنف «${item.name}». الطلبات القادمة ستُحسب عليه.`);
    } catch (reason) {
      setError(link_error_ar(reason));
    }
  };

  return (
    <li className="grid gap-3 px-4 py-3.5 md:grid-cols-[minmax(0,1fr)_auto] md:items-center">
      <div className="flex min-w-0 items-center gap-3">
        <PartnerMonogram code={row.source_code} />
        <div className="min-w-0">
          <p className="m-0 font-bold break-words text-[var(--color-text-primary)]">{row.item_name}</p>
          <p className="m-0 text-xs leading-relaxed text-[var(--color-text-secondary)]">
            {`${count_ar(row.orders_count, ORDER_FORMS)} من ${row.partner_name}، بسعر ${format_money(row.unit_price, { currency: "YER" })}`}
            {row.external_item_id ? `، ورقمه في التطبيق ${row.external_item_id}` : ""}
          </p>
        </div>
      </div>
      {canWrite && store ? (
        <div className="flex flex-wrap items-center gap-2">
          <Select
            aria-label={`الصنف المقابل لـ ${row.item_name}`}
            wrapperClassName="min-w-0 flex-1 md:w-56 md:flex-none"
            value={picked}
            disabled={link.isPending}
            onChange={(event) => setPicked(event.target.value)}
          >
            <option value="">أي صنف في قائمتك؟</option>
            {menu.map((entry) => (
              <option key={entry.id} value={entry.id}>
                {entry.name}
              </option>
            ))}
          </Select>
          <Button size="sm" disabled={!item} isLoading={link.isPending} onClick={() => void submit()}>
            اربط
          </Button>
          <Button size="sm" variant="ghost" disabled={link.isPending} onClick={() => onAddToMenu(row)}>
            <Plus className="size-4" aria-hidden="true" />
            صنف جديد
          </Button>
        </div>
      ) : null}
      {error ? (
        <p role="alert" className="m-0 flex items-start gap-2 text-sm text-[var(--color-status-danger-fg)] md:col-span-2">
          <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          {error}
        </p>
      ) : null}
    </li>
  );
}

/** What the apps sold that the menu does not know. Silent when there is nothing to link. */
export function SoldUnlinkedSection({ rows, ...rest }: SoldUnlinkedSectionProps) {
  if (!rows.length) return null;
  return (
    <section
      aria-labelledby="sold-unlinked-title"
      className="animate-ordura-panel rounded-[var(--comp-card-radius)] border border-[var(--color-status-warning-border)] bg-[var(--comp-card-bg)]"
    >
      <div className="border-b border-[var(--color-border-subtle)] px-4 py-3">
        <h2 id="sold-unlinked-title" className="m-0 text-base font-bold">
          {`أصناف وصلت في طلباتك ولم تُربط بقائمتك: ${count_ar(rows.length, ITEM_FORMS)}`}
        </h2>
        <p className="m-0 mt-0.5 text-sm text-[var(--color-text-secondary)]">
          مبيعاتها لا تدخل في التوقعات والأداء حتى تربطها. الطلبات السابقة تبقى كما وصلت.
        </p>
      </div>
      <ul className="m-0 list-none divide-y divide-[var(--color-border-subtle)] p-0">
        {rows.map((row) => (
          <SoldRow key={row_key(row)} row={row} {...rest} />
        ))}
      </ul>
    </section>
  );
}
