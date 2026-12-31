import type {
  ActionFeedQueryParams,
  OrderSummaryQueryParams,
  OrduraApiClient,
  RequestControlOptions,
} from "./api_client";
import { is_api_error } from "./api_error";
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
import { AUTH_ME_PATH, HttpClient, type HttpClientConfig, type LoginResult } from "./http_client";

function is_health_response(value: unknown): value is HealthResponse {
  if (!value || typeof value !== "object") {
    return false;
  }
  const record = value as Record<string, unknown>;
  const db = record.database as Record<string, unknown> | undefined;
  return (
    typeof record.status === "string" &&
    typeof record.service === "string" &&
    typeof record.environment === "string" &&
    typeof record.version === "string" &&
    !!db &&
    typeof db === "object" &&
    typeof db.connected === "boolean" &&
    typeof db.details === "string"
  );
}

export class LiveApiClient implements OrduraApiClient {
  readonly mode = "live" as const;
  readonly http: HttpClient;

  constructor(config: HttpClientConfig) {
    this.http = new HttpClient(config);
  }

  async get_health(options?: RequestControlOptions): Promise<HealthResponse> {
    try {
      return await this.http.request<HealthResponse>("/api/v1/health", {
        method: "GET",
        attachBearer: false,
        skipAuthRefresh: true,
        signal: options?.signal,
      });
    } catch (error) {
      // Backend returns HTTP 503 with a structured HealthResponse (`status: "degraded"`)
      // when PostgreSQL is unavailable; preserve that structured health payload (m-5).
      if (is_api_error(error) && error.status === 503 && is_health_response(error.responseBody)) {
        return error.responseBody;
      }
      throw error;
    }
  }

  login(payload: LoginRequest): Promise<LoginResult> {
    return this.http.login(payload);
  }

  refresh_session(): Promise<TokenResponse> {
    return this.http.refresh_session();
  }

  bootstrap_session(): Promise<CurrentUserResponse | null> {
    return this.http.bootstrap_session();
  }

  get_current_user(options?: RequestControlOptions): Promise<CurrentUserResponse> {
    return this.http.request<CurrentUserResponse>(AUTH_ME_PATH, {
      method: "GET",
      signal: options?.signal,
    });
  }

  logout(): Promise<LogoutResponse> {
    return this.http.logout();
  }

  get_item_insights(branch: string, options?: RequestControlOptions, includeTraining = false) {
    return this.http.request<import("./api_client").ItemInsights>("/api/v1/insights/items", {
      method: "GET", query: { branch_id: branch, ...(includeTraining && {include_training: true}) }, signal: options?.signal,
    });
  }

  get_catalog_mapping_health(
    branchId?: string,
    options?: RequestControlOptions,
  ): Promise<CatalogMappingHealthResponse> {
    return this.http.request<CatalogMappingHealthResponse>("/api/v1/catalog/mapping-health", {
      method: "GET",
      query: branchId ? { branch_id: branchId } : undefined,
      signal: options?.signal,
    });
  }

  list_unlinked_order_items(options?: RequestControlOptions) {
    return this.http.request<import("./api_types").UnlinkedOrderItemDTO[]>(
      "/api/v1/catalog/unlinked-order-items",
      { method: "GET", signal: options?.signal },
    );
  }

  get_partner_scorecard(
    params: import("./api_client").PartnerScorecardQueryParams,
    options?: RequestControlOptions,
  ): Promise<PartnerCommercialScorecardResponse> {
    return this.http.request<PartnerCommercialScorecardResponse>(
      "/api/v1/insights/partner-scorecard",
      {
        method: "GET",
        query: {
          branch_id: params.branch_id,
          ...(params.days !== undefined ? { days: params.days } : {}),
          ...(params.include_training ? { include_training: true } : {}),
        },
        signal: options?.signal,
      },
    );
  }

