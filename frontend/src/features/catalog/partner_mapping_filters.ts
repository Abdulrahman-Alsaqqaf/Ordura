import type { CatalogMappingsListQuery, PartnerMatchMethod } from "@/api/api_types";
import { parse_optional_boolean, parse_positive_int } from "@/lib/filter_utils";
import {
  is_valid_uuid,
  normalize_uuid,
  slice_unicode_code_points,
  trim_python_whitespace,
} from "@/lib/text_validation";

export { trim_python_whitespace };

export const DEFAULT_PARTNER_MAPPING_PAGE = 1;
export const DEFAULT_PARTNER_MAPPING_PAGE_SIZE = 20;
export const MAX_PARTNER_MAPPING_PAGE_SIZE = 100;
export const PARTNER_MAPPING_PAGE_SIZE_OPTIONS = [10, 20, 50, 100] as const;
export const MAX_EXTERNAL_STORE_ID_LENGTH = 150;

const VALID_MATCH_METHOD_SET = new Set<string>(["EXTERNAL_ID", "NORMALIZED_NAME"]);

export interface PartnerMappingFilterState {
  readonly page: number;
  readonly page_size: number;
  readonly integration_id: string | null;
  readonly branch_id: string | null;
  readonly external_store_id: string | null;
  readonly menu_item_id: string | null;
  readonly match_method: PartnerMatchMethod | null;
  readonly is_active: boolean | null;
}

export const DEFAULT_PARTNER_MAPPING_FILTER_STATE: PartnerMappingFilterState = {
  page: DEFAULT_PARTNER_MAPPING_PAGE,
  page_size: DEFAULT_PARTNER_MAPPING_PAGE_SIZE,
  integration_id: null,
  branch_id: null,
  external_store_id: null,
  menu_item_id: null,
  match_method: null,
  is_active: null,
};

/**
 * Sanitizes an `external_store_id` filter value for URL & query transmission:
 * strips NUL bytes, trims Python-compatible boundary whitespace BEFORE length capping
 * so valid 150-code-point IDs wrapped in whitespace are preserved in full (F4.2-OBS-1),
 * applies NFC, preserves leading zeros & case verbatim, and caps to 150 Unicode code points
 * on both raw and NFC-normalized forms.
 */
export function sanitize_external_store_id_filter(raw: string): string {
  const withoutNul = raw.replace(/\0/g, "");
  const trimmedRaw = trim_python_whitespace(withoutNul);
  const cappedRaw = slice_unicode_code_points(trimmedRaw, MAX_EXTERNAL_STORE_ID_LENGTH);
  const normalized = cappedRaw.normalize("NFC");
  const cappedNormalized = slice_unicode_code_points(normalized, MAX_EXTERNAL_STORE_ID_LENGTH);
  return trim_python_whitespace(cappedNormalized);
}

function parse_optional_uuid(raw: string | null): string | null {
  if (raw === null) {
    return null;
  }
  const trimmed = trim_python_whitespace(raw);
  if (!trimmed || !is_valid_uuid(trimmed)) {
    return null;
  }
  return normalize_uuid(trimmed);
}

function parse_optional_match_method(raw: string | null): PartnerMatchMethod | null {
  if (raw === null) {
    return null;
  }
  const trimmed = raw.trim();
  return VALID_MATCH_METHOD_SET.has(trimmed) ? (trimmed as PartnerMatchMethod) : null;
}

/**
 * Parses URLSearchParams into a contract-aligned `PartnerMappingFilterState`.
 * - Preserves EVERY valid integer `page_size` in `1..100` (including non-standard values like 15).
 * - Preserves leading zeros and exact case on `external_store_id`.
 * - Rejects malformed UUIDs, unknown `match_method` values, and non-boolean `is_active` values cleanly.
 */
