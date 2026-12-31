import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import type { OrdersForecast } from "@/api/api_client";
import { use_api_client } from "@/app/api_client_context";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { RollingNumber } from "@/components/ui/rolling_number";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { use_width } from "@/lib/line_path";
import { format_orders_count } from "./forecast_format";
import { format_rial, goal_choices, goal_outlook, type GoalOutlook, month_sales, type MonthSales, round_rial, type SalesDays } from "./sales_goal";

const monthFormat = new Intl.DateTimeFormat("ar-YE-u-nu-latn", { month: "long", timeZone: "UTC" });
const PANEL = "overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)]";
const MIN_GOAL = 1000;
const MAX_GOAL = 9_999_999_999;

export interface GoalViewProps {
  readonly branchId: string;
  readonly forecast: OrdersForecast["days"] | undefined;
  readonly sales: SalesDays | undefined;
  readonly failed: boolean;
  readonly onRetry: () => void;
}

/** One number the owner picks, and whether this month will get there. */
export function GoalView({ branchId, forecast, sales, failed, onRetry }: GoalViewProps) {
  const { user } = use_auth();
  const client = use_api_client();
  const queries = useQueryClient();
  const [editing, setEditing] = useState(false);
  const key = ["sales-goal", user?.tenant_id, user?.id, branchId];
  const saved = useQuery({ queryKey: key, queryFn: ({ signal }) => client.get_sales_goal!(branchId, { signal }), enabled: !!client.get_sales_goal });
  const save = useMutation({
    mutationFn: (goal: number | null) => client.set_sales_goal!(branchId, goal),
    onSuccess: (goal) => {
      queries.setQueryData(key, goal);
      setEditing(false);
    },
  });

  if (failed || saved.isError) {
    return <ErrorState title="تعذّر تحميل هدف المبيعات" description="أعد المحاولة بعد لحظات." onRetry={() => { onRetry(); void saved.refetch(); }} />;
  }
  if (!sales || !saved.data) return <Skeleton className="h-96 w-full" />;
  const month = month_sales(sales, forecast);
  if (!month) return <EmptyState title="لا مبيعات كافية بعد" description="تستطيع تحديد الهدف بعد أن تصل أول الطلبات." />;

  const goal = saved.data.goal_yer == null ? null : Number(saved.data.goal_yer);
  const canSet = user?.role === "RESTAURANT_ADMIN";
  if (goal === null && !canSet) {
    return <EmptyState title="لا يوجد هدف لهذا الفرع" description="مدير المطعم هو من يحدد هدف المبيعات." />;
  }
  return (
    <div className="space-y-5">
      {goal === null || editing ? (
        <GoalPicker
          month={month}
          current={goal}
          saving={save.isPending}
          failed={save.isError}
          onSave={(value) => save.mutate(value)}
          onCancel={goal === null ? undefined : () => { save.reset(); setEditing(false); }}
        />
      ) : null}
      {goal !== null && !editing ? <GoalProgress month={month} goal={goal} onEdit={canSet ? () => setEditing(true) : undefined} /> : null}
    </div>
  );
}

