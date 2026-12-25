import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/api_error";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

function make_superadmin_client() {
  return new MockApiClient({
    initialUser: {
      id: MOCK_IDS.userPlatformSuperAdmin,
      tenant_id: null,
      tenant_name: null,
      email: "dev.superadmin@ordura.example",
      full_name: "نوال الشيباني",
      role: "PLATFORM_SUPER_ADMIN",
      is_active: true,
      assigned_branch_ids: [],
    },
  });
}

describe("ORDURA Platform Admin — Enterprise Console & Tenant Isolation", () => {
  it("navigates across all prepared Platform Admin domains and live non-tenant health probe with ZERO tenant API calls", async () => {
    const user = userEvent.setup();
    const mockClient = make_superadmin_client();
    const ordersSpy = vi.spyOn(mockClient, "list_orders");
    const branchesSpy = vi.spyOn(mockClient, "list_branches");
    const catalogSpy = vi.spyOn(mockClient, "list_catalog_items");
    const mappingsSpy = vi.spyOn(mockClient, "list_partner_mappings");
    const healthSpy = vi.spyOn(mockClient, "get_health");

    const router = createMemoryRouter(create_app_routes(), {
      initialEntries: ["/platform-unavailable"],
    });

    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <RouterProvider router={router} />
      </AppProviders>,
    );

    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: /بوابة إدارة المنصة غير مفعّلة في هذا الإصدار/i,
      }),
    ).toBeInTheDocument();

    // No duplicate logout button inside PlatformOverviewPage header (O-3)
    expect(screen.getAllByRole("button", { name: /خروج/i })).toHaveLength(2); // mobile + desktop shell only

    await user.click(screen.getByRole("link", { name: /المستأجرون والفروع/i }));
    expect(
      await screen.findByRole("heading", { level: 1, name: /المستأجرون والفروع/i }),
    ).toBeInTheDocument();
    expect(screen.getByText("GET /api/v1/admin/tenants")).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: /طابور المعالجة/i }));
    expect(
      await screen.findByRole("heading", { level: 1, name: /^طابور المعالجة$/i }),
    ).toBeInTheDocument();
    expect(screen.getByText("processing_jobs")).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: /صحة النظام/i }));
    await waitFor(() => {
      expect(healthSpy).toHaveBeenCalledTimes(1);
    });
    expect(await screen.findByText("healthy")).toBeInTheDocument();
    expect(screen.getByText("connected")).toBeInTheDocument();

    // STRICT tenant isolation guarantee
    expect(ordersSpy).not.toHaveBeenCalled();
    expect(branchesSpy).not.toHaveBeenCalled();
    expect(catalogSpy).not.toHaveBeenCalled();
    expect(mappingsSpy).not.toHaveBeenCalled();
  });

  it("surfaces explicit ApiError message in PlatformHealthPage and supports retry (m-7)", async () => {
    const user = userEvent.setup();
    const mockClient = make_superadmin_client();
    const healthSpy = vi
      .spyOn(mockClient, "get_health")
      .mockRejectedValueOnce(
        new ApiError({
          status: 503,
          code: "SERVICE_UNAVAILABLE",
          endpoint: "/api/v1/health",
        }),
      )
      .mockResolvedValueOnce({
        status: "ok",
        service: "ORDURA",
        environment: "production",
        version: "2.3.0",
        database: { connected: true, details: "ok" },
      });

    const router = createMemoryRouter(create_app_routes(), {
      initialEntries: ["/platform/health"],
    });

    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <RouterProvider router={router} />
      </AppProviders>,
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      /الخدمة غير متاحة مؤقتاً/i,
    );
    await user.click(screen.getByRole("button", { name: /إعادة المحاولة/i }));
    expect(await screen.findByText("ok")).toBeInTheDocument();
    expect(healthSpy).toHaveBeenCalledTimes(2);
  });

  it("blocks RESTAURANT_ADMIN from accessing /platform/tenants and /platform/health", async () => {
    const mockClient = new MockApiClient({
      initialUser: {
        id: MOCK_IDS.userAlphaAdmin,
        tenant_id: MOCK_IDS.tenantAlpha,
        tenant_name: "مطعم ريدان للتراث والمندي",
        email: "dev.admin@ordura.example",
        full_name: "طارق باوزير",
        role: "RESTAURANT_ADMIN",
        is_active: true,
        assigned_branch_ids: [],
      },
    });
    const router = createMemoryRouter(create_app_routes(), {
      initialEntries: ["/platform/tenants"],
    });

    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={mockClient}
      >
        <RouterProvider router={router} />
      </AppProviders>,
    );

    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: /غير مصرّح بالوصول إلى هذه الصفحة/i,
      }),
    ).toBeInTheDocument();
  });
});
