/**
 * Single Source of Truth for Cashier Operational Lifecycle (`ADR-008`, Slice S3).
 *
 * Centralizes:
 * - Operational status labels, tones, and order
 * - Allowed transitions & required Backend permissions (ZERO frontend default grants!)
 * - Error code -> clear Arabic messages (`403`, `404`, `409` conflict/transition, `422`)
 * - SLA overdue duration formatting & optional Web Audio chime for incoming orders
 *
 * Explicitly excludes `DELIVERED` — operational responsibility ends at `HANDED_TO_COURIER`.
 */
import { count_ar, ITEM_FORMS } from "@/lib/plural_ar";
import { is_api_error } from "@/api/api_error";
import type { OperationalOrderStatus, OrderOpsQueueItemDTO, PermissionKey } from "@/api/order_ops_types";
import type { BadgeProps } from "@/components/ui/badge";

export const OPERATIONAL_ORDER_STATUSES: readonly OperationalOrderStatus[] = [
  "PENDING_RESTAURANT",
  "ACCEPTED",
  "PREPARING",
  "READY_FOR_PICKUP",
  "HANDED_TO_COURIER",
  "REJECTED",
  "CANCELLED_EXCEPTION",
] as const;

export const OPERATIONAL_TERMINAL_STATUSES: ReadonlySet<OperationalOrderStatus> = new Set([
  "HANDED_TO_COURIER",
  "REJECTED",
  "CANCELLED_EXCEPTION",
]);

export interface OperationalStatusMeta {
  readonly labelAr: string;
  readonly shortLabelAr: string;
  readonly badgeVariant: NonNullable<BadgeProps["variant"]>;
}

export const OPERATIONAL_STATUS_META: Readonly<
  Record<OperationalOrderStatus, OperationalStatusMeta>
> = {
  PENDING_RESTAURANT: {
    labelAr: "بانتظار قبول المطعم",
    shortLabelAr: "بانتظار القبول",
    badgeVariant: "warning",
  },
  ACCEPTED: {
    labelAr: "مقبول",
    shortLabelAr: "مقبول",
    badgeVariant: "info",
  },
  PREPARING: {
    labelAr: "قيد التجهيز",
    shortLabelAr: "قيد التجهيز",
    badgeVariant: "brand",
  },
  READY_FOR_PICKUP: {
    labelAr: "جاهز للاستلام",
    shortLabelAr: "جاهز",
    badgeVariant: "success",
  },
  HANDED_TO_COURIER: {
    labelAr: "تم التسليم للمندوب",
    shortLabelAr: "سُلّم للمندوب",
    badgeVariant: "neutral",
  },
  REJECTED: {
    labelAr: "مرفوض",
    shortLabelAr: "مرفوض",
    badgeVariant: "danger",
  },
  CANCELLED_EXCEPTION: {
    labelAr: "ملغى استثنائياً",
    shortLabelAr: "ملغى استثنائياً",
    badgeVariant: "danger",
  },
};

export interface OpsActionSpec {
  readonly targetStatus: OperationalOrderStatus;
  readonly labelAr: string;
  readonly requiredPermission: PermissionKey;
  readonly requiresReason: boolean;
  readonly buttonVariant: "primary" | "outline" | "destructive";
  readonly dialogTitleAr?: string;
  readonly dialogDescriptionAr?: string;
  readonly shortcutHint?: string;
}

export const ALLOWED_OPS_ACTIONS: Readonly<
  Record<OperationalOrderStatus, readonly OpsActionSpec[]>
