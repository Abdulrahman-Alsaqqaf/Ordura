import type { OwnerDailyBriefDTO } from "@/api/api_types";
import { format_datetime_ar } from "@/lib/format_datetime";
import { TodayBrief } from "./today_brief";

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
      <TodayBrief brief={brief} />
    </section>
  );
}