  get_daypart_insights(
    params: import("./api_client").DaypartInsightsQueryParams,
    options?: RequestControlOptions,
  ): Promise<BranchDaypartInsightsResponse> {
    return this.http.request<BranchDaypartInsightsResponse>("/api/v1/insights/dayparts", {
      method: "GET",
      query: {
        branch_id: params.branch_id,
        ...(params.horizon_days !== undefined ? { horizon_days: params.horizon_days } : {}),
        ...(params.include_training ? { include_training: true } : {}),
      },
      signal: options?.signal,
    });
  }

  get_unit_economics_overview(
    params?: import("./api_client").UnitEconomicsQueryParams,
    options?: RequestControlOptions,
  ): Promise<UnitEconomicsOverviewResponse> {
    const query: Record<string, string> = {};
    if (params?.branch_id) query.branch_id = params.branch_id;
    if (params?.as_of) query.as_of = params.as_of;
    return this.http.request<UnitEconomicsOverviewResponse>("/api/v1/unit-economics/overview", {
      method: "GET",
      query: Object.keys(query).length > 0 ? query : undefined,
      signal: options?.signal,
    });
  }

  upsert_item_unit_economics(
    menuItemId: string,
    payload: UpsertItemUnitEconomicsRequest,
  ): Promise<ItemUnitEconomicsDTO> {
    return this.http.request<ItemUnitEconomicsDTO>(
      `/api/v1/unit-economics/items/${encodeURIComponent(menuItemId)}`,
      { method: "PUT", body: payload },
    );
  }

  upsert_category_margin_default(
    categoryId: string,
    payload: UpsertCategoryMarginDefaultRequest,
  ): Promise<CategoryMarginDefaultDTO> {
    return this.http.request<CategoryMarginDefaultDTO>(
      `/api/v1/unit-economics/categories/${encodeURIComponent(categoryId)}`,
      { method: "PUT", body: payload },
    );
  }

  create_commission_term(
    payload: CreatePartnerCommissionTermRequest,
  ): Promise<PartnerCommissionTermDTO> {
    return this.http.request<PartnerCommissionTermDTO>(
      "/api/v1/unit-economics/commission-terms",
      { method: "POST", body: payload },
    );
  }

  list_branches(options?: RequestControlOptions): Promise<BranchSummaryDTO[]> {
    return this.http.request<BranchSummaryDTO[]>("/api/v1/branches", {
      method: "GET",
      signal: options?.signal,
    });
  }

  list_active_integrations(
    options?: RequestControlOptions,
  ): Promise<ActiveIntegrationSummaryDTO[]> {
    return this.http.request<ActiveIntegrationSummaryDTO[]>("/api/v1/integrations/active", {
      method: "GET",
      signal: options?.signal,
    });
  }

  list_orders(
    query?: OrdersListQuery,
    options?: RequestControlOptions,
  ): Promise<PaginatedOrdersResponse> {
    return this.http.request<PaginatedOrdersResponse>("/api/v1/orders", {
      method: "GET",
      query,
      signal: options?.signal,
    });
  }

  get_order_summary(
    query: OrderSummaryQueryParams = {},
    options?: RequestControlOptions,
  ): Promise<OrderSummaryStatsDTO> {
    return this.http.request<OrderSummaryStatsDTO>("/api/v1/orders/summary", {
      method: "GET",
      query: {
        ...(query.branch_id ? { branch_id: query.branch_id } : {}),
        ...(query.days ? { days: query.days } : {}),
        ...(query.include_training ? { include_training: true } : {}),
      },
      signal: options?.signal,
    });
  }

  get_order_detail(
    orderId: string,
    options?: RequestControlOptions,
  ): Promise<OrderDetailDTO> {
    return this.http.request<OrderDetailDTO>(`/api/v1/orders/${encodeURIComponent(orderId)}`, {
      method: "GET",
      signal: options?.signal,
    });
  }

  get_order_history(
    orderId: string,
    options?: RequestControlOptions,
  ): Promise<OrderStatusHistoryEntryDTO[]> {
    return this.http.request<OrderStatusHistoryEntryDTO[]>(
      `/api/v1/orders/${encodeURIComponent(orderId)}/history`,
      {
        method: "GET",
        signal: options?.signal,
      },
    );
  }

