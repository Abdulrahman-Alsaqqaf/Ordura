import { describe, expect, it } from "vitest";
import {
  apply_partner_mapping_filter_patch,
  DEFAULT_PARTNER_MAPPING_FILTER_STATE,
  has_active_partner_mapping_filters,
  MAX_EXTERNAL_STORE_ID_LENGTH,
  parse_partner_mapping_search_params,
  serialize_partner_mapping_filter_state,
  to_partner_mappings_api_query,
} from "@/features/catalog/partner_mapping_filters";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

describe("F4.2 — Partner Mapping URL Filters, Validation & Serialization", () => {
  it("parses defaults cleanly and omits default/empty values when serializing URLSearchParams", () => {
    const parsed = parse_partner_mapping_search_params(new URLSearchParams());
    expect(parsed).toEqual(DEFAULT_PARTNER_MAPPING_FILTER_STATE);
    expect(has_active_partner_mapping_filters(parsed)).toBe(false);
    expect(serialize_partner_mapping_filter_state(parsed).toString()).toBe("");
    expect(to_partner_mappings_api_query(parsed)).toEqual({
      page: 1,
      page_size: 20,
    });
  });

  it("preserves non-standard valid page_size (1..100), clamps >100, and falls back on invalid bounds", () => {
    const custom = parse_partner_mapping_search_params(
      new URLSearchParams("page=3&page_size=15"),
    );
    expect(custom.page).toBe(3);
    expect(custom.page_size).toBe(15);
    expect(serialize_partner_mapping_filter_state(custom).toString()).toBe(
      "page=3&page_size=15",
    );

    const clamped = parse_partner_mapping_search_params(new URLSearchParams("page_size=250"));
    expect(clamped.page_size).toBe(100);

    const invalidBounds = parse_partner_mapping_search_params(
      new URLSearchParams("page=0&page_size=-5"),
    );
    expect(invalidBounds.page).toBe(1);
    expect(invalidBounds.page_size).toBe(20);

    const nonNumeric = parse_partner_mapping_search_params(
      new URLSearchParams("page=abc&page_size=1.5"),
    );
    expect(nonNumeric.page).toBe(1);
    expect(nonNumeric.page_size).toBe(20);
  });

  it("validates & normalizes UUID filters (including uppercase), rejects malformed UUIDs, and preserves external_store_id leading zeros and NFC bounds", () => {
    const params = new URLSearchParams({
      integration_id: MOCK_IDS.integrationAlphaA.toUpperCase(),
      branch_id: MOCK_IDS.branchAlpha01.toUpperCase(),
      menu_item_id: MOCK_IDS.menuAlphaClassicBurger.toUpperCase(),
      external_store_id: "  00042-Store-ا\u0654لفا  ",
      match_method: "EXTERNAL_ID",
      is_active: "false",
    });

    const parsed = parse_partner_mapping_search_params(params);
    expect(parsed.integration_id).toBe(MOCK_IDS.integrationAlphaA);
    expect(parsed.branch_id).toBe(MOCK_IDS.branchAlpha01);
    expect(parsed.menu_item_id).toBe(MOCK_IDS.menuAlphaClassicBurger);
    expect(parsed.external_store_id).toBe("00042-Store-ألفا");
    expect(parsed.match_method).toBe("EXTERNAL_ID");
    expect(parsed.is_active).toBe(false);
    expect(has_active_partner_mapping_filters(parsed)).toBe(true);

    // Round-trip stability for Browser Back/Forward navigation
    const serialized = serialize_partner_mapping_filter_state(parsed);
    const reparsed = parse_partner_mapping_search_params(serialized);
    expect(reparsed).toEqual(parsed);

    expect(to_partner_mappings_api_query(parsed)).toEqual({
      page: 1,
      page_size: 20,
      integration_id: MOCK_IDS.integrationAlphaA,
      branch_id: MOCK_IDS.branchAlpha01,
      external_store_id: "00042-Store-ألفا",
      menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
      match_method: "EXTERNAL_ID",
      is_active: false,
    });

    // Malformed UUIDs, unknown match_method, invalid is_active, and NUL/overlong external_store_id
    const malformed = parse_partner_mapping_search_params(
      new URLSearchParams({
        integration_id: "not-a-uuid",
        branch_id: "1234",
        menu_item_id: "invalid",
        match_method: "FUZZY",
        is_active: "yes",
        external_store_id: `00\x00${"🍔".repeat(MAX_EXTERNAL_STORE_ID_LENGTH + 5)}`,
      }),
    );
    expect(malformed.integration_id).toBeNull();
    expect(malformed.branch_id).toBeNull();
    expect(malformed.menu_item_id).toBeNull();
    expect(malformed.match_method).toBeNull();
    expect(malformed.is_active).toBeNull();
    expect(malformed.external_store_id?.startsWith("00")).toBe(true);
    expect(malformed.external_store_id?.includes("\x00")).toBe(false);
    expect([...(malformed.external_store_id ?? "")].length).toBe(MAX_EXTERNAL_STORE_ID_LENGTH);
  });

  it("resets page to 1 whenever any filter or page_size changes while keeping page on pure pagination updates", () => {
    const onPage4 = {
      ...DEFAULT_PARTNER_MAPPING_FILTER_STATE,
      page: 4,
      page_size: 15,
    };

    // Changing match_method resets page to 1 and preserves custom page_size=15
    const afterMethod = apply_partner_mapping_filter_patch(onPage4, {
      match_method: "NORMALIZED_NAME",
    });
    expect(afterMethod.page).toBe(1);
    expect(afterMethod.page_size).toBe(15);
    expect(afterMethod.match_method).toBe("NORMALIZED_NAME");

    // Changing page_size resets page to 1
    const afterSize = apply_partner_mapping_filter_patch(onPage4, { page_size: 50 });
    expect(afterSize.page).toBe(1);
    expect(afterSize.page_size).toBe(50);

    // Pure pagination update preserves filters and sets requested page
    const nextPage = apply_partner_mapping_filter_patch(afterMethod, { page: 2 });
    expect(nextPage.page).toBe(2);
    expect(nextPage.match_method).toBe("NORMALIZED_NAME");
    expect(nextPage.page_size).toBe(15);
  });

  it("ignores explicit undefined patch keys, compares normalized equivalent values without false page reset (F4.2-MIN-1), and trims before 150-codepoint cap with NFC expansion (F4.2-OBS-1 / OBS-2)", () => {
    const activeState = {
      page: 4,
      page_size: 15,
      integration_id: MOCK_IDS.integrationAlphaA,
      branch_id: MOCK_IDS.branchAlpha01,
      external_store_id: "0042-Store-ألفا",
      menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
      match_method: "EXTERNAL_ID" as const,
      is_active: true,
    };

    // 1. Explicit undefined patch keys never overwrite existing values or cause TypeError
    const afterUndefinedPatch = apply_partner_mapping_filter_patch(activeState, {
      page: undefined,
      page_size: undefined,
      integration_id: undefined,
      branch_id: undefined,
      external_store_id: undefined,
      menu_item_id: undefined,
      match_method: undefined,
      is_active: undefined,
    });
    expect(afterUndefinedPatch).toEqual(activeState);
    expect(() => serialize_partner_mapping_filter_state(afterUndefinedPatch)).not.toThrow();
    expect(to_partner_mappings_api_query(afterUndefinedPatch)).toEqual({
      page: 4,
      page_size: 15,
      integration_id: MOCK_IDS.integrationAlphaA,
      branch_id: MOCK_IDS.branchAlpha01,
      external_store_id: "0042-Store-ألفا",
      menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
      match_method: "EXTERNAL_ID",
      is_active: true,
    });

    // 2. Normalized-equivalent UUID case & NFD/padded external_store_id do NOT reset page to 1
    const afterEquivalentPatch = apply_partner_mapping_filter_patch(activeState, {
      integration_id: MOCK_IDS.integrationAlphaA.toUpperCase(),
      branch_id: `  ${MOCK_IDS.branchAlpha01.toUpperCase()}  `,
      menu_item_id: MOCK_IDS.menuAlphaClassicBurger.toUpperCase(),
      external_store_id: "   0042-Store-ا\u0654لفا   ",
    });
    expect(afterEquivalentPatch.page).toBe(4);
    expect(afterEquivalentPatch.integration_id).toBe(MOCK_IDS.integrationAlphaA);
    expect(afterEquivalentPatch.external_store_id).toBe("0042-Store-ألفا");

    // Unpatched state with uppercase UUID / padded store ID also does NOT falsely reset page
    const unnormalizedCurrent = {
      ...activeState,
      integration_id: MOCK_IDS.integrationAlphaA.toUpperCase(),
      external_store_id: "  0042-Store-ا\u0654لفا  ",
    };
    const afterNoOpUndefined = apply_partner_mapping_filter_patch(unnormalizedCurrent, {
      branch_id: undefined,
    });
    expect(afterNoOpUndefined.page).toBe(4);

    // Explicit null clears filter and resets page to 1
    const afterClearBranch = apply_partner_mapping_filter_patch(activeState, { branch_id: null });
    expect(afterClearBranch.branch_id).toBeNull();
    expect(afterClearBranch.page).toBe(1);

    // 3. F4.2-OBS-1: Trims boundary whitespace BEFORE capping to 150 Unicode code points
    const exact150Ascii = `00${"S".repeat(148)}`;
    const paddedExact150 = parse_partner_mapping_search_params(
      new URLSearchParams({ external_store_id: `   \t ${exact150Ascii} \n  ` }),
    );
    expect(paddedExact150.external_store_id).toBe(exact150Ascii);
    expect([...(paddedExact150.external_store_id ?? "")].length).toBe(150);

    const exact150Astral = "🍔".repeat(150);
    const paddedAstral150 = parse_partner_mapping_search_params(
      new URLSearchParams({ external_store_id: `  ${exact150Astral}  ` }),
    );
    expect(paddedAstral150.external_store_id).toBe(exact150Astral);
    expect([...(paddedAstral150.external_store_id ?? "")].length).toBe(150);

    // 4. F4.2-OBS-2: NFC expansion via U+0958 (75 -> 150 kept; 76 -> 152 safely capped at 150)
    const nfc75 = parse_partner_mapping_search_params(
      new URLSearchParams({ external_store_id: "\u0958".repeat(75) }),
    );
    expect([...(nfc75.external_store_id ?? "")].length).toBe(150);

    const nfc76 = parse_partner_mapping_search_params(
      new URLSearchParams({ external_store_id: "\u0958".repeat(76) }),
    );
    expect([...(nfc76.external_store_id ?? "")].length).toBe(150);
  });
});
