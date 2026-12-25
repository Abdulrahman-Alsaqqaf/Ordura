import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { OrderSummaryDTO } from "@/api/api_types";
import { ApiError } from "@/api/api_error";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

function make_alpha_client() {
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

function render_cashier(initialPath = "/cashier", mockClient = make_alpha_client()) {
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

function make_synthetic_order(index: number, overrides: Partial<OrderSummaryDTO> = {}): OrderSummaryDTO {
  return {
    id: `99999999-9999-4999-8999-${String(index).padStart(12, "0")}`,
    external_order_id: `MPA-2026-${String(2000 + index)}`,
    source_id: MOCK_IDS.partnerA,
    source_code: "mock_partner_a",
    source_name: "تطبيق وصّلي",
    branch_id: MOCK_IDS.branchAlpha01,
    branch_code: "SAN-HDA-01",
    branch_name: "فرع حدة — صنعاء",
    status: index % 2 === 0 ? "DELIVERED" : "READY",
    placed_at: "2026-12-19T12:00:00Z",
    status_event_time: "2026-12-19T12:05:00Z",
    updated_at: "2026-12-19T12:05:00Z",
    currency: "YER",
    total_amount: "1000.000",
    items_count: 1,
    has_quality_warning: false,
    status_conflict: false,
    ...overrides,
  };
}

describe("ORDURA Cashier — Independent Delivery-Only Workspace", () => {
  it("renders rail ThemeToggle, POS separation strip, receipt options, grid keyboard focus movement, and precision toggle", async () => {
    const user = userEvent.setup();
    render_cashier("/cashier");

    expect(
      await screen.findByText(/طلبات شركات التوصيل فقط — منفصل تماماً عن نظام نقاط البيع/i),
    ).toBeInTheDocument();

    // Must NOT reuse Restaurant sidebar navigation
    expect(screen.queryByRole("button", { name: /طي القائمة الجانبية/i })).not.toBeInTheDocument();

    // Rail-calibrated ThemeToggle ensures contrast >= 4.5:1 in Light & Dark modes (M-1)
    const themeGroup = screen.getByRole("group", { name: /اختيار مظهر الواجهة/i });
    const darkThemeBtn = within(themeGroup).getByRole("button", { name: /المظهر الداكن/i });
    expect(darkThemeBtn.className).toContain("text-[var(--color-rail-muted)]");

    const ledgerGrid = await screen.findByRole(
      "grid",
      { name: /جدول فواتير طلبات التوصيل/i },
      { timeout: 5000 },
    );
    const rows = within(ledgerGrid).getAllByRole("row").slice(1);
    expect(rows.length).toBeGreaterThanOrEqual(3);

    // Receipt initially displays MPA-2026-1001 with option delta included (6,900 ر.ي) and option label
    const receiptPane = screen.getByRole("complementary", { name: /تفاصيل فاتورة طلب التوصيل/i });
    expect(await within(receiptPane).findByText(/6,900 ر\.ي/i)).toBeInTheDocument();
    expect(within(receiptPane).getByText(/خبز ملوج إضافي/i)).toBeInTheDocument();
    expect(within(receiptPane).getByText(/مصدر الحالة/i)).toBeInTheDocument();

    // ArrowDown twice moves both selection AND DOM focus from row 0 -> 1 -> 2 (m-2)
    rows[0]!.focus();
    await user.keyboard("{ArrowDown}");
    await waitFor(() => {
      expect(rows[1]).toHaveAttribute("aria-selected", "true");
      expect(rows[1]).toHaveFocus();
    });
    await user.keyboard("{ArrowDown}");
    await waitFor(() => {
      expect(rows[2]).toHaveAttribute("aria-selected", "true");
      expect(rows[2]).toHaveFocus();
    });
    await user.keyboard("{Home}");
    await waitFor(() => {
      expect(rows[0]).toHaveAttribute("aria-selected", "true");
      expect(rows[0]).toHaveFocus();
    });

    // Toggle 3-decimal audit precision (`NUMERIC(14,3)`)
    const precisionBtn = screen.getByRole("button", { name: /3 خانات عشرية/i });
    await user.click(precisionBtn);
    expect(precisionBtn).toHaveAttribute("aria-pressed", "true");
    await waitFor(() => {
      expect(within(receiptPane).getAllByText(/\.000 ر\.ي/i).length).toBeGreaterThanOrEqual(1);
    });
  });

  it("handles zero orders without showing 'عملات متعددة' and flags truly mixed currencies (M-3)", async () => {
    const emptyClient = make_alpha_client();
    vi.spyOn(emptyClient, "list_orders").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 20,
      total_pages: 0,
    });
    const emptyView = render_cashier("/cashier", emptyClient);
    expect(await screen.findByText(/لا توجد طلبات توصيل مطابقة/i)).toBeInTheDocument();
    expect(screen.queryByText(/عملات متعددة/i)).not.toBeInTheDocument();
    emptyView.unmount();

    const mixedClient = make_alpha_client();
    vi.spyOn(mixedClient, "list_orders").mockResolvedValue({
      items: [
        make_synthetic_order(1, { currency: "YER" }),
        make_synthetic_order(2, { currency: "SAR" }),
      ],
      total: 2,
      page: 1,
      page_size: 20,
      total_pages: 1,
    });
    vi.spyOn(mixedClient, "get_order_detail").mockRejectedValue(
      new ApiError({ status: 404, code: "NOT_FOUND", endpoint: "/api/v1/orders/1" }),
    );
    render_cashier("/cashier", mixedClient);
    expect((await screen.findAllByText("عملات متعددة")).length).toBe(2);
  });

  it("paginates beyond 20 orders with explicit partial-page notice and debounces search (M-2, m-3, m-4)", async () => {
    const user = userEvent.setup();
    const pagedClient = make_alpha_client();
    const page1Items = Array.from({ length: 20 }, (_, i) => make_synthetic_order(i + 1));
    const page2Items = Array.from({ length: 5 }, (_, i) => make_synthetic_order(i + 21));

    const listSpy = vi.spyOn(pagedClient, "list_orders").mockImplementation(async (query) => {
      const currentPage = query?.page ?? 1;
      return {
        items: currentPage === 2 ? page2Items : page1Items,
        total: 25,
        page: currentPage,
        page_size: 20,
        total_pages: 2,
      };
    });
    vi.spyOn(pagedClient, "list_branches").mockRejectedValue(
      new ApiError({ status: 500, code: "HTTP_ERROR", endpoint: "/api/v1/branches" }),
    );

    render_cashier("/cashier", pagedClient);
    expect(
      await screen.findByText(/عرض 20 من إجمالي 25 طلب — الإجماليات أعلاه للصفحة الحالية فقط/i),
    ).toBeInTheDocument();
    expect(
      await screen.findByText(/تعذّر تحميل بعض قوائم التصفية/i),
    ).toBeInTheDocument();

    // Navigate to page 2
    await user.click(screen.getByRole("button", { name: /التالي/i }));
    await waitFor(() => {
      expect(listSpy).toHaveBeenCalledWith(
        expect.objectContaining({ page: 2, page_size: 20 }),
        expect.anything(),
      );
    });
    expect(await screen.findByText("MPA-2026-2021")).toBeInTheDocument();

    // Rapid typing triggers only ONE debounced API call
    const callsBeforeSearch = listSpy.mock.calls.length;
    const searchInput = screen.getByRole("searchbox", { name: /بحث برقم طلب التوصيل/i });
    await user.type(searchInput, "MPA");
    expect(listSpy.mock.calls.length).toBe(callsBeforeSearch);
    await waitFor(
      () => {
        expect(listSpy).toHaveBeenCalledWith(
          expect.objectContaining({ search: "MPA", page: 1 }),
          expect.anything(),
        );
      },
      { timeout: 1500 },
    );
    expect(listSpy.mock.calls.length).toBe(callsBeforeSearch + 1);
  });

  it("shows cancellation timestamp in receipt and navigates to Exceptions (with order link & pagination) and Settlements", async () => {
    const user = userEvent.setup();
    render_cashier("/cashier");

    // Select cancelled order (`MPA-2026-1007`)
    const cancelledRow = await screen.findByText("MPA-2026-1007");
    await user.click(cancelledRow);
    const receiptPane = screen.getByRole("complementary", { name: /تفاصيل فاتورة طلب التوصيل/i });
    expect(await within(receiptPane).findByText(/بيانات الإلغاء/i)).toBeInTheDocument();
    expect(within(receiptPane).getByText(/وقت الإلغاء/i)).toBeInTheDocument();
    expect(within(receiptPane).getByText(/CUSTOMER_REQUESTED_CANCEL/i)).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: /الملغاة والتنبيهات/i }));
    expect(
      await screen.findByRole("heading", { level: 1, name: /الملغاة والتنبيهات/i }),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("link", { name: /عرض تفاصيل الطلب MPA-2026-1007/i }),
    ).toHaveAttribute("href", `/orders/${MOCK_IDS.orderAlphaCancelledInactiveBranch}`);

    await user.click(screen.getByRole("link", { name: /التسويات والورديات/i }));
    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: /التسويات والمدفوعات وإغلاق الوردية/i,
      }),
    ).toBeInTheDocument();
    expect(screen.getByText(/غير مفعّل حالياً/i)).toBeInTheDocument();
    expect(screen.getByText(/دور CASHIER مستقل/i)).toBeInTheDocument();
    expect(screen.getByTestId("cashier-live-clock")).toBeInTheDocument();
    expect(screen.queryByText(/Demo|بيانات عرض|UTC\+3|توقيت عدن/i)).not.toBeInTheDocument();
  });

  it("renders a dynamic Asia/Aden live clock without printing timezone labels", async () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    try {
      vi.setSystemTime(new Date("2026-12-23T15:10:00.000Z")); // 18:10 in Asia/Aden (UTC+3)
      render_cashier("/cashier");

      const clockEl = await screen.findByTestId("cashier-live-clock");
      expect(clockEl).toHaveTextContent("18:10");
      expect(clockEl).not.toHaveTextContent(/UTC|Asia|عدن/i);

      act(() => {
        vi.advanceTimersByTime(60_000);
      });
      expect(clockEl).toHaveTextContent("18:11");
    } finally {
      vi.useRealTimers();
    }
  });
});
