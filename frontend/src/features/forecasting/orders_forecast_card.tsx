import type { OrdersForecast } from "@/api/api_client";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { forecast_model_label } from "./forecast_model_label";

const dayFormat = new Intl.DateTimeFormat("ar-YE", {
  weekday: "long", day: "numeric", month: "short", timeZone: "UTC",
});
const percent = (value: number) => `${(value * 100).toFixed(1)}٪`;

/** Next week's daily orders, the likely range around each day, and how the chosen method scored. */
export function OrdersForecastCard({ forecast }: { readonly forecast: OrdersForecast }) {
  const total = forecast.days.reduce((sum, day) => sum + day.expected, 0);
  const scale = Math.max(1, ...forecast.days.map((day) => day.high));
  const better = forecast.wape < forecast.baseline_wape;
  return (
    <Card data-testid="orders-forecast-card">
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-base">طلبات الأيام السبعة القادمة</CardTitle>
          <Badge variant={forecast.is_machine_learning ? "success" : "neutral"}>
            {forecast.is_machine_learning ? "تعلم آلي" : "طريقة إحصائية"}
          </Badge>
        </div>
        <CardDescription>
          {total} طلبًا متوقعًا. يقع الطلب الفعلي داخل النطاق في نحو 8 أيام من كل 10.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        <table className="w-full tabular-nums">
          <thead className="text-xs text-[var(--color-text-secondary)]">
            <tr>
              <th scope="col" className="text-start font-normal">اليوم</th>
              <th scope="col" className="text-start font-normal">المتوقع</th>
              <th scope="col" className="text-start font-normal">النطاق</th>
              <th aria-hidden="true" className="hidden w-2/5 sm:table-cell" />
            </tr>
          </thead>
          <tbody>
            {forecast.days.map((day) => (
              <tr key={day.date} className="border-t border-[var(--color-border-subtle)]">
                <th scope="row" className="py-2 text-start font-normal">{dayFormat.format(Date.parse(day.date))}</th>
                <td className="font-bold">{day.expected}</td>
                <td>من {day.low} إلى {day.high}</td>
                <td aria-hidden="true" className="hidden sm:table-cell">
                  <div className="relative h-2 rounded bg-[var(--color-border-subtle)]">
                    <div
                      className="absolute h-2 rounded bg-[var(--color-action-primary)] opacity-40"
                      style={{
                        insetInlineStart: `${(100 * day.low) / scale}%`,
                        width: `${(100 * (day.high - day.low)) / scale}%`,
                      }}
                    />
                    <div
                      className="absolute h-2 w-1 rounded bg-[var(--color-action-primary)]"
                      style={{ insetInlineStart: `${(100 * day.expected) / scale}%` }}
                    />
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="m-0 text-xs leading-relaxed text-[var(--color-text-secondary)]">
          الطريقة: {forecast_model_label(forecast.model)}. نسبة الخطأ {percent(forecast.wape)}
          {better ? ` مقابل ${percent(forecast.baseline_wape)} لتكرار الأسبوع السابق` : ""}، محسوبة على{" "}
          {forecast.evaluated_days} يومًا لم يرها النموذج أثناء التعلم.
        </p>
      </CardContent>
    </Card>
  );
}
