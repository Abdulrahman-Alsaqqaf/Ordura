import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { beforeAll, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/api_error";
import type { OrderSummaryStatsDTO } from "@/api/api_types";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { ORDER_STATUS_META } from "@/features/orders/order_labels";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

function make_client() {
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

function render_restaurant(initialPath: string, mockClient = make_client()) {
  const router = createMemoryRouter(create_app_routes(), {
    initialEntries: [initialPath],
  });

  return render(
    <AppProviders
      env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
      queryClient={create_query_client()}
      apiClient={mockClient}
    >
      <RouterProvider router={router} />
    </AppProviders>,
  );
}

function sample_summary(): OrderSummaryStatsDTO {
  return {
    total_orders: 4110,
    active_orders_count: 2,
    attention_count: 0,
    today_orders_count: 0,
    today_revenue_yer: "0.000",
    period_orders_count: 643,
    period_revenue_yer: "1069000.000",
    days: 30,
    timezone: "Asia/Aden",
    status_counts: { DELIVERED: 643 },
    partner_counts: [
      { source_code: "mock_partner_a", source_name: "وصّلي", order_count: 643, share_pct: 100 },
    ],
    trend_series: [],
    data_mode: "live",
  };
}

describe("ORDURA Restaurant — Dashboard, Branches & Active Integrations", () => {
  beforeAll(async () => {
    await Promise.all([
      import("@/components/layout/app_shell"),
      import("@/features/restaurant/restaurant_dashboard_page"),
    ]);
  });

  it("assigns 7 distinct product-independent badge variants to the 7 canonical order statuses (M-4)", () => {
    const variants = Object.values(ORDER_STATUS_META).map((meta) => meta.badgeVariant);
    expect(variants).toHaveLength(7);
    expect(new Set(variants).size).toBe(7);
    expect(variants).not.toContain("brand");
  });

  it("filters recent orders by channel and restores the combined list", async () => {
    const user = userEvent.setup();
    render_restaurant("/dashboard");
    const channels = await screen.findByLabelText("الطلبات حسب شركة التوصيل");
    const channel = await within(channels).findByRole("button", { name: /تطبيق لقمة/ });
    expect(channel.querySelector("img")).toHaveAttribute("src", "/brand/partner_b.svg");
    const recent = within(screen.getByLabelText("أحدث الطلبات"));
    expect(recent.getByText("MPA-2026-1001")).toBeVisible();
    await user.click(channel);
    expect(channel).toHaveAttribute("aria-pressed", "true");
    expect(recent.queryByText("MPA-2026-1001")).toBeNull();
    expect(recent.getByText("MPB-2026-2004")).toBeVisible();
    await user.click(recent.getByRole("button", { name: "إلغاء تصفية الشركة" }));
    expect(recent.getByText("MPA-2026-1001")).toBeVisible();
  });

  it("renders grounded Dashboard metrics, status distribution, and recent orders without raw field names or fabricated KPIs", async () => {
    render_restaurant("/dashboard");

    expect(
      await screen.findByRole("heading", { level: 1, name: /^نظرة عامة$/ }),
    ).toBeInTheDocument();

    expect(await screen.findByRole("region", { name: "حركة الطلبات" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "ملخص اليوم والقرارات" })).toBeInTheDocument();
    expect(screen.queryByText(/في العينة/)).not.toBeInTheDocument();
    expect(screen.queryByText(/أحدث 50 طلب/)).not.toBeInTheDocument();
    expect(screen.queryByText(/لا تشمل أوقات التحضير أو التقييمات أو التنبؤات/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/has_quality_warning/i)).not.toBeInTheDocument();

    const recent = within(screen.getByRole("region", { name: "أحدث الطلبات" }));
    expect(within(await recent.findByRole("table")).getByText("MPA-2026-1001")).toBeInTheDocument();
  });

  it("scopes total orders and the channel split to the selected period", async () => {
    const client = make_client();
    const base = sample_summary();
    vi.spyOn(client, "get_order_summary").mockImplementation(async (query) => ({
      ...base,
      days: query?.days ?? 30,
      period_orders_count: query?.days === 7 ? 150 : 643,
    }));
    const user = userEvent.setup();
    render_restaurant("/dashboard", client);

    // The figure counts up to its value.
    await waitFor(() => expect(screen.getByTestId("kpi-total-orders")).toHaveTextContent(/^643$/));
    expect(screen.getByText("طلبات آخر 30 يومًا")).toBeVisible();
    expect(screen.getByText("4,110 منذ بدء التشغيل")).toBeVisible();
    expect(screen.getByText(/643 طلبًا في آخر 30 يومًا/)).toBeVisible();

    await user.click(screen.getByRole("button", { name: "آخر 7 أيام" }));
    await waitFor(() => expect(screen.getByTestId("kpi-total-orders")).toHaveTextContent(/^150$/));
    expect(screen.getByText("مبيعات آخر 7 أيام")).toBeVisible();
    expect(screen.getByText(/150 طلبًا في آخر 7 أيام/)).toBeVisible();
  });

  it("draws one delivery company alone when the chart is filtered", async () => {
    const client = make_client();
    const day = (bucket_label: string, orders_count: number) => ({ bucket_label, orders_count, revenue_yer: "0.000" });
    const line = (...counts: number[]) => counts.map((count, i) => day(`2026-12-${28 + i}`, count));
    const partner = (source_code: string, source_name: string, trend_series: ReturnType<typeof line>) => ({
      source_code, source_name, order_count: 10, share_pct: 50, trend_series,
    });
    vi.spyOn(client, "get_order_summary").mockResolvedValue({
      ...sample_summary(),
      days: 7,
      partner_counts: [partner("mock_partner_a", "وصّلي", line(8, 12, 0)), partner("mock_partner_b", "لقمة", line(2, 4, 0))],
      trend_series: line(10, 16, 0),
    });
    const user = userEvent.setup();
    render_restaurant("/dashboard", client);
    expect(await screen.findByText(/^المعدل 13 طلبًا في اليوم/)).toBeVisible();
    await user.click(
      within(screen.getByRole("group", { name: "شركة التوصيل في الرسم" })).getByRole("button", { name: "لقمة" }),
    );
    expect(screen.getByText(/^المعدل 3 طلبات في اليوم/)).toBeVisible();
  });

  it("names the open recommendation counted by the attention card", async () => {
    const client = make_client();
    const feed = {
      counts: { pending: 1 },
      owner_daily_brief: {
        lines: [
          { key: "YESTERDAY_PERFORMANCE", label_ar: "أداء أمس", text_ar: "20 طلبًا." },
          { key: "TOP_ALERT", label_ar: "أهم تنبيه", text_ar: "لا توجد تنبيهات حرجة." },
          { key: "TODAY_PEAK", label_ar: "الذروة المتوقعة", text_ar: "العشاء." },
          { key: "TOP_DECISION", label_ar: "القرار القادم", text_ar: "راجع سعر الشاورما." },
        ],
      },
    };
    vi.spyOn(client, "get_action_feed").mockResolvedValue(feed as never);
    render_restaurant("/dashboard", client);
    const brief = within(await screen.findByRole("region", { name: "ملخص اليوم والقرارات" }));
    expect(await brief.findByText("راجع سعر الشاورما.")).toBeVisible();
    expect(screen.getByText("بنود تحتاج مراجعتك")).toBeVisible();
    expect(screen.getByText(/توصية مفتوحة/)).toBeVisible();
  });

  it("surfaces branches and active integrations errors explicitly instead of misleading 0 counts (m-4)", async () => {
    const errorClient = make_client();
    vi.spyOn(errorClient, "list_branches").mockRejectedValue(
      new ApiError({ status: 500, code: "HTTP_ERROR", endpoint: "/api/v1/branches" }),
    );
    vi.spyOn(errorClient, "list_active_integrations").mockRejectedValue(
      new ApiError({ status: 500, code: "HTTP_ERROR", endpoint: "/api/v1/integrations/active" }),
    );

    render_restaurant("/dashboard", errorClient);
    expect(
      await screen.findByText(
        /تعذّر تحميل بيانات الفروع والقنوات النشطة/i,
        {},
        { timeout: 4000 },
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/0 \/ 0 فرع/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/0 قنوات توصيل نشطة/i)).not.toBeInTheDocument();
  });

  it("renders read-only Branches directory", async () => {
    render_restaurant("/branches");

    expect(await screen.findByRole("heading", { level: 1, name: /^الفروع$/ })).toBeInTheDocument();
    expect(await screen.findByText("SAN-HDA-01")).toBeInTheDocument();
    expect(screen.getByText("فرع حدة — صنعاء")).toBeInTheDocument();
  });

  it("renders read-only Active Integrations without exposing secrets", async () => {
    render_restaurant("/integrations");

    expect(
      await screen.findByRole("heading", { level: 1, name: /^تطبيقات التوصيل$/i }),
    ).toBeInTheDocument();
    expect(await screen.findByText("تطبيق وصّلي")).toBeInTheDocument();
    expect(screen.queryByText("mock_partner_a")).not.toBeInTheDocument();
    expect(screen.queryByText(/secret/i)).not.toBeInTheDocument();
  });
});
