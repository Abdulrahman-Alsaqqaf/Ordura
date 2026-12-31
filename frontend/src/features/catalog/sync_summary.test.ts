import { describe, expect, it } from "vitest";
import type { OutboundSyncEventDTO } from "@/api/outbound_sync_types";
import { app_syncs, failed_groups, latest_updates, undelivered_updates, update_lines } from "@/features/catalog/sync_summary";

let next = 0;
function event(patch: Partial<OutboundSyncEventDTO>): OutboundSyncEventDTO {
  next += 1;
  return {
    id: `ev-${next}`,
    branch_id: null,
    integration_id: "wassali",
    source_code: "mock_partner_a",
    entity_type: "MENU_ITEM",
    entity_id: "dish",
    operation: "ITEM_UPSERT",
    catalog_version: 1,
    idempotency_key: `k${next}`,
    correlation_id: "c",
    sync_status: "SYNCED",
    attempt_count: 1,
    max_attempts: 5,
    next_attempt_at: "2026-12-31T08:00:00Z",
    created_at: "2026-12-31T08:00:00Z",
    updated_at: "2026-12-31T08:00:00Z",
    ...patch,
  } as OutboundSyncEventDTO;
}
const APPS = [
  { integrationId: "wassali", code: "mock_partner_a", name: "وصّلي" },
  { integrationId: "luqma", code: "mock_partner_b", name: "لقمة" },
];

describe("sync summary", () => {
  it("drops an old price failure once a later update of the same dish arrived", () => {
    const latest = latest_updates([
      event({ operation: "PRICE_UPDATE", entity_type: "PARTNER_PRICE", sync_status: "FAILED" }),
      event({ created_at: "2026-12-31T09:00:00Z" }),
      event({ created_at: "2026-12-31T10:00:00Z", sync_status: "SUPERSEDED" }),
    ]);
    expect(latest.map((row) => row.sync_status)).toEqual(["SYNCED"]);
    expect(failed_groups(latest)).toEqual([]);
    const old = event({ sync_status: "FAILED" });
    const newer = event({ created_at: "2026-12-31T09:00:00Z" });
    expect(undelivered_updates([old])).toHaveLength(1);
    expect(undelivered_updates([old, newer])).toHaveLength(0);
  });

  it("joins failures with one reason into one row to resend", () => {
    const order = { entity_type: "ORDER_STATUS", operation: "ORDER_STATUS_UPDATE", sync_status: "FAILED" } as const;
    const groups = failed_groups(
      latest_updates([
        event({ ...order, entity_id: "o1", last_error_message: "Request timed out" }),
        event({ ...order, entity_id: "o2", last_error_message: "timeout" }),
        event({ sync_status: "FAILED", last_error_message: "timeout" }),
      ]),
    );
    expect(groups.map((group) => [group.kind, group.events.length])).toEqual([
      ["order", 2],
      ["item", 1],
    ]);
  });

  it("gives each app its own state, also when nothing was sent to it", () => {
    const states = (events: OutboundSyncEventDTO[]) =>
      app_syncs({ apps: APPS, latest: latest_updates(events), states: [], breakers: [] }).map((app) => [app.name, app.state]);
    expect(states([event({ synced_at: "2026-12-31T08:00:03Z" })])).toEqual([["لقمة", "idle"], ["وصّلي", "ok"]]);
    expect(states([event({ sync_status: "PENDING" })])[1]).toEqual(["وصّلي", "sending"]);
    expect(states([event({ sync_status: "FAILED" }), event({ entity_id: "b", sync_status: "PENDING" })])[1]).toEqual(["وصّلي", "failed"]);
  });

  it("counts a day by Sanaa time when it joins updates", () => {
    const lines = update_lines([
      event({ entity_id: "a", created_at: "2026-12-30T21:30:00Z" }), // 00:30 on the 31st in Sanaa
      event({ entity_id: "b", created_at: "2026-12-31T08:00:00Z" }),
      event({ entity_id: "c", created_at: "2026-12-30T20:30:00Z" }), // still the 30th
    ]);
    expect(lines.map((line) => line.entityIds)).toEqual([["b", "a"], ["c"]]);
  });
});
