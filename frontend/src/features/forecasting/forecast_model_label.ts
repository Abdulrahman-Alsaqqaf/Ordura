const LABELS: Readonly<Record<string, string>> = {
  YemenCalendarRidge: "انحدار متعلَّم من سجل المطعم وتقويم اليمن",
  "SeasonalNaive(7)": "تكرار الأسبوع السابق",
  "MovingAverage(7)": "متوسط آخر 7 أيام",
  "MovingAverage(28)": "متوسط آخر 28 يومًا",
};

export function forecast_model_label(model: string): string {
  return LABELS[model] ?? model;
}
