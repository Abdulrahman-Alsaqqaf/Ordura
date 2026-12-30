import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createContext, useContext, useLayoutEffect, useState } from "react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CurrentUserResponse } from "@/api/api_types";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { AppShell } from "@/components/layout/app_shell";
import * as authContextModule from "@/features/auth/auth_context";
import { CatalogItemsListPage } from "@/features/catalog/catalog_items_list_page";
import { OrdersListPage } from "@/features/orders/orders_list_page";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

const ALPHA_ADMIN_USER: CurrentUserResponse = {
  id: MOCK_IDS.userAlphaAdmin,
  tenant_id: MOCK_IDS.tenantAlpha,
  tenant_name: "مطعم ألفا للبرجر",
  email: "dev.admin@ordura.example",
  full_name: "أحمد مدير مطعم ألفا",
  role: "RESTAURANT_ADMIN",
  is_active: true,
  assigned_branch_ids: [],
};

// Same user.id and same role, switched to a different tenant_id
const SAME_USER_BETA_TENANT: CurrentUserResponse = {
  ...ALPHA_ADMIN_USER,
  tenant_id: MOCK_IDS.tenantBeta,
  tenant_name: "مطعم بيتا للبيتزا",
};

const TestUserContext = createContext<CurrentUserResponse | null>(null);

afterEach(() => {
  vi.restoreAllMocks();
});

