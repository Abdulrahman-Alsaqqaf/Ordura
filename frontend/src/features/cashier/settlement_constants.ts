/**
 * Shared constants, exact BigInt/Decimal helpers, Arabic labels, error mapping,
 * and XSS-safe printable/PDF statement HTML builder for Slice S4 Settlements.
 */
import { is_api_error } from "@/api/api_error";
import type {
  SettlementDetailDTO,
  SettlementSummaryDTO,
  SettlementEventType,
  SettlementPeriodType,
  SettlementStatus,
} from "@/api/settlement_types";
import type { BadgeProps } from "@/components/ui/badge";
import { extract_error_detail } from "@/features/cashier/order_ops_constants";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money } from "@/lib/format_money";
import { open_and_print_html } from "@/lib/print_document";

export const SETTLEMENT_STATUS_META: Readonly<
  Record<
    SettlementStatus,
    { readonly labelAr: string; readonly badgeVariant: NonNullable<BadgeProps["variant"]> }
  >
> = {
  DRAFT: { labelAr: "مسودة", badgeVariant: "warning" },
  APPROVED: { labelAr: "معتمدة", badgeVariant: "info" },
  PARTIALLY_PAID: { labelAr: "مسدّدة جزئياً", badgeVariant: "orange" },
  SETTLED: { labelAr: "مسوّاة بالكامل", badgeVariant: "success" },
  CANCELLED: { labelAr: "ملغاة", badgeVariant: "danger" },
};

export const SETTLEMENT_PERIOD_LABELS_AR: Readonly<Record<SettlementPeriodType, string>> = {
  MONTHLY: "شهري",
  BIWEEKLY_15D: "كل 15 يوماً",
  CUSTOM: "فترة مخصصة",
};

export const SETTLEMENT_EVENT_LABELS_AR: Readonly<Record<SettlementEventType, string>> = {
  SETTLEMENT_CREATED: "إنشاء مسودة تسوية",
  SETTLEMENT_APPROVED: "اعتماد التسوية",
  PAYMENT_RECORDED: "تسجيل دفعة",
  SETTLEMENT_CANCELLED: "إلغاء التسوية",
};

export const SETTLEMENT_STATUSES: readonly SettlementStatus[] = [
  "DRAFT",
  "APPROVED",
  "PARTIALLY_PAID",
  "SETTLED",
  "CANCELLED",
] as const;

export const SETTLEMENT_PERIOD_TYPES: readonly SettlementPeriodType[] = [
  "MONTHLY",
  "BIWEEKLY_15D",
  "CUSTOM",
] as const;

/** Parses an exact signed decimal string with <= 3 fractional digits to BigInt micro-units (1e-3). */
export function parse_decimal_micro(raw: string): bigint | null {
  const trimmed = raw.trim();
  if (!trimmed) return 0n;
  const match = /^(-?)(\d+)(?:\.(\d{1,3}))?$/.exec(trimmed);
  if (!match) return null;
  const sign = match[1] === "-" ? -1n : 1n;
  const whole = BigInt(match[2] ?? "0");
  const fracRaw = (match[3] ?? "").padEnd(3, "0");
  return sign * (whole * 1000n + BigInt(fracRaw));
}

export function format_micro_decimal(micro: bigint): string {
  const neg = micro < 0n;
  const abs = neg ? -micro : micro;
  const whole = abs / 1000n;
  const frac = (abs % 1000n).toString().padStart(3, "0");
  return `${neg ? "-" : ""}${whole.toString()}.${frac}`;
}

export function compute_preview_due_and_diff(
  grossStr: string,
  deductionsStr: string,
  adjustmentStr: string,
): { valid: boolean; dueStr: string; diffStr: string; errorAr?: string } {
  const gross = parse_decimal_micro(grossStr);
  const deductions = parse_decimal_micro(deductionsStr);
  const adjustment = parse_decimal_micro(adjustmentStr);
  if (gross === null || deductions === null || adjustment === null) {
    return {
      valid: false,
      dueStr: "0.000",
      diffStr: "0.000",
      errorAr: "أدخل قيماً رقمية صحيحة بحد أقصى 3 خانات عشرية.",
    };
  }
  if (deductions < 0n) {
    return {
      valid: false,
      dueStr: "0.000",
      diffStr: "0.000",
      errorAr: "لا يمكن أن يكون مبلغ الخصومات/الاستقطاعات سالباً.",
    };
  }
  const due = gross - deductions + adjustment;
  if (due < 0n) {
    return {
      valid: false,
      dueStr: format_micro_decimal(due),
      diffStr: format_micro_decimal(due - gross),
      errorAr: "لا يمكن أن يكون المبلغ المستحق سالباً.",
    };
  }
  return {
    valid: true,
    dueStr: format_micro_decimal(due),
    diffStr: format_micro_decimal(due - gross),
  };
}

