import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/api_error";
import type { BranchDaypartInsightsResponse } from "@/api/api_types";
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

const SAMPLE_DAYPARTS: BranchDaypartInsightsResponse = {
  branch_id: MOCK_IDS.branchAlpha01,
  branch_code: "BR-01",
  branch_name: "الفرع الرئيسي",
  timezone: "Asia/Aden",
  operating_hours_source: "OBSERVED_ORDERS",
  window_start: "2026-07-02",
  window_end: "2026-12-28",
  history_days: 180,
  horizon_days: 7,
  baseline_model: "SeasonalNaive(7)",
  data_mode: "live",
  is_training_overlay: false,
  total_eligible_orders: 120,
  data_freshness_at: "2026-12-28T20:15:00Z",
  generated_at: "2026-12-29T12:00:00Z",
  dayparts: [
    {
      daypart_code: "MORNING",
      label_ar: "الصباح",
      start_hour_local: 6,
      end_hour_local: 11,
      window_label_local: "06:00–11:59",
      status: "INACTIVE_WINDOW",
      model_name: "SeasonalNaive(7)",
      observed_orders_count: 0,
      observed_order_share_pct: 0,
      active_days_count: 0,
      next_day_forecast: null,
      seven_day_forecast_total: null,
      horizon_forecast_total: null,
      mae: null,
      wape: null,
      evaluated_points: 0,
      confidence_level: "INSUFFICIENT_DATA",
      insufficient_data_reason: "فترة غير نشطة — لم يستقبل الفرع طلبات مؤهلة خلال هذه الفترة.",
      data_freshness_at: null,
      daily_forecast: [],
      top_items: [],
    },
    {
      daypart_code: "LUNCH",
      label_ar: "الغداء",
      start_hour_local: 12,
      end_hour_local: 15,
      window_label_local: "12:00–15:59",
      status: "INSUFFICIENT_DATA",
      model_name: "SeasonalNaive(7)",
      observed_orders_count: 8,
      observed_order_share_pct: 6.67,
      active_days_count: 5,
      next_day_forecast: null,
      seven_day_forecast_total: null,
      horizon_forecast_total: null,
      mae: null,
      wape: null,
      evaluated_points: 0,
      confidence_level: "INSUFFICIENT_DATA",
      insufficient_data_reason: "فترة الغداء تحتوي 5 أيام نشاط فقط (الحد الأدنى 14 يومًا).",
      data_freshness_at: "2026-12-20T10:00:00Z",
      daily_forecast: [],
      top_items: [],
    },
    {
      daypart_code: "AFTERNOON",
      label_ar: "العصر",
      start_hour_local: 16,
      end_hour_local: 18,
      window_label_local: "16:00–18:59",
      status: "INACTIVE_WINDOW",
      model_name: "SeasonalNaive(7)",
      observed_orders_count: 0,
      observed_order_share_pct: 0,
      active_days_count: 0,
      next_day_forecast: null,
      seven_day_forecast_total: null,
      horizon_forecast_total: null,
      mae: null,
      wape: null,
      evaluated_points: 0,
      confidence_level: "INSUFFICIENT_DATA",
      insufficient_data_reason: "فترة غير نشطة.",
      data_freshness_at: null,
      daily_forecast: [],
      top_items: [],
    },
    {
      daypart_code: "DINNER",
      label_ar: "العشاء",
      start_hour_local: 19,
      end_hour_local: 22,
      window_label_local: "19:00–22:59",
      status: "OK",
      model_name: "SeasonalNaive(7)",
      observed_orders_count: 92,
      observed_order_share_pct: 76.67,
      active_days_count: 45,
      next_day_forecast: 4.0,
      seven_day_forecast_total: 29.0,
      horizon_forecast_total: 29.0,
      mae: 0.75,
      wape: 0.185,
      evaluated_points: 60,
      confidence_level: "HIGH",
      insufficient_data_reason: null,
      data_freshness_at: "2026-12-28T19:00:00Z",
      daily_forecast: [
        { forecast_date: "2026-12-29", predicted_orders: 4.0, is_yemen_weekend: false },
      ],
      top_items: [
        {
          sku: "BROAST-01",
          name: "بروست دجاج",
          category: "البروست",
          observed_quantity: 140,
          active_days: 45,
          status: "OK",
          next_day_forecast: 6.0,
          seven_day_forecast_total: 42.0,
          horizon_forecast_total: 42.0,
          mae: 0.8,
          wape: 0.16,
          insufficient_data_reason: null,
        },
      ],
    },
    {
      daypart_code: "LATE_NIGHT",
      label_ar: "آخر الليل",
      start_hour_local: 23,
      end_hour_local: 5,
      window_label_local: "23:00–05:59",
      status: "OK",
      model_name: "SeasonalNaive(7)",
      observed_orders_count: 20,
      observed_order_share_pct: 16.67,
      active_days_count: 20,
      next_day_forecast: 1.0,
      seven_day_forecast_total: 7.0,
      horizon_forecast_total: 7.0,
      mae: 0.25,
      wape: 0.22,
      evaluated_points: 21,
      confidence_level: "MEDIUM",
      insufficient_data_reason: null,
      data_freshness_at: "2026-12-28T20:15:00Z",
      daily_forecast: [],
      top_items: [],
    },
  ],
  channel_comparison: {
    comparison_available: true,
    comparison_insufficient_reason: null,
    total_eligible_orders: 120,
    active_partners_count: 2,
    summary_insights_ar: [
      "يتصدّر وصّلي حجم الطلبات بحصة 60.0٪ (72 طلبًا) مقابل لقمة بحصة 40.0٪ (48 طلبًا).",
    ],
    channels: [
      {
        partner_integration_id: "int-a",
        partner_source_code: "mock_partner_a",
        partner_name: "وصّلي",
        orders_count: 72,
        order_share_pct: 60.0,
        active_days_count: 40,
        avg_daily_orders: 0.4,
        avg_active_day_orders: 1.8,
        peak_daypart_code: "DINNER",
        peak_daypart_label_ar: "العشاء",
        daypart_breakdown: [
          {
            daypart_code: "DINNER",
            label_ar: "العشاء",
            orders_count: 55,
            partner_daypart_share_pct: 76.39,
            daypart_channel_share_pct: 59.78,
            avg_daily_orders: 0.31,
          },
        ],
      },
      {
        partner_integration_id: "int-b",
        partner_source_code: "mock_partner_b",
        partner_name: "لقمة",
        orders_count: 48,
        order_share_pct: 40.0,
        active_days_count: 35,
        avg_daily_orders: 0.27,
        avg_active_day_orders: 1.37,
        peak_daypart_code: "DINNER",
        peak_daypart_label_ar: "العشاء",
        daypart_breakdown: [
          {
            daypart_code: "DINNER",
            label_ar: "العشاء",
            orders_count: 37,
            partner_daypart_share_pct: 77.08,
            daypart_channel_share_pct: 40.22,
            avg_daily_orders: 0.21,
          },
        ],
      },
    ],
  },
};

