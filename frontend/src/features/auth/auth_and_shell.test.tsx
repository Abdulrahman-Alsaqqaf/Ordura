import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { OrduraApiClient } from "@/api/api_client";
import { create_network_api_error } from "@/api/api_error";
import type { CurrentUserResponse, TokenResponse } from "@/api/api_types";
import { LiveApiClient } from "@/api/live_api_client";
import { use_api_client } from "@/app/api_client_context";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { use_auth } from "@/features/auth";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_DEV_PASSWORD } from "@/mocks/mock_credentials";
import { MOCK_IDS } from "@/mocks/seed_fixtures";
import { sanaa_demo_catalog } from "@/features/forecasting/sanaa_demo_catalog";

it("keeps the Castle admin on its own menu in forecasts and analytics", async () => {
  const castle = sanaa_demo_catalog.find(r => r.slug === "sanaa-castle")!;
  const client = new MockApiClient();
  const admin = {
    id: "99999999-1111-4111-8111-111111111101", role: "RESTAURANT_ADMIN" as const,
    tenant_id: castle.tenantId, tenant_name: castle.name, assigned_branch_ids: [],
    email: "castle@ordura.example", full_name: "مدير القلعة", is_active: true,
  };
  vi.spyOn(client, "bootstrap_session").mockResolvedValue(admin);
  const { router } = render_f1_app({ apiClient: client, initialEntries: ["/forecasting"] });
  for (const path of ["/forecasting", "/analytics"]) {
    if (path === "/analytics") await act(async () => { await router.navigate(path); });
    const selector = await screen.findByRole("combobox", { name: "الصنف" });
    expect(Array.from((selector as HTMLSelectElement).options, option => option.value))
      .toEqual(castle.items.map(item => item.sku));
    expect(screen.queryByRole("combobox", { name: "الفرع" })).not.toBeInTheDocument();
    for (const other of sanaa_demo_catalog.filter(r => r !== castle)) {
      expect(document.body.textContent).not.toContain(other.name);
    }
    await userEvent.selectOptions(selector, castle.items[1]!.sku);
    expect(screen.getByText(/توصية العرض/)).toBeInTheDocument();
    expect(screen.getByText(/طريقة توقع الصنف/)).toBeInTheDocument();
  }
});

function json_response(body: unknown, status = 200, headers?: Record<string, string>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json",
      ...headers,
    },
  });
}

function render_f1_app(options: {
  readonly initialEntries?: string[];
  readonly dataMode?: "mock" | "live";
  readonly apiClient?: OrduraApiClient;
  readonly apiClientFactory?: (onSessionInvalidated: () => void) => OrduraApiClient;
  readonly queryClient?: ReturnType<typeof create_query_client>;
} = {}) {
  const queryClient = options.queryClient ?? create_query_client();
  const router = createMemoryRouter(create_app_routes(), {
    initialEntries: options.initialEntries ?? ["/"],
  });

  const view = render(
    <AppProviders
      env={{
        dataMode: options.dataMode ?? "mock",
        apiBaseUrl: "",
        appTitle: "ORDURA",
      }}
      queryClient={queryClient}
      apiClient={options.apiClient}
      apiClientFactory={options.apiClientFactory}
    >
      <RouterProvider router={router} />
    </AppProviders>,
  );

  return { ...view, router, queryClient };
}

