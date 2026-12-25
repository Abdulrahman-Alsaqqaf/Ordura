import type { CatalogItemsListQuery } from "@/api/api_types";
import { parse_optional_boolean, parse_positive_int } from "@/lib/filter_utils";
import {
  count_unicode_code_points,
  is_valid_uuid,
  normalize_uuid,
  slice_unicode_code_points,
  trim_python_whitespace,
} from "@/lib/text_validation";

export {
  count_unicode_code_points,
  is_valid_uuid as is_valid_catalog_uuid,
  normalize_uuid as normalize_catalog_uuid,
  slice_unicode_code_points,
};

export const DEFAULT_CATALOG_PAGE = 1;
export const DEFAULT_CATALOG_PAGE_SIZE = 20;
export const MAX_CATALOG_PAGE_SIZE = 100;
export const CATALOG_PAGE_SIZE_OPTIONS = [10, 20, 50, 100] as const;
export const MAX_CATALOG_CATEGORY_LENGTH = 100;
export const MAX_CATALOG_SEARCH_LENGTH = 128;

export interface CatalogFilterState {
  readonly page: number;
  readonly page_size: number;
  readonly is_active: boolean | null;
  readonly category: string | null;
  readonly search: string;
}

export const DEFAULT_CATALOG_FILTER_STATE: CatalogFilterState = {
  page: DEFAULT_CATALOG_PAGE,
  page_size: DEFAULT_CATALOG_PAGE_SIZE,
  is_active: null,
  category: null,
  search: "",
};

/**
 * Domain-specific filter sanitizer for `GET /api/v1/catalog/items` (`category`, `search`):
 * strips NUL bytes, trims Python-compatible boundary whitespace BEFORE length capping
 * (without stripping `U+FEFF` BOM), applies NFC, and caps both raw and NFC forms to
 * `maxCodePoints` Unicode code points matching Backend FastAPI + Pydantic bounds (`F4.5-B4-MIN-1`).
 */
export function sanitize_catalog_filter_text(raw: string, maxCodePoints: number): string {
  const withoutNul = raw.replace(/\0/g, "");
  const trimmedRaw = trim_python_whitespace(withoutNul);
  const cappedRaw = slice_unicode_code_points(trimmedRaw, maxCodePoints);
  const normalized = cappedRaw.normalize("NFC");
  const cappedNormalized = slice_unicode_code_points(normalized, maxCodePoints);
  return trim_python_whitespace(cappedNormalized);
}

/**
 * Parses URLSearchParams into a contract-aligned `CatalogFilterState`.
 * - Preserves EVERY valid integer `page_size` in `1..100` (including non-standard values like 15).
 * - Preserves out-of-range valid `page` values so the list page can render the out-of-range UI.
 * - Normalizes `category` and `search` via Unicode code-point bounds, NFC, and NUL stripping.
 */
export function parse_catalog_search_params(searchParams: URLSearchParams): CatalogFilterState {
  const page = parse_positive_int(searchParams.get("page"), DEFAULT_CATALOG_PAGE);
  const page_size = parse_positive_int(
    searchParams.get("page_size"),
    DEFAULT_CATALOG_PAGE_SIZE,
    MAX_CATALOG_PAGE_SIZE,
  );
  const is_active = parse_optional_boolean(searchParams.get("is_active"));

  const rawCategory = searchParams.get("category");
  const cleanedCategory =
    rawCategory !== null
      ? sanitize_catalog_filter_text(rawCategory, MAX_CATALOG_CATEGORY_LENGTH)
      : "";
  const category = cleanedCategory === "" ? null : cleanedCategory;

  const rawSearch = searchParams.get("search");
  const search =
    rawSearch !== null
      ? sanitize_catalog_filter_text(rawSearch, MAX_CATALOG_SEARCH_LENGTH)
      : "";

  return {
    page,
    page_size,
    is_active,
    category,
    search,
  };
}

/**
 * Serializes `CatalogFilterState` back to `URLSearchParams`, omitting defaults and empty fields
 * while preserving every valid non-default `page_size` in `1..100`.
 */
export function serialize_catalog_filter_state(state: CatalogFilterState): URLSearchParams {
  const params = new URLSearchParams();

  if (state.page > DEFAULT_CATALOG_PAGE) {
    params.set("page", String(state.page));
  }
  if (state.page_size !== DEFAULT_CATALOG_PAGE_SIZE) {
    const safePageSize = Math.min(
      MAX_CATALOG_PAGE_SIZE,
      Math.max(1, Math.trunc(state.page_size)),
    );
    if (safePageSize !== DEFAULT_CATALOG_PAGE_SIZE) {
      params.set("page_size", String(safePageSize));
    }
  }
  if (state.is_active !== null) {
    params.set("is_active", String(state.is_active));
  }
  if (state.category !== null) {
    const cleanedCategory = sanitize_catalog_filter_text(
      state.category,
      MAX_CATALOG_CATEGORY_LENGTH,
    );
    if (cleanedCategory !== "") {
      params.set("category", cleanedCategory);
    }
  }
  const cleanedSearch = sanitize_catalog_filter_text(
    state.search,
    MAX_CATALOG_SEARCH_LENGTH,
  );
  if (cleanedSearch !== "") {
    params.set("search", cleanedSearch);
  }

  return params;
}

/**
 * Maps `CatalogFilterState` strictly to the five OpenAPI v2.3.0 `CatalogItemsListQuery`
 * parameters (`page`, `page_size`, `is_active`, `category`, `search`).
 */
export function to_catalog_api_query(state: CatalogFilterState): CatalogItemsListQuery {
  const cleanedCategory =
    state.category !== null
      ? sanitize_catalog_filter_text(state.category, MAX_CATALOG_CATEGORY_LENGTH)
      : "";
  const cleanedSearch = sanitize_catalog_filter_text(
    state.search,
    MAX_CATALOG_SEARCH_LENGTH,
  );

  return {
    page: state.page,
    page_size: state.page_size,
    ...(state.is_active !== null ? { is_active: state.is_active } : {}),
    ...(cleanedCategory !== "" ? { category: cleanedCategory } : {}),
    ...(cleanedSearch !== "" ? { search: cleanedSearch } : {}),
  };
}

export function has_active_catalog_filters(state: CatalogFilterState): boolean {
  return (
    state.is_active !== null ||
    (state.category !== null && trim_python_whitespace(state.category) !== "") ||
    trim_python_whitespace(state.search) !== ""
  );
}

interface CatalogDetailLocationState {
  readonly returnSearch?: unknown;
}

/**
 * Validates `location.state.returnSearch` so back navigation from item details always stays
 * strictly on `/catalog/items` with a safe query string.
 */
export function safe_return_catalog_href(state: unknown): string {
  const candidate = (state as CatalogDetailLocationState | null)?.returnSearch;
  if (
    typeof candidate === "string" &&
    candidate.length > 1 &&
    candidate.startsWith("?") &&
    candidate.length <= 2048 &&
    !/[\r\n]/.test(candidate)
  ) {
    return `/catalog/items${candidate}`;
  }
  return "/catalog/items";
}
