const EXPLICIT_TIMEZONE_PATTERN = /(?:[Zz]|[+-]\d{2}:\d{2})$/;

export const DEFAULT_LOCALE_YE = "ar-YE-u-nu-latn";
export const DEFAULT_TIMEZONE_YE = "Asia/Aden";

export function has_explicit_timezone_offset(isoDatetime: string): boolean {
  const trimmed = isoDatetime.trim();
  if (!EXPLICIT_TIMEZONE_PATTERN.test(trimmed)) {
    return false;
  }
  return !Number.isNaN(Date.parse(trimmed));
}

export interface DateRangeValidationResult {
  readonly valid: boolean;
  readonly errorCode?: "NAIVE_DATETIME" | "REVERSED_RANGE";
}

export function validate_timezone_date_range(
  fromIso: string | null | undefined,
  toIso: string | null | undefined,
): DateRangeValidationResult {
  if (fromIso && !has_explicit_timezone_offset(fromIso)) {
    return { valid: false, errorCode: "NAIVE_DATETIME" };
  }

  if (toIso && !has_explicit_timezone_offset(toIso)) {
    return { valid: false, errorCode: "NAIVE_DATETIME" };
  }

  if (fromIso && toIso) {
    const fromMs = Date.parse(fromIso);
    const toMs = Date.parse(toIso);
    if (fromMs > toMs) {
      return { valid: false, errorCode: "REVERSED_RANGE" };
    }
  }

  return { valid: true };
}

export interface FormatDatetimeOptions {
  readonly timeZone?: string;
  readonly emptyPlaceholder?: string;
}

/**
 * Formats ISO-8601 TIMESTAMPTZ strings using `ar-YE-u-nu-latn` (fixed Latin digits)
 * and `Asia/Aden` (UTC+3) by default for Yemen operations.
 */
export function format_datetime_ar(
  isoDatetime: string | null | undefined,
  options: FormatDatetimeOptions = {},
): string {
  const { timeZone = DEFAULT_TIMEZONE_YE, emptyPlaceholder = "—" } = options;

  if (!isoDatetime) {
    return emptyPlaceholder;
  }

  const parsedMs = Date.parse(isoDatetime);
  if (Number.isNaN(parsedMs)) {
    return emptyPlaceholder;
  }

  const formatter = new Intl.DateTimeFormat(DEFAULT_LOCALE_YE, {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone,
  });

  return formatter.format(new Date(parsedMs));
}

export function format_time_only_ar(
  isoDatetime: string | null | undefined,
  options: FormatDatetimeOptions = {},
): string {
  const { timeZone = DEFAULT_TIMEZONE_YE, emptyPlaceholder = "—" } = options;

  if (!isoDatetime) {
    return emptyPlaceholder;
  }

  const parsedMs = Date.parse(isoDatetime);
  if (Number.isNaN(parsedMs)) {
    return emptyPlaceholder;
  }

  const formatter = new Intl.DateTimeFormat(DEFAULT_LOCALE_YE, {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone,
  });

  return formatter.format(new Date(parsedMs));
}

/** Time only for today's orders; older orders also show their date. */
export function format_queue_time(isoDatetime: string, now: Date = new Date()): string {
  const placed = new Date(isoDatetime);
  if (Number.isNaN(placed.getTime())) return "—";
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: DEFAULT_TIMEZONE_YE });
  const time = format_time_only_ar(isoDatetime);
  if (day.format(placed) === day.format(now)) return time;
  const date = new Intl.DateTimeFormat(DEFAULT_LOCALE_YE, {
    day: "numeric",
    month: "long",
    timeZone: DEFAULT_TIMEZONE_YE,
  }).format(placed);
  return `${date} ${time}`;
}
