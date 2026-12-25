import { z } from "zod";
import { is_api_error } from "@/api/api_error";
import type {
  PartnerMappingCreateRequest,
  PartnerMappingDTO,
  PartnerMappingUpdateRequest,
} from "@/api/api_types";
import { MAX_EXTERNAL_STORE_ID_LENGTH } from "@/features/catalog/partner_mapping_filters";
import {
  count_unicode_code_points,
  find_prohibited_char_kind,
  has_non_whitespace_c0_or_del,
  is_permitted_catalog_whitespace,
  is_valid_uuid as is_valid_catalog_uuid,
  normalize_uuid as normalize_catalog_uuid,
  trim_python_whitespace,
} from "@/lib/text_validation";

export const MAX_EXTERNAL_ITEM_ID_LENGTH = 128;
export const MAX_RAW_ITEM_NAME_INPUT_LENGTH = 1024;
export const MAX_NORMALIZED_NAME_KEY_LENGTH = 255;

export type PartnerMappingFormFieldName =
  | "integration_id"
  | "external_store_id"
  | "menu_item_id"
  | "match_method"
  | "external_item_id"
  | "raw_item_name"
  | "is_active";

export type PartnerMappingMutationOperation = "create" | "update" | "toggle";

const PARTNER_MAPPING_FIELD_SET = new Set<string>([
  "integration_id",
  "external_store_id",
  "menu_item_id",
  "match_method",
  "external_item_id",
  "raw_item_name",
  "is_active",
]);

function validate_opaque_identifier(
  raw: string,
  options: {
    readonly fieldLabelAr: string;
    readonly maxLength: number;
  },
): string | null {
  const nfc = raw.normalize("NFC");
  if (has_non_whitespace_c0_or_del(nfc)) {
    return `يحتوي حقل ${options.fieldLabelAr} على محارف تحكم غير مسموح بها.`;
  }

  const cleaned = trim_python_whitespace(nfc);
  if (!cleaned) {
    return `يرجى إدخال ${options.fieldLabelAr}.`;
  }

  const prohibited = find_prohibited_char_kind(cleaned, false);
  if (prohibited === "control") {
    return `يحتوي حقل ${options.fieldLabelAr} على محارف تحكم غير مسموح بها.`;
  }
  if (prohibited === "surrogate") {
    return `يحتوي حقل ${options.fieldLabelAr} على ترميز نصي غير صالح.`;
  }
  if (prohibited === "format") {
    return `يحتوي حقل ${options.fieldLabelAr} على محارف تنسيق مخفية غير مسموح بها.`;
  }

  if (count_unicode_code_points(cleaned) > options.maxLength) {
    return `يجب ألا يتجاوز ${options.fieldLabelAr} ${options.maxLength} حرفاً.`;
  }

  return null;
}

/**
 * Validates `raw_item_name` client-side against Backend `OAD-01 §3.1.أ` structural bounds
 * WITHOUT performing Arabic fuzzy normalization and WITHOUT mutating the submitted value.
 * The raw text is sent verbatim to Backend, which remains the sole authority for computing
 * `normalized_name_key`.
 */
function validate_raw_item_name(raw: string): string | null {
  if (count_unicode_code_points(raw) > MAX_RAW_ITEM_NAME_INPUT_LENGTH) {
    return `يجب ألا يتجاوز اسم الصنف لدى الشريك ${MAX_RAW_ITEM_NAME_INPUT_LENGTH} حرفاً.`;
  }

  const nfc = raw.normalize("NFC");
  let normalizedSpaces = "";
  for (let i = 0; i < nfc.length; ) {
    const cp = nfc.codePointAt(i)!;
    if (cp >= 0xd800 && cp <= 0xdfff) {
      return "يحتوي حقل اسم الصنف لدى الشريك على ترميز نصي غير صالح.";
    }
    const ch = String.fromCodePoint(cp);
    i += cp > 0xffff ? 2 : 1;
    normalizedSpaces += is_permitted_catalog_whitespace(ch) ? " " : ch;
  }

  const collapsed = normalizedSpaces.replace(/ +/g, " ").replace(/^ +| +$/g, "");
  if (!collapsed) {
    return "يرجى إدخال اسم الصنف لدى الشريك.";
  }

  const prohibited = find_prohibited_char_kind(collapsed, true);
  if (prohibited === "control") {
    return "يحتوي حقل اسم الصنف لدى الشريك على محارف تحكم غير مسموح بها.";
  }
  if (prohibited === "surrogate") {
    return "يحتوي حقل اسم الصنف لدى الشريك على ترميز نصي غير صالح.";
  }
  if (prohibited === "format") {
    return "يحتوي حقل اسم الصنف لدى الشريك على محارف تنسيق مخفية غير مسموح بها.";
  }

  if (count_unicode_code_points(collapsed) > MAX_NORMALIZED_NAME_KEY_LENGTH) {
    return `يجب ألا يتجاوز اسم الصنف بعد إزالة المسافات الزائدة ${MAX_NORMALIZED_NAME_KEY_LENGTH} حرفاً.`;
  }

  return null;
}

