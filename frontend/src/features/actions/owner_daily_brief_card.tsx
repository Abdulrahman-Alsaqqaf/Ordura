import type { OwnerDailyBriefDTO } from "@/api/api_types";
import { cn } from "@/lib/cn";
import { format_datetime_ar } from "@/lib/format_datetime";

type BriefLine = OwnerDailyBriefDTO["lines"][number];

/** The next decision is often the same sentence as the top alert, and nobody needs it twice. */
export function distinct_brief_lines(lines: readonly BriefLine[]): readonly BriefLine[] {
  return lines.filter((line, index) => lines.findIndex((other) => other.text_ar === line.text_ar) === index);
}

/** The brief as a short list: what it is about on the right, the sentence beside it. */
export function BriefLines({ lines, className }: { readonly lines: readonly BriefLine[]; readonly className?: string }) {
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

export interface OwnerDailyBriefCardProps {
  readonly brief: OwnerDailyBriefDTO;
}

/** Daily brief built from fixed templates and real totals (`IE-BRIEF-001/002`). */
export function OwnerDailyBriefCard({ brief }: OwnerDailyBriefCardProps) {
  return (
    <section
      data-testid="owner-daily-brief-card"
      aria-label="موجز اليوم"
      className="rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-4 sm:p-5"
    >
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 className="m-0 text-base font-bold text-[var(--color-text-primary)]">موجز {brief.branch_name}</h2>
        <p className="m-0 text-xs text-[var(--color-text-secondary)]">
          {brief.data_freshness_at ? `آخر طلب وصل ${format_datetime_ar(brief.data_freshness_at)}` : "لا طلبات بعد"}
        </p>
      </div>
      <BriefLines lines={brief.lines} />
    </section>
  );
}
