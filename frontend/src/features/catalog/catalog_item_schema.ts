import { z } from "zod";
import { is_api_error } from "@/api/api_error";
import type {
  MenuItemCreateRequest,
  MenuItemDTO,
  MenuItemUpdateRequest,
} from "@/api/api_types";
import {
  count_unicode_code_points,
  find_prohibited_char_kind,
  has_non_whitespace_c0_or_del,
  trim_python_whitespace,
} from "@/lib/text_validation";

export const MAX_MENU_ITEM_SKU_LENGTH = 64;
export const MAX_MENU_ITEM_NAME_LENGTH = 255;
export const MAX_MENU_ITEM_CATEGORY_LENGTH = 100;

export type CatalogFormFieldName =
  | "internal_sku"
  | "canonical_name_ar"
  | "canonical_name_en"
  | "category"
  | "is_active";

const CATALOG_FORM_FIELD_SET = new Set<string>([
  "internal_sku",
  "canonical_name_ar",
  "canonical_name_en",
  "category",
  "is_active",
]);

function validate_catalog_text_field(
  raw: string,
  options: {
    readonly fieldLabelAr: string;
    readonly required: boolean;
    readonly maxLength: number;
    readonly allowZwnjZwj: boolean;
  },
): string | null {
  const nfcRaw = raw.normalize("NFC");
  if (has_non_whitespace_c0_or_del(nfcRaw)) {
    return `يحتوي حقل ${options.fieldLabelAr} على محارف تحكم غير مسموح بها.`;
  }

  // Match Backend Python `str.strip()` so leading/trailing U+FEFF BOM is NOT silently stripped
  // and is explicitly rejected below as a prohibited `Cf` format character (F4.5-B4-MIN-1).
  const cleaned = trim_python_whitespace(nfcRaw);
  if (!cleaned) {
    return options.required ? `يرجى إدخال ${options.fieldLabelAr}.` : null;
  }

  const prohibited = find_prohibited_char_kind(cleaned, options.allowZwnjZwj);
  if (prohibited === "control") {
    return `يحتوي حقل ${options.fieldLabelAr} على محارف تحكم غير مسموح بها.`;
  }
  if (prohibited === "surrogate") {
    return `يحتوي حقل ${options.fieldLabelAr} على ترميز نصي غير صالح.`;
  }
  if (prohibited === "format") {
    return options.allowZwnjZwj
      ? `يحتوي حقل ${options.fieldLabelAr} على محارف تنسيق مخفية غير مسموح بها.`
      : `يحتوي حقل ${options.fieldLabelAr} على محارف تنسيق مخفية غير مسموح بها في رمز الصنف.`;
  }

  if (count_unicode_code_points(cleaned) > options.maxLength) {
    return `يجب ألا يتجاوز ${options.fieldLabelAr} ${options.maxLength} حرفاً.`;
  }

  return null;
}

/**
 * Form validation schema matching Backend `MenuItemCreateRequest` and `MenuItemUpdateRequest`
 * (`backend/app/schemas/catalog.py`: NFC + trim, Python `len()` code-point bounds, Cc/Cs/Cf policy).
 */
export const catalog_item_form_schema = z.object({
  internal_sku: z.string().superRefine((val, ctx) => {
    const error = validate_catalog_text_field(val, {
      fieldLabelAr: "رمز الصنف الداخلي (SKU)",
      required: true,
      maxLength: MAX_MENU_ITEM_SKU_LENGTH,
      allowZwnjZwj: false,
    });
    if (error) {
      ctx.addIssue({ code: "custom", message: error });
    }
  }),
  canonical_name_ar: z.string().superRefine((val, ctx) => {
    const error = validate_catalog_text_field(val, {
      fieldLabelAr: "الاسم الموحّد (بالعربية)",
      required: true,
      maxLength: MAX_MENU_ITEM_NAME_LENGTH,
      allowZwnjZwj: true,
    });
    if (error) {
      ctx.addIssue({ code: "custom", message: error });
    }
  }),
  canonical_name_en: z.string().superRefine((val, ctx) => {
    const error = validate_catalog_text_field(val, {
      fieldLabelAr: "الاسم الموحّد (بالإنجليزية)",
      required: false,
      maxLength: MAX_MENU_ITEM_NAME_LENGTH,
      allowZwnjZwj: true,
    });
    if (error) {
      ctx.addIssue({ code: "custom", message: error });
    }
  }),
  category: z.string().superRefine((val, ctx) => {
    const error = validate_catalog_text_field(val, {
      fieldLabelAr: "التصنيف",
      required: false,
      maxLength: MAX_MENU_ITEM_CATEGORY_LENGTH,
      allowZwnjZwj: true,
    });
    if (error) {
      ctx.addIssue({ code: "custom", message: error });
    }
  }),
  is_active: z.boolean(),
});

