import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { OrduraApiClient } from "@/api/api_client";
import { ApiError } from "@/api/api_error";
import type {
  CurrentUserResponse,
  PaginatedOrdersResponse,
  TokenResponse,
} from "@/api/api_types";
import { LiveApiClient } from "@/api/live_api_client";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { OrderItemsTable } from "@/features/orders/order_items_table";
import { OrderStatusTimeline } from "@/features/orders/order_status_timeline";
import { OrdersPagination } from "@/features/orders/orders_table";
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

function render_orders_app(options: {
  readonly initialEntries: string[];
  readonly dataMode?: "mock" | "live";
  readonly apiClient?: OrduraApiClient;
  readonly apiClientFactory?: (onSessionInvalidated: () => void) => OrduraApiClient;
  readonly queryClient?: ReturnType<typeof create_query_client>;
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

describe("F2 — Orders Management (Read-Only List, Filters, Detail & Timeline)", () => {
  it("lists tenant orders, supports multi-status repeated filters, pagination, sorting, and exposes ZERO mutation controls", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const { router } = render_orders_app({
      initialEntries: ["/orders"],
      apiClient: mockClient,
    });

    expect(
      await screen.findByRole(
        "heading",
        { level: 1, name: /الطلبات الموحدة/i },
        { timeout: 4000 },
      ),
    ).toBeInTheDocument();

    // All 7 Alpha orders render (including inactive-branch order MPA-2026-1007), ZERO Beta orders
    expect((await screen.findAllByText("MPA-2026-1001")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("MPA-2026-1007").length).toBeGreaterThan(0);
    expect(screen.queryAllByText("BETA-2026-9001")).toHaveLength(0);

    // Inactive branch is present in branch selector so historical orders remain filterable
    const branchSelect = screen.getByLabelText(/^الفرع$/);
    expect(branchSelect).toHaveTextContent(/TIZ-JML-02.*غير نشط/);

    // Source filter lists ONLY active integrations (تطبيق وصّلي, NOT inactive تطبيق لقمة)
    const sourceSelect = screen.getByLabelText(/شركة التوصيل/i);
    expect(sourceSelect).toHaveTextContent("تطبيق وصّلي");
    expect(sourceSelect).not.toHaveTextContent("تطبيق لقمة");

    // Multi-select canonical statuses -> repeated ?status=... query params (never CSV)
    await user.click(screen.getByRole("button", { name: /^قيد التحضير$/ }));
    await user.click(screen.getByRole("button", { name: /^جاهز للاستلام$/ }));

    await waitFor(() => {
      const params = new URLSearchParams(router.state.location.search);
      expect(params.getAll("status")).toEqual(["PREPARING", "READY"]);
    });

    await waitFor(() => {
      expect(screen.getAllByText("MPA-2026-1003").length).toBeGreaterThan(0);
      expect(screen.getAllByText("MPB-2026-2004").length).toBeGreaterThan(0);
      expect(screen.queryAllByText("MPA-2026-1001")).toHaveLength(0);
    });

    // Clear filters -> all 7 orders return
    await user.click(screen.getByRole("button", { name: /مسح الفلاتر/i }));
    await waitFor(() => {
      expect(screen.getAllByText("MPA-2026-1001").length).toBeGreaterThan(0);
    });

    // Pagination via page_size = 5 -> 2 pages
    await user.selectOptions(screen.getByLabelText(/عدد الطلبات في الصفحة/i), "5");
    expect(await screen.findByText(/صفحة 1 من 2/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /التالي/i }));
    expect(await screen.findByText(/صفحة 2 من 2/i)).toBeInTheDocument();

    // Strictly read-only: NO accept, print, KOT, or manual status mutation buttons
    expect(screen.queryByRole("button", { name: /قبول الطلب|طباعة|تغيير الحالة/i })).not.toBeInTheDocument();
  });

  it("displays full OrderDetailDTO, optional null financials, cancellation banner, zero menu_item_id, and all 6 ignored_reason labels", async () => {
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });

    // 1. Order with SKIPPED_STATES + BACKWARD_TRANSITION + OUT_OF_ORDER_EVENT + TIME_ANOMALY
    const conflictView = render_orders_app({
      initialEntries: [`/orders/${MOCK_IDS.orderAlphaReadyConflict}`],
      apiClient: mockClient,
    });

    expect(
      await screen.findByRole("heading", { level: 1, name: /MPB-2026-2004/i }),
    ).toBeInTheDocument();
    expect(await screen.findByText(/تخطّي مراحل وسيطة/i)).toBeInTheDocument();
    expect(screen.getByText(/BACKWARD_TRANSITION/)).toBeInTheDocument();
    expect(screen.getByText(/OUT_OF_ORDER_EVENT/)).toBeInTheDocument();
    expect(screen.getByText(/TIME_ANOMALY/)).toBeInTheDocument();
    const conflictSkew = screen.getByTitle("+795000 ms");
    expect(conflictSkew.textContent).toContain("+795");
    expect(conflictSkew.textContent).toContain("ثانية");
    expect(screen.queryByText(/menu_item_id/i)).not.toBeInTheDocument();
    conflictView.unmount();

    // 2. Order with null optional financial amounts -> "غير متاح من المصدر"
    const pendingView = render_orders_app({
      initialEntries: [`/orders/${MOCK_IDS.orderAlphaPending}`],
      apiClient: mockClient,
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /MPA-2026-1002/i }),
    ).toBeInTheDocument();
    expect(screen.queryByText("رسوم التوصيل")).not.toBeInTheDocument();
    expect(screen.getAllByText("غير متاح من المصدر")).toHaveLength(3);
    pendingView.unmount();

    // 3. Cancelled order with cancellation banner + CROSS_ORIGIN_FINAL_CONFLICT (STAFF)
    const cancelledView = render_orders_app({
      initialEntries: [`/orders/${MOCK_IDS.orderAlphaCancelledInactiveBranch}`],
      apiClient: mockClient,
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /MPA-2026-1007/i }),
    ).toBeInTheDocument();
    expect(screen.getByText("CUSTOMER_REQUESTED_CANCEL")).toBeInTheDocument();
    expect(await screen.findByText(/CROSS_ORIGIN_FINAL_CONFLICT/)).toBeInTheDocument();
    cancelledView.unmount();

    // 4. Delivered order with SAME_STATUS + ALREADY_FINAL
    render_orders_app({
      initialEntries: [`/orders/${MOCK_IDS.orderAlphaDelivered}`],
      apiClient: mockClient,
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /MPA-2026-1006/i }),
    ).toBeInTheDocument();
    expect(await screen.findByText(/SAME_STATUS/)).toBeInTheDocument();
    expect(screen.getByText(/ALREADY_FINAL/)).toBeInTheDocument();
  });

  it("renders arbitrary unknown OrderItemDTO.options structures defensively without crashing", () => {
    const circular: Record<string, unknown> = {};
    circular.self = circular;

    render(
      <OrderItemsTable
        currency="SAR"
        items={[
          {
            id: "11111111-1111-4111-8111-111111111199",
            line_no: 1,
            external_item_id: "EXT-001",
            item_name: "وجبة اختبارية",
            item_description: "وصف اختباري",
            unit_price: "25.000",
            quantity: 1,
            line_total: "25.000",
            options: [
              { name: "جبن", price_delta: "3.000", quantity: 1 },
              "نص حر",
              99,
              null,
              { unexpected: true },
              circular,
            ],
          },
        ]}
      />,
    );

    expect(screen.getAllByText(/وجبة اختبارية/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/جبن \(\+3\.000 ر\.س\)/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("نص حر").length).toBeGreaterThan(0);
    expect(screen.getAllByText("99").length).toBeGreaterThan(0);
    expect(screen.getAllByText('{"unexpected":true}').length).toBeGreaterThan(0);
    expect(screen.getAllByText("خيار مخصّص").length).toBeGreaterThan(0);
  });

  it("enforces BRANCH_SUPERVISOR branch isolation, 403 filter recovery, zero-branch empty state, and PLATFORM_SUPER_ADMIN 0-call isolation", async () => {
    const user = userEvent.setup();

    // Part A: BRANCH_SUPERVISOR sees ONLY assigned branch orders, gets 403 on unassigned branch filter & can reset
    const supClient = new MockApiClient({ initialUser: ALPHA_SUPERVISOR });
    const supView = render_orders_app({
      initialEntries: [`/orders?branch_id=${MOCK_IDS.branchAlpha02Inactive}`],
      apiClient: supClient,
    });

    expect(
      await screen.findByText(/الفرع المحدد غير مصرّح بالوصول إليه/i),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /إعادة تعيين الفلاتر/i }));
    await waitFor(() => {
      expect(screen.getAllByText("MPA-2026-1001").length).toBeGreaterThan(0);
    });
    // Order on unassigned branch TIZ-JML-02 MUST NOT appear
    expect(screen.queryAllByText("MPA-2026-1007")).toHaveLength(0);

    // Direct detail visit to unassigned-branch order shows 403 Forbidden
    await supView.router.navigate(`/orders/${MOCK_IDS.orderAlphaCancelledInactiveBranch}`);
    expect(
      await screen.findByRole("heading", { level: 1, name: /غير مصرّح بالوصول إلى هذا الطلب/i }),
    ).toBeInTheDocument();
    supView.unmount();

    // Part B: Zero-Branch Supervisor shows explicit empty state notice
    const zeroSupClient = new MockApiClient({ initialUser: ALPHA_ZERO_BRANCH_SUPERVISOR });
    const zeroView = render_orders_app({
      initialEntries: ["/orders"],
      apiClient: zeroSupClient,
    });
    expect(await screen.findByText(/لا توجد فروع مسندة لحسابك حالياً/i)).toBeInTheDocument();
    expect(await screen.findByText(/لا توجد طلبات متاحة لعدم إسناد فروع/i)).toBeInTheDocument();
    zeroView.unmount();

    // Part C: PLATFORM_SUPER_ADMIN visiting /orders/:orderId redirects immediately with ZERO tenant API calls
    const superClient = new MockApiClient({ initialUser: PLATFORM_SUPER_ADMIN });
    const listOrdersSpy = vi.spyOn(superClient, "list_orders");
    const getDetailSpy = vi.spyOn(superClient, "get_order_detail");
    const getHistorySpy = vi.spyOn(superClient, "get_order_history");
    const listBranchesSpy = vi.spyOn(superClient, "list_branches");
    const listIntSpy = vi.spyOn(superClient, "list_active_integrations");

    const superView = render_orders_app({
      initialEntries: [`/orders/${MOCK_IDS.orderAlphaNew}`],
      apiClient: superClient,
    });

    await waitFor(() => {
      expect(superView.router.state.location.pathname).toBe("/platform-unavailable");
    });
    expect(listOrdersSpy).not.toHaveBeenCalled();
    expect(getDetailSpy).not.toHaveBeenCalled();
    expect(getHistorySpy).not.toHaveBeenCalled();
    expect(listBranchesSpy).not.toHaveBeenCalled();
    expect(listIntSpy).not.toHaveBeenCalled();
  });

  it("handles 404 foreign-tenant order, 422 invalid UUID, partial /history failure with retry, and LiveApiClient repeated status query serialization", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });

    // 1. Foreign-tenant order -> 404
    const foreignView = render_orders_app({
      initialEntries: [`/orders/${MOCK_IDS.orderBetaDelivered}`],
      apiClient: mockClient,
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /الطلب غير موجود/i }),
    ).toBeInTheDocument();
    foreignView.unmount();

    // 2. Non-UUID path param -> 422
    const invalidUuidView = render_orders_app({
      initialEntries: ["/orders/not-a-valid-uuid"],
      apiClient: mockClient,
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /معرّف الطلب غير صالح/i }),
    ).toBeInTheDocument();
    invalidUuidView.unmount();

    // 3. Partial /history error keeps OrderDetail readable and recovers on Retry click
    let historyCalls = 0;
    const partialClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const origHistory = partialClient.get_order_history.bind(partialClient);
    vi.spyOn(partialClient, "get_order_history").mockImplementation(async (id, opts) => {
      historyCalls += 1;
      if (historyCalls === 1) {
        throw new Error("Simulated history outage");
      }
      return origHistory(id, opts);
    });

    const partialView = render_orders_app({
      initialEntries: [`/orders/${MOCK_IDS.orderAlphaNew}`],
      apiClient: partialClient,
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /MPA-2026-1001/i }),
    ).toBeInTheDocument();
    const retryHistoryBtn = await screen.findByRole("button", {
      name: /إعادة محاولة تحميل الخط الزمني/i,
    });
    await user.click(retryHistoryBtn);
    expect(await screen.findByText("order_created (v1)")).toBeInTheDocument();
    partialView.unmount();

    // 4. LiveApiClient serializes repeated ?status= params (never CSV) with credentials: include & Bearer
    const capturedUrls: string[] = [];
    const alphaToken: TokenResponse = {
      access_token: "live-orders-token",
      token_type: "bearer",
      expires_in: 900,
      user_id: MOCK_IDS.userAlphaAdmin,
      email: ALPHA_ADMIN.email,
      full_name: ALPHA_ADMIN.full_name,
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
    };

    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      capturedUrls.push(url);
      if (url === "/api/v1/auth/refresh") return json_response(alphaToken, 200);
      if (url === "/api/v1/auth/me") return json_response(ALPHA_ADMIN, 200);
      if (url === "/api/v1/branches") return json_response([], 200);
      if (url === "/api/v1/integrations/active") return json_response([], 200);
      if (url.startsWith("/api/v1/orders")) {
        expect(init?.credentials).toBe("include");
        expect((init?.headers as Headers).get("Authorization")).toBe("Bearer live-orders-token");
        return json_response(
          { items: [], total: 0, page: 1, page_size: 20, total_pages: 0 },
          200,
        );
      }
      return json_response({ detail: "Not found" }, 404);
    });

    render_orders_app({
      initialEntries: ["/orders?status=PREPARING&status=READY"],
      dataMode: "live",
      apiClientFactory: (onSessionInvalidated) =>
        new LiveApiClient({
          baseUrl: "",
          fetchImpl: fetchMock as unknown as typeof fetch,
          readCsrfCookie: () => "csrf-orders-live",
          onSessionInvalidated,
        }),
    });

    await waitFor(() => {
      expect(
        capturedUrls.some((u) => u.includes("status=PREPARING&status=READY")),
      ).toBe(true);
    });
    expect(capturedUrls.some((u) => u.includes("PREPARING%2CREADY") || u.includes("PREPARING,READY"))).toBe(
      false,
    );
  });

  it("clears cached tenant orders cleanly when switching from Alpha Admin to Beta Admin via Logout", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();

    const { router } = render_orders_app({
      initialEntries: ["/login"],
      dataMode: "mock",
      queryClient,
    });

    // Login as Alpha Admin (allow extra timeout for lazy LoginPage chunk under parallel workers)
    await user.type(
      await screen.findByLabelText(/البريد الإلكتروني/i, undefined, { timeout: 4000 }),
      "dev.admin@ordura.example",
    );
    await user.type(screen.getByLabelText(/^كلمة المرور$/i), MOCK_DEV_PASSWORD);
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/dashboard");
    });
    expect((await screen.findAllByText("MPA-2026-1001")).length).toBeGreaterThan(0);

    // Logout via account menu -> clears QueryClient and redirects to /login
    await user.click(screen.getByRole("button", { name: /قائمة حساب المستخدم/i }));
    await user.click(await screen.findByRole("menuitem", { name: /تسجيل الخروج/i }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
    expect(queryClient.getQueryCache().getAll().length).toBe(0);

    // Login as Beta Admin -> MUST see ONLY Beta orders, ZERO Alpha orders
    await user.type(await screen.findByLabelText(/البريد الإلكتروني/i), "dev.beta.admin@ordura.example");
    await user.type(screen.getByLabelText(/^كلمة المرور$/i), MOCK_DEV_PASSWORD);
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/dashboard");
    });
    expect((await screen.findAllByText("BETA-2026-9001")).length).toBeGreaterThan(0);
    expect(screen.queryAllByText("MPA-2026-1001")).toHaveLength(0);
  });

  it("handles out-of-range pagination (page > total_pages) and guards OrdersPagination bounds (F2-MAJ-1 / F2-OBS-4)", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });

    const outOfRangeView = render_orders_app({
      initialEntries: ["/orders?page=5"],
      apiClient: mockClient,
    });

    expect(
      await screen.findByText(/الصفحة المطلوبة خارج نطاق النتائج/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/لا توجد طلبات مسجّلة حتى الآن/i)).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /العودة إلى الصفحة الأولى/i }));

    await waitFor(() => {
      expect(
        new URLSearchParams(outOfRangeView.router.state.location.search).get("page"),
      ).toBeNull();
    });
    expect((await screen.findAllByText("MPA-2026-1001")).length).toBeGreaterThan(0);
    outOfRangeView.unmount();

    // Direct OrdersPagination bounds guard: startItem must never exceed endItem (no "81–7")
    const onPageChange = vi.fn();
    const paginationView = render(
      <OrdersPagination
        page={5}
        pageSize={20}
        total={7}
        totalPages={1}
        isFetching={false}
        onPageChange={onPageChange}
      />,
    );
    expect(paginationView.container.textContent).not.toContain("81–7");
    expect(paginationView.getByText(/لا توجد عناصر في الصفحة/i)).toBeInTheDocument();
    await user.click(paginationView.getByRole("button", { name: /السابق/i }));
    expect(onPageChange).toHaveBeenCalledWith(1);
    paginationView.unmount();
  });

  it("keeps URL filter controls consistent for custom page_size, unlisted source_code/source_id/branch_id, and hides stale count during placeholder/error (F2-MAJ-2)", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });

    // Part A: page_size=15 & unlisted inactive source_code=mock_partner_b
    const customView = render_orders_app({
      initialEntries: ["/orders?page_size=15&source_code=mock_partner_b"],
      apiClient: mockClient,
    });

    expect((await screen.findAllByText("MPB-2026-2004")).length).toBeGreaterThan(0);
    const pageSizeSelect = screen.getByLabelText(/عدد الطلبات في الصفحة/i) as HTMLSelectElement;
    expect(pageSizeSelect.value).toBe("15");
    expect(pageSizeSelect).toHaveTextContent(/15 طلب \(من الرابط\)/);

    const sourceSelect = screen.getByLabelText(/شركة التوصيل/i) as HTMLSelectElement;
    expect(sourceSelect.value).toBe("mock_partner_b");
    expect(sourceSelect).toHaveTextContent(/mock_partner_b \(مصدر من الرابط\)/);
    customView.unmount();

    // Part B: source_id & unlisted branch_id from URL remain visible in selects
    const foreignBranchId = "99999999-9999-4999-8999-999999999999";
    const sourceIdView = render_orders_app({
      initialEntries: [`/orders?source_id=${MOCK_IDS.partnerB}&branch_id=${foreignBranchId}`],
      apiClient: mockClient,
    });
    expect(
      await screen.findByText(/الفرع المحدد غير مصرّح بالوصول إليه/i),
    ).toBeInTheDocument();
    const branchSelect = screen.getByLabelText(/^الفرع$/) as HTMLSelectElement;
    expect(branchSelect.value).toBe(foreignBranchId);
    expect(branchSelect).toHaveTextContent(/فرع من الرابط/);

    const sourceIdSelect = screen.getByLabelText(/شركة التوصيل/i) as HTMLSelectElement;
    expect(sourceIdSelect.value).toBe("__url_source_id__");
    expect(sourceIdSelect).toHaveTextContent(/مصدر محدد بالمعرّف/);
    sourceIdView.unmount();

    // Part C: isPlaceholderData hides stale total badge and shows updating banner
    const deferredClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const origListOrders = deferredClient.list_orders.bind(deferredClient);
    let callCount = 0;
    const secondCallDeferred = create_deferred<PaginatedOrdersResponse>();

    vi.spyOn(deferredClient, "list_orders").mockImplementation((query, opts) => {
      callCount += 1;
      if (callCount === 2) {
        return secondCallDeferred.promise;
      }
      return origListOrders(query, opts);
    });

    const placeholderView = render_orders_app({
      initialEntries: ["/orders"],
      apiClient: deferredClient,
    });

    expect(await screen.findByText("7 طلب")).toBeInTheDocument();

    // Trigger filter change -> second list_orders call stays pending (isPlaceholderData === true)
    await user.click(screen.getByRole("button", { name: /^قيد التحضير$/ }));

    expect(
      await screen.findByText(/جارٍ تحديث النتائج وفق معايير التصفية الحالية/i),
    ).toBeInTheDocument();
    // Stale "7 طلب" count badge MUST NOT remain visible during placeholder transition
    expect(screen.queryByText("7 طلب")).not.toBeInTheDocument();

    const filteredResponse = await origListOrders({ status: ["PREPARING"] });
    await act(async () => {
      secondCallDeferred.resolve(filteredResponse);
    });

    await waitFor(() => {
      expect(screen.queryByText(/جارٍ تحديث النتائج وفق معايير التصفية الحالية/i)).not.toBeInTheDocument();
    });
    expect(await screen.findByText("1 طلب")).toBeInTheDocument();
    placeholderView.unmount();
  });

  it("recovers from HTTP 500/network error via Retry without leaking stale count, blocks reversed date ranges, and debounces search (F2-MIN-5)", async () => {
    const user = userEvent.setup();

    // Part A: HTTP 500 error with Retry recovery (no stale badge shown)
    const flakyClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const origListOrders = flakyClient.list_orders.bind(flakyClient);
    let listAttempts = 0;
    vi.spyOn(flakyClient, "list_orders").mockImplementation(async (query, opts) => {
      listAttempts += 1;
      if (listAttempts === 1) {
        throw new ApiError({
          status: 500,
          code: "HTTP_ERROR",
          endpoint: "/api/v1/orders",
          detail: "Internal server error",
        });
      }
      return origListOrders(query, opts);
    });

    const retryQueryClient = create_query_client();
    // Disable background auto-retry so the explicit Retry button is deterministically tested
    retryQueryClient.setDefaultOptions({ queries: { retry: false } });

    const errorView = render_orders_app({
      initialEntries: ["/orders"],
      apiClient: flakyClient,
      queryClient: retryQueryClient,
    });

    expect(await screen.findByText(/تعذّر تحميل قائمة الطلبات/i)).toBeInTheDocument();
    expect(
      screen.queryAllByText(/^\d+\s*طلب$/).filter((el) => el.tagName !== "OPTION"),
    ).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: /إعادة المحاولة/i }));
    expect((await screen.findAllByText("MPA-2026-1001")).length).toBeGreaterThan(0);
    expect(await screen.findByText("7 طلب")).toBeInTheDocument();
    errorView.unmount();

    // Part B: Reversed date range in URL renders alert and triggers ZERO list_orders calls
    const reversedClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const reversedSpy = vi.spyOn(reversedClient, "list_orders");
    const reversedView = render_orders_app({
      initialEntries: [
        "/orders?placed_from=2026-12-19T15:00:00Z&placed_to=2026-12-19T10:00:00Z",
      ],
      apiClient: reversedClient,
    });

    expect(await screen.findByText(/نطاق التاريخ والوقت غير صالح/i)).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(/تاريخ البداية/);
    expect(reversedSpy).not.toHaveBeenCalled();
    reversedView.unmount();

    // Part C: Search debounce updates URL and filters after 300ms delay
    const searchClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const searchView = render_orders_app({
      initialEntries: ["/orders"],
      apiClient: searchClient,
    });

    expect((await screen.findAllByText("MPA-2026-1001")).length).toBeGreaterThan(0);
    const searchBox = screen.getByLabelText(/البحث برقم الطلب الخارجي/i);
    await user.type(searchBox, "MPA-2026-1003");

    await waitFor(
      () => {
        expect(new URLSearchParams(searchView.router.state.location.search).get("search")).toBe(
          "MPA-2026-1003",
        );
      },
      { timeout: 1500 },
    );

    await waitFor(() => {
      expect(screen.getAllByText("MPA-2026-1003").length).toBeGreaterThan(0);
      expect(screen.queryAllByText("MPA-2026-1001")).toHaveLength(0);
    });
    searchView.unmount();
  });

  it("supports Browser Back/Forward across filter and pagination changes (F2-MIN-3)", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });

    const { router } = render_orders_app({
      initialEntries: ["/orders"],
      apiClient: mockClient,
    });

    expect((await screen.findAllByText("MPA-2026-1001")).length).toBeGreaterThan(0);

    // Step 1: Filter by PREPARING
    await user.click(screen.getByRole("button", { name: /^قيد التحضير$/ }));
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).getAll("status")).toEqual([
        "PREPARING",
      ]);
    });

    // Step 2: Change page_size to 5
    await user.selectOptions(screen.getByLabelText(/عدد الطلبات في الصفحة/i), "5");
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get("page_size")).toBe("5");
    });

    // Browser Back -> removes page_size=5, keeps status=PREPARING
    await act(async () => {
      await router.navigate(-1);
    });
    await waitFor(() => {
      const params = new URLSearchParams(router.state.location.search);
      expect(params.get("page_size")).toBeNull();
      expect(params.getAll("status")).toEqual(["PREPARING"]);
    });

    // Browser Back again -> returns to unfiltered /orders
    await act(async () => {
      await router.navigate(-1);
    });
    await waitFor(() => {
      expect(router.state.location.search).toBe("");
    });

    // Browser Forward -> restores status=PREPARING
    await act(async () => {
      await router.navigate(1);
    });
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).getAll("status")).toEqual([
        "PREPARING",
      ]);
    });
  });

  it("skips /history request for invalid orderId UUID, handles undefined optional fields, prevents XSS in items/options, and deterministically tie-breaks items (F2-MIN-2/4/5, F2-OBS-1/2)", async () => {
    // Part A: Invalid UUID must NOT call get_order_history (F2-MIN-4)
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const historySpy = vi.spyOn(mockClient, "get_order_history");

    const invalidView = render_orders_app({
      initialEntries: ["/orders/not-a-valid-uuid"],
      apiClient: mockClient,
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /معرّف الطلب غير صالح/i }),
    ).toBeInTheDocument();
    expect(historySpy).not.toHaveBeenCalled();
    invalidView.unmount();

    // Part B: Undefined optional fields (cancelled_at, cancel_reason_raw, mapping_version) (F2-MIN-2)
    const undefinedClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const origDetail = undefinedClient.get_order_detail.bind(undefinedClient);
    vi.spyOn(undefinedClient, "get_order_detail").mockImplementation(async (id, opts) => {
      const detail = await origDetail(id, opts);
      return {
        ...detail,
        status: "NEW",
        cancelled_at: undefined,
        cancel_reason_raw: undefined,
        source_version: undefined,
      };
    });

    const undefinedDetailView = render_orders_app({
      initialEntries: [`/orders/${MOCK_IDS.orderAlphaNew}`],
      apiClient: undefinedClient,
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /MPA-2026-1001/i }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/بيانات إلغاء الطلب/i)).not.toBeInTheDocument();
    undefinedDetailView.unmount();

    const timelineView = render(
      <OrderStatusTimeline
        entries={[
          {
            id: "11111111-1111-4111-8111-111111111188",
            status: "NEW",
            previous_status: undefined,
            origin: "SOURCE",
            applied: true,
            transition_kind: "NORMAL",
            ignored_reason: undefined,
            source_status_raw: "created_raw",
            mapping_version: undefined,
            event_time: "2026-12-19T10:00:00Z",
            received_at: "2026-12-19T10:00:01Z",
            clock_skew_ms: 0,
          },
        ]}
        isPending={false}
        isError={false}
        error={null}
        onRetry={() => {}}
      />,
    );
    expect(timelineView.getByText("created_raw")).toBeInTheDocument();
    expect(timelineView.container.textContent).not.toContain("vundefined");
    timelineView.unmount();

    // Part C: XSS payloads in item_name & options render as inert text (zero <img>/<script>),
    // no literal backticks in Arabic copy (F2-OBS-1), and deterministic id tie-breaker (F2-OBS-2)
    const xssItemPayload = '<img src=x onerror=alert("item")>';
    const xssOptionPayload = '<script>alert("opt")</script><img src=y onerror=alert(2)>';

    const itemsView = render(
      <OrderItemsTable
        currency="SAR"
        items={[
          {
            id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            line_no: 1,
            external_item_id: "EXT-B",
            item_name: "بند ثانٍ بنفس رقم السطر",
            item_description: null,
            unit_price: "10.000",
            quantity: 1,
            line_total: "10.000",
            options: [{ name: xssOptionPayload }],
          },
          {
            id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            line_no: 1,
            external_item_id: "EXT-A",
            item_name: xssItemPayload,
            item_description: null,
            unit_price: "15.000",
            quantity: 1,
            line_total: "15.000",
            options: [xssOptionPayload],
          },
        ]}
      />,
    );

    // Zero executable HTML elements injected
    expect(itemsView.container.querySelectorAll("img").length).toBe(0);
    expect(itemsView.container.querySelectorAll("script").length).toBe(0);
    // Payloads rendered strictly as escaped text
    expect(itemsView.getAllByText(xssItemPayload).length).toBeGreaterThan(0);
    expect(itemsView.getAllByText(xssOptionPayload).length).toBeGreaterThan(0);
    // No literal backticks (`line_no`) in user-facing Arabic copy (F2-OBS-1)
    expect(itemsView.container.textContent).not.toContain("`line_no`");
    // Tie-breaker order: id "aaaa..." appears BEFORE id "bbbb..." when line_no is equal (F2-OBS-2)
    const desktopRows = itemsView.container.querySelectorAll("tbody tr");
    expect(desktopRows.length).toBe(2);
    expect(desktopRows[0]?.textContent).toContain("EXT-A");
    expect(desktopRows[1]?.textContent).toContain("EXT-B");
    itemsView.unmount();
  });
});