function GoalPicker({ month, current, saving, failed, onSave, onCancel }: {
  readonly month: MonthSales; readonly current: number | null; readonly saving: boolean; readonly failed: boolean;
  readonly onSave: (goal: number | null) => void; readonly onCancel: (() => void) | undefined;
}) {
  const choices = goal_choices(month);
  const [text, setText] = useState(() => (current ?? choices[1]!.value).toLocaleString("en-US"));
  const value = Number(text.replace(/\D/g, ""));
  const valid = value >= MIN_GOAL && value <= MAX_GOAL;
  const outlook = goal_outlook(month, value);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (valid && !saving) onSave(value);
  };
  return (
    <section data-testid="goal-picker" className={`${PANEL} animate-ordura-fade-in p-4 sm:p-6`}>
      <h2 className="m-0 text-lg leading-snug font-bold">كم تريد أن تبيع كل شهر؟</h2>
      <p className="m-0 mt-1 text-sm text-[var(--color-text-secondary)]">
        {month.previous === null ? "" : `بعت الشهر الماضي ${format_rial(month.previous)}. `}الهدف يستمر كل شهر حتى تغيّره.
      </p>
      <form onSubmit={submit} className="mt-5 grid max-w-2xl gap-5">
        <div role="group" aria-label="أهداف مقترحة" className="grid gap-3 sm:grid-cols-3">
          {choices.map((choice, i) => (
            <button
              key={choice.label}
              type="button"
              aria-pressed={choice.value === value}
              onClick={() => setText(choice.value.toLocaleString("en-US"))}
              style={{ animationDelay: `${i * 70}ms` }}
              className="goal-choice cursor-pointer rounded-[var(--primitive-radius-md)] border border-[var(--color-border-default)] bg-transparent p-3 text-start text-[var(--color-text-primary)] aria-pressed:border-[var(--color-action-primary)] aria-pressed:bg-[var(--color-bg-brand-subtle)]"
            >
              <span className="block text-xs text-[var(--color-text-secondary)]">{choice.label}</span>
              <strong className="mt-1 block text-lg tabular-nums">{format_rial(choice.value)}</strong>
            </button>
          ))}
        </div>
        <label className="grid gap-2 text-sm font-medium">
          أو اكتب المبلغ بالريال
          <Input
            inputMode="numeric"
            autoComplete="off"
            className="max-w-xs text-lg font-bold tabular-nums"
            value={text}
            aria-invalid={!valid}
            onChange={(e) => {
              const digits = e.target.value.replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d))).replace(/\D/g, "").slice(0, 10);
              setText(digits ? Number(digits).toLocaleString("en-US") : "");
            }}
          />
        </label>
        <p role="status" className="m-0 text-sm leading-relaxed">
          {!valid ? `اكتب مبلغًا من ${format_rial(MIN_GOAL)} فأكثر.`
            : outlook.state === "SHORT" ? `للوصول إليه هذا الشهر ينقصك نحو ${format_rial(round_rial(outlook.gap))} عن المتوقع.`
              : outlook.state === "REACHED" ? "بعت أكثر من هذا المبلغ هذا الشهر." : "تصل إليه هذا الشهر حسب المتوقع."}
        </p>
        {failed ? <p role="alert" className="m-0 text-sm text-[var(--color-action-destructive)]">لم يُحفظ الهدف. أعد المحاولة.</p> : null}
        <div className="flex flex-wrap gap-3">
          <Button type="submit" disabled={!valid || saving}>{saving ? "جارٍ الحفظ…" : "احفظ الهدف"}</Button>
          {onCancel ? <Button type="button" variant="outline" onClick={onCancel}>إلغاء</Button> : null}
          {current !== null ? <Button type="button" variant="ghost" disabled={saving} onClick={() => onSave(null)}>احذف الهدف</Button> : null}
        </div>
      </form>
    </section>
  );
}

function outlook_title(outlook: GoalOutlook, name: string): string {
  if (outlook.state === "REACHED") return `وصلت إلى هدف ${name} يوم ${outlook.day}`;
  if (outlook.state === "ON_TRACK" && outlook.day === null) return `نتوقع أن تنهي ${name} عند هدفك تقريبًا`;
  if (outlook.state === "ON_TRACK") return `نتوقع أن تصل إلى هدفك يوم ${outlook.day} ${name}`;
  return `نتوقع أن ينقصك ${format_rial(round_rial(outlook.gap))} عن هدف ${name}`;
}

function outlook_advice(outlook: GoalOutlook, month: MonthSales, goal: number): string {
  const last = month.sold.length === month.expected.length;
  if (outlook.state === "REACHED") return outlook.sold > goal ? `بعت ${format_rial(outlook.sold - goal)} فوق الهدف.` : "وصلت إلى الهدف تمامًا.";
  if (outlook.state === "ON_TRACK") return "استمر بنفس المستوى.";
  // Asking for twice the usual orders is no advice.
  if (outlook.extraOrders > month.usualOrders) return "الفرق كبير على ما بقي من الشهر. يبدأ العد من جديد أول الشهر القادم.";
  return `تحتاج ${format_orders_count(outlook.extraOrders).replace("طلب واحد", "طلبًا واحدًا").replace("طلبان", "طلبين")} فوق المتوقع ${last ? "اليوم، وهو آخر يوم في الشهر" : "كل يوم حتى نهاية الشهر"}.`;
}

