export const DEFAULT_DIRECTION = "rtl" as const;

/**
 * Sanitizes post-login or deep-link redirect paths against open-redirect vectors.
 * Accepts ONLY same-origin relative paths beginning with a single `/`,
 * verifying BOTH raw input and post-normalization URL pathname so dot-segments
 * like `/..//evil.com` or `/.//evil.com` can never bypass the guard.
 */
export function sanitize_redirect_path(
  candidate: string | null | undefined,
  fallback = "/",
): string {
  if (!candidate) {
    return fallback;
  }

  const trimmed = candidate.trim();
  if (
    !trimmed.startsWith("/") ||
    trimmed.startsWith("//") ||
    trimmed.startsWith("/\\") ||
    trimmed.includes("\\") ||
    /[\x00-\x1f\x7f]/.test(trimmed)
  ) {
    return fallback;
  }

  try {
    const parsed = new URL(trimmed, "http://ordura.local");
    if (parsed.origin !== "http://ordura.local") {
      return fallback;
    }

    // Re-check normalized pathname after dot-segment resolution (`/..//evil.com` -> `//evil.com`).
    if (
      !parsed.pathname.startsWith("/") ||
      parsed.pathname.startsWith("//") ||
      parsed.pathname.startsWith("/\\")
    ) {
      return fallback;
    }

    const normalized = `${parsed.pathname}${parsed.search}${parsed.hash}`;
    if (normalized.startsWith("//") || normalized.startsWith("/\\")) {
      return fallback;
    }

    return normalized;
  } catch {
    return fallback;
  }
}