export type CatalogItemFormValues = z.infer<typeof catalog_item_form_schema>;

export const DEFAULT_CATALOG_ITEM_FORM_VALUES: CatalogItemFormValues = {
  internal_sku: "",
  canonical_name_ar: "",
  canonical_name_en: "",
  category: "",
  is_active: true,
};

export function menu_item_to_form_values(item: MenuItemDTO): CatalogItemFormValues {
  return {
    internal_sku: item.internal_sku,
    canonical_name_ar: item.canonical_name_ar,
    canonical_name_en: item.canonical_name_en ?? "",
    category: item.category ?? "",
    is_active: item.is_active,
  };
}

function normalize_required_text(value: string): string {
  return trim_python_whitespace(value.normalize("NFC"));
}

function normalize_optional_text(value: string | null | undefined): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  const cleaned = trim_python_whitespace(value.normalize("NFC"));
  return cleaned === "" ? null : cleaned;
}

/**
 * Builds a strict `MenuItemCreateRequest` allowlist payload (5 fields, zero extra keys).
 */
export function build_catalog_create_payload(
  values: CatalogItemFormValues,
): MenuItemCreateRequest {
  return {
    internal_sku: normalize_required_text(values.internal_sku),
    canonical_name_ar: normalize_required_text(values.canonical_name_ar),
    canonical_name_en: normalize_optional_text(values.canonical_name_en),
    category: normalize_optional_text(values.category),
    is_active: Boolean(values.is_active),
  };
}

/**
 * Builds a diff-only `MenuItemUpdateRequest` payload containing strictly changed fields.
 * - Clearing `canonical_name_en` or `category` emits explicit `null` (never `""`).
 * - Never emits `null` for `internal_sku`, `canonical_name_ar`, or `is_active`.
 * - Returns `null` when zero fields changed so empty `{}` PATCH bodies are never sent.
 */
export function build_catalog_update_payload(
  original: MenuItemDTO,
  values: CatalogItemFormValues,
): MenuItemUpdateRequest | null {
  const payload: MenuItemUpdateRequest = {};

  const nextSku = normalize_required_text(values.internal_sku);
  if (nextSku !== normalize_required_text(original.internal_sku)) {
    payload.internal_sku = nextSku;
  }

  const nextNameAr = normalize_required_text(values.canonical_name_ar);
  if (nextNameAr !== normalize_required_text(original.canonical_name_ar)) {
    payload.canonical_name_ar = nextNameAr;
  }

  const nextNameEn = normalize_optional_text(values.canonical_name_en);
  if (nextNameEn !== normalize_optional_text(original.canonical_name_en)) {
    payload.canonical_name_en = nextNameEn;
  }

  const nextCategory = normalize_optional_text(values.category);
  if (nextCategory !== normalize_optional_text(original.category)) {
    payload.category = nextCategory;
  }

  const nextActive = Boolean(values.is_active);
  if (nextActive !== original.is_active) {
    payload.is_active = nextActive;
  }

  return Object.keys(payload).length > 0 ? payload : null;
}

export interface CatalogMutationErrorMapping {
  readonly formError: string | null;
  readonly fieldErrors: Partial<Record<CatalogFormFieldName, string>>;
  readonly status: number | null;
}

const FIELD_LABELS_AR: Readonly<Record<CatalogFormFieldName, string>> = {
  internal_sku: "رمز الصنف الداخلي (SKU)",
  canonical_name_ar: "الاسم الموحّد (بالعربية)",
  canonical_name_en: "الاسم الموحّد (بالإنجليزية)",
  category: "التصنيف",
  is_active: "حالة التفعيل",
};

const FIELD_MAX_LENGTHS: Readonly<Partial<Record<CatalogFormFieldName, number>>> = {
  internal_sku: MAX_MENU_ITEM_SKU_LENGTH,
  canonical_name_ar: MAX_MENU_ITEM_NAME_LENGTH,
  canonical_name_en: MAX_MENU_ITEM_NAME_LENGTH,
  category: MAX_MENU_ITEM_CATEGORY_LENGTH,
};

