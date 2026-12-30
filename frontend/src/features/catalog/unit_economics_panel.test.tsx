import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/api_error";
import type { UnitEconomicsOverviewResponse } from "@/api/api_types";
import type { MenuCategoryDTO, MenuItemPricingDetailDTO } from "@/api/catalog_s5_types";
import { AppProviders } from "@/app/app_providers";
import { CatalogPricingPage } from "@/features/catalog/catalog_pricing_page";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

const ITEM_ID = "11111111-1111-4111-8111-111111111111";
const CAT_ID = "22222222-2222-4222-8222-222222222222";
const INTEG_ID = "33333333-3333-4333-8333-333333333333";

const SAMPLE_CATEGORIES: readonly MenuCategoryDTO[] = [
  {
    id: CAT_ID,
    name_ar: "الوجبات الرئيسية",
    name_en: "Mains",
    sort_order: 1,
    is_active: true,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
  },
];

const SAMPLE_ITEMS: readonly MenuItemPricingDetailDTO[] = [
  {
    id: ITEM_ID,
    internal_sku: "SKU-MANDI-01",
    canonical_name_ar: "مندي دجاج",
    canonical_name_en: "Chicken Mandi",
    category: "الوجبات الرئيسية",
    category_id: CAT_ID,
    description_ar: "وصف",
    description_en: null,
    base_price: "2000.000",
    currency: "YER",
    is_available: true,
    is_active: true,
    catalog_version: 2,
    image_url: null,
    is_popular: true,
    modifiers: [],
    updated_at: "2026-12-01T00:00:00Z",
    partner_prices: [
      {
        id: "66666666-6666-4666-8666-666666666666",
        menu_item_id: ITEM_ID,
        integration_id: INTEG_ID,
        source_code: "mock_partner_a",
        source_name: "وصّلي",
        override_price: "1900.000",
        effective_price: "1900.000",
        currency: "YER",
        is_override_locked: true,
        is_available: true,
        is_mapped: true,
        sync_status: "SYNCED",
        last_applied_base_version: 2,
        updated_at: "2026-12-01T00:00:00Z",
      },
    ],
  },
];

