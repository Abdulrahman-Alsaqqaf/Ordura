/**
 * Policy-neutral URL query and HTML `<select>` filter conversion helpers (`F4.6 / R2`).
 * Domain-specific filter schemas and URL parameter semantics remain owned by each feature.
 */

export function parse_optional_boolean(raw: string | null): boolean | null {
  if (raw === "true") {
    return true;
  }
  if (raw === "false") {
    return false;
  }
  return null;
}

export function parse_positive_int(raw: string | null, fallback: number, max?: number): number {
  if (!raw || !/^\d+$/.test(raw.trim())) {
    return fallback;
  }
  const parsed = Number.parseInt(raw.trim(), 10);
  if (!Number.isSafeInteger(parsed) || parsed < 1) {
    return fallback;
  }
  if (max !== undefined && parsed > max) {
    return max;
  }
  return parsed;
}

export function bool_filter_to_select_value(value: boolean | null): "" | "true" | "false" {
  if (value === true) {
    return "true";
  }
  if (value === false) {
    return "false";
  }
  return "";
}

export function select_value_to_bool_filter(raw: string): boolean | null {
  if (raw === "true") {
    return true;
  }
  if (raw === "false") {
    return false;
  }
  return null;
}