export function map_settlement_error_ar(error: unknown): {
  readonly status: number | null;
  readonly isVersionConflict: boolean;
  readonly messageAr: string;
} {
  if (!is_api_error(error)) {
    return {
      status: null,
      isVersionConflict: false,
      messageAr: "تعذّر إتمام العملية المالية بسبب خطأ غير متوقع.",
    };
  }
  const detail = extract_error_detail(error);
  const lower = detail.toLowerCase();
  if (error.status === 403) {
    return {
      status: 403,
      isVersionConflict: false,
      messageAr: "ليس لديك صلاحية تنفيذ هذا الإجراء المالي على هذا الفرع.",
    };
  }
  if (error.status === 404) {
    return {
      status: 404,
      isVersionConflict: false,
      messageAr: "التسوية أو الفرع أو قناة الشريك غير موجودة ضمن نطاق مطعمك.",
    };
  }
  if (error.status === 409) {
    if (lower.includes("version conflict")) {
      return {
        status: 409,
        isVersionConflict: true,
        messageAr: "تم تعديل هذه التسوية من مستخدم أو جلسة أخرى. حدّث البيانات قبل إعادة المحاولة.",
      };
    }
    if (lower.includes("overpayment") || lower.includes("exceeds remaining")) {
      return {
        status: 409,
        isVersionConflict: false,
        messageAr: "مبلغ الدفعة يتجاوز الرصيد المتبقي؛ الدفع الزائد غير مسموح.",
      };
    }
    if (lower.includes("orders changed since")) {
      return {
        status: 409,
        isVersionConflict: false,
        messageAr: "ألغى التطبيق طلباً في هذه المسودة أو عدّل مبلغه بعد إنشائها. ألغِ المسودة ثم أنشئها من جديد.",
      };
    }
    if (lower.includes("concurrently claimed")) {
      return {
        status: 409,
        isVersionConflict: false,
        messageAr: "بعض الطلبات أُدرجت بالفعل في تسوية نشطة أخرى بالتزامن.",
      };
    }
    return {
      status: 409,
      isVersionConflict: false,
      messageAr: detail || "تعارض مع الحالة الحالية للتسوية.",
    };
  }
  if (error.status === 422) {
    return {
      status: 422,
      isVersionConflict: false,
      messageAr: detail || "بيانات التسوية غير مكتملة أو غير صالحة.",
    };
  }
  return {
    status: error.status,
    isVersionConflict: false,
    messageAr: "تعذّر الاتصال بالخادم لإتمام العملية المالية.",
  };
}

