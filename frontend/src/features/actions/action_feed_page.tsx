import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Inbox, ShieldAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { is_api_error } from "@/api/api_error";
import type { ActOnDecisionRequest, ActionFeedItemDTO, ActionFeedResponse } from "@/api/api_types";
import { use_api_client, use_runtime_env } from "@/app/api_client_context";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { PageHeader } from "@/components/layout/page_header";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { SegmentedChoice } from "@/components/ui/segmented_choice";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { trainingBranchId } from "@/features/forecasting/connected_history";
import { use_branches_query } from "@/features/orders/use_orders_queries";
import { cn } from "@/lib/cn";
import { DecisionHistory, DecisionProgress, DecisionQueue } from "./decision_lists";
import { DecisionStage } from "./decision_stage";
import { is_today_in_sanaa, OUTCOME_AR } from "./decision_text";
import { use_resend_updates } from "./use_resend_updates";

/** How long the finished card stays before the next one, matching .decision-stage in globals.css. */
const LEAVE_MS = 1050;
const REFRESH_MS = 60_000;
/** The sending worker needs a moment before the feed can tell which updates arrived. */
const RECHECK_MS = 5_000;

type ToStatus = ActOnDecisionRequest["to_status"];

interface Leaving {
  readonly id: string;
  readonly outcome: ToStatus;
  /** The queue as it was, so the row can close in place. */
  readonly queue: readonly ActionFeedItemDTO[];
}

interface Notice {
  readonly tone: "success" | "error";
  readonly text: string;
  readonly undo?: ActionFeedItemDTO;
}