function translate_field_validation_message_ar(
  field: CatalogFormFieldName,
  rawMessage: string,
): string {
  const label = FIELD_LABELS_AR[field];
  const lower = rawMessage.toLowerCase();

  if (lower.includes("control character")) {
    return `يحتوي حقل ${label} على محارف تحكم غير مسموح بها.`;
  }
  if (lower.includes("surrogate")) {
    return `يحتوي حقل ${label} على ترميز نصي غير صالح.`;
  }
  if (lower.includes("format character")) {
    return `يحتوي حقل ${label} على محارف تنسيق مخفية غير مسموح بها.`;
  }
  if (lower.includes("exceeds maximum") || lower.includes("at most")) {
    const maxLen = FIELD_MAX_LENGTHS[field];
    return maxLen
      ? `يجب ألا يتجاوز ${label} ${maxLen} حرفاً.`
      : `تجاوز حقل ${label} الحد الأقصى المسموح به.`;
  }
  if (
    lower.includes("non-empty") ||
    lower.includes("at least 1") ||
    lower.includes("cannot be null") ||
    lower.includes("field required")
  ) {
    return `حقل ${label} مطلوب ولا يمكن تركه فارغاً.`;
  }
  if (lower.includes("boolean")) {
    return `قيمة ${label} يجب أن تكون نشط أو غير نشط.`;
  }
  return `قيمة حقل ${label} غير صالحة. يرجى مراجعتها.`;
}

function extract_field_from_detail_string(detail: string): CatalogFormFieldName | null {
  for (const candidate of CATALOG_FORM_FIELD_SET) {
    const quotedSingle = `'${candidate}'`;
    const quotedDouble = `"${candidate}"`;
    if (
      detail.includes(quotedSingle) ||
      detail.includes(quotedDouble) ||
      new RegExp(`\\b${candidate}\\b`).test(detail)
    ) {
      return candidate as CatalogFormFieldName;
    }
  }
  return null;
}

/**
 * Maps catalog create/update API errors into safe Arabic field-level and form-level messages.
 * Supports BOTH:
 * - Live FastAPI structured 422 responses (`validationIssues[]`)
 * - MockApiClient / domain string `detail` responses (`validationIssues: []`)
 */
export function map_catalog_mutation_error(error: unknown): CatalogMutationErrorMapping {
  if (!is_api_error(error)) {
    return {
      formError: "حدث خطأ غير متوقع أثناء حفظ بيانات الصنف. يرجى إعادة المحاولة.",
      fieldErrors: {},
      status: null,
    };
  }

  if (error.status === 409) {
    return {
      formError: null,
      fieldErrors: {
        internal_sku: "رمز الصنف الداخلي (SKU) مستخدم بالفعل لصنف آخر في مطعمك.",
      },
      status: 409,
    };
  }

  if (error.status === 403) {
    return {
      formError:
        "ليست لديك صلاحية لتنفيذ عمليات الإنشاء أو التعديل على أصناف الكتالوج (مقصورة على مدير المطعم).",
      fieldErrors: {},
      status: 403,
    };
  }

  if (error.status === 404) {
    return {
      formError: "الصنف المطلوب غير موجود أو لم يعد ضمن نطاق مطعمك الحالي.",
      fieldErrors: {},
      status: 404,
    };
  }

  if (error.status === 422) {
    const fieldErrors: Partial<Record<CatalogFormFieldName, string>> = {};

    // 1. Live FastAPI structured validation errors (`validationIssues[]`)
    if (error.validationIssues.length > 0) {
      let hasUnmappedIssue = false;
      for (const issue of error.validationIssues) {
        const lastPart = issue.location[issue.location.length - 1];
        if (typeof lastPart === "string" && CATALOG_FORM_FIELD_SET.has(lastPart)) {
          const field = lastPart as CatalogFormFieldName;
          if (!fieldErrors[field]) {
            fieldErrors[field] = translate_field_validation_message_ar(field, issue.message);
          }
        } else {
          hasUnmappedIssue = true;
        }
      }

      if (Object.keys(fieldErrors).length > 0) {
        return {
          formError: hasUnmappedIssue
            ? "يرجى مراجعة الحقول المدخلة والتأكد من مطابقتها لشروط الكتالوج."
            : null,
          fieldErrors,
          status: 422,
        };
      }
    }

    // 2. MockApiClient / domain string `detail` fallback
    if (error.detail) {
      const lowerDetail = error.detail.toLowerCase();
      if (lowerDetail.includes("cannot be empty") || lowerDetail.includes("at least one")) {
        return {
          formError: "لم يتم إجراء أي تعديل على بيانات الصنف لحفظه.",
          fieldErrors: {},
          status: 422,
        };
      }
      const matchedField = extract_field_from_detail_string(error.detail);
      if (matchedField) {
        return {
          formError: null,
          fieldErrors: {
            [matchedField]: translate_field_validation_message_ar(matchedField, error.detail),
          },
          status: 422,
        };
      }
    }

    return {
      formError: "يرجى مراجعة الحقول المدخلة والتأكد من مطابقتها لشروط الكتالوج.",
      fieldErrors: {},
      status: 422,
    };
  }

  return {
    formError: error.userMessageAr,
    fieldErrors: {},
    status: error.status,
  };
}
