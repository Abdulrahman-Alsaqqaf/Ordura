import { PageHeader } from "@/components/layout/page_header";
import { AlertCircle, CheckCircle2, Percent, Plus, ShieldCheck } from "lucide-react";
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { is_api_error } from "@/api/api_error";
import type { PromoGuardrailPreviewResponse } from "@/api/api_types";
import type { PromotionDiscountType } from "@/api/catalog_s5_types";
import { use_api_client } from "@/app/api_client_context";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ModalDialog } from "@/components/ui/modal_dialog";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { use_auth } from "@/features/auth/auth_context";
import { use_my_permissions_query } from "@/features/cashier/use_order_ops_queries";
import {
  use_items_pricing_query,
  use_promotion_mutations,
  use_promotions_query,
} from "@/features/catalog/use_catalog_s5_queries";
import { SYNC_STATUS_META } from "@/features/catalog/use_outbound_sync_queries";
import { PromoImpactPanel } from "./promo_impact_panel";
import { use_active_integrations_query } from "@/features/orders/use_orders_queries";
import { cn } from "@/lib/cn";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money } from "@/lib/format_money";
import { count_ar, ITEM_FORMS } from "@/lib/plural_ar";

/** The form shows and reads Sanaa time, whatever the time zone of the device. */
function default_sanaa_input(daysOffset: number): string {
  return new Date(Date.now() + daysOffset * 86_400_000 + 3 * 3_600_000).toISOString().slice(0, 16);
}

const sanaa_input_to_iso = (value: string) => new Date(`${value}:00+03:00`).toISOString();

/**
 * **ORDURA S5 — Targeted Promotions (`/catalog/promotions`)**
 * - Targets specific canonical items and delivery partner integrations inside a UTC window.
 * - Deliberately makes ZERO assumption about who bears the discount cost (deferred decision).
 * - External sync (`Outbox/Retry`) belongs strictly to `S6`.
 */
