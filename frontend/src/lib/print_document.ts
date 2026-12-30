import { display_order_reference } from "@/lib/order_reference";
import type { OrderDetailDTO, OrderStatusHistoryEntryDTO } from "@/api/api_types";
import { ORDER_ORIGIN_LABELS_AR, ORDER_STATUS_META } from "@/features/orders/order_labels";
import { format_order_item_option_safe } from "@/features/orders/order_items_table";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money, restaurant_amount } from "@/lib/format_money";

export interface InsightPrintItem {
  readonly sku: string;
  readonly name: string;
  readonly category: string;
  readonly sold: number;
  readonly recent: number;
  readonly prior: number;
  readonly daily: readonly number[];
  readonly advice?: string | null;
}

export interface InsightPrintReport {
  readonly title: string;
  readonly branchName: string;
  readonly through: string;
  readonly orders: number;
  readonly sourceLabel: string;
  readonly categoryLabels: Readonly<Record<string, string>>;
  readonly items: readonly InsightPrintItem[];
}

export function escape_print_html(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function wrap_a4_document(title: string, bodyHtml: string): string {
  return `<!doctype html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="utf-8" />
  <title>${escape_print_html(title)}</title>
  <style>
    @page { size: A4; margin: 16mm; }
    body { font-family: "IBM Plex Sans Arabic", "Segoe UI", Tahoma, Arial, sans-serif; color: #0B2E3B; margin: 0 auto; max-width: 780px; padding: 20px; line-height: 1.6; font-size: 13px; }
    h1 { font-size: 20px; margin: 0 0 6px; color: #0B2E3B; }
    h2 { font-size: 14px; margin: 18px 0 8px; padding-bottom: 4px; border-bottom: 1px solid #cbd5e1; }
    .meta { font-size: 12px; color: #475569; margin-bottom: 14px; }
    .mono { font-family: "IBM Plex Mono", monospace; direction: ltr; display: inline-block; }
    table { width: 100%; border-collapse: collapse; margin: 8px 0 12px; font-size: 12px; }
    th, td { padding: 8px 6px; border-bottom: 1px solid #e2e8f0; text-align: right; vertical-align: top; }
    th { background: #f1f5f9; font-weight: 700; color: #0B2E3B; }
    .num { text-align: left; white-space: nowrap; font-variant-numeric: tabular-nums; }
    .opt { font-size: 11px; color: #64748b; }
    .totals { max-width: 340px; margin-right: auto; font-size: 13px; }
    .totals div { display: flex; justify-content: space-between; padding: 4px 0; }
    .grand { font-weight: 700; font-size: 15px; border-top: 2px solid #0B2E3B; margin-top: 4px; padding-top: 6px; }
    .note { padding: 8px 10px; border: 1px solid #bae6fd; background: #f0f9ff; border-radius: 6px; font-size: 11px; color: #0c4a6e; margin: 10px 0; }
    .footer { margin-top: 24px; padding-top: 8px; border-top: 1px dashed #cbd5e1; font-size: 11px; color: #64748b; text-align: center; }
  </style>
</head>
<body>
  ${bodyHtml}
  <div class="footer">طُبع / صُدّر كـ PDF عند الطلب من المتصفح · ORDURA · ${escape_print_html(format_datetime_ar(new Date().toISOString()))}</div>
</body>
</html>`;
}

export function build_order_detail_print_html(
  order: OrderDetailDTO,
  history: readonly OrderStatusHistoryEntryDTO[] = [],
): string {
  const statusLabel = ORDER_STATUS_META[order.status]?.labelAr ?? order.status;
  const itemsHtml = (order.items ?? [])
    .map((item) => {
      const options = Array.isArray(item.options)
        ? item.options
            .map((opt) => format_order_item_option_safe(opt, order.currency))
            .filter((label): label is string => label !== null)
            .map((label) => `<div class="opt">+ ${escape_print_html(label)}</div>`)
            .join("")
        : "";
      return `<tr>
        <td><strong>${escape_print_html(item.item_name)}</strong>${options}</td>
        <td class="num">${escape_print_html(String(item.quantity))}</td>
        <td class="num">${escape_print_html(format_money(item.unit_price, { currency: order.currency }))}</td>
        <td class="num"><strong>${escape_print_html(format_money(item.line_total, { currency: order.currency }))}</strong></td>
      </tr>`;
    })
    .join("");

  const historyHtml = history
    .map(
      (entry) => `<tr>
        <td>${escape_print_html(ORDER_STATUS_META[entry.status]?.labelAr ?? entry.status)}</td>
        <td>${escape_print_html(ORDER_ORIGIN_LABELS_AR[entry.origin] ?? entry.origin)}</td>
        <td class="num">${escape_print_html(format_datetime_ar(entry.event_time))}</td>
      </tr>`,
    )
    .join("");

  const body = `
    <h1>ORDURA — تقرير تفاصيل الطلب <span class="mono">${escape_print_html(display_order_reference(order.external_order_id))}</span></h1>
    <div class="meta">
      <div>الشريك: <strong>${escape_print_html(order.source_name)}</strong> · الفرع: <strong>${escape_print_html(order.branch_name)}</strong> (<span class="mono">${escape_print_html(order.branch_code)}</span>)</div>
      <div>الحالة الحالية: <strong>${escape_print_html(statusLabel)}</strong> · مصدر الحالة: ${escape_print_html(ORDER_ORIGIN_LABELS_AR[order.status_origin] ?? order.status_origin)}</div>
      <div>وقت إنشاء الطلب: ${escape_print_html(format_datetime_ar(order.placed_at))} · وقت الوصول: ${escape_print_html(format_datetime_ar(order.received_at))}</div>
    </div>
    ${order.external_order_id.startsWith("SIM-") ? '<div class="note">سجل تاريخي للقراءة فقط — لا يمثل تحويلاً مالياً أو طلباً حياً.</div>' : ""}
    <h2>بنود الأصناف (${escape_print_html(String(order.items_count))})</h2>
    <table>
      <thead><tr><th>الصنف</th><th class="num">الكمية</th><th class="num">سعر الوحدة</th><th class="num">الإجمالي</th></tr></thead>
      <tbody>${itemsHtml || '<tr><td colspan="4">لا توجد بنود أصناف مسجلة.</td></tr>'}</tbody>
    </table>
    <div class="totals">
      <div><span>المجموع الفرعي</span><span>${escape_print_html(format_money(order.subtotal_amount, { currency: order.currency }))}</span></div>
      <div><span>الخصم</span><span>${escape_print_html(format_money(order.discount_total, { currency: order.currency }))}</span></div>
      <div><span>الضريبة</span><span>${escape_print_html(format_money(order.tax_total, { currency: order.currency }))}</span></div>
      <div class="grand"><span>إجمالي المطعم</span><span>${escape_print_html(format_money(restaurant_amount(order), { currency: order.currency }))}</span></div>
    </div>
    ${history.length > 0 ? `<h2>السجل الزمني للحالات</h2><table><thead><tr><th>الحالة</th><th>المصدر</th><th class="num">الوقت</th></tr></thead><tbody>${historyHtml}</tbody></table>` : ""}
  `;

  return wrap_a4_document(`تفاصيل الطلب ${display_order_reference(order.external_order_id)}`, body);
}

export function build_insights_print_html(report: InsightPrintReport): string {
  const rowsHtml = report.items
    .map((item) => {
      const cat = report.categoryLabels[item.category] ?? item.category;
      const weekSum = item.daily.reduce((acc, q) => acc + q, 0);
      const forecastText = item.daily.length > 0 ? `${weekSum} وحدة (7 أيام)` : "غير كافٍ";
      return `<tr>
        <td><strong>${escape_print_html(item.name)}</strong><div class="opt mono">${escape_print_html(item.sku)}</div></td>
        <td>${escape_print_html(cat)}</td>
        <td class="num">${escape_print_html(String(item.sold))}</td>
        <td class="num">${escape_print_html(String(item.recent))} / ${escape_print_html(String(item.prior))}</td>
        <td class="num">${escape_print_html(forecastText)}</td>
        <td>${escape_print_html(item.advice || "لا توجد توصية حالياً.")}</td>
      </tr>`;
    })
    .join("");

  const body = `
    <h1>ORDURA — ${escape_print_html(report.title)}</h1>
    <div class="meta">
      <div>الفرع: <strong>${escape_print_html(report.branchName)}</strong> · مصدر البيانات: <strong>${escape_print_html(report.sourceLabel)}</strong></div>
      <div>نافذة 180 يوماً حتى: <span class="mono">${escape_print_html(report.through)}</span> · إجمالي الطلبات المسلّمة: <strong>${escape_print_html(String(report.orders))}</strong></div>
    </div>
    <div class="note">تعتمد هذه التوقعات على المبيعات المسلّمة للمندوب وغير الملغاة المرتبطة بأصناف نشطة في الكتالوج، وتصدر يدوياً من المتصفح عند الطلب.</div>
    <h2>ملخص الأصناف والتوقعات والتوصيات</h2>
    <table>
      <thead>
        <tr>
          <th>الصنف</th>
          <th>التصنيف</th>
          <th class="num">الإجمالي</th>
          <th class="num">30 يوم / السابق</th>
          <th class="num">توقع 7 أيام</th>
          <th>التوصية</th>
        </tr>
      </thead>
      <tbody>${rowsHtml || '<tr><td colspan="6">لا توجد بيانات أصناف مرتبطة حالياً.</td></tr>'}</tbody>
    </table>
  `;

  return wrap_a4_document(`${report.title} — ${report.branchName}`, body);
}

export function open_and_print_html(html: string): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  const popup = window.open("", "_blank", "noopener,noreferrer,width=900,height=780");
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
