/** TanStack Query hooks & badge helpers for ORDURA S6 Outbound Catalog Synchronization. */

import { undelivered_updates } from "@/features/catalog/sync_summary";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { use_api_client } from "@/app/api_client_context";
import type { OutboundEntityType, OutboundSyncStatus } from "@/api/outbound_sync_types";

export const SYNC_STATUS_META: Readonly<
  Record<
    string,
    {
      readonly labelAr: string;
      readonly variant: "success" | "warning" | "danger" | "info" | "neutral" | "orange";
    }
  >
> = {
  SYNCED: { labelAr: "وصل", variant: "success" },
  PENDING: { labelAr: "في الطريق", variant: "info" },
  PROCESSING: { labelAr: "في الطريق", variant: "info" },
  RETRYING: { labelAr: "نعيد المحاولة", variant: "warning" },
  FAILED: { labelAr: "لم يصل", variant: "danger" },
  UNMAPPED: { labelAr: "غير مربوط", variant: "warning" },
  SUPERSEDED: { labelAr: "حلّ محله تعديل أحدث", variant: "neutral" },
  LOCAL_SAVED: { labelAr: "محفوظ هنا فقط", variant: "neutral" },
};

export const CIRCUIT_STATE_META: Readonly<
  Record<string, { readonly labelAr: string; readonly variant: "success" | "danger" | "warning" }>
> = {
  CLOSED: { labelAr: "متصل", variant: "success" },
  OPEN: { labelAr: "متوقف مؤقتاً", variant: "danger" },
  HALF_OPEN: { labelAr: "جارٍ اختبار الاتصال", variant: "warning" },
};

export const sync_query_keys = {
  all: ["s6-sync"] as const,
  events: (filters?: { integration_id?: string; sync_status?: string; entity_type?: string; limit?: number }) =>
    [...sync_query_keys.all, "events", filters ?? {}] as const,
  states: (entityId?: string) => [...sync_query_keys.all, "states", entityId ?? "all"] as const,
  breakers: () => [...sync_query_keys.all, "breakers"] as const,
  reconcileRuns: () => [...sync_query_keys.all, "reconcile-runs"] as const,
};

/** What the apps still miss. Reads the same updates as the sync page, so both give one number. */
export function use_undelivered_updates_query(refetchIntervalMs: number | false) {
  const query = use_sync_events_query({ limit: 200 }, { refetchIntervalMs });
  return { ...query, data: query.data ? undelivered_updates(query.data) : undefined };
}

export function use_sync_events_query(
  filters?: {
    integration_id?: string;
    sync_status?: OutboundSyncStatus | "";
    entity_type?: OutboundEntityType | "";
    limit?: number;
  },
  options?: {
    enabled?: boolean;
    refetchIntervalMs?: number | false;
  },
) {
  const api = use_api_client();
  const enabled = options?.enabled ?? true;
  const refetchIntervalMs = options?.refetchIntervalMs ?? 5_000;
  const clean = {
    ...(filters?.integration_id ? { integration_id: filters.integration_id } : {}),
    ...(filters?.sync_status ? { sync_status: filters.sync_status } : {}),
    ...(filters?.entity_type ? { entity_type: filters.entity_type } : {}),
    ...(filters?.limit ? { limit: filters.limit } : {}),
  };
  return useQuery({
    queryKey: sync_query_keys.events(clean),
    queryFn: ({ signal }) => api.list_sync_events(clean, { signal }),
    enabled,
    refetchInterval: enabled ? refetchIntervalMs : false,
    refetchIntervalInBackground: false,
  });
}

export function use_sync_states_query(entityId?: string, enabled = true) {
  const api = use_api_client();
  return useQuery({
    queryKey: sync_query_keys.states(entityId),
    queryFn: ({ signal }) =>
      api.list_sync_states(entityId ? { entity_id: entityId } : undefined, { signal }),
    enabled,
    refetchInterval: enabled ? 5_000 : false,
  });
}

export function use_circuit_breakers_query(options?: {
  enabled?: boolean;
  refetchIntervalMs?: number | false;
}) {
  const api = use_api_client();
  const enabled = options?.enabled ?? true;
  const refetchIntervalMs = options?.refetchIntervalMs ?? 5_000;
  return useQuery({
    queryKey: sync_query_keys.breakers(),
    queryFn: ({ signal }) => api.list_circuit_breakers({ signal }),
    enabled,
    refetchInterval: enabled ? refetchIntervalMs : false,
    refetchIntervalInBackground: false,
  });
}

export function use_reconciliation_runs_query() {
  const api = use_api_client();
  return useQuery({
    queryKey: sync_query_keys.reconcileRuns(),
    queryFn: ({ signal }) => api.list_reconciliation_runs({ signal }),
  });
}

export function use_sync_mutations() {
  const api = use_api_client();
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: sync_query_keys.all });
    void qc.invalidateQueries({ queryKey: ["s5"] });
  };
  return {
    retryEvent: useMutation({
      mutationFn: (eventId: string) => api.retry_sync_event(eventId),
      onSuccess: invalidate,
    }),
    resyncItem: useMutation({
      mutationFn: ({ menuItemId, integrationIds }: { menuItemId: string; integrationIds?: readonly string[] }) =>
        api.resync_menu_item(menuItemId, integrationIds ? { integration_ids: integrationIds } : {}),
      onSuccess: invalidate,
    }),
    runReconcile: useMutation({
      mutationFn: (integrationId?: string) =>
        api.run_sync_reconciliation(integrationId ? { integration_id: integrationId } : {}),
      onSuccess: invalidate,
    }),
  };
}
