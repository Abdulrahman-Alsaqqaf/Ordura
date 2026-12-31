import { is_finished_order, is_withdrawn_before_acceptance } from "@/features/cashier/order_ops_constants";
import { restaurant_amount } from "@/lib/format_money";
import {
  classifyYemenDaypartFromIso,
  toYemenLocalDate,
  YEMEN_DAYPARTS,
} from "@/features/forecasting/demand_profile";
import { demo_forecast } from "@/features/forecasting/demo_forecast";
import type { ActionFeedQueryParams, OrduraApiClient, RequestControlOptions } from "@/api/api_client";
import { ApiError } from "@/api/api_error";
import type {
  ActionFeedItemDTO,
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
  DecisionAuditEventDTO,
  FreezeBaselineRequest,
  FrozenBaselineSnapshotDTO,
  HealthResponse,
  ItemPartnerContributionDTO,
  ItemUnitEconomicsDTO,
  LoginRequest,
  LogoutResponse,
  MenuItemCreateRequest,
  MenuItemDTO,
  MenuItemUpdateRequest,
  OrderDetailDTO,
  OrdersListQuery,
  OrderStatusHistoryEntryDTO,
  OrderSummaryDTO,
  OrderSummaryStatsDTO,
  PaginatedMenuItemsResponse,
  PaginatedOrdersResponse,
  PaginatedPartnerMappingsResponse,
  PartnerCommercialScorecardResponse,
  PartnerCommissionTermDTO,
  PartnerMappingCreateRequest,
  PartnerMappingDTO,
  PartnerMappingUpdateRequest,
  PriceOverrideSuggestionDTO,
  PromoGuardrailLineDTO,
  PromoGuardrailPreviewRequest,
  PromoGuardrailPreviewResponse,
  PromotionImpactResponse,
  TokenResponse,
  TrustedStoreDTO,
  UnitEconomicsOverviewResponse,
  UnitEconomicsPartnerSummaryDTO,
  UpsertCategoryMarginDefaultRequest,
  UpsertItemUnitEconomicsRequest,
} from "@/api/api_types";
import type {
  EffectivePermissionsResponse,
  OperationalOrderStatus,
  OrderOperationEventDTO,
  OrderOperationsDetailDTO,
  OrderOperationsStateDTO,
  OrderOpsQueueQuery,
  OrderTransitionRequest,
  OrderTransitionResponse,
  PaginatedOrderOpsResponse,
} from "@/api/order_ops_types";
import type {
  OutboundSyncEventDTO,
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
  SettlementAuditEventDTO,
  SettlementDetailDTO,
  SettlementMutationResponse,
  SettlementOrderDTO,
  SettlementPaymentDTO,
  SettlementsListQuery,
  SettlementSummaryDTO,
} from "@/api/settlement_types";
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
} from "@/api/catalog_s5_types";
import { parse_decimal_micro, format_micro_decimal } from "@/features/cashier/settlement_constants";
import type { LoginResult } from "@/api/http_client";
import { validate_timezone_date_range } from "@/lib/format_datetime";
import { compare_money_strings } from "@/lib/format_money";
import {
  count_unicode_code_points,
  find_prohibited_char_kind,
  has_non_whitespace_c0_or_del,
  is_permitted_catalog_whitespace,
  is_strict_uuid,
  trim_python_whitespace,
} from "@/lib/text_validation";
import { create_seed_dataset, type MockSeedDataset } from "./seed_fixtures";

export interface MockApiClientOptions {
  readonly dataset?: MockSeedDataset;
  readonly onSessionInvalidated?: () => void;
  readonly initialUser?: CurrentUserResponse | null;
}

const MAX_MENU_ITEM_SKU_LENGTH = 64;
const MAX_MENU_ITEM_NAME_LENGTH = 255;
const MAX_MENU_ITEM_CATEGORY_LENGTH = 100;
const MAX_CATALOG_SEARCH_LENGTH = 128;
const MAX_EXTERNAL_STORE_ID_LENGTH = 150;
const MAX_RAW_ITEM_NAME_INPUT_LENGTH = 1024;
const MAX_NORMALIZED_NAME_KEY_LENGTH = 255;
const MAX_EXTERNAL_ITEM_ID_LENGTH = 128;
const MAX_ORDER_SEARCH_LENGTH = 128;
const MAX_SOURCE_CODE_LENGTH = 50;
const VALID_MATCH_METHODS = new Set(["EXTERNAL_ID", "NORMALIZED_NAME"]);
const VALID_ORDER_STATUSES = new Set([
  "NEW",
  "PENDING_CONFIRMATION",
  "PREPARING",
  "READY",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
  "CANCELLED",
]);
const VALID_ORDER_SORT_BY = new Set(["placed_at", "updated_at", "total_amount"]);
const VALID_ORDER_SORT_ORDER = new Set(["asc", "desc"]);

const ALLOWED_MENU_ITEM_CREATE_FIELDS = new Set([
  "internal_sku",
  "canonical_name_ar",
  "canonical_name_en",
  "category",
  "is_active",
]);
const ALLOWED_MENU_ITEM_UPDATE_FIELDS = new Set([
  "internal_sku",
  "canonical_name_ar",
  "canonical_name_en",
  "category",
  "is_active",
]);
const ALLOWED_PARTNER_MAPPING_CREATE_FIELDS = new Set([
  "integration_id",
  "external_store_id",
  "menu_item_id",
  "match_method",
  "external_item_id",
  "raw_item_name",
  "is_active",
]);
const ALLOWED_PARTNER_MAPPING_UPDATE_FIELDS = new Set(["menu_item_id", "is_active"]);

function clone_value<T>(value: T): T {
  return structuredClone(value);
}

/**
 * Deterministic Unicode code-point comparator matching PostgreSQL `LC_COLLATE = 'C'`
 * (UTF-8 byte order) and Backend offline tests (`test_phase3_bp1_catalog_normalization_and_items.py`).
 * Intentionally avoids `localeCompare` so ordering never varies across OS/ICU locales.
 */
function compare_codepoint_asc(a: string, b: string): number {
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    const cpA = a.codePointAt(i)!;
    const cpB = b.codePointAt(j)!;
    if (cpA !== cpB) {
      return cpA < cpB ? -1 : 1;
    }
    i += cpA > 0xffff ? 2 : 1;
    j += cpB > 0xffff ? 2 : 1;
  }
  if (i < a.length) return 1;
  if (j < b.length) return -1;
  return 0;
}

function validate_optional_catalog_list_text(
  raw: unknown,
  fieldName: string,
  maxLength: number,
  endpoint: string,
): string | null {
  if (raw === undefined || raw === null) {
    return null;
  }
  if (typeof raw !== "string") {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: `'${fieldName}' must be a string.`,
    });
  }
  if (raw.includes("\x00")) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: `'${fieldName}' must not contain NUL bytes.`,
    });
  }
  const cleaned = trim_python_whitespace(raw.normalize("NFC"));
  if (
    count_unicode_code_points(raw) > maxLength ||
    count_unicode_code_points(cleaned) > maxLength
  ) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: `'${fieldName}' exceeds maximum length of ${maxLength} characters.`,
    });
  }
  return cleaned === "" ? null : cleaned;
}

function assert_not_aborted(signal?: AbortSignal): void {
  if (signal?.aborted) {
    throw new DOMException("The operation was aborted.", "AbortError");
  }
}

function assert_valid_uuid(value: string, fieldName: string, endpoint: string): void {
  if (!is_strict_uuid(value)) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: `'${fieldName}' must be a valid UUID.`,
    });
  }
}

function assert_no_extra_fields(
  payload: object,
  allowedFields: ReadonlySet<string>,
  endpoint: string,
): void {
  const forbidden = Object.keys(payload).filter((key) => !allowedFields.has(key));
  if (forbidden.length > 0) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: `Extra inputs are not permitted: ${forbidden.join(", ")}`,
    });
  }
}

function is_non_whitespace_c0_or_del(ch: string): boolean {
  return has_non_whitespace_c0_or_del(ch);
}

function assert_no_prohibited_chars(
  value: string,
  options: { readonly allowZwnjZwj: boolean; readonly fieldName: string; readonly endpoint: string },
): void {
  const prohibited = find_prohibited_char_kind(value, options.allowZwnjZwj);
  if (prohibited === "control") {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint: options.endpoint,
      detail: `'${options.fieldName}' contains prohibited control character.`,
    });
  }
  if (prohibited === "surrogate") {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint: options.endpoint,
      detail: `'${options.fieldName}' contains prohibited surrogate codepoint.`,
    });
  }
  if (prohibited === "format") {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint: options.endpoint,
      detail: `'${options.fieldName}' contains prohibited format character.`,
    });
  }
}

function validate_catalog_sku(raw: unknown, endpoint: string): string {
  if (typeof raw !== "string") {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: "'internal_sku' must be a string.",
    });
  }
  const nfc = raw.normalize("NFC");
  for (const ch of nfc) {
    if (is_non_whitespace_c0_or_del(ch)) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "'internal_sku' contains prohibited control character.",
      });
    }
  }
  const cleaned = trim_python_whitespace(nfc);
  if (!cleaned) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: "'internal_sku' must be non-empty.",
    });
  }
  assert_no_prohibited_chars(cleaned, {
    allowZwnjZwj: false,
    fieldName: "internal_sku",
    endpoint,
  });
  if (cleaned.length > MAX_MENU_ITEM_SKU_LENGTH) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: `'internal_sku' exceeds maximum length of ${MAX_MENU_ITEM_SKU_LENGTH} characters.`,
    });
  }
  return cleaned;
}

function validate_catalog_display_text(
  raw: unknown,
  fieldName: string,
  maxLength: number,
  endpoint: string,
): string {
  if (typeof raw !== "string") {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: `'${fieldName}' must be a string.`,
    });
  }
  const nfc = raw.normalize("NFC");
  for (const ch of nfc) {
    if (is_non_whitespace_c0_or_del(ch)) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: `'${fieldName}' contains prohibited control character.`,
      });
    }
  }
  const cleaned = trim_python_whitespace(nfc);
  if (!cleaned) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: `'${fieldName}' must be non-empty.`,
    });
  }
  assert_no_prohibited_chars(cleaned, {
    allowZwnjZwj: true,
    fieldName,
    endpoint,
  });
  if (cleaned.length > maxLength) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: `'${fieldName}' exceeds maximum length of ${maxLength} characters.`,
    });
  }
  return cleaned;
}

function validate_external_store_id_input(raw: unknown, endpoint: string): string {
  if (typeof raw !== "string") {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: "'external_store_id' must be a string.",
    });
  }
  const nfc = raw.normalize("NFC");
  for (const ch of nfc) {
    if (is_non_whitespace_c0_or_del(ch)) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "'external_store_id' contains prohibited control character.",
      });
    }
  }
  const cleaned = trim_python_whitespace(nfc);
  if (!cleaned) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: "'external_store_id' must be non-empty.",
    });
  }
  assert_no_prohibited_chars(cleaned, {
    allowZwnjZwj: false,
    fieldName: "external_store_id",
    endpoint,
  });
  if (count_unicode_code_points(cleaned) > MAX_EXTERNAL_STORE_ID_LENGTH) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: `'external_store_id' exceeds maximum length of ${MAX_EXTERNAL_STORE_ID_LENGTH} characters.`,
    });
  }
  return cleaned;
}

/**
 * Mirrors Backend `normalize_catalog_item_name` (OAD-01 §3.1.أ, 8-step order).
 */
function normalize_oad01_catalog_name(raw: unknown, endpoint: string): string {
  if (typeof raw !== "string") {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: "Catalog item name must be a string.",
    });
  }
  if (count_unicode_code_points(raw) > MAX_RAW_ITEM_NAME_INPUT_LENGTH) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: `'raw_item_name' exceeds maximum length of ${MAX_RAW_ITEM_NAME_INPUT_LENGTH} characters.`,
    });
  }
  const nfc = raw.normalize("NFC");
  let normalizedSpaces = "";
  for (const ch of nfc) {
    normalizedSpaces += is_permitted_catalog_whitespace(ch) ? " " : ch;
  }
  const collapsed = normalizedSpaces.replace(/ +/g, " ").replace(/^ +| +$/g, "");
  assert_no_prohibited_chars(collapsed, {
    allowZwnjZwj: true,
    fieldName: "raw_item_name",
    endpoint,
  });
  const folded = collapsed.toLowerCase();
  if (!folded) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: "Normalized catalog item name cannot be empty.",
    });
  }
  if (count_unicode_code_points(folded) > MAX_NORMALIZED_NAME_KEY_LENGTH) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: `Normalized catalog item name exceeds maximum length of ${MAX_NORMALIZED_NAME_KEY_LENGTH} characters.`,
    });
  }
  return folded;
}

/**
 * Mirrors Backend `normalize_optional_external_item_id` (OAD-01 §3.1.ب).
 * Preserves case, leading zeros, punctuation, and internal whitespace verbatim.
 */
function normalize_oad01_external_item_id(raw: unknown, endpoint: string): string {
  if (typeof raw !== "string") {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: "External item ID must be a string.",
    });
  }
  const nfc = raw.normalize("NFC");
  for (const ch of nfc) {
    if (is_non_whitespace_c0_or_del(ch)) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "External item ID contains prohibited control character.",
      });
    }
  }
  const cleaned = trim_python_whitespace(nfc);
  if (!cleaned) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: "External item ID cannot be empty after trimming.",
    });
  }
  assert_no_prohibited_chars(cleaned, {
    allowZwnjZwj: false,
    fieldName: "external_item_id",
    endpoint,
  });
  if (count_unicode_code_points(cleaned) > MAX_EXTERNAL_ITEM_ID_LENGTH) {
    throw new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint,
      detail: `External item ID exceeds maximum length of ${MAX_EXTERNAL_ITEM_ID_LENGTH} characters.`,
    });
  }
  return cleaned;
}

function to_order_summary(detail: OrderDetailDTO): OrderSummaryDTO {
  return {
    id: detail.id,
    external_order_id: detail.external_order_id,
    source_id: detail.source_id,
    source_code: detail.source_code,
    source_name: detail.source_name,
    branch_id: detail.branch_id,
    branch_code: detail.branch_code,
    branch_name: detail.branch_name,
    status: detail.status,
    placed_at: detail.placed_at,
    status_event_time: detail.status_event_time,
    updated_at: detail.updated_at,
    currency: detail.currency,
    total_amount: detail.total_amount,
    delivery_fee: detail.delivery_fee ?? null,
    items_count: detail.items_count,
    has_quality_warning: detail.has_quality_warning,
    status_conflict: detail.status_conflict,
  };
}

function paginate<T>(items: readonly T[], page = 1, pageSize = 20) {
  const safePage = Math.max(1, page);
  const safePageSize = Math.min(100, Math.max(1, pageSize));
  const total = items.length;
  const total_pages = total === 0 ? 0 : Math.ceil(total / safePageSize);
  const offset = (safePage - 1) * safePageSize;
  return {
    items: items.slice(offset, offset + safePageSize).map(clone_value),
    total,
    page: safePage,
    page_size: safePageSize,
    total_pages,
  };
}

function generate_mock_uuid(counter: number): string {
  const suffix = counter.toString(16).padStart(12, "0");
  return `dddddddd-dddd-4ddd-8ddd-${suffix}`;
}

export class MockApiClient implements OrduraApiClient {
  readonly mode = "mock" as const;

  private readonly dataset: MockSeedDataset;
  private readonly onSessionInvalidated?: () => void;
  private currentUser: CurrentUserResponse | null;
  private accessToken: string | null = null;
  private idCounter = 1;

  constructor(options: MockApiClientOptions = {}) {
    this.dataset = options.dataset ?? create_seed_dataset();
    this.onSessionInvalidated = options.onSessionInvalidated;
    this.currentUser = options.initialUser ? clone_value(options.initialUser) : null;
    if (this.currentUser) {
      this.accessToken = `mock-token-${this.currentUser.id}`;
    }
  }

  /**
   * Test-only helper for Vitest edge cases (e.g., BRANCH_SUPERVISOR with zero assigned branches).
   */
  set_active_user_override_for_test(user: CurrentUserResponse | null): void {
    this.onSessionInvalidated?.();
    this.currentUser = user ? clone_value(user) : null;
    this.accessToken = user ? `mock-token-${user.id}` : null;
  }

  async get_platform_overview(): Promise<import("@/api/api_types").PlatformOverviewDTO> {
    return {
      restaurants: ["حازم", "كاسل"].map((name, index) => ({
        id: `platform-restaurant-${index}`,
        name,
        is_active: true,
        created_at: "2026-06-01T00:00:00Z",
        branches: [{ id: `platform-branch-${index}`, name: `فرع ${name}`, code: `B${index}`, district: "حدة", is_active: true }],
        apps: [{ source_code: "mock_partner_a", source_name: "وصّلي", is_active: index === 0 }],
        active_users_by_role: { RESTAURANT_ADMIN: 1, CASHIER: 2 },
      })),
    };
  }

  async list_platform_audit_events(): Promise<import("@/api/api_types").PlatformAuditEventDTO[]> {
    return [
      { id: "audit-1", created_at: "2026-12-30T09:00:00Z", action: "USER_LOGIN_FAILED", status: "FAILURE", restaurant_name: "حازم" },
      { id: "audit-2", created_at: "2026-12-30T08:00:00Z", action: "SETTLEMENT_CREATED", status: "SUCCESS", restaurant_name: "كاسل" },
    ];
  }

  async get_health(options?: RequestControlOptions): Promise<HealthResponse> {
    assert_not_aborted(options?.signal);
    return {
      status: "healthy",
      service: "ORDURA Ingestion & Analytics API (Mock)",
      environment: "mock",
      version: "0.1.0",
      database: {
        connected: true,
        details: "In-memory synthetic mock store (T53)",
      },
    };
  }

  async login(payload: LoginRequest): Promise<LoginResult> {
    // MAJ-4 / O-3: Match HttpClient fail-closed switch semantics — clear any previous
    // authenticated session BEFORE evaluating new credentials so a failed login never
    // leaves MockApiClient and AuthProvider in divergent states.
    if (this.currentUser !== null || this.accessToken !== null) {
      this.currentUser = null;
      this.accessToken = null;
      this.onSessionInvalidated?.();
    }

    const emailNormalized = payload.email.trim().toLowerCase();
    const match = this.dataset.accounts.find(
      (account) => account.user.email.toLowerCase() === emailNormalized,
    );

    if (!match || !match.user.is_active || payload.password !== match.password) {
      throw new ApiError({
        status: 401,
        code: "UNAUTHORIZED",
        endpoint: "/api/v1/auth/login",
        detail: "Invalid email or password",
      });
    }

    this.currentUser = clone_value(match.user);
    this.accessToken = `mock-access-${match.user.id}-${++this.idCounter}`;

    const token: TokenResponse = {
      access_token: this.accessToken,
      token_type: "bearer",
      expires_in: 900,
      user_id: match.user.id,
      email: match.user.email,
      full_name: match.user.full_name,
      role: match.user.role,
      tenant_id: match.user.tenant_id ?? null,
    };

    return {
      token,
      user: clone_value(this.currentUser),
    };
  }

  async refresh_session(): Promise<TokenResponse> {
    if (!this.currentUser) {
      throw new ApiError({
        status: 401,
        code: "UNAUTHORIZED",
        endpoint: "/api/v1/auth/refresh",
        detail: "No active mock session",
      });
    }

    this.accessToken = `mock-access-${this.currentUser.id}-${++this.idCounter}`;
    return {
      access_token: this.accessToken,
      token_type: "bearer",
      expires_in: 900,
      user_id: this.currentUser.id,
      email: this.currentUser.email,
      full_name: this.currentUser.full_name,
      role: this.currentUser.role,
      tenant_id: this.currentUser.tenant_id ?? null,
    };
  }

  async bootstrap_session(): Promise<CurrentUserResponse | null> {
    if (!this.currentUser || !this.accessToken) {
      return null;
    }
    return clone_value(this.currentUser);
  }

  async get_current_user(options?: RequestControlOptions): Promise<CurrentUserResponse> {
    assert_not_aborted(options?.signal);
    const user = this.require_authenticated_user("/api/v1/auth/me");
    return clone_value(user);
  }

  async logout(): Promise<LogoutResponse> {
    try {
      return { status: "logged_out" };
    } finally {
      this.currentUser = null;
      this.accessToken = null;
      this.onSessionInvalidated?.();
    }
  }

  async list_branches(options?: RequestControlOptions): Promise<BranchSummaryDTO[]> {
    assert_not_aborted(options?.signal);
    const user = this.require_restaurant_user("/api/v1/branches");
    const allowedBranchIds = this.get_authorized_branch_ids(user);
    return this.dataset.branches
      .filter((entry) => entry.tenantId === user.tenant_id && allowedBranchIds.has(entry.branch.id))
      .map((entry) => clone_value(entry.branch))
      .sort((a, b) => a.code.localeCompare(b.code) || a.id.localeCompare(b.id));
  }

  async list_active_integrations(
    options?: RequestControlOptions,
  ): Promise<ActiveIntegrationSummaryDTO[]> {
    assert_not_aborted(options?.signal);
    const user = this.require_restaurant_user("/api/v1/integrations/active");
    return this.dataset.integrations
      .filter((entry) => entry.tenantId === user.tenant_id && entry.integration.is_active)
      .map((entry) => clone_value(entry.integration))
      .sort(
        (a, b) =>
          a.source_code.localeCompare(b.source_code) ||
          a.integration_id.localeCompare(b.integration_id),
      );
  }

