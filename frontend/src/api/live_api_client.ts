import type { OrduraApiClient, RequestControlOptions } from "./api_client";
import { is_api_error } from "./api_error";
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
}
