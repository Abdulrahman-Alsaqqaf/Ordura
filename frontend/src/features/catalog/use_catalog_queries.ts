import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, is_api_error } from "@/api/api_error";
import type {
  CatalogItemsListQuery,
  CatalogMappingsListQuery,
  CatalogStoresListQuery,
  MenuItemCreateRequest,
  MenuItemUpdateRequest,
  PartnerMappingCreateRequest,
  PartnerMappingUpdateRequest,
} from "@/api/api_types";
import { use_api_client } from "@/app/api_client_context";
import {
  is_valid_catalog_uuid,
  normalize_catalog_uuid,
} from "@/features/catalog/catalog_filters";
import { catalog_query_keys } from "@/features/catalog/catalog_query_keys";

/**
 * Paginated tenant-wide canonical catalog items query (`GET /api/v1/catalog/items`).
 * Preserves authoritative Backend ordering without client-side sorting.
 */
export function use_catalog_items_list_query(
  query: CatalogItemsListQuery,
  enabled = true,
) {
  const apiClient = use_api_client();
  return useQuery({
    queryKey: catalog_query_keys.items(query as Record<string, unknown>),
    queryFn: ({ signal }) => apiClient.list_catalog_items(query, { signal }),
    placeholderData: keepPreviousData,
    enabled,
  });
}

/**
 * Single tenant canonical menu item detail query (`GET /api/v1/catalog/items/{menu_item_id}`).
 * Enforces pre-flight UUID validation so invalid IDs NEVER trigger an API call.
 */
export function use_catalog_item_detail_query(menuItemId: string, enabled = true) {
  const apiClient = use_api_client();
  const hasValidUuid = is_valid_catalog_uuid(menuItemId);
  const normalizedId = normalize_catalog_uuid(menuItemId);

  return useQuery({
    queryKey: catalog_query_keys.item_detail(normalizedId),
    queryFn: ({ signal }) => apiClient.get_catalog_item(normalizedId, { signal }),
    enabled: enabled && hasValidUuid,
  });
}

/**
 * Creates a tenant canonical menu item (`POST /api/v1/catalog/items` — `RESTAURANT_ADMIN` only).
 * Seeds the new item's detail cache and invalidates catalog list queries so Backend ordering
 * and pagination totals stay authoritative.
 */
export function use_create_catalog_item_mutation() {
  const apiClient = use_api_client();
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: MenuItemCreateRequest) => apiClient.create_catalog_item(payload),
    onSuccess: async (created) => {
      queryClient.setQueryData(
        catalog_query_keys.item_detail(normalize_catalog_uuid(created.id)),
        created,
      );
      await queryClient.invalidateQueries({
        queryKey: catalog_query_keys.items_root(),
        predicate: (query) => query.queryKey[2] !== "detail",
      });
    },
  });
}

export interface UpdateCatalogItemVariables {
  readonly menuItemId: string;
  readonly payload: MenuItemUpdateRequest;
}

/**
 * Partially updates or activates/deactivates a tenant canonical menu item
 * (`PATCH /api/v1/catalog/items/{menu_item_id}` — `RESTAURANT_ADMIN` only).
 * Updates the item detail cache immediately, invalidates catalog item list queries,
 * and invalidates `mappings_root()` (F4) so projected `menu_item_sku`, `menu_item_name_ar`,
 * and `menu_item_is_active` fields stay synchronized across Partner Mappings views.
 */
export function use_update_catalog_item_mutation() {
  const apiClient = use_api_client();
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: async ({ menuItemId, payload }: UpdateCatalogItemVariables) => {
      if (!is_valid_catalog_uuid(menuItemId)) {
        throw new ApiError({
          status: 422,
          code: "VALIDATION_ERROR",
          endpoint: `/api/v1/catalog/items/${menuItemId}`,
          detail: "'menu_item_id' must be a valid UUID.",
        });
      }
      const normalizedId = normalize_catalog_uuid(menuItemId);
      return apiClient.update_catalog_item(normalizedId, payload);
    },
    onSuccess: async (updated) => {
      queryClient.setQueryData(
        catalog_query_keys.item_detail(normalize_catalog_uuid(updated.id)),
        updated,
      );
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: catalog_query_keys.items_root(),
          predicate: (query) => query.queryKey[2] !== "detail",
        }),
        queryClient.invalidateQueries({
          queryKey: catalog_query_keys.mappings_root(),
        }),
      ]);
    },
    onError: (error, variables) => {
      if (is_api_error(error) && error.status === 404) {
        if (is_valid_catalog_uuid(variables.menuItemId)) {
          void queryClient.invalidateQueries({
            queryKey: catalog_query_keys.item_detail(
              normalize_catalog_uuid(variables.menuItemId),
            ),
          });
        }
        void queryClient.invalidateQueries({
          queryKey: catalog_query_keys.items_root(),
          predicate: (query) => query.queryKey[2] !== "detail",
        });
      }
    },
  });
}

