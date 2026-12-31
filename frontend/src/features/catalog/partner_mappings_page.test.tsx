import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useLayoutEffect, useSyncExternalStore } from "react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { OrduraApiClient } from "@/api/api_client";
import { ApiError } from "@/api/api_error";
import type {
  CurrentUserResponse,
  PartnerMappingDTO,
  TrustedStoreDTO,
} from "@/api/api_types";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { use_auth } from "@/features/auth";
import { PartnerMappingFormDialog } from "@/features/catalog/partner_mapping_form_dialog";
import { PartnerMappingToggleDialog } from "@/features/catalog/partner_mapping_toggle_dialog";
import { PartnerMappingsPage } from "@/features/catalog/partner_mappings_page";
import { PartnerMappingsTable } from "@/features/catalog/partner_mappings_table";
import { TrustedStoresSection } from "@/features/catalog/trusted_stores_section";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_DEV_PASSWORD, MOCK_IDS } from "@/mocks/seed_fixtures";

const ALPHA_ADMIN_USER: CurrentUserResponse = {
  id: MOCK_IDS.userAlphaAdmin,
  email: "dev.admin@ordura.example",
  full_name: "طارق باوزير (مدير مطعم ريدان)",
  role: "RESTAURANT_ADMIN",
  tenant_id: MOCK_IDS.tenantAlpha,
  tenant_name: "مطعم ريدان للتراث والمندي",
  is_active: true,
  assigned_branch_ids: [],
};

const ALPHA_SUPERVISOR_USER: CurrentUserResponse = {
  id: MOCK_IDS.userAlphaSupervisor,
  email: "dev.supervisor@ordura.example",
  full_name: "مروة الهمداني (مشرفة فرع الرياض)",
  role: "BRANCH_SUPERVISOR",
  tenant_id: MOCK_IDS.tenantAlpha,
  tenant_name: "مطعم ريدان للتراث والمندي",
  is_active: true,
  assigned_branch_ids: [MOCK_IDS.branchAlpha01],
};

const SAMPLE_STORES: readonly TrustedStoreDTO[] = [
  {
    id: MOCK_IDS.storeAlphaA01,
    integration_id: MOCK_IDS.integrationAlphaA,
    source_id: MOCK_IDS.partnerA,
    source_code: "mock_partner_a",
    source_name: "تطبيق وصّلي",
    branch_id: MOCK_IDS.branchAlpha01,
    branch_code: "SAN-HDA-01",
    branch_name: "فرع حدة — صنعاء",
    external_store_id: "STORE-ALP-A-01",
    is_active: true,
    branch_is_active: true,
    integration_is_active: true,
  },
  {
    id: MOCK_IDS.storeAlphaB01InactiveIntegration,
    integration_id: MOCK_IDS.integrationAlphaBInactive,
    source_id: MOCK_IDS.partnerB,
    source_code: "mock_partner_b",
    source_name: "تطبيق لقمة",
    branch_id: MOCK_IDS.branchAlpha01,
    branch_code: "SAN-HDA-01",
    branch_name: "فرع حدة — صنعاء",
    external_store_id: "STORE-ALP-B-01",
    is_active: true,
    branch_is_active: true,
    integration_is_active: false,
  },
  {
    id: MOCK_IDS.storeAlphaA02InactiveBranch,
    integration_id: MOCK_IDS.integrationAlphaA,
    source_id: MOCK_IDS.partnerA,
    source_code: "mock_partner_a",
    source_name: "تطبيق وصّلي",
    branch_id: MOCK_IDS.branchAlpha02Inactive,
    branch_code: "TIZ-JML-02",
    branch_name: "فرع جمال — تعز (مغلق مؤقتاً)",
    external_store_id: "STORE-ALP-A-02",
    is_active: true,
    branch_is_active: false,
    integration_is_active: true,
  },
  {
    id: MOCK_IDS.storeAlphaA01InactiveStore,
    integration_id: MOCK_IDS.integrationAlphaA,
    source_id: MOCK_IDS.partnerA,
    source_code: "mock_partner_a",
    source_name: "تطبيق وصّلي",
    branch_id: MOCK_IDS.branchAlpha01,
    branch_code: "SAN-HDA-01",
    branch_name: "فرع حدة — صنعاء",
    external_store_id: "STORE-ALP-A-OLD",
    is_active: false,
    branch_is_active: true,
    integration_is_active: true,
  },
];

function render_partner_mappings_app(options: {
  readonly initialEntries?: string[];
  readonly apiClient?: OrduraApiClient;
  readonly queryClient?: ReturnType<typeof create_query_client>;
  readonly disableQueryRetry?: boolean;
}) {
  const queryClient = options.queryClient ?? create_query_client();
  if (options.disableQueryRetry) {
    queryClient.setDefaultOptions({ queries: { retry: false } });
  }
  const router = createMemoryRouter(create_app_routes(), {
    initialEntries: options.initialEntries ?? ["/catalog/mappings?view=links"],
  });

  const view = render(
    <AppProviders
      env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
      queryClient={queryClient}
      apiClient={options.apiClient}
    >
      <RouterProvider router={router} />
    </AppProviders>,
  );

  return { ...view, router, queryClient };
}

describe("F4.4 — Axis A: TrustedStoresSection Behavioral Tests", () => {
  it("starts collapsed by default, toggles open/close via click and keyboard (Enter/Space), and renders Loading, Error, Empty, and Success states when expanded", async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();

    // 1. Default collapsed state (even while loading): content is hidden, ARIA disclosure wired
    const view = render(
      <TrustedStoresSection
        stores={[]}
        isLoading={true}
        isError={false}
        canWrite={true}
      />,
    );
    const toggleBtn = screen.getByRole("button", { name: /متاجر المطعم في التطبيقات/i });
    expect(toggleBtn).toHaveAttribute("aria-expanded", "false");
    expect(toggleBtn).toHaveAttribute("aria-controls");
    expect(
      screen.queryByRole("status", { name: /جارٍ تحميل متاجر المطعم في التطبيقات/i }),
    ).not.toBeInTheDocument();

    // Keyboard open (Enter) & close (Space)
    toggleBtn.focus();
    await user.keyboard("{Enter}");
    expect(toggleBtn).toHaveAttribute("aria-expanded", "true");
    expect(
      screen.getByRole("status", { name: /جارٍ تحميل متاجر المطعم في التطبيقات/i }),
    ).toBeInTheDocument();

    await user.keyboard(" ");
    expect(toggleBtn).toHaveAttribute("aria-expanded", "false");
    expect(
      screen.queryByRole("status", { name: /جارٍ تحميل متاجر المطعم في التطبيقات/i }),
    ).not.toBeInTheDocument();

    // Expand via click to test all inner states
    await user.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute("aria-expanded", "true");

    // 2. Error state triggers Retry when idle and disables Retry while refetching
    view.rerender(
      <TrustedStoresSection
        stores={[]}
        isLoading={false}
        isFetching={false}
        isError={true}
        error={
          new ApiError({
            status: 500,
            code: "HTTP_ERROR",
            endpoint: "/api/v1/catalog/stores",
            detail: "Database timeout",
          })
        }
        onRetry={onRetry}
        canWrite={true}
      />,
    );
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.getByText(/تعذّر تحميل متاجر المطعم في التطبيقات/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /إعادة المحاولة/i }));
    expect(onRetry).toHaveBeenCalledTimes(1);

    view.rerender(
      <TrustedStoresSection
        stores={[]}
        isLoading={false}
        isFetching={true}
        isError={true}
        error={new Error("retry in flight")}
        onRetry={onRetry}
        canWrite={true}
      />,
    );
    expect(screen.getByRole("button", { name: /جارٍ إعادة المحاولة/i })).toBeDisabled();

    // 3. Empty state — tenant-wide vs zero-branch supervisor
    view.rerender(
      <TrustedStoresSection
        stores={[]}
        isLoading={false}
        isError={false}
        isZeroBranchSupervisor={false}
      />,
    );
    expect(screen.getByText(/لا توجد متاجر مسجّلة حالياً/i)).toBeInTheDocument();

    view.rerender(
      <TrustedStoresSection
        stores={[]}
        isLoading={false}
        isError={false}
        isZeroBranchSupervisor={true}
      />,
    );
    expect(
      screen.getByText(/لا توجد متاجر ضمن نطاق صلاحياتك/i),
    ).toBeInTheDocument();

    // 4. Success state renders count & eligible tally
    view.rerender(
      <TrustedStoresSection
        stores={SAMPLE_STORES}
        isLoading={false}
        isError={false}
        canWrite={true}
      />,
    );
    expect(screen.getByText(/4 متجر، 2 مؤهل للربط/i)).toBeInTheDocument();
  });

  it("distinguishes store, branch, and integration activity: allows create when integration is inactive, blocks when store or branch is inactive, and hides write controls for BRANCH_SUPERVISOR", async () => {
    const user = userEvent.setup();
    const onCreateMappingForStore = vi.fn();

    const view = render(
      <TrustedStoresSection
        stores={SAMPLE_STORES}
        isLoading={false}
        isError={false}
        canWrite={true}
        onCreateMappingForStore={onCreateMappingForStore}
      />,
    );

    // Collapsed by default — expand before verifying store eligibility controls
    const toggleBtn = screen.getByRole("button", { name: /متاجر المطعم في التطبيقات/i });
    expect(toggleBtn).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("STORE-ALP-A-01")).not.toBeInTheDocument();
    await user.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute("aria-expanded", "true");

    // Store with active store + active branch + ACTIVE integration -> eligible & Create button enabled
    const createActiveA = screen.getByRole("button", {
      name: /إضافة ربط للمتجر STORE-ALP-A-01، تطبيق وصّلي/i,
    });
    await user.click(createActiveA);
    expect(onCreateMappingForStore).toHaveBeenCalledWith(SAMPLE_STORES[0]);

    // Store with active store + active branch + INACTIVE integration -> STILL eligible & Create allowed
    const createInactiveIntegrationB = screen.getByRole("button", {
      name: /إضافة ربط للمتجر STORE-ALP-B-01، تطبيق لقمة/i,
    });
    expect(screen.getByText(/التكامل: غير نشط \(معلوماتي\)/i)).toBeInTheDocument();
    await user.click(createInactiveIntegrationB);
    expect(onCreateMappingForStore).toHaveBeenCalledWith(SAMPLE_STORES[1]);

    // Inactive branch store & inactive store MUST NOT render Create button
    expect(
      screen.queryByRole("button", { name: /إضافة ربط للمتجر STORE-ALP-A-02/i }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /إضافة ربط للمتجر STORE-ALP-A-OLD/i }),
    ).not.toBeInTheDocument();
    expect(screen.getAllByText(/غير مؤهل للإنشاء/i)).toHaveLength(2);
    expect(screen.getByText(/الفرع: غير نشط/i)).toBeInTheDocument();
    expect(screen.getByText(/المتجر: غير نشط/i)).toBeInTheDocument();

    // BRANCH_SUPERVISOR (`canWrite = false`) MUST NOT see ANY Create button even for eligible stores
    view.rerender(
      <TrustedStoresSection
        stores={SAMPLE_STORES}
        isLoading={false}
        isError={false}
        canWrite={false}
        onCreateMappingForStore={onCreateMappingForStore}
      />,
    );
    expect(screen.queryByRole("button", { name: /إضافة ربط/i })).not.toBeInTheDocument();
  });
});

