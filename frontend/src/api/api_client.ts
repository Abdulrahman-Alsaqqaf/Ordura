import type { components } from "./api_schema.generated";
import type {
  ActionFeedResponse,
  ActOnDecisionRequest,
  ActOnDecisionResponse,
  ActiveIntegrationSummaryDTO,
  BranchDaypartInsightsResponse,
  BranchSummaryDTO,
  CatalogItemsListQuery,
  CatalogMappingHealthResponse,
  CatalogMappingsListQuery,
  CatalogStoresListQuery,
  CategoryMarginDefaultDTO,
  CreatePartnerCommissionTermRequest,
  CurrentUserResponse,
  ForecastEvaluationSummaryDTO,
  FreezeBaselineRequest,
  FrozenBaselineSnapshotDTO,
  HealthResponse,
  ItemUnitEconomicsDTO,
  LoginRequest,
  LogoutResponse,
  MenuItemCreateRequest,
  MenuItemDTO,
  MenuItemUpdateRequest,
  OrderDetailDTO,
  OrdersListQuery,
  OrderStatusHistoryEntryDTO,
  OrderSummaryStatsDTO,
  PaginatedMenuItemsResponse,
  PaginatedOrdersResponse,
  PaginatedPartnerMappingsResponse,
  PartnerCommercialScorecardResponse,
  PartnerCommissionTermDTO,
  PartnerMappingCreateRequest,
  PartnerMappingDTO,
  PartnerMappingUpdateRequest,
  PromoGuardrailPreviewRequest,
  PromoGuardrailPreviewResponse,
  PromotionImpactResponse,
  TokenResponse,
  TrustedStoreDTO,
  UnitEconomicsOverviewResponse,
  UpsertCategoryMarginDefaultRequest,
  UpsertItemUnitEconomicsRequest,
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
  OutboundEntityType,
  OutboundSyncEventDTO,
  OutboundSyncStatus,
  PartnerCircuitBreakerDTO,
  PartnerSyncStateDTO,
  ReconciliationRunDTO,
  ResyncItemResponse,
  RetryEventResponse,
} from "@/api/outbound_sync_types";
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
import type {
  BulkApplyPriceRequest,
  BulkApplyPriceResponse,
  CatalogAuditEventDTO,
  CreateMenuCategoryRequest,
  CreatePromotionRequest,
  CreateUserRequest,
  MenuCategoryDTO,
  MenuItemPricingDetailDTO,
  PermissionDefinitionDTO,
  PromotionDTO,
  ToggleItemAvailabilityRequest,
  UpdateMenuCategoryRequest,
  UpdateMenuItemPricingRequest,
  UpdatePromotionRequest,
  UpdateUserRequest,
  UpsertPartnerPriceRequest,
  UpsertUserPermissionRequest,
  UserSummaryDTO,
} from "./catalog_s5_types";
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
export type OrdersForecast = components["schemas"]["OrdersForecastDTO"];

export interface ItemInsights {
  through: string;
  orders: number;
  data_freshness_at?: string | null;
  evaluation?: ForecastEvaluationSummaryDTO;
  includes_simulated_orders?: boolean;
  orders_forecast?: OrdersForecast | null;
  items: Array<{
    name: string;
    sku: string;
    model?: string;
    category: string;
    sold: number;
    recent: number;
    prior: number;
    daily: number[];
    advice: string;
    action?: string;
    winning_model?: string;
    baseline_model?: string;
    mae?: number | null;
    wape?: number | null;
    beats_baseline?: boolean | null;
    data_freshness_at?: string | null;
    confidence_level?: "HIGH" | "MEDIUM" | "LOW" | "INSUFFICIENT_DATA";
    insufficient_data_reason?: string | null;
  }>;
}

export interface PartnerScorecardQueryParams {
  readonly branch_id: string;
  readonly days?: number;
  readonly include_training?: boolean;
}

export interface DaypartInsightsQueryParams {
  readonly branch_id: string;
  readonly horizon_days?: number;
  readonly include_training?: boolean;
}

