import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { beforeAll, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/api_error";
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
      await screen.findByRole("heading", { level: 1, name: /لوحة التشغيل/i }),
    ).toBeInTheDocument();

    expect(await screen.findByRole("region", { name: "حركة الطلبات" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "ملخص اليوم والقرارات" })).toBeInTheDocument();
    expect(screen.queryByText(/في العينة/)).not.toBeInTheDocument();
    expect(screen.queryByText(/أحدث 50 طلب/)).not.toBeInTheDocument();
    expect(screen.queryByText(/لا تشمل أوقات التحضير أو التقييمات أو التنبؤات/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/has_quality_warning/i)).not.toBeInTheDocument();

    const table = await screen.findByRole("table", {}, { timeout: 5000 });
    expect(within(table).getByText("MPA-2026-1001")).toBeInTheDocument();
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
      await screen.findByRole("heading", { level: 1, name: /القنوات النشطة/i }),
    ).toBeInTheDocument();
    expect(await screen.findByText("mock_partner_a")).toBeInTheDocument();
    expect(screen.queryByText(/secret/i)).not.toBeInTheDocument();
  });
});
