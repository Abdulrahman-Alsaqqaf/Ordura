import { useState } from "react";
import { Download } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { demo_forecast } from "./demo_forecast";

const dateFormat = new Intl.DateTimeFormat("ar-YE", {
  day: "numeric",
  month: "short",
  timeZone: "Asia/Aden",
});
const numberFormat = new Intl.NumberFormat("ar-YE");

function dayAt(offset: number): Date {
  const day = new Date(demo_forecast.startDate);
  day.setUTCDate(day.getUTCDate() + offset);
  return day;
}

function downloadHistory(): void {
  const rows = demo_forecast.branches.flatMap((branch) =>
    branch.history.map((count, index) => `${branch.label},${dayAt(index).toISOString().slice(0, 10)},${count}`),
  );
  const content = new Blob(["\uFEFF", ["branch,date,synthetic_orders", ...rows].join("\r\n")], {
    type: "text/csv;charset=utf-8",
  });
  const url = URL.createObjectURL(content);
  const link = document.createElement("a");
  link.href = url;
  link.download = "ordura_synthetic_demand_180_days.csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function ForecastPage() {
  const [branchLabel, setBranchLabel] = useState(demo_forecast.branches[0]?.label ?? "");
  const [days, setDays] = useState(180);
  const branch = demo_forecast.branches.find((entry) => entry.label === branchLabel);
  if (!branch) return null;

  const history = branch.history.slice(-days);
  const startOffset = branch.history.length - history.length;
  const total = branch.forecast.reduce((sum, count) => sum + count, 0);
  const scale = Math.max(1, ...history, ...branch.forecast);
  const selectClass = "min-h-10 rounded-md border border-[var(--color-border-subtle)] bg-[var(--color-bg-surface)] px-3 text-[var(--color-text-primary)]";

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-bold text-[var(--color-text-primary)]">التنبؤ بالطلب</h1>
            <Badge variant="info">بيانات اصطناعية للعرض</Badge>
          </div>
          <p className="text-sm text-[var(--color-text-secondary)]">
            سجلّ طلبات تجريبي لـ180 يومًا وتوقّع لسبعة أيام. بيانات الطلبات الحقيقية تحتاج ربطًا منفصلًا.
          </p>
        </div>
        <Button variant="outline" onClick={downloadHistory}>
          <Download className="size-4" aria-hidden="true" /> تنزيل بيانات العرض CSV
        </Button>
      </header>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(16rem,1fr)]">
        <Card>
          <CardHeader>
            <CardTitle>الطلبات اليومية</CardTitle>
            <CardDescription>الأعمدة الخضراء للسجل التجريبي، والبرتقالية للتوقع.</CardDescription>
            <div className="flex flex-wrap gap-3 pt-2 text-sm">
              <label className="grid flex-1 gap-1">
                الفرع
                <select className={selectClass} value={branchLabel} onChange={(event) => setBranchLabel(event.target.value)}>
                  {demo_forecast.branches.map((entry) => <option key={entry.label}>{entry.label}</option>)}
                </select>
              </label>
              <label className="grid flex-1 gap-1">
                فترة السجل
                <select className={selectClass} value={days} onChange={(event) => setDays(Number(event.target.value))}>
                  {[30, 90, 180].map((value) => <option key={value} value={value}>{value} يومًا</option>)}
                </select>
              </label>
            </div>
          </CardHeader>
          <CardContent>
            <figure>
              <div className="flex h-44 items-end gap-px border-b border-[var(--color-border-subtle)]" dir="ltr" aria-hidden="true">
                {history.map((count, index) => (
                  <span key={index} className="min-w-0 flex-1 bg-[var(--color-action-primary)]" style={{ height: `${100 * count / scale}%` }} />
                ))}
                {branch.forecast.map((count, index) => (
                  <span key={index} className="min-w-0 flex-1 bg-[var(--color-action-accent)]" style={{ height: `${100 * count / scale}%` }} />
                ))}
              </div>
              <figcaption dir="ltr" className="mt-2 flex justify-between text-xs text-[var(--color-text-secondary)]">
                <span>{dateFormat.format(dayAt(startOffset))}</span>
                <span>{dateFormat.format(dayAt(branch.history.length + branch.forecast.length - 1))}</span>
              </figcaption>
            </figure>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>توقع الأيام السبعة التالية</CardTitle>
            <CardDescription>نموذج الأسبوع السابق <bdi>{demo_forecast.model}</bdi></CardDescription>
          </CardHeader>
          <CardContent>
            <p className="pb-3 text-lg font-bold">{numberFormat.format(total)} طلبًا متوقعًا</p>
            <table className="w-full text-sm">
              <thead className="text-[var(--color-text-secondary)]">
                <tr><th scope="col" className="text-start">اليوم</th><th scope="col" className="text-end">الطلبات</th></tr>
              </thead>
              <tbody>
                {branch.forecast.map((count, index) => (
                  <tr key={index} className="border-b border-[var(--color-border-subtle)]">
                    <th scope="row" className="py-2 text-start font-normal">{dateFormat.format(dayAt(branch.history.length + index))}</th>
                    <td className="text-end tabular-nums">{numberFormat.format(count)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
