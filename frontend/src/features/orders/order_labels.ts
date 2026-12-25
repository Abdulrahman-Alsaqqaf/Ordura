import type {
  CanonicalOrderStatus,
  OrderIgnoredReason,
  OrderStatusOrigin,
  OrdersSortBy,
  OrdersSortOrder,
  OrderTransitionKind,
} from "@/api/api_types";
import type { BadgeProps } from "@/components/ui/badge";

export interface OrderStatusMeta {
  readonly labelAr: string;
  readonly badgeVariant: NonNullable<BadgeProps["variant"]>;
  readonly barClassName: string;
}

/**
 * Exhaustive Arabic labels and product-independent semantic colors for the exact
 * 7 canonical order statuses defined in Backend API Contract v2.3.0.
 * Shared across Restaurant, Cashier, and Platform views so every status keeps one
 * consistent visual identity regardless of `data-product` theme accents.
 */
export const ORDER_STATUS_META: Readonly<Record<CanonicalOrderStatus, OrderStatusMeta>> = {
  NEW: {
    labelAr: "جديد",
    badgeVariant: "info",
    barClassName: "bg-[var(--primitive-sky-600)] dark:bg-[var(--primitive-sky-400)]",
  },
  PENDING_CONFIRMATION: {
    labelAr: "بانتظار التأكيد",
    badgeVariant: "warning",
    barClassName: "bg-[var(--primitive-amber-500)] dark:bg-[var(--primitive-amber-400)]",
  },
  PREPARING: {
    labelAr: "قيد التحضير",
    badgeVariant: "carnelian",
    barClassName: "bg-[var(--primitive-orange-500)] dark:bg-[var(--primitive-orange-400)]",
  },
  READY: {
    labelAr: "جاهز للاستلام",
    badgeVariant: "success",
    barClassName: "bg-[var(--primitive-emerald-600)] dark:bg-[var(--primitive-emerald-400)]",
  },
  OUT_FOR_DELIVERY: {
    labelAr: "خارج للتوصيل",
    badgeVariant: "accent",
    barClassName: "bg-[var(--primitive-indigo-700)] dark:bg-[var(--primitive-indigo-300)]",
  },
  DELIVERED: {
    labelAr: "تم التوصيل",
    badgeVariant: "delivered",
    barClassName: "bg-[var(--primitive-teal-600)] dark:bg-[var(--primitive-teal-500)]",
  },
  CANCELLED: {
    labelAr: "ملغى",
    badgeVariant: "danger",
    barClassName: "bg-[var(--primitive-crimson-600)] dark:bg-[var(--primitive-crimson-400)]",
  },
};

export const ORDER_ORIGIN_LABELS_AR: Readonly<Record<OrderStatusOrigin, string>> = {
  SOURCE: "منصة التوصيل",
  STAFF: "طاقم المطعم",
};

export const ORDER_TRANSITION_KIND_LABELS_AR: Readonly<Record<OrderTransitionKind, string>> = {
  NORMAL: "انتقال اعتيادي",
  SKIPPED_STATES: "تخطّي مراحل وسيطة",
};

/**
 * Exhaustive Arabic labels for all 6 `ignored_reason` enum values in
 * `OrderStatusHistoryEntryDTO` (Backend API Contract v2.3.0).
 */
export const ORDER_IGNORED_REASON_LABELS_AR: Readonly<Record<OrderIgnoredReason, string>> = {
  TIME_ANOMALY: "شذوذ زمني في توقيت الحدث",
  SAME_STATUS: "تكرار الحالة نفسها",
  ALREADY_FINAL: "الطلب في حالة نهائية مسبقاً",
  CROSS_ORIGIN_FINAL_CONFLICT: "تعارض حالة نهائية بين مصدرين",
  BACKWARD_TRANSITION: "انتقال عكسي لحالة سابقة",
  OUT_OF_ORDER_EVENT: "حدث وارد خارج التسلسل الزمني",
};

export const ORDERS_SORT_BY_OPTIONS: readonly {
  readonly value: OrdersSortBy;
  readonly labelAr: string;
}[] = [
  { value: "placed_at", labelAr: "وقت الطلب" },
  { value: "updated_at", labelAr: "آخر تحديث" },
  { value: "total_amount", labelAr: "المبلغ الإجمالي" },
];

export const ORDERS_SORT_ORDER_OPTIONS: readonly {
  readonly value: OrdersSortOrder;
  readonly labelAr: string;
}[] = [
  { value: "desc", labelAr: "تنازلي (الأحدث / الأعلى)" },
  { value: "asc", labelAr: "تصاعدي (الأقدم / الأقل)" },
];

export const ORDERS_PAGE_SIZE_OPTIONS = [5, 10, 20, 50] as const;

export function get_order_status_meta(status: CanonicalOrderStatus): OrderStatusMeta {
  return ORDER_STATUS_META[status];
}

export function format_clock_skew_ar(clockSkewMs: number): string {
  if (clockSkewMs === 0) {
    return "0 مللي ثانية";
  }
  const absMs = Math.abs(clockSkewMs);
  const sign = clockSkewMs > 0 ? "+" : "-";
  if (absMs >= 1000) {
    const seconds = (absMs / 1000).toFixed(absMs % 1000 === 0 ? 0 : 1);
    return `${sign}${seconds} ثانية (${sign}${absMs} ms)`;
  }
  return `${sign}${absMs} مللي ثانية`;
}