describe("F4.6 / R3 — Central AppShell Identity Scope & Remount Isolation", () => {
  it("synchronously resets CatalogItemsListPage dialogs and drafts via AppShell when ONLY tenant_id changes for the same user.id", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });

    // Subscribe AppShell & child pages to a real React Context so in-place tenant_id changes
    // re-render AppShell WITHOUT unmounting AppShell through RequireAuth.
    vi.spyOn(authContextModule, "use_auth").mockImplementation(() => ({
      status: "authenticated",
      user: useContext(TestUserContext),
      notice: null,
      isLoggingOut: false,
    retry_bootstrap: null,
      login: vi.fn(),
      logout: vi.fn(),
      clear_notice: vi.fn(),
    }));

    const firstBetaTenantCommits: Array<{
      readonly hasDialog: boolean;
      readonly bodyText: string;
    }> = [];

    function InPlaceTenantProbe() {
      const activeUser = useContext(TestUserContext);
      useLayoutEffect(() => {
        if (activeUser?.tenant_id === MOCK_IDS.tenantBeta) {
          firstBetaTenantCommits.push({
            hasDialog: document.querySelector('[role="dialog"]') !== null,
            bodyText: document.body.textContent ?? "",
          });
        }
      }, [activeUser?.tenant_id]);
      return null;
    }

    const router = createMemoryRouter(
      [
        {
          element: <AppShell />,
          children: [{ path: "/catalog/items", element: <CatalogItemsListPage /> }],
        },
      ],
      { initialEntries: ["/catalog/items"] },
    );

    let setActiveUser!: (next: CurrentUserResponse) => void;
    function Harness() {
      const [activeUser, setUser] = useState<CurrentUserResponse>(ALPHA_ADMIN_USER);
      setActiveUser = setUser;
      return (
        <TestUserContext.Provider value={activeUser}>
          <AppProviders
            env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
            queryClient={queryClient}
            apiClient={mockClient}
          >
            <InPlaceTenantProbe />
            <RouterProvider router={router} />
          </AppProviders>
        </TestUserContext.Provider>
      );
    }

    render(<Harness />);

    // Wait for Alpha catalog items, open Create Dialog, and enter an unsaved draft
    await screen.findByRole("table", {}, { timeout: 5000 });
    await user.click(screen.getByRole("button", { name: /إضافة صنف جديد/i }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(/رمز الصنف الداخلي/i), "SKU-ALPHA-DRAFT-99");
    expect(within(dialog).getByLabelText(/رمز الصنف الداخلي/i)).toHaveValue("SKU-ALPHA-DRAFT-99");

    // Switch ONLY tenant_id for the exact same user.id & role while AppShell stays mounted
    act(() => {
      queryClient.clear();
      setActiveUser(SAME_USER_BETA_TENANT);
    });

    // Synchronous first-commit verification: AppShell <Outlet key={identityScopeKey} /> unmounted the dialog immediately
    expect(firstBetaTenantCommits.length).toBeGreaterThanOrEqual(1);
    expect(firstBetaTenantCommits[0]!.hasDialog).toBe(false);
    expect(firstBetaTenantCommits[0]!.bodyText).not.toContain("SKU-ALPHA-DRAFT-99");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("synchronously resets OrdersListPage search draft via AppShell when ONLY tenant_id changes for the same user.id", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });

    vi.spyOn(authContextModule, "use_auth").mockImplementation(() => ({
      status: "authenticated",
      user: useContext(TestUserContext),
      notice: null,
      isLoggingOut: false,
    retry_bootstrap: null,
      login: vi.fn(),
      logout: vi.fn(),
      clear_notice: vi.fn(),
    }));

    const router = createMemoryRouter(
      [
        {
          element: <AppShell />,
          children: [{ path: "/orders", element: <OrdersListPage /> }],
        },
      ],
      { initialEntries: ["/orders"] },
    );

    let setActiveUser!: (next: CurrentUserResponse) => void;
    function Harness() {
      const [activeUser, setUser] = useState<CurrentUserResponse>(ALPHA_ADMIN_USER);
      setActiveUser = setUser;
      return (
        <TestUserContext.Provider value={activeUser}>
          <AppProviders
            env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
            queryClient={queryClient}
            apiClient={mockClient}
          >
            <RouterProvider router={router} />
          </AppProviders>
        </TestUserContext.Provider>
      );
    }

    render(<Harness />);

    const searchInput = await screen.findByLabelText(/بحث برقم الطلب الخارجي/i, {}, { timeout: 5000 });
    await user.type(searchInput, "ALPHA-LOCAL-DRAFT");
    expect(searchInput).toHaveValue("ALPHA-LOCAL-DRAFT");

    // Switch ONLY tenant_id for the exact same user.id & role BEFORE debounce flushes to URL
    act(() => {
      queryClient.clear();
      setActiveUser(SAME_USER_BETA_TENANT);
    });

    const remountedSearchInput = screen.getByLabelText(/بحث برقم الطلب الخارجي/i);
    expect(remountedSearchInput).toHaveValue("");
  });

  it("preserves open dialog, unsaved drafts, and mounted page state across refetches, new user object references, and parent rerenders when identity & scope stay unchanged", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });

    const router = createMemoryRouter(create_app_routes(), {
      initialEntries: ["/catalog/items"],
    });

    let triggerParentRerender!: () => void;
    function RerenderHost() {
      const [, setTick] = useState(0);
      triggerParentRerender = () => setTick((prev) => prev + 1);
      return (
        <AppProviders
          env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
          queryClient={queryClient}
          apiClient={mockClient}
        >
          <RouterProvider router={router} />
        </AppProviders>
      );
    }

    render(<RerenderHost />);

    await screen.findByRole("table", {}, { timeout: 5000 });
    const searchInput = screen.getByLabelText(/البحث في الأصناف/i);
    await user.type(searchInput, "برجر");

    await user.click(screen.getByRole("button", { name: /إضافة صنف جديد/i }));
    const dialog = await screen.findByRole("dialog");
    const skuInput = within(dialog).getByLabelText(/رمز الصنف الداخلي/i);
    await user.type(skuInput, "SKU-STABLE-DRAFT-01");

    // 1. Trigger a background React Query refetch while identity & scope stay unchanged
    await act(async () => {
      await queryClient.invalidateQueries();
    });

    // 2. Trigger a parent host re-render with fresh inline env object while identity & scope stay unchanged
    act(() => {
      triggerParentRerender();
    });

    await waitFor(() => {
      expect(screen.getByRole("dialog")).toBeInTheDocument();
      expect(within(screen.getByRole("dialog")).getByLabelText(/رمز الصنف الداخلي/i)).toHaveValue(
        "SKU-STABLE-DRAFT-01",
      );
    });

    // Close dialog (discard draft) and confirm the underlying page search input was never reset
    await user.keyboard("{Escape}");
    const discardConfirm = await screen.findByRole("dialog", { name: /تجاهل التغييرات غير المحفوظة/i });
    await user.click(within(discardConfirm).getByRole("button", { name: /تجاهل وإغلاق/i }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(screen.getByLabelText(/البحث في الأصناف/i)).toHaveValue("برجر");
  });
});
