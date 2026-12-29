import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/api_error";
import type { SettlementDetailDTO } from "@/api/settlement_types";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import {
  due_label, receivables,
  build_settlement_statement_html,
  compute_preview_due_and_diff,
} from "@/features/cashier/settlement_constants";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

function make_admin_client() {
  return new MockApiClient({
    initialUser: {
      id: MOCK_IDS.userAlphaAdmin,
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "مطعم ريدان للتراث والمندي",
      email: "admin@ordura.example",
      full_name: "مدير المطعم",
      role: "RESTAURANT_ADMIN",
      is_active: true,
      assigned_branch_ids: [],
    },
  });
}

function make_readonly_supervisor_client() {
  return new MockApiClient({
    initialUser: {
      id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "مطعم ريدان للتراث والمندي",
      email: "sup@ordura.example",
      full_name: "مشرف فرع",
      role: "BRANCH_SUPERVISOR",
      is_active: true,
      assigned_branch_ids: [MOCK_IDS.branchAlpha01],
    },
  });
}

function render_settlements(mockClient = make_admin_client()) {
  const queryClient = create_query_client();
  const router = createMemoryRouter(create_app_routes(), {
    initialEntries: ["/cashier/settlements"],
  });
  return {
    mockClient,
    ...render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <RouterProvider router={router} />
      </AppProviders>,
    ),
  };
}

function make_sample_settlement(overrides: Partial<SettlementDetailDTO> = {}): SettlementDetailDTO {
  return {
    id: "11111111-1111-4111-8111-999999999901",
    branch_id: MOCK_IDS.branchAlpha01,
    source_id: MOCK_IDS.partnerA,
    integration_id: MOCK_IDS.integrationAlphaA,
    currency: "SAR",
    period_type: "BIWEEKLY_15D",
    period_start: "2026-12-01T00:00:00Z",
    period_end: "2026-12-16T00:00:00Z",
    status: "DRAFT",
    orders_count: 2,
    gross_sales_amount: "100.000",
    partner_deductions_amount: "10.000",
    manual_adjustment_amount: "0.000",
    due_amount: "90.000",
    paid_amount: "0.000",
    remaining_amount: "90.000",
    difference_amount: "-10.000",
    notes: null,
    version: 1,
    created_by_user_id: MOCK_IDS.userAlphaAdmin,
    approved_by_user_id: null,
    approved_at: null,
    settled_at: null,
    cancelled_at: null,
    cancel_reason: null,
    created_at: "2026-12-26T08:00:00Z",
    updated_at: "2026-12-26T08:00:00Z",
    orders: [
      {
        id: "o-1",
        order_id: MOCK_IDS.orderAlphaDelivered,
        order_external_id: "STL-ORD-01",
        order_total_amount: "60.000",
        currency: "SAR",
        handed_to_courier_at: "2026-12-10T10:00:00Z",
        is_active: true,
      },
      {
        id: "o-2",
        order_id: MOCK_IDS.orderAlphaNew,
        order_external_id: "STL-ORD-02",
        order_total_amount: "40.000",
        currency: "SAR",
        handed_to_courier_at: "2026-12-11T10:00:00Z",
        is_active: true,
      },
    ],
    payments: [],
    audit_events: [
      {
        id: "ev-1",
        event_type: "SETTLEMENT_CREATED",
        from_status: null,
        to_status: "DRAFT",
        amount: "90.000",
        actor_user_id: MOCK_IDS.userAlphaAdmin,
        reason: null,
        version_after: 1,
        occurred_at: "2026-12-26T08:00:00Z",
      },
    ],
    ...overrides,
  };
}

