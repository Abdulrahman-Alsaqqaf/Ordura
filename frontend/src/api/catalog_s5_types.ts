/** TypeScript contracts for ORDURA S5 (Categories, Base Price, Partner Overrides,
 * Apply to All + Force Override, Availability, Targeted Promotions, Audit) and
 * Parallel Users / Toggle Permissions Track (`v1.1 §5.3`). */

import type { PermissionKey } from "@/api/order_ops_types";

export type PartnerPriceSyncStatus =
  | "LOCAL_SAVED"
  | "PENDING"
  | "PROCESSING"
  | "SYNCED"
  | "RETRYING"
  | "FAILED"
  | "UNMAPPED"
  | "SUPERSEDED";
export type PromotionDiscountType = "PERCENTAGE" | "FIXED_AMOUNT";
export type BulkPriceDecision =
  | "APPLY_UPDATE"
  | "APPLY_CREATE"
  | "SKIP_LOCKED_OVERRIDE"
  | "SKIP_UNMAPPED";
export type CatalogAuditEntityType =
  | "CATEGORY"
  | "MENU_ITEM"
  | "PARTNER_PRICE"
  | "BULK_PRICE_APPLY"
  | "AVAILABILITY"
  | "PROMOTION";

export interface MenuCategoryDTO {
  readonly id: string;
  readonly name_ar: string;
  readonly name_en: string | null;
  readonly sort_order: number;
  readonly is_active: boolean;
  readonly created_at: string;
  readonly updated_at: string;
}

export interface CreateMenuCategoryRequest {
  readonly name_ar: string;
  readonly name_en?: string | null;
  readonly sort_order?: number;
  readonly is_active?: boolean;
}

export interface UpdateMenuCategoryRequest {
  readonly name_ar?: string;
  readonly name_en?: string | null;
  readonly sort_order?: number;
  readonly is_active?: boolean;
}

export interface MenuItemPartnerPriceDTO {
  readonly id: string | null;
  readonly menu_item_id: string;
  readonly integration_id: string;
  readonly source_code: string;
  readonly source_name: string;
  readonly is_mapped: boolean;
  readonly override_price: string | null;
  readonly effective_price: string;
  readonly currency: string;
  readonly is_override_locked: boolean;
  readonly is_available: boolean;
  readonly sync_status: PartnerPriceSyncStatus;
  readonly last_applied_base_version: number | null;
  readonly partner_confirmed_version?: number | null;
  readonly last_synced_at?: string | null;
  readonly last_error_code?: string | null;
  readonly last_error_message?: string | null;
  readonly updated_at: string | null;
}

export interface MenuModifierOptionDTO {
  readonly id: string;
  readonly nameAr: string;
  readonly priceDeltaMinor: number;
  readonly group?: "size" | "extra" | null;
}

export interface MenuItemPricingDetailDTO {
  readonly id: string;
  readonly internal_sku: string;
  readonly canonical_name_ar: string;
  readonly canonical_name_en: string | null;
  readonly description_ar: string | null;
  readonly description_en: string | null;
  readonly category: string | null;
  readonly category_id: string | null;
  readonly image_url?: string | null;
  readonly is_popular?: boolean;
  readonly modifiers?: readonly MenuModifierOptionDTO[];
  readonly base_price: string;
  readonly currency: string;
  readonly is_active: boolean;
  readonly is_available: boolean;
  readonly catalog_version: number;
  readonly partner_prices: readonly MenuItemPartnerPriceDTO[];
  readonly updated_at: string;
}

export interface UpdateMenuItemPricingRequest {
  readonly base_price?: string;
  readonly currency?: string;
  readonly description_ar?: string | null;
  readonly description_en?: string | null;
  readonly category_id?: string | null;
  readonly image_url?: string | null;
  readonly is_popular?: boolean;
  readonly modifiers?: readonly MenuModifierOptionDTO[];
  readonly reason?: string | null;
}

export interface UpsertPartnerPriceRequest {
  readonly override_price?: string | null;
  readonly currency?: string;
  readonly is_override_locked: boolean;
  readonly is_available: boolean;
  readonly reason?: string | null;
}

export interface ToggleItemAvailabilityRequest {
  readonly is_available: boolean;
  readonly reason?: string | null;
}