describe("F4.4 — Axis B: Filters, Table, Pagination & URL State Behavioral Tests", () => {
  it("applies all 8 URL filters accurately to API queries, preserves non-filter URL params, and supports Back/Forward navigation", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });
    const listMappingsSpy = vi.spyOn(mockClient, "list_partner_mappings");

    const { router } = render_partner_mappings_app({
      initialEntries: [
        `/catalog/mappings?view=links&utm_source=demo&tag=ops&tag=qa&page=1&page_size=2&integration_id=${MOCK_IDS.integrationAlphaA}&branch_id=${MOCK_IDS.branchAlpha01}&external_store_id=STORE-ALP-A-01&menu_item_id=${MOCK_IDS.menuAlphaClassicBurger}&match_method=EXTERNAL_ID&is_active=true`,
      ],
      apiClient: mockClient,
    });

    expect(
      await screen.findByRole(
        "heading",
        { level: 1, name: "كل الروابط" },
        { timeout: 5000 },
      ),
    ).toBeInTheDocument();

    // Verify all 8 URL parameters were forwarded to the Backend query contract
    await waitFor(() => {
      expect(listMappingsSpy).toHaveBeenCalledWith(
        {
          page: 1,
          page_size: 2,
          integration_id: MOCK_IDS.integrationAlphaA,
          branch_id: MOCK_IDS.branchAlpha01,
          external_store_id: "STORE-ALP-A-01",
          menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
          match_method: "EXTERNAL_ID",
          is_active: true,
        },
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      );
    });

    // Reset filters: clears all 8 filter keys while PRESERVING non-filter URL params (`utm_source`, repeated `tag`)
    await user.click(screen.getByRole("button", { name: /إعادة ضبط الفلاتر/i }));
    await waitFor(() => {
      const params = new URLSearchParams(router.state.location.search);
      expect(params.get("utm_source")).toBe("demo");
      expect(params.getAll("tag")).toEqual(["ops", "qa"]);
      expect(params.get("integration_id")).toBeNull();
      expect(params.get("match_method")).toBeNull();
      expect(params.get("is_active")).toBeNull();
    });

    // Change page_size to 10 (wait: use 2 via URL -> change match_method & paginate to test Back/Forward)
    await user.selectOptions(screen.getByLabelText(/حالة الربط/i), "true");
    await waitFor(() => {
      const params = new URLSearchParams(router.state.location.search);
      expect(params.get("is_active")).toBe("true");
      expect(params.get("utm_source")).toBe("demo");
      expect(params.getAll("tag")).toEqual(["ops", "qa"]);
    });

    // Browser Back restores unfiltered state (with foreign params still intact)
    await router.navigate(-1);
    await waitFor(() => {
      const params = new URLSearchParams(router.state.location.search);
      expect(params.get("is_active")).toBeNull();
      expect(params.get("utm_source")).toBe("demo");
    });

    // Browser Forward reapplies is_active=true (with foreign params still intact)
    await router.navigate(1);
    await waitFor(() => {
      const params = new URLSearchParams(router.state.location.search);
      expect(params.get("is_active")).toBe("true");
      expect(params.get("utm_source")).toBe("demo");
    });
  });

  it("disambiguates duplicate external_store_id across two integrations using composite (integration_id, external_store_id)", async () => {
    const user = userEvent.setup();
    const sharedStoreId = "SHARED-STORE-99";
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });

    const duplicateStores: TrustedStoreDTO[] = [
      { ...SAMPLE_STORES[0]!, id: "66666666-6666-4666-8666-666666666611", external_store_id: sharedStoreId },
      { ...SAMPLE_STORES[1]!, id: "66666666-6666-4666-8666-666666666612", external_store_id: sharedStoreId },
    ];

    const duplicateMappings: PartnerMappingDTO[] = [
      {
        id: "88888888-8888-4888-8888-888888888811",
        integration_id: MOCK_IDS.integrationAlphaA,
        source_id: MOCK_IDS.partnerA,
        source_code: "mock_partner_a",
        source_name: "تطبيق وصّلي",
        branch_id: MOCK_IDS.branchAlpha01,
        branch_code: "SAN-HDA-01",
        branch_name: "فرع حدة — صنعاء",
        external_store_id: sharedStoreId,
        match_method: "EXTERNAL_ID",
        external_item_id: "KEY-FROM-PARTNER-A",
        normalized_name_key: null,
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        menu_item_sku: "SKU-BRG-001",
        menu_item_name_ar: "برمة لحم بلدي",
        menu_item_is_active: true,
        is_active: true,
        created_at: "2026-12-02T09:00:00Z",
        updated_at: "2026-12-10T11:00:00Z",
      },
      {
        id: "88888888-8888-4888-8888-888888888812",
        integration_id: MOCK_IDS.integrationAlphaBInactive,
        source_id: MOCK_IDS.partnerB,
        source_code: "mock_partner_b",
        source_name: "تطبيق لقمة",
        branch_id: MOCK_IDS.branchAlpha01,
        branch_code: "SAN-HDA-01",
        branch_name: "فرع حدة — صنعاء",
        external_store_id: sharedStoreId,
        match_method: "EXTERNAL_ID",
        external_item_id: "KEY-FROM-PARTNER-B",
        normalized_name_key: null,
        menu_item_id: MOCK_IDS.menuAlphaChickenShawarma,
        menu_item_sku: "SKU-SHW-002",
        menu_item_name_ar: "شاي عدني بالهيل",
        menu_item_is_active: true,
        is_active: true,
        created_at: "2026-12-02T09:05:00Z",
        updated_at: "2026-12-10T11:05:00Z",
      },
    ];

    vi.spyOn(mockClient, "list_catalog_stores").mockResolvedValue(duplicateStores);
    vi.spyOn(mockClient, "list_partner_mappings").mockImplementation(async (query) => {
      const items = duplicateMappings.filter((m) => {
        if (query?.integration_id && m.integration_id !== query.integration_id) return false;
        if (query?.external_store_id && m.external_store_id !== query.external_store_id)
          return false;
        return true;
      });
      return {
        items,
        total: items.length,
        page: query?.page ?? 1,
        page_size: query?.page_size ?? 20,
        total_pages: 1,
      };
    });

    const { router } = render_partner_mappings_app({
      initialEntries: ["/catalog/mappings?view=links&utm_campaign=composite"],
      apiClient: mockClient,
    });

    // F5.3.3-R1: Trusted Stores starts collapsed by default; expand to filter by store
    const storesToggle = await screen.findByRole("button", { name: /متاجر المطعم في التطبيقات/i });
    expect(storesToggle).toHaveAttribute("aria-expanded", "false");
    await user.click(storesToggle);

    const filterBBtn = await screen.findByRole("button", {
      name: `تصفية الروابط للمتجر ${sharedStoreId}، تطبيق لقمة`,
    });
    const filterABtn = screen.getByRole("button", {
      name: `تصفية الروابط للمتجر ${sharedStoreId}، تطبيق وصّلي`,
    });

    await user.click(filterBBtn);

    await waitFor(() => {
      const params = new URLSearchParams(router.state.location.search);
      expect(params.get("integration_id")).toBe(MOCK_IDS.integrationAlphaBInactive);
      expect(params.get("external_store_id")).toBe(sharedStoreId);
      expect(params.get("utm_campaign")).toBe("composite");
    });

    expect(
      await screen.findByRole("button", {
        name: `إلغاء تصفية المتجر ${sharedStoreId}، تطبيق لقمة`,
      }),
    ).toHaveAttribute("aria-pressed", "true");
    expect(filterABtn).toHaveAttribute("aria-pressed", "false");

    const table = await screen.findByRole("table");
    await waitFor(() => {
      expect(within(table).getByText("KEY-FROM-PARTNER-B")).toBeInTheDocument();
      expect(within(table).queryByText("KEY-FROM-PARTNER-A")).not.toBeInTheDocument();
    });
  });

  it("preserves authoritative Backend order verbatim without client-side sorting, renders both Desktop table and Mobile cards, and handles Loading/Error/Empty/Out-of-Range pagination", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });

    // Custom intentionally non-alphabetical Backend order to prove zero client-side re-sorting
    const serverOrderedItems: PartnerMappingDTO[] = [
      {
        id: "88888888-8888-4888-8888-888888888891",
        integration_id: MOCK_IDS.integrationAlphaBInactive,
        source_id: MOCK_IDS.partnerB,
        source_code: "z_partner",
        source_name: "Z Partner First",
        branch_id: MOCK_IDS.branchAlpha01,
        branch_code: "SAN-HDA-01",
        branch_name: "فرع حدة — صنعاء",
        external_store_id: "STORE-Z",
        match_method: "EXTERNAL_ID",
        external_item_id: "FIRST-FROM-BACKEND",
        normalized_name_key: null,
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        menu_item_sku: "SKU-BRG-001",
        menu_item_name_ar: "برمة لحم بلدي",
        menu_item_is_active: true,
        is_active: false,
        created_at: "2026-12-02T09:00:00Z",
        updated_at: "2026-12-10T11:00:00Z",
      },
      {
        id: "88888888-8888-4888-8888-888888888892",
        integration_id: MOCK_IDS.integrationAlphaA,
        source_id: MOCK_IDS.partnerA,
        source_code: "a_partner",
        source_name: "A Partner Second",
        branch_id: MOCK_IDS.branchAlpha01,
        branch_code: "SAN-HDA-01",
        branch_name: "فرع حدة — صنعاء",
        external_store_id: "STORE-A",
        match_method: "NORMALIZED_NAME",
        external_item_id: null,
        normalized_name_key: "SECOND-FROM-BACKEND",
        menu_item_id: MOCK_IDS.menuAlphaChickenShawarma,
        menu_item_sku: "SKU-SHW-002",
        menu_item_name_ar: "شاي عدني بالهيل",
        menu_item_is_active: true,
        is_active: true,
        created_at: "2026-12-02T09:05:00Z",
        updated_at: "2026-12-10T11:05:00Z",
      },
    ];

    const listSpy = vi
      .spyOn(mockClient, "list_partner_mappings")
      .mockImplementation(async (query) => {
        if ((query?.page ?? 1) > 1) {
          return {
            items: [],
            total: 2,
            page: query?.page ?? 9,
            page_size: 2,
            total_pages: 1,
          };
        }
        return {
          items: serverOrderedItems,
          total: 2,
          page: 1,
          page_size: 2,
          total_pages: 1,
        };
      });

    // 1. Out-of-range page (page=9 > total_pages=1) recovers cleanly to page=1
    const { router, container } = render_partner_mappings_app({
      initialEntries: ["/catalog/mappings?view=links&page=9&page_size=2"],
      apiClient: mockClient,
    });

    expect(
      await screen.findByText(/الصفحة المطلوبة خارج نطاق النتائج/i),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /العودة إلى الصفحة الأولى/i }));

    await waitFor(() => {
      expect(router.state.location.search).toBe("?view=links&page_size=2");
    });

    // 2. Desktop table preserves EXACT Backend order (FIRST-FROM-BACKEND before SECOND-FROM-BACKEND)
    const table = await screen.findByRole("table");
    const bodyRows = within(table).getAllByRole("row").slice(1);
    expect(bodyRows).toHaveLength(2);
    expect(bodyRows[0]!.textContent).toContain("FIRST-FROM-BACKEND");
    expect(bodyRows[1]!.textContent).toContain("SECOND-FROM-BACKEND");

    // 3. Mobile/Tablet cards container (`xl:hidden`) ALSO renders both items in exact Backend order with actions
    const mobileCardsWrapper = container.querySelector("div.xl\\:hidden");
    expect(mobileCardsWrapper).not.toBeNull();
    const mobileText = mobileCardsWrapper!.textContent ?? "";
    expect(mobileText.indexOf("FIRST-FROM-BACKEND")).toBeGreaterThan(-1);
    expect(mobileText.indexOf("SECOND-FROM-BACKEND")).toBeGreaterThan(
      mobileText.indexOf("FIRST-FROM-BACKEND"),
    );
    expect(
      within(mobileCardsWrapper as HTMLElement).getAllByRole("button", { name: /تعديل صنف القائمة/ }),
    ).toHaveLength(2);

    // 4. Table standalone Loading / Error / Empty states
    const onRetry = vi.fn();
    const onResetFilters = vi.fn();
    const standalone = render(
      <PartnerMappingsTable items={[]} isLoading={true} />,
    );
    expect(
      within(standalone.container).getByRole("status", {
        name: /جارٍ تحميل روابط أصناف الشركاء/i,
      }),
    ).toBeInTheDocument();

    standalone.rerender(
      <PartnerMappingsTable
        items={[]}
        isError={true}
        error={
          new ApiError({
            status: 422,
            code: "VALIDATION_ERROR",
            endpoint: "/api/v1/catalog/mappings",
            detail: "Invalid filter",
          })
        }
        onRetry={onRetry}
        onResetFilters={onResetFilters}
      />,
    );
    await user.click(
      within(standalone.container).getByRole("button", { name: /إعادة تعيين الفلاتر/i }),
    );
    await user.click(
      within(standalone.container).getByRole("button", { name: /إعادة المحاولة/i }),
    );
    expect(onResetFilters).toHaveBeenCalledTimes(1);
    expect(onRetry).toHaveBeenCalledTimes(1);

    standalone.rerender(
      <PartnerMappingsTable items={[]} hasActiveFilters={true} onResetFilters={onResetFilters} />,
    );
    expect(
      within(standalone.container).getByText(/لا توجد روابط مطابقة لمعايير التصفية الحالية/i),
    ).toBeInTheDocument();

    expect(listSpy).toHaveBeenCalled();
  });
});

