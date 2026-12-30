import {
  AlertCircle,
  CheckCircle2,
  FolderPlus,
  History,
  Layers,
  Lock,
  RefreshCw,
  Tag,
  Unlock,
} from "lucide-react";
import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import type {
  BulkApplyPriceResponse,
  MenuItemPartnerPriceDTO,
} from "@/api/catalog_s5_types";
import { use_auth } from "@/features/auth/auth_context";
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
import { use_my_permissions_query } from "@/features/cashier/use_order_ops_queries";
import {
  use_catalog_audit_query,
  use_catalog_s5_mutations,
  use_categories_query,
  use_items_pricing_query,
} from "@/features/catalog/use_catalog_s5_queries";
import {
  SYNC_STATUS_META,
  use_sync_mutations,
} from "@/features/catalog/use_outbound_sync_queries";
import { cn } from "@/lib/cn";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money } from "@/lib/format_money";

const UnitEconomicsPanel = lazy(() =>
  import("@/features/catalog/unit_economics_panel").then((mod) => ({
    default: mod.UnitEconomicsPanel,
  })),
);

/** "1500.000" is stored; people type and read "1500". */
const editable_price = (price: string) => price.replace(/\.000$/, "");

/**
 * **ORDURA S5 — Centralized Catalog Pricing, Categories, Partner Overrides & Availability**
 * - Strictly manages LOCAL desired state (`LOCAL_SAVED` / `UNMAPPED`).
 * - Outbound `Outbox/Retry` and external `Synced` confirmation belong strictly to `S6`.
 */
