import { Activity, AlertCircle, Check, CheckCircle2, GitCompare, RotateCcw, X } from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { ReconciliationRunDTO } from "@/api/outbound_sync_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { PageHeader } from "@/components/layout/page_header";
import { SectionTabs } from "@/components/layout/section_tabs";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SegmentedChoice } from "@/components/ui/segmented_choice";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { use_my_permissions_query } from "@/features/cashier/use_order_ops_queries";
import { SYNC_SECTION_TABS } from "@/features/catalog/sync_section_tabs";
import {
  app_syncs,
  type AppSync,
  failed_groups,
  type FailedGroup,
  latest_updates,
  update_lines,
  type UpdateKind,
} from "@/features/catalog/sync_summary";
import { use_items_pricing_query } from "@/features/catalog/use_catalog_s5_queries";
import {
  SYNC_STATUS_META,
  use_circuit_breakers_query,
  use_reconciliation_runs_query,
  use_sync_events_query,
  use_sync_mutations,
  use_sync_states_query,
} from "@/features/catalog/use_outbound_sync_queries";
import { cn } from "@/lib/cn";
import { count_ar, ITEM_FORMS, ORDER_FORMS, type ArabicCountForms } from "@/lib/plural_ar";
import { relative_time_ar } from "@/lib/relative_time";

const UPDATE_FORMS: ArabicCountForms = { one: "تحديث واحد", two: "تحديثان", few: "تحديثات", many: "تحديثًا" };
const OFFER_FORMS: ArabicCountForms = { one: "عرض واحد", two: "عرضان", few: "عروض", many: "عرضًا" };
const FIRST_LINES = 8;

const DISH_KIND: Readonly<Record<Exclude<UpdateKind, "order" | "promotion">, string>> = {
  price: "سعر",
  availability: "توفر",
  item: "بيانات",
};

/** "سعر زربيان لحم", "حالة 6 طلبات": what the update was about, in one phrase. */
function update_title(kind: UpdateKind, entityIds: readonly string[], names: ReadonlyMap<string, string>): string {
  if (kind === "order") return `حالة ${count_ar(entityIds.length, ORDER_FORMS)}`;
  if (kind === "promotion") return count_ar(entityIds.length, OFFER_FORMS);
  const known = entityIds.flatMap((id) => (names.has(id) ? [names.get(id)!] : []));
  return known.length === entityIds.length && known.length <= 2
    ? `${DISH_KIND[kind]} ${known.join(" و")}`
    : `${DISH_KIND[kind]} ${count_ar(entityIds.length, ITEM_FORMS)}`;
}

function app_sentence(app: AppSync): string {
  if (app.paused) return "توقف الإرسال مؤقتًا، ونعيد المحاولة تلقائيًا";
  if (app.failed) return `${count_ar(app.failed, UPDATE_FORMS)} لم يصل إليه`;
  if (app.waiting) return `${count_ar(app.waiting, UPDATE_FORMS)} في الطريق إليه`;
  if (app.state === "idle") return "لم نرسل إليه شيئًا بعد";
  return "وصله كل شيء";
}

/** The line from the restaurant to the app: whole when all arrived, moving while sending, cut when not. */
function AppRoute({ app }: { readonly app: AppSync }) {
  const failed = app.state === "failed";
  return (
    <span aria-hidden="true" className="sync-route" data-state={app.state}>
      <span className="sync-route-line" />
      {failed ? (
        <X className="sync-route-mark text-[var(--color-status-danger-fg)]" />
      ) : app.state === "ok" ? (
        <Check className="sync-route-mark text-[var(--color-status-success-fg)]" />
      ) : null}
    </span>
  );
}

