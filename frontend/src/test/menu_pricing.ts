import { vi } from "vitest";
import type { MockApiClient } from "@/mocks/mock_api_client";

/** Lets the menu of the mock restaurant answer the pricing endpoints, as the API does for every dish. */
export function price_the_menu(client: MockApiClient): void {
  const priced = async () =>
    (await client.list_catalog_items({ page: 1, page_size: 100 })).items.map((item) => ({
      ...item,
      base_price: "1500.000",
      currency: "YER",
      is_available: true,
      is_popular: false,
      catalog_version: 1,
      modifiers: [],
      partner_prices: [],
    }));
  vi.spyOn(client, "list_items_pricing").mockImplementation(async () => priced() as never);
  vi.spyOn(client, "update_item_pricing").mockImplementation(
    async (id) => (await priced()).find((item) => item.id === id) as never,
  );
}
