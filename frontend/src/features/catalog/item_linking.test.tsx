import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/api_error";
import type { UnlinkedOrderItemDTO } from "@/api/api_types";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { suggest_item_code } from "@/features/catalog/item_links";
import { parse_price_input } from "@/features/catalog/price_input";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";
import { price_the_menu } from "@/test/menu_pricing";

function open(path: string, role: "RESTAURANT_ADMIN" | "BRANCH_SUPERVISOR" = "RESTAURANT_ADMIN") {
  const client = new MockApiClient({
    initialUser: {
      id: MOCK_IDS.userAlphaAdmin,
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "مطعم ريدان للتراث والمندي",
      email: "admin@ordura.example",
      full_name: "طارق باوزير",
      role,
      is_active: true,
      assigned_branch_ids: role === "BRANCH_SUPERVISOR" ? [MOCK_IDS.branchAlpha01] : [],
    },
  });
  price_the_menu(client);
  const show = () =>
    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={client}
      >
        <RouterProvider router={createMemoryRouter(create_app_routes(), { initialEntries: [path] })} />
      </AppProviders>,
    );
  return { client, show };
}

async function sold_row(client: MockApiClient): Promise<UnlinkedOrderItemDTO> {
  const store = (await client.list_catalog_stores({})).find((s) => s.is_active && s.branch_is_active)!;
  return {
    branch_id: store.branch_id,
    branch_name: store.branch_name,
    integration_id: store.integration_id,
    source_code: store.source_code,
    partner_name: store.source_name,
    external_store_id: store.external_store_id,
    external_item_id: "W-501",
    item_name: "سلتة بلدي",
    unit_price: "1800.000",
    orders_count: 3,
    quantity: 4,
    last_ordered_at: "2026-12-30T10:00:00Z",
    suggested_menu_item_id: null,
  };
}

describe("linking dishes to delivery apps", () => {
  it("links a dish an app sold without anybody typing its number", async () => {
    const user = userEvent.setup();
    const { client, show } = open("/catalog/mappings");
    const row = await sold_row(client);
    vi.spyOn(client, "list_unlinked_order_items").mockResolvedValue([row]);
    const create = vi.spyOn(client, "create_partner_mapping");
    show();

    const section = await screen.findByRole("region", { name: /أصناف وصلت في طلباتك/ });
    await user.selectOptions(within(section).getByRole("combobox"), MOCK_IDS.menuAlphaClassicBurger);
    await user.click(within(section).getByRole("button", { name: "اربط" }));

    expect(await screen.findByText(/رُبط «سلتة بلدي»/)).toBeInTheDocument();
    expect(create).toHaveBeenCalledWith(
      expect.objectContaining({
        external_item_id: "W-501",
        external_store_id: row.external_store_id,
        menu_item_id: MOCK_IDS.menuAlphaClassicBurger,
        match_method: "EXTERNAL_ID",
      }),
    );
  });

  it("adds a dish an app sold to the menu with its name, price and number there", async () => {
    const user = userEvent.setup();
    const { client, show } = open("/catalog/mappings");
    const row = await sold_row(client);
    vi.spyOn(client, "list_unlinked_order_items").mockResolvedValue([row]);
    const link = vi.spyOn(client, "create_partner_mapping");
    const price = vi.mocked(client.update_item_pricing);
    show();

    await user.click(await screen.findByRole("button", { name: "صنف جديد" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText(/اسم الصنف بالعربية/)).toHaveValue("سلتة بلدي");
    expect(within(dialog).getByLabelText("السعر بالريال")).toHaveValue("1800");
    await user.click(within(dialog).getByRole("button", { name: "حفظ الصنف" }));

    expect(await screen.findByText(/أُضيف «سلتة بلدي» إلى قائمتك/)).toBeInTheDocument();
    const numbers = link.mock.calls.map(([body]) => [body.integration_id === row.integration_id, body.external_item_id]);
    expect(numbers.filter(([same]) => same).every(([, number]) => number === "W-501")).toBe(true);
    expect(numbers.filter(([same]) => !same).every(([, number]) => /^ITEM-/.test(String(number)))).toBe(true);
    // The price goes last: saving it is what sends the dish to the apps it is linked to.
    expect(price.mock.invocationCallOrder[0]).toBeGreaterThan(Math.max(...link.mock.invocationCallOrder));
    expect(price.mock.calls[0]?.[1]).toEqual({ base_price: "1800" });
  });

  it("creates an item in one step, and says what is left when linking fails", async () => {
    const user = userEvent.setup();
    const { client, show } = open("/catalog/items");
    vi.spyOn(client, "create_partner_mapping").mockRejectedValue(
      new ApiError({ status: 500, code: "HTTP_ERROR", endpoint: "/api/v1/catalog/mappings" }),
    );
    show();
    await user.click(await screen.findByRole("button", { name: /إضافة صنف جديد/ }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(/اسم الصنف بالعربية/), "شاي عدني");
    expect(within(dialog).queryByRole("checkbox")).not.toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("السعر بالريال"), "٣٠٠");
    expect((await within(dialog).findAllByRole("checkbox")).length).toBeGreaterThan(0);
    await user.click(within(dialog).getByRole("button", { name: "حفظ الصنف" }));

    expect(await screen.findByText(/تم إنشاء الصنف «شاي عدني» بنجاح/)).toBeInTheDocument();
    expect(screen.getAllByText(/لم يُربط في/).length).toBe(1);
  });

  it("shows a supervisor the links without buttons to change them", async () => {
    const { show } = open("/catalog/mappings", "BRANCH_SUPERVISOR");
    show();
    await screen.findByRole("rowheader", { name: "برمة لحم بلدي" });
    await waitFor(() => expect(screen.queryByRole("button", { name: /^اربط/ })).not.toBeInTheDocument());
  });

  it("reads prices with Arabic digits and refuses what is not a price", () => {
    expect(["1500", " ١٬٥٠٠ ", "1,500", "12.5"].map(parse_price_input)).toEqual(["1500", "1500", "1500", "12.5"]);
    expect(["", "0", "-5", "abc", "1,5", "1.2345"].map(parse_price_input)).toEqual([null, null, null, null, null, null]);
  });

  it("makes a code from the English name when there is one", () => {
    expect(suggest_item_code("Lamb Zurbian", () => 0)).toBe("LAMB-ZURBIAN-0000");
    expect(suggest_item_code("", () => 0.5)).toMatch(/^ITEM-[0-9A-Z]{4}$/);
  });
});
