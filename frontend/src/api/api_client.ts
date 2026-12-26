import type {
  ActiveIntegrationSummaryDTO,
  BranchSummaryDTO,
  CatalogItemsListQuery,
  CatalogMappingsListQuery,
  CatalogStoresListQuery,
  CurrentUserResponse,
  HealthResponse,
  LoginRequest,
  LogoutResponse,
  MenuItemCreateRequest,
  MenuItemDTO,
  MenuItemUpdateRequest,
  OrderDetailDTO,
  OrdersListQuery,
  OrderStatusHistoryEntryDTO,
  PaginatedMenuItemsResponse,
  PaginatedOrdersResponse,
  PaginatedPartnerMappingsResponse,
  PartnerMappingCreateRequest,
  PartnerMappingDTO,
  PartnerMappingUpdateRequest,
  TokenResponse,
  TrustedStoreDTO,
} from "./api_types";
import type {
  EffectivePermissionsResponse,
  OrderOperationsDetailDTO,
  OrderOpsQueueQuery,
  OrderTransitionRequest,
  OrderTransitionResponse,
  PaginatedOrderOpsResponse,
} from "./order_ops_types";
import type {
  ApproveSettlementRequest,
  CancelSettlementRequest,
  CreateSettlementRequest,
  EligibleOrdersPreviewQuery,
  EligibleOrdersPreviewResponse,
  PaginatedSettlementsResponse,
  RecordSettlementPaymentRequest,
  SettlementDetailDTO,
  SettlementMutationResponse,
  SettlementsListQuery,
} from "./settlement_types";
import type { LoginResult } from "./http_client";
import type { DataMode } from "@/lib/env_config";

export interface RequestControlOptions {
  readonly signal?: AbortSignal;
}

/**
 * Unified data-access contract implemented identically by both:
 * - `MockApiClient` (`VITE_DATA_MODE=mock`)
 * - `LiveApiClient` (`VITE_DATA_MODE=live`)
 *
 * UI components and feature modules depend strictly on this interface so switching
 * between Mock Mode and Live Mode requires ZERO UI or feature code changes.
 *
 * Strictly scoped to the 17 browser-allowed SPA endpoints + health in API v2.3.0.
 * Partner ingestion endpoints (`/api/v1/ingest/*`) are explicitly excluded.
 */
export interface OrduraApiClient {
  readonly mode: DataMode;

  /* Health */
  get_health(options?: RequestControlOptions): Promise<HealthResponse>;

  /* Auth & Session Lifecycle */
  login(payload: LoginRequest): Promise<LoginResult>;
  refresh_session(): Promise<TokenResponse>;
  bootstrap_session(): Promise<CurrentUserResponse | null>;
  get_current_user(options?: RequestControlOptions): Promise<CurrentUserResponse>;
  logout(): Promise<LogoutResponse>;

  /* Branches & Active Integrations */
  list_branches(options?: RequestControlOptions): Promise<BranchSummaryDTO[]>;
  list_active_integrations(
    options?: RequestControlOptions,
  ): Promise<ActiveIntegrationSummaryDTO[]>;

  /* Orders (Read-Only Canonical Surface) */
  list_orders(
    query?: OrdersListQuery,
    options?: RequestControlOptions,
  ): Promise<PaginatedOrdersResponse>;
  get_order_detail(
    orderId: string,
    options?: RequestControlOptions,
  ): Promise<OrderDetailDTO>;
  get_order_history(
    orderId: string,
    options?: RequestControlOptions,
  ): Promise<OrderStatusHistoryEntryDTO[]>;

  /* Canonical Catalog & Partner Mappings (No DELETE) */
  list_catalog_items(
    query?: CatalogItemsListQuery,
    options?: RequestControlOptions,
  ): Promise<PaginatedMenuItemsResponse>;
  get_catalog_item(
    menuItemId: string,
    options?: RequestControlOptions,
  ): Promise<MenuItemDTO>;
  create_catalog_item(payload: MenuItemCreateRequest): Promise<MenuItemDTO>;
  update_catalog_item(menuItemId: string, payload: MenuItemUpdateRequest): Promise<MenuItemDTO>;
  list_catalog_stores(
    query?: CatalogStoresListQuery,
    options?: RequestControlOptions,
  ): Promise<TrustedStoreDTO[]>;
  list_partner_mappings(
    query?: CatalogMappingsListQuery,
    options?: RequestControlOptions,
  ): Promise<PaginatedPartnerMappingsResponse>;
  create_partner_mapping(payload: PartnerMappingCreateRequest): Promise<PartnerMappingDTO>;
  update_partner_mapping(
    mappingId: string,
    payload: PartnerMappingUpdateRequest,
  ): Promise<PartnerMappingDTO>;

  /* Dynamic Permissions (S1 — ADR-008) */
  get_my_permissions(
    branchId?: string,
    options?: RequestControlOptions,
  ): Promise<EffectivePermissionsResponse>;

  /* Cashier Order Operations Lifecycle (S2 — ADR-008) */
  list_order_ops_queue(
    query?: OrderOpsQueueQuery,
    options?: RequestControlOptions,
  ): Promise<PaginatedOrderOpsResponse>;
  get_order_ops_detail(
    orderId: string,
    options?: RequestControlOptions,
  ): Promise<OrderOperationsDetailDTO>;
  transition_order_ops(
    orderId: string,
    payload: OrderTransitionRequest,
  ): Promise<OrderTransitionResponse>;

  /* Periodic Partner Settlements (Slice S4 — Migration 009) */
  preview_eligible_settlement_orders(
    query: EligibleOrdersPreviewQuery,
    options?: RequestControlOptions,
  ): Promise<EligibleOrdersPreviewResponse>;
  list_settlements(
    query?: SettlementsListQuery,
    options?: RequestControlOptions,
  ): Promise<PaginatedSettlementsResponse>;
  create_settlement(payload: CreateSettlementRequest): Promise<SettlementMutationResponse>;
  get_settlement_detail(
    settlementId: string,
    options?: RequestControlOptions,
  ): Promise<SettlementDetailDTO>;
  approve_settlement(
    settlementId: string,
    payload: ApproveSettlementRequest,
  ): Promise<SettlementMutationResponse>;
  record_settlement_payment(
    settlementId: string,
    payload: RecordSettlementPaymentRequest,
  ): Promise<SettlementMutationResponse>;
  cancel_settlement(
    settlementId: string,
    payload: CancelSettlementRequest,
  ): Promise<SettlementMutationResponse>;
}
