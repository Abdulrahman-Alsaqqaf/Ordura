/**
 * Orders Feature Module Boundary (Read-Only Canonical Surface — API Contract v2.3.0).
 */
export const CANONICAL_ORDER_STATUSES = [
  "NEW",
  "PENDING_CONFIRMATION",
  "PREPARING",
  "READY",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
  "CANCELLED",
] as const;

export { orders_query_keys } from "./orders_query_keys";

export * from "./order_filters";
export * from "./order_labels";
export * from "./use_orders_queries";