describe("ORDURA S4 — Settlements UI", () => {
  it("computes exact decimal due & difference values without floating-point drift", () => {
    expect(compute_preview_due_and_diff("30.305", "2.305", "1.000")).toEqual({
      valid: true,
      dueStr: "29.000",
      diffStr: "-1.305",
    });
    expect(compute_preview_due_and_diff("10.000", "20.000", "0.000").valid).toBe(false);
    expect(compute_preview_due_and_diff("10.1234", "0", "0").valid).toBe(false);
  });

  it("executes approve, partial payment, overpayment block, and full settlement lifecycle", async () => {
    const user = userEvent.setup();
    const client = make_admin_client();
    let state = make_sample_settlement();

    vi.spyOn(client, "list_settlements").mockImplementation(async () => ({
      items: [state],
      total: 1,
      page: 1,
      page_size: 20,
      total_pages: 1,
    }));
    vi.spyOn(client, "get_settlement_detail").mockImplementation(async () => state);
    vi.spyOn(client, "approve_settlement").mockImplementation(async () => {
      state = { ...state, status: "APPROVED", version: 2 };
      return { settlement: state, idempotent_replay: false, metadata: {} };
    });
    const paySpy = vi
      .spyOn(client, "record_settlement_payment")
      .mockImplementation(async (_id, payload) => {
        if (payload.amount === "40.000") {
          state = {
            ...state,
            status: "PARTIALLY_PAID",
            paid_amount: "40.000",
            remaining_amount: "50.000",
            version: 3,
          };
        } else {
          state = {
            ...state,
            status: "SETTLED",
            paid_amount: "90.000",
            remaining_amount: "0.000",
            version: 4,
          };
        }
        return { settlement: state, idempotent_replay: false, metadata: {} };
      });

    render_settlements(client);
    const panel = await screen.findByRole(
      "complementary",
      { name: /تفاصيل كشف التسوية/i },
      { timeout: 5000 },
    );

    await user.click(await within(panel).findByRole("button", { name: /اعتماد التسوية/i }));
    await waitFor(() => {
      expect(within(panel).getByRole("button", { name: /تسجيل دفعة/i })).toBeInTheDocument();
    });

    // Overpayment blocked client-side
    await user.click(within(panel).getByRole("button", { name: /تسجيل دفعة/i }));
    const dialog = await screen.findByRole("dialog");
    const amtInput = within(dialog).getByLabelText(/مبلغ الدفعة/i);
    await user.clear(amtInput);
    await user.type(amtInput, "95.000");
    await user.click(within(dialog).getByRole("button", { name: /تأكيد تسجيل الدفعة/i }));
    expect(await within(dialog).findByText(/الدفع الزائد غير مسموح/i)).toBeInTheDocument();
    expect(paySpy).not.toHaveBeenCalled();

    // Partial payment
    await user.clear(amtInput);
    await user.type(amtInput, "40.000");
    await user.click(within(dialog).getByRole("button", { name: /تأكيد تسجيل الدفعة/i }));
    expect(await within(panel).findByText(/^مسدّدة جزئياً$/)).toBeInTheDocument();
    expect(within(panel).getByText(/50\.000/)).toBeInTheDocument();

    // Final remaining payment
    await user.click(within(panel).getByRole("button", { name: /تسجيل دفعة/i }));
    const dialog2 = await screen.findByRole("dialog");
    const balanceInput = within(dialog2).getByLabelText(/مبلغ الدفعة/i);
    expect(balanceInput).toHaveValue("");
    await user.type(balanceInput, "50.000");
    await user.click(within(dialog2).getByRole("button", { name: /تأكيد تسجيل الدفعة/i }));
    expect(await within(panel).findByText(/^مسوّاة بالكامل$/)).toBeInTheDocument();
    expect(within(panel).getByText(/^0\.000\s/)).toBeInTheDocument();
  });

  it("handles 403 denied cleanly and hides create/approve/pay actions for unauthorized users", async () => {
    const supClient = make_readonly_supervisor_client();
    vi.spyOn(supClient, "list_settlements").mockRejectedValue(
      new ApiError({ status: 403, code: "FORBIDDEN", endpoint: "/api/v1/settlements" }),
    );
    render_settlements(supClient);
    expect(
      await screen.findByText(/لا تملك صلاحية عرض التسويات المالية/i, undefined, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /إنشاء تسوية جديدة/i })).not.toBeInTheDocument();
  });

  it("escapes XSS cleanly in printable PDF settlement statement HTML", () => {
    const html = build_settlement_statement_html(
      make_sample_settlement({
        orders: [
          {
            id: "o-x",
            order_id: MOCK_IDS.orderAlphaDelivered,
            order_external_id: "<script>alert('xss')</script>",
            order_total_amount: "100.000",
            currency: "SAR",
            handed_to_courier_at: "2026-12-10T10:00:00Z",
            is_active: true,
          },
        ],
      }),
      { branchName: "<b>Branch</b>", partnerName: "Partner A" },
    );
    expect(html).not.toContain("<script>");
    expect(html).toContain("&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;");
    expect(html).toContain("&lt;b&gt;Branch&lt;/b&gt;");
  });
});

it("keeps approved balances separate and ages them at midnight in Yemen", () => {
  const period_end = "2027-01-01T00:00:00+03:00";
  const row = make_sample_settlement({ status: "PARTIALLY_PAID", period_end,
    paid_amount: "12.001", remaining_amount: "5.009" });
  const groups = receivables([row, {...row, status: "CANCELLED"}, {...row, status: "DRAFT"},
    {...row, integration_id: "other"}, {...row, currency: "USD"}]);
  expect(groups).toHaveLength(3);
  expect(groups[0]).toMatchObject({paid: 12001n, remaining: 5009n, next: period_end});
  expect(due_label(period_end, Date.parse(period_end)-1)).toContain("2026-12-31 · اليوم");
  expect(due_label(period_end, Date.parse(period_end))).toContain("متأخر منذ 1 يوم");
});

it("saves commission and billing day for only the selected integration", async () => {
  const user = userEvent.setup();
  const client = make_admin_client();
  const [channel] = await client.list_active_integrations();
  const save = vi.fn(async (input: import("@/api/settlement_types").AgreementInput) =>
    ({ ...input, version: 1, period_start: "2026-11-01T00:00:00Z", period_end: "2026-11-16T00:00:00+03:00" }));
  Object.assign(client, { list_agreements: async () => [], save_agreement: save });
  render_settlements(client);
  await user.click(await screen.findByText("إعداد العمولة ومواعيد السداد"));
  const form = within(await screen.findByRole("form", { name: channel!.source_name }));
  await user.type(form.getByRole("textbox"), "12.50");
  await user.selectOptions(form.getByRole("combobox"), "0");
  await user.click(form.getByRole("checkbox"));
  await user.click(form.getByRole("button", {name: /حفظ اتفاق/}));
  await waitFor(() => expect(save).toHaveBeenCalledWith({
    integration_id: channel!.integration_id, rate: "12.50", day: 0, enabled: true, version: 0,
  }));
});
