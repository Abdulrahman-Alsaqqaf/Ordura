import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type {
  MenuItemPricingDetailDTO,
  PromotionDTO,
  UserSummaryDTO,
} from "@/api/catalog_s5_types";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { build_receipt_html } from "@/features/cashier/cashier_print_receipt";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

function make_admin_client() {
  return new MockApiClient({
    initialUser: {
      id: MOCK_IDS.userAlphaAdmin,
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "مطعم ريدان للتراث والمندي",
      email: "alpha.admin@ordura.test",
      full_name: "طارق باوزير",
      role: "RESTAURANT_ADMIN",
      is_active: true,
      assigned_branch_ids: [],
    },
  });
}

function make_cashier_client() {
  return new MockApiClient({
    initialUser: {
      id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "مطعم ريدان للتراث والمندي",
      email: "cashier@ordura.test",
      full_name: "سالم الكاشير",
      role: "CASHIER",
      is_active: true,
      assigned_branch_ids: [MOCK_IDS.branchAlpha01],
    },
  });
}

function render_at(initialPath: string, mockClient: MockApiClient) {
  const queryClient = create_query_client();
  const router = createMemoryRouter(create_app_routes(), {
    initialEntries: [initialPath],
  });
  return {
    mockClient,
    router,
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

const SAMPLE_PRICING_ITEM: MenuItemPricingDetailDTO = {
  id: "11111111-1111-4111-8111-111111111111",
  internal_sku: "MANDI-001",
  canonical_name_ar: "مندي لحم فاخر",
  canonical_name_en: "Royal Lamb Mandi",
  description_ar: "وصف محلي",
  description_en: null,
  category: "أطباق رئيسية",
  category_id: "22222222-2222-4222-8222-222222222222",
  base_price: "1500.500",
  currency: "YER",
  is_active: true,
  is_available: true,
  catalog_version: 2,
  updated_at: "2026-12-26T10:00:00Z",
  partner_prices: [
    {
      id: "33333333-3333-4333-8333-333333333331",
      menu_item_id: "11111111-1111-4111-8111-111111111111",
      integration_id: "44444444-4444-4444-8444-444444444441",
      source_code: "partner_a",
      source_name: "توصيل أ",
      is_mapped: true,
      override_price: "1700.000",
      effective_price: "1700.000",
      currency: "YER",
      is_override_locked: true,
      is_available: true,
      sync_status: "LOCAL_SAVED",
      last_applied_base_version: 1,
      updated_at: "2026-12-26T10:00:00Z",
    },
    {
      id: null,
      menu_item_id: "11111111-1111-4111-8111-111111111111",
      integration_id: "44444444-4444-4444-8444-444444444442",
      source_code: "partner_b",
      source_name: "توصيل ب",
      is_mapped: false,
      override_price: null,
      effective_price: "1500.500",
      currency: "YER",
      is_override_locked: false,
      is_available: true,
      sync_status: "UNMAPPED",
      last_applied_base_version: null,
      updated_at: null,
    },
  ],
};

describe("ORDURA S5 Pricing, Promotions, Users/CASHIER & 3 Manual Print Templates", () => {
  it("renders Apply-to-All preview modal with Force Override unchecked by default and UNMAPPED badge", async () => {
    const user = userEvent.setup();
    const client = make_admin_client();
    vi.spyOn(client, "list_categories").mockResolvedValue([
      {
        id: "22222222-2222-4222-8222-222222222222",
        name_ar: "أطباق رئيسية",
        name_en: "Main",
        sort_order: 1,
        is_active: true,
        created_at: "2026-12-26T09:00:00Z",
        updated_at: "2026-12-26T09:00:00Z",
      },
    ]);
    vi.spyOn(client, "list_items_pricing").mockResolvedValue([SAMPLE_PRICING_ITEM]);
    vi.spyOn(client, "list_catalog_audit_events").mockResolvedValue([]);
    vi.spyOn(client, "get_my_permissions").mockResolvedValue({
      user_id: MOCK_IDS.userAlphaAdmin,
      role: "RESTAURANT_ADMIN",
      branch_id: null,
      effective_permissions: ["orders.read", "catalog.manage_prices", "catalog.manage_inventory"],
      overrides: [],
    });
    const previewSpy = vi.spyOn(client, "preview_apply_price_to_all").mockResolvedValue({
      menu_item_id: SAMPLE_PRICING_ITEM.id,
      base_price: "1500.500",
      currency: "YER",
      force_override: false,
      applied_count: 0,
      skipped_locked_count: 1,
      skipped_unmapped_count: 1,
      dry_run: true,
      targets: [
        {
          integration_id: "44444444-4444-4444-8444-444444444441",
          source_code: "partner_a",
          source_name: "توصيل أ",
          is_mapped: true,
          current_price: "1700.000",
          proposed_price: "1700.000",
          currency: "YER",
          is_override_locked: true,
          decision: "SKIP_LOCKED_OVERRIDE",
          message_ar: "سعر مخصص محمي — تم الحفاظ عليه.",
        },
        {
          integration_id: "44444444-4444-4444-8444-444444444442",
          source_code: "partner_b",
          source_name: "توصيل ب",
          is_mapped: false,
          current_price: null,
          proposed_price: null,
          currency: "YER",
          is_override_locked: false,
          decision: "SKIP_UNMAPPED",
          message_ar: "غير مربوط في Catalog Mapping.",
        },
      ],
    });

    render_at("/catalog/pricing", client);

    expect((await screen.findAllByText("مندي لحم فاخر")).length).toBeGreaterThanOrEqual(1);
    expect((await screen.findAllByText("غير مربوط")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("محمي")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /تطبيق السعر على كل التطبيقات/i }));
    const dialog = await screen.findByRole("dialog");

    // Force Override MUST be unchecked by default!
    const forceCheckbox = within(dialog).getByLabelText(/استبدال الأسعار الخاصة المحمية/i);
    expect(forceCheckbox).not.toBeChecked();

    // Confirm button MUST be disabled until preview runs
    const confirmBtn = within(dialog).getByRole("button", { name: /تأكيد وتطبيق/i });
    expect(confirmBtn).toBeDisabled();

    await user.click(within(dialog).getByRole("button", { name: /معاينة التغييرات/i }));
    await waitFor(() => {
      expect(previewSpy).toHaveBeenCalledWith(
        SAMPLE_PRICING_ITEM.id,
        expect.objectContaining({ force_override: false }),
      );
    });
    expect(await within(dialog).findByText(/ويبقى محمياً في 1/i)).toBeInTheDocument();
    expect(confirmBtn).not.toBeDisabled();
  });

  it("allows CASHIER with catalog.manage_inventory to toggle availability WITHOUT showing price controls", async () => {
    const user = userEvent.setup();
    const client = make_cashier_client();
    vi.spyOn(client, "list_categories").mockResolvedValue([]);
    vi.spyOn(client, "list_items_pricing").mockResolvedValue([SAMPLE_PRICING_ITEM]);
    vi.spyOn(client, "get_my_permissions").mockResolvedValue({
      user_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      role: "CASHIER",
      branch_id: null,
      effective_permissions: ["orders.read", "catalog.manage_inventory"],
      overrides: [],
    });
    const availSpy = vi.spyOn(client, "toggle_item_availability").mockResolvedValue({
      ...SAMPLE_PRICING_ITEM,
      is_available: false,
    });

    render_at("/catalog/pricing", client);

    const stopBtn = await screen.findByRole("button", { name: /إيقاف \(نفاد\)/i });
    expect(screen.queryByRole("button", { name: /حفظ السعر الأساسي/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /تطبيق السعر على كل التطبيقات/i })).not.toBeInTheDocument();

    await user.click(stopBtn);
    await waitFor(() => {
      expect(availSpy).toHaveBeenCalledWith(
        SAMPLE_PRICING_ITEM.id,
        expect.objectContaining({ is_available: false }),
      );
    });
  });

  it("renders Promotions page without discount-bearer wording and toggles Users permissions live", async () => {
    const user = userEvent.setup();
    const client = make_admin_client();
    const samplePromo: PromotionDTO = {
      id: "55555555-5555-4555-8555-555555555555",
      title_ar: "عرض نهاية الأسبوع",
      title_en: null,
      description_ar: null,
      discount_type: "PERCENTAGE",
      discount_value: "15.000",
      currency: null,
      starts_at: "2026-12-26T00:00:00Z",
      ends_at: "2026-12-30T00:00:00Z",
      is_active: true,
      version: 1,
      item_ids: [SAMPLE_PRICING_ITEM.id],
      integration_ids: [],
      sync_status: "LOCAL_SAVED",
      created_at: "2026-12-26T00:00:00Z",
      updated_at: "2026-12-26T00:00:00Z",
    };
    vi.spyOn(client, "list_promotions").mockResolvedValue([samplePromo]);
    vi.spyOn(client, "list_items_pricing").mockResolvedValue([SAMPLE_PRICING_ITEM]);
    vi.spyOn(client, "get_my_permissions").mockResolvedValue({
      user_id: MOCK_IDS.userAlphaAdmin,
      role: "RESTAURANT_ADMIN",
      branch_id: null,
      effective_permissions: ["orders.read", "catalog.manage_promotions", "users.manage", "permissions.manage"],
      overrides: [],
    });

    const { unmount } = render_at("/catalog/promotions", client);
    expect(await screen.findByRole("cell", { name: /عرض نهاية الأسبوع/ })).toBeInTheDocument();
    expect(screen.queryByText(/Baseline|Asia\/Aden|UTC/)).not.toBeInTheDocument();
    unmount();

    const sampleUsers: UserSummaryDTO[] = [
      {
        id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        email: "cashier@ordura.test",
        full_name: "سالم الكاشير",
        phone: null,
        role: "CASHIER",
        is_active: true,
        assigned_branch_ids: [MOCK_IDS.branchAlpha01],
        created_at: "2026-12-26T00:00:00Z",
        updated_at: "2026-12-26T00:00:00Z",
      },
    ];
    vi.spyOn(client, "list_users").mockResolvedValue(sampleUsers);
    vi.spyOn(client, "list_permission_definitions").mockResolvedValue([
      {
        key: "catalog.manage_inventory",
        category: "catalog",
        description_ar: "إدارة توفر الأصناف وحالة النفاد",
      },
    ]);
    vi.spyOn(client, "get_user_permissions").mockResolvedValue({
      user_id: sampleUsers[0]!.id,
      role: "CASHIER",
      branch_id: null,
      effective_permissions: ["orders.read"],
      overrides: [],
    });
    const upsertSpy = vi.spyOn(client, "upsert_user_permission").mockResolvedValue({
      user_id: sampleUsers[0]!.id,
      role: "CASHIER",
      branch_id: null,
      effective_permissions: ["orders.read", "catalog.manage_inventory"],
      overrides: [],
    });

    render_at("/settings/users", client);
    const sw = await screen.findByRole("switch", { name: "catalog.manage_inventory" });
    expect(sw).toHaveAttribute("aria-checked", "false");
    await user.click(sw);
    await waitFor(() => {
      expect(upsertSpy).toHaveBeenCalledWith(sampleUsers[0]!.id, {
        permission_key: "catalog.manage_inventory",
        branch_id: null,
        is_granted: true,
      });
    });
  });

  it("saves promotion times as Sanaa time, not UTC", async () => {
    const user = userEvent.setup();
    const client = make_admin_client();
    vi.spyOn(client, "get_my_permissions").mockResolvedValue({
      user_id: MOCK_IDS.userAlphaAdmin,
      role: "RESTAURANT_ADMIN",
      branch_id: null,
      effective_permissions: ["catalog.manage_promotions"],
      overrides: [],
    });
    vi.spyOn(client, "list_promotions").mockResolvedValue([]);
    const createSpy = vi.spyOn(client, "create_promotion").mockRejectedValue(new Error("stop"));
    render_at("/catalog/promotions", client);
    await user.click(await screen.findByRole("button", { name: /عرض جديد|إضافة عرض|إنشاء عرض/ }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText("عنوان العرض"), "خصم الجمعة");
    fireEvent.change(within(dialog).getByLabelText(/يبدأ في/), { target: { value: "2027-01-01T18:00" } });
    fireEvent.change(within(dialog).getByLabelText(/ينتهي في/), { target: { value: "2027-01-02T00:00" } });
    await user.click(within(dialog).getByRole("button", { name: "حفظ العرض" }));
    await waitFor(() => expect(createSpy).toHaveBeenCalledTimes(1));
    expect(createSpy.mock.calls[0]![0]).toMatchObject({
      starts_at: "2027-01-01T15:00:00.000Z",
      ends_at: "2027-01-01T21:00:00.000Z",
    });
  });

  it("generates all 3 manual browser print templates cleanly with XSS escaping and no prices on kitchen ticket", async () => {
    const client = make_admin_client();
    const detail = await client.get_order_detail(MOCK_IDS.orderAlphaDelivered);
    const ops = {
      order_id: detail.id,
      external_order_id: "ORD-<XSS>",
      branch_id: MOCK_IDS.branchAlpha01,
      operational_status: "HANDED_TO_COURIER" as const,
      version: 5,
      accept_deadline_at: "2026-12-26T10:05:00Z",
      is_acceptance_overdue: false,
      overdue_seconds: 0,
      accepted_at: "2026-12-26T10:01:00Z",
      preparing_started_at: "2026-12-26T10:02:00Z",
      ready_at: "2026-12-26T10:15:00Z",
      handed_to_courier_at: "2026-12-26T10:20:00Z",
      rejected_at: null,
      cancelled_exception_at: null,
      reason: null,
      last_actor_user_id: null,
      updated_at: "2026-12-26T10:20:00Z",
      events: [],
    };

    const kitchen = build_receipt_html(ops, detail, "KITCHEN_TICKET");
    expect(kitchen).toContain("وصل المطبخ");
    expect(kitchen).toContain("ORD-&lt;XSS&gt;");
    expect(kitchen).not.toContain("المجموع الفرعي");

    const courier = build_receipt_html(ops, detail, "COURIER_HANDOVER_SLIP");
    expect(courier).toContain("وصل تسليم للمندوب");
    expect(courier).toContain("توقيع المندوب");
    expect(courier).not.toContain("المجموع الفرعي");

    const admin = build_receipt_html(ops, detail, "DETAILED_ADMIN_INVOICE");
    expect(admin).toContain("فاتورة الإدارة التفصيلية");
    expect(admin).toContain("المجموع الفرعي");
  });
});
