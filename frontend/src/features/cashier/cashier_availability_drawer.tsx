import {
  AlertCircle,
  CheckCircle2,
  PackageX,
  RefreshCw,
  RotateCcw,
  Search,
} from "lucide-react";
import { useMemo, useState } from "react";
import type { MenuItemPartnerPriceDTO } from "@/api/catalog_s5_types";
import type { PartnerSyncStateDTO } from "@/api/outbound_sync_types";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { DishPhoto } from "@/components/brand/dish_photo";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ModalDialog } from "@/components/ui/modal_dialog";
import { Skeleton } from "@/components/ui/skeleton";
import {
  use_catalog_s5_mutations,
  use_items_pricing_query,
} from "@/features/catalog/use_catalog_s5_queries";
import {
  SYNC_STATUS_META,
  use_sync_mutations,
  use_sync_states_query,
} from "@/features/catalog/use_outbound_sync_queries";
import { cn } from "@/lib/cn";
import { format_money } from "@/lib/format_money";

export interface CashierAvailabilityDrawerProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
}

function normalize_search(value: string | null | undefined): string {
  return (value ?? "")
    .trim()
    .toLowerCase()
    .replace(/[ـً-ٟ]/g, "")
    .replace(/[أإآ]/g, "ا")
    .replace(/ى/g, "ي");
}

function resolve_partner_sync(
  itemId: string,
  partner: MenuItemPartnerPriceDTO,
  statesMap: ReadonlyMap<string, PartnerSyncStateDTO>,
) {
  const latest =
    statesMap.get(`${itemId}:${partner.integration_id}`) ?? null;
  const status = !partner.is_mapped
    ? "UNMAPPED"
    : latest && latest.local_version >= (partner.partner_confirmed_version ?? 0)
      ? latest.sync_status
      : partner.sync_status;
  const errorMessage = latest?.last_error_message ?? partner.last_error_message ?? null;
  const meta = SYNC_STATUS_META[status] ?? {
    labelAr: status,
    variant: "neutral" as const,
  };
  return { status, meta, errorMessage };
}

/**
 * Quick Out-of-Stock / Availability toggle modal directly inside `/cashier`.
 *
 * Security & Sync guarantees:
 * - Only opened/rendered for users holding Backend-verified `catalog.manage_inventory`.
 * - Fetches live catalog & outbound sync states ONLY while open (zero idle polling).
 * - Shows per-partner sync confirmation badges (`SYNCED`, `PENDING`, `RETRYING`, `FAILED`, `UNMAPPED`)
 *   and allows manual resync ONLY when a mapped partner is `FAILED` or `RETRYING`.
 * - Never touches prices, promotions, or archived items (`!is_active`).
 */
