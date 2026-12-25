import { QueryClient } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { beforeAll, describe, expect, it, vi } from "vitest";
import type { OrduraApiClient } from "@/api/api_client";
import { ApiError } from "@/api/api_error";
import type {
  CurrentUserResponse,
  MenuItemDTO,
  PaginatedMenuItemsResponse,
  TokenResponse,
} from "@/api/api_types";
import { LiveApiClient } from "@/api/live_api_client";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_DEV_PASSWORD, MOCK_IDS } from "@/mocks/seed_fixtures";

function create_deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function json_response(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const ALPHA_ADMIN: CurrentUserResponse = {
  id: MOCK_IDS.userAlphaAdmin,
  email: "dev.admin@ordura.example",
  full_name: "طارق باوزير (مدير مطعم ريدان)",
  role: "RESTAURANT_ADMIN",
  tenant_id: MOCK_IDS.tenantAlpha,
  tenant_name: "مطعم ريدان للتراث والمندي",
  is_active: true,
  assigned_branch_ids: [],
};

const ALPHA_SUPERVISOR: CurrentUserResponse = {
  id: MOCK_IDS.userAlphaSupervisor,
  email: "dev.supervisor@ordura.example",
  full_name: "مروة الهمداني (مشرفة فرع الرياض)",
  role: "BRANCH_SUPERVISOR",
  tenant_id: MOCK_IDS.tenantAlpha,
  tenant_name: "مطعم ريدان للتراث والمندي",
  is_active: true,
  assigned_branch_ids: [MOCK_IDS.branchAlpha01],
};

const ALPHA_ZERO_BRANCH_SUPERVISOR: CurrentUserResponse = {
  ...ALPHA_SUPERVISOR,
  full_name: "مشرف بلا فروع",
  assigned_branch_ids: [],
};

const PLATFORM_SUPER_ADMIN: CurrentUserResponse = {
  id: MOCK_IDS.userPlatformSuperAdmin,
  email: "dev.superadmin@ordura.example",
  full_name: "مدير منصة ORDURA",
  role: "PLATFORM_SUPER_ADMIN",
  tenant_id: null,
  tenant_name: null,
  is_active: true,
  assigned_branch_ids: [],
};

function render_catalog_app(options: {
  readonly initialEntries: string[];
  readonly dataMode?: "mock" | "live";
  readonly apiClient?: OrduraApiClient;
  readonly apiClientFactory?: (onSessionInvalidated: () => void) => OrduraApiClient;
  readonly queryClient?: QueryClient;
}) {
  const queryClient = options.queryClient ?? create_query_client();
  const router = createMemoryRouter(create_app_routes(), {
    initialEntries: options.initialEntries,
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

describe("F3.2 — Canonical Catalog Read Experience (List, Filters, Detail & Isolation)", () => {
  // Warm the lazy route chunk once so cold module transform under parallel Vitest workers
  // does not consume the default 1000ms findByRole timeout on the first test.
  beforeAll(async () => {
    await import("@/features/catalog/catalog_items_list_page");
  });

  it("lists tenant catalog items in authoritative Backend order and exposes ZERO DELETE controls", async () => {
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    render_catalog_app({
      initialEntries: ["/catalog/items"],
      apiClient: mockClient,
    });

    expect(
      await screen.findByRole("heading", { level: 1, name: /أصناف الكتالوج الموحد/i }),
    ).toBeInTheDocument();
    expect(await screen.findByText(/9 صنف/i)).toBeInTheDocument();

    // Verify desktop table preserves exact Backend order:
    // (is_active DESC, canonical_name_ar ASC [Unicode code-point], id ASC)
    const table = screen.getByRole("table");
    const rows = within(table).getAllByRole("row").slice(1); // exclude header row
    expect(rows.length).toBe(9);

    const renderedNames = rows.map(
      (row) => within(row).getAllByRole("link")[0]?.textContent?.trim() ?? "",
    );
    expect(renderedNames).toEqual([
      "آرز أبيض",
      "أرز بخاري",
      "برمة لحم بلدي",
      "بطاطس مقلية",
      "بطاطس مقلية",
      "شاي عدني بالهيل",
      "عصير ليمون بالنعناع",
      "آيس كريم موسمي متوقف",
      "وجبة فحسة موسمية متوقفة",
    ]);

    // Tie-breaker order proof: SKU-FRY-007 (...7708) precedes SKU-FRY-008 (...7709)
    expect(rows[3]?.textContent).toContain("SKU-FRY-007");
    expect(rows[4]?.textContent).toContain("SKU-FRY-008");

    // API Contract v2.3.0: NO DELETE action exists even for RESTAURANT_ADMIN
    expect(screen.queryByRole("button", { name: /حذف/i })).not.toBeInTheDocument();
  });

  it("debounces search input by 300ms using replace navigation and resets page to 1", async () => {
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const listSpy = vi.spyOn(mockClient, "list_catalog_items");

    const { router } = render_catalog_app({
      initialEntries: ["/catalog/items?page=2&page_size=5"],
      apiClient: mockClient,
    });

    const initialTable = await screen.findByRole("table");
    expect(within(initialTable).getByText(/شاي عدني بالهيل/i)).toBeInTheDocument();
    const callsBeforeTyping = listSpy.mock.calls.length;

    const searchInput = screen.getByLabelText(/البحث في الأصناف/i);
    fireEvent.change(searchInput, { target: { value: "SKU-BRG-001" } });

    // Must NOT dispatch immediately before the 300ms debounce window elapses
    await new Promise((resolve) => setTimeout(resolve, 150));
    expect(listSpy.mock.calls.length).toBe(callsBeforeTyping);
    expect(router.state.location.search).toBe("?page=2&page_size=5");

    // Fires once after 300ms, resets page to 1, preserves page_size=5, and uses replace navigation
    await waitFor(
      () => {
        expect(router.state.location.search).toBe("?page_size=5&search=SKU-BRG-001");
      },
      { timeout: 1500 },
    );
    expect(router.state.historyAction).toBe("REPLACE");

    const table = await screen.findByRole("table");
    expect(await within(table).findByText("برمة لحم بلدي")).toBeInTheDocument();
    expect(within(table).getAllByRole("row").length).toBe(2); // header + 1 matching row
    expect(listSpy.mock.calls.length).toBe(callsBeforeTyping + 1);
  });

  it("applies exact category filter explicitly via Enter or Apply button with current-page-only datalist suggestions", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const listSpy = vi.spyOn(mockClient, "list_catalog_items");

    const { router } = render_catalog_app({
      initialEntries: ["/catalog/items"],
      apiClient: mockClient,
    });

    expect(await screen.findByText(/9 صنف/i)).toBeInTheDocument();

    // Verify datalist contains current-page categories and helper clearly states current-page-only scope
    const datalist = document.getElementById("catalog-current-page-categories");
    expect(datalist).not.toBeNull();
    expect(datalist?.querySelectorAll("option").length).toBeGreaterThan(0);
    expect(
      screen.getByText(/تصنيفات الصفحة الحالية فقط وليست قائمة تصنيفات كاملة من الخادم/i),
    ).toBeInTheDocument();

    const categoryInput = screen.getByLabelText(/التصنيف \(مطابقة تامة\)/i);
    const callsBeforeCategoryTyping = listSpy.mock.calls.length;

    // Typing alone must NOT fire an API call (explicit apply only)
    await user.type(categoryInput, "البر");
    await new Promise((resolve) => setTimeout(resolve, 350));
    expect(listSpy.mock.calls.length).toBe(callsBeforeCategoryTyping);

    // Clicking Apply submits exact match `"البر"` -> 0 results (exact match, not substring)
    await user.click(screen.getByRole("button", { name: /^تطبيق$/i }));
    expect(
      await screen.findByText(/لا توجد أصناف مطابقة لمعايير البحث أو التصفية/i),
    ).toBeInTheDocument();
    expect(router.state.location.search).toContain("category=");

    // Enter with exact category `"الأطباق الرئيسية"` -> returns 1 exact matching item
    await user.clear(categoryInput);
    await user.type(categoryInput, "الأطباق الرئيسية{Enter}");

    const table = await screen.findByRole("table");
    expect(within(table).getByText("برمة لحم بلدي")).toBeInTheDocument();
    expect(within(table).getAllByRole("row").length).toBe(2);

    // Quick clear restores full list
    await user.click(screen.getByRole("button", { name: /مسح فلتر التصنيف/i }));
    expect(await screen.findByText(/9 صنف/i)).toBeInTheDocument();
  });

  it("preserves non-standard valid page_size (e.g. 15) across filter changes and supports Back/Forward navigation", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const listSpy = vi.spyOn(mockClient, "list_catalog_items");

    const { router } = render_catalog_app({
      initialEntries: ["/catalog/items?page_size=15"],
      apiClient: mockClient,
    });

    expect(await screen.findByText(/9 صنف/i)).toBeInTheDocument();

    // Non-standard page_size=15 is preserved in <select> and sent to API without silent override
    const pageSizeSelect = screen.getByLabelText(/عدد العناصر بالصفحة/i) as HTMLSelectElement;
    expect(pageSizeSelect.value).toBe("15");
    expect(listSpy).toHaveBeenCalledWith(
      expect.objectContaining({ page: 1, page_size: 15 }),
      expect.anything(),
    );

    // Changing status filter keeps page_size=15 intact and pushes history
    const statusSelect = screen.getByLabelText(/حالة التفعيل/i);
    await user.selectOptions(statusSelect, "false");

    await waitFor(() => {
      expect(router.state.location.search).toBe("?page_size=15&is_active=false");
    });
    expect(await screen.findByText(/2 صنف/i)).toBeInTheDocument();
    expect(pageSizeSelect.value).toBe("15");

    // Browser Back returns to unfiltered ?page_size=15
    await act(async () => {
      await router.navigate(-1);
    });
    await waitFor(() => {
      expect(router.state.location.search).toBe("?page_size=15");
    });
    expect(await screen.findByText(/9 صنف/i)).toBeInTheDocument();

    // Browser Forward restores ?page_size=15&is_active=false
    await act(async () => {
      await router.navigate(1);
    });
    await waitFor(() => {
      expect(router.state.location.search).toBe("?page_size=15&is_active=false");
    });
    expect(await screen.findByText(/2 صنف/i)).toBeInTheDocument();
  });

  it("displays all 8 MenuItemDTO fields, handles null optionals, preserves returnSearch, and sends ZERO API calls for invalid UUIDs", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const getItemSpy = vi.spyOn(mockClient, "get_catalog_item");

    const { router } = render_catalog_app({
      initialEntries: ["/catalog/items?is_active=true&page_size=5"],
      apiClient: mockClient,
    });

    expect(await screen.findByText(/7 صنف/i)).toBeInTheDocument();

    // Navigate to item detail from desktop table link
    const table = screen.getByRole("table");
    await user.click(within(table).getByRole("link", { name: "برمة لحم بلدي" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe(
        `/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`,
      );
    });

    // All 8 MenuItemDTO fields rendered cleanly
    expect(
      await screen.findByRole("heading", { level: 1, name: "برمة لحم بلدي" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Traditional Lamb Burmah").length).toBeGreaterThan(0);
    expect(screen.getAllByText("SKU-BRG-001").length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "الأطباق الرئيسية" })).toBeInTheDocument();
    expect(screen.getAllByText("نشط").length).toBeGreaterThan(0);
    expect(screen.getByText(MOCK_IDS.menuAlphaClassicBurger)).toBeInTheDocument();
    expect(screen.getByText(/تاريخ الإنشاء/i)).toBeInTheDocument();
    expect(screen.getByText(/آخر تحديث/i)).toBeInTheDocument();

    // Back button preserves exact returnSearch query string
    await user.click(screen.getByRole("link", { name: /العودة إلى أصناف الكتالوج/i }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/catalog/items");
      expect(router.state.location.search).toBe("?is_active=true&page_size=5");
    });

    // Item with null optional fields (`canonical_name_en: null`, `category: null`)
    await act(async () => {
      await router.navigate(`/catalog/items/${MOCK_IDS.menuAlphaHamzaAbove}`);
    });
    expect(await screen.findByRole("heading", { level: 1, name: "أرز بخاري" })).toBeInTheDocument();
    expect(screen.getByText("غير محدد")).toBeInTheDocument();
    expect(screen.getByText("غير مصنّف")).toBeInTheDocument();

    // Pre-flight UUID validation: invalid UUID results in ZERO API requests
    const callsBeforeInvalid = getItemSpy.mock.calls.length;
    await act(async () => {
      await router.navigate("/catalog/items/not-a-valid-uuid");
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /معرّف الصنف غير صالح/i }),
    ).toBeInTheDocument();
    expect(getItemSpy.mock.calls.length).toBe(callsBeforeInvalid);
    expect(screen.queryByRole("button", { name: /إعادة المحاولة/i })).not.toBeInTheDocument();

    // Foreign-tenant valid UUID returns 404 Not Found
    await act(async () => {
      await router.navigate(`/catalog/items/${MOCK_IDS.menuBetaPizza}`);
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /الصنف غير موجود/i }),
    ).toBeInTheDocument();
  });

  it("handles out-of-range pagination, placeholder data indicator, and 500 error recovery via Retry", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const noAutoRetryQueryClient = new QueryClient({
      defaultOptions: {
        queries: { retry: false, staleTime: 0 },
      },
    });

    const { router } = render_catalog_app({
      initialEntries: ["/catalog/items?page=99&page_size=5"],
      apiClient: mockClient,
      queryClient: noAutoRetryQueryClient,
    });

    // Out-of-range page recovery
    expect(
      await screen.findByText(/الصفحة المطلوبة خارج نطاق النتائج/i),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /العودة إلى الصفحة الأولى/i }));

    await waitFor(() => {
      expect(router.state.location.search).toBe("?page_size=5");
    });
    expect(await screen.findByText(/9 صنف/i)).toBeInTheDocument();

    // Deferred Promise verifies isPlaceholderData hides stale count badge and shows status banner
    const deferredNext = create_deferred<PaginatedMenuItemsResponse>();
    const listSpy = vi.spyOn(mockClient, "list_catalog_items");
    listSpy.mockReturnValueOnce(deferredNext.promise);

    await user.click(screen.getByRole("button", { name: /التالي/i }));

    expect(
      await screen.findByText(/البيانات المعروضة مؤقتة من الطلب السابق/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/9 صنف/i)).not.toBeInTheDocument();

    await act(async () => {
      deferredNext.resolve({
        items: [],
        total: 0,
        page: 2,
        page_size: 5,
        total_pages: 0,
      });
    });

    // Server 500 error recovery via Retry button
    listSpy.mockRejectedValueOnce(
      new ApiError({
        status: 500,
        code: "HTTP_ERROR",
        endpoint: "/api/v1/catalog/items",
        detail: "Internal server error",
      }),
    );
    await user.selectOptions(screen.getByLabelText(/حالة التفعيل/i), "true");
    expect(await screen.findByText(/تعذّر تحميل أصناف الكتالوج/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /إعادة المحاولة/i }));
    expect(await screen.findByText(/7 صنف/i)).toBeInTheDocument();
  });

  it("enforces BRANCH_SUPERVISOR read-only tenant-wide access (even with zero branches) and PLATFORM_SUPER_ADMIN 0-call isolation", async () => {
    // 1. Zero-branch supervisor still sees tenant-wide catalog items with read-only badge
    const supervisorClient = new MockApiClient({ initialUser: ALPHA_ZERO_BRANCH_SUPERVISOR });
    const { unmount } = render_catalog_app({
      initialEntries: ["/catalog/items"],
      apiClient: supervisorClient,
    });

    expect(
      await screen.findByRole("heading", { level: 1, name: /أصناف الكتالوج الموحد/i }),
    ).toBeInTheDocument();
    expect(screen.getByText(/للقراءة فقط \(مشرف فرع\)/i)).toBeInTheDocument();
    expect(await screen.findByText(/9 صنف/i)).toBeInTheDocument();
    // BRANCH_SUPERVISOR must see ZERO write controls
    expect(
      screen.queryByRole("button", { name: /إضافة|إنشاء|تعديل|حذف|تعطيل|تفعيل|إيقاف/i }),
    ).not.toBeInTheDocument();
    unmount();

    // 2. PLATFORM_SUPER_ADMIN gets redirected from both list and detail routes with ZERO API calls
    const platformClient = new MockApiClient({ initialUser: PLATFORM_SUPER_ADMIN });
    const listSpy = vi.spyOn(platformClient, "list_catalog_items");
    const detailSpy = vi.spyOn(platformClient, "get_catalog_item");

    const { router } = render_catalog_app({
      initialEntries: ["/catalog/items"],
      apiClient: platformClient,
    });

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/platform-unavailable");
    });

    await act(async () => {
      await router.navigate(`/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`);
    });
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/platform-unavailable");
    });

    expect(listSpy).not.toHaveBeenCalled();
    expect(detailSpy).not.toHaveBeenCalled();
  });

  it("clears both list and detail catalog cache when switching tenants (Alpha -> Beta) via existing isolation mechanism", async () => {
    const user = userEvent.setup();
    let activeClient!: MockApiClient;

    const { router, queryClient } = render_catalog_app({
      initialEntries: ["/catalog/items"],
      apiClientFactory: (onSessionInvalidated) => {
        activeClient = new MockApiClient({
          initialUser: ALPHA_ADMIN,
          onSessionInvalidated,
        });
        return activeClient;
      },
    });

    // 1. Populate Alpha list cache
    const alphaTable = await screen.findByRole("table");
    expect(within(alphaTable).getByText("برمة لحم بلدي")).toBeInTheDocument();

    // 2. Populate Alpha detail cache
    await user.click(within(alphaTable).getByRole("link", { name: "برمة لحم بلدي" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "برمة لحم بلدي" }),
    ).toBeInTheDocument();

    // Confirm both Alpha list and detail entries exist in QueryClient before switching
    expect(
      queryClient.getQueryCache().findAll({ queryKey: ["catalog", "items"] }).length,
    ).toBeGreaterThanOrEqual(2);

    // 3. Logout Alpha Admin via account menu -> triggers existing onSessionInvalidated + queryClient.clear()
    await user.click(screen.getByRole("button", { name: /قائمة حساب المستخدم/i }));
    await user.click(await screen.findByRole("menuitem", { name: /تسجيل الخروج/i }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });

    expect(queryClient.getQueryCache().findAll({ queryKey: ["catalog"] }).length).toBe(0);

    // 4. Sign in as Beta Admin via real Login form (await lazy LoginPage mount)
    const emailInput = await screen.findByLabelText(/البريد الإلكتروني/i);
    await user.type(emailInput, "dev.beta.admin@ordura.example");
    await user.type(screen.getByLabelText(/^كلمة المرور$/i), MOCK_DEV_PASSWORD);
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));

    await waitFor(() => {
      expect(router.state.location.pathname).not.toBe("/login");
    });

    // 5. Navigate to /catalog/items -> sees ONLY Beta items, ZERO Alpha items
    await act(async () => {
      await router.navigate("/catalog/items");
    });
    const betaTable = await screen.findByRole("table");
    expect(within(betaTable).getByText("بيتزا شيبام")).toBeInTheDocument();
    expect(screen.queryByText("برمة لحم بلدي")).not.toBeInTheDocument();

    // 6. Navigate to previously cached Alpha detail UUID -> gets 404, never stale Alpha cache
    await act(async () => {
      await router.navigate(`/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`);
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /الصنف غير موجود/i }),
    ).toBeInTheDocument();
    expect(screen.queryByText("SKU-BRG-001")).not.toBeInTheDocument();
  });

  it("renders untrusted XSS payloads as inert text and serializes LiveApiClient catalog requests per OpenAPI v2.3.0", async () => {
    // 1. XSS safety proof
    const xssItem: MenuItemDTO = {
      id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      internal_sku: "SKU-XSS-01",
      canonical_name_ar: '<img src=x onerror="window.__xss=true">برجر',
      canonical_name_en: "<script>alert(1)</script>",
      category: '<b>الأطباق الرئيسية</b>',
      is_active: true,
      created_at: "2026-12-18T10:00:00Z",
      updated_at: "2026-12-19T10:00:00Z",
    };
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    vi.spyOn(mockClient, "list_catalog_items").mockResolvedValueOnce({
      items: [xssItem],
      total: 1,
      page: 1,
      page_size: 20,
      total_pages: 1,
    });

    const { container } = render_catalog_app({
      initialEntries: ["/catalog/items"],
      apiClient: mockClient,
    });

    const table = await screen.findByRole("table");
    expect(
      within(table).getByText('<img src=x onerror="window.__xss=true">برجر'),
    ).toBeInTheDocument();
    expect(within(table).getByText("<b>الأطباق الرئيسية</b>")).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("script")).toBeNull();

    // 2. LiveApiClient URL serialization contract proof
    const fetchMock = vi.fn<typeof fetch>();
    const tokenPayload: TokenResponse = {
      access_token: "live-access-token",
      token_type: "bearer",
      expires_in: 900,
      user_id: ALPHA_ADMIN.id,
      email: ALPHA_ADMIN.email,
      full_name: ALPHA_ADMIN.full_name,
      role: ALPHA_ADMIN.role,
      tenant_id: ALPHA_ADMIN.tenant_id,
    };

    fetchMock
      .mockResolvedValueOnce(json_response(tokenPayload, 200))
      .mockResolvedValueOnce(json_response(ALPHA_ADMIN, 200))
      .mockResolvedValueOnce(
        json_response({ items: [], total: 0, page: 2, page_size: 15, total_pages: 0 }, 200),
      )
      .mockResolvedValueOnce(json_response(xssItem, 200));

    const liveClient = new LiveApiClient({ baseUrl: "", fetchImpl: fetchMock });
    await liveClient.login({ email: ALPHA_ADMIN.email, password: "TestPassword123!" });

    await liveClient.list_catalog_items({
      page: 2,
      page_size: 15,
      is_active: true,
      category: "الأطباق الرئيسية",
      search: "SKU-01",
    });
    const listUrl = String(fetchMock.mock.calls[2]?.[0]);
    expect(listUrl).toContain("/api/v1/catalog/items?");
    expect(listUrl).toContain("page=2");
    expect(listUrl).toContain("page_size=15");
    expect(listUrl).toContain("is_active=true");
    expect(listUrl).toContain("search=SKU-01");
    expect(decodeURIComponent(listUrl.replace(/\+/g, " "))).toContain(
      "category=الأطباق الرئيسية",
    );

    await liveClient.get_catalog_item(xssItem.id);
    expect(String(fetchMock.mock.calls[3]?.[0])).toBe(`/api/v1/catalog/items/${xssItem.id}`);
  });

  it("does not trigger repeated URL replacements or timers when pasting NFD text equivalent to an existing NFC URL search (F3.2-MIN-1)", async () => {
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const listSpy = vi.spyOn(mockClient, "list_catalog_items");

    const { router } = render_catalog_app({
      initialEntries: [`/catalog/items?search=${encodeURIComponent("أرز")}`],
      apiClient: mockClient,
    });

    const table = await screen.findByRole("table");
    expect(within(table).getByText("أرز بخاري")).toBeInTheDocument();

    const initialLocationKey = router.state.location.key;
    const callsBeforePaste = listSpy.mock.calls.length;
    const routerUpdates = vi.fn();
    const unsubscribe = router.subscribe(routerUpdates);

    try {
      // Paste NFD decomposed `ا` + U+0654 + `رز` equivalent to existing NFC `أرز`
      const searchInput = screen.getByLabelText(/البحث في الأصناف/i);
      fireEvent.change(searchInput, { target: { value: "ا\u0654رز" } });

      // Wait past two full 300ms debounce cycles
      await new Promise((resolve) => setTimeout(resolve, 750));

      expect(routerUpdates).not.toHaveBeenCalled();
      expect(router.state.location.key).toBe(initialLocationKey);
      expect(listSpy.mock.calls.length).toBe(callsBeforePaste);
    } finally {
      unsubscribe();
    }
  });

  it("uses valid tablet 12-column grid layout (F3.2-MIN-2), filters by clicking table/mobile category badges without duplicate history, and provides accessible mobile detail labels", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });

    const { router } = render_catalog_app({
      initialEntries: ["/catalog/items"],
      apiClient: mockClient,
    });

    const table = await screen.findByRole("table");
    expect(within(table).getByText("برمة لحم بلدي")).toBeInTheDocument();

    // F3.2-MIN-2: Validate tablet responsive grid structure (no implicit grid tracks at 640px-1023px)
    const searchFieldWrapper = screen
      .getByLabelText(/البحث في الأصناف/i)
      .closest("div.space-y-1\\.5");
    const categoryFormWrapper = screen
      .getByLabelText(/التصنيف \(مطابقة تامة\)/i)
      .closest("form");
    const statusFieldWrapper = screen
      .getByLabelText(/حالة التفعيل/i)
      .closest("div.space-y-1\\.5");
    const pageSizeFieldWrapper = screen
      .getByLabelText(/عدد العناصر بالصفحة/i)
      .closest("div.space-y-1\\.5");
    const gridContainer = searchFieldWrapper?.parentElement;

    expect(gridContainer?.className).toContain("sm:grid-cols-12");
    expect(searchFieldWrapper?.className).toContain("sm:col-span-12");
    expect(searchFieldWrapper?.className).toContain("lg:col-span-4");
    expect(categoryFormWrapper?.className).toContain("sm:col-span-12");
    expect(categoryFormWrapper?.className).toContain("lg:col-span-4");
    expect(statusFieldWrapper?.className).toContain("sm:col-span-6");
    expect(statusFieldWrapper?.className).toContain("lg:col-span-2");
    expect(pageSizeFieldWrapper?.className).toContain("sm:col-span-6");
    expect(pageSizeFieldWrapper?.className).toContain("lg:col-span-2");

    // F3.2-OBS-2: Both desktop and mobile detail links carry item-specific aria-labels
    const burgerDetailLinks = screen.getAllByRole("link", {
      name: "عرض تفاصيل الصنف برمة لحم بلدي",
    });
    expect(burgerDetailLinks.length).toBe(2); // 1 desktop + 1 mobile

    // Clicking category badge in desktop table filters by exact category
    const desktopBurgerCategoryBtn = within(table).getByRole("button", { name: "الأطباق الرئيسية" });
    await user.click(desktopBurgerCategoryBtn);

    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get("category")).toBe("الأطباق الرئيسية");
    });
    expect(within(table).getAllByRole("row").length).toBe(2);

    // F3.2-OBS-3: Clicking already-active category badge on page 1 does NOT push a duplicate history entry
    const locationKeyAfterSelect = router.state.location.key;
    const routerUpdates = vi.fn();
    const unsubscribe = router.subscribe(routerUpdates);
    try {
      await user.click(within(table).getByRole("button", { name: "الأطباق الرئيسية" }));
      expect(routerUpdates).not.toHaveBeenCalled();
      expect(router.state.location.key).toBe(locationKeyAfterSelect);
    } finally {
      unsubscribe();
    }

    // F3.2-OBS-2: Mobile card also renders an interactive category filter button
    const allBurgerCategoryButtons = screen.getAllByRole("button", { name: "الأطباق الرئيسية" });
    expect(allBurgerCategoryButtons.length).toBe(2); // desktop + mobile
  });

  it("handles uppercase UUID detail navigation, detail-page 500 Retry, defensive 403/422 errors, and completely empty unfiltered catalog", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const createdItem = await mockClient.create_catalog_item({
      internal_sku: "SKU-UPPER-DETAIL",
      canonical_name_ar: "صنف معرف سداسي كبير",
      canonical_name_en: "Uppercase UUID Item",
      category: "المشروبات",
      is_active: true,
    });
    const uppercaseId = createdItem.id.toUpperCase();
    expect(uppercaseId).not.toBe(createdItem.id);

    const getItemSpy = vi.spyOn(mockClient, "get_catalog_item");
    const noAutoRetryQueryClient = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: 0 } },
    });

    // 1. Uppercase valid UUID loads detail via normalized lowercase UUID
    const detailView = render_catalog_app({
      initialEntries: [`/catalog/items/${uppercaseId}`],
      apiClient: mockClient,
      queryClient: noAutoRetryQueryClient,
    });

    expect(
      await screen.findByRole("heading", { level: 1, name: "صنف معرف سداسي كبير" }),
    ).toBeInTheDocument();
    expect(getItemSpy).toHaveBeenCalledWith(createdItem.id, expect.anything());

    // 2. Detail-page 500 error recovery via manual Retry button
    getItemSpy.mockRejectedValueOnce(
      new ApiError({
        status: 500,
        code: "HTTP_ERROR",
        endpoint: `/api/v1/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`,
        detail: "Temporary backend error",
      }),
    );
    await act(async () => {
      await detailView.router.navigate(`/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`);
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /تعذّر تحميل تفاصيل الصنف/i }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /إعادة المحاولة/i }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "برمة لحم بلدي" }),
    ).toBeInTheDocument();

    // 3. Defensive 403 error on detail page (no Retry button)
    getItemSpy.mockRejectedValueOnce(
      new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint: `/api/v1/catalog/items/${MOCK_IDS.menuAlphaChickenShawarma}`,
        detail: "Forbidden",
      }),
    );
    await act(async () => {
      await detailView.router.navigate(`/catalog/items/${MOCK_IDS.menuAlphaChickenShawarma}`);
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /غير مصرّح بالوصول إلى هذا الصنف/i }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /إعادة المحاولة/i })).not.toBeInTheDocument();

    // 4. Defensive 422 error on detail page (no Retry button)
    getItemSpy.mockRejectedValueOnce(
      new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint: `/api/v1/catalog/items/${MOCK_IDS.menuAlphaMintLemonade}`,
        detail: "Validation error",
      }),
    );
    await act(async () => {
      await detailView.router.navigate(`/catalog/items/${MOCK_IDS.menuAlphaMintLemonade}`);
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /معرّف الصنف غير صالح/i }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /إعادة المحاولة/i })).not.toBeInTheDocument();

    detailView.unmount();

    // 5. Completely empty catalog without active filters
    const emptyClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    vi.spyOn(emptyClient, "list_catalog_items").mockResolvedValueOnce({
      items: [],
      total: 0,
      page: 1,
      page_size: 20,
      total_pages: 0,
    });
    render_catalog_app({
      initialEntries: ["/catalog/items"],
      apiClient: emptyClient,
    });

    expect(
      await screen.findByText(/لا توجد أصناف مسجّلة في الكتالوج حتى الآن/i),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /مسح الفلاتر/i })).not.toBeInTheDocument();
    // RESTAURANT_ADMIN gets empty-catalog create CTA, still ZERO delete button
    expect(screen.getByRole("button", { name: /إضافة أول صنف/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /حذف/i })).not.toBeInTheDocument();
  });
});

