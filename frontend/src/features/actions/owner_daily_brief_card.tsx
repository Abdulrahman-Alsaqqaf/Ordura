import { Clock, Newspaper, Sparkles } from "lucide-react";
import type { OwnerDailyBriefDTO } from "@/api/api_types";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/cn";
import { format_datetime_ar } from "@/lib/format_datetime";

export interface OwnerDailyBriefCardProps {
  readonly brief: OwnerDailyBriefDTO;
}

/**
 * Deterministic 4-line Arabic Owner Daily Brief (`IE-BRIEF-001/002`):
 * Generated strictly from SQL/rules templates (ZERO LLM, ZERO PII).
 */
export function OwnerDailyBriefCard({ brief }: OwnerDailyBriefCardProps) {
  return (
    <Card
      data-testid="owner-daily-brief-card"
      className="border-[var(--color-border-brand)] bg-[var(--color-bg-surface)]"
    >
      <CardHeader className="pb-2.5">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="space-y-1">
            <CardTitle className="flex items-center gap-2 text-base">
              <Newspaper className="h-4 w-4 text-[var(--color-text-brand)]" aria-hidden="true" />
              موجز المالك اليومي — {brief.branch_name}
            </CardTitle>
            <CardDescription className="text-xs">
              مرجع أمس بتوقيت صنعاء ({brief.timezone}):{" "}
              <span className="ltr-isolate font-mono">{brief.reference_date_local}</span>
              {" · "}
              <span className="inline-flex items-center gap-1">
                <Clock className="h-3 w-3" aria-hidden="true" />
                حداثة البيانات:{" "}
                {brief.data_freshness_at ? format_datetime_ar(brief.data_freshness_at) : "غير متاحة"}
              </span>
            </CardDescription>
          </div>
          <Badge variant="brand">
            <Sparkles className="h-3 w-3" aria-hidden="true" />
            قواعد حتمية (بلا LLM)
          </Badge>
        </div>
      </CardHeader>
      <CardContent className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
        {brief.lines.map((line) => (
          <div
            key={line.key}
            className={cn(
              "rounded-[var(--primitive-radius-sm)] border p-3 text-xs leading-relaxed",
              line.is_insufficient_data
                ? "border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] text-[var(--color-text-secondary)]"
                : "border-[var(--color-border-default)] bg-[var(--color-bg-canvas)] text-[var(--color-text-primary)]",
            )}
          >
            <p className="m-0 mb-1 text-[11px] font-bold text-[var(--color-text-brand)]">
              {line.label_ar}
            </p>
            <p className="m-0">{line.text_ar}</p>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}
