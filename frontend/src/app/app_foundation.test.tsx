import { render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { OrduraApiClient } from "@/api/api_client";
import { LiveApiClient } from "@/api/live_api_client";
import { use_api_client } from "@/app/api_client_context";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { ErrorBoundary } from "@/components/feedback/error_boundary";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

function render_at_route(
  initialPath: string,
  dataMode: "mock" | "live" = "mock",
  apiClient?: OrduraApiClient,
) {
  const router = createMemoryRouter(create_app_routes(), {
    initialEntries: [initialPath],
  });

  return {
    router,
    ...render(
      <AppProviders
        env={{
          dataMode,
          apiBaseUrl: "",
          appTitle: "ORDURA",
        }}
        apiClient={apiClient}
      >
        <RouterProvider router={router} />
      </AppProviders>,
    ),
  };
}

describe("App Foundation, Providers & SPA Fallback", () => {
  it("routes unauthenticated `/` cleanly to `/login` in Mock Mode", async () => {
    const { router } = render_at_route("/", "mock");

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });

    expect(
      await screen.findByRole("heading", { name: /^تسجيل الدخول$/i }, { timeout: 4000 }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Demo|بيئة عرض|بيانات عرض|تعبئة سريعة|اتصال مشف|UTC\+3|توقيت عدن/i)).not.toBeInTheDocument();
  });

  it("keeps HttpClient instance and in-memory access token stable across parent re-renders (M-4)", () => {
    const capturedClients: OrduraApiClient[] = [];

    function ClientObserver() {
      const client = use_api_client();
      capturedClients.push(client);
      return <span>observed</span>;
    }

    const { rerender } = render(
      <AppProviders env={{ dataMode: "live", apiBaseUrl: "", appTitle: "ORDURA" }}>
        <ClientObserver />
      </AppProviders>,
    );

    const firstClient = capturedClients[0];
    expect(firstClient).toBeInstanceOf(LiveApiClient);
    if (firstClient instanceof LiveApiClient) {
      firstClient.http.set_access_token("in-memory-session-token");
    }

    rerender(
      <AppProviders env={{ dataMode: "live", apiBaseUrl: "", appTitle: "ORDURA Renamed" }}>
        <ClientObserver />
      </AppProviders>,
    );

    const secondClient = capturedClients[capturedClients.length - 1];
    expect(secondClient).toBe(firstClient);
    if (secondClient instanceof LiveApiClient) {
      expect(secondClient.http.get_access_token()).toBe("in-memory-session-token");
    }
  });

  it("catches invalid runtime env configuration inside AppProviders ErrorBoundary (M-4)", () => {
    const consoleErrorSpy = vi.spyOn(console, "error").mockImplementation(() => {});

    render(
      <AppProviders envSource={{ VITE_DATA_MODE: "invalid_mode" }}>
        <div>Never rendered</div>
      </AppProviders>,
    );

    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.getByText(/حدث خطأ غير متوقع في واجهة التطبيق/i)).toBeInTheDocument();

    consoleErrorSpy.mockRestore();
  });

  it("redirects unauthenticated unknown `*` routes to `/login` and renders role-aware 404 for authenticated users (MIN-1 §4.1)", async () => {
    // Unauthenticated `*` -> /login
    const unauth = render_at_route("/non-existent-route", "mock");
    await waitFor(() => {
      expect(unauth.router.state.location.pathname).toBe("/login");
    });
    expect(
      await screen.findByRole("heading", { name: /^تسجيل الدخول$/i }, { timeout: 4000 }),
    ).toBeInTheDocument();
    unauth.unmount();

    // Authenticated RESTAURANT_ADMIN `*` -> 404 with h1 and link to /orders
    const restaurantClient = new MockApiClient({
      initialUser: {
        id: MOCK_IDS.userAlphaAdmin,
        email: "dev.admin@ordura.example",
        full_name: "أحمد العتيبي",
        role: "RESTAURANT_ADMIN",
        tenant_id: MOCK_IDS.tenantAlpha,
        tenant_name: "Synthetic Restaurant Alpha",
        is_active: true,
        assigned_branch_ids: [],
      },
    });
    const restaurantView = render_at_route("/non-existent-route", "mock", restaurantClient);
    expect(
      await screen.findByRole("heading", { level: 1, name: /الصفحة المطلوبة غير موجودة/i }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /العودة إلى الرئيسية/i })).toHaveAttribute(
      "href",
      "/dashboard",
    );
    restaurantView.unmount();

    // Authenticated PLATFORM_SUPER_ADMIN `*` -> 404 with link to /platform-unavailable
    const platformClient = new MockApiClient({
      initialUser: {
        id: MOCK_IDS.userPlatformSuperAdmin,
        email: "dev.superadmin@ordura.example",
        full_name: "مدير المنصة",
        role: "PLATFORM_SUPER_ADMIN",
        tenant_id: null,
        tenant_name: null,
        is_active: true,
        assigned_branch_ids: [],
      },
    });
    render_at_route("/non-existent-route", "mock", platformClient);
    expect(
      await screen.findByRole("heading", { level: 1, name: /الصفحة المطلوبة غير موجودة/i }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /العودة إلى الرئيسية/i })).toHaveAttribute(
      "href",
      "/platform-unavailable",
    );
  });

  it("renders safe Arabic fallback when ErrorBoundary catches a component crash", () => {
    const consoleErrorSpy = vi.spyOn(console, "error").mockImplementation(() => {});

    function CrashingChild(): never {
      throw new Error("Simulated render crash");
    }

    render(
      <ErrorBoundary>
        <CrashingChild />
      </ErrorBoundary>,
    );

    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.getByText(/حدث خطأ غير متوقع في واجهة التطبيق/i)).toBeInTheDocument();
    expect(screen.queryByText(/Simulated render crash/i)).not.toBeInTheDocument();

    consoleErrorSpy.mockRestore();
  });
});
