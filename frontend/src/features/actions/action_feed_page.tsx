import { PageHeader } from "@/components/layout/page_header";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  Inbox,
  ShieldAlert,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { is_api_error } from "@/api/api_error";
import type { ActOnDecisionRequest, ActionFeedItemDTO } from "@/api/api_types";
import { use_api_client, use_runtime_env } from "@/app/api_client_context";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  DecisionActionDialog,
  type DialogActionMode,
} from "@/features/actions/decision_action_dialog";
import { OwnerDailyBriefCard } from "@/features/actions/owner_daily_brief_card";
import { use_auth } from "@/features/auth/auth_context";
import { trainingBranchId } from "@/features/forecasting/connected_history";
import { use_branches_query } from "@/features/orders/use_orders_queries";
import { cn } from "@/lib/cn";
import { format_datetime_ar } from "@/lib/format_datetime";

const DECISION_TYPE_LABELS_AR: Record<string, string> = {
  DEMAND_ANOMALY: "شذوذ طلب",
  OPERATIONAL_DISRUPTION: "انقطاع تشغيلي",
  SILENT_OUT_OF_STOCK: "احتمال نفاد صامت",
  NEGATIVE_MARGIN: "هامش سالب",
  WEAK_MARGIN: "هامش ضعيف",
  MAPPING_GAP: "فجوة ربط كتالوج",
  PEAK_READINESS: "استعداد للذروة",
  PROMO_RECOMMENDATION: "توصية عرض",
};

const DECISION_STATUS_META: Record<
  string,
  { readonly labelAr: string; readonly variant: "brand" | "success" | "warning" | "danger" | "neutral" | "info" }
> = {
  PENDING: { labelAr: "بانتظار قرار", variant: "warning" },
  REVIEWED: { labelAr: "تمت المراجعة", variant: "info" },
  ACCEPTED: { labelAr: "مقبول", variant: "success" },
  DISMISSED: { labelAr: "مرفوض", variant: "neutral" },
  SNOOZED: { labelAr: "مؤجل", variant: "neutral" },
  RESOLVED: { labelAr: "محلول", variant: "success" },
  FALSE_ALARM: { labelAr: "إنذار غير دقيق", variant: "neutral" },
};

const TARGET_ROUTE_LABELS_AR: Record<string, string> = {
  "/catalog/sync": "فتح مراقب المزامنة",
  "/catalog/pricing": "مراجعة سعر الشريك",
  "/catalog/mappings": "مراجعة ربط الأصناف",
  "/forecasting": "فتح التوقعات والأداء",
  "/cashier": "فتح واجهة الكاشير",
  "/orders": "مراجعة الطلبات",
  "/integrations": "مراجعة القنوات النشطة",
  "/catalog/promotions": "معاينة العرض والموافقة",
};

export function priority_label_ar(score: number | string): string {
  const value = Number(score);
  return value >= 75 ? "أولوية عالية" : value >= 45 ? "أولوية متوسطة" : "أولوية عادية";
}

export function age_label_ar(hours: number | string): string {
  const value = Number(hours);
  if (value < 1) return `منذ ${Math.max(1, Math.round(value * 60))} د`;
  if (value < 48) return `منذ ${Math.round(value)} س`;
  return `منذ ${Math.round(value / 24)} يوم`;
}

/**
 * **ORDURA Action Feed (`/actions`)** — Second & final Intelligence screen (`ORD-IE-REQ-001 v0.3`).
 * - Shows deterministic 4-line Arabic Owner Daily Brief + prioritized explainable action cards.
 * - Strictly human-in-the-loop: NEVER mutates `is_available`, prices, promotions, or orders automatically.
 * - Keeps `/catalog/sync` as the sole home for technical Outbox details (link only).
 * - Errors stay strictly isolated inside `/actions` without impacting other screens.
 */
