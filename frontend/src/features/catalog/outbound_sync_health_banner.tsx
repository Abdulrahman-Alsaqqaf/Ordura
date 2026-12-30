import { AlertTriangle, ArrowLeft, RefreshCw } from "lucide-react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import {
  use_circuit_breakers_query,
  use_sync_events_query,
} from "@/features/catalog/use_outbound_sync_queries";
import { cn } from "@/lib/cn";

export interface OutboundSyncHealthBannerProps {
  /** One slim line for the cashier, where orders need the space. */
  readonly compact?: boolean;
  /** Poll interval in ms (defaults to 20s to avoid overloading hosted free-tier connections). */
  readonly refetchIntervalMs?: number | false;
}

/**
 * Real-time production alert strip for failed outbound partner sync events and open circuit breakers.
 *
 * - Reads live Backend endpoints (`GET /api/v1/catalog/sync/circuit-breakers` and
 *   `GET /api/v1/catalog/sync/events?sync_status=FAILED`) strictly within tenant FORCE RLS.
 * - Renders NOTHING when all partners are healthy (`CLOSED` and `0` failed events).
 * - Never exposes raw tokens, DSNs, or partner secrets.
 */
export function OutboundSyncHealthBanner({
  compact = false,
  refetchIntervalMs = 20_000,
}: OutboundSyncHealthBannerProps) {
  const breakersQuery = use_circuit_breakers_query({ refetchIntervalMs });
  const failedEventsQuery = use_sync_events_query(
    { sync_status: "FAILED" },
    { refetchIntervalMs },
  );

  const openBreakers = (breakersQuery.data ?? []).filter(
    (cb) => cb.state === "OPEN" || cb.state === "HALF_OPEN",
  );
  const failedEvents = failedEventsQuery.data ?? [];

  if (
    breakersQuery.isError ||
    failedEventsQuery.isError ||
    (openBreakers.length === 0 && failedEvents.length === 0)
  ) {
    return null;
  }

  const partnerNameByIntegration = new Map(
    (breakersQuery.data ?? []).map((cb) => [cb.integration_id, cb.source_name]),
  );

  const affectedPartnerNames = Array.from(
    new Set([
      ...openBreakers.map((cb) => cb.source_name),
      ...failedEvents.map(
        (ev) => partnerNameByIntegration.get(ev.integration_id) ?? ev.source_code,
      ),
    ]),
  );

  const hasCriticalOutage =
    openBreakers.some((cb) => cb.state === "OPEN") || failedEvents.length > 0;
  const isRefreshing = breakersQuery.isFetching || failedEventsQuery.isFetching;

  const summaryParts: string[] = [];
  if (openBreakers.length > 0) {
    summaryParts.push(
      `توقف الإرسال مؤقتاً إلى ${openBreakers.length === 1 ? "تطبيق واحد" : `${openBreakers.length} تطبيقات`}`,
    );
  }
  if (failedEvents.length > 0) {
    summaryParts.push(
      `${failedEvents.length} من التحديثات لم يصل إلى التطبيقات`,
    );
  }

  if (compact) {
    return (
      <div
        role="alert"
        data-testid="outbound-sync-health-banner"
        className={cn(
          "flex items-center gap-2 px-4 py-2 text-xs sm:px-5 sm:text-sm",
          hasCriticalOutage
            ? "bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]"
            : "bg-[var(--color-status-warning-bg)] text-[var(--color-status-warning-fg)]",
        )}
      >
        <AlertTriangle className="size-4 shrink-0" aria-hidden="true" />
        <p className="m-0 min-w-0 flex-1">
          <span className="font-semibold">{summaryParts.join("، و")}</span>
          <span className="hidden lg:inline"> ({affectedPartnerNames.join("، ")}). استقبال الطلبات يعمل كالمعتاد.</span>
        </p>
        <Link to="/catalog/sync" className="shrink-0 font-semibold text-current underline underline-offset-4">
          فتح صفحة المزامنة
        </Link>
      </div>
    );
  }

  return (
    <div
      role="alert"
      data-testid="outbound-sync-health-banner"
      className={cn(
        "flex flex-wrap items-center justify-between gap-3 rounded-[var(--comp-card-radius)] border px-4 py-3 text-xs sm:text-sm",
        hasCriticalOutage
          ? "border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]"
          : "border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] text-[var(--color-status-warning-fg)]",
      )}
    >
      <div className="flex min-w-0 flex-1 basis-72 items-start gap-2.5">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
        <div className="min-w-0 space-y-0.5">
          <p className="m-0 font-bold">
            {summaryParts.join("، و")}
          </p>
          {affectedPartnerNames.length > 0 ? (
            <p className="m-0 text-xs opacity-90">
              التطبيقات المتأثرة:{" "}
              <span className="font-semibold">{affectedPartnerNames.join("، ")}</span>
              {". "}استقبال الطلبات يعمل كالمعتاد، ويمكنك إعادة الإرسال من صفحة المزامنة.
            </p>
          ) : null}
        </div>
      </div>

      <div className="flex shrink-0 flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          isLoading={isRefreshing}
          onClick={() => {
            void breakersQuery.refetch();
            void failedEventsQuery.refetch();
          }}
        >
          {!isRefreshing ? <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> : null}
          إعادة فحص
        </Button>
        <Button asChild variant="primary" size="sm">
          <Link to="/catalog/sync">
            فتح صفحة المزامنة
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </Button>
      </div>
    </div>
  );
}