function make_sample_mapping(overrides: Partial<PartnerMappingDTO> = {}): PartnerMappingDTO {
  return {
    id: MOCK_IDS.mappingAlphaExtIdActive,
    integration_id: MOCK_IDS.integrationAlphaA,
    source_id: MOCK_IDS.partnerA,
    source_code: "mock_partner_a",
    source_name: "تطبيق وصّلي",
    branch_id: MOCK_IDS.branchAlpha01,
    branch_code: "SAN-HDA-01",
    branch_name: "فرع حدة — صنعاء",
    external_store_id: "STORE-ALP-A-01",
    match_method: "EXTERNAL_ID",
    external_item_id: "0042-BRG",
    normalized_name_key: null,
    menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
    menu_item_sku: "SKU-BRG-001",
    menu_item_name_ar: "برمة لحم بلدي",
    menu_item_is_active: true,
    is_active: true,
    created_at: "2026-12-02T09:00:00Z",
    updated_at: "2026-12-10T11:00:00Z",
    ...overrides,
  };
}

describe("F4.4 — Axis C: Create/Edit Dialog (PartnerMappingFormDialog) Behavioral Tests", () => {
  it("creates EXTERNAL_ID (preserving leading zeros/case) and NORMALIZED_NAME (sending verbatim raw_item_name with ZERO Arabic fuzzy normalization)", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });
    const createSpy = vi.spyOn(mockClient, "create_partner_mapping");
    const onSuccess = vi.fn();
    const onOpenChange = vi.fn();

    // 1. EXTERNAL_ID create
    const view = render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="create"
          preselectedStore={SAMPLE_STORES[0]}
          stores={SAMPLE_STORES}
          onOpenChange={onOpenChange}
          onSuccess={onSuccess}
        />
      </AppProviders>,
    );

    const dialog = await screen.findByRole("dialog");
    // Ineligible store options are disabled in Create selector
    const ineligibleOption = within(dialog).getByRole("option", {
      name: /STORE-ALP-A-02.*غير مؤهل/i,
    }) as HTMLOptionElement;
    expect(ineligibleOption.disabled).toBe(true);

    await user.type(within(dialog).getByLabelText(/الرقم المكتوب في التطبيق/i), "0042-AbC");
    await waitFor(() => {
      expect(
        within(dialog).getByRole("option", { name: /برمة لحم بلدي/i }),
      ).toBeInTheDocument();
    });
    await user.selectOptions(
      within(dialog).getByLabelText(/صنف القائمة المستهدف/i),
      MOCK_IDS.menuAlphaClassicBurger,
    );
    await user.click(within(dialog).getByRole("button", { name: /حفظ الربط/i }));

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledWith({
        integration_id: MOCK_IDS.integrationAlphaA,
        external_store_id: "STORE-ALP-A-01",
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
        external_item_id: "0042-AbC",
        raw_item_name: null,
        is_active: true,
      });
      expect(onSuccess).toHaveBeenCalledWith(expect.objectContaining({ external_item_id: "0042-AbC" }), "create");
    });
    view.unmount();

    // 2. NORMALIZED_NAME create: sends verbatim raw_item_name with ZERO Arabic fuzzy mutation
    const verbatimRawArabic = "  أَرزٌ بُخَارِيّ، مِـي\u200cن إكسترا ة ه ى ي  ";
    const onSuccessName = vi.fn();

    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="create"
          preselectedStore={SAMPLE_STORES[1]} // inactive integration, active store + branch -> eligible!
          stores={SAMPLE_STORES}
          onOpenChange={vi.fn()}
          onSuccess={onSuccessName}
        />
      </AppProviders>,
    );

    const nameDialog = await screen.findByRole("dialog");
    await user.click(within(nameDialog).getByRole("radio", { name: /بالاسم/ }));
    await user.type(
      within(nameDialog).getByLabelText(/الاسم كما يظهر في التطبيق/i),
      verbatimRawArabic,
    );
    await waitFor(() => {
      expect(
        within(nameDialog).getByRole("option", { name: /شاي عدني بالهيل/i }),
      ).toBeInTheDocument();
    });
    await user.selectOptions(
      within(nameDialog).getByLabelText(/صنف القائمة المستهدف/i),
      MOCK_IDS.menuAlphaChickenShawarma,
    );
    await user.click(within(nameDialog).getByRole("button", { name: /حفظ الربط/i }));

    await waitFor(() => {
      expect(createSpy).toHaveBeenLastCalledWith({
        integration_id: MOCK_IDS.integrationAlphaBInactive,
        external_store_id: "STORE-ALP-B-01",
        menu_item_id: MOCK_IDS.menuAlphaChickenShawarma,
        match_method: "NORMALIZED_NAME",
        external_item_id: null,
        raw_item_name: verbatimRawArabic,
        is_active: true,
      });
    });
    const sentPayload = createSpy.mock.calls.at(-1)![0] as unknown as Record<string, unknown>;
    expect("normalized_name_key" in sentPayload).toBe(false);
    expect(onSuccessName).toHaveBeenCalledWith(
      expect.objectContaining({ match_method: "NORMALIZED_NAME" }),
      "create",
    );
  });

  it("blocks Create when stores are missing, errored, or all ineligible, and blocks Edit when store eligibility is unavailable or ineligible", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });
    const createSpy = vi.spyOn(mockClient, "create_partner_mapping");
    const updateSpy = vi.spyOn(mockClient, "update_partner_mapping");
    const onRetryStores = vi.fn();

    // 1. Create with empty stores
    const view = render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="create"
          stores={[]}
          onOpenChange={vi.fn()}
          onSuccess={vi.fn()}
        />
      </AppProviders>,
    );
    expect(
      await screen.findByText(/لا توجد متاجر مسجّلة لهذا المطعم حالياً/i),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /حفظ الربط/i })).toBeDisabled();

    // 2. Create with storesError=true -> Retry callback works & submit disabled
    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="create"
          stores={[]}
          storesError={true}
          onRetryStores={onRetryStores}
          onOpenChange={vi.fn()}
          onSuccess={vi.fn()}
        />
      </AppProviders>,
    );
    await user.click(screen.getByRole("button", { name: /إعادة المحاولة/i }));
    expect(onRetryStores).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: /حفظ الربط/i })).toBeDisabled();

    // 3. Create with ONLY ineligible stores (inactive branch + inactive store)
    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="create"
          stores={[SAMPLE_STORES[2]!, SAMPLE_STORES[3]!]}
          onOpenChange={vi.fn()}
          onSuccess={vi.fn()}
        />
      </AppProviders>,
    );
    expect(
      screen.getByText(/لا توجد متاجر مؤهلة للإنشاء حالياً/i),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /حفظ الربط/i })).toBeDisabled();

    // 4. Edit with unavailable store metadata -> Fail-Closed disables menu_item_id & submit, shows Retry
    const targetMapping = make_sample_mapping();
    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="edit"
          mapping={targetMapping}
          stores={[]}
          storesError={true}
          onRetryStores={onRetryStores}
          onOpenChange={vi.fn()}
          onSuccess={vi.fn()}
        />
      </AppProviders>,
    );
    expect(screen.getByLabelText(/صنف القائمة المستهدف/i)).toBeDisabled();
    expect(screen.getByRole("button", { name: /حفظ التعديل/i })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: /إعادة تحميل المتاجر/i }));
    expect(onRetryStores).toHaveBeenCalledTimes(2);

    // 5. Edit with ineligible store (inactive branch) -> Fail-Closed disables menu_item_id & submit
    const inactiveBranchMapping = make_sample_mapping({
      id: MOCK_IDS.mappingAlphaOnInactiveBranch,
      external_store_id: "STORE-ALP-A-02",
      branch_id: MOCK_IDS.branchAlpha02Inactive,
    });
    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="edit"
          mapping={inactiveBranchMapping}
          stores={SAMPLE_STORES}
          onOpenChange={vi.fn()}
          onSuccess={vi.fn()}
        />
      </AppProviders>,
    );
    expect(
      screen.getByText(/الفرع المرتبط بهذا المتجر غير نشط حالياً/i),
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/صنف القائمة المستهدف/i)).toBeDisabled();
    expect(screen.getByRole("button", { name: /حفظ التعديل/i })).toBeDisabled();
    expect(createSpy).not.toHaveBeenCalled();
    expect(updateSpy).not.toHaveBeenCalled();
  });

  it("keeps mapping identity immutable during Edit, sends diff-only PATCH, prevents closing while isPending, confirms unsaved discard, and handles 404/409/422 errors", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });

    let resolveDeferredPatch!: (dto: PartnerMappingDTO) => void;
    const updateSpy = vi.spyOn(mockClient, "update_partner_mapping");

    const onOpenChange = vi.fn();
    const onSuccess = vi.fn();
    const targetMapping = make_sample_mapping();

    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="edit"
          mapping={targetMapping}
          stores={SAMPLE_STORES}
          onOpenChange={onOpenChange}
          onSuccess={onSuccess}
        />
      </AppProviders>,
    );

    const dialog = await screen.findByRole("dialog");
    // Immutable identity fields are displayed read-only (ZERO inputs for store, match_method, or key)
    expect(within(dialog).getByText("STORE-ALP-A-01")).toBeInTheDocument();
    expect(within(dialog).getByText("0042-BRG")).toBeInTheDocument();
    expect(within(dialog).queryByLabelText(/معرّف الصنف الخارجي/i)).not.toBeInTheDocument();
    expect(within(dialog).queryByLabelText(/المتجر/i)).not.toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: /حفظ التعديل/i })).toBeDisabled();

    // Wait for catalog items to populate, dirty menu_item_id
    await waitFor(() => {
      expect(
        within(dialog).getByRole("option", { name: /عصير ليمون بالنعناع/i }),
      ).toBeInTheDocument();
    });
    await user.selectOptions(
      within(dialog).getByLabelText(/صنف القائمة المستهدف/i),
      MOCK_IDS.menuAlphaMintLemonade,
    );

    // 1. Unsaved changes discard confirmation (nested dialog): Cancel keeps draft, Confirm closes
    await user.click(within(dialog).getByRole("button", { name: /^إلغاء$/i }));
    const confirmDiscardHeading = await screen.findByText(/تجاهل التغييرات غير المحفوظة؟/i);
    expect(confirmDiscardHeading).toBeInTheDocument();
    expect(onOpenChange).not.toHaveBeenCalledWith(false);

    // Keep editing preserves dirty selection
    await user.click(screen.getByRole("button", { name: /متابعة التعديل/i }));
    await waitFor(() => {
      expect(screen.queryByText(/تجاهل التغييرات غير المحفوظة؟/i)).not.toBeInTheDocument();
    });
    expect(within(dialog).getByLabelText(/صنف القائمة المستهدف/i)).toHaveValue(
      MOCK_IDS.menuAlphaMintLemonade,
    );

    // 2. API 404, 409, and 422 (FastAPI validationIssues[]) keep dialog open with safe Arabic messages
    updateSpy.mockRejectedValueOnce(
      new ApiError({
        status: 404,
        code: "NOT_FOUND",
        endpoint: `/api/v1/catalog/mappings/${targetMapping.id}`,
        detail: "Mapping not found",
      }),
    );
    await user.click(within(dialog).getByRole("button", { name: /حفظ التعديل/i }));
    expect(
      await within(dialog).findByText(/الربط المطلوب أو صنف القائمة المستهدف غير موجود/i),
    ).toBeInTheDocument();
    expect(onOpenChange).not.toHaveBeenCalledWith(false);

    updateSpy.mockRejectedValueOnce(
      new ApiError({
        status: 409,
        code: "CONFLICT",
        endpoint: `/api/v1/catalog/mappings/${targetMapping.id}`,
        detail: "Raw English backend detail MUST NOT leak",
      }),
    );
    await user.click(within(dialog).getByRole("button", { name: /حفظ التعديل/i }));
    const alert409 = await within(dialog).findByRole("alert");
    expect(alert409.textContent).toContain("تعارض 409");
    expect(alert409.textContent).not.toContain("Raw English backend detail");

    updateSpy.mockRejectedValueOnce(
      new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint: `/api/v1/catalog/mappings/${targetMapping.id}`,
        validationIssues: [
          { location: ["body", "menu_item_id"], message: "Invalid UUID", type: "uuid_parsing" },
        ],
      }),
    );
    await user.click(within(dialog).getByRole("button", { name: /حفظ التعديل/i }));
    expect(await within(dialog).findByText(/معرّف صنف القائمة غير صالح/i)).toBeInTheDocument();

    // 3. Prevent closing Dialog while isPending (`Escape` and Close/Cancel ignored) + diff-only PATCH
    updateSpy.mockImplementationOnce(
      () =>
        new Promise<PartnerMappingDTO>((resolve) => {
          resolveDeferredPatch = resolve;
        }),
    );
    await user.click(within(dialog).getByRole("button", { name: /حفظ التعديل/i }));
    expect(await within(dialog).findByRole("button", { name: /جارٍ الحفظ/i })).toBeDisabled();
    expect(within(dialog).getByRole("button", { name: /^إلغاء$/i })).toBeDisabled();

    await user.keyboard("{Escape}");
    expect(onOpenChange).not.toHaveBeenCalledWith(false);

    // Resolve deferred PATCH -> verify diff-only payload `{ menu_item_id }` ONLY (NO `is_active`)
    const updatedDto = make_sample_mapping({
      menu_item_id: MOCK_IDS.menuAlphaMintLemonade,
      menu_item_sku: "SKU-DRK-003",
      menu_item_name_ar: "عصير ليمون بالنعناع",
    });
    resolveDeferredPatch(updatedDto);

    await waitFor(() => {
      expect(onSuccess).toHaveBeenCalledWith(updatedDto, "edit");
      expect(onOpenChange).toHaveBeenCalledWith(false);
    });
    const finalPatchArg = updateSpy.mock.calls.at(-1)![1] as Record<string, unknown>;
    expect(finalPatchArg).toEqual({ menu_item_id: MOCK_IDS.menuAlphaMintLemonade });
    expect("is_active" in finalPatchArg).toBe(false);
  });

  it("confirms discarding unsaved changes via nested dialog and invokes onOpenChange(false)", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });
    const onOpenChange = vi.fn();

    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="create"
          preselectedStore={SAMPLE_STORES[0]}
          stores={SAMPLE_STORES}
          onOpenChange={onOpenChange}
          onSuccess={vi.fn()}
        />
      </AppProviders>,
    );

    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(/الرقم المكتوب في التطبيق/i), "DRAFT-01");
    await user.keyboard("{Escape}");

    expect(await screen.findByText(/تجاهل التغييرات غير المحفوظة؟/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /تجاهل وإغلاق/i }));
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });
});