/**
 * Form validation schema for creating a partner item mapping (`POST /api/v1/catalog/mappings`).
 * - Strict object (`extra="forbid"`): rejects any disallowed keys (e.g. `normalized_name_key`, `tenant_id`).
 * - Enforces `match_method` coupling:
 *   * `EXTERNAL_ID` -> requires valid `external_item_id` (preserves leading zeros & case).
 *   * `NORMALIZED_NAME` -> requires valid `raw_item_name` (NO Arabic fuzzy normalization).
 */
export const partner_mapping_create_form_schema = z
  .object({
    integration_id: z.string(),
    external_store_id: z.string(),
    menu_item_id: z.string(),
    match_method: z.enum(["EXTERNAL_ID", "NORMALIZED_NAME"]),
    external_item_id: z.string(),
    raw_item_name: z.string(),
    is_active: z.boolean(),
  })
  .strict()
  .superRefine((values, ctx) => {
    if (!is_valid_catalog_uuid(values.integration_id)) {
      ctx.addIssue({
        code: "custom",
        path: ["integration_id"],
        message: "يرجى اختيار تكامل ومتجر موثوق صالحين.",
      });
    }

    const storeError = validate_opaque_identifier(values.external_store_id, {
      fieldLabelAr: "معرّف المتجر الموثوق",
      maxLength: MAX_EXTERNAL_STORE_ID_LENGTH,
    });
    if (storeError) {
      ctx.addIssue({
        code: "custom",
        path: ["external_store_id"],
        message: storeError,
      });
    }

    if (!is_valid_catalog_uuid(values.menu_item_id)) {
      ctx.addIssue({
        code: "custom",
        path: ["menu_item_id"],
        message: "يرجى اختيار صنف الكتالوج الموحد المستهدف.",
      });
    }

    if (values.match_method === "EXTERNAL_ID") {
      const extIdError = validate_opaque_identifier(values.external_item_id, {
        fieldLabelAr: "معرّف الصنف الخارجي",
        maxLength: MAX_EXTERNAL_ITEM_ID_LENGTH,
      });
      if (extIdError) {
        ctx.addIssue({
          code: "custom",
          path: ["external_item_id"],
          message: extIdError,
        });
      }
    } else {
      const rawNameError = validate_raw_item_name(values.raw_item_name);
      if (rawNameError) {
        ctx.addIssue({
          code: "custom",
          path: ["raw_item_name"],
          message: rawNameError,
        });
      }
    }
  });

export type PartnerMappingCreateFormValues = z.infer<typeof partner_mapping_create_form_schema>;

export const DEFAULT_PARTNER_MAPPING_CREATE_VALUES: PartnerMappingCreateFormValues = {
  integration_id: "",
  external_store_id: "",
  menu_item_id: "",
  match_method: "EXTERNAL_ID",
  external_item_id: "",
  raw_item_name: "",
  is_active: true,
};

/**
 * Strict wire-payload schema for `POST /api/v1/catalog/mappings` matching
 * `PartnerMappingCreateRequest` (`extra="forbid"` + exact `match_method` mutual exclusion).
 */
