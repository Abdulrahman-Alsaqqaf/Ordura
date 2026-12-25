import { describe, expect, it } from "vitest";
import { ApiError } from "@/api/api_error";
import type { MenuItemDTO } from "@/api/api_types";
import {
  build_catalog_create_payload,
  build_catalog_update_payload,
  catalog_item_form_schema,
  map_catalog_mutation_error,
  MAX_MENU_ITEM_CATEGORY_LENGTH,
  MAX_MENU_ITEM_NAME_LENGTH,
  MAX_MENU_ITEM_SKU_LENGTH,
  menu_item_to_form_values,
} from "@/features/catalog/catalog_item_schema";

const SAMPLE_ITEM: MenuItemDTO = {
  id: "77777777-7777-4777-8777-777777777701",
  internal_sku: "SKU-BRG-001",
  canonical_name_ar: "برجر لحم كلاسيك",
  canonical_name_en: "Classic Beef Burger",
  category: "البرجر",
  is_active: true,
  created_at: "2026-12-01T08:00:00Z",
  updated_at: "2026-12-10T10:15:00Z",
};

describe("F3.3 — Catalog Item Validation Schema, Diff Payloads & Error Mapping", () => {
  it("validates Unicode code-point bounds (including non-BMP astral chars and NFC expansion) matching Backend Python len()", () => {
    // Non-BMP astral chars (🍔 = 2 UTF-16 units, 1 Unicode code point): exact max accepted
    const validAstral = catalog_item_form_schema.safeParse({
      internal_sku: "🍔".repeat(MAX_MENU_ITEM_SKU_LENGTH),
      canonical_name_ar: "🍔".repeat(MAX_MENU_ITEM_NAME_LENGTH),
      canonical_name_en: "🍔".repeat(MAX_MENU_ITEM_NAME_LENGTH),
      category: "🍔".repeat(MAX_MENU_ITEM_CATEGORY_LENGTH),
      is_active: true,
    });
    expect(validAstral.success).toBe(true);

    // Exceeding by 1 code point fails each respective field
    const tooLong = catalog_item_form_schema.safeParse({
      internal_sku: "🍔".repeat(MAX_MENU_ITEM_SKU_LENGTH + 1),
      canonical_name_ar: "🍔".repeat(MAX_MENU_ITEM_NAME_LENGTH + 1),
      canonical_name_en: "🍔".repeat(MAX_MENU_ITEM_NAME_LENGTH + 1),
      category: "🍔".repeat(MAX_MENU_ITEM_CATEGORY_LENGTH + 1),
      is_active: true,
    });
    expect(tooLong.success).toBe(false);
    if (!tooLong.success) {
      const fields = tooLong.error.issues.map((i) => i.path[0]);
      expect(fields).toEqual([
        "internal_sku",
        "canonical_name_ar",
        "canonical_name_en",
        "category",
      ]);
    }

    // NFC-expanding U+0958 (`\u0958`.repeat(51) -> 102 NFC code points > 100) rejected on category
    const nfcExpanded = catalog_item_form_schema.safeParse({
      internal_sku: "SKU-NFC-1",
      canonical_name_ar: "صنف تجريبي",
      canonical_name_en: "",
      category: "\u0958".repeat(51),
      is_active: true,
    });
    expect(nfcExpanded.success).toBe(false);
  });

  it("enforces Backend Cc/Cs/Cf rules: preserves ZWNJ/ZWJ in display fields, forbids all Cf in internal_sku", () => {
    // ZWNJ (\u200C) and ZWJ (\u200D) are ALLOWED in canonical_name_ar, canonical_name_en, category
    const allowedJoiners = catalog_item_form_schema.safeParse({
      internal_sku: "SKU-001",
      canonical_name_ar: "مي\u200cخواهم\u200dبرجر",
      canonical_name_en: "Test\u200cName",
      category: "تصنيف\u200dخاص",
      is_active: true,
    });
    expect(allowedJoiners.success).toBe(true);

    // ZWNJ/ZWJ FORBIDDEN in internal_sku
    const skuJoiner = catalog_item_form_schema.safeParse({
      internal_sku: "SKU\u200c001",
      canonical_name_ar: "برجر",
      canonical_name_en: "",
      category: "",
      is_active: true,
    });
    expect(skuJoiner.success).toBe(false);

    // ZWSP (\u200B), BOM (\uFEFF), Bidi (\u202E), NUL (\x00), and lone surrogate (\uD800) rejected
    for (const badChar of ["\u200b", "\ufeff", "\u202e", "\x00", "\uD800"]) {
      const res = catalog_item_form_schema.safeParse({
        internal_sku: "SKU-CLEAN",
        canonical_name_ar: `برجر${badChar}خاص`,
        canonical_name_en: "",
        category: "",
        is_active: true,
      });
      expect(res.success).toBe(false);
    }

    // F4.5-B4-MIN-1: Leading/trailing U+FEFF BOM MUST NOT be silently stripped by JS .trim()
    // and must be rejected as a prohibited Cf format character across ALL text fields (Backend parity).
    for (const bomValue of ["\ufeffSKU-BOM", "SKU-BOM\ufeff", "\ufeff"]) {
      expect(
        catalog_item_form_schema.safeParse({
          internal_sku: bomValue,
          canonical_name_ar: "برجر سليم",
          canonical_name_en: "",
          category: "",
          is_active: true,
        }).success,
      ).toBe(false);
    }
    for (const field of ["canonical_name_ar", "canonical_name_en", "category"] as const) {
      for (const bomValue of ["\ufeffنص", "نص\ufeff"]) {
        const res = catalog_item_form_schema.safeParse({
          internal_sku: "SKU-CLEAN",
          canonical_name_ar: "برجر سليم",
          canonical_name_en: "",
          category: "",
          is_active: true,
          [field]: bomValue,
        });
        expect(res.success).toBe(false);
      }
    }
  });

  it("builds strict allowlist create payloads and diff-only PATCH payloads with explicit null clearing and zero empty {}", () => {
    const createPayload = build_catalog_create_payload({
      internal_sku: "  001-SKU-aB  ",
      canonical_name_ar: "  ا\u0654رز بخاري  ",
      canonical_name_en: "   ",
      category: "",
      is_active: true,
    });
    expect(createPayload).toEqual({
      internal_sku: "001-SKU-aB",
      canonical_name_ar: "أرز بخاري",
      canonical_name_en: null,
      category: null,
      is_active: true,
    });
    expect(Object.keys(createPayload).sort()).toEqual([
      "canonical_name_ar",
      "canonical_name_en",
      "category",
      "internal_sku",
      "is_active",
    ]);

    // Unchanged values (including extra spaces / NFD equivalence) yield null -> NEVER sends {}
    const initialValues = menu_item_to_form_values(SAMPLE_ITEM);
    expect(build_catalog_update_payload(SAMPLE_ITEM, initialValues)).toBeNull();
    expect(
      build_catalog_update_payload(SAMPLE_ITEM, {
        ...initialValues,
        internal_sku: `  ${SAMPLE_ITEM.internal_sku}  `,
      }),
    ).toBeNull();

    // Clearing optional fields emits explicit `null` only for changed fields
    const clearOptional = build_catalog_update_payload(SAMPLE_ITEM, {
      ...initialValues,
      canonical_name_en: "   ",
      category: "",
    });
    expect(clearOptional).toEqual({
      canonical_name_en: null,
      category: null,
    });

    // Single-field edit emits strictly that 1 field
    const renameOnly = build_catalog_update_payload(SAMPLE_ITEM, {
      ...initialValues,
      canonical_name_ar: "برجر لحم مطوّر",
    });
    expect(renameOnly).toEqual({
      canonical_name_ar: "برجر لحم مطوّر",
    });
  });

  it("maps BOTH Live FastAPI structured validationIssues[] and MockApiClient string detail errors cleanly into Arabic", () => {
    // 1. Live FastAPI structured 422 (`validationIssues[]`)
    const live422 = new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint: "/api/v1/catalog/items",
      detail: "Validation failed",
      validationIssues: [
        {
          location: ["body", "internal_sku"],
          message: "Value error, 'internal_sku' exceeds maximum length of 64 characters.",
          type: "value_error",
        },
        {
          location: ["body", "category"],
          message: "Value error, 'category' contains prohibited format character U+200B.",
          type: "value_error",
        },
      ],
    });
    const mappedLive = map_catalog_mutation_error(live422);
    expect(mappedLive.formError).toBeNull();
    expect(mappedLive.fieldErrors.internal_sku).toContain("64");
    expect(mappedLive.fieldErrors.category).toContain("محارف تنسيق مخفية");

    // 2. MockApiClient string detail 422 (`validationIssues: []`)
    const mock422 = new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint: "/api/v1/catalog/items",
      detail: "'canonical_name_ar' contains prohibited control character.",
      validationIssues: [],
    });
    const mappedMock422 = map_catalog_mutation_error(mock422);
    expect(mappedMock422.formError).toBeNull();
    expect(mappedMock422.fieldErrors.canonical_name_ar).toContain("محارف تحكم");

    // 3. MockApiClient empty PATCH 422
    const emptyPatch422 = new ApiError({
      status: 422,
      code: "VALIDATION_ERROR",
      endpoint: `/api/v1/catalog/items/${SAMPLE_ITEM.id}`,
      detail: "Update payload cannot be empty",
    });
    expect(map_catalog_mutation_error(emptyPatch422).formError).toContain("لم يتم إجراء أي تعديل");

    // 4. 409 SKU conflict -> maps directly to internal_sku field
    const conflict409 = new ApiError({
      status: 409,
      code: "CONFLICT",
      endpoint: "/api/v1/catalog/items",
      detail: "Duplicate internal_sku for this tenant",
    });
    const mapped409 = map_catalog_mutation_error(conflict409);
    expect(mapped409.formError).toBeNull();
    expect(mapped409.fieldErrors.internal_sku).toContain("مستخدم بالفعل");

    // 5. 403 / 404 / unknown error
    expect(
      map_catalog_mutation_error(
        new ApiError({ status: 403, code: "FORBIDDEN", endpoint: "/api/v1/catalog/items" }),
      ).formError,
    ).toContain("مدير المطعم");
    expect(
      map_catalog_mutation_error(
        new ApiError({
          status: 404,
          code: "NOT_FOUND",
          endpoint: `/api/v1/catalog/items/${SAMPLE_ITEM.id}`,
        }),
      ).formError,
    ).toContain("غير موجود");
    expect(map_catalog_mutation_error(new Error("boom")).formError).toContain("خطأ غير متوقع");
  });
});