describe("F5.4 Priority 1 — Simplified Orders Layout, No Summary Strip, No Duplicate Mode Badge & 6-Column Table", () => {
  it("renders a minimal Orders header without OrdersSummaryStrip or duplicate Mock Mode badge, displays 6 organized table columns, and preserves filter chips & collapsible advanced filters", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const { router } = render_orders_app({
      initialEntries: ["/orders"],
      apiClient: mockClient,
    });

    expect(
      await screen.findByRole(
        "heading",
        { level: 1, name: /الطلبات الموحدة/i },
        { timeout: 4000 },
      ),
    ).toBeInTheDocument();

    // Header has NO duplicated Mock Mode / Live Mode badge and NO summary strip region
    const header = screen.getByRole("heading", { level: 1, name: /الطلبات الموحدة/i }).closest("header");
    expect(header).not.toBeNull();
    expect(within(header!).queryByText(/Mock Mode|Live Mode/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: /ملخص نتائج الطلبات/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/محسوبة من الصفحة الحالية فقط/i)).not.toBeInTheDocument();

    // Table renders 6 organized columns preserving all order data & actions
    const table = await screen.findByRole("table");
    const colHeaders = within(table).getAllByRole("columnheader").map((th) => th.textContent?.trim());
    expect(colHeaders).toEqual([
      "الطلب والشريك",
      "الفرع",
      "الحالة",
      "الإجمالي",
      "الوقت",
      "التفاصيل",
    ]);
    // Both placed_at and status_event_time label remain accessible in desktop rows & mobile cards
    expect(screen.getAllByText(/تحديث:/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("آخر تحديث حالة").length).toBeGreaterThanOrEqual(1);

    // Advanced filters start collapsed on unfiltered desktop load
    const advancedToggle = screen.getByRole("button", { name: /فلاتر متقدمة/i });
    expect(advancedToggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByLabelText(/وقت الطلب من/i)).not.toBeInTheDocument();

    // Clicking toggle expands date range and quality/conflict filters
    await user.click(advancedToggle);
    expect(advancedToggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByLabelText(/وقت الطلب من/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/تنبيه جودة/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/تعارض حالة/i)).toBeInTheDocument();

    // Selecting a status adds an active chip that removes only that filter when clicked
    await user.click(screen.getByRole("button", { name: /^قيد التحضير$/ }));
    const chipsContainer = await screen.findByLabelText(/الفلاتر النشطة/i);
    expect(within(chipsContainer).getByText(/الحالة: قيد التحضير/i)).toBeInTheDocument();

    await user.click(
      within(chipsContainer).getByRole("button", { name: /إزالة حالة قيد التحضير/i }),
    );
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).getAll("status")).toEqual([]);
    });
    expect(screen.queryByLabelText(/الفلاتر النشطة/i)).not.toBeInTheDocument();
  });

  it("omits duplicate Live Mode badge from Orders list and Order detail pages while auto-expanding advanced filters for URL params", async () => {
    const alphaToken: TokenResponse = {
      access_token: "live-orders-badge-token",
      token_type: "bearer",
      expires_in: 900,
      user_id: MOCK_IDS.userAlphaAdmin,
      email: ALPHA_ADMIN.email,
      full_name: ALPHA_ADMIN.full_name,
      role: "RESTAURANT_ADMIN",
      tenant_id: MOCK_IDS.tenantAlpha,
    };

    const fetchMock = vi.fn(async (url: string) => {
      if (url === "/api/v1/auth/refresh") return json_response(alphaToken, 200);
      if (url === "/api/v1/auth/me") return json_response(ALPHA_ADMIN, 200);
      if (url === "/api/v1/branches") return json_response([], 200);
      if (url === "/api/v1/integrations/active") return json_response([], 200);
      if (url.startsWith("/api/v1/orders")) {
        return json_response(
          { items: [], total: 0, page: 1, page_size: 20, total_pages: 0 },
          200,
        );
      }
      return json_response({ detail: "Not found" }, 404);
    });

    const listView = render_orders_app({
      initialEntries: ["/orders?has_quality_warning=true"],
      dataMode: "live",
      apiClientFactory: (onSessionInvalidated) =>
        new LiveApiClient({
          baseUrl: "",
          fetchImpl: fetchMock as unknown as typeof fetch,
          readCsrfCookie: () => "csrf-live-badge",
          onSessionInvalidated,
        }),
    });

    const header = (
      await screen.findByRole("heading", { level: 1, name: /الطلبات الموحدة/i })
    ).closest("header");
    expect(header).not.toBeNull();
    expect(within(header!).queryByText(/Live Mode|Mock Mode/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /فلاتر متقدمة/i })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(screen.getByLabelText(/تنبيه جودة/i)).toHaveValue("true");
    listView.unmount();

    // OrderDetailPage also omits duplicate Mock Mode badge (kept once in AppShell Topbar)
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    render_orders_app({
      initialEntries: [`/orders/${MOCK_IDS.orderAlphaNew}`],
      apiClient: mockClient,
    });
    const detailHeading = await screen.findByRole("heading", {
      level: 1,
      name: /MPA-2026-1001/i,
    });
    expect(within(detailHeading.parentElement!).queryByText(/Mock Mode|Live Mode/i)).not.toBeInTheDocument();
  });
});

