import { describe, expect, it, vi } from "vitest";
import type { OrderDetailDTO } from "@/api/api_types";
import {
  build_preparation_print_html,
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
    expect(html).toContain("سجل تاريخي للقراءة فقط");
    expect(html).not.toContain("<img src=x");
    expect(html).not.toContain("<b>زربيان</b>");
    expect(html).toContain("&lt;b&gt;زربيان&lt;/b&gt;");
  });

  it("builds an XSS-safe preparation list with one column for each day", () => {
    const html = build_preparation_print_html({
      branchName: "فرع <سعوان>",
      days: [{ date: "2026-12-31", expected: 26 }, { date: "2027-01-01", expected: 29 }],
      items: [{ name: "<script>bad()</script>", daily: [10.6, 14.2] }, { name: "نادر", daily: [] }],
    });
    expect(html).toContain("فرع &lt;سعوان&gt;");
    expect(html).not.toContain("<script>bad()</script>");
    expect(html).toContain('<td class="num">11</td><td class="num">14</td>');
    expect(html).toContain('<td class="num">26</td><td class="num">29</td>');
    expect(html).not.toContain("نادر");
  });

  it("writes the report into the new window instead of printing the page", () => {
    const popup = { opener: window, document: { open: vi.fn(), write: vi.fn(), close: vi.fn() }, focus: vi.fn(), print: vi.fn() };
    // As browsers do: with "noopener" the caller gets no window back.
    const openSpy = vi.spyOn(window, "open").mockImplementation((_url, _target, features) =>
      features?.includes("noopener") ? null : (popup as unknown as Window));
    expect(open_and_print_html("<html>تقرير</html>")).toBe(true);
    expect(popup.document.write).toHaveBeenCalledWith("<html>تقرير</html>");
    expect(popup.print).toHaveBeenCalledTimes(1);
    expect(popup.opener).toBeNull();
    openSpy.mockRestore();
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
