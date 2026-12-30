/**
 * TypeScript contract types for ORDURA S1 (Dynamic Permissions) & S2 (Order Operations)
 * matching Backend Pydantic v2 schemas (`backend/app/schemas/permission.py` and
 * `backend/app/schemas/order_ops.py`) 1-to-1 verbatim.
 *
 * Strictly scoped to operational Cashier lifecycle ending at `HANDED_TO_COURIER`.
 * `DELIVERED` is intentionally excluded from operational Cashier UI types.
 */

export type OperationalOrderStatus =
  | "PENDING_RESTAURANT"
  | "ACCEPTED"
  | "PREPARING"
  | "READY_FOR_PICKUP"
  | "HANDED_TO_COURIER"
  | "REJECTED"
  | "CANCELLED_EXCEPTION";

export type PermissionKey =
  | "orders.read"
  | "orders.accept"
  | "orders.reject"
  | "orders.update_status"
  | "catalog.manage_prices"
  | "catalog.manage_inventory"
  | "catalog.manage_promotions"
  | "settlements.read"
  | "settlements.create"
  | "settlements.approve"
  | "settlements.record_payment"
  | "reports.read"
  | "users.manage"
  | "permissions.manage";

export interface UserPermissionOverrideDTO {
  readonly id: string;
  readonly user_id: string;
  readonly permission_key: string;
  readonly branch_id: string | null;
  readonly is_granted: boolean;
  readonly granted_by_user_id: string | null;
  readonly created_at: string;
  readonly updated_at: string;
}

export interface EffectivePermissionsResponse {
  readonly user_id: string;
  readonly role: string;
  readonly branch_id: string | null;
  readonly effective_permissions: string[];
  readonly overrides: UserPermissionOverrideDTO[];
}

export interface OrderOperationEventDTO {
  readonly id: string;
  readonly order_id: string;
  readonly branch_id: string;
  readonly from_status: OperationalOrderStatus | null;
  readonly to_status: OperationalOrderStatus;
  readonly actor_user_id: string | null;
  readonly reason: string | null;
  readonly version_after: number;
  readonly occurred_at: string;
}

export interface OrderOperationsStateDTO {
  readonly order_id: string;
  readonly external_order_id: string;
  readonly branch_id: string;
  readonly operational_status: OperationalOrderStatus;
  readonly version: number;
  readonly accept_deadline_at: string;
  readonly is_acceptance_overdue: boolean;
  readonly overdue_seconds: number;
  readonly accepted_at: string | null;
  readonly preparing_started_at: string | null;
  readonly ready_at: string | null;
  readonly handed_to_courier_at: string | null;
  readonly rejected_at: string | null;
  readonly cancelled_exception_at: string | null;
  readonly reason: string | null;
  readonly last_actor_user_id: string | null;
  readonly updated_at: string;
}

/** The new fields are optional because the site and the API deploy at different times. */
export interface OrderOpsQueueItemDTO extends OrderOperationsStateDTO {
  readonly source_code?: string;
  readonly source_name?: string;
  readonly placed_at?: string;
  readonly currency?: string;
  readonly total_amount?: string;
  readonly delivery_fee?: string | null;
  readonly cancelled_by_partner?: boolean;
  readonly lines?: readonly { readonly item_name: string; readonly quantity: number }[];
}

export interface OrderOperationsDetailDTO extends OrderOperationsStateDTO {
  readonly events: OrderOperationEventDTO[];
}

export interface PaginatedOrderOpsResponse {
  readonly items: OrderOpsQueueItemDTO[];
  readonly total: number;
  readonly page: number;
  readonly page_size: number;
  readonly total_pages: number;
}

export type OrderOpsQueueQuery = {
  readonly operational_status?: OperationalOrderStatus;
  readonly branch_id?: string;
  readonly overdue_only?: boolean;
  readonly stage?: "active" | "finished";
  readonly page?: number;
  readonly page_size?: number;
};

export interface OrderTransitionRequest {
  readonly target_status: OperationalOrderStatus;
  readonly expected_version: number;
  readonly reason?: string;
  readonly idempotency_key?: string;
}

export interface OrderTransitionResponse {
  readonly state: OrderOperationsStateDTO;
  readonly event: OrderOperationEventDTO | null;
  readonly idempotent_replay: boolean;
  readonly metadata: Record<string, unknown>;
}
