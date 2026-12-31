/** Linking a dish to the delivery apps: one action from the manager's side, whatever it takes behind it. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { is_api_error } from "@/api/api_error";
import type { OrduraApiClient as ApiClient } from "@/api/api_client";
import type { PartnerMappingDTO, TrustedStoreDTO } from "@/api/api_types";
import { use_api_client } from "@/app/api_client_context";
import { catalog_query_keys } from "@/features/catalog/catalog_query_keys";
import { use_catalog_stores_query } from "@/features/catalog/use_catalog_queries";
import { s5_query_keys } from "@/features/catalog/use_catalog_s5_queries";
import { sync_query_keys } from "@/features/catalog/use_outbound_sync_queries";

/** One delivery app with the restaurant's active stores in it, one per branch. */
export interface DeliveryApp {
  readonly integrationId: string;
  readonly code: string;
  readonly name: string;
  readonly stores: readonly TrustedStoreDTO[];
}

export function delivery_apps(stores: readonly TrustedStoreDTO[]): DeliveryApp[] {
  const apps = new Map<string, DeliveryApp>();
  for (const store of stores) {
    if (!store.is_active || !store.branch_is_active) continue;
    const app = apps.get(store.integration_id);
    apps.set(store.integration_id, {
      integrationId: store.integration_id,
      code: store.source_code,
      name: store.source_name,
      stores: [...(app?.stores ?? []), store],
    });
  }
  return [...apps.values()].sort((a, b) => a.name.localeCompare(b.name, "ar"));
}

export function use_delivery_apps(enabled = true) {
  const query = use_catalog_stores_query({}, enabled);
  return { ...query, apps: delivery_apps(query.data ?? []) };
}

const PAGE_SIZE = 100;
const MAX_PAGES = 20;

/** Every link of the restaurant, for a view that shows whole dishes instead of pages of links. */
export function use_all_links_query(enabled = true) {
  const api = use_api_client();
  return useQuery({
    queryKey: [...catalog_query_keys.mappings_root(), "all"],
    enabled,
    queryFn: async ({ signal }) => {
      const links: PartnerMappingDTO[] = [];
      for (let page = 1; page <= MAX_PAGES; page += 1) {
        const result = await api.list_partner_mappings({ page, page_size: PAGE_SIZE }, { signal });
        links.push(...result.items);
        if (page >= result.total_pages) break;
      }
      return links;
    },
  });
}

/** Dishes the apps sold that the menu does not know. Optional: without it the page still works. */
export function use_unlinked_order_items_query(enabled = true) {
  const api = use_api_client();
  return useQuery({
    queryKey: [...catalog_query_keys.mappings_root(), "sold-unlinked"],
    enabled: enabled && Boolean(api.list_unlinked_order_items),
    queryFn: ({ signal }) => api.list_unlinked_order_items!({ signal }),
    retry: false,
  });
}

export interface LinkRequest {
  readonly itemId: string;
  readonly stores: readonly TrustedStoreDTO[];
  /** The dish's number in the app. Null when the app sends names only. */
  readonly appItemId: string | null;
  readonly appItemName: string;
}

/** A reason the manager can act on, already in their words. */
export class LinkError extends Error {}

async function link_in_store(api: ApiClient, request: LinkRequest, store: TrustedStoreDTO): Promise<void> {
  const byNumber = request.appItemId !== null;
  try {
    await api.create_partner_mapping({
      integration_id: store.integration_id,
      external_store_id: store.external_store_id,
      match_method: byNumber ? "EXTERNAL_ID" : "NORMALIZED_NAME",
      external_item_id: byNumber ? request.appItemId : null,
      raw_item_name: byNumber ? null : request.appItemName,
      menu_item_id: request.itemId,
      is_active: true,
    });
    return;
  } catch (error) {
    if (!is_api_error(error) || error.status !== 409 || !byNumber) throw error;
  }
  // The number already has a row in this store: a stopped link is taken over, a working one is not.
  const existing = await api.list_partner_mappings({
    integration_id: store.integration_id,
    external_store_id: store.external_store_id,
    match_method: "EXTERNAL_ID",
    page: 1,
    page_size: PAGE_SIZE,
  });
  const row = existing.items.find((link) => link.external_item_id === request.appItemId);
  if (!row) {
    throw new LinkError(`تعذّر الربط في ${store.source_name}. تأكد من أن الفرع مفعّل ثم أعد المحاولة.`);
  }
  const sameItem = row.menu_item_id === request.itemId;
  if (row.is_active && !sameItem) {
    throw new LinkError(
      `الرقم ${request.appItemId} في ${store.source_name} مربوط بصنف «${row.menu_item_name_ar}». اكتب رقمًا آخر.`,
    );
  }
  if (!sameItem) await api.update_partner_mapping(row.id, { menu_item_id: request.itemId });
  if (!row.is_active) await api.update_partner_mapping(row.id, { is_active: true });
}

export function use_link_item() {
  const api = use_api_client();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ sendToApp, ...request }: LinkRequest & { readonly sendToApp: boolean }) => {
      for (const store of request.stores) await link_in_store(api, request, store);
      // Linking alone tells the app nothing: its price and availability go out with this.
      if (sendToApp) {
        // To every app that has the dish: a resend raises its version, and an app left out would
        // look outdated in the next comparison.
        const linked = await api.list_partner_mappings({
          menu_item_id: request.itemId,
          is_active: true,
          page: 1,
          page_size: PAGE_SIZE,
        });
        await api.resync_menu_item(request.itemId, {
          integration_ids: [...new Set(linked.items.map((link) => link.integration_id))],
        });
      }
    },
    onSettled: () =>
      Promise.all(
        [catalog_query_keys.mappings_root(), s5_query_keys.all, sync_query_keys.all].map((queryKey) =>
          queryClient.invalidateQueries({ queryKey }),
        ),
      ),
  });
}

export function link_error_ar(error: unknown): string {
  if (error instanceof LinkError) return error.message;
  if (is_api_error(error)) {
    if (error.status === 422) return "رقم الصنف غير صالح. اكتبه كما يظهر في التطبيق، بلا مسافات زائدة.";
    return error.userMessageAr;
  }
  return "تعذّر الربط الآن. أعد المحاولة بعد قليل.";
}

/** A code for a dish the manager did not number: from its English name, else a short random one. */
export function suggest_item_code(nameEn: string, random: () => number = Math.random): string {
  const fromName = nameEn
    .toUpperCase()
    .replace(/[^A-Z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 30);
  const suffix = Math.floor(random() * 36 ** 4)
    .toString(36)
    .toUpperCase()
    .padStart(4, "0");
  return `${fromName || "ITEM"}-${suffix}`;
}