export function parse_partner_mapping_search_params(
  searchParams: URLSearchParams,
): PartnerMappingFilterState {
  const page = parse_positive_int(searchParams.get("page"), DEFAULT_PARTNER_MAPPING_PAGE);
  const page_size = parse_positive_int(
    searchParams.get("page_size"),
    DEFAULT_PARTNER_MAPPING_PAGE_SIZE,
    MAX_PARTNER_MAPPING_PAGE_SIZE,
  );
  const integration_id = parse_optional_uuid(searchParams.get("integration_id"));
  const branch_id = parse_optional_uuid(searchParams.get("branch_id"));
  const menu_item_id = parse_optional_uuid(searchParams.get("menu_item_id"));
  const match_method = parse_optional_match_method(searchParams.get("match_method"));
  const is_active = parse_optional_boolean(searchParams.get("is_active"));

  const rawStoreId = searchParams.get("external_store_id");
  const cleanedStoreId =
    rawStoreId !== null ? sanitize_external_store_id_filter(rawStoreId) : "";
  const external_store_id = cleanedStoreId === "" ? null : cleanedStoreId;

  return {
    page,
    page_size,
    integration_id,
    branch_id,
    external_store_id,
    menu_item_id,
    match_method,
    is_active,
  };
}

/**
 * Serializes `PartnerMappingFilterState` back to `URLSearchParams`, omitting default values
 * (`page=1`, `page_size=20`) and empty/null filters while preserving every valid non-default
 * `page_size` in `1..100` for clean URL sharing and Back/Forward history navigation.
 */
export function serialize_partner_mapping_filter_state(
  state: PartnerMappingFilterState,
): URLSearchParams {
  const params = new URLSearchParams();

  if (Number.isSafeInteger(state.page) && state.page > DEFAULT_PARTNER_MAPPING_PAGE) {
    params.set("page", String(state.page));
  }
  if (state.page_size !== DEFAULT_PARTNER_MAPPING_PAGE_SIZE) {
    const safePageSize = Number.isSafeInteger(state.page_size)
      ? Math.min(MAX_PARTNER_MAPPING_PAGE_SIZE, Math.max(1, state.page_size))
      : DEFAULT_PARTNER_MAPPING_PAGE_SIZE;
    if (safePageSize !== DEFAULT_PARTNER_MAPPING_PAGE_SIZE) {
      params.set("page_size", String(safePageSize));
    }
  }
  if (state.integration_id !== null && is_valid_uuid(state.integration_id)) {
    params.set("integration_id", normalize_uuid(state.integration_id));
  }
  if (state.branch_id !== null && is_valid_uuid(state.branch_id)) {
    params.set("branch_id", normalize_uuid(state.branch_id));
  }
  if (state.external_store_id !== null) {
    const cleanedStore = sanitize_external_store_id_filter(state.external_store_id);
    if (cleanedStore !== "") {
      params.set("external_store_id", cleanedStore);
    }
  }
  if (state.menu_item_id !== null && is_valid_uuid(state.menu_item_id)) {
    params.set("menu_item_id", normalize_uuid(state.menu_item_id));
  }
  if (state.match_method !== null && VALID_MATCH_METHOD_SET.has(state.match_method)) {
    params.set("match_method", state.match_method);
  }
  if (state.is_active !== null) {
    params.set("is_active", String(state.is_active));
  }

  return params;
}

function normalize_uuid_filter_value(value: string | null): string | null {
  if (value === null) {
    return null;
  }
  const trimmed = trim_python_whitespace(value);
  if (!trimmed) {
    return null;
  }
  return is_valid_uuid(trimmed) ? normalize_uuid(trimmed) : trimmed;
}

function normalize_store_filter_value(value: string | null): string | null {
  if (value === null) {
    return null;
  }
  const cleaned = sanitize_external_store_id_filter(value);
  return cleaned === "" ? null : cleaned;
}

/**
 * Applies a partial filter update and automatically resets `page` to `1` whenever any
 * non-page filter or `page_size` actually changes (after contract normalization).
 * Ignores keys with explicit `undefined` values so existing filter values are never overwritten
 * with `undefined` (F4.2-MIN-1).
 */