const SAMPLE_OVERVIEW: UnitEconomicsOverviewResponse = {
  branch_id: null,
  as_of: "2026-12-30T10:00:00Z",
  weak_margin_threshold_pct: "10.00",
  target_margin_pct: "15.00",
  disclaimer_ar:
    "تقديرية لمساعدة القرار وليست ربحًا محاسبيًا نهائيًا. تُستبعد رسوم التوصيل دائمًا من مبيعات المطعم.",
  summary: {
    total_pairs: 2,
    estimated_pairs: 1,
    unavailable_pairs: 1,
    negative_margin_count: 1,
    weak_margin_count: 0,
    healthy_count: 0,
  },
  partners: [
    {
      integration_id: INTEG_ID,
      source_code: "mock_partner_a",
      source_name: "وصّلي",
      effective_commission_rate: "0.1500",
      effective_commission_rate_pct: "15.00",
      commission_source: "COMMISSION_TERMS",
      calculation_basis: "RESTAURANT_SALES_EXCL_DELIVERY",
    },
  ],
  commission_terms: [
    {
      id: "44444444-4444-4444-8444-444444444444",
      integration_id: INTEG_ID,
      source_code: "mock_partner_a",
      source_name: "وصّلي",
      commission_rate: "0.1500",
      commission_rate_pct: "15.00",
      calculation_basis: "RESTAURANT_SALES_EXCL_DELIVERY",
      effective_from: "2026-12-01T00:00:00Z",
      effective_to: null,
      notes: "اتفاق أساسي",
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    },
  ],
  category_margin_defaults: [],
  item_unit_economics: [],
  contributions: [
    {
      menu_item_id: ITEM_ID,
      internal_sku: "SKU-MANDI-01",
      canonical_name_ar: "مندي دجاج",
      category_id: CAT_ID,
      category_name_ar: "الوجبات الرئيسية",
      integration_id: INTEG_ID,
      source_code: "mock_partner_a",
      source_name: "وصّلي",
      currency: "YER",
      eligible_item_price_yer: "1900.000",
      price_source: "PARTNER_OVERRIDE",
      merchant_discount_share_yer: "0.000",
      estimated_cost_yer: "1700.000",
      cost_source: "ITEM_COST",
      commission_rate: "0.1500",
      commission_rate_pct: "15.00",
      commission_source: "COMMISSION_TERMS",
      calculation_basis: "RESTAURANT_SALES_EXCL_DELIVERY",
      allocated_partner_commission_yer: "285.000",
      estimated_contribution_yer: "-85.000",
      net_margin_pct: "-4.47",
      estimation_status: "ESTIMATED",
      missing_inputs: [],
      alert_level: "NEGATIVE_MARGIN",
      formula_summary: "1900.000 - 0.000 - 285.000 - 1700.000 = -85.000 YER (excl. delivery_fee)",
      price_override_suggestion: {
        menu_item_id: ITEM_ID,
        integration_id: INTEG_ID,
        alert_level: "NEGATIVE_MARGIN",
        current_price_yer: "1900.000",
        suggested_price_yer: "2428.571",
        target_margin_pct: "15.00",
        reason_ar: "هامش الصنف مندي دجاج لدى وصّلي سالب. يُقترح مراجعة Price Override يدويًا.",
        target_route: "/catalog/pricing",
      },
    },
    {
      menu_item_id: "55555555-5555-4555-8555-555555555555",
      internal_sku: "SKU-NEW-02",
      canonical_name_ar: "عصير موسمي",
      category_id: null,
      category_name_ar: null,
      integration_id: INTEG_ID,
      source_code: "mock_partner_a",
      source_name: "وصّلي",
      currency: "YER",
      eligible_item_price_yer: "800.000",
      price_source: "BASE_PRICE",
      merchant_discount_share_yer: "0.000",
      estimated_cost_yer: null,
      cost_source: "UNAVAILABLE",
      commission_rate: "0.1500",
      commission_rate_pct: "15.00",
      commission_source: "COMMISSION_TERMS",
      calculation_basis: "RESTAURANT_SALES_EXCL_DELIVERY",
      allocated_partner_commission_yer: null,
      estimated_contribution_yer: null,
      net_margin_pct: null,
      estimation_status: "UNAVAILABLE",
      missing_inputs: ["COST_OR_MARGIN"],
      alert_level: "UNAVAILABLE",
      formula_summary: "غير متاح",
      price_override_suggestion: null,
    },
  ],
  alerts: [
    {
      menu_item_id: ITEM_ID,
      integration_id: INTEG_ID,
      alert_level: "NEGATIVE_MARGIN",
      current_price_yer: "1900.000",
      suggested_price_yer: "2428.571",
      target_margin_pct: "15.00",
      reason_ar: "هامش الصنف مندي دجاج لدى وصّلي سالب. يُقترح مراجعة Price Override يدويًا.",
      target_route: "/catalog/pricing",
    },
  ],
};

function make_client(role: "RESTAURANT_ADMIN" | "BRANCH_SUPERVISOR" | "CASHIER"): MockApiClient {
  const client = new MockApiClient({
    initialUser: {
      id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "مطعم القلعة",
      email: `${role.toLowerCase()}@ordura.example`,
      full_name: "مستخدم اختبار",
      role,
      is_active: true,
      assigned_branch_ids: [MOCK_IDS.branchAlpha01],
    },
  });
  vi.spyOn(client, "list_categories").mockResolvedValue(SAMPLE_CATEGORIES);
  vi.spyOn(client, "list_items_pricing").mockResolvedValue(SAMPLE_ITEMS);
  return client;
}

