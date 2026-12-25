import { QueryClient } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import type { OrduraApiClient } from "@/api/api_client";
import { ApiError, is_api_error } from "@/api/api_error";
import type { CurrentUserResponse, PartnerMappingDTO } from "@/api/api_types";
import { AppProviders } from "@/app/app_providers";
import {
  build_partner_mapping_create_payload,
  build_partner_mapping_update_payload,
  catalog_query_keys,
  map_partner_mapping_error,
  MAX_EXTERNAL_ITEM_ID_LENGTH,
  MAX_EXTERNAL_STORE_ID_LENGTH,
  MAX_NORMALIZED_NAME_KEY_LENGTH,
  MAX_RAW_ITEM_NAME_INPUT_LENGTH,
  partner_mapping_create_form_schema,
  partner_mapping_create_payload_schema,
  partner_mapping_to_edit_values,
  partner_mapping_update_payload_schema,
  use_catalog_stores_query,
  use_create_partner_mapping_mutation,
  use_partner_mappings_list_query,
  use_update_partner_mapping_mutation,
} from "@/features/catalog/index";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_DEV_PASSWORD, MOCK_IDS } from "@/mocks/seed_fixtures";

const SAMPLE_MAPPING: PartnerMappingDTO = {
  id: MOCK_IDS.mappingAlphaExtIdActive,
  integration_id: MOCK_IDS.integrationAlphaA,
  source_id: MOCK_IDS.partnerA,
  source_code: "mock_partner_a",
  source_name: "Mock Partner A",
  branch_id: MOCK_IDS.branchAlpha01,
  branch_code: "ALP-RYD-01",
  branch_name: "فرع العليا — الرياض",
  external_store_id: "STORE-ALP-A-01",
  match_method: "EXTERNAL_ID",
  external_item_id: "0042-BRG",
  normalized_name_key: null,
  menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
  menu_item_sku: "SKU-BRG-001",
  menu_item_name_ar: "برجر لحم كلاسيك",
  menu_item_is_active: true,
  is_active: true,
  created_at: "2026-12-02T09:00:00Z",
  updated_at: "2026-12-10T11:00:00Z",
};

const ALPHA_ADMIN: CurrentUserResponse = {
  id: MOCK_IDS.userAlphaAdmin,
  email: "dev.admin@ordura.example",
  full_name: "أحمد العتيبي (مدير مطعم ألفا)",
  role: "RESTAURANT_ADMIN",
  tenant_id: MOCK_IDS.tenantAlpha,
  tenant_name: "Synthetic Restaurant Alpha",
  is_active: true,
  assigned_branch_ids: [],
};

