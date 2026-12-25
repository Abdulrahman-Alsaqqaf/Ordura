/**
 * Policy-neutral Unicode, text-validation, and UUID primitives (`F4.6 / R2`).
 *
 * Strictly provides reusable low-level building blocks aligned with Python/Backend
 * Unicode semantics (`len()` code points, `str.strip()` without BOM removal,
 * Unicode General Categories `Cc`/`Cs`/`Cf`). Domain-specific validation and filter
 * sanitization policies remain owned by each feature module.
 */

export const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const BOUNDARY_WHITESPACE_C0 = new Set(["\t", "\n", "\r", "\v", "\f"]);

const EXPLICIT_PERMITTED_WHITESPACE = new Set([
  " ",
  "\t",
  "\n",
  "\r",
  "\v",
  "\f",
  "\u0085",
  "\u00a0",
]);

const UNICODE_WHITESPACE_CAT_RE = /[\p{Zs}\p{Zl}\p{Zp}]/u;
const PYTHON_STRIP_LEADING_RE = /^[ \t\n\r\v\f\u0085\u00a0\p{Zs}\p{Zl}\p{Zp}]+/u;
const PYTHON_STRIP_TRAILING_RE = /[ \t\n\r\v\f\u0085\u00a0\p{Zs}\p{Zl}\p{Zp}]+$/u;

const ALLOWED_DISPLAY_CF = new Set(["\u200c", "\u200d"]);
const CONTROL_CHAR_RE = /\p{Cc}/u;
const FORMAT_CHAR_RE = /\p{Cf}/u;

export type ProhibitedCharKind = "control" | "surrogate" | "format";

/**
 * Counts Unicode code points (scalar values), matching Python `len()` used by the Backend
 * rather than UTF-16 code units (`string.length`).
 */
export function count_unicode_code_points(value: string): number {
  let count = 0;
  for (let i = 0; i < value.length; ) {
    const cp = value.codePointAt(i)!;
    count += 1;
    i += cp > 0xffff ? 2 : 1;
  }
  return count;
}

/**
 * Safely truncates a string to at most `maxCodePoints` Unicode code points without splitting
 * UTF-16 surrogate pairs.
 */
export function slice_unicode_code_points(value: string, maxCodePoints: number): string {
  if (maxCodePoints <= 0) {
    return "";
  }
  let count = 0;
  let index = 0;
  while (index < value.length && count < maxCodePoints) {
    const cp = value.codePointAt(index)!;
    index += cp > 0xffff ? 2 : 1;
    count += 1;
  }
  return value.slice(0, index);
}

/**
 * Trims boundary Unicode whitespace matching Python `str.strip()` WITHOUT removing `U+FEFF`
 * (BOM, Unicode category `Cf`). Unlike JavaScript `String.prototype.trim()`, leading/trailing
 * BOM is preserved so validators can explicitly reject it to match Backend Contract v2.3.0.
 */
export function trim_python_whitespace(value: string): string {
  return value.replace(PYTHON_STRIP_LEADING_RE, "").replace(PYTHON_STRIP_TRAILING_RE, "");
}

/**
 * Returns true if `ch` is a Unicode whitespace character permitted by Python/Backend
 * catalog normalization (`Zs`/`Zl`/`Zp` plus `\t`, `\n`, `\r`, `\v`, `\f`, `\u0085`, `\u00a0`).
 */
export function is_permitted_catalog_whitespace(ch: string): boolean {
  return EXPLICIT_PERMITTED_WHITESPACE.has(ch) || UNICODE_WHITESPACE_CAT_RE.test(ch);
}

/**
 * Detects non-whitespace C0 control characters (`0x00..0x1F` excluding `\t`, `\n`, `\r`, `\v`, `\f`)
 * and DEL (`0x7F`). Checked BEFORE `trim_python_whitespace` so controls like `\x1c..\x1f`
 * are never silently stripped.
 */
export function has_non_whitespace_c0_or_del(value: string): boolean {
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    if (code === 0x7f) {
      return true;
    }
    if (code >= 0x00 && code <= 0x1f && !BOUNDARY_WHITESPACE_C0.has(value[i]!)) {
      return true;
    }
  }
  return false;
}

/**
 * Scans a string for prohibited Unicode characters matching Backend `Cc`/`Cs`/`Cf` rules:
 * - `"surrogate"`: lone/unpaired UTF-16 surrogates (`0xD800..0xDFFF`)
 * - `"control"`: NUL (`\x00`) or any Unicode Control (`\p{Cc}`)
 * - `"format"`: any Unicode Format (`\p{Cf}`, including `U+FEFF` BOM, ZWSP, Bidi, Soft Hyphen),
 *   except `ZWNJ` (`\u200C`) and `ZWJ` (`\u200D`) when `allowZwnjZwj` is `true`.
 */
export function find_prohibited_char_kind(
  value: string,
  allowZwnjZwj: boolean,
): ProhibitedCharKind | null {
  for (let i = 0; i < value.length; ) {
    const cp = value.codePointAt(i)!;
    if (cp >= 0xd800 && cp <= 0xdfff) {
      return "surrogate";
    }
    const ch = String.fromCodePoint(cp);
    i += cp > 0xffff ? 2 : 1;
    if (ch === "\x00" || CONTROL_CHAR_RE.test(ch)) {
      return "control";
    }
    if (FORMAT_CHAR_RE.test(ch)) {
      if (allowZwnjZwj && ALLOWED_DISPLAY_CF.has(ch)) {
        continue;
      }
      return "format";
    }
  }
  return null;
}

/**
 * Validates a UUID string strictly without trimming surrounding whitespace
 * (matches Backend FastAPI path/body `uuid.UUID` validation).
 */
export function is_strict_uuid(value: string): boolean {
  return UUID_PATTERN.test(value);
}

/**
 * Validates a UUID string after trimming Python-compatible boundary whitespace
 * (used by URL parameter parsers and route/query guards).
 */
export function is_valid_uuid(value: string): boolean {
  return UUID_PATTERN.test(trim_python_whitespace(value));
}

/**
 * Trims and lowercases a valid UUID string; returns the trimmed string unchanged if invalid.
 */
export function normalize_uuid(value: string): string {
  const trimmed = trim_python_whitespace(value);
  return UUID_PATTERN.test(trimmed) ? trimmed.toLowerCase() : trimmed;
}