export const partner_mapping_create_payload_schema = z
  .object({
    integration_id: z.string().refine((v) => is_valid_catalog_uuid(v), {
      message: "معرّف التكامل غير صالح.",
    }),
    external_store_id: z.string().superRefine((val, ctx) => {
      const error = validate_opaque_identifier(val, {
        fieldLabelAr: "معرّف المتجر الموثوق",
        maxLength: MAX_EXTERNAL_STORE_ID_LENGTH,
      });
      if (error) {
        ctx.addIssue({ code: "custom", message: error });
      }
    }),
    menu_item_id: z.string().refine((v) => is_valid_catalog_uuid(v), {
      message: "معرّف الصنف الموحد غير صالح.",
    }),
    match_method: z.enum(["EXTERNAL_ID", "NORMALIZED_NAME"]),
    external_item_id: z.string().nullable().optional(),
    raw_item_name: z.string().nullable().optional(),
    is_active: z.boolean(),
  })
  .strict()
  .superRefine((payload, ctx) => {
    if (payload.match_method === "EXTERNAL_ID") {
      if (payload.external_item_id === null || payload.external_item_id === undefined) {
        ctx.addIssue({
          code: "custom",
          path: ["external_item_id"],
          message: "يرجى إدخال معرّف الصنف الخارجي.",
        });
      } else {
        const err = validate_opaque_identifier(payload.external_item_id, {
          fieldLabelAr: "معرّف الصنف الخارجي",
          maxLength: MAX_EXTERNAL_ITEM_ID_LENGTH,
        });
        if (err) {
          ctx.addIssue({ code: "custom", path: ["external_item_id"], message: err });
        }
      }
      if (payload.raw_item_name !== null && payload.raw_item_name !== undefined) {
        ctx.addIssue({
          code: "custom",
          path: ["raw_item_name"],
          message: "لا يُسمح بإرسال اسم الصنف الخام عند اختيار المطابقة بالمعرّف الخارجي.",
        });
      }
    } else {
      if (payload.raw_item_name === null || payload.raw_item_name === undefined) {
        ctx.addIssue({
          code: "custom",
          path: ["raw_item_name"],
          message: "يرجى إدخال اسم الصنف لدى الشريك.",
        });
      } else {
        const err = validate_raw_item_name(payload.raw_item_name);
        if (err) {
          ctx.addIssue({ code: "custom", path: ["raw_item_name"], message: err });
        }
      }
      if (payload.external_item_id !== null && payload.external_item_id !== undefined) {
        ctx.addIssue({
          code: "custom",
          path: ["external_item_id"],
          message: "لا يُسمح بإرسال المعرّف الخارجي عند اختيار المطابقة بالاسم المطبّع.",
        });
      }
    }
  });

/**
 * Form validation schema for editing an existing partner mapping (`PATCH /api/v1/catalog/mappings/{id}`).
 * Covers strictly the 2 updatable columns granted in Migration 005 (`menu_item_id`, `is_active`).
 */
export const partner_mapping_edit_form_schema = z
  .object({
    menu_item_id: z.string().refine((v) => is_valid_catalog_uuid(v), {
      message: "يرجى اختيار صنف الكتالوج الموحد المستهدف.",
    }),
    is_active: z.boolean(),
  })
  .strict();

export type PartnerMappingEditFormValues = z.infer<typeof partner_mapping_edit_form_schema>;

/**
 * Strict wire-payload schema for `PATCH /api/v1/catalog/mappings/{id}` (`Option A`).
 * - Rejects empty `{}` payloads.
 * - Rejects explicit `null` on both non-nullable fields (`menu_item_id`, `is_active`).
 * - Rejects any immutable scope/identity or extra field (`strict()`).
 */
export const partner_mapping_update_payload_schema = z
  .object({
    menu_item_id: z
      .string()
      .refine((v) => is_valid_catalog_uuid(v), {
        message: "معرّف الصنف الموحد غير صالح.",
      })
      .optional(),
    is_active: z.boolean().optional(),
  })
  .strict()
  .refine((data) => data.menu_item_id !== undefined || data.is_active !== undefined, {
    message: "لم يتم إجراء أي تعديل على بيانات الربط لحفظه.",
  });

export function partner_mapping_to_edit_values(
  mapping: PartnerMappingDTO,
): PartnerMappingEditFormValues {
  return {
    menu_item_id: mapping.menu_item_id,
    is_active: mapping.is_active,
  };
}

/**
 * Builds a strict `PartnerMappingCreateRequest` allowlist payload (7 fields, zero extra keys).
 * - `EXTERNAL_ID`: preserves leading zeros, case, punctuation, and internal whitespace verbatim;
 *   sets `raw_item_name: null`.
 * - `NORMALIZED_NAME`: sends `raw_item_name` verbatim WITHOUT Arabic fuzzy normalization so
 *   Backend computes `normalized_name_key` via `OAD-01`; sets `external_item_id: null`.
 */
export function build_partner_mapping_create_payload(
  values: PartnerMappingCreateFormValues,
): PartnerMappingCreateRequest {
  const base = {
    integration_id: normalize_catalog_uuid(values.integration_id),
    external_store_id: trim_python_whitespace(values.external_store_id.normalize("NFC")),
    menu_item_id: normalize_catalog_uuid(values.menu_item_id),
    match_method: values.match_method,
    is_active: Boolean(values.is_active),
  };

  if (values.match_method === "EXTERNAL_ID") {
    return {
      ...base,
      external_item_id: trim_python_whitespace(values.external_item_id.normalize("NFC")),
      raw_item_name: null,
    };
  }

  return {
    ...base,
    external_item_id: null,
    raw_item_name: values.raw_item_name,
  };
}