describe("F4.4 — Axis D: Activation / Deactivation Dialog (PartnerMappingToggleDialog) Behavioral Tests", () => {
  it("ALWAYS allows Deactivation (inactive store, inactive branch, or unavailable stores) and sends strictly { is_active: false } without menu_item_id", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });
    const updateSpy = vi.spyOn(mockClient, "update_partner_mapping");

    // 1. Deactivate on INACTIVE STORE (`is_active: false`)
    const inactiveStoreMapping = make_sample_mapping({
      id: MOCK_IDS.mappingAlphaExtIdActive,
      external_store_id: "STORE-ALP-A-OLD",
      is_active: true,
    });
    updateSpy.mockResolvedValueOnce({ ...inactiveStoreMapping, is_active: false });
    const onSuccessStore = vi.fn();
    const view1 = render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingToggleDialog
          open={true}
          mapping={inactiveStoreMapping}
          stores={SAMPLE_STORES}
          onOpenChange={vi.fn()}
          onSuccess={onSuccessStore}
        />
      </AppProviders>,
    );
    await user.click(await screen.findByRole("button", { name: /تأكيد الإيقاف/i }));
    await waitFor(() => expect(onSuccessStore).toHaveBeenCalledTimes(1));
    const payload1 = updateSpy.mock.calls.at(-1)![1] as Record<string, unknown>;
    expect(payload1).toEqual({ is_active: false });
    expect("menu_item_id" in payload1).toBe(false);
    view1.unmount();

    // 2. Deactivate on INACTIVE BRANCH (`branch_is_active: false`)
    const inactiveBranchMapping = make_sample_mapping({
      id: MOCK_IDS.mappingAlphaOnInactiveBranch,
      external_store_id: "STORE-ALP-A-02",
      branch_id: MOCK_IDS.branchAlpha02Inactive,
      is_active: true,
    });
    updateSpy.mockResolvedValueOnce({ ...inactiveBranchMapping, is_active: false });
    const onSuccessBranch = vi.fn();
    const view2 = render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingToggleDialog
          open={true}
          mapping={inactiveBranchMapping}
          stores={SAMPLE_STORES}
          onOpenChange={vi.fn()}
          onSuccess={onSuccessBranch}
        />
      </AppProviders>,
    );
    await user.click(await screen.findByRole("button", { name: /تأكيد الإيقاف/i }));
    await waitFor(() => expect(onSuccessBranch).toHaveBeenCalledTimes(1));
    const payload2 = updateSpy.mock.calls.at(-1)![1] as Record<string, unknown>;
    expect(payload2).toEqual({ is_active: false });
    expect("menu_item_id" in payload2).toBe(false);
    view2.unmount();

    // 3. Deactivate when stores metadata is unavailable (empty + storesError + storesLoading)
    const activeMapping = make_sample_mapping({ is_active: true });
    updateSpy.mockResolvedValueOnce({ ...activeMapping, is_active: false });
    const onSuccessUnavail = vi.fn();
    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingToggleDialog
          open={true}
          mapping={activeMapping}
          stores={[]}
          storesLoading={true}
          storesError={true}
          onOpenChange={vi.fn()}
          onSuccess={onSuccessUnavail}
        />
      </AppProviders>,
    );
    await user.click(await screen.findByRole("button", { name: /تأكيد الإيقاف/i }));
    await waitFor(() => expect(onSuccessUnavail).toHaveBeenCalledTimes(1));
    const payload3 = updateSpy.mock.calls.at(-1)![1] as Record<string, unknown>;
    expect(payload3).toEqual({ is_active: false });
    expect("menu_item_id" in payload3).toBe(false);
  });

  it("strictly Fail-Closed blocks Reactivation across all 5 ineligible/unavailable states, allows Reactivation when integration_is_active=false, and handles mutation errors", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });
    const updateSpy = vi.spyOn(mockClient, "update_partner_mapping");
    const onRetryStores = vi.fn();

    const inactiveMappingStoreA = make_sample_mapping({
      id: MOCK_IDS.mappingAlphaExtIdInactive,
      external_store_id: "STORE-ALP-A-01",
      external_item_id: "0099-DRK",
      is_active: false,
    });

    // State 1: storesLoading = true -> Confirm DISABLED + loading status
    const view = render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingToggleDialog
          open={true}
          mapping={inactiveMappingStoreA}
          stores={SAMPLE_STORES}
          storesLoading={true}
          onOpenChange={vi.fn()}
          onSuccess={vi.fn()}
        />
      </AppProviders>,
    );
    expect(await screen.findByRole("status")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /تأكيد إعادة التفعيل/i })).toBeDisabled();

    // State 2: storesError = true -> Confirm DISABLED + Retry callback works
    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingToggleDialog
          open={true}
          mapping={inactiveMappingStoreA}
          stores={SAMPLE_STORES}
          storesLoading={false}
          storesError={true}
          onRetryStores={onRetryStores}
          onOpenChange={vi.fn()}
          onSuccess={vi.fn()}
        />
      </AppProviders>,
    );
    expect(screen.getByRole("button", { name: /تأكيد إعادة التفعيل/i })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: /إعادة تحميل المتاجر/i }));
    expect(onRetryStores).toHaveBeenCalledTimes(1);

    // State 3: Store metadata missing (`stores = []`, no loading/error) -> Confirm DISABLED
    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingToggleDialog
          open={true}
          mapping={inactiveMappingStoreA}
          stores={[]}
          storesLoading={false}
          storesError={false}
          onOpenChange={vi.fn()}
          onSuccess={vi.fn()}
        />
      </AppProviders>,
    );
    expect(screen.getByRole("button", { name: /تأكيد إعادة التفعيل/i })).toBeDisabled();

    // State 4: Store inactive (`is_active: false, branch_is_active: true`) -> Confirm DISABLED
    const inactiveMappingOnInactiveStore = make_sample_mapping({
      id: "88888888-8888-4888-8888-888888888821",
      external_store_id: "STORE-ALP-A-OLD",
      is_active: false,
    });
    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingToggleDialog
          open={true}
          mapping={inactiveMappingOnInactiveStore}
          stores={SAMPLE_STORES}
          onOpenChange={vi.fn()}
          onSuccess={vi.fn()}
        />
      </AppProviders>,
    );
    expect(screen.getByText(/المتجر غير نشط حالياً/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /تأكيد إعادة التفعيل/i })).toBeDisabled();

    // State 5: Parent branch inactive (`is_active: true, branch_is_active: false`) -> Confirm DISABLED
    const inactiveMappingOnInactiveBranch = make_sample_mapping({
      id: "88888888-8888-4888-8888-888888888822",
      external_store_id: "STORE-ALP-A-02",
      branch_id: MOCK_IDS.branchAlpha02Inactive,
      is_active: false,
    });
    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingToggleDialog
          open={true}
          mapping={inactiveMappingOnInactiveBranch}
          stores={SAMPLE_STORES}
          onOpenChange={vi.fn()}
          onSuccess={vi.fn()}
        />
      </AppProviders>,
    );
    expect(screen.getByText(/الفرع المرتبط بهذا المتجر غير نشط حالياً/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /تأكيد إعادة التفعيل/i })).toBeDisabled();
    expect(updateSpy).not.toHaveBeenCalled();

    // State 6: `integration_is_active === false` (store & branch active) -> ALLOWED!
    // First simulate mutation failure (409), verify dialog stays open with alert; then succeed with `{ is_active: true }` only
    const inactiveMappingPartnerB = make_sample_mapping({
      id: MOCK_IDS.mappingAlphaActiveToInactiveItem,
      integration_id: MOCK_IDS.integrationAlphaBInactive,
      source_id: MOCK_IDS.partnerB,
      source_code: "mock_partner_b",
      source_name: "تطبيق لقمة",
      external_store_id: "STORE-ALP-B-01",
      external_item_id: "B-007-OLD",
      is_active: false,
    });
    const onOpenChange = vi.fn();
    const onSuccess = vi.fn();

    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <PartnerMappingToggleDialog
          open={true}
          mapping={inactiveMappingPartnerB}
          stores={SAMPLE_STORES}
          onOpenChange={onOpenChange}
          onSuccess={onSuccess}
        />
      </AppProviders>,
    );
    expect(screen.getByText(/تنبيه معلوماتي: التكامل غير نشط حالياً/i)).toBeInTheDocument();
    const confirmReactBtn = screen.getByRole("button", { name: /تأكيد إعادة التفعيل/i });
    expect(confirmReactBtn).toBeEnabled();

    updateSpy.mockRejectedValueOnce(
      new ApiError({
        status: 409,
        code: "CONFLICT",
        endpoint: `/api/v1/catalog/mappings/${inactiveMappingPartnerB.id}`,
        detail: "Store deactivated mid-flight",
      }),
    );
    await user.click(confirmReactBtn);
    const errorAlert = await screen.findByRole("alert");
    expect(errorAlert.textContent).toContain("تعارض 409");
    expect(onOpenChange).not.toHaveBeenCalledWith(false);

    updateSpy.mockResolvedValueOnce({ ...inactiveMappingPartnerB, is_active: true });
    await user.click(confirmReactBtn);
    await waitFor(() => {
      expect(onSuccess).toHaveBeenCalledWith(
        expect.objectContaining({ id: inactiveMappingPartnerB.id, is_active: true }),
      );
      expect(onOpenChange).toHaveBeenCalledWith(false);
    });
    const reactPayload = updateSpy.mock.calls.at(-1)![1] as Record<string, unknown>;
    expect(reactPayload).toEqual({ is_active: true });
    expect("menu_item_id" in reactPayload).toBe(false);
  });
});