function renderPricingPage(client: MockApiClient) {
  const qc = create_query_client();
  const router = createMemoryRouter(
    [{ path: "/catalog/pricing", element: <CatalogPricingPage /> }],
    { initialEntries: ["/catalog/pricing"] },
  );
  return render(
    <AppProviders
      env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
      queryClient={qc}
      apiClient={client}
    >
      <RouterProvider router={router} />
    </AppProviders>,
  );
}

describe("M2a Unit Economics lazy tab inside CatalogPricingPage", () => {
  it("hides Unit Economics tab from CASHIER and never calls overview API", async () => {
    const client = make_client("CASHIER");
    const overviewSpy = vi.spyOn(client, "get_unit_economics_overview");

    renderPricingPage(client);

    await screen.findByText("مندي دجاج");
    expect(
      screen.queryByRole("tab", { name: "اقتصاديات الوحدة والهوامش" }),
    ).not.toBeInTheDocument();
    expect(overviewSpy).not.toHaveBeenCalled();
  });

  it("lazy-loads overview only on tab click, shows disclaimer & alerts, and navigates back without auto-updating prices", async () => {
    const user = userEvent.setup();
    const client = make_client("RESTAURANT_ADMIN");
    const overviewSpy = vi
      .spyOn(client, "get_unit_economics_overview")
      .mockResolvedValue(SAMPLE_OVERVIEW);
    const updatePriceSpy = vi.spyOn(client, "upsert_partner_price");

    renderPricingPage(client);
    await screen.findByText("مندي دجاج");
    expect(overviewSpy).not.toHaveBeenCalled();

    await user.click(screen.getByRole("tab", { name: "اقتصاديات الوحدة والهوامش" }));

    expect(
      await screen.findByText("تقديرية لمساعدة القرار وليست ربحًا محاسبيًا نهائيًا"),
    ).toBeInTheDocument();
    expect(overviewSpy).toHaveBeenCalledTimes(1);
    expect(screen.getAllByText("هامش سالب").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("غير متاح").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole("button", { name: "حفظ اقتصاديات الصنف" })).toBeInTheDocument();

    // Clicking review Price Override returns to Pricing tab with ZERO price mutation
    const reviewButtons = screen.getAllByRole("button", { name: /مراجعة Price Override/ });
    await user.click(reviewButtons[0]!);
    expect(await screen.findByText("السعر الأساسي (Base Price)")).toBeInTheDocument();
    expect(updatePriceSpy).not.toHaveBeenCalled();
  });

  it("shows read-only view for BRANCH_SUPERVISOR without admin write controls", async () => {
    const user = userEvent.setup();
    const client = make_client("BRANCH_SUPERVISOR");
    vi.spyOn(client, "get_unit_economics_overview").mockResolvedValue(SAMPLE_OVERVIEW);

    renderPricingPage(client);
    await screen.findByText("مندي دجاج");
    await user.click(screen.getByRole("tab", { name: "اقتصاديات الوحدة والهوامش" }));

    expect(
      await screen.findByText(/وضع القراءة فقط لمشرف الفرع/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "حفظ اقتصاديات الصنف" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "حفظ هامش الفئة" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "حفظ شرط العمولة" })).not.toBeInTheDocument();
  });

  it("renders forbidden state cleanly when overview returns HTTP 403", async () => {
    const user = userEvent.setup();
    const client = make_client("BRANCH_SUPERVISOR");
    vi.spyOn(client, "get_unit_economics_overview").mockRejectedValue(
      new ApiError({
        status: 403,
        code: "FORBIDDEN",
        endpoint: "/api/v1/unit-economics/overview",
        detail: "Forbidden",
      }),
    );

    renderPricingPage(client);
    await screen.findByText("مندي دجاج");
    await user.click(screen.getByRole("tab", { name: "اقتصاديات الوحدة والهوامش" }));

    expect(await screen.findByTestId("unit-economics-forbidden")).toBeInTheDocument();
  });
});
