export const CSRF_COOKIE_NAME = "ordura_csrf_token";
export const CSRF_HEADER_NAME = "X-CSRF-Token";

function get_document_cookie_safe(): string {
  if (typeof document === "undefined" || typeof document.cookie !== "string") {
    return "";
  }
  return document.cookie;
}

/**
 * Reads `ordura_csrf_token` (`Path=/`, `HttpOnly=False`) from browser cookies.
 * Returns null if absent or blank.
 */
export function read_csrf_cookie(cookieHeader?: string): string | null {
  const source = cookieHeader ?? get_document_cookie_safe();
  if (!source) {
    return null;
  }

  const pairs = source.split(";");
  for (const rawPair of pairs) {
    const separatorIndex = rawPair.indexOf("=");
    if (separatorIndex <= 0) {
      continue;
    }

    const name = rawPair.slice(0, separatorIndex).trim();
    if (name !== CSRF_COOKIE_NAME) {
      continue;
    }

    const rawValue = rawPair.slice(separatorIndex + 1).trim();
    if (!rawValue) {
      return null;
    }

    try {
      const decoded = decodeURIComponent(rawValue).trim();
      return decoded === "" ? null : decoded;
    } catch {
      return rawValue;
    }
  }

  return null;
}

export function has_csrf_cookie(cookieHeader?: string): boolean {
  return read_csrf_cookie(cookieHeader) !== null;
}
