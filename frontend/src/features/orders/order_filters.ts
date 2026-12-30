import type {
  CanonicalOrderStatus,
  OrdersListQuery,
  OrdersSortBy,
  OrdersSortOrder,
} from "@/api/api_types";
import { parse_optional_boolean, parse_positive_int } from "@/lib/filter_utils";
import { has_explicit_timezone_offset, validate_timezone_date_range } from "@/lib/format_datetime";
import {
  is_valid_uuid,
  slice_unicode_code_points,
  trim_python_whitespace,
} from "@/lib/text_validation";

export { is_valid_uuid };

const CANONICAL_STATUS_SET = new Set<string>([
  "NEW",
  "PENDING_CONFIRMATION",
  "PREPARING",
  "READY",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
  "CANCELLED",
]);

const VALID_SORT_BY = new Set<string>(["placed_at", "updated_at", "total_amount"]);
const VALID_SORT_ORDER = new Set<string>(["desc", "asc"]);

export const DEFAULT_ORDERS_PAGE = 1;
export const DEFAULT_ORDERS_PAGE_SIZE = 20;
export const DEFAULT_ORDERS_SORT_BY: OrdersSortBy = "placed_at";
export const DEFAULT_ORDERS_SORT_ORDER: OrdersSortOrder = "desc";
export const MAX_ORDERS_SEARCH_LENGTH = 128;

export interface OrdersFilterState {
  readonly page: number;
  readonly page_size: number;
  readonly status: readonly CanonicalOrderStatus[];
  readonly branch_id: string | null;
  readonly source_code: string | null;
  readonly source_id: string | null;
  readonly search: string;
  readonly placed_from: string | null;
  readonly placed_to: string | null;
  readonly has_quality_warning: boolean | null;
  readonly status_conflict: boolean | null;
  readonly sort_by: OrdersSortBy;
  readonly sort_order: OrdersSortOrder;
}

export const DEFAULT_ORDERS_FILTER_STATE: OrdersFilterState = {
  page: DEFAULT_ORDERS_PAGE,
  page_size: DEFAULT_ORDERS_PAGE_SIZE,
  status: [],
  branch_id: null,
  source_code: null,
  source_id: null,
  search: "",
  placed_from: null,
  placed_to: null,
  has_quality_warning: null,
  status_conflict: null,
  sort_by: DEFAULT_ORDERS_SORT_BY,
  sort_order: DEFAULT_ORDERS_SORT_ORDER,
};

/**
 * Domain-specific filter sanitizer for `GET /api/v1/orders` (`search` against `external_order_id`):
 * matches Backend `OrderListFilterParams._val_search` (`backend/app/schemas/order.py:547-562`):
 * strips NUL bytes, trims Python-compatible boundary whitespace (without removing `U+FEFF` BOM),
 * caps by Unicode code points (`128`), and intentionally does NOT apply NFC mutation.
 */
function sanitize_orders_search_filter(raw: string): string {
  const withoutNul = raw.replace(/\0/g, "");
  const trimmed = trim_python_whitespace(withoutNul);
  return trim_python_whitespace(slice_unicode_code_points(trimmed, MAX_ORDERS_SEARCH_LENGTH));
}

/**
 * Parses URLSearchParams into a strict contract-aligned `OrdersFilterState`.
 * - Reads repeated `status` params ONLY (ignores CSV values).
 * - Preserves `branch_id` from URL so Backend-enforced 403/422 errors are surfaced cleanly.
 * - Drops mutually exclusive `source_id` if `source_code` is also present in URL.
 */
export function parse_orders_search_params(searchParams: URLSearchParams): OrdersFilterState {
  const page = parse_positive_int(searchParams.get("page"), DEFAULT_ORDERS_PAGE);
  const page_size = parse_positive_int(
    searchParams.get("page_size"),
    DEFAULT_ORDERS_PAGE_SIZE,
    100,
  );

  const rawStatuses = searchParams.getAll("status");
  const seenStatuses = new Set<CanonicalOrderStatus>();
  const status: CanonicalOrderStatus[] = [];
  for (const item of rawStatuses) {
    const trimmed = item.trim();
    if (CANONICAL_STATUS_SET.has(trimmed)) {
      const canonical = trimmed as CanonicalOrderStatus;
      if (!seenStatuses.has(canonical)) {
        seenStatuses.add(canonical);
        status.push(canonical);
      }
    }
  }

  const branchIdRaw = searchParams.get("branch_id")?.trim() || null;
  const sourceCodeRaw = searchParams.get("source_code")?.trim() || null;
  const sourceIdRaw = sourceCodeRaw ? null : searchParams.get("source_id")?.trim() || null;
  const search = sanitize_orders_search_filter(searchParams.get("search") ?? "");

  const placedFromRaw = searchParams.get("placed_from")?.trim() || null;
  const placedToRaw = searchParams.get("placed_to")?.trim() || null;
  const placed_from =
    placedFromRaw && has_explicit_timezone_offset(placedFromRaw) ? placedFromRaw : null;
  const placed_to =
    placedToRaw && has_explicit_timezone_offset(placedToRaw) ? placedToRaw : null;

  const has_quality_warning = parse_optional_boolean(searchParams.get("has_quality_warning"));
  const status_conflict = parse_optional_boolean(searchParams.get("status_conflict"));

  const sortByRaw = searchParams.get("sort_by")?.trim() ?? "";
  const sort_by: OrdersSortBy = VALID_SORT_BY.has(sortByRaw)
    ? (sortByRaw as OrdersSortBy)
    : DEFAULT_ORDERS_SORT_BY;

  const sortOrderRaw = searchParams.get("sort_order")?.trim() ?? "";
  const sort_order: OrdersSortOrder = VALID_SORT_ORDER.has(sortOrderRaw)
    ? (sortOrderRaw as OrdersSortOrder)
    : DEFAULT_ORDERS_SORT_ORDER;

  return {
    page,
    page_size,
    status,
    branch_id: branchIdRaw,
    source_code: sourceCodeRaw,
    source_id: sourceIdRaw,
    search,
    placed_from,
    placed_to,
    has_quality_warning,
    status_conflict,
    sort_by,
    sort_order,
  };
}

