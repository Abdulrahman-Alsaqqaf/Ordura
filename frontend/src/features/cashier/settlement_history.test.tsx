import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import type { PartnerSettlementCyclesDTO } from "@/api/api_types";
import { AppProviders } from "@/app/app_providers";
import { summarize_lines_ar } from "@/features/cashier/order_ops_constants";
import { SettlementHistory } from "@/features/cashier/settlement_history";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";

const cycle = (day: number, is_paid: boolean) => ({
  starts_on: `2026-12-${String(day - 6).padStart(2, "0")}`,
  ends_on: `2026-12-${String(day).padStart(2, "0")}`,
  orders_count: 3,
  gross_amount: "10000.000",
  commission_amount: "1500.000",
  net_amount: "8500.000",
  is_paid,
});

it("separates the open cycle from what the restaurant already received", async () => {
  const client = new MockApiClient();
  const partner = {
    integration_id: "11111111-1111-4111-8111-111111111111",
    source_code: "mock_partner_a",
    source_name: "وصّلي",
    rate: "15.00",
    cycles: [cycle(31, false), cycle(28, true), cycle(21, true), cycle(14, true), cycle(7, true)],
  } as unknown as PartnerSettlementCyclesDTO;
  Object.assign(client, { list_settlement_history: vi.fn().mockResolvedValue([partner]) });
  render(
    <AppProviders
      env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
      queryClient={create_query_client()}
      apiClient={client}
    >
      <SettlementHistory scope="t" terms="1" />
    </AppProviders>,
  );

  expect(await screen.findByText("ينتظر السداد بعد 31 ديسمبر")).toBeInTheDocument();
  expect(screen.getByText(/استلمه المطعم خلال 4 دورات/).nextElementSibling).toHaveTextContent("34,000");
  const table = screen.getByRole("table");
  expect(within(table).getAllByRole("row")).toHaveLength(5);
  await userEvent.click(screen.getByRole("button", { name: "عرض كل الدورات" }));
  expect(within(table).getAllByRole("row")).toHaveLength(6);
});

it("shortens the items of a queue order without hiding how many are left", () => {
  const line = (item_name: string, quantity = 1) => ({ item_name, quantity });
  expect(summarize_lines_ar([line("مندي", 2), line("شاي")])).toBe("2× مندي، 1× شاي");
  expect(summarize_lines_ar([line("مندي"), line("شاي"), line("سلتة")])).toBe("1× مندي، 1× شاي، وصنف آخر");
});
