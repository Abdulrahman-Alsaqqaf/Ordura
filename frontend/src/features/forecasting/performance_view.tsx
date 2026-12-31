import { useQuery } from "@tanstack/react-query";
import { type CSSProperties, type ReactNode, useState } from "react";
import { Link } from "react-router-dom";
import { is_api_error } from "@/api/api_error";
import type { BranchDaypartInsightsResponse, PartnerCommercialScorecardResponse } from "@/api/api_types";
import { use_api_client } from "@/app/api_client_context";
import { DishPhoto } from "@/components/brand/dish_photo";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { ErrorState } from "@/components/feedback/feedback_states";
import { RollingNumber } from "@/components/ui/rolling_number";
import { SegmentedChoice } from "@/components/ui/segmented_choice";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { format_money } from "@/lib/format_money";
import { daypart_hours_ar, format_orders_count, format_percent, type InsightItem } from "./forecast_format";

type Partner = PartnerCommercialScorecardResponse["partners"][number];

const PERIODS = [
  { value: 30, label: "30 يومًا" },
  { value: 90, label: "3 أشهر" },
  { value: 180, label: "6 أشهر" },
] as const;

/** Close to each app's own mark (وصّلي orange, لقمة green), and the same whatever the period. */
const PARTNER_COLORS = ["var(--ordura-accent-500)", "var(--color-action-primary)", "var(--color-text-muted)"] as const;
const color_map = (codes: readonly string[]) =>
  new Map([...new Set(codes)].sort().map((code, i) => [code, PARTNER_COLORS[i % PARTNER_COLORS.length]!]));

export interface PerformanceViewProps {
  readonly branchId: string;
  readonly includeHistory: boolean;
  readonly items: readonly InsightItem[] | undefined;
  readonly dayparts: BranchDaypartInsightsResponse | undefined;
}

/** What already happened: the delivery apps side by side, and each dish against the month before. */
export function PerformanceView({ branchId, includeHistory, items, dayparts }: PerformanceViewProps) {
  return (
    <div className="space-y-5">
      <PartnerComparison branchId={branchId} includeHistory={includeHistory} dayparts={dayparts} />
      {items === undefined ? <Skeleton className="h-64 w-full" /> : <DishChanges items={items} />}
    </div>
  );
}

function Panel({ title, action, children, testId }: {
  readonly title: string; readonly action?: ReactNode; readonly children: ReactNode; readonly testId: string;
}) {
  return (
    <section data-testid={testId} className="rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-4 sm:p-6">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <h2 className="m-0 text-lg leading-snug font-bold">{title}</h2>
        {action}
      </div>
      {children}
    </section>
  );
}

function PartnerComparison({ branchId, includeHistory, dayparts }: Omit<PerformanceViewProps, "items">) {
  const { user } = use_auth();
  const client = use_api_client();
  const [days, setDays] = useState<number>(30);
  const card = useQuery({
    queryKey: ["partner-scorecard", user?.tenant_id, user?.id, branchId, days, includeHistory],
    queryFn: ({ signal }) =>
      client.get_partner_scorecard!({ branch_id: branchId, days, include_training: includeHistory }, { signal }),
    enabled: Boolean(client.get_partner_scorecard),
    placeholderData: (previous) => previous,
    retry: false,
  });
  const forbidden = is_api_error(card.error) && card.error.status === 403;
  const partners = card.data?.partners ?? [];
  const channels = dayparts?.channel_comparison.channels ?? [];
  const colors = color_map([...partners, ...channels].map((p) => p.partner_source_code));
  const color_of = (code: string) => colors.get(code) ?? PARTNER_COLORS[0];
  const ranked = [...partners].sort((a, b) => b.eligible_orders_count - a.eligible_orders_count);
  const [first, second] = ranked;
  const gap = first && second ? first.eligible_orders_count - second.eligible_orders_count : 0;
  const title = first && second
    ? gap === 0
      ? `${first.partner_name} و${second.partner_name} متساويان في الطلبات`
      : `${first.partner_name} أكثر من ${second.partner_name} بـ${format_orders_count(gap).replace("طلبان", "طلبين")}`
    : "تطبيقات التوصيل";

  return (
    <Panel
      testId="partner-comparison"
      title={title}
      action={forbidden ? null : <SegmentedChoice label="الفترة" options={PERIODS} value={days} onChange={setDays} />}
    >
      {card.isPending ? <Skeleton className="h-40 w-full" /> : forbidden ? (
        <p className="m-0 text-sm text-[var(--color-text-secondary)]">أرقام المبيعات تظهر لمن لديه صلاحية المستحقات.</p>
      ) : card.isError ? (
        <ErrorState title="تعذّر تحميل أرقام التطبيقات" description="أعد المحاولة بعد لحظات." onRetry={() => void card.refetch()} />
      ) : partners.length === 0 ? (
        <p className="m-0 text-sm text-[var(--color-text-secondary)]">لا يوجد تطبيق توصيل مرتبط بهذا الفرع.</p>
      ) : (
        <PartnerMetrics partners={ranked} color_of={color_of} />
      )}
      {channels.length > 0 && dayparts ? (
        <DaypartShares dayparts={dayparts} color_of={color_of} />
      ) : null}
    </Panel>
  );
}