  list_catalog_items(
    query?: CatalogItemsListQuery,
    options?: RequestControlOptions,
  ): Promise<PaginatedMenuItemsResponse> {
    return this.http.request<PaginatedMenuItemsResponse>("/api/v1/catalog/items", {
      method: "GET",
      query,
      signal: options?.signal,
    });
  }

  get_catalog_item(
    menuItemId: string,
    options?: RequestControlOptions,
  ): Promise<MenuItemDTO> {
    return this.http.request<MenuItemDTO>(
      `/api/v1/catalog/items/${encodeURIComponent(menuItemId)}`,
      {
        method: "GET",
        signal: options?.signal,
      },
    );
  }

  create_catalog_item(payload: MenuItemCreateRequest): Promise<MenuItemDTO> {
    return this.http.request<MenuItemDTO>("/api/v1/catalog/items", {
      method: "POST",
      body: payload,
    });
  }

  update_catalog_item(
    menuItemId: string,
    payload: MenuItemUpdateRequest,
  ): Promise<MenuItemDTO> {
    return this.http.request<MenuItemDTO>(
      `/api/v1/catalog/items/${encodeURIComponent(menuItemId)}`,
      {
        method: "PATCH",
        body: payload,
      },
    );
  }

  list_catalog_stores(
    query?: CatalogStoresListQuery,
    options?: RequestControlOptions,
  ): Promise<TrustedStoreDTO[]> {
    return this.http.request<TrustedStoreDTO[]>("/api/v1/catalog/stores", {
      method: "GET",
      query,
      signal: options?.signal,
    });
  }

  list_partner_mappings(
    query?: CatalogMappingsListQuery,
    options?: RequestControlOptions,
  ): Promise<PaginatedPartnerMappingsResponse> {
    return this.http.request<PaginatedPartnerMappingsResponse>("/api/v1/catalog/mappings", {
      method: "GET",
      query,
      signal: options?.signal,
    });
  }

  create_partner_mapping(payload: PartnerMappingCreateRequest): Promise<PartnerMappingDTO> {
    return this.http.request<PartnerMappingDTO>("/api/v1/catalog/mappings", {
      method: "POST",
      body: payload,
    });
  }

  update_partner_mapping(
    mappingId: string,
    payload: PartnerMappingUpdateRequest,
  ): Promise<PartnerMappingDTO> {
    return this.http.request<PartnerMappingDTO>(
      `/api/v1/catalog/mappings/${encodeURIComponent(mappingId)}`,
      {
        method: "PATCH",
        body: payload,
      },
    );
  }

  get_my_permissions(
    branchId?: string,
    options?: RequestControlOptions,
  ): Promise<EffectivePermissionsResponse> {
    return this.http.request<EffectivePermissionsResponse>("/api/v1/permissions/me", {
      method: "GET",
      query: branchId ? { branch_id: branchId } : undefined,
      signal: options?.signal,
    });
  }

  list_order_ops_queue(
    query?: OrderOpsQueueQuery,
    options?: RequestControlOptions,
  ): Promise<PaginatedOrderOpsResponse> {
    return this.http.request<PaginatedOrderOpsResponse>("/api/v1/order-ops/queue", {
      method: "GET",
      query,
      signal: options?.signal,
    });
  }

  get_order_ops_detail(
    orderId: string,
    options?: RequestControlOptions,
  ): Promise<OrderOperationsDetailDTO> {
    return this.http.request<OrderOperationsDetailDTO>(
      `/api/v1/order-ops/${encodeURIComponent(orderId)}`,
      {
        method: "GET",
        signal: options?.signal,
      },
    );
  }

  transition_order_ops(
    orderId: string,
    payload: OrderTransitionRequest,
  ): Promise<OrderTransitionResponse> {
    return this.http.request<OrderTransitionResponse>(
      `/api/v1/order-ops/${encodeURIComponent(orderId)}/transitions`,
      {
        method: "POST",
        body: payload,
      },
    );
  }

