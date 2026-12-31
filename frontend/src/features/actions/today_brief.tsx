import { AlertTriangle } from "lucide-react";
import type { OwnerDailyBriefDTO } from "@/api/api_types";
import { DishPhoto } from "@/components/brand/dish_photo";
import { cn } from "@/lib/cn";
import { hour_ar } from "@/lib/hour_ar";
import { count_ar, ORDER_FORMS } from "@/lib/plural_ar";

type BriefLine = OwnerDailyBriefDTO["lines"][number];

/** The next decision is often the same sentence as the top alert, and nobody needs it twice. */
function distinct_brief_lines(lines: readonly BriefLine[]): readonly BriefLine[] {
  return lines.filter((line, index) => lines.findIndex((other) => other.text_ar === line.text_ar) === index);
}

/** The brief as a short list: what it is about on the right, the sentence beside it. */
function BriefLines({ lines, className }: { readonly lines: readonly BriefLine[]; readonly className?: string }) {
  return (
    <dl className={cn("m-0 divide-y divide-[var(--color-border-subtle)] text-sm leading-relaxed", className)}>
      {distinct_brief_lines(lines).map((line) => (
        <div key={line.key} className="grid gap-x-4 py-2.5 first:pt-0 last:pb-0 sm:grid-cols-[7.5rem_1fr]">
          <dt className="text-[var(--color-text-secondary)]">{line.label_ar}</dt>
          <dd
            className={cn(
              "m-0",
              line.is_insufficient_data
                ? "text-[var(--color-text-secondary)]"
                : "font-medium text-[var(--color-text-primary)]",
            )}
          >
            {line.text_ar}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** Closer than this to the usual count is an ordinary day. */
const ORDINARY_SHARE = 0.1;

function yesterday_text(orders: number, usual: number): string {
  const verdict =
    Math.abs(orders - usual) <= usual * ORDINARY_SHARE
      ? "كالمعتاد"
      : orders > usual
        ? "أكثر من المعتاد"
        : "أقل من المعتاد";
  return `أمس: ${orders === 0 ? "لا طلبات" : count_ar(orders, ORDER_FORMS)}، ${verdict}`;
}

type Today = NonNullable<OwnerDailyBriefDTO["today"]>;

const orders_text = (orders: number) => (orders === 0 ? "لا طلبات" : count_ar(orders, ORDER_FORMS));

/** Before the first orders are due there is nothing to compare yet, only the whole day. */
function today_text({ orders, expected_so_far: soFar, expected_total: total }: Today): string {
  return soFar < 1
    ? `اليوم: ${orders_text(orders)} حتى الآن، والمتوقع لليوم كله نحو ${total}`
    : `اليوم: ${orders_text(orders)} حتى الآن، والمتوقع حتى هذه الساعة نحو ${soFar}`;
}

/** Shown first and only when today runs far from the forecast. */
function TodayAlert({ today }: { readonly today: Today }) {
  return (
    <div role="status" className="border-s-4 border-[var(--ordura-accent-500)] bg-[var(--color-bg-subtle)] px-3.5 py-3">
      <p className="m-0 text-base leading-snug font-bold">
        {today.status === "ABOVE" ? "طلبات اليوم أكثر من المتوقع" : "طلبات اليوم أقل من المتوقع"}
      </p>
      <p className="m-0 mt-1 tabular-nums text-[var(--color-text-secondary)]">
        {`وصل ${orders_text(today.orders)}، والمتوقع حتى الآن نحو ${today.expected_so_far}`}
      </p>
    </div>
  );
}

/** What an owner needs before the day starts: when it gets busy, what to prepare, how yesterday went. */
export function TodayBrief({ brief, className }: { readonly brief: OwnerDailyBriefDTO; readonly className?: string }) {
  const { peak, yesterday, today, alert_ar } = brief;
  const isUnusual = today != null && today.status !== "USUAL";
  if (!peak && !yesterday && !today) return <BriefLines lines={brief.lines} {...(className ? { className } : {})} />;
  return (
    <div className={cn("flex flex-col gap-4 text-sm text-[var(--color-text-primary)]", className)}>
      {isUnusual ? <TodayAlert today={today} /> : null}
      {peak ? (
        <div>
          <p className="m-0 text-xs text-[var(--color-text-secondary)]">أكثر وقت زحمة</p>
          <p className="m-0 mt-0.5 text-xl leading-snug font-bold">{peak.label_ar}</p>
          <p className="m-0 mt-0.5 tabular-nums text-[var(--color-text-secondary)]">
            {`من ${hour_ar(peak.start_hour)} إلى ${hour_ar(peak.end_hour)}، نحو ${count_ar(peak.expected_orders, ORDER_FORMS)}`}
          </p>
        </div>
      ) : null}
      {peak && peak.dishes.length > 0 ? (
        <div>
          <p className="m-0 mb-2 text-xs text-[var(--color-text-secondary)]">جهّز لها</p>
          <ul className="m-0 list-none space-y-2 p-0">
            {peak.dishes.map((name) => (
              <li key={name} className="flex items-center gap-3 font-semibold">
                <DishPhoto name={name} className="h-9 w-12 rounded-[var(--primitive-radius-sm)]" />
                {name}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {yesterday || alert_ar || (today && !isUnusual) ? (
        <div className="space-y-1.5 border-t border-[var(--color-border-subtle)] pt-3 tabular-nums">
          {today && !isUnusual ? <div>{today_text(today)}</div> : null}
          {yesterday ? <div>{yesterday_text(yesterday.orders, yesterday.usual_orders)}</div> : null}
          {alert_ar ? (
            <div className="flex items-start gap-1.5 text-[var(--color-status-warning-fg)]">
              <AlertTriangle className="mt-1 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              {alert_ar}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
