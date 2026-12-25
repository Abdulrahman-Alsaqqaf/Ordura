export type DataMode = "mock" | "live";

export interface RuntimeEnvConfig {
  readonly dataMode: DataMode;
  readonly apiBaseUrl: string;
  readonly appTitle: string;
}

export interface EnvSource {
  readonly VITE_DATA_MODE?: string;
  readonly VITE_ALLOW_DEMO_BUILD?: string;
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_APP_TITLE?: string;
}

export interface ParseDataModeOptions {
  readonly isProduction?: boolean;
  /** Independent explicit opt-in required to allow `VITE_DATA_MODE=mock` when `isProduction = true`. */
  readonly allowDemoBuild?: boolean;
}

export interface ParseApiBaseUrlOptions {
  readonly isProduction?: boolean;
}

const LOCAL_LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]", "::1"]);

/**
 * Parses `VITE_DATA_MODE` fail-closed:
 * - Production builds (`isProduction = true`) MUST explicitly declare `VITE_DATA_MODE`
 *   ("live" for production, or explicit "mock" strictly for isolated Demo builds).
 *   Missing/empty values fail closed instead of silently falling back to Mock Mode.
 * - Non-production dev/test runs may default to "mock" when unset for local developer ergonomics.
 */
export function parse_data_mode(
  rawValue: string | undefined,
  options: ParseDataModeOptions = {},
): DataMode {
  const isProduction = Boolean(options.isProduction);

  if (rawValue === undefined || rawValue.trim() === "") {
    if (isProduction) {
      throw new Error(
        'Missing VITE_DATA_MODE in production build. Explicitly set VITE_DATA_MODE="live" for production (or "mock" only for isolated Demo builds). Fail-closed.',
      );
    }
    return "mock";
  }

  const normalized = rawValue.trim().toLowerCase();
  if (normalized === "live") {
    return "live";
  }

  if (normalized === "mock") {
    if (isProduction && !options.allowDemoBuild) {
      throw new Error(
        'VITE_DATA_MODE="mock" in production requires explicit VITE_ALLOW_DEMO_BUILD="true" (fail-closed).',
      );
    }
    return "mock";
  }

  throw new Error(
    `Invalid VITE_DATA_MODE "${rawValue}". Allowed values are strictly "mock" or "live" (fail-closed).`,
  );
}

export function parse_api_base_url(
  rawValue: string | undefined,
  options: ParseApiBaseUrlOptions = {},
): string {
  if (rawValue === undefined || rawValue.trim() === "") {
    return "";
  }

  const trimmed = rawValue.trim().replace(/\/+$/, "");

  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    throw new Error(
      `Invalid VITE_API_BASE_URL "${rawValue}". Provide a valid origin (scheme + host + optional port) or leave empty for Same-Origin Reverse Proxy.`,
    );
  }

  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error(
      `Unsupported protocol in VITE_API_BASE_URL "${rawValue}". Only http: and https: are allowed.`,
    );
  }

  if (parsed.username !== "" || parsed.password !== "") {
    throw new Error("VITE_API_BASE_URL must not contain embedded credentials.");
  }

  if (parsed.pathname !== "" && parsed.pathname !== "/") {
    throw new Error(
      `VITE_API_BASE_URL "${rawValue}" must not contain a subpath ("${parsed.pathname}"). Backend auth cookies require origin-root /api/v1/auth paths.`,
    );
  }

  if (parsed.search !== "" || parsed.hash !== "") {
    throw new Error("VITE_API_BASE_URL must not contain query parameters or hash fragments.");
  }

  const hostname = parsed.hostname.toLowerCase();
  if (options.isProduction && parsed.protocol === "http:" && !LOCAL_LOOPBACK_HOSTS.has(hostname)) {
    throw new Error(
      `Insecure http:// VITE_API_BASE_URL "${rawValue}" is forbidden in production builds. Use https:// or Same-Origin Reverse Proxy.`,
    );
  }

  return parsed.origin;
}

export function read_runtime_env_config(
  source?: EnvSource,
  options?: ParseApiBaseUrlOptions & { readonly allowDemoBuild?: boolean },
): RuntimeEnvConfig {
  const env = source ?? import.meta.env;
  const isProduction = options?.isProduction ?? Boolean(import.meta.env.PROD);
  const allowDemoBuild =
    options?.allowDemoBuild ?? env.VITE_ALLOW_DEMO_BUILD?.trim().toLowerCase() === "true";
  const dataMode = parse_data_mode(env.VITE_DATA_MODE, { isProduction, allowDemoBuild });
  const apiBaseUrl = parse_api_base_url(env.VITE_API_BASE_URL, { isProduction });
  const appTitle = env.VITE_APP_TITLE?.trim() || "ORDURA";

  return {
    dataMode,
    apiBaseUrl,
    appTitle,
  };
}
