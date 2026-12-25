import { Lock, ServerCog } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import type { PlatformDomainSpec } from "@/features/platform/platform_domain_specs";

export interface PlatformDomainPageProps {
  readonly spec: PlatformDomainSpec;
}

/**
 * Honest enterprise placeholder page for unimplemented Platform Admin domains.
 * Renders real PostgreSQL table mappings and required future endpoints — ZERO fake rows or mutations.
 */
export function PlatformDomainPage({ spec }: PlatformDomainPageProps) {
  return (
    <div className="space-y-5">
      <header className="space-y-1.5 border-b border-[var(--color-border-default)] pb-4">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="m-0 text-xl font-bold text-[var(--color-text-primary)]">{spec.titleAr}</h1>
          <Badge variant="accent">يتطلب Admin Backend API</Badge>
        </div>
        <p className="m-0 text-sm text-[var(--color-text-secondary)]">{spec.descriptionAr}</p>
      </header>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <section className="space-y-3 rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-5">
          <h2 className="m-0 flex items-center gap-2 text-sm font-bold text-[var(--color-text-primary)]">
            <ServerCog className="h-4 w-4 text-[var(--color-text-brand)]" aria-hidden="true" />
            الجداول القائمة فعلياً في قاعدة البيانات
          </h2>
          <ul className="m-0 flex list-none flex-wrap gap-2 p-0">
            {spec.tables.map((table) => (
              <li key={table}>
                <span className="ltr-isolate inline-block rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-canvas)] px-2.5 py-1 font-mono text-xs text-[var(--color-text-primary)]">
                  {table}
                </span>
              </li>
            ))}
          </ul>
        </section>

        <section className="space-y-3 rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-5">
          <h2 className="m-0 flex items-center gap-2 text-sm font-bold text-[var(--color-text-primary)]">
            <Lock className="h-4 w-4 text-[var(--color-text-brand)]" aria-hidden="true" />
            مسارات API المقترحة للتفعيل المستقبلي
          </h2>
          <ul className="m-0 list-none space-y-1.5 p-0">
            {spec.requiredEndpoints.map((endpoint) => (
              <li
                key={endpoint}
                className="ltr-isolate rounded-[var(--primitive-radius-sm)] bg-[var(--color-bg-canvas)] px-2.5 py-1.5 text-left font-mono text-xs text-[var(--color-text-secondary)]"
              >
                {endpoint}
              </li>
            ))}
          </ul>
        </section>
      </div>

      <p className="m-0 border-s-2 border-[var(--color-action-primary)] bg-[var(--color-bg-surface)] px-4 py-3 text-xs leading-relaxed text-[var(--color-text-secondary)]">
        <strong className="text-[var(--color-text-primary)]">ضوابط الأمان والنطاق:</strong>{" "}
        {spec.securityNoteAr}
      </p>
    </div>
  );
}