export interface UnitEconomicsQueryParams {
  readonly branch_id?: string;
  readonly as_of?: string;
}

export interface OrderSummaryQueryParams {
  readonly branch_id?: string;
  readonly days?: number;
  readonly include_training?: boolean;
}

export interface ActionFeedQueryParams {
  readonly branch_id: string;
  readonly status?: ActionFeedResponse["items"][number]["status"];
  readonly decision_type?: string;
  readonly include_training?: boolean;
}

export interface OrduraApiClient {
  get_action_feed?(
    params: ActionFeedQueryParams,
    options?: RequestControlOptions,
  ): Promise<ActionFeedResponse>;
  act_on_decision?(
    decisionId: string,
    payload: ActOnDecisionRequest,
  ): Promise<ActOnDecisionResponse>;
  preview_promo_guardrail?(
    payload: PromoGuardrailPreviewRequest,
  ): Promise<PromoGuardrailPreviewResponse>;
  freeze_promo_baseline?(
    promotionId: string,
    payload: FreezeBaselineRequest,
  ): Promise<FrozenBaselineSnapshotDTO>;
  get_promo_impact?(
    promotionId: string,
    branchId?: string,
    options?: RequestControlOptions,
  ): Promise<PromotionImpactResponse>;
  get_unit_economics_overview?(
    params?: UnitEconomicsQueryParams,
    options?: RequestControlOptions,
  ): Promise<UnitEconomicsOverviewResponse>;
  upsert_item_unit_economics?(
    menuItemId: string,
    payload: UpsertItemUnitEconomicsRequest,
  ): Promise<ItemUnitEconomicsDTO>;
  upsert_category_margin_default?(
    categoryId: string,
    payload: UpsertCategoryMarginDefaultRequest,
  ): Promise<CategoryMarginDefaultDTO>;
  create_commission_term?(
    payload: CreatePartnerCommissionTermRequest,
  ): Promise<PartnerCommissionTermDTO>;
  get_item_insights?(branch: string, options?: RequestControlOptions, includeTraining?: boolean): Promise<ItemInsights>;
  get_catalog_mapping_health?(
    branchId?: string,
    options?: RequestControlOptions,
  ): Promise<CatalogMappingHealthResponse>;
  list_unlinked_order_items?(
    options?: RequestControlOptions,
  ): Promise<import("./api_types").UnlinkedOrderItemDTO[]>;
  get_partner_scorecard?(
    params: PartnerScorecardQueryParams,
    options?: RequestControlOptions,
  ): Promise<PartnerCommercialScorecardResponse>;
  get_sales_goal?(branchId: string, options?: RequestControlOptions): Promise<import("./api_types").SalesGoalDTO>;
  /** Null removes the goal. */
  set_sales_goal?(branchId: string, goalYer: number | null): Promise<import("./api_types").SalesGoalDTO>;
  get_daypart_insights?(
    params: DaypartInsightsQueryParams,
    options?: RequestControlOptions,
  ): Promise<BranchDaypartInsightsResponse>;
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
  get_order_summary?(
    query?: OrderSummaryQueryParams,
    options?: RequestControlOptions,
  ): Promise<OrderSummaryStatsDTO>;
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
  list_agreements?(): Promise<import("./settlement_types").Agreement[]>;
  get_platform_overview?(options?: RequestControlOptions): Promise<import("./api_types").PlatformOverviewDTO>;
  list_platform_audit_events?(options?: RequestControlOptions): Promise<import("./api_types").PlatformAuditEventDTO[]>;
  list_settlement_history?(): Promise<import("./api_types").PartnerSettlementCyclesDTO[]>;
  save_agreement?(payload: import("./settlement_types").AgreementInput): Promise<import("./settlement_types").Agreement>;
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