/**
 * Builds a diff-only `PartnerMappingUpdateRequest` strictly over `{ menu_item_id?, is_active? }`.
 * - Never emits `null` or `undefined` keys.
 * - Returns `null` when zero fields changed so empty `{}` PATCH bodies are never sent.
 * - Preserves deactivation-only payloads (`{ is_active: false }`) when `menu_item_id` is unchanged
 *   (case-insensitive UUID comparison) so deactivation remains allowed on inactive stores/branches.
 */
export function build_partner_mapping_update_payload(
  original: PartnerMappingDTO,
  values: PartnerMappingEditFormValues,
): PartnerMappingUpdateRequest | null {
  const payload: PartnerMappingUpdateRequest = {};

  const nextMenuItemId = normalize_catalog_uuid(values.menu_item_id);
  if (nextMenuItemId !== normalize_catalog_uuid(original.menu_item_id)) {
    payload.menu_item_id = nextMenuItemId;
  }

  const nextActive = Boolean(values.is_active);
  if (nextActive !== original.is_active) {
    payload.is_active = nextActive;
  }

  return Object.keys(payload).length > 0 ? payload : null;
}

export interface PartnerMappingErrorMapping {
  readonly formError: string | null;
  readonly fieldErrors: Partial<Record<PartnerMappingFormFieldName, string>>;
  readonly status: number | null;
}

const FIELD_LABELS_AR: Readonly<Record<PartnerMappingFormFieldName, string>> = {
  integration_id: "التكامل",
  external_store_id: "معرّف المتجر الموثوق",
  menu_item_id: "الصنف الموحد",
  match_method: "طريقة المطابقة",
  external_item_id: "معرّف الصنف الخارجي",
  raw_item_name: "اسم الصنف لدى الشريك",
  is_active: "حالة التفعيل",
};

const FIELD_MAX_LENGTHS: Readonly<Partial<Record<PartnerMappingFormFieldName, number>>> = {
  external_store_id: MAX_EXTERNAL_STORE_ID_LENGTH,
  external_item_id: MAX_EXTERNAL_ITEM_ID_LENGTH,
  raw_item_name: MAX_RAW_ITEM_NAME_INPUT_LENGTH,
};

function translate_mapping_validation_message_ar(
  field: PartnerMappingFormFieldName,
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
    if (field === "raw_item_name" && lower.includes("255")) {
      return `يجب ألا يتجاوز اسم الصنف المطبّع ${MAX_NORMALIZED_NAME_KEY_LENGTH} حرفاً.`;
    }
    const maxLen = FIELD_MAX_LENGTHS[field];
    return maxLen
      ? `يجب ألا يتجاوز ${label} ${maxLen} حرفاً.`
      : `تجاوز حقل ${label} الحد الأقصى المسموح به.`;
  }
  if (lower.includes("uuid")) {
    return `معرّف ${label} غير صالح.`;
  }
  if (
    lower.includes("non-empty") ||
    lower.includes("cannot be empty") ||
    lower.includes("is required") ||
    lower.includes("cannot be null") ||
    lower.includes("field required")
  ) {
    return `حقل ${label} مطلوب ولا يمكن تركه فارغاً.`;
  }
  if (lower.includes("must be null") || lower.includes("forbids")) {
    return `حقل ${label} غير متوافق مع طريقة المطابقة المختارة.`;
  }
  if (lower.includes("boolean")) {
    return `قيمة ${label} يجب أن تكون نشط أو غير نشط.`;
  }
  return `قيمة حقل ${label} غير صالحة. يرجى مراجعتها.`;
}

function extract_mapping_field_from_detail(detail: string): PartnerMappingFormFieldName | null {
  for (const candidate of PARTNER_MAPPING_FIELD_SET) {
    if (
      detail.includes(`'${candidate}'`) ||
      detail.includes(`"${candidate}"`) ||
      new RegExp(`\\b${candidate}\\b`).test(detail)
    ) {
      return candidate as PartnerMappingFormFieldName;
    }
  }
  const lower = detail.toLowerCase();
  if (lower.includes("external item id")) {
    return "external_item_id";
  }
  if (lower.includes("catalog item name") || lower.includes("normalized catalog item name")) {
    return "raw_item_name";
  }
  return null;
}

