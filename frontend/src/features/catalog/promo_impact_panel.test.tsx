import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/api_error";
import { AppProviders } from "@/app/app_providers";
import { PromoImpactPanel } from "@/features/catalog/promo_impact_panel";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

function make_client(role: "RESTAURANT_ADMIN" | "BRANCH_SUPERVISOR"): MockApiClient {
  return new MockApiClient({
    initialUser: {
      id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "مطعم القلعة",
      email: "user@ordura.example",
      full_name: "مدير الاختبار",
      role,
      is_active: true,
      assigned_branch_ids: [MOCK_IDS.branchAlpha01],
    },
  });
}

function render_panel(client: MockApiClient) {
  return render(
    <AppProviders
      env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
      queryClient={create_query_client()}
      apiClient={client}
    >
      <PromoImpactPanel branchId={MOCK_IDS.branchAlpha01} isDemoMode />
    </AppProviders>,
  );
}

describe("PromoImpactPanel (Slice M3)", () => {
  it("shows non-causal disclaimer, freezes baseline snapshot once, and displays estimated uplift", async () => {
    const user = userEvent.setup();
    const client = make_client("RESTAURANT_ADMIN");
    await client.create_promotion({
      title_ar: "عرض غداء القلعة",
      discount_type: "PERCENTAGE",
      discount_value: "10.000",
      starts_at: "2026-12-25T00:00:00Z",
      ends_at: "2027-01-05T00:00:00Z",
      item_ids: [],
      integration_ids: [],
    });

    const freezeSpy = vi.spyOn(client, "freeze_promo_baseline");
    render_panel(client);

    await waitFor(() => {
      expect(screen.getByTestId("promo-impact-panel")).toBeInTheDocument();
    });
    expect(screen.getByTestId("promo-causal-disclaimer")).toHaveTextContent(
      /تقدير مقارن مع متوسط الأسابيع السابقة قبل العرض؛ ولا يُعدّ أثرًا سببيًا مؤكدًا/,
    );
    expect(screen.getByText(/لم تبدأ المقارنة/)).toBeInTheDocument();
    expect(screen.getByText(/احفظ معدل المبيعات قبل العرض لنقارن به/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /احفظ المعدل/ }));

    await waitFor(() => {
      expect(freezeSpy).toHaveBeenCalledTimes(1);
    });
    await waitFor(() => {
      expect(screen.getByText(/المقارنة جاهزة/)).toBeInTheDocument();
    });
    expect(screen.getByText(/48 \/ 40\.000/)).toBeInTheDocument();
    expect(screen.getByText(/212000\.000 \/ 180000\.000/)).toBeInTheDocument();
  });

  it("shows what was expected for the compared days, not for the whole offer", async () => {
    const user = userEvent.setup();
    const client = make_client("RESTAURANT_ADMIN");
    await client.create_promotion({
      title_ar: "عرض جارٍ", discount_type: "PERCENTAGE", discount_value: "10.000",
      starts_at: "2026-12-25T00:00:00Z", ends_at: "2027-01-05T00:00:00Z", item_ids: [], integration_ids: [],
    });
    const read = client.get_promo_impact.bind(client);
    vi.spyOn(client, "get_promo_impact").mockImplementation(async (...args) => {
      const impact = await read(...args);
      return impact.baseline_snapshot
        ? { ...impact, actual_orders_handed_over: 10, estimated_orders_uplift: "2.000", estimated_orders_uplift_pct: "25.00" }
        : impact;
    });
    render_panel(client);
    await user.click(await screen.findByRole("button", { name: /احفظ المعدل/ }));
    expect(await screen.findByText(/10 \/ 8\.000/)).toBeInTheDocument();
  });

  it("hides freeze action from BRANCH_SUPERVISOR", async () => {
    const client = make_client("BRANCH_SUPERVISOR");
    const admin = make_client("RESTAURANT_ADMIN");
    // Seed directly via MockApiClient promos list spy
    vi.spyOn(client, "list_promotions").mockResolvedValue([
      {
        id: "p1000000-0000-4000-8000-000000000001",
        title_ar: "عرض مشرف",
        title_en: null,
        description_ar: null,
        discount_type: "PERCENTAGE",
        discount_value: "10.000",
        currency: "YER",
        starts_at: "2026-12-25T00:00:00Z",
        ends_at: "2027-01-05T00:00:00Z",
        is_active: true,
        version: 1,
        item_ids: [],
        integration_ids: [],
        sync_status: "PENDING",
        created_at: "2026-12-24T00:00:00Z",
        updated_at: "2026-12-24T00:00:00Z",
      },
    ]);
    vi.spyOn(client, "get_promo_impact").mockResolvedValue({
      promotion_id: "p1000000-0000-4000-8000-000000000001",
      promotion_title_ar: "عرض مشرف",
      branch_id: MOCK_IDS.branchAlpha01,
      baseline_status: "BASELINE_NOT_FROZEN",
      causal_disclaimer_ar: "تقدير مقارن مع متوسط الأسابيع السابقة قبل العرض؛ ولا يُعدّ أثرًا سببيًا مؤكدًا.",
      limitations_ar: ["لم تُجمّد لقطة التوقع الأساسي بعد."],
      campaign_starts_at: "2026-12-25T00:00:00Z",
      campaign_ends_at: "2027-01-05T00:00:00Z",
      comparison_through_utc: "2026-12-30T09:00:00Z",
      is_campaign_ongoing: true,
      evaluated_at: "2026-12-30T09:00:00Z",
    });
    expect(admin).toBeDefined();
    render_panel(client);

    await waitFor(() => {
      expect(screen.getByTestId("promo-impact-panel")).toBeInTheDocument();
    });
    expect(
      screen.queryByRole("button", { name: /احفظ المعدل/ }),
    ).not.toBeInTheDocument();
  });

  it("renders isolated error state without exposing Migration 017 on API failure", async () => {
    const client = make_client("RESTAURANT_ADMIN");
    vi.spyOn(client, "list_promotions").mockResolvedValue([
      {
        id: "p1000000-0000-4000-8000-000000000002",
        title_ar: "عرض خطأ",
        title_en: null,
        description_ar: null,
        discount_type: "PERCENTAGE",
        discount_value: "10.000",
        currency: "YER",
        starts_at: "2026-12-25T00:00:00Z",
        ends_at: "2027-01-05T00:00:00Z",
        is_active: true,
        version: 1,
        item_ids: [],
        integration_ids: [],
        sync_status: "PENDING",
        created_at: "2026-12-24T00:00:00Z",
        updated_at: "2026-12-24T00:00:00Z",
      },
    ]);
    vi.spyOn(client, "get_promo_impact").mockRejectedValue(
      new ApiError({
        status: 500,
        code: "HTTP_ERROR",
        endpoint: "/api/v1/promotions/p1000000-0000-4000-8000-000000000002/impact",
        detail: "relation promotion_baseline_snapshots does not exist",
      }),
    );
    render_panel(client);

    await waitFor(() => {
      expect(screen.getByText(/تعذّر تحميل قياس أثر العرض/)).toBeInTheDocument();
    });
    expect(screen.getByText(/تعذّر تحميل بيانات أثر العروض حاليًا/)).toBeInTheDocument();
    expect(screen.queryByText(/Migration 017/)).not.toBeInTheDocument();
  });
});