export function PromotionsPage() {
  const api = use_api_client();
  const promosQuery = use_promotions_query();
  const itemsQuery = use_items_pricing_query();
  const intsQuery = use_active_integrations_query();
  const permsQuery = use_my_permissions_query(undefined);

  const canManage = useMemo(
    () => permsQuery.data?.effective_permissions.includes("catalog.manage_promotions") ?? false,
    [permsQuery.data],
  );

  const [open, setOpen] = useState(false);
  const [titleAr, setTitleAr] = useState("");
  const [descAr, setDescAr] = useState("");
  const [discountType, setDiscountType] = useState<PromotionDiscountType>("PERCENTAGE");
  const [discountValue, setDiscountValue] = useState("10");
  const [currency, setCurrency] = useState("YER");
  const [startsAt, setStartsAt] = useState(default_sanaa_input(0));
  const [endsAt, setEndsAt] = useState(default_sanaa_input(7));
  const [selectedItems, setSelectedItems] = useState<string[]>([]);
  const [selectedInts, setSelectedInts] = useState<string[]>([]);
  const [guardrail, setGuardrail] = useState<PromoGuardrailPreviewResponse | null>(null);
  const [guardrailError, setGuardrailError] = useState<string | null>(null);
  const [isCheckingGuardrail, setIsCheckingGuardrail] = useState(false);
  const [banner, setBanner] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  const handleGuardrailPreview = async () => {
    if (!api.preview_promo_guardrail) return;
    if (selectedItems.length === 0 || selectedInts.length === 0) {
      setGuardrailError("اختر صنفًا وتطبيقًا على الأقل لفحص الربح.");
      return;
    }
    setGuardrailError(null);
    setIsCheckingGuardrail(true);
    try {
      const res = await api.preview_promo_guardrail({
        discount_type: discountType,
        discount_value: discountValue.trim(),
        ...(discountType === "FIXED_AMOUNT" ? { currency: currency.trim().toUpperCase() } : { currency: "YER" }),
        item_ids: selectedItems,
        integration_ids: selectedInts,
        starts_at: sanaa_input_to_iso(startsAt),
        ends_at: sanaa_input_to_iso(endsAt),
      });
      setGuardrail(res);
    } catch (err) {
      setGuardrail(null);
      setGuardrailError(
        is_api_error(err) ? err.detail || "تعذّر فحص الربح الآن. حاول مرة أخرى." : "تعذّر فحص الربح الآن. حاول مرة أخرى.",
      );
    } finally {
      setIsCheckingGuardrail(false);
    }
  };

  const { createPromotion, updatePromotion } = use_promotion_mutations();
  const items = itemsQuery.data ?? [];
  const integrations = intsQuery.data ?? [];
  const promos = promosQuery.data ?? [];

  const handleCreate = async () => {
    if (!titleAr.trim()) {
      setBanner({ tone: "error", text: "أدخل عنوان العرض أولاً." });
      return;
    }
    setBanner(null);
    try {
      await createPromotion.mutateAsync({
        title_ar: titleAr.trim(),
        ...(descAr.trim() ? { description_ar: descAr.trim() } : {}),
        discount_type: discountType,
        discount_value: discountValue.trim(),
        ...(discountType === "FIXED_AMOUNT" ? { currency: currency.trim().toUpperCase() } : {}),
        starts_at: sanaa_input_to_iso(startsAt),
        ends_at: sanaa_input_to_iso(endsAt),
        item_ids: selectedItems,
        integration_ids: selectedInts,
      });
      setOpen(false);
      setTitleAr("");
      setDescAr("");
      setSelectedItems([]);
      setSelectedInts([]);
      setGuardrail(null);
      setGuardrailError(null);
      setBanner({
        tone: "success",
        text: "تم حفظ العرض، ويجري إرساله إلى التطبيقات.",
      });
    } catch {
      setBanner({ tone: "error", text: "تعذّر حفظ العرض. تأكد من قيمة الخصم، ومن أن النهاية بعد البداية، ومن اختيار صنف وتطبيق على الأقل." });
    }
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title="العروض والخصومات"
        description="خصم على أصناف تختارها، في التطبيقات والفترة التي تحددها. يظهر للزبائن تلقائياً بعد الحفظ."
        isRefreshing={promosQuery.isFetching}
        onRefresh={() => void promosQuery.refetch()}
        actions={
          canManage ? (
            <Button type="button" variant="primary" size="sm" onClick={() => setOpen(true)}>
              <Plus className="h-4 w-4" aria-hidden="true" />
              إنشاء عرض جديد
            </Button>
          ) : null
        }
      />

      {banner ? (
        <div
          role={banner.tone === "error" ? "alert" : "status"}
          className={cn(
            "flex items-center gap-2 rounded-[var(--primitive-radius-sm)] border px-3 py-2 text-xs font-medium",
            banner.tone === "success"
              ? "border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] text-[var(--color-status-success-fg)]"
              : "border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]",
          )}
        >
          {banner.tone === "success" ? (
            <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
          ) : (
            <AlertCircle className="h-4 w-4" aria-hidden="true" />
          )}
          <span>{banner.text}</span>
        </div>
      ) : null}

      <section className="overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)]">
        {promosQuery.isPending ? (
          <div className="space-y-2 p-4">
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
          </div>
        ) : promosQuery.isError ? (
          <div className="p-6">
            <ErrorState
              title="تعذّر تحميل العروض"
              description="أعد المحاولة لجلب البيانات."
              onRetry={() => void promosQuery.refetch()}
            />
          </div>
        ) : promos.length === 0 ? (
          <div className="p-6">
            <EmptyState
              icon={<Percent className="h-6 w-6" aria-hidden="true" />}
              title="لا توجد عروض الآن"
              description="أنشئ أول عرض لتنشيط الأصناف التي هدأ طلبها."
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-start text-xs">
              <thead>
                <tr className="border-b border-[var(--color-border-default)] bg-[var(--color-bg-subtle)] text-[var(--color-text-secondary)]">
                  <th className="px-3 py-2.5 text-start">العرض</th>
                  <th className="px-3 py-2.5 text-start">الخصم</th>
                  <th className="px-3 py-2.5 text-start">الفترة</th>
                  <th className="px-3 py-2.5 text-start">النطاق</th>
                  <th className="px-3 py-2.5 text-start">الحالة</th>
                  <th className="px-3 py-2.5 text-end">إجراء</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-border-subtle)]">
                {promos.map((p) => (
                  <tr key={p.id}>
                    <td className="px-3 py-2.5">
                      <p className="m-0 font-semibold">{p.title_ar}</p>
                      <p className="m-0 text-[11px] text-[var(--color-text-muted)]">
                        {SYNC_STATUS_META[p.sync_status]?.labelAr ?? p.sync_status}
                      </p>
                    </td>
                    <td className="px-3 py-2.5 font-bold tabular-nums">
                      {p.discount_type === "PERCENTAGE"
                        ? `${Number(p.discount_value)}%`
                        : format_money(p.discount_value, { currency: p.currency ?? "YER" })}
                    </td>
                    <td className="px-3 py-2.5 text-[11px] tabular-nums">
                      من {format_datetime_ar(p.starts_at)}
                      <span className="block">إلى {format_datetime_ar(p.ends_at)}</span>
                    </td>
                    <td className="px-3 py-2.5">
                      {count_ar(p.item_ids.length, ITEM_FORMS)}
                      <span className="block text-[var(--color-text-muted)]">
                        {integrations
                          .filter((i) => p.integration_ids.includes(i.integration_id))
                          .map((i) => i.source_name)
                          .join("، ")}
                      </span>
                    </td>
                    <td className="px-3 py-2.5">
                      <Badge variant={p.is_active ? "success" : "neutral"} dot>
                        {p.is_active ? "مفعّل" : "متوقف"}
                      </Badge>
                    </td>
                    <td className="px-3 py-2.5 text-end">
                      {canManage ? (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() =>
                            void updatePromotion.mutateAsync({
                              id: p.id,
                              payload: { is_active: !p.is_active },
                            })
                          }
                        >
                          {p.is_active ? "إيقاف" : "تفعيل"}
                        </Button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <PromoImpact />

      <ModalDialog
        open={open}
        onOpenChange={setOpen}
        title="عرض جديد"
        description="اختر الخصم والأصناف والتطبيقات والفترة."
        maxWidthClassName="max-w-xl"
        footer={
          <>
            <Button type="button" variant="outline" size="sm" onClick={() => setOpen(false)}>إلغاء</Button>
            <Button type="button" variant="primary" size="sm" isLoading={createPromotion.isPending} onClick={() => void handleCreate()}>حفظ العرض</Button>
          </>
        }
      >
        <div className="space-y-3 text-xs">
          <div className="space-y-1">
            <Label htmlFor="promo-title">عنوان العرض</Label>
            <Input id="promo-title" value={titleAr} onChange={(e) => setTitleAr(e.target.value)} />
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <div className="space-y-1">
              <Label htmlFor="promo-type">نوع الخصم</Label>
              <Select id="promo-type" value={discountType} onChange={(e) => setDiscountType(e.target.value as PromotionDiscountType)}>
                <option value="PERCENTAGE">نسبة مئوية (%)</option>
                <option value="FIXED_AMOUNT">مبلغ ثابت</option>
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="promo-val">القيمة</Label>
              <Input id="promo-val" dir="ltr" value={discountValue} onChange={(e) => setDiscountValue(e.target.value)} className="font-mono text-left" />
            </div>
            {discountType === "FIXED_AMOUNT" ? (
              <div className="space-y-1">
                <Label htmlFor="promo-curr">العملة</Label>
                <Input id="promo-curr" dir="ltr" maxLength={3} value={currency} onChange={(e) => setCurrency(e.target.value.toUpperCase())} className="font-mono text-left" />
              </div>
            ) : null}
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="promo-start">يبدأ في (بتوقيت صنعاء)</Label>
              <Input id="promo-start" dir="ltr" type="datetime-local" value={startsAt} onChange={(e) => setStartsAt(e.target.value)} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="promo-end">ينتهي في (بتوقيت صنعاء)</Label>
              <Input id="promo-end" dir="ltr" type="datetime-local" value={endsAt} onChange={(e) => setEndsAt(e.target.value)} />
            </div>
          </div>
          <div className="space-y-1">
            <p className="m-0 font-semibold">التطبيقات:</p>
            <div className="flex flex-wrap gap-3">
              {integrations.map((i) => (
                <label key={i.integration_id} className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={selectedInts.includes(i.integration_id)}
                    onChange={(e) =>
                      setSelectedInts((prev) =>
                        e.target.checked
                          ? [...prev, i.integration_id]
                          : prev.filter((id) => id !== i.integration_id),
                      )
                    }
                  />
                  <span>{i.source_name}</span>
                </label>
              ))}
            </div>
          </div>
          <div className="space-y-1">
            <p className="m-0 font-semibold">الأصناف:</p>
            <div className="max-h-32 space-y-1 overflow-y-auto rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] p-2">
              {items.map((it) => (
                <label key={it.id} className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={selectedItems.includes(it.id)}
                    onChange={(e) =>
                      setSelectedItems((prev) =>
                        e.target.checked ? [...prev, it.id] : prev.filter((id) => id !== it.id),
                      )
                    }
                  />
                  <span>{it.canonical_name_ar}</span>
                </label>
              ))}
            </div>
          </div>
          <div className="space-y-1">
            <Label htmlFor="promo-desc">وصف إضافي</Label>
            <Textarea id="promo-desc" rows={2} value={descAr} onChange={(e) => setDescAr(e.target.value)} />
          </div>
          <div className="space-y-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-semibold text-[var(--color-text-primary)]">
                هل يبقى العرض مربحاً؟
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                isLoading={isCheckingGuardrail}
                onClick={() => void handleGuardrailPreview()}
              >
                {!isCheckingGuardrail ? <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" /> : null}
                افحص الربح قبل الحفظ
              </Button>
            </div>
            <p className="m-0 text-[11px] text-[var(--color-text-muted)]">
              بعد الحفظ، افتح «أثر العروض» في صفحة التوقعات لتعرف هل زاد العرض مبيعاتك فعلاً.
            </p>
            {guardrailError ? (
              <p role="alert" className="m-0 text-[11px] font-medium text-[var(--color-status-danger-fg)]">
                {guardrailError}
              </p>
            ) : null}
            {guardrail ? (
              <div className="space-y-1.5 text-[11px]" data-testid="promo-guardrail-result">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge
                    variant={
                      guardrail.guardrail_status === "MARGIN_SAFE"
                        ? "success"
                        : guardrail.guardrail_status === "BLOCKED_NEGATIVE_MARGIN"
                          ? "danger"
                          : "warning"
                    }
                  >
                    {guardrail.guardrail_status === "MARGIN_SAFE"
                      ? "الربح آمن"
                      : guardrail.guardrail_status === "BLOCKED_NEGATIVE_MARGIN"
                        ? "خسارة متوقعة"
                        : "تنقص بيانات التكلفة"}
                  </Badge>
                  <span>{`مربح ${guardrail.safe_count}، خاسر ${guardrail.blocked_count}، يحتاج بيانات ${guardrail.review_required_count}`}</span>
                </div>
                <p className="m-0 text-[var(--color-text-secondary)]">{guardrail.conservative_assumption_ar}</p>
                <div className="flex flex-wrap gap-1.5">
                  {guardrail.partner_capabilities.map((cap) => (
                    <Badge key={cap.integration_id} variant={cap.capability_supported ? "neutral" : "warning"}>
                      {cap.source_name}: {cap.promotions_mode}
                    </Badge>
                  ))}
                </div>
              </div>
            ) : null}
          </div>
        </div>
      </ModalDialog>
    </div>
  );
}

/** The measured result of each offer, for one branch. Not for the cashier. */
function PromoImpact() {
  const { user } = use_auth();
  const client = use_api_client();
  const [selected, setSelected] = useState("");
  const enabled = user?.role === "RESTAURANT_ADMIN" || user?.role === "BRANCH_SUPERVISOR";
  const branches = useQuery({
    queryKey: ["insight-branches", user?.tenant_id, user?.id, user?.role, user?.assigned_branch_ids],
    queryFn: ({ signal }) => client.list_branches({ signal }),
    enabled,
  });
  const active = branches.data?.filter(
    (b) => b.is_active && (user?.role === "RESTAURANT_ADMIN" || user?.assigned_branch_ids?.includes(b.id)),
  ) ?? [];
  const branch = active.find((b) => b.id === selected) ?? active[0];
  if (!enabled || !branch) return null;
  return (
    <div className="space-y-3">
      {active.length > 1 ? (
        <Select aria-label="فرع قياس العرض" wrapperClassName="w-44" className="h-9 text-xs" value={branch.id} onChange={(e) => setSelected(e.target.value)}>
          {active.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
        </Select>
      ) : null}
      <PromoImpactPanel key={branch.id} branchId={branch.id} />
    </div>
  );
}
