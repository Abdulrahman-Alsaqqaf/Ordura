import { Package } from "lucide-react";
import type { OrderItemDTO } from "@/api/api_types";
import { EmptyState } from "@/components/feedback/empty_state";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { format_money } from "@/lib/format_money";

function safe_json_preview(value: unknown): string {
  try {
    const serialized = JSON.stringify(value);
    if (typeof serialized === "string" && serialized.length > 0) {
      return serialized.length > 160 ? `${serialized.slice(0, 157)}...` : serialized;
    }
    return String(value);
  } catch {
    return "خيار مخصّص";
  }
}

/**
 * Defensively formats an arbitrary `OrderItemDTO.options` array entry (`unknown` in OpenAPI v2.3.0).
 * Never throws or breaks rendering regardless of the payload shape returned by a delivery partner.
 */
export function format_order_item_option_safe(entry: unknown, currency: string): string | null {
  if (entry === null || entry === undefined) {
    return null;
  }

  if (typeof entry === "string") {
    const trimmed = entry.trim();
    return trimmed === "" ? null : trimmed;
  }

  if (typeof entry === "number" || typeof entry === "boolean") {
    return String(entry);
  }

  if (typeof entry === "object" && !Array.isArray(entry)) {
    const record = entry as Record<string, unknown>;
    const rawName =
      typeof record.name === "string" && record.name.trim() !== ""
        ? record.name.trim()
        : typeof record.label === "string" && record.label.trim() !== ""
          ? record.label.trim()
          : typeof record.title === "string" && record.title.trim() !== ""
            ? record.title.trim()
            : null;

    if (rawName) {
      const parts: string[] = [rawName];

      if (
        typeof record.quantity === "number" &&
        Number.isFinite(record.quantity) &&
        record.quantity > 1
      ) {
        parts.push(`×${record.quantity}`);
      }

      if (typeof record.price_delta === "string" && record.price_delta.trim() !== "") {
        const formattedDelta = format_money(record.price_delta, {
          currency,
          emptyPlaceholder: "",
        });
        if (formattedDelta !== "") {
          parts.push(`(+${formattedDelta})`);
        } else {
          parts.push(`(+${record.price_delta.trim()})`);
        }
      } else if (typeof record.price_delta === "number" && Number.isFinite(record.price_delta)) {
        parts.push(`(+${record.price_delta})`);
      }

      return parts.join(" ");
    }

    return safe_json_preview(entry);
  }

  return safe_json_preview(entry);
}

function extract_safe_option_labels(
  options: readonly unknown[] | null | undefined,
  currency: string,
): string[] {
  if (!Array.isArray(options) || options.length === 0) {
    return [];
  }
  const labels: string[] = [];
  for (const entry of options) {
    const formatted = format_order_item_option_safe(entry, currency);
    if (formatted !== null) {
      labels.push(formatted);
    }
  }
  return labels;
}

export interface OrderItemsTableProps {
  readonly items: readonly OrderItemDTO[];
  readonly currency: string;
}

