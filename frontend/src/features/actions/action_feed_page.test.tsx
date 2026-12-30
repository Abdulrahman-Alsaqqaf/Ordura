import { render, screen, waitFor } from "@testing-library/react";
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

  it("renders deterministic 4-line Owner Daily Brief, silent OOS disclaimer, and /catalog/sync link", async () => {
    const client = make_client("RESTAURANT_ADMIN");
    render_action_feed(client);

    await waitFor(() => {
      expect(screen.getByTestId("owner-daily-brief-card")).toBeInTheDocument();
    });
    expect(screen.getByText("أداء أمس")).toBeInTheDocument();
    expect(screen.getByText("أهم تنبيه")).toBeInTheDocument();
    expect(screen.getByText("الذروة المتوقعة")).toBeInTheDocument();
    // The mock's next decision repeats the top alert, so the sentence is shown once.
    expect(screen.queryByText("القرار القادم")).not.toBeInTheDocument();

    expect(screen.getByTestId("decision-card-SILENT_OUT_OF_STOCK")).toBeInTheDocument();
    expect(screen.getAllByText(/احتمال مشكلة ظهور\/توفر\/ربط لدى الشريك/).length).toBeGreaterThan(0);

    const syncLink = screen.getByRole("link", { name: /فتح مراقب المزامنة/ });
    expect(syncLink).toHaveAttribute("href", "/catalog/sync");
  });

  it("validates dismiss cooldown bounds (14..30) and submits dismissal with mandatory reason", async () => {
    const user = userEvent.setup();
    const client = make_client("RESTAURANT_ADMIN");
    const actSpy = vi.spyOn(client, "act_on_decision");
    render_action_feed(client);

    await waitFor(() => {
      expect(screen.getByTestId("decision-card-NEGATIVE_MARGIN")).toBeInTheDocument();
    });

    const rejectButtons = screen.getAllByRole("button", { name: "رفض" });
    await user.click(rejectButtons[0]!);

    const cooldownInput = screen.getByLabelText("فترة التهدئة لمنع التكرار (14–30 يومًا)");
    await user.clear(cooldownInput);
    await user.type(cooldownInput, "10");
    await user.click(screen.getByRole("button", { name: "تأكيد الرفض والتهدئة" }));
    expect(screen.getByRole("alert")).toHaveTextContent(/14 و30/);
    expect(actSpy).not.toHaveBeenCalled();

    await user.clear(cooldownInput);
    await user.type(cooldownInput, "21");
    await user.selectOptions(screen.getByLabelText(/سبب الرفض/), "WEAK_MARGIN");
    await user.click(screen.getByRole("button", { name: "تأكيد الرفض والتهدئة" }));

    await waitFor(() => {
      expect(actSpy).toHaveBeenCalledTimes(1);
    });
    expect(actSpy.mock.calls[0]?.[1]).toMatchObject({
      to_status: "DISMISSED",
      dismiss_reason: "WEAK_MARGIN",
      cooldown_days: 21,
    });
    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent(/تم تسجيل قرارك/);
    });
  });

  it("shows snooze modal and submits future Asia/Aden timestamp", async () => {
    const user = userEvent.setup();
    const client = make_client("BRANCH_SUPERVISOR");
    const actSpy = vi.spyOn(client, "act_on_decision");
    render_action_feed(client);

    await waitFor(() => {
      expect(screen.getByTestId("decision-card-NEGATIVE_MARGIN")).toBeInTheDocument();
    });

    // BRANCH_SUPERVISOR must not see admin-only accept button
    expect(screen.queryByRole("button", { name: "قبول" })).not.toBeInTheDocument();

    const snoozeButtons = screen.getAllByRole("button", { name: "تأجيل" });
    await user.click(snoozeButtons[0]!);
    await user.click(screen.getByRole("button", { name: "تأكيد التأجيل" }));

    await waitFor(() => {
      expect(actSpy).toHaveBeenCalledTimes(1);
    });
    expect(actSpy.mock.calls[0]?.[1].to_status).toBe("SNOOZED");
    expect(actSpy.mock.calls[0]?.[1].snoozed_until).toMatch(/\+03:00$/);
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
