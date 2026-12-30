/**
 * Leaf React Query key factory for Canonical Orders (`F4.5-B7-MIN-1`).
 * Kept isolated from `index.ts` and `use_orders_queries.ts` to prevent barrel circular imports.
 */
export const orders_query_keys = {
  all: ["orders"] as const,
  branches: () => ["branches"] as const,
  active_integrations: () => ["integrations", "active"] as const,
  list: (filters?: Record<string, unknown>) =>
    [...orders_query_keys.all, "list", filters ?? {}] as const,
  summary: (filters?: Record<string, unknown>) =>
    [...orders_query_keys.all, "summary", filters ?? {}] as const,
  detail: (orderId: string) => [...orders_query_keys.all, "detail", orderId] as const,
  history: (orderId: string) => [...orders_query_keys.all, "history", orderId] as const,
} as const;
