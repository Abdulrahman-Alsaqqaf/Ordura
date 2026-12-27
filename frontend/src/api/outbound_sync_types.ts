/** TypeScript contracts for ORDURA S6 Outbound Catalog Synchronization (`/api/v1/catalog/sync/*`). */

export type OutboundSyncStatus =
  | "PENDING"
  | "PROCESSING"
  | "SYNCED"
  | "RETRYING"
  | "FAILED"
  | "UNMAPPED"
  | "SUPERSEDED";

export type OutboundEntityType =
  | "MENU_ITEM"
  | "PARTNER_PRICE"
  | "AVAILABILITY"
  | "PROMOTION"
  | "ORDER_STATUS";
export type OutboundOperation =
  | "ITEM_UPSERT"
  | "PRICE_UPDATE"
  | "AVAILABILITY_UPDATE"
  | "PROMOTION_UPSERT"
  | "PROMOTION_EXPIRE"
  | "ORDER_STATUS_UPDATE";
export type CircuitBreakerState = "CLOSED" | "OPEN" | "HALF_OPEN";
export type ReconcileRunStatus = "COMPLETED" | "PARTIAL" | "FAILED";

export interface OutboundSyncEventDTO {
  readonly id: string;
  readonly branch_id: string | null;
  readonly integration_id: string;
  readonly source_code: string;
  readonly entity_type: OutboundEntityType;
  readonly entity_id: string;
  readonly operation: OutboundOperation;
  readonly catalog_version: number;
  readonly idempotency_key: string;
  readonly correlation_id: string;
  readonly sync_status: OutboundSyncStatus;
  readonly attempt_count: number;
  readonly max_attempts: number;
  readonly next_attempt_at: string;
  readonly last_http_status: number | null;
  readonly last_error_code: string | null;
  readonly last_error_message: string | null;
  readonly partner_ack_outcome: string | null;
  readonly synced_at: string | null;
  readonly superseded_by_event_id: string | null;
  readonly created_at: string;
  readonly updated_at: string;
}

export interface PartnerSyncStateDTO {
  readonly id: string;
  readonly integration_id: string;
  readonly source_code: string;
  readonly source_name: string;
  readonly entity_type: OutboundEntityType;
  readonly entity_id: string;
  readonly sync_status: OutboundSyncStatus;
  readonly local_version: number;
  readonly partner_confirmed_version: number | null;
  readonly last_event_id: string | null;
  readonly last_synced_at: string | null;
  readonly last_error_at: string | null;
  readonly last_http_status: number | null;
  readonly last_error_code: string | null;
  readonly last_error_message: string | null;
  readonly updated_at: string;
}

export interface PartnerCircuitBreakerDTO {
  readonly id: string;
  readonly integration_id: string;
  readonly source_code: string;
  readonly source_name: string;
  readonly state: CircuitBreakerState;
  readonly consecutive_failures: number;
  readonly failure_threshold: number;
  readonly recovery_timeout_seconds: number;
  readonly opened_at: string | null;
  readonly open_until: string | null;
  readonly half_open_probe_in_flight: boolean;
  readonly last_failure_at: string | null;
  readonly last_success_at: string | null;
  readonly last_error_code: string | null;
  readonly updated_at: string;
}

export interface ReconciliationRunDTO {
  readonly id: string;
  readonly integration_id: string;
  readonly source_code: string;
  readonly source_name: string;
  readonly status: ReconcileRunStatus;
  readonly checked_items_count: number;
  readonly drifted_items_count: number;
  readonly checked_promotions_count: number;
  readonly drifted_promotions_count: number;
  readonly drifts: readonly Record<string, unknown>[];
  readonly error_message: string | null;
  readonly created_at: string;
}

export interface RetryEventResponse {
  readonly event: OutboundSyncEventDTO;
}

export interface ResyncItemResponse {
  readonly menu_item_id: string;
  readonly enqueued_count: number;
  readonly unmapped_count: number;
  readonly events: readonly OutboundSyncEventDTO[];
}
