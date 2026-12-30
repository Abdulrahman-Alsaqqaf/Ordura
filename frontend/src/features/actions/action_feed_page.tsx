import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowUpLeft,
  CheckCircle2,
  Clock,
  Inbox,
  RefreshCw,
  ShieldAlert,
  Sparkles,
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
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="m-0 text-2xl font-bold text-[var(--color-text-primary)]">
              مركز القرار
            </h1>
            {env.dataMode !== "live" ? <Badge variant="info">معاينة</Badge> : null}
          </div>
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">
            توصيات وتنبيهات قابلة للتفسير تتطلب قرارًا بشريًا — لا يُنفّذ أي تغيير تلقائي على الأسعار أو التوفر أو الطلبات.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {branches.length > 0 ? (
            <Select
              aria-label="اختيار الفرع لمركز القرار"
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
          ) : null}
          <Button
            type="button"
            variant="outline"
            size="sm"
            isLoading={feedQuery.isFetching}
            onClick={() => void feedQuery.refetch()}
          >
            {!feedQuery.isFetching ? <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> : null}
            تحديث
          </Button>
        </div>
      </header>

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

          {/* Counts & Filters */}
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-surface)] px-3.5 py-2.5 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="warning">بانتظار قرار: {feedQuery.data.counts.pending}</Badge>
              <Badge variant="info">تمت المراجعة: {feedQuery.data.counts.reviewed}</Badge>
              <Badge variant="success">مقبول: {feedQuery.data.counts.accepted}</Badge>
              <Badge variant="neutral">
                مخفي مؤقتًا: {feedQuery.data.suppressed_cooldown_count}
              </Badge>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Select
                aria-label="تصفية حسب الحالة"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="h-8 text-xs"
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
                value={typeFilter}
                onChange={(e) => setTypeFilter(e.target.value)}
                className="h-8 text-xs"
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
              icon={<Sparkles className="h-6 w-6" aria-hidden="true" />}
              title="لا توجد بطاقات قرار مطابقة"
              description="لا توجد تنبيهات أو توصيات مفتوحة حاليًا ضمن المرشحات المختارة."
            />
          ) : (
            <div className="space-y-3">
              {feedQuery.data.items.map((item) => {
                const statusMeta = DECISION_STATUS_META[item.status] ?? {
                  labelAr: item.status,
                  variant: "neutral" as const,
                };
                const routeLabel = TARGET_ROUTE_LABELS_AR[item.target_route] ?? "فتح الشاشة المرتبطة";
                return (
                  <Card
                    key={item.id}
                    data-testid={`decision-card-${item.decision_type}`}
                    className={cn(
                      item.decision_type === "NEGATIVE_MARGIN" &&
                        item.status === "PENDING" &&
                        "border-[var(--color-status-danger-border)]",
                      item.decision_type === "SILENT_OUT_OF_STOCK" &&
                        item.status === "PENDING" &&
                        "border-[var(--color-status-warning-border)]",
                    )}
                  >
                    <CardContent className="space-y-3 p-4 text-xs">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <Badge variant={item.decision_type === "NEGATIVE_MARGIN" ? "danger" : "brand"}>
                              {DECISION_TYPE_LABELS_AR[item.decision_type] ?? item.decision_type}
                            </Badge>
                            <Badge variant={statusMeta.variant} dot>
                              {statusMeta.labelAr}
                            </Badge>
                            <Badge variant="neutral">{priority_label_ar(item.priority_score)}</Badge>
                            {item.engine_type === "RULES_FIRST_V1" || item.decision_type === "PROMO_RECOMMENDATION" ? (
                              <Badge variant="info">توصية تشغيلية</Badge>
                            ) : null}
                            {item.guardrail_status ? (
                              <Badge variant={item.guardrail_status === "MARGIN_SAFE" ? "success" : "warning"}>
                                {item.guardrail_status === "MARGIN_SAFE"
                                  ? "هامش آمن تحفظيًا"
                                  : "يتطلب مراجعة الهامش"}
                              </Badge>
                            ) : null}
                          </div>
                          <h2 className="m-0 text-sm font-bold text-[var(--color-text-primary)]">
                            {item.title_ar}
                          </h2>
                          {item.supported_partners?.length || item.unsupported_partners?.length ? (
                            <p className="m-0 text-[11px] text-[var(--color-text-muted)]">
                              {item.supported_partners?.length
                                ? `شركاء مدعومون: ${item.supported_partners.join("، ")}`
                                : ""}
                              {item.unsupported_partners?.length
                                ? ` · قدرات غير مدعومة للجدولة: ${item.unsupported_partners.join("، ")}`
                                : ""}
                            </p>
                          ) : null}
                        </div>
                        <span className="inline-flex items-center gap-1 text-[11px] text-[var(--color-text-muted)]">
                          <Clock className="h-3 w-3" aria-hidden="true" />
                          {age_label_ar(item.age_hours)}
                        </span>
                      </div>

                      <p className="m-0 leading-relaxed text-[var(--color-text-primary)]">
                        {item.summary_ar}
                      </p>

                      <div className="grid grid-cols-1 gap-2 rounded-[var(--primitive-radius-sm)] bg-[var(--color-bg-subtle)] p-2.5 md:grid-cols-2">
                        <div>
                          <span className="font-bold text-[var(--color-text-secondary)]">السبب: </span>
                          <span>{item.reason_ar}</span>
                        </div>
                        <div>
                          <span className="font-bold text-[var(--color-text-secondary)]">الأثر المتوقع: </span>
                          <span>{item.expected_impact_ar}</span>
                        </div>
                      </div>

                      {item.cooldown_until ? (
                        <p className="m-0 text-[11px] text-[var(--color-text-muted)]">
                          في فترة تهدئة حتى {format_datetime_ar(item.cooldown_until)} ({item.cooldown_days} يومًا).
                        </p>
                      ) : null}

                      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--color-border-subtle)] pt-2.5">
                        <Link
                          to={item.target_route}
                          className="inline-flex items-center gap-1 font-semibold text-[var(--color-text-brand)] hover:underline"
                        >
                          {routeLabel}
                          <ArrowUpLeft className="h-3.5 w-3.5" aria-hidden="true" />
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
                              variant="outline"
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
                              variant="destructive"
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
                    </CardContent>
                  </Card>
                );
              })}
            </div>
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
