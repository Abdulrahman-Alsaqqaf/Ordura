import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { MenuItemPricingDetailDTO } from "@/api/catalog_s5_types";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

function render_cashier_with(client: MockApiClient) {
  const queryClient = create_query_client();
  const router = createMemoryRouter(create_app_routes(), {
    initialEntries: ["/cashier"],
  });
  return render(
    <AppProviders
      env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
      queryClient={queryClient}
      apiClient={client}
    >
      <RouterProvider router={router} />
    </AppProviders>,
  );
}

function make_cashier_user_client() {
  return new MockApiClient({
    initialUser: {
      id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "مطعم القلعة",
      email: "cashier@ordura.example",
      full_name: "كاشير تجريبي",
      role: "CASHIER",
      is_active: true,
      assigned_branch_ids: [MOCK_IDS.branchAlpha01],
    },
  });
}

function make_pricing_items(): MenuItemPricingDetailDTO[] {
  return [
    {
      id: "item-1",
      internal_sku: "CHICKEN-ZURBIAN",
      canonical_name_ar: "نصف زربيان دجاج",
      canonical_name_en: null,
      description_ar: null,
      description_en: null,
      category: "الأرز",
      category_id: null,
      base_price: "2200.000",
      currency: "YER",
      is_active: true,
      is_available: true,
      catalog_version: 2,
      partner_prices: [
        {
          id: "pp-1",
          menu_item_id: "item-1",
          integration_id: "int-a",
          source_code: "mock_partner_a",
          source_name: "وصّلي",
          is_mapped: true,
          override_price: null,
          effective_price: "2200.000",
          currency: "YER",
          is_override_locked: false,
          is_available: true,
          sync_status: "SYNCED",
          last_applied_base_version: 2,
          partner_confirmed_version: 2,
          updated_at: "2026-12-29T10:00:00Z",
        },
        {
          id: "pp-2",
          menu_item_id: "item-1",
          integration_id: "int-b",
          source_code: "mock_partner_b",
          source_name: "لقمة",
          is_mapped: true,
          override_price: null,
          effective_price: "2200.000",
          currency: "YER",
          is_override_locked: false,
          is_available: true,
          sync_status: "FAILED",
          last_applied_base_version: 1,
          last_error_message: "Timeout",
          updated_at: "2026-12-29T10:00:00Z",
        },
      ],
      updated_at: "2026-12-29T10:00:00Z",
    },
    {
      id: "item-archived",
      internal_sku: "OLD-ITEM",
      canonical_name_ar: "صنف مؤرشف",
      canonical_name_en: null,
      description_ar: null,
      description_en: null,
      category: "الأرز",
      category_id: null,
      base_price: "900.000",
      currency: "YER",
      is_active: false,
      is_available: false,
      catalog_version: 1,
      partner_prices: [],
      updated_at: "2026-12-29T10:00:00Z",
    },
  ];
}

describe("CashierAvailabilityDrawer (quick out-of-stock inside /cashier)", () => {
  it("hides quick availability button when backend omits catalog.manage_inventory", async () => {
    const client = make_cashier_user_client();
    vi.spyOn(client, "get_my_permissions").mockResolvedValue({
      user_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      role: "CASHIER",
      branch_id: null,
      effective_permissions: ["orders.read", "orders.accept"],
      overrides: [],
    });
    const listPricingSpy = vi.spyOn(client, "list_items_pricing");

    render_cashier_with(client);
    await screen.findByText(/طلبات شركات التوصيل فقط/);
    await waitFor(() => {
      expect(client.get_my_permissions).toHaveBeenCalled();
    });

    expect(screen.queryByRole("button", { name: "إيقاف سريع للأصناف" })).not.toBeInTheDocument();
    expect(listPricingSpy).not.toHaveBeenCalled();
  });

  it("opens drawer for authorized cashier, toggles out-of-stock, shows partner sync states, and allows resync on FAILED partner", async () => {
    const user = userEvent.setup();
    const client = make_cashier_user_client();
    vi.spyOn(client, "get_my_permissions").mockResolvedValue({
      user_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      role: "CASHIER",
      branch_id: null,
      effective_permissions: ["orders.read", "catalog.manage_inventory"],
      overrides: [],
    });
    vi.spyOn(client, "list_items_pricing").mockResolvedValue(make_pricing_items());
    vi.spyOn(client, "list_sync_states").mockResolvedValue([]);
    const toggleSpy = vi.spyOn(client, "toggle_item_availability").mockResolvedValue({
      ...make_pricing_items()[0]!,
      is_available: false,
    });
    const resyncSpy = vi.spyOn(client, "resync_menu_item").mockResolvedValue({
      menu_item_id: "item-1",
      enqueued_count: 1,
      unmapped_count: 0,
      events: [],
    });

    render_cashier_with(client);

    const openBtn = await screen.findByRole("button", { name: "إيقاف سريع للأصناف" });
    await user.click(openBtn);

    const dialog = await screen.findByRole("dialog", { name: /إدارة التوفر السريع للأصناف/ });
    const card = await within(dialog).findByTestId("cashier-stock-item-CHICKEN-ZURBIAN");

    // Archived items must NEVER appear in the quick cashier toggle drawer.
    expect(within(dialog).queryByText("صنف مؤرشف")).not.toBeInTheDocument();

    // Per-partner sync confirmation badges are visible.
    expect(within(card).getByText("وصّلي:")).toBeInTheDocument();
    expect(within(card).getByText("متزامن (مؤكد)")).toBeInTheDocument();
    expect(within(card).getByText("لقمة:")).toBeInTheDocument();
    expect(within(card).getByText("بحاجة لإعادة محاولة")).toBeInTheDocument();

    // Manual resync targets ONLY the failed integration (int-b).
    await user.click(within(card).getByRole("button", { name: "إعادة مزامنة" }));
    await waitFor(() => {
      expect(resyncSpy).toHaveBeenCalledWith("item-1", { integration_ids: ["int-b"] });
    });

    // Quick out-of-stock toggle calls Backend availability endpoint.
    await user.click(within(card).getByRole("button", { name: "إيقاف (نفاد)" }));
    await waitFor(() => {
      expect(toggleSpy).toHaveBeenCalledWith("item-1", {
        is_available: false,
        reason: "نفاد مؤقت من الكاشير",
      });
    });
  });
});