function escape_html(val: string): string {
  return val
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function build_settlement_statement_html(
  settlement: SettlementDetailDTO,
  labels: { readonly branchName: string; readonly partnerName: string },
): string {
  const fmt = (amt: string) => format_money(amt, { currency: settlement.currency });
  const orderRows = settlement.orders
    .map(
      (o) => `<tr>
        <td class="mono">${escape_html(o.order_external_id)}</td>
        <td>${escape_html(format_datetime_ar(o.handed_to_courier_at))}</td>
        <td class="num">${escape_html(fmt(o.order_total_amount))}</td>
      </tr>`,
    )
    .join("");
  const payRows = settlement.payments
    .map(
      (p) => `<tr>
        <td>${escape_html(format_datetime_ar(p.paid_at))}</td>
        <td class="mono">${escape_html(p.payment_reference ?? "—")}</td>
        <td>${escape_html(p.notes ?? "—")}</td>
        <td class="num">${escape_html(fmt(p.amount))}</td>
      </tr>`,
    )
    .join("");

  return `<!doctype html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="utf-8" />
  <title>كشف تسوية ${escape_html(settlement.id.slice(0, 8))}</title>
  <style>
    body { font-family: "IBM Plex Sans Arabic", "Segoe UI", Tahoma, Arial, sans-serif; color: #0B2E3B; margin: 28px; }
    h1 { font-size: 20px; margin: 0 0 4px; }
    h2 { font-size: 14px; margin: 18px 0 6px; border-bottom: 1px solid #cbd5e1; padding-bottom: 4px; }
    .meta { font-size: 12px; color: #475569; line-height: 1.8; }
    .summary { display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; margin: 14px 0; }
    .kpi { border: 1px solid #cbd5e1; padding: 8px; border-radius: 6px; }
    .kpi .k { font-size: 11px; color: #64748b; }
    .kpi .v { font-size: 14px; font-weight: 700; margin-top: 2px; }
    table { width: 100%; border-collapse: collapse; font-size: 12px; }
    th, td { border-bottom: 1px solid #e2e8f0; padding: 6px 8px; text-align: right; }
    th { background: #f8fafc; font-weight: 600; }
    .num { text-align: left; font-variant-numeric: tabular-nums; white-space: nowrap; }
    .mono { font-family: "IBM Plex Mono", monospace; direction: ltr; display: inline-block; }
    .footer { margin-top: 20px; font-size: 11px; color: #64748b; text-align: center; }
  </style>
</head>
<body>
  <h1>ORDURA: كشف تسوية شريك توصيل</h1>
  <div class="meta">
    <div>المعرّف: <span class="mono">${escape_html(settlement.id)}</span>، الإصدار: v${settlement.version}</div>
    <div>الفرع: ${escape_html(labels.branchName)}، الشريك: ${escape_html(labels.partnerName)}</div>
    <div>الفترة (${escape_html(SETTLEMENT_PERIOD_LABELS_AR[settlement.period_type])}): ${escape_html(format_datetime_ar(settlement.period_start))} إلى ${escape_html(format_datetime_ar(settlement.period_end))}</div>
    <div>الحالة: <strong>${escape_html(SETTLEMENT_STATUS_META[settlement.status].labelAr)}</strong>، عدد الطلبات: ${settlement.orders_count}</div>
  </div>
  <div class="summary">
    <div class="kpi"><div class="k">إجمالي المبيعات</div><div class="v">${escape_html(fmt(settlement.gross_sales_amount))}</div></div>
    <div class="kpi"><div class="k">المبلغ المستحق</div><div class="v">${escape_html(fmt(settlement.due_amount))}</div></div>
    <div class="kpi"><div class="k">المدفوع</div><div class="v">${escape_html(fmt(settlement.paid_amount))}</div></div>
    <div class="kpi"><div class="k">المتبقي</div><div class="v">${escape_html(fmt(settlement.remaining_amount))}</div></div>
    <div class="kpi"><div class="k">العمولة والتعديلات</div><div class="v">${escape_html(fmt(settlement.difference_amount))}</div></div>
  </div>
  <h2>الطلبات الداخلة في التسوية (${settlement.orders.length})</h2>
  <table><thead><tr><th>رقم الطلب</th><th>وقت التسليم للمندوب</th><th class="num">الإجمالي</th></tr></thead><tbody>${orderRows}</tbody></table>
  <h2>سجل الدفعات (${settlement.payments.length})</h2>
  <table><thead><tr><th>التاريخ</th><th>المرجع</th><th>ملاحظات</th><th class="num">المبلغ</th></tr></thead><tbody>${payRows || '<tr><td colspan="4">لا توجد دفعات مسجلة.</td></tr>'}</tbody></table>
  <div class="footer">طُبع / صُدّر كـ PDF عند الطلب عبر المتصفح، ${escape_html(format_datetime_ar(new Date().toISOString()))}</div>
</body>
</html>`;
}

export function print_settlement_statement(
  settlement: SettlementDetailDTO,
  labels: { readonly branchName: string; readonly partnerName: string },
): boolean {
  if (typeof window === "undefined") return false;
  const html = build_settlement_statement_html(settlement, labels);
  return open_and_print_html(html);
}

// Yemen local calendar. Settlement periods have an exclusive upper bound.
export function aden_day(timestamp: number): string {
  return new Date(timestamp + 3 * 3600000).toISOString().slice(0, 10);
}

export function due_label(end: string, now = Date.now()): string {
  const date = aden_day(Date.parse(end) - 1);
  const days = (Date.parse(date) - Date.parse(aden_day(now))) / 86400000;
  const timing = days < 0 ? `متأخر منذ ${-days} يوم` : days === 0 ? "اليوم" : `باقي ${days} يوم`;
  return `الاستحقاق ${date}، ${timing}`;
}

export function receivables(rows: SettlementSummaryDTO[]) {
  const groups = new Map<string, {
    integration: string; currency: string; paid: bigint; remaining: bigint; next: string | null;
  }>();
  for (const row of rows) {
    if (row.status === "DRAFT" || row.status === "CANCELLED") continue;
    const key = row.integration_id + ":" + row.currency;
    const group = groups.get(key) ?? {
      integration: row.integration_id, currency: row.currency, paid: 0n, remaining: 0n, next: null,
    };
    const paid = parse_decimal_micro(row.paid_amount);
    const remaining = parse_decimal_micro(row.remaining_amount);
    if (paid === null || remaining === null) throw new Error("Invalid settlement amount");
    group.paid += paid;
    group.remaining += remaining;
    if (remaining > 0n && (!group.next || Date.parse(row.period_end) < Date.parse(group.next))) {
      group.next = row.period_end;
    }
    groups.set(key, group);
  }
  return Array.from(groups.values());
}