/**
 * Serializes `OrdersFilterState` back to `URLSearchParams`, emitting repeated
 * `status` parameters and omitting default/empty values to keep URLs clean.
 */
export function serialize_orders_filter_state(state: OrdersFilterState): URLSearchParams {
  const params = new URLSearchParams();

  if (state.page > DEFAULT_ORDERS_PAGE) {
    params.set("page", String(state.page));
  }
  if (state.page_size !== DEFAULT_ORDERS_PAGE_SIZE) {
    params.set("page_size", String(state.page_size));
  }
  for (const s of state.status) {
    params.append("status", s);
  }
  if (state.branch_id) {
    params.set("branch_id", state.branch_id);
  }
  if (state.source_code) {
    params.set("source_code", state.source_code);
  } else if (state.source_id) {
    params.set("source_id", state.source_id);
  }
  const trimmedSearch = sanitize_orders_search_filter(state.search);
  if (trimmedSearch !== "") {
    params.set("search", trimmedSearch);
  }
  if (state.placed_from) {
    params.set("placed_from", state.placed_from);
  }
  if (state.placed_to) {
    params.set("placed_to", state.placed_to);
  }
  if (state.has_quality_warning !== null) {
    params.set("has_quality_warning", String(state.has_quality_warning));
  }
  if (state.status_conflict !== null) {
    params.set("status_conflict", String(state.status_conflict));
  }
  if (state.sort_by !== DEFAULT_ORDERS_SORT_BY) {
    params.set("sort_by", state.sort_by);
  }
  if (state.sort_order !== DEFAULT_ORDERS_SORT_ORDER) {
    params.set("sort_order", state.sort_order);
  }

  return params;
}

/**
 * Maps UI filter state strictly to OpenAPI `OrdersListQuery` parameters.
 * Guarantees `source_code` and `source_id` are never sent together.
 */
export function to_orders_api_query(state: OrdersFilterState): OrdersListQuery {
  const trimmedSearch = sanitize_orders_search_filter(state.search);
  return {
    page: state.page,
    page_size: state.page_size,
    ...(state.status.length > 0 ? { status: [...state.status] } : {}),
    ...(state.branch_id ? { branch_id: state.branch_id } : {}),
    ...(state.source_code
      ? { source_code: state.source_code }
      : state.source_id
        ? { source_id: state.source_id }
        : {}),
    ...(trimmedSearch !== "" ? { search: trimmedSearch } : {}),
    ...(state.placed_from ? { placed_from: state.placed_from } : {}),
    ...(state.placed_to ? { placed_to: state.placed_to } : {}),
    ...(state.has_quality_warning !== null
      ? { has_quality_warning: state.has_quality_warning }
      : {}),
    ...(state.status_conflict !== null ? { status_conflict: state.status_conflict } : {}),
    sort_by: state.sort_by,
    sort_order: state.sort_order,
  };
}

export function has_active_orders_filters(state: OrdersFilterState): boolean {
  return (
    state.status.length > 0 ||
    state.branch_id !== null ||
    state.source_code !== null ||
    state.source_id !== null ||
    sanitize_orders_search_filter(state.search) !== "" ||
    state.placed_from !== null ||
    state.placed_to !== null ||
    state.has_quality_warning !== null ||
    state.status_conflict !== null
  );
}

export function get_date_range_error_ar(
  placedFrom: string | null,
  placedTo: string | null,
): string | null {
  const result = validate_timezone_date_range(placedFrom, placedTo);
  if (result.valid) {
    return null;
  }
  if (result.errorCode === "REVERSED_RANGE") {
    return "تاريخ البداية (من) يجب أن يكون أقدم من أو مساوياً لتاريخ النهاية (إلى).";
  }
  return "صيغة التاريخ والوقت غير مكتملة (مطلوب إزاحة زمنية صريحة).";
}

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