export interface BulkApplyPriceRequest {
  readonly integration_ids: readonly string[];
  readonly force_override: boolean;
  readonly reason?: string | null;
}

export interface BulkApplyPriceTargetPreview {
  readonly integration_id: string;
  readonly source_code: string;
  readonly source_name: string;
  readonly is_mapped: boolean;
  readonly current_price: string | null;
  readonly proposed_price: string | null;
  readonly currency: string;
  readonly is_override_locked: boolean;
  readonly decision: BulkPriceDecision;
  readonly message_ar: string;
}

export interface BulkApplyPriceResponse {
  readonly menu_item_id: string;
  readonly base_price: string;
  readonly currency: string;
  readonly force_override: boolean;
  readonly applied_count: number;
  readonly skipped_locked_count: number;
  readonly skipped_unmapped_count: number;
  readonly dry_run: boolean;
  readonly targets: readonly BulkApplyPriceTargetPreview[];
}

export interface PromotionDTO {
  readonly id: string;
  readonly title_ar: string;
  readonly title_en: string | null;
  readonly description_ar: string | null;
  readonly discount_type: PromotionDiscountType;
  readonly discount_value: string;
  readonly currency: string | null;
  readonly starts_at: string;
  readonly ends_at: string;
  readonly is_active: boolean;
  readonly version: number;
  readonly item_ids: readonly string[];
  readonly integration_ids: readonly string[];
  readonly sync_status: PartnerPriceSyncStatus;
  readonly created_at: string;
  readonly updated_at: string;
}

export interface CreatePromotionRequest {
  readonly title_ar: string;
  readonly title_en?: string | null;
  readonly description_ar?: string | null;
  readonly discount_type: PromotionDiscountType;
  readonly discount_value: string;
  readonly currency?: string | null;
  readonly starts_at: string;
  readonly ends_at: string;
  readonly is_active?: boolean;
  readonly item_ids: readonly string[];
  readonly integration_ids: readonly string[];
}

export interface UpdatePromotionRequest {
  readonly title_ar?: string;
  readonly title_en?: string | null;
  readonly description_ar?: string | null;
  readonly discount_type?: PromotionDiscountType;
  readonly discount_value?: string;
  readonly currency?: string | null;
  readonly starts_at?: string;
  readonly ends_at?: string;
  readonly is_active?: boolean;
  readonly item_ids?: readonly string[];
  readonly integration_ids?: readonly string[];
}

export interface CatalogAuditEventDTO {
  readonly id: string;
  readonly entity_type: CatalogAuditEntityType;
  readonly entity_id: string;
  readonly action: string;
  readonly actor_user_id: string;
  readonly force_override: boolean;
  readonly reason: string | null;
  readonly before_snapshot: Record<string, unknown>;
  readonly after_snapshot: Record<string, unknown>;
  readonly occurred_at: string;
}

/* Parallel Users & Dynamic Toggle Permissions */
export type TenantManageableRole = "RESTAURANT_ADMIN" | "BRANCH_SUPERVISOR" | "CASHIER";

export interface UserSummaryDTO {
  readonly id: string;
  readonly email: string;
  readonly full_name: string;
  readonly phone: string | null;
  readonly role: TenantManageableRole;
  readonly is_active: boolean;
  readonly assigned_branch_ids: readonly string[];
  readonly created_at: string;
  readonly updated_at: string;
}

export interface CreateUserRequest {
  readonly email: string;
  readonly full_name: string;
  readonly phone?: string | null;
  readonly password: string;
  readonly role: TenantManageableRole;
  readonly branch_ids: readonly string[];
  readonly is_active?: boolean;
}

export interface UpdateUserRequest {
  readonly full_name?: string;
  readonly phone?: string | null;
  readonly role?: TenantManageableRole;
  readonly is_active?: boolean;
  readonly password?: string;
}

export interface PermissionDefinitionDTO {
  readonly key: PermissionKey;
  readonly category: string;
  readonly description_ar: string;
}

export interface UpsertUserPermissionRequest {
  readonly permission_key: PermissionKey;
  readonly branch_id?: string | null;
  readonly is_granted: boolean;
}
