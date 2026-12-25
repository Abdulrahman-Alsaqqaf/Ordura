/**
 * Leaf React Query key factory for Canonical Catalog & Partner Mappings (`F4.5-B7-MIN-1`).
 * Kept isolated from `index.ts` and `use_catalog_queries.ts` to prevent barrel circular imports.
 */
export const catalog_query_keys = {
  all: ["catalog"] as const,
  items_root: () => [...catalog_query_keys.all, "items"] as const,
  items: (filters?: Record<string, unknown>) =>
    [...catalog_query_keys.all, "items", filters ?? {}] as const,
  item_detail: (menuItemId: string) =>
    [...catalog_query_keys.all, "items", "detail", menuItemId] as const,
  stores_root: () => [...catalog_query_keys.all, "stores"] as const,
  stores: (filters?: Record<string, unknown>) =>
    [...catalog_query_keys.all, "stores", filters ?? {}] as const,
  mappings_root: () => [...catalog_query_keys.all, "mappings"] as const,
  mappings: (filters?: Record<string, unknown>) =>
    [...catalog_query_keys.all, "mappings", filters ?? {}] as const,
} as const;