export function apply_partner_mapping_filter_patch(
  current: PartnerMappingFilterState,
  patch: Partial<PartnerMappingFilterState>,
): PartnerMappingFilterState {
  const nextPageSize = patch.page_size !== undefined ? patch.page_size : current.page_size;
  const nextIntegrationId =
    patch.integration_id !== undefined
      ? normalize_uuid_filter_value(patch.integration_id)
      : current.integration_id;
  const nextBranchId =
    patch.branch_id !== undefined
      ? normalize_uuid_filter_value(patch.branch_id)
      : current.branch_id;
  const nextExternalStoreId =
    patch.external_store_id !== undefined
      ? normalize_store_filter_value(patch.external_store_id)
      : current.external_store_id;
  const nextMenuItemId =
    patch.menu_item_id !== undefined
      ? normalize_uuid_filter_value(patch.menu_item_id)
      : current.menu_item_id;
  const nextMatchMethod =
    patch.match_method !== undefined ? patch.match_method : current.match_method;
  const nextIsActive = patch.is_active !== undefined ? patch.is_active : current.is_active;

  const normalizedCurrentIntegrationId = normalize_uuid_filter_value(current.integration_id);
  const normalizedCurrentBranchId = normalize_uuid_filter_value(current.branch_id);
  const normalizedCurrentExternalStoreId = normalize_store_filter_value(
    current.external_store_id,
  );
  const normalizedCurrentMenuItemId = normalize_uuid_filter_value(current.menu_item_id);

  const filterChanged =
    nextPageSize !== current.page_size ||
    normalize_uuid_filter_value(nextIntegrationId) !== normalizedCurrentIntegrationId ||
    normalize_uuid_filter_value(nextBranchId) !== normalizedCurrentBranchId ||
    normalize_store_filter_value(nextExternalStoreId) !== normalizedCurrentExternalStoreId ||
    normalize_uuid_filter_value(nextMenuItemId) !== normalizedCurrentMenuItemId ||
    nextMatchMethod !== current.match_method ||
    nextIsActive !== current.is_active;

  const nextPage =
    patch.page !== undefined
      ? patch.page
      : filterChanged
        ? DEFAULT_PARTNER_MAPPING_PAGE
        : current.page;

  return {
    page: nextPage,
    page_size: nextPageSize,
    integration_id: nextIntegrationId,
    branch_id: nextBranchId,
    external_store_id: nextExternalStoreId,
    menu_item_id: nextMenuItemId,
    match_method: nextMatchMethod,
    is_active: nextIsActive,
  };
}

/**
 * Maps `PartnerMappingFilterState` strictly to the eight OpenAPI v2.3.0
 * `CatalogMappingsListQuery` parameters.
 */
export function to_partner_mappings_api_query(
  state: PartnerMappingFilterState,
): CatalogMappingsListQuery {
  const cleanedStore =
    state.external_store_id !== null
      ? sanitize_external_store_id_filter(state.external_store_id)
      : "";

  return {
    page: state.page,
    page_size: state.page_size,
    ...(state.integration_id !== null && is_valid_uuid(state.integration_id)
      ? { integration_id: normalize_uuid(state.integration_id) }
      : {}),
    ...(state.branch_id !== null && is_valid_uuid(state.branch_id)
      ? { branch_id: normalize_uuid(state.branch_id) }
      : {}),
    ...(cleanedStore !== "" ? { external_store_id: cleanedStore } : {}),
    ...(state.menu_item_id !== null && is_valid_uuid(state.menu_item_id)
      ? { menu_item_id: normalize_uuid(state.menu_item_id) }
      : {}),
    ...(state.match_method !== null ? { match_method: state.match_method } : {}),
    ...(state.is_active !== null ? { is_active: state.is_active } : {}),
  };
}

export function has_active_partner_mapping_filters(state: PartnerMappingFilterState): boolean {
  return (
    state.integration_id !== null ||
    state.branch_id !== null ||
    (state.external_store_id !== null &&
      sanitize_external_store_id_filter(state.external_store_id) !== "") ||
    state.menu_item_id !== null ||
    state.match_method !== null ||
    state.is_active !== null
  );
}