function make_wrapper(options: {
  readonly queryClient: QueryClient;
  readonly apiClient?: OrduraApiClient;
  readonly apiClientFactory?: (onSessionInvalidated: () => void) => OrduraApiClient;
}) {
  return function Wrapper({ children }: { readonly children: ReactNode }) {
    return createElement(AppProviders, {
      env: { dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" },
      queryClient: options.queryClient,
      apiClient: options.apiClient,
      apiClientFactory: options.apiClientFactory,
      children,
    });
  };
}

describe("F4.2 — Partner Mapping Schema, Diff Payloads, Error Mapping & Query/Mutation Hooks", () => {
  it("validates EXTERNAL_ID (preserving leading zeros & case) and NORMALIZED_NAME (verbatim raw_item_name with ZERO Arabic fuzzy normalization)", () => {
    // 1. EXTERNAL_ID preserves leading zeros, case, punctuation, and sets raw_item_name: null
    const extForm = partner_mapping_create_form_schema.safeParse({
      integration_id: MOCK_IDS.integrationAlphaA.toUpperCase(),
      external_store_id: "  001-STORE-A  ",
      menu_item_id: MOCK_IDS.menuAlphaClassicBurger.toUpperCase(),
      match_method: "EXTERNAL_ID",
      external_item_id: "  00042-AbC_99  ",
      raw_item_name: "",
      is_active: true,
    });
    expect(extForm.success).toBe(true);
    if (extForm.success) {
      const payload = build_partner_mapping_create_payload(extForm.data);
      expect(payload).toEqual({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "001-STORE-A",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "00042-AbC_99",
        raw_item_name: null,
        is_active: true,
      });
      expect(partner_mapping_create_payload_schema.safeParse(payload).success).toBe(true);
    }

    // 2. NORMALIZED_NAME sends raw_item_name verbatim (NO Arabic fuzzy mutation of أ/إ/آ/ة/ى/diacritics/tatweel/ZWNJ)
    const rawArabic = "  أَرزٌ بُخَارِيّ — مِـي\u200cن إكسترا ة ه ى ي  ";
    const nameForm = partner_mapping_create_form_schema.safeParse({
      integration_id: MOCK_IDS.integrationAlphaA,
      external_store_id: "STORE-ALP-A-01",
      menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
      match_method: "NORMALIZED_NAME",
      external_item_id: "",
      raw_item_name: rawArabic,
      is_active: false,
    });
    expect(nameForm.success).toBe(true);
    if (nameForm.success) {
      const payload = build_partner_mapping_create_payload(nameForm.data);
      expect(payload).toEqual({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "NORMALIZED_NAME",
        external_item_id: null,
        raw_item_name: rawArabic,
        is_active: false,
      });
      expect("normalized_name_key" in payload).toBe(false);
      expect(partner_mapping_create_payload_schema.safeParse(payload).success).toBe(true);
    }

    // 3. Rejects mutually exclusive key collisions and extra disallowed fields (`extra="forbid"`)
    expect(
      partner_mapping_create_payload_schema.safeParse({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "0042",
        raw_item_name: "يجب رفضه",
        is_active: true,
      }).success,
    ).toBe(false);

    expect(
      partner_mapping_create_payload_schema.safeParse({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "NORMALIZED_NAME",
        external_item_id: null,
        raw_item_name: "برجر",
        normalized_name_key: "برجر",
        is_active: true,
      }).success,
    ).toBe(false);
  });

  it("enforces Unicode code-point bounds (non-BMP & NFC expansion) and rejects BOM, Cc, Cs, and disallowed Cf", () => {
    // Non-BMP astral chars exact max accepted
    expect(
      partner_mapping_create_form_schema.safeParse({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "🍔".repeat(MAX_EXTERNAL_STORE_ID_LENGTH),
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "🍔".repeat(MAX_EXTERNAL_ITEM_ID_LENGTH),
        raw_item_name: "",
        is_active: true,
      }).success,
    ).toBe(true);

    // Exceeding by 1 Unicode code point rejected
    expect(
      partner_mapping_create_form_schema.safeParse({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "🍔".repeat(MAX_EXTERNAL_STORE_ID_LENGTH + 1),
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "🍔".repeat(MAX_EXTERNAL_ITEM_ID_LENGTH + 1),
        raw_item_name: "",
        is_active: true,
      }).success,
    ).toBe(false);

    // raw_item_name: 255 astral code points accepted; 256 rejected; >1024 raw rejected
    expect(
      partner_mapping_create_form_schema.safeParse({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "NORMALIZED_NAME",
        external_item_id: "",
        raw_item_name: "🍔".repeat(MAX_NORMALIZED_NAME_KEY_LENGTH),
        is_active: true,
      }).success,
    ).toBe(true);

    expect(
      partner_mapping_create_form_schema.safeParse({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "NORMALIZED_NAME",
        external_item_id: "",
        raw_item_name: "🍔".repeat(MAX_NORMALIZED_NAME_KEY_LENGTH + 1),
        is_active: true,
      }).success,
    ).toBe(false);

    expect(
      partner_mapping_create_form_schema.safeParse({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "NORMALIZED_NAME",
        external_item_id: "",
        raw_item_name: `${" ".repeat(MAX_RAW_ITEM_NAME_INPUT_LENGTH)}برجر`,
        is_active: true,
      }).success,
    ).toBe(false);

    // Leading/trailing/middle BOM (U+FEFF), ZWNJ in external_item_id, ZWSP, NUL, lone surrogate rejected
    for (const badExt of ["\ufeff0042", "0042\ufeff", "00\ufeff42", "00\u200c42", "00\x0042", "00\uD80042"]) {
      expect(
        partner_mapping_create_form_schema.safeParse({
          integration_id: MOCK_IDS.integrationAlphaA,
          external_store_id: "STORE-ALP-A-01",
          menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
          match_method: "EXTERNAL_ID",
          external_item_id: badExt,
          raw_item_name: "",
          is_active: true,
        }).success,
      ).toBe(false);
    }

    for (const badName of ["\ufeffبرجر", "برجر\ufeff", "بر\u200bجر", "بر\x00جر", "بر\uDC00جر"]) {
      expect(
        partner_mapping_create_form_schema.safeParse({
          integration_id: MOCK_IDS.integrationAlphaA,
          external_store_id: "STORE-ALP-A-01",
          menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
          match_method: "NORMALIZED_NAME",
          external_item_id: "",
          raw_item_name: badName,
          is_active: true,
        }).success,
      ).toBe(false);
    }

    // F4.2-OBS-2: NFC expansion via U+0958 (expands 1 -> 2 code points under NFC)
    // external_store_id: 75 -> 150 accepted; 76 -> 152 rejected
    expect(
      partner_mapping_create_form_schema.safeParse({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "\u0958".repeat(75),
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "\u0958".repeat(64), // 128 after NFC -> accepted
        raw_item_name: "",
        is_active: true,
      }).success,
    ).toBe(true);

    expect(
      partner_mapping_create_form_schema.safeParse({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "\u0958".repeat(76), // 152 > 150 after NFC -> rejected
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "0042-OK",
        raw_item_name: "",
        is_active: true,
      }).success,
    ).toBe(false);

    expect(
      partner_mapping_create_form_schema.safeParse({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "\u0958".repeat(65), // 130 > 128 after NFC -> rejected
        raw_item_name: "",
        is_active: true,
      }).success,
    ).toBe(false);

    expect(
      partner_mapping_create_form_schema.safeParse({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "NORMALIZED_NAME",
        external_item_id: "",
        raw_item_name: "\u0958".repeat(127), // 254 <= 255 after NFC -> accepted
        is_active: true,
      }).success,
    ).toBe(true);

    expect(
      partner_mapping_create_form_schema.safeParse({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "NORMALIZED_NAME",
        external_item_id: "",
        raw_item_name: "\u0958".repeat(128), // 256 > 255 after NFC -> rejected
        is_active: true,
      }).success,
    ).toBe(false);
  });

  it("builds strict diff-only PATCH payloads, rejects empty {} and null, and preserves deactivation-only payloads", () => {
    const initial = partner_mapping_to_edit_values(SAMPLE_MAPPING);

    // Zero changes (including uppercase UUID equivalence) -> null (NEVER sends {})
    expect(build_partner_mapping_update_payload(SAMPLE_MAPPING, initial)).toBeNull();
    expect(
      build_partner_mapping_update_payload(SAMPLE_MAPPING, {
        ...initial,
        menu_item_id: SAMPLE_MAPPING.menu_item_id.toUpperCase(),
      }),
    ).toBeNull();

    // Deactivation-only emits strictly `{ is_active: false }` without `menu_item_id`
    const deactivateOnly = build_partner_mapping_update_payload(SAMPLE_MAPPING, {
      menu_item_id: SAMPLE_MAPPING.menu_item_id.toUpperCase(),
      is_active: false,
    });
    expect(deactivateOnly).toEqual({ is_active: false });
    expect(partner_mapping_update_payload_schema.safeParse(deactivateOnly).success).toBe(true);

    // Remap-only emits strictly `{ menu_item_id }`
    const remapOnly = build_partner_mapping_update_payload(SAMPLE_MAPPING, {
      menu_item_id: MOCK_IDS.menuAlphaChickenShawarma.toUpperCase(),
      is_active: true,
    });
    expect(remapOnly).toEqual({ menu_item_id: MOCK_IDS.menuAlphaChickenShawarma });
    expect(partner_mapping_update_payload_schema.safeParse(remapOnly).success).toBe(true);

    // Reject empty {}, explicit null, and immutable scope fields
    expect(partner_mapping_update_payload_schema.safeParse({}).success).toBe(false);
    expect(
      partner_mapping_update_payload_schema.safeParse({ menu_item_id: null }).success,
    ).toBe(false);
    expect(partner_mapping_update_payload_schema.safeParse({ is_active: null }).success).toBe(
      false,
    );
    expect(
      partner_mapping_update_payload_schema.safeParse({
        is_active: false,
        external_item_id: "MUTATE-FORBIDDEN",
      }).success,
    ).toBe(false);
  });

  it("maps 409 neutrally WITHOUT parsing Backend detail text and handles both Live and Mock 422/403/404/500 formats", () => {
    // 1. 409 Conflict MUST NOT inspect `error.detail` — distinct backend strings yield IDENTICAL neutral Arabic message
    const c1 = map_partner_mapping_error(
      new ApiError({
        status: 409,
        code: "CONFLICT",
        endpoint: "/api/v1/catalog/mappings",
        detail: "Option A duplicate scope key",
      }),
      "create",
    );
    const c2 = map_partner_mapping_error(
      new ApiError({
        status: 409,
        code: "CONFLICT",
        endpoint: "/api/v1/catalog/mappings",
        detail: "Store mapping or parent branch is inactive",
      }),
      "create",
    );
    const c3 = map_partner_mapping_error(
      new ApiError({
        status: 409,
        code: "CONFLICT",
        endpoint: "/api/v1/catalog/mappings",
        detail: "opaque-unrelated-message-xyz",
      }),
      "create",
    );
    expect(c1.formError).toBe(c2.formError);
    expect(c2.formError).toBe(c3.formError);
    expect(c1.formError).toContain("Option A");
    expect(c1.fieldErrors).toEqual({});

    // Update/toggle 409 neutral message (does not inspect detail)
    const u1 = map_partner_mapping_error(
      new ApiError({
        status: 409,
        code: "CONFLICT",
        endpoint: `/api/v1/catalog/mappings/${SAMPLE_MAPPING.id}`,
        detail: "Store inactive",
      }),
      "update",
    );
    const u2 = map_partner_mapping_error(
      new ApiError({
        status: 409,
        code: "CONFLICT",
        endpoint: `/api/v1/catalog/mappings/${SAMPLE_MAPPING.id}`,
        detail: "completely different message",
      }),
      "toggle",
    );
    expect(u1.formError).toBe(u2.formError);
    expect(u1.formError).toContain("إيقاف الربط فقط");

    // 2. Live FastAPI structured 422 (`validationIssues[]`)
    const live422 = map_partner_mapping_error(
      new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint: "/api/v1/catalog/mappings",
        detail: "Validation error",
        validationIssues: [
          {
            location: ["body", "external_item_id"],
            message: "Value error, External item ID contains prohibited format character.",
            type: "value_error",
          },
          {
            location: ["body", "raw_item_name"],
            message: "Value error, Normalized catalog item name exceeds maximum length of 255 characters.",
            type: "value_error",
          },
        ],
      }),
      "create",
    );
    expect(live422.formError).toBeNull();
    expect(live422.fieldErrors.external_item_id).toContain("محارف تنسيق مخفية");
    expect(live422.fieldErrors.raw_item_name).toContain("255");

    // 3. MockApiClient string-only 422 (`validationIssues: []`)
    const mock422 = map_partner_mapping_error(
      new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint: "/api/v1/catalog/mappings",
        detail: "External item ID cannot be empty after trimming.",
        validationIssues: [],
      }),
      "create",
    );
    expect(mock422.formError).toBeNull();
    expect(mock422.fieldErrors.external_item_id).toContain("مطلوب");

    const emptyPatch422 = map_partner_mapping_error(
      new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint: `/api/v1/catalog/mappings/${SAMPLE_MAPPING.id}`,
        detail: "Update payload cannot be empty",
      }),
      "update",
    );
    expect(emptyPatch422.formError).toContain("لم يتم إجراء أي تعديل");

    // 4. 403 / 404 / 500 / unknown
    expect(
      map_partner_mapping_error(
        new ApiError({ status: 403, code: "FORBIDDEN", endpoint: "/api/v1/catalog/mappings" }),
      ).formError,
    ).toContain("مدير المطعم");
    expect(
      map_partner_mapping_error(
        new ApiError({ status: 404, code: "NOT_FOUND", endpoint: "/api/v1/catalog/mappings" }),
        "create",
      ).formError,
    ).toContain("المتجر الموثوق");
    expect(
      map_partner_mapping_error(
        new ApiError({ status: 500, code: "HTTP_ERROR", endpoint: "/api/v1/catalog/mappings" }),
      ).formError,
    ).toContain("حدث خطأ غير متوقع");
    expect(map_partner_mapping_error(new Error("boom")).formError).toContain("حدث خطأ غير متوقع");
  });

  it("forwards AbortSignal for query cancellation, scopes cache invalidation accurately, and isolates tenant caches across Logout/Login", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: 0 }, mutations: { retry: false } },
    });

    // 1. AbortSignal propagation & cancellation on stores & mappings queries
    const abortClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    let capturedStoresSignal: AbortSignal | undefined;
    let capturedMappingsSignal: AbortSignal | undefined;

    vi.spyOn(abortClient, "list_catalog_stores").mockImplementationOnce(
      (_query, options) =>
        new Promise((_resolve, reject) => {
          capturedStoresSignal = options?.signal;
          options?.signal?.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"));
          });
        }),
    );
    vi.spyOn(abortClient, "list_partner_mappings").mockImplementationOnce(
      (_query, options) =>
        new Promise((_resolve, reject) => {
          capturedMappingsSignal = options?.signal;
          options?.signal?.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"));
          });
        }),
    );

    const abortWrapper = make_wrapper({ queryClient, apiClient: abortClient });
    const { unmount } = renderHook(
      () => ({
        stores: use_catalog_stores_query(),
        mappings: use_partner_mappings_list_query({ page: 1, page_size: 20 }),
      }),
      { wrapper: abortWrapper },
    );

    await waitFor(() => {
      expect(capturedStoresSignal).toBeDefined();
      expect(capturedMappingsSignal).toBeDefined();
    });
    expect(capturedStoresSignal?.aborted).toBe(false);
    expect(capturedMappingsSignal?.aborted).toBe(false);

    await act(async () => {
      await queryClient.cancelQueries({ queryKey: catalog_query_keys.stores_root() });
      await queryClient.cancelQueries({ queryKey: catalog_query_keys.mappings_root() });
    });
    expect(capturedStoresSignal?.aborted).toBe(true);
    expect(capturedMappingsSignal?.aborted).toBe(true);
    unmount();

    // 2. Mutation cache invalidation precision (POST/PATCH invalidate mappings_root ONLY; 409 refreshes stores_root; invalid UUID = 0 API calls)
    const mutQueryClient = create_query_client();
    const mutClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const updateMappingSpy = vi.spyOn(mutClient, "update_partner_mapping");

    const itemsKey = catalog_query_keys.items({ page: 1, page_size: 20 });
    const storesKey = catalog_query_keys.stores({});
    const mappingsKey = catalog_query_keys.mappings({ page: 1, page_size: 20 });
    mutQueryClient.setQueryData(itemsKey, { sentinel: "items" });
    mutQueryClient.setQueryData(storesKey, [{ sentinel: "stores" }]);
    mutQueryClient.setQueryData(mappingsKey, { sentinel: "mappings" });

    const mutHook = renderHook(
      () => ({
        create: use_create_partner_mapping_mutation(),
        update: use_update_partner_mapping_mutation(),
      }),
      { wrapper: make_wrapper({ queryClient: mutQueryClient, apiClient: mutClient }) },
    );

    // Pre-flight invalid UUID on PATCH -> throws 422 with ZERO API calls
    await expect(
      mutHook.result.current.update.mutateAsync({
        mappingId: "not-a-uuid",
        payload: { is_active: false },
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 422);
    expect(updateMappingSpy).not.toHaveBeenCalled();

    // Successful POST invalidates mappings_root ONLY (items & stores remain fresh/untouched)
    const created = await act(async () =>
      mutHook.result.current.create.mutateAsync({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "00999-CACHE",
        is_active: true,
      }),
    );
    expect(mutQueryClient.getQueryState(mappingsKey)?.isInvalidated).toBe(true);
    expect(mutQueryClient.getQueryState(itemsKey)?.isInvalidated).toBe(false);
    expect(mutQueryClient.getQueryState(storesKey)?.isInvalidated).toBe(false);

    // Re-seed mappings fresh -> successful PATCH invalidates mappings_root ONLY
    mutQueryClient.setQueryData(mappingsKey, { sentinel: "mappings-fresh" });
    await act(async () => {
      await mutHook.result.current.update.mutateAsync({
        mappingId: created.id.toUpperCase(),
        payload: { is_active: false },
      });
    });
    expect(mutQueryClient.getQueryState(mappingsKey)?.isInvalidated).toBe(true);
    expect(mutQueryClient.getQueryState(itemsKey)?.isInvalidated).toBe(false);
    expect(mutQueryClient.getQueryState(storesKey)?.isInvalidated).toBe(false);

    // 409 on PATCH refreshes stores_root (without touching items)
    await expect(
      mutHook.result.current.update.mutateAsync({
        mappingId: MOCK_IDS.mappingAlphaOnInactiveBranch,
        payload: { is_active: true },
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 409);
    expect(mutQueryClient.getQueryState(storesKey)?.isInvalidated).toBe(true);
    expect(mutQueryClient.getQueryState(itemsKey)?.isInvalidated).toBe(false);

    // F4.2-OBS-2: PATCH 404 invalidates mappings_root ONLY (not stores or items)
    mutQueryClient.setQueryData(storesKey, [{ sentinel: "stores-before-404" }]);
    mutQueryClient.setQueryData(mappingsKey, { sentinel: "mappings-before-404" });
    await expect(
      mutHook.result.current.update.mutateAsync({
        mappingId: MOCK_IDS.mappingBetaExtIdActive, // foreign-tenant valid UUID -> 404
        payload: { is_active: false },
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 404);
    expect(mutQueryClient.getQueryState(mappingsKey)?.isInvalidated).toBe(true);
    expect(mutQueryClient.getQueryState(storesKey)?.isInvalidated).toBe(false);
    expect(mutQueryClient.getQueryState(itemsKey)?.isInvalidated).toBe(false);

    // F4.2-OBS-2: POST 409 invalidates BOTH stores_root AND mappings_root (without touching items)
    mutQueryClient.setQueryData(storesKey, [{ sentinel: "stores-before-post-409" }]);
    mutQueryClient.setQueryData(mappingsKey, { sentinel: "mappings-before-post-409" });
    await expect(
      mutHook.result.current.create.mutateAsync({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "0042-BRG", // existing Option A key -> 409
        is_active: true,
      }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 409);
    expect(mutQueryClient.getQueryState(storesKey)?.isInvalidated).toBe(true);
    expect(mutQueryClient.getQueryState(mappingsKey)?.isInvalidated).toBe(true);
    expect(mutQueryClient.getQueryState(itemsKey)?.isInvalidated).toBe(false);
    mutHook.unmount();

    // 3. Tenant cache isolation: Alpha stores & mappings cleared cleanly on Logout -> Beta sees only Beta data
    const isoQueryClient = create_query_client();
    let activeClient!: MockApiClient;
    const isoWrapper = make_wrapper({
      queryClient: isoQueryClient,
      apiClientFactory: (onSessionInvalidated) => {
        activeClient = new MockApiClient({
          initialUser: ALPHA_ADMIN,
          onSessionInvalidated,
        });
        return activeClient;
      },
    });

    const isoHook = renderHook(
      () => ({
        stores: use_catalog_stores_query(),
        mappings: use_partner_mappings_list_query({ page: 1, page_size: 20 }),
      }),
      { wrapper: isoWrapper },
    );

    await waitFor(() => {
      expect(isoHook.result.current.stores.data?.length).toBe(4);
      expect(isoHook.result.current.mappings.data?.total).toBe(5);
    });

    await act(async () => {
      await activeClient.logout();
    });
    expect(isoQueryClient.getQueryCache().findAll({ queryKey: ["catalog"] }).length).toBe(0);

    await act(async () => {
      await activeClient.login({
        email: "dev.beta.admin@ordura.example",
        password: MOCK_DEV_PASSWORD,
      });
    });

    const betaHook = renderHook(
      () => ({
        stores: use_catalog_stores_query(),
        mappings: use_partner_mappings_list_query({ page: 1, page_size: 20 }),
      }),
      { wrapper: make_wrapper({ queryClient: isoQueryClient, apiClient: activeClient }) },
    );

    await waitFor(() => {
      expect(betaHook.result.current.stores.data?.map((s) => s.external_store_id)).toEqual([
        "STORE-BET-A-01",
      ]);
      expect(betaHook.result.current.mappings.data?.items.map((m) => m.external_item_id)).toEqual([
        "0100-PIZ",
      ]);
    });
    isoHook.unmount();
    betaHook.unmount();
  });
});
