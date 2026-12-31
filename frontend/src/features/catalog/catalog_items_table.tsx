import { count_ar, ITEM_FORMS } from "@/lib/plural_ar";
import { ChevronLeft, ChevronRight, MoreVertical, Pencil, Power } from "lucide-react";
import { Link } from "react-router-dom";
import type { MenuItemDTO } from "@/api/api_types";
import type { MenuItemPricingDetailDTO } from "@/api/catalog_s5_types";
import { AppLinkMarks } from "@/features/catalog/app_link_marks";
import { DishPhoto } from "@/components/brand/dish_photo";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown_menu";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/cn";
import { compare_money_strings, format_money } from "@/lib/format_money";

export function CatalogTableSkeleton({ embedded = false }: { readonly embedded?: boolean } = {}) {
  return (
    <div
      aria-label="جارٍ تحميل أصناف القائمة"
      role="status"
      className={cn(
        "space-y-3 p-4",
        !embedded &&
          "rounded-[var(--comp-card-radius)] border border-[var(--color-border-subtle)] bg-[var(--comp-card-bg)]",
      )}
    >
      {Array.from({ length: 5 }).map((_, index) => (
        <div
          key={`cat-row-skel-${index}`}
          className="flex flex-col gap-2 border-b border-[var(--color-border-subtle)] pb-3 last:border-b-0 last:pb-0 sm:flex-row sm:items-center sm:justify-between"
        >
          <div className="space-y-1.5">
            <Skeleton className="h-4 w-44" />
            <Skeleton className="h-3.5 w-28" />
          </div>
          <div className="flex items-center gap-3">
            <Skeleton className="h-6 w-16 rounded-full" />
            <Skeleton className="h-8 w-16" />
          </div>
        </div>
      ))}
    </div>
  );
}

function ItemPrice({ price }: { readonly price: MenuItemPricingDetailDTO | undefined }) {
  if (!price) return <span className="text-xs text-[var(--color-text-muted)]">—</span>;
  // Most items sell at one price everywhere; name an app only where its price differs.
  const different = price.partner_prices.filter(
    (partner) => compare_money_strings(partner.effective_price, price.base_price) !== 0,
  );
  return (
    <div className="tabular-nums">
      <span className="block font-bold text-[var(--color-text-primary)]">
        {format_money(price.base_price, { currency: price.currency })}
      </span>
      {different.map((partner) => (
        <span
          key={partner.integration_id}
          className="block text-xs text-[var(--color-text-secondary)]"
        >
          {partner.source_name}: {format_money(partner.effective_price, { currency: price.currency })}
        </span>
      ))}
    </div>
  );
}

function ItemStateBadge({
  item,
  price,
}: {
  readonly item: MenuItemDTO;
  readonly price: MenuItemPricingDetailDTO | undefined;
}) {
  const soldOut = item.is_active && price !== undefined && !price.is_available;
  return (
    <Badge
      variant={soldOut ? "warning" : item.is_active ? "success" : "neutral"}
      dot
      className="shrink-0"
    >
      {soldOut ? "نافد مؤقتًا" : item.is_active ? "نشط" : "غير نشط"}
    </Badge>
  );
}

export interface CatalogItemsTableProps {
  readonly pricing?: ReadonlyMap<string, MenuItemPricingDetailDTO>;
  readonly items: readonly MenuItemDTO[];
  readonly returnSearch: string;
  readonly isFetching?: boolean;
  readonly canWrite?: boolean;
  readonly onSelectCategory?: (category: string) => void;
  readonly onEditItem?: (item: MenuItemDTO) => void;
  readonly onToggleActiveItem?: (item: MenuItemDTO) => void;
  /** Cards instead of the table on wide screens. Narrow screens always get cards. */
  readonly cards?: boolean;
  readonly embedded?: boolean;
}

/**
 * Catalog table (`F5.3.2-R1` + `F5.6 Wave 4` unified Card):
 * الصنف، التصنيف، السعر، التطبيقات، الحالة، الإجراءات.
 * Preserves authoritative Backend order (`is_active DESC, canonical_name_ar ASC, id ASC`)
 * with zero client-side sorting, and groups secondary row actions into one `<DropdownMenu>`.
 */