describe("F5.3.2-R1 — Catalog UX Simplification (Minimal Header, 5-Column Table & Dropdown Actions)", () => {
  it("renders a minimal header without summary cards or duplicated Mock Mode badge, and displays exactly 5 clean table columns", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });

    render_catalog_app({
      initialEntries: ["/catalog/items"],
      apiClient: mockClient,
    });

    const header = (
      await screen.findByRole("heading", { level: 1, name: /أصناف الكتالوج الموحد/i })
    ).closest("header");
    expect(header).not.toBeNull();

    // No summary cards region, no duplicated Mock Mode badge or count badge inside header
    expect(screen.queryByRole("region", { name: /ملخص أصناف الكتالوج/i })).not.toBeInTheDocument();
    expect(within(header!).queryByText("Mock Mode")).not.toBeInTheDocument();
    expect(within(header!).queryByText(/9 صنف/)).not.toBeInTheDocument();
    // Single primary action inside header
    expect(within(header!).getAllByRole("button").length).toBe(1);
    expect(within(header!).getByRole("button", { name: /إضافة صنف جديد/i })).toBeInTheDocument();

    // Exactly 5 columns: SKU, اسم الصنف, التصنيف, الحالة, الإجراءات
    const table = await screen.findByRole("table");
    const columnHeaders = within(table)
      .getAllByRole("columnheader")
      .map((th) => th.textContent?.trim());
    expect(columnHeaders).toEqual(["SKU", "اسم الصنف", "التصنيف", "الحالة", "الإجراءات"]);

    // No noisy "بلا اسم إنجليزي" placeholder text when English name is null
    expect(screen.queryByText("بلا اسم إنجليزي")).not.toBeInTheDocument();

    // Create dialog hides status toggle (new items default to active) and has no required/optional pills
    await user.click(within(header!).getByRole("button", { name: /إضافة صنف جديد/i }));
    const createDialog = await screen.findByRole("dialog");
    expect(within(createDialog).queryByLabelText(/الصنف نشط/i)).not.toBeInTheDocument();
    expect(within(createDialog).queryByText("مطلوب")).not.toBeInTheDocument();
    expect(within(createDialog).queryByText("اختياري")).not.toBeInTheDocument();
    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    // Inline search clear button resets draft
    const searchInput = screen.getByLabelText(/البحث في الأصناف/i);
    await user.type(searchInput, "001");
    await user.click(screen.getByRole("button", { name: /مسح نص البحث/i }));
    expect(searchInput).toHaveValue("");
  });

  it("groups Edit and Deactivate inside one DropdownMenu per row, shows status toggle on Edit only, and preserves leading-zero case-sensitive SKU + full long item names", async () => {
    const user = userEvent.setup();
    const longArabicName =
      "وجبة برجر لحم أنجوس مشوي على اللهب مع جبن شيدر معتّق وبطاطس مقرمشة وصوص خاص";
    const alphaToken: TokenResponse = {
      access_token: "live-catalog-token",
      token_type: "bearer",
      expires_in: 900,
      user_id: ALPHA_ADMIN.id,
      email: ALPHA_ADMIN.email,
      full_name: ALPHA_ADMIN.full_name,
      role: ALPHA_ADMIN.role,
      tenant_id: ALPHA_ADMIN.tenant_id,
    };

    const fetchMock = vi.fn(async (url: string) => {
      if (url === "/api/v1/auth/refresh") return json_response(alphaToken, 200);
      if (url === "/api/v1/auth/me") return json_response(ALPHA_ADMIN, 200);
      if (url.startsWith("/api/v1/catalog/items")) {
        return json_response(
          {
            items: [
              {
                id: "22222222-2222-4222-8222-222222222201",
                internal_sku: "00AbC-99",
                canonical_name_ar: longArabicName,
                canonical_name_en: "Grilled Angus Beef Burger Combo With Aged Cheddar",
                category: "الوجبات المميزة",
                is_active: true,
                created_at: "2026-12-18T10:00:00Z",
                updated_at: "2026-12-19T10:00:00Z",
              },
            ],
            total: 1,
            page: 1,
            page_size: 20,
            total_pages: 1,
          },
          200,
        );
      }
      return json_response({ detail: "Not found" }, 404);
    });

    render_catalog_app({
      initialEntries: ["/catalog/items"],
      dataMode: "live",
      apiClientFactory: (onSessionInvalidated) =>
        new LiveApiClient({
          baseUrl: "",
          fetchImpl: fetchMock as unknown as typeof fetch,
          readCsrfCookie: () => "csrf-live-cat",
          onSessionInvalidated,
        }),
    });

    const table = await screen.findByRole("table");
    expect(within(table).getByText("00AbC-99")).toBeInTheDocument();
    expect(within(table).getByText(longArabicName)).toBeInTheDocument();
    expect(screen.getAllByText(longArabicName).length).toBe(2);
    expect(screen.getAllByText("00AbC-99").length).toBe(2);

    // Secondary actions stay grouped until menu trigger is clicked
    expect(
      within(table).queryByRole("menuitem", { name: `تعديل الصنف ${longArabicName}` }),
    ).not.toBeInTheDocument();
    await user.click(
      within(table).getByRole("button", { name: `إجراءات الصنف ${longArabicName}` }),
    );
    const editItem = await within(table).findByRole("menuitem", {
      name: `تعديل الصنف ${longArabicName}`,
    });
    expect(
      within(table).getByRole("menuitem", { name: `إيقاف الصنف ${longArabicName}` }),
    ).toBeInTheDocument();

    // Edit dialog DOES display the status toggle (`الصنف نشط`)
    await user.click(editItem);
    const editDialog = await screen.findByRole("dialog");
    expect(within(editDialog).getByLabelText(/الصنف نشط/i)).toBeChecked();
  });
});