> = {
  PENDING_RESTAURANT: [
    {
      targetStatus: "ACCEPTED",
      labelAr: "قبول الطلب",
      requiredPermission: "orders.accept",
      requiresReason: false,
      buttonVariant: "primary",
      shortcutHint: "A",
    },
    {
      targetStatus: "REJECTED",
      labelAr: "رفض الطلب",
      requiredPermission: "orders.reject",
      requiresReason: true,
      buttonVariant: "destructive",
      dialogTitleAr: "رفض الطلب الجديد",
      dialogDescriptionAr: "يُشترط إدخال سبب واضح لرفض الطلب، ويُسجَّل القرار في سجل التدقيق.",
      shortcutHint: "R",
    },
  ],
  ACCEPTED: [
    {
      targetStatus: "PREPARING",
      labelAr: "بدء التجهيز",
      requiredPermission: "orders.update_status",
      requiresReason: false,
      buttonVariant: "primary",
      shortcutHint: "P",
    },
    {
      targetStatus: "CANCELLED_EXCEPTION",
      labelAr: "إلغاء استثنائي",
      requiredPermission: "orders.reject",
      requiresReason: true,
      buttonVariant: "destructive",
      dialogTitleAr: "إلغاء استثنائي بعد القبول",
      dialogDescriptionAr:
        "هذا الإجراء استثنائي ونهائي بعد قبول الطلب ويُشترط توثيق السبب في سجل التدقيق الأمني.",
    },
  ],
  PREPARING: [
    {
      targetStatus: "READY_FOR_PICKUP",
      labelAr: "جاهز للاستلام",
      requiredPermission: "orders.update_status",
      requiresReason: false,
      buttonVariant: "primary",
      shortcutHint: "D",
    },
    {
      targetStatus: "CANCELLED_EXCEPTION",
      labelAr: "إلغاء استثنائي",
      requiredPermission: "orders.reject",
      requiresReason: true,
      buttonVariant: "destructive",
      dialogTitleAr: "إلغاء استثنائي أثناء التجهيز",
      dialogDescriptionAr:
        "هذا الإجراء استثنائي ونهائي ويُشترط توثيق السبب في سجل التدقيق الأمني.",
    },
  ],
  READY_FOR_PICKUP: [
    {
      targetStatus: "HANDED_TO_COURIER",
      labelAr: "تسليم للمندوب",
      requiredPermission: "orders.update_status",
      requiresReason: false,
      buttonVariant: "primary",
      shortcutHint: "H",
    },
    {
      targetStatus: "CANCELLED_EXCEPTION",
      labelAr: "إلغاء استثنائي",
      requiredPermission: "orders.reject",
      requiresReason: true,
      buttonVariant: "destructive",
      dialogTitleAr: "إلغاء استثنائي قبل التسليم",
      dialogDescriptionAr:
        "هذا الإجراء استثنائي ونهائي ويُشترط توثيق السبب في سجل التدقيق الأمني.",
    },
  ],
  HANDED_TO_COURIER: [],
  REJECTED: [],
  CANCELLED_EXCEPTION: [],
};

export interface EvaluatedOpsAction extends OpsActionSpec {
  readonly permitted: boolean;
}

/**
 * Evaluates available operational actions strictly from Backend-provided permissions.
 * When `effectivePermissions` is null/empty (loading or denied), NO action is granted.
 */
export function get_available_ops_actions(
  currentStatus: OperationalOrderStatus,
  effectivePermissions: ReadonlySet<string> | null,
): EvaluatedOpsAction[] {
  const specs = ALLOWED_OPS_ACTIONS[currentStatus] ?? [];
  return specs.map((spec) => ({
    ...spec,
    permitted: effectivePermissions?.has(spec.requiredPermission) ?? false,
  }));
}

type OrderProgress = Pick<OrderOpsQueueItemDTO, "operational_status" | "cancelled_by_partner">;

/** The delivery app cancelled the order before the restaurant accepted it, so nobody ever worked on it. */
export function is_withdrawn_before_acceptance(order: OrderProgress): boolean {
  return Boolean(order.cancelled_by_partner) && order.operational_status === "PENDING_RESTAURANT";
}

export const WITHDRAWN_META = {
  labelAr: "ألغته شركة التوصيل",
  shortLabelAr: "ألغته الشركة",
  badgeVariant: "danger",
} as const;

export function is_finished_order(order: OrderProgress): boolean {
  return OPERATIONAL_TERMINAL_STATUSES.has(order.operational_status) || is_withdrawn_before_acceptance(order);
}

export function format_overdue_duration_ar(overdueSeconds: number): string {
  const total = Math.max(0, Math.floor(overdueSeconds));
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  if (mins >= 60) {
    const [big, small, bigUnit, smallUnit] =
      mins < 1440 ? [Math.floor(mins / 60), mins % 60, "س", "د"] : [Math.floor(mins / 1440), Math.floor((mins % 1440) / 60), "يوم", "س"];
    return `متأخر ${big} ${bigUnit}${small ? ` ${small} ${smallUnit}` : ""}`;
  }
  if (mins === 0) {
    return `متأخر ${secs} ث`;
  }
  if (secs === 0) {
    return `متأخر ${mins} د`;
  }
  return `متأخر ${mins} د ${secs} ث`;
}

/** "أقل من دقيقة"، "12 د"، "1 س 5 د"، "2 يوم 3 س" */
export function format_elapsed_ar(sinceIso: string | null | undefined, nowMs: number): string {
  const since = Date.parse(sinceIso ?? "");
  if (Number.isNaN(since)) return "—";
  const mins = Math.max(0, Math.floor((nowMs - since) / 60_000));
  if (mins === 0) return "أقل من دقيقة";
  return format_overdue_duration_ar(mins * 60).replace("متأخر ", "");
}

