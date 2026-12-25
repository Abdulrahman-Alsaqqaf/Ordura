import { describe, expect, it } from "vitest";
import {
  count_unicode_code_points,
  DEFAULT_CATALOG_FILTER_STATE,
  has_active_catalog_filters,
  is_valid_catalog_uuid,
  MAX_CATALOG_CATEGORY_LENGTH,
  MAX_CATALOG_SEARCH_LENGTH,
  normalize_catalog_uuid,
  parse_catalog_search_params,
  safe_return_catalog_href,
  sanitize_catalog_filter_text,
  serialize_catalog_filter_state,
  slice_unicode_code_points,
  to_catalog_api_query,
} from "@/features/catalog/catalog_filters";

describe("F3.2 — Catalog Filters, URL State & Boundary Helpers", () => {
  it("parses default, malformed, and out-of-range page/page_size/is_active URL params safely", () => {
    expect(parse_catalog_search_params(new URLSearchParams())).toEqual(
      DEFAULT_CATALOG_FILTER_STATE,
    );

    const malformed = parse_catalog_search_params(
      new URLSearchParams(
        "page=0&page_size=-5&is_active=maybe&category=   &search=   ",
      ),
    );
    expect(malformed).toEqual(DEFAULT_CATALOG_FILTER_STATE);

    // Unsafe integers exceeding Number.MAX_SAFE_INTEGER fall back safely to default page
    const unsafeLargePage = parse_catalog_search_params(
      new URLSearchParams("page=99999999999999999999999"),
    );
    expect(unsafeLargePage.page).toBe(1);

    const clampedAndOutOfRange = parse_catalog_search_params(
      new URLSearchParams("page=99&page_size=250&is_active=false"),
    );
    expect(clampedAndOutOfRange.page).toBe(99);
    expect(clampedAndOutOfRange.page_size).toBe(100);
    expect(clampedAndOutOfRange.is_active).toBe(false);
  });

  it("preserves EVERY valid integer page_size from 1 to 100 including non-standard values (e.g. 15)", () => {
    for (const validSize of [1, 7, 15, 37, 99, 100]) {
      const parsed = parse_catalog_search_params(
        new URLSearchParams(`page_size=${validSize}&is_active=true`),
      );
      expect(parsed.page_size).toBe(validSize);

      const serialized = serialize_catalog_filter_state(parsed);
      expect(serialized.get("page_size")).toBe(String(validSize));

      const apiQuery = to_catalog_api_query(parsed);
      expect(apiQuery.page_size).toBe(validSize);
      expect(apiQuery.is_active).toBe(true);
    }

    // Default page_size (20) and page (1) are omitted from serialized URL for cleanliness
    const defaultSerialized = serialize_catalog_filter_state(DEFAULT_CATALOG_FILTER_STATE);
    expect(defaultSerialized.toString()).toBe("");
  });

  it("counts and slices Unicode code points without splitting surrogate pairs, strips NUL, and bounds NFC expansion", () => {
    const astral100 = "🍔".repeat(100);
    expect(astral100.length).toBe(200);
    expect(count_unicode_code_points(astral100)).toBe(100);
    expect(slice_unicode_code_points("🍔".repeat(105), 100)).toBe(astral100);

    const astral128 = "🍔".repeat(128);
    expect(astral128.length).toBe(256);
    expect(count_unicode_code_points(astral128)).toBe(128);
    expect(
      sanitize_catalog_filter_text("🍔".repeat(135), MAX_CATALOG_SEARCH_LENGTH),
    ).toBe(astral128);

    // Strips NUL bytes and composes NFD Hamza (`ا` + `\u0654`) into NFC `أ`
    expect(sanitize_catalog_filter_text("ا\u0654رز\x00", MAX_CATALOG_CATEGORY_LENGTH)).toBe(
      "أرز",
    );

    // NFC-expanding U+0958 (`\u0958`.repeat(51) -> 102 NFC code points) is capped at 100 post-NFC
    const nfcCapped = sanitize_catalog_filter_text(
      "\u0958".repeat(51),
      MAX_CATALOG_CATEGORY_LENGTH,
    );
    expect(count_unicode_code_points(nfcCapped)).toBe(MAX_CATALOG_CATEGORY_LENGTH);

    // F4.5-B4-MIN-1: Python-compatible whitespace is trimmed BEFORE code-point capping so valid
    // max-length values wrapped in spaces are preserved in full, and U+FEFF BOM is NOT silently stripped.
    const paddedCategory = `   ${"أ".repeat(MAX_CATALOG_CATEGORY_LENGTH)}   `;
    expect(
      sanitize_catalog_filter_text(paddedCategory, MAX_CATALOG_CATEGORY_LENGTH),
    ).toBe("أ".repeat(MAX_CATALOG_CATEGORY_LENGTH));

    const paddedSearch = `\t  ${"🍔".repeat(MAX_CATALOG_SEARCH_LENGTH)}  \n`;
    expect(
      sanitize_catalog_filter_text(paddedSearch, MAX_CATALOG_SEARCH_LENGTH),
    ).toBe("🍔".repeat(MAX_CATALOG_SEARCH_LENGTH));

    expect(
      sanitize_catalog_filter_text("\ufeffالبرجر\ufeff", MAX_CATALOG_CATEGORY_LENGTH),
    ).toBe("\ufeffالبرجر\ufeff");

    const parsedBom = parse_catalog_search_params(
      new URLSearchParams("category=%EF%BB%BF%D8%A8%D8%B1%D8%AC%D8%B1&search=%EF%BB%BFSKU-1"),
    );
    expect(parsedBom.category).toBe("\ufeffبرجر");
    expect(parsedBom.search).toBe("\ufeffSKU-1");
  });

  it("omits empty optional parameters from CatalogItemsListQuery and tracks active filter state", () => {
    expect(has_active_catalog_filters(DEFAULT_CATALOG_FILTER_STATE)).toBe(false);
    expect(to_catalog_api_query(DEFAULT_CATALOG_FILTER_STATE)).toEqual({
      page: 1,
      page_size: 20,
    });

    const active = parse_catalog_search_params(
      new URLSearchParams("page=2&page_size=15&is_active=true&category=البرجر&search=SKU-01"),
    );
    expect(has_active_catalog_filters(active)).toBe(true);
    expect(to_catalog_api_query(active)).toEqual({
      page: 2,
      page_size: 15,
      is_active: true,
      category: "البرجر",
      search: "SKU-01",
    });
  });

  it("validates and normalizes catalog UUIDs case-insensitively and guards returnSearch against unsafe values", () => {
    const upperUuid = "DDDDDDDD-DDDD-4DDD-8DDD-000000000002";
    expect(is_valid_catalog_uuid(upperUuid)).toBe(true);
    expect(normalize_catalog_uuid(`  ${upperUuid}  `)).toBe(upperUuid.toLowerCase());
    expect(is_valid_catalog_uuid("not-a-uuid")).toBe(false);
    expect(is_valid_catalog_uuid("   ")).toBe(false);

    expect(safe_return_catalog_href({ returnSearch: "?is_active=true&page=2&page_size=15" })).toBe(
      "/catalog/items?is_active=true&page=2&page_size=15",
    );
    expect(safe_return_catalog_href({ returnSearch: "?" })).toBe("/catalog/items");
    expect(safe_return_catalog_href({ returnSearch: "//evil.com" })).toBe("/catalog/items");
    expect(safe_return_catalog_href({ returnSearch: "https://evil.com" })).toBe("/catalog/items");
    expect(safe_return_catalog_href({ returnSearch: "/orders" })).toBe("/catalog/items");
    expect(safe_return_catalog_href({ returnSearch: "?a=1\r\nb=2" })).toBe("/catalog/items");
    expect(safe_return_catalog_href(null)).toBe("/catalog/items");
  });
});
