import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { OutboundSyncEventDTO, PartnerCircuitBreakerDTO } from "@/api/outbound_sync_types";
import { AppProviders } from "@/app/app_providers";
import { OutboundSyncHealthBanner } from "@/features/catalog/outbound_sync_health_banner";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

function make_authenticated_client(): MockApiClient {
  return new MockApiClient({
    initialUser: {
      id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      tenant_id: MOCK_IDS.tenantAlpha,
      tenant_name: "مطعم القلعة",
      email: "admin@ordura.example",
      full_name: "مدير مطعم",
      role: "RESTAURANT_ADMIN",
      is_active: true,
      assigned_branch_ids: [MOCK_IDS.branchAlpha01],
    },
  });
}

function render_banner(client: MockApiClient) {
  const queryClient = create_query_client();
  const router = createMemoryRouter(
    [
      { path: "/", element: <OutboundSyncHealthBanner refetchIntervalMs={false} /> },
      { path: "/catalog/sync", element: <div>شاشة مراقب المزامنة</div> },
    ],
    { initialEntries: ["/"] },
  );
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

function make_breaker(overrides: Partial<PartnerCircuitBreakerDTO> = {}): PartnerCircuitBreakerDTO {
  return {
    id: "cb-1",
    integration_id: "int-a",
    source_code: "mock_partner_a",
    source_name: "وصّلي",
    state: "CLOSED",
    consecutive_failures: 0,
    failure_threshold: 5,
    recovery_timeout_seconds: 60,
    opened_at: null,
    open_until: null,
    half_open_probe_in_flight: false,
    last_failure_at: null,
    last_success_at: null,
    last_error_code: null,
    updated_at: "2026-12-29T12:00:00Z",
    ...overrides,
  };
}

function make_failed_event(overrides: Partial<OutboundSyncEventDTO> = {}): OutboundSyncEventDTO {
  return {
    id: "ev-1",
    branch_id: null,
    integration_id: "int-b",
    source_code: "mock_partner_b",
    entity_type: "AVAILABILITY",
    entity_id: "item-1",
    operation: "AVAILABILITY_UPDATE",
    catalog_version: 4,
    idempotency_key: "idem-1",
    correlation_id: "corr-1",
    sync_status: "FAILED",
    attempt_count: 5,
    max_attempts: 5,
    next_attempt_at: "2026-12-29T12:00:00Z",
    last_http_status: 503,
    last_error_code: "HTTP_503_SERVER_ERROR",
    last_error_message: "Service unavailable",
    partner_ack_outcome: null,
    synced_at: null,
    superseded_by_event_id: null,
    created_at: "2026-12-29T12:00:00Z",
    updated_at: "2026-12-29T12:00:00Z",
    ...overrides,
  };
}

describe("OutboundSyncHealthBanner", () => {
  it("renders nothing when all circuit breakers are CLOSED and zero events are FAILED", async () => {
    const client = make_authenticated_client();
    vi.spyOn(client, "list_circuit_breakers").mockResolvedValue([make_breaker()]);
    vi.spyOn(client, "list_sync_events").mockResolvedValue([]);

    render_banner(client);
    await waitFor(() => {
      expect(client.list_circuit_breakers).toHaveBeenCalledTimes(1);
      expect(client.list_sync_events).toHaveBeenCalledTimes(1);
    });
    expect(screen.queryByTestId("outbound-sync-health-banner")).not.toBeInTheDocument();
  });

  it("alerts on OPEN circuit breaker and FAILED events, supports refresh, and navigates to /catalog/sync", async () => {
    const user = userEvent.setup();
    const client = make_authenticated_client();
    const breakersSpy = vi
      .spyOn(client, "list_circuit_breakers")
      .mockResolvedValue([make_breaker({ state: "OPEN", consecutive_failures: 5 })]);
    const eventsSpy = vi
      .spyOn(client, "list_sync_events")
      .mockResolvedValue([make_failed_event()]);

    render_banner(client);
    const alert = await screen.findByTestId("outbound-sync-health-banner");
    expect(alert).toHaveAttribute("role", "alert");
    expect(alert).toHaveTextContent("قاطع الدائرة غير مغلق لعدد 1 قناة");
    expect(alert).toHaveTextContent("1 حدث مزامنة فاشل (Dead Letter)");
    expect(alert).toHaveTextContent("وصّلي");
    expect(alert).toHaveTextContent("mock_partner_b");
    expect(breakersSpy).toHaveBeenCalledTimes(1);
    expect(eventsSpy).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: "إعادة فحص" }));
    await waitFor(() => {
      expect(breakersSpy).toHaveBeenCalledTimes(2);
      expect(eventsSpy).toHaveBeenCalledTimes(2);
    });

    await user.click(screen.getByRole("link", { name: /فتح مراقب المزامنة/ }));
    expect(await screen.findByText("شاشة مراقب المزامنة")).toBeInTheDocument();
  });
});
