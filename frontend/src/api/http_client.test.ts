import { describe, expect, it, vi } from "vitest";
import { is_abort_error, is_api_error, is_temporary_api_error } from "@/api/api_error";
import type { CurrentUserResponse, HealthResponse, TokenResponse } from "@/api/api_types";
import { CSRF_HEADER_NAME, read_csrf_cookie } from "@/api/csrf";
import { HttpClient } from "@/api/http_client";
import { LiveApiClient } from "@/api/live_api_client";
import { create_memory_token_store } from "@/api/token_store";
import { create_query_client } from "@/lib/query_client";

function json_response(body: unknown, status = 200, headers?: Record<string, string>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json",
      ...headers,
    },
  });
}

const SAMPLE_TOKEN: TokenResponse = {
  access_token: "access-token-v1",
  token_type: "bearer",
  expires_in: 900,
  user_id: "22222222-2222-4222-8222-222222222201",
  email: "dev.admin@ordura.example",
  full_name: "Admin User",
  role: "RESTAURANT_ADMIN",
  tenant_id: "11111111-1111-4111-8111-111111111101",
};

const SAMPLE_USER: CurrentUserResponse = {
  id: "22222222-2222-4222-8222-222222222201",
  email: "dev.admin@ordura.example",
  full_name: "Admin User",
  role: "RESTAURANT_ADMIN",
  tenant_id: "11111111-1111-4111-8111-111111111101",
  tenant_name: "Synthetic Restaurant Alpha",
  is_active: true,
  assigned_branch_ids: [],
};

