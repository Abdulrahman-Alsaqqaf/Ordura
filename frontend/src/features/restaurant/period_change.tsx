/** Under this many orders a percentage swings wildly, so the earlier number itself is shown. */
const FEW_ORDERS = 10;

interface PeriodChangeProps {
  readonly current: number;
  readonly previous: number;
  readonly previousOrders: number;
  /** The earlier number, written out. */
  readonly previousText: string;
  readonly days: number;
}

function previous_period_label(days: number): string {
  if (days === 1) return "أمس حتى هذه الساعة";
  return days === 7 ? "الأيام السبعة السابقة" : `الـ${days} يومًا السابقة`;
}

/** Says in words whether the period is better than the equal one before it. */
export function PeriodChange({ current, previous, previousOrders, previousText, days }: PeriodChangeProps) {
  const label = previous_period_label(days);
  if (previousOrders < FEW_ORDERS || previous <= 0) return <>{`${previousText} ${days === 1 ? label : `في ${label}`}`}</>;
  const change = Math.round(((current - previous) / previous) * 100);
  if (change === 0) return <>{`مثل ${label}`}</>;
  return (
    <>
      <strong
        className={
          change > 0
            ? "font-semibold text-[var(--color-status-success-fg)]"
            : "font-semibold text-[var(--color-status-danger-fg)]"
        }
      >
        {`${change > 0 ? "أعلى" : "أقل"} ${Math.abs(change)}%`}
      </strong>
      {` من ${label}`}
    </>
  );
}
