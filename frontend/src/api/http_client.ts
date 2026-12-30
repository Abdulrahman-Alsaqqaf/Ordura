import {
  ApiError,
  create_api_error_from_response,
  create_blocked_endpoint_error,
  create_invalid_response_error,
  create_network_api_error,
  is_abort_error,
  is_api_error,
  is_temporary_api_error,
} from "./api_error";
import type {
  CurrentUserResponse,
  LoginRequest,
  LogoutResponse,
  TokenResponse,
} from "./api_types";
import { CSRF_HEADER_NAME, read_csrf_cookie } from "./csrf";
import { type QueryParamValue, serialize_query_params } from "./query_serializer";
import { run_exclusive_refresh } from "./refresh_lock";
import { create_memory_token_store, type MemoryTokenStore } from "./token_store";

export const AUTH_LOGIN_PATH = "/api/v1/auth/login";
export const AUTH_REFRESH_PATH = "/api/v1/auth/refresh";
export const AUTH_LOGOUT_PATH = "/api/v1/auth/logout";
export const AUTH_ME_PATH = "/api/v1/auth/me";

const BLOCKED_INGEST_PREFIX = "/api/v1/ingest";

const REFRESH_EXCLUDED_PATHS = new Set<string>([
  AUTH_LOGIN_PATH,
  AUTH_REFRESH_PATH,
  AUTH_LOGOUT_PATH,
]);

export type HttpMethod = "GET" | "POST" | "PATCH" | "PUT" | "DELETE";

export interface HttpRequestOptions {
  readonly method?: HttpMethod;
  readonly query?: Readonly<Record<string, QueryParamValue>>;
  readonly body?: unknown;
  readonly headers?: Readonly<Record<string, string>>;
  readonly signal?: AbortSignal;
  readonly attachBearer?: boolean;
  readonly includeCsrf?: boolean;
  readonly skipAuthRefresh?: boolean;
  readonly _retriedAfterRefresh?: boolean;
  readonly _sessionEpoch?: number;
}

export interface HttpClientConfig {
  readonly baseUrl: string;
  readonly tokenStore?: MemoryTokenStore;
  readonly fetchImpl?: typeof fetch;
  readonly readCsrfCookie?: () => string | null;
  readonly onSessionInvalidated?: () => void;
  /** Runs one refresh at a time across browser tabs. */
  readonly runExclusiveRefresh?: typeof run_exclusive_refresh;
}

/**
 * Resolves relative dot segments (`..`), collapses duplicate slashes (`//`), and
 * strips query/fragment components so security path guards cannot be bypassed.
 */