  /* Slice S5 — Categories, Base Price, Partner Overrides, Apply to All, Availability, Promotions & Audit */
  list_categories(options?: RequestControlOptions): Promise<readonly MenuCategoryDTO[]>;
  create_category(payload: CreateMenuCategoryRequest): Promise<MenuCategoryDTO>;
  update_category(categoryId: string, payload: UpdateMenuCategoryRequest): Promise<MenuCategoryDTO>;
  list_items_pricing(options?: RequestControlOptions): Promise<readonly MenuItemPricingDetailDTO[]>;
  get_item_pricing(menuItemId: string, options?: RequestControlOptions): Promise<MenuItemPricingDetailDTO>;
  update_item_pricing(menuItemId: string, payload: UpdateMenuItemPricingRequest): Promise<MenuItemPricingDetailDTO>;
  upsert_partner_price(
    menuItemId: string,
    integrationId: string,
    payload: UpsertPartnerPriceRequest,
  ): Promise<MenuItemPricingDetailDTO>;
  toggle_item_availability(
    menuItemId: string,
    payload: ToggleItemAvailabilityRequest,
  ): Promise<MenuItemPricingDetailDTO>;
  preview_apply_price_to_all(
    menuItemId: string,
    payload: BulkApplyPriceRequest,
  ): Promise<BulkApplyPriceResponse>;
  apply_price_to_all(
    menuItemId: string,
    payload: BulkApplyPriceRequest,
  ): Promise<BulkApplyPriceResponse>;
  list_catalog_audit_events(
    entityId?: string,
    options?: RequestControlOptions,
  ): Promise<readonly CatalogAuditEventDTO[]>;
  list_promotions(options?: RequestControlOptions): Promise<readonly PromotionDTO[]>;
  create_promotion(payload: CreatePromotionRequest): Promise<PromotionDTO>;
  update_promotion(promotionId: string, payload: UpdatePromotionRequest): Promise<PromotionDTO>;

  /* Parallel Track — Users, CASHIER role & Toggle Permissions */
  list_users(options?: RequestControlOptions): Promise<readonly UserSummaryDTO[]>;
  change_password?(body: { current_password: string; new_password: string; target_email?: string }): Promise<void>;
  /** Signed-out request; the answer never tells whether the account exists. */
  request_password_reset?(email: string): Promise<void>;
  list_password_reset_requests?(options?: RequestControlOptions): Promise<import("./api_types").PasswordResetRequestDTO[]>;
  create_user(payload: CreateUserRequest): Promise<UserSummaryDTO>;
  update_user(userId: string, payload: UpdateUserRequest): Promise<UserSummaryDTO>;
  assign_user_branches(userId: string, branchIds: readonly string[]): Promise<UserSummaryDTO>;
  list_permission_definitions(options?: RequestControlOptions): Promise<readonly PermissionDefinitionDTO[]>;
  get_user_permissions(userId: string, branchId?: string, options?: RequestControlOptions): Promise<EffectivePermissionsResponse>;
  upsert_user_permission(userId: string, payload: UpsertUserPermissionRequest): Promise<unknown>;
  delete_user_permission(userId: string, permissionId: string): Promise<void>;

  /* Slice S6 — Outbound Catalog Synchronization */
  list_sync_events(
    filters?: {
      readonly integration_id?: string;
      readonly entity_id?: string;
      readonly sync_status?: OutboundSyncStatus;
      readonly entity_type?: OutboundEntityType;
      readonly limit?: number;
    },
    options?: RequestControlOptions,
  ): Promise<readonly OutboundSyncEventDTO[]>;
  list_sync_states(
    filters?: {
      readonly integration_id?: string;
      readonly entity_type?: OutboundEntityType;
      readonly entity_id?: string;
    },
    options?: RequestControlOptions,
  ): Promise<readonly PartnerSyncStateDTO[]>;
  list_circuit_breakers(options?: RequestControlOptions): Promise<readonly PartnerCircuitBreakerDTO[]>;
  retry_sync_event(eventId: string): Promise<RetryEventResponse>;
  resync_menu_item(
    menuItemId: string,
    payload: { readonly integration_ids?: readonly string[] },
  ): Promise<ResyncItemResponse>;
  run_sync_reconciliation(payload: {
    readonly integration_id?: string;
  }): Promise<readonly ReconciliationRunDTO[]>;
  list_reconciliation_runs(options?: RequestControlOptions): Promise<readonly ReconciliationRunDTO[]>;
}
