import { Wrench } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { use_auth } from "@/features/auth/auth_context";

const PREPARED_DOMAINS = [
  {
    nameAr: "المستأجرون والفروع",
    tables: "tenants, branches",
    statusAr: "يتطلب Admin API",
  },
  {
    nameAr: "الشركاء والتكاملات",
    tables: "delivery_partners, integrations, source_configs",
    statusAr: "يتطلب Admin API",
  },
  {
    nameAr: "طابور المعالجة",
    tables: "raw_events, processing_jobs, job_attempt_history",
    statusAr: "يتطلب Admin API",
  },
  {
    nameAr: "التدقيق الأمني",
    tables: "security_audit_logs",
    statusAr: "يتطلب Admin API",
  },
] as const;

/**
 * Primary overview for `PLATFORM_SUPER_ADMIN` (`/platform-unavailable`).
 * Strictly preserves the `h1` contract heading and invokes ZERO tenant APIs.
 */
export function PlatformOverviewPage() {
  const { user } = use_auth();

  return (
    <div className="space-y-6">
      <header className="space-y-2 border-b border-[var(--color-border-default)] pb-5">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="accent">
            <Wrench className="h-3.5 w-3.5" aria-hidden="true" />
            غير مفعّل في هذا الإصدار
          </Badge>
        </div>
        <h1 className="m-0 text-xl font-bold leading-snug text-[var(--color-text-primary)] sm:text-2xl">
          بوابة إدارة المنصة غير مفعّلة في هذا الإصدار
        </h1>
        <p className="m-0 max-w-2xl text-sm leading-relaxed text-[var(--color-text-secondary)]">
          مسارات <span className="ltr-isolate font-mono">/api/v1/admin/*</span> غير متاحة حالياً
          وستُفعَّل بعد إضافتها على مستوى الخادم.
        </p>
      </header>

      <section
        aria-label="جاهزية مجالات إدارة المنصة"
        className="overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)]"
      >
        <div className="border-b border-[var(--color-border-subtle)] px-5 py-3.5">
          <h2 className="m-0 text-sm font-bold text-[var(--color-text-primary)]">
            حالة جاهزية الوحدات الإدارية مقابل قاعدة البيانات
          </h2>
        </div>
        <div className="hidden overflow-x-auto sm:block">
          <table className="w-full border-collapse text-start text-sm">
            <thead>
              <tr className="border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] text-xs font-semibold text-[var(--color-text-secondary)]">
                <th scope="col" className="px-4 py-2.5 text-start whitespace-nowrap">
                  المجال
                </th>
                <th scope="col" className="px-4 py-2.5 text-start whitespace-nowrap">
                  الجداول القائمة فعلياً
                </th>
                <th scope="col" className="px-4 py-2.5 text-start whitespace-nowrap">
                  حالة API
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--color-border-subtle)]">
              {PREPARED_DOMAINS.map((domain) => (
                <tr key={domain.nameAr}>
                  <td className="px-4 py-3 font-semibold text-[var(--color-text-primary)]">
                    {domain.nameAr}
                  </td>
                  <td className="px-4 py-3">
                    <span className="ltr-isolate font-mono text-xs text-[var(--color-text-secondary)]">
                      {domain.tables}
                    </span>
                  </td>
                  <td className="px-4 py-3 whitespace-nowrap">
                    <Badge variant="accent">{domain.statusAr}</Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <ul className="m-0 divide-y divide-[var(--color-border-subtle)] list-none p-0 sm:hidden">
          {PREPARED_DOMAINS.map((domain) => (
            <li key={domain.nameAr} className="space-y-1.5 px-4 py-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-sm font-semibold text-[var(--color-text-primary)]">
                  {domain.nameAr}
                </span>
                <Badge variant="accent">{domain.statusAr}</Badge>
              </div>
              <p className="m-0 text-xs text-[var(--color-text-secondary)] break-words">
                <span className="ltr-isolate font-mono">{domain.tables}</span>
              </p>
            </li>
          ))}
        </ul>
      </section>

      <div className="border-s-2 border-[var(--color-action-primary)] bg-[var(--color-bg-surface)] px-4 py-3 text-xs leading-relaxed text-[var(--color-text-secondary)]">
        لا تستدعي جلسة{" "}
        <span className="ltr-isolate font-mono">{user?.role ?? "PLATFORM_SUPER_ADMIN"}</span> أي
        مسارات للمطاعم أو الفروع أو الطلبات، ولا تعرض سجلات قبل تفعيل مسارات الإدارة الفعلية.
      </div>
    </div>
  );
}