/**
 * Maps partner mapping mutation errors into safe Arabic field-level and form-level messages.
 *
 * CRITICAL CONTRACT RULE:
 * - NEVER parses `error.detail` text on HTTP `409 Conflict` to guess the conflict reason.
 *   Returns a neutral, contract-accurate Arabic message keyed strictly on `status === 409`
 *   and `operation` (`create` vs `update`/`toggle`).
 * - Supports BOTH Live FastAPI structured `422` (`validationIssues[]`) and Mock/domain string `detail`.
 */
export function map_partner_mapping_error(
  error: unknown,
  operation: PartnerMappingMutationOperation = "create",
): PartnerMappingErrorMapping {
  if (!is_api_error(error)) {
    return {
      formError: "حدث خطأ غير متوقع أثناء حفظ ربط الصنف. يرجى إعادة المحاولة.",
      fieldErrors: {},
      status: null,
    };
  }

  if (error.status === 409) {
    const formError =
      operation === "create"
        ? "تعذّر إنشاء الربط (تعارض 409): قد يوجد ربط مسجّل مسبقاً لنفس المتجر ومفتاح الصنف (بما في ذلك الروابط غير النشطة وفق سياسة Option A — يرجى تعديله أو إعادة تفعيله عبر التحديث بدلاً من إنشاء ربط جديد)، أو أن المتجر الموثوق أو الفرع المرتبط به غير نشط حالياً."
        : "تعذّر حفظ التعديل أو إعادة التفعيل (تعارض 409): يتطلب تغيير الصنف الموحد أو إعادة تفعيل الربط أن يكون كلّ من المتجر الموثوق والفرع المرتبط به نشطين، بينما يظل إيقاف الربط فقط متاحاً.";
    return {
      formError,
      fieldErrors: {},
      status: 409,
    };
  }

  if (error.status === 403) {
    return {
      formError:
        "ليست لديك صلاحية لتنفيذ عمليات إنشاء أو تعديل روابط الشركاء (مقصورة على مدير المطعم).",
      fieldErrors: {},
      status: 403,
    };
  }

  if (error.status === 404) {
    const formError =
      operation === "create"
        ? "المتجر الموثوق أو الصنف الموحد المحدد غير موجود ضمن نطاق مطعمك الحالي."
        : "الربط المطلوب أو الصنف الموحد المستهدف غير موجود ضمن نطاق مطعمك الحالي.";
    return {
      formError,
      fieldErrors: {},
      status: 404,
    };
  }

  if (error.status === 422) {
    const fieldErrors: Partial<Record<PartnerMappingFormFieldName, string>> = {};

    // 1. Live FastAPI structured validation errors (`validationIssues[]`)
    if (error.validationIssues.length > 0) {
      let hasUnmappedIssue = false;
      for (const issue of error.validationIssues) {
        const lastPart = issue.location[issue.location.length - 1];
        if (typeof lastPart === "string" && PARTNER_MAPPING_FIELD_SET.has(lastPart)) {
          const field = lastPart as PartnerMappingFormFieldName;
          if (!fieldErrors[field]) {
            fieldErrors[field] = translate_mapping_validation_message_ar(field, issue.message);
          }
        } else {
          hasUnmappedIssue = true;
        }
      }

      if (Object.keys(fieldErrors).length > 0) {
        return {
          formError: hasUnmappedIssue
            ? "يرجى مراجعة الحقول المدخلة والتأكد من مطابقتها لشروط ربط أصناف الشركاء."
            : null,
          fieldErrors,
          status: 422,
        };
      }
    }

    // 2. MockApiClient / domain string `detail` fallback
    if (error.detail) {
      const lowerDetail = error.detail.toLowerCase();
      if (
        lowerDetail.includes("update payload cannot be empty") ||
        lowerDetail.includes("at least one")
      ) {
        return {
          formError: "لم يتم إجراء أي تعديل على بيانات الربط لحفظه.",
          fieldErrors: {},
          status: 422,
        };
      }
      const matchedField = extract_mapping_field_from_detail(error.detail);
      if (matchedField) {
        return {
          formError: null,
          fieldErrors: {
            [matchedField]: translate_mapping_validation_message_ar(matchedField, error.detail),
          },
          status: 422,
        };
      }
    }

    return {
      formError: "يرجى مراجعة الحقول المدخلة والتأكد من مطابقتها لشروط ربط أصناف الشركاء.",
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