  async list_orders(
    query: OrdersListQuery = {},
    options?: RequestControlOptions,
  ): Promise<PaginatedOrdersResponse> {
    assert_not_aborted(options?.signal);
    const endpoint = "/api/v1/orders";
    const user = this.require_restaurant_user(endpoint);

    if (query.page !== undefined && (!Number.isInteger(query.page) || query.page < 1)) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "page must be an integer >= 1",
      });
    }

    if (
      query.page_size !== undefined &&
      (!Number.isInteger(query.page_size) || query.page_size < 1 || query.page_size > 100)
    ) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "page_size must be an integer between 1 and 100",
      });
    }

    if (query.status !== undefined && query.status !== null) {
      for (const item of query.status) {
        if (!VALID_ORDER_STATUSES.has(item)) {
          throw new ApiError({
            status: 422,
            code: "VALIDATION_ERROR",
            endpoint,
            detail: `Unsupported canonical order status: '${item}'`,
          });
        }
      }
    }

    if (query.branch_id !== undefined && query.branch_id !== null) {
      assert_valid_uuid(query.branch_id, "branch_id", endpoint);
    }

    if (query.source_id !== undefined && query.source_id !== null) {
      assert_valid_uuid(query.source_id, "source_id", endpoint);
    }

    if (query.source_code !== undefined && query.source_code !== null) {
      if (query.source_code.length < 1 || query.source_code.length > MAX_SOURCE_CODE_LENGTH) {
        throw new ApiError({
          status: 422,
          code: "VALIDATION_ERROR",
          endpoint,
          detail: `source_code must be between 1 and ${MAX_SOURCE_CODE_LENGTH} characters`,
        });
      }
    }

    if (query.search !== undefined && query.search !== null && query.search.length > MAX_ORDER_SEARCH_LENGTH) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: `search must not exceed ${MAX_ORDER_SEARCH_LENGTH} characters`,
      });
    }

    if (query.sort_by !== undefined && !VALID_ORDER_SORT_BY.has(query.sort_by)) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: `Unsupported sort_by value: '${String(query.sort_by)}'`,
      });
    }

    if (query.sort_order !== undefined && !VALID_ORDER_SORT_ORDER.has(query.sort_order)) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: `Unsupported sort_order value: '${String(query.sort_order)}'`,
      });
    }

    if (query.source_code && query.source_id) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "source_code and source_id are mutually exclusive",
      });
    }

    const rangeCheck = validate_timezone_date_range(query.placed_from, query.placed_to);
    if (!rangeCheck.valid) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail:
          rangeCheck.errorCode === "NAIVE_DATETIME"
            ? "placed_from and placed_to must include an explicit timezone offset"
            : "placed_from must be less than or equal to placed_to",
      });
    }

    const allowedBranchIds = this.get_authorized_branch_ids(user);
    if (query.branch_id && !allowedBranchIds.has(query.branch_id)) {
      throw new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint,
        detail: "Forbidden branch filter",
      });
    }

    const statusFilter = query.status && query.status.length > 0 ? new Set(query.status) : null;
    const searchLower = query.search?.trim().toLowerCase() ?? "";
    const placedFromMs = query.placed_from ? Date.parse(query.placed_from) : null;
    const placedToMs = query.placed_to ? Date.parse(query.placed_to) : null;

    const filtered = this.dataset.orders
      .filter((entry) => entry.tenantId === user.tenant_id)
      .filter((entry) => allowedBranchIds.has(entry.detail.branch_id))
      .filter((entry) => (query.branch_id ? entry.detail.branch_id === query.branch_id : true))
      .filter((entry) => (statusFilter ? statusFilter.has(entry.detail.status) : true))
      .filter((entry) =>
        query.source_code ? entry.detail.source_code === query.source_code : true,
      )
      .filter((entry) => (query.source_id ? entry.detail.source_id === query.source_id : true))
      .filter((entry) =>
        searchLower ? entry.detail.external_order_id.toLowerCase().includes(searchLower) : true,
      )
      .filter((entry) => {
        const placedMs = Date.parse(entry.detail.placed_at);
        if (placedFromMs !== null && placedMs < placedFromMs) return false;
        if (placedToMs !== null && placedMs > placedToMs) return false;
        return true;
      })
      .filter((entry) =>
        typeof query.has_quality_warning === "boolean"
          ? entry.detail.has_quality_warning === query.has_quality_warning
          : true,
      )
      .filter((entry) =>
        typeof query.status_conflict === "boolean"
          ? entry.detail.status_conflict === query.status_conflict
          : true,
      )
      .map((entry) => to_order_summary(entry.detail));

    const sortBy = query.sort_by ?? "placed_at";
    const sortDir = query.sort_order === "asc" ? 1 : -1;

    filtered.sort((a, b) => {
      let comparison = 0;
      if (sortBy === "total_amount") {
        comparison = compare_money_strings(restaurant_amount(a) ?? "0.000", restaurant_amount(b) ?? "0.000");
      } else if (sortBy === "updated_at") {
        comparison = Date.parse(a.updated_at) - Date.parse(b.updated_at);
      } else {
        comparison = Date.parse(a.placed_at) - Date.parse(b.placed_at);
      }
      if (comparison !== 0) {
        return comparison * sortDir;
      }
      return a.id.localeCompare(b.id) * sortDir;
    });

    return paginate(filtered, query.page, query.page_size);
  }

  async get_order_summary(
    query: { branch_id?: string; days?: number; include_training?: boolean } = {},
    options?: RequestControlOptions,
  ): Promise<OrderSummaryStatsDTO> {
    assert_not_aborted(options?.signal);
    const endpoint = "/api/v1/orders/summary";
    const user = this.require_restaurant_user(endpoint);
    const days = query.days ?? 30;
    if (!Number.isInteger(days) || days < 1 || days > 365) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "days must be between 1 and 365",
      });
    }
    const allowedBranchIds = this.get_authorized_branch_ids(user);
    if (query.branch_id) {
      assert_valid_uuid(query.branch_id, "branch_id", endpoint);
      if (!allowedBranchIds.has(query.branch_id)) {
        throw new ApiError({
          status: 403,
          code: "FORBIDDEN",
          endpoint,
          detail: "Forbidden branch filter",
        });
      }
    }
    const matching = this.dataset.orders
      .filter((entry) => entry.tenantId === user.tenant_id)
      .filter((entry) => allowedBranchIds.has(entry.detail.branch_id))
      .filter((entry) => (query.branch_id ? entry.detail.branch_id === query.branch_id : true))
      .map((entry) => entry.detail);

    let anchorLocal = toYemenLocalDate(new Date().toISOString());
    if (matching.length > 0) {
      let latestOrderLocal = "";
      for (const order of matching) {
        const d = toYemenLocalDate(order.placed_at);
        if (d > latestOrderLocal) latestOrderLocal = d;
      }
      if (latestOrderLocal && latestOrderLocal < anchorLocal) {
        anchorLocal = latestOrderLocal;
      }
    }
    const todayLocal = anchorLocal;
    const todayMs = Date.parse(`${todayLocal}T00:00:00Z`);
    const periodStartIso = new Date(todayMs - (days - 1) * 86_400_000).toISOString().slice(0, 10);

    const statusCounts: Record<string, number> = {};
    const partnerTotals = new Map<string, { name: string; count: number }>();
    const bucketOrders = new Map<string, number>();
    const bucketMicro = new Map<string, bigint>();
    let activeOrdersCount = 0;
    let attentionCount = 0;
    let todayOrdersCount = 0;
    let todayMicro = 0n;
    let periodOrdersCount = 0;
    let periodMicro = 0n;

    for (const order of matching) {
      if (order.status !== "DELIVERED" && order.status !== "CANCELLED") activeOrdersCount++;
      if (order.has_quality_warning || order.status_conflict) attentionCount++;
      const localDate = toYemenLocalDate(order.placed_at);
      if (localDate >= periodStartIso && localDate <= todayLocal) {
        statusCounts[order.status] = (statusCounts[order.status] ?? 0) + 1;
        const existingPartner = partnerTotals.get(order.source_code);
        if (existingPartner) existingPartner.count++;
        else partnerTotals.set(order.source_code, { name: order.source_name, count: 1 });
        const netStr =
          order.status !== "CANCELLED" && order.currency === "YER"
            ? (restaurant_amount(order) ?? "0.000")
            : "0.000";
        const micro = BigInt(netStr.replace(".", ""));
        const localHour = new Date(Date.parse(order.placed_at) + 3 * 3_600_000)
          .toISOString()
          .slice(11, 13);
        const key = days === 1 ? `${localHour}:00` : localDate;
        bucketOrders.set(key, (bucketOrders.get(key) ?? 0) + 1);
        bucketMicro.set(key, (bucketMicro.get(key) ?? 0n) + micro);
        const partnerKey = `${order.source_code}|${key}`;
        bucketOrders.set(partnerKey, (bucketOrders.get(partnerKey) ?? 0) + 1);
        bucketMicro.set(partnerKey, (bucketMicro.get(partnerKey) ?? 0n) + micro);
        periodOrdersCount++;
        periodMicro += micro;
        if (localDate === todayLocal) {
          todayOrdersCount++;
          todayMicro += micro;
        }
      }
    }

    const fmtMicro = (m: bigint) =>
      `${(m / 1000n).toString()}.${(m % 1000n).toString().padStart(3, "0")}`;
    const totalOrders = matching.length;
    const keys: string[] = [];
    if (days === 1) {
      for (let h = 0; h < 24; h++) keys.push(`${String(h).padStart(2, "0")}:00`);
    } else {
      for (let i = 0; i < days; i++) {
        keys.push(new Date(todayMs - (days - 1 - i) * 86_400_000).toISOString().slice(0, 10));
      }
    }

    const series_of = (prefix: string) =>
      keys.map((k) => ({
        bucket_label: k,
        orders_count: bucketOrders.get(prefix + k) ?? 0,
        revenue_yer: fmtMicro(bucketMicro.get(prefix + k) ?? 0n),
      }));

    const partnerCounts = [...partnerTotals.entries()]
      .sort((a, b) => b[1].count - a[1].count || a[0].localeCompare(b[0]))
      .map(([source_code, info]) => ({
        source_code,
        source_name: info.name,
        order_count: info.count,
        share_pct: Math.round((info.count / periodOrdersCount) * 1000) / 10,
        trend_series: series_of(`${source_code}|`),
      }));

    return {
      total_orders: totalOrders,
      active_orders_count: activeOrdersCount,
      attention_count: attentionCount,
      today_orders_count: todayOrdersCount,
      today_revenue_yer: fmtMicro(todayMicro),
      period_orders_count: periodOrdersCount,
      period_revenue_yer: fmtMicro(periodMicro),
      days,
      timezone: "Asia/Aden",
      status_counts: statusCounts,
      partner_counts: partnerCounts,
      trend_series: series_of(""),
      data_mode: "live",
    };
  }

  async get_order_detail(
    orderId: string,
    options?: RequestControlOptions,
  ): Promise<OrderDetailDTO> {
    assert_not_aborted(options?.signal);
    const endpoint = `/api/v1/orders/${orderId}`;
    const user = this.require_restaurant_user(endpoint);
    assert_valid_uuid(orderId, "order_id", endpoint);
    const entry = this.find_authorized_order(user, orderId, endpoint);
    const detail = clone_value(entry.detail);
    if (detail.items) {
      detail.items.sort((a, b) => a.line_no - b.line_no || a.id.localeCompare(b.id));
    }
    return detail;
  }

  async get_order_history(
    orderId: string,
    options?: RequestControlOptions,
  ): Promise<OrderStatusHistoryEntryDTO[]> {
    assert_not_aborted(options?.signal);
    const endpoint = `/api/v1/orders/${orderId}/history`;
    const user = this.require_restaurant_user(endpoint);
    assert_valid_uuid(orderId, "order_id", endpoint);
    const entry = this.find_authorized_order(user, orderId, endpoint);
    return entry.history
      .map(clone_value)
      .sort(
        (a, b) =>
          Date.parse(a.event_time) - Date.parse(b.event_time) ||
          Date.parse(a.received_at) - Date.parse(b.received_at) ||
          a.id.localeCompare(b.id),
      );
  }

  async list_catalog_items(
    query: CatalogItemsListQuery = {},
    options?: RequestControlOptions,
  ): Promise<PaginatedMenuItemsResponse> {
    assert_not_aborted(options?.signal);
    const endpoint = "/api/v1/catalog/items";
    const user = this.require_restaurant_user(endpoint);

    if (query.page !== undefined && (!Number.isInteger(query.page) || query.page < 1)) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "page must be an integer >= 1",
      });
    }

    if (
      query.page_size !== undefined &&
      (!Number.isInteger(query.page_size) || query.page_size < 1 || query.page_size > 100)
    ) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "page_size must be an integer between 1 and 100",
      });
    }

    if (
      query.is_active !== undefined &&
      query.is_active !== null &&
      typeof query.is_active !== "boolean"
    ) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "'is_active' must be a boolean.",
      });
    }

    const exactCategory = validate_optional_catalog_list_text(
      query.category,
      "category",
      MAX_MENU_ITEM_CATEGORY_LENGTH,
      endpoint,
    );
    const cleanedSearch = validate_optional_catalog_list_text(
      query.search,
      "search",
      MAX_CATALOG_SEARCH_LENGTH,
      endpoint,
    );
    const searchLower = cleanedSearch ? cleanedSearch.toLowerCase() : "";

    const filtered = this.dataset.menuItems
      .filter((entry) => entry.tenantId === user.tenant_id)
      .filter((entry) =>
        typeof query.is_active === "boolean" ? entry.item.is_active === query.is_active : true,
      )
      .filter((entry) => (exactCategory ? entry.item.category === exactCategory : true))
      .filter((entry) => {
        if (!searchLower) return true;
        return (
          entry.item.internal_sku.normalize("NFC").toLowerCase().includes(searchLower) ||
          entry.item.canonical_name_ar.normalize("NFC").toLowerCase().includes(searchLower) ||
          (entry.item.canonical_name_en?.normalize("NFC").toLowerCase().includes(searchLower) ??
            false)
        );
      })
      .map((entry) => clone_value(entry.item))
      .sort(
        (a, b) =>
          Number(b.is_active) - Number(a.is_active) ||
          compare_codepoint_asc(a.canonical_name_ar, b.canonical_name_ar) ||
          compare_codepoint_asc(a.id, b.id),
      );

    return paginate(filtered, query.page, query.page_size);
  }

  async get_catalog_item(
    menuItemId: string,
    options?: RequestControlOptions,
  ): Promise<MenuItemDTO> {
    assert_not_aborted(options?.signal);
    const endpoint = `/api/v1/catalog/items/${menuItemId}`;
    const user = this.require_restaurant_user(endpoint);
    assert_valid_uuid(menuItemId, "menu_item_id", endpoint);
    const normalizedId = menuItemId.toLowerCase();
    const entry = this.dataset.menuItems.find(
      (record) =>
        record.tenantId === user.tenant_id && record.item.id.toLowerCase() === normalizedId,
    );
    if (!entry) {
      throw new ApiError({
        status: 404,
        code: "NOT_FOUND",
        endpoint,
        detail: "Menu item not found",
      });
    }
    return clone_value(entry.item);
  }

  async create_catalog_item(payload: MenuItemCreateRequest): Promise<MenuItemDTO> {
    const endpoint = "/api/v1/catalog/items";
    const user = this.require_restaurant_admin(endpoint);
    assert_no_extra_fields(payload, ALLOWED_MENU_ITEM_CREATE_FIELDS, endpoint);

    const sku = validate_catalog_sku(payload.internal_sku, endpoint);
    const nameAr = validate_catalog_display_text(
      payload.canonical_name_ar,
      "canonical_name_ar",
      MAX_MENU_ITEM_NAME_LENGTH,
      endpoint,
    );

    const nameEn =
      payload.canonical_name_en === undefined || payload.canonical_name_en === null
        ? null
        : validate_catalog_display_text(
            payload.canonical_name_en,
            "canonical_name_en",
            MAX_MENU_ITEM_NAME_LENGTH,
            endpoint,
          );

    const category =
      payload.category === undefined || payload.category === null
        ? null
        : validate_catalog_display_text(
            payload.category,
            "category",
            MAX_MENU_ITEM_CATEGORY_LENGTH,
            endpoint,
          );

    if (payload.is_active !== undefined && typeof payload.is_active !== "boolean") {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "'is_active' must be a boolean.",
      });
    }

    // Matches PostgreSQL `uq_menu_items_tenant_sku` exact case-sensitive uniqueness (m-2).
    const duplicate = this.dataset.menuItems.some(
      (record) => record.tenantId === user.tenant_id && record.item.internal_sku === sku,
    );
    if (duplicate) {
      throw new ApiError({
        status: 409,
        code: "CONFLICT",
        endpoint,
        detail: "Duplicate internal_sku for this tenant",
      });
    }

    const now = new Date().toISOString();
    const created: MenuItemDTO = {
      id: generate_mock_uuid(++this.idCounter),
      internal_sku: sku,
      canonical_name_ar: nameAr,
      canonical_name_en: nameEn,
      category,
      is_active: payload.is_active ?? true,
      created_at: now,
      updated_at: now,
    };

    this.dataset.menuItems.push({ tenantId: user.tenant_id as string, item: created });
    return clone_value(created);
  }

  async update_catalog_item(
    menuItemId: string,
    payload: MenuItemUpdateRequest,
  ): Promise<MenuItemDTO> {
    const endpoint = `/api/v1/catalog/items/${menuItemId}`;
    const user = this.require_restaurant_admin(endpoint);
    assert_valid_uuid(menuItemId, "menu_item_id", endpoint);
    assert_no_extra_fields(payload, ALLOWED_MENU_ITEM_UPDATE_FIELDS, endpoint);

    const rawKeys = Object.keys(payload);
    if (rawKeys.length === 0) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "Update payload cannot be empty",
      });
    }

    const rawRecord = payload as Record<string, unknown>;
    if (
      rawRecord.internal_sku === null ||
      rawRecord.canonical_name_ar === null ||
      rawRecord.is_active === null
    ) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "internal_sku, canonical_name_ar, and is_active cannot be null",
      });
    }

    const nextSku =
      "internal_sku" in payload ? validate_catalog_sku(payload.internal_sku, endpoint) : undefined;
    const nextNameAr =
      "canonical_name_ar" in payload
        ? validate_catalog_display_text(
            payload.canonical_name_ar,
            "canonical_name_ar",
            MAX_MENU_ITEM_NAME_LENGTH,
            endpoint,
          )
        : undefined;
    const hasNameEn = "canonical_name_en" in payload;
    const nextNameEn =
      hasNameEn && payload.canonical_name_en !== null
        ? validate_catalog_display_text(
            payload.canonical_name_en,
            "canonical_name_en",
            MAX_MENU_ITEM_NAME_LENGTH,
            endpoint,
          )
        : null;
    const hasCategory = "category" in payload;
    const nextCategory =
      hasCategory && payload.category !== null
        ? validate_catalog_display_text(
            payload.category,
            "category",
            MAX_MENU_ITEM_CATEGORY_LENGTH,
            endpoint,
          )
        : null;

    if ("is_active" in payload && typeof payload.is_active !== "boolean") {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "'is_active' must be a boolean.",
      });
    }

    const normalizedId = menuItemId.toLowerCase();
    const entry = this.dataset.menuItems.find(
      (record) =>
        record.tenantId === user.tenant_id && record.item.id.toLowerCase() === normalizedId,
    );
    if (!entry) {
      throw new ApiError({
        status: 404,
        code: "NOT_FOUND",
        endpoint,
        detail: "Menu item not found",
      });
    }

    if (nextSku !== undefined) {
      const duplicate = this.dataset.menuItems.some(
        (record) =>
          record.tenantId === user.tenant_id &&
          record.item.id.toLowerCase() !== normalizedId &&
          record.item.internal_sku === nextSku,
      );
      if (duplicate) {
        throw new ApiError({
          status: 409,
          code: "CONFLICT",
          endpoint,
          detail: "Duplicate internal_sku for this tenant",
        });
      }
      entry.item.internal_sku = nextSku;
    }

    if (nextNameAr !== undefined) {
      entry.item.canonical_name_ar = nextNameAr;
    }

    if (hasNameEn) {
      entry.item.canonical_name_en = nextNameEn;
    }

    if (hasCategory) {
      entry.item.category = nextCategory;
    }

    if (payload.is_active !== undefined) {
      entry.item.is_active = payload.is_active;
    }

    entry.item.updated_at = new Date().toISOString();

    for (const mappingEntry of this.dataset.mappings) {
      if (
        mappingEntry.tenantId === user.tenant_id &&
        mappingEntry.mapping.menu_item_id.toLowerCase() === normalizedId
      ) {
        mappingEntry.mapping.menu_item_sku = entry.item.internal_sku;
        mappingEntry.mapping.menu_item_name_ar = entry.item.canonical_name_ar;
        mappingEntry.mapping.menu_item_is_active = entry.item.is_active;
      }
    }

    return clone_value(entry.item);
  }

  async list_catalog_stores(
    query: CatalogStoresListQuery = {},
    options?: RequestControlOptions,
  ): Promise<TrustedStoreDTO[]> {
    assert_not_aborted(options?.signal);
    const endpoint = "/api/v1/catalog/stores";
    const user = this.require_restaurant_user(endpoint);

    let normalizedIntegrationId: string | null = null;
    if (query.integration_id !== undefined && query.integration_id !== null) {
      if (typeof query.integration_id !== "string") {
        throw new ApiError({
          status: 422,
          code: "VALIDATION_ERROR",
          endpoint,
          detail: "'integration_id' must be a valid UUID.",
        });
      }
      assert_valid_uuid(query.integration_id, "integration_id", endpoint);
      normalizedIntegrationId = query.integration_id.toLowerCase();
    }

    let normalizedBranchId: string | null = null;
    if (query.branch_id !== undefined && query.branch_id !== null) {
      if (typeof query.branch_id !== "string") {
        throw new ApiError({
          status: 422,
          code: "VALIDATION_ERROR",
          endpoint,
          detail: "'branch_id' must be a valid UUID.",
        });
      }
      assert_valid_uuid(query.branch_id, "branch_id", endpoint);
      normalizedBranchId = query.branch_id.toLowerCase();
    }

    if (
      query.is_active !== undefined &&
      query.is_active !== null &&
      typeof query.is_active !== "boolean"
    ) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "'is_active' must be a boolean.",
      });
    }

    const allowedBranchIdsLower = new Set(
      Array.from(this.get_authorized_branch_ids(user), (id) => id.toLowerCase()),
    );

    if (normalizedBranchId && !allowedBranchIdsLower.has(normalizedBranchId)) {
      throw new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint,
        detail: "Access to the requested branch is not permitted.",
      });
    }

    // Authoritative Backend ordering (`partner_mapping_service.py:L428-L433`):
    // (source_code ASC, branch_code ASC, external_store_id ASC, id ASC)
    return this.dataset.stores
      .filter((entry) => entry.tenantId === user.tenant_id)
      .filter((entry) => allowedBranchIdsLower.has(entry.store.branch_id.toLowerCase()))
      .filter((entry) =>
        normalizedIntegrationId
          ? entry.store.integration_id.toLowerCase() === normalizedIntegrationId
          : true,
      )
      .filter((entry) =>
        normalizedBranchId ? entry.store.branch_id.toLowerCase() === normalizedBranchId : true,
      )
      .filter((entry) =>
        typeof query.is_active === "boolean" ? entry.store.is_active === query.is_active : true,
      )
      .map((entry) => clone_value(entry.store))
      .sort(
        (a, b) =>
          compare_codepoint_asc(a.source_code, b.source_code) ||
          compare_codepoint_asc(a.branch_code, b.branch_code) ||
          compare_codepoint_asc(a.external_store_id, b.external_store_id) ||
          compare_codepoint_asc(a.id, b.id),
      );
  }

  async list_partner_mappings(
    query: CatalogMappingsListQuery = {},
    options?: RequestControlOptions,
  ): Promise<PaginatedPartnerMappingsResponse> {
    assert_not_aborted(options?.signal);
    const endpoint = "/api/v1/catalog/mappings";
    const user = this.require_restaurant_user(endpoint);

    if (query.page !== undefined) {
      if (typeof query.page !== "number" || !Number.isInteger(query.page) || query.page < 1) {
        throw new ApiError({
          status: 422,
          code: "VALIDATION_ERROR",
          endpoint,
          detail: "'page' must be an integer >= 1.",
        });
      }
    }

    if (query.page_size !== undefined) {
      if (
        typeof query.page_size !== "number" ||
        !Number.isInteger(query.page_size) ||
        query.page_size < 1 ||
        query.page_size > 100
      ) {
        throw new ApiError({
          status: 422,
          code: "VALIDATION_ERROR",
          endpoint,
          detail: "'page_size' must be an integer between 1 and 100.",
        });
      }
    }

    let normalizedIntegrationId: string | null = null;
    if (query.integration_id !== undefined && query.integration_id !== null) {
      if (typeof query.integration_id !== "string") {
        throw new ApiError({
          status: 422,
          code: "VALIDATION_ERROR",
          endpoint,
          detail: "'integration_id' must be a valid UUID.",
        });
      }
      assert_valid_uuid(query.integration_id, "integration_id", endpoint);
      normalizedIntegrationId = query.integration_id.toLowerCase();
    }

    let normalizedBranchId: string | null = null;
    if (query.branch_id !== undefined && query.branch_id !== null) {
      if (typeof query.branch_id !== "string") {
        throw new ApiError({
          status: 422,
          code: "VALIDATION_ERROR",
          endpoint,
          detail: "'branch_id' must be a valid UUID.",
        });
      }
      assert_valid_uuid(query.branch_id, "branch_id", endpoint);
      normalizedBranchId = query.branch_id.toLowerCase();
    }

    let normalizedMenuItemId: string | null = null;
    if (query.menu_item_id !== undefined && query.menu_item_id !== null) {
      if (typeof query.menu_item_id !== "string") {
        throw new ApiError({
          status: 422,
          code: "VALIDATION_ERROR",
          endpoint,
          detail: "'menu_item_id' must be a valid UUID.",
        });
      }
      assert_valid_uuid(query.menu_item_id, "menu_item_id", endpoint);
      normalizedMenuItemId = query.menu_item_id.toLowerCase();
    }

    const normalizedExternalStoreId = validate_optional_catalog_list_text(
      query.external_store_id,
      "external_store_id",
      MAX_EXTERNAL_STORE_ID_LENGTH,
      endpoint,
    );

    if (query.match_method !== undefined && query.match_method !== null) {
      if (typeof query.match_method !== "string" || !VALID_MATCH_METHODS.has(query.match_method)) {
        throw new ApiError({
          status: 422,
          code: "VALIDATION_ERROR",
          endpoint,
          detail: "'match_method' must be 'EXTERNAL_ID' or 'NORMALIZED_NAME'.",
        });
      }
    }

    if (
      query.is_active !== undefined &&
      query.is_active !== null &&
      typeof query.is_active !== "boolean"
    ) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "'is_active' must be a boolean.",
      });
    }

    const allowedBranchIdsLower = new Set(
      Array.from(this.get_authorized_branch_ids(user), (id) => id.toLowerCase()),
    );

    if (normalizedBranchId && !allowedBranchIdsLower.has(normalizedBranchId)) {
      throw new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint,
        detail: "Access to the requested branch is not permitted.",
      });
    }

    // Authoritative Backend ordering (`partner_mapping_service.py:L531-L537`):
    // (is_active DESC, source_code ASC, external_store_id ASC, match_method ASC, id ASC)
    const filtered = this.dataset.mappings
      .filter((entry) => entry.tenantId === user.tenant_id)
      .filter((entry) => allowedBranchIdsLower.has(entry.mapping.branch_id.toLowerCase()))
      .filter((entry) =>
        normalizedIntegrationId
          ? entry.mapping.integration_id.toLowerCase() === normalizedIntegrationId
          : true,
      )
      .filter((entry) =>
        normalizedBranchId ? entry.mapping.branch_id.toLowerCase() === normalizedBranchId : true,
      )
      .filter((entry) =>
        normalizedExternalStoreId !== null
          ? entry.mapping.external_store_id === normalizedExternalStoreId
          : true,
      )
      .filter((entry) =>
        normalizedMenuItemId
          ? entry.mapping.menu_item_id.toLowerCase() === normalizedMenuItemId
          : true,
      )
      .filter((entry) =>
        query.match_method ? entry.mapping.match_method === query.match_method : true,
      )
      .filter((entry) =>
        typeof query.is_active === "boolean" ? entry.mapping.is_active === query.is_active : true,
      )
      .map((entry) => entry.mapping)
      .sort((a, b) => {
        if (a.is_active !== b.is_active) {
          return a.is_active ? -1 : 1;
        }
        return (
          compare_codepoint_asc(a.source_code, b.source_code) ||
          compare_codepoint_asc(a.external_store_id, b.external_store_id) ||
          compare_codepoint_asc(a.match_method, b.match_method) ||
          compare_codepoint_asc(a.id, b.id)
        );
      });

    return paginate(filtered, query.page, query.page_size);
  }

  async create_partner_mapping(
    payload: PartnerMappingCreateRequest,
  ): Promise<PartnerMappingDTO> {
    const endpoint = "/api/v1/catalog/mappings";
    const user = this.require_restaurant_admin(endpoint);
    assert_no_extra_fields(payload, ALLOWED_PARTNER_MAPPING_CREATE_FIELDS, endpoint);

    if (typeof payload.integration_id !== "string") {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "'integration_id' must be a valid UUID.",
      });
    }
    assert_valid_uuid(payload.integration_id, "integration_id", endpoint);
    const normalizedIntegrationId = payload.integration_id.toLowerCase();

    if (typeof payload.menu_item_id !== "string") {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "'menu_item_id' must be a valid UUID.",
      });
    }
    assert_valid_uuid(payload.menu_item_id, "menu_item_id", endpoint);
    const normalizedMenuItemId = payload.menu_item_id.toLowerCase();

    const normalizedStoreId = validate_external_store_id_input(
      payload.external_store_id,
      endpoint,
    );

    if (payload.is_active !== undefined && typeof payload.is_active !== "boolean") {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "'is_active' must be a boolean.",
      });
    }

    let normalizedExternalItemId: string | null = null;
    let normalizedNameKey: string | null = null;

    if (payload.match_method === "EXTERNAL_ID") {
      if (
        payload.external_item_id === undefined ||
        payload.external_item_id === null ||
        (payload.raw_item_name !== undefined && payload.raw_item_name !== null)
      ) {
        throw new ApiError({
          status: 422,
          code: "VALIDATION_ERROR",
          endpoint,
          detail: "EXTERNAL_ID requires external_item_id and forbids raw_item_name",
        });
      }
      normalizedExternalItemId = normalize_oad01_external_item_id(
        payload.external_item_id,
        endpoint,
      );
    } else if (payload.match_method === "NORMALIZED_NAME") {
      if (
        payload.raw_item_name === undefined ||
        payload.raw_item_name === null ||
        (payload.external_item_id !== undefined && payload.external_item_id !== null)
      ) {
        throw new ApiError({
          status: 422,
          code: "VALIDATION_ERROR",
          endpoint,
          detail: "NORMALIZED_NAME requires raw_item_name and forbids external_item_id",
        });
      }
      normalizedNameKey = normalize_oad01_catalog_name(payload.raw_item_name, endpoint);
    } else {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "Unsupported match_method",
      });
    }

    // 1. Verify trusted store + integration + parent branch within tenant RLS
    const storeEntry = this.dataset.stores.find(
      (record) =>
        record.tenantId === user.tenant_id &&
        record.store.integration_id.toLowerCase() === normalizedIntegrationId &&
        record.store.external_store_id === normalizedStoreId,
    );
    if (!storeEntry) {
      throw new ApiError({
        status: 404,
        code: "NOT_FOUND",
        endpoint,
        detail: "Trusted store mapping or integration not found for this tenant.",
      });
    }

    // 2. Eligibility matches backend strictly (`partner_mapping_service.py:L584`):
    // store.is_active && branch_is_active ONLY (integration_is_active=false does NOT block).
    if (!storeEntry.store.is_active || !storeEntry.store.branch_is_active) {
      throw new ApiError({
        status: 409,
        code: "CONFLICT",
        endpoint,
        detail: "Store mapping or parent branch is inactive",
      });
    }

    // 3. Verify target canonical menu item belongs to tenant (menu_items.is_active stays independent)
    const menuItemEntry = this.dataset.menuItems.find(
      (record) =>
        record.tenantId === user.tenant_id &&
        record.item.id.toLowerCase() === normalizedMenuItemId,
    );
    if (!menuItemEntry) {
      throw new ApiError({
        status: 404,
        code: "NOT_FOUND",
        endpoint,
        detail: "Catalog menu item not found for this tenant.",
      });
    }

    // 4. Option A uniqueness: duplicates collide even when existing mapping is inactive.
    const duplicate = this.dataset.mappings.some(
      (record) =>
        record.tenantId === user.tenant_id &&
        record.mapping.integration_id.toLowerCase() === normalizedIntegrationId &&
        record.mapping.external_store_id === normalizedStoreId &&
        record.mapping.match_method === payload.match_method &&
        (payload.match_method === "EXTERNAL_ID"
          ? record.mapping.external_item_id === normalizedExternalItemId
          : record.mapping.normalized_name_key === normalizedNameKey),
    );
    if (duplicate) {
      throw new ApiError({
        status: 409,
        code: "CONFLICT",
        endpoint,
        detail:
          "Mapping scope key already exists (Option A). Update or reactivate the existing mapping via PATCH.",
      });
    }

    const now = new Date().toISOString();
    const created: PartnerMappingDTO = {
      id: generate_mock_uuid(++this.idCounter),
      integration_id: storeEntry.store.integration_id,
      source_id: storeEntry.store.source_id,
      source_code: storeEntry.store.source_code,
      source_name: storeEntry.store.source_name,
      branch_id: storeEntry.store.branch_id,
      branch_code: storeEntry.store.branch_code,
      branch_name: storeEntry.store.branch_name,
      external_store_id: storeEntry.store.external_store_id,
      match_method: payload.match_method,
      external_item_id: normalizedExternalItemId,
      normalized_name_key: normalizedNameKey,
      menu_item_id: menuItemEntry.item.id,
      menu_item_sku: menuItemEntry.item.internal_sku,
      menu_item_name_ar: menuItemEntry.item.canonical_name_ar,
      menu_item_is_active: menuItemEntry.item.is_active,
      is_active: payload.is_active ?? true,
      created_at: now,
      updated_at: now,
    };

    this.dataset.mappings.push({ tenantId: user.tenant_id as string, mapping: created });
    return clone_value(created);
  }

  async update_partner_mapping(
    mappingId: string,
    payload: PartnerMappingUpdateRequest,
  ): Promise<PartnerMappingDTO> {
    const endpoint = `/api/v1/catalog/mappings/${mappingId}`;
    const user = this.require_restaurant_admin(endpoint);
    assert_valid_uuid(mappingId, "mapping_id", endpoint);
    assert_no_extra_fields(payload, ALLOWED_PARTNER_MAPPING_UPDATE_FIELDS, endpoint);

    const definedKeys = Object.keys(payload).filter(
      (key) => (payload as Record<string, unknown>)[key] !== undefined,
    );
    if (definedKeys.length === 0) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "Update payload cannot be empty",
      });
    }

    const rawRecord = payload as Record<string, unknown>;
    if (rawRecord.menu_item_id === null || rawRecord.is_active === null) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "menu_item_id and is_active cannot be null",
      });
    }

    let normalizedNextMenuItemId: string | undefined;
    if (payload.menu_item_id !== undefined) {
      if (typeof payload.menu_item_id !== "string") {
        throw new ApiError({
          status: 422,
          code: "VALIDATION_ERROR",
          endpoint,
          detail: "'menu_item_id' must be a valid UUID.",
        });
      }
      assert_valid_uuid(payload.menu_item_id, "menu_item_id", endpoint);
      normalizedNextMenuItemId = payload.menu_item_id.toLowerCase();
    }

    if (payload.is_active !== undefined && typeof payload.is_active !== "boolean") {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: "'is_active' must be a boolean.",
      });
    }

    const normalizedMappingId = mappingId.toLowerCase();
    const entry = this.dataset.mappings.find(
      (record) =>
        record.tenantId === user.tenant_id &&
        record.mapping.id.toLowerCase() === normalizedMappingId,
    );
    if (!entry) {
      throw new ApiError({
        status: 404,
        code: "NOT_FOUND",
        endpoint,
        detail: "Partner mapping not found",
      });
    }

    const isChangingMenuItem =
      normalizedNextMenuItemId !== undefined &&
      normalizedNextMenuItemId !== entry.mapping.menu_item_id.toLowerCase();
    // Matches Backend `partner_mapping_service.py:L774` 1:1 (m-1):
    // Any explicit `is_active: true` requires active store & parent branch, even if already active.
    const isReactivating = payload.is_active === true;

    if (isChangingMenuItem || isReactivating) {
      const storeEntry = this.dataset.stores.find(
        (record) =>
          record.tenantId === user.tenant_id &&
          record.store.integration_id.toLowerCase() ===
            entry.mapping.integration_id.toLowerCase() &&
          record.store.external_store_id === entry.mapping.external_store_id,
      );
      if (!storeEntry || !storeEntry.store.is_active || !storeEntry.store.branch_is_active) {
        throw new ApiError({
          status: 409,
          code: "CONFLICT",
          endpoint,
          detail: "Store mapping or parent branch is inactive",
        });
      }
    }

    if (isChangingMenuItem && normalizedNextMenuItemId) {
      const nextMenuItem = this.dataset.menuItems.find(
        (record) =>
          record.tenantId === user.tenant_id &&
          record.item.id.toLowerCase() === normalizedNextMenuItemId,
      );
      if (!nextMenuItem) {
        throw new ApiError({
          status: 404,
          code: "NOT_FOUND",
          endpoint,
          detail: "Target canonical menu item not found",
        });
      }
      entry.mapping.menu_item_id = nextMenuItem.item.id;
      entry.mapping.menu_item_sku = nextMenuItem.item.internal_sku;
      entry.mapping.menu_item_name_ar = nextMenuItem.item.canonical_name_ar;
      entry.mapping.menu_item_is_active = nextMenuItem.item.is_active;
    }

    if (payload.is_active !== undefined) {
      entry.mapping.is_active = payload.is_active;
    }

    entry.mapping.updated_at = new Date().toISOString();
    return clone_value(entry.mapping);
  }

  private require_authenticated_user(endpoint: string): CurrentUserResponse {
    if (!this.currentUser || !this.accessToken) {
      throw new ApiError({
        status: 401,
        code: "UNAUTHORIZED",
        endpoint,
        detail: "Authentication required",
      });
    }
    return this.currentUser;
  }

  private require_restaurant_user(endpoint: string): CurrentUserResponse {
    const user = this.require_authenticated_user(endpoint);
    if (
      (user.role !== "RESTAURANT_ADMIN" && user.role !== "BRANCH_SUPERVISOR") ||
      !user.tenant_id
    ) {
      throw new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint,
        detail: "Restaurant role required",
      });
    }
    return user;
  }

  private require_restaurant_admin(endpoint: string): CurrentUserResponse {
    const user = this.require_restaurant_user(endpoint);
    if (user.role !== "RESTAURANT_ADMIN") {
      throw new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint,
        detail: "RESTAURANT_ADMIN role required",
      });
    }
    return user;
  }

  private get_authorized_branch_ids(user: CurrentUserResponse): Set<string> {
    if (user.role === "BRANCH_SUPERVISOR") {
      return new Set(user.assigned_branch_ids ?? []);
    }
    return new Set(
      this.dataset.branches
        .filter((entry) => entry.tenantId === user.tenant_id)
        .map((entry) => entry.branch.id),
    );
  }

  private readonly opsStates = new Map<string, OrderOperationsStateDTO>();
  private readonly opsEvents = new Map<string, OrderOperationEventDTO[]>();
  private readonly opsIdemKeys = new Map<string, OrderOperationEventDTO>();

  private static readonly MOCK_OPS_TRANSITIONS: Readonly<
    Record<OperationalOrderStatus, ReadonlySet<OperationalOrderStatus>>
  > = {
    PENDING_RESTAURANT: new Set(["ACCEPTED", "REJECTED"]),
    ACCEPTED: new Set(["PREPARING", "CANCELLED_EXCEPTION"]),
    PREPARING: new Set(["READY_FOR_PICKUP", "CANCELLED_EXCEPTION"]),
    READY_FOR_PICKUP: new Set(["HANDED_TO_COURIER", "CANCELLED_EXCEPTION"]),
    HANDED_TO_COURIER: new Set(),
    REJECTED: new Set(),
    CANCELLED_EXCEPTION: new Set(),
  };

  private static readonly MOCK_OPS_PERMISSION: Readonly<
    Partial<Record<OperationalOrderStatus, string>>
  > = {
    ACCEPTED: "orders.accept",
    REJECTED: "orders.reject",
    PREPARING: "orders.update_status",
    READY_FOR_PICKUP: "orders.update_status",
    HANDED_TO_COURIER: "orders.update_status",
    CANCELLED_EXCEPTION: "orders.reject",
  };

  private ensure_mock_ops_state(orderEntry: MockSeedDataset["orders"][number]): OrderOperationsStateDTO {
    const existing = this.opsStates.get(orderEntry.detail.id);
    if (existing) {
      return existing;
    }
    const statusMap: Record<string, OperationalOrderStatus> = {
      NEW: "PENDING_RESTAURANT",
      PENDING_CONFIRMATION: "PENDING_RESTAURANT",
      PREPARING: "PREPARING",
      READY: "READY_FOR_PICKUP",
      OUT_FOR_DELIVERY: "HANDED_TO_COURIER",
      DELIVERED: "HANDED_TO_COURIER",
      CANCELLED: "REJECTED",
    };
    const initialStatus = statusMap[orderEntry.detail.status] ?? "PENDING_RESTAURANT";
    const placedMs = Date.parse(orderEntry.detail.placed_at);
    const deadlineIso = new Date(
      (Number.isNaN(placedMs) ? Date.now() : placedMs) + 300_000,
    ).toISOString();
    const isOverdue = initialStatus === "PENDING_RESTAURANT" && Date.now() > Date.parse(deadlineIso);
    const overdueSeconds = isOverdue ? Math.floor((Date.now() - Date.parse(deadlineIso)) / 1000) : 0;
    const state: OrderOperationsStateDTO = {
      order_id: orderEntry.detail.id,
      external_order_id: orderEntry.detail.external_order_id,
      branch_id: orderEntry.detail.branch_id,
      operational_status: initialStatus,
      version: 1,
      accept_deadline_at: deadlineIso,
      is_acceptance_overdue: isOverdue,
      overdue_seconds: overdueSeconds,
      accepted_at: null,
      preparing_started_at: initialStatus === "PREPARING" ? orderEntry.detail.updated_at : null,
      ready_at: initialStatus === "READY_FOR_PICKUP" ? orderEntry.detail.updated_at : null,
      handed_to_courier_at:
        initialStatus === "HANDED_TO_COURIER" ? orderEntry.detail.updated_at : null,
      rejected_at:
        initialStatus === "REJECTED" ? (orderEntry.detail.cancelled_at ?? null) : null,
      cancelled_exception_at: null,
      reason: initialStatus === "REJECTED" ? (orderEntry.detail.cancel_reason_raw ?? "إلغاء مسبق") : null,
      last_actor_user_id: null,
      updated_at: orderEntry.detail.updated_at,
    };
    const enrollEvent: OrderOperationEventDTO = {
      id: `ops-ev-${orderEntry.detail.id}-1`,
      order_id: orderEntry.detail.id,
      branch_id: orderEntry.detail.branch_id,
      from_status: null,
      to_status: initialStatus,
      actor_user_id: null,
      reason: state.reason,
      version_after: 1,
      occurred_at: orderEntry.detail.placed_at,
    };
    this.opsStates.set(orderEntry.detail.id, state);
    this.opsEvents.set(orderEntry.detail.id, [enrollEvent]);
    return state;
  }

  private get_mock_effective_permissions(user: CurrentUserResponse): string[] {
    if (user.role === "PLATFORM_SUPER_ADMIN") {
      return [];
    }
    if (user.role === "RESTAURANT_ADMIN") {
      return [
        "orders.read",
        "orders.accept",
        "orders.reject",
        "orders.update_status",
        "catalog.manage_prices",
        "catalog.manage_inventory",
        "catalog.manage_promotions",
        "settlements.read",
        "settlements.create",
        "settlements.approve",
        "settlements.record_payment",
        "reports.read",
        "users.manage",
        "permissions.manage",
      ];
    }
    return ["orders.read"];
  }

  async get_my_permissions(
    branchId?: string,
    options?: RequestControlOptions,
  ): Promise<EffectivePermissionsResponse> {
    if (options?.signal?.aborted) {
      throw new DOMException("Aborted", "AbortError");
    }
    const user = this.require_restaurant_user("/api/v1/permissions/me");
    if (branchId && user.role === "BRANCH_SUPERVISOR") {
      const allowed = new Set(user.assigned_branch_ids ?? []);
      if (!allowed.has(branchId)) {
        throw new ApiError({
          status: 403,
          code: "FORBIDDEN",
          endpoint: "/api/v1/permissions/me",
          detail: "Branch access denied.",
        });
      }
    }
    return clone_value({
      user_id: user.id,
      role: user.role,
      branch_id: branchId ?? null,
      effective_permissions: this.get_mock_effective_permissions(user),
      overrides: [],
    });
  }

  async list_order_ops_queue(
    query?: OrderOpsQueueQuery,
    options?: RequestControlOptions,
  ): Promise<PaginatedOrderOpsResponse> {
    if (options?.signal?.aborted) {
      throw new DOMException("Aborted", "AbortError");
    }
    const user = this.require_restaurant_user("/api/v1/order-ops/queue");
    const allowedBranches = this.get_authorized_branch_ids(user);
    if (query?.branch_id && !allowedBranches.has(query.branch_id)) {
      throw new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint: "/api/v1/order-ops/queue",
        detail: "Branch access denied.",
      });
    }
    const states = this.dataset.orders
      .filter(
        (entry) =>
          entry.tenantId === user.tenant_id &&
          allowedBranches.has(entry.detail.branch_id) &&
          (!query?.branch_id || entry.detail.branch_id === query.branch_id),
      )
      .map((entry) => {
        const st = this.ensure_mock_ops_state(entry);
        const isOverdue =
          st.operational_status === "PENDING_RESTAURANT" &&
          Date.now() > Date.parse(st.accept_deadline_at);
        return {
          ...st,
          is_acceptance_overdue: isOverdue,
          overdue_seconds: isOverdue
            ? Math.max(0, Math.floor((Date.now() - Date.parse(st.accept_deadline_at)) / 1000))
            : 0,
          source_code: entry.detail.source_code,
          source_name: entry.detail.source_name,
          placed_at: entry.detail.placed_at,
          currency: entry.detail.currency,
          total_amount: entry.detail.total_amount,
          delivery_fee: entry.detail.delivery_fee,
          cancelled_by_partner: entry.detail.status === "CANCELLED",
          lines: (entry.detail.items ?? []).map(({ item_name, quantity }) => ({ item_name, quantity })),
        };
      })
      .filter((st) =>
        query?.operational_status
          ? st.operational_status === query.operational_status ||
            (query.stage === "finished" &&
              query.operational_status === "CANCELLED_EXCEPTION" &&
              is_withdrawn_before_acceptance(st))
          : true,
      )
      .filter((st) => (query?.overdue_only ? st.is_acceptance_overdue : true))
      .filter((st) =>
        query?.stage
          ? is_finished_order(st) === (query.stage === "finished")
          : true,
      )
      .sort((a, b) =>
        query?.stage === "finished"
          ? Date.parse(b.updated_at) - Date.parse(a.updated_at)
          : Date.parse(a.accept_deadline_at) - Date.parse(b.accept_deadline_at),
      );

    const page = Math.max(1, query?.page ?? 1);
    const pageSize = Math.min(100, Math.max(1, query?.page_size ?? 20));
    const total = states.length;
    const totalPages = total > 0 ? Math.max(1, Math.ceil(total / pageSize)) : 0;
    const start = (page - 1) * pageSize;
    return clone_value({
      items: states.slice(start, start + pageSize),
      total,
      page,
      page_size: pageSize,
      total_pages: totalPages,
    });
  }

  async get_order_ops_detail(
    orderId: string,
    options?: RequestControlOptions,
  ): Promise<OrderOperationsDetailDTO> {
    if (options?.signal?.aborted) {
      throw new DOMException("Aborted", "AbortError");
    }
    const endpoint = `/api/v1/order-ops/${encodeURIComponent(orderId)}`;
    const user = this.require_restaurant_user(endpoint);
    const entry = this.find_authorized_order(user, orderId, endpoint);
    const st = this.ensure_mock_ops_state(entry);
    const isOverdue =
      st.operational_status === "PENDING_RESTAURANT" &&
      Date.now() > Date.parse(st.accept_deadline_at);
    const events = this.opsEvents.get(orderId) ?? [];
    return clone_value({
      ...st,
      is_acceptance_overdue: isOverdue,
      overdue_seconds: isOverdue
        ? Math.max(0, Math.floor((Date.now() - Date.parse(st.accept_deadline_at)) / 1000))
        : 0,
      events,
    });
  }

  async transition_order_ops(
    orderId: string,
    payload: OrderTransitionRequest,
  ): Promise<OrderTransitionResponse> {
    const endpoint = `/api/v1/order-ops/${encodeURIComponent(orderId)}/transitions`;
    const user = this.require_restaurant_user(endpoint);
    const entry = this.find_authorized_order(user, orderId, endpoint);
    const reqPerm = MockApiClient.MOCK_OPS_PERMISSION[payload.target_status];
    if (!reqPerm) {
      throw new ApiError({
        status: 409,
        code: "CONFLICT",
        endpoint,
        detail: `Target status '${payload.target_status}' cannot be set directly.`,
      });
    }
    const effective = new Set(this.get_mock_effective_permissions(user));
    if (!effective.has(reqPerm)) {
      throw new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint,
        detail: `Missing required permission: ${reqPerm}`,
      });
    }
    const st = this.ensure_mock_ops_state(entry);
    const cleanedIdem = payload.idempotency_key?.trim() || null;
    if (cleanedIdem) {
      const idemKey = `${user.tenant_id}:${orderId}:${cleanedIdem}`;
      const existingEvent = this.opsIdemKeys.get(idemKey);
      if (existingEvent) {
        return clone_value({
          state: st,
          event: existingEvent,
          idempotent_replay: true,
          metadata: { permission_checked: reqPerm },
        });
      }
    }
    if (st.version !== payload.expected_version) {
      throw new ApiError({
        status: 409,
        code: "CONFLICT",
        endpoint,
        detail: `Order operational version conflict: expected ${payload.expected_version}, actual ${st.version}.`,
      });
    }
    const allowed = MockApiClient.MOCK_OPS_TRANSITIONS[st.operational_status];
    if (!allowed.has(payload.target_status)) {
      throw new ApiError({
        status: 409,
        code: "CONFLICT",
        endpoint,
        detail: `Invalid transition from '${st.operational_status}' to '${payload.target_status}'.`,
      });
    }
    const cleanedReason = payload.reason?.trim() || null;
    if (
      (payload.target_status === "REJECTED" || payload.target_status === "CANCELLED_EXCEPTION") &&
      !cleanedReason
    ) {
      throw new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint,
        detail: `A non-empty reason is required when transitioning to '${payload.target_status}'.`,
      });
    }
    const nowIso = new Date().toISOString();
    const nextVersion = st.version + 1;
    // Like the API: accepting an order starts its preparation in the same step.
    const startsPreparing = payload.target_status === "ACCEPTED";
    const updated: OrderOperationsStateDTO = {
      ...st,
      operational_status: startsPreparing ? "PREPARING" : payload.target_status,
      version: startsPreparing ? nextVersion + 1 : nextVersion,
      is_acceptance_overdue: false,
      overdue_seconds: 0,
      accepted_at: payload.target_status === "ACCEPTED" ? nowIso : st.accepted_at,
      preparing_started_at:
        startsPreparing || payload.target_status === "PREPARING" ? nowIso : st.preparing_started_at,
      ready_at: payload.target_status === "READY_FOR_PICKUP" ? nowIso : st.ready_at,
      handed_to_courier_at:
        payload.target_status === "HANDED_TO_COURIER" ? nowIso : st.handed_to_courier_at,
      rejected_at: payload.target_status === "REJECTED" ? nowIso : st.rejected_at,
      cancelled_exception_at:
        payload.target_status === "CANCELLED_EXCEPTION" ? nowIso : st.cancelled_exception_at,
      reason: cleanedReason ?? st.reason,
      last_actor_user_id: user.id,
      updated_at: nowIso,
    };
    const ev: OrderOperationEventDTO = {
      id: `ops-ev-${orderId}-${nextVersion}`,
      order_id: orderId,
      branch_id: entry.detail.branch_id,
      from_status: st.operational_status,
      to_status: payload.target_status,
      actor_user_id: user.id,
      reason: cleanedReason,
      version_after: nextVersion,
      occurred_at: nowIso,
    };
    this.opsStates.set(orderId, updated);
    const prevEvents = this.opsEvents.get(orderId) ?? [];
    this.opsEvents.set(orderId, [
      ...prevEvents,
      ev,
      ...(startsPreparing
        ? [{
            ...ev,
            id: `ops-ev-${orderId}-${nextVersion + 1}`,
            from_status: "ACCEPTED" as const,
            to_status: "PREPARING" as const,
            version_after: nextVersion + 1,
          }]
        : []),
    ]);
    if (cleanedIdem) {
      this.opsIdemKeys.set(`${user.tenant_id}:${orderId}:${cleanedIdem}`, ev);
    }
    return clone_value({
      state: updated,
      event: ev,
      idempotent_replay: false,
      metadata: { permission_checked: reqPerm },
    });
  }

  private readonly settlementsMap = new Map<string, SettlementDetailDTO>();

  private require_settlement_perm(user: CurrentUserResponse, key: string, endpoint: string): void {
    if (!this.get_mock_effective_permissions(user).includes(key)) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint, detail: `Missing required permission: ${key}` });
    }
  }

  async preview_eligible_settlement_orders(
    query: EligibleOrdersPreviewQuery,
    options?: RequestControlOptions,
  ): Promise<EligibleOrdersPreviewResponse> {
    if (options?.signal?.aborted) throw new DOMException("Aborted", "AbortError");
    const ep = "/api/v1/settlements/eligible-orders";
    const user = this.require_restaurant_user(ep);
    const perms = this.get_mock_effective_permissions(user);
    if (!perms.includes("settlements.read") && !perms.includes("settlements.create")) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint: ep, detail: "Forbidden" });
    }
    const startMs = Date.parse(query.period_start);
    const endMs = Date.parse(query.period_end);
    if (Number.isNaN(startMs) || Number.isNaN(endMs) || endMs <= startMs) {
      throw new ApiError({ status: 422, code: "VALIDATION_ERROR", endpoint: ep, detail: "Invalid period range" });
    }
    const claimedIds = new Set<string>();
    for (const s of this.settlementsMap.values()) {
      for (const o of s.orders) if (o.is_active) claimedIds.add(o.order_id);
    }
    const resolveOrderIntegrationId = (tenantId: string, sourceId: string): string =>
      this.dataset.integrations.find(
        (i) => i.tenantId === tenantId && i.integration.source_id === sourceId,
      )?.integration.integration_id ?? "";
    const matching = this.dataset.orders
      .filter(
        (e) =>
          e.tenantId === user.tenant_id &&
          e.detail.branch_id === query.branch_id &&
          resolveOrderIntegrationId(e.tenantId, e.detail.source_id) === query.integration_id,
      )
      .map((e) => ({ entry: e, st: this.ensure_mock_ops_state(e) }))
      .filter(({ entry, st }) => {
        if (st.operational_status !== "HANDED_TO_COURIER" || claimedIds.has(entry.detail.id)) return false;
        const ts = Date.parse(st.handed_to_courier_at ?? st.updated_at);
        return ts >= startMs && ts < endMs;
      })
      .filter(({ entry }) => !query.currency || entry.detail.currency === query.currency.toUpperCase());

    let gross = 0n;
    const sales = (detail: OrderDetailDTO) => {
      const total = parse_decimal_micro(detail.total_amount);
      const fee = parse_decimal_micro(detail.delivery_fee ?? "0.000");
      if (total == null || fee == null || fee < 0n || fee > total) {
        throw new ApiError({ status: 422, code: "VALIDATION_ERROR", endpoint: ep, detail: "رسوم التوصيل غير صالحة" });
      }
      return total - fee;
    };
    for (const { entry } of matching) gross += sales(entry.detail);
    return clone_value({
      branch_id: query.branch_id,
      integration_id: query.integration_id,
      currency: query.currency ?? matching[0]?.entry.detail.currency ?? null,
      period_start: query.period_start,
      period_end: query.period_end,
      orders_count: matching.length,
      gross_sales_amount: format_micro_decimal(gross),
      items: matching.map(({ entry, st }) => ({
        order_id: entry.detail.id,
        external_order_id: entry.detail.external_order_id,
        branch_id: entry.detail.branch_id,
        integration_id: resolveOrderIntegrationId(entry.tenantId, entry.detail.source_id),
        currency: entry.detail.currency,
        total_amount: format_micro_decimal(sales(entry.detail)),
        handed_to_courier_at: st.handed_to_courier_at ?? st.updated_at,
      })),
    });
  }

  async list_settlements(
    query?: SettlementsListQuery,
    options?: RequestControlOptions,
  ): Promise<PaginatedSettlementsResponse> {
    if (options?.signal?.aborted) throw new DOMException("Aborted", "AbortError");
    const ep = "/api/v1/settlements";
    const user = this.require_restaurant_user(ep);
    this.require_settlement_perm(user, "settlements.read", ep);
    const all = Array.from(this.settlementsMap.values())
      .filter((s) => !query?.branch_id || s.branch_id === query.branch_id)
      .filter((s) => !query?.integration_id || s.integration_id === query.integration_id)
      .filter((s) => !query?.status || s.status === query.status)
      .filter((s) => !query?.period_type || s.period_type === query.period_type);
    const page = Math.max(1, query?.page ?? 1);
    const pageSize = Math.min(100, Math.max(1, query?.page_size ?? 20));
    const items: SettlementSummaryDTO[] = all.slice((page - 1) * pageSize, page * pageSize).map((s) => {
      const { orders: _o, payments: _p, audit_events: _a, ...sum } = s;
      return sum;
    });
    return clone_value({
      items,
      total: all.length,
      page,
      page_size: pageSize,
      total_pages: all.length > 0 ? Math.ceil(all.length / pageSize) : 0,
    });
  }

  async create_settlement(payload: CreateSettlementRequest): Promise<SettlementMutationResponse> {
    const ep = "/api/v1/settlements";
    const user = this.require_restaurant_user(ep);
    this.require_settlement_perm(user, "settlements.create", ep);
    const preview = await this.preview_eligible_settlement_orders({
      branch_id: payload.branch_id,
      integration_id: payload.integration_id,
      period_start: payload.period_start,
      period_end: payload.period_end,
      ...(payload.currency ? { currency: payload.currency } : {}),
    });
    if (preview.items.length === 0) {
      throw new ApiError({ status: 422, code: "VALIDATION_ERROR", endpoint: ep, detail: "No eligible HANDED_TO_COURIER un-settled orders found." });
    }
    const gross = parse_decimal_micro(preview.gross_sales_amount) ?? 0n;
    const ded = parse_decimal_micro(payload.partner_deductions_amount ?? "0.000") ?? 0n;
    const adj = parse_decimal_micro(payload.manual_adjustment_amount ?? "0.000") ?? 0n;
    const due = gross - ded + adj;
    if (due < 0n) {
      throw new ApiError({ status: 422, code: "VALIDATION_ERROR", endpoint: ep, detail: "due_amount cannot be negative" });
    }
    const id = `stl-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`;
    const nowIso = new Date().toISOString();
    const orders: SettlementOrderDTO[] = preview.items.map((o, idx) => ({
      id: `${id}-o-${idx}`,
      order_id: o.order_id,
      order_external_id: o.external_order_id,
      order_total_amount: o.total_amount,
      currency: o.currency,
      handed_to_courier_at: o.handed_to_courier_at,
      is_active: true,
    }));
    const audit: SettlementAuditEventDTO[] = [{
      id: `${id}-ev-1`,
      event_type: "SETTLEMENT_CREATED",
      from_status: null,
      to_status: "DRAFT",
      amount: format_micro_decimal(due),
      actor_user_id: user.id,
      reason: payload.notes ?? null,
      version_after: 1,
      occurred_at: nowIso,
    }];
    const created: SettlementDetailDTO = {
      id,
      branch_id: payload.branch_id,
      source_id: preview.items[0]!.integration_id,
      integration_id: payload.integration_id,
      currency: preview.currency ?? "SAR",
      period_type: payload.period_type,
      period_start: payload.period_start,
      period_end: payload.period_end,
      status: "DRAFT",
      orders_count: orders.length,
      gross_sales_amount: format_micro_decimal(gross),
      partner_deductions_amount: format_micro_decimal(ded),
      manual_adjustment_amount: format_micro_decimal(adj),
      due_amount: format_micro_decimal(due),
      paid_amount: "0.000",
      remaining_amount: format_micro_decimal(due),
      difference_amount: format_micro_decimal(due - gross),
      notes: payload.notes ?? null,
      version: 1,
      created_by_user_id: user.id,
      approved_by_user_id: null,
      approved_at: null,
      settled_at: null,
      cancelled_at: null,
      cancel_reason: null,
      created_at: nowIso,
      updated_at: nowIso,
      orders,
      payments: [],
      audit_events: audit,
    };
    this.settlementsMap.set(id, created);
    return clone_value({ settlement: created, idempotent_replay: false, metadata: {} });
  }

  async get_settlement_detail(settlementId: string, options?: RequestControlOptions): Promise<SettlementDetailDTO> {
    if (options?.signal?.aborted) throw new DOMException("Aborted", "AbortError");
    const ep = `/api/v1/settlements/${encodeURIComponent(settlementId)}`;
    const user = this.require_restaurant_user(ep);
    this.require_settlement_perm(user, "settlements.read", ep);
    const st = this.settlementsMap.get(settlementId);
    if (!st) throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint: ep, detail: "Settlement not found." });
    return clone_value(st);
  }

  async approve_settlement(settlementId: string, payload: ApproveSettlementRequest): Promise<SettlementMutationResponse> {
    const ep = `/api/v1/settlements/${encodeURIComponent(settlementId)}/approve`;
    const user = this.require_restaurant_user(ep);
    this.require_settlement_perm(user, "settlements.approve", ep);
    const st = this.settlementsMap.get(settlementId);
    if (!st) throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint: ep, detail: "Settlement not found." });
    if (st.version !== payload.expected_version) throw new ApiError({ status: 409, code: "CONFLICT", endpoint: ep, detail: "Settlement version conflict" });
    if (st.status !== "DRAFT") throw new ApiError({ status: 409, code: "CONFLICT", endpoint: ep, detail: "Must be DRAFT" });
    const nowIso = new Date().toISOString();
    const updated: SettlementDetailDTO = {
      ...st, status: "APPROVED", approved_by_user_id: user.id, approved_at: nowIso, version: st.version + 1, updated_at: nowIso,
      audit_events: [...st.audit_events, { id: `${settlementId}-ev-${st.version + 1}`, event_type: "SETTLEMENT_APPROVED", from_status: "DRAFT", to_status: "APPROVED", amount: st.due_amount, actor_user_id: user.id, reason: payload.notes ?? null, version_after: st.version + 1, occurred_at: nowIso }],
    };
    this.settlementsMap.set(settlementId, updated);
    return clone_value({ settlement: updated, idempotent_replay: false, metadata: {} });
  }

  async record_settlement_payment(settlementId: string, payload: RecordSettlementPaymentRequest): Promise<SettlementMutationResponse> {
    const ep = `/api/v1/settlements/${encodeURIComponent(settlementId)}/payments`;
    const user = this.require_restaurant_user(ep);
    this.require_settlement_perm(user, "settlements.record_payment", ep);
    const st = this.settlementsMap.get(settlementId);
    if (!st) throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint: ep, detail: "Settlement not found." });
    if (st.version !== payload.expected_version) throw new ApiError({ status: 409, code: "CONFLICT", endpoint: ep, detail: "Settlement version conflict" });
    const amt = parse_decimal_micro(payload.amount) ?? -1n;
    const rem = parse_decimal_micro(st.remaining_amount) ?? 0n;
    const paid = parse_decimal_micro(st.paid_amount) ?? 0n;
    if (amt <= 0n) throw new ApiError({ status: 422, code: "VALIDATION_ERROR", endpoint: ep, detail: "Payment must be > 0" });
    if (amt > rem) throw new ApiError({ status: 409, code: "CONFLICT", endpoint: ep, detail: "Payment amount exceeds remaining balance; overpayment is forbidden." });
    const nextPaid = paid + amt;
    const nextRem = rem - amt;
    const nextStatus = nextRem === 0n ? "SETTLED" : "PARTIALLY_PAID";
    const nowIso = new Date().toISOString();
    const pay: SettlementPaymentDTO = {
      id: `${settlementId}-p-${st.payments.length + 1}`,
      amount: format_micro_decimal(amt),
      currency: st.currency,
      payment_reference: payload.payment_reference ?? null,
      notes: payload.notes ?? null,
      recorded_by_user_id: user.id,
      paid_at: payload.paid_at ?? nowIso,
      created_at: nowIso,
    };
    const updated: SettlementDetailDTO = {
      ...st, status: nextStatus, paid_amount: format_micro_decimal(nextPaid), remaining_amount: format_micro_decimal(nextRem),
      settled_at: nextStatus === "SETTLED" ? nowIso : null, version: st.version + 1, updated_at: nowIso,
      payments: [...st.payments, pay],
      audit_events: [...st.audit_events, { id: `${settlementId}-ev-${st.version + 1}`, event_type: "PAYMENT_RECORDED", from_status: st.status, to_status: nextStatus, amount: pay.amount, actor_user_id: user.id, reason: payload.notes ?? null, version_after: st.version + 1, occurred_at: nowIso }],
    };
    this.settlementsMap.set(settlementId, updated);
    return clone_value({ settlement: updated, idempotent_replay: false, metadata: {} });
  }

  async cancel_settlement(settlementId: string, payload: CancelSettlementRequest): Promise<SettlementMutationResponse> {
    const ep = `/api/v1/settlements/${encodeURIComponent(settlementId)}/cancel`;
    const user = this.require_restaurant_user(ep);
    const perms = this.get_mock_effective_permissions(user);
    if (!perms.includes("settlements.approve") && !perms.includes("settlements.create")) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint: ep, detail: "Forbidden" });
    }
    const st = this.settlementsMap.get(settlementId);
    if (!st) throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint: ep, detail: "Settlement not found." });
    if (st.version !== payload.expected_version) throw new ApiError({ status: 409, code: "CONFLICT", endpoint: ep, detail: "Settlement version conflict" });
    if (!payload.reason.trim()) throw new ApiError({ status: 422, code: "VALIDATION_ERROR", endpoint: ep, detail: "Reason required" });
    if ((parse_decimal_micro(st.paid_amount) ?? 0n) > 0n) throw new ApiError({ status: 409, code: "CONFLICT", endpoint: ep, detail: "Cannot cancel paid settlement" });
    const nowIso = new Date().toISOString();
    const updated: SettlementDetailDTO = {
      ...st, status: "CANCELLED", cancel_reason: payload.reason.trim(), cancelled_at: nowIso, version: st.version + 1, updated_at: nowIso,
      orders: st.orders.map((o) => ({ ...o, is_active: false })),
      audit_events: [...st.audit_events, { id: `${settlementId}-ev-${st.version + 1}`, event_type: "SETTLEMENT_CANCELLED", from_status: st.status, to_status: "CANCELLED", amount: st.due_amount, actor_user_id: user.id, reason: payload.reason.trim(), version_after: st.version + 1, occurred_at: nowIso }],
    };
    this.settlementsMap.set(settlementId, updated);
    return clone_value({ settlement: updated, idempotent_replay: false, metadata: {} });
  }

  private find_authorized_order(
    user: CurrentUserResponse,
    orderId: string,
    endpoint: string,
  ) {
    const entry = this.dataset.orders.find(
      (record) => record.tenantId === user.tenant_id && record.detail.id === orderId,
    );
    if (!entry) {
      throw new ApiError({
        status: 404,
        code: "NOT_FOUND",
        endpoint,
        detail: "Order not found",
      });
    }

    const allowedBranchIds = this.get_authorized_branch_ids(user);
    if (!allowedBranchIds.has(entry.detail.branch_id)) {
      throw new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint,
        detail: "Order belongs to an unassigned branch",
      });
    }

    return entry;
  }

  /* Isolated-test Mock stubs for S5 & Parallel Users/Permissions Track (Live API used at runtime) */
  async list_categories(): Promise<readonly MenuCategoryDTO[]> { return []; }
  async create_category(p: CreateMenuCategoryRequest): Promise<MenuCategoryDTO> {
    const now = new Date().toISOString();
    return { id: `cat-${Date.now()}`, name_ar: p.name_ar, name_en: p.name_en ?? null, sort_order: p.sort_order ?? 0, is_active: p.is_active ?? true, created_at: now, updated_at: now };
  }
  async update_category(id: string, p: UpdateMenuCategoryRequest): Promise<MenuCategoryDTO> {
    const now = new Date().toISOString();
    return { id, name_ar: p.name_ar ?? "قسم", name_en: p.name_en ?? null, sort_order: p.sort_order ?? 0, is_active: p.is_active ?? true, created_at: now, updated_at: now };
  }
  async list_items_pricing(): Promise<readonly MenuItemPricingDetailDTO[]> {
    if (!this.dataset.pricing) return [];
    const user = this.require_restaurant_user("/api/v1/catalog/pricing");
    return this.dataset.pricing.filter((record) => record.tenantId === user.tenant_id).map(({ item }) => clone_value(item));
  }
  async get_item_pricing(menuItemId: string): Promise<MenuItemPricingDetailDTO> {
    const item = (await this.list_items_pricing()).find((item) => item.id === menuItemId);
    if (item) return item;
    throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint: `/api/v1/catalog/items/${menuItemId}/pricing`, detail: "Not found" });
  }
  async update_item_pricing(menuItemId: string, _p: UpdateMenuItemPricingRequest): Promise<MenuItemPricingDetailDTO> {
    throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint: `/api/v1/catalog/items/${menuItemId}/pricing`, detail: "Not found" });
  }
  async upsert_partner_price(menuItemId: string, _i: string, _p: UpsertPartnerPriceRequest): Promise<MenuItemPricingDetailDTO> {
    throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint: `/api/v1/catalog/items/${menuItemId}/partner-prices`, detail: "Not found" });
  }
  async toggle_item_availability(menuItemId: string, _p: ToggleItemAvailabilityRequest): Promise<MenuItemPricingDetailDTO> {
    throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint: `/api/v1/catalog/items/${menuItemId}/availability`, detail: "Not found" });
  }
  async preview_apply_price_to_all(menuItemId: string, p: BulkApplyPriceRequest): Promise<BulkApplyPriceResponse> {
    return { menu_item_id: menuItemId, base_price: "0.000", currency: "YER", force_override: p.force_override, applied_count: 0, skipped_locked_count: 0, skipped_unmapped_count: 0, dry_run: true, targets: [] };
  }
  async apply_price_to_all(menuItemId: string, p: BulkApplyPriceRequest): Promise<BulkApplyPriceResponse> {
    return { menu_item_id: menuItemId, base_price: "0.000", currency: "YER", force_override: p.force_override, applied_count: 0, skipped_locked_count: 0, skipped_unmapped_count: 0, dry_run: false, targets: [] };
  }
  async list_catalog_audit_events(): Promise<readonly CatalogAuditEventDTO[]> { return []; }
  private mockPromotions: Array<PromotionDTO & { tenantId: string }> = [];

  async list_promotions(): Promise<readonly PromotionDTO[]> {
    const user = this.require_restaurant_user("/api/v1/promotions");
    return clone_value(
      this.mockPromotions
        .filter((p) => p.tenantId === user.tenant_id)
        .map(({ tenantId: _t, ...dto }) => dto),
    );
  }
  async create_promotion(p: CreatePromotionRequest): Promise<PromotionDTO> {
    const user = this.require_restaurant_user("/api/v1/promotions");
    const now = new Date().toISOString();
    const dto: PromotionDTO = {
      id: `promo-${Date.now()}-${this.mockPromotions.length}`,
      title_ar: p.title_ar,
      title_en: p.title_en ?? null,
      description_ar: p.description_ar ?? null,
      discount_type: p.discount_type,
      discount_value: p.discount_value,
      currency: p.currency ?? null,
      starts_at: p.starts_at,
      ends_at: p.ends_at,
      is_active: p.is_active ?? true,
      version: 1,
      item_ids: p.item_ids,
      integration_ids: p.integration_ids,
      sync_status: "LOCAL_SAVED",
      created_at: now,
      updated_at: now,
    };
    if (user.tenant_id) {
      this.mockPromotions.unshift({ tenantId: user.tenant_id, ...dto });
    }
    return clone_value(dto);
  }
  async update_promotion(id: string, p: UpdatePromotionRequest): Promise<PromotionDTO> {
    const user = this.require_restaurant_user(`/api/v1/promotions/${id}`);
    const now = new Date().toISOString();
    const existingIdx = this.mockPromotions.findIndex(
      (r) => r.tenantId === user.tenant_id && r.id === id,
    );
    const prev = existingIdx >= 0 ? this.mockPromotions[existingIdx] : undefined;
    const dto: PromotionDTO = {
      id,
      title_ar: p.title_ar ?? prev?.title_ar ?? "عرض",
      title_en: p.title_en ?? prev?.title_en ?? null,
      description_ar: p.description_ar ?? prev?.description_ar ?? null,
      discount_type: p.discount_type ?? prev?.discount_type ?? "PERCENTAGE",
      discount_value: p.discount_value ?? prev?.discount_value ?? "10.000",
      currency: p.currency ?? prev?.currency ?? null,
      starts_at: p.starts_at ?? prev?.starts_at ?? now,
      ends_at: p.ends_at ?? prev?.ends_at ?? now,
      is_active: p.is_active ?? prev?.is_active ?? true,
      version: (prev?.version ?? 1) + 1,
      item_ids: p.item_ids ?? prev?.item_ids ?? [],
      integration_ids: p.integration_ids ?? prev?.integration_ids ?? [],
      sync_status: "LOCAL_SAVED",
      created_at: prev?.created_at ?? now,
      updated_at: now,
    };
    if (existingIdx >= 0 && user.tenant_id) {
      this.mockPromotions[existingIdx] = { tenantId: user.tenant_id, ...dto };
    }
    return clone_value(dto);
  }
  async list_users(): Promise<readonly UserSummaryDTO[]> { return []; }
  async create_user(p: CreateUserRequest): Promise<UserSummaryDTO> {
    const now = new Date().toISOString();
    return { id: `usr-${Date.now()}`, email: p.email, full_name: p.full_name, phone: p.phone ?? null, role: p.role, is_active: p.is_active ?? true, assigned_branch_ids: p.branch_ids, created_at: now, updated_at: now };
  }
  async update_user(id: string, p: UpdateUserRequest): Promise<UserSummaryDTO> {
    const now = new Date().toISOString();
    return { id, email: "user@ordura.example", full_name: p.full_name ?? "User", phone: p.phone ?? null, role: p.role ?? "CASHIER", is_active: p.is_active ?? true, assigned_branch_ids: [], created_at: now, updated_at: now };
  }
  async assign_user_branches(id: string, branchIds: readonly string[]): Promise<UserSummaryDTO> {
    const now = new Date().toISOString();
    return { id, email: "user@ordura.example", full_name: "User", phone: null, role: "CASHIER", is_active: true, assigned_branch_ids: branchIds, created_at: now, updated_at: now };
  }
  async list_permission_definitions(): Promise<readonly PermissionDefinitionDTO[]> { return []; }
  async get_user_permissions(userId: string, branchId?: string): Promise<EffectivePermissionsResponse> {
    return { user_id: userId, role: "CASHIER", branch_id: branchId ?? null, effective_permissions: ["orders.read"], overrides: [] };
  }
  async upsert_user_permission(_u: string, _p: UpsertUserPermissionRequest): Promise<unknown> { return {}; }
  async delete_user_permission(_u: string, _p: string): Promise<void> { return undefined; }

  /* Isolated-test Mock stubs for S6 Outbound Catalog Synchronization */
  async list_sync_events(): Promise<readonly OutboundSyncEventDTO[]> { return []; }
  async list_sync_states(): Promise<readonly PartnerSyncStateDTO[]> { return []; }
  async list_circuit_breakers(): Promise<readonly PartnerCircuitBreakerDTO[]> { return []; }
  async retry_sync_event(eventId: string): Promise<RetryEventResponse> {
    throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint: `/api/v1/catalog/sync/events/${eventId}/retry`, detail: "Not found" });
  }
  async resync_menu_item(menuItemId: string): Promise<ResyncItemResponse> {
    return { menu_item_id: menuItemId, enqueued_count: 0, unmapped_count: 0, events: [] };
  }
  async run_sync_reconciliation(): Promise<readonly ReconciliationRunDTO[]> { return []; }
  async list_reconciliation_runs(): Promise<readonly ReconciliationRunDTO[]> { return []; }

  async get_item_insights(
    _branch: string,
    options?: RequestControlOptions,
    _includeTraining = false,
  ): Promise<import("@/api/api_client").ItemInsights> {
    if (options?.signal?.aborted) throw new DOMException("Aborted", "AbortError");
    const tenantId = this.require_restaurant_user("/api/v1/insights/items").tenant_id;
    const archive = demo_forecast.branches.find((b) => b.tenantId === tenantId);
    const yemenDay = (offset: number) => new Date(Date.now() + 3 * 3_600_000 + offset * 86_400_000).toISOString().slice(0, 10);
    return {
      through: yemenDay(-1),
      orders: archive?.history.reduce((sum, count) => sum + count, 0) ?? 0,
      data_freshness_at: null,
      items: (archive?.insights ?? []) as import("@/api/api_client").ItemInsights["items"],
      // No backtest here, so the page says the forecast was not tested rather than showing a made-up score.
      orders_forecast: archive
        ? {
            model: archive.model,
            is_machine_learning: archive.model === "YemenCalendarRidge",
            wape: 0, baseline_model: "SeasonalNaive(7)", baseline_wape: 0, evaluated_days: 0,
            days: archive.forecast.map((expected, i) => ({
              date: yemenDay(i), expected, low: Math.round(expected * 0.75), high: Math.round(expected * 1.25),
            })),
          }
        : null,
    };
  }

  async list_unlinked_order_items(): Promise<import("@/api/api_types").UnlinkedOrderItemDTO[]> {
    return [];
  }

  async get_catalog_mapping_health(
    branchId?: string,
    options?: RequestControlOptions,
  ): Promise<CatalogMappingHealthResponse> {
    if (options?.signal?.aborted) throw new DOMException("Aborted", "AbortError");
    const ep = "/api/v1/catalog/mapping-health";
    const user = this.require_restaurant_user(ep);
    if (user.role !== "RESTAURANT_ADMIN" && user.role !== "BRANCH_SUPERVISOR") {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint: ep, detail: "Forbidden role" });
    }
    const allowedBranches = this.get_authorized_branch_ids(user);
    if (branchId && !allowedBranches.has(branchId)) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint: ep, detail: "Branch access denied" });
    }
    const tenantStores = this.dataset.stores.filter(
      (s) =>
        s.tenantId === user.tenant_id &&
        s.store.is_active &&
        allowedBranches.has(s.store.branch_id) &&
        (!branchId || s.store.branch_id === branchId),
    );
    const activeItems = this.dataset.menuItems
      .filter((m) => m.tenantId === user.tenant_id && m.item.is_active)
      .map((m) => m.item);
    const activeMappings = this.dataset.mappings.filter(
      (mp) => mp.tenantId === user.tenant_id && mp.mapping.is_active,
    );

    const channels = tenantStores.map((entry) => {
      const st = entry.store;
      const mappedIds = new Set(
        activeMappings
          .filter(
            (mp) =>
              mp.mapping.integration_id === st.integration_id &&
              mp.mapping.external_store_id === st.external_store_id,
          )
          .map((mp) => mp.mapping.menu_item_id),
      );
      const unmapped = activeItems
        .filter((it) => !mappedIds.has(it.id))
        .map((it) => ({
          item_id: it.id,
          sku: it.internal_sku,
          name: it.canonical_name_ar,
          category: it.category ?? null,
          partner_integration_id: st.integration_id,
          partner_name: st.source_name,
          branch_id: st.branch_id,
          branch_name: st.branch_name,
        }));
      const targeted = activeItems.length;
      const mapped = targeted - unmapped.length;
      return {
        branch_id: st.branch_id,
        branch_code: st.branch_code,
        branch_name: st.branch_name,
        partner_integration_id: st.integration_id,
        partner_source_code: st.source_code,
        partner_name: st.source_name,
        external_store_ids: [st.external_store_id],
        targeted_active_items_count: targeted,
        mapped_items_count: mapped,
        unmapped_items_count: unmapped.length,
        unmapped_rate: targeted > 0 ? Number((unmapped.length / targeted).toFixed(4)) : 0,
        unmapped_items: unmapped,
      };
    });

    const totalTargeted = channels.reduce((s, c) => s + c.targeted_active_items_count, 0);
    const totalMapped = channels.reduce((s, c) => s + c.mapped_items_count, 0);
    const totalUnmapped = totalTargeted - totalMapped;
    return clone_value({
      generated_at: new Date().toISOString(),
      total_targeted_pairs: totalTargeted,
      total_mapped_pairs: totalMapped,
      total_unmapped_pairs: totalUnmapped,
      overall_unmapped_rate: totalTargeted > 0 ? Number((totalUnmapped / totalTargeted).toFixed(4)) : 0,
      channels,
    });
  }

  private readonly salesGoals = new Map<string, { goal_yer: string | null; set_at: string }>();

  async get_sales_goal(branchId: string, options?: RequestControlOptions) {
    assert_not_aborted(options?.signal);
    const endpoint = "/api/v1/insights/sales-goal";
    if (!this.get_authorized_branch_ids(this.require_restaurant_user(endpoint)).has(branchId)) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint, detail: "Branch access denied" });
    }
    return { branch_id: branchId, goal_yer: null, set_at: null, ...this.salesGoals.get(branchId) };
  }

  async set_sales_goal(branchId: string, goalYer: number | null) {
    const endpoint = "/api/v1/insights/sales-goal";
    if (this.require_restaurant_user(endpoint).role !== "RESTAURANT_ADMIN") {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint, detail: "Only the restaurant admin sets the goal" });
    }
    await this.get_sales_goal(branchId);
    this.salesGoals.set(branchId, { goal_yer: goalYer === null ? null : String(goalYer), set_at: new Date().toISOString() });
    return this.get_sales_goal(branchId);
  }

  async get_partner_scorecard(
    params: import("@/api/api_client").PartnerScorecardQueryParams,
    options?: RequestControlOptions,
  ): Promise<PartnerCommercialScorecardResponse> {
    if (options?.signal?.aborted) throw new DOMException("Aborted", "AbortError");
    const ep = "/api/v1/insights/partner-scorecard";
    const user = this.require_restaurant_user(ep);
    if (user.role !== "RESTAURANT_ADMIN" && user.role !== "BRANCH_SUPERVISOR") {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint: ep, detail: "Forbidden for CASHIER" });
    }
    this.require_settlement_perm(user, "settlements.read", ep);
    const allowedBranches = this.get_authorized_branch_ids(user);
    if (!allowedBranches.has(params.branch_id)) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint: ep, detail: "Branch access denied" });
    }
    const branchEntry = this.dataset.branches.find(
      (b) => b.tenantId === user.tenant_id && b.branch.id === params.branch_id,
    );
    if (!branchEntry) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint: ep, detail: "Branch not found" });
    }
    const br = branchEntry.branch;
    const days = params.days ?? 30;
    const now = new Date();
    const start = new Date(now.getTime() - (days - 1) * 86_400_000);
    const tenantIntegrations = this.dataset.integrations.filter(
      (i) => i.tenantId === user.tenant_id && i.integration.is_active,
    );
    const tenantOrders = this.dataset.orders.filter(
      (o) => o.tenantId === user.tenant_id && o.detail.branch_id === params.branch_id,
    );

    const partners = tenantIntegrations.map((entry) => {
      const integ = entry.integration;
      const chOrders = tenantOrders.filter((o) => o.detail.source_code === integ.source_code);
      const cancelled = chOrders.filter((o) => o.detail.status === "CANCELLED").length;
      const eligible = chOrders.filter((o) => o.detail.status !== "CANCELLED");
      let totalMicro = 0n;
      for (const ord of eligible) {
        const netStr = restaurant_amount(ord.detail) ?? ord.detail.total_amount;
        totalMicro += parse_decimal_micro(netStr) ?? 0n;
      }
      const eligibleCount = eligible.length;
      const denom = eligibleCount + cancelled;
      const aovMicro = eligibleCount > 0 ? totalMicro / BigInt(eligibleCount) : null;
      const zero = "0.000";
      return {
        partner_integration_id: integ.integration_id,
        partner_source_code: integ.source_code,
        partner_name: integ.source_name,
        eligible_orders_count: eligibleCount,
        cancelled_orders_count: cancelled,
        cancellation_numerator: cancelled,
        cancellation_denominator: denom,
        cancellation_rate: denom > 0 ? Number((cancelled / denom).toFixed(4)) : null,
        restaurant_sales_yer: format_micro_decimal(totalMicro),
        aov_yer: aovMicro !== null ? format_micro_decimal(aovMicro) : null,
        commission_status: "unavailable" as const,
        commission_rate: null,
        estimated_commission_yer: null,
        estimated_net_revenue_yer: null,
        unsettled_balance_aging: {
          bucket_0_7_days_yer: format_micro_decimal(totalMicro),
          bucket_8_15_days_yer: zero,
          bucket_16_30_days_yer: zero,
          bucket_over_30_days_yer: zero,
          total_unsettled_yer: format_micro_decimal(totalMicro),
          unclaimed_orders_count: eligibleCount,
          unclaimed_orders_amount_yer: format_micro_decimal(totalMicro),
          open_settlements_count: 0,
          open_settlements_remaining_yer: zero,
          draft_settlements_count: 0,
          approved_settlements_count: 0,
          partially_paid_settlements_count: 0,
        },
      };
    });

    const comparable = partners.filter((p) => p.eligible_orders_count >= 5);
    return clone_value({
      branch_id: br.id,
      branch_code: br.code,
      branch_name: br.name,
      currency: "YER",
      timezone: "Asia/Aden",
      days,
      window_start: start.toISOString().slice(0, 10),
      window_end: now.toISOString().slice(0, 10),
      data_mode: params.include_training ? "combined_training" : "live",
      training_excluded_from_aging: true,
      generated_at: now.toISOString(),
      comparison_available: comparable.length >= 2,
      comparison_insufficient_reason:
        comparable.length < 2
          ? "تتطلب المقارنة العادلة بين الشركاء وجود شريكين على الأقل بعينة لا تقل عن 5 طلبات مؤهلة لكل شريك ضمن نفس الفرع والفترة."
          : null,
      comparison_drivers: [],
      partners,
    });
  }

  async get_daypart_insights(
    params: import("@/api/api_client").DaypartInsightsQueryParams,
    options?: RequestControlOptions,
  ): Promise<BranchDaypartInsightsResponse> {
    if (options?.signal?.aborted) throw new DOMException("Aborted", "AbortError");
    const ep = "/api/v1/insights/dayparts";
    const user = this.require_restaurant_user(ep);
    if (user.role !== "RESTAURANT_ADMIN" && user.role !== "BRANCH_SUPERVISOR") {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint: ep, detail: "Forbidden role" });
    }
    const allowedBranches = this.get_authorized_branch_ids(user);
    if (!allowedBranches.has(params.branch_id)) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint: ep, detail: "Branch access denied" });
    }
    const branchEntry = this.dataset.branches.find(
      (b) => b.tenantId === user.tenant_id && b.branch.id === params.branch_id,
    );
    if (!branchEntry) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint: ep, detail: "Branch not found" });
    }
    const br = branchEntry.branch;
    const horizonDays = Math.min(14, Math.max(1, params.horizon_days ?? 7));
    const now = new Date();
    const nowMs = now.getTime();
    const start = new Date(nowMs - 179 * 86_400_000);
    const windowStartDate = toYemenLocalDate(start.toISOString(), nowMs);
    const windowEndDate = toYemenLocalDate(now.toISOString(), nowMs);
    const recent7Dates: string[] = [];
    for (let offset = 6; offset >= 0; offset -= 1) {
      recent7Dates.push(toYemenLocalDate(new Date(nowMs - offset * 86_400_000).toISOString(), nowMs));
    }

    const mappedBranchIntegrationIds = new Set(
      this.dataset.stores
        .filter(
          (s) =>
            s.tenantId === user.tenant_id &&
            s.store.branch_id === params.branch_id &&
            s.store.is_active,
        )
        .map((s) => s.store.integration_id),
    );
    const tenantIntegrations = this.dataset.integrations.filter(
      (i) =>
        i.tenantId === user.tenant_id &&
        i.integration.is_active &&
        mappedBranchIntegrationIds.has(i.integration.integration_id),
    );
    const activeSourceCodes = new Set(tenantIntegrations.map((i) => i.integration.source_code));

    const eligible = this.dataset.orders.filter((o) => {
      if (
        o.tenantId !== user.tenant_id ||
        o.detail.branch_id !== params.branch_id ||
        o.detail.status === "CANCELLED" ||
        !activeSourceCodes.has(o.detail.source_code)
      ) {
        return false;
      }
      const localDay = toYemenLocalDate(o.detail.placed_at, nowMs);
      return localDay >= windowStartDate && localDay <= windowEndDate;
    });
    const totalEligible = eligible.length;

    const dpCounts = new Map<string, number>();
    const dpDailyCounts = new Map<string, Map<string, number>>();
    const dpLatestDay = new Map<string, string>();
    const dpLatestIso = new Map<string, string>();
    for (const s of YEMEN_DAYPARTS) {
      dpCounts.set(s.code, 0);
      dpDailyCounts.set(s.code, new Map());
    }
    let latestIso: string | null = null;
    for (const ord of eligible) {
      const code = classifyYemenDaypartFromIso(ord.detail.placed_at, nowMs);
      const localDay = toYemenLocalDate(ord.detail.placed_at, nowMs);
      dpCounts.set(code, (dpCounts.get(code) ?? 0) + 1);
      const perDay = dpDailyCounts.get(code)!;
      perDay.set(localDay, (perDay.get(localDay) ?? 0) + 1);
      const prevDpDay = dpLatestDay.get(code);
      if (!prevDpDay || localDay > prevDpDay) {
        dpLatestDay.set(code, localDay);
      }
      const prevDpIso = dpLatestIso.get(code);
      if (!prevDpIso || ord.detail.placed_at > prevDpIso) {
        dpLatestIso.set(code, ord.detail.placed_at);
      }
      if (!latestIso || ord.detail.placed_at > latestIso) {
        latestIso = ord.detail.placed_at;
      }
    }

    const dayparts = YEMEN_DAYPARTS.map((spec) => {
      const count = dpCounts.get(spec.code) ?? 0;
      const perDay = dpDailyCounts.get(spec.code)!;
      const activeDays = perDay.size;
      const share = totalEligible > 0 ? Number(((count / totalEligible) * 100).toFixed(2)) : 0;
      const dpFreshness = dpLatestIso.get(spec.code) ?? null;
      if (count === 0) {
        return {
          daypart_code: spec.code,
          label_ar: spec.label_ar,
          start_hour_local: spec.start_hour_local,
          end_hour_local: spec.end_hour_local,
          window_label_local: spec.window_label_local,
          status: "INACTIVE_WINDOW" as const,
          model_name: "SeasonalNaive(7)",
          observed_orders_count: 0,
          observed_order_share_pct: 0,
          active_days_count: 0,
          next_day_forecast: null,
          seven_day_forecast_total: null,
          horizon_forecast_total: null,
          mae: null,
          wape: null,
          evaluated_points: 0,
          confidence_level: "INSUFFICIENT_DATA" as const,
          insufficient_data_reason:
            "فترة غير نشطة — لم يستقبل الفرع طلبات مؤهلة خلال هذه الفترة في نافذة التحليل.",
          data_freshness_at: null,
          daily_forecast: [],
          top_items: [],
        };
      }
      if (activeDays < 14) {
        return {
          daypart_code: spec.code,
          label_ar: spec.label_ar,
          start_hour_local: spec.start_hour_local,
          end_hour_local: spec.end_hour_local,
          window_label_local: spec.window_label_local,
          status: "INSUFFICIENT_DATA" as const,
          model_name: "SeasonalNaive(7)",
          observed_orders_count: count,
          observed_order_share_pct: share,
          active_days_count: activeDays,
          next_day_forecast: null,
          seven_day_forecast_total: null,
          horizon_forecast_total: null,
          mae: null,
          wape: null,
          evaluated_points: 0,
          confidence_level: "INSUFFICIENT_DATA" as const,
          insufficient_data_reason:
            `فترة ${spec.label_ar} تحتوي ${activeDays} أيام نشاط فقط خلال نافذة التحليل (الحد الأدنى المعتمد للتوقع هو 14 يوم نشاط).`,
          data_freshness_at: dpFreshness,
          daily_forecast: [],
          top_items: [],
        };
      }
      const last7Vals = recent7Dates.map((d) => perDay.get(d) ?? 0);
      const recent7Total = last7Vals.reduce((acc, v) => acc + v, 0);
      if (recent7Total === 0) {
        const lastDay = dpLatestDay.get(spec.code) ?? windowStartDate;
        return {
          daypart_code: spec.code,
          label_ar: spec.label_ar,
          start_hour_local: spec.start_hour_local,
          end_hour_local: spec.end_hour_local,
          window_label_local: spec.window_label_local,
          status: "INSUFFICIENT_DATA" as const,
          model_name: "SeasonalNaive(7)",
          observed_orders_count: count,
          observed_order_share_pct: share,
          active_days_count: activeDays,
          next_day_forecast: null,
          seven_day_forecast_total: null,
          horizon_forecast_total: null,
          mae: null,
          wape: null,
          evaluated_points: 0,
          confidence_level: "INSUFFICIENT_DATA" as const,
          insufficient_data_reason:
            `بيانات العرض التاريخية لفترة ${spec.label_ar} (${activeDays} يوم نشاط حتى ${lastDay}) غير حديثة بما يكفي لإصدار توقع تشغيلي حي؛ يمتنع النموذج عن إصدار توقع صفري مضلل حتى تتوفر طلبات حديثة.`,
          data_freshness_at: dpFreshness,
          daily_forecast: [],
          top_items: [],
        };
      }

      const dailyForecast = Array.from({ length: horizonDays }, (_, step) => {
        const fcDate = new Date(nowMs + (step + 1) * 86_400_000);
        const fcLocalDate = toYemenLocalDate(fcDate.toISOString(), nowMs);
        const weekday = new Date(`${fcLocalDate}T00:00:00Z`).getUTCDay();
        // Yemen weekend: Thursday (4) & Friday (5) in JS getUTCDay()
        return {
          forecast_date: fcLocalDate,
          predicted_orders: Number((last7Vals[step % 7] ?? 0).toFixed(2)),
          is_yemen_weekend: weekday === 4 || weekday === 5,
        };
      });
      const sevenDayTotal = Number(last7Vals.reduce((acc, v) => acc + v, 0).toFixed(2));
      const horizonTotal = Number(
        dailyForecast.reduce((acc, pt) => acc + pt.predicted_orders, 0).toFixed(2),
      );
      return {
        daypart_code: spec.code,
        label_ar: spec.label_ar,
        start_hour_local: spec.start_hour_local,
        end_hour_local: spec.end_hour_local,
        window_label_local: spec.window_label_local,
        status: "OK" as const,
        model_name: "SeasonalNaive(7)",
        observed_orders_count: count,
        observed_order_share_pct: share,
        active_days_count: activeDays,
        next_day_forecast: dailyForecast[0]?.predicted_orders ?? null,
        seven_day_forecast_total: sevenDayTotal,
        horizon_forecast_total: horizonTotal,
        mae: null,
        wape: null,
        evaluated_points: 0,
        confidence_level: "INSUFFICIENT_DATA" as const,
        insufficient_data_reason:
          "تظهر قيم MAE/WAPE الحقيقية خارج العينة عند الاتصال ببيانات التشغيل الحية.",
        data_freshness_at: dpFreshness,
        daily_forecast: dailyForecast,
        top_items: [],
      };
    });

    const channels = tenantIntegrations.map((entry) => {
      const integ = entry.integration;
      const chOrders = eligible.filter((o) => o.detail.source_code === integ.source_code);
      const activeSet = new Set(
        chOrders.map((o) => toYemenLocalDate(o.detail.placed_at, nowMs)),
      );
      const count = chOrders.length;
      const activeDays = activeSet.size;
      let peakCode: (typeof YEMEN_DAYPARTS)[number]["code"] | null = null;
      let peakLabel: string | null = null;
      let peakCount = 0;
      const breakdown = YEMEN_DAYPARTS.map((spec) => {
        const c = chOrders.filter(
          (o) => classifyYemenDaypartFromIso(o.detail.placed_at, nowMs) === spec.code,
        ).length;
        if (c > peakCount) {
          peakCount = c;
          peakCode = spec.code;
          peakLabel = spec.label_ar;
        }
        const dpTotal = dpCounts.get(spec.code) ?? 0;
        return {
          daypart_code: spec.code,
          label_ar: spec.label_ar,
          orders_count: c,
          partner_daypart_share_pct: count > 0 ? Number(((c / count) * 100).toFixed(2)) : 0,
          daypart_channel_share_pct: dpTotal > 0 ? Number(((c / dpTotal) * 100).toFixed(2)) : 0,
          avg_daily_orders: Number((c / 180).toFixed(2)),
        };
      });
      return {
        partner_integration_id: integ.integration_id,
        partner_source_code: integ.source_code,
        partner_name: integ.source_name,
        orders_count: count,
        order_share_pct: totalEligible > 0 ? Number(((count / totalEligible) * 100).toFixed(2)) : 0,
        active_days_count: activeDays,
        avg_daily_orders: Number((count / 180).toFixed(2)),
        avg_active_day_orders: activeDays > 0 ? Number((count / activeDays).toFixed(2)) : 0,
        peak_daypart_code: peakCode,
        peak_daypart_label_ar: peakLabel,
        daypart_breakdown: breakdown,
      };
    });

    channels.sort((a, b) => b.orders_count - a.orders_count || a.partner_name.localeCompare(b.partner_name));
    const comparable = channels.filter((c) => c.orders_count >= 10 && c.active_days_count >= 5);
    const summaryInsightsAr: string[] = [];
    if (comparable.length >= 2) {
      const leader = comparable[0]!;
      const runnerUp = comparable[1]!;
      summaryInsightsAr.push(
        `يتصدّر ${leader.partner_name} حجم الطلبات بحصة ${leader.order_share_pct.toFixed(1)}٪ (${leader.orders_count} طلبًا) مقابل ${runnerUp.partner_name} بحصة ${runnerUp.order_share_pct.toFixed(1)}٪ (${runnerUp.orders_count} طلبًا).`,
      );
      if (leader.peak_daypart_label_ar && runnerUp.peak_daypart_label_ar) {
        summaryInsightsAr.push(
          `فترة الذروة لدى ${leader.partner_name} هي «${leader.peak_daypart_label_ar}»، ولدى ${runnerUp.partner_name} هي «${runnerUp.peak_daypart_label_ar}» بتوقيت اليمن.`,
        );
      }
    }
    return clone_value({
      branch_id: br.id,
      branch_code: br.code,
      branch_name: br.name,
      timezone: "Asia/Aden",
      operating_hours_source: "OBSERVED_ORDERS",
      window_start: windowStartDate,
      window_end: windowEndDate,
      history_days: 180,
      horizon_days: horizonDays,
      baseline_model: "SeasonalNaive(7)",
      data_mode: params.include_training ? "combined_training" : "live",
      is_training_overlay: Boolean(params.include_training),
      total_eligible_orders: totalEligible,
      data_freshness_at: latestIso,
      generated_at: now.toISOString(),
      dayparts,
      channel_comparison: {
        comparison_available: comparable.length >= 2,
        comparison_insufficient_reason:
          channels.length === 0
            ? "لا توجد قنوات توصيل نشطة مربوطة بهذا الفرع."
            : comparable.length < 2
              ? "بيانات غير كافية للمقارنة العادلة بين القنوات (يلزم شريكان على الأقل بحد أدنى 10 طلبات مؤهلة و5 أيام نشاط لكل شريك)."
              : null,
        total_eligible_orders: totalEligible,
        active_partners_count: channels.length,
        summary_insights_ar: summaryInsightsAr,
        channels,
      },
    });
  }

  /* M2a Unit Economics in-memory mock store (isolated demo mode only) */
  private mockItemEconomics = new Map<string, { id: string; menu_item_id: string; estimated_cost_yer: string | null; margin_override_pct: string | null; notes: string | null; updated_at: string }>();
  private mockCategoryMargins = new Map<string, { id: string; category_id: string; default_margin_pct: string; notes: string | null; updated_at: string }>();
  private mockCommissionTerms: Array<PartnerCommissionTermDTO & { tenantId: string }> = [];

  private toMicro(v: string): bigint {
    const clean = v.trim();
    const neg = clean.startsWith("-");
    const abs = neg ? clean.slice(1) : clean;
    const [w = "0", f = ""] = abs.split(".");
    const out = BigInt(w) * 1000n + BigInt(f.padEnd(3, "0").slice(0, 3));
    return neg ? -out : out;
  }

  private fromMicro(v: bigint): string {
    const neg = v < 0n;
    const abs = neg ? -v : v;
    return `${neg ? "-" : ""}${abs / 1000n}.${(abs % 1000n).toString().padStart(3, "0")}`;
  }

  private rateToBp(v: string): bigint {
    const [w = "0", f = ""] = v.trim().split(".");
    return BigInt(w) * 10000n + BigInt(f.padEnd(4, "0").slice(0, 4));
  }

  private pctToBp(v: string): bigint {
    const [w = "0", f = ""] = v.trim().split(".");
    return BigInt(w) * 100n + BigInt(f.padEnd(2, "0").slice(0, 2));
  }

  private formatBpAsPct(bp: bigint): string {
    const neg = bp < 0n;
    const abs = neg ? -bp : bp;
    return `${neg ? "-" : ""}${abs / 100n}.${(abs % 100n).toString().padStart(2, "0")}`;
  }

  async get_unit_economics_overview(
    params?: { readonly branch_id?: string; readonly as_of?: string },
    options?: RequestControlOptions,
  ): Promise<UnitEconomicsOverviewResponse> {
    assert_not_aborted(options?.signal);
    const user = this.require_restaurant_user("/api/v1/unit-economics/overview");
    if (user.role === "CASHIER") {
      throw new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint: "/api/v1/unit-economics/overview",
        detail: "Unit economics are restricted to RESTAURANT_ADMIN and BRANCH_SUPERVISOR.",
      });
    }
    const asOfIso = params?.as_of ?? new Date().toISOString();
    const asOfMs = Date.parse(asOfIso);
    const integrations = this.dataset.integrations
      .filter((e) => e.tenantId === user.tenant_id && e.integration.is_active)
      .map((e) => e.integration);
    const pricingRows = (this.dataset.pricing ?? [])
      .filter((r) => r.tenantId === user.tenant_id)
      .map((r) => r.item);
    const tenantTerms = this.mockCommissionTerms.filter((t) => t.tenantId === user.tenant_id);

    const partnerComm = new Map<string, { rate: string | null; rateBp: bigint | null; src: "COMMISSION_TERMS" | "UNAVAILABLE"; basis: PartnerCommissionTermDTO["calculation_basis"] | null }>();
    const partners: UnitEconomicsPartnerSummaryDTO[] = integrations.map((integ) => {
      const matching = tenantTerms
        .filter((t) => t.integration_id === integ.integration_id && Date.parse(t.effective_from) <= asOfMs && (!t.effective_to || Date.parse(t.effective_to) > asOfMs))
        .sort((a, b) => Date.parse(b.effective_from) - Date.parse(a.effective_from));
      if (matching.length > 0) {
        const chosen = matching[0]!;
        const bp = this.rateToBp(chosen.commission_rate);
        partnerComm.set(integ.integration_id, { rate: chosen.commission_rate, rateBp: bp, src: "COMMISSION_TERMS", basis: chosen.calculation_basis });
        return {
          integration_id: integ.integration_id,
          source_code: integ.source_code,
          source_name: integ.source_name,
          effective_commission_rate: chosen.commission_rate,
          effective_commission_rate_pct: this.formatBpAsPct(bp),
          commission_source: "COMMISSION_TERMS",
          calculation_basis: chosen.calculation_basis,
        };
      }
      partnerComm.set(integ.integration_id, { rate: null, rateBp: null, src: "UNAVAILABLE", basis: null });
      return {
        integration_id: integ.integration_id,
        source_code: integ.source_code,
        source_name: integ.source_name,
        effective_commission_rate: null,
        effective_commission_rate_pct: null,
        commission_source: "UNAVAILABLE",
        calculation_basis: null,
      };
    });

    const contributions: ItemPartnerContributionDTO[] = [];
    const alerts: PriceOverrideSuggestionDTO[] = [];
    let est = 0;
    let unavail = 0;
    let neg = 0;
    let weak = 0;
    let healthy = 0;

    for (const item of pricingRows) {
      if (!item.is_active) continue;
      const ie = this.mockItemEconomics.get(`${user.tenant_id}:${item.id}`);
      const cm = item.category_id ? this.mockCategoryMargins.get(`${user.tenant_id}:${item.category_id}`) : undefined;
      for (const integ of integrations) {
        const pp = item.partner_prices.find((p) => p.integration_id === integ.integration_id);
        const effPriceStr = pp?.override_price ?? item.base_price;
        const priceMicro = this.toMicro(effPriceStr);
        const priceSource = pp?.override_price ? "PARTNER_OVERRIDE" : "BASE_PRICE";

        let costMicro: bigint | null = null;
        let costSource: ItemPartnerContributionDTO["cost_source"] = "UNAVAILABLE";
        if (ie?.estimated_cost_yer != null) {
          costMicro = this.toMicro(ie.estimated_cost_yer);
          costSource = "ITEM_COST";
        } else if (ie?.margin_override_pct != null) {
          const mBp = this.pctToBp(ie.margin_override_pct);
          costMicro = (priceMicro * (10000n - mBp) + 5000n) / 10000n;
          costSource = "ITEM_MARGIN_OVERRIDE";
        } else if (cm) {
          const mBp = this.pctToBp(cm.default_margin_pct);
          costMicro = (priceMicro * (10000n - mBp) + 5000n) / 10000n;
          costSource = "CATEGORY_DEFAULT_MARGIN";
        }

        const pc = partnerComm.get(integ.integration_id)!;
        const missing: string[] = [];
        if (costMicro === null) missing.push("COST_OR_MARGIN");
        if (pc.rateBp === null) missing.push("PARTNER_COMMISSION");
        if (priceMicro <= 0n) missing.push("POSITIVE_ITEM_PRICE");

        if (missing.length > 0 || costMicro === null || pc.rateBp === null || !pc.basis) {
          unavail += 1;
          contributions.push({
            menu_item_id: item.id,
            internal_sku: item.internal_sku,
            canonical_name_ar: item.canonical_name_ar,
            category_id: item.category_id ?? null,
            category_name_ar: item.category ?? null,
            integration_id: integ.integration_id,
            source_code: integ.source_code,
            source_name: integ.source_name,
            currency: item.currency,
            eligible_item_price_yer: this.fromMicro(priceMicro),
            price_source: priceSource,
            merchant_discount_share_yer: "0.000",
            estimated_cost_yer: costMicro !== null ? this.fromMicro(costMicro) : null,
            cost_source: costSource,
            commission_rate: pc.rate,
            commission_rate_pct: pc.rateBp !== null ? this.formatBpAsPct(pc.rateBp) : null,
            commission_source: pc.src,
            calculation_basis: pc.basis,
            allocated_partner_commission_yer: null,
            estimated_contribution_yer: null,
            net_margin_pct: null,
            estimation_status: "UNAVAILABLE",
            missing_inputs: missing,
            alert_level: "UNAVAILABLE",
            formula_summary: "غير متاح لعدم اكتمال المدخلات (التكلفة/الهامش أو عمولة الشريك).",
            price_override_suggestion: null,
          });
          continue;
        }

        est += 1;
        const commMicro = (priceMicro * pc.rateBp + 5000n) / 10000n;
        const contribMicro = priceMicro - commMicro - costMicro;
        const marginBp = (contribMicro * 10000n) / priceMicro;
        let alertLevel: ItemPartnerContributionDTO["alert_level"] = "HEALTHY";
        let suggestion: PriceOverrideSuggestionDTO | null = null;
        if (contribMicro <= 0n) {
          alertLevel = "NEGATIVE_MARGIN";
          neg += 1;
        } else if (marginBp < 1000n) {
          alertLevel = "WEAK_MARGIN";
          weak += 1;
        } else {
          healthy += 1;
        }
        if (alertLevel === "NEGATIVE_MARGIN" || alertLevel === "WEAK_MARGIN") {
          const denomBp = 10000n - pc.rateBp - 1500n;
          const sugMicro = costSource === "ITEM_COST" && denomBp > 0n
            ? (costMicro * 10000n + denomBp / 2n) / denomBp
            : null;
          suggestion = {
            menu_item_id: item.id,
            integration_id: integ.integration_id,
            alert_level: alertLevel,
            current_price_yer: this.fromMicro(priceMicro),
            suggested_price_yer: sugMicro !== null ? this.fromMicro(sugMicro > priceMicro ? sugMicro : priceMicro) : null,
            target_margin_pct: "15.00",
            reason_ar: `هامش الصنف «${item.canonical_name_ar}» لدى ${integ.source_name} ${alertLevel === "NEGATIVE_MARGIN" ? "سالب" : "ضعيف"}. يُقترح مراجعة تسعير الشريك يدويًا.`,
            target_route: "/catalog/pricing",
          };
          alerts.push(suggestion);
        }
        contributions.push({
          menu_item_id: item.id,
          internal_sku: item.internal_sku,
          canonical_name_ar: item.canonical_name_ar,
          category_id: item.category_id ?? null,
          category_name_ar: item.category ?? null,
          integration_id: integ.integration_id,
          source_code: integ.source_code,
          source_name: integ.source_name,
          currency: item.currency,
          eligible_item_price_yer: this.fromMicro(priceMicro),
          price_source: priceSource,
          merchant_discount_share_yer: "0.000",
          estimated_cost_yer: this.fromMicro(costMicro),
          cost_source: costSource,
          commission_rate: pc.rate,
          commission_rate_pct: this.formatBpAsPct(pc.rateBp),
          commission_source: pc.src,
          calculation_basis: pc.basis,
          allocated_partner_commission_yer: this.fromMicro(commMicro),
          estimated_contribution_yer: this.fromMicro(contribMicro),
          net_margin_pct: this.formatBpAsPct(marginBp),
          estimation_status: "ESTIMATED",
          missing_inputs: [],
          alert_level: alertLevel,
          formula_summary: `${this.fromMicro(priceMicro)} - 0.000 - ${this.fromMicro(commMicro)} - ${this.fromMicro(costMicro)} = ${this.fromMicro(contribMicro)} ${item.currency} (excl. delivery_fee)`,
          price_override_suggestion: suggestion,
        });
      }
    }

    return clone_value({
      branch_id: params?.branch_id ?? null,
      as_of: asOfIso,
      weak_margin_threshold_pct: "10.00",
      target_margin_pct: "15.00",
      disclaimer_ar: "تقديرية لمساعدة القرار وليست ربحًا محاسبيًا نهائيًا. تُستبعد رسوم التوصيل دائمًا من مبيعات المطعم، ولا يُفترض تحمل أي خصم ترويجي غير مسجل.",
      summary: {
        total_pairs: contributions.length,
        estimated_pairs: est,
        unavailable_pairs: unavail,
        negative_margin_count: neg,
        weak_margin_count: weak,
        healthy_count: healthy,
      },
      partners,
      commission_terms: tenantTerms.map(({ tenantId: _t, ...rest }) => rest),
      category_margin_defaults: [...this.mockCategoryMargins.entries()]
        .filter(([k]) => k.startsWith(`${user.tenant_id}:`))
        .map(([, v]) => ({ ...v, category_name_ar: "" })),
      item_unit_economics: [...this.mockItemEconomics.entries()]
        .filter(([k]) => k.startsWith(`${user.tenant_id}:`))
        .map(([, v]) => {
          const item = pricingRows.find((r) => r.id === v.menu_item_id);
          return {
            ...v,
            internal_sku: item?.internal_sku ?? "",
            canonical_name_ar: item?.canonical_name_ar ?? "",
            category_id: item?.category_id ?? null,
            category_name_ar: item?.category ?? null,
          };
        }),
      contributions,
      alerts,
    });
  }

  async upsert_item_unit_economics(
    menuItemId: string,
    payload: UpsertItemUnitEconomicsRequest,
  ): Promise<ItemUnitEconomicsDTO> {
    const user = this.require_restaurant_user(`/api/v1/unit-economics/items/${menuItemId}`);
    if (user.role !== "RESTAURANT_ADMIN") {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint: `/api/v1/unit-economics/items/${menuItemId}`, detail: "RESTAURANT_ADMIN required" });
    }
    const item = (this.dataset.pricing ?? []).find((r) => r.tenantId === user.tenant_id && r.item.id === menuItemId)?.item;
    if (!item) {
      throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint: `/api/v1/unit-economics/items/${menuItemId}`, detail: "Menu item not found" });
    }
    const now = new Date().toISOString();
    const rec = {
      id: `iue-${menuItemId}`,
      menu_item_id: menuItemId,
      estimated_cost_yer: payload.estimated_cost_yer != null ? this.fromMicro(this.toMicro(String(payload.estimated_cost_yer))) : null,
      margin_override_pct: payload.margin_override_pct != null ? this.formatBpAsPct(this.pctToBp(String(payload.margin_override_pct))) : null,
      notes: payload.notes ?? null,
      updated_at: now,
    };
    this.mockItemEconomics.set(`${user.tenant_id}:${menuItemId}`, rec);
    return { ...rec, internal_sku: item.internal_sku, canonical_name_ar: item.canonical_name_ar, category_id: item.category_id ?? null, category_name_ar: item.category ?? null };
  }

  async upsert_category_margin_default(
    categoryId: string,
    payload: UpsertCategoryMarginDefaultRequest,
  ): Promise<CategoryMarginDefaultDTO> {
    const user = this.require_restaurant_user(`/api/v1/unit-economics/categories/${categoryId}`);
    if (user.role !== "RESTAURANT_ADMIN") {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint: `/api/v1/unit-economics/categories/${categoryId}`, detail: "RESTAURANT_ADMIN required" });
    }
    const now = new Date().toISOString();
    const rec = {
      id: `cmd-${categoryId}`,
      category_id: categoryId,
      default_margin_pct: this.formatBpAsPct(this.pctToBp(String(payload.default_margin_pct))),
      notes: payload.notes ?? null,
      updated_at: now,
    };
    this.mockCategoryMargins.set(`${user.tenant_id}:${categoryId}`, rec);
    return { ...rec, category_name_ar: "" };
  }

  async create_commission_term(
    payload: CreatePartnerCommissionTermRequest,
  ): Promise<PartnerCommissionTermDTO> {
    const user = this.require_restaurant_user("/api/v1/unit-economics/commission-terms");
    if (user.role !== "RESTAURANT_ADMIN" || !user.tenant_id) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint: "/api/v1/unit-economics/commission-terms", detail: "RESTAURANT_ADMIN required" });
    }
    const integ = this.dataset.integrations.find((e) => e.tenantId === user.tenant_id && e.integration.integration_id === payload.integration_id)?.integration;
    if (!integ) {
      throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint: "/api/v1/unit-economics/commission-terms", detail: "Integration not found" });
    }
    const now = new Date().toISOString();
    const rateStr = String(payload.commission_rate);
    const bp = this.rateToBp(rateStr);
    const term: PartnerCommissionTermDTO & { tenantId: string } = {
      tenantId: user.tenant_id,
      id: `pct-${Date.now()}`,
      integration_id: integ.integration_id,
      source_code: integ.source_code,
      source_name: integ.source_name,
      commission_rate: `${bp / 10000n}.${(bp % 10000n).toString().padStart(4, "0")}`,
      commission_rate_pct: this.formatBpAsPct(bp),
      calculation_basis: payload.calculation_basis ?? "RESTAURANT_SALES_EXCL_DELIVERY",
      effective_from: payload.effective_from,
      effective_to: payload.effective_to ?? null,
      notes: payload.notes ?? null,
      created_at: now,
      updated_at: now,
    };
    const fromMs = Date.parse(term.effective_from);
    for (const prev of this.mockCommissionTerms) {
      if (prev.tenantId === user.tenant_id && prev.integration_id === term.integration_id && !prev.effective_to && Date.parse(prev.effective_from) < fromMs) {
        prev.effective_to = term.effective_from;
      }
    }
    this.mockCommissionTerms.unshift(term);
    const { tenantId: _t, ...dto } = term;
    return dto;
  }

  /* M2b Action Feed in-memory mock store (isolated demo mode only, ZERO PII) */
  private mockDecisionItems = new Map<string, ActionFeedItemDTO & { tenantId: string }>();
  private mockDecisionAudit = new Map<string, DecisionAuditEventDTO[]>();

  private seedMockDecisions(tenantId: string, branchId: string, role: string): void {
    const prefix = `${tenantId}:${branchId}:`;
    const existing = [...this.mockDecisionItems.keys()].some((k) => k.startsWith(prefix));
    if (existing) return;
    const nowIso = new Date().toISOString();
    const allowed: ActionFeedItemDTO["allowed_actions"] =
      role === "RESTAURANT_ADMIN"
        ? ["PENDING", "REVIEWED", "ACCEPTED", "DISMISSED", "SNOOZED", "RESOLVED", "FALSE_ALARM"]
        : ["PENDING", "REVIEWED", "DISMISSED", "SNOOZED", "FALSE_ALARM"];
    const baseItems: Array<
      Omit<ActionFeedItemDTO, "branch_id" | "allowed_actions" | "created_at" | "updated_at" | "requires_human_approval"> & {
        requires_human_approval?: boolean;
      }
    > = [
      {
        id: `d1000000-0000-4000-8000-${branchId.slice(-12)}`,
        decision_type: "NEGATIVE_MARGIN",
        evidence: { kind: "PRICE", current: 4200, total: 5100, partner_name: "وصّلي", partner_code: "mock_partner_a", dishes: [{ name: "زربيان لحم" }] },
        source_type: "UNIT_ECONOMICS",
        status: "PENDING",
        priority_score: "88.00",
        title_ar: "زربيان لحم يُباع بخسارة في وصّلي",
        summary_ar: "السعر الحالي لا يغطي تكلفة الصنف وعمولة التطبيق.",
        reason_ar: "سعر الشريك الحالي لا يغطي التكلفة المقدرة وعمولة القناة.",
        expected_impact_ar: "راجع السعر في هذا التطبيق، ولن يتغير إلا إذا غيّرته أنت.",
        target_route: "/catalog/pricing",
        target_entity_type: "MENU_ITEM",
        target_entity_id: null,
        integration_id: null,
        data_freshness_at: nowIso,
        dismiss_reason: null,
        dismiss_note: null,
        cooldown_days: null,
        cooldown_until: null,
        snoozed_until: null,
        age_hours: 3.5,
        last_acted_at: null,
      },
      {
        id: `d2000000-0000-4000-8000-${branchId.slice(-12)}`,
        decision_type: "SILENT_OUT_OF_STOCK",
        evidence: { kind: "DISH_STOPPED", current: 0, usual: 4, others: 5, partner_name: "وصّلي", partner_code: "mock_partner_a", dishes: [{ name: "فتة بر" }] },
        source_type: "CATALOG_MONITOR",
        status: "PENDING",
        priority_score: "81.00",
        title_ar: "قد لا يظهر فتة بر في وصّلي",
        summary_ar: "لم يُطلب فتة بر من وصّلي خلال فترة الغداء، والمعتاد نحو 4.",
        reason_ar: "احتمال مشكلة ظهور/توفر/ربط لدى الشريك وليس تأكيد نفاد فعلي. لا يُعدّل النظام توفر الصنف تلقائيًا.",
        expected_impact_ar: "افتح تطبيق وصّلي وتأكد أن الصنف ظاهر ومتاح للزبائن.",
        target_route: "/catalog/mappings",
        target_entity_type: "MENU_ITEM",
        target_entity_id: null,
        integration_id: null,
        data_freshness_at: nowIso,
        dismiss_reason: null,
        dismiss_note: null,
        cooldown_days: null,
        cooldown_until: null,
        snoozed_until: null,
        age_hours: 2.0,
        last_acted_at: null,
      },
      {
        id: `d3000000-0000-4000-8000-${branchId.slice(-12)}`,
        decision_type: "OPERATIONAL_DISRUPTION",
        evidence: { kind: "UNSENT", current: 4, oldest_minutes: 60, dishes: [] },
        source_type: "OUTBOX_MONITOR",
        status: "PENDING",
        priority_score: "76.00",
        title_ar: "تعديلات لم تصل إلى تطبيقات التوصيل",
        summary_ar: "تعديلات فشل إرسالها: 1، ومتأخرة: 3.",
        reason_ar: "يظهر هذا التنبيه عند فشل أي تعديل أو تأخره أكثر من 15 دقيقة.",
        expected_impact_ar: "أعد الإرسال حتى يرى الزبون السعر والتوفر الصحيحين.",
        target_route: "/catalog/sync",
        target_entity_type: "BRANCH",
        target_entity_id: branchId,
        integration_id: null,
        data_freshness_at: nowIso,
        dismiss_reason: null,
        dismiss_note: null,
        cooldown_days: null,
        cooldown_until: null,
        snoozed_until: null,
        age_hours: 1.0,
        last_acted_at: null,
      },
      {
        id: `d4000000-0000-4000-8000-${branchId.slice(-12)}`,
        decision_type: "PEAK_READINESS",
        evidence: { kind: "PEAK", current: 28, start_hour: 12, end_hour: 16, dishes: [{ name: "زربيان لحم", quantity: 9 }, { name: "فتة بر", quantity: 7 }] },
        source_type: "DAYPART_FORECAST",
        status: "PENDING",
        priority_score: "58.00",
        title_ar: "استعد لزحمة الغداء",
        summary_ar: "المتوقع نحو 28 طلبًا في هذه الفترة.",
        reason_ar: "الأرقام متوسط اليوم الواحد في آخر 7 أيام.",
        expected_impact_ar: "جهّز هذه الأصناف قبل بداية الفترة.",
        target_route: "/forecasting",
        target_entity_type: "BRANCH",
        target_entity_id: branchId,
        integration_id: null,
        data_freshness_at: nowIso,
        dismiss_reason: null,
        dismiss_note: null,
        cooldown_days: null,
        cooldown_until: null,
        snoozed_until: null,
        age_hours: 0.5,
        last_acted_at: null,
      },
      {
        id: `d5000000-0000-4000-8000-${branchId.slice(-12)}`,
        decision_type: "PROMO_RECOMMENDATION",
        evidence: { kind: "DISCOUNT", current: 10, dishes: [{ name: "زربيان دجاج" }] },
        source_type: "RULES_FIRST_V1",
        status: "PENDING",
        priority_score: "73.50",
        title_ar: "جرّب عرضًا على زربيان دجاج",
        summary_ar: "توصية عرض ترويجي بنسبة 10% — تتطلب موافقة قبل النشر.",
        reason_ar: "اجتاز الصنف حاجز الهامش التحفظي لدى وصّلي؛ لا يُنشر أي عرض تلقائيًا.",
        expected_impact_ar: "مراجعة العرض يدويًا وتجميد لقطة خط الأساس قبل الإطلاق.",
        target_route: "/catalog/promotions",
        target_entity_type: "MENU_ITEM",
        target_entity_id: null,
        integration_id: null,
        data_freshness_at: nowIso,
        dismiss_reason: null,
        dismiss_note: null,
        cooldown_days: null,
        cooldown_until: null,
        snoozed_until: null,
        age_hours: 1.5,
        last_acted_at: null,
        engine_type: "RULES_FIRST_V1",
        guardrail_status: "MARGIN_SAFE",
        rule_code: "R1_DECLINING_RECOVERY_PROMO",
        suggested_discount_pct: "10.000",
        supported_partners: ["وصّلي"],
        unsupported_partners: ["لقمة"],
        requires_human_approval: true,
      },
    ];
    for (const item of baseItems) {
      this.mockDecisionItems.set(`${prefix}${item.id}`, {
        tenantId,
        branch_id: branchId,
        allowed_actions: allowed,
        created_at: nowIso,
        updated_at: nowIso,
        ...item,
        requires_human_approval: item.requires_human_approval ?? true,
      });
    }
  }

  async get_action_feed(
    params: ActionFeedQueryParams,
    options?: RequestControlOptions,
  ): Promise<ActionFeedResponse> {
    assert_not_aborted(options?.signal);
    const endpoint = "/api/v1/actions/feed";
    const user = this.require_restaurant_user(endpoint);
    if (user.role === "CASHIER" || !user.tenant_id) {
      throw new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint,
        detail: "Action Feed is restricted to RESTAURANT_ADMIN and BRANCH_SUPERVISOR.",
      });
    }
    const allowedBranches = this.get_authorized_branch_ids(user);
    if (!allowedBranches.has(params.branch_id)) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint, detail: "Forbidden branch scope." });
    }
    const branch = this.dataset.branches.find(
      (b) => b.tenantId === user.tenant_id && b.branch.id === params.branch_id,
    )?.branch;
    if (!branch) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint, detail: "Branch not accessible." });
    }
    this.seedMockDecisions(user.tenant_id, params.branch_id, user.role);
    const allowedActions: ActionFeedItemDTO["allowed_actions"] =
      user.role === "RESTAURANT_ADMIN"
        ? ["PENDING", "REVIEWED", "ACCEPTED", "DISMISSED", "SNOOZED", "RESOLVED", "FALSE_ALARM"]
        : ["PENDING", "REVIEWED", "DISMISSED", "SNOOZED", "FALSE_ALARM"];
    const nowIso = new Date().toISOString();
    const nowMs = Date.now();
    const allItems: ActionFeedItemDTO[] = [...this.mockDecisionItems.values()]
      .filter((r) => r.tenantId === user.tenant_id && r.branch_id === params.branch_id)
      .map(({ tenantId: _t, ...rest }) => ({ ...rest, allowed_actions: allowedActions }))
      .sort((a, b) => Number(b.priority_score) - Number(a.priority_score));

    const suppressed = allItems.filter(
      (it) =>
        (it.status === "DISMISSED" && it.cooldown_until && Date.parse(it.cooldown_until) > nowMs) ||
        (it.status === "SNOOZED" && it.snoozed_until && Date.parse(it.snoozed_until) > nowMs),
    ).length;

    const counts = {
      total: allItems.length,
      pending: allItems.filter((i) => i.status === "PENDING").length,
      reviewed: allItems.filter((i) => i.status === "REVIEWED").length,
      accepted: allItems.filter((i) => i.status === "ACCEPTED").length,
      dismissed: allItems.filter((i) => i.status === "DISMISSED").length,
      snoozed: allItems.filter((i) => i.status === "SNOOZED").length,
      resolved: allItems.filter((i) => i.status === "RESOLVED").length,
      false_alarm: allItems.filter((i) => i.status === "FALSE_ALARM").length,
      suppressed_by_cooldown: suppressed,
    };

    const filtered = allItems.filter(
      (it) =>
        (!params.status || it.status === params.status) &&
        (!params.decision_type || it.decision_type === params.decision_type),
    );
    const yesterdayDate = new Date(nowMs - 86400000 + 3 * 3600000).toISOString().slice(0, 10);
    const topAlert = allItems.find((i) => i.status === "PENDING");
    return clone_value({
      branch_id: branch.id,
      branch_name: branch.name,
      timezone: "Asia/Aden",
      data_mode: "live",
      is_training_overlay: false,
      data_freshness_at: nowIso,
      generated_at: nowIso,
      owner_daily_brief: {
        branch_id: branch.id,
        branch_name: branch.name,
        reference_date_local: yesterdayDate,
        timezone: "Asia/Aden",
        data_freshness_at: nowIso,
        generated_at: nowIso,
        lines: [
          {
            key: "YESTERDAY_PERFORMANCE",
            label_ar: "أداء أمس",
            text_ar: `42 طلبًا مكتملًا أمس (${yesterdayDate})، أعلى بنسبة 8.5% من المعتاد.`,
            is_insufficient_data: false,
          },
          {
            key: "TOP_ALERT",
            label_ar: "أهم تنبيه",
            text_ar: topAlert ? `${topAlert.title_ar}.` : "لا توجد تنبيهات مالية أو تشغيلية حرجة.",
            is_insufficient_data: false,
          },
          {
            key: "TODAY_PEAK",
            label_ar: "الذروة المتوقعة",
            text_ar: "فترة الغداء (12:00–16:00) بمتوسط 28 طلبًا.",
            is_insufficient_data: false,
          },
          {
            key: "TOP_DECISION",
            label_ar: "القرار القادم",
            text_ar: topAlert ? `${topAlert.title_ar}.` : "لا توجد توصيات جديدة بانتظار قرار حاليًا.",
            is_insufficient_data: false,
          },
        ],
        yesterday: { orders: 42, usual_orders: 39 },
        peak: { label_ar: "الغداء", start_hour: 12, end_hour: 16, expected_orders: 28, dishes: [] },
        alert_ar: topAlert?.title_ar ?? null,
      },
      counts,
      items: filtered,
      suppressed_cooldown_count: suppressed,
    });
  }

  async act_on_decision(
    decisionId: string,
    payload: ActOnDecisionRequest,
  ): Promise<ActOnDecisionResponse> {
    const endpoint = `/api/v1/actions/${decisionId}/act`;
    const user = this.require_restaurant_user(endpoint);
    if (user.role === "CASHIER" || !user.tenant_id) {
      throw new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint,
        detail: "Decision actions are restricted to RESTAURANT_ADMIN and BRANCH_SUPERVISOR.",
      });
    }
    const foundEntry = [...this.mockDecisionItems.entries()].find(
      ([, v]) => v.tenantId === user.tenant_id && v.id === decisionId,
    );
    if (!foundEntry) {
      throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint, detail: "Decision item not found." });
    }
    const [key, item] = foundEntry;
    const allowedBranches = this.get_authorized_branch_ids(user);
    if (!allowedBranches.has(item.branch_id)) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint, detail: "Unauthorized branch." });
    }
    const allowedActions: ActionFeedItemDTO["allowed_actions"] =
      user.role === "RESTAURANT_ADMIN"
        ? ["PENDING", "REVIEWED", "ACCEPTED", "DISMISSED", "SNOOZED", "RESOLVED", "FALSE_ALARM"]
        : ["PENDING", "REVIEWED", "DISMISSED", "SNOOZED", "FALSE_ALARM"];
    if (!allowedActions.includes(payload.to_status)) {
      throw new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint,
        detail: `Role ${user.role} cannot transition decision to ${payload.to_status}.`,
      });
    }
    if (payload.to_status === "DISMISSED") {
      if (!payload.dismiss_reason) {
        throw new ApiError({ status: 422, code: "VALIDATION_ERROR", endpoint, detail: "dismiss_reason is mandatory." });
      }
      const cd = payload.cooldown_days ?? 14;
      if (!Number.isInteger(cd) || cd < 14 || cd > 30) {
        throw new ApiError({ status: 422, code: "VALIDATION_ERROR", endpoint, detail: "cooldown_days must be between 14 and 30." });
      }
    }
    if (payload.to_status === "SNOOZED") {
      if (!payload.snoozed_until || Date.parse(payload.snoozed_until) <= Date.now()) {
        throw new ApiError({ status: 422, code: "VALIDATION_ERROR", endpoint, detail: "snoozed_until must be in the future." });
      }
    }
    const nowIso = new Date().toISOString();
    const fromStatus = item.status;
    const cooldownDays = payload.to_status === "DISMISSED" ? (payload.cooldown_days ?? 14) : item.cooldown_days;
    const cooldownUntil =
      payload.to_status === "DISMISSED"
        ? new Date(Date.now() + (payload.cooldown_days ?? 14) * 86400000).toISOString()
        : item.cooldown_until;
    const updated: ActionFeedItemDTO & { tenantId: string } = {
      ...item,
      status: payload.to_status,
      dismiss_reason: payload.to_status === "DISMISSED" ? (payload.dismiss_reason ?? null) : item.dismiss_reason,
      dismiss_note: payload.note ?? item.dismiss_note,
      cooldown_days: cooldownDays ?? null,
      cooldown_until: cooldownUntil ?? null,
      snoozed_until: payload.to_status === "SNOOZED" ? (payload.snoozed_until ?? null) : null,
      allowed_actions: allowedActions,
      updated_at: nowIso,
      last_acted_at: nowIso,
    };
    this.mockDecisionItems.set(key, updated);
    const audit: DecisionAuditEventDTO = {
      id: `aud-${Date.now()}`,
      decision_item_id: decisionId,
      action: `TRANSITION_${payload.to_status}`,
      from_status: fromStatus,
      to_status: payload.to_status,
      dismiss_reason: payload.to_status === "DISMISSED" ? (payload.dismiss_reason ?? null) : null,
      note: payload.note ?? null,
      cooldown_days: payload.to_status === "DISMISSED" ? (payload.cooldown_days ?? 14) : null,
      cooldown_until: payload.to_status === "DISMISSED" ? (cooldownUntil ?? null) : null,
      created_at: nowIso,
    };
    const trail = this.mockDecisionAudit.get(decisionId) ?? [];
    trail.unshift(audit);
    this.mockDecisionAudit.set(decisionId, trail);
    const { tenantId: _t, ...itemDto } = updated;
    return clone_value({ item: itemDto, audit_event: audit });
  }

  /* M3 Margin-Safe Promotions & Frozen Baseline in-memory mock store (isolated demo mode only) */
  private mockFrozenBaselines = new Map<string, FrozenBaselineSnapshotDTO & { tenantId: string }>();

  async preview_promo_guardrail(
    payload: PromoGuardrailPreviewRequest,
  ): Promise<PromoGuardrailPreviewResponse> {
    const endpoint = "/api/v1/promotions/guardrail-preview";
    const user = this.require_restaurant_user(endpoint);
    if (user.role === "CASHIER" || !user.tenant_id) {
      throw new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint,
        detail: "Promotions intelligence is restricted to RESTAURANT_ADMIN and BRANCH_SUPERVISOR.",
      });
    }
    const nowIso = new Date().toISOString();
    const isScheduled = Boolean(
      payload.starts_at && Date.parse(payload.starts_at) > Date.now() + 5 * 60_000,
    );
    const ints = this.dataset.integrations
      .filter((e) => e.tenantId === user.tenant_id && payload.integration_ids.includes(e.integration.integration_id))
      .map((e) => e.integration);
    const items = (this.dataset.pricing ?? [])
      .filter((r) => r.tenantId === user.tenant_id && payload.item_ids.includes(r.item.id))
      .map((r) => r.item);
    if (ints.length === 0 || items.length === 0) {
      throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint, detail: "Items or integrations not found." });
    }

    const caps = ints.map((integ) => {
      const isPartnerA = integ.source_code === "mock_partner_a";
      const isPartnerB = integ.source_code === "mock_partner_b";
      const mode = isPartnerA ? "NATIVE_PROMO_API" : isPartnerB ? "PRICE_OVERRIDE_FALLBACK" : "UNSUPPORTED";
      const sched = isPartnerA;
      const supported = mode !== "UNSUPPORTED" && (!isScheduled || sched);
      return {
        integration_id: integ.integration_id,
        source_code: integ.source_code,
        source_name: integ.source_name,
        promotions_mode: mode,
        supports_scheduled_promos: sched,
        capability_supported: supported,
        reason_ar: supported
          ? `الشريك ${integ.source_name} يدعم التمرير عبر ${mode}. لا يُعلن SYNCED قبل ACK فعلي.`
          : `الشريك ${integ.source_name} يعمل بوضع ${mode} ولا يدعم العروض المجدولة مسبقًا.`,
      };
    });

    const discVal = BigInt(Math.round(Number(payload.discount_value) * 1000));
    const lines: PromoGuardrailLineDTO[] = [];
    let safeCnt = 0;
    let blockedCnt = 0;
    let reviewCnt = 0;

    for (const item of items) {
      const ie = this.mockItemEconomics.get(`${user.tenant_id}:${item.id}`);
      const cm = item.category_id ? this.mockCategoryMargins.get(`${user.tenant_id}:${item.category_id}`) : undefined;
      for (const integ of ints) {
        const cap = caps.find((c) => c.integration_id === integ.integration_id)!;
        const pp = item.partner_prices.find((p) => p.integration_id === integ.integration_id);
        const priceMicro = this.toMicro(pp?.override_price ?? item.base_price);
        const discMicro =
          payload.discount_type === "PERCENTAGE"
            ? (priceMicro * discVal) / 100000n
            : discVal;
        const discPriceMicro = priceMicro > discMicro ? priceMicro - discMicro : 0n;
        const term = this.mockCommissionTerms.find(
          (t) => t.tenantId === user.tenant_id && t.integration_id === integ.integration_id,
        );
        const commBp = term ? this.rateToBp(term.commission_rate) : null;
        let costMicro: bigint | null = null;
        let costSource = "UNAVAILABLE";
        if (ie?.estimated_cost_yer != null) {
          costMicro = this.toMicro(ie.estimated_cost_yer);
          costSource = "ITEM_COST";
        } else if (ie?.margin_override_pct != null) {
          const mBp = this.pctToBp(ie.margin_override_pct);
          costMicro = (priceMicro * (10000n - mBp) + 5000n) / 10000n;
          costSource = "ITEM_MARGIN_OVERRIDE";
        } else if (cm) {
          const mBp = this.pctToBp(cm.default_margin_pct);
          costMicro = (priceMicro * (10000n - mBp) + 5000n) / 10000n;
          costSource = "CATEGORY_DEFAULT_MARGIN";
        }
        const missing: string[] = [];
        if (costMicro === null) missing.push("COST_OR_MARGIN");
        if (commBp === null) missing.push("PARTNER_COMMISSION");
        if (missing.length > 0 || costMicro === null || commBp === null) {
          reviewCnt += 1;
          lines.push({
            menu_item_id: item.id,
            internal_sku: item.internal_sku,
            canonical_name_ar: item.canonical_name_ar,
            integration_id: integ.integration_id,
            source_code: integ.source_code,
            source_name: integ.source_name,
            currency: item.currency,
            effective_price_yer: this.fromMicro(priceMicro),
            discount_amount_yer: this.fromMicro(discMicro),
            discounted_price_yer: this.fromMicro(discPriceMicro),
            estimated_cost_yer: costMicro !== null ? this.fromMicro(costMicro) : null,
            cost_source: costSource,
            commission_rate: term?.commission_rate ?? null,
            commission_source: term ? "COMMISSION_TERMS" : "UNAVAILABLE",
            allocated_commission_yer: null,
            post_discount_contribution_yer: null,
            post_discount_margin_pct: null,
            guardrail_status: "REVIEW_REQUIRED_MISSING_DATA",
            capability_supported: cap.capability_supported,
            missing_inputs: missing,
            reason_ar: `يتطلب مراجعة لعدم اكتمال مدخلات الهامش (${missing.join("، ")}) — لا يُفترض أن الخصم آمن تلقائيًا.`,
          });
        } else {
          const commMicro = (priceMicro * commBp + 5000n) / 10000n;
          const contribMicro = discPriceMicro - commMicro - costMicro;
          const status = contribMicro <= 0n ? "BLOCKED_NEGATIVE_MARGIN" : "MARGIN_SAFE";
          if (status === "BLOCKED_NEGATIVE_MARGIN") blockedCnt += 1;
          else safeCnt += 1;
          const pctBp = discPriceMicro > 0n ? (contribMicro * 10000n) / discPriceMicro : null;
          lines.push({
            menu_item_id: item.id,
            internal_sku: item.internal_sku,
            canonical_name_ar: item.canonical_name_ar,
            integration_id: integ.integration_id,
            source_code: integ.source_code,
            source_name: integ.source_name,
            currency: item.currency,
            effective_price_yer: this.fromMicro(priceMicro),
            discount_amount_yer: this.fromMicro(discMicro),
            discounted_price_yer: this.fromMicro(discPriceMicro),
            estimated_cost_yer: this.fromMicro(costMicro),
            cost_source: costSource,
            commission_rate: term!.commission_rate,
            commission_source: "COMMISSION_TERMS",
            allocated_commission_yer: this.fromMicro(commMicro),
            post_discount_contribution_yer: this.fromMicro(contribMicro),
            post_discount_margin_pct: pctBp !== null ? this.formatBpAsPct(pctBp) : null,
            guardrail_status: status,
            capability_supported: cap.capability_supported,
            missing_inputs: [],
            reason_ar:
              status === "BLOCKED_NEGATIVE_MARGIN"
                ? "محجوب: المساهمة التقديرية بعد الخصم سالبة أو صفرية وفق الافتراض التحفظي."
                : "آمن وفق الافتراض التحفظي لتحمّل الخصم.",
          });
        }
      }
    }

    const overall =
      blockedCnt > 0
        ? "BLOCKED_NEGATIVE_MARGIN"
        : reviewCnt > 0
          ? "REVIEW_REQUIRED_MISSING_DATA"
          : lines.length > 0
            ? "MARGIN_SAFE"
            : "REVIEW_REQUIRED_MISSING_DATA";

    return clone_value({
      guardrail_status: overall,
      has_unsupported_partner: caps.some((c) => !c.capability_supported),
      safe_count: safeCnt,
      blocked_count: blockedCnt,
      review_required_count: reviewCnt,
      requires_human_approval: true,
      conservative_assumption_ar:
        "يُعامل الخصم تحفظيًا كأنه على حساب المطعم لغرض حاجز أمان الهامش فقط، دون تعديل عقد التسوية أو حسم الجهة المتحملة للخصم تجاريًا.",
      partner_capabilities: caps,
      items: lines,
      evaluated_at: nowIso,
    });
  }

  async freeze_promo_baseline(
    promotionId: string,
    payload: FreezeBaselineRequest,
  ): Promise<FrozenBaselineSnapshotDTO> {
    const endpoint = `/api/v1/promotions/${promotionId}/freeze-baseline`;
    const user = this.require_restaurant_user(endpoint);
    if (user.role !== "RESTAURANT_ADMIN" || !user.tenant_id) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint, detail: "RESTAURANT_ADMIN required." });
    }
    const existing = this.mockFrozenBaselines.get(`${user.tenant_id}:${promotionId}`);
    if (existing) {
      const { tenantId: _t, ...dto } = existing;
      return clone_value({ ...dto, already_frozen: true });
    }
    const promo = this.mockPromotions.find(
      (p) => p.tenantId === user.tenant_id && p.id === promotionId,
    );
    if (!promo) {
      throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint, detail: "Promotion not found." });
    }
    const nowIso = new Date().toISOString();
    const rec: FrozenBaselineSnapshotDTO & { tenantId: string } = {
      tenantId: user.tenant_id,
      id: `pbs-${promotionId.slice(-8)}`,
      branch_id: payload.branch_id,
      promotion_id: promotionId,
      integration_id: payload.integration_id ?? null,
      menu_item_id: payload.menu_item_id ?? null,
      baseline_model: "SeasonalNaive(7)",
      campaign_starts_at: promo.starts_at,
      campaign_ends_at: promo.ends_at,
      frozen_at: nowIso,
      baseline_orders_expected: "40.000",
      baseline_revenue_yer_expected: "180000.000",
      baseline_units_expected: "65.000",
      prior_weeks_reference: {
        lookback_days: 56,
        observed_prior_days: 56,
        prior_daily_avg_orders: "5.714",
        prior_daily_avg_revenue_yer: "25714.286",
        prior_daily_avg_units: "9.286",
      },
      daily_baseline: [],
      data_freshness_at: nowIso,
      confidence_status: "OK",
      notes: payload.notes ?? null,
      already_frozen: false,
    };
    this.mockFrozenBaselines.set(`${user.tenant_id}:${promotionId}`, rec);
    const { tenantId: _t, ...dto } = rec;
    return clone_value(dto);
  }

  async get_promo_impact(
    promotionId: string,
    branchId?: string,
    options?: RequestControlOptions,
  ): Promise<PromotionImpactResponse> {
    assert_not_aborted(options?.signal);
    const endpoint = `/api/v1/promotions/${promotionId}/impact`;
    const user = this.require_restaurant_user(endpoint);
    if (user.role === "CASHIER" || !user.tenant_id) {
      throw new ApiError({ status: 403, code: "FORBIDDEN", endpoint, detail: "Forbidden." });
    }
    const promo = this.mockPromotions.find(
      (p) => p.tenantId === user.tenant_id && p.id === promotionId,
    );
    if (!promo) {
      throw new ApiError({ status: 404, code: "NOT_FOUND", endpoint, detail: "Promotion not found." });
    }
    const snap = this.mockFrozenBaselines.get(`${user.tenant_id}:${promotionId}`);
    const nowIso = new Date().toISOString();
    const ongoing = Date.now() < Date.parse(promo.ends_at);
    const baseDisclaimer =
      "تقدير مقارن مع متوسط الأسابيع السابقة قبل العرض؛ ولا يُعدّ أثرًا سببيًا مؤكدًا.";
    if (!snap) {
      return clone_value({
        promotion_id: promotionId,
        promotion_title_ar: promo.title_ar,
        branch_id: branchId ?? null,
        baseline_status: "BASELINE_NOT_FROZEN",
        causal_disclaimer_ar: baseDisclaimer,
        limitations_ar: [
          baseDisclaimer,
          "لم تُجمّد لقطة التوقع الأساسي قبل هذا العرض بعد؛ لا يمكن قياس الأثر دون خط أساس مجمّد.",
        ],
        campaign_starts_at: promo.starts_at,
        campaign_ends_at: promo.ends_at,
        comparison_through_utc: nowIso,
        is_campaign_ongoing: ongoing,
        baseline_snapshot: null,
        actual_orders_handed_over: null,
        actual_revenue_yer: null,
        actual_units_sold: null,
        estimated_orders_uplift: null,
        estimated_orders_uplift_pct: null,
        estimated_revenue_uplift_yer: null,
        estimated_revenue_uplift_pct: null,
        estimated_units_uplift: null,
        estimated_units_uplift_pct: null,
        prior_weeks_comparison: null,
        evaluated_at: nowIso,
      });
    }
    const { tenantId: _t, ...snapDto } = snap;
    return clone_value({
      promotion_id: promotionId,
      promotion_title_ar: promo.title_ar,
      branch_id: snap.branch_id,
      baseline_status: "OK",
      causal_disclaimer_ar: baseDisclaimer,
      limitations_ar: [
        baseDisclaimer,
        "قد تتأثر المقارنة بعوامل موسمية أو خارجية غير ممثّلة في التوقع الأساسي.",
      ],
      campaign_starts_at: promo.starts_at,
      campaign_ends_at: promo.ends_at,
      comparison_through_utc: nowIso,
      is_campaign_ongoing: ongoing,
      baseline_snapshot: { ...snapDto, already_frozen: true },
      actual_orders_handed_over: 48,
      actual_revenue_yer: "212000.000",
      actual_units_sold: 77,
      estimated_orders_uplift: "8.000",
      estimated_orders_uplift_pct: "20.00",
      estimated_revenue_uplift_yer: "32000.000",
      estimated_revenue_uplift_pct: "17.78",
      estimated_units_uplift: "12.000",
      estimated_units_uplift_pct: "18.46",
      prior_weeks_comparison: snap.prior_weeks_reference,
      evaluated_at: nowIso,
    });
  }
}
