import type { CSSProperties, ReactNode } from "react";
import type { ActionFeedItemDTO } from "@/api/api_types";
import { DishPhoto } from "@/components/brand/dish_photo";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { RestaurantLogoBadge } from "@/components/brand/restaurant_logo_badge";
import { RollingNumber } from "@/components/ui/rolling_number";
import { cn } from "@/lib/cn";
import { hour_ar } from "@/lib/hour_ar";
import { count_ar, ITEM_FORMS, ORDER_FORMS, type ArabicCountForms } from "@/lib/plural_ar";
import { sanaa_hour } from "./decision_text";
import { TodayFigure } from "./today_figure";

type Evidence = NonNullable<ActionFeedItemDTO["evidence"]>;

const UPDATE_FORMS: ArabicCountForms = { one: "تعديل واحد", two: "تعديلان", few: "تعديلات", many: "تعديلًا" };
const PORTION_FORMS: ArabicCountForms = { one: "طلب واحد", two: "طلبان", few: "طلبات", many: "طلبًا" };
const MAX_UNITS = 60;

const plain = (value: number) => Math.round(value).toLocaleString("en-US");
const decimal = (value: number) => value.toLocaleString("en-US", { maximumFractionDigits: 1 });

/** "18 تعديلًا" with the number large: words around it follow the Arabic count rules. */
function Headline({ value, words, tone }: { readonly value: number; readonly words: string; readonly tone?: "alert" }) {
  const rest = words.replace(/^[\d,.]+\s*/, "");
  return (
    <p className="m-0 flex items-baseline gap-2 font-bold text-[var(--color-text-primary)]">
      {rest === words ? null : (
        <span className={cn("text-5xl leading-none tabular-nums", tone === "alert" && "text-[var(--color-text-accent)]")}>
          <RollingNumber value={value} format={plain} />
        </span>
      )}
      <span className={rest === words ? "text-3xl leading-tight" : "text-lg"}>{rest}</span>
    </p>
  );
}

interface UnitsProps {
  readonly plainCount: number;
  readonly markedCount: number;
  readonly emptyCount?: number;
}

/** One small mark for each order, dish or update, so the size of a number can be seen. */
function Units({ plainCount, markedCount, emptyCount = 0 }: UnitsProps) {
  const total = plainCount + markedCount + emptyCount;
  if (total < 1 || total > MAX_UNITS) return null;
  return (
    <div className="decision-units" aria-hidden="true">
      {Array.from({ length: total }, (_, index) => (
        <i
          key={index}
          data-look={index < plainCount ? "plain" : index < plainCount + markedCount ? "marked" : "empty"}
          style={{ animationDelay: `${120 + index * Math.min(28, 900 / total)}ms` }}
        />
      ))}
    </div>
  );
}

function OrdersFigure({ evidence }: { readonly evidence: Evidence }) {
  const current = Math.round(evidence.current ?? 0);
  const usual = Math.round(evidence.usual ?? 0);
  const difference = Math.abs(current - usual);
  return (
    <div className="grid gap-4">
      <Headline value={current} words={count_ar(current, ORDER_FORMS)} />
      <Units
        plainCount={Math.min(current, usual)}
        markedCount={Math.max(0, current - usual)}
        emptyCount={Math.max(0, usual - current)}
      />
      <p className="m-0 text-sm text-[var(--color-text-secondary)]">
        المعتاد في مثل هذا اليوم {plain(usual)}
        {difference > 0 ? (
          <>
            ، {current > usual ? "والزيادة" : "والنقص"}{" "}
            <strong className="text-[var(--color-text-accent)]">{plain(difference)}</strong>
          </>
        ) : null}
      </p>
    </div>
  );
}

function Flow({ stopped, children, count, note }: {
  readonly stopped?: boolean;
  readonly children: ReactNode;
  readonly count: string;
  readonly note: string;
}) {
  return (
    <div className="grid grid-cols-[2.75rem_1fr] items-center gap-3">
      {children}
      <div className="grid min-w-0 gap-1.5">
        <p className="m-0 flex flex-wrap items-baseline justify-between gap-x-3 text-sm">
          <strong className={cn("text-base", stopped && "text-[var(--color-status-danger-fg)]")}>{count}</strong>
          <span className="text-xs text-[var(--color-text-secondary)]">{note}</span>
        </p>
        <div className="decision-flow" data-stopped={stopped || undefined} aria-hidden="true">
          {stopped ? null : [0, 1, 2, 3].map((dot) => <i key={dot} style={{ animationDelay: `${dot * -0.7}s` }} />)}
        </div>
      </div>
    </div>
  );
}

