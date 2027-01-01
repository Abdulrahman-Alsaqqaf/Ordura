import type { ActOnDecisionRequest, ActionFeedItemDTO } from "@/api/api_types";
import { count_ar } from "@/lib/plural_ar";
import { relative_time_ar } from "@/lib/relative_time";

type ActionStatus = ActOnDecisionRequest["to_status"];

interface DecisionWording {
  /** The part of the work this belongs to. */
  readonly area: string;
  readonly go: string;
  readonly done: string;
  /** Whether the main step is opening another page or just knowing about it. */
  readonly lead: "go" | "done";
}

const BY_KIND: Partial<Record<NonNullable<ActionFeedItemDTO["evidence"]>["kind"], DecisionWording>> = {
  ORDERS: { area: "الطلبات", go: "شاهد التوقعات", done: "اطّلعت", lead: "done" },
  TODAY: { area: "طلبات اليوم", go: "افتح الطلبات", done: "تأكدت منه", lead: "done" },
  PARTNER_STOPPED: { area: "تطبيقات التوصيل", go: "افتح إعدادات التطبيقات", done: "تأكدت منه", lead: "done" },
  CANCELLATIONS: { area: "الطلبات", go: "راجع الطلبات الملغاة", done: "عالجته", lead: "go" },
  ACCEPTANCE: { area: "الكاشير", go: "افتح شاشة الكاشير", done: "عالجته", lead: "go" },
  UNSENT: { area: "تطبيقات التوصيل", go: "شاهد أسباب الفشل", done: "عالجته", lead: "go" },
  DISH_STOPPED: { area: "الأصناف", go: "راجع ربط الصنف", done: "تأكدت منه", lead: "done" },
  PRICE: { area: "الأسعار", go: "عدّل السعر", done: "عالجته", lead: "go" },
  UNLINKED: { area: "الأصناف", go: "اربط الأصناف", done: "عالجته", lead: "go" },
  PEAK: { area: "التجهيز", go: "شاهد التوقعات", done: "جهّزت لها", lead: "done" },
  DISCOUNT: { area: "العروض", go: "جهّز العرض", done: "تم", lead: "go" },
};

const BY_TYPE: Readonly<Record<string, DecisionWording>> = {
  DEMAND_ANOMALY: BY_KIND.ORDERS!,
  OPERATIONAL_DISRUPTION: { area: "التشغيل", go: "افتح الصفحة", done: "عالجته", lead: "go" },
  SILENT_OUT_OF_STOCK: BY_KIND.DISH_STOPPED!,
  NEGATIVE_MARGIN: BY_KIND.PRICE!,
  WEAK_MARGIN: BY_KIND.PRICE!,
  MAPPING_GAP: BY_KIND.UNLINKED!,
  PEAK_READINESS: BY_KIND.PEAK!,
  PROMO_RECOMMENDATION: BY_KIND.DISCOUNT!,
};

export function decision_wording(item: ActionFeedItemDTO): DecisionWording {
  if (item.evidence?.kind === "TODAY" && item.target_route === "/integrations") {
    return { ...BY_KIND.TODAY!, go: "افتح إعدادات التطبيقات" };
  }
  // Advice to show a dish better, without a discount.
  if (item.decision_type === "PROMO_RECOMMENDATION" && !item.suggested_discount_pct) {
    return { area: "الأصناف", go: "افتح الأصناف", done: "تم", lead: "done" };
  }
  return (
    (item.evidence && BY_KIND[item.evidence.kind]) ??
    BY_TYPE[item.decision_type] ?? { area: "التشغيل", go: "افتح الصفحة", done: "تم", lead: "go" }
  );
}

const PROMO_REASONS: ReadonlyArray<readonly [string, string]> = [
  ["R1_", "قلّ الطلب عليه في آخر شهرين، وخصم مؤقت قد يعيد زبائنه. لا يُنشر العرض قبل موافقتك."],
  ["R2_", "يطلبه الزبائن كثيرًا مع صنف آخر، فباقة تجمعهما قد ترفع قيمة الطلب. لا يُنشر العرض قبل موافقتك."],
  ["R4_", "يزيد الطلب عليه يومي الخميس والجمعة، فأبرزه في التطبيقات قبلهما."],
];

/** What happened, then what to do about it. */
export function decision_sentences(item: ActionFeedItemDTO): { readonly what: string; readonly next: string | null } {
  if (item.decision_type === "PROMO_RECOMMENDATION") {
    const reason = PROMO_REASONS.find(([rule]) => item.rule_code?.startsWith(rule))?.[1];
    // The profit was checked only when the cost and the commission are known.
    const profit =
      item.guardrail_status === "REVIEW_REQUIRED_MISSING_DATA"
        ? "لم نحسب الربح لأن التكلفة أو العمولة غير مسجلة، فراجعه قبل العرض."
        : null;
    return { what: reason ?? item.reason_ar, next: profit };
  }
  if (item.evidence?.kind === "PEAK") return { what: `${item.expected_impact_ar} ${item.reason_ar}`, next: null };
  if (item.evidence?.kind === "TODAY") return { what: `${item.summary_ar} ${item.reason_ar}`, next: item.expected_impact_ar };
  // The figure already says the numbers of these two.
  if (item.evidence?.kind === "ORDERS" || item.evidence?.kind === "UNSENT") {
    return { what: item.expected_impact_ar, next: null };
  }
  return { what: item.summary_ar, next: item.expected_impact_ar };
}