export function CatalogItemsTable({
  items,
  pricing,
  returnSearch,
  isFetching = false,
  canWrite = false,
  onSelectCategory,
  onEditItem,
  onToggleActiveItem,
  embedded = false,
  cards = false,
}: CatalogItemsTableProps) {
  return (
    <div
      className={cn(
        "transition-opacity duration-[var(--primitive-duration-fast)]",
        isFetching && "opacity-75",
      )}
    >
      <div
        className={cn(
          cards ? "hidden" : "hidden lg:block",
          !embedded &&
            "rounded-[var(--comp-card-radius)] border border-[var(--color-border-subtle)] bg-[var(--comp-card-bg)]",
        )}
      >
        <table className="w-full border-collapse text-start text-sm">
          <thead>
            <tr className="border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)]/55 text-xs font-semibold text-[var(--color-text-secondary)]">
              <th
                scope="col"
                className={cn(
                  "px-4 py-3 text-start whitespace-nowrap",
                  !embedded && "first:rounded-ts-[var(--comp-card-radius)]",
                )}
              >
                الصنف
              </th>
              <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                التصنيف
              </th>
              <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                السعر
              </th>
              <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                التطبيقات
              </th>
              <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">
                الحالة
              </th>
              <th
                scope="col"
                className={cn(
                  "px-4 py-3 text-end whitespace-nowrap",
                  !embedded && "last:rounded-te-[var(--comp-card-radius)]",
                )}
              >
                الإجراءات
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--color-border-subtle)]">
            {items.map((item, index) => {
              const detailHref = `/catalog/items/${encodeURIComponent(item.id)}`;
              const openMenuUpward = items.length > 2 && index >= items.length - 2;
              const hasSecondaryMenu =
                canWrite && (Boolean(onEditItem) || Boolean(onToggleActiveItem));

              return (
                <tr
                  key={item.id}
                  className="transition-colors duration-[var(--primitive-duration-fast)] hover:bg-[var(--color-bg-canvas)]/70"
                >
                  <td className="px-4 py-3.5 align-middle">
                    <div className="flex items-center gap-3">
                      <DishPhoto name={item.canonical_name_ar} imageUrl={pricing?.get(item.id)?.image_url} />
                      <div className="min-w-0">
                        <Link
                          to={detailHref}
                          state={{ returnSearch }}
                          className="block break-words font-semibold leading-snug text-[var(--color-text-primary)] hover:text-[var(--color-text-brand)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] rounded-[var(--primitive-radius-sm)]"
                        >
                          {item.canonical_name_ar}
                        </Link>
                        {item.canonical_name_en ? (
                          <p className="m-0 mt-0.5 break-words text-xs text-[var(--color-text-muted)]">
                            <span className="ltr-isolate">{item.canonical_name_en}</span>
                          </p>
                        ) : null}
                        <p className="m-0 mt-0.5 text-xs text-[var(--color-text-muted)]">
                          <span className="ltr-isolate font-mono">{item.internal_sku}</span>
                        </p>
                      </div>
                    </div>
                  </td>

                  <td className="px-4 py-3.5 align-middle whitespace-nowrap">
                    {item.category ? (
                      onSelectCategory ? (
                        <button
                          type="button"
                          onClick={() => onSelectCategory(item.category!)}
                          title={`تصفية حسب التصنيف: ${item.category}`}
                          className="rounded-[var(--primitive-radius-sm)] px-1.5 py-0.5 text-sm text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-bg-brand-subtle)] hover:text-[var(--color-text-brand)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] cursor-pointer"
                        >
                          {item.category}
                        </button>
                      ) : (
                        <span className="text-sm text-[var(--color-text-secondary)]">
                          {item.category}
                        </span>
                      )
                    ) : (
                      <span className="text-xs text-[var(--color-text-muted)]">—</span>
                    )}
                  </td>

                  <td className="px-4 py-3.5 align-middle whitespace-nowrap">
                    <ItemPrice price={pricing?.get(item.id)} />
                  </td>

                  <td className="px-4 py-3.5 align-middle">
                    <AppLinkMarks apps={pricing?.get(item.id)?.partner_prices} />
                  </td>

                  <td className="px-4 py-3.5 align-middle whitespace-nowrap">
                    <ItemStateBadge item={item} price={pricing?.get(item.id)} />
                  </td>

                  <td className="px-4 py-3.5 align-middle text-end whitespace-nowrap">
                    <div className="inline-flex items-center justify-end gap-1">
                      <Button asChild variant="ghost" size="sm">
                        <Link
                          to={detailHref}
                          state={{ returnSearch }}
                          aria-label={`عرض تفاصيل الصنف ${item.canonical_name_ar}`}
                          className="text-[var(--color-text-brand)]"
                        >
                          عرض
                        </Link>
                      </Button>

                      {hasSecondaryMenu ? (
                        <DropdownMenu>
                          <DropdownMenuTrigger
                            aria-label={`إجراءات الصنف ${item.canonical_name_ar}`}
                            className="inline-flex h-8 w-8 items-center justify-center rounded-[var(--comp-button-radius)] text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)]"
                          >
                            <MoreVertical className="h-4 w-4" aria-hidden="true" />
                          </DropdownMenuTrigger>
                          <DropdownMenuContent
                            align="end"
                            className={cn(
                              "min-w-[11rem]",
                              openMenuUpward && "top-auto bottom-full mt-0 mb-2",
                            )}
                          >
                            {onEditItem ? (
                              <DropdownMenuItem
                                aria-label={`تعديل الصنف ${item.canonical_name_ar}`}
                                onClick={() => onEditItem(item)}
                              >
                                <Pencil className="h-3.5 w-3.5 text-[var(--color-text-secondary)]" aria-hidden="true" />
                                تعديل
                              </DropdownMenuItem>
                            ) : null}
                            {onEditItem && onToggleActiveItem ? <DropdownMenuSeparator /> : null}
                            {onToggleActiveItem ? (
                              <DropdownMenuItem
                                aria-label={
                                  item.is_active
                                    ? `إيقاف الصنف ${item.canonical_name_ar}`
                                    : `تفعيل الصنف ${item.canonical_name_ar}`
                                }
                                onClick={() => onToggleActiveItem(item)}
                              >
                                <Power
                                  className={cn(
                                    "h-3.5 w-3.5",
                                    item.is_active
                                      ? "text-[var(--color-text-secondary)]"
                                      : "text-[var(--color-text-brand)]",
                                  )}
                                  aria-hidden="true"
                                />
                                {item.is_active ? "إيقاف" : "تفعيل"}
                              </DropdownMenuItem>
                            ) : null}
                          </DropdownMenuContent>
                        </DropdownMenu>
                      ) : null}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* Mobile & Tablet Clean Card Grid (< 1024px) */}
      <div className={cn("grid grid-cols-1 gap-3 md:grid-cols-2", cards ? "xl:grid-cols-3" : "lg:hidden", embedded && "p-4")}>
        {items.map((item) => {
          const detailHref = `/catalog/items/${encodeURIComponent(item.id)}`;
          const hasSecondaryMenu =
            canWrite && (Boolean(onEditItem) || Boolean(onToggleActiveItem));

          return (
            <div
              key={item.id}
              className="flex flex-col gap-3 rounded-[var(--comp-card-radius)] border border-[var(--color-border-subtle)] bg-[var(--comp-card-bg)] p-4"
            >
              <div className="flex items-start justify-between gap-2">
                <DishPhoto
                  name={item.canonical_name_ar}
                  imageUrl={pricing?.get(item.id)?.image_url}
                  className="h-16 w-16"
                />
                <div className="min-w-0 flex-1 space-y-0.5">
                  <Link
                    to={detailHref}
                    state={{ returnSearch }}
                    className="block break-words font-semibold leading-snug text-[var(--color-text-primary)] hover:text-[var(--color-text-brand)] hover:underline"
                  >
                    {item.canonical_name_ar}
                  </Link>
                  {item.canonical_name_en ? (
                    <p className="m-0 break-words text-xs text-[var(--color-text-muted)]">
                      <span className="ltr-isolate">{item.canonical_name_en}</span>
                    </p>
                  ) : null}
                </div>
                <ItemStateBadge item={item} price={pricing?.get(item.id)} />
              </div>
              <div className="flex items-end justify-between gap-3">
                <ItemPrice price={pricing?.get(item.id)} />
                <AppLinkMarks apps={pricing?.get(item.id)?.partner_prices} />
              </div>

              <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 border-t border-[var(--color-border-subtle)] pt-2.5 text-xs">
                <span className="ltr-isolate font-mono font-semibold text-[var(--color-text-secondary)] break-all">
                  {item.internal_sku}
                </span>
                {item.category ? (
                  onSelectCategory ? (
                    <button
                      type="button"
                      onClick={() => onSelectCategory(item.category!)}
                      title={`تصفية حسب التصنيف: ${item.category}`}
                      className="text-[var(--color-text-secondary)] hover:text-[var(--color-text-brand)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] cursor-pointer"
                    >
                      {item.category}
                    </button>
                  ) : (
                    <span className="text-[var(--color-text-secondary)]">{item.category}</span>
                  )
                ) : (
                  <span className="text-[var(--color-text-muted)]">—</span>
                )}
              </div>

              <div className="flex items-center justify-between gap-2 pt-0.5">
                <Button asChild variant="outline" size="sm" className="min-h-[38px] flex-1">
                  <Link
                    to={detailHref}
                    state={{ returnSearch }}
                    aria-label={`عرض تفاصيل الصنف ${item.canonical_name_ar}`}
                  >
                    عرض التفاصيل
                  </Link>
                </Button>

                {hasSecondaryMenu ? (
                  <DropdownMenu>
                    <DropdownMenuTrigger
                      aria-label={`إجراءات الصنف ${item.canonical_name_ar}`}
                      className="inline-flex h-[38px] w-[38px] shrink-0 items-center justify-center rounded-[var(--comp-button-radius)] border border-[var(--color-border-control)] bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)]"
                    >
                      <MoreVertical className="h-4 w-4" aria-hidden="true" />
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end" className="min-w-[11rem]">
                      {onEditItem ? (
                        <DropdownMenuItem
                          aria-label={`تعديل الصنف ${item.canonical_name_ar}`}
                          onClick={() => onEditItem(item)}
                        >
                          <Pencil className="h-3.5 w-3.5 text-[var(--color-text-secondary)]" aria-hidden="true" />
                          تعديل
                        </DropdownMenuItem>
                      ) : null}
                      {onEditItem && onToggleActiveItem ? <DropdownMenuSeparator /> : null}
                      {onToggleActiveItem ? (
                        <DropdownMenuItem
                          aria-label={
                            item.is_active
                              ? `إيقاف الصنف ${item.canonical_name_ar}`
                              : `تفعيل الصنف ${item.canonical_name_ar}`
                          }
                          onClick={() => onToggleActiveItem(item)}
                        >
                          <Power
                            className={cn(
                              "h-3.5 w-3.5",
                              item.is_active
                                ? "text-[var(--color-text-secondary)]"
                                : "text-[var(--color-text-brand)]",
                            )}
                            aria-hidden="true"
                          />
                          {item.is_active ? "إيقاف" : "تفعيل"}
                        </DropdownMenuItem>
                      ) : null}
                    </DropdownMenuContent>
                  </DropdownMenu>
                ) : null}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export interface CatalogPaginationProps {
  readonly page: number;
  readonly pageSize: number;
  readonly total: number;
  readonly totalPages: number;
  readonly isFetching: boolean;
  readonly onPageChange: (nextPage: number) => void;
}

export function CatalogPagination({
  page,
  pageSize,
  total,
  totalPages,
  isFetching,
  onPageChange,
}: CatalogPaginationProps) {
  if (total <= 0) {
    return null;
  }

  const effectiveTotalPages = Math.max(1, totalPages);
  const isOutOfRange = page > effectiveTotalPages;
  const rawStart = (page - 1) * pageSize + 1;
  const endItem = Math.min(page * pageSize, total);
  const startItem = isOutOfRange ? 0 : Math.min(rawStart, endItem);
  const previousPage = isOutOfRange ? effectiveTotalPages : Math.max(1, page - 1);

  return (
    <nav
      aria-label="التنقل بين صفحات القائمة"
      className="flex w-full flex-col items-stretch justify-between gap-3 text-xs text-[var(--color-text-secondary)] sm:flex-row sm:items-center"
    >
      <p className="m-0 text-center tabular-nums sm:text-start">
        {isOutOfRange ? (
          <>
            لا توجد عناصر في الصفحة{" "}
            <strong className="text-[var(--color-text-primary)]">{page}</strong> من إجمالي{" "}
            <strong className="text-[var(--color-text-primary)]">{count_ar(total, ITEM_FORMS)}</strong>
          </>
        ) : (
          <>
            عرض{" "}
            <strong className="text-[var(--color-text-primary)]">
              {startItem}–{endItem}
            </strong>{" "}
            من <strong className="text-[var(--color-text-primary)]">{total.toLocaleString("en-US")}</strong>
            {"، "}صفحة{" "}
            <strong className="text-[var(--color-text-primary)]">{page}</strong> من{" "}
            <strong className="text-[var(--color-text-primary)]">{effectiveTotalPages}</strong>
          </>
        )}
      </p>

      <div className="flex items-center justify-center gap-2 sm:justify-end">
        <Button
          variant="outline"
          size="sm"
          disabled={page <= 1 || isFetching}
          onClick={() => onPageChange(previousPage)}
          className="min-h-[38px]"
        >
          <ChevronRight className="h-4 w-4" aria-hidden="true" />
          السابق
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={page >= effectiveTotalPages || isFetching}
          onClick={() => onPageChange(Math.min(effectiveTotalPages, page + 1))}
          className="min-h-[38px]"
        >
          التالي
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />
        </Button>
      </div>
    </nav>
  );
}
