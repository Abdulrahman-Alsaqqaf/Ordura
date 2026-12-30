import type { ActionFeedItemDTO } from "@/api/api_types";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import { format_queue_time } from "@/lib/format_datetime";
import { relative_time_ar } from "@/lib/relative_time";
import { decision_time_ar, decision_wording, OUTCOME_AR } from "./decision_text";

/** Row height in rem, also the step of the sliding marker. */
const ROW = 4.5;

interface QueueProps {
  readonly items: readonly ActionFeedItemDTO[];
  readonly activeId: string;
  readonly leavingId: string | null;
  readonly now: number;
  readonly onSelect: (id: string) => void;
}

/** Decisions still waiting, most urgent first. */
export function DecisionQueue({ items, activeId, leavingId, now, onSelect }: QueueProps) {
  const activeIndex = items.findIndex((item) => item.id === activeId);
  return (
    <ol
      aria-label="القرارات التي تنتظرك"
      className="decision-queue relative m-0 list-none overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-0"
    >
      {activeIndex >= 0 ? (
        <span
          aria-hidden="true"
          className="decision-marker"
          style={{ height: `${ROW}rem`, transform: `translateY(${activeIndex * ROW}rem)` }}
        />
      ) : null}
      {items.map((item) => (
        <li key={item.id} data-leaving={item.id === leavingId || undefined}>
          <button
            type="button"
            aria-current={item.id === activeId || undefined}
            disabled={leavingId !== null}
            onClick={() => onSelect(item.id)}
            style={{ height: `${ROW}rem` }}
            className="relative flex w-full cursor-pointer flex-col justify-center gap-1 px-4 text-start"
          >
            <span
              className={cn(
                "w-full truncate text-sm transition-colors",
                item.id === activeId ? "font-bold text-[var(--color-text-primary)]" : "font-medium text-[var(--color-text-secondary)]",
              )}
            >
              {item.title_ar}
            </span>
            <span className="flex items-center gap-2 text-xs text-[var(--color-text-secondary)]">
              {Number(item.priority_score) >= 75 ? (
                <>
                  <span className="h-2 w-2 bg-[var(--color-action-accent)]" aria-hidden="true" />
                  <span>مستعجل</span>
                </>
              ) : null}
              <span>{decision_time_ar(item, now)}</span>
            </span>
          </button>
        </li>
      ))}
    </ol>
  );
}

interface ProgressProps {
  readonly done: number;
  readonly left: number;
}

/** One segment for each of today's decisions; the finished ones are filled. */
export function DecisionProgress({ done, left }: ProgressProps) {
  const total = done + left;
  const words =
    left === 0 ? "أنهيت قراراتك" : left === 1 ? "قرار واحد ينتظرك" : left === 2 ? "قراران ينتظرانك" : `${left} ${left <= 10 ? "قرارات" : "قرارًا"} تنتظرك`;
  return (
    <div className="grid gap-2">
      <p className="m-0 flex items-baseline justify-between gap-3">
        <strong className="text-base">{words}</strong>
        {done > 0 ? <span className="text-xs text-[var(--color-text-secondary)]">أنهيت اليوم {done}</span> : null}
      </p>
      {total > 1 ? (
        <div className="decision-progress" aria-hidden="true">
          {Array.from({ length: Math.min(total, 24) }, (_, index) => (
            <i key={index} data-done={index < done || undefined} />
          ))}
        </div>
      ) : null}
    </div>
  );
}

interface HistoryProps {
  readonly items: readonly ActionFeedItemDTO[];
  readonly now: number;
  readonly isSaving: boolean;
  readonly onRestore: (item: ActionFeedItemDTO) => void;
}

/** Decisions already made, newest first, each of which can go back on the list. */
export function DecisionHistory({ items, now, isSaving, onRestore }: HistoryProps) {
  return (
    <ul
      aria-label="قراراتك السابقة"
      className="m-0 list-none divide-y divide-[var(--color-border-default)] rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-0"
    >
      {items.map((item) => (
        <li key={item.id} className="flex items-center justify-between gap-4 px-4 py-3 sm:px-5">
          <div className="min-w-0 space-y-1">
            <p className="m-0 text-sm font-semibold">{item.title_ar}</p>
            <p className="m-0 text-xs text-[var(--color-text-secondary)]">
              {decision_wording(item).area}،{" "}
              {item.status === "SNOOZED" && item.snoozed_until
                ? `سنذكّرك ${format_queue_time(item.snoozed_until, new Date(now))}`
                : `${OUTCOME_AR[item.status]} ${relative_time_ar(item.last_acted_at ?? item.updated_at, now)}`}
            </p>
          </div>
          {item.allowed_actions.includes("PENDING") ? (
            <Button variant="outline" size="sm" disabled={isSaving} onClick={() => onRestore(item)}>
              أعده إلى القائمة
            </Button>
          ) : null}
        </li>
      ))}
    </ul>
  );
}
