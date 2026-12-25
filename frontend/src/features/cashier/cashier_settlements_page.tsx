import { Landmark, Lock, ReceiptText, Wallet } from "lucide-react";
import { Badge } from "@/components/ui/badge";

const FUTURE_REQUIREMENTS = [
  {
    icon: Lock,
    titleAr: "دور CASHIER مستقل",
    detailAr:
      "إضافة دور مخصص للكاشير مقيّد بفرع واحد ومنفصل عن صلاحيات إدارة الكتالوج والمنصة.",
  },
  {
    icon: Wallet,
    titleAr: "بيانات الدفع والعمولات",
    detailAr:
      "تسجيل طريقة التحصيل (نقداً عند الاستلام، إلكتروني، محفظة) وعمولة شركة التوصيل وصافي المستحق للمطعم.",
  },
  {
    icon: Landmark,
    titleAr: "دفعات التسوية وإغلاق الوردية",
    detailAr:
      "كشوفات التسوية الدورية مع شركات التوصيل وسجل إغلاق الورديات منفصلَين عن مبيعات المطعم المحلية.",
  },
] as const;

/**
 * Honest readiness screen for **ORDURA Cashier** settlements, payments, and shift closing.
 * Strictly renders ZERO fake payout batches, ZERO fake commission percentages, and ZERO fake balances.
 */
export function CashierSettlementsPage() {
  return (
    <div className="mx-auto w-full max-w-[var(--comp-layout-max-width)] space-y-5 p-4 sm:p-6">
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--color-border-default)] pb-4">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="m-0 text-xl font-bold text-[var(--color-text-primary)]">
              التسويات والمدفوعات وإغلاق الوردية
            </h1>
            <Badge variant="accent">غير مفعّل حالياً</Badge>
          </div>
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">
            ستتوفر هذه الوحدة بعد دعمها على مستوى النظام.
          </p>
        </div>
      </header>

      <section className="grid grid-cols-1 divide-y divide-[var(--color-border-default)] rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] md:grid-cols-3 md:divide-x md:divide-y-0 md:divide-x-reverse">
        {FUTURE_REQUIREMENTS.map((item) => {
          const Icon = item.icon;
          return (
            <article key={item.titleAr} className="space-y-2.5 p-5">
              <Icon className="h-5 w-5 text-[var(--color-text-brand)]" aria-hidden="true" />
              <h2 className="m-0 text-sm font-bold text-[var(--color-text-primary)]">
                {item.titleAr}
              </h2>
              <p className="m-0 text-xs leading-relaxed text-[var(--color-text-secondary)]">
                {item.detailAr}
              </p>
            </article>
          );
        })}
      </section>

      <div className="flex items-start gap-2.5 border-s-2 border-[var(--color-action-primary)] bg-[var(--color-bg-surface)] px-4 py-3 text-xs leading-relaxed text-[var(--color-text-secondary)]">
        <ReceiptText className="mt-0.5 h-4 w-4 shrink-0 text-[var(--color-text-brand)]" aria-hidden="true" />
        <p className="m-0">
          لا تُعرض هنا أي أرصدة أو عمولات أو دفعات تسوية تقديرية. يمكنك حالياً متابعة فواتير
          التوصيل والملغاة والتنبيهات من التبويبين السابقين.
        </p>
      </div>
    </div>
  );
}