/** Staff call an order by its last digits, so "WSL-2026-1014" is shown large as "1014". */
export function short_order_number(externalOrderId: string): string {
  return externalOrderId.match(/(\d{1,4})\D*$/)?.[1] ?? externalOrderId;
}

export function extract_error_detail(error: unknown): string {
  if (!is_api_error(error)) {
    return "";
  }
  if (typeof error.detail === "string" && error.detail.trim()) {
    return error.detail.trim();
  }
  const body = error.responseBody;
  if (body && typeof body === "object" && "detail" in body) {
    const rawDetail = (body as { detail?: unknown }).detail;
    if (typeof rawDetail === "string" && rawDetail.trim()) {
      return rawDetail.trim();
    }
  }
  return "";
}

export interface OpsErrorNotice {
  readonly status: number | null;
  readonly isVersionConflict: boolean;
  readonly messageAr: string;
}

export function map_order_ops_error_ar(error: unknown): OpsErrorNotice {
  if (!is_api_error(error)) {
    return {
      status: null,
      isVersionConflict: false,
      messageAr: "تعذّر تنفيذ العملية بسبب خطأ غير متوقع. يرجى إعادة المحاولة.",
    };
  }
  const detailLower = extract_error_detail(error).toLowerCase();
  if (error.status === 403) {
    return {
      status: 403,
      isVersionConflict: false,
      messageAr: "ليس لديك صلاحية لتنفيذ هذا الإجراء على هذا الطلب أو الفرع.",
    };
  }
  if (error.status === 404) {
    return {
      status: 404,
      isVersionConflict: false,
      messageAr: "الطلب غير موجود ضمن نطاق مطعمك أو تم نقله.",
    };
  }
  if (error.status === 409) {
    if (detailLower.includes("version conflict")) {
      return {
        status: 409,
        isVersionConflict: true,
        messageAr:
          "تم تحديث هذا الطلب من موظف أو شاشة أخرى. حدّثنا بياناته، فراجع حالته الجديدة ثم أعد المحاولة.",
      };
    }
    if (detailLower.includes("partner cancelled")) {
      return {
        status: 409,
        isVersionConflict: false,
        messageAr: "ألغت شركة التوصيل هذا الطلب، فلا تجهّزه.",
      };
    }
    return {
      status: 409,
      isVersionConflict: false,
      messageAr: "لا يمكن الانتقال إلى هذه الحالة من الحالة الحالية للطلب.",
    };
  }
  if (error.status === 422) {
    return {
      status: 422,
      isVersionConflict: false,
      messageAr: "البيانات غير مكتملة. اكتب سبباً واضحاً لإتمام الرفض أو الإلغاء.",
    };
  }
  return {
    status: error.status,
    isVersionConflict: false,
    messageAr: "تعذّر الاتصال بالخادم لإتمام العملية. يرجى التحقق من الاتصال وإعادة المحاولة.",
  };
}

/**
 * Generates a unique idempotency key per user action click so retries never duplicate events.
 */
export function generate_idempotency_key(prefix: string): string {
  const randomPart =
    typeof globalThis.crypto !== "undefined" && typeof globalThis.crypto.randomUUID === "function"
      ? globalThis.crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `${prefix}-${randomPart}`.slice(0, 128);
}

/**
 * Synthesizes a short dual-tone notification chime using Web Audio API
 * (zero external audio files; gracefully no-ops when unsupported or blocked by autoplay policy).
 */
export function play_new_order_chime(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  const AudioCtx =
    window.AudioContext ||
    (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!AudioCtx) {
    return false;
  }
  try {
    const ctx = new AudioCtx();
    const now = ctx.currentTime;
    const playTone = (freq: number, start: number, duration: number) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, start);
      gain.gain.setValueAtTime(0.001, start);
      gain.gain.exponentialRampToValueAtTime(0.16, start + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, start + duration);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(start);
      osc.stop(start + duration);
    };
    playTone(880, now, 0.14);
    playTone(1174.66, now + 0.15, 0.22);
    window.setTimeout(() => {
      void ctx.close().catch(() => {});
    }, 500);
    return true;
  } catch {
    return false;
  }
}

/** "3× شاورما، 1× بيبسي" with at most two names, so a row stays one or two lines high. */
export function summarize_lines_ar(
  lines: readonly { readonly item_name: string; readonly quantity: number }[],
): string {
  if (lines.length === 0) return "—";
  const shown = lines.slice(0, 2).map((line) => `${line.quantity}× ${line.item_name}`).join("، ");
  const hidden = lines.length - 2;
  if (hidden <= 0) return shown;
  return `${shown}، و${count_ar(hidden, ITEM_FORMS).replace("صنف واحد", "صنف آخر")}`;
}