function GoalProgress({ month, goal, onEdit }: { readonly month: MonthSales; readonly goal: number; readonly onEdit: (() => void) | undefined }) {
  const name = monthFormat.format(Date.parse(month.today));
  const outlook = goal_outlook(month, goal);
  const share = Math.floor((100 * outlook.sold) / goal);
  return (
    <section data-testid="goal-progress" className={PANEL}>
      <div className="flex flex-wrap items-start justify-between gap-3 px-4 pt-4 sm:px-6 sm:pt-5">
        <div>
          <h2 className="m-0 text-lg leading-snug font-bold">{outlook_title(outlook, name)}</h2>
          <p className="m-0 mt-1 text-sm text-[var(--color-text-secondary)]">{outlook_advice(outlook, month, goal)}</p>
        </div>
        {onEdit ? <Button type="button" variant="outline" size="sm" onClick={onEdit}>غيّر الهدف</Button> : null}
      </div>
      <MonthLine month={month} goal={goal} outlook={outlook} name={name} />
      <dl className="m-0 grid border-t border-[var(--color-border-default)] sm:grid-cols-3">
        {[
          { label: "بعت حتى الآن", value: outlook.sold, note: `${share}% من الهدف` },
          { label: `المتوقع حتى نهاية ${name}`, value: round_rial(outlook.expected), note: "حسب توقع الطلبات" },
          { label: "هدفك كل شهر", value: goal, note: month.previous === null ? "" : `بعت الشهر الماضي ${format_rial(month.previous)}` },
        ].map((fact) => (
          <div key={fact.label} className="border-[var(--color-border-default)] p-4 not-last:border-b sm:px-6 sm:py-5 sm:not-last:border-e sm:not-last:border-b-0">
            <dt className="text-sm text-[var(--color-text-secondary)]">{fact.label}</dt>
            <dd className="m-0 mt-1.5 text-xl font-bold tabular-nums"><RollingNumber value={fact.value} format={format_rial} /></dd>
            <dd className="m-0 mt-1 text-xs text-[var(--color-text-secondary)]">{fact.note}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

const H = 240;
const PAD = { top: 30, bottom: 30, side: 14 };

/** The month as one rising line: solid for what was sold, dotted for what is expected, against the goal. */
function MonthLine({ month, goal, outlook, name }: { readonly month: MonthSales; readonly goal: number; readonly outlook: GoalOutlook; readonly name: string }) {
  const [measured, widthRef] = use_width();
  const width = measured ?? 640;
  const days = month.expected.length;
  const top = Math.max(goal, outlook.expected) * 1.04;
  // Day 0 is the start of the month, with nothing sold.
  const x = (day: number) => PAD.side + (day * (width - 2 * PAD.side)) / days;
  const y = (value: number) => PAD.top + (1 - value / top) * (H - PAD.top - PAD.bottom);
  const path = (points: readonly (readonly [number, number])[]) =>
    points.map(([d, v], i) => `${i ? "L" : "M"}${x(d).toFixed(1)},${y(v).toFixed(1)}`).join("");
  const today = month.sold.length;
  const sold = path([[0, 0], ...month.sold.map((v, i) => [i + 1, v] as const)]);
  const coming = path([[today, outlook.sold], ...month.expected.slice(today - 1).map((v, i) => [today + i, v] as const)]);
  const ticks = [1, 10, 20, days].filter((d) => d === 1 || d === days || days - d > 3);
  return (
    <div ref={widthRef} dir="ltr" className="mx-1 mt-3 sm:mx-3">
      {measured === null ? <div style={{ height: H }} /> : (
        <svg
          key={goal}
          width="100%"
          height={H}
          viewBox={`0 0 ${width} ${H}`}
          role="img"
          aria-label={`مبيعات ${name} يومًا بعد يوم: ${format_rial(outlook.sold)} حتى الآن من هدف ${format_rial(goal)}`}
          className="trend-line block"
        >
          <path d={`${sold}L${x(today).toFixed(1)},${y(0)}L${x(0)},${y(0)}Z`} className="trend-area" />
          <line x1={PAD.side} x2={width - PAD.side} y1={y(0)} y2={y(0)} className="trend-grid" />
          <line x1={PAD.side} x2={width - PAD.side} y1={y(goal)} y2={y(goal)} className="trend-mean goal-line" />
          <text x={PAD.side} y={y(goal) - 9} className="trend-value" direction="rtl" textAnchor="end">{`الهدف ${format_rial(goal)}`}</text>
          <path d={coming} className="trend-expected trend-late" />
          <path d={sold} pathLength={1} className="trend-path" />
          <circle r="5.5" className="trend-pen" style={{ offsetPath: `path("${sold}")` }} />
          <g className="trend-late">
            <circle cx={x(today)} cy={y(outlook.sold)} r="7" className="trend-dot trend-best" />
          </g>
          {outlook.day !== null ? (
            <g style={{ transform: `translate(${x(outlook.day)}px, ${y(goal)}px)` }}>
              <g className="trend-mark" style={{ animationDelay: "1700ms" }}>
                <circle r="7" className={outlook.state === "REACHED" ? "trend-dot" : "trend-hollow"} />
              </g>
            </g>
          ) : null}
          {ticks.map((d) => (
            <text key={d} x={x(d)} y={H - 9} textAnchor={d === days ? "end" : "middle"} className="trend-axis">{d}</text>
          ))}
        </svg>
      )}
      <p dir="rtl" className="m-0 flex flex-wrap gap-x-5 gap-y-1 px-3 pt-1 pb-4 text-xs text-[var(--color-text-secondary)]">
        <span className="flex items-center gap-2"><svg width="20" height="4" aria-hidden="true"><path d="M0 2H20" className="trend-expected" style={{ strokeDasharray: "none" }} /></svg>ما بعته</span>
        <span className="flex items-center gap-2"><svg width="20" height="4" aria-hidden="true"><path d="M0 2H20" className="trend-expected" /></svg>المتوقع حتى نهاية الشهر</span>
        <span>الأرقام في الأسفل أيام الشهر</span>
      </p>
    </div>
  );
}