const ZERO_BRANCH_SUPERVISOR_USER: CurrentUserResponse = {
  ...ALPHA_SUPERVISOR_USER,
  assigned_branch_ids: [],
};

const PLATFORM_ADMIN_USER: CurrentUserResponse = {
  id: MOCK_IDS.userPlatformSuperAdmin,
  email: "dev.superadmin@ordura.example",
  full_name: "مدير منصة ORDURA",
  role: "PLATFORM_SUPER_ADMIN",
  tenant_id: null,
  tenant_name: null,
  is_active: true,
  assigned_branch_ids: [],
};

describe("F4.4 — Axis E: PartnerMappingsPage Full Integration, 409 Locate & Role Isolation", () => {
  it("integrates Stores, Mappings, and Catalog Items queries; supports Create/Edit/Toggle from the page; and handles POST 409 Locate clearing filters that hide inactive rows", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });
    const storesSpy = vi.spyOn(mockClient, "list_catalog_stores");
    const mappingsSpy = vi.spyOn(mockClient, "list_partner_mappings");
    const itemsSpy = vi.spyOn(mockClient, "list_catalog_items");

    const { router } = render_partner_mappings_app({
      initialEntries: [
        `/catalog/mappings?view=links&utm_source=locate&is_active=true&branch_id=${MOCK_IDS.branchAlpha01}&menu_item_id=${MOCK_IDS.menuAlphaClassicBurger}`,
      ],
      apiClient: mockClient,
    });

    expect(
      await screen.findByRole("heading", { level: 1, name: "كل الروابط" }, { timeout: 5000 }),
    ).toBeInTheDocument();
    // F5.3.3 simplification guard: no duplicate Mock Mode badge in page header
    const pageHeader = screen.getByRole("heading", { level: 1, name: "كل الروابط" }).closest("header");
    expect(pageHeader).not.toBeNull();
    expect(pageHeader!.textContent ?? "").not.toMatch(/Mock Mode|وضع البيانات التجريبية/i);

    // All three F4.2 queries fire with AbortSignal
    await waitFor(() => {
      expect(storesSpy).toHaveBeenCalledWith({}, expect.objectContaining({ signal: expect.any(AbortSignal) }));
      expect(mappingsSpy).toHaveBeenCalledWith(
        expect.objectContaining({ is_active: true, branch_id: MOCK_IDS.branchAlpha01 }),
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      );
      expect(itemsSpy).toHaveBeenCalledWith(
        { page: 1, page_size: 100 },
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      );
    });

    // 1. Preselected Create from U1 card (expand Trusted Stores first — default collapsed)
    const storesToggle = await screen.findByRole("button", { name: /متاجر المطعم في التطبيقات/i });
    expect(storesToggle).toHaveAttribute("aria-expanded", "false");
    await user.click(storesToggle);
    await user.click(
      await screen.findByRole("button", {
        name: /إضافة ربط للمتجر STORE-ALP-A-01، تطبيق وصّلي/i,
      }),
    );
    const createDialog = await screen.findByRole("dialog");
    await user.type(
      within(createDialog).getByLabelText(/الرقم المكتوب في التطبيق/i),
      "0077-PAGE",
    );
    await waitFor(() => {
      expect(
        within(createDialog).getByRole("option", { name: /برمة لحم بلدي/i }),
      ).toBeInTheDocument();
    });
    await user.selectOptions(
      within(createDialog).getByLabelText(/صنف القائمة المستهدف/i),
      MOCK_IDS.menuAlphaClassicBurger,
    );
    await user.click(within(createDialog).getByRole("button", { name: /حفظ الربط/i }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    const tableAfterCreate = await screen.findByRole("table");
    expect(within(tableAfterCreate).getByText("0077-PAGE")).toBeInTheDocument();
    expect(new URLSearchParams(router.state.location.search).get("is_active")).toBe("true");
    expect(new URLSearchParams(router.state.location.search).get("utm_source")).toBe("locate");

    // 2. Edit from table row opens U3 via single `⋮` actions menu & updates item while preserving URL filters
    await user.click(
      within(tableAfterCreate).getByRole("button", {
        name: /إجراءات الربط 0077-PAGE، تطبيق وصّلي/i,
      }),
    );
    await user.click(
      await screen.findByRole("menuitem", {
        name: /تعديل صنف القائمة للربط 0077-PAGE، تطبيق وصّلي/i,
      }),
    );
    const editDialog = await screen.findByRole("dialog");
    await waitFor(() => {
      expect(
        within(editDialog).getByRole("option", { name: /شاي عدني بالهيل/i }),
      ).toBeInTheDocument();
    });
    await user.selectOptions(
      within(editDialog).getByLabelText(/صنف القائمة المستهدف/i),
      MOCK_IDS.menuAlphaChickenShawarma,
    );
    await user.click(within(editDialog).getByRole("button", { name: /حفظ التعديل/i }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(await screen.findByText(/تم تحديث صنف القائمة للربط «0077-PAGE»/i)).toBeInTheDocument();

    // 3. Toggle (Deactivate) from table row opens U4 via `⋮` actions menu & updates status
    const row0042 = within(await screen.findByRole("table")).getByText("0042-BRG").closest("tr")!;
    await user.click(within(row0042).getByRole("button", { name: /إجراءات الربط/i }));
    await user.click(await screen.findByRole("menuitem", { name: /إيقاف الربط/i }));
    const toggleDialog = await screen.findByRole("dialog");
    await user.click(within(toggleDialog).getByRole("button", { name: /تأكيد الإيقاف/i }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(await screen.findByText(/تم إيقاف ربط المفتاح «0042-BRG»/i)).toBeInTheDocument();

    // 4. POST 409 Locate: attempting to create existing INACTIVE mapping `0099-DRK` on STORE-ALP-A-01
    //    sets integration_id + external_store_id + match_method AND clears is_active/branch_id/menu_item_id!
    await user.click(screen.getByRole("button", { name: /إنشاء ربط جديد/i }));
    const conflictDialog = await screen.findByRole("dialog");
    await user.selectOptions(
      within(conflictDialog).getByLabelText(/المتجر/i),
      `${MOCK_IDS.integrationAlphaA}::STORE-ALP-A-01`,
    );
    await user.type(
      within(conflictDialog).getByLabelText(/الرقم المكتوب في التطبيق/i),
      "0099-DRK",
    );
    await waitFor(() => {
      expect(
        within(conflictDialog).getByRole("option", { name: /برمة لحم بلدي/i }),
      ).toBeInTheDocument();
    });
    await user.selectOptions(
      within(conflictDialog).getByLabelText(/صنف القائمة المستهدف/i),
      MOCK_IDS.menuAlphaClassicBurger,
    );
    await user.click(within(conflictDialog).getByRole("button", { name: /حفظ الربط/i }));

    await user.click(
      await within(conflictDialog).findByRole("button", {
        name: /مراجعة الروابط القائمة لهذا المتجر/i,
      }),
    );

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      const params = new URLSearchParams(router.state.location.search);
      expect(params.get("integration_id")).toBe(MOCK_IDS.integrationAlphaA);
      expect(params.get("external_store_id")).toBe("STORE-ALP-A-01");
      expect(params.get("match_method")).toBe("EXTERNAL_ID");
      expect(params.get("is_active")).toBeNull();
      expect(params.get("branch_id")).toBeNull();
      expect(params.get("menu_item_id")).toBeNull();
      expect(params.get("utm_source")).toBe("locate");
    });

    // Previously hidden INACTIVE mapping `0099-DRK` now surfaces in the table!
    expect(within(await screen.findByRole("table")).getByText("0099-DRK")).toBeInTheDocument();
  });

  it("isolates Stores query failure from PartnerMappingsTable, enforces BRANCH_SUPERVISOR read-only scope, and guarantees ZERO tenant API calls for PLATFORM_SUPER_ADMIN", async () => {
    const user = userEvent.setup();
    // 1. Stores query 500 error MUST NOT prevent displaying PartnerMappingsTable
    const failingStoresClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });
    vi.spyOn(failingStoresClient, "list_catalog_stores").mockRejectedValue(
      new ApiError({
        status: 500,
        code: "HTTP_ERROR",
        endpoint: "/api/v1/catalog/stores",
        detail: "Stores outage",
      }),
    );

    const view1 = render_partner_mappings_app({
      initialEntries: ["/catalog/mappings?view=links"],
      apiClient: failingStoresClient,
      disableQueryRetry: true,
    });
    // Table remains usable while collapsed stores header indicates failure
    const storesToggle1 = await screen.findByRole("button", { name: /متاجر المطعم في التطبيقات/i });
    await waitFor(() => {
      expect(storesToggle1).toHaveTextContent(/تعذّر التحميل/i);
    });
    expect(storesToggle1).toHaveAttribute("aria-expanded", "false");
    const table1 = await screen.findByRole("table");
    expect(within(table1).getByText("B-007-OLD")).toBeInTheDocument();
    await user.click(storesToggle1);
    expect(await screen.findByText(/تعذّر تحميل متاجر المطعم في التطبيقات/i)).toBeInTheDocument();
    view1.unmount();

    // 2. BRANCH_SUPERVISOR (assigned branch 1) & Zero-Branch Supervisor: strictly read-only
    const supClient = new MockApiClient({ initialUser: ALPHA_SUPERVISOR_USER });
    const view2 = render_partner_mappings_app({
      initialEntries: ["/catalog/mappings?view=links"],
      apiClient: supClient,
    });
    expect(await screen.findByText(/للقراءة فقط \(مشرف فرع\)/i)).toBeInTheDocument();
    const supTable = await screen.findByRole("table");
    expect(within(supTable).getByText("0042-BRG")).toBeInTheDocument();
    expect(within(supTable).queryByText("STORE-ALP-A-02")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /إضافة ربط/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /تعديل الصنف/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /إيقاف/i })).not.toBeInTheDocument();
    expect(within(supTable).queryByRole("columnheader", { name: /الإجراءات/i })).not.toBeInTheDocument();
    view2.unmount();

    const zeroSupClient = new MockApiClient({ initialUser: ZERO_BRANCH_SUPERVISOR_USER });
    const view3 = render_partner_mappings_app({
      initialEntries: ["/catalog/mappings?view=links"],
      apiClient: zeroSupClient,
    });
    await user.click(await screen.findByRole("button", { name: /متاجر المطعم في التطبيقات/i }));
    expect(await screen.findByText(/لا توجد متاجر ضمن نطاق صلاحياتك/i)).toBeInTheDocument();
    expect(await screen.findByText(/لا توجد روابط ضمن نطاق صلاحياتك/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /إضافة ربط/i })).not.toBeInTheDocument();
    view3.unmount();

    // 3. PLATFORM_SUPER_ADMIN: ZERO tenant API calls via Router AND via defensive direct render
    const platformClient = new MockApiClient({ initialUser: PLATFORM_ADMIN_USER });
    const tenantSpies = [
      vi.spyOn(platformClient, "list_catalog_stores"),
      vi.spyOn(platformClient, "list_partner_mappings"),
      vi.spyOn(platformClient, "list_catalog_items"),
      vi.spyOn(platformClient, "list_orders"),
      vi.spyOn(platformClient, "list_branches"),
      vi.spyOn(platformClient, "create_partner_mapping"),
      vi.spyOn(platformClient, "update_partner_mapping"),
    ];

    const view4 = render_partner_mappings_app({
      initialEntries: ["/catalog/mappings?view=links&is_active=true"],
      apiClient: platformClient,
    });
    await waitFor(() => {
      expect(view4.router.state.location.pathname).toBe("/platform");
    });
    for (const spy of tenantSpies) {
      expect(spy).not.toHaveBeenCalled();
    }
    view4.unmount();

    const directRouter = createMemoryRouter(
      [{ path: "/catalog/mappings", element: <PartnerMappingsPage /> }],
      { initialEntries: ["/catalog/mappings?view=links"] },
    );
    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={platformClient}
      >
        <RouterProvider router={directRouter} />
      </AppProviders>,
    );
    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1, name: "كل الروابط" })).toBeInTheDocument();
    });
    for (const spy of tenantSpies) {
      expect(spy).not.toHaveBeenCalled();
    }
  });
});