function normalize_api_path(path: string): string {
  const trimmed = path.trim();
  const singleLeadingSlash = `/${trimmed.replace(/^\/+/, "")}`;
  try {
    const parsed = new URL(singleLeadingSlash, "http://ordura.local");
    return parsed.pathname.replace(/\/{2,}/g, "/");
  } catch {
    return (
      singleLeadingSlash.split(/[?#]/)[0]?.replace(/\/{2,}/g, "/") ?? singleLeadingSlash
    );
  }
}

function decode_path_for_security_check(path: string): string {
  let decoded = path;
  for (let pass = 0; pass < 3; pass += 1) {
    let next: string;
    try {
      next = decodeURIComponent(decoded);
    } catch {
      throw create_blocked_endpoint_error(path);
    }
    if (next === decoded) {
      break;
    }
    decoded = next;
  }
  if (decoded.includes("\0")) {
    throw create_blocked_endpoint_error(path);
  }
  return decoded;
}

function assert_browser_allowed_path(path: string): void {
  const candidates = [path, decode_path_for_security_check(path)];
  for (const candidate of candidates) {
    const normalized = normalize_api_path(candidate.replace(/\\/g, "/")).toLowerCase();
    if (
      normalized === BLOCKED_INGEST_PREFIX ||
      normalized.startsWith(`${BLOCKED_INGEST_PREFIX}/`)
    ) {
      throw create_blocked_endpoint_error(path);
    }
  }
}

function is_json_content_type(contentType: string): boolean {
  const normalized = contentType.toLowerCase();
  return normalized.includes("application/json") || normalized.includes("+json");
}

async function parse_error_response_body_safe(response: Response): Promise<unknown> {
  const contentType = response.headers.get("content-type") ?? "";
  if (response.status === 204) {
    return undefined;
  }
  if (is_json_content_type(contentType)) {
    try {
      return await response.json();
    } catch {
      return undefined;
    }
  }
  try {
    const text = await response.text();
    return text === "" ? undefined : text;
  } catch {
    return undefined;
  }
}

async function parse_success_json_response<T>(
  response: Response,
  normalizedPath: string,
): Promise<T> {
  if (response.status === 204) {
    return undefined as T;
  }

  const contentType = response.headers.get("content-type") ?? "";
  if (!is_json_content_type(contentType)) {
    throw create_invalid_response_error(
      normalizedPath,
      `Expected JSON response from "${normalizedPath}" but received "${contentType || "missing Content-Type"}".`,
      response.status,
    );
  }

  try {
    return (await response.json()) as T;
  } catch (cause) {
    throw create_invalid_response_error(
      normalizedPath,
      `Malformed JSON body received from "${normalizedPath}".`,
      response.status,
      cause,
    );
  }
}

function assert_nonempty_access_token(
  tokenResponse: TokenResponse,
  endpoint: string,
): string {
  const token = tokenResponse?.access_token;
  if (typeof token !== "string" || token.trim() === "") {
    throw create_invalid_response_error(
      endpoint,
      `Authentication response from "${endpoint}" did not contain a valid access_token.`,
      200,
    );
  }
  return token;
}

function create_missing_csrf_error(): ApiError {
  return new ApiError({
    status: 401,
    code: "UNAUTHORIZED",
    endpoint: AUTH_REFRESH_PATH,
    detail: "Missing ordura_csrf_token cookie; cannot refresh session.",
  });
}

export interface LoginResult {
  readonly token: TokenResponse;
  readonly user: CurrentUserResponse;
}

export class HttpClient {
  private readonly baseUrl: string;
  private readonly tokenStore: MemoryTokenStore;
  private readonly fetchImpl: typeof fetch;
  private readonly readCsrfCookie: () => string | null;
  private readonly onSessionInvalidated?: () => void;
  private readonly runExclusiveRefresh: typeof run_exclusive_refresh;
  private inFlightRefreshPromise: Promise<TokenResponse> | null = null;
  private sessionEpoch = 0;

  constructor(config: HttpClientConfig) {
    this.baseUrl = config.baseUrl.replace(/\/+$/, "");
    this.tokenStore = config.tokenStore ?? create_memory_token_store();
    this.fetchImpl = config.fetchImpl ?? globalThis.fetch.bind(globalThis);
    this.readCsrfCookie = config.readCsrfCookie ?? (() => read_csrf_cookie());
    this.onSessionInvalidated = config.onSessionInvalidated;
    this.runExclusiveRefresh = config.runExclusiveRefresh ?? run_exclusive_refresh;
  }

  get_access_token(): string | null {
    return this.tokenStore.get_token();
  }

  set_access_token(token: string | null): void {
    this.tokenStore.set_token(token);
  }

  invalidate_local_session(): void {
    this.sessionEpoch += 1;
    this.inFlightRefreshPromise = null;
    this.tokenStore.clear_token();
    this.onSessionInvalidated?.();
  }

  async request<T>(path: string, options: HttpRequestOptions = {}): Promise<T> {
    assert_browser_allowed_path(path);
    const normalizedPath = normalize_api_path(path);
    // NEW-1: Capture session epoch BEFORE dispatching the request so any stale 401
    // arriving after logout (or after another user logs in) cannot refresh, retry,
    // or invalidate a newer session.
    const epochAtRequestStart = options._sessionEpoch ?? this.sessionEpoch;

    try {
      return await this.execute_request<T>(normalizedPath, options);
    } catch (error) {
      if (!is_api_error(error) || error.status !== 401) {
        throw error;
      }

      if (REFRESH_EXCLUDED_PATHS.has(normalizedPath) || options.skipAuthRefresh) {
        throw error;
      }

      // NEW-1: If the session changed while this request was in flight, never touch the newer session.
      if (this.sessionEpoch !== epochAtRequestStart) {
        throw error;
      }

      if (options._retriedAfterRefresh) {
        // Max 1 Retry exceeded for the CURRENT session — terminate local session to prevent infinite loops.
        this.invalidate_local_session();
        throw error;
      }

      await this.refresh_session();

      // Guard against logout/re-login occurring while refresh was in flight (M-1 / NEW-1).
      if (this.sessionEpoch !== epochAtRequestStart) {
        throw new ApiError({
          status: 401,
          code: "UNAUTHORIZED",
          endpoint: normalizedPath,
          detail: "Session was invalidated while token refresh was in flight.",
        });
      }

      return this.request<T>(normalizedPath, {
        ...options,
        _retriedAfterRefresh: true,
        _sessionEpoch: epochAtRequestStart,
      });
    }
  }

  async login(payload: LoginRequest): Promise<LoginResult> {
    // O-3: If a previous authenticated token is still in memory (direct account switch
    // without prior logout), clear the old token and invalidate cached tenant queries immediately.
    if (this.tokenStore.has_token()) {
      this.invalidate_local_session();
    } else {
      // Advance session epoch at login start so stale in-flight requests/refreshes/logouts
      // from any earlier session cannot interfere with or clear this new session.
      this.sessionEpoch += 1;
      this.inFlightRefreshPromise = null;
    }
    const epochAtStart = this.sessionEpoch;

    const token = await this.request<TokenResponse>(AUTH_LOGIN_PATH, {
      method: "POST",
      body: payload,
      attachBearer: false,
      skipAuthRefresh: true,
    });

    const accessToken = assert_nonempty_access_token(token, AUTH_LOGIN_PATH);
    if (this.sessionEpoch !== epochAtStart) {
      throw new ApiError({
        status: 401,
        code: "UNAUTHORIZED",
        endpoint: AUTH_LOGIN_PATH,
        detail: "Session was invalidated during login.",
      });
    }

    // Store access token strictly in memory, then fetch full profile (/auth/me).
    this.tokenStore.set_token(accessToken);

    try {
      const user = await this.request<CurrentUserResponse>(AUTH_ME_PATH, {
        method: "GET",
        skipAuthRefresh: true,
      });

      if (this.sessionEpoch !== epochAtStart) {
        throw new ApiError({
          status: 401,
          code: "UNAUTHORIZED",
          endpoint: AUTH_ME_PATH,
          detail: "Session was invalidated during profile hydration.",
        });
      }

      return { token, user };
    } catch (error) {
      if (this.sessionEpoch === epochAtStart) {
        this.invalidate_local_session();
      }
      throw error;
    }
  }

  async refresh_session(): Promise<TokenResponse> {
    if (this.inFlightRefreshPromise) {
      return this.inFlightRefreshPromise;
    }

    // CSRF pre-check (m-3): fail fast locally without wasting a doomed 403 round-trip
    // or consuming Backend IP refresh rate-limit quota when ordura_csrf_token is absent.
    if (!this.readCsrfCookie()) {
      this.invalidate_local_session();
      throw create_missing_csrf_error();
    }

    const epochAtStart = this.sessionEpoch;
    let refreshPromise: Promise<TokenResponse> | null = null;
    refreshPromise = (async (): Promise<TokenResponse> => {
      try {
        const token = await this.runExclusiveRefresh(() => {
          // Another tab may have signed out while this one waited for its turn.
          if (!this.readCsrfCookie()) {
            throw create_missing_csrf_error();
          }
          return this.execute_request<TokenResponse>(AUTH_REFRESH_PATH, {
            method: "POST",
            attachBearer: false,
            includeCsrf: true,
            skipAuthRefresh: true,
          });
        });

        const accessToken = assert_nonempty_access_token(token, AUTH_REFRESH_PATH);

        // M-1: Refuse to resurrect a token if logout/invalidation happened while refresh was in flight.
        if (this.sessionEpoch !== epochAtStart) {
          throw new ApiError({
            status: 401,
            code: "UNAUTHORIZED",
            endpoint: AUTH_REFRESH_PATH,
            detail: "Session was invalidated while token refresh was in flight.",
          });
        }

        this.tokenStore.set_token(accessToken);
        return token;
      } catch (error) {
        // A busy, starting, or unreachable server says nothing about the session: keep it.
        if (this.sessionEpoch === epochAtStart && !is_temporary_api_error(error)) {
          this.invalidate_local_session();
        }
        throw error;
      } finally {
        if (this.inFlightRefreshPromise === refreshPromise) {
          this.inFlightRefreshPromise = null;
        }
      }
    })();

    this.inFlightRefreshPromise = refreshPromise;
    return refreshPromise;
  }

  /** Resolves to `null` when signed out, and rejects when the server cannot answer for now. */
  async bootstrap_session(): Promise<CurrentUserResponse | null> {
    // Contract §5.2.ب: when ordura_csrf_token cookie is absent, return unauthenticated
    // immediately without calling /auth/refresh or /auth/me.
    const csrfToken = this.readCsrfCookie();
    if (!csrfToken) {
      return null;
    }

    const epochAtStart = this.sessionEpoch;
    try {
      if (!this.tokenStore.has_token()) {
        await this.refresh_session();
      }
      if (this.sessionEpoch !== epochAtStart) {
        return null;
      }
      // Contract §5.2.ب: strictly fetch /auth/me ONLY AFTER refresh saves access_token in memory.
      const user = await this.request<CurrentUserResponse>(AUTH_ME_PATH, {
        method: "GET",
        skipAuthRefresh: true,
      });
      if (this.sessionEpoch !== epochAtStart) {
        return null;
      }
      return user;
    } catch (error) {
      if (this.sessionEpoch === epochAtStart) {
        if (is_temporary_api_error(error)) {
          throw error;
        }
        this.invalidate_local_session();
      }
      return null;
    }
  }

  async logout(): Promise<LogoutResponse> {
    // M-1 / NEW-1: Immediately end the outgoing session (bump epoch, drop in-flight refresh,
    // clear in-memory token, and clear cached queries) BEFORE awaiting the network request so
    // no stale refresh can resurrect it and a slow /logout cannot later clear a newer login.
    this.invalidate_local_session();
    const logoutEpoch = this.sessionEpoch;

    try {
      return await this.request<LogoutResponse>(AUTH_LOGOUT_PATH, {
        method: "POST",
        attachBearer: false,
        includeCsrf: true,
        skipAuthRefresh: true,
      });
    } catch {
      // Even when /logout fails (401/403/network), local session is already cleared and
      // defensively reaffirmed in finally if no newer session superseded this logout.
      return { status: "logged_out" };
    } finally {
      if (this.sessionEpoch === logoutEpoch) {
        this.tokenStore.clear_token();
        this.inFlightRefreshPromise = null;
      }
    }
  }

  private async execute_request<T>(
    normalizedPath: string,
    options: HttpRequestOptions,
  ): Promise<T> {
    const method = options.method ?? "GET";
    const queryString = serialize_query_params(options.query);
    const targetUrl = `${this.baseUrl}${normalizedPath}${queryString}`;

    const headers = new Headers({
      Accept: "application/json",
    });

    if (options.headers) {
      for (const [key, value] of Object.entries(options.headers)) {
        headers.set(key, value);
      }
    }

    const shouldAttachBearer = options.attachBearer ?? true;
    if (shouldAttachBearer) {
      const token = this.tokenStore.get_token();
      if (token) {
        headers.set("Authorization", `Bearer ${token}`);
      }
    }

    if (options.includeCsrf) {
      const csrfToken = this.readCsrfCookie();
      if (csrfToken) {
        headers.set(CSRF_HEADER_NAME, csrfToken);
      }
    }

    let serializedBody: string | undefined;
    if (options.body !== undefined) {
      headers.set("Content-Type", "application/json");
      serializedBody = JSON.stringify(options.body);
    }

    let response: Response;
    try {
      response = await this.fetchImpl(targetUrl, {
        method,
        headers,
        body: serializedBody,
        credentials: "include",
        signal: options.signal,
      });
    } catch (cause) {
      // M-2: Preserve AbortError verbatim so cancelled queries are NOT misclassified as network failures.
      if (is_abort_error(cause, options.signal)) {
        throw cause;
      }
      throw create_network_api_error(normalizedPath, cause);
    }

    if (!response.ok) {
      const errorBody = await parse_error_response_body_safe(response);
      throw create_api_error_from_response(response, normalizedPath, errorBody);
    }

    // M-3: Enforce JSON content-type on successful responses (catches HTML SPA-fallback misconfigurations).
    return parse_success_json_response<T>(response, normalizedPath);
  }
}