  list_agreements() {
    return this.http.request<import("./settlement_types").Agreement[]>("/api/v1/settlements/agreements", { method: "GET" });
  }

  get_platform_overview(options?: RequestControlOptions) {
    return this.http.request<import("./api_types").PlatformOverviewDTO>("/api/v1/admin/overview", { method: "GET", signal: options?.signal });
  }

  list_platform_audit_events(options?: RequestControlOptions) {
    return this.http.request<import("./api_types").PlatformAuditEventDTO[]>("/api/v1/admin/audit-events", { method: "GET", signal: options?.signal });
  }

  list_settlement_history() {
    return this.http.request<import("./api_types").PartnerSettlementCyclesDTO[]>("/api/v1/settlements/history", { method: "GET" });
  }

  save_agreement(payload: import("./settlement_types").AgreementInput) {
    return this.http.request<import("./settlement_types").Agreement>("/api/v1/settlements/agreements", { method: "PUT", body: payload });
  }

  preview_eligible_settlement_orders(
    query: EligibleOrdersPreviewQuery,
    options?: RequestControlOptions,
  ): Promise<EligibleOrdersPreviewResponse> {
    return this.http.request<EligibleOrdersPreviewResponse>(
      "/api/v1/settlements/eligible-orders",
      { method: "GET", query, signal: options?.signal },
    );
  }

  list_settlements(
    query?: SettlementsListQuery,
    options?: RequestControlOptions,
  ): Promise<PaginatedSettlementsResponse> {
    return this.http.request<PaginatedSettlementsResponse>("/api/v1/settlements", {
      method: "GET",
      query,
      signal: options?.signal,
    });
  }

  create_settlement(payload: CreateSettlementRequest): Promise<SettlementMutationResponse> {
    return this.http.request<SettlementMutationResponse>("/api/v1/settlements", {
      method: "POST",
      body: payload,
    });
  }

  get_settlement_detail(
    settlementId: string,
    options?: RequestControlOptions,
  ): Promise<SettlementDetailDTO> {
    return this.http.request<SettlementDetailDTO>(
      `/api/v1/settlements/${encodeURIComponent(settlementId)}`,
      { method: "GET", signal: options?.signal },
    );
  }

  approve_settlement(
    settlementId: string,
    payload: ApproveSettlementRequest,
  ): Promise<SettlementMutationResponse> {
    return this.http.request<SettlementMutationResponse>(
      `/api/v1/settlements/${encodeURIComponent(settlementId)}/approve`,
      { method: "POST", body: payload },
    );
  }

  record_settlement_payment(
    settlementId: string,
    payload: RecordSettlementPaymentRequest,
  ): Promise<SettlementMutationResponse> {
    return this.http.request<SettlementMutationResponse>(
      `/api/v1/settlements/${encodeURIComponent(settlementId)}/payments`,
      { method: "POST", body: payload },
    );
  }

  cancel_settlement(
    settlementId: string,
    payload: CancelSettlementRequest,
  ): Promise<SettlementMutationResponse> {
    return this.http.request<SettlementMutationResponse>(
      `/api/v1/settlements/${encodeURIComponent(settlementId)}/cancel`,
      { method: "POST", body: payload },
    );
  }