describe("HttpClient & TokenStore Security Contract", () => {
  it("stores access_token strictly in memory without touching localStorage or sessionStorage", () => {
    localStorage.clear();
    sessionStorage.clear();

    const store = create_memory_token_store();
    store.set_token("secret-in-memory-token");

    expect(store.get_token()).toBe("secret-in-memory-token");
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);

    store.clear_token();
    expect(store.get_token()).toBeNull();
  });

  it("parses ordura_csrf_token cleanly from cookie strings", () => {
    expect(read_csrf_cookie("other=1; ordura_csrf_token=csrf_abc123; foo=bar")).toBe(
      "csrf_abc123",
    );
    expect(read_csrf_cookie("other=1")).toBeNull();
    expect(read_csrf_cookie("")).toBeNull();
  });

  it("blocks browser calls to /api/v1/ingest/* including traversal and duplicate-slash bypass attempts (m-6)", async () => {
    const fetchMock = vi.fn();
    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
    });

    const blockedPaths = [
      "/api/v1/ingest/mock_partner_a",
      "/api/v1/ingest/events/11111111-1111-4111-8111-111111111111",
      "//api/v1/ingest/mock_partner_a",
      "/api/v1/orders/../ingest/mock_partner_a",
      "/api/v1/orders/%2e%2e/ingest/mock_partner_a",
      "/api/v1/%69ngest/mock_partner_a",
      "/api/v1/%2569ngest/mock_partner_a",
      "/api/v1/ingest/%zz",
      "/api/v1/ingest%00",
      "/api/v1/ingest#fragment",
      "api/v1/ingest/mock_partner_a",
      "/API/V1/INGEST/mock_partner_a",
    ];

    for (const path of blockedPaths) {
      await expect(client.request(path, { method: "POST", body: {} })).rejects.toSatisfy(
        (error: unknown) =>
          is_api_error(error) && error.code === "BLOCKED_ENDPOINT" && error.status === 403,
      );
    }

    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("serializes repeated query parameters (never CSV) and sends credentials: include", async () => {
    const fetchMock = vi.fn(async () =>
      json_response({ items: [], total: 0, page: 1, page_size: 20, total_pages: 0 }),
    );
    const client = new HttpClient({
      baseUrl: "https://api.ordura.example",
      fetchImpl: fetchMock as unknown as typeof fetch,
    });
    client.set_access_token("tok-1");

    await client.request("/api/v1/orders", {
      query: { status: ["PREPARING", "READY"], page: 1 },
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(
      "https://api.ordura.example/api/v1/orders?status=PREPARING&status=READY&page=1",
    );
    expect(init.credentials).toBe("include");
    expect((init.headers as Headers).get("Authorization")).toBe("Bearer tok-1");
  });

  it("skips /refresh and /me completely during bootstrap_session when CSRF cookie is absent", async () => {
    const fetchMock = vi.fn();
    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
      readCsrfCookie: () => null,
    });

    const user = await client.bootstrap_session();
    expect(user).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("fails fast locally during refresh_session when CSRF cookie is absent without calling /refresh (m-3)", async () => {
    const onSessionInvalidated = vi.fn();
    const calls: string[] = [];
    const fetchMock = vi.fn(async (url: string) => {
      calls.push(url);
      return json_response({ detail: "Expired" }, 401);
    });

    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
      readCsrfCookie: () => null,
      onSessionInvalidated,
    });
    client.set_access_token("expired-token");

    await expect(client.request("/api/v1/orders")).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 401 && err.code === "UNAUTHORIZED",
    );

    expect(calls).toEqual(["/api/v1/orders"]);
    expect(client.get_access_token()).toBeNull();
    expect(onSessionInvalidated).toHaveBeenCalledTimes(1);
  });

  it("bootstraps session strictly in order: POST /refresh (CSRF, no body) -> store token -> GET /me", async () => {
    const callOrder: string[] = [];
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      callOrder.push(`${init?.method ?? "GET"} ${url}`);
      if (url === "/api/v1/auth/refresh") {
        expect(init?.credentials).toBe("include");
        expect(init?.body).toBeUndefined();
        expect((init?.headers as Headers).get(CSRF_HEADER_NAME)).toBe("csrf-live-xyz");
        expect((init?.headers as Headers).get("Authorization")).toBeNull();
        return json_response(SAMPLE_TOKEN, 200);
      }
      if (url === "/api/v1/auth/me") {
        expect((init?.headers as Headers).get("Authorization")).toBe(
          `Bearer ${SAMPLE_TOKEN.access_token}`,
        );
        return json_response(SAMPLE_USER, 200);
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
      readCsrfCookie: () => "csrf-live-xyz",
    });

    const user = await client.bootstrap_session();
    expect(user).toEqual(SAMPLE_USER);
    expect(client.get_access_token()).toBe(SAMPLE_TOKEN.access_token);
    expect(callOrder).toEqual(["POST /api/v1/auth/refresh", "GET /api/v1/auth/me"]);
  });

  it.each([
    ["503", () => Promise.resolve(json_response({ detail: "Starting" }, 503))],
    ["429", () => Promise.resolve(json_response({ detail: "Slow down" }, 429, { "Retry-After": "7" }))],
    ["network failure", () => Promise.reject(new TypeError("Failed to fetch"))],
  ])("keeps the session when /refresh fails temporarily (%s)", async (_label, respond) => {
    const onSessionInvalidated = vi.fn();
    const fetchMock = vi.fn((url: string) =>
      url === "/api/v1/auth/refresh"
        ? respond()
        : Promise.resolve(json_response({ detail: "Expired" }, 401)),
    );
    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
      readCsrfCookie: () => "csrf-token",
      onSessionInvalidated,
    });

    await expect(client.bootstrap_session()).rejects.toSatisfy(is_temporary_api_error);
    client.set_access_token("expired-token");
    await expect(client.request("/api/v1/orders")).rejects.toSatisfy(is_temporary_api_error);

    expect(onSessionInvalidated).not.toHaveBeenCalled();
    expect(client.get_access_token()).toBe("expired-token");
  });

  it("ends the session when /refresh is refused with 401", async () => {
    const onSessionInvalidated = vi.fn();
    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: (async () => json_response({ detail: "Revoked" }, 401)) as unknown as typeof fetch,
      readCsrfCookie: () => "csrf-token",
      onSessionInvalidated,
    });
    expect(await client.bootstrap_session()).toBeNull();
    expect(onSessionInvalidated).toHaveBeenCalled();
  });

  it("does not refresh again when only /me failed temporarily during bootstrap", async () => {
    const calls: string[] = [];
    let meFails = true;
    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: (async (url: string) => {
        calls.push(url);
        if (url === "/api/v1/auth/refresh") return json_response(SAMPLE_TOKEN);
        return meFails ? json_response({}, 503) : json_response(SAMPLE_USER);
      }) as unknown as typeof fetch,
      readCsrfCookie: () => "csrf-token",
    });
    await expect(client.bootstrap_session()).rejects.toSatisfy(is_temporary_api_error);
    meFails = false;
    expect(await client.bootstrap_session()).toEqual(SAMPLE_USER);
    expect(calls).toEqual(["/api/v1/auth/refresh", "/api/v1/auth/me", "/api/v1/auth/me"]);
  });

  it("runs refreshes from different tabs one after the other", async () => {
    let running = 0;
    let highest = 0;
    let queue: Promise<unknown> = Promise.resolve();
    // Shared by both clients, as navigator.locks is shared by the tabs of one browser.
    const run_exclusive = <T,>(task: () => Promise<T>): Promise<T> => {
      const result = queue.then(task);
      queue = result.catch(() => undefined);
      return result;
    };
    const make_tab = () =>
      new HttpClient({
        baseUrl: "",
        fetchImpl: (async (url: string) => {
          if (url !== "/api/v1/auth/refresh") return json_response(SAMPLE_USER);
          running += 1;
          highest = Math.max(highest, running);
          await Promise.resolve();
          await Promise.resolve();
          running -= 1;
          return json_response(SAMPLE_TOKEN);
        }) as unknown as typeof fetch,
        readCsrfCookie: () => "csrf-token",
        runExclusiveRefresh: run_exclusive,
      });
    const users = await Promise.all([make_tab(), make_tab(), make_tab()].map((c) => c.bootstrap_session()));
    expect(users).toEqual([SAMPLE_USER, SAMPLE_USER, SAMPLE_USER]);
    expect(highest).toBe(1);
  });

  it("executes single-flight refresh once for concurrent 401 responses and retries each caller once", async () => {
    let refreshCount = 0;
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      const authHeader = (init?.headers as Headers).get("Authorization");

      if (url === "/api/v1/auth/refresh") {
        refreshCount += 1;
        await new Promise((resolve) => setTimeout(resolve, 15));
        return json_response({ ...SAMPLE_TOKEN, access_token: "fresh-token-v2" }, 200);
      }

      if (authHeader === "Bearer expired-token") {
        return json_response({ detail: "Token expired" }, 401);
      }

      if (authHeader === "Bearer fresh-token-v2") {
        return json_response({ ok: true, url }, 200);
      }

      return json_response({ detail: "Unauthorized" }, 401);
    });

    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
      readCsrfCookie: () => "csrf-token-1",
    });
    client.set_access_token("expired-token");

    const results = await Promise.all([
      client.request<{ ok: boolean; url: string }>("/api/v1/branches"),
      client.request<{ ok: boolean; url: string }>("/api/v1/integrations/active"),
      client.request<{ ok: boolean; url: string }>("/api/v1/orders"),
    ]);

    expect(refreshCount).toBe(1);
    expect(client.get_access_token()).toBe("fresh-token-v2");
    expect(results.map((r) => r.ok)).toEqual([true, true, true]);
  });

  it("prevents an in-flight refresh from resurrecting a token or retrying after logout (M-1)", async () => {
    let resolveRefresh!: (response: Response) => void;
    const ordersCalls: string[] = [];

    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url === "/api/v1/orders") {
        ordersCalls.push((init?.headers as Headers).get("Authorization") ?? "none");
        return Promise.resolve(json_response({ detail: "Expired" }, 401));
      }
      if (url === "/api/v1/auth/refresh") {
        return new Promise<Response>((resolve) => {
          resolveRefresh = resolve;
        });
      }
      if (url === "/api/v1/auth/logout") {
        return Promise.resolve(json_response({ status: "logged_out" }, 200));
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });

    const onSessionInvalidated = vi.fn();
    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
      readCsrfCookie: () => "csrf-active",
      onSessionInvalidated,
    });
    client.set_access_token("expired-token");

    // 1. Start protected request -> receives 401 -> initiates refresh (held pending)
    const pendingOrderRequest = client.request("/api/v1/orders");
    await vi.waitFor(() => {
      expect(resolveRefresh).toBeTypeOf("function");
    });

    // 2. User logs out while refresh is still in flight
    await client.logout();
    expect(client.get_access_token()).toBeNull();
    expect(onSessionInvalidated).toHaveBeenCalledTimes(1);

    // 3. Stale refresh response now arrives over the network
    resolveRefresh(json_response({ ...SAMPLE_TOKEN, access_token: "zombie-token" }, 200));

    await expect(pendingOrderRequest).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 401 && err.code === "UNAUTHORIZED",
    );

    // Token MUST remain null and /api/v1/orders MUST NOT have been retried after logout
    expect(client.get_access_token()).toBeNull();
    expect(ordersCalls).toEqual(["Bearer expired-token"]);
  });

  it("isolates User B session when a stale in-flight request from User A returns 401 after logout and re-login (NEW-1)", async () => {
    let resolveStaleUserAOrder!: (response: Response) => void;
    const ordersAuthHeaders: string[] = [];
    let refreshCalls = 0;

    const userBToken: TokenResponse = {
      ...SAMPLE_TOKEN,
      access_token: "user-b-access-token",
      user_id: "22222222-2222-4222-8222-222222222203",
      email: "dev.beta.admin@ordura.example",
      full_name: "Beta Admin",
      tenant_id: "11111111-1111-4111-8111-111111111102",
    };

    const userBProfile: CurrentUserResponse = {
      ...SAMPLE_USER,
      id: userBToken.user_id,
      email: userBToken.email,
      full_name: userBToken.full_name,
      tenant_id: userBToken.tenant_id,
      tenant_name: "Synthetic Restaurant Beta",
    };

    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      const authHeader = (init?.headers as Headers).get("Authorization") ?? "none";

      if (url === "/api/v1/orders") {
        ordersAuthHeaders.push(authHeader);
        return new Promise<Response>((resolve) => {
          resolveStaleUserAOrder = resolve;
        });
      }
      if (url === "/api/v1/auth/logout") {
        return Promise.resolve(json_response({ status: "logged_out" }, 200));
      }
      if (url === "/api/v1/auth/login") {
        return Promise.resolve(json_response(userBToken, 200));
      }
      if (url === "/api/v1/auth/me") {
        expect(authHeader).toBe("Bearer user-b-access-token");
        return Promise.resolve(json_response(userBProfile, 200));
      }
      if (url === "/api/v1/auth/refresh") {
        refreshCalls += 1;
        return Promise.resolve(json_response(userBToken, 200));
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });

    const onSessionInvalidated = vi.fn();
    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
      readCsrfCookie: () => "csrf-active-b",
      onSessionInvalidated,
    });
    client.set_access_token("user-a-access-token");

    // 1. User A starts an order request (held pending over network)
    const staleUserARequest = client.request("/api/v1/orders");
    await vi.waitFor(() => {
      expect(resolveStaleUserAOrder).toBeTypeOf("function");
    });

    // 2. User A logs out
    await client.logout();
    expect(client.get_access_token()).toBeNull();
    expect(onSessionInvalidated).toHaveBeenCalledTimes(1);

    // 3. User B logs in cleanly
    const loginB = await client.login({
      email: "dev.beta.admin@ordura.example",
      password: "OrduraDevPassword!2026",
    });
    expect(loginB.user.email).toBe("dev.beta.admin@ordura.example");
    expect(client.get_access_token()).toBe("user-b-access-token");

    // 4. Stale in-flight request from User A now responds with 401
    resolveStaleUserAOrder(json_response({ detail: "User A token revoked" }, 401));

    await expect(staleUserARequest).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 401 && err.code === "UNAUTHORIZED",
    );

    // 5. User B's session MUST remain 100% untouched: no refresh, no retry under B's token, no invalidation
    expect(refreshCalls).toBe(0);
    expect(ordersAuthHeaders).toEqual(["Bearer user-a-access-token"]);
    expect(client.get_access_token()).toBe("user-b-access-token");
    expect(onSessionInvalidated).toHaveBeenCalledTimes(1);
  });

  it("prevents a stale retried 401 and a slow /logout from invalidating a newer User B login (NEW-1)", async () => {
    let resolveUserARetry!: (response: Response) => void;
    let resolveSlowLogout!: (response: Response) => void;
    let orderAttempts = 0;

    const userBToken: TokenResponse = {
      ...SAMPLE_TOKEN,
      access_token: "user-b-fresh-token",
    };

    const fetchMock = vi.fn((url: string) => {
      if (url === "/api/v1/orders") {
        orderAttempts += 1;
        if (orderAttempts === 1) {
          return Promise.resolve(json_response({ detail: "Expired" }, 401));
        }
        // Second attempt (the retry after User A's refresh) hangs while User A logs out & User B logs in
        return new Promise<Response>((resolve) => {
          resolveUserARetry = resolve;
        });
      }
      if (url === "/api/v1/auth/refresh") {
        return Promise.resolve(json_response({ ...SAMPLE_TOKEN, access_token: "user-a-refreshed" }, 200));
      }
      if (url === "/api/v1/auth/logout") {
        return new Promise<Response>((resolve) => {
          resolveSlowLogout = resolve;
        });
      }
      if (url === "/api/v1/auth/login") {
        return Promise.resolve(json_response(userBToken, 200));
      }
      if (url === "/api/v1/auth/me") {
        return Promise.resolve(json_response(SAMPLE_USER, 200));
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });

    const onSessionInvalidated = vi.fn();
    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
      readCsrfCookie: () => "csrf-token",
      onSessionInvalidated,
    });
    client.set_access_token("user-a-old-token");

    // 1. User A request gets 401 -> refreshes -> starts its retry (held pending)
    const staleRetriedRequest = client.request("/api/v1/orders");
    await vi.waitFor(() => {
      expect(resolveUserARetry).toBeTypeOf("function");
    });

    // 2. User A initiates logout (network response slow)
    const slowLogoutPromise = client.logout();
    await vi.waitFor(() => {
      expect(resolveSlowLogout).toBeTypeOf("function");
    });
    expect(onSessionInvalidated).toHaveBeenCalledTimes(1);

    // 3. User B logs in while User A's /logout and retried request are still in flight
    await client.login({
      email: "dev.beta.admin@ordura.example",
      password: "OrduraDevPassword!2026",
    });
    expect(client.get_access_token()).toBe("user-b-fresh-token");

    // 4. Both User A's slow /logout and User A's retried 401 now settle
    resolveSlowLogout(json_response({ status: "logged_out" }, 200));
    await slowLogoutPromise;

    resolveUserARetry(json_response({ detail: "User A retried token revoked" }, 401));
    await expect(staleRetriedRequest).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 401,
    );

    // 5. Neither the slow /logout nor the stale retried 401 may touch User B's session
    expect(client.get_access_token()).toBe("user-b-fresh-token");
    expect(onSessionInvalidated).toHaveBeenCalledTimes(1);
  });

  it("prevents a failing stale refresh from invalidating a newer User B login (O-2 & O-3)", async () => {
    let resolveStaleRefresh!: (response: Response) => void;
    const userBToken: TokenResponse = {
      ...SAMPLE_TOKEN,
      access_token: "user-b-active-token",
      email: "dev.beta.admin@ordura.example",
    };

    const fetchMock = vi.fn((url: string) => {
      if (url === "/api/v1/orders") {
        return Promise.resolve(json_response({ detail: "Expired" }, 401));
      }
      if (url === "/api/v1/auth/refresh") {
        return new Promise<Response>((resolve) => {
          resolveStaleRefresh = resolve;
        });
      }
      if (url === "/api/v1/auth/login") {
        return Promise.resolve(json_response(userBToken, 200));
      }
      if (url === "/api/v1/auth/me") {
        return Promise.resolve(
          json_response({ ...SAMPLE_USER, email: "dev.beta.admin@ordura.example" }, 200),
        );
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });

    const onSessionInvalidated = vi.fn();
    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
      readCsrfCookie: () => "csrf-token",
      onSessionInvalidated,
    });
    client.set_access_token("user-a-expired-token");

    // 1. User A triggers 401 -> initiates refresh (held pending)
    const staleRequest = client.request("/api/v1/orders");
    await vi.waitFor(() => {
      expect(resolveStaleRefresh).toBeTypeOf("function");
    });

    // 2. User B logs in directly WITHOUT prior logout (O-3: old token & cache cleared once on switch)
    await client.login({
      email: "dev.beta.admin@ordura.example",
      password: "OrduraDevPassword!2026",
    });
    expect(client.get_access_token()).toBe("user-b-active-token");
    expect(onSessionInvalidated).toHaveBeenCalledTimes(1);

    // 3. Stale User A refresh now FAILS with 401
    resolveStaleRefresh(json_response({ detail: "Token reuse or revoked" }, 401));

    await expect(staleRequest).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 401,
    );

    // 4. Failing stale refresh MUST NOT invalidate User B's active session or trigger a second cache clear
    expect(client.get_access_token()).toBe("user-b-active-token");
    expect(onSessionInvalidated).toHaveBeenCalledTimes(1);
  });

  it("preserves AbortError without wrapping into NETWORK_ERROR or triggering QueryClient retry (M-2 & m-4)", async () => {
    const controller = new AbortController();
    const fetchMock = vi.fn((_url: string, init?: RequestInit) => {
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => {
          reject(new DOMException("The operation was aborted.", "AbortError"));
        });
      });
    });

    const liveClient = new LiveApiClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
    });

    const pending = liveClient.list_orders(undefined, { signal: controller.signal });
    controller.abort();

    let caughtError: unknown;
    try {
      await pending;
    } catch (error) {
      caughtError = error;
    }

    expect(is_abort_error(caughtError, controller.signal)).toBe(true);
    expect(is_api_error(caughtError)).toBe(false);

    const queryClient = create_query_client();
    const retryFn = queryClient.getDefaultOptions().queries?.retry;
    expect(typeof retryFn).toBe("function");
    if (typeof retryFn === "function") {
      expect(retryFn(0, caughtError as Error)).toBe(false);
    }
  });

  it("rejects HTTP 200 text/html responses (e.g. SPA fallback leak) with INVALID_RESPONSE and zero retry (M-3)", async () => {
    const fetchMock = vi.fn(async () => {
      return new Response("<!doctype html><html><body>SPA Index</body></html>", {
        status: 200,
        headers: { "Content-Type": "text/html; charset=utf-8" },
      });
    });

    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
    });

    let caughtError: unknown;
    try {
      await client.request("/api/v1/orders");
    } catch (error) {
      caughtError = error;
    }

    expect(is_api_error(caughtError)).toBe(true);
    if (is_api_error(caughtError)) {
      expect(caughtError.code).toBe("INVALID_RESPONSE");
      expect(caughtError.status).toBe(200);
    }

    const queryClient = create_query_client();
    const retryFn = queryClient.getDefaultOptions().queries?.retry;
    if (typeof retryFn === "function") {
      expect(retryFn(0, caughtError as Error)).toBe(false);
    }
  });

  it("preserves degraded HealthResponse body on HTTP 503 in LiveApiClient.get_health (m-5)", async () => {
    const degradedPayload: HealthResponse = {
      status: "degraded",
      service: "ORDURA Ingestion & Analytics API",
      environment: "development",
      version: "0.1.0",
      database: {
        connected: false,
        details: "Database connection failed",
      },
    };

    const degradedFetch = vi.fn(async () => json_response(degradedPayload, 503));
    const liveClient = new LiveApiClient({
      baseUrl: "",
      fetchImpl: degradedFetch as unknown as typeof fetch,
    });

    const health = await liveClient.get_health();
    expect(health).toEqual(degradedPayload);

    // Non-HealthResponse 503 (e.g. gateway outage HTML) still rejects with SERVICE_UNAVAILABLE
    const gatewayDownFetch = vi.fn(async () => new Response("Service Unavailable", { status: 503 }));
    const downClient = new LiveApiClient({
      baseUrl: "",
      fetchImpl: gatewayDownFetch as unknown as typeof fetch,
    });

    await expect(downClient.get_health()).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) && err.status === 503 && err.code === "SERVICE_UNAVAILABLE",
    );
  });

  it("enforces Max 1 Retry and invalidates local session if retried request still returns 401", async () => {
    let refreshCount = 0;
    const onSessionInvalidated = vi.fn();
    const fetchMock = vi.fn(async (url: string) => {
      if (url === "/api/v1/auth/refresh") {
        refreshCount += 1;
        return json_response({ ...SAMPLE_TOKEN, access_token: "still-bad-token" }, 200);
      }
      return json_response({ detail: "Still unauthorized" }, 401);
    });

    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
      readCsrfCookie: () => "csrf-token-1",
      onSessionInvalidated,
    });
    client.set_access_token("old-token");

    await expect(client.request("/api/v1/orders")).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 401,
    );

    expect(refreshCount).toBe(1);
    expect(client.get_access_token()).toBeNull();
    expect(onSessionInvalidated).toHaveBeenCalledTimes(1);
  });

  it("never triggers automatic refresh on 401 from /login, /refresh, or /logout", async () => {
    const onSessionInvalidated = vi.fn();
    const calls: string[] = [];
    const fetchMock = vi.fn(async (url: string) => {
      calls.push(url);
      return json_response({ detail: "Invalid credentials" }, 401);
    });

    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
      readCsrfCookie: () => "csrf-token-1",
      onSessionInvalidated,
    });

    await expect(
      client.login({ email: "dev.admin@ordura.example", password: "wrong" }),
    ).rejects.toSatisfy((err: unknown) => is_api_error(err) && err.status === 401);

    expect(calls).toEqual(["/api/v1/auth/login"]);

    calls.length = 0;
    await expect(client.refresh_session()).rejects.toSatisfy(
      (err: unknown) => is_api_error(err) && err.status === 401,
    );
    expect(calls).toEqual(["/api/v1/auth/refresh"]);
    expect(onSessionInvalidated).toHaveBeenCalled();
  });

  it("clears token and invokes onSessionInvalidated in finally during logout even on 403 or network error", async () => {
    const onSessionInvalidated = vi.fn();
    const calls: string[] = [];
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      calls.push(url);
      expect((init?.headers as Headers).get(CSRF_HEADER_NAME)).toBe("csrf-logout");
      return json_response({ detail: "CSRF mismatch" }, 403);
    });

    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
      readCsrfCookie: () => "csrf-logout",
      onSessionInvalidated,
    });
    client.set_access_token("active-token");

    const result = await client.logout();
    expect(result.status).toBe("logged_out");
    expect(calls).toEqual(["/api/v1/auth/logout"]);
    expect(client.get_access_token()).toBeNull();
    expect(onSessionInvalidated).toHaveBeenCalledTimes(1);

    const offlineFetch = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    const onOfflineInvalidate = vi.fn();
    const offlineClient = new HttpClient({
      baseUrl: "",
      fetchImpl: offlineFetch as unknown as typeof fetch,
      readCsrfCookie: () => null,
      onSessionInvalidated: onOfflineInvalidate,
    });
    offlineClient.set_access_token("token-before-network-drop");

    await offlineClient.logout();
    expect(offlineClient.get_access_token()).toBeNull();
    expect(onOfflineInvalidate).toHaveBeenCalledTimes(1);
  });

  it("extracts Retry-After seconds on 429 rate-limited responses", async () => {
    const fetchMock = vi.fn(async () =>
      json_response({ detail: "Too many login attempts" }, 429, { "Retry-After": "45" }),
    );
    const client = new HttpClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
    });

    await expect(
      client.login({ email: "dev.admin@ordura.example", password: "bad" }),
    ).rejects.toSatisfy(
      (err: unknown) =>
        is_api_error(err) &&
        err.code === "RATE_LIMITED" &&
        err.status === 429 &&
        err.retryAfterSeconds === 45,
    );
  });

  it("preserves query parameters via options.query across get_action_feed and sibling LiveApiClient calls (regression for normalize_api_path query stripping)", async () => {
    const requestedUrls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      requestedUrls.push(String(input));
      return json_response({});
    });
    const api = new LiveApiClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
    });
    const branchId = "17a07cc0-2bf1-4758-bf68-e5912b2a8958";
    const entityId = "11111111-1111-4111-8111-111111111111";
    const integrationId = "22222222-2222-4222-8222-222222222222";
    const userId = "33333333-3333-4333-8333-333333333333";
    const promoId = "44444444-4444-4444-8444-444444444444";

    await api.get_action_feed({
      branch_id: branchId,
      status: "PENDING",
      decision_type: "NEGATIVE_MARGIN",
      include_training: true,
    });
    await api.list_sync_events({
      integration_id: integrationId,
      entity_id: entityId,
      sync_status: "FAILED",
      entity_type: "MENU_ITEM",
      limit: 25,
    });
    await api.list_sync_states({
      integration_id: integrationId,
      entity_type: "MENU_ITEM",
      entity_id: entityId,
    });
    await api.list_catalog_audit_events(entityId);
    await api.get_user_permissions(userId, branchId);
    await api.get_promo_impact(promoId, branchId);

    expect(requestedUrls).toEqual([
      `/api/v1/actions/feed?branch_id=${branchId}&status=PENDING&decision_type=NEGATIVE_MARGIN&include_training=true`,
      `/api/v1/catalog/sync/events?integration_id=${integrationId}&entity_id=${entityId}&sync_status=FAILED&entity_type=MENU_ITEM&limit=25`,
      `/api/v1/catalog/sync/states?integration_id=${integrationId}&entity_type=MENU_ITEM&entity_id=${entityId}`,
      `/api/v1/catalog/audit-events?entity_id=${entityId}`,
      `/api/v1/permissions/users/${userId}?branch_id=${branchId}`,
      `/api/v1/promotions/${promoId}/impact?branch_id=${branchId}`,
    ]);
  });
});
