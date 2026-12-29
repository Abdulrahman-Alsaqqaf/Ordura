import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type {
  ApproveSettlementRequest,
  CancelSettlementRequest,
  CreateSettlementRequest,
  EligibleOrdersPreviewQuery,
  RecordSettlementPaymentRequest,
  SettlementsListQuery,
  SettlementSummaryDTO,
} from "@/api/settlement_types";
import { use_api_client } from "@/app/api_client_context";
import { use_auth } from "@/features/auth/auth_context";
import { get_identity_scope_key } from "@/features/auth/role_utils";

export const settlements_query_keys = {
  all: (scopeKey: string) => ["settlements", scopeKey] as const,
  list: (scopeKey: string, query: SettlementsListQuery) =>
    ["settlements", scopeKey, "list", query] as const,
  detail: (scopeKey: string, settlementId: string) =>
    ["settlements", scopeKey, "detail", settlementId] as const,
  eligible: (scopeKey: string, query: EligibleOrdersPreviewQuery) =>
    ["settlements", scopeKey, "eligible", query] as const,
};

export function use_settlements_list_query(query: SettlementsListQuery, enabled = true) {
  const apiClient = use_api_client();
  const { user } = use_auth();
  const scopeKey = get_identity_scope_key(user);
  return useQuery({
    queryKey: settlements_query_keys.list(scopeKey, query),
    queryFn: ({ signal }) => apiClient.list_settlements(query, { signal }),
    enabled: enabled && !!user,
    retry: false,
  });
}

export function use_settlement_detail_query(settlementId: string, enabled = true) {
  const apiClient = use_api_client();
  const { user } = use_auth();
  const scopeKey = get_identity_scope_key(user);
  return useQuery({
    queryKey: settlements_query_keys.detail(scopeKey, settlementId),
    queryFn: ({ signal }) => apiClient.get_settlement_detail(settlementId, { signal }),
    enabled: enabled && !!user && settlementId.length > 0,
    retry: false,
  });
}

export function use_eligible_settlement_orders_query(
  query: EligibleOrdersPreviewQuery | null,
  enabled = false,
) {
  const apiClient = use_api_client();
  const { user } = use_auth();
  const scopeKey = get_identity_scope_key(user);
  return useQuery({
    queryKey: query
      ? settlements_query_keys.eligible(scopeKey, query)
      : ["settlements", scopeKey, "eligible", "none"],
    queryFn: ({ signal }) => apiClient.preview_eligible_settlement_orders(query!, { signal }),
    enabled: enabled && !!user && !!query,
    retry: false,
  });
}

export function use_settlement_mutations() {
  const apiClient = use_api_client();
  const queryClient = useQueryClient();
  const { user } = use_auth();
  const scopeKey = get_identity_scope_key(user);

  const invalidateAll = (settlementId?: string) => {
    void queryClient.invalidateQueries({ queryKey: settlements_query_keys.all(scopeKey) });
    if (settlementId) {
      void queryClient.invalidateQueries({
        queryKey: settlements_query_keys.detail(scopeKey, settlementId),
      });
    }
  };

  const createMutation = useMutation({
    mutationFn: (payload: CreateSettlementRequest) => apiClient.create_settlement(payload),
    onSuccess: (res) => {
      queryClient.setQueryData(
        settlements_query_keys.detail(scopeKey, res.settlement.id),
        res.settlement,
      );
      invalidateAll(res.settlement.id);
    },
    onError: () => invalidateAll(),
  });

  const approveMutation = useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: ApproveSettlementRequest }) =>
      apiClient.approve_settlement(id, payload),
    onSuccess: (res) => {
      queryClient.setQueryData(
        settlements_query_keys.detail(scopeKey, res.settlement.id),
        res.settlement,
      );
      invalidateAll(res.settlement.id);
    },
    onError: (_err, vars) => invalidateAll(vars.id),
  });

  const paymentMutation = useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: RecordSettlementPaymentRequest }) =>
      apiClient.record_settlement_payment(id, payload),
    onSuccess: (res) => {
      queryClient.setQueryData(
        settlements_query_keys.detail(scopeKey, res.settlement.id),
        res.settlement,
      );
      invalidateAll(res.settlement.id);
    },
    onError: (_err, vars) => invalidateAll(vars.id),
  });

  const cancelMutation = useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: CancelSettlementRequest }) =>
      apiClient.cancel_settlement(id, payload),
    onSuccess: (res) => {
      queryClient.setQueryData(
        settlements_query_keys.detail(scopeKey, res.settlement.id),
        res.settlement,
      );
      invalidateAll(res.settlement.id);
    },
    onError: (_err, vars) => invalidateAll(vars.id),
  });

  return { createMutation, approveMutation, paymentMutation, cancelMutation };
}

import { receivables } from "./settlement_constants";

export function use_receivables(branch_id: string, integration_id: string) {
  const api = use_api_client();
  const { user } = use_auth();
  return useQuery({
    queryKey: ["settlements", get_identity_scope_key(user), "balances", branch_id, integration_id],
    enabled: user?.role === "RESTAURANT_ADMIN",
    retry: false,
    refetchInterval: 60000,
    queryFn: async ({ signal }) => {
      const rows = new Map<string, SettlementSummaryDTO>();
      for (let page = 1; ; page++) {
        const result = await api.list_settlements({
          page, page_size: 100,
          ...(branch_id && { branch_id }),
          ...(integration_id && { integration_id }),
        }, { signal });
        for (const row of result.items) rows.set(row.id, row);
        if (page >= result.total_pages) {
          if (rows.size !== result.total) throw new Error("Incomplete settlement list");
          return receivables([...rows.values()]);
        }
      }
    },
  });
}
