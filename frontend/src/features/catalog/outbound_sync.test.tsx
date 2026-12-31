import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

function make_client(role: "RESTAURANT_ADMIN" | "CASHIER" = "RESTAURANT_ADMIN") {
  return new MockApiClient({
    initialUser: {
      id: MOCK_IDS.userAlphaAdmin,
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "مطعم ريدان للتراث والمندي",
      email: "admin@ordura.example",
      full_name: "طارق باوزير",
      role,
      is_active: true,
      assigned_branch_ids: [],
    },
  });
}

function render_sync(client: MockApiClient) {
  const queryClient = create_query_client();
  const router = createMemoryRouter(create_app_routes(), {
    initialEntries: ["/catalog/sync"],
  });
  return render(
    <AppProviders
      env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
      queryClient={queryClient}
      apiClient={client}
    >
      <RouterProvider router={router} />
    </AppProviders>,
  );
}

describe("ORDURA S6 Outbound Catalog Synchronization UI", () => {
  it("displays SYNCED only for confirmed events, UNMAPPED warning, Circuit Breakers, and supports manual retry/reconcile", async () => {
    const user = userEvent.setup();
    const client = make_client();
    vi.spyOn(client, "get_my_permissions").mockResolvedValue({
      user_id: MOCK_IDS.userAlphaAdmin,
      role: "RESTAURANT_ADMIN",
      branch_id: null,
      effective_permissions: ["orders.read", "catalog.manage_prices"],
      overrides: [],
    });
    vi.spyOn(client, "list_circuit_breakers").mockResolvedValue([
      {
        id: "cb-1",
        integration_id: "int-a",
        source_code: "mock_partner_a",
        source_name: "Partner A",
        state: "CLOSED",
        consecutive_failures: 0,
        failure_threshold: 3,
        recovery_timeout_seconds: 30,
        opened_at: null,
        open_until: null,
        half_open_probe_in_flight: false,
        last_failure_at: null,
        last_success_at: "2026-12-26T10:00:00Z",
        last_error_code: null,
        updated_at: "2026-12-26T10:00:00Z",
      },
      {
        id: "cb-2",
        integration_id: "int-b",
        source_code: "mock_partner_b",
        source_name: "Partner B",
        state: "OPEN",
        consecutive_failures: 3,
        failure_threshold: 3,
        recovery_timeout_seconds: 30,
        opened_at: "2026-12-26T10:01:00Z",
        open_until: "2026-12-26T10:01:30Z",
        half_open_probe_in_flight: false,
        last_failure_at: "2026-12-26T10:01:00Z",
        last_success_at: null,
        last_error_code: "HTTP_500_SERVER_ERROR",
        updated_at: "2026-12-26T10:01:00Z",
      },
    ]);
    vi.spyOn(client, "list_sync_events").mockResolvedValue([
      {
        id: "ev-synced",
        branch_id: null,
        integration_id: "int-a",
        source_code: "mock_partner_a",
        entity_type: "MENU_ITEM",
        entity_id: "item-1",
        operation: "PRICE_UPDATE",
        catalog_version: 2,
        idempotency_key: "k1",
        correlation_id: "c1",
        sync_status: "SYNCED",
        attempt_count: 1,
        max_attempts: 5,
        next_attempt_at: "2026-12-26T10:00:00Z",
        last_http_status: 200,
        last_error_code: null,
        last_error_message: null,
        partner_ack_outcome: "APPLIED",
        synced_at: "2026-12-26T10:00:05Z",
        superseded_by_event_id: null,
        created_at: "2026-12-26T10:00:00Z",
        updated_at: "2026-12-26T10:00:05Z",
      },
      {
        id: "ev-failed",
        branch_id: null,
        integration_id: "int-b",
        source_code: "mock_partner_b",
        entity_type: "PARTNER_PRICE",
        entity_id: "item-1",
        operation: "PRICE_UPDATE",
        catalog_version: 2,
        idempotency_key: "k2",
        correlation_id: "c2",
        sync_status: "FAILED",
        attempt_count: 5,
        max_attempts: 5,
        next_attempt_at: "2026-12-26T10:01:00Z",
        last_http_status: 500,
        last_error_code: "HTTP_500_SERVER_ERROR",
        last_error_message: "Partner temporary outage",
        partner_ack_outcome: null,
        synced_at: null,
        superseded_by_event_id: null,
        created_at: "2026-12-26T10:00:10Z",
        updated_at: "2026-12-26T10:01:00Z",
      },
      {
        id: "ev-unmapped",
        branch_id: null,
        integration_id: "int-b",
        source_code: "mock_partner_b",
        entity_type: "PARTNER_PRICE",
        entity_id: "item-2",
        operation: "PRICE_UPDATE",
        catalog_version: 1,
        idempotency_key: "k3",
        correlation_id: "c3",
        sync_status: "UNMAPPED",
        attempt_count: 0,
        max_attempts: 5,
        next_attempt_at: "2026-12-26T10:00:10Z",
        last_http_status: null,
        last_error_code: "UNMAPPED_ITEM",
        last_error_message: "غير مربوط في Catalog Mapping",
        partner_ack_outcome: null,
        synced_at: null,
        superseded_by_event_id: null,
        created_at: "2026-12-26T10:00:15Z",
        updated_at: "2026-12-26T10:00:15Z",
      },
    ]);
    vi.spyOn(client, "list_sync_states").mockResolvedValue([]);
    vi.spyOn(client, "list_reconciliation_runs").mockResolvedValue([]);
    const retrySpy = vi.spyOn(client, "retry_sync_event").mockResolvedValue({
      event: {
        id: "ev-failed",
        branch_id: null,
        integration_id: "int-b",
        source_code: "mock_partner_b",
        entity_type: "PARTNER_PRICE",
        entity_id: "item-1",
        operation: "PRICE_UPDATE",
        catalog_version: 2,
        idempotency_key: "k2",
        correlation_id: "c2",
        sync_status: "PENDING",
        attempt_count: 0,
        max_attempts: 5,
        next_attempt_at: "2026-12-26T10:02:00Z",
        last_http_status: null,
        last_error_code: null,
        last_error_message: null,
        partner_ack_outcome: null,
        synced_at: null,
        superseded_by_event_id: null,
        created_at: "2026-12-26T10:00:10Z",
        updated_at: "2026-12-26T10:02:00Z",
      },
    });
    const reconcileSpy = vi.spyOn(client, "run_sync_reconciliation").mockResolvedValue([
      {
        id: "rec-1",
        integration_id: "int-a",
        source_code: "mock_partner_a",
        source_name: "Partner A",
        status: "COMPLETED",
        checked_items_count: 2,
        drifted_items_count: 0,
        checked_promotions_count: 1,
        drifted_promotions_count: 0,
        drifts: [],
        error_message: null,
        created_at: "2026-12-26T10:02:00Z",
      },
    ]);

    render_sync(client);

    expect(await screen.findByText("وصله كل شيء")).toBeInTheDocument();
    expect(screen.getByText(/توقف الإرسال مؤقتًا/)).toBeInTheDocument();
    expect(screen.getAllByText("وصل").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole("link", { name: /غير مربوط/ })).toHaveAttribute("href", "/catalog/mappings");

    await user.click(await screen.findByRole("button", { name: /أعد الإرسال/i }));
    await waitFor(() => expect(retrySpy).toHaveBeenCalledWith("ev-failed"));

    await user.click(screen.getByRole("button", { name: /قارن مع التطبيقات الآن/i }));
    await waitFor(() => expect(reconcileSpy).toHaveBeenCalledTimes(1));
  });

  it("hides Retry and Reconcile actions for read-only CASHIER without catalog permissions", async () => {
    const client = make_client("CASHIER");
    vi.spyOn(client, "get_my_permissions").mockResolvedValue({
      user_id: "cash-1",
      role: "CASHIER",
      branch_id: null,
      effective_permissions: ["orders.read"],
      overrides: [],
    });
    vi.spyOn(client, "list_sync_events").mockResolvedValue([
      {
        id: "ev-f2",
        branch_id: null,
        integration_id: "int-b",
        source_code: "mock_partner_b",
        entity_type: "PARTNER_PRICE",
        entity_id: "item-1",
        operation: "PRICE_UPDATE",
        catalog_version: 2,
        idempotency_key: "k2",
        correlation_id: "c2",
        sync_status: "FAILED",
        attempt_count: 5,
        max_attempts: 5,
        next_attempt_at: "2026-12-26T10:01:00Z",
        last_http_status: 500,
        last_error_code: "HTTP_500_SERVER_ERROR",
        last_error_message: "outage",
        partner_ack_outcome: null,
        synced_at: null,
        superseded_by_event_id: null,
        created_at: "2026-12-26T10:00:10Z",
        updated_at: "2026-12-26T10:01:00Z",
      },
    ]);
    vi.spyOn(client, "list_sync_states").mockResolvedValue([]);
    vi.spyOn(client, "list_circuit_breakers").mockResolvedValue([]);
    vi.spyOn(client, "list_reconciliation_runs").mockResolvedValue([]);

    render_sync(client);
    await screen.findByText(/حدث عطل في التطبيق/);
    expect(screen.queryByRole("button", { name: /أعد الإرسال/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /قارن مع التطبيقات الآن/i })).not.toBeInTheDocument();
  });
});