export function ActionFeedPage() {
  const { user } = use_auth();
  const env = use_runtime_env();
  const client = use_api_client();
  const queryClient = useQueryClient();

  const isAllowed = user?.role === "RESTAURANT_ADMIN" || user?.role === "BRANCH_SUPERVISOR";
  const branchesQuery = use_branches_query();
  const branches = branchesQuery.data ?? [];

  const [branchId, setBranchId] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [typeFilter, setTypeFilter] = useState("");
  const [dialogItem, setDialogItem] = useState<ActionFeedItemDTO | null>(null);
  const [dialogMode, setDialogMode] = useState<DialogActionMode | null>(null);
  const [banner, setBanner] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  useEffect(() => {
    if (!branchId && branches.length > 0) {
      setBranchId(branches[0]!.id);
    }
  }, [branches, branchId]);

  const activeBranchId = branchId || branches[0]?.id || "";
  const scopedTrainingBranchId = trainingBranchId(user);
  const includeTraining = Boolean(
    scopedTrainingBranchId && activeBranchId && activeBranchId === scopedTrainingBranchId,
  );
  const feedKey = [
    "m2b-action-feed",
    user?.tenant_id,
    user?.id,
    activeBranchId,
    statusFilter || "all",
    typeFilter || "all",
    includeTraining,
  ] as const;

  const feedQuery = useQuery({
    queryKey: feedKey,
    queryFn: ({ signal }) =>
      client.get_action_feed!(
        {
          branch_id: activeBranchId,
          ...(statusFilter ? { status: statusFilter as NonNullable<Parameters<NonNullable<typeof client.get_action_feed>>[0]["status"]> } : {}),
          ...(typeFilter ? { decision_type: typeFilter } : {}),
          ...(includeTraining ? { include_training: true } : {}),
        },
        { signal },
      ),
    enabled: isAllowed && Boolean(activeBranchId) && Boolean(client.get_action_feed),
    retry: false,
  });

  const actMutation = useMutation({
    mutationFn: (vars: { decisionId: string; payload: ActOnDecisionRequest }) =>
      client.act_on_decision!(vars.decisionId, vars.payload),
    onSuccess: (res) => {
      setDialogItem(null);
      setDialogMode(null);
      void queryClient.invalidateQueries({ queryKey: ["m2b-action-feed"] });
      setBanner({
        tone: "success",
        text: `تم تسجيل قرارك (${DECISION_STATUS_META[res.item.status]?.labelAr ?? res.item.status}) وحفظه في سجل التدقيق.`,
      });
    },
    onError: (err) => {
      setBanner({
        tone: "error",
        text: is_api_error(err) ? err.detail || "تعذّر حفظ القرار." : "تعذّر حفظ القرار.",
      });
    },
  });

  if (!isAllowed) {
    return (
      <Card data-testid="action-feed-forbidden">
        <CardContent className="flex items-start gap-3 p-5 text-sm">
          <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-[var(--color-status-warning-fg)]" aria-hidden="true" />
          <p className="m-0 text-[var(--color-text-secondary)]">
            مركز القرار متاح لمدير المطعم ومشرف الفرع فقط، ولا يُعرض لحساب الكاشير.
          </p>
        </CardContent>
      </Card>
    );
  }

  const triggerQuickAction = (item: ActionFeedItemDTO, toStatus: ActOnDecisionRequest["to_status"]) => {
    setBanner(null);
    actMutation.mutate({ decisionId: item.id, payload: { to_status: toStatus } });
  };

  return (
    <div className="space-y-5" data-testid="action-feed-page">
      <PageHeader
        title="مركز القرار"
        description="تنبيهات وتوصيات تنتظر قرارك. لا يتغير سعر ولا توفر ولا طلب قبل موافقتك."
        badge={env.dataMode !== "live" ? <Badge variant="info">معاينة</Badge> : null}
        isRefreshing={feedQuery.isFetching}
        onRefresh={() => void feedQuery.refetch()}
        actions={
          branches.length > 1 ? (
            <Select
              aria-label="اختيار الفرع لمركز القرار"
              wrapperClassName="w-44"
              value={activeBranchId}
              onChange={(e) => {
                setBranchId(e.target.value);
                setBanner(null);
              }}
              className="h-9 text-xs"
            >
              {branches.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </Select>
          ) : null
        }
      />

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
            <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
          )}
          <span>{banner.text}</span>
        </div>
      ) : null}

      {branchesQuery.isPending || (activeBranchId && feedQuery.isPending) ? (
        <div className="space-y-3" aria-busy="true">
          <Skeleton className="h-36 w-full" />
          <Skeleton className="h-28 w-full" />
          <Skeleton className="h-28 w-full" />
        </div>
      ) : branchesQuery.isError ? (
        <ErrorState
          title="تعذّر تحميل الفروع"
          description="تحقق من الاتصال ثم أعد المحاولة."
          onRetry={() => void branchesQuery.refetch()}
        />
      ) : !activeBranchId ? (
        <EmptyState
          icon={<Inbox className="h-6 w-6" aria-hidden="true" />}
          title="لا توجد فروع متاحة"
          description="أضف فرعًا أو تواصل مع مدير المطعم لإسناد فرع لحسابك."
        />
      ) : feedQuery.isError ? (
        is_api_error(feedQuery.error) && feedQuery.error.status === 403 ? (
          <Card data-testid="action-feed-forbidden">
            <CardContent className="flex items-start gap-3 p-5 text-sm">
              <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-[var(--color-status-warning-fg)]" aria-hidden="true" />
              <p className="m-0 text-[var(--color-text-secondary)]">
                لا تملك صلاحية عرض مركز القرار لهذا الفرع.
              </p>
            </CardContent>
          </Card>
        ) : (
          <ErrorState
            title="تعذّر تحميل مركز القرار حاليًا"
            description="تعذّر تحميل التوصيات حاليًا. يُرجى المحاولة مجددًا بعد لحظات."
            onRetry={() => void feedQuery.refetch()}
          />
        )
      ) : feedQuery.data ? (
        <>
          <OwnerDailyBriefCard brief={feedQuery.data.owner_daily_brief} />

          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="m-0 text-sm text-[var(--color-text-secondary)]">
              <strong className="text-base text-[var(--color-text-primary)]">
                بانتظار قرار: {feedQuery.data.counts.pending}
              </strong>
              <span className="ms-3">
                راجعت {feedQuery.data.counts.reviewed}، وقبلت {feedQuery.data.counts.accepted}
                {feedQuery.data.suppressed_cooldown_count > 0
                  ? `، ومخفي مؤقتًا ${feedQuery.data.suppressed_cooldown_count}`
                  : ""}
              </span>
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <Select
                aria-label="تصفية حسب الحالة"
                wrapperClassName="w-36"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="h-9 text-xs"
              >
                <option value="">كل الحالات</option>
                <option value="PENDING">بانتظار قرار</option>
                <option value="REVIEWED">تمت المراجعة</option>
                <option value="ACCEPTED">مقبول</option>
                <option value="DISMISSED">مرفوض</option>
                <option value="SNOOZED">مؤجل</option>
                <option value="RESOLVED">محلول</option>
                <option value="FALSE_ALARM">إنذار غير دقيق</option>
              </Select>
              <Select
                aria-label="تصفية حسب النوع"
                wrapperClassName="w-44"
                value={typeFilter}
                onChange={(e) => setTypeFilter(e.target.value)}
                className="h-9 text-xs"
              >
                <option value="">كل الأنواع</option>
                {Object.entries(DECISION_TYPE_LABELS_AR).map(([code, label]) => (
                  <option key={code} value={code}>
                    {label}
                  </option>
                ))}
              </Select>
            </div>
          </div>

          {feedQuery.data.items.length === 0 ? (
            <EmptyState
              icon={<Inbox className="h-6 w-6" aria-hidden="true" />}
              title="لا شيء ينتظر قرارك"
              description="غيّر الحالة أو النوع لعرض القرارات السابقة."
            />
          ) : (
            <ul className="m-0 list-none divide-y divide-[var(--color-border-default)] rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] p-0">
              {feedQuery.data.items.map((item) => {
                const statusMeta = DECISION_STATUS_META[item.status] ?? {
                  labelAr: item.status,
                  variant: "neutral" as const,
                };
                const routeLabel = TARGET_ROUTE_LABELS_AR[item.target_route] ?? "فتح الشاشة المرتبطة";
                return (
                  <li key={item.id} data-testid={`decision-card-${item.decision_type}`} className="space-y-3 p-4 sm:p-5">
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                          <h2 className="m-0 text-base font-bold text-[var(--color-text-primary)]">
                            {item.title_ar}
                          </h2>
                          <span className="text-xs text-[var(--color-text-secondary)]">
                            {priority_label_ar(item.priority_score)}، {age_label_ar(item.age_hours)}
                          </span>
                        </div>
                        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-[var(--color-text-secondary)]">
                          <span className={cn(item.decision_type === "NEGATIVE_MARGIN" && "font-semibold text-[var(--color-status-danger-fg)]")}>
                            {DECISION_TYPE_LABELS_AR[item.decision_type] ?? item.decision_type}
                          </span>
                          <Badge variant={statusMeta.variant} dot>
                            {statusMeta.labelAr}
                          </Badge>
                          {item.guardrail_status ? (
                            <Badge variant={item.guardrail_status === "MARGIN_SAFE" ? "success" : "warning"} dot>
                              {item.guardrail_status === "MARGIN_SAFE" ? "الربح محفوظ" : "راجع الربح أولًا"}
                            </Badge>
                          ) : null}
                        </div>
                      </div>

                      <div className="max-w-[75ch] space-y-1 text-sm leading-relaxed">
                        <p className="m-0 text-[var(--color-text-primary)]">
                          {item.summary_ar}
                          {item.reason_ar !== item.summary_ar ? ` ${item.reason_ar}` : ""}
                        </p>
                        <p className="m-0 font-medium text-[var(--color-text-primary)]">{item.expected_impact_ar}</p>
                        {item.supported_partners?.length ? (
                          <p className="m-0 text-[var(--color-text-secondary)]">
                            يُطبّق في: {item.supported_partners.join("، ")}
                          </p>
                        ) : null}
                        {item.unsupported_partners?.length ? (
                          <p className="m-0 text-[var(--color-text-secondary)]">
                            لا يدعم الجدولة: {item.unsupported_partners.join("، ")}
                          </p>
                        ) : null}
                      </div>

                      {item.cooldown_until ? (
                        <p className="m-0 text-[11px] text-[var(--color-text-muted)]">
                          لن يتكرر قبل {format_datetime_ar(item.cooldown_until)} ({item.cooldown_days} يومًا).
                        </p>
                      ) : null}

                      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                        <Link
                          to={item.target_route}
                          className="text-sm font-semibold text-[var(--color-text-brand)] hover:underline"
                        >
                          {routeLabel}
                        </Link>

                        <div className="flex flex-wrap items-center gap-1.5">
                          {item.allowed_actions.includes("ACCEPTED") && item.status !== "ACCEPTED" ? (
                            <Button
                              type="button"
                              size="sm"
                              variant="primary"
                              disabled={actMutation.isPending}
                              onClick={() => triggerQuickAction(item, "ACCEPTED")}
                            >
                              قبول
                            </Button>
                          ) : null}
                          {item.allowed_actions.includes("REVIEWED") && item.status === "PENDING" ? (
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              disabled={actMutation.isPending}
                              onClick={() => triggerQuickAction(item, "REVIEWED")}
                            >
                              تمت المراجعة
                            </Button>
                          ) : null}
                          {item.allowed_actions.includes("SNOOZED") ? (
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              disabled={actMutation.isPending}
                              onClick={() => {
                                setDialogItem(item);
                                setDialogMode("SNOOZED");
                              }}
                            >
                              تأجيل
                            </Button>
                          ) : null}
                          {item.allowed_actions.includes("DISMISSED") ? (
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              disabled={actMutation.isPending}
                              onClick={() => {
                                setDialogItem(item);
                                setDialogMode("DISMISSED");
                              }}
                            >
                              رفض
                            </Button>
                          ) : null}
                          {item.allowed_actions.includes("FALSE_ALARM") && item.status !== "FALSE_ALARM" ? (
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              disabled={actMutation.isPending}
                              onClick={() => triggerQuickAction(item, "FALSE_ALARM")}
                            >
                              إنذار غير دقيق
                            </Button>
                          ) : null}
                        </div>
                      </div>
                  </li>
                );
              })}
            </ul>
          )}
        </>
      ) : null}

      <DecisionActionDialog
        item={dialogItem}
        mode={dialogMode}
        isPending={actMutation.isPending}
        onClose={() => {
          setDialogItem(null);
          setDialogMode(null);
        }}
        onSubmit={(payload) => {
          if (!dialogItem) return;
          setBanner(null);
          actMutation.mutate({ decisionId: dialogItem.id, payload });
        }}
      />
    </div>
  );
}