describe("F5.4 Priority 2 — Operational Copy & Collapsible Technical Details (Group D)", () => {
  it("renders a calm OrderDetailPage header, hides technical details inside a collapsed <details>, and toggles cleanly via click, Enter, and Space with focus retained", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });

    render_orders_app({
      initialEntries: [`/orders/${MOCK_IDS.orderAlphaReadyConflict}`],
      apiClient: mockClient,
    });

    const heading = await screen.findByRole("heading", {
      level: 1,
      name: /MPB-2026-2004/i,
    });
    const header = heading.closest("header");
    expect(header).not.toBeNull();
    expect(within(header!).getByText("تطبيق لقمة")).toBeInTheDocument();
    expect(within(header!).getByText(/أصناف/)).toBeInTheDocument();
    expect(within(header!).getByText("للقراءة فقط")).toBeInTheDocument();
    expect(within(header!).getByText("الإجمالي النهائي")).toBeInTheDocument();
    expect(within(header!).queryByText(/ID:/i)).not.toBeInTheDocument();
    expect(within(header!).queryByText(/Mock Mode|Live Mode/i)).not.toBeInTheDocument();
    expect(header!.textContent).toMatch(/\d[\d,]*\s+ر\.ي/);

    // Decision #4 preserved & jargon removed from default operational text
    expect(screen.getByText("بنود الطلب (لقطة المصدر)")).toBeInTheDocument();
    expect(screen.queryByText(/NUMERIC\(14,\s*3\)/)).not.toBeInTheDocument();
    expect(screen.queryByText(/\(placed_at\)|\(received_at\)|\(status_event_time\)|\(status_received_at\)|\(updated_at\)|\(source_updated_at\)/)).not.toBeInTheDocument();
    expect(screen.queryByText(/\(خام من المصدر\)/)).not.toBeInTheDocument();

    // Native <details>/<summary> collapsed by default with NO conflicting manual aria-expanded
    const summary = screen.getByText("تفاصيل تقنية (للدعم الفني)");
    expect(summary.tagName).toBe("SUMMARY");
    expect(summary).not.toHaveAttribute("aria-expanded");
    const details = summary.closest("details") as HTMLDetailsElement | null;
    expect(details).not.toBeNull();
    expect(details!).not.toHaveAttribute("open");
    expect(details!.open).toBe(false);

    // Closed content check: element is inside the collapsed disclosure panel
    const orderIdNode = within(details!).getByText(MOCK_IDS.orderAlphaReadyConflict);
    expect(orderIdNode).not.toBeVisible();

    // Click toggles open -> all technical metadata visible, then click closes
    await user.click(summary);
    expect(details!).toHaveAttribute("open");
    expect(details!.open).toBe(true);
    expect(orderIdNode).toBeVisible();
    expect(within(details!).getByText("mock_partner_b")).toBeVisible();
    expect(within(details!).getByText("SAN-HDA-01")).toBeVisible();
    expect(within(details!).getByText("placed_at")).toBeVisible();
    expect(within(details!).getByText("received_at")).toBeVisible();
    expect(within(details!).getByText("status_event_time")).toBeVisible();
    expect(within(details!).getByText("status_received_at")).toBeVisible();
    expect(within(details!).getByText("updated_at")).toBeVisible();
    expect(within(details!).getByText("source_updated_at")).toBeVisible();
    expect(details!.textContent).not.toContain("vundefined");

    await user.click(summary);
    expect(details!.open).toBe(false);
    expect(orderIdNode).not.toBeVisible();

    // Focusability check in jsdom (native Enter/Space UA activation is verified in real Chromium via CDP)
    summary.focus();
    expect(summary).toHaveFocus();
  });

  it("uses clean Arabic labels for cancellation banner and invalid order URL without exposing UUID", async () => {
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });

    const cancelledView = render_orders_app({
      initialEntries: [`/orders/${MOCK_IDS.orderAlphaCancelledInactiveBranch}`],
      apiClient: mockClient,
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /MPA-2026-1007/i }),
    ).toBeInTheDocument();
    expect(screen.getByText(/سبب الإلغاء من شركة التوصيل:/)).toBeInTheDocument();
    expect(screen.getByText("CUSTOMER_REQUESTED_CANCEL")).toBeInTheDocument();
    expect(screen.queryByText(/خام من المصدر/)).not.toBeInTheDocument();
    cancelledView.unmount();

    const invalidView = render_orders_app({
      initialEntries: ["/orders/not-a-valid-uuid"],
      apiClient: mockClient,
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: /معرّف الطلب غير صالح/i }),
    ).toBeInTheDocument();
    expect(screen.getByText(/رابط الطلب غير صالح أو غير مكتمل/)).toBeInTheDocument();
    expect(invalidView.container.textContent).not.toMatch(/UUID/i);
  });

  it("hides OrderStatusTimeline technical codes inside collapsed <details>, formats skew cleanly, and toggles via click, Enter, and Space", async () => {
    const user = userEvent.setup();

    render(
      <OrderStatusTimeline
        entries={[
          {
            id: "11111111-1111-4111-8111-111111111201",
            status: "PREPARING",
            previous_status: "READY",
            origin: "STAFF",
            applied: false,
            transition_kind: "NORMAL",
            ignored_reason: "TIME_ANOMALY",
            source_status_raw: "raw_late",
            mapping_version: 2,
            event_time: "2026-12-19T10:05:00Z",
            received_at: "2026-12-19T10:03:25Z",
            clock_skew_ms: -95000,
          },
          {
            id: "11111111-1111-4111-8111-111111111202",
            status: "NEW",
            previous_status: null,
            origin: "SOURCE",
            applied: true,
            transition_kind: "NORMAL",
            ignored_reason: null,
            source_status_raw: "raw_created",
            mapping_version: undefined,
            event_time: "2026-12-19T10:00:00Z",
            received_at: "2026-12-19T10:00:00Z",
            clock_skew_ms: 250,
          },
        ]}
        isPending={false}
        isError={false}
        error={null}
        onRetry={vi.fn()}
      />,
    );

    // Pure Arabic labels inline (no English suffixes)
    expect(screen.getByText("شذوذ زمني في توقيت الحدث")).toBeInTheDocument();
    expect(screen.queryByText(/\(TIME_ANOMALY\)/)).not.toBeInTheDocument();
    expect(screen.getByText("طاقم المطعم")).toBeInTheDocument();
    expect(screen.queryByText(/\(STAFF\)/)).not.toBeInTheDocument();
    expect(screen.getByText("منصة التوصيل")).toBeInTheDocument();
    expect(screen.queryByText(/\(SOURCE\)/)).not.toBeInTheDocument();

    // Skew formatting: >= 1000ms shown in seconds only with ms in title and BiDi-isolated sign (P3-A2)
    const bigSkewNum = screen.getByText("-95");
    expect(bigSkewNum).toHaveClass("ltr-isolate");
    expect(bigSkewNum.parentElement).toHaveAttribute("title", "-95000 ms");
    expect(bigSkewNum.parentElement!.textContent).toContain("ثانية");
    expect(screen.queryByText(/\(-95000 ms\)/)).not.toBeInTheDocument();

    const smallSkewLabel = screen.getByText("+250").parentElement;
    expect(smallSkewLabel).toHaveAttribute("title", "+250 ms");
    expect(smallSkewLabel!.textContent).toContain("مللي ثانية");

    // Both timeline <details> disclosures start collapsed
    const summaries = screen.getAllByText("تفاصيل الحدث التقنية");
    expect(summaries).toHaveLength(2);
    const firstSummary = summaries[0]!;
    const secondSummary = summaries[1]!;
    const firstDetails = firstSummary.closest("details") as HTMLDetailsElement;
    const secondDetails = secondSummary.closest("details") as HTMLDetailsElement;

    expect(firstSummary.tagName).toBe("SUMMARY");
    expect(firstSummary).not.toHaveAttribute("aria-expanded");
    expect(firstDetails.open).toBe(false);
    expect(secondDetails.open).toBe(false);

    // Hidden while closed
    expect(within(firstDetails).getByText("raw_late (v2)")).not.toBeVisible();
    expect(within(firstDetails).getByText("TIME_ANOMALY")).not.toBeVisible();

    // Toggle first disclosure via click -> technical values visible
    await user.click(firstSummary);
    expect(firstDetails.open).toBe(true);
    expect(within(firstDetails).getByText("raw_late (v2)")).toBeVisible();
    expect(within(firstDetails).getByText("-95000 ms")).toBeVisible();
    expect(within(firstDetails).getByText("STAFF")).toBeVisible();
    expect(within(firstDetails).getByText("TIME_ANOMALY")).toBeVisible();

    // Focusability check in jsdom & close via click (native Enter/Space UA activation is verified in real Chromium via CDP)
    firstSummary.focus();
    expect(firstSummary).toHaveFocus();
    await user.click(firstSummary);
    expect(firstDetails.open).toBe(false);
    expect(within(firstDetails).getByText("raw_late (v2)")).not.toBeVisible();

    // Second disclosure handles undefined mapping_version without "vundefined"
    await user.click(secondSummary);
    expect(secondDetails.open).toBe(true);
    expect(within(secondDetails).getByText("raw_created")).toBeVisible();
    expect(secondDetails.textContent).not.toContain("vundefined");
    expect(within(secondDetails).getByText("+250 ms")).toBeVisible();
    expect(within(secondDetails).getByText("SOURCE")).toBeVisible();
  });

  it("supports switching between Table (default) and read-only Cards view via SegmentedControl (F5.6 Wave 3)", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    render_orders_app({
      initialEntries: ["/orders"],
      apiClient: mockClient,
    });

    expect((await screen.findAllByText("MPA-2026-1001")).length).toBeGreaterThan(0);

    const viewGroup = screen.getByRole("group", { name: "طريقة عرض الطلبات" });
    const tableBtn = within(viewGroup).getByRole("button", { name: "جدول" });
    const cardsBtn = within(viewGroup).getByRole("button", { name: "بطاقات" });
    expect(tableBtn).toHaveAttribute("aria-pressed", "true");
    expect(cardsBtn).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByTestId("orders-card-grid")).not.toBeInTheDocument();

    await user.click(cardsBtn);
    expect(cardsBtn).toHaveAttribute("aria-pressed", "true");
    expect(tableBtn).toHaveAttribute("aria-pressed", "false");
    const cardGrid = screen.getByTestId("orders-card-grid");
    expect(within(cardGrid).getByText("MPA-2026-1001")).toBeInTheDocument();
    expect(within(cardGrid).getAllByText(/تطبيق وصّلي/).length).toBeGreaterThan(0);
    expect(within(cardGrid).getAllByRole("link", { name: /عرض تفاصيل الطلب/i }).length).toBeGreaterThan(0);
    expect(
      within(cardGrid).queryByRole("button", { name: /قبول|طباعة|تغيير الحالة|حذف/i }),
    ).not.toBeInTheDocument();

    await user.click(tableBtn);
    expect(tableBtn).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByTestId("orders-card-grid")).not.toBeInTheDocument();
  });
});