export function OutboundSyncPage() {
  const { user } = use_auth();
  const isManager = user?.role === "RESTAURANT_ADMIN" || user?.role === "BRANCH_SUPERVISOR";
  const [appFilter, setAppFilter] = useState("");
  const [showAll, setShowAll] = useState(false);
  const [retryingKey, setRetryingKey] = useState<string | null>(null);
  const [differences, setDifferences] = useState<readonly ReconciliationRunDTO[]>([]);
  const [resendingMenu, setResendingMenu] = useState(false);
  const [banner, setBanner] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  const permissions = use_my_permissions_query(undefined);
  const eventsQuery = use_sync_events_query({ limit: 200 });
  const statesQuery = use_sync_states_query();
  const breakersQuery = use_circuit_breakers_query();
  const runsQuery = use_reconciliation_runs_query();
  const itemsQuery = use_items_pricing_query(isManager);
  const mutations = use_sync_mutations();

  const allowed = useMemo(
    () => new Set<string>(permissions.isError ? [] : (permissions.data?.effective_permissions ?? [])),
    [permissions.data, permissions.isError],
  );
  const can_resend = (kind: UpdateKind) =>
    allowed.has(
      kind === "order"
        ? "orders.update_status"
        : kind === "availability"
          ? "catalog.manage_inventory"
          : kind === "promotion"
            ? "catalog.manage_promotions"
            : "catalog.manage_prices",
    );

  const names = useMemo(
    () => new Map((itemsQuery.data ?? []).map((item) => [item.id, item.canonical_name_ar])),
    [itemsQuery.data],
  );
  const { apps, groups, lines } = useMemo(() => {
    const events = eventsQuery.data ?? [];
    const latest = latest_updates(events);
    const known = new Map(
      (itemsQuery.data ?? [])
        .flatMap((item) => item.partner_prices)
        .map((app) => [
          app.integration_id,
          { integrationId: app.integration_id, code: app.source_code, name: app.source_name },
        ]),
    );
    for (const event of events) {
      if (!known.has(event.integration_id)) {
        const named = [...(breakersQuery.data ?? []), ...(statesQuery.data ?? [])].find(
          (row) => row.integration_id === event.integration_id,
        );
        known.set(event.integration_id, {
          integrationId: event.integration_id,
          code: event.source_code,
          name: named?.source_name ?? "تطبيق توصيل",
        });
      }
    }
    return {
      apps: app_syncs({
        apps: [...known.values()],
        latest,
        states: statesQuery.data ?? [],
        breakers: breakersQuery.data ?? [],
      }),
      groups: failed_groups(latest),
      lines: update_lines(latest),
    };
  }, [eventsQuery.data, itemsQuery.data, statesQuery.data, breakersQuery.data]);

  const app_name = (id: string) => apps.find((app) => app.integrationId === id)?.name ?? "التطبيق";
  const shownLines = lines.filter((line) => !appFilter || line.integrationId === appFilter);
  const visibleLines = showAll ? shownLines : shownLines.slice(0, FIRST_LINES);
  const failedTotal = groups.reduce((sum, group) => sum + group.events.length, 0);
  const paused = apps.filter((app) => app.paused);
  const waiting = apps.reduce((sum, app) => sum + app.waiting, 0);
  const lastRuns = [...new Map([...(runsQuery.data ?? [])].reverse().map((run) => [run.integration_id, run])).values()];

  const title =
    eventsQuery.isPending || eventsQuery.isError
      ? "حالة المزامنة"
      : failedTotal
        ? `${count_ar(failedTotal, UPDATE_FORMS)} لم يصل إلى التطبيقات`
        : paused.length
          ? `الإرسال إلى ${paused.map((app) => app.name).join(" و")} متوقف مؤقتًا`
          : waiting
            ? "تعديلاتك في الطريق إلى التطبيقات"
            : lines.length
              ? "كل تعديلاتك وصلت إلى التطبيقات"
              : "حالة المزامنة";

  const resend = async (group: FailedGroup) => {
    setBanner(null);
    setRetryingKey(group.key);
    const results = [];
    // One by one: the updates of one app share a lock on the server.
    for (const event of group.events) {
      results.push(
        await mutations.retryEvent.mutateAsync(event.id).then(
          () => true,
          () => false,
        ),
      );
    }
    setRetryingKey(null);
    const failed = results.filter((ok) => !ok).length;
    setBanner(
      failed
        ? { tone: "error", text: `تعذّرت إعادة إرسال ${failed} من ${results.length}. حدّث الصفحة ثم حاول مرة أخرى.` }
        : { tone: "success", text: `نعيد الإرسال إلى ${app_name(group.integrationId)} الآن. تظهر النتيجة هنا خلال لحظات.` },
    );
  };

  const differentDishes = [
    ...new Set(
      differences.flatMap((run) =>
        run.drifts.flatMap((drift) =>
          drift.entity_type === "MENU_ITEM" && typeof drift.entity_id === "string" ? [drift.entity_id] : [],
        ),
      ),
    ),
  ];

  const resend_menu = async () => {
    setResendingMenu(true);
    try {
      for (const menuItemId of differentDishes) {
        const integrationIds = (itemsQuery.data?.find((item) => item.id === menuItemId)?.partner_prices ?? [])
          .filter((app) => app.is_mapped)
          .map((app) => app.integration_id);
        await mutations.resyncItem.mutateAsync({ menuItemId, integrationIds });
      }
      setDifferences([]);
      setBanner({ tone: "success", text: "أرسلنا قائمتك من جديد. قارن مرة أخرى بعد لحظات للتأكد." });
    } catch {
      setBanner({ tone: "error", text: "تعذّر إرسال بعض الأصناف. حاول مرة أخرى." });
    } finally {
      setResendingMenu(false);
    }
  };

  const compare = async () => {
    setBanner(null);
    setDifferences([]);
    try {
      const result = await mutations.runReconcile.mutateAsync(undefined);
      const incomplete = result.filter((run) => run.status === "FAILED");
      setDifferences(result.filter((run) => run.status === "PARTIAL"));
      const different = result.reduce((sum, run) => sum + run.drifted_items_count + run.drifted_promotions_count, 0);
      setBanner(
        incomplete.length
          ? { tone: "error", text: `لم يرد ${incomplete.map((run) => run.source_name).join(" و")} على المقارنة. حاول بعد دقائق.` }
          : different
            ? null
            : { tone: "success", text: "اكتملت المقارنة. القائمة والأسعار في التطبيقات مطابقة لما هنا." },
      );
    } catch {
      setBanner({ tone: "error", text: "تعذّرت المقارنة مع التطبيقات الآن. حاول بعد دقائق." });
    }
  };

  return (
    <div className="space-y-5">
      {isManager ? <SectionTabs label="أقسام المزامنة وربط الأصناف" tabs={SYNC_SECTION_TABS} /> : null}

      <PageHeader
        title={title}
        description="الأسعار والتوفر والعروض وحالات الطلبات نرسلها إلى التطبيقات تلقائيًا فور تغييرها."
        actions={
          allowed.has("catalog.manage_prices") ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              isLoading={mutations.runReconcile.isPending}
              onClick={() => void compare()}
            >
              <GitCompare className="h-4 w-4" aria-hidden="true" />
              قارن مع التطبيقات الآن
            </Button>
          ) : null
        }
      />

      {banner ? (
        <div
          role={banner.tone === "error" ? "alert" : "status"}
          className={cn(
            "animate-ordura-panel flex items-center gap-2 rounded-[var(--primitive-radius-md)] border px-4 py-2.5 text-sm font-medium",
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

      {eventsQuery.isPending ? (
        <div role="status" aria-label="جارٍ تحميل حالة المزامنة" className="space-y-3">
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-64 w-full" />
        </div>
      ) : eventsQuery.isError ? (
        <ErrorState
          title="تعذّر تحميل حالة المزامنة"
          description="تأكد من اتصالك ثم أعد المحاولة."
          onRetry={() => void eventsQuery.refetch()}
          isRetrying={eventsQuery.isFetching}
        />
      ) : (
        <>
          {apps.length ? (
            <section aria-label="حالة كل تطبيق" className="grid gap-3 md:grid-cols-2">
              {apps.map((app) => {
                const run = lastRuns.find((entry) => entry.integration_id === app.integrationId);
                return (
                  <div
                    key={app.integrationId}
                    className="flex items-center gap-4 rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--comp-card-bg)] p-4"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="m-0 text-base font-bold">{app.name}</p>
                      <p
                        className={cn(
                          "m-0 text-sm",
                          app.state === "failed"
                            ? "text-[var(--color-status-danger-fg)]"
                            : app.state === "ok"
                              ? "text-[var(--color-status-success-fg)]"
                              : "text-[var(--color-text-secondary)]",
                        )}
                      >
                        {app_sentence(app)}
                      </p>
                      <p className="m-0 mt-1 text-xs text-[var(--color-text-muted)]">
                        {app.lastArrivedAt
                          ? `آخر ما وصله ${relative_time_ar(app.lastArrivedAt)}`
                          : app.state === "idle"
                            ? "يبدأ مع أول تعديل على صنف مربوط به"
                            : "لم يؤكد استلام شيء حتى الآن"}
                        {run && run.status === "COMPLETED" && run.drifted_items_count + run.drifted_promotions_count === 0
                          ? `، وطابق قائمتك ${relative_time_ar(run.created_at)}`
                          : ""}
                      </p>
                    </div>
                    <AppRoute app={app} />
                    <PartnerMonogram code={app.code} size="lg" />
                  </div>
                );
              })}
            </section>
          ) : null}

          {differences.length ? (
            <section
              role="status"
              className="animate-ordura-panel flex flex-wrap items-center justify-between gap-3 rounded-[var(--comp-card-radius)] border border-[var(--color-status-warning-border)] bg-[var(--comp-card-bg)] px-4 py-3"
            >
              <div className="min-w-0">
                <h2 className="m-0 text-base font-bold">
                  {`ما في ${differences.map((run) => run.source_name).join(" و")} يختلف عن قائمتك`}
                </h2>
                <p className="m-0 text-sm text-[var(--color-text-secondary)]">
                  {differentDishes.length
                    ? differentDishes.map((id) => names.get(id) ?? "صنف").join("، ")
                    : "الاختلاف في العروض. افتح صفحة العروض واحفظ العرض من جديد."}
                </p>
              </div>
              {differentDishes.length && allowed.has("catalog.manage_prices") ? (
                <Button type="button" size="sm" isLoading={resendingMenu} onClick={() => void resend_menu()}>
                  أرسل ما في قائمتك
                </Button>
              ) : null}
            </section>
          ) : null}

          {groups.length ? (
            <section
              aria-labelledby="sync-failed-title"
              className="rounded-[var(--comp-card-radius)] border border-[var(--color-status-danger-border)] bg-[var(--comp-card-bg)]"
            >
              <h2 id="sync-failed-title" className="m-0 border-b border-[var(--color-border-subtle)] px-4 py-3 text-base font-bold">
                لم يصل
              </h2>
              <ul className="m-0 list-none divide-y divide-[var(--color-border-subtle)] p-0">
                {groups.map((group) => (
                  <li key={group.key} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                    <div className="min-w-0">
                      <p className="m-0 text-sm font-bold">
                        {`${update_title(group.kind, group.events.map((event) => event.entity_id), names)} إلى ${app_name(group.integrationId)}`}
                      </p>
                      <p className="m-0 text-sm text-[var(--color-text-secondary)]">{group.reason}</p>
                    </div>
                    {can_resend(group.kind) ? (
                      <Button
                        type="button"
                        size="sm"
                        isLoading={retryingKey === group.key}
                        disabled={retryingKey !== null}
                        onClick={() => void resend(group)}
                      >
                        {retryingKey === group.key ? null : <RotateCcw className="h-4 w-4" aria-hidden="true" />}
                        أعد الإرسال
                      </Button>
                    ) : null}
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          <section
            aria-labelledby="sync-recent-title"
            className="rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--comp-card-bg)]"
          >
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--color-border-subtle)] px-4 py-3">
              <h2 id="sync-recent-title" className="m-0 text-base font-bold">
                آخر ما أرسلناه
              </h2>
              {apps.length > 1 && lines.length ? (
                <SegmentedChoice
                  label="التطبيق"
                  value={appFilter}
                  options={[{ value: "", label: "الكل" }, ...apps.map((app) => ({ value: app.integrationId, label: app.name }))]}
                  onChange={setAppFilter}
                />
              ) : null}
            </div>
            {shownLines.length === 0 ? (
              <EmptyState
                icon={<Activity aria-hidden="true" />}
                title="لم نرسل شيئًا بعد"
                description="غيّر سعر صنف أو توفره، ويظهر هنا متى وصل إلى كل تطبيق."
              />
            ) : (
              <ul className="m-0 list-none divide-y divide-[var(--color-border-subtle)] p-0">
                {visibleLines.map((line) => {
                  const meta = SYNC_STATUS_META[line.status] ?? { labelAr: line.status, variant: "neutral" as const };
                  return (
                    <li key={line.key} className="flex items-center gap-3 px-4 py-3">
                      <PartnerMonogram code={apps.find((app) => app.integrationId === line.integrationId)?.code ?? ""} size="sm" />
                      <div className="min-w-0 flex-1">
                        <p className="m-0 text-sm font-semibold break-words">
                          {update_title(line.kind, line.entityIds, names)}
                        </p>
                        <p className="m-0 text-xs text-[var(--color-text-muted)]">
                          {`إلى ${app_name(line.integrationId)}، ${relative_time_ar(line.at)}`}
                        </p>
                      </div>
                      {line.status === "UNMAPPED" && isManager ? (
                        <Link
                          to="/catalog/mappings"
                          className="text-sm font-semibold text-[var(--color-status-warning-fg)] underline underline-offset-4"
                        >
                          غير مربوط، اربطه
                        </Link>
                      ) : (
                        <Badge variant={meta.variant} dot>
                          {meta.labelAr}
                        </Badge>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
            {shownLines.length > FIRST_LINES ? (
              <div className="border-t border-[var(--color-border-subtle)] p-2 text-center">
                <Button type="button" variant="ghost" size="sm" onClick={() => setShowAll(!showAll)}>
                  {showAll ? "عرض الأحدث فقط" : `عرض الكل (${shownLines.length})`}
                </Button>
              </div>
            ) : null}
          </section>
        </>
      )}
    </div>
  );
}