/** Orders travelling from the apps to the restaurant, with one road empty. */
function StoppedFigure({ evidence, restaurantName }: { readonly evidence: Evidence; readonly restaurantName?: string | null }) {
  const dish = evidence.dishes?.[0]?.name;
  const app = evidence.partner_name ?? "هذا التطبيق";
  const usual = Math.max(1, Math.round(evidence.usual ?? 0));
  const others = Math.round(evidence.others ?? 0);
  return (
    <div className="grid grid-cols-[1fr_auto] items-center gap-4">
      <div className="grid gap-6">
        <Flow stopped count={`${app}: لا طلبات`} note={`المعتاد نحو ${count_ar(usual, PORTION_FORMS)}`}>
          <PartnerMonogram code={evidence.partner_code ?? app} size="lg" />
        </Flow>
        {others > 0 ? (
          <Flow count={count_ar(others, PORTION_FORMS)} note="من باقي التطبيقات">
            <span className="grid h-11 w-11 place-items-center rounded-[var(--primitive-radius-md)] border border-[var(--color-border-default)] text-xs font-semibold text-[var(--color-text-secondary)]">
              أخرى
            </span>
          </Flow>
        ) : null}
      </div>
      <div className="self-stretch border-s border-[var(--color-border-default)] ps-4">
        <div className="flex h-full max-w-24 flex-col items-center justify-center gap-2 text-center text-xs text-[var(--color-text-secondary)]">
          {dish ? <DishPhoto name={dish} className="h-16 w-16" /> : <RestaurantLogoBadge name={restaurantName} size="lg" />}
          {dish ?? "مطعمك"}
        </div>
      </div>
    </div>
  );
}

function age_words(minutes: number): string {
  if (minutes < 60) return "منذ أقل من ساعة";
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `منذ ${count_ar(hours, { one: "ساعة", two: "ساعتين", few: "ساعات", many: "ساعة" })}`;
  return `منذ ${count_ar(Math.floor(hours / 24), { one: "يوم", two: "يومين", few: "أيام", many: "يومًا" })}`;
}

function UnsentFigure({ evidence, sent }: { readonly evidence: Evidence; readonly sent: number }) {
  const waiting = Math.round(evidence.current ?? 0);
  return (
    <div className="grid gap-4">
      <Headline value={waiting} words={count_ar(waiting, UPDATE_FORMS)} />
      <Units plainCount={Math.min(sent, waiting)} markedCount={Math.max(0, waiting - sent)} />
      <p className="m-0 text-sm text-[var(--color-text-secondary)]">
        {sent > 0
          ? `أُعيد إرسال ${plain(sent)} من ${plain(waiting)}`
          : `لم يستلمها التطبيق${evidence.oldest_minutes != null ? `، وأقدمها ${age_words(evidence.oldest_minutes)}` : ""}`}
      </p>
    </div>
  );
}

function UnlinkedFigure({ evidence }: { readonly evidence: Evidence }) {
  const unlinked = Math.round(evidence.current ?? 0);
  const total = Math.max(unlinked, Math.round(evidence.total ?? unlinked));
  return (
    <div className="grid gap-4">
      <Headline value={unlinked} words={count_ar(unlinked, ITEM_FORMS)} />
      <Units plainCount={total - unlinked} markedCount={unlinked} />
      <p className="m-0 flex items-center gap-2 text-sm text-[var(--color-text-secondary)]">
        {evidence.partner_code ? <PartnerMonogram code={evidence.partner_code} size="sm" /> : null}
        من {plain(total)} في {evidence.partner_name ?? "التطبيق"}
      </p>
    </div>
  );
}

interface BarProps {
  readonly label: string;
  readonly text: string;
  readonly share: number;
  readonly marked?: boolean;
}

function Bar({ label, text, share, marked }: BarProps) {
  return (
    <div className="grid gap-1.5">
      <p className="m-0 flex items-baseline justify-between gap-3">
        <span className="text-sm text-[var(--color-text-secondary)]">{label}</span>
        <strong className={cn("tabular-nums", marked ? "text-2xl" : "text-base")}>{text}</strong>
      </p>
      <div className="h-3 bg-[var(--color-bg-subtle)]">
        <div className="decision-bar" data-marked={marked || undefined} style={{ width: `${Math.max(2, share * 100)}%` }} />
      </div>
    </div>
  );
}

