import { useMemo } from "react";
import type { Agreement } from "@/api/settlement_types";
import { demo_forecast } from "./demo_forecast";
import { sanaa_demo_catalog } from "./sanaa_demo_catalog";
import { summarizeDay } from "./demand_profile";

type Channel = { integration_id: string; source_code: string; source_name: string };

export function simulateWindows(slug: string, channel: number, day: number, rate: string) {
  const menu = sanaa_demo_catalog.find(entry => entry.slug === slug);
  const branch = demo_forecast.branches.find(b => b.tenantId === menu?.tenantId);
  if (!menu || !branch || ![0, 1].includes(channel)) return [];
  const windows = new Map<string, { count: number; gross: number; fee: number }>();
  const basisPoints = Math.round(Number(rate) * 100);
  const start = Date.parse(demo_forecast.startDate);
  branch.history.forEach((count, index) => {
    const date = new Date(start + index * 86400000);
    const year = date.getUTCFullYear(), month = date.getUTCMonth();
    const cutoff = day || (date.getUTCDate() <= 15 ? 15 : 31);
    const monthEnd = (m: number) => new Date(Date.UTC(year, m + 1, 0)).getUTCDate();
    const m = month + Number(date.getUTCDate() > Math.min(cutoff, monthEnd(month)));
    const end = new Date(Date.UTC(year, m, Math.min(cutoff, monthEnd(m)))).toISOString().slice(0, 10);
    const group = windows.get(end) ?? { count: 0, gross: 0, fee: 0 };
    const sales = summarizeDay(branch.baskets[index]!, count, menu.items).channels[channel]!;
    group.count += sales.orders;
    group.gross += sales.gross * 1000;
    // Integer YER baskets, positive HALF_UP rounding per order to 0.001 YER.
    for (const subtotal of sales.subtotals) group.fee += Math.floor((subtotal * basisPoints + 5) / 10);
    windows.set(end, group);
  });
  const through = new Date(start + (branch.history.length - 1) * 86400000).toISOString().slice(0, 10);
  return [...windows].map(([end, group]) => {
    const net = group.gross - group.fee;
    const paid = end <= through ? net : 0;
    return { ...group, end, net, paid, remaining: net - paid };
  });
}

const money = (amount: number) => (amount / 1000).toLocaleString("ar-YE", { maximumFractionDigits: 3 });

export function TrainingSettlements({ slug, channels, rules }: {
  slug: string; channels: readonly Channel[]; rules: Agreement[];
}) {
  const groups = useMemo(() => channels.flatMap(channel => {
    const rule = rules.find(r => r.integration_id === channel.integration_id && r.enabled);
    const index = ["mock_partner_a", "mock_partner_b"].indexOf(channel.source_code);
    if (!rule || index < 0) return [];
    return [{ channel, rule, rows: simulateWindows(slug, index, rule.day, rule.rate) }];
  }), [slug, channels, rules]);
  if (!groups.length) return null;
  return (
    <section className="space-y-3 border-t pt-3">
      <h3 className="font-bold">السجل التاريخي لتسويات 180 يومًا</h3>
      <p>تطبيق الاتفاقات الحالية على السجل التاريخي فقط من {demo_forecast.startDate} حتى {new Date(Date.parse(demo_forecast.startDate) + 179 * 86400000).toISOString().slice(0, 10)}.
        يُحتسب الصافي في نهاية كل دورة مكتملة حتى نهاية السجل. المتبقي يخص آخر دورة مفتوحة فقط. هذه الدفعات التاريخية لا تؤثر على المستحقات الفعلية.</p>
      {groups.map(({channel, rule, rows}) => (
        <details key={channel.integration_id}>
          <summary className="cursor-pointer py-2 font-semibold">{channel.source_name} · {rule.rate}٪ · صافي السجل {money(rows.reduce((sum, row) => sum + row.net, 0))} ر.ي</summary>
          <p className="py-2">المستلم سابقًا {money(rows.reduce((sum, row) => sum + row.paid, 0))} ر.ي · المتبقي {money(rows.reduce((sum, row) => sum + row.remaining, 0))} ر.ي</p>
          <div className="overflow-x-auto">
            <table className="w-full whitespace-nowrap text-start text-xs tabular-nums">
              <thead><tr>{["نهاية الدورة", "طلبات", "مبيعات", "عمولة", "صافي", "دفعة تاريخية", "متبقٍ"].map(h =>
                <th key={h} className="px-2 text-start">{h}</th>)}</tr></thead>
              <tbody>{rows.map(row => <tr key={row.end}>
                {[row.end, row.count, money(row.gross), money(row.fee), money(row.net), money(row.paid), money(row.remaining)].map((x,i) =>
                  <td className="p-2" key={i}>{x}</td>)}
              </tr>)}</tbody>
            </table>
          </div>
        </details>
      ))}
    </section>
  );
}
