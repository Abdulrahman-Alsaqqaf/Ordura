import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { Skeleton } from "@/components/ui/skeleton";

interface Props {
  orders: readonly { source_name: string; source_code: string }[];
  partial: boolean;
  loading: boolean;
  selected: string | null;
  onSelect: (code: string | null) => void;
}

export function ChannelBreakdown({ orders, partial, loading, selected, onSelect }: Props) {
  const channels = new Map<string, { name: string; count: number }>();
  for (const order of orders) {
    const channel = channels.get(order.source_code);
    if (channel) channel.count++;
    else channels.set(order.source_code, { name: order.source_name, count: 1 });
  }

  return (
    <section
      aria-label="الطلبات حسب شركة التوصيل"
      className="min-w-0 rounded-[var(--comp-card-radius)] bg-[var(--primitive-navy-950)] p-5 text-white"
    >
      <h2 className="text-base font-bold">طلبات شركات التوصيل</h2>
      {loading ? <Skeleton className="mt-5 h-12" /> : !orders.length ? (
        <p className="mt-5 text-sm">لا توجد طلبات لعرضها.</p>
      ) : (
        <>
          <p className="mt-1 text-xs text-[var(--primitive-teal-200)]">
            {partial && <>من أحدث {orders.length} طلب · </>}
            اختر شركة لتصفية أحدث الطلبات
          </p>
          <div className="mt-4 max-h-56 space-y-2 overflow-y-auto">
            {[...channels].sort((a, b) => b[1].count - a[1].count).map(([code, channel]) => {
              const share = channel.count / orders.length * 100;
              return (
                <button
                  key={code}
                  type="button"
                  aria-pressed={selected === code}
                  onClick={() => onSelect(selected === code ? null : code)}
                  className="flex w-full cursor-pointer items-center gap-3 rounded-xl p-2 text-start transition-colors hover:bg-white/10 focus-visible:outline-offset-[-2px] aria-pressed:bg-white/15 aria-pressed:ring-1 aria-pressed:ring-inset aria-pressed:ring-[var(--ordura-primary-500)]"
                >
                  <PartnerMonogram code={code} />
                  <span className="min-w-0 flex-1">
                    <span className="flex flex-wrap items-center justify-between gap-2 text-sm">
                      <span className="font-semibold">{channel.name}</span>
                      <span className="tabular-nums">{channel.count} طلب · {Math.round(share)}%</span>
                    </span>
                    <span className="mt-2 block h-2 overflow-hidden rounded-full bg-white/15">
                      <span
                        className="block h-full rounded-full bg-[var(--ordura-primary-500)] motion-safe:transition-[width]"
                        style={{ width: share + "%" }}
                      />
                    </span>
                  </span>
                </button>
              );
            })}
          </div>
        </>
      )}
    </section>
  );
}