  /* Slice S5 — Categories, Base Price, Partner Overrides, Apply to All, Availability, Promotions & Audit */
  list_categories(options?: RequestControlOptions): Promise<readonly MenuCategoryDTO[]> {
    return this.http.request<readonly MenuCategoryDTO[]>("/api/v1/catalog/categories", { signal: options?.signal });
  }
  create_category(payload: CreateMenuCategoryRequest): Promise<MenuCategoryDTO> {
    return this.http.request<MenuCategoryDTO>("/api/v1/catalog/categories", { method: "POST", body: payload });
  }
  update_category(categoryId: string, payload: UpdateMenuCategoryRequest): Promise<MenuCategoryDTO> {
    return this.http.request<MenuCategoryDTO>(`/api/v1/catalog/categories/${encodeURIComponent(categoryId)}`, { method: "PATCH", body: payload });
  }
  list_items_pricing(options?: RequestControlOptions): Promise<readonly MenuItemPricingDetailDTO[]> {
    return this.http.request<readonly MenuItemPricingDetailDTO[]>("/api/v1/catalog/pricing", { signal: options?.signal });
  }
  get_item_pricing(menuItemId: string, options?: RequestControlOptions): Promise<MenuItemPricingDetailDTO> {
    return this.http.request<MenuItemPricingDetailDTO>(`/api/v1/catalog/items/${encodeURIComponent(menuItemId)}/pricing`, { signal: options?.signal });
  }
  update_item_pricing(menuItemId: string, payload: UpdateMenuItemPricingRequest): Promise<MenuItemPricingDetailDTO> {
    return this.http.request<MenuItemPricingDetailDTO>(`/api/v1/catalog/items/${encodeURIComponent(menuItemId)}/pricing`, { method: "PATCH", body: payload });
  }
  upsert_partner_price(
    menuItemId: string,
    integrationId: string,
    payload: UpsertPartnerPriceRequest,
  ): Promise<MenuItemPricingDetailDTO> {
    return this.http.request<MenuItemPricingDetailDTO>(
      `/api/v1/catalog/items/${encodeURIComponent(menuItemId)}/partner-prices/${encodeURIComponent(integrationId)}`,
      { method: "PUT", body: payload },
    );
  }
  toggle_item_availability(
    menuItemId: string,
    payload: ToggleItemAvailabilityRequest,
  ): Promise<MenuItemPricingDetailDTO> {
    return this.http.request<MenuItemPricingDetailDTO>(
      `/api/v1/catalog/items/${encodeURIComponent(menuItemId)}/availability`,
      { method: "PATCH", body: payload },
    );
  }
  preview_apply_price_to_all(
    menuItemId: string,
    payload: BulkApplyPriceRequest,
  ): Promise<BulkApplyPriceResponse> {
    return this.http.request<BulkApplyPriceResponse>(
      `/api/v1/catalog/items/${encodeURIComponent(menuItemId)}/apply-price/preview`,
      { method: "POST", body: payload },
    );
  }
  apply_price_to_all(
    menuItemId: string,
    payload: BulkApplyPriceRequest,
  ): Promise<BulkApplyPriceResponse> {
    return this.http.request<BulkApplyPriceResponse>(
      `/api/v1/catalog/items/${encodeURIComponent(menuItemId)}/apply-price`,
      { method: "POST", body: payload },
    );
  }
  list_catalog_audit_events(
    entityId?: string,
    options?: RequestControlOptions,
  ): Promise<readonly CatalogAuditEventDTO[]> {
    return this.http.request<readonly CatalogAuditEventDTO[]>("/api/v1/catalog/audit-events", {
      query: entityId ? { entity_id: entityId } : undefined,
      signal: options?.signal,
    });
  }
  list_promotions(options?: RequestControlOptions): Promise<readonly PromotionDTO[]> {
    return this.http.request<readonly PromotionDTO[]>("/api/v1/promotions", { signal: options?.signal });
  }
  create_promotion(payload: CreatePromotionRequest): Promise<PromotionDTO> {
    return this.http.request<PromotionDTO>("/api/v1/promotions", { method: "POST", body: payload });
  }
  update_promotion(promotionId: string, payload: UpdatePromotionRequest): Promise<PromotionDTO> {
    return this.http.request<PromotionDTO>(`/api/v1/promotions/${encodeURIComponent(promotionId)}`, { method: "PATCH", body: payload });
  }