function use_minute_clock(): number {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

function Forbidden({ text }: { readonly text: string }) {
  return (
    <Card data-testid="action-feed-forbidden">
      <CardContent className="flex items-start gap-3 p-5 text-sm">
        <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-[var(--color-status-warning-fg)]" aria-hidden="true" />
        <p className="m-0 text-[var(--color-text-secondary)]">{text}</p>
      </CardContent>
    </Card>
  );
}

function AllDone() {
  return (
    <section className="flex flex-col items-center rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)] px-6 py-16 text-center">
      <svg viewBox="0 0 64 64" className="decision-done" aria-hidden="true">
        <circle cx="32" cy="32" r="28" pathLength={1} />
        <path d="M20 33.5 28.5 42 45 24" pathLength={1} />
      </svg>
      <h2 className="m-0 mt-5 text-2xl font-bold">لا شيء ينتظر قرارك</h2>
      <p className="m-0 mt-2 max-w-[44ch] text-base leading-relaxed text-[var(--color-text-secondary)]">
        نتابع الطلبات والأسعار والتطبيقات، وسيظهر هنا أي أمر يحتاج إليك.
      </p>
    </section>
  );
}

/**
 * Decision centre (`/actions`): one decision at a time, with its numbers drawn and one clear next step.
 * Nothing changes a price, an item or an order from here. "Send again" only repeats updates the
 * restaurant already made.
 */
export function ActionFeedPage() {
  const { user } = use_auth();
  const env = use_runtime_env();
  const client = use_api_client();
  const queryClient = useQueryClient();
  const now = use_minute_clock();

  const isAllowed = user?.role === "RESTAURANT_ADMIN" || user?.role === "BRANCH_SUPERVISOR";
  const branchesQuery = use_branches_query();
  const branches = branchesQuery.data ?? [];

  const [branchId, setBranchId] = useState("");
  const [view, setView] = useState<"open" | "history">("open");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [leaving, setLeaving] = useState<Leaving | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const { progress: resendProgress, resend, clear: clearResend } = use_resend_updates();

  const activeBranchId = branchId || branches[0]?.id || "";
  const includeTraining = Boolean(activeBranchId) && activeBranchId === trainingBranchId(user);
  const feedKey = ["m2b-action-feed", user?.tenant_id, user?.id, activeBranchId, includeTraining] as const;

  const feedQuery = useQuery({
    queryKey: feedKey,
    queryFn: ({ signal }) =>
      client.get_action_feed!(
        { branch_id: activeBranchId, ...(includeTraining ? { include_training: true } : {}) },
        { signal },
      ),
    enabled: isAllowed && Boolean(activeBranchId) && Boolean(client.get_action_feed),
    refetchInterval: REFRESH_MS,
    retry: false,
  });

  const items = feedQuery.data?.items ?? [];
  const open = items.filter((item) => item.status === "PENDING");
  const history = items
    .filter((item) => item.status !== "PENDING")
    .sort((a, b) => Date.parse(b.last_acted_at ?? b.updated_at) - Date.parse(a.last_acted_at ?? a.updated_at));
  const doneToday = history.filter((item) => is_today_in_sanaa(item.last_acted_at, now)).length;

  const queue = leaving?.queue ?? open;
  const active = queue.find((item) => item.id === (leaving?.id ?? selectedId)) ?? queue[0];

  useEffect(() => {
    if (!leaving) return;
    const timer = window.setTimeout(() => {
      const index = leaving.queue.findIndex((item) => item.id === leaving.id);
      setSelectedId((leaving.queue[index + 1] ?? leaving.queue[index - 1])?.id ?? null);
      setLeaving(null);
    }, LEAVE_MS);
    return () => window.clearTimeout(timer);
  }, [leaving]);

  /** This page, the number in the menu and the overview all count the same decisions. */
  const refreshDecisions = () => {
    for (const key of ["m2b-action-feed", "shell-action-count", "dashboard-action-summary"]) {
      void queryClient.invalidateQueries({ queryKey: [key] });
    }
  };

  const actMutation = useMutation({
    mutationFn: ({ item, payload }: { item: ActionFeedItemDTO; payload: ActOnDecisionRequest }) =>
      client.act_on_decision!(item.id, payload),
    onSuccess: (response, { item, payload }) => {
      const isUndo = payload.to_status === "PENDING";
      if (isUndo) {
        setSelectedId(item.id);
        setView("open");
        setNotice({ tone: "success", text: `عاد «${item.title_ar}» إلى القائمة.` });
      } else {
        setLeaving({ id: item.id, outcome: payload.to_status, queue: open });
        setNotice({ tone: "success", text: `${item.title_ar}: ${OUTCOME_AR[payload.to_status]}.`, undo: item });
      }
      // The answer has no figures, so only its status side replaces what is on the page.
      queryClient.setQueryData<ActionFeedResponse>(feedKey, (feed) =>
        feed && {
          ...feed,
          items: feed.items.map((row) => (row.id === item.id ? { ...response.item, evidence: row.evidence } : row)),
        },
      );
      refreshDecisions();
    },
    onError: (error) => {
      setNotice({ tone: "error", text: (is_api_error(error) && error.detail) || "تعذّر حفظ قرارك. حاول مرة أخرى." });
    },
  });

  const act = (item: ActionFeedItemDTO, payload: ActOnDecisionRequest) => {
    setNotice(null);
    actMutation.mutate({ item, payload });
  };

  const select = (id: string) => {
    setSelectedId(id);
    // On a phone the list sits under the card, so bring the card back into view.
    if (window.matchMedia?.("(max-width: 63.99rem)").matches) {
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  };

  const handleResend = async (item: ActionFeedItemDTO) => {
    setNotice(null);
    try {
      const { sent, failed } = await resend(item.id, activeBranchId);
      if (sent === 0 && failed > 0) {
        setNotice({ tone: "error", text: "تعذّرت إعادة الإرسال. راجع أسباب الفشل ثم حاول مرة أخرى." });
        return;
      }
      setNotice({
        tone: "success",
        text: `أُعيد الإرسال${failed > 0 ? `، وتعذّر منها ${failed}` : ""}. يختفي هذا التنبيه عندما تؤكد التطبيقات الاستلام.`,
      });
      window.setTimeout(() => {
        clearResend();
        refreshDecisions();
      }, RECHECK_MS);
    } catch {
      setNotice({ tone: "error", text: "تعذّرت إعادة الإرسال. تحقق من الاتصال ثم حاول مرة أخرى." });
    }
  };

  if (!isAllowed) {
    return <Forbidden text="مركز القرار متاح لمدير المطعم ومشرف الفرع فقط، ولا يُعرض لحساب الكاشير." />;
  }

  const canResend = user?.role === "RESTAURANT_ADMIN";

  return (
    <div className="space-y-5" data-testid="action-feed-page">
      <PageHeader
        title="مركز القرار"
        badge={env.dataMode !== "live" ? <Badge variant="info">معاينة</Badge> : null}
        isRefreshing={feedQuery.isFetching}
        onRefresh={() => void feedQuery.refetch()}
        actions={
          <>
            {branches.length > 1 ? (
              <Select
                aria-label="اختيار الفرع لمركز القرار"
                wrapperClassName="w-44"
                value={activeBranchId}
                onChange={(event) => {
                  setBranchId(event.target.value);
                  setSelectedId(null);
                  setLeaving(null);
                  setNotice(null);
                }}
                className="h-9 text-xs"
              >
                {branches.map((branch) => (
                  <option key={branch.id} value={branch.id}>
                    {branch.name}
                  </option>
                ))}
              </Select>
            ) : null}
            {history.length > 0 ? (
              <SegmentedChoice
                label="القرارات المعروضة"
                options={[
                  { value: "open", label: "تنتظرك" },
                  { value: "history", label: "السابقة" },
                ]}
                value={view}
                onChange={setView}
              />
            ) : null}
          </>
        }
      />

      {notice ? (
        <div
          key={notice.text}
          role={notice.tone === "error" ? "alert" : "status"}
          className={cn(
            "animate-ordura-scale-in flex min-h-11 items-center gap-3 rounded-[var(--primitive-radius-sm)] border px-4 py-1.5 text-sm font-medium",
            notice.tone === "success"
              ? "border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] text-[var(--color-status-success-fg)]"
              : "border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]",
          )}
        >
          {notice.tone === "success" ? <Check className="h-4 w-4 shrink-0" aria-hidden="true" /> : null}
          <span>{notice.text}</span>
          {notice.undo?.allowed_actions.includes("PENDING") ? (
            <button
              type="button"
              disabled={actMutation.isPending || leaving !== null}
              onClick={() => act(notice.undo!, { to_status: "PENDING" })}
              className="ms-auto min-h-8 cursor-pointer px-2 font-bold underline underline-offset-4 pointer-coarse:min-h-11"
            >
              تراجع
            </button>
          ) : null}
        </div>
      ) : null}

      {branchesQuery.isPending || (activeBranchId && feedQuery.isPending) ? (
        <div className="grid gap-5 lg:grid-cols-[18rem_1fr]" aria-busy="true">
          <Skeleton className="h-72 w-full max-lg:order-2" />
          <Skeleton className="h-96 w-full" />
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
      ) : feedQuery.isError && !feedQuery.data ? (
        is_api_error(feedQuery.error) && feedQuery.error.status === 403 ? (
          <Forbidden text="لا تملك صلاحية عرض مركز القرار لهذا الفرع." />
        ) : (
          <ErrorState
            title="تعذّر تحميل مركز القرار حاليًا"
            description="تعذّر تحميل التوصيات حاليًا. يُرجى المحاولة مجددًا بعد لحظات."
            onRetry={() => void feedQuery.refetch()}
          />
        )
      ) : view === "history" && history.length > 0 ? (
        <DecisionHistory
          items={history}
          now={now}
          isSaving={actMutation.isPending}
          onRestore={(item) => act(item, { to_status: "PENDING" })}
        />
      ) : !active ? (
        <AllDone />
      ) : (
        <div className={cn("grid items-start gap-5", queue.length > 1 && "lg:grid-cols-[18rem_1fr]")}>
          {/* With one decision left the list would only repeat it. */}
          {queue.length > 1 ? (
            <div className="contents lg:block lg:space-y-4">
              <DecisionProgress done={doneToday} left={open.length} />
              <div className="max-lg:order-3">
                <DecisionQueue
                  items={queue}
                  activeId={active.id}
                  leavingId={leaving?.id ?? null}
                  now={now}
                  onSelect={select}
                />
              </div>
            </div>
          ) : null}
          <DecisionStage
            key={active.id}
            item={active}
            restaurantName={user?.tenant_name}
            now={now}
            isSaving={actMutation.isPending}
            outcome={leaving?.outcome ?? null}
            resend={resendProgress?.itemId === active.id ? resendProgress : null}
            onAct={(payload) => act(active, payload)}
            onResend={canResend && active.evidence?.kind === "UNSENT" ? () => void handleResend(active) : null}
          />
        </div>
      )}
    </div>
  );
}
