import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { use_api_client } from "@/app/api_client_context";
import type { PartnerSettlementCyclesDTO } from "@/api/api_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { format_money, sum_money_strings } from "@/lib/format_money";
import { count_ar, ORDER_FORMS } from "@/lib/plural_ar";

const SHORT_LIST = 4;
const yer = (amount: string) => format_money(amount, { currency: "YER" });
/** The net column carries the currency for its row. */
const plain = (amount: string) => yer(amount).replace(/ [^ ]+$/, "");
const day_format = new Intl.DateTimeFormat("ar-YE-u-nu-latn", { day: "numeric", month: "long", timeZone: "UTC" });
const day_ar = (iso: string) => day_format.format(Date.parse(iso));

/** What each delivery app already paid the restaurant, and what the open cycle holds so far. */
export function SettlementHistory({ scope, terms }: { readonly scope: string; readonly terms: string }) {
  const api = use_api_client();
  const history = useQuery({
    queryKey: ["settlements", scope, "history", terms],
    queryFn: () => api.list_settlement_history!(),
    enabled: Boolean(api.list_settlement_history),
    retry: false,
  });
  if (history.isLoading) return <Skeleton className="h-40" />;
  if (history.isError) {
    return (
      <p role="alert" className="m-0 px-4 py-3 text-sm">
        تعذّر تحميل دورات السداد. أعد تحميل الصفحة للمحاولة من جديد.
      </p>
    );
  }
  if (!history.data?.length) return null;
  return (
    <section aria-labelledby="payout-cycles" className="grid gap-3">
      <h2 id="payout-cycles" className="m-0 text-base font-bold text-[var(--color-text-primary)]">
        المستحقات من تطبيقات التوصيل
      </h2>
      <div className="grid gap-4 lg:grid-cols-2">
        {history.data.map((partner) => (
          <PartnerCycles key={partner.integration_id} partner={partner} />
        ))}
      </div>
    </section>
  );
}

function PartnerCycles({ partner }: { readonly partner: PartnerSettlementCyclesDTO }) {
  const [showAll, setShowAll] = useState(false);
  const paid = partner.cycles.filter((cycle) => cycle.is_paid);
  const open = partner.cycles.find((cycle) => !cycle.is_paid);
  const shown = showAll ? partner.cycles : partner.cycles.slice(0, SHORT_LIST);
  return (
    <article className="min-w-0 rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)]">
      <header className="flex items-center gap-3 p-4">
        <PartnerMonogram code={partner.source_code} name={partner.source_name} size="md" />
        <div>
          <h3 className="m-0 text-sm font-bold text-[var(--color-text-primary)]">{partner.source_name}</h3>
          <p className="m-0 text-xs text-[var(--color-text-secondary)]">
            عمولته {Number(partner.rate)}% من قيمة الطلب بدون رسوم التوصيل
          </p>
        </div>
      </header>
      <dl className="m-0 grid grid-cols-2 gap-3 border-y border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)] px-4 py-3">
        <div>
          <dt className="text-xs text-[var(--color-text-secondary)]">
            {open ? `ينتظر السداد بعد ${day_ar(open.ends_on)}` : "لا يوجد مبلغ ينتظر السداد"}
          </dt>
          <dd className="m-0 text-lg font-bold tabular-nums text-[var(--color-text-brand)]">
            {yer(open?.net_amount ?? "0.000")}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-[var(--color-text-secondary)]">
            استلمه المطعم خلال {count_ar(paid.length, { one: "دورة واحدة", two: "دورتين", few: "دورات", many: "دورة" })}
          </dt>
          <dd className="m-0 text-lg font-bold tabular-nums text-[var(--color-text-primary)]">
            {yer(sum_money_strings(paid.map((cycle) => cycle.net_amount)))}
          </dd>
        </div>
      </dl>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-start text-xs tabular-nums sm:text-sm">
          <caption className="sr-only">دورات السداد مع {partner.source_name}، الأحدث أولًا</caption>
          <thead>
            <tr className="text-[var(--color-text-secondary)]">
              {["الدورة حتى", "المبيعات", "العمولة", "الصافي"].map((label) => (
                <th key={label} scope="col" className="whitespace-nowrap px-2 py-2 text-start font-semibold first:ps-4 last:pe-4 sm:px-3">
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--color-border-subtle)] border-t border-[var(--color-border-subtle)]">
            {shown.map((cycle) => (
              <tr key={cycle.ends_on}>
                <th scope="row" className="whitespace-nowrap px-3 py-2.5 ps-4 text-start font-semibold">
                  {day_ar(cycle.ends_on)}
                  <span className="block font-normal text-[var(--color-text-muted)]">
                    {count_ar(cycle.orders_count, ORDER_FORMS)}
                  </span>
                  {cycle.is_paid ? null : (
                    <Badge variant="warning" dot>
                      لم تنته بعد
                    </Badge>
                  )}
                </th>
                <td className="whitespace-nowrap px-2 py-2.5 sm:px-3">{plain(cycle.gross_amount)}</td>
                <td className="whitespace-nowrap px-2 py-2.5 sm:px-3">{plain(cycle.commission_amount)}</td>
                <td className="whitespace-nowrap px-2 py-2.5 pe-4 font-bold sm:px-3">{yer(cycle.net_amount)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {partner.cycles.length > SHORT_LIST ? (
        <div className="border-t border-[var(--color-border-subtle)] p-2 text-center">
          <Button type="button" variant="ghost" size="sm" aria-expanded={showAll} onClick={() => setShowAll((all) => !all)}>
            {showAll ? "عرض آخر الدورات فقط" : "عرض كل الدورات"}
          </Button>
        </div>
      ) : null}
    </article>
  );
}
