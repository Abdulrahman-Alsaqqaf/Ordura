import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type {
  OrderOpsQueueQuery,
  OrderTransitionRequest,
} from "@/api/order_ops_types";
import { use_api_client } from "@/app/api_client_context";
import { use_auth } from "@/features/auth/auth_context";
import { get_identity_scope_key } from "@/features/auth/role_utils";

export const ORDER_OPS_POLL_INTERVAL_MS = 5_000;

export const order_ops_query_keys = {
  all: (scopeKey: string) => ["order-ops", scopeKey] as const,
  queue: (scopeKey: string, query: OrderOpsQueueQuery) =>
    ["order-ops", scopeKey, "queue", query] as const,
  detail: (scopeKey: string, orderId: string) =>
    ["order-ops", scopeKey, "detail", orderId] as const,
  permissions: (scopeKey: string, branchId?: string) =>
    ["permissions", scopeKey, "me", branchId ?? "tenant"] as const,
};

export function use_my_permissions_query(branchId?: string, enabled = true) {
  const apiClient = use_api_client();
  const { user } = use_auth();
  const scopeKey = get_identity_scope_key(user);

  return useQuery({
    queryKey: order_ops_query_keys.permissions(scopeKey, branchId),
    queryFn: ({ signal }) => apiClient.get_my_permissions(branchId, { signal }),
    enabled: enabled && !!user,
    staleTime: 15_000,
    retry: false,
  });
}

export function use_order_ops_queue_query(
  query: OrderOpsQueueQuery,
  options: { enabled?: boolean; refetchIntervalMs?: number | false } = {},
) {
  const apiClient = use_api_client();
  const { user } = use_auth();
  const scopeKey = get_identity_scope_key(user);
  const { enabled = true, refetchIntervalMs = ORDER_OPS_POLL_INTERVAL_MS } = options;

  return useQuery({
    queryKey: order_ops_query_keys.queue(scopeKey, query),
    queryFn: ({ signal }) => apiClient.list_order_ops_queue(query, { signal }),
    enabled: enabled && !!user,
    refetchInterval: refetchIntervalMs,
    refetchIntervalInBackground: false,
    retry: false,
  });
}

export function use_order_ops_detail_query(orderId: string, enabled = true) {
  const apiClient = use_api_client();
  const { user } = use_auth();
  const scopeKey = get_identity_scope_key(user);

  return useQuery({
    queryKey: order_ops_query_keys.detail(scopeKey, orderId),
    queryFn: ({ signal }) => apiClient.get_order_ops_detail(orderId, { signal }),
    enabled: enabled && !!user && orderId.length > 0,
    retry: false,
  });
}

export interface TransitionOrderOpsVariables {
  readonly orderId: string;
  readonly payload: OrderTransitionRequest;
}

export function use_order_ops_transition_mutation() {
  const apiClient = use_api_client();
  const queryClient = use_query_client_safe();
  const { user } = use_auth();
  const scopeKey = get_identity_scope_key(user);

  return useMutation({
    mutationFn: ({ orderId, payload }: TransitionOrderOpsVariables) =>
      apiClient.transition_order_ops(orderId, payload),
    onSuccess: (response, variables) => {
      queryClient.setQueryData(
        order_ops_query_keys.detail(scopeKey, variables.orderId),
        (prev: unknown) => {
          if (!prev || typeof prev !== "object") {
            return prev;
          }
          const prevDetail = prev as { events?: unknown[] };
          const prevEvents = Array.isArray(prevDetail.events)
            ? (prevDetail.events as Array<{ id?: string }>)
            : [];
          const nextEvents =
            response.event &&
            !response.idempotent_replay &&
            !prevEvents.some((ev) => ev.id === response.event?.id)
              ? [...prevEvents, response.event]
              : prevEvents;
          return {
            ...response.state,
            events: nextEvents,
          };
        },
      );
      void queryClient.invalidateQueries({
        queryKey: order_ops_query_keys.all(scopeKey),
      });
    },
    onError: (_error, variables) => {
      // Refresh both queue & detail immediately so 409 version conflicts sync to live state.
      void queryClient.invalidateQueries({
        queryKey: order_ops_query_keys.detail(scopeKey, variables.orderId),
      });
      void queryClient.invalidateQueries({
        queryKey: order_ops_query_keys.all(scopeKey),
      });
    },
  });
}

function use_query_client_safe() {
  return useQueryClient();
}
