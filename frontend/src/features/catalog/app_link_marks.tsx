import { Check, Link2Off } from "lucide-react";
import type { MenuItemPartnerPriceDTO } from "@/api/catalog_s5_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { cn } from "@/lib/cn";

/** The delivery apps a dish is sold in: a tick where it is linked, a faded logo where it is not. */
export function AppLinkMarks({ apps }: { readonly apps: readonly MenuItemPartnerPriceDTO[] | undefined }) {
  if (!apps?.length) return <span className="text-xs text-[var(--color-text-muted)]">لا يوجد تطبيق</span>;
  const missing = apps.filter((app) => !app.is_mapped);
  return (
    <div className="space-y-1">
      <ul className="m-0 flex list-none items-center gap-2.5 p-0">
        {apps.map((app) => (
          <li key={app.integration_id} className="relative" title={`${app.source_name}: ${app.is_mapped ? "مربوط" : "غير مربوط"}`}>
            <PartnerMonogram code={app.source_code} size="sm" className={cn(!app.is_mapped && "opacity-35 grayscale")} />
            <span
              className={cn(
                "absolute -end-1.5 -bottom-1 flex size-4 items-center justify-center rounded-[4px] border-2 border-[var(--color-bg-surface)] text-white",
                app.is_mapped ? "bg-[var(--color-status-success-fg)]" : "bg-[var(--primitive-amber-500)]",
              )}
            >
              {app.is_mapped ? <Check className="size-3" aria-hidden="true" /> : <Link2Off className="size-2.5" aria-hidden="true" />}
            </span>
            <span className="sr-only">{`${app.source_name}: ${app.is_mapped ? "مربوط" : "غير مربوط"}`}</span>
          </li>
        ))}
      </ul>
      {missing.length ? (
        <p aria-hidden="true" className="m-0 text-xs text-[var(--color-status-warning-fg)]">
          {`غير مربوط في ${missing.map((app) => app.source_name).join(" و")}`}
        </p>
      ) : null}
    </div>
  );
}