  /* Parallel Track — Users, CASHIER role & Toggle Permissions */
  async change_password(body: { current_password: string; new_password: string; target_email?: string }) {
    await this.http.request("/api/v1/auth/password", { method: "POST", body });
  }
  get_sales_goal(branchId: string, options?: RequestControlOptions) {
    return this.http.request<import("./api_types").SalesGoalDTO>("/api/v1/insights/sales-goal", { query: { branch_id: branchId }, signal: options?.signal });
  }
  set_sales_goal(branchId: string, goalYer: number | null) {
    return this.http.request<import("./api_types").SalesGoalDTO>("/api/v1/insights/sales-goal", { method: "PUT", query: { branch_id: branchId }, body: { goal_yer: goalYer } });
  }
  async request_password_reset(email: string) {
    await this.http.request("/api/v1/auth/password/reset-requests", { method: "POST", body: { email }, skipAuthRefresh: true });
  }
  list_password_reset_requests(options?: RequestControlOptions) {
    return this.http.request<import("./api_types").PasswordResetRequestDTO[]>("/api/v1/auth/password/reset-requests", { signal: options?.signal });
  }
  list_users(options?: RequestControlOptions): Promise<readonly UserSummaryDTO[]> {
    return this.http.request<readonly UserSummaryDTO[]>("/api/v1/users", { signal: options?.signal });
  }
  create_user(payload: CreateUserRequest): Promise<UserSummaryDTO> {
    return this.http.request<UserSummaryDTO>("/api/v1/users", { method: "POST", body: payload });
  }
  update_user(userId: string, payload: UpdateUserRequest): Promise<UserSummaryDTO> {
    return this.http.request<UserSummaryDTO>(`/api/v1/users/${encodeURIComponent(userId)}`, { method: "PATCH", body: payload });
  }
  assign_user_branches(userId: string, branchIds: readonly string[]): Promise<UserSummaryDTO> {
    return this.http.request<UserSummaryDTO>(`/api/v1/users/${encodeURIComponent(userId)}/branches`, { method: "PUT", body: { branch_ids: branchIds } });
  }
  list_permission_definitions(options?: RequestControlOptions): Promise<readonly PermissionDefinitionDTO[]> {
    return this.http.request<readonly PermissionDefinitionDTO[]>("/api/v1/permissions", { signal: options?.signal });
  }
  get_user_permissions(userId: string, branchId?: string, options?: RequestControlOptions): Promise<EffectivePermissionsResponse> {
    return this.http.request<EffectivePermissionsResponse>(
      `/api/v1/permissions/users/${encodeURIComponent(userId)}`,
      { query: branchId ? { branch_id: branchId } : undefined, signal: options?.signal },
    );
  }
  upsert_user_permission(userId: string, payload: UpsertUserPermissionRequest): Promise<unknown> {
    return this.http.request(`/api/v1/permissions/users/${encodeURIComponent(userId)}`, { method: "PUT", body: payload });
  }
  delete_user_permission(userId: string, permissionId: string): Promise<void> {
    return this.http.request<void>(`/api/v1/permissions/users/${encodeURIComponent(userId)}/${encodeURIComponent(permissionId)}`, { method: "DELETE" });
  }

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
  ): Promise<readonly OutboundSyncEventDTO[]> {
    return this.http.request<readonly OutboundSyncEventDTO[]>(
      "/api/v1/catalog/sync/events",
      {
        query: {
          ...(filters?.integration_id ? { integration_id: filters.integration_id } : {}),
          ...(filters?.entity_id ? { entity_id: filters.entity_id } : {}),
          ...(filters?.sync_status ? { sync_status: filters.sync_status } : {}),
          ...(filters?.entity_type ? { entity_type: filters.entity_type } : {}),
          ...(filters?.limit ? { limit: filters.limit } : {}),
        },
        signal: options?.signal,
      },
    );
  }
  list_sync_states(
    filters?: {
      readonly integration_id?: string;
      readonly entity_type?: OutboundEntityType;
      readonly entity_id?: string;
    },
    options?: RequestControlOptions,
  ): Promise<readonly PartnerSyncStateDTO[]> {
    return this.http.request<readonly PartnerSyncStateDTO[]>(
      "/api/v1/catalog/sync/states",
      {
        query: {
          ...(filters?.integration_id ? { integration_id: filters.integration_id } : {}),
          ...(filters?.entity_type ? { entity_type: filters.entity_type } : {}),
          ...(filters?.entity_id ? { entity_id: filters.entity_id } : {}),
        },
        signal: options?.signal,
      },
    );
  }
  list_circuit_breakers(options?: RequestControlOptions): Promise<readonly PartnerCircuitBreakerDTO[]> {
    return this.http.request<readonly PartnerCircuitBreakerDTO[]>(
      "/api/v1/catalog/sync/circuit-breakers",
      { signal: options?.signal },
    );
  }
  retry_sync_event(eventId: string): Promise<RetryEventResponse> {
    return this.http.request<RetryEventResponse>(
      `/api/v1/catalog/sync/events/${encodeURIComponent(eventId)}/retry`,
      { method: "POST" },
    );
  }
  resync_menu_item(
    menuItemId: string,
    payload: { readonly integration_ids?: readonly string[] },
  ): Promise<ResyncItemResponse> {
    return this.http.request<ResyncItemResponse>(
      `/api/v1/catalog/sync/resync-item/${encodeURIComponent(menuItemId)}`,
      { method: "POST", body: payload },
    );
  }
  run_sync_reconciliation(payload: {
    readonly integration_id?: string;
  }): Promise<readonly ReconciliationRunDTO[]> {
    return this.http.request<readonly ReconciliationRunDTO[]>(
      "/api/v1/catalog/sync/reconcile",
      { method: "POST", body: payload },
    );
  }
  list_reconciliation_runs(options?: RequestControlOptions): Promise<readonly ReconciliationRunDTO[]> {
    return this.http.request<readonly ReconciliationRunDTO[]>(
      "/api/v1/catalog/sync/reconcile/runs",
      { signal: options?.signal },
    );
  }

  /* Slice 5 (M2b) — Unified Action Feed & Owner Daily Brief */
  get_action_feed(
    params: ActionFeedQueryParams,
    options?: RequestControlOptions,
  ): Promise<ActionFeedResponse> {
    return this.http.request<ActionFeedResponse>("/api/v1/actions/feed", {
      query: {
        branch_id: params.branch_id,
        ...(params.status ? { status: params.status } : {}),
        ...(params.decision_type ? { decision_type: params.decision_type } : {}),
        ...(params.include_training ? { include_training: true } : {}),
      },
      signal: options?.signal,
    });
  }
  act_on_decision(
    decisionId: string,
    payload: ActOnDecisionRequest,
  ): Promise<ActOnDecisionResponse> {
    return this.http.request<ActOnDecisionResponse>(
      `/api/v1/actions/${encodeURIComponent(decisionId)}/act`,
      { method: "POST", body: payload },
    );
  }

  /* Slice 6 (M3) — Margin-Safe Promotions & Frozen Baseline Impact */
  preview_promo_guardrail(
    payload: PromoGuardrailPreviewRequest,
  ): Promise<PromoGuardrailPreviewResponse> {
    return this.http.request<PromoGuardrailPreviewResponse>(
      "/api/v1/promotions/guardrail-preview",
      { method: "POST", body: payload },
    );
  }
  freeze_promo_baseline(
    promotionId: string,
    payload: FreezeBaselineRequest,
  ): Promise<FrozenBaselineSnapshotDTO> {
    return this.http.request<FrozenBaselineSnapshotDTO>(
      `/api/v1/promotions/${encodeURIComponent(promotionId)}/freeze-baseline`,
      { method: "POST", body: payload },
    );
  }
  get_promo_impact(
    promotionId: string,
    branchId?: string,
    options?: RequestControlOptions,
  ): Promise<PromotionImpactResponse> {
    return this.http.request<PromotionImpactResponse>(
      `/api/v1/promotions/${encodeURIComponent(promotionId)}/impact`,
      { query: branchId ? { branch_id: branchId } : undefined, signal: options?.signal },
    );
  }
}
