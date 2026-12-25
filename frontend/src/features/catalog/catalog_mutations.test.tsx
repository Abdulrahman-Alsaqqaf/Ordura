import { QueryClient } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { OrduraApiClient } from "@/api/api_client";
import { ApiError } from "@/api/api_error";
import type { CurrentUserResponse, MenuItemDTO, TokenResponse } from "@/api/api_types";
import { LiveApiClient } from "@/api/live_api_client";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { catalog_query_keys } from "@/features/catalog/index";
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

function render_catalog_mutations_app(options: {
  readonly initialEntries: string[];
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
      env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
      queryClient={queryClient}
      apiClient={options.apiClient}
      apiClientFactory={options.apiClientFactory}
    >
      <RouterProvider router={router} />
    </AppProviders>,
  );

  return { ...view, router, queryClient };
}

describe("F3.3 — Canonical Catalog Write Management (Create, Partial Update, Activate/Deactivate)", () => {
  it("creates a new catalog item, preserves server ordering, handles 409 SKU conflict inline, and handles both Live and Mock 422 formats", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const createSpy = vi.spyOn(mockClient, "create_catalog_item");

    render_catalog_mutations_app({
      initialEntries: ["/catalog/items"],
      apiClient: mockClient,
    });

    expect(await screen.findByText(/9 صنف/i)).toBeInTheDocument();

    // Open Create dialog
    await user.click(screen.getByRole("button", { name: /إضافة صنف جديد/i }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveAttribute("dir", "rtl");

    const skuInput = within(dialog).getByLabelText(/رمز الصنف الداخلي/i);
    const nameArInput = within(dialog).getByLabelText(/الاسم الموحّد \(بالعربية\)/i);
    const nameEnInput = within(dialog).getByLabelText(/الاسم الموحّد \(بالإنجليزية\)/i);
    const categoryInput = within(dialog).getByLabelText(/التصنيف/i);

    // 1. Trigger 409 SKU duplicate conflict (Mock format) -> field-level inline error, inputs preserved
    await user.type(skuInput, "SKU-BRG-001");
    await user.type(nameArInput, "برجر دجاج جديد");
    await user.type(nameEnInput, "New Chicken Burger");
    await user.type(categoryInput, "الأطباق الرئيسية");
    await user.click(within(dialog).getByRole("button", { name: /حفظ الصنف/i }));

    expect(
      await within(dialog).findByText(/مستخدم بالفعل لصنف آخر في مطعمك/i),
    ).toBeInTheDocument();
    // Other typed inputs are preserved cleanly
    expect(nameArInput).toHaveValue("برجر دجاج جديد");

    // 2. Simulate Live FastAPI structured 422 (`validationIssues[]`) -> maps field-level Arabic error
    createSpy.mockRejectedValueOnce(
      new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint: "/api/v1/catalog/items",
        detail: "Validation error",
        validationIssues: [
          {
            location: ["body", "canonical_name_ar"],
            message: "Value error, 'canonical_name_ar' contains prohibited format character.",
            type: "value_error",
          },
        ],
      }),
    );
    await user.clear(skuInput);
    await user.type(skuInput, "SKU-NEW-100");
    await user.click(within(dialog).getByRole("button", { name: /حفظ الصنف/i }));
    expect(
      await within(dialog).findByText(/يحتوي حقل الاسم الموحّد \(بالعربية\) على محارف تنسيق مخفية/i),
    ).toBeInTheDocument();

    // 3. Simulate Mock string-only 422 (`validationIssues: []`) -> maps field-level Arabic error
    createSpy.mockRejectedValueOnce(
      new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint: "/api/v1/catalog/items",
        detail: "'category' exceeds maximum length of 100 characters.",
        validationIssues: [],
      }),
    );
    await user.click(within(dialog).getByRole("button", { name: /حفظ الصنف/i }));
    expect(
      await within(dialog).findByText(/يجب ألا يتجاوز التصنيف 100 حرفاً/i),
    ).toBeInTheDocument();

    // 4. Real successful creation -> closes dialog, increments total to 10, displays success banner
    await user.click(within(dialog).getByRole("button", { name: /حفظ الصنف/i }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(await screen.findByText(/تم إنشاء الصنف «برجر دجاج جديد» بنجاح/i)).toBeInTheDocument();
    expect(await screen.findByText(/10 صنف/i)).toBeInTheDocument();

    const table = screen.getByRole("table");
    expect(within(table).getByText("برجر دجاج جديد")).toBeInTheDocument();
    expect(within(table).getByText("SKU-NEW-100")).toBeInTheDocument();
  });

  it("performs diff-only partial updates, clears optional fields via explicit null, prevents {}, and invalidates mappings cache (F4.2)", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const updateSpy = vi.spyOn(mockClient, "update_catalog_item");
    const queryClient = create_query_client();

    // Seed sentinel mappings & stores cache entries to verify F4.2 invalidates mappings (NOT stores)
    const mappingsKey = catalog_query_keys.mappings({ page: 1 });
    const storesKey = catalog_query_keys.stores({});
    queryClient.setQueryData(mappingsKey, { sentinel: true });
    queryClient.setQueryData(storesKey, [{ sentinel: true }]);
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    render_catalog_mutations_app({
      initialEntries: [`/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`],
      apiClient: mockClient,
      queryClient,
    });

    expect(
      await screen.findByRole("heading", { level: 1, name: "برمة لحم بلدي" }),
    ).toBeInTheDocument();

    // Open Edit dialog from detail page
    await user.click(screen.getByRole("button", { name: /تعديل الصنف/i }));
    const dialog = await screen.findByRole("dialog");

    // Submit button is disabled when zero changes have been made (prevents `{}` PATCH)
    const saveBtn = within(dialog).getByRole("button", { name: /حفظ التعديلات/i });
    expect(saveBtn).toBeDisabled();
    expect(updateSpy).not.toHaveBeenCalled();

    // Clear canonical_name_en only -> sends strictly `{ canonical_name_en: null }`
    const nameEnInput = within(dialog).getByLabelText(/الاسم الموحّد \(بالإنجليزية\)/i);
    await user.clear(nameEnInput);
    expect(saveBtn).toBeEnabled();
    await user.click(saveBtn);

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    expect(updateSpy).toHaveBeenCalledTimes(1);
    expect(updateSpy).toHaveBeenCalledWith(MOCK_IDS.menuAlphaClassicBurger, {
      canonical_name_en: null,
    });

    // Detail page updates immediately from setQueryData
    expect(await screen.findByText("غير محدد")).toBeInTheDocument();
    expect(
      await screen.findByText(/تم تحديث بيانات الصنف «برمة لحم بلدي» بنجاح/i),
    ).toBeInTheDocument();

    // Verify catalog items list AND mappings caches were invalidated (F4.2), while stores stays untouched
    expect(invalidateSpy).toHaveBeenCalledWith(
      expect.objectContaining({ queryKey: catalog_query_keys.items_root() }),
    );
    expect(invalidateSpy).toHaveBeenCalledWith(
      expect.objectContaining({ queryKey: catalog_query_keys.mappings_root() }),
    );
    expect(queryClient.getQueryState(mappingsKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(storesKey)?.isInvalidated).toBe(false);
  });

  it("activates and deactivates items via confirmation dialog and preserves authoritative Backend re-ordering", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const updateSpy = vi.spyOn(mockClient, "update_catalog_item");

    render_catalog_mutations_app({
      initialEntries: ["/catalog/items"],
      apiClient: mockClient,
    });

    const table = await screen.findByRole("table");
    expect(within(table).getByText("برمة لحم بلدي")).toBeInTheDocument();

    // Click Deactivate via row DropdownMenu on active item in desktop table
    await user.click(
      within(table).getByRole("button", { name: "إجراءات الصنف برمة لحم بلدي" }),
    );
    await user.click(
      await within(table).findByRole("menuitem", { name: "إيقاف الصنف برمة لحم بلدي" }),
    );
    const confirmDialog = await screen.findByRole("dialog");
    expect(within(confirmDialog).getByText(/تأكيد إيقاف الصنف/i)).toBeInTheDocument();
    expect(within(confirmDialog).getByText(/إيقاف الصنف لا يحذفه/i)).toBeInTheDocument();

    await user.click(within(confirmDialog).getByRole("button", { name: /تأكيد الإيقاف/i }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(updateSpy).toHaveBeenCalledWith(MOCK_IDS.menuAlphaClassicBurger, {
      is_active: false,
    });
    expect(await screen.findByText(/تم إيقاف الصنف «برمة لحم بلدي» بنجاح/i)).toBeInTheDocument();

    // Verify Backend re-ordered the deactivated item below active items (index 7 of 9 rows)
    await waitFor(() => {
      const rows = within(screen.getByRole("table")).getAllByRole("row").slice(1);
      const names = rows.map((row) => within(row).getAllByRole("link")[0]?.textContent?.trim());
      expect(names.indexOf("برمة لحم بلدي")).toBeGreaterThan(names.indexOf("عصير ليمون بالنعناع"));
    });

    // Reactivate the item via row DropdownMenu
    const reorderedTable = screen.getByRole("table");
    await user.click(
      within(reorderedTable).getByRole("button", {
        name: "إجراءات الصنف برمة لحم بلدي",
      }),
    );
    await user.click(
      await within(reorderedTable).findByRole("menuitem", {
        name: "تفعيل الصنف برمة لحم بلدي",
      }),
    );
    const activateDialog = await screen.findByRole("dialog");
    await user.click(within(activateDialog).getByRole("button", { name: /تأكيد التفعيل/i }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(updateSpy).toHaveBeenLastCalledWith(MOCK_IDS.menuAlphaClassicBurger, {
      is_active: true,
    });
    expect(await screen.findByText(/تم تفعيل الصنف «برمة لحم بلدي» بنجاح/i)).toBeInTheDocument();
  });

  it("blocks double-submit and Escape dismissal during in-flight mutation and supports native Radix nested unsaved-changes dialog & focus restoration", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const createSpy = vi.spyOn(mockClient, "create_catalog_item");

    render_catalog_mutations_app({
      initialEntries: ["/catalog/items"],
      apiClient: mockClient,
    });

    const addTrigger = await screen.findByRole("button", { name: /إضافة صنف جديد/i });

    // 1. Untouched form closes on Escape and restores focus to trigger button
    await user.click(addTrigger);
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    await waitFor(() => {
      expect(addTrigger).toHaveFocus();
    });

    // 2. Dirty form pressing Escape opens nested Radix confirm dialog; LIFO Escape closes ONLY confirm dialog
    await user.click(addTrigger);
    const formDialog = await screen.findByRole("dialog");
    await user.type(within(formDialog).getByLabelText(/رمز الصنف الداخلي/i), "SKU-DRAFT-01");
    await user.keyboard("{Escape}");

    const discardTitle = await screen.findByText(/تجاهل التغييرات غير المحفوظة؟/i);
    expect(discardTitle).toBeInTheDocument();

    // LIFO Escape dismisses ONLY nested confirm dialog, keeping form dialog & draft SKU intact
    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByText(/تجاهل التغييرات غير المحفوظة؟/i)).not.toBeInTheDocument();
    });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByLabelText(/رمز الصنف الداخلي/i)).toHaveValue("SKU-DRAFT-01");

    // 3. In-flight submission locks submit/cancel/Escape (preventClose)
    const deferred = create_deferred<MenuItemDTO>();
    createSpy.mockReturnValueOnce(deferred.promise);

    await user.type(screen.getByLabelText(/الاسم الموحّد \(بالعربية\)/i), "صنف قيد الحفظ");
    await user.click(screen.getByRole("button", { name: /حفظ الصنف/i }));

    expect(await screen.findByRole("button", { name: /جارٍ الحفظ/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /إلغاء/i })).toBeDisabled();

    // Escape must NOT close modal while request is in flight
    await user.keyboard("{Escape}");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(createSpy).toHaveBeenCalledTimes(1);

    await act(async () => {
      deferred.resolve({
        id: "dddddddd-dddd-4ddd-8ddd-000000000099",
        internal_sku: "SKU-DRAFT-01",
        canonical_name_ar: "صنف قيد الحفظ",
        canonical_name_en: null,
        category: null,
        is_active: true,
        created_at: "2026-12-20T15:00:00Z",
        updated_at: "2026-12-20T15:00:00Z",
      });
    });

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
  });

  it("enforces role boundaries (BRANCH_SUPERVISOR zero write controls, zero DELETE, PLATFORM_SUPER_ADMIN zero calls), tenant cache isolation after mutation, and LiveApiClient POST/PATCH payloads", async () => {
    const user = userEvent.setup();

    // 1. BRANCH_SUPERVISOR sees ZERO write controls on list & detail pages
    const supervisorClient = new MockApiClient({ initialUser: ALPHA_SUPERVISOR });
    const supView = render_catalog_mutations_app({
      initialEntries: ["/catalog/items"],
      apiClient: supervisorClient,
    });
    expect(await screen.findByText(/للقراءة فقط \(مشرف فرع\)/i)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /إضافة|إنشاء|تعديل|حذف|إيقاف|تفعيل/i }),
    ).not.toBeInTheDocument();

    await act(async () => {
      await supView.router.navigate(`/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`);
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: "برمة لحم بلدي" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /إضافة|إنشاء|تعديل|حذف|إيقاف|تفعيل/i }),
    ).not.toBeInTheDocument();
    supView.unmount();

    // 2. PLATFORM_SUPER_ADMIN invokes ZERO catalog APIs
    const platformClient = new MockApiClient({ initialUser: PLATFORM_SUPER_ADMIN });
    const platCreateSpy = vi.spyOn(platformClient, "create_catalog_item");
    const platUpdateSpy = vi.spyOn(platformClient, "update_catalog_item");
    const platView = render_catalog_mutations_app({
      initialEntries: ["/catalog/items"],
      apiClient: platformClient,
    });
    await waitFor(() => {
      expect(platView.router.state.location.pathname).toBe("/platform-unavailable");
    });
    expect(platCreateSpy).not.toHaveBeenCalled();
    expect(platUpdateSpy).not.toHaveBeenCalled();
    platView.unmount();

    // 3. Tenant cache isolation after creating an item in Alpha -> switching to Beta
    const tenantView = render_catalog_mutations_app({
      initialEntries: ["/catalog/items"],
      apiClientFactory: (onSessionInvalidated) =>
        new MockApiClient({ initialUser: ALPHA_ADMIN, onSessionInvalidated }),
    });

    expect(await screen.findByText(/9 صنف/i)).toBeInTheDocument();
    // RESTAURANT_ADMIN NEVER sees DELETE button
    expect(screen.queryByRole("button", { name: /حذف/i })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /إضافة صنف جديد/i }));
    const createDialog = await screen.findByRole("dialog");
    await user.type(within(createDialog).getByLabelText(/رمز الصنف الداخلي/i), "SKU-ALPHA-ONLY");
    await user.type(
      within(createDialog).getByLabelText(/الاسم الموحّد \(بالعربية\)/i),
      "صنف ألفا الحصري",
    );
    await user.click(within(createDialog).getByRole("button", { name: /حفظ الصنف/i }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(await screen.findByText(/10 صنف/i)).toBeInTheDocument();

    // Logout Alpha via account menu and login Beta -> newly created Alpha item NEVER leaks into Beta
    await user.click(screen.getByRole("button", { name: /قائمة حساب المستخدم/i }));
    await user.click(await screen.findByRole("menuitem", { name: /تسجيل الخروج/i }));
    const emailInput = await screen.findByLabelText(/البريد الإلكتروني/i);
    await user.type(emailInput, "dev.beta.admin@ordura.example");
    await user.type(screen.getByLabelText(/^كلمة المرور$/i), MOCK_DEV_PASSWORD);
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));

    await waitFor(() => {
      expect(tenantView.router.state.location.pathname).not.toBe("/login");
    });
    await act(async () => {
      await tenantView.router.navigate("/catalog/items");
    });
    const betaTable = await screen.findByRole("table");
    expect(within(betaTable).getByText("بيتزا شيبام")).toBeInTheDocument();
    expect(screen.queryByText("صنف ألفا الحصري")).not.toBeInTheDocument();
    tenantView.unmount();

    // 4. LiveApiClient POST & PATCH payload serialization contract proof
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
    const createdDto: MenuItemDTO = {
      id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      internal_sku: "SKU-LIVE-01",
      canonical_name_ar: "صنف لايف",
      canonical_name_en: null,
      category: null,
      is_active: true,
      created_at: "2026-12-20T15:00:00Z",
      updated_at: "2026-12-20T15:00:00Z",
    };

    fetchMock
      .mockResolvedValueOnce(json_response(tokenPayload, 200))
      .mockResolvedValueOnce(json_response(ALPHA_ADMIN, 200))
      .mockResolvedValueOnce(json_response(createdDto, 201))
      .mockResolvedValueOnce(json_response({ ...createdDto, is_active: false }, 200));

    const liveClient = new LiveApiClient({ baseUrl: "", fetchImpl: fetchMock });
    await liveClient.login({ email: ALPHA_ADMIN.email, password: "TestPassword123!" });

    await liveClient.create_catalog_item({
      internal_sku: "SKU-LIVE-01",
      canonical_name_ar: "صنف لايف",
      canonical_name_en: null,
      category: null,
      is_active: true,
    });
    const postCall = fetchMock.mock.calls[2];
    expect(postCall?.[0]).toBe("/api/v1/catalog/items");
    expect(postCall?.[1]?.method).toBe("POST");
    expect(JSON.parse(String(postCall?.[1]?.body))).toEqual({
      internal_sku: "SKU-LIVE-01",
      canonical_name_ar: "صنف لايف",
      canonical_name_en: null,
      category: null,
      is_active: true,
    });

    await liveClient.update_catalog_item(createdDto.id, { is_active: false });
    const patchCall = fetchMock.mock.calls[3];
    expect(patchCall?.[0]).toBe(`/api/v1/catalog/items/${createdDto.id}`);
    expect(patchCall?.[1]?.method).toBe("PATCH");
    expect(JSON.parse(String(patchCall?.[1]?.body))).toEqual({ is_active: false });
  });

  it("supports editing and toggling items from desktop table, mobile cards, and detail page, plus feedback banner dismissal and detail link (F3.3-OBS-4)", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const updateSpy = vi.spyOn(mockClient, "update_catalog_item");

    const { router } = render_catalog_mutations_app({
      initialEntries: ["/catalog/items"],
      apiClient: mockClient,
    });

    const table = await screen.findByRole("table");
    expect(within(table).getByText("برمة لحم بلدي")).toBeInTheDocument();

    // 1. Edit from desktop table row DropdownMenu
    await user.click(
      within(table).getByRole("button", { name: "إجراءات الصنف برمة لحم بلدي" }),
    );
    await user.click(
      await within(table).findByRole("menuitem", { name: "تعديل الصنف برمة لحم بلدي" }),
    );
    const desktopEditDialog = await screen.findByRole("dialog");
    const desktopCategoryInput = within(desktopEditDialog).getByLabelText(/التصنيف/i);
    await user.clear(desktopCategoryInput);
    await user.type(desktopCategoryInput, "برجر مشوي");
    await user.click(within(desktopEditDialog).getByRole("button", { name: /حفظ التعديلات/i }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(updateSpy).toHaveBeenLastCalledWith(MOCK_IDS.menuAlphaClassicBurger, {
      category: "برجر مشوي",
    });

    // Verify feedback banner displays detail link and can be dismissed cleanly
    const desktopBannerText = await screen.findByText(
      /تم تحديث بيانات الصنف «برمة لحم بلدي» بنجاح/i,
    );
    const desktopBanner = desktopBannerText.closest('[role="status"]') as HTMLElement;
    expect(desktopBanner).not.toBeNull();
    const desktopDetailLink = within(desktopBanner).getByRole("link", { name: "عرض التفاصيل" });
    expect(desktopDetailLink).toHaveAttribute(
      "href",
      `/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`,
    );
    await user.click(within(desktopBanner).getByRole("button", { name: "إغلاق الإشعار" }));
    expect(
      screen.queryByText(/تم تحديث بيانات الصنف «برمة لحم بلدي» بنجاح/i),
    ).not.toBeInTheDocument();

    // 2. Edit from mobile card DropdownMenu (trigger outside the desktop <table>)
    const allActionTriggers = screen.getAllByRole("button", {
      name: "إجراءات الصنف برمة لحم بلدي",
    });
    const mobileEditTrigger = allActionTriggers.find((btn) => !table.contains(btn));
    expect(mobileEditTrigger).toBeDefined();

    await user.click(mobileEditTrigger!);
    const mobileEditButton = await screen.findByRole("menuitem", {
      name: "تعديل الصنف برمة لحم بلدي",
    });
    await user.click(mobileEditButton);
    const mobileEditDialog = await screen.findByRole("dialog");
    const mobileNameEnInput = within(mobileEditDialog).getByLabelText(
      /الاسم الموحّد \(بالإنجليزية\)/i,
    );
    await user.clear(mobileNameEnInput);
    await user.type(mobileNameEnInput, "Grilled Beef Burger");
    await user.click(within(mobileEditDialog).getByRole("button", { name: /حفظ التعديلات/i }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(updateSpy).toHaveBeenLastCalledWith(MOCK_IDS.menuAlphaClassicBurger, {
      canonical_name_en: "Grilled Beef Burger",
    });

    // Navigate to item detail page via the feedback banner's "عرض التفاصيل" link
    const mobileBannerText = await screen.findByText(
      /تم تحديث بيانات الصنف «برمة لحم بلدي» بنجاح/i,
    );
    const mobileBanner = mobileBannerText.closest('[role="status"]') as HTMLElement;
    await user.click(within(mobileBanner).getByRole("link", { name: "عرض التفاصيل" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe(
        `/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`,
      );
    });
    const detailEnglishNames = await screen.findAllByText("Grilled Beef Burger");
    expect(detailEnglishNames.length).toBe(2);

    // 3. Toggle deactivate & reactivate directly from detail page + dismiss detail banner
    await user.click(screen.getByRole("button", { name: /إيقاف الصنف/i }));
    const detailDeactivateDialog = await screen.findByRole("dialog");
    await user.click(
      within(detailDeactivateDialog).getByRole("button", { name: /تأكيد الإيقاف/i }),
    );

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(updateSpy).toHaveBeenLastCalledWith(MOCK_IDS.menuAlphaClassicBurger, {
      is_active: false,
    });
    const detailFeedback = await screen.findByText(/تم إيقاف الصنف «برمة لحم بلدي» بنجاح/i);
    expect(screen.getByRole("button", { name: /تفعيل الصنف/i })).toBeInTheDocument();
    const detailBanner = detailFeedback.closest('[role="status"]') as HTMLElement;
    await user.click(within(detailBanner).getByRole("button", { name: "إغلاق الإشعار" }));
    expect(
      screen.queryByText(/تم إيقاف الصنف «برمة لحم بلدي» بنجاح/i),
    ).not.toBeInTheDocument();

    // Reactivate from detail page
    await user.click(screen.getByRole("button", { name: /تفعيل الصنف/i }));
    const detailActivateDialog = await screen.findByRole("dialog");
    await user.click(within(detailActivateDialog).getByRole("button", { name: /تأكيد التفعيل/i }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(updateSpy).toHaveBeenLastCalledWith(MOCK_IDS.menuAlphaClassicBurger, {
      is_active: true,
    });

    // 4. Return to list and toggle deactivate from mobile card DropdownMenu
    await user.click(screen.getByRole("link", { name: /العودة إلى أصناف الكتالوج/i }));
    const returnedTable = await screen.findByRole("table");
    const allReturnTriggers = screen.getAllByRole("button", {
      name: "إجراءات الصنف برمة لحم بلدي",
    });
    const mobileToggleTrigger = allReturnTriggers.find((btn) => !returnedTable.contains(btn));
    expect(mobileToggleTrigger).toBeDefined();

    await user.click(mobileToggleTrigger!);
    const mobileToggleButton = await screen.findByRole("menuitem", {
      name: "إيقاف الصنف برمة لحم بلدي",
    });
    await user.click(mobileToggleButton);
    const mobileToggleDialog = await screen.findByRole("dialog");
    await user.click(within(mobileToggleDialog).getByRole("button", { name: /تأكيد الإيقاف/i }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(updateSpy).toHaveBeenLastCalledWith(MOCK_IDS.menuAlphaClassicBurger, {
      is_active: false,
    });
    expect(await screen.findByText(/تم إيقاف الصنف «برمة لحم بلدي» بنجاح/i)).toBeInTheDocument();
  });

  it("handles nested discard confirmation (continue vs discard + focus restoration), nested overlay stacking (F3.3-MIN-2), and outside-click during/after pending (F3.3-OBS-4)", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const createSpy = vi.spyOn(mockClient, "create_catalog_item");

    render_catalog_mutations_app({
      initialEntries: ["/catalog/items"],
      apiClient: mockClient,
    });

    const addTrigger = await screen.findByRole("button", { name: /إضافة صنف جديد/i });

    // 1. Dirty form -> Cancel -> nested confirmation dialog opens; verify F3.3-MIN-2 overlay stacking
    await user.click(addTrigger);
    const formDialog = await screen.findByRole("dialog");
    await user.type(within(formDialog).getByLabelText(/رمز الصنف الداخلي/i), "SKU-DISCARD-01");
    await user.click(within(formDialog).getByRole("button", { name: /إلغاء/i }));

    expect(await screen.findByText(/تجاهل التغييرات غير المحفوظة؟/i)).toBeInTheDocument();

    // F3.3-MIN-2 proof: both overlays use z-[var(--primitive-z-modal)] and Overlay 2 follows Dialog 1 in DOM
    const openOverlays = Array.from(
      document.querySelectorAll<HTMLElement>('[data-state="open"].fixed.inset-0'),
    );
    const openDialogs = screen.getAllByRole("dialog", { hidden: true });
    expect(openOverlays.length).toBe(2);
    expect(openDialogs.length).toBe(2);
    for (const overlay of openOverlays) {
      expect(overlay.className).toContain("z-[var(--primitive-z-modal)]");
      expect(overlay.className).not.toContain("z-[var(--primitive-z-overlay)]");
    }
    expect(
      Boolean(openDialogs[0]!.compareDocumentPosition(openOverlays[1]!) & Node.DOCUMENT_POSITION_FOLLOWING),
    ).toBe(true);
    expect(
      Boolean(openOverlays[1]!.compareDocumentPosition(openDialogs[1]!) & Node.DOCUMENT_POSITION_FOLLOWING),
    ).toBe(true);

    // 2. Click "متابعة التعديل" -> closes ONLY confirm dialog and preserves unsaved input
    await user.click(screen.getByRole("button", { name: "متابعة التعديل" }));
    await waitFor(() => {
      expect(screen.queryByText(/تجاهل التغييرات غير المحفوظة؟/i)).not.toBeInTheDocument();
    });
    expect(screen.getByLabelText(/رمز الصنف الداخلي/i)).toHaveValue("SKU-DISCARD-01");

    // 3. Click Cancel again -> click "تجاهل وإغلاق" -> closes BOTH dialogs and restores focus to trigger
    await user.click(screen.getByRole("button", { name: /إلغاء/i }));
    await user.click(await screen.findByRole("button", { name: "تجاهل وإغلاق" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    await waitFor(() => {
      expect(addTrigger).toHaveFocus();
    });

    // 4. Outside-click on clean dialog closes immediately and restores focus
    await user.click(addTrigger);
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    const cleanOverlay = document.querySelector<HTMLElement>('[data-state="open"].fixed.inset-0');
    expect(cleanOverlay).not.toBeNull();
    await user.click(cleanOverlay!);
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    await waitFor(() => {
      expect(addTrigger).toHaveFocus();
    });

    // 5. Outside-click while isPending is blocked (`preventClose`), and re-enabled after settlement
    await user.click(addTrigger);
    const pendingDialog = await screen.findByRole("dialog");
    await user.type(within(pendingDialog).getByLabelText(/رمز الصنف الداخلي/i), "SKU-OUT-01");
    await user.type(
      within(pendingDialog).getByLabelText(/الاسم الموحّد \(بالعربية\)/i),
      "صنف اختبار النقر الخارجي",
    );

    const deferred = create_deferred<MenuItemDTO>();
    createSpy.mockReturnValueOnce(deferred.promise);
    await user.click(within(pendingDialog).getByRole("button", { name: /حفظ الصنف/i }));
    expect(await screen.findByRole("button", { name: /جارٍ الحفظ/i })).toBeDisabled();

    const pendingOverlay = document.querySelector<HTMLElement>(
      '[data-state="open"].fixed.inset-0',
    );
    expect(pendingOverlay).not.toBeNull();
    await user.click(pendingOverlay!);
    // Must stay open while request is in flight
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    await act(async () => {
      deferred.resolve({
        id: "dddddddd-dddd-4ddd-8ddd-000000000101",
        internal_sku: "SKU-OUT-01",
        canonical_name_ar: "صنف اختبار النقر الخارجي",
        canonical_name_en: null,
        category: null,
        is_active: true,
        created_at: "2026-12-20T16:00:00Z",
        updated_at: "2026-12-20T16:00:00Z",
      });
    });
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    // After pending completes, outside-click works again on a newly opened dialog
    await user.click(addTrigger);
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    const postPendingOverlay = document.querySelector<HTMLElement>(
      '[data-state="open"].fixed.inset-0',
    );
    expect(postPendingOverlay).not.toBeNull();
    await user.click(postPendingOverlay!);
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
  });

  it("preserves unsaved edits across background detailQuery refetches (F3.3-MIN-1) and invalidates detail cache on 404 PATCH (F3.3-OBS-1)", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const getItemSpy = vi.spyOn(mockClient, "get_catalog_item");
    const updateSpy = vi.spyOn(mockClient, "update_catalog_item");
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: 0 }, mutations: { retry: false } },
    });

    // Seed sentinel mappings cache entry to verify 404 invalidation still never touches mappings
    const mappingsKey = catalog_query_keys.mappings({ page: 1 });
    queryClient.setQueryData(mappingsKey, { sentinel: true });

    render_catalog_mutations_app({
      initialEntries: [`/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`],
      apiClient: mockClient,
      queryClient,
    });

    expect(
      await screen.findByRole("heading", { level: 1, name: "برمة لحم بلدي" }),
    ).toBeInTheDocument();
    const initialGetCount = getItemSpy.mock.calls.length;

    // Open Edit modal and type unsaved edits
    await user.click(screen.getByRole("button", { name: /تعديل الصنف/i }));
    const dialog = await screen.findByRole("dialog");
    const nameArInput = within(dialog).getByLabelText(/الاسم الموحّد \(بالعربية\)/i);
    await user.clear(nameArInput);
    await user.type(nameArInput, "برجر لحم غير محفوظ");
    expect(nameArInput).toHaveValue("برجر لحم غير محفوظ");

    // Trigger real background refetch returning a brand-new MenuItemDTO object reference
    await act(async () => {
      await queryClient.invalidateQueries({
        queryKey: catalog_query_keys.item_detail(MOCK_IDS.menuAlphaClassicBurger),
      });
    });
    await waitFor(() => {
      expect(getItemSpy.mock.calls.length).toBeGreaterThan(initialGetCount);
    });

    // F3.3-MIN-1 proof: unsaved user input and enabled Submit state remain intact
    expect(within(dialog).getByLabelText(/الاسم الموحّد \(بالعربية\)/i)).toHaveValue(
      "برجر لحم غير محفوظ",
    );
    const saveBtn = within(dialog).getByRole("button", { name: /حفظ التعديلات/i });
    expect(saveBtn).toBeEnabled();

    // F3.3-OBS-1 proof: 404 PATCH invalidates item_detail cache so detail page transitions to 404 state
    updateSpy.mockRejectedValueOnce(
      new ApiError({
        status: 404,
        code: "NOT_FOUND",
        endpoint: `/api/v1/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`,
        detail: "Menu item not found",
      }),
    );
    getItemSpy.mockRejectedValueOnce(
      new ApiError({
        status: 404,
        code: "NOT_FOUND",
        endpoint: `/api/v1/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`,
        detail: "Menu item not found",
      }),
    );

    await user.click(saveBtn);

    expect(
      await screen.findByRole("heading", { level: 1, name: /الصنف غير موجود/i }),
    ).toBeInTheDocument();
    expect(screen.queryByText("SKU-BRG-001")).not.toBeInTheDocument();
    expect(queryClient.getQueryState(mappingsKey)?.isInvalidated).toBe(false);
  });

  it("handles 409, 403, 500, network errors, and 404 across Edit and Toggle dialogs with safe recovery (F3.3-OBS-4)", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN });
    const updateSpy = vi.spyOn(mockClient, "update_catalog_item");
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: 0 }, mutations: { retry: false } },
    });

    // Seed detail & mappings cache entries to observe targeted 404 invalidation on Toggle
    const detailKey = catalog_query_keys.item_detail(MOCK_IDS.menuAlphaClassicBurger);
    const mappingsKey = catalog_query_keys.mappings({ page: 1 });
    queryClient.setQueryData(detailKey, { id: MOCK_IDS.menuAlphaClassicBurger });
    queryClient.setQueryData(mappingsKey, { sentinel: true });

    render_catalog_mutations_app({
      initialEntries: ["/catalog/items"],
      apiClient: mockClient,
      queryClient,
    });

    const table = await screen.findByRole("table");
    await user.click(
      within(table).getByRole("button", { name: "إجراءات الصنف برمة لحم بلدي" }),
    );
    await user.click(
      await within(table).findByRole("menuitem", { name: "تعديل الصنف برمة لحم بلدي" }),
    );
    const editDialog = await screen.findByRole("dialog");
    const skuInput = within(editDialog).getByLabelText(/رمز الصنف الداخلي/i);
    const saveBtn = within(editDialog).getByRole("button", { name: /حفظ التعديلات/i });

    // 1. Real 409 CONFLICT on PATCH against existing Alpha SKU ("SKU-SHW-002")
    await user.clear(skuInput);
    await user.type(skuInput, "SKU-SHW-002");
    await user.click(saveBtn);
    expect(
      await within(editDialog).findByText(/مستخدم بالفعل لصنف آخر في مطعمك/i),
    ).toBeInTheDocument();

    // 2. Defensive 403 FORBIDDEN on PATCH
    await user.clear(skuInput);
    await user.type(skuInput, "SKU-BRG-UPDATED");
    updateSpy.mockRejectedValueOnce(
      new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint: `/api/v1/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`,
        detail: "Forbidden",
      }),
    );
    await user.click(saveBtn);
    expect(await within(editDialog).findByText(/مقصورة على مدير المطعم/i)).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    // 3. HTTP 500 error on PATCH
    updateSpy.mockRejectedValueOnce(
      new ApiError({
        status: 500,
        code: "HTTP_ERROR",
        endpoint: `/api/v1/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`,
        detail: "Internal server error",
      }),
    );
    await user.click(saveBtn);
    expect(
      await within(editDialog).findByText(/حدث خطأ غير متوقع أثناء معالجة الطلب/i),
    ).toBeInTheDocument();

    // 4. Network error on PATCH
    updateSpy.mockRejectedValueOnce(
      new ApiError({
        status: null,
        code: "NETWORK_ERROR",
        endpoint: `/api/v1/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`,
      }),
    );
    await user.click(saveBtn);
    expect(await within(editDialog).findByText(/تعذر الاتصال بالخادم/i)).toBeInTheDocument();

    // 5. Recovery: subsequent real PATCH succeeds cleanly and invalidates mappings cache (F4.2)
    await user.click(saveBtn);
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(within(screen.getByRole("table")).getByText("SKU-BRG-UPDATED")).toBeInTheDocument();
    expect(queryClient.getQueryState(mappingsKey)?.isInvalidated).toBe(true);

    // 6. 404 NOT_FOUND on Toggle dialog displays Arabic error and invalidates item_detail (NOT mappings)
    queryClient.setQueryData(mappingsKey, { sentinel: "fresh-before-404" });
    const toggleTable = screen.getByRole("table");
    await user.click(
      within(toggleTable).getByRole("button", {
        name: "إجراءات الصنف برمة لحم بلدي",
      }),
    );
    await user.click(
      await within(toggleTable).findByRole("menuitem", {
        name: "إيقاف الصنف برمة لحم بلدي",
      }),
    );
    const toggleDialog = await screen.findByRole("dialog");
    updateSpy.mockRejectedValueOnce(
      new ApiError({
        status: 404,
        code: "NOT_FOUND",
        endpoint: `/api/v1/catalog/items/${MOCK_IDS.menuAlphaClassicBurger}`,
        detail: "Menu item not found",
      }),
    );
    await user.click(within(toggleDialog).getByRole("button", { name: /تأكيد الإيقاف/i }));
    expect(
      await within(toggleDialog).findByText(/غير موجود أو لم يعد ضمن نطاق مطعمك الحالي/i),
    ).toBeInTheDocument();
    expect(queryClient.getQueryState(detailKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(mappingsKey)?.isInvalidated).toBe(false);
  });
});