function CompareFigure({ evidence }: { readonly evidence: Evidence }) {
  const price = evidence.kind === "PRICE";
  const current = evidence.current ?? 0;
  const other = (price ? evidence.total : evidence.usual) ?? null;
  const top = Math.max(current, other ?? 0) || 1;
  const text = (value: number) =>
    price ? `${plain(value)} ر.ي` : evidence.kind === "CANCELLATIONS" ? `${decimal(value)}%` : `${decimal(value)} دقيقة`;
  const dish = evidence.dishes?.[0]?.name;
  return (
    <div className="flex items-center gap-5">
      {dish ? <DishPhoto name={dish} className="h-24 w-24 max-sm:h-16 max-sm:w-16" /> : null}
      <div className="grid min-w-0 flex-1 gap-4">
        <Bar label={price ? "سعرك الآن" : "الآن"} text={text(current)} share={current / top} marked />
        {other != null ? (
          <Bar label={price ? "السعر المقترح" : "المعتاد"} text={text(other)} share={other / top} />
        ) : price ? (
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">أدخل تكلفة الصنف ليظهر لك السعر المناسب.</p>
        ) : null}
      </div>
    </div>
  );
}

/** The working day runs from 6 in the morning to 6 the next morning, so the late shift stays in one piece. */
const DAY_START = 6;
const on_day = (hour: number) => ((hour - DAY_START + 24) % 24) / 24;

function PeakFigure({ evidence, now }: { readonly evidence: Evidence; readonly now: number }) {
  const orders = Math.max(1, Math.round(evidence.current ?? 0));
  const { start_hour: start, end_hour: end } = evidence;
  const from = start == null ? 0 : on_day(start);
  const to = end == null ? 0 : on_day(end) || 1;
  const dishes = evidence.dishes ?? [];
  return (
    <div className="grid gap-5">
      <Headline value={orders} words={count_ar(orders, ORDER_FORMS)} />
      {start != null && end != null ? (
        <div className="grid gap-2 pt-3">
          <div className="decision-day" aria-hidden="true">
            <span style={{ insetInlineStart: `${from * 100}%`, width: `${(to - from) * 100}%` }} />
            <i style={{ insetInlineStart: `${on_day(sanaa_hour(now)) * 100}%` }}>
              <b>الآن</b>
            </i>
          </div>
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">
            متوقعة من {hour_ar(start)} إلى {hour_ar(end)}
          </p>
        </div>
      ) : null}
      {dishes.length ? (
        <ul className="m-0 grid list-none grid-cols-3 gap-3 p-0">
          {dishes.slice(0, 3).map((dish, index) => (
            <li key={dish.name} className="decision-dish min-w-0" style={{ "--at": `${300 + index * 110}ms` } as CSSProperties}>
              <DishPhoto name={dish.name} className="aspect-[4/3] h-auto w-full" />
              <p className="m-0 mt-1.5 text-sm leading-snug font-semibold">{dish.name}</p>
              {dish.quantity ? (
                <p className="m-0 text-xs text-[var(--color-text-secondary)]">نحو {Math.max(1, Math.round(dish.quantity))}</p>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function DiscountFigure({ evidence, partners }: { readonly evidence: Evidence; readonly partners?: readonly string[] | null }) {
  const dish = evidence.dishes?.[0]?.name;
  return (
    <div className="flex items-center gap-5">
      {dish ? <DishPhoto name={dish} className="h-32 w-32 max-sm:h-24 max-sm:w-24" /> : null}
      <div className="grid gap-1.5">
        <p className="m-0 text-sm text-[var(--color-text-secondary)]">خصم مقترح</p>
        <p className="m-0 text-5xl leading-none font-bold text-[var(--color-text-accent)] tabular-nums">
          <RollingNumber value={evidence.current ?? 0} format={plain} />%
        </p>
        {partners?.length ? (
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">في {partners.join(" و")}</p>
        ) : null}
      </div>
    </div>
  );
}

export interface DecisionFigureProps {
  readonly item: ActionFeedItemDTO;
  readonly restaurantName?: string | null;
  readonly now: number;
  /** Updates sent again so far. */
  readonly sent?: number;
}

/** Draws the numbers behind a decision. Null when the signal came without them. */
export function DecisionFigure({ item, restaurantName, now, sent = 0 }: DecisionFigureProps) {
  const evidence = item.evidence;
  switch (evidence?.kind) {
    case "ORDERS":
      return <OrdersFigure evidence={evidence} />;
    case "TODAY":
      return <TodayFigure evidence={evidence} />;
    case "PARTNER_STOPPED":
    case "DISH_STOPPED":
      return <StoppedFigure evidence={evidence} restaurantName={restaurantName} />;
    case "UNSENT":
      return <UnsentFigure evidence={evidence} sent={sent} />;
    case "UNLINKED":
      return <UnlinkedFigure evidence={evidence} />;
    case "PEAK":
      return <PeakFigure evidence={evidence} now={now} />;
    case "DISCOUNT":
      return <DiscountFigure evidence={evidence} partners={item.supported_partners} />;
    case "PRICE":
    case "CANCELLATIONS":
    case "ACCEPTANCE":
      return <CompareFigure evidence={evidence} />;
    default:
      return null;
  }
}
