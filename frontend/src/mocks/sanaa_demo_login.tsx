import { sanaa_demo_catalog } from "@/features/forecasting/sanaa_demo_catalog";
import { MOCK_DEV_PASSWORD } from "./mock_credentials";

export function sanaa_demo_email(slug: string, primary: boolean): string {
  return primary ? "dev.admin@ordura.example" : `dev.${slug}@ordura.example`;
}

export function SanaaDemoLogin({ onSelect }: {
  readonly onSelect: (email: string, password: string) => void;
}) {
  return (
    <label className="grid gap-1.5 text-sm">
      حساب العرض · البيانات تجريبية ولا تؤثر على الطلبات الفعلية
      <select
        className="min-h-11 rounded-md border border-[var(--color-border-subtle)] bg-[var(--color-bg-surface)] px-3"
        defaultValue=""
        onChange={(event) => {
          if (event.target.value) onSelect(event.target.value, MOCK_DEV_PASSWORD);
        }}
      >
        <option value="">اختر مطعمًا لتعبئة بيانات الدخول</option>
        {sanaa_demo_catalog.map((restaurant, index) => (
          <option key={restaurant.slug} value={sanaa_demo_email(restaurant.slug, index === 0)}>{restaurant.name} · {restaurant.branch}</option>
        ))}
      </select>
    </label>
  );
}