interface LayoutCommitSnapshot {
  readonly userId: string | null;
  readonly pathname: string;
  readonly hasDialog: boolean;
  readonly bodyText: string;
}

describe("F4.4 — Axis F: Permanent Zero-Frame Identity & Tenant Isolation (useLayoutEffect BEFORE useEffect)", () => {
  it("prevents ANY first-commit transient Dialog, FeedbackBanner, or Alpha row when switching Alpha Admin -> Beta Admin", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });

    let capturedAuth: ReturnType<typeof use_auth> | null = null;
    const betaCommits: LayoutCommitSnapshot[] = [];

    const router = createMemoryRouter(create_app_routes(), {
      initialEntries: ["/catalog/mappings?view=links"],
    });

    function LayoutCommitProbe() {
      const auth = use_auth();
      const pathname = useSyncExternalStore(
        (onStoreChange) => router.subscribe(onStoreChange),
        () => router.state.location.pathname,
      );
      capturedAuth = auth;
      useLayoutEffect(() => {
        if (auth.user?.id === MOCK_IDS.userBetaAdmin) {
          betaCommits.push({
            userId: auth.user.id,
            pathname,
            hasDialog: document.querySelector('[role="dialog"]') !== null,
            bodyText: document.body.textContent ?? "",
          });
        }
      }, [auth.user?.id, auth.user?.tenant_id, auth.user?.role, pathname]);
      return null;
    }

    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <LayoutCommitProbe />
        <RouterProvider router={router} />
      </AppProviders>,
    );

    // Create mapping to produce FeedbackBanner, then open Edit Dialog so BOTH Dialog + Banner + Alpha rows exist
    await user.click(
      await screen.findByRole("button", { name: /متاجر المطعم في التطبيقات/i }, { timeout: 5000 }),
    );
    await user.click(
      await screen.findByRole(
        "button",
        { name: /إضافة ربط للمتجر STORE-ALP-A-01، تطبيق وصّلي/i },
        { timeout: 5000 },
      ),
    );
    const createDialog = await screen.findByRole("dialog");
    await user.type(
      within(createDialog).getByLabelText(/الرقم المكتوب في التطبيق/i),
      "0088-ALPHA",
    );
    await waitFor(() => {
      expect(
        within(createDialog).getByRole("option", { name: /برمة لحم بلدي/i }),
      ).toBeInTheDocument();
    });
    await user.selectOptions(
      within(createDialog).getByLabelText(/صنف القائمة المستهدف/i),
      MOCK_IDS.menuAlphaClassicBurger,
    );
    await user.click(within(createDialog).getByRole("button", { name: /حفظ الربط/i }));
    expect(await screen.findByText(/تم إنشاء ربط المفتاح «0088-ALPHA»/i)).toBeInTheDocument();

    const alphaTable = await screen.findByRole("table");
    await user.click(
      within(alphaTable).getByRole("button", {
        name: /إجراءات الربط 0088-ALPHA، تطبيق وصّلي/i,
      }),
    );
    await user.click(
      await screen.findByRole("menuitem", {
        name: /تعديل صنف القائمة للربط 0088-ALPHA، تطبيق وصّلي/i,
      }),
    );
    expect(await screen.findByRole("dialog")).toBeInTheDocument();

    // Direct tenant switch Alpha Admin -> Beta Admin
    await act(async () => {
      await capturedAuth!.login({
        email: "dev.beta.admin@ordura.example",
        password: MOCK_DEV_PASSWORD,
      });
    });

    // FORENSIC FIRST-COMMIT ASSERTION (before useEffect): ZERO Alpha dialog, banner, or rows!
    expect(betaCommits.length).toBeGreaterThanOrEqual(1);
    const firstCommit = betaCommits[0]!;
    expect(firstCommit.hasDialog).toBe(false);
    expect(firstCommit.bodyText).not.toContain("0088-ALPHA");
    expect(firstCommit.bodyText).not.toContain("تم إنشاء ربط المفتاح");
    expect(firstCommit.bodyText).not.toContain("B-007-OLD");

    await waitFor(() => {
      const betaTable = screen.getByRole("table");
      expect(within(betaTable).getByText("0100-PIZ")).toBeInTheDocument();
      expect(within(betaTable).queryByText("0088-ALPHA")).not.toBeInTheDocument();
    });
  });

  it("prevents ANY first-commit transient U4 Dialog or Admin FeedbackBanner when switching Alpha Admin -> Alpha Supervisor within the same tenant", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });

    let capturedAuth: ReturnType<typeof use_auth> | null = null;
    const supervisorCommits: LayoutCommitSnapshot[] = [];

    const router = createMemoryRouter(create_app_routes(), {
      initialEntries: ["/catalog/mappings?view=links"],
    });

    function LayoutCommitProbe() {
      const auth = use_auth();
      const pathname = useSyncExternalStore(
        (onStoreChange) => router.subscribe(onStoreChange),
        () => router.state.location.pathname,
      );
      capturedAuth = auth;
      useLayoutEffect(() => {
        if (auth.user?.id === MOCK_IDS.userAlphaSupervisor) {
          supervisorCommits.push({
            userId: auth.user.id,
            pathname,
            hasDialog: document.querySelector('[role="dialog"]') !== null,
            bodyText: document.body.textContent ?? "",
          });
        }
      }, [auth.user?.id, auth.user?.tenant_id, auth.user?.role, pathname]);
      return null;
    }

    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <LayoutCommitProbe />
        <RouterProvider router={router} />
      </AppProviders>,
    );

    const table = await screen.findByRole("table", {}, { timeout: 5000 });
    const rowB = within(table).getByText("B-007-OLD").closest("tr")!;
    await user.click(within(rowB).getByRole("button", { name: /إجراءات الربط/i }));
    await user.click(await screen.findByRole("menuitem", { name: /إيقاف الربط/i }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: /تأكيد الإيقاف/i }));
    expect(await screen.findByText(/تم إيقاف ربط المفتاح «B-007-OLD»/i)).toBeInTheDocument();

    // Open U4 Reactivate Dialog so BOTH U4 Dialog AND Admin FeedbackBanner are active
    const rowInactive = within(table).getByText("0099-DRK").closest("tr")!;
    await user.click(within(rowInactive).getByRole("button", { name: /إجراءات الربط/i }));
    await user.click(await screen.findByRole("menuitem", { name: /إعادة تفعيل الربط/i }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();

    await act(async () => {
      await capturedAuth!.login({
        email: "dev.supervisor@ordura.example",
        password: MOCK_DEV_PASSWORD,
      });
    });

    expect(supervisorCommits.length).toBeGreaterThanOrEqual(1);
    const firstCommit = supervisorCommits[0]!;
    expect(firstCommit.hasDialog).toBe(false);
    expect(firstCommit.bodyText).not.toContain("تم إيقاف ربط المفتاح");
    expect(firstCommit.bodyText).not.toContain("تأكيد إعادة تفعيل ربط الصنف");
    expect(firstCommit.bodyText).not.toContain("إنشاء ربط جديد");
    expect(await screen.findByText(/للقراءة فقط \(مشرف فرع\)/i)).toBeInTheDocument();
  });

  it("clears all prior tenant UI on Logout -> Login with another account and preserves Dialog/URL stability when identity stays unchanged", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });

    const betaLoginCommits: LayoutCommitSnapshot[] = [];

    const router = createMemoryRouter(create_app_routes(), {
      initialEntries: ["/catalog/mappings?view=links&match_method=EXTERNAL_ID"],
    });
    const listMappingsSpy = vi.spyOn(mockClient, "list_partner_mappings");

    function LayoutCommitProbe() {
      const auth = use_auth();
      const pathname = useSyncExternalStore(
        (onStoreChange) => router.subscribe(onStoreChange),
        () => router.state.location.pathname,
      );
      useLayoutEffect(() => {
        if (auth.user?.id === MOCK_IDS.userBetaAdmin) {
          betaLoginCommits.push({
            userId: auth.user.id,
            pathname,
            hasDialog: document.querySelector('[role="dialog"]') !== null,
            bodyText: document.body.textContent ?? "",
          });
        }
      }, [auth.user?.id, auth.user?.tenant_id, auth.user?.role, pathname]);
      return null;
    }

    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <LayoutCommitProbe />
        <RouterProvider router={router} />
      </AppProviders>,
    );

    // 1. Same-identity stability: open Create Dialog, type draft, and confirm same-user state stays intact
    await screen.findByRole("table", {}, { timeout: 5000 });
    await user.click(screen.getByRole("button", { name: /إنشاء ربط جديد/i }));
    const createDialog = await screen.findByRole("dialog");
    // Verify progressive 5-step flow: Step 1 partner filter narrows Step 2 stores
    await user.selectOptions(
      within(createDialog).getByLabelText(/شركة التوصيل/i),
      MOCK_IDS.integrationAlphaA,
    );
    expect(
      within(createDialog).queryByRole("option", { name: /STORE-ALP-B-01/i }),
    ).not.toBeInTheDocument();
    await user.selectOptions(
      within(createDialog).getByLabelText(/المتجر/i),
      `${MOCK_IDS.integrationAlphaA}::STORE-ALP-A-01`,
    );
    // Step 3 auto-displays resolved linked branch (exact span, distinct from Step 2 option text)
    expect(within(createDialog).getByText("فرع حدة — صنعاء")).toBeInTheDocument();
    await user.type(
      within(createDialog).getByLabelText(/الرقم المكتوب في التطبيق/i),
      "0055-STABLE",
    );
    expect(within(createDialog).queryByLabelText(/الاسم كما يظهر في التطبيق/i)).not.toBeInTheDocument();
    await waitFor(() => {
      expect(
        within(createDialog).getByRole("option", { name: /برمة لحم بلدي/i }),
      ).toBeInTheDocument();
    });
    await user.selectOptions(
      within(createDialog).getByLabelText(/صنف القائمة المستهدف/i),
      MOCK_IDS.menuAlphaClassicBurger,
    );
    // Input draft & URL filter stay intact while user identity is unchanged
    expect(
      within(createDialog).getByLabelText(/الرقم المكتوب في التطبيق/i),
    ).toHaveValue("0055-STABLE");
    expect(router.state.location.search).toBe("?view=links&match_method=EXTERNAL_ID");

    await user.click(within(createDialog).getByRole("button", { name: /حفظ الربط/i }));
    expect(await screen.findByText(/تم إنشاء ربط المفتاح «0055-STABLE»/i)).toBeInTheDocument();
    expect(router.state.location.search).toBe("?view=links&match_method=EXTERNAL_ID");

    // 2. Logout from AppShell account menu -> Login as Beta Admin -> Navigate to /catalog/mappings
    listMappingsSpy.mockClear();
    await user.click(screen.getByRole("button", { name: /قائمة حساب المستخدم/i }));
    await user.click(await screen.findByRole("menuitem", { name: /تسجيل الخروج/i }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });

    await user.type(await screen.findByLabelText(/البريد الإلكتروني/i), "dev.beta.admin@ordura.example");
    await user.type(screen.getByLabelText(/^كلمة المرور$/i), MOCK_DEV_PASSWORD);
    await user.click(screen.getByRole("button", { name: /تسجيل الدخول/i }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/dashboard");
    });
    // Zero partner mappings API call before Beta navigates to /catalog/mappings
    expect(listMappingsSpy).toHaveBeenCalledTimes(0);

    await router.navigate("/catalog/mappings?view=links");
    await waitFor(() => {
      const betaTable = screen.getByRole("table");
      expect(within(betaTable).getByText("0100-PIZ")).toBeInTheDocument();
      expect(within(betaTable).queryByText("0055-STABLE")).not.toBeInTheDocument();
    });
    // First /catalog/mappings API request after Beta login uses clean default filters (zero Alpha query bleed)
    expect(listMappingsSpy).toHaveBeenCalledTimes(1);
    expect(listMappingsSpy.mock.calls[0]?.[0]).toEqual({ page: 1, page_size: 20 });

    // Verify BOTH the post-login landing (/dashboard) AND the first layout commit on /catalog/mappings
    const dashboardCommits = betaLoginCommits.filter((snap) => snap.pathname === "/dashboard");
    const mappingsCommits = betaLoginCommits.filter(
      (snap) => snap.pathname === "/catalog/mappings",
    );
    expect(dashboardCommits.length).toBeGreaterThanOrEqual(1);
    expect(mappingsCommits.length).toBeGreaterThanOrEqual(1);
    for (const snap of [...dashboardCommits, ...mappingsCommits]) {
      expect(snap.hasDialog).toBe(false);
      expect(snap.bodyText).not.toContain("0055-STABLE");
      expect(snap.bodyText).not.toContain("تم إنشاء ربط المفتاح");
    }
  });
});
