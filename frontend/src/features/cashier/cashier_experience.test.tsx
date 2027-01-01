import { act, render, screen, waitFor, within } from "@testing-library/react";
import { focusManager } from "@tanstack/react-query";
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

async function open_first_order(user: ReturnType<typeof userEvent.setup>) {
  const [ticket] = await screen.findAllByRole("button", { name: /^تفاصيل الطلب/ }, { timeout: 5000 });
  await user.click(ticket!);
  return screen.findByRole("complementary", { name: /تفاصيل وعمليات طلب الكاشير/i });
}

describe("ORDURA Cashier — S3 Operational Console", () => {
  it("puts every open order in its step and keeps finished orders in their own list", async () => {
    const user = userEvent.setup();
    const client = make_alpha_admin_client();
    const statuses = ["PENDING_RESTAURANT", "ACCEPTED", "PREPARING", "READY_FOR_PICKUP", "HANDED_TO_COURIER"] as const;
    const items = statuses.map((operational_status, index) =>
      make_ops_item({
        order_id: `88888888-8888-4888-8888-88888888880${index}`,
        external_order_id: `WSL-2026-101${index}`,
        operational_status,
      }),
    );
    // An API without the `stage` filter returns finished orders too, and the board must still hide them.
    const listSpy = vi.spyOn(client, "list_order_ops_queue").mockResolvedValue({
      items, total: items.length, page: 1, page_size: 100, total_pages: 1,
    });
    render_cashier("/cashier", client);

    const lane = (name: RegExp) => screen.findByRole("region", { name });
    expect(within(await lane(/^جديدة/)).getAllByRole("article")).toHaveLength(1);
    expect(within(await lane(/^في المطبخ/)).getAllByRole("article")).toHaveLength(2);
    expect(within(await lane(/^جاهزة للمندوب/)).getAllByRole("article")).toHaveLength(1);
    expect(screen.queryByRole("article", { name: "طلب WSL-2026-1014" })).not.toBeInTheDocument();
    expect(listSpy).toHaveBeenCalledWith(expect.objectContaining({ stage: "active" }), expect.anything());
    expect(screen.getByText(/هنا طلبات تطبيقات التوصيل فقط/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "المنتهية" }));
    expect(await screen.findByRole("button", { name: "تفاصيل الطلب WSL-2026-1014" })).toBeInTheDocument();
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
    expect(listSpy).toHaveBeenCalledWith(expect.objectContaining({ stage: "finished" }), expect.anything());
  });

  it("accepts from the ticket, and a letter key acts only on an opened order", async () => {
    const user = userEvent.setup();
    const client = make_alpha_admin_client();
    let current = make_ops_item({ order_id: MOCK_IDS.orderAlphaNew, external_order_id: "WSL-1" });
    vi.spyOn(client, "list_order_ops_queue").mockImplementation(async () => ({
      items: [current], total: 1, page: 1, page_size: 100, total_pages: 1,
    }));
    vi.spyOn(client, "get_order_ops_detail").mockImplementation(async () => ({ ...current, events: [] }));
    const txSpy = vi.spyOn(client, "transition_order_ops").mockImplementation(async (_id, payload) => {
      // The API starts preparation as part of accepting.
      const accepted = payload.target_status === "ACCEPTED";
      current = {
        ...current,
        operational_status: accepted ? "PREPARING" : payload.target_status,
        version: current.version + (accepted ? 2 : 1),
      };
      return { state: current, event: null, idempotent_replay: false, metadata: {} };
    });
    render_cashier("/cashier", client);

    const ticket = await screen.findByRole("article", { name: "طلب WSL-1" });
    const accept = await within(ticket).findByRole("button", { name: "قبول الطلب" });
    await user.keyboard("a");
    expect(txSpy).not.toHaveBeenCalled();
    await user.click(accept);
    const kitchen = screen.getByRole("region", { name: /^في المطبخ/ });
    expect(await within(kitchen).findByRole("article", { name: "طلب WSL-1" })).toBeInTheDocument();

    await user.click(within(kitchen).getByRole("button", { name: "تفاصيل الطلب WSL-1" }));
    const panel = await screen.findByRole("complementary", { name: /تفاصيل وعمليات طلب الكاشير/i });
    await within(panel).findByRole("button", { name: /جاهز للاستلام/ });
    expect(within(panel).queryByRole("button", { name: /بدء التجهيز/ })).not.toBeInTheDocument();
    await user.keyboard("d");
    await waitFor(() =>
      expect(txSpy).toHaveBeenLastCalledWith(
        MOCK_IDS.orderAlphaNew,
        expect.objectContaining({ target_status: "READY_FOR_PICKUP", expected_version: 3 }),
      ),
    );
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("complementary", { name: /تفاصيل وعمليات/ })).not.toBeInTheDocument();
  });

  it("starts preparing in the demo client as soon as an order is accepted", async () => {
    const client = make_alpha_admin_client();
    const before = await client.get_order_ops_detail(MOCK_IDS.orderAlphaNew);
    const { state } = await client.transition_order_ops(MOCK_IDS.orderAlphaNew, {
      target_status: "ACCEPTED", expected_version: before.version,
    });
    expect(state).toMatchObject({ operational_status: "PREPARING", version: before.version + 2 });
    const { events } = await client.get_order_ops_detail(MOCK_IDS.orderAlphaNew);
    expect(events.slice(-2).map((event) => event.to_status)).toEqual(["ACCEPTED", "PREPARING"]);
  });

  it("keeps password, theme and sign-out inside the account menu, not in the top bar", async () => {
    const user = userEvent.setup();
    const client = make_alpha_admin_client();
    Object.assign(client, { change_password: vi.fn() });
    HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) { this.open = true; });
    render_cashier("/cashier", client);
    const trigger = await screen.findByRole("button", { name: "قائمة حساب المستخدم" });
    for (const name of [/كلمة المرور/, /الوضع (الداكن|الفاتح)/, /خروج/]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
    await user.click(trigger);
    expect(screen.getByRole("menuitem", { name: /الوضع (الداكن|الفاتح)/ })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "تسجيل الخروج" })).toBeInTheDocument();
    await user.click(screen.getByRole("menuitem", { name: "تغيير كلمة المرور" }));
    expect(await screen.findByRole("dialog", { name: "تغيير كلمة المرور" })).toBeInTheDocument();
  });

  it("keeps cancelled orders out of the lanes and asks the kitchen to stop only what it started", async () => {
    const user = userEvent.setup();
    const client = make_alpha_admin_client();
    vi.spyOn(client, "list_order_ops_queue").mockResolvedValue({
      items: [
        { ...make_ops_item({ order_id: "o-new", external_order_id: "WSL-5" }) },
        { ...make_ops_item({ order_id: "o-withdrawn", external_order_id: "WSL-6" }), cancelled_by_partner: true },
        {
          ...make_ops_item({ order_id: "o-kitchen", external_order_id: "WSL-7", operational_status: "PREPARING" }),
          cancelled_by_partner: true,
        },
      ],
      total: 3, page: 1, page_size: 100, total_pages: 1,
    });
    const transition = vi.spyOn(client, "transition_order_ops").mockRejectedValue(new Error("offline"));
    render_cashier("/cashier", client);

    expect(await screen.findByRole("article", { name: "طلب WSL-5" })).toBeInTheDocument();
    expect(screen.getAllByRole("article")).toHaveLength(1);
    expect(screen.queryByText("6")).not.toBeInTheDocument();

    const stopped = screen.getByRole("alert", { name: "طلبات أوقفوا تجهيزها" });
    await user.click(await within(stopped).findByRole("button", { name: "أوقفنا التجهيز" }));
    expect(transition).toHaveBeenCalledWith(
      "o-kitchen",
      expect.objectContaining({ target_status: "CANCELLED_EXCEPTION", reason: "ألغته شركة التوصيل" }),
    );
  });

  it("takes the accept button away from an open order when the delivery app cancels it", async () => {
    const user = userEvent.setup();
    const client = make_alpha_admin_client();
    const item = make_ops_item({ order_id: MOCK_IDS.orderAlphaNew, external_order_id: "WSL-8" });
    const order = await client.get_order_detail(MOCK_IDS.orderAlphaNew);
    let cancelled = false;
    vi.spyOn(client, "list_order_ops_queue").mockImplementation(async () => ({
      // The API moves a withdrawn order out of the active stage.
      items: cancelled ? [] : [item], total: cancelled ? 0 : 1, page: 1, page_size: 100, total_pages: 1,
    }));
    vi.spyOn(client, "get_order_ops_detail").mockResolvedValue({ ...item, events: [] });
    vi.spyOn(client, "get_order_detail").mockImplementation(async () => ({
      ...order,
      status: cancelled ? "CANCELLED" : "NEW",
    }));
    render_cashier("/cashier", client);
    await user.click(await screen.findByRole("button", { name: "تفاصيل الطلب WSL-8" }));
    const panel = await screen.findByRole("complementary", { name: /تفاصيل وعمليات طلب الكاشير/i });
    expect(await within(panel).findByRole("button", { name: /قبول الطلب/ })).toBeInTheDocument();

    cancelled = true;
    expect(await within(panel).findByText(/ألغته شركة التوصيل قبل قبوله/, {}, { timeout: 8_000 })).toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: /قبول الطلب/ })).not.toBeInTheDocument();
  }, 15_000);

  it("says that the delivery app cancelled the order when a late accept is refused", async () => {
    const user = userEvent.setup();
    const client = make_alpha_admin_client();
    vi.spyOn(client, "list_order_ops_queue").mockResolvedValue({
      items: [make_ops_item({ external_order_id: "WSL-9" })], total: 1, page: 1, page_size: 100, total_pages: 1,
    });
    vi.spyOn(client, "transition_order_ops").mockRejectedValue(
      new ApiError({
        status: 409, code: "CONFLICT", endpoint: "/api/v1/order-ops/transitions", detail: "Partner cancelled this order.",
      }),
    );
    render_cashier("/cashier", client);
    await user.click(await screen.findByRole("button", { name: "قبول الطلب" }));
    expect(await screen.findByText(/ألغت شركة التوصيل هذا الطلب، فلا تجهّزه/)).toBeInTheDocument();
  });

  it("tells a cashier without a branch to ask for one instead of showing a permission error", async () => {
    const client = new MockApiClient({
      initialUser: {
        id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        tenant_id: MOCK_IDS.tenantAlpha,
        tenant_name: "مطعم",
        email: "cashier@ordura.example",
        full_name: "كاشير",
        role: "CASHIER",
        is_active: true,
        assigned_branch_ids: [],
      },
    });
    render_cashier("/cashier", client);
    expect(await screen.findByText(/لا توجد فروع مسندة لحسابك/)).toBeInTheDocument();
  });

  it("shows a full-screen button on the bar that follows the real screen state", async () => {
    const user = userEvent.setup();
    let element: Element | null = null;
    const change = (next: Element | null) => {
      element = next;
      act(() => void document.dispatchEvent(new Event("fullscreenchange")));
    };
    Object.defineProperty(document, "fullscreenEnabled", { configurable: true, value: true });
    Object.defineProperty(document, "fullscreenElement", { configurable: true, get: () => element });
    document.documentElement.requestFullscreen = vi.fn(async () => change(document.documentElement));
    document.exitFullscreen = vi.fn(async () => change(null));
    try {
      render_cashier("/cashier");
      await user.click(await screen.findByRole("button", { name: "ملء الشاشة" }));
      await user.click(await screen.findByRole("button", { name: "إنهاء ملء الشاشة" }));
      expect(await screen.findByRole("button", { name: "ملء الشاشة" })).toBeInTheDocument();
    } finally {
      Reflect.deleteProperty(document, "fullscreenEnabled");
      Reflect.deleteProperty(document, "fullscreenElement");
    }
  });

  it.each([
    ["CASHIER", "/cashier/settlements", /طلبات التوصيل/],
    ["RESTAURANT_ADMIN", "/cashier/settlements", /مستحقات المطعم/],
  ] as const)("sends a %s from the old settlements address to the right page", async (role, path, heading) => {
    const client = role === "CASHIER"
      ? new MockApiClient({
          initialUser: {
            id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            tenant_id: MOCK_IDS.tenantAlpha,
            tenant_name: "مطعم",
            email: "cashier@ordura.example",
            full_name: "كاشير",
            role,
            is_active: true,
            assigned_branch_ids: [MOCK_IDS.branchAlpha01],
          },
        })
      : make_alpha_admin_client();
    render_cashier(path, client);
    expect(await screen.findByRole("heading", { level: 1, name: heading }, { timeout: 5000 })).toBeInTheDocument();
  });

  it("executes full operational lifecycle PENDING -> PREPARING -> READY -> HANDED_TO_COURIER", async () => {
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
        operational_status: payload.target_status === "ACCEPTED" ? "PREPARING" : payload.target_status,
        version: currentState.version + (payload.target_status === "ACCEPTED" ? 2 : 1),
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
    const panel = await open_first_order(user);

    for (const [btnLabel, expectedStatus] of [
      [/قبول الطلب/i, "ACCEPTED"],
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
      await within(panel).findByText(/انتهى هذا الطلب \(تم التسليم للمندوب\)/i),
    ).toBeInTheDocument();
  });

  it("enforces Backend dynamic permissions strictly (read-only supervisor sees no action buttons)", async () => {
    const user = userEvent.setup();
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
    expect(await screen.findByText(/حسابك للعرض فقط/)).toBeInTheDocument();
    const panel = await open_first_order(user);
    expect(await within(panel).findByText(/لا تملك صلاحية تغيير حالة هذا الطلب/)).toBeInTheDocument();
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
    const panel = await open_first_order(user);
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
    const panel = await open_first_order(user);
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
    expect(within(panel).getByRole("button", { name: /تحديث حالة الطلب/ })).toBeInTheDocument();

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
      accept_deadline_at: new Date(Date.now() - 125_500).toISOString(),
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
    expect(await screen.findByText(/متأخر 2 د/)).toBeInTheDocument();
    const panel = await open_first_order(userEvent.setup());
    expect(within(panel).getByText(/الطلب لا يُرفض تلقائياً/)).toBeInTheDocument();

    // Trigger next poll cycle -> new order visual alert banner appears
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ["order-ops"] });
    });
    expect(await screen.findByTestId("new-order-alert-banner")).toHaveTextContent(/طلب جديد/i);
  });

  it("reminds the cashier again every five minutes while an order is not accepted", async () => {
    const user = userEvent.setup();
    const client = make_alpha_admin_client();
    const start = Date.now();
    const clock = vi.spyOn(Date, "now").mockReturnValue(start);
    const late = make_ops_item({
      order_id: MOCK_IDS.orderAlphaNew,
      external_order_id: "WSL-77",
      accept_deadline_at: new Date(start - 1_000).toISOString(),
      is_acceptance_overdue: true,
      overdue_seconds: 1,
    });
    let item = { ...late, is_acceptance_overdue: false, overdue_seconds: 0 };
    vi.spyOn(client, "list_order_ops_queue").mockImplementation(async () => ({
      items: [item], total: 1, page: 1, page_size: 100, total_pages: 1,
    }));
    const { queryClient } = render_cashier("/cashier", client);
    const poll_at = async (minutes: number) => {
      clock.mockReturnValue(start + minutes * 60_000);
      await act(async () => {
        await queryClient.invalidateQueries({ queryKey: ["order-ops"] });
      });
    };
    await screen.findByRole("button", { name: "تفاصيل الطلب WSL-77" });
    expect(screen.queryByTestId("unaccepted-order-banner")).not.toBeInTheDocument();

    item = late;
    await poll_at(0.1);
    expect(await screen.findByTestId("unaccepted-order-banner")).toHaveTextContent(/الطلب .*77 لم يُقبل بعد/);

    await user.click(screen.getByRole("button", { name: "ذكّرني بعد 5 دقائق" }));
    expect(screen.queryByTestId("unaccepted-order-banner")).not.toBeInTheDocument();
    await poll_at(4);
    expect(screen.queryByTestId("unaccepted-order-banner")).not.toBeInTheDocument();
    await poll_at(5.2);
    expect(await screen.findByTestId("unaccepted-order-banner")).toBeInTheDocument();

    item = { ...late, operational_status: "PREPARING", is_acceptance_overdue: false, version: 3 };
    await poll_at(5.3);
    await waitFor(() => expect(screen.queryByTestId("unaccepted-order-banner")).not.toBeInTheDocument());
    clock.mockRestore();
  });

  it("keeps checking for orders while the cashier tab is in the background", async () => {
    const client = make_alpha_admin_client();
    const listSpy = vi.spyOn(client, "list_order_ops_queue");
    render_cashier("/cashier", client);
    await waitFor(() => expect(listSpy).toHaveBeenCalled());
    focusManager.setFocused(false);
    try {
      const before = listSpy.mock.calls.length;
      await waitFor(() => expect(listSpy.mock.calls.length).toBeGreaterThan(before), { timeout: 7_000 });
    } finally {
      focusManager.setFocused(undefined);
    }
  }, 12_000);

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
    expect(screen.queryByRole("link", { name: /المستحقات/i })).not.toBeInTheDocument();
  });

  it("renders a dynamic Asia/Aden live clock without printing timezone labels", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    try {
      vi.setSystemTime(new Date("2026-12-23T15:10:00.000Z"));
      render_cashier("/cashier");

      const clockEl = await screen.findByTestId("cashier-live-clock");
      expect(clockEl).toHaveTextContent("18:10");
      expect(clockEl).not.toHaveTextContent(/UTC|Asia|عدن/i);

      // The clock's timer starts in an effect; let it run before moving the time.
      await act(async () => {});
      act(() => {
        vi.advanceTimersByTime(60_000);
      });
      expect(clockEl).toHaveTextContent("18:11");
    } finally {
      vi.useRealTimers();
    }
  });
});
