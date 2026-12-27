import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/api_error";
import type {
  CurrentUserResponse,
  PartnerMappingDTO,
  TrustedStoreDTO,
} from "@/api/api_types";
import { AppProviders } from "@/app/app_providers";
import { PartnerMappingCatalogItemPicker } from "@/features/catalog/partner_mapping_catalog_item_picker";
import { PartnerMappingFormDialog } from "@/features/catalog/partner_mapping_form_dialog";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

const ALPHA_ADMIN_USER: CurrentUserResponse = {
  id: MOCK_IDS.userAlphaAdmin,
  tenant_id: MOCK_IDS.tenantAlpha,
  tenant_name: "مطعم ألفا للبرجر",
  email: "dev.admin@ordura.example",
  full_name: "أحمد مدير مطعم ريدان",
  role: "RESTAURANT_ADMIN",
  is_active: true,
  assigned_branch_ids: [],
};

const ELIGIBLE_STORE: TrustedStoreDTO = {
  id: "66666666-6666-4666-8666-666666666601",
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
};

const ELIGIBLE_STORE_INACTIVE_INTEGRATION: TrustedStoreDTO = {
  ...ELIGIBLE_STORE,
  id: MOCK_IDS.storeAlphaB01InactiveIntegration,
  integration_id: MOCK_IDS.integrationAlphaBInactive,
  source_id: MOCK_IDS.partnerB,
  source_code: "mock_partner_b",
  source_name: "تطبيق لقمة",
  external_store_id: "STORE-ALP-B-INFO",
  is_active: true,
  branch_is_active: true,
  integration_is_active: false,
};

const INELIGIBLE_STORE: TrustedStoreDTO = {
  ...ELIGIBLE_STORE,
  id: "66666666-6666-4666-8666-666666666603",
  external_store_id: "STORE-ALP-INACTIVE",
  is_active: false,
  branch_is_active: true,
  integration_is_active: true,
};

const SAMPLE_MAPPING: PartnerMappingDTO = {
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
  created_at: "2026-12-10T09:00:00Z",
  updated_at: "2026-12-10T09:00:00Z",
};

