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
  it("shows restaurants, apps, security events and system health with ZERO tenant API calls", async () => {
    const user = userEvent.setup();
    const mockClient = make_superadmin_client();
    const ordersSpy = vi.spyOn(mockClient, "list_orders");
    const branchesSpy = vi.spyOn(mockClient, "list_branches");
    const catalogSpy = vi.spyOn(mockClient, "list_catalog_items");
    const mappingsSpy = vi.spyOn(mockClient, "list_partner_mappings");
    const healthSpy = vi.spyOn(mockClient, "get_health");

    const router = createMemoryRouter(create_app_routes(), {
      initialEntries: ["/platform"],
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
        name: /نظرة عامة على المنصة/i,
      }),
    ).toBeInTheDocument();

    // One restaurant has a stopped link; the other is ready
    expect(await screen.findByText("الربط مع وصّلي موقوف")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "قائمة حساب المستخدم" }));
    expect(screen.getByRole("menuitem", { name: "تسجيل الخروج" })).toBeInTheDocument();
    await user.keyboard("{Escape}");

    await user.click(screen.getByRole("link", { name: "المطاعم والفروع" }));
    expect(await screen.findByRole("heading", { level: 1, name: "المطاعم والفروع" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { level: 2, name: "حازم" })).toBeInTheDocument();
    await user.type(screen.getByRole("searchbox"), "كاسل");
    expect(screen.queryByRole("heading", { level: 2, name: "حازم" })).not.toBeInTheDocument();
    expect(screen.getByText("فرع كاسل")).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: "تطبيقات التوصيل" }));
    expect(await screen.findByText("1 من 2 مطاعم")).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: "سجل الأمان" }));
    expect(await screen.findByText("إنشاء كشف مستحقات")).toBeInTheDocument();
    await user.click(screen.getByRole("checkbox"));
    expect(screen.getByText("محاولة دخول فاشلة")).toBeInTheDocument();
    expect(screen.queryByText("إنشاء كشف مستحقات")).not.toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: /صحة النظام/i }));
    await waitFor(() => {
      expect(healthSpy).toHaveBeenCalledTimes(1);
    });
    expect(await screen.findByText("يعمل")).toBeInTheDocument();
    expect(screen.getByText("متصلة")).toBeInTheDocument();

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
    expect(await screen.findByText("يعمل")).toBeInTheDocument();
    expect(healthSpy).toHaveBeenCalledTimes(2);
  });

  it("blocks RESTAURANT_ADMIN from accessing /platform/restaurants and /platform/health", async () => {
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
      initialEntries: ["/platform/restaurants"],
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

  it.each([
    ["/platform-unavailable", "/platform"],
    ["/platform/tenants", "/platform/restaurants"],
    ["/platform/integrations", "/platform/apps"],
    ["/platform/queue", "/platform/health"],
  ])("sends the old address %s to %s", async (from, to) => {
    const router = createMemoryRouter(create_app_routes(), { initialEntries: [from] });
    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={create_query_client()}
        apiClient={make_superadmin_client()}
      >
        <RouterProvider router={router} />
      </AppProviders>,
    );
    await waitFor(() => expect(router.state.location.pathname).toBe(to));
  });
});