/**
 * Converts a browser `<input type="datetime-local">` value (`YYYY-MM-DDTHH:mm` or `:ss`)
 * into a strict timezone-aware ISO 8601 TIMESTAMPTZ string (`YYYY-MM-DDTHH:mm:ss±HH:MM`)
 * required by Backend `GET /api/v1/orders` (`placed_from`, `placed_to`).
 *
 * - Strictly validates calendar days (including leap years) and clock bounds (`00..23`, `00..59`, `00..59`).
 * - Formats the resolved `localDate` wall-clock components paired with `-localDate.getTimezoneOffset()`
 *   so DST spring-forward gaps never emit a mismatched wall-clock/offset pair or invalid ISO string.
 */
export function local_datetime_input_to_iso_offset(value: string): string | null {
  const trimmed = value.trim();
  if (trimmed === "") {
    return null;
  }
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(trimmed);
  if (!match) {
    return null;
  }
  const year = Number.parseInt(match[1]!, 10);
  const month = Number.parseInt(match[2]!, 10);
  const day = Number.parseInt(match[3]!, 10);
  const hours = Number.parseInt(match[4]!, 10);
  const minutes = Number.parseInt(match[5]!, 10);
  const seconds = match[6] ? Number.parseInt(match[6], 10) : 0;

  if (
    month < 1 ||
    month > 12 ||
    hours < 0 ||
    hours > 23 ||
    minutes < 0 ||
    minutes > 59 ||
    seconds < 0 ||
    seconds > 59
  ) {
    return null;
  }

  const daysInMonth = new Date(Date.UTC(year, month, 0)).getUTCDate();
  if (day < 1 || day > daysInMonth) {
    return null;
  }

  const localDate = new Date(year, month - 1, day, hours, minutes, seconds);
  if (Number.isNaN(localDate.getTime())) {
    return null;
  }

  // Emit from resolved `localDate` fields so DST spring-forward adjustments stay
  // strictly aligned with `-localDate.getTimezoneOffset()` and preserve the instant.
  const resolvedYear = String(localDate.getFullYear()).padStart(4, "0");
  const resolvedMonth = pad2(localDate.getMonth() + 1);
  const resolvedDay = pad2(localDate.getDate());
  const resolvedHours = pad2(localDate.getHours());
  const resolvedMinutes = pad2(localDate.getMinutes());
  const resolvedSeconds = pad2(localDate.getSeconds());

  // JS getTimezoneOffset returns minutes BEHIND UTC (e.g. UTC+03:00 -> -180)
  const offsetMinutes = -localDate.getTimezoneOffset();
  const sign = offsetMinutes >= 0 ? "+" : "-";
  const absOffset = Math.abs(offsetMinutes);
  const offsetHours = pad2(Math.floor(absOffset / 60));
  const offsetMins = pad2(absOffset % 60);

  const iso = `${resolvedYear}-${resolvedMonth}-${resolvedDay}T${resolvedHours}:${resolvedMinutes}:${resolvedSeconds}${sign}${offsetHours}:${offsetMins}`;
  return has_explicit_timezone_offset(iso) ? iso : null;
}

/**
 * Converts an ISO 8601 TIMESTAMPTZ string into local `YYYY-MM-DDTHH:mm` format
 * for `<input type="datetime-local">` display.
 */
export function iso_offset_to_local_datetime_input(iso: string | null): string {
  if (!iso) {
    return "";
  }
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) {
    return "";
  }
  const date = new Date(ms);
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}T${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
}

export type DayPreset = "today" | "yesterday" | "last7";

export const DAY_PRESET_OPTIONS: readonly { readonly value: DayPreset; readonly labelAr: string }[] = [
  { value: "today", labelAr: "اليوم" },
  { value: "yesterday", labelAr: "أمس" },
  { value: "last7", labelAr: "آخر 7 أيام" },
];

/** Whole Sanaa days, as the placed_from / placed_to pair the API expects. */
export function day_preset_range(
  preset: DayPreset,
  now: Date = new Date(),
): Pick<OrdersFilterState, "placed_from" | "placed_to"> {
  const sanaaDay = (daysAgo: number) =>
    new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Aden" }).format(
      new Date(now.getTime() - daysAgo * 86_400_000),
    );
  if (preset === "today") return { placed_from: `${sanaaDay(0)}T00:00:00+03:00`, placed_to: null };
  if (preset === "last7") return { placed_from: `${sanaaDay(6)}T00:00:00+03:00`, placed_to: null };
  return {
    placed_from: `${sanaaDay(1)}T00:00:00+03:00`,
    placed_to: `${sanaaDay(1)}T23:59:59+03:00`,
  };
}

export function active_day_preset(
  filters: Pick<OrdersFilterState, "placed_from" | "placed_to">,
  now: Date = new Date(),
): DayPreset | null {
  const match = DAY_PRESET_OPTIONS.find(({ value }) => {
    const range = day_preset_range(value, now);
    return range.placed_from === filters.placed_from && range.placed_to === filters.placed_to;
  });
  return match?.value ?? null;
}
