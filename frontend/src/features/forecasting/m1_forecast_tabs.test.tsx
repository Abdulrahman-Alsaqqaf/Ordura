import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/api_error";
import type {
  CatalogMappingHealthResponse,
  PartnerCommercialScorecardResponse,
} from "@/api/api_types";
import { AppProviders } from "@/app/app_providers";
import { ForecastPage } from "@/features/forecasting/forecast_page";
import { LiveInsights } from "@/features/forecasting/live_insights";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

function make_admin_client(): MockApiClient {
  return new MockApiClient({
    initialUser: {
      id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "مطعم القلعة",
      email: "admin@ordura.example",
      full_name: "مدير مطعم",
      role: "RESTAURANT_ADMIN",
      is_active: true,
      assigned_branch_ids: [MOCK_IDS.branchAlpha01],
    },
  });
}

function render_live_insights(client: MockApiClient) {
  const queryClient = create_query_client();
  const router = createMemoryRouter(
    [
      { path: "/forecasting", element: <LiveInsights /> },
      { path: "/catalog/mappings", element: <div>شاشة ربط الأصناف</div> },
    ],
    { initialEntries: ["/forecasting"] },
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

const SAMPLE_SCORECARD: PartnerCommercialScorecardResponse = {
  branch_id: MOCK_IDS.branchAlpha01,
  branch_code: "BR-01",
  branch_name: "الفرع الرئيسي",
  currency: "YER",
  timezone: "Asia/Aden",
  days: 30,
  window_start: "2026-11-30",
  window_end: "2026-12-29",
  data_mode: "live",
  training_excluded_from_aging: true,
  generated_at: "2026-12-29T12:00:00Z",
  comparison_available: true,
  comparison_insufficient_reason: null,
  comparison_drivers: [
    {
      driver_code: "COMMISSION",
      title_ar: "نقص اتفاق تسوية مفعّل لبعض الشركاء",
      summary_ar: "بعض الشركاء لا يمتلكون اتفاق عمولة مفعّلاً.",
    },
  ],
  partners: [
    {
      partner_integration_id: "int-a",
      partner_source_code: "mock_partner_a",
      partner_name: "وصّلي",
      eligible_orders_count: 10,
      cancelled_orders_count: 1,
      cancellation_numerator: 1,
      cancellation_denominator: 11,
      cancellation_rate: 0.0909,
      restaurant_sales_yer: "30000.000",
      aov_yer: "3000.000",
      commission_status: "estimated",
      commission_rate: "15.00",
      estimated_commission_yer: "4500.000",
      estimated_net_revenue_yer: "25500.000",
      unsettled_balance_aging: {
        bucket_0_7_days_yer: "10000.000",
        bucket_8_15_days_yer: "5000.000",
        bucket_16_30_days_yer: "2000.000",
        bucket_over_30_days_yer: "1000.000",
        total_unsettled_yer: "18000.000",
        unclaimed_orders_count: 4,
        unclaimed_orders_amount_yer: "12000.000",
        open_settlements_count: 1,
        open_settlements_remaining_yer: "6000.000",
        draft_settlements_count: 1,
        approved_settlements_count: 0,
        partially_paid_settlements_count: 0,
      },
    },
    {
      partner_integration_id: "int-b",
      partner_source_code: "mock_partner_b",
      partner_name: "لقمة",
      eligible_orders_count: 8,
      cancelled_orders_count: 2,
      cancellation_numerator: 2,
      cancellation_denominator: 10,
      cancellation_rate: 0.2,
      restaurant_sales_yer: "32000.000",
      aov_yer: "4000.000",
      commission_status: "unavailable",
      commission_rate: null,
      estimated_commission_yer: null,
      estimated_net_revenue_yer: null,
      unsettled_balance_aging: {
        bucket_0_7_days_yer: "4000.000",
        bucket_8_15_days_yer: "0.000",
        bucket_16_30_days_yer: "0.000",
        bucket_over_30_days_yer: "0.000",
        total_unsettled_yer: "4000.000",
        unclaimed_orders_count: 1,
        unclaimed_orders_amount_yer: "4000.000",
        open_settlements_count: 0,
        open_settlements_remaining_yer: "0.000",
        draft_settlements_count: 0,
        approved_settlements_count: 0,
        partially_paid_settlements_count: 0,
      },
    },
  ],
};

const SAMPLE_MAPPING_HEALTH: CatalogMappingHealthResponse = {
  generated_at: "2026-12-29T12:00:00Z",
  total_targeted_pairs: 4,
  total_mapped_pairs: 3,
  total_unmapped_pairs: 1,
  overall_unmapped_rate: 0.25,
  channels: [
    {
      branch_id: MOCK_IDS.branchAlpha01,
      branch_code: "BR-01",
      branch_name: "الفرع الرئيسي",
      partner_integration_id: "int-a",
      partner_source_code: "mock_partner_a",
      partner_name: "وصّلي",
      external_store_ids: ["EXT-A-1"],
      targeted_active_items_count: 4,
      mapped_items_count: 3,
      unmapped_items_count: 1,
      unmapped_rate: 0.25,
      unmapped_items: [
        {
          item_id: "item-unmapped-1",
          sku: "SKU-ZURBIAN",
          name: "زربيان لحم",
          category: "الأرز",
          partner_integration_id: "int-a",
          partner_name: "وصّلي",
          branch_id: MOCK_IDS.branchAlpha01,
          branch_name: "الفرع الرئيسي",
        },
      ],
    },
  ],
};

describe("M1 Forecast & Performance Tabs (Quality, Partner Scorecard, Mapping Health)", () => {
  it("renders ForecastQualityCard (MAE/WAPE + INSUFFICIENT_DATA), switches to Scorecard (estimated & unavailable + aging), and switches to Mapping Health", async () => {
    const user = userEvent.setup();
    const client = make_admin_client();
    vi.spyOn(client, "get_item_insights").mockResolvedValue({
      through: "2026-12-28",
      orders: 12,
      data_freshness_at: "2026-12-28T10:00:00Z",
      evaluation: {
        status: "INSUFFICIENT_DATA",
        winning_model: "SeasonalNaive(7)",
        baseline_model: "SeasonalNaive(7)",
        mae: null,
        wape: null,
        baseline_mae: null,
        baseline_wape: null,
        beats_baseline: null,
        evaluated_points: 0,
        confidence_level: "INSUFFICIENT_DATA",
        insufficient_data_reason: "لا توجد عينة نشطة كافية لتقييم النموذج خارج العينة.",
        data_freshness_at: "2026-12-28T10:00:00Z",
        rationale: null,
      },
      items: [
        {
          name: "مندي دجاج",
          sku: "SKU-MANDI",
          category: "STAR",
          sold: 45,
          recent: 12,
          prior: 10,
          daily: [2, 3, 2, 4, 3, 2, 2],
          advice: "حافظ على السعر",
          winning_model: "SeasonalNaive(7)",
          baseline_model: "SeasonalNaive(7)",
          mae: 1.25,
          wape: 0.184,
          beats_baseline: false,
          confidence_level: "HIGH",
          insufficient_data_reason: null,
        },
      ],
    });
    vi.spyOn(client, "get_partner_scorecard").mockResolvedValue(SAMPLE_SCORECARD);
    vi.spyOn(client, "get_catalog_mapping_health").mockResolvedValue(SAMPLE_MAPPING_HEALTH);

    render_live_insights(client);

    // Tab 1: Forecast Quality Card with INSUFFICIENT_DATA banner + per-item MAE/WAPE
    const qualityCard = await screen.findByTestId("forecast-quality-card");
    expect(qualityCard).toHaveTextContent("SeasonalNaive(7)");
    expect(screen.getByTestId("forecast-insufficient-banner")).toHaveTextContent(
      "لا توجد عينة نشطة كافية لتقييم النموذج خارج العينة.",
    );
    expect(screen.getByText(/MAE 1\.25 · WAPE 18\.4٪/)).toBeInTheDocument();

    // Tab 2: Partner Commercial Scorecard & Unsettled Balance Aging
    await user.click(screen.getByRole("tab", { name: "أداء الشركاء والمستحقات" }));
    const panel = await screen.findByTestId("partner-scorecard-panel");
    expect(panel).toHaveTextContent("وصّلي");
    expect(panel).toHaveTextContent("لقمة");
    expect(panel).toHaveTextContent("عمولة تقديرية 15.00٪");
    expect(panel).toHaveTextContent("غير متوفر (لا يوجد اتفاق تسوية مفعّل)");
    expect(panel).toHaveTextContent("1 / 11");
    expect(panel).toHaveTextContent("2 / 10");
    expect(screen.getByTestId("unsettled-balance-aging-card")).toHaveTextContent("18,000 ر.ي");

    // Tab 3: Catalog Mapping Health + link to /catalog/mappings
    await user.click(screen.getByRole("tab", { name: "صحة ربط الكتالوج" }));
    const mapPanel = await screen.findByTestId("mapping-health-panel");
    expect(mapPanel).toHaveTextContent("1 غير مربوط (25.0٪)");
    expect(mapPanel).toHaveTextContent("زربيان لحم");
    expect(mapPanel).toHaveTextContent("SKU-ZURBIAN");

    await user.click(screen.getByRole("link", { name: /الانتقال لربط الأصناف/ }));
    expect(await screen.findByText("شاشة ربط الأصناف")).toBeInTheDocument();
  });

  it("displays permission guard on 403 for Partner Scorecard and clean empty state when all items mapped", async () => {
    const user = userEvent.setup();
    const client = make_admin_client();
    vi.spyOn(client, "get_item_insights").mockResolvedValue({
      through: "2026-12-28",
      orders: 0,
      items: [],
    });
    vi.spyOn(client, "get_partner_scorecard").mockRejectedValue(
      new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint: "/api/v1/insights/partner-scorecard",
        detail: "Forbidden",
      }),
    );
    vi.spyOn(client, "get_catalog_mapping_health").mockResolvedValue({
      ...SAMPLE_MAPPING_HEALTH,
      total_mapped_pairs: 4,
      total_unmapped_pairs: 0,
      overall_unmapped_rate: 0,
      channels: [
        {
          ...SAMPLE_MAPPING_HEALTH.channels[0]!,
          mapped_items_count: 4,
          unmapped_items_count: 0,
          unmapped_rate: 0,
          unmapped_items: [],
        },
      ],
    });

    render_live_insights(client);

    await user.click(await screen.findByRole("tab", { name: "أداء الشركاء والمستحقات" }));
    expect(await screen.findByTestId("partner-scorecard-forbidden")).toHaveTextContent(
      "لا تملك صلاحية عرض الأداء المالي للشركاء",
    );

    await user.click(screen.getByRole("tab", { name: "صحة ربط الكتالوج" }));
    await waitFor(() => {
      expect(screen.getByTestId("mapping-health-all-mapped")).toHaveTextContent(
        "0 أصناف غير مربوطة",
      );
    });
  });

  it("hides Scorecard and Mapping Health tabs inside ForecastPage in live mode (zero static-UUID calls) while keeping them in mock/demo mode", async () => {
    const user = userEvent.setup();

    // 1. Live mode (?source=training renders ForecastPage): must NOT expose M1 tabs or call live API with static demo branchId
    const liveClient = new MockApiClient({
      initialUser: {
        id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        tenant_id: "1d52a8c4-babb-4448-9b08-e3809e6d7d3b",
        tenant_name: "الشيباني جولدن",
        email: "admin@shaibani.example",
        full_name: "مدير مطعم",
        role: "RESTAURANT_ADMIN",
        is_active: true,
        assigned_branch_ids: [],
      },
    });
    const liveScorecardSpy = vi.spyOn(liveClient, "get_partner_scorecard");
    const liveMappingSpy = vi.spyOn(liveClient, "get_catalog_mapping_health");

    const liveRouter = createMemoryRouter(
      [{ path: "/forecasting", element: <ForecastPage /> }],
      { initialEntries: ["/forecasting?source=training"] },
    );
    const { unmount } = render(
      <AppProviders
        env={{ dataMode: "live", apiBaseUrl: "https://api.example", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={liveClient}
      >
        <RouterProvider router={liveRouter} />
      </AppProviders>,
    );

    expect(await screen.findByTestId("forecast-quality-card")).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "أداء الشركاء والمستحقات" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "صحة ربط الكتالوج" })).not.toBeInTheDocument();
    expect(liveScorecardSpy).not.toHaveBeenCalled();
    expect(liveMappingSpy).not.toHaveBeenCalled();
    unmount();

    // 2. Mock/demo mode (/demo): all 3 tabs remain available and functional
    const demoClient = new MockApiClient({
      initialUser: {
        id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
        tenant_id: "ad54b973-6d2a-5df3-b211-8d523c5cce1e",
        tenant_name: "الشيباني جولدن",
        email: "demo@shaibani.example",
        full_name: "مدير تجريبي",
        role: "RESTAURANT_ADMIN",
        is_active: true,
        assigned_branch_ids: ["77eb226a-1f54-5dbf-b198-7c1722a33287"],
      },
    });
    vi.spyOn(demoClient, "get_partner_scorecard").mockResolvedValue(SAMPLE_SCORECARD);
    vi.spyOn(demoClient, "get_catalog_mapping_health").mockResolvedValue(SAMPLE_MAPPING_HEALTH);

    const demoRouter = createMemoryRouter(
      [{ path: "/forecasting", element: <ForecastPage /> }],
      { initialEntries: ["/forecasting"] },
    );
    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={demoClient}
      >
        <RouterProvider router={demoRouter} />
      </AppProviders>,
    );

    expect(await screen.findByRole("tab", { name: "التنبؤ وجودة النماذج" })).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "أداء الشركاء والمستحقات" }));
    expect(await screen.findByTestId("partner-scorecard-panel")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "صحة ربط الكتالوج" }));
    expect(await screen.findByTestId("mapping-health-panel")).toBeInTheDocument();
  });
});