/**
 * Trusted delivery partner stores query (`GET /api/v1/catalog/stores` — Read-Only).
 * Preserves authoritative Backend ordering and forwards `AbortSignal` for query cancellation.
 */
export function use_catalog_stores_query(
  query: CatalogStoresListQuery = {},
  enabled = true,
) {
  const apiClient = use_api_client();
  return useQuery({
    queryKey: catalog_query_keys.stores(query as Record<string, unknown>),
    queryFn: ({ signal }) => apiClient.list_catalog_stores(query, { signal }),
    enabled,
  });
}

/**
 * Paginated store-scoped partner menu item mappings query (`GET /api/v1/catalog/mappings`).
 * Preserves authoritative Backend ordering and forwards `AbortSignal` for query cancellation.
 */
export function use_partner_mappings_list_query(
  query: CatalogMappingsListQuery,
  enabled = true,
) {
  const apiClient = use_api_client();
  return useQuery({
    queryKey: catalog_query_keys.mappings(query as Record<string, unknown>),
    queryFn: ({ signal }) => apiClient.list_partner_mappings(query, { signal }),
    placeholderData: keepPreviousData,
    enabled,
  });
}

/**
 * Creates a store-scoped partner menu item mapping (`POST /api/v1/catalog/mappings` — Option A,
 * `RESTAURANT_ADMIN` only).
 * - On success: invalidates `mappings_root()` ONLY (never invalidates `items` or `stores` needlessly).
 * - On `409 Conflict`: refreshes `stores_root()` and `mappings_root()` so store/branch eligibility
 *   or an existing Option A scope row becomes visible to the operator.
 */
export function use_create_partner_mapping_mutation() {
  const apiClient = use_api_client();
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: PartnerMappingCreateRequest) =>
      apiClient.create_partner_mapping(payload),
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: catalog_query_keys.mappings_root(),
      });
    },
    onError: (error) => {
      if (is_api_error(error) && error.status === 409) {
        void queryClient.invalidateQueries({
          queryKey: catalog_query_keys.stores_root(),
        });
        void queryClient.invalidateQueries({
          queryKey: catalog_query_keys.mappings_root(),
        });
      }
    },
  });
}

export interface UpdatePartnerMappingVariables {
  readonly mappingId: string;
  readonly payload: PartnerMappingUpdateRequest;
}

/**
 * Updates `menu_item_id` and/or `is_active` in place on an existing partner mapping
 * (`PATCH /api/v1/catalog/mappings/{mapping_id}` — Option A, `RESTAURANT_ADMIN` only).
 * - Enforces pre-flight UUID validation on `mappingId`.
 * - On success: invalidates `mappings_root()` ONLY (never invalidates `items` or `stores` needlessly).
 * - On `404 Not Found`: invalidates `mappings_root()`.
 * - On `409 Conflict`: refreshes `stores_root()` so updated store/branch activity status is shown.
 */
export function use_update_partner_mapping_mutation() {
  const apiClient = use_api_client();
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: async ({ mappingId, payload }: UpdatePartnerMappingVariables) => {
      if (!is_valid_catalog_uuid(mappingId)) {
        throw new ApiError({
          status: 422,
          code: "VALIDATION_ERROR",
          endpoint: `/api/v1/catalog/mappings/${mappingId}`,
          detail: "'mapping_id' must be a valid UUID.",
        });
      }
      const normalizedId = normalize_catalog_uuid(mappingId);
      return apiClient.update_partner_mapping(normalizedId, payload);
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: catalog_query_keys.mappings_root(),
      });
    },
    onError: (error) => {
      if (is_api_error(error) && error.status === 404) {
        void queryClient.invalidateQueries({
          queryKey: catalog_query_keys.mappings_root(),
        });
      } else if (is_api_error(error) && error.status === 409) {
        void queryClient.invalidateQueries({
          queryKey: catalog_query_keys.stores_root(),
        });
      }
    },
  });
}