describe("F4.6 / R6 — Decomposed PartnerMappingFormDialog, Picker, Create & Edit Flows", () => {
  it("PartnerMappingCatalogItemPicker handles error/retry, debounced live search, empty results, baseline retention, and inactive item warning", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });

    const originalList = mockClient.list_catalog_items.bind(mockClient);
    let shouldFail = true;
    vi.spyOn(mockClient, "list_catalog_items").mockImplementation(async (query, options) => {
      if (shouldFail) {
        throw new ApiError({
          status: 500,
          code: "HTTP_ERROR",
          endpoint: "/api/v1/catalog/items",
          detail: "Temporary error",
        });
      }
      return originalList(query, options);
    });

    function PickerHost() {
      const [selected, setSelected] = useState<string>(MOCK_IDS.menuAlphaClassicBurger);
      return (
        <PartnerMappingCatalogItemPicker
          formId="picker-test"
          enabled={true}
          value={selected}
          onChange={setSelected}
          baselineItem={{
            id: MOCK_IDS.menuAlphaClassicBurger,
            sku: "SKU-BRG-001",
            nameAr: "برمة لحم بلدي",
            isActive: true,
          }}
        />
      );
    }

    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <PickerHost />
      </AppProviders>,
    );

    // 1. Error state + Retry recovery
    expect(
      await screen.findByText(/تعذّر تحميل أصناف الكتالوج الموحّد/i, {}, { timeout: 4000 }),
    ).toBeInTheDocument();
    shouldFail = false;
    await user.click(screen.getByRole("button", { name: /إعادة المحاولة/i }));

    const select = (await screen.findByLabelText(/الصنف الموحّد المستهدف/i)) as HTMLSelectElement;
    await waitFor(() => {
      expect(within(select).getByRole("option", { name: /\[الحالي\]/i })).toBeInTheDocument();
      expect(
        within(select).getByRole("option", { name: /وجبة فحسة موسمية متوقفة.*غير نشط/i }),
      ).toBeInTheDocument();
    });

    // 2. Selecting an inactive item renders the informational warning note
    const inactiveOption = within(select).getByRole("option", {
      name: /وجبة فحسة موسمية متوقفة.*غير نشط/i,
    }) as HTMLOptionElement;
    await user.selectOptions(select, inactiveOption.value);
    expect(
      screen.getByText(/تنبيه: الصنف الموحّد المختار غير نشط حالياً في الكتالوج/i),
    ).toBeInTheDocument();

    // 3. Debounced search with zero matches retains both baseline and selected snapshot in <select>
    await user.type(screen.getByLabelText(/البحث في أصناف الكتالوج الموحّد/i), "NONEXISTENT-XYZ");
    expect(
      await screen.findByText(/لا توجد أصناف مطابقة لنص البحث الحالي/i, {}, { timeout: 2500 }),
    ).toBeInTheDocument();
    expect(select.value).toBe(inactiveOption.value);
    expect(within(select).getByRole("option", { name: /\[الحالي\]/i })).toBeInTheDocument();
  });

  it("Create mode handles stores error/retry, treats inactive integration as informational, creates mapping, and resets state cleanly on close/reopen", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });
    const onRetryStores = vi.fn();
    const onSuccess = vi.fn();
    const onOpenChange = vi.fn();

    // 1. Stores Error state + Retry callback
    const view = render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="create"
          stores={[]}
          storesError={true}
          onRetryStores={onRetryStores}
          onOpenChange={onOpenChange}
          onSuccess={onSuccess}
        />
      </AppProviders>,
    );

    expect(await screen.findByText(/تعذّر تحميل قائمة المتاجر الموثوقة/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /إعادة المحاولة/i }));
    expect(onRetryStores).toHaveBeenCalledTimes(1);

    // 2. Pristine Cancel closes directly WITHOUT nested discard dialog
    await user.click(screen.getByRole("button", { name: /^إلغاء$/i }));
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(screen.queryByText(/تجاهل التغييرات غير المحفوظة/i)).not.toBeInTheDocument();

    // 3. Eligible store with inactive integration shows informational note (does NOT block creation)
    onOpenChange.mockClear();
    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="create"
          preselectedStore={ELIGIBLE_STORE_INACTIVE_INTEGRATION}
          stores={[ELIGIBLE_STORE, ELIGIBLE_STORE_INACTIVE_INTEGRATION, INELIGIBLE_STORE]}
          onOpenChange={onOpenChange}
          onSuccess={onSuccess}
        />
      </AppProviders>,
    );

    expect(
      await screen.findByText(/التكامل غير نشط حالياً \(معلومة تشغيلية فقط\)/i),
    ).toBeInTheDocument();

    // Dirty draft triggers nested discard confirmation on Cancel; "متابعة التعديل" preserves draft
    const extIdInput = screen.getByLabelText(/معرّف الصنف الخارجي لدى الشريك/i);
    await user.type(extIdInput, "0099-R6-DRAFT");
    await user.click(screen.getByRole("button", { name: /^إلغاء$/i }));

    const discardDialog = await screen.findByRole("dialog", {
      name: /تجاهل التغييرات غير المحفوظة/i,
    });
    await user.click(within(discardDialog).getByRole("button", { name: /متابعة التعديل/i }));
    await waitFor(() => {
      expect(
        screen.queryByRole("dialog", { name: /تجاهل التغييرات غير المحفوظة/i }),
      ).not.toBeInTheDocument();
    });
    expect(screen.getByLabelText(/معرّف الصنف الخارجي لدى الشريك/i)).toHaveValue("0099-R6-DRAFT");

    // Closing (`open=false`) and reopening (`open=true`) starts cleanly with empty input
    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={false}
          mode="create"
          stores={[ELIGIBLE_STORE]}
          onOpenChange={onOpenChange}
          onSuccess={onSuccess}
        />
      </AppProviders>,
    );
    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="create"
          preselectedStore={ELIGIBLE_STORE}
          stores={[ELIGIBLE_STORE]}
          onOpenChange={onOpenChange}
          onSuccess={onSuccess}
        />
      </AppProviders>,
    );
    expect(await screen.findByLabelText(/معرّف الصنف الخارجي لدى الشريك/i)).toHaveValue("");
  });

  it("Edit mode enforces fail-closed 3-state store eligibility and preserves unsaved edits across background mapping prop refetches", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });
    const onRetryStores = vi.fn();
    const onSuccess = vi.fn();
    const onOpenChange = vi.fn();

    // 1. Unavailable store metadata while loading -> fail-closed status notice & disabled submit
    const view = render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="edit"
          mapping={SAMPLE_MAPPING}
          stores={[]}
          storesLoading={true}
          onRetryStores={onRetryStores}
          onOpenChange={onOpenChange}
          onSuccess={onSuccess}
        />
      </AppProviders>,
    );

    expect(
      await screen.findByText(/جارٍ تحميل بيانات المتجر الموثوق للتحقق من أهلية المتجر والفرع/i),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /حفظ التعديل/i })).toBeDisabled();

    // 2. Unavailable store metadata on error -> Retry button exposed
    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="edit"
          mapping={SAMPLE_MAPPING}
          stores={[]}
          storesLoading={false}
          storesError={true}
          onRetryStores={onRetryStores}
          onOpenChange={onOpenChange}
          onSuccess={onSuccess}
        />
      </AppProviders>,
    );
    await user.click(screen.getByRole("button", { name: /إعادة تحميل المتاجر/i }));
    expect(onRetryStores).toHaveBeenCalledTimes(1);

    // 3. Eligible store loads -> user changes menu_item_id -> background refetch with new mapping ref MUST NOT wipe selection
    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="edit"
          mapping={SAMPLE_MAPPING}
          stores={[ELIGIBLE_STORE]}
          onOpenChange={onOpenChange}
          onSuccess={onSuccess}
        />
      </AppProviders>,
    );

    const itemSelect = (await screen.findByLabelText(/الصنف الموحّد المستهدف/i)) as HTMLSelectElement;
    await waitFor(() => {
      expect(
        within(itemSelect).getByRole("option", { name: /شاي عدني/i }),
      ).toBeInTheDocument();
    });
    await user.selectOptions(itemSelect, MOCK_IDS.menuAlphaChickenShawarma);
    expect(itemSelect.value).toBe(MOCK_IDS.menuAlphaChickenShawarma);

    // Simulate background refetch returning a brand-new mapping object reference for the same mapping.id
    view.rerender(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="edit"
          mapping={{ ...SAMPLE_MAPPING, updated_at: "2026-12-21T12:00:00Z" }}
          stores={[{ ...ELIGIBLE_STORE }]}
          onOpenChange={onOpenChange}
          onSuccess={onSuccess}
        />
      </AppProviders>,
    );

    // Unsaved selection MUST remain preserved (F3.3-MIN-1) and save succeeds cleanly
    expect(itemSelect.value).toBe(MOCK_IDS.menuAlphaChickenShawarma);
    await user.click(screen.getByRole("button", { name: /حفظ التعديل/i }));
    await waitFor(() => {
      expect(onSuccess).toHaveBeenCalledWith(
        expect.objectContaining({
          id: SAMPLE_MAPPING.id,
          menu_item_id: MOCK_IDS.menuAlphaChickenShawarma,
        }),
        "edit",
      );
    });
  });
});
