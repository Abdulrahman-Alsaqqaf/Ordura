import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/api_error";
import { AppProviders } from "@/app/app_providers";
import { ActionFeedPage } from "@/features/actions/action_feed_page";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

function make_client(role: "RESTAURANT_ADMIN" | "BRANCH_SUPERVISOR" | "CASHIER"): MockApiClient {
  return new MockApiClient({
    initialUser: {
      id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "مطعم القلعة",
      email: "user@ordura.example",
      full_name: "مستخدم اختبار",
      role,
      is_active: true,
      assigned_branch_ids: [MOCK_IDS.branchAlpha01],
    },
  });
}

function render_action_feed(client: MockApiClient) {
  const queryClient = create_query_client();
  const router = createMemoryRouter(
    [
      { path: "/actions", element: <ActionFeedPage /> },
      { path: "/catalog/sync", element: <div>شاشة مراقب المزامنة</div> },
      { path: "/catalog/pricing", element: <div>شاشة التسعير</div> },
      { path: "/catalog/mappings", element: <div>شاشة ربط الأصناف</div> },
      { path: "/forecasting", element: <div>شاشة التوقعات</div> },
    ],
    { initialEntries: ["/actions"] },
  );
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

describe("ActionFeedPage (Slice M2b)", () => {
  it("blocks CASHIER without fetching the Action Feed API", () => {
    const client = make_client("CASHIER");
    const spy = vi.spyOn(client, "get_action_feed");
    render_action_feed(client);

    expect(screen.getByTestId("action-feed-forbidden")).toBeInTheDocument();
    expect(spy).not.toHaveBeenCalled();
  });

  it("shows the most urgent decision with its figure, and the rest in the queue", async () => {
    const user = userEvent.setup();
    render_action_feed(make_client("RESTAURANT_ADMIN"));

    const price = within(await screen.findByTestId("decision-card-NEGATIVE_MARGIN"));
    expect(price.getByText("4,200 ر.ي")).toBeVisible();
    expect(price.getByText("5,100 ر.ي")).toBeVisible();
    expect(price.getByRole("link", { name: "عدّل السعر" })).toHaveAttribute("href", "/catalog/pricing");
    expect(screen.getByText("5 قرارات تنتظرك")).toBeVisible();

    const queue = within(screen.getByRole("list", { name: "القرارات التي تنتظرك" }));
    await user.click(queue.getByRole("button", { name: /استعد لزحمة الغداء/ }));
    const peak = within(screen.getByTestId("decision-card-PEAK_READINESS"));
    expect(peak.getByText("متوقعة من 12 ظهرًا إلى 4 عصرًا")).toBeVisible();
    expect(peak.getByText("فتة بر")).toBeVisible();
    expect(screen.queryByTestId("decision-card-NEGATIVE_MARGIN")).not.toBeInTheDocument();

    await user.click(queue.getByRole("button", { name: /قد لا يظهر/ }));
    expect(within(screen.getByTestId("decision-card-SILENT_OUT_OF_STOCK")).getByText("وصّلي: لا طلبات")).toBeVisible();
  });

  it("finishes a decision, moves to the next one, and takes it back", async () => {
    const user = userEvent.setup();
    const client = make_client("RESTAURANT_ADMIN");
    const actSpy = vi.spyOn(client, "act_on_decision");
    render_action_feed(client);

    await screen.findByTestId("decision-card-NEGATIVE_MARGIN");
    await user.click(screen.getByRole("button", { name: "عالجته" }));
    await screen.findByTestId("decision-card-SILENT_OUT_OF_STOCK", undefined, { timeout: 3000 });
    expect(actSpy.mock.calls[0]?.[1]).toEqual({ to_status: "ACCEPTED" });
    expect(screen.getByText("4 قرارات تنتظرك")).toBeVisible();
    expect(screen.getByText("أنهيت اليوم 1")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "تراجع" }));
    await screen.findByTestId("decision-card-NEGATIVE_MARGIN");
    expect(actSpy.mock.calls[1]?.[1]).toEqual({ to_status: "PENDING" });
    expect(screen.getByText("5 قرارات تنتظرك")).toBeVisible();
  });

  it("declines with one tap on a reason and keeps it in the history", async () => {
    const user = userEvent.setup();
    const client = make_client("RESTAURANT_ADMIN");
    const actSpy = vi.spyOn(client, "act_on_decision");
    render_action_feed(client);

    await screen.findByTestId("decision-card-NEGATIVE_MARGIN");
    await user.click(screen.getByRole("button", { name: "لا يناسبني" }));
    await user.click(screen.getByRole("button", { name: "خططت له من قبل" }));
    await waitFor(() => expect(actSpy).toHaveBeenCalledTimes(1));
    expect(actSpy.mock.calls[0]?.[1]).toEqual({
      to_status: "DISMISSED",
      dismiss_reason: "ALREADY_PLANNED",
      cooldown_days: 14,
    });

    await user.click(await screen.findByRole("button", { name: "السابقة" }));
    const history = within(screen.getByRole("list", { name: "قراراتك السابقة" }));
    expect(history.getByText("زربيان لحم يُباع بخسارة في وصّلي")).toBeVisible();
    expect(history.getByRole("button", { name: "أعده إلى القائمة" })).toBeEnabled();
  });

  it("lets a supervisor postpone, with a future Sanaa time, but not accept", async () => {
    const user = userEvent.setup();
    const client = make_client("BRANCH_SUPERVISOR");
    const actSpy = vi.spyOn(client, "act_on_decision");
    render_action_feed(client);

    await screen.findByTestId("decision-card-NEGATIVE_MARGIN");
    await user.click(screen.getByRole("button", { name: "ذكّرني لاحقًا" }));
    await user.click(screen.getByRole("button", { name: "غدًا 9 صباحًا" }));
    await waitFor(() => expect(actSpy).toHaveBeenCalledTimes(1));
    const request = actSpy.mock.calls[0]![1];
    expect(request.to_status).toBe("SNOOZED");
    expect(request.snoozed_until).toMatch(/T09:00:00\+03:00$/);
    expect(Date.parse(request.snoozed_until!)).toBeGreaterThan(Date.now());

    await screen.findByTestId("decision-card-SILENT_OUT_OF_STOCK", undefined, { timeout: 3000 });
    await user.click(screen.getByRole("button", { name: "تأكدت منه" }));
    await waitFor(() => expect(actSpy).toHaveBeenCalledTimes(2));
    expect(actSpy.mock.calls[1]?.[1]).toEqual({ to_status: "REVIEWED" });
  });

  it("sends failed updates again from the card, skipping those already replaced", async () => {
    const user = userEvent.setup();
    const client = make_client("RESTAURANT_ADMIN");
    const event = (id: string, branch_id: string | null) => ({ id, branch_id }) as Awaited<ReturnType<MockApiClient["list_sync_events"]>>[number];
    vi.spyOn(client, "list_sync_events").mockResolvedValue([
      event("sent", null),
      event("replaced", MOCK_IDS.branchAlpha01),
      event("other-branch", "99999999-9999-4999-8999-999999999999"),
    ]);
    const retrySpy = vi.spyOn(client, "retry_sync_event").mockImplementation((id) =>
      id === "sent"
        ? Promise.resolve({} as Awaited<ReturnType<MockApiClient["retry_sync_event"]>>)
        : Promise.reject(new ApiError({ status: 409, code: "CONFLICT", endpoint: "/retry", detail: "stale" })),
    );
    render_action_feed(client);

    const queue = within(await screen.findByRole("list", { name: "القرارات التي تنتظرك" }));
    await user.click(queue.getByRole("button", { name: /تعديلات لم تصل/ }));
    await user.click(screen.getByRole("button", { name: "أعد إرسالها الآن" }));

    expect(await screen.findByText(/^أُعيد الإرسال\. يختفي/)).toBeVisible();
    expect(retrySpy.mock.calls.map(([id]) => id)).toEqual(["sent", "replaced"]);
    expect(screen.getByText("أُعيد إرسال 1 من 4")).toBeVisible();
  });

  it("says so when nothing is waiting", async () => {
    const client = make_client("RESTAURANT_ADMIN");
    const feed = await client.get_action_feed({ branch_id: MOCK_IDS.branchAlpha01 });
    vi.spyOn(client, "get_action_feed").mockResolvedValue({ ...feed, items: [] });
    render_action_feed(client);
    expect(await screen.findByRole("heading", { name: "لا شيء ينتظر قرارك" })).toBeVisible();
  });

  it("renders isolated error state without exposing Migration 016 when API fails", async () => {
    const client = make_client("RESTAURANT_ADMIN");
    vi.spyOn(client, "get_action_feed").mockRejectedValue(
      new ApiError({
        status: 500,
        code: "HTTP_ERROR",
        endpoint: "/api/v1/actions/feed",
        detail: "relation decision_items does not exist",
      }),
    );
    render_action_feed(client);

    await waitFor(() => {
      expect(screen.getByText(/تعذّر تحميل مركز القرار حاليًا/)).toBeInTheDocument();
    });
    expect(screen.getByText(/تعذّر تحميل التوصيات حاليًا/)).toBeInTheDocument();
    expect(screen.queryByText(/Migration 016/)).not.toBeInTheDocument();
  });
});
