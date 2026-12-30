import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { CurrentUserResponse, OrderSummaryDTO } from "@/api/api_types";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { OrdersCardGrid } from "@/features/orders/orders_card_grid";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";

const CONNECTED_SANAA_ADMIN: CurrentUserResponse = {
  id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaa001",
  email: "shaibani.admin@ordura.example",
  full_name: "مدير الشيباني جولدن",
  role: "RESTAURANT_ADMIN",
  tenant_id: "1d52a8c4-babb-4448-9b08-e3809e6d7d3b",
  tenant_name: "الشيباني جولدن",
  is_active: true,
  assigned_branch_ids: [],
};

const SIM_ORDER: OrderSummaryDTO = {
  id: "bbbbbbbb-bbbb-5bbb-8bbb-bbbbbbbbb001",
  external_order_id: "SIM-SAN-01-20261228-001",
  source_id: "cccccccc-cccc-4ccc-8ccc-ccccccccc001",
  source_code: "mock_partner_a",
  source_name: "وصّلي",
  branch_id: "17a07cc0-2bf1-4758-bf68-e5912b2a8958",
  branch_code: "SANAA-01",
  branch_name: "سعوان",
  status: "DELIVERED",
  placed_at: "2026-12-28T10:00:00Z",
  status_event_time: "2026-12-28T10:35:00Z",
  updated_at: "2026-12-28T10:35:00Z",
  currency: "YER",
  total_amount: "2950.000",
  delivery_fee: "550.000",
  items_count: 2,
  has_quality_warning: false,
  status_conflict: false,
};

describe("Training history UI consistency in Orders", () => {
  it("preserves source=connected when typing in search box", async () => {
    const user = userEvent.setup();
    const mockClient = new MockApiClient({ initialUser: CONNECTED_SANAA_ADMIN });
    const listSpy = vi.spyOn(mockClient, "list_orders").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 20,
      total_pages: 0,
    });
    vi.spyOn(mockClient, "list_branches").mockResolvedValue([]);
    vi.spyOn(mockClient, "list_active_integrations").mockResolvedValue([]);

    const router = createMemoryRouter(create_app_routes(), {
      initialEntries: ["/orders?source=connected"],
    });
    render(
      <AppProviders
        env={{ dataMode: "live", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <RouterProvider router={router} />
      </AppProviders>,
    );

    const checkbox = await screen.findByRole("checkbox", { name: /عرض الطلبات المتصلة فقط/i });
    expect(checkbox).toBeChecked();

    const searchBox = screen.getByLabelText(/بحث برقم الطلب/i);
    await user.type(searchBox, "WSL-99");

    await waitFor(() => {
      expect(listSpy).toHaveBeenCalledWith(
        expect.objectContaining({ search: "WSL-99" }),
        expect.anything(),
      );
    });
    expect(router.state.location.search).toContain("source=connected");
    expect(checkbox).toBeChecked();
    for (const [query] of listSpy.mock.calls) {
      expect(query?.include_training).toBeUndefined();
    }
  });

  it("renders SIM order IDs cleanly without a training prefix in OrdersCardGrid", () => {
    const router = createMemoryRouter(
      [{ path: "/", element: <OrdersCardGrid orders={[SIM_ORDER]} returnSearch="" /> }],
      { initialEntries: ["/"] },
    );
    render(<RouterProvider router={router} />);
    expect(screen.getByText("SAN-01-20261228-001")).toBeInTheDocument();
    expect(screen.queryByText(/SIM-/)).not.toBeInTheDocument();
  });
});