export function OrderItemsTable({ items, currency }: OrderItemsTableProps) {
  const sortedItems = [...items].sort(
    (a, b) => a.line_no - b.line_no || a.id.localeCompare(b.id),
  );

  return (
    <Card className="overflow-hidden">
      <CardHeader className="pb-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle>بنود الطلب (لقطة المصدر)</CardTitle>
            <CardDescription>
              الأصناف والإضافات كما وردت من منصة التوصيل مرتّبةً حسب رقم السطر.
            </CardDescription>
          </div>
          <Badge variant="brand" className="tabular-nums">
            {sortedItems.length} بند
          </Badge>
        </div>
      </CardHeader>

      <CardContent>
        {sortedItems.length === 0 ? (
          <EmptyState
            icon={<Package className="h-5 w-5" aria-hidden="true" />}
            title="لا توجد بنود مسجّلة"
            description="لم تُرفق منصة التوصيل بنود أصناف في لقطة هذا الطلب."
          />
        ) : (
          <>
            {/* Desktop table */}
            <div className="hidden overflow-x-auto rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] md:block">
              <table className="w-full border-collapse text-start text-sm">
                <thead>
                  <tr className="border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)]/65 text-xs font-semibold text-[var(--color-text-secondary)]">
                    <th scope="col" className="px-3 py-2.5 text-start whitespace-nowrap">
                      #
                    </th>
                    <th scope="col" className="px-3 py-2.5 text-start">
                      الصنف والخيارات
                    </th>
                    <th scope="col" className="px-3 py-2.5 text-start whitespace-nowrap">
                      المعرّف الخارجي
                    </th>
                    <th scope="col" className="px-3 py-2.5 text-center whitespace-nowrap">
                      الكمية
                    </th>
                    <th scope="col" className="px-3 py-2.5 text-start whitespace-nowrap">
                      سعر الوحدة
                    </th>
                    <th scope="col" className="px-3 py-2.5 text-end whitespace-nowrap">
                      إجمالي السطر
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--color-border-subtle)]">
                  {sortedItems.map((item) => {
                    const optionLabels = extract_safe_option_labels(item.options, currency);
                    return (
                      <tr
                        key={item.id}
                        className="align-top transition-colors duration-[var(--primitive-duration-fast)] hover:bg-[var(--color-bg-canvas)]"
                      >
                        <td className="px-3 py-3 tabular-nums text-xs text-[var(--color-text-muted)]">
                          {item.line_no}
                        </td>
                        <td className="px-3 py-3 space-y-1">
                          <p className="m-0 font-medium text-[var(--color-text-primary)]">
                            {item.item_name}
                          </p>
                          {item.item_description ? (
                            <p className="m-0 text-xs text-[var(--color-text-secondary)]">
                              {item.item_description}
                            </p>
                          ) : null}
                          {optionLabels.length > 0 ? (
                            <div className="flex flex-wrap gap-1.5 pt-1">
                              {optionLabels.map((label, idx) => (
                                <Badge key={`${item.id}-opt-${idx}`} variant="neutral">
                                  {label}
                                </Badge>
                              ))}
                            </div>
                          ) : null}
                        </td>
                        <td className="px-3 py-3 whitespace-nowrap">
                          {item.external_item_id ? (
                            <span className="ltr-isolate font-mono text-xs text-[var(--color-text-secondary)]">
                              {item.external_item_id}
                            </span>
                          ) : (
                            <span className="text-xs text-[var(--color-text-muted)]">
                              غير متاح
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-3 text-center">
                          <span className="inline-flex min-w-[2rem] items-center justify-center rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)] px-2 py-0.5 text-xs font-semibold tabular-nums text-[var(--color-text-primary)]">
                            {item.quantity}
                          </span>
                        </td>
                        <td className="px-3 py-3 tabular-nums whitespace-nowrap text-[var(--color-text-secondary)]">
                          {format_money(item.unit_price, { currency })}
                        </td>
                        <td className="px-3 py-3 text-end font-semibold tabular-nums whitespace-nowrap text-[var(--color-text-primary)]">
                          {format_money(item.line_total, { currency })}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {/* Mobile cards */}
            <div className="space-y-3 md:hidden">
              {sortedItems.map((item) => {
                const optionLabels = extract_safe_option_labels(item.options, currency);
                return (
                  <div
                    key={item.id}
                    className="space-y-2.5 rounded-[var(--primitive-radius-md)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)] p-3.5 text-sm"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0 space-y-0.5">
                        <p className="m-0 font-semibold text-[var(--color-text-primary)]">
                          <span className="tabular-nums text-xs text-[var(--color-text-muted)]">
                            #{item.line_no}{" "}
                          </span>
                          {item.item_name}
                        </p>
                        {item.item_description ? (
                          <p className="m-0 text-xs text-[var(--color-text-secondary)]">
                            {item.item_description}
                          </p>
                        ) : null}
                        {item.external_item_id ? (
                          <p className="m-0 text-xs text-[var(--color-text-muted)]">
                            <span className="ltr-isolate font-mono">{item.external_item_id}</span>
                          </p>
                        ) : null}
                      </div>
                      <span className="font-bold tabular-nums whitespace-nowrap text-[var(--color-text-primary)]">
                        {format_money(item.line_total, { currency })}
                      </span>
                    </div>

                    {optionLabels.length > 0 ? (
                      <div className="flex flex-wrap gap-1.5">
                        {optionLabels.map((label, idx) => (
                          <Badge key={`${item.id}-mopt-${idx}`} variant="neutral">
                            {label}
                          </Badge>
                        ))}
                      </div>
                    ) : null}

                    <div className="flex items-center justify-between border-t border-[var(--color-border-subtle)] pt-2 text-xs text-[var(--color-text-secondary)]">
                      <span className="tabular-nums font-medium">الكمية: {item.quantity}</span>
                      <span className="tabular-nums">
                        سعر الوحدة: {format_money(item.unit_price, { currency })}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}
