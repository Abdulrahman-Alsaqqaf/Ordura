import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/api_error";
import type { OrderOperationsStateDTO } from "@/api/order_ops_types";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { build_receipt_html } from "@/features/cashier/cashier_print_receipt";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

function make_alpha_admin_client() {
  return new MockApiClient({
    initialUser: {
      id: MOCK_IDS.userAlphaAdmin,
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "مطعم ريدان للتراث والمندي",
      email: "dev.admin@ordura.example",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      is_active: true,
      assigned_branch_ids: [],
    },
  });
}

function make_supervisor_client() {
  return new MockApiClient({
    initialUser: {
      id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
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

function render_cashier(initialPath = "/cashier", mockClient = make_alpha_admin_client()) {
  const queryClient = create_query_client();
  const router = createMemoryRouter(create_app_routes(), {
    initialEntries: [initialPath],
  });
  return {
    mockClient,
    router,
    queryClient,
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

function make_ops_item(overrides: Partial<OrderOperationsStateDTO> = {}): OrderOperationsStateDTO {
  return {
    order_id: MOCK_IDS.orderAlphaDelivered,
    external_order_id: "MPA-2026-9001",
    branch_id: MOCK_IDS.branchAlpha01,
    operational_status: "PENDING_RESTAURANT",
    version: 1,
    accept_deadline_at: new Date(Date.now() + 240_000).toISOString(),
    is_acceptance_overdue: false,
    overdue_seconds: 0,
    accepted_at: null,
    preparing_started_at: null,
    ready_at: null,
    handed_to_courier_at: null,
    rejected_at: null,
    cancelled_exception_at: null,
    reason: null,
    last_actor_user_id: null,
    updated_at: new Date().toISOString(),
    ...overrides,
  };
}

describe("ORDURA Cashier — S3 Operational Console", () => {
  it("renders operational queue without DELIVERED, supports keyboard nav, receipt items, and precision toggle", async () => {
    const user = userEvent.setup();
    render_cashier("/cashier");

    expect(
      await screen.findByText(/طلبات شركات التوصيل فقط — منفصل تماماً عن نظام نقاط البيع/i),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /طي القائمة الجانبية/i })).not.toBeInTheDocument();

    // Status filter must strictly exclude DELIVERED
    const statusSelect = await screen.findByRole(
      "combobox",
      { name: /تصفية حسب الحالة التشغيلية/i },
      { timeout: 5000 },
    );
    expect(within(statusSelect).queryByRole("option", { name: /تم التوصيل/i })).not.toBeInTheDocument();
    expect(within(statusSelect).getByRole("option", { name: /تم التسليم للمندوب/i })).toBeInTheDocument();

    const grid = await screen.findByRole("grid", { name: /جدول طلبات الكاشير التشغيلية/i });
    const rows = within(grid).getAllByRole("row").slice(1);
    expect(rows.length).toBeGreaterThanOrEqual(2);

    rows[0]!.focus();
    await user.keyboard("{ArrowDown}");
    await waitFor(() => {
      expect(rows[1]).toHaveAttribute("aria-selected", "true");
      expect(rows[1]).toHaveFocus();
    });
    await user.keyboard("{Home}");
    await waitFor(() => {
      expect(rows[0]).toHaveAttribute("aria-selected", "true");
      expect(rows[0]).toHaveFocus();
    });

    const precisionBtn = screen.getByRole("button", { name: /3 خانات/i });
    await user.click(precisionBtn);
    expect(precisionBtn).toHaveAttribute("aria-pressed", "true");
  });

  it("executes full operational lifecycle PENDING -> ACCEPTED -> PREPARING -> READY -> HANDED_TO_COURIER", async () => {
    const user = userEvent.setup();
    const client = make_alpha_admin_client();
    const opsItem = make_ops_item({ order_id: MOCK_IDS.orderAlphaNew, external_order_id: "OPS-FULL-01" });

    let currentState: OrderOperationsStateDTO = { ...opsItem };
    vi.spyOn(client, "list_order_ops_queue").mockImplementation(async () => ({
      items: [currentState],
      total: 1,
      page: 1,
      page_size: 20,
      total_pages: 1,
    }));
    vi.spyOn(client, "get_order_ops_detail").mockImplementation(async () => ({
      ...currentState,
      events: [
        {
          id: "ev-1",
          order_id: currentState.order_id,
          branch_id: currentState.branch_id,
          from_status: null,
          to_status: "PENDING_RESTAURANT",
          actor_user_id: null,
          reason: null,
          version_after: 1,
          occurred_at: currentState.updated_at,
        },
      ],
    }));
    const txSpy = vi.spyOn(client, "transition_order_ops").mockImplementation(async (_id, payload) => {
      currentState = {
        ...currentState,
        operational_status: payload.target_status,
        version: currentState.version + 1,
      };
      return {
        state: currentState,
        event: {
          id: `ev-${currentState.version}`,
          order_id: currentState.order_id,
          branch_id: currentState.branch_id,
          from_status: null,
          to_status: payload.target_status,
          actor_user_id: MOCK_IDS.userAlphaAdmin,
          reason: payload.reason ?? null,
          version_after: currentState.version,
          occurred_at: new Date().toISOString(),
        },
        idempotent_replay: false,
        metadata: {},
      };
    });

    render_cashier("/cashier", client);
    const panel = await screen.findByRole(
      "complementary",
      { name: /تفاصيل وعمليات طلب الكاشير/i },
      { timeout: 5000 },
    );

    for (const [btnLabel, expectedStatus] of [
      [/قبول الطلب/i, "ACCEPTED"],
      [/بدء التجهيز/i, "PREPARING"],
      [/جاهز للاستلام/i, "READY_FOR_PICKUP"],
      [/تسليم للمندوب/i, "HANDED_TO_COURIER"],
    ] as const) {
      await user.click(await within(panel).findByRole("button", { name: btnLabel }));
      await waitFor(() => {
        expect(txSpy).toHaveBeenCalledWith(
          opsItem.order_id,
          expect.objectContaining({
            target_status: expectedStatus,
            idempotency_key: expect.stringMatching(/^cashier-/),
          }),
        );
      });
    }

    expect(
      await within(panel).findByText(/هذا الطلب في حالة نهائية \(تم التسليم للمندوب\)/i),
    ).toBeInTheDocument();
  });

  it("enforces Backend dynamic permissions strictly (read-only supervisor sees no action buttons)", async () => {
    const supClient = make_supervisor_client();
    const opsItem = make_ops_item({ order_id: MOCK_IDS.orderAlphaNew, external_order_id: "OPS-PERM-01" });
    vi.spyOn(supClient, "list_order_ops_queue").mockResolvedValue({
      items: [opsItem],
      total: 1,
      page: 1,
      page_size: 20,
      total_pages: 1,
    });
    vi.spyOn(supClient, "get_order_ops_detail").mockResolvedValue({
      ...opsItem,
      events: [],
    });

    render_cashier("/cashier", supClient);
    expect(await screen.findByText(/صلاحياتك الحالية: عرض فقط/i)).toBeInTheDocument();
    const panel = screen.getByRole("complementary", { name: /تفاصيل وعمليات طلب الكاشير/i });
    expect(await within(panel).findByText(/لا تملك صلاحية تنفيذ الإجراءات التالية/i)).toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: /قبول الطلب/i })).not.toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: /رفض الطلب/i })).not.toBeInTheDocument();
  });

  it("requires non-empty rejection reason client-side and surfaces 422 errors from server", async () => {
    const user = userEvent.setup();
    const client = make_alpha_admin_client();
    const opsItem = make_ops_item({ order_id: MOCK_IDS.orderAlphaNew, external_order_id: "OPS-REJ-01" });
    vi.spyOn(client, "list_order_ops_queue").mockResolvedValue({
      items: [opsItem],
      total: 1,
      page: 1,
      page_size: 20,
      total_pages: 1,
    });
    vi.spyOn(client, "get_order_ops_detail").mockResolvedValue({ ...opsItem, events: [] });
    const txSpy = vi.spyOn(client, "transition_order_ops").mockRejectedValueOnce(
      new ApiError({
        status: 422,
        code: "VALIDATION_ERROR",
        endpoint: "/api/v1/order-ops/transitions",
        detail: "Reason is required",
      }),
    );

    render_cashier("/cashier", client);
    const panel = await screen.findByRole(
      "complementary",
      { name: /تفاصيل وعمليات طلب الكاشير/i },
      { timeout: 5000 },
    );
    await user.click(await within(panel).findByRole("button", { name: /رفض الطلب/i }));

    const dialog = await screen.findByRole("dialog");
    // Empty submit blocked client-side
    await user.click(within(dialog).getByRole("button", { name: /تأكيد رفض الطلب/i }));
    expect(await within(dialog).findByText(/يجب إدخال سبب واضح/i)).toBeInTheDocument();
    expect(txSpy).not.toHaveBeenCalled();

    // Valid text hits API -> server 422 surfaced cleanly
    await user.type(within(dialog).getByLabelText(/السبب/i), "نفاد الصنف");
    await user.click(within(dialog).getByRole("button", { name: /تأكيد رفض الطلب/i }));
    expect(
      (await within(dialog).findAllByText(/البيانات غير مكتملة/i)).length,
    ).toBeGreaterThanOrEqual(1);
    expect(txSpy).toHaveBeenCalledTimes(1);
  });

  it("handles 403 and 409 version conflict clearly and prevents duplicate submission while in flight", async () => {
    const user = userEvent.setup();
    const client = make_alpha_admin_client();
    const opsItem = make_ops_item({ order_id: MOCK_IDS.orderAlphaNew, external_order_id: "OPS-ERR-01" });
    vi.spyOn(client, "list_order_ops_queue").mockResolvedValue({
      items: [opsItem],
      total: 1,
      page: 1,
      page_size: 20,
      total_pages: 1,
    });
    vi.spyOn(client, "get_order_ops_detail").mockResolvedValue({ ...opsItem, events: [] });

    let rejectInFlight!: (err: Error) => void;
    const txSpy = vi.spyOn(client, "transition_order_ops").mockImplementationOnce(
      () =>
        new Promise((_resolve, reject) => {
          rejectInFlight = reject;
        }),
    );

    render_cashier("/cashier", client);
    const panel = await screen.findByRole(
      "complementary",
      { name: /تفاصيل وعمليات طلب الكاشير/i },
      { timeout: 5000 },
    );
    const acceptBtn = await within(panel).findByRole("button", { name: /قبول الطلب/i });

    // Rapid double-click sends EXACTLY ONE request
    await user.click(acceptBtn);
    await user.click(acceptBtn);
    expect(txSpy).toHaveBeenCalledTimes(1);
    expect(acceptBtn).toBeDisabled();

    // Resolve with 409 version conflict
    act(() => {
      rejectInFlight(
        new ApiError({
          status: 409,
          code: "CONFLICT",
          endpoint: "/api/v1/order-ops/transitions",
          detail: "Order operational version conflict: expected 1, actual 2.",
        }),
      );
    });
    expect(
      await within(panel).findByText(/تم تحديث هذا الطلب من موظف أو شاشة أخرى/i),
    ).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: /تحديث الحالة الحالية/i })).toBeInTheDocument();

    // Next attempt fails with 403
    txSpy.mockRejectedValueOnce(
      new ApiError({ status: 403, code: "FORBIDDEN", endpoint: "/api/v1/order-ops/transitions" }),
    );
    await user.click(await within(panel).findByRole("button", { name: /قبول الطلب/i }));
    expect(
      await within(panel).findByText(/ليس لديك صلاحية لتنفيذ هذا الإجراء/i),
    ).toBeInTheDocument();
  });

  it("alerts on new PENDING_RESTAURANT order arrivals and highlights SLA overdue orders without auto-reject", async () => {
    const client = make_alpha_admin_client();
    const initialOrder = make_ops_item({
      order_id: MOCK_IDS.orderAlphaNew,
      external_order_id: "OPS-OLD-01",
      is_acceptance_overdue: true,
      overdue_seconds: 125,
    });
    const newlyArrivedOrder = make_ops_item({
      order_id: "88888888-8888-4888-8888-888888888802",
      external_order_id: "OPS-NEW-02",
      is_acceptance_overdue: false,
      overdue_seconds: 0,
    });

    let call = 0;
    vi.spyOn(client, "list_order_ops_queue").mockImplementation(async () => {
      call += 1;
      return {
        items: call === 1 ? [initialOrder] : [initialOrder, newlyArrivedOrder],
        total: call === 1 ? 1 : 2,
        page: 1,
        page_size: 20,
        total_pages: 1,
      };
    });
    vi.spyOn(client, "get_order_ops_detail").mockResolvedValue({ ...initialOrder, events: [] });

    const { queryClient } = render_cashier("/cashier", client);
    expect(await screen.findByText(/متأخر 2 د 5 ث/i)).toBeInTheDocument();
    expect(screen.getByText(/الطلب لا يُرفض تلقائياً/i)).toBeInTheDocument();

    // Trigger next poll cycle -> new order visual alert banner appears
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ["order-ops"] });
    });
    expect(await screen.findByTestId("new-order-alert-banner")).toHaveTextContent(/طلب جديد/i);
  });

  it("escapes XSS cleanly inside printable receipt HTML and keeps Exceptions/Settlements routes intact", async () => {
    const user = userEvent.setup();
    const client = make_alpha_admin_client();
    const detail = await client.get_order_detail(MOCK_IDS.orderAlphaDelivered);
    const html = build_receipt_html(
      {
        ...make_ops_item({
          order_id: detail.id,
          external_order_id: "<script>alert(1)</script>",
          reason: "<img src=x onerror=alert(2)>",
        }),
        events: [],
      },
      detail,
    );
    expect(html).not.toContain("<script>");
    expect(html).toContain("&lt;script&gt;alert(1)&lt;/script&gt;");
    expect(html).toContain("&lt;img src=x onerror=alert(2)&gt;");

    render_cashier("/cashier", client);
    await user.click(
      await screen.findByRole("link", { name: /الملغاة والتنبيهات/i }, { timeout: 5000 }),
    );
    expect(await screen.findByRole("heading", { level: 1, name: /الملغاة والتنبيهات/i })).toBeInTheDocument();
    await user.click(screen.getByRole("link", { name: /التسويات والورديات/i }));
    expect(
      await screen.findByRole("heading", { level: 1, name: /التسويات والمدفوعات وإغلاق الوردية/i }),
    ).toBeInTheDocument();
  });

  it("renders a dynamic Asia/Aden live clock without printing timezone labels", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    try {
      vi.setSystemTime(new Date("2026-12-23T15:10:00.000Z"));
      render_cashier("/cashier");

      const clockEl = await screen.findByTestId("cashier-live-clock");
      expect(clockEl).toHaveTextContent("18:10");
      expect(clockEl).not.toHaveTextContent(/UTC|Asia|عدن/i);

      act(() => {
        vi.advanceTimersByTime(60_000);
      });
      expect(clockEl).toHaveTextContent("18:11");
    } finally {
      vi.useRealTimers();
    }
  });
});
