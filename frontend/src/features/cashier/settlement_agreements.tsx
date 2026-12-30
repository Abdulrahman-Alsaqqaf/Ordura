import { trainingSlug } from "@/features/forecasting/connected_history";
import { lazy, Suspense, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { use_api_client } from "@/app/api_client_context";
import type { Agreement, AgreementInput } from "@/api/settlement_types";
import { use_auth } from "@/features/auth/auth_context";
import { get_identity_scope_key } from "@/features/auth/role_utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { aden_day } from "./settlement_constants";

const TrainingSettlements = lazy(() => import("@/features/forecasting/training_settlements")
  .then(module => ({ default: module.TrainingSettlements })));

type Channel = { integration_id: string; source_name: string; source_code: string };

function AgreementForm({ channel, current, refresh }: {
  channel: Channel; current?: Agreement; refresh: () => Promise<unknown>;
}) {
  const api = use_api_client();
  const [rate, setRate] = useState(current?.rate ?? "");
  const [day, setDay] = useState(current?.day ?? 31);
  const [enabled, setEnabled] = useState(current?.enabled ?? false);
  const save = useMutation({
    mutationFn: (input: AgreementInput) => api.save_agreement!(input),
    onSuccess: async () => { await refresh(); },
  });
  const valid = /^\d{1,2}(\.\d{1,2})?$/.test(rate);
  return (
    <form className="grid gap-3 border-t border-[var(--color-border-default)] py-3"
      aria-label={channel.source_name}
      onSubmit={(event) => {
        event.preventDefault();
        if (valid && !save.isPending) save.mutate({
          integration_id: channel.integration_id, version: current?.version ?? 0, enabled, rate, day,
        });
      }}>
      <div className="flex flex-wrap justify-between gap-2">
        <strong>{channel.source_name}</strong>
        <span role="status">{current?.enabled
          ? "موعد السداد " + aden_day(Date.parse(current.period_end) - 1)
          : "التسوية يدوية"}</span>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <label>عمولة كل طلب (%)
          <Input inputMode="decimal" dir="ltr" required value={rate}
            onChange={e => setRate(e.target.value.trim().replace("٫", "."))} />
        </label>
        <label>موعد السداد
          <Select value={day} onChange={e => setDay(Number(e.target.value))}>
            <option value={31}>نهاية الشهر</option>
            <option value={0}>يوم 15 ونهاية الشهر</option>
            {Array.from({ length: 30 }, (_, i) =>
              <option key={i} value={i + 1}>يوم {i + 1} من كل شهر</option>)}
          </Select>
        </label>
      </div>
      {rate && !valid && <span role="alert">أدخل نسبة من 0 إلى 99.99 بمنزلتين عشريتين كحد أقصى.</span>}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} />
          إنشاء المسودات تلقائيًا
        </label>
        <Button type="submit" size="sm" disabled={!valid || save.isPending}>حفظ اتفاق {channel.source_name}</Button>
      </div>
      {save.isError && <div role="alert">تعذّر الحفظ. حدّث البيانات وراجع الفترة المفتوحة.
        <button type="button" className="underline" onClick={() => void refresh()}>تحديث</button>
      </div>}
    </form>
  );
}

export function SettlementAgreements({ channels }: { channels: readonly Channel[] }) {
  const api = use_api_client();
  const { user } = use_auth();
  const [open, setOpen] = useState(false);
  const slug = trainingSlug(user);
  const scope = get_identity_scope_key(user);
  const available = user?.role === "RESTAURANT_ADMIN" && !!api.list_agreements && !!api.save_agreement;
  const rules = useQuery({
    queryKey: ["settlements", scope, "agreements"], enabled: available && (open || !!slug),
    queryFn: () => api.list_agreements!(), retry: false,
  });
  if (!available) return null;
  return (
    <>
    <details className="px-4 py-3 text-sm" onToggle={event => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer font-bold text-[var(--color-text-brand)]">إعداد العمولة ومواعيد السداد</summary>
      <p className="my-2 leading-6">يشمل الاتفاق كل الفروع من لحظة التفعيل. تسري التعديلات على الفترة المفتوحة.
        يُعتمد آخر يوم متاح في الأشهر القصيرة. بعد الإقفال بتوقيت صنعاء، راجع المسودة واعتمدها.
        عند الإيقاف تبقى الطلبات غير المشمولة في كشف للتسوية اليدوية.</p>
      {rules.isError && <p role="alert">تعذّر تحميل الاتفاقات.</p>}
      {rules.isLoading && <p>جارٍ تحميل الاتفاقات…</p>}
      {rules.data && channels.map(channel => {
        const current = rules.data.find(r => r.integration_id === channel.integration_id);
        return <AgreementForm key={scope + channel.integration_id + (current?.version ?? 0)}
          channel={channel} current={current} refresh={rules.refetch} />;
      })}
    </details>
    {slug && <details className="px-4 py-3 text-sm">
      <summary className="cursor-pointer font-bold">سجل التسويات والدفعات التاريخية · 180 يومًا</summary>
      {rules.isError && <p role="alert">تعذّر تحميل الاتفاقات.</p>}
      {rules.isLoading && <p>جارٍ التحميل…</p>}
      {rules.data && !rules.data.some(rule => rule.enabled) && <p>فعّل اتفاقًا لعرض السجل التاريخي.</p>}
      {rules.data && !rules.isError && <Suspense fallback={<p>جارٍ احتساب السجل التاريخي…</p>}>
        <TrainingSettlements slug={slug} channels={channels} rules={rules.data} />
      </Suspense>}
    </details>}
    </>
  );
}
