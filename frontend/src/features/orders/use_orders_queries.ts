import { keepPreviousData, useQuery } from "@tanstack/react-query";
import type { OrderSummaryQueryParams } from "@/api/api_client";
import type { OrdersListQuery } from "@/api/api_types";
import { use_api_client } from "@/app/api_client_context";
import { orders_query_keys } from "@/features/orders/orders_query_keys";

/**
 * Supporting read-only query for authorized restaurant branches (`GET /api/v1/branches`).
 * Includes active and inactive branches so historical orders remain filterable & attributable.
 */
export function use_branches_query(enabled = true) {
  const apiClient = use_api_client();
  return useQuery({
    queryKey: orders_query_keys.branches(),
    queryFn: ({ signal }) => apiClient.list_branches({ signal }),
    staleTime: 60_000,
    enabled,
  });
}

/**
 * Supporting read-only query for active delivery partner integrations
 * (`GET /api/v1/integrations/active`), providing `source_code` filter options.
 */
export function use_active_integrations_query(enabled = true) {
  const apiClient = use_api_client();
  return useQuery({
    queryKey: orders_query_keys.active_integrations(),
    queryFn: ({ signal }) => apiClient.list_active_integrations({ signal }),
    staleTime: 60_000,
    enabled,
  });
}

/**
 * Full-dataset read-only order KPIs, status/partner breakdown, and trend series
 * (`GET /api/v1/orders/summary`).
 */
export function use_orders_summary_query(
  query: OrderSummaryQueryParams = {},
  enabled = true,
  refetchInterval: number | false = false,
) {
  const apiClient = use_api_client();
  return useQuery({
    queryKey: orders_query_keys.summary(query as Record<string, unknown>),
    queryFn: ({ signal }) => apiClient.get_order_summary!(query, { signal }),
    placeholderData: keepPreviousData,
    refetchInterval,
    enabled: enabled && Boolean(apiClient.get_order_summary),
  });
}

/**
 * Paginated canonical orders read-only query (`GET /api/v1/orders`).
 */
export function use_orders_list_query(query: OrdersListQuery, enabled = true, refetchInterval: number | false = false) {
  const apiClient = use_api_client();
  return useQuery({
    queryKey: orders_query_keys.list(query as Record<string, unknown>),
    queryFn: ({ signal }) => apiClient.list_orders(query, { signal }),
    placeholderData: keepPreviousData,
    refetchInterval,
    enabled,
  });
}

/**
 * Single canonical order detail read-only query (`GET /api/v1/orders/{order_id}`).
 */
export function use_order_detail_query(orderId: string, enabled = true, refetchInterval: number | false = false) {
  const apiClient = use_api_client();
  return useQuery({
    queryKey: orders_query_keys.detail(orderId),
    queryFn: ({ signal }) => apiClient.get_order_detail(orderId, { signal }),
    refetchInterval,
    enabled: enabled && orderId.trim() !== "",
  });
}

/**
 * Chronological append-only status history query (`GET /api/v1/orders/{order_id}/history`).
 */
export function use_order_history_query(orderId: string, enabled = true) {
  const apiClient = use_api_client();
  return useQuery({
    queryKey: orders_query_keys.history(orderId),
    queryFn: ({ signal }) => apiClient.get_order_history(orderId, { signal }),
    enabled: enabled && orderId.trim() !== "",
  });
}