export const OUTCOME_AR: Readonly<Record<ActionStatus, string>> = {
  PENDING: "عاد إلى القائمة",
  REVIEWED: "تم",
  ACCEPTED: "تم",
  RESOLVED: "انتهت المشكلة",
  SNOOZED: "مؤجل",
  DISMISSED: "لا يناسبني",
  FALSE_ALARM: "التنبيه غير صحيح",
};

export interface DeclineChoice {
  readonly label: string;
  readonly request: ActOnDecisionRequest;
}

export function decline_choices(item: ActionFeedItemDTO): DeclineChoice[] {
  const reason = (label: string, dismiss_reason: NonNullable<ActOnDecisionRequest["dismiss_reason"]>): DeclineChoice => ({
    label,
    request: { to_status: "DISMISSED", dismiss_reason, cooldown_days: 14 },
  });
  if (item.evidence?.kind === "TODAY") {
    // Both answers hold for this day only, since tomorrow brings its own alert.
    return [
      reason("أعرف السبب", "ALREADY_PLANNED"),
      { label: "التنبيه غير صحيح", request: { to_status: "FALSE_ALARM" } },
    ];
  }
  const promo = item.decision_type === "PROMO_RECOMMENDATION";
  return [
    reason("خططت له من قبل", "ALREADY_PLANNED"),
    reason("لا يناسب مطعمي", "NOT_SUITABLE"),
    ...(promo ? [reason("ربحه قليل", "WEAK_MARGIN"), reason("التطبيق لا يدعمه", "PARTNER_UNSUPPORTED")] : []),
    ...(item.allowed_actions.includes("FALSE_ALARM")
      ? [{ label: "التنبيه غير صحيح", request: { to_status: "FALSE_ALARM" } as ActOnDecisionRequest }]
      : []),
  ];
}

const HOUR_MS = 3_600_000;
const ADEN_OFFSET_MS = 3 * HOUR_MS;

export interface ReminderChoice {
  readonly label: string;
  /** With the Sanaa offset, as the API requires. */
  readonly until: string;
}

function sanaa_iso(ms: number): string {
  return `${new Date(ms + ADEN_OFFSET_MS).toISOString().slice(0, 19)}+03:00`;
}

/** Times a manager would say out loud, all in the future. */
export function reminder_choices(now: number, todayOnly = false): ReminderChoice[] {
  const midnight = Math.floor((now + ADEN_OFFSET_MS) / (24 * HOUR_MS)) * 24 * HOUR_MS - ADEN_OFFSET_MS;
  const at = (day: number, hour: number) => midnight + (day * 24 + hour) * HOUR_MS;
  const choices = [
    { label: "بعد ساعتين", ms: now + 2 * HOUR_MS },
    { label: "الساعة 6 مساءً", ms: at(0, 18) },
    { label: "غدًا 9 صباحًا", ms: at(1, 9) },
    { label: "بعد أسبوع", ms: at(7, 9) },
  ];
  // "At 6" says nothing new when it is about two hours away or already past.
  return choices
    .filter((choice) => choice.label !== "الساعة 6 مساءً" || choice.ms - now > 3 * HOUR_MS)
    .filter((choice) => !todayOnly || choice.ms < at(1, 0))
    .map(({ label, ms }) => ({ label, until: sanaa_iso(ms) }));
}

/** Whether a moment falls on today's date in Sanaa. */
export function is_today_in_sanaa(iso: string | null | undefined, now: number): boolean {
  if (!iso) return false;
  const day = (ms: number) => Math.floor((ms + ADEN_OFFSET_MS) / (24 * HOUR_MS));
  return day(Date.parse(iso)) === day(now);
}

/** Hour of the day in Sanaa with its minutes as a fraction. */
export function sanaa_hour(now: number): number {
  return ((now + ADEN_OFFSET_MS) / HOUR_MS) % 24;
}

const HOURS_LEFT = { one: "ساعة", two: "ساعتين", few: "ساعات", many: "ساعة" };
const MINUTES_LEFT = { one: "دقيقة", two: "دقيقتين", few: "دقائق", many: "دقيقة" };

/** When a rush begins, or when any other alert appeared. The two must never read alike. */
export function decision_time_ar(item: ActionFeedItemDTO, now: number): string {
  const { kind, start_hour: start, end_hour: end } = item.evidence ?? {};
  if (kind !== "PEAK" || start == null || end == null) return `ظهر ${relative_time_ar(item.created_at, now)}`;
  const hour = sanaa_hour(now);
  const length = (end - start + 24) % 24;
  if ((hour - start + 24) % 24 < length) return "الزحمة الآن";
  const left = (start - hour + 24) % 24;
  return left < 1
    ? `تبدأ بعد ${count_ar(Math.max(1, Math.round(left * 60)), MINUTES_LEFT)}`
    : `تبدأ بعد نحو ${count_ar(Math.round(left), HOURS_LEFT)}`;
}
