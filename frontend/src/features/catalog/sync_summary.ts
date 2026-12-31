/** Turns the sync records into what a manager needs: per app, what arrived and what did not. */
import type { OutboundSyncEventDTO, PartnerCircuitBreakerDTO, PartnerSyncStateDTO } from "@/api/outbound_sync_types";
import { sync_error_ar } from "@/features/catalog/sync_error_text";

export type AppSyncState = "ok" | "sending" | "failed" | "idle";

export interface FailedGroup {
  readonly key: string;
  readonly integrationId: string;
  readonly kind: UpdateKind;
  readonly reason: string;
  readonly events: readonly OutboundSyncEventDTO[];
}

export interface AppSync {
  readonly integrationId: string;
  readonly code: string;
  readonly name: string;
  readonly state: AppSyncState;
  readonly paused: boolean;
  readonly waiting: number;
  readonly failed: number;
  readonly lastArrivedAt: string | null;
}

export type UpdateKind = "order" | "price" | "availability" | "promotion" | "item";

export function update_kind(event: Pick<OutboundSyncEventDTO, "operation">): UpdateKind {
  switch (event.operation) {
    case "ORDER_STATUS_UPDATE":
      return "order";
    case "PRICE_UPDATE":
      return "price";
    case "AVAILABILITY_UPDATE":
      return "availability";
    case "PROMOTION_UPSERT":
    case "PROMOTION_EXPIRE":
      return "promotion";
    default:
      return "item";
  }
}

/** Price, availability and dish updates each carry the whole dish, so a newer one covers the others. */
function subject(event: OutboundSyncEventDTO): string {
  const family =
    event.entity_type === "ORDER_STATUS" || event.entity_type === "PROMOTION" ? event.entity_type : "MENU_ITEM";
  return `${event.integration_id}:${family}:${event.entity_id}`;
}

/** The calendar day in Sanaa (UTC+3, no daylight saving). */
const sanaa_day = (iso: string) => new Date(Date.parse(iso) + 3 * 3_600_000).toISOString().slice(0, 10);

const FAILED = new Set(["FAILED", "RETRYING"]);
const WAITING = new Set(["PENDING", "PROCESSING"]);

/**
 * The newest update of each dish, offer or order in each app. An older failure is dropped: a later
 * update already carried its content, and the server refuses to resend it.
 */
export function latest_updates(events: readonly OutboundSyncEventDTO[]): OutboundSyncEventDTO[] {
  const latest = new Map<string, OutboundSyncEventDTO>();
  const byAge = [...events].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  for (const event of byAge) {
    if (event.sync_status === "SUPERSEDED") continue;
    const key = subject(event);
    if (!latest.has(key)) latest.set(key, event);
  }
  return [...latest.values()];
}

/** Updates that an app still does not have, counted the same way wherever a number of them is shown. */
export function undelivered_updates(events: readonly OutboundSyncEventDTO[]): OutboundSyncEventDTO[] {
  return latest_updates(events).filter((event) => FAILED.has(event.sync_status));
}

export function failed_groups(latest: readonly OutboundSyncEventDTO[]): FailedGroup[] {
  const groups = new Map<string, { kind: UpdateKind; reason: string; integrationId: string; events: OutboundSyncEventDTO[] }>();
  for (const event of latest) {
    if (!FAILED.has(event.sync_status)) continue;
    const kind = update_kind(event);
    const reason = sync_error_ar(event.last_error_message ?? "");
    const key = `${event.integration_id}:${kind}:${reason}`;
    const group = groups.get(key) ?? { kind, reason, integrationId: event.integration_id, events: [] };
    group.events.push(event);
    groups.set(key, group);
  }
  return [...groups].map(([key, group]) => ({ key, ...group }));
}

export interface KnownApp {
  readonly integrationId: string;
  readonly code: string;
  readonly name: string;
}

export function app_syncs(input: {
  readonly apps: readonly KnownApp[];
  readonly latest: readonly OutboundSyncEventDTO[];
  readonly states: readonly PartnerSyncStateDTO[];
  readonly breakers: readonly PartnerCircuitBreakerDTO[];
}): AppSync[] {
  const apps = new Map(input.apps.map((app) => [app.integrationId, app]));
  for (const row of [...input.breakers, ...input.states]) {
    if (!apps.has(row.integration_id)) {
      apps.set(row.integration_id, { integrationId: row.integration_id, code: row.source_code, name: row.source_name });
    }
  }
  return [...apps.values()]
    .map((app): AppSync => {
      const updates = input.latest.filter((event) => event.integration_id === app.integrationId);
      const breaker = input.breakers.find((row) => row.integration_id === app.integrationId);
      const failed = updates.filter((event) => FAILED.has(event.sync_status)).length;
      const waiting = updates.filter((event) => WAITING.has(event.sync_status)).length;
      const paused = breaker !== undefined && breaker.state !== "CLOSED";
      const arrived = [
        breaker?.last_success_at,
        ...input.states.filter((row) => row.integration_id === app.integrationId).map((row) => row.last_synced_at),
        ...updates.map((event) => event.synced_at),
      ].filter((at): at is string => Boolean(at));
      return {
        ...app,
        paused,
        failed,
        waiting,
        state: failed || paused ? "failed" : waiting ? "sending" : arrived.length ? "ok" : "idle",
        lastArrivedAt: arrived.sort((a, b) => Date.parse(b) - Date.parse(a))[0] ?? null,
      };
    })
    .sort((a, b) => a.name.localeCompare(b.name, "ar"));
}

export interface UpdateLine {
  readonly key: string;
  readonly integrationId: string;
  readonly kind: UpdateKind;
  readonly status: OutboundSyncEventDTO["sync_status"];
  readonly entityIds: readonly string[];
  readonly at: string;
}

/** Joins neighbouring updates of the same kind to the same app, so ten order updates read as one line. */
export function update_lines(events: readonly OutboundSyncEventDTO[]): UpdateLine[] {
  const lines: UpdateLine[] = [];
  const byAge = [...events].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  for (const event of byAge) {
    if (event.sync_status === "SUPERSEDED") continue;
    const kind = update_kind(event);
    const day = sanaa_day(event.created_at);
    const open = lines.findIndex(
      (line) =>
        line.integrationId === event.integration_id &&
        line.kind === kind &&
        line.status === event.sync_status &&
        sanaa_day(line.at) === day,
    );
    if (open >= 0) {
      const line = lines[open]!;
      if (!line.entityIds.includes(event.entity_id)) {
        lines[open] = { ...line, entityIds: [...line.entityIds, event.entity_id] };
      }
      continue;
    }
    lines.push({
      key: event.id,
      integrationId: event.integration_id,
      kind,
      status: event.sync_status,
      entityIds: [event.entity_id],
      at: event.created_at,
    });
  }
  return lines;
}
