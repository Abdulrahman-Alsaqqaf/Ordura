import { Check } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import type { ActOnDecisionRequest, ActionFeedItemDTO } from "@/api/api_types";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import { relative_time_ar } from "@/lib/relative_time";
import { DecisionFigure } from "./decision_figure";
import { decision_sentences, decision_wording, decline_choices, OUTCOME_AR, reminder_choices } from "./decision_text";
import type { ResendProgress } from "./use_resend_updates";

export interface DecisionStageProps {
  readonly item: ActionFeedItemDTO;
  readonly restaurantName?: string | null;
  readonly now: number;
  readonly isSaving: boolean;
  /** The choice just made on this decision, while the card is leaving. */
  readonly outcome: ActOnDecisionRequest["to_status"] | null;
  readonly resend: ResendProgress | null;
  readonly onAct: (request: ActOnDecisionRequest) => void;
  readonly onResend: (() => void) | null;
}

/** The decision being looked at: what happened, its numbers drawn, and what can be done about it. */
export function DecisionStage({
  item,
  restaurantName,
  now,
  isSaving,
  outcome,
  resend,
  onAct,
  onResend,
}: DecisionStageProps) {
  const [panel, setPanel] = useState<"later" | "decline" | null>(null);
  const wording = decision_wording(item);
  const { what, next } = decision_sentences(item);
  const doneStatus = item.allowed_actions.includes("ACCEPTED") ? "ACCEPTED" : "REVIEWED";
  const isBusy = isSaving || outcome !== null || Boolean(resend?.running);
  const goLeads = wording.lead === "go" && !onResend;
  const figure = item.evidence ? (
    <DecisionFigure item={item} restaurantName={restaurantName} now={now} sent={resend?.sent ?? 0} />
  ) : null;

  return (
    <article
      data-testid={`decision-card-${item.decision_type}`}
      data-leaving={outcome !== null || undefined}
      aria-labelledby={`decision-${item.id}`}
      className="decision-stage relative overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--comp-card-border)] bg-[var(--comp-card-bg)]"
    >
      <div className={cn("grid lg:min-h-96", figure && "lg:grid-cols-[1fr_1.1fr]")}>
        <div className="flex flex-col justify-center p-5 sm:p-7">
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">
            {wording.area}، {relative_time_ar(item.created_at, now)}
          </p>
          <h2
            id={`decision-${item.id}`}
            className="m-0 mt-2 text-2xl leading-snug font-bold text-balance text-[var(--color-text-primary)] sm:text-[1.75rem]"
          >
            {item.title_ar}
          </h2>
          <p className="m-0 mt-3 max-w-[52ch] text-base leading-relaxed text-[var(--color-text-secondary)]">{what}</p>
          {next ? (
            <p className="m-0 mt-2 max-w-[52ch] text-base leading-relaxed font-semibold text-[var(--color-text-primary)]">
              {next}
            </p>
          ) : null}
        </div>
        {figure ? (
          <div className="flex flex-col justify-center border-[var(--color-border-default)] bg-[var(--color-bg-canvas)] p-5 max-lg:border-t sm:p-7 lg:border-s">
            {figure}
          </div>
        ) : null}
      </div>

      <div className="border-t border-[var(--color-border-default)] p-4 sm:px-7">
        {panel === null ? (
          <div key="main" className="decision-options flex flex-wrap items-center gap-2">
            {onResend ? (
              <Button variant="primary" isLoading={Boolean(resend?.running)} disabled={isBusy} onClick={onResend}>
                أعد إرسالها الآن
              </Button>
            ) : null}
            {goLeads ? (
              <Button asChild variant="primary">
                <Link to={item.target_route}>{wording.go}</Link>
              </Button>
            ) : null}
            <Button
              variant={wording.lead === "done" ? "primary" : "outline"}
              disabled={isBusy}
              onClick={() => onAct({ to_status: doneStatus })}
            >
              <Check className="h-4 w-4" aria-hidden="true" />
              {wording.done}
            </Button>
            {!goLeads ? (
              <Button asChild variant="outline">
                <Link to={item.target_route}>{wording.go}</Link>
              </Button>
            ) : null}
            <span className="flex gap-1 sm:ms-auto">
              <Button variant="ghost" disabled={isBusy} onClick={() => setPanel("later")}>
                ذكّرني لاحقًا
              </Button>
              <Button variant="ghost" disabled={isBusy} onClick={() => setPanel("decline")}>
                لا يناسبني
              </Button>
            </span>
          </div>
        ) : (
          <div
            key={panel}
            role="group"
            aria-label={panel === "later" ? "متى نذكّرك؟" : "ما السبب؟"}
            className="decision-options flex flex-wrap items-center gap-2"
          >
            <p className="m-0 me-2 text-sm font-semibold max-sm:w-full">
              {panel === "later" ? "متى نذكّرك؟" : "ما السبب؟"}
            </p>
            {panel === "later"
              ? reminder_choices(now).map((choice) => (
                  <Button
                    key={choice.label}
                    variant="outline"
                    disabled={isBusy}
                    onClick={() => onAct({ to_status: "SNOOZED", snoozed_until: choice.until })}
                  >
                    {choice.label}
                  </Button>
                ))
              : decline_choices(item).map((choice) => (
                  <Button key={choice.label} variant="outline" disabled={isBusy} onClick={() => onAct(choice.request)}>
                    {choice.label}
                  </Button>
                ))}
            <Button variant="ghost" className="sm:ms-auto" disabled={isBusy} onClick={() => setPanel(null)}>
              رجوع
            </Button>
          </div>
        )}
      </div>

      {outcome ? (
        <div className="decision-outcome" aria-hidden="true">
          <svg viewBox="0 0 64 64">
            <circle cx="32" cy="32" r="28" pathLength={1} />
            <path d="M20 33.5 28.5 42 45 24" pathLength={1} />
          </svg>
          <p>{OUTCOME_AR[outcome]}</p>
        </div>
      ) : null}
    </article>
  );
}
