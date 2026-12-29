/** TanStack Query hooks for Slice S5 (Categories, Pricing, Overrides, Apply-to-All,
 * Availability, Targeted Promotions, Audit Events) and Parallel Users/Toggle Permissions Track. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { use_api_client } from "@/app/api_client_context";
import type {
  BulkApplyPriceRequest,
  CreateMenuCategoryRequest,
  CreatePromotionRequest,
  CreateUserRequest,
  UpdateMenuCategoryRequest,
  UpdateMenuItemPricingRequest,
  UpdatePromotionRequest,
  UpdateUserRequest,
  UpsertPartnerPriceRequest,
  UpsertUserPermissionRequest,
} from "@/api/catalog_s5_types";

export const s5_query_keys = {
  all: ["s5"] as const,
  categories: () => [...s5_query_keys.all, "categories"] as const,
  pricingList: () => [...s5_query_keys.all, "pricing"] as const,
  pricingDetail: (id: string) => [...s5_query_keys.all, "pricing", id] as const,
  auditEvents: (entityId?: string) => [...s5_query_keys.all, "audit", entityId ?? "all"] as const,
  promotions: () => [...s5_query_keys.all, "promotions"] as const,
  users: () => ["users", "list"] as const,
  permDefs: () => ["permissions", "definitions"] as const,
  userPerms: (userId: string, branchId?: string) =>
    ["permissions", "user", userId, branchId ?? "tenant"] as const,
};

export function use_categories_query() {
  const api = use_api_client();
  return useQuery({
    queryKey: s5_query_keys.categories(),
    queryFn: ({ signal }) => api.list_categories({ signal }),
  });
}

export function use_items_pricing_query(enabled = true) {
  const api = use_api_client();
  return useQuery({
    queryKey: s5_query_keys.pricingList(),
    queryFn: ({ signal }) => api.list_items_pricing({ signal }),
    enabled,
  });
}

export function use_catalog_audit_query(entityId?: string, enabled = true) {
  const api = use_api_client();
  return useQuery({
    queryKey: s5_query_keys.auditEvents(entityId),
    queryFn: ({ signal }) => api.list_catalog_audit_events(entityId, { signal }),
    enabled,
  });
}

export function use_catalog_s5_mutations() {
  const api = use_api_client();
  const qc = useQueryClient();
  const invalidateAll = () => {
    void qc.invalidateQueries({ queryKey: s5_query_keys.all });
  };
  return {
    createCategory: useMutation({
      mutationFn: (payload: CreateMenuCategoryRequest) => api.create_category(payload),
      onSuccess: invalidateAll,
    }),
    updateCategory: useMutation({
      mutationFn: ({ id, payload }: { id: string; payload: UpdateMenuCategoryRequest }) =>
        api.update_category(id, payload),
      onSuccess: invalidateAll,
    }),
    updatePricing: useMutation({
      mutationFn: ({ id, payload }: { id: string; payload: UpdateMenuItemPricingRequest }) =>
        api.update_item_pricing(id, payload),
      onSuccess: invalidateAll,
    }),
    upsertPartnerPrice: useMutation({
      mutationFn: ({
        itemId,
        integrationId,
        payload,
      }: {
        itemId: string;
        integrationId: string;
        payload: UpsertPartnerPriceRequest;
      }) => api.upsert_partner_price(itemId, integrationId, payload),
      onSuccess: invalidateAll,
    }),
    toggleAvailability: useMutation({
      mutationFn: ({ id, isAvailable, reason }: { id: string; isAvailable: boolean; reason?: string }) =>
        api.toggle_item_availability(id, { is_available: isAvailable, ...(reason ? { reason } : {}) }),
      onSuccess: invalidateAll,
    }),
    previewBulkApply: useMutation({
      mutationFn: ({ id, payload }: { id: string; payload: BulkApplyPriceRequest }) =>
        api.preview_apply_price_to_all(id, payload),
    }),
    executeBulkApply: useMutation({
      mutationFn: ({ id, payload }: { id: string; payload: BulkApplyPriceRequest }) =>
        api.apply_price_to_all(id, payload),
      onSuccess: invalidateAll,
    }),
  };
}

export function use_promotions_query() {
  const api = use_api_client();
  return useQuery({
    queryKey: s5_query_keys.promotions(),
    queryFn: ({ signal }) => api.list_promotions({ signal }),
  });
}

export function use_promotion_mutations() {
  const api = use_api_client();
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: s5_query_keys.promotions() });
    void qc.invalidateQueries({ queryKey: s5_query_keys.auditEvents() });
  };
  return {
    createPromotion: useMutation({
      mutationFn: (payload: CreatePromotionRequest) => api.create_promotion(payload),
      onSuccess: invalidate,
    }),
    updatePromotion: useMutation({
      mutationFn: ({ id, payload }: { id: string; payload: UpdatePromotionRequest }) =>
        api.update_promotion(id, payload),
      onSuccess: invalidate,
    }),
  };
}

export function use_users_query() {
  const api = use_api_client();
  return useQuery({
    queryKey: s5_query_keys.users(),
    queryFn: ({ signal }) => api.list_users({ signal }),
  });
}

export function use_permission_defs_query() {
  const api = use_api_client();
  return useQuery({
    queryKey: s5_query_keys.permDefs(),
    queryFn: ({ signal }) => api.list_permission_definitions({ signal }),
  });
}

export function use_user_perms_query(userId: string | null, branchId?: string) {
  const api = use_api_client();
  return useQuery({
    queryKey: s5_query_keys.userPerms(userId ?? "", branchId),
    queryFn: ({ signal }) => api.get_user_permissions(userId!, branchId, { signal }),
    enabled: Boolean(userId),
  });
}

export function use_user_admin_mutations() {
  const api = use_api_client();
  const qc = useQueryClient();
  return {
    createUser: useMutation({
      mutationFn: (payload: CreateUserRequest) => api.create_user(payload),
      onSuccess: () => void qc.invalidateQueries({ queryKey: s5_query_keys.users() }),
    }),
    updateUser: useMutation({
      mutationFn: ({ id, payload }: { id: string; payload: UpdateUserRequest }) =>
        api.update_user(id, payload),
      onSuccess: () => void qc.invalidateQueries({ queryKey: s5_query_keys.users() }),
    }),
    assignBranches: useMutation({
      mutationFn: ({ id, branchIds }: { id: string; branchIds: readonly string[] }) =>
        api.assign_user_branches(id, branchIds),
      onSuccess: () => {
        void qc.invalidateQueries({ queryKey: s5_query_keys.users() });
        void qc.invalidateQueries({ queryKey: ["permissions"] });
      },
    }),
    upsertPermission: useMutation({
      mutationFn: ({ userId, payload }: { userId: string; payload: UpsertUserPermissionRequest }) =>
        api.upsert_user_permission(userId, payload),
      onSuccess: () => void qc.invalidateQueries({ queryKey: ["permissions"] }),
    }),
    deletePermission: useMutation({
      mutationFn: ({ userId, permissionId }: { userId: string; permissionId: string }) =>
        api.delete_user_permission(userId, permissionId),
      onSuccess: () => void qc.invalidateQueries({ queryKey: ["permissions"] }),
    }),
  };
}
