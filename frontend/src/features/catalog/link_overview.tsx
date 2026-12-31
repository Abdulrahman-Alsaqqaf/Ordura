import { CheckCircle2, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import type { UnlinkedOrderItemDTO } from "@/api/api_types";
import { ErrorState } from "@/components/feedback/feedback_states";
import { PageHeader } from "@/components/layout/page_header";
import { SectionTabs } from "@/components/layout/section_tabs";
import { Skeleton } from "@/components/ui/skeleton";
import { CatalogItemFormDialog } from "@/features/catalog/catalog_item_form_dialog";
import {
  use_all_links_query,
  use_delivery_apps,
  use_unlinked_order_items_query,
} from "@/features/catalog/item_links";
import { LinkItemDialog, type LinkTarget } from "@/features/catalog/link_item_dialog";
import { LinkMatrix, link_target_item } from "@/features/catalog/link_matrix";
import { SoldUnlinkedSection } from "@/features/catalog/sold_unlinked_section";
import { SYNC_SECTION_TABS } from "@/features/catalog/sync_section_tabs";
import { use_items_pricing_query } from "@/features/catalog/use_catalog_s5_queries";

/** Which dish is sold in which app, what the apps sold that the menu does not know, and one button to fix each. */
export function LinkOverview({ canWrite }: { readonly canWrite: boolean }) {
  const items = use_items_pricing_query();
  const apps = use_delivery_apps();
  const links = use_all_links_query();
  const sold = use_unlinked_order_items_query();
  const [target, setTarget] = useState<LinkTarget | null>(null);
  const [adding, setAdding] = useState<UnlinkedOrderItemDTO | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const queries = [items, apps, links] as const;
  const refresh = () => {
    for (const query of [...queries, sold]) void query.refetch();
  };
  const soldRows = sold.data ?? [];

  return (
    <div className="space-y-5">
      <SectionTabs label="أقسام المزامنة وربط الأصناف" tabs={SYNC_SECTION_TABS} />
      <PageHeader
        title="ربط الأصناف بالتطبيقات"
        description={`الصنف المربوط يصل سعره وتوفره إلى التطبيق، وتُحسب مبيعاته هنا على الصنف الصحيح.${canWrite ? "" : " للقراءة فقط (مشرف فرع)."}`}
        isRefreshing={queries.some((query) => query.isFetching)}
        onRefresh={refresh}
      />

      {message ? (
        <div
          role="status"
          className="animate-ordura-panel flex items-center gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] px-4 py-2.5 text-sm font-medium text-[var(--color-status-success-fg)]"
        >
          <CheckCircle2 className="size-4 shrink-0" aria-hidden="true" />
          <span className="min-w-0 flex-1">{message}</span>
          <button
            type="button"
            aria-label="إغلاق الإشعار"
            onClick={() => setMessage(null)}
            className="flex size-8 shrink-0 cursor-pointer items-center justify-center"
          >
            <X className="size-4" aria-hidden="true" />
          </button>
        </div>
      ) : null}

      {queries.some((query) => query.isError) ? (
        <ErrorState
          title="تعذّر تحميل الأصناف وروابطها"
          description="تأكد من اتصالك ثم أعد المحاولة."
          onRetry={refresh}
          isRetrying={queries.some((query) => query.isFetching)}
        />
      ) : queries.some((query) => query.isPending) ? (
        <div role="status" aria-label="جارٍ تحميل الأصناف وروابطها" className="space-y-2">
          <Skeleton className="h-12 w-full" />
          <Skeleton className="h-64 w-full" />
        </div>
      ) : (
        <>
          <SoldUnlinkedSection
            rows={soldRows}
            menu={(items.data ?? []).filter((item) => item.is_active).map(link_target_item)}
            stores={apps.data ?? []}
            canWrite={canWrite}
            onAddToMenu={setAdding}
            onLinked={setMessage}
          />
          <LinkMatrix
            items={items.data ?? []}
            apps={apps.apps}
            links={links.data ?? []}
            canWrite={canWrite}
            onLink={setTarget}
          />
          <p className="m-0 text-sm">
            <Link
              to="/catalog/mappings?view=links"
              className="font-semibold text-[var(--color-text-brand)] underline underline-offset-4"
            >
              تغيير رابط أو إيقافه
            </Link>
          </p>
        </>
      )}

      {canWrite ? (
        <>
          <LinkItemDialog
            target={target}
            soldUnlinked={soldRows}
            onClose={() => setTarget(null)}
            onLinked={setMessage}
          />
          <CatalogItemFormDialog
            open={adding !== null}
            mode="create"
            soldInApp={adding}
            onOpenChange={(open) => {
              if (!open) setAdding(null);
            }}
            onSuccess={(saved, _mode, problem) =>
              setMessage(`أُضيف «${saved.canonical_name_ar}» إلى قائمتك.${problem ? ` ${problem}` : ""}`)
            }
          />
        </>
      ) : null}
    </div>
  );
}
