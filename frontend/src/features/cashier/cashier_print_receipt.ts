/**
 * Manual on-demand browser printing & PDF export for ORDURA Cashier (`window.open` + `print()`).
 * Strictly honors Approved Decision #1: ZERO automatic printing, ZERO thermal printer setup.
 * Supports 3 explicit templates with strict HTML escaping against XSS:
 * 1. `KITCHEN_TICKET` — Kitchen prep slip (items, quantities, options; NO prices)
 * 2. `COURIER_HANDOVER_SLIP` — Handover proof slip (order ref, partner, branch, handover time)
 * 3. `DETAILED_ADMIN_INVOICE` — Complete financial invoice for management/PDF review
 */
import type { OrderDetailDTO } from "@/api/api_types";
import type { OrderOperationsDetailDTO } from "@/api/order_ops_types";
import { OPERATIONAL_STATUS_META } from "@/features/cashier/order_ops_constants";
import { format_order_item_option_safe } from "@/features/orders/order_items_table";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money } from "@/lib/format_money";

export type ReceiptTemplateKind =
  | "KITCHEN_TICKET"
  | "COURIER_HANDOVER_SLIP"
  | "DETAILED_ADMIN_INVOICE";

function escape_html(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function build_receipt_html(
  ops: OrderOperationsDetailDTO,
  detail: OrderDetailDTO,
  template: ReceiptTemplateKind = "DETAILED_ADMIN_INVOICE",
): string {
  const statusLabel = OPERATIONAL_STATUS_META[ops.operational_status].labelAr;
  const showPrices = template === "DETAILED_ADMIN_INVOICE";
  const titleMap: Readonly<Record<ReceiptTemplateKind, string>> = {
    KITCHEN_TICKET: "وصل المطبخ — للتجهيز",
    COURIER_HANDOVER_SLIP: "وصل تسليم للمندوب",
    DETAILED_ADMIN_INVOICE: "فاتورة الإدارة التفصيلية",
  };

  const rowsHtml = (detail.items ?? [])
    .map((item) => {
      const options = Array.isArray(item.options)
        ? item.options
            .map((opt) => format_order_item_option_safe(opt, detail.currency))
            .filter((label): label is string => label !== null)
            .map((label) => `<div class="opt">+ ${escape_html(label)}</div>`)
            .join("")
        : "";
      const priceCell = showPrices
        ? `<td class="num">${escape_html(format_money(item.line_total, { currency: detail.currency }))}</td>`
        : `<td class="num qty">× ${escape_html(String(item.quantity))}</td>`;
      const subLine = showPrices
        ? `${escape_html(String(item.quantity))} × ${escape_html(format_money(item.unit_price, { currency: detail.currency }))}`
        : `الكمية: ${escape_html(String(item.quantity))}`;
      return `
        <tr>
          <td>
            <div class="item-name">${escape_html(item.item_name)}</div>
            <div class="item-sub">${subLine}</div>
            ${options}
          </td>
          ${priceCell}
        </tr>
      `;
    })
    .join("");

  const handoverBlock =
    template === "COURIER_HANDOVER_SLIP"
      ? `<div class="handover">
          <div><strong>وقت التسليم للمندوب:</strong> ${escape_html(ops.handed_to_courier_at ? format_datetime_ar(ops.handed_to_courier_at) : "لم يُسجّل بعد")}</div>
          <div><strong>عدد الأصناف:</strong> ${escape_html(String((detail.items ?? []).length))}</div>
          <div>تنتهي مسؤولية المطعم عند تسليم الطلب للمندوب (Handed Over).</div>
          <div class="sign">توقيع الموظف: ______________ &nbsp;&nbsp; توقيع المندوب: ______________</div>
        </div>`
      : "";

  const totalsHtml = showPrices
    ? `<div class="totals">
        <div><span>المجموع الفرعي</span><span>${escape_html(format_money(detail.subtotal_amount, { currency: detail.currency }))}</span></div>
        <div><span>الخصم</span><span>${escape_html(format_money(detail.discount_total, { currency: detail.currency }))}</span></div>
        <div><span>رسوم التوصيل</span><span>${escape_html(format_money(detail.delivery_fee, { currency: detail.currency }))}</span></div>
        <div><span>الضريبة</span><span>${escape_html(format_money(detail.tax_total, { currency: detail.currency }))}</span></div>
        <div class="grand"><span>الإجمالي</span><span>${escape_html(format_money(detail.total_amount, { currency: detail.currency }))}</span></div>
      </div>`
    : "";

  const reasonHtml = ops.reason
    ? `<div class="reason"><strong>السبب:</strong> ${escape_html(ops.reason)}</div>`
    : "";

  return `<!doctype html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="utf-8" />
  <title>${escape_html(titleMap[template])} — ${escape_html(ops.external_order_id)}</title>
  <style>
    body { font-family: "IBM Plex Sans Arabic", "Segoe UI", Tahoma, Arial, sans-serif; color: #0B2E3B; margin: 24px; max-width: ${showPrices ? "520px" : "420px"}; }
    h1 { font-size: 18px; margin: 0 0 4px; }
    .meta { font-size: 12px; color: #475569; margin-bottom: 12px; line-height: 1.7; }
    .mono { font-family: "IBM Plex Mono", monospace; direction: ltr; display: inline-block; }
    table { width: 100%; border-collapse: collapse; margin: 12px 0; font-size: 13px; }
    td { padding: 8px 0; border-bottom: 1px dashed #cbd5e1; vertical-align: top; }
    .num { text-align: left; white-space: nowrap; font-weight: 600; }
    .qty { font-size: 15px; }
    .item-name { font-weight: 700; }
    .item-sub, .opt { font-size: 11px; color: #64748b; }
    .totals { font-size: 13px; line-height: 1.9; margin-top: 8px; }
    .totals div { display: flex; justify-content: space-between; }
    .grand { font-size: 15px; font-weight: 700; border-top: 2px solid #0B2E3B; padding-top: 6px; margin-top: 6px; }
    .handover { margin-top: 12px; padding: 10px; border: 1px solid #0B6670; background: #f0f9fa; font-size: 12px; line-height: 1.8; }
    .sign { margin-top: 18px; }
    .reason { margin-top: 12px; padding: 8px; border: 1px solid #fca5a5; background: #fef2f2; font-size: 12px; }
    .footer { margin-top: 16px; font-size: 11px; color: #64748b; text-align: center; }
  </style>
</head>
<body>
  <h1>ORDURA — ${escape_html(titleMap[template])}</h1>
  <div class="meta">
    <div>رقم الطلب: <span class="mono">${escape_html(ops.external_order_id)}</span></div>
    <div>الشريك: ${escape_html(detail.source_name)} · الفرع: <span class="mono">${escape_html(detail.branch_code)}</span></div>
    <div>الحالة التشغيلية: <strong>${escape_html(statusLabel)}</strong> (v${ops.version})</div>
    <div>وقت الطلب: ${escape_html(format_datetime_ar(detail.placed_at))}</div>
  </div>
  <table>
    <tbody>${rowsHtml || '<tr><td colspan="2">لا توجد بنود أصناف مسجّلة.</td></tr>'}</tbody>
  </table>
  ${totalsHtml}
  ${handoverBlock}
  ${reasonHtml}
  <div class="footer">طُبع / صُدّر كـ PDF يدوياً عند الطلب من المتصفح · ${escape_html(format_datetime_ar(new Date().toISOString()))}</div>
</body>
</html>`;
}

export function print_order_receipt(
  ops: OrderOperationsDetailDTO,
  detail: OrderDetailDTO,
  template: ReceiptTemplateKind = "DETAILED_ADMIN_INVOICE",
): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  const html = build_receipt_html(ops, detail, template);
  const popup = window.open("", "_blank", "noopener,noreferrer,width=560,height=780");
  if (!popup) {
    window.print();
    return false;
  }
  popup.document.open();
  popup.document.write(html);
  popup.document.close();
  popup.focus();
  popup.print();
  return true;
}
