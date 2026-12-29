/**
 * TypeScript contract types for ORDURA S4 (Periodic Partner Settlements)
 * matching Backend Pydantic v2 schemas (`backend/app/schemas/settlement.py`) verbatim.
 *
 * All monetary fields are exact `NUMERIC(14, 3)` decimal strings (ZERO JS floating point).
 */

export interface AgreementInput {
  integration_id: string;
  version: number;
  rate: string;
  day: number;
  enabled: boolean;
}

export interface Agreement extends AgreementInput {
  period_start: string;
  period_end: string;
}

export type SettlementPeriodType = "MONTHLY" | "BIWEEKLY_15D" | "CUSTOM";

export type SettlementStatus =
  | "DRAFT"
  | "APPROVED"
  | "PARTIALLY_PAID"
  | "SETTLED"
  | "CANCELLED";

export type SettlementEventType =
  | "SETTLEMENT_CREATED"
  | "SETTLEMENT_APPROVED"
  | "PAYMENT_RECORDED"
  | "SETTLEMENT_CANCELLED";

export interface EligibleOrderDTO {
  readonly order_id: string;
  readonly external_order_id: string;
  readonly branch_id: string;
  readonly integration_id: string;
  readonly currency: string;
  readonly total_amount: string;
  readonly handed_to_courier_at: string;
}

export interface EligibleOrdersPreviewResponse {
  readonly branch_id: string;
  readonly integration_id: string;
  readonly currency: string | null;
  readonly period_start: string;
  readonly period_end: string;
  readonly orders_count: number;
  readonly excluded_cancelled_count?: number;
  readonly gross_sales_amount: string;
  readonly items: EligibleOrderDTO[];
}

export interface SettlementSummaryDTO {
  readonly id: string;
  readonly branch_id: string;
  readonly source_id: string;
  readonly integration_id: string;
  readonly currency: string;
  readonly period_type: SettlementPeriodType;
  readonly period_start: string;
  readonly period_end: string;
  readonly status: SettlementStatus;
  readonly orders_count: number;
  readonly gross_sales_amount: string;
  readonly partner_deductions_amount: string;
  readonly manual_adjustment_amount: string;
  readonly due_amount: string;
  readonly paid_amount: string;
  readonly remaining_amount: string;
  readonly difference_amount: string;
  readonly notes: string | null;
  readonly version: number;
  readonly created_by_user_id: string;
  readonly approved_by_user_id: string | null;
  readonly approved_at: string | null;
  readonly settled_at: string | null;
  readonly cancelled_at: string | null;
  readonly cancel_reason: string | null;
  readonly created_at: string;
  readonly updated_at: string;
}

export interface SettlementOrderDTO {
  readonly id: string;
  readonly order_id: string;
  readonly order_external_id: string;
  readonly order_total_amount: string;
  readonly currency: string;
  readonly handed_to_courier_at: string;
  readonly is_active: boolean;
}

export interface SettlementPaymentDTO {
  readonly id: string;
  readonly amount: string;
  readonly currency: string;
  readonly payment_reference: string | null;
  readonly notes: string | null;
  readonly recorded_by_user_id: string;
  readonly paid_at: string;
  readonly created_at: string;
}

export interface SettlementAuditEventDTO {
  readonly id: string;
  readonly event_type: SettlementEventType;
  readonly from_status: SettlementStatus | null;
  readonly to_status: SettlementStatus;
  readonly amount: string | null;
  readonly actor_user_id: string;
  readonly reason: string | null;
  readonly version_after: number;
  readonly occurred_at: string;
}

export interface SettlementDetailDTO extends SettlementSummaryDTO {
  readonly orders: SettlementOrderDTO[];
  readonly payments: SettlementPaymentDTO[];
  readonly audit_events: SettlementAuditEventDTO[];
}

export interface PaginatedSettlementsResponse {
  readonly items: SettlementSummaryDTO[];
  readonly total: number;
  readonly page: number;
  readonly page_size: number;
  readonly total_pages: number;
}

export type EligibleOrdersPreviewQuery = {
  readonly branch_id: string;
  readonly integration_id: string;
  readonly period_start: string;
  readonly period_end: string;
  readonly currency?: string;
};

export type SettlementsListQuery = {
  readonly branch_id?: string;
  readonly integration_id?: string;
  readonly status?: SettlementStatus;
  readonly period_type?: SettlementPeriodType;
  readonly page?: number;
  readonly page_size?: number;
};

export interface CreateSettlementRequest {
  readonly branch_id: string;
  readonly integration_id: string;
  readonly period_type: SettlementPeriodType;
  readonly period_start: string;
  readonly period_end: string;
  readonly currency?: string;
  readonly partner_deductions_amount?: string;
  readonly manual_adjustment_amount?: string;
  readonly notes?: string;
  readonly idempotency_key?: string;
}

export interface ApproveSettlementRequest {
  readonly expected_version: number;
  readonly notes?: string;
  readonly idempotency_key?: string;
}

export interface RecordSettlementPaymentRequest {
  readonly expected_version: number;
  readonly amount: string;
  readonly payment_reference?: string;
  readonly notes?: string;
  readonly paid_at?: string;
  readonly idempotency_key?: string;
}

export interface CancelSettlementRequest {
  readonly expected_version: number;
  readonly reason: string;
  readonly idempotency_key?: string;
}

export interface SettlementMutationResponse {
  readonly settlement: SettlementDetailDTO;
  readonly idempotent_replay: boolean;
  readonly metadata: Record<string, unknown>;
}