describe("M1 Daypart Forecasting & Channel Comparison Tab (IE-DF-003 / IE-DF-004)", () => {
  it("loads lazily ONLY when tab is clicked, renders 5 Asia/Aden dayparts (OK, INSUFFICIENT_DATA, INACTIVE_WINDOW), MAE/WAPE, top items, and Channel Comparison", async () => {
    const user = userEvent.setup();
    const client = make_admin_client();
    vi.spyOn(client, "get_item_insights").mockResolvedValue({
      through: "2026-12-28",
      orders: 120,
      items: [],
    });
    const daypartSpy = vi.spyOn(client, "get_daypart_insights").mockResolvedValue(SAMPLE_DAYPARTS);

    const router = createMemoryRouter([{ path: "/forecasting", element: <LiveInsights /> }], {
      initialEntries: ["/forecasting"],
    });
    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={client}
      >
        <RouterProvider router={router} />
      </AppProviders>,
    );

    const tab = await screen.findByRole("tab", { name: "فترات العمل والقنوات" });
    // Lazy guarantee: ZERO calls before opening the tab
    expect(daypartSpy).not.toHaveBeenCalled();

    await user.click(tab);
    const panel = await screen.findByTestId("daypart-forecast-panel");
    expect(daypartSpy).toHaveBeenCalledTimes(1);

    expect(screen.getByTestId("daypart-card-MORNING")).toHaveTextContent("فترة غير نشطة");
    expect(screen.getByTestId("daypart-card-LUNCH")).toHaveTextContent("بيانات غير كافية");
    expect(screen.getByTestId("daypart-card-DINNER")).toHaveTextContent("MAE 0.75 · WAPE 18.5٪");
    expect(screen.getByTestId("daypart-card-DINNER")).toHaveTextContent("بروست دجاج");
    expect(screen.getByTestId("daypart-card-LATE_NIGHT")).toHaveTextContent("23:00–05:59");

    const ccCard = screen.getByTestId("daypart-channel-comparison-card");
    expect(ccCard).toHaveTextContent("وصّلي");
    expect(ccCard).toHaveTextContent("لقمة");
    expect(ccCard).toHaveTextContent("60.0٪");
    expect(panel).not.toHaveTextContent(/MAPE/i);
  });

  it("displays insufficient channel comparison message cleanly and isolates 403 error without breaking Tab 1", async () => {
    const user = userEvent.setup();
    const client = make_admin_client();
    vi.spyOn(client, "get_item_insights").mockResolvedValue({
      through: "2026-12-28",
      orders: 10,
      items: [],
    });
    vi.spyOn(client, "get_daypart_insights").mockResolvedValueOnce({
      ...SAMPLE_DAYPARTS,
      channel_comparison: {
        comparison_available: false,
        comparison_insufficient_reason:
          "تتطلب مقارنة قنوات التوصيل وجود شريكَي توصيل نشطَين على الأقل.",
        total_eligible_orders: 10,
        active_partners_count: 1,
        summary_insights_ar: [],
        channels: [SAMPLE_DAYPARTS.channel_comparison.channels[0]!],
      },
    });

    const router = createMemoryRouter([{ path: "/forecasting", element: <LiveInsights /> }], {
      initialEntries: ["/forecasting"],
    });
    const { unmount } = render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={client}
      >
        <RouterProvider router={router} />
      </AppProviders>,
    );

    await user.click(await screen.findByRole("tab", { name: "فترات العمل والقنوات" }));
    expect(await screen.findByTestId("daypart-channel-comparison-unavailable")).toHaveTextContent(
      "شريكَي توصيل نشطَين",
    );
    unmount();

    // 403 isolation: tab shows localized forbidden card while Tab 1 still works
    const client403 = make_admin_client();
    vi.spyOn(client403, "get_item_insights").mockResolvedValue({
      through: "2026-12-28",
      orders: 10,
      items: [],
    });
    vi.spyOn(client403, "get_daypart_insights").mockRejectedValue(
      new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint: "/api/v1/insights/dayparts",
        detail: "Branch access denied",
      }),
    );

    const router403 = createMemoryRouter([{ path: "/forecasting", element: <LiveInsights /> }], {
      initialEntries: ["/forecasting"],
    });
    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={client403}
      >
        <RouterProvider router={router403} />
      </AppProviders>,
    );

    await user.click(await screen.findByRole("tab", { name: "فترات العمل والقنوات" }));
    expect(await screen.findByTestId("daypart-insights-forbidden")).toHaveTextContent(
      "لا تملك صلاحية عرض توقعات فترات العمل",
    );
    // Switch back to Tab 1 -> primary forecast page unaffected
    await user.click(screen.getByRole("tab", { name: "التنبؤ وجودة النماذج" }));
    expect(await screen.findByText(/10 طلبًا مسلّمًا للمندوب/)).toBeInTheDocument();
  });

  it("hides the Dayparts tab inside ForecastPage in live mode (?source=training) and shows synthetic demo disclaimer in mock/demo mode", async () => {
    const user = userEvent.setup();

    // Live mode (?source=training) -> NO dayparts tab & ZERO calls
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
    const liveSpy = vi.spyOn(liveClient, "get_daypart_insights");
    const liveRouter = createMemoryRouter([{ path: "/forecasting", element: <ForecastPage /> }], {
      initialEntries: ["/forecasting?source=training"],
    });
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
    expect(screen.queryByRole("tab", { name: "فترات العمل والقنوات" })).not.toBeInTheDocument();
    expect(liveSpy).not.toHaveBeenCalled();
    unmount();

    // Mock/demo mode -> tab shown + explicit synthetic disclaimer banner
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
    vi.spyOn(demoClient, "get_daypart_insights").mockResolvedValue({
      ...SAMPLE_DAYPARTS,
      is_training_overlay: true,
    });
    const demoRouter = createMemoryRouter([{ path: "/forecasting", element: <ForecastPage /> }], {
      initialEntries: ["/forecasting"],
    });
    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={demoClient}
      >
        <RouterProvider router={demoRouter} />
      </AppProviders>,
    );

    await user.click(await screen.findByRole("tab", { name: "فترات العمل والقنوات" }));
    expect(await screen.findByTestId("daypart-demo-disclaimer")).toHaveTextContent(
      "تلخيص بيانات عرض اصطناعية",
    );
    expect(screen.getByTestId("daypart-forecast-panel")).toHaveTextContent("توقيت اليمن");
    expect(screen.getByTestId("daypart-forecast-panel")).not.toHaveTextContent("Asia/Aden");
  });

  it("enforces explicit source validation (?source=unknown fails closed to connected) and renders unified 5 dayparts with INACTIVE_WINDOW in ForecastPage", async () => {
    const user = userEvent.setup();
    const scopedTenantId = "1d52a8c4-babb-4448-9b08-e3809e6d7d3b";
    const scopedBranchId = "17a07cc0-2bf1-4758-bf68-e5912b2a8958";
    const client = new MockApiClient({
      initialUser: {
        id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        tenant_id: scopedTenantId,
        tenant_name: "الشيباني جولدن",
        email: "admin@shaibani.example",
        full_name: "مدير مطعم",
        role: "RESTAURANT_ADMIN",
        is_active: true,
        assigned_branch_ids: [],
      },
    });
    vi.spyOn(client, "list_branches").mockResolvedValue([
      { id: scopedBranchId, code: "SANAA-01", name: "فرع سعوان", city: "صنعاء", district: "سعوان", is_active: true },
    ]);
    const itemsSpy = vi.spyOn(client, "get_item_insights").mockResolvedValue({
      through: "2026-12-30",
      orders: 0,
      items: [],
    });
    const daypartSpy = vi.spyOn(client, "get_daypart_insights").mockResolvedValue(SAMPLE_DAYPARTS);

    // 1. Unknown ?source=rogue MUST fail closed to connected (includeTraining = false)
    const rogueRouter = createMemoryRouter([{ path: "/forecasting", element: <LiveInsights /> }], {
      initialEntries: ["/forecasting?source=rogue"],
    });
    const { unmount } = render(
      <AppProviders
        env={{ dataMode: "live", apiBaseUrl: "https://api.example", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={client}
      >
        <RouterProvider router={rogueRouter} />
      </AppProviders>,
    );

    expect(await screen.findByTestId("invalid-source-fallback-notice")).toBeInTheDocument();
    expect(await screen.findByTestId("insights-source-badge")).toHaveTextContent("بيانات حية متصلة");
    expect(itemsSpy).toHaveBeenCalledWith(scopedBranchId, expect.anything(), false);
    await user.click(screen.getByRole("tab", { name: "فترات العمل والقنوات" }));
    await screen.findByTestId("daypart-forecast-panel");
    expect(daypartSpy).toHaveBeenCalledWith(
      expect.objectContaining({ branch_id: scopedBranchId, include_training: false }),
      expect.anything(),
    );
    unmount();

    // 2. ForecastPage renders all 5 canonical Yemen dayparts (including LATE_NIGHT as inactive)
    const demoRouter = createMemoryRouter([{ path: "/forecasting", element: <ForecastPage /> }], {
      initialEntries: ["/forecasting?source=training"],
    });
    render(
      <AppProviders
        env={{ dataMode: "live", apiBaseUrl: "https://api.example", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={client}
      >
        <RouterProvider router={demoRouter} />
      </AppProviders>,
    );

    const daypartsBlock = await screen.findByTestId("forecast-page-dayparts");
    expect(daypartsBlock).toHaveTextContent("توقيت اليمن");
    for (const code of ["MORNING", "LUNCH", "AFTERNOON", "DINNER", "LATE_NIGHT"]) {
      expect(screen.getByTestId(`forecast-page-daypart-${code}`)).toBeInTheDocument();
    }
    expect(screen.getByTestId("forecast-page-daypart-LATE_NIGHT")).toHaveTextContent("فترة غير نشطة");
  });

  it("MockApiClient.get_daypart_insights reconciles channel totals and avoids contradictory 180-vs-14 messages", async () => {
    const { create_sanaa_demo_dataset } = await import("@/mocks/sanaa_seed");
    const dataset = create_sanaa_demo_dataset();
    const account = dataset.accounts.find((a) => a.user.role === "RESTAURANT_ADMIN")!;
    const branch = dataset.branches.find((b) => b.tenantId === account.user.tenant_id)!;
    const client = new MockApiClient({ dataset, initialUser: account.user });

    const res = await client.get_daypart_insights({
      branch_id: branch.branch.id,
      horizon_days: 7,
      include_training: true,
    });

    expect(res.timezone).toBe("Asia/Aden");
    expect(res.dayparts.map((d) => d.daypart_code)).toEqual([
      "MORNING",
      "LUNCH",
      "AFTERNOON",
      "DINNER",
      "LATE_NIGHT",
    ]);
    // LATE_NIGHT must remain INACTIVE_WINDOW (zero fabricated late-night orders)
    const lateNight = res.dayparts.find((d) => d.daypart_code === "LATE_NIGHT")!;
    expect(lateNight.status).toBe("INACTIVE_WINDOW");
    expect(lateNight.observed_orders_count).toBe(0);

    // Channel totals must match total_eligible_orders & daypart sum exactly
    const dpSum = res.dayparts.reduce((acc, d) => acc + d.observed_orders_count, 0);
    const chSum = res.channel_comparison.channels.reduce((acc, c) => acc + c.orders_count, 0);
    expect(dpSum).toBe(res.total_eligible_orders);
    expect(chSum).toBe(res.total_eligible_orders);

    // Never emit contradictory "يحتوي 180 أيام نشاط فقط؛ يتطلب ... 14" message
    for (const dp of res.dayparts) {
      if (dp.active_days_count >= 14 && dp.insufficient_data_reason) {
        expect(dp.insufficient_data_reason).not.toMatch(/أيام نشاط فقط/);
      }
    }
  });

  it("discloses the non-overlapping temporal partition accurately across LiveInsights, Dayparts, and Scorecard without claiming Live supersedes SIM on overlapping dates", async () => {
    const user = userEvent.setup();
    const scopedTenantId = "1d52a8c4-babb-4448-9b08-e3809e6d7d3b";
    const scopedBranchId = "17a07cc0-2bf1-4758-bf68-e5912b2a8958";
    const client = new MockApiClient({
      initialUser: {
        id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        tenant_id: scopedTenantId,
        tenant_name: "الشيباني جولدن",
        email: "admin@shaibani.example",
        full_name: "مدير مطعم",
        role: "RESTAURANT_ADMIN",
        is_active: true,
        assigned_branch_ids: [],
      },
    });
    vi.spyOn(client, "list_branches").mockResolvedValue([
      { id: scopedBranchId, code: "SANAA-01", name: "فرع سعوان", city: "صنعاء", district: "سعوان", is_active: true },
    ]);
    vi.spyOn(client, "get_item_insights").mockResolvedValue({
      through: "2026-12-30",
      orders: 2150,
      items: [],
    });
    vi.spyOn(client, "get_daypart_insights").mockResolvedValue({
      ...SAMPLE_DAYPARTS,
      data_mode: "combined_training",
      is_training_overlay: true,
    });
    vi.spyOn(client, "get_partner_scorecard").mockResolvedValue({
      branch_id: scopedBranchId,
      branch_code: "SANAA-01",
      branch_name: "فرع سعوان",
      currency: "YER",
      timezone: "Asia/Aden",
      days: 30,
      window_start: "2026-12-01",
      window_end: "2026-12-30",
      data_mode: "combined_training",
      training_excluded_from_aging: true,
      generated_at: "2026-12-30T12:00:00Z",
      comparison_available: false,
      comparison_insufficient_reason: "عينة غير كافية.",
      comparison_drivers: [],
      partners: [
        {
          partner_integration_id: "int-a",
          partner_source_code: "mock_partner_a",
          partner_name: "وصّلي",
          eligible_orders_count: 100,
          cancelled_orders_count: 0,
          cancellation_numerator: 0,
          cancellation_denominator: 100,
          cancellation_rate: 0,
          restaurant_sales_yer: "250000.000",
          aov_yer: "2500.000",
          commission_status: "unavailable",
          commission_rate: null,
          estimated_commission_yer: null,
          estimated_net_revenue_yer: null,
          unsettled_balance_aging: {
            bucket_0_7_days_yer: "0.000",
            bucket_8_15_days_yer: "0.000",
            bucket_16_30_days_yer: "0.000",
            bucket_over_30_days_yer: "0.000",
            total_unsettled_yer: "0.000",
            unclaimed_orders_count: 0,
            unclaimed_orders_amount_yer: "0.000",
            open_settlements_count: 0,
            open_settlements_remaining_yer: "0.000",
            draft_settlements_count: 0,
            approved_settlements_count: 0,
            partially_paid_settlements_count: 0,
          },
        },
      ],
    });

    const router = createMemoryRouter([{ path: "/forecasting", element: <LiveInsights /> }], {
      initialEntries: ["/forecasting?source=combined"],
    });
    render(
      <AppProviders
        env={{ dataMode: "live", apiBaseUrl: "https://api.example", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={client}
      >
        <RouterProvider router={router} />
      </AppProviders>,
    );

    const notice = await screen.findByTestId("combined-reconciliation-notice");
    expect(notice).toHaveTextContent("2026-07-02");
    expect(notice).toHaveTextContent("2026-12-28");
    expect(notice).toHaveTextContent("توقيت اليمن");
    expect(notice).toHaveTextContent("لا يمثل مبيعات فعلية");
    expect(notice).not.toHaveTextContent("تتقدم المبيعات الحية");
    expect(notice).not.toHaveTextContent("الأيام المتقاطعة");
    expect(notice).not.toHaveTextContent("Asia/Aden");

    // Dayparts tab discloses exact non-overlapping temporal partition
    await user.click(screen.getByRole("tab", { name: "فترات العمل والقنوات" }));
    const daypartDisclaimer = await screen.findByTestId("daypart-demo-disclaimer");
    expect(daypartDisclaimer).toHaveTextContent("2026-07-02");
    expect(daypartDisclaimer).toHaveTextContent("2026-12-28");
    expect(daypartDisclaimer).toHaveTextContent("توقيت اليمن");
    expect(daypartDisclaimer).toHaveTextContent("لا يمثل مبيعات فعلية");
    expect(daypartDisclaimer).not.toHaveTextContent("Asia/Aden");

    // Scorecard tab discloses exact non-overlapping temporal partition & aging separation
    await user.click(screen.getByRole("tab", { name: "أداء الشركاء والمستحقات" }));
    const scorecardNotice = await screen.findByTestId("scorecard-training-badge");
    expect(scorecardNotice).toHaveTextContent("2026-07-02");
    expect(scorecardNotice).toHaveTextContent("2026-12-28");
    expect(scorecardNotice).toHaveTextContent("توقيت اليمن");
    expect(scorecardNotice).toHaveTextContent("عمر المستحقات غير المسوّاة");
    expect(scorecardNotice).not.toHaveTextContent("Asia/Aden");
  });

  it("never silently labels a Live-only API response as combined in DaypartForecastPanel or PartnerScorecardPanel", async () => {
    const user = userEvent.setup();
    const scopedTenantId = "1d52a8c4-babb-4448-9b08-e3809e6d7d3b";
    const scopedBranchId = "17a07cc0-2bf1-4758-bf68-e5912b2a8958";
    const client = new MockApiClient({
      initialUser: {
        id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        tenant_id: scopedTenantId,
        tenant_name: "الشيباني جولدن",
        email: "admin@shaibani.example",
        full_name: "مدير مطعم",
        role: "RESTAURANT_ADMIN",
        is_active: true,
        assigned_branch_ids: [],
      },
    });
    vi.spyOn(client, "list_branches").mockResolvedValue([
      { id: scopedBranchId, code: "SANAA-01", name: "فرع سعوان", city: "صنعاء", district: "سعوان", is_active: true },
    ]);
    vi.spyOn(client, "get_item_insights").mockResolvedValue({
      through: "2027-07-15",
      orders: 5,
      items: [],
    });
    // API returns strictly Live-only data (e.g., window outside archive or unmapped scope)
    vi.spyOn(client, "get_daypart_insights").mockResolvedValue({
      ...SAMPLE_DAYPARTS,
      data_mode: "live",
      is_training_overlay: false,
    });
    vi.spyOn(client, "get_partner_scorecard").mockResolvedValue({
      branch_id: scopedBranchId,
      branch_code: "SANAA-01",
      branch_name: "فرع سعوان",
      currency: "YER",
      timezone: "Asia/Aden",
      days: 30,
      window_start: "2027-06-16",
      window_end: "2027-07-15",
      data_mode: "live",
      training_excluded_from_aging: true,
      generated_at: "2027-07-15T12:00:00Z",
      comparison_available: false,
      comparison_insufficient_reason: "عينة غير كافية.",
      comparison_drivers: [],
      partners: [
        {
          partner_integration_id: "int-a",
          partner_source_code: "mock_partner_a",
          partner_name: "وصّلي",
          eligible_orders_count: 5,
          cancelled_orders_count: 0,
          cancellation_numerator: 0,
          cancellation_denominator: 5,
          cancellation_rate: 0,
          restaurant_sales_yer: "12000.000",
          aov_yer: "2400.000",
          commission_status: "unavailable",
          commission_rate: null,
          estimated_commission_yer: null,
          estimated_net_revenue_yer: null,
          unsettled_balance_aging: {
            bucket_0_7_days_yer: "0.000",
            bucket_8_15_days_yer: "0.000",
            bucket_16_30_days_yer: "0.000",
            bucket_over_30_days_yer: "0.000",
            total_unsettled_yer: "0.000",
            unclaimed_orders_count: 0,
            unclaimed_orders_amount_yer: "0.000",
            open_settlements_count: 0,
            open_settlements_remaining_yer: "0.000",
            draft_settlements_count: 0,
            approved_settlements_count: 0,
            partially_paid_settlements_count: 0,
          },
        },
      ],
    });

    const router = createMemoryRouter([{ path: "/forecasting", element: <LiveInsights /> }], {
      initialEntries: ["/forecasting?source=combined"],
    });
    render(
      <AppProviders
        env={{ dataMode: "live", apiBaseUrl: "https://api.example", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={client}
      >
        <RouterProvider router={router} />
      </AppProviders>,
    );

    await user.click(await screen.findByRole("tab", { name: "فترات العمل والقنوات" }));
    expect(await screen.findByTestId("daypart-mode-badge")).toHaveTextContent("بيانات حية متصلة");
    expect(screen.queryByTestId("daypart-demo-disclaimer")).not.toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "أداء الشركاء والمستحقات" }));
    expect(await screen.findByTestId("scorecard-mode-badge")).toHaveTextContent("بيانات حية متصلة");
    expect(screen.queryByTestId("scorecard-training-badge")).not.toBeInTheDocument();
  });

  it("never claims Item Insights response is factually Combined when combined is selected (handles failed scope, non-overlapping window, valid overlap, and explicit connected mode)", async () => {
    const scopedTenantId = "1d52a8c4-babb-4448-9b08-e3809e6d7d3b";
    const scopedBranchId = "17a07cc0-2bf1-4758-bf68-e5912b2a8958";

    function makeScopedClient() {
      const client = new MockApiClient({
        initialUser: {
          id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
          tenant_id: scopedTenantId,
          tenant_name: "الشيباني جولدن",
          email: "admin@shaibani.example",
          full_name: "مدير مطعم",
          role: "RESTAURANT_ADMIN",
          is_active: true,
          assigned_branch_ids: [],
        },
      });
      vi.spyOn(client, "list_branches").mockResolvedValue([
        { id: scopedBranchId, code: "SANAA-01", name: "فرع سعوان", city: "صنعاء", district: "سعوان", is_active: true },
      ]);
      return client;
    }

    const baseEval = {
      status: "INSUFFICIENT_DATA" as const,
      winning_model: "SeasonalNaive(7)",
      baseline_model: "SeasonalNaive(7)",
      mae: null,
      wape: null,
      baseline_mae: null,
      baseline_wape: null,
      beats_baseline: null,
      evaluated_points: 0,
      confidence_level: "INSUFFICIENT_DATA" as const,
      insufficient_data_reason: "لا توجد طلبات كافية.",
      data_freshness_at: null,
      rationale: null,
    };

    // Case 1: User selects `combined`, backend `training.scope()` fails and returns Live-only (e.g., 3 live orders)
    const clientScopeFailed = makeScopedClient();
    vi.spyOn(clientScopeFailed, "get_item_insights").mockResolvedValue({
      through: "2026-12-30",
      orders: 3,
      data_freshness_at: "2026-12-30T09:00:00Z",
      evaluation: baseEval,
      items: [],
    });
    const r1 = createMemoryRouter([{ path: "/forecasting", element: <LiveInsights /> }], {
      initialEntries: ["/forecasting?source=combined"],
    });
    const u1 = render(
      <AppProviders
        env={{ dataMode: "live", apiBaseUrl: "https://api.example", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={clientScopeFailed}
      >
        <RouterProvider router={r1} />
      </AppProviders>,
    );
    expect(await screen.findByTestId("insights-source-badge")).toHaveTextContent(
      "اختيار المصدر: سجل مشترك",
    );
    expect(screen.getByTestId("insights-source-badge")).not.toHaveTextContent(
      "سجل مشترك (أرشيف SIM + حي خارج الأرشيف)",
    );
    expect(await screen.findByTestId("forecast-quality-source-badge")).toHaveTextContent(
      "اختيار المصدر: سجل مشترك",
    );
    const scopeFailNotice = screen.getByTestId("combined-reconciliation-notice");
    expect(scopeFailNotice).toHaveTextContent("لا يضمّن الخادم الأرشيف التاريخي الاصطناعي");
    expect(scopeFailNotice).toHaveTextContent("أهلية ربط الفرع والشركاء");
    expect(scopeFailNotice).toHaveTextContent("وإلا تقتصر الاستجابة على المبيعات الحية المتصلة فقط");
    expect(screen.getByTestId("item-insights-orders-summary")).not.toHaveTextContent("أرشيف SIM");
    u1.unmount();

    // Case 2: User selects `combined`, but 180-day window (`through: 2027-07-15`) does NOT intersect archive
    const clientNoOverlap = makeScopedClient();
    vi.spyOn(clientNoOverlap, "get_item_insights").mockResolvedValue({
      through: "2027-07-15",
      orders: 14,
      data_freshness_at: "2027-07-15T09:00:00Z",
      evaluation: baseEval,
      items: [],
    });
    const r2 = createMemoryRouter([{ path: "/forecasting", element: <LiveInsights /> }], {
      initialEntries: ["/forecasting?source=combined"],
    });
    const u2 = render(
      <AppProviders
        env={{ dataMode: "live", apiBaseUrl: "https://api.example", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={clientNoOverlap}
      >
        <RouterProvider router={r2} />
      </AppProviders>,
    );
    expect(await screen.findByTestId("forecast-quality-source-badge")).toHaveTextContent(
      "بيانات حية متصلة",
    );
    const noOverlapNotice = screen.getByTestId("combined-reconciliation-notice");
    expect(noOverlapNotice).toHaveTextContent("لا تتقاطع مع فترة الأرشيف التاريخي الاصطناعي");
    expect(noOverlapNotice).toHaveTextContent("لا يتضمن هذا التقرير أي بيانات SIM");
    expect(noOverlapNotice).toHaveTextContent("توقيت اليمن");
    expect(screen.getByTestId("item-insights-orders-summary")).toHaveTextContent(
      "14 طلبًا مسلّمًا للمندوب بأصناف نشطة مرتبطة بالكتالوج.",
    );
    u2.unmount();

    // Case 3: Valid training scope + overlapping archive window -> accurate, non-misleading selection disclosure
    const clientValidOverlap = makeScopedClient();
    const validOverlapSpy = vi.spyOn(clientValidOverlap, "get_item_insights").mockResolvedValue({
      through: "2026-12-28",
      orders: 4215,
      data_freshness_at: "2026-12-28T18:00:00Z",
      evaluation: baseEval,
      items: [],
    });
    const r3 = createMemoryRouter([{ path: "/forecasting", element: <LiveInsights /> }], {
      initialEntries: ["/forecasting?source=combined"],
    });
    const u3 = render(
      <AppProviders
        env={{ dataMode: "live", apiBaseUrl: "https://api.example", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={clientValidOverlap}
      >
        <RouterProvider router={r3} />
      </AppProviders>,
    );
    expect(await screen.findByTestId("insights-source-badge")).toHaveTextContent(
      "اختيار المصدر: سجل مشترك",
    );
    expect(await screen.findByTestId("forecast-quality-source-badge")).toHaveTextContent(
      "اختيار المصدر: سجل مشترك",
    );
    expect(validOverlapSpy).toHaveBeenCalledWith(scopedBranchId, expect.anything(), true);
    expect(screen.getByTestId("combined-reconciliation-notice")).toHaveTextContent(
      "فصل زمني غير متداخل",
    );
    expect(screen.getByTestId("item-insights-orders-summary")).toHaveTextContent(
      "4215 طلبًا في نتائج التقرير (وفق أهلية المصدر المختار).",
    );
    u3.unmount();

    // Case 4: Explicit `connected` mode remains strictly Live-only (includeTraining = false)
    const clientConnected = makeScopedClient();
    const connectedSpy = vi.spyOn(clientConnected, "get_item_insights").mockResolvedValue({
      through: "2026-12-30",
      orders: 7,
      data_freshness_at: "2026-12-30T08:00:00Z",
      evaluation: baseEval,
      items: [],
    });
    const r4 = createMemoryRouter([{ path: "/forecasting", element: <LiveInsights /> }], {
      initialEntries: ["/forecasting?source=connected"],
    });
    render(
      <AppProviders
        env={{ dataMode: "live", apiBaseUrl: "https://api.example", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={clientConnected}
      >
        <RouterProvider router={r4} />
      </AppProviders>,
    );
    expect(await screen.findByTestId("insights-source-badge")).toHaveTextContent("بيانات حية متصلة");
    expect(await screen.findByTestId("forecast-quality-source-badge")).toHaveTextContent(
      "بيانات حية متصلة",
    );
    expect(connectedSpy).toHaveBeenCalledWith(scopedBranchId, expect.anything(), false);
    expect(screen.queryByTestId("combined-reconciliation-notice")).not.toBeInTheDocument();
    expect(screen.getByTestId("item-insights-orders-summary")).toHaveTextContent(
      "7 طلبًا مسلّمًا للمندوب بأصناف نشطة مرتبطة بالكتالوج.",
    );
  });
});