describe("F1 Authentication, Role Guards & RTL Application Shell", () => {
  it("redirects unauthenticated root `/` to `/login` and hides Mock quick-fill accounts in Live Mode", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    // Ensure no ordura_csrf_token cookie exists
    document.cookie = "ordura_csrf_token=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";

    try {
      const { router } = render_f1_app({ initialEntries: ["/"], dataMode: "live" });

      await waitFor(() => {
        expect(router.state.location.pathname).toBe("/login");
      });

      expect(
        await screen.findByRole("heading", { name: /^تسجيل الدخول$/i }),
      ).toBeInTheDocument();
      // Live Mode MUST NOT call /refresh or /me when CSRF cookie is absent
      expect(fetchSpy).not.toHaveBeenCalled();
      // Login page MUST NOT show Quick Login / Demo labels / filler claims
      expect(
        screen.queryByText(/حسابات التطوير الاصطناعية|تعبئة سريعة|Demo|بيئة عرض|بيانات عرض|اتصال مشف/i),
      ).not.toBeInTheDocument();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("validates Login form inputs and displays safe Arabic errors for 401 and 429 Retry-After", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (url: string) => {
      if (url === "/api/v1/auth/login") {
        return json_response({ detail: "Too many attempts" }, 429, { "Retry-After": "30" });
      }
      return json_response({ detail: "Unexpected" }, 500);
    });

    const liveClient = new LiveApiClient({
      baseUrl: "",
      fetchImpl: fetchMock as unknown as typeof fetch,
      readCsrfCookie: () => null,
    });

    render_f1_app({ initialEntries: ["/login"], dataMode: "live", apiClient: liveClient });

    await waitFor(() => {
      expect(screen.getByLabelText(/البريد الإلكتروني/i)).toBeInTheDocument();
    });

    // Empty submit triggers client-side Zod validation without calling network
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));
    expect(await screen.findByText(/يرجى إدخال البريد الإلكتروني/i)).toBeInTheDocument();
    expect(screen.getByText(/يرجى إدخال كلمة المرور/i)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();

    // Valid form submission hitting 429 Retry-After displays wait seconds
    await user.type(screen.getByLabelText(/البريد الإلكتروني/i), "dev.admin@ordura.example");
    await user.type(screen.getByLabelText(/^كلمة المرور$/), "wrong-password");
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));

    expect(await screen.findByText(/30 ثانية/i)).toBeInTheDocument();

    // Generic 401 error displays non-enumerating Arabic message
    fetchMock.mockResolvedValueOnce(json_response({ detail: "Invalid email or password" }, 401));
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));
    expect(
      await screen.findByText(/البريد الإلكتروني أو كلمة المرور غير صحيحة، أو أن الحساب غير نشط/i),
    ).toBeInTheDocument();
  });

  it("logs in RESTAURANT_ADMIN, resumes protected deep link inside RTL AppShell, and blocks /platform-unavailable with 403", async () => {
    const user = userEvent.setup();
    const { router } = render_f1_app({
      initialEntries: ["/catalog/items"],
      dataMode: "mock",
    });

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });

    // Login form never shows Quick Login / Demo account shortcuts in any mode
    await user.type(await screen.findByLabelText(/البريد الإلكتروني/i), "dev.admin@ordura.example");
    await user.type(screen.getByLabelText(/^كلمة المرور$/i), MOCK_DEV_PASSWORD);
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/catalog/items");
    });

    expect((await screen.findAllByText(/مطعم ريدان للتراث والمندي/i)).length).toBeGreaterThan(0);
    await user.click(screen.getByRole("button", { name: /قائمة حساب المستخدم/i }));
    expect(screen.getAllByText(/مدير المطعم/i).length).toBeGreaterThan(0);
    await user.keyboard("{Escape}");
    expect(
      await screen.findByRole("heading", { name: /أصناف الكتالوج الموحد/i }),
    ).toBeInTheDocument();

    // Navigate inside AppShell to /orders and /analytics (coming soon placeholder with zero fake numbers)
    await user.click(screen.getByRole("link", { name: /^الطلبات$/i }));
    expect(
      await screen.findByRole("heading", { name: /الطلبات الموحدة/i }, { timeout: 4000 }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: /التوقعات والأداء/i }));
    expect(await screen.findByText("لا يوجد سجل تحليلي متاح لهذا الحساب.")).toBeInTheDocument();
    expect(screen.queryByText(/الشيباني جولدن/)).not.toBeInTheDocument();

    // Direct navigation to /analytics remains active even though duplicate sidebar item is hidden
    await router.navigate("/analytics");
    expect(await screen.findByText("لا يوجد سجل تحليلي متاح لهذا الحساب.")).toBeInTheDocument();
    expect(screen.queryByText(/قيمة الأصناف المطلوبة/)).not.toBeInTheDocument();

    // Restaurant Admin visiting /platform-unavailable sees ForbiddenScreen (403)
    await router.navigate("/platform-unavailable");
    expect(
      await screen.findByRole("heading", { name: /غير مصرّح بالوصول إلى هذه الصفحة/i }),
    ).toBeInTheDocument();
  });

  it("handles BRANCH_SUPERVISOR read-only catalog indicator and zero-branch override notice", async () => {
    const mockClient = new MockApiClient({
      initialUser: {
        id: MOCK_IDS.userAlphaSupervisor,
        email: "dev.supervisor@ordura.example",
        full_name: "مشرف بلا فروع",
        role: "BRANCH_SUPERVISOR",
        tenant_id: MOCK_IDS.tenantAlpha,
        tenant_name: "Synthetic Restaurant Alpha",
        is_active: true,
        assigned_branch_ids: [],
      },
    });

    const { router } = render_f1_app({
      initialEntries: ["/"],
      dataMode: "mock",
      apiClient: mockClient,
    });

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/dashboard");
    });

    expect(await screen.findByText(/بلا فروع مسندة/i)).toBeInTheDocument();
    expect(await screen.findByText(/لا توجد فروع مسندة لحسابك حالياً/i)).toBeInTheDocument();

    await router.navigate("/catalog/items");
    expect(await screen.findByText(/للقراءة فقط \(مشرف فرع\)/i)).toBeInTheDocument();
  });

  it("routes PLATFORM_SUPER_ADMIN strictly to /platform-unavailable with ZERO tenant API calls and supports logout", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient();
    const listOrdersSpy = vi.spyOn(mockClient, "list_orders");
    const listBranchesSpy = vi.spyOn(mockClient, "list_branches");
    const listCatalogSpy = vi.spyOn(mockClient, "list_catalog_items");

    const { router } = render_f1_app({
      initialEntries: ["/orders"],
      dataMode: "mock",
      apiClient: mockClient,
    });

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });

    await user.type(await screen.findByLabelText(/البريد الإلكتروني/i), "dev.superadmin@ordura.example");
    await user.type(screen.getByLabelText(/^كلمة المرور$/i), MOCK_DEV_PASSWORD);
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/platform-unavailable");
    });

    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: /بوابة إدارة المنصة غير مفعّلة في هذا الإصدار/i,
      }),
    ).toBeInTheDocument();

    // Direct navigation to a restaurant route bounces back immediately to /platform-unavailable
    await router.navigate("/orders");
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/platform-unavailable");
    });

    expect(listOrdersSpy).not.toHaveBeenCalled();
    expect(listBranchesSpy).not.toHaveBeenCalled();
    expect(listCatalogSpy).not.toHaveBeenCalled();

    // Logout from /platform-unavailable returns to /login cleanly
    const logoutButtons = await screen.findAllByRole("button", { name: /تسجيل الخروج/i });
    await user.click(logoutButtons[0]!);

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
    expect(await screen.findByText(/تم تسجيل الخروج بنجاح/i)).toBeInTheDocument();
  });

  it("fails closed to ForbiddenScreen without circular home link for any unrecognized role (e.g. DELIVERY_CASHIER, MIN-2)", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({
      initialUser: {
        id: "99999999-9999-4999-8999-999999999999",
        email: "unknown.role@ordura.example",
        full_name: "Unknown Role User",
        role: "DELIVERY_CASHIER",
        tenant_id: MOCK_IDS.tenantAlpha,
        tenant_name: "Synthetic Restaurant Alpha",
        is_active: true,
        assigned_branch_ids: [],
      },
    });

    const { router } = render_f1_app({
      initialEntries: ["/orders"],
      dataMode: "mock",
      apiClient: mockClient,
    });

    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: /غير مصرّح بالوصول إلى هذه الصفحة/i,
      }),
    ).toBeInTheDocument();
    // MIN-2: Unrecognized role MUST NOT get a circular home link back to /login -> /forbidden
    expect(screen.queryByRole("link", { name: /العودة إلى الرئيسية/i })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /تسجيل الخروج/i }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
  });

  it("bootstraps live session in order (POST /refresh -> GET /auth/me), stores token in memory only, and handles session expiration with cache clear", async () => {
    localStorage.clear();
    sessionStorage.clear();

    let failRefresh = false;
    const sampleToken: TokenResponse = {
      access_token: "live-bootstrapped-token",
      token_type: "bearer",
      expires_in: 900,
      user_id: MOCK_IDS.userAlphaAdmin,
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
    };
    const sampleUser: CurrentUserResponse = {
      id: MOCK_IDS.userAlphaAdmin,
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "Synthetic Restaurant Alpha",
      is_active: true,
      assigned_branch_ids: [],
    };

    const fetchMock = vi.fn(async (url: string) => {
      if (url === "/api/v1/auth/refresh") {
        if (failRefresh) {
          return json_response({ detail: "Session revoked" }, 401);
        }
        return json_response(sampleToken, 200);
      }
      if (url === "/api/v1/auth/me") {
        return json_response(sampleUser, 200);
      }
      if (url === "/api/v1/orders") {
        return json_response({ detail: "Token expired" }, 401);
      }
      return json_response({ detail: "Not found" }, 404);
    });

    vi.stubGlobal("fetch", fetchMock);
    document.cookie = "ordura_csrf_token=csrf-bootstrap-ok; path=/";

    const queryClient = create_query_client();
    let capturedClient: OrduraApiClient | null = null;

    function ClientCapture() {
      capturedClient = use_api_client();
      return null;
    }

    const appRouter = createMemoryRouter(create_app_routes(), { initialEntries: ["/"] });

    try {
      render(
        <AppProviders
          env={{ dataMode: "live", apiBaseUrl: "", appTitle: "ORDURA" }}
          queryClient={queryClient}
        >
          <ClientCapture />
          <RouterProvider router={appRouter} />
        </AppProviders>,
      );

      await waitFor(() => {
        expect(appRouter.state.location.pathname).toBe("/dashboard");
      });

      // Verify token is strictly in-memory (NEVER in localStorage/sessionStorage)
      expect(localStorage.length).toBe(0);
      expect(sessionStorage.length).toBe(0);
      expect(capturedClient).toBeInstanceOf(LiveApiClient);
      expect((capturedClient as unknown as LiveApiClient).http.get_access_token()).toBe(
        "live-bootstrapped-token",
      );

      // Seed tenant query data into QueryClient, then trigger an expired-session 401 + failed refresh
      queryClient.setQueryData(["orders", "list"], { items: ["alpha-order"] });
      expect(queryClient.getQueryData(["orders", "list"])).toEqual({ items: ["alpha-order"] });
      expect(queryClient.getQueryCache().getAll().length).toBeGreaterThanOrEqual(1);

      failRefresh = true;
      await expect(capturedClient!.list_orders()).rejects.toThrow();

      // Session expiration MUST clear QueryClient cache, clear token, and redirect to /login with Session Expired banner
      await waitFor(() => {
        expect(appRouter.state.location.pathname).toBe("/login");
      });
      expect(queryClient.getQueryCache().getAll().length).toBe(0);
      expect(
        await screen.findByText(/انتهت صلاحية الجلسة/i),
      ).toBeInTheDocument();
    } finally {
      appRouter.dispose();
      document.cookie = "ordura_csrf_token=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
      vi.unstubAllGlobals();
    }
  });

  it("clears QueryClient when switching tenants via Logout and via direct login without prior Logout (O-3)", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();

    // Part A: Logout (even if server returns 403) clears QueryClient before Beta Admin logs in
    const mockClient = new MockApiClient();
    const { router } = render_f1_app({
      initialEntries: ["/login"],
      dataMode: "mock",
      apiClient: mockClient,
      queryClient,
    });

    await waitFor(() => {
      expect(screen.getByLabelText(/البريد الإلكتروني/i)).toBeInTheDocument();
    });

    await user.type(screen.getByLabelText(/البريد الإلكتروني/i), "dev.admin@ordura.example");
    await user.type(screen.getByLabelText(/^كلمة المرور$/i), MOCK_DEV_PASSWORD);
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/dashboard");
    });
    const accountMenuBtn = await screen.findByRole("button", { name: /قائمة حساب المستخدم/i });

    queryClient.setQueryData(["orders", "alpha-secret"], { tenant: "alpha" });
    expect(queryClient.getQueryData(["orders", "alpha-secret"])).toEqual({ tenant: "alpha" });

    // Logout via account menu -> clears QueryClient and redirects to /login
    await user.click(accountMenuBtn);
    await user.click(await screen.findByRole("menuitem", { name: /تسجيل الخروج/i }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
    expect(queryClient.getQueryData(["orders", "alpha-secret"])).toBeUndefined();

    // Login as Beta Admin
    await user.type(await screen.findByLabelText(/البريد الإلكتروني/i), "dev.beta.admin@ordura.example");
    await user.type(screen.getByLabelText(/^كلمة المرور$/i), MOCK_DEV_PASSWORD);
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/dashboard");
    });
    expect((await screen.findAllByText(/مطبخ شيبام الشعبي/i)).length).toBeGreaterThan(0);
    expect(queryClient.getQueryData(["orders", "alpha-secret"])).toBeUndefined();
  });

  it("clears previous user cache on direct AuthProvider.login account switch without prior logout (O-3)", async () => {
    const queryClient = create_query_client();
    let capturedAuth: ReturnType<typeof use_auth> | null = null;

    function AuthHarness() {
      capturedAuth = use_auth();
      return <span>{capturedAuth.user?.tenant_name ?? "none"}</span>;
    }

    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
      >
        <AuthHarness />
      </AppProviders>,
    );

    await waitFor(() => {
      expect(capturedAuth?.status).toBe("unauthenticated");
    });

    await capturedAuth!.login({
      email: "dev.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });
    await waitFor(() => {
      expect(screen.getByText("مطعم ريدان للتراث والمندي")).toBeInTheDocument();
    });

    queryClient.setQueryData(["orders", "alpha-cached"], { items: ["alpha-only"] });
    expect(queryClient.getQueryData(["orders", "alpha-cached"])).toBeDefined();

    // Directly login as Beta Admin WITHOUT calling logout() first
    await capturedAuth!.login({
      email: "dev.beta.admin@ordura.example",
      password: MOCK_DEV_PASSWORD,
    });

    await waitFor(() => {
      expect(screen.getByText("مطبخ شيبام الشعبي")).toBeInTheDocument();
    });
    expect(queryClient.getQueryData(["orders", "alpha-cached"])).toBeUndefined();
  });

  it("displays AuthLoadingScreen without flashing /login while Session Bootstrap is in progress", async () => {
    let resolveBootstrap!: (user: CurrentUserResponse | null) => void;
    const mockClient = new MockApiClient();
    vi.spyOn(mockClient, "bootstrap_session").mockImplementation(
      () =>
        new Promise<CurrentUserResponse | null>((resolve) => {
          resolveBootstrap = resolve;
        }),
    );

    const { router } = render_f1_app({
      initialEntries: ["/orders"],
      dataMode: "mock",
      apiClient: mockClient,
    });

    expect(screen.getByRole("status")).toBeInTheDocument();
    expect(screen.getByText(/جارٍ التحقق من حالة الجلسة/i)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /تسجيل الدخول/i })).not.toBeInTheDocument();

    resolveBootstrap({
      id: MOCK_IDS.userAlphaAdmin,
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "Synthetic Restaurant Alpha",
      is_active: true,
      assigned_branch_ids: [],
    });

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/orders");
      expect(screen.getByRole("heading", { name: /الطلبات الموحدة/i })).toBeInTheDocument();
    });
  });

  it("stays on the page and reconnects when the server is unreachable during Session Bootstrap", async () => {
    const mockClient = new MockApiClient();
    const bootstrap = vi
      .spyOn(mockClient, "bootstrap_session")
      .mockRejectedValueOnce(create_network_api_error("/api/v1/auth/refresh"))
      .mockResolvedValueOnce({
        id: MOCK_IDS.userAlphaAdmin,
        email: "dev.admin@ordura.example",
        full_name: "طارق باوزير",
        role: "RESTAURANT_ADMIN",
        tenant_id: MOCK_IDS.tenantAlpha,
        tenant_name: "Synthetic Restaurant Alpha",
        is_active: true,
        assigned_branch_ids: [],
      });
    const { router } = render_f1_app({
      initialEntries: ["/orders"],
      dataMode: "mock",
      apiClient: mockClient,
    });

    expect(await screen.findByText(/تعذر الاتصال بالخادم/)).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/orders");

    await userEvent.click(screen.getByRole("button", { name: "إعادة المحاولة الآن" }));
    expect(await screen.findByRole("heading", { name: /الطلبات الموحدة/i })).toBeInTheDocument();
    expect(bootstrap).toHaveBeenCalledTimes(2);
  });

  it("retries Session Bootstrap by itself after a temporary failure", async () => {
    vi.useFakeTimers();
    try {
      const mockClient = new MockApiClient();
      const bootstrap = vi
        .spyOn(mockClient, "bootstrap_session")
        .mockRejectedValueOnce(create_network_api_error("/api/v1/auth/refresh"))
        .mockResolvedValueOnce(null);
      const { router } = render_f1_app({ initialEntries: ["/orders"], apiClient: mockClient });
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      expect(bootstrap).toHaveBeenCalledTimes(1);
      await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
      expect(bootstrap).toHaveBeenCalledTimes(2);
      expect(router.state.location.pathname).toBe("/login");
    } finally {
      vi.useRealTimers();
    }
  });

  it("opens and closes responsive mobile navigation drawer with dialog semantics, focus management, and Escape dismissal (MIN-4)", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({
      initialUser: {
        id: MOCK_IDS.userAlphaAdmin,
        email: "dev.admin@ordura.example",
        full_name: "طارق باوزير",
        role: "RESTAURANT_ADMIN",
        tenant_id: MOCK_IDS.tenantAlpha,
        tenant_name: "Synthetic Restaurant Alpha",
        is_active: true,
        assigned_branch_ids: [],
      },
    });

    render_f1_app({
      initialEntries: ["/orders"],
      dataMode: "mock",
      apiClient: mockClient,
    });

    expect(
      await screen.findByRole("heading", { name: /الطلبات الموحدة/i }),
    ).toBeInTheDocument();

    const openDrawerBtn = screen.getByRole("button", { name: /فتح القائمة الجانبية/i });
    await user.click(openDrawerBtn);

    const dialog = screen.getByRole("dialog", { name: /القائمة الجانبية للجوال/i });
    expect(dialog).toBeInTheDocument();
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(document.body.style.overflow).toBe("hidden");

    const closeBtn = screen.getByRole("button", { name: /إغلاق القائمة الجانبية/i });
    expect(closeBtn).toHaveFocus();

    // Dismiss via Escape key and confirm focus restores to opener button + scroll unlocks
    await user.keyboard("{Escape}");
    expect(
      screen.queryByRole("dialog", { name: /القائمة الجانبية للجوال/i }),
    ).not.toBeInTheDocument();
    expect(openDrawerBtn).toHaveFocus();
    expect(document.body.style.overflow).toBe("");
  });

  it("enforces physical RTL/LTR input padding, aria-describedby error linking, and password toggle accessibility (MAJ-3 & MIN-4)", async () => {
    const user = userEvent.setup();
    render_f1_app({ initialEntries: ["/login"], dataMode: "mock" });

    const emailInput = await screen.findByLabelText(/البريد الإلكتروني/i);
    const passwordInput = screen.getByLabelText(/^كلمة المرور$/);

    // MAJ-3: dir="ltr" inputs MUST use physical pr-9 / pl-3 / pl-11 instead of inverted ps-9 / pe-10
    expect(emailInput).toHaveAttribute("dir", "ltr");
    expect(emailInput.className).toContain("pr-9");
    expect(emailInput.className).toContain("pl-3");
    expect(emailInput.className).not.toMatch(/\bps-|\bpe-/);

    expect(passwordInput).toHaveAttribute("dir", "ltr");
    expect(passwordInput.className).toContain("pr-9");
    expect(passwordInput.className).toContain("pl-11");
    expect(passwordInput.className).not.toMatch(/\bps-|\bpe-/);

    // MIN-4: Toggle password visibility updates input type & aria-pressed
    const toggleBtn = screen.getByRole("button", { name: /إظهار كلمة المرور/i });
    expect(toggleBtn).toHaveAttribute("aria-pressed", "false");
    expect(passwordInput).toHaveAttribute("type", "password");

    await user.click(toggleBtn);
    expect(passwordInput).toHaveAttribute("type", "text");
    expect(screen.getByRole("button", { name: /إخفاء كلمة المرور/i })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    // MIN-4: Validation errors bind via aria-describedby
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));
    await waitFor(() => {
      expect(emailInput).toHaveAttribute("aria-describedby", "login-email-error");
      expect(passwordInput).toHaveAttribute("aria-describedby", "login-password-error");
    });
    expect(document.getElementById("login-email-error")).toHaveTextContent(
      /يرجى إدخال البريد الإلكتروني/i,
    );
    expect(document.getElementById("login-password-error")).toHaveTextContent(
      /يرجى إدخال كلمة المرور/i,
    );
  });

  it("distinguishes 403 Origin error on POST /login from 403 inactive-account error on GET /auth/me (MIN-3)", async () => {
    const user = userEvent.setup();
    let scenario: "login_403" | "me_403" = "login_403";
    let capturedClient: LiveApiClient | null = null;

    const sampleToken: TokenResponse = {
      access_token: "token-before-me-403",
      token_type: "bearer",
      expires_in: 900,
      user_id: MOCK_IDS.userAlphaAdmin,
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
    };

    const fetchMock = vi.fn(async (url: string) => {
      if (url === "/api/v1/auth/login") {
        if (scenario === "login_403") {
          return json_response({ detail: "Origin not allowed" }, 403);
        }
        return json_response(sampleToken, 200);
      }
      if (url === "/api/v1/auth/me") {
        return json_response({ detail: "Inactive user account" }, 403);
      }
      return json_response({ detail: "Not found" }, 404);
    });

    render_f1_app({
      initialEntries: ["/login"],
      dataMode: "live",
      apiClientFactory: (onSessionInvalidated) => {
        capturedClient = new LiveApiClient({
          baseUrl: "",
          fetchImpl: fetchMock as unknown as typeof fetch,
          readCsrfCookie: () => null,
          onSessionInvalidated,
        });
        return capturedClient;
      },
    });

    await user.type(await screen.findByLabelText(/البريد الإلكتروني/i), "dev.admin@ordura.example");
    await user.type(screen.getByLabelText(/^كلمة المرور$/), "SomePassword!123");
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));

    expect(
      await screen.findByText(/تعذّر التحقق من صلاحية مصدر الطلب/i),
    ).toBeInTheDocument();

    // Now simulate POST /login 200 followed by GET /auth/me 403 (inactive account)
    scenario = "me_403";
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));

    expect(await screen.findByText(/حسابك غير نشط حالياً/i)).toBeInTheDocument();
    expect(capturedClient!.http.get_access_token()).toBeNull();
  });

  it("prevents Split-Brain state on failed login during an active session in BOTH LiveApiClient and MockApiClient (MAJ-4)", async () => {
    // Part A: LiveApiClient via AppProviders apiClientFactory (OBS-3)
    const liveQueryClient = create_query_client();
    let liveAuth: ReturnType<typeof use_auth> | null = null;
    let liveClient: LiveApiClient | null = null;
    let loginAttempt = 0;

    const alphaToken: TokenResponse = {
      access_token: "alpha-live-token",
      token_type: "bearer",
      expires_in: 900,
      user_id: MOCK_IDS.userAlphaAdmin,
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
    };
    const alphaUser: CurrentUserResponse = {
      id: MOCK_IDS.userAlphaAdmin,
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "Synthetic Restaurant Alpha",
      is_active: true,
      assigned_branch_ids: [],
    };

    const liveFetch = vi.fn(async (url: string) => {
      if (url === "/api/v1/auth/login") {
        loginAttempt += 1;
        if (loginAttempt === 1) {
          return json_response(alphaToken, 200);
        }
        return json_response({ detail: "Invalid email or password" }, 401);
      }
      if (url === "/api/v1/auth/me") {
        return json_response(alphaUser, 200);
      }
      return json_response({ detail: "Unexpected" }, 404);
    });

    function LiveHarness() {
      liveAuth = use_auth();
      return (
        <div>
          <span data-testid="live-status">{liveAuth.status}</span>
          <span data-testid="live-user">{liveAuth.user?.email ?? "none"}</span>
        </div>
      );
    }

    const liveView = render(
      <AppProviders
        env={{ dataMode: "live", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={liveQueryClient}
        apiClientFactory={(onSessionInvalidated) => {
          liveClient = new LiveApiClient({
            baseUrl: "",
            fetchImpl: liveFetch as unknown as typeof fetch,
            readCsrfCookie: () => null,
            onSessionInvalidated,
          });
          return liveClient;
        }}
      >
        <LiveHarness />
      </AppProviders>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("live-status")).toHaveTextContent("unauthenticated");
    });

    await liveAuth!.login({ email: "dev.admin@ordura.example", password: "ok" });
    await waitFor(() => {
      expect(screen.getByTestId("live-status")).toHaveTextContent("authenticated");
      expect(screen.getByTestId("live-user")).toHaveTextContent("dev.admin@ordura.example");
    });
    liveQueryClient.setQueryData(["orders", "alpha"], { items: ["alpha-order"] });

    // Attempt direct switch with WRONG password -> MUST NOT leave AuthProvider authenticated with null token
    await expect(
      liveAuth!.login({ email: "dev.beta.admin@ordura.example", password: "wrong-password" }),
    ).rejects.toThrow();

    await waitFor(() => {
      expect(screen.getByTestId("live-status")).toHaveTextContent("unauthenticated");
      expect(screen.getByTestId("live-user")).toHaveTextContent("none");
    });
    expect(liveClient!.http.get_access_token()).toBeNull();
    expect(liveQueryClient.getQueryCache().getAll().length).toBe(0);
    liveView.unmount();

    // Part B: MockApiClient MUST exhibit identical fail-closed behavior
    const mockQueryClient = create_query_client();
    let mockAuth: ReturnType<typeof use_auth> | null = null;
    let mockClient: MockApiClient | null = null;

    function MockHarness() {
      mockAuth = use_auth();
      return (
        <div>
          <span data-testid="mock-status">{mockAuth.status}</span>
          <span data-testid="mock-user">{mockAuth.user?.email ?? "none"}</span>
        </div>
      );
    }

    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={mockQueryClient}
        apiClientFactory={(onSessionInvalidated) => {
          mockClient = new MockApiClient({ onSessionInvalidated });
          return mockClient;
        }}
      >
        <MockHarness />
      </AppProviders>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("mock-status")).toHaveTextContent("unauthenticated");
    });

    await mockAuth!.login({ email: "dev.admin@ordura.example", password: MOCK_DEV_PASSWORD });
    await waitFor(() => {
      expect(screen.getByTestId("mock-status")).toHaveTextContent("authenticated");
    });
    mockQueryClient.setQueryData(["orders", "alpha"], { items: ["alpha-order"] });

    await expect(
      mockAuth!.login({ email: "dev.beta.admin@ordura.example", password: "wrong-password" }),
    ).rejects.toThrow();

    await waitFor(() => {
      expect(screen.getByTestId("mock-status")).toHaveTextContent("unauthenticated");
      expect(screen.getByTestId("mock-user")).toHaveTextContent("none");
    });
    expect(await mockClient!.bootstrap_session()).toBeNull();
    expect(mockQueryClient.getQueryCache().getAll().length).toBe(0);
  });

  it("isolates a slow overlapping logout from a newer User B login and still detects later User B session expiration (MAJ-4 Deferred Promises)", async () => {
    let resolveSlowLogout!: (response: Response) => void;
    let liveClient: LiveApiClient | null = null;
    let authHandle: ReturnType<typeof use_auth> | null = null;

    const userAToken: TokenResponse = {
      access_token: "user-a-token",
      token_type: "bearer",
      expires_in: 900,
      user_id: MOCK_IDS.userAlphaAdmin,
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
    };
    const userBToken: TokenResponse = {
      access_token: "user-b-token",
      token_type: "bearer",
      expires_in: 900,
      user_id: MOCK_IDS.userBetaAdmin,
      email: "dev.beta.admin@ordura.example",
      full_name: "سالم الدوسري",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantBeta,
    };
    const userAProfile: CurrentUserResponse = {
      id: MOCK_IDS.userAlphaAdmin,
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "Synthetic Restaurant Alpha",
      is_active: true,
      assigned_branch_ids: [],
    };
    const userBProfile: CurrentUserResponse = {
      id: MOCK_IDS.userBetaAdmin,
      email: "dev.beta.admin@ordura.example",
      full_name: "سالم الدوسري",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantBeta,
      tenant_name: "Synthetic Restaurant Beta",
      is_active: true,
      assigned_branch_ids: [],
    };

    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url === "/api/v1/auth/login") {
        const parsed = JSON.parse(String(init?.body ?? "{}")) as { email?: string };
        return Promise.resolve(
          json_response(
            parsed.email === "dev.beta.admin@ordura.example" ? userBToken : userAToken,
            200,
          ),
        );
      }
      if (url === "/api/v1/auth/me") {
        const authHeader = (init?.headers as Headers).get("Authorization");
        return Promise.resolve(
          json_response(
            authHeader === "Bearer user-b-token" ? userBProfile : userAProfile,
            200,
          ),
        );
      }
      if (url === "/api/v1/auth/logout") {
        return new Promise<Response>((resolve) => {
          resolveSlowLogout = resolve;
        });
      }
      if (url === "/api/v1/orders") {
        return Promise.resolve(json_response({ detail: "Token expired" }, 401));
      }
      if (url === "/api/v1/auth/refresh") {
        return Promise.resolve(json_response({ detail: "Refresh revoked" }, 401));
      }
      return Promise.resolve(json_response({ detail: "Not found" }, 404));
    });

    function ConcurrencyHarness() {
      authHandle = use_auth();
      return (
        <div>
          <span data-testid="c-status">{authHandle.status}</span>
          <span data-testid="c-user">{authHandle.user?.email ?? "none"}</span>
          <span data-testid="c-notice">{authHandle.notice ?? "none"}</span>
          <span data-testid="c-logging-out">{String(authHandle.isLoggingOut)}</span>
        </div>
      );
    }

    render(
      <AppProviders
        env={{ dataMode: "live", apiBaseUrl: "", appTitle: "ORDURA" }}
        apiClientFactory={(onSessionInvalidated) => {
          liveClient = new LiveApiClient({
            baseUrl: "",
            fetchImpl: fetchMock as unknown as typeof fetch,
            readCsrfCookie: () => "csrf-concurrent",
            onSessionInvalidated,
          });
          return liveClient;
        }}
      >
        <ConcurrencyHarness />
      </AppProviders>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("c-status")).toHaveTextContent("unauthenticated");
    });

    // 1. User A logs in
    await authHandle!.login({ email: "dev.admin@ordura.example", password: "ok" });
    await waitFor(() => {
      expect(screen.getByTestId("c-user")).toHaveTextContent("dev.admin@ordura.example");
    });

    // 2. User A starts logout (network response held pending)
    const slowLogoutPromise = authHandle!.logout();
    await vi.waitFor(() => {
      expect(resolveSlowLogout).toBeTypeOf("function");
    });

    // 3. Before User A's /logout settles, User B logs in cleanly
    await authHandle!.login({ email: "dev.beta.admin@ordura.example", password: "ok" });
    await waitFor(() => {
      expect(screen.getByTestId("c-status")).toHaveTextContent("authenticated");
      expect(screen.getByTestId("c-user")).toHaveTextContent("dev.beta.admin@ordura.example");
      expect(screen.getByTestId("c-logging-out")).toHaveTextContent("false");
    });

    // 4. Slow User A /logout now finishes -> MUST NOT clobber User B's state or token
    resolveSlowLogout(json_response({ status: "logged_out" }, 200));
    await slowLogoutPromise;

    expect(screen.getByTestId("c-status")).toHaveTextContent("authenticated");
    expect(screen.getByTestId("c-user")).toHaveTextContent("dev.beta.admin@ordura.example");
    expect(screen.getByTestId("c-notice")).toHaveTextContent("none");
    expect(liveClient!.http.get_access_token()).toBe("user-b-token");

    // 5. Subsequent genuine expiration of User B's session MUST still transition to session_expired
    await expect(liveClient!.list_orders()).rejects.toThrow();
    await waitFor(() => {
      expect(screen.getByTestId("c-status")).toHaveTextContent("unauthenticated");
      expect(screen.getByTestId("c-notice")).toHaveTextContent("session_expired");
    });
  });

  it("clears QueryClient, token, and redirects to /login even when server /logout returns 403 via AppShell button (MIN-6)", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    let liveClient: LiveApiClient | null = null;

    const alphaToken: TokenResponse = {
      access_token: "live-token-for-logout-403",
      token_type: "bearer",
      expires_in: 900,
      user_id: MOCK_IDS.userAlphaAdmin,
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
    };
    const alphaUser: CurrentUserResponse = {
      id: MOCK_IDS.userAlphaAdmin,
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "Synthetic Restaurant Alpha",
      is_active: true,
      assigned_branch_ids: [],
    };

    const fetchMock = vi.fn(async (url: string) => {
      if (url === "/api/v1/auth/refresh") {
        return json_response(alphaToken, 200);
      }
      if (url === "/api/v1/auth/me") {
        return json_response(alphaUser, 200);
      }
      if (url === "/api/v1/auth/logout") {
        return json_response({ detail: "CSRF mismatch" }, 403);
      }
      return json_response({ detail: "Not found" }, 404);
    });

    const { router } = render_f1_app({
      initialEntries: ["/orders"],
      dataMode: "live",
      queryClient,
      apiClientFactory: (onSessionInvalidated) => {
        liveClient = new LiveApiClient({
          baseUrl: "",
          fetchImpl: fetchMock as unknown as typeof fetch,
          readCsrfCookie: () => "csrf-present",
          onSessionInvalidated,
        });
        return liveClient;
      },
    });

    const accountMenuBtn = await screen.findByRole("button", { name: /قائمة حساب المستخدم/i });
    queryClient.setQueryData(["orders", "live-alpha"], { items: ["order-1"] });

    await user.click(accountMenuBtn);
    await user.click(await screen.findByRole("menuitem", { name: /تسجيل الخروج/i }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
    expect(await screen.findByText(/تم تسجيل الخروج بنجاح/i)).toBeInTheDocument();
    expect(liveClient!.http.get_access_token()).toBeNull();
    expect(queryClient.getQueryCache().getAll().length).toBe(0);
  });

  it("handles failed Live Session Bootstrap (401 on /refresh with CSRF cookie) cleanly without false session_expired banner (MIN-6)", async () => {
    const calls: string[] = [];
    const fetchMock = vi.fn(async (url: string) => {
      calls.push(url);
      if (url === "/api/v1/auth/refresh") {
        return json_response({ detail: "Expired refresh cookie" }, 401);
      }
      return json_response({ detail: "Unexpected" }, 500);
    });

    const { router } = render_f1_app({
      initialEntries: ["/orders"],
      dataMode: "live",
      apiClientFactory: (onSessionInvalidated) =>
        new LiveApiClient({
          baseUrl: "",
          fetchImpl: fetchMock as unknown as typeof fetch,
          readCsrfCookie: () => "stale-csrf-cookie",
          onSessionInvalidated,
        }),
    });

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
    expect(
      await screen.findByRole("heading", { name: /^تسجيل الدخول$/i }),
    ).toBeInTheDocument();
    // Strictly called /refresh ONCE and never /me or a retry
    expect(calls).toEqual(["/api/v1/auth/refresh"]);
    // MUST NOT display a misleading "session expired" banner on cold boot
    expect(screen.queryByText(/انتهت صلاحية الجلسة/i)).not.toBeInTheDocument();
  });

  it("redirects already-authenticated users away from /login via RequireGuest and dismisses stale login banners on interaction (MIN-5 & MIN-6)", async () => {
    // Part A: Authenticated user visiting /login directly is redirected by RequireGuest
    const authClient = new MockApiClient({
      initialUser: {
        id: MOCK_IDS.userAlphaAdmin,
        email: "dev.admin@ordura.example",
        full_name: "طارق باوزير",
        role: "RESTAURANT_ADMIN",
        tenant_id: MOCK_IDS.tenantAlpha,
        tenant_name: "Synthetic Restaurant Alpha",
        is_active: true,
        assigned_branch_ids: [],
      },
    });
    const authView = render_f1_app({
      initialEntries: ["/login"],
      dataMode: "mock",
      apiClient: authClient,
    });
    await waitFor(() => {
      expect(authView.router.state.location.pathname).toBe("/dashboard");
    });
    authView.unmount();

    // Part B: location.state.reason banner stays dismissed after interaction even when submitError clears (MIN-5)
    const user = userEvent.setup();
    const router = createMemoryRouter(create_app_routes(), {
      initialEntries: [
        {
          pathname: "/login",
          state: { reason: "session_expired" },
        },
      ],
    });
    render(
      <AppProviders env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}>
        <RouterProvider router={router} />
      </AppProviders>,
    );

    expect(await screen.findByText(/انتهت صلاحية الجلسة/i)).toBeInTheDocument();
    await user.type(screen.getByLabelText(/البريد الإلكتروني/i), "dev.admin@ordura.example");
    await user.type(screen.getByLabelText(/^كلمة المرور$/i), "wrong-password");
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));
    expect(screen.queryByText(/انتهت صلاحية الجلسة/i)).not.toBeInTheDocument();
  });

  it("Scenario A (Logout 401 Race): fires ZERO post-logout protected requests or 401s when logging out from /catalog/mappings after initial queries settle", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    let liveClient: LiveApiClient | null = null;
    let csrfCookie: string | null = null;
    let sessionRevoked = false;
    let logoutStarted = false;

    const requestLog: Array<{
      readonly phase: "before_logout" | "after_logout";
      readonly method: string;
      readonly url: string;
      readonly status: number;
    }> = [];

    const alphaToken: TokenResponse = {
      access_token: "live-alpha-token-scenario-a",
      token_type: "bearer",
      expires_in: 900,
      user_id: MOCK_IDS.userAlphaAdmin,
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
    };
    const alphaUser: CurrentUserResponse = {
      id: MOCK_IDS.userAlphaAdmin,
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "Synthetic Restaurant Alpha",
      is_active: true,
      assigned_branch_ids: [],
    };
    const sampleStore = {
      id: "11111111-1111-4111-8111-111111111001",
      integration_id: MOCK_IDS.integrationAlphaA,
      source_id: MOCK_IDS.partnerA,
      source_code: "mock_partner_a",
      source_name: "Synthetic Mock Partner A",
      branch_id: MOCK_IDS.branchAlpha01,
      branch_code: "ALP-RYD-01",
      branch_name: "Branch Alpha-Main",
      external_store_id: "MOCK-A-STORE-101",
      is_active: true,
      branch_is_active: true,
      integration_is_active: true,
    };
    const sampleItem = {
      id: "22222222-2222-4222-8222-222222222001",
      internal_sku: "ALP-SKU-001",
      canonical_name_ar: "مندي لحم ألفا",
      canonical_name_en: "Alpha Lamb Mandi",
      category: "أطباق رئيسية",
      is_active: true,
      created_at: "2026-12-26T10:00:00Z",
      updated_at: "2026-12-26T10:00:00Z",
    };
    const sampleMapping = {
      id: "33333333-3333-4333-8333-333333333001",
      integration_id: MOCK_IDS.integrationAlphaA,
      source_id: MOCK_IDS.partnerA,
      source_code: "mock_partner_a",
      source_name: "Synthetic Mock Partner A",
      branch_id: MOCK_IDS.branchAlpha01,
      branch_code: "ALP-RYD-01",
      branch_name: "Branch Alpha-Main",
      external_store_id: "MOCK-A-STORE-101",
      match_method: "EXTERNAL_ID",
      external_item_id: "EXT-ALP-101",
      normalized_name_key: null,
      menu_item_id: sampleItem.id,
      menu_item_sku: sampleItem.internal_sku,
      menu_item_name_ar: sampleItem.canonical_name_ar,
      menu_item_is_active: true,
      is_active: true,
      created_at: "2026-12-26T10:00:00Z",
      updated_at: "2026-12-26T10:00:00Z",
    };

    const record = (method: string, url: string, status: number) => {
      requestLog.push({
        phase: logoutStarted ? "after_logout" : "before_logout",
        method,
        url,
        status,
      });
    };

    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      const method = (init?.method ?? "GET").toUpperCase();
      const authHeader = (init?.headers as Headers | undefined)?.get("Authorization") ?? "";
      const hasValidBearer = !sessionRevoked && authHeader === `Bearer ${alphaToken.access_token}`;

      if (url === "/api/v1/auth/login" && method === "POST") {
        csrfCookie = "csrf-scenario-a";
        sessionRevoked = false;
        record(method, url, 200);
        return json_response(alphaToken, 200);
      }
      if (url === "/api/v1/auth/logout" && method === "POST") {
        sessionRevoked = true;
        csrfCookie = null;
        record(method, url, 200);
        return json_response({ status: "logged_out" }, 200);
      }
      if (url === "/api/v1/auth/refresh" && method === "POST") {
        const status = sessionRevoked ? 401 : 200;
        record(method, url, status);
        return status === 200
          ? json_response(alphaToken, 200)
          : json_response({ detail: "Session revoked" }, 401);
      }

      // Enforce real 401 Unauthorized (never suppress or fake-succeed 401s)
      if (!hasValidBearer) {
        record(method, url, 401);
        return json_response({ detail: "Not authenticated" }, 401);
      }

      if (url === "/api/v1/auth/me") {
        record(method, url, 200);
        return json_response(alphaUser, 200);
      }
      if (url.startsWith("/api/v1/catalog/stores")) {
        record(method, url, 200);
        return json_response([sampleStore], 200);
      }
      if (url.startsWith("/api/v1/catalog/mappings")) {
        record(method, url, 200);
        return json_response(
          { items: [sampleMapping], total: 1, page: 1, page_size: 20, total_pages: 1 },
          200,
        );
      }
      if (url.startsWith("/api/v1/catalog/items")) {
        record(method, url, 200);
        return json_response(
          { items: [sampleItem], total: 1, page: 1, page_size: 100, total_pages: 1 },
          200,
        );
      }
      record(method, url, 404);
      return json_response({ detail: "Not found" }, 404);
    });

    const { router } = render_f1_app({
      initialEntries: ["/catalog/mappings"],
      dataMode: "live",
      queryClient,
      apiClientFactory: (onSessionInvalidated) => {
        liveClient = new LiveApiClient({
          baseUrl: "",
          fetchImpl: fetchMock as unknown as typeof fetch,
          readCsrfCookie: () => csrfCookie,
          onSessionInvalidated,
        });
        return liveClient;
      },
    });

    // 1. Log in and resume protected deep link /catalog/mappings
    await user.type(
      await screen.findByLabelText(/البريد الإلكتروني/i, undefined, { timeout: 4000 }),
      "dev.admin@ordura.example",
    );
    await user.type(screen.getByLabelText(/^كلمة المرور$/i), "SyntheticLivePw!2026");
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));

    await waitFor(
      () => {
        expect(router.state.location.pathname).toBe("/catalog/mappings");
      },
      { timeout: 4000 },
    );

    // 2. Wait until ALL 3 initial catalog queries settle completely
    await waitFor(
      () => {
        expect(screen.getAllByText("EXT-ALP-101").length).toBeGreaterThan(0);
        expect(
          requestLog.some((r) => r.url.startsWith("/api/v1/catalog/stores") && r.status === 200),
        ).toBe(true);
        expect(
          requestLog.some((r) => r.url.startsWith("/api/v1/catalog/mappings") && r.status === 200),
        ).toBe(true);
        expect(
          requestLog.some((r) => r.url.startsWith("/api/v1/catalog/items") && r.status === 200),
        ).toBe(true);
      },
      { timeout: 4000 },
    );
    expect(queryClient.getQueryCache().getAll().length).toBeGreaterThan(0);

    // 3. Open account menu, record explicit logout-start marker, and click Logout
    await user.click(screen.getByRole("button", { name: /قائمة حساب المستخدم/i }));
    const logoutMenuItem = await screen.findByRole("menuitem", { name: /تسجيل الخروج/i });

    logoutStarted = true;
    await user.click(logoutMenuItem);

    // 4. Verify clean redirect to /login, cleared session/cache, and ZERO post-logout protected calls or 401s
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
    expect(await screen.findByText(/تم تسجيل الخروج بنجاح/i)).toBeInTheDocument();
    expect(liveClient!.http.get_access_token()).toBeNull();
    expect(queryClient.getQueryCache().getAll().length).toBe(0);

    const afterLogoutRequests = requestLog.filter((r) => r.phase === "after_logout");
    expect(afterLogoutRequests).toEqual([
      { phase: "after_logout", method: "POST", url: "/api/v1/auth/logout", status: 200 },
    ]);
    expect(requestLog.filter((r) => r.status === 401)).toHaveLength(0);
  });

  it("Scenario B (Logout While Protected Query In Flight): aborts pending /catalog/mappings request, stays clean if a late transport resolves after logout, and blocks retries/refetches", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    let liveClient: LiveApiClient | null = null;
    let csrfCookie: string | null = "csrf-scenario-b";
    let sessionRevoked = false;
    let logoutStarted = false;

    let pendingMappingsSignal: AbortSignal | null = null;
    let mappingsAborted = false;
    const pendingMappingsControl: { resolve: ((res: Response) => void) | null } = {
      resolve: null,
    };

    const requestLog: Array<{
      readonly phase: "before_logout" | "after_logout";
      readonly method: string;
      readonly url: string;
      readonly outcome: number | "ABORT_SIGNAL_FIRED";
    }> = [];

    const alphaToken: TokenResponse = {
      access_token: "live-alpha-token-scenario-b",
      token_type: "bearer",
      expires_in: 900,
      user_id: MOCK_IDS.userAlphaAdmin,
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
    };
    const alphaUser: CurrentUserResponse = {
      id: MOCK_IDS.userAlphaAdmin,
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "Synthetic Restaurant Alpha",
      is_active: true,
      assigned_branch_ids: [],
    };

    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      const method = (init?.method ?? "GET").toUpperCase();
      const phase: "before_logout" | "after_logout" = logoutStarted
        ? "after_logout"
        : "before_logout";
      const authHeader = (init?.headers as Headers | undefined)?.get("Authorization") ?? "";
      const hasValidBearer = !sessionRevoked && authHeader === `Bearer ${alphaToken.access_token}`;

      if (url === "/api/v1/auth/refresh" && method === "POST") {
        const status = sessionRevoked ? 401 : 200;
        requestLog.push({ phase, method, url, outcome: status });
        return Promise.resolve(
          status === 200
            ? json_response(alphaToken, 200)
            : json_response({ detail: "Session revoked" }, 401),
        );
      }
      if (url === "/api/v1/auth/logout" && method === "POST") {
        sessionRevoked = true;
        csrfCookie = null;
        requestLog.push({ phase, method, url, outcome: 200 });
        return Promise.resolve(json_response({ status: "logged_out" }, 200));
      }

      if (!hasValidBearer) {
        requestLog.push({ phase, method, url, outcome: 401 });
        return Promise.resolve(json_response({ detail: "Not authenticated" }, 401));
      }

      if (url === "/api/v1/auth/me") {
        requestLog.push({ phase, method, url, outcome: 200 });
        return Promise.resolve(json_response(alphaUser, 200));
      }
      if (url.startsWith("/api/v1/catalog/stores")) {
        requestLog.push({ phase, method, url, outcome: 200 });
        return Promise.resolve(json_response([], 200));
      }
      if (url.startsWith("/api/v1/catalog/items")) {
        requestLog.push({ phase, method, url, outcome: 200 });
        return Promise.resolve(
          json_response({ items: [], total: 0, page: 1, page_size: 100, total_pages: 0 }, 200),
        );
      }
      if (url.startsWith("/api/v1/catalog/mappings")) {
        // Hold GET /api/v1/catalog/mappings pending even when AbortSignal fires (do NOT reject on abort)
        // so we can deliberately resolve it AFTER logout to simulate a late-completing transport.
        pendingMappingsSignal = init?.signal ?? null;
        return new Promise<Response>((resolve) => {
          pendingMappingsControl.resolve = resolve;
          const onAbort = () => {
            mappingsAborted = true;
            requestLog.push({ phase: "before_logout", method, url, outcome: "ABORT_SIGNAL_FIRED" });
          };
          if (pendingMappingsSignal?.aborted) {
            onAbort();
          } else {
            pendingMappingsSignal?.addEventListener("abort", onAbort, { once: true });
          }
        });
      }

      requestLog.push({ phase, method, url, outcome: 404 });
      return Promise.resolve(json_response({ detail: "Not found" }, 404));
    });

    const { router } = render_f1_app({
      initialEntries: ["/catalog/mappings"],
      dataMode: "live",
      queryClient,
      apiClientFactory: (onSessionInvalidated) => {
        liveClient = new LiveApiClient({
          baseUrl: "",
          fetchImpl: fetchMock as unknown as typeof fetch,
          readCsrfCookie: () => csrfCookie,
          onSessionInvalidated,
        });
        return liveClient;
      },
    });

    // Wait deterministically until /catalog/mappings has mounted and its mappings query is in flight
    await waitFor(
      () => {
        expect(router.state.location.pathname).toBe("/catalog/mappings");
        expect(pendingMappingsSignal).not.toBeNull();
        expect(pendingMappingsSignal!.aborted).toBe(false);
        expect(pendingMappingsControl.resolve).not.toBeNull();
      },
      { timeout: 4000 },
    );

    // Open account menu and trigger Logout while GET /api/v1/catalog/mappings is pending
    await user.click(await screen.findByRole("button", { name: /قائمة حساب المستخدم/i }));
    const logoutMenuItem = await screen.findByRole("menuitem", { name: /تسجيل الخروج/i });

    logoutStarted = true;
    await user.click(logoutMenuItem);

    // 1. Verify AbortSignal fired while the deferred transport Promise remains pending
    await waitFor(() => {
      expect(mappingsAborted).toBe(true);
      expect(pendingMappingsSignal!.aborted).toBe(true);
    });

    // 2. Verify protected routes unmounted, auth state unauthenticated, and QueryClient cache cleared
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
    expect(await screen.findByText(/تم تسجيل الخروج بنجاح/i)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 1, name: /ربط أصناف الشركاء/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /قائمة حساب المستخدم/i })).not.toBeInTheDocument();
    expect(liveClient!.http.get_access_token()).toBeNull();
    expect(queryClient.getQueryCache().getAll()).toHaveLength(0);

    // 3. Deliberately resolve the still-pending deferred mock request AFTER logout completes
    //    with realistic synthetic stale tenant data, proving the response body is actually consumed
    //    by HttpClient yet cannot repopulate QueryClient or render tenant data.
    const lateStaleResponse = json_response(
      {
        items: [
          {
            id: "33333333-3333-4333-8333-333333333999",
            integration_id: MOCK_IDS.integrationAlphaA,
            source_id: MOCK_IDS.partnerA,
            source_code: "mock_partner_a",
            source_name: "Synthetic Mock Partner A",
            branch_id: MOCK_IDS.branchAlpha01,
            branch_code: "ALP-RYD-01",
            branch_name: "Branch Alpha-Main",
            external_store_id: "MOCK-A-STORE-101",
            match_method: "EXTERNAL_ID",
            external_item_id: "STALE-EXT-ALPHA-LEAK",
            normalized_name_key: null,
            menu_item_id: "22222222-2222-4222-8222-222222222999",
            menu_item_sku: "STALE-SKU-999",
            menu_item_name_ar: "مندي مسرب ألفا",
            menu_item_is_active: true,
            is_active: true,
            created_at: "2026-12-26T10:00:00Z",
            updated_at: "2026-12-26T10:00:00Z",
          },
        ],
        total: 1,
        page: 1,
        page_size: 20,
        total_pages: 1,
      },
      200,
    );
    let lateJsonConsumed = false;
    const origJson = lateStaleResponse.json.bind(lateStaleResponse);
    const lateBodyReadControl: { notify: (() => void) | null } = { notify: null };
    const lateBodyReadDone = new Promise<void>((resolve) => {
      lateBodyReadControl.notify = resolve;
    });
    lateStaleResponse.json = async () => {
      const parsed = await origJson();
      lateJsonConsumed = true;
      lateBodyReadControl.notify?.();
      return parsed;
    };

    await act(async () => {
      pendingMappingsControl.resolve!(lateStaleResponse);
      await lateBodyReadDone;
      // Deterministically drain async continuations (HttpClient -> LiveApiClient -> TanStack Query Retryer -> React)
      for (let i = 0; i < 6; i += 1) {
        await Promise.resolve();
      }
      await new Promise<void>((resolve) => {
        queueMicrotask(resolve);
      });
    });

    // 4. Verify the late response actually resolved through HttpClient, yet QueryClient stays empty,
    //    no stale tenant data is rendered, and ZERO retries / new protected requests / 401s occur.
    expect(lateJsonConsumed).toBe(true);
    expect(queryClient.getQueryCache().getAll()).toHaveLength(0);
    expect(queryClient.getQueriesData({ queryKey: ["catalog"] })).toHaveLength(0);
    expect(screen.queryByText(/STALE-EXT-ALPHA-LEAK/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/مندي مسرب ألفا/i)).not.toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/login");
    expect(liveClient!.http.get_access_token()).toBeNull();

    const afterLogoutRequests = requestLog.filter((r) => r.phase === "after_logout");
    expect(afterLogoutRequests).toEqual([
      { phase: "after_logout", method: "POST", url: "/api/v1/auth/logout", outcome: 200 },
    ]);
    expect(requestLog.filter((r) => r.outcome === 401)).toHaveLength(0);
  });
});