export function CashierAvailabilityDrawer({
  open,
  onOpenChange,
}: CashierAvailabilityDrawerProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const [unavailableOnly, setUnavailableOnly] = useState(false);
  const [pendingItemId, setPendingItemId] = useState<string | null>(null);
  const [resyncingItemId, setResyncingItemId] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  const pricingQuery = use_items_pricing_query(open);
  const syncStatesQuery = use_sync_states_query(undefined, open);
  const catalogMutations = use_catalog_s5_mutations();
  const syncMutations = use_sync_mutations();

  const statesMap = useMemo(() => {
    const map = new Map<string, PartnerSyncStateDTO>();
    for (const s of syncStatesQuery.data ?? []) {
      if (s.entity_type === "PROMOTION" || s.entity_type === "ORDER_STATUS") continue;
      const key = `${s.entity_id}:${s.integration_id}`;
      const prev = map.get(key);
      if (!prev || s.local_version > prev.local_version) {
        map.set(key, s);
      }
    }
    return map;
  }, [syncStatesQuery.data]);

  const activeItems = useMemo(
    () => (pricingQuery.data ?? []).filter((item) => item.is_active),
    [pricingQuery.data],
  );

  const availableCount = useMemo(
    () => activeItems.filter((item) => item.is_available).length,
    [activeItems],
  );
  const unavailableCount = activeItems.length - availableCount;

  const filteredItems = useMemo(() => {
    const q = normalize_search(searchQuery);
    return activeItems.filter((item) => {
      if (unavailableOnly && item.is_available) return false;
      if (!q) return true;
      return (
        normalize_search(item.canonical_name_ar).includes(q) ||
        normalize_search(item.internal_sku).includes(q) ||
        normalize_search(item.category).includes(q)
      );
    });
  }, [activeItems, searchQuery, unavailableOnly]);

  const handleToggle = async (itemId: string, itemName: string, nextAvailable: boolean) => {
    if (pendingItemId !== null) return;
    setPendingItemId(itemId);
    setBanner(null);
    try {
      await catalogMutations.toggleAvailability.mutateAsync({
        id: itemId,
        isAvailable: nextAvailable,
        reason: nextAvailable ? "إعادة توفر الصنف من الكاشير" : "نفاد مؤقت من الكاشير",
      });
      void syncStatesQuery.refetch();
      setBanner({
        tone: "success",
        text: nextAvailable
          ? `تمت إعادة «${itemName}» إلى متاح وجارٍ إبلاغ تطبيقات التوصيل.`
          : `تم إيقاف «${itemName}» مؤقتاً (نافد) وجارٍ إبلاغ تطبيقات التوصيل.`,
      });
    } catch {
      setBanner({
        tone: "error",
        text: `تعذّر تحديث توفر «${itemName}». تحقق من الصلاحية أو الاتصال بالخادم.`,
      });
    } finally {
      setPendingItemId(null);
    }
  };

  const handleResync = async (itemId: string, itemName: string, integrationIds: readonly string[]) => {
    if (resyncingItemId !== null) return;
    setResyncingItemId(itemId);
    setBanner(null);
    try {
      const res = await syncMutations.resyncItem.mutateAsync({
        menuItemId: itemId,
        integrationIds,
      });
      void syncStatesQuery.refetch();
      setBanner({
        tone: "success",
        text: `أُعيد إرسال «${itemName}» للمزامنة (${res.enqueued_count} قناة).`,
      });
    } catch {
      setBanner({
        tone: "error",
        text: `تعذّرت إعادة مزامنة «${itemName}» مع الشركاء.`,
      });
    } finally {
      setResyncingItemId(null);
    }
  };

  return (
    <ModalDialog
      open={open}
      onOpenChange={onOpenChange}
      title="إدارة التوفر السريع للأصناف"
      description="أوقف الصنف النافد مؤقتاً أو أعد تفعيله مباشرةً من الكاشير مع متابعة تأكيد المزامنة لكل شركة توصيل."
      headerIcon={<PackageX className="h-5 w-5" aria-hidden="true" />}
      maxWidthClassName="max-w-3xl"
      footer={
        <div className="flex w-full flex-wrap items-center justify-between gap-2 text-xs text-[var(--color-text-secondary)]">
          <span>
            الأصناف النشطة: <strong>{activeItems.length}</strong>، متاح:{" "}
            <strong className="text-[var(--color-status-success-fg)]">{availableCount}</strong>، نافد:{" "}
            <strong className="text-[var(--color-status-danger-fg)]">{unavailableCount}</strong>
          </span>
          <Button type="button" variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            إغلاق
          </Button>
        </div>
      }
    >
      <div className="space-y-3 p-4 sm:p-5">
        {/* Controls */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[14rem] flex-1">
            <Search
              className="pointer-events-none absolute top-1/2 start-3 h-4 w-4 -translate-y-1/2 text-[var(--color-text-muted)]"
              aria-hidden="true"
            />
            <Input
              type="search"
              aria-label="البحث عن صنف"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="ابحث باسم الصنف أو الرمز أو القسم..."
              className="h-10 ps-9 text-xs"
            />
          </div>
          <Button
            type="button"
            variant={unavailableOnly ? "primary" : "outline"}
            size="sm"
            aria-pressed={unavailableOnly}
            onClick={() => setUnavailableOnly((prev) => !prev)}
          >
            نافد فقط ({unavailableCount})
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label="تحديث قائمة التوفر وحالة المزامنة"
            isLoading={pricingQuery.isFetching || syncStatesQuery.isFetching}
            onClick={() => {
              void pricingQuery.refetch();
              void syncStatesQuery.refetch();
            }}
          >
            {!pricingQuery.isFetching && !syncStatesQuery.isFetching ? (
              <RefreshCw className="h-4 w-4" aria-hidden="true" />
            ) : null}
            تحديث
          </Button>
        </div>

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

        {/* Items list */}
        <div className="max-h-[55dvh] space-y-2.5 overflow-y-auto pe-1">
          {pricingQuery.isPending ? (
            <div className="space-y-2">
              <Skeleton className="h-16 w-full" />
              <Skeleton className="h-16 w-full" />
              <Skeleton className="h-16 w-full" />
            </div>
          ) : pricingQuery.isError ? (
            <ErrorState
              title="تعذّر تحميل أصناف القائمة"
              description="تحقق من صلاحية إدارة التوفر أو أعد المحاولة."
              onRetry={() => void pricingQuery.refetch()}
            />
          ) : filteredItems.length === 0 ? (
            <EmptyState
              icon={<PackageX className="h-6 w-6" aria-hidden="true" />}
              title={unavailableOnly ? "لا توجد أصناف نافدة حالياً" : "لا توجد أصناف مطابقة"}
              description={
                unavailableOnly
                  ? "جميع الأصناف النشطة متاحة حالياً في القائمة."
                  : "جرّب تعديل نص البحث أو إزالة الفلتر."
              }
            />
          ) : (
            filteredItems.map((item) => {
              const isBusy = pendingItemId === item.id;
              const isResyncing = resyncingItemId === item.id;
              const partnerInfos = item.partner_prices.map((partner) => ({
                partner,
                resolved: resolve_partner_sync(item.id, partner, statesMap),
              }));
              const retryableIntegrationIds = partnerInfos
                .filter(
                  (p) =>
                    p.partner.is_mapped &&
                    (p.resolved.status === "FAILED" || p.resolved.status === "RETRYING"),
                )
                .map((p) => p.partner.integration_id);

              return (
                <article
                  key={item.id}
                  data-testid={`cashier-stock-item-${item.internal_sku}`}
                  className={cn(
                    "space-y-2 rounded-[var(--comp-card-radius)] border p-3 text-xs transition-colors",
                    item.is_available
                      ? "border-[var(--color-border-default)] bg-[var(--color-bg-surface)]"
                      : "border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)]/40",
                  )}
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <DishPhoto name={item.canonical_name_ar} imageUrl={item.image_url} />
                    <div className="min-w-0 flex-1 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="m-0 text-sm font-bold text-[var(--color-text-primary)]">
                          {item.canonical_name_ar}
                        </h3>
                        <Badge variant={item.is_available ? "success" : "danger"} dot>
                          {item.is_available ? "متاح" : "نافد مؤقتاً"}
                        </Badge>
                      </div>
                      <p className="m-0 text-[11px] text-[var(--color-text-muted)]">
                        {item.category ? `${item.category}، ` : ""}
                        <span className="ltr-isolate font-mono">{item.internal_sku}</span>
                        {"، "}
                        <span className="tabular-nums font-semibold">
                          {format_money(item.base_price, { currency: item.currency })}
                        </span>
                      </p>
                    </div>

                    <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                      {retryableIntegrationIds.length > 0 ? (
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={isBusy || isResyncing}
                          isLoading={isResyncing}
                          onClick={() =>
                            void handleResync(
                              item.id,
                              item.canonical_name_ar,
                              retryableIntegrationIds,
                            )
                          }
                        >
                          {!isResyncing ? <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" /> : null}
                          إعادة مزامنة
                        </Button>
                      ) : null}
                      <Button
                        type="button"
                        size="sm"
                        variant={item.is_available ? "outline" : "primary"}
                        disabled={isBusy || (pendingItemId !== null && pendingItemId !== item.id)}
                        isLoading={isBusy}
                        onClick={() =>
                          void handleToggle(item.id, item.canonical_name_ar, !item.is_available)
                        }
                      >
                        {item.is_available ? "إيقاف (نفاد)" : "إعادة التوفر"}
                      </Button>
                    </div>
                  </div>

                  {/* Per-partner outbound sync confirmation strip */}
                  {partnerInfos.length > 0 ? (
                    <div className="flex flex-wrap items-center gap-2 border-t border-[var(--color-border-subtle)] pt-2">
                      <span className="text-[11px] font-medium text-[var(--color-text-secondary)]">
                        حالة المزامنة لدى الشركاء:
                      </span>
                      {partnerInfos.map(({ partner, resolved }) => (
                        <span
                          key={partner.integration_id}
                          title={resolved.errorMessage ?? undefined}
                          className="inline-flex items-center gap-1.5 text-[11px]"
                        >
                          <span className="font-semibold text-[var(--color-text-primary)]">
                            {partner.source_name}:
                          </span>
                          <Badge variant={resolved.meta.variant} dot>
                            {resolved.meta.labelAr}
                          </Badge>
                        </span>
                      ))}
                    </div>
                  ) : null}
                </article>
              );
            })
          )}
        </div>
      </div>
    </ModalDialog>
  );
}