const rial = (value: number) => format_money(`${Math.round(value)}.000`, { currency: "YER" });

function PartnerMetrics({ partners, color_of }: { readonly partners: readonly Partner[]; readonly color_of: (code: string) => string }) {
  const metrics: { title: string; value: (p: Partner) => number; text: (value: number) => string; bare?: boolean }[] = [
    { title: "الطلبات", value: (p) => p.eligible_orders_count, text: (v) => v.toLocaleString("en-US") },
    { title: "المبيعات", value: (p) => Number(p.restaurant_sales_yer), text: rial },
    { title: "متوسط قيمة الطلب الواحد", value: (p) => Number(p.aov_yer ?? 0), text: rial },
    { title: "الطلبات الملغاة", value: (p) => p.cancelled_orders_count, text: (v) => (v === 0 ? "لا شيء" : v.toLocaleString("en-US")), bare: true },
  ];
  // Never a guess: shown only when every app has an agreed commission.
  if (partners.every((p) => p.estimated_net_revenue_yer != null)) {
    metrics.splice(2, 0, { title: "يبقى لك بعد العمولة", value: (p) => Number(p.estimated_net_revenue_yer), text: rial });
  }
  return (
    <div className="grid gap-x-12 gap-y-7 md:grid-cols-2">
      {metrics.map((metric) => {
        const top = Math.max(1, ...partners.map(metric.value));
        return (
          <div key={metric.title}>
            <h3 className="m-0 mb-2.5 text-sm font-medium text-[var(--color-text-secondary)]">{metric.title}</h3>
            <ul className="m-0 list-none space-y-2.5 p-0">
              {partners.map((p) => (
                <li key={p.partner_integration_id} className="grid grid-cols-[1.75rem_minmax(0,1fr)] items-center gap-3">
                  <PartnerMonogram code={p.partner_source_code} name={p.partner_name} size="sm" />
                  <span>
                    <span className="flex items-baseline justify-between gap-3 text-sm">
                      <span>{p.partner_name}</span>
                      <strong className="text-base tabular-nums"><RollingNumber value={metric.value(p)} format={metric.text} /></strong>
                    </span>
                    {/* One cancelled order against none would draw as a full bar. */}
                    {metric.bare ? null : <span aria-hidden="true" className="mt-1 block h-2 bg-[var(--color-bg-subtle)]">
                      <span className="forecast-bar block h-full" style={{ width: `${(100 * metric.value(p)) / top}%`, background: color_of(p.partner_source_code) }} />
                    </span>}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        );
      })}
    </div>
  );
}

/** For each part of the day, which app the orders came from. */
function DaypartShares({ dayparts, color_of }: { readonly dayparts: BranchDaypartInsightsResponse; readonly color_of: (code: string) => string }) {
  const { channels } = dayparts.channel_comparison;
  const rows = dayparts.dayparts
    .filter((d) => d.observed_orders_count > 0)
    .map((d) => ({
      code: d.daypart_code,
      label: d.label_ar,
      hours: daypart_hours_ar(d),
      parts: channels.map((c) => ({
        code: c.partner_source_code,
        name: c.partner_name,
        count: c.daypart_breakdown.find((b) => b.daypart_code === d.daypart_code)?.orders_count ?? 0,
      })),
    }));
  const top = Math.max(1, ...rows.map((r) => r.parts.reduce((sum, p) => sum + p.count, 0)));
  return (
    <div className="mt-7 border-t border-[var(--color-border-subtle)] pt-5" data-testid="daypart-shares">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-5 gap-y-1 text-sm">
        <h3 className="m-0 font-bold">متى تصل طلبات كل تطبيق؟ (آخر {dayparts.history_days} يومًا)</h3>
        <ul className="m-0 flex list-none gap-4 p-0 text-xs text-[var(--color-text-secondary)]">
          {channels.map((c) => (
            <li key={c.partner_integration_id} className="flex items-center gap-1.5">
              <span aria-hidden="true" className="h-2.5 w-2.5" style={{ background: color_of(c.partner_source_code) }} />
              {c.partner_name}
            </li>
          ))}
        </ul>
      </div>
      <ul className="m-0 list-none space-y-2 p-0 text-sm">
        {rows.map((row, i) => (
          <li key={row.code} className="grid grid-cols-[8rem_minmax(0,1fr)] items-center gap-3">
            <span className="leading-snug">
              {row.label}
              <span className="block text-xs text-[var(--color-text-secondary)]">{row.hours}</span>
            </span>
            <span className="forecast-bar flex h-7 gap-0.5" style={{ animationDelay: `${i * 80}ms` }}>
              {row.parts.map((p) => (
                <span
                  key={p.code}
                  title={`${p.name}: ${format_orders_count(p.count)}`}
                  className="flex items-center overflow-hidden px-2 text-xs font-bold tabular-nums text-[var(--color-action-primary-fg)]"
                  style={{ width: `${(100 * p.count) / top}%`, background: color_of(p.code) } as CSSProperties}
                >
                  <span className="sr-only">{p.name} </span>
                  <span className={p.count / top < 0.16 ? "max-sm:sr-only" : undefined}>{p.count}</span>
                </span>
              ))}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** A change smaller than this between two 30-day totals is ordinary variation. */
const NOTABLE_CHANGE = 0.15;
const FILTERS = [
  { value: "ALL", label: "الكل" },
  { value: "UP", label: "زاد طلبها" },
  { value: "DOWN", label: "نقص طلبها" },
] as const;

function DishChanges({ items }: { readonly items: readonly InsightItem[] }) {
  const [filter, setFilter] = useState<(typeof FILTERS)[number]["value"]>("ALL");
  const rows = items
    .filter((i) => i.recent > 0 || i.prior > 0)
    .map((item) => {
      const change = item.prior >= 10 ? item.recent / item.prior - 1 : 0;
      return { item, change, trend: change >= NOTABLE_CHANGE ? "UP" : change <= -NOTABLE_CHANGE ? "DOWN" : "SAME" };
    })
    .sort((a, b) => b.item.recent - a.item.recent);
  const shown = filter === "ALL" ? rows : rows.filter((r) => r.trend === filter);
  const top = Math.max(1, ...rows.flatMap((r) => [r.item.recent, r.item.prior]));
  const down = rows.filter((r) => r.trend === "DOWN").length;
  const title = !rows.length ? "الأصناف" : down === 0 ? "لا صنف نقص طلبه في آخر 30 يومًا"
    : down === 1 ? "صنف واحد نقص طلبه في آخر 30 يومًا" : down === 2 ? "صنفان نقص طلبهما في آخر 30 يومًا" : `${down} أصناف نقص طلبها في آخر 30 يومًا`;

  return (
    <Panel testId="dish-changes" title={title} action={rows.length ? <SegmentedChoice label="الأصناف" options={FILTERS} value={filter} onChange={setFilter} /> : null}>
      <p className="m-0 mb-4 flex flex-wrap gap-x-5 gap-y-1 text-xs text-[var(--color-text-secondary)]">
        <span className="flex items-center gap-1.5"><span aria-hidden="true" className="h-2.5 w-4 bg-[var(--color-action-primary)]" />آخر 30 يومًا</span>
        <span className="flex items-center gap-1.5"><span aria-hidden="true" className="h-1.5 w-4 bg-[var(--color-border-control)]" />الثلاثون يومًا قبلها</span>
      </p>
      {shown.length ? (
        <ul key={filter} className="m-0 list-none divide-y divide-[var(--color-border-subtle)] p-0">
          {shown.map(({ item, change, trend }, i) => (
            <li key={item.sku} className="grid grid-cols-[3rem_minmax(0,1fr)_7.5rem] items-center gap-3 py-3 sm:grid-cols-[3rem_minmax(0,14rem)_minmax(0,1fr)_8.5rem] sm:gap-5">
              <DishPhoto name={item.name} />
              <Link to={`/catalog/items?search=${encodeURIComponent(item.name)}`} className="col-start-2 text-sm font-semibold hover:underline">
                {item.name}
              </Link>
              <span aria-hidden="true" className="space-y-1 max-sm:col-span-2 max-sm:col-start-2 max-sm:row-start-2">
                <span className="forecast-bar block h-3" style={{ width: `${(100 * item.recent) / top}%`, background: trend === "DOWN" ? "var(--ordura-accent-500)" : "var(--color-action-primary)", animationDelay: `${i * 60}ms` }} />
                <span className="forecast-bar block h-1.5 bg-[var(--color-border-control)]" style={{ width: `${(100 * item.prior) / top}%`, animationDelay: `${i * 60 + 60}ms` }} />
              </span>
              <span className="text-end text-sm tabular-nums max-sm:col-start-3 max-sm:row-start-1">
                <strong className="block">{trend === "SAME" ? "قريب من السابق" : `${trend === "UP" ? "زاد" : "نقص"} ${format_percent(Math.abs(change))}`}</strong>
                <span className="text-xs text-[var(--color-text-secondary)]">كان {item.prior} وصار {item.recent}</span>
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="m-0 py-6 text-center text-sm text-[var(--color-text-secondary)]">
          {rows.length ? "لا أصناف هنا." : "لا توجد مبيعات مسجلة لأصناف هذا الفرع بعد."}
        </p>
      )}
      {filter !== "UP" && down > 0 ? (
        <p className="m-0 mt-4 text-sm text-[var(--color-text-secondary)]">
          إذا نقص طلب صنف فتأكد أنه ظاهر في التطبيقات، ثم جرّب{" "}
          <Link to="/catalog/promotions" className="font-semibold text-[var(--color-text-brand)] underline underline-offset-4">عرضًا عليه</Link>.
        </p>
      ) : null}
    </Panel>
  );
}
