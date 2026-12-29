import { describe, expect, it, vi } from "vitest";
import type { OrderDetailDTO } from "@/api/api_types";
import {
  build_insights_print_html,
  build_order_detail_print_html,
  escape_print_html,
  open_and_print_html,
} from "@/lib/print_document";

describe("print_document (on-demand browser Print/PDF)", () => {
  it("escapes untrusted HTML/XSS payloads safely", () => {
    expect(escape_print_html(`<script>alert("x")</script>'&`)).toBe(
      "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;&#39;&amp;",
    );
  });

  it("builds XSS-safe RTL order detail HTML with training disclaimer for SIM- orders", () => {
    const order: OrderDetailDTO = {
      id: "00000000-0000-4000-8000-000000000001",
      external_order_id: "SIM-<img src=x onerror=alert(1)>",
      source_id: "00000000-0000-4000-8000-000000000099",
      source_code: "mock_partner_a",
      source_name: "وصّلي",
      branch_id: "00000000-0000-4000-8000-000000000002",
      branch_code: "SAN-01",
      branch_name: "سعوان",
      status: "DELIVERED",
      status_origin: "SOURCE",
      source_status_raw: "DELIVERED",
      currency: "YER",
      subtotal_amount: "2200.000",
      discount_total: "0.000",
      tax_total: "0.000",
      delivery_fee: "500.000",
      total_amount: "2700.000",
      has_quality_warning: false,
      status_conflict: false,
      placed_at: "2026-12-28T10:00:00Z",
      received_at: "2026-12-28T10:00:05Z",
      status_event_time: "2026-12-28T10:30:00Z",
      status_received_at: "2026-12-28T10:30:05Z",
      updated_at: "2026-12-28T10:30:05Z",
      items_count: 1,
      items: [
        {
          id: "00000000-0000-4000-8000-000000000003",
          line_no: 1,
          item_name: "<b>زربيان</b>",
          unit_price: "2200.000",
          quantity: 1,
          line_total: "2200.000",
          options: null,
        },
      ],
    };

    const html = build_order_detail_print_html(order, []);
    expect(html).toContain('dir="rtl"');
    expect(html).toContain("سجل محاكاة تدريبية للقراءة فقط");
    expect(html).not.toContain("<img src=x");
    expect(html).not.toContain("<b>زربيان</b>");
    expect(html).toContain("&lt;b&gt;زربيان&lt;/b&gt;");
  });

  it("builds XSS-safe analytics/forecasting report HTML", () => {
    const html = build_insights_print_html({
      title: "تحليل الأصناف",
      branchName: "فرع <سعوان>",
      through: "2026-12-28",
      orders: 42,
      sourceLabel: "السجل المشترك (تدريب + متصل)",
      categoryLabels: { STAR: "رائج وعالي القيمة" },
      items: [
        {
          sku: "BROAST-1",
          name: "بروست دجاج",
          category: "STAR",
          sold: 120,
          recent: 45,
          prior: 30,
          daily: [1, 2, 3, 2, 1, 3, 2],
          advice: "<script>bad()</script>",
        },
      ],
    });
    expect(html).toContain("فرع &lt;سعوان&gt;");
    expect(html).toContain("14 وحدة (7 أيام)");
    expect(html).not.toContain("<script>bad()</script>");
    expect(html).toContain("&lt;script&gt;bad()&lt;/script&gt;");
  });

  it("falls back to window.print() when popup is blocked", () => {
    const openSpy = vi.spyOn(window, "open").mockReturnValue(null);
    const printSpy = vi.spyOn(window, "print").mockImplementation(() => {});
    expect(open_and_print_html("<html></html>")).toBe(false);
    expect(printSpy).toHaveBeenCalledTimes(1);
    openSpy.mockRestore();
    printSpy.mockRestore();
  });
});