export function CatalogPricingPage() {
  const { user } = use_auth();
  const canViewUnitEconomics =
    user?.role === "RESTAURANT_ADMIN" || user?.role === "BRANCH_SUPERVISOR";
  const [activeTab, setActiveTab] = useState<"pricing" | "economics">("pricing");
  const categoriesQuery = use_categories_query();
  const pricingQuery = use_items_pricing_query();
  const permsQuery = use_my_permissions_query(undefined);
  const syncMutations = use_sync_mutations();

  const perms = useMemo(
    () =>
      permsQuery.data && !permsQuery.isError
        ? new Set(permsQuery.data.effective_permissions)
        : null,
    [permsQuery.data, permsQuery.isError],
  );
  const canManagePrices = perms?.has("catalog.manage_prices") ?? false;
  const canManageInventory = perms?.has("catalog.manage_inventory") ?? false;
  const canViewAudit =
    (perms?.has("catalog.manage_prices") ?? false) || (perms?.has("permissions.manage") ?? false);

  const items = pricingQuery.data ?? [];
  const categories = categoriesQuery.data ?? [];

  const [selectedItemId, setSelectedItemId] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  // Category modal
  const [catOpen, setCatOpen] = useState(false);
  const [catNameAr, setCatNameAr] = useState("");
  const [catNameEn, setCatNameEn] = useState("");
  const [catSort, setCatSort] = useState("0");

  // Base price & central display metadata form state
  const [basePrice, setBasePrice] = useState("0.000");
  const [currency, setCurrency] = useState("YER");
  const [categoryId, setCategoryId] = useState("");
  const [descAr, setDescAr] = useState("");
  const [imageUrl, setImageUrl] = useState("");
  const [isPopular, setIsPopular] = useState(false);
  const [priceReason, setPriceReason] = useState("");

  // Partner Override modal state
  const [ovTarget, setOvTarget] = useState<MenuItemPartnerPriceDTO | null>(null);
  const [ovPrice, setOvPrice] = useState("");
  const [ovLocked, setOvLocked] = useState(true);
  const [ovAvailable, setOvAvailable] = useState(true);
  const [ovReason, setOvReason] = useState("");

  // Apply to All modal state (Mandatory Preview + Force Override default FALSE!)
  const [bulkOpen, setBulkOpen] = useState(false);
  const [bulkIntegrationIds, setBulkIntegrationIds] = useState<string[]>([]);
  const [forceOverride, setForceOverride] = useState(false);
  const [bulkPreview, setBulkPreview] = useState<BulkApplyPriceResponse | null>(null);

  const mutations = use_catalog_s5_mutations();
  const auditQuery = use_catalog_audit_query(selectedItemId ?? undefined, canViewAudit && Boolean(selectedItemId));

  useEffect(() => {
    if (items.length === 0) {
      setSelectedItemId(null);
      return;
    }
    if (!selectedItemId || !items.some((i) => i.id === selectedItemId)) {
      setSelectedItemId(items[0]!.id);
    }
  }, [items, selectedItemId]);

  const activeItem = items.find((i) => i.id === selectedItemId) ?? null;

  useEffect(() => {
    if (!activeItem) return;
    setBasePrice(editable_price(activeItem.base_price));
    setCurrency(activeItem.currency);
    setCategoryId(activeItem.category_id ?? "");
    setDescAr(activeItem.description_ar ?? "");
    setImageUrl(activeItem.image_url ?? "");
    setIsPopular(Boolean(activeItem.is_popular));
    setPriceReason("");
  }, [activeItem?.id, activeItem?.catalog_version]);

  const handleCreateCategory = async () => {
    if (!catNameAr.trim()) return;
    setBanner(null);
    try {
      await mutations.createCategory.mutateAsync({
        name_ar: catNameAr.trim(),
        ...(catNameEn.trim() ? { name_en: catNameEn.trim() } : {}),
        sort_order: Number.parseInt(catSort, 10) || 0,
      });
      setCatOpen(false);
      setCatNameAr("");
      setCatNameEn("");
      setCatSort("0");
      setBanner({ tone: "success", text: "تم إنشاء القسم بنجاح." });
    } catch {
      setBanner({ tone: "error", text: "تعذّر إنشاء القسم (ربما الاسم مكرر)." });
    }
  };

  const handleSaveBasePrice = async () => {
    if (!activeItem || !canManagePrices) return;
    setBanner(null);
    try {
      await mutations.updatePricing.mutateAsync({
        id: activeItem.id,
        payload: {
          base_price: basePrice.trim(),
          currency: currency.trim().toUpperCase(),
          description_ar: descAr.trim() || null,
          category_id: categoryId || null,
          image_url: imageUrl.trim() || null,
          is_popular: isPopular,
          ...(priceReason.trim() ? { reason: priceReason.trim() } : {}),
        },
      });
      setBanner({
        tone: "success",
        text: "تم حفظ السعر الأساسي وإدراجه في طابور المزامنة التلقائية مع التطبيقات.",
      });
    } catch {
      setBanner({ tone: "error", text: "تحقق من صحة السعر العشري (3 خانات كحد أقصى) ورمز العملة." });
    }
  };

  const handleToggleAvailability = async (nextAvailable: boolean) => {
    if (!activeItem || !canManageInventory) return;
    setBanner(null);
    try {
      await mutations.toggleAvailability.mutateAsync({
        id: activeItem.id,
        isAvailable: nextAvailable,
        reason: nextAvailable ? "إعادة توفر الصنف" : "نفاد مؤقت من المطبخ",
      });
      setBanner({
        tone: "success",
        text: nextAvailable ? "تمت إعادة الصنف إلى متاح." : "تم إيقاف الصنف مؤقتاً (نافد) دون أرشفته.",
      });
    } catch {
      setBanner({ tone: "error", text: "تعذّر تحديث توفر الصنف." });
    }
  };

  const handleSavePartnerOverride = async () => {
    if (!activeItem || !ovTarget || !canManagePrices) return;
    setBanner(null);
    try {
      await mutations.upsertPartnerPrice.mutateAsync({
        itemId: activeItem.id,
        integrationId: ovTarget.integration_id,
        payload: {
          override_price: ovPrice.trim() ? ovPrice.trim() : null,
          currency: currency.trim().toUpperCase(),
          is_override_locked: ovLocked,
          is_available: ovAvailable,
          ...(ovReason.trim() ? { reason: ovReason.trim() } : {}),
        },
      });
      setOvTarget(null);
      setBanner({
        tone: "success",
        text: `تم حفظ السعر المخصص لـ ${ovTarget.source_name} محلياً.`,
      });
    } catch {
      setBanner({ tone: "error", text: "تعذّر حفظ السعر المخصص للشريك." });
    }
  };

  const openBulkApply = () => {
    if (!activeItem) return;
    setBulkIntegrationIds(activeItem.partner_prices.map((p) => p.integration_id));
    setForceOverride(false); // STRICTLY OFF BY DEFAULT
    setBulkPreview(null);
    setBulkOpen(true);
  };

  const runBulkPreview = async (nextForce: boolean) => {
    if (!activeItem || bulkIntegrationIds.length === 0) return;
    const res = await mutations.previewBulkApply.mutateAsync({
      id: activeItem.id,
      payload: { integration_ids: bulkIntegrationIds, force_override: nextForce },
    });
    setBulkPreview(res);
  };

  const runBulkExecute = async () => {
    if (!activeItem || !bulkPreview) return;
    setBanner(null);
    try {
      const res = await mutations.executeBulkApply.mutateAsync({
        id: activeItem.id,
        payload: {
          integration_ids: bulkIntegrationIds,
          force_override: forceOverride,
          reason: forceOverride ? "تطبيق جماعي مع Force Override" : "تطبيق جماعي دون فرض",
        },
      });
      setBulkOpen(false);
      setBanner({
        tone: "success",
        text: `تم التطبيق محلياً: طُبّق على ${res.applied_count}، تخطّى مخصّص محمي ${res.skipped_locked_count}، غير مربوط ${res.skipped_unmapped_count}.`,
      });
    } catch {
      setBanner({ tone: "error", text: "تعذّر تنفيذ التطبيق الجماعي للأسعار." });
    }
  };

  return (
    <div className="mx-auto w-full max-w-[var(--comp-layout-max-width)] space-y-4 p-4 sm:p-5">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="m-0 flex items-center gap-2 text-xl font-bold text-[var(--color-text-primary)]">
            <Tag className="h-5 w-5 text-[var(--color-text-brand)]" aria-hidden="true" />
            الأسعار المركزية والأقسام والتوفر
          </h1>
          <p className="m-0 text-xs text-[var(--color-text-secondary)]">
            حالة المزامنة الصادرة تُدار عبر المزامنة التلقائية مع التطبيقات — لا تُعرض «متزامن (مؤكد)» إلا بعد
            استلام تأكيد فعلي من الشريك.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canManagePrices ? (
            <Button type="button" variant="outline" size="sm" onClick={() => setCatOpen(true)}>
              <FolderPlus className="h-4 w-4" aria-hidden="true" />
              إضافة قسم
            </Button>
          ) : null}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            isLoading={pricingQuery.isFetching}
            onClick={() => {
              void pricingQuery.refetch();
              void categoriesQuery.refetch();
            }}
          >
            {!pricingQuery.isFetching ? <RefreshCw className="h-4 w-4" aria-hidden="true" /> : null}
            تحديث
          </Button>
        </div>
      </header>

      {canViewUnitEconomics ? (
        <div
          role="tablist"
          aria-label="أقسام الأسعار واقتصاديات الوحدة"
          className="flex flex-wrap gap-1.5 rounded-lg border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] p-1 w-fit"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "pricing"}
            onClick={() => setActiveTab("pricing")}
            className={cn(
              "rounded-md px-3 py-1.5 text-xs font-semibold transition-colors cursor-pointer",
              activeTab === "pricing"
                ? "bg-[var(--color-bg-surface)] text-[var(--color-text-brand)] shadow-sm"
                : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]",
            )}
          >
            الأسعار والتوفر
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "economics"}
            onClick={() => setActiveTab("economics")}
            className={cn(
              "rounded-md px-3 py-1.5 text-xs font-semibold transition-colors cursor-pointer",
              activeTab === "economics"
                ? "bg-[var(--color-bg-surface)] text-[var(--color-text-brand)] shadow-sm"
                : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]",
            )}
          >
            اقتصاديات الوحدة والهوامش
          </button>
        </div>
      ) : null}

      {activeTab === "economics" && canViewUnitEconomics ? (
        <Suspense
          fallback={
            <div className="space-y-3" aria-busy="true">
              <Skeleton className="h-24 w-full" />
              <Skeleton className="h-44 w-full" />
            </div>
          }
        >
          <UnitEconomicsPanel
            items={items}
            categories={categories}
            onReviewPriceOverride={(menuItemId) => {
              setSelectedItemId(menuItemId);
              setActiveTab("pricing");
            }}
          />
        </Suspense>
      ) : (
      <>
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
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          ) : (
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          )}
          <span>{banner.text}</span>
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_30rem]">
        {/* Items list */}
        <section className="overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)]">
          {pricingQuery.isPending ? (
            <div className="space-y-2 p-4">
              {Array.from({ length: 4 }).map((_, i) => (
                <Skeleton key={i} className="h-12 w-full" />
              ))}
            </div>
          ) : pricingQuery.isError ? (
            <div className="p-6">
              <ErrorState
                title="تعذّر تحميل أسعار الأصناف"
                description="أعد المحاولة لجلب البيانات."
                onRetry={() => void pricingQuery.refetch()}
              />
            </div>
          ) : items.length === 0 ? (
            <div className="p-6">
              <EmptyState
                icon={<Layers className="h-6 w-6" aria-hidden="true" />}
                title="لا توجد أصناف في الكتالوج"
                description="أضف أصنافاً من صفحة الكتالوج الموحد لإدارة أسعارها."
              />
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-start text-xs">
                <thead>
                  <tr className="border-b border-[var(--color-border-default)] bg-[var(--color-bg-subtle)] text-[var(--color-text-secondary)]">
                    <th className="px-3 py-2.5 text-start">الصنف / SKU</th>
                    <th className="px-3 py-2.5 text-start">القسم</th>
                    <th className="px-3 py-2.5 text-end">السعر الأساسي</th>
                    <th className="px-3 py-2.5 text-start">التوفر التشغيلي</th>
                    <th className="px-3 py-2.5 text-start">حالة الأرشفة</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--color-border-subtle)]">
                  {items.map((it) => (
                    <tr
                      key={it.id}
                      onClick={() => setSelectedItemId(it.id)}
                      className={cn(
                        "cursor-pointer transition-colors",
                        it.id === selectedItemId
                          ? "bg-[var(--color-bg-brand-subtle)]"
                          : "hover:bg-[var(--color-bg-canvas)]",
                      )}
                    >
                      <td className="px-3 py-2.5">
                        <p className="m-0 font-semibold text-[var(--color-text-primary)]">
                          {it.canonical_name_ar}
                        </p>
                        <p className="ltr-isolate m-0 font-mono text-[11px] text-[var(--color-text-muted)]">
                          {it.internal_sku}
                        </p>
                      </td>
                      <td className="px-3 py-2.5">{it.category ?? "—"}</td>
                      <td className="px-3 py-2.5 text-end font-bold tabular-nums whitespace-nowrap">
                        {format_money(it.base_price, { currency: it.currency })}
                      </td>
                      <td className="px-3 py-2.5">
                        <Badge variant={it.is_available ? "success" : "danger"} dot>
                          {it.is_available ? "متاح" : "نافد مؤقتاً"}
                        </Badge>
                      </td>
                      <td className="px-3 py-2.5">
                        <Badge variant={it.is_active ? "neutral" : "warning"}>
                          {it.is_active ? "نشط" : "مؤرشف"}
                        </Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* Active Item Pricing, Partner Overrides & Audit */}
        <aside className="space-y-3 rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 text-xs">
          {!activeItem ? (
            <p className="m-0 text-[var(--color-text-muted)]">اختر صنفاً لعرض التسعير وتخصيص الشركاء.</p>
          ) : (
            <>
              <div className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--color-border-subtle)] pb-2.5">
                <div>
                  <h2 className="m-0 text-sm font-bold">{activeItem.canonical_name_ar}</h2>
                  <p className="ltr-isolate m-0 font-mono text-[11px] text-[var(--color-text-muted)]">
                    {activeItem.internal_sku}
                  </p>
                </div>
                {canManageInventory ? (
                  <Button
                    type="button"
                    size="sm"
                    variant={activeItem.is_available ? "destructive" : "primary"}
                    isLoading={mutations.toggleAvailability.isPending}
                    onClick={() => void handleToggleAvailability(!activeItem.is_available)}
                  >
                    {activeItem.is_available ? "إيقاف (نفاد)" : "إعادة التوفر"}
                  </Button>
                ) : null}
              </div>

              {/* Base Price Editor */}
              <div className="space-y-2.5">
                <p className="m-0 font-bold">السعر الأساسي</p>
                <div className="grid grid-cols-2 gap-2">
                  <div className="space-y-1">
                    <Label htmlFor="s5-base-price">السعر</Label>
                    <Input
                      id="s5-base-price"
                      dir="ltr"
                      disabled={!canManagePrices}
                      value={basePrice}
                      onChange={(e) => setBasePrice(e.target.value)}
                      className="font-mono text-left"
                    />
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="s5-currency">العملة</Label>
                    <Input
                      id="s5-currency"
                      dir="ltr"
                      maxLength={3}
                      disabled={!canManagePrices}
                      value={currency}
                      onChange={(e) => setCurrency(e.target.value.toUpperCase())}
                      className="font-mono text-left"
                    />
                  </div>
                </div>
                <div className="space-y-1">
                  <Label htmlFor="s5-cat">القسم المنظّم</Label>
                  <Select
                    id="s5-cat"
                    disabled={!canManagePrices}
                    value={categoryId}
                    onChange={(e) => setCategoryId(e.target.value)}
                  >
                    <option value="">بدون قسم منظم</option>
                    {categories.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name_ar}
                      </option>
                    ))}
                  </Select>
                </div>
                <div className="space-y-1">
                  <Label htmlFor="s5-desc">الوصف</Label>
                  <Textarea
                    id="s5-desc"
                    rows={2}
                    disabled={!canManagePrices}
                    value={descAr}
                    onChange={(e) => setDescAr(e.target.value)}
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="s5-image-url">رابط صورة الصنف</Label>
                  <Input
                    id="s5-image-url"
                    dir="ltr"
                    disabled={!canManagePrices}
                    value={imageUrl}
                    placeholder="/images/yemeni_mandi.jpg"
                    onChange={(e) => setImageUrl(e.target.value)}
                    className="font-mono text-left text-[11px]"
                  />
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] px-2.5 py-2">
                  <label className="inline-flex cursor-pointer items-center gap-2 text-[11px] font-medium">
                    <input
                      type="checkbox"
                      disabled={!canManagePrices}
                      checked={isPopular}
                      onChange={(e) => setIsPopular(e.target.checked)}
                    />
                    <span>ضمن الأكثر طلباً</span>
                  </label>
                  <span className="text-[11px] text-[var(--color-text-muted)]">
                    الإضافات: {activeItem.modifiers?.length ?? 0}
                  </span>
                </div>
                {canManagePrices ? (
                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      variant="primary"
                      size="sm"
                      isLoading={mutations.updatePricing.isPending}
                      onClick={() => void handleSaveBasePrice()}
                    >
                      حفظ السعر الأساسي
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={openBulkApply}
                    >
                      تطبيق على الجميع (Apply to All)
                    </Button>
                  </div>
                ) : null}
              </div>

              {/* Partner Overrides */}
              <div className="space-y-2 border-t border-[var(--color-border-subtle)] pt-3">
                <p className="m-0 font-bold">الأسعار المخصصة للشركاء (Partner Override)</p>
                {activeItem.partner_prices.length === 0 ? (
                  <p className="m-0 text-[var(--color-text-muted)]">لا توجد قنوات شركاء مفعلة.</p>
                ) : (
                  <div className="space-y-2">
                    {activeItem.partner_prices.map((pp) => (
                      <div
                        key={pp.integration_id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] p-2.5"
                      >
                        <div className="space-y-0.5">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-semibold">{pp.source_name}</span>
                            <Badge variant={pp.is_mapped ? "info" : "warning"}>
                              {pp.is_mapped ? "مربوط" : "غير مربوط"}
                            </Badge>
                            {pp.is_override_locked ? (
                              <Badge variant="orange">
                                <Lock className="h-3 w-3" aria-hidden="true" />
                                محمي
                              </Badge>
                            ) : null}
                          </div>
                          <p className="m-0 tabular-nums text-[11px] text-[var(--color-text-muted)]">
                            الفعلي: {format_money(pp.effective_price, { currency: pp.currency })} ·{" "}
                            <Badge variant={(SYNC_STATUS_META[pp.sync_status]?.variant ?? "neutral") as never}>
                              {SYNC_STATUS_META[pp.sync_status]?.labelAr ?? pp.sync_status}
                            </Badge>
                            {pp.partner_confirmed_version ? ` · مؤكد v${pp.partner_confirmed_version}` : ""}
                          </p>
                          {pp.last_synced_at ? (
                            <p className="m-0 text-[11px] text-[var(--color-status-success-fg)]">
                              آخر نجاح: {format_datetime_ar(pp.last_synced_at)}
                            </p>
                          ) : null}
                          {pp.last_error_message && pp.sync_status !== "SYNCED" ? (
                            <p className="m-0 text-[11px] text-[var(--color-status-danger-fg)]">
                              {pp.last_error_message}
                            </p>
                          ) : null}
                        </div>
                        <div className="flex items-center gap-1.5">
                          {canManagePrices && pp.is_mapped ? (
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              isLoading={syncMutations.resyncItem.isPending}
                              onClick={() => {
                                setBanner(null);
                                void syncMutations.resyncItem
                                  .mutateAsync({
                                    menuItemId: activeItem.id,
                                    integrationIds: [pp.integration_id],
                                  })
                                  .then(() =>
                                    setBanner({
                                      tone: "success",
                                      text: `أُدرج تحديث مزامنة يدوي للشريك ${pp.source_name}.`,
                                    }),
                                  )
                                  .catch(() =>
                                    setBanner({
                                      tone: "error",
                                      text: "تعذّر إدراج طلب إعادة المزامنة.",
                                    }),
                                  );
                              }}
                            >
                              مزامنة
                            </Button>
                          ) : null}
                          {canManagePrices ? (
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              onClick={() => {
                                setOvTarget(pp);
                                setOvPrice(editable_price(pp.override_price ?? activeItem.base_price));
                                setOvLocked(pp.is_override_locked || pp.override_price !== null);
                                setOvAvailable(pp.is_available);
                                setOvReason("");
                              }}
                            >
                              تخصيص
                            </Button>
                          ) : null}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Audit Trail */}
              {canViewAudit ? (
                <div className="space-y-2 border-t border-[var(--color-border-subtle)] pt-3">
                  <p className="m-0 flex items-center gap-1.5 font-bold">
                    <History className="h-3.5 w-3.5 text-[var(--color-text-brand)]" aria-hidden="true" />
                    سجل تدقيق الصنف
                  </p>
                  {(auditQuery.data ?? []).length === 0 ? (
                    <p className="m-0 text-[var(--color-text-muted)]">لا توجد تغييرات مسجّلة بعد.</p>
                  ) : (
                    <ol className="m-0 list-none space-y-1.5 p-0">
                      {(auditQuery.data ?? []).slice(0, 6).map((ev) => (
                        <li key={ev.id} className="border-s-2 border-[var(--color-border-brand)] ps-2">
                          <div className="flex justify-between gap-2 font-medium">
                            <span>{ev.action}</span>
                            {ev.force_override ? (
                              <Badge variant="danger">Force</Badge>
                            ) : null}
                          </div>
                          <p className="m-0 text-[11px] text-[var(--color-text-muted)]">
                            {format_datetime_ar(ev.occurred_at)}
                            {ev.reason ? ` · ${ev.reason}` : ""}
                          </p>
                        </li>
                      ))}
                    </ol>
                  )}
                </div>
              ) : null}
            </>
          )}
        </aside>
      </div>

      {/* Add Category Modal */}
      <ModalDialog
        open={catOpen}
        onOpenChange={setCatOpen}
        title="إضافة قسم جديد"
        description="أنشئ قسماً منظماً لتجميع الأصناف مع الحفاظ على التوافق الخلفي."
        footer={
          <>
            <Button type="button" variant="outline" size="sm" onClick={() => setCatOpen(false)}>إلغاء</Button>
            <Button type="button" variant="primary" size="sm" isLoading={mutations.createCategory.isPending} onClick={() => void handleCreateCategory()}>حفظ القسم</Button>
          </>
        }
      >
        <div className="space-y-3 text-xs">
          <div className="space-y-1">
            <Label htmlFor="cat-ar">اسم القسم (عربي)</Label>
            <Input id="cat-ar" value={catNameAr} onChange={(e) => setCatNameAr(e.target.value)} />
          </div>
          <div className="space-y-1">
            <Label htmlFor="cat-en">الاسم الإنجليزي (اختياري)</Label>
            <Input id="cat-en" dir="ltr" value={catNameEn} onChange={(e) => setCatNameEn(e.target.value)} />
          </div>
          <div className="space-y-1">
            <Label htmlFor="cat-sort">الترتيب</Label>
            <Input id="cat-sort" dir="ltr" type="number" min={0} value={catSort} onChange={(e) => setCatSort(e.target.value)} />
          </div>
        </div>
      </ModalDialog>

      {/* Partner Override Modal */}
      <ModalDialog
        open={Boolean(ovTarget)}
        onOpenChange={(o) => !o && setOvTarget(null)}
        title={`سعر مخصص — ${ovTarget?.source_name ?? ""}`}
        description="حدّد سعراً مخصصاً لهذا الشريك وحالة الحماية من الكتابة الجماعية."
        footer={
          <>
            <Button type="button" variant="outline" size="sm" onClick={() => setOvTarget(null)}>إلغاء</Button>
            <Button type="button" variant="primary" size="sm" isLoading={mutations.upsertPartnerPrice.isPending} onClick={() => void handleSavePartnerOverride()}>حفظ التخصيص</Button>
          </>
        }
      >
        <div className="space-y-3 text-xs">
          <div className="space-y-1">
            <Label htmlFor="ov-price">السعر المخصص</Label>
            <Input id="ov-price" dir="ltr" value={ovPrice} onChange={(e) => setOvPrice(e.target.value)} className="font-mono text-left" />
          </div>
          <label className="flex items-center gap-2 cursor-pointer">
            <input type="checkbox" checked={ovLocked} onChange={(e) => setOvLocked(e.target.checked)} />
            <span>حماية السعر المخصص من الكتابة الجماعية (is_override_locked)</span>
          </label>
          <label className="flex items-center gap-2 cursor-pointer">
            <input type="checkbox" checked={ovAvailable} onChange={(e) => setOvAvailable(e.target.checked)} />
            <span>متاح لدى هذا الشريك</span>
          </label>
          <div className="space-y-1">
            <Label htmlFor="ov-reason">ملاحظة / سبب</Label>
            <Input id="ov-reason" value={ovReason} onChange={(e) => setOvReason(e.target.value)} />
          </div>
        </div>
      </ModalDialog>

      {/* Apply to All Modal (Mandatory Preview + Force Override OFF by default) */}
      <ModalDialog
        open={bulkOpen}
        onOpenChange={setBulkOpen}
        title="تطبيق السعر الأساسي على الشركاء (Apply to All)"
        description="لا تُستبدل الأسعار المخصصة المحمية إلا عند تفعيل خيار Force Override صراحةً."
        maxWidthClassName="max-w-xl"
        footer={
          <>
            <Button type="button" variant="outline" size="sm" onClick={() => setBulkOpen(false)}>إلغاء</Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              isLoading={mutations.previewBulkApply.isPending}
              onClick={() => void runBulkPreview(forceOverride)}
            >
              معاينة التغييرات
            </Button>
            <Button
              type="button"
              variant={forceOverride ? "destructive" : "primary"}
              size="sm"
              disabled={!bulkPreview}
              isLoading={mutations.executeBulkApply.isPending}
              onClick={() => void runBulkExecute()}
            >
              تأكيد التطبيق المحلي
            </Button>
          </>
        }
      >
        <div className="space-y-3 text-xs">
          <div className="space-y-1.5">
            <p className="m-0 font-semibold">الشركاء المستهدفون:</p>
            {(activeItem?.partner_prices ?? []).map((p) => (
              <label key={p.integration_id} className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={bulkIntegrationIds.includes(p.integration_id)}
                  onChange={(e) => {
                    setBulkPreview(null);
                    setBulkIntegrationIds((prev) =>
                      e.target.checked
                        ? [...prev, p.integration_id]
                        : prev.filter((id) => id !== p.integration_id),
                    );
                  }}
                />
                <span>{p.source_name}</span>
                {!p.is_mapped ? <Badge variant="warning">غير مربوط</Badge> : null}
                {p.is_override_locked ? <Badge variant="orange">سعر مخصص محمي</Badge> : null}
              </label>
            ))}
          </div>

          <label className="flex items-start gap-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-2.5 cursor-pointer">
            <input
              type="checkbox"
              checked={forceOverride}
              onChange={(e) => {
                const next = e.target.checked;
                setForceOverride(next);
                setBulkPreview(null);
              }}
            />
            <span className="text-[var(--color-status-danger-fg)] font-semibold">
              {forceOverride ? (
                <Unlock className="me-1 inline h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <Lock className="me-1 inline h-3.5 w-3.5" aria-hidden="true" />
              )}
              Force Override — فرض السعر الأساسي حتى على الأسعار المخصصة المحمية (معطّل افتراضياً)
            </span>
          </label>

          {bulkPreview ? (
            <div className="space-y-1.5 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-brand)] bg-[var(--color-bg-brand-subtle)] p-2.5">
              <p className="m-0 font-bold">
                نتيجة المعاينة: سيُطبّق ({bulkPreview.applied_count}) · تخطّي مخصّص محمي (
                {bulkPreview.skipped_locked_count}) · غير مربوط ({bulkPreview.skipped_unmapped_count})
              </p>
              {bulkPreview.targets.map((t) => (
                <div key={t.integration_id} className="flex items-center justify-between gap-2 border-t border-[var(--color-border-subtle)] pt-1">
                  <span className="font-medium">{t.source_name}</span>
                  <span>{t.message_ar}</span>
                </div>
              ))}
            </div>
          ) : null}
        </div>
      </ModalDialog>
      </>
      )}
    </div>
  );
}
