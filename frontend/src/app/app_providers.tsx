import { DirectionProvider } from "@radix-ui/react-direction";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { OrduraApiClient } from "@/api/api_client";
import {
  create_live_api_client,
  load_mock_api_client,
} from "@/api/create_api_client";
import {
  ApiClientContextProvider,
  type SessionInvalidationListener,
} from "@/app/api_client_context";
import { ErrorBoundary } from "@/components/feedback/error_boundary";
import { AuthLoadingScreen } from "@/components/feedback/status_screens";
import { ToastProvider } from "@/components/ui/toast";
import { AuthProvider } from "@/features/auth/auth_context";
import {
  type EnvSource,
  read_runtime_env_config,
  type RuntimeEnvConfig,
} from "@/lib/env_config";
import { create_query_client } from "@/lib/query_client";
import { DEFAULT_DIRECTION } from "@/lib/rtl_utils";
import { ThemeProvider } from "@/lib/theme_provider";

export interface AppProvidersProps {
  readonly children: ReactNode;
  readonly env?: RuntimeEnvConfig;
  readonly envSource?: EnvSource;
  readonly queryClient?: QueryClient;
  readonly apiClient?: OrduraApiClient;
  /**
   * Optional DI factory (OBS-3) allowing tests to construct a custom `OrduraApiClient`
   * wired directly into `AppProviders`'s `onSessionInvalidated` channel (QueryClient clear + AuthProvider).
   */
  readonly apiClientFactory?: (onSessionInvalidated: () => void) => OrduraApiClient;
}

function AppProvidersInner({
  children,
  env: injectedEnv,
  envSource,
  queryClient: injectedQueryClient,
  apiClient: injectedApiClient,
  apiClientFactory,
}: AppProvidersProps) {
  // Resolve config inside ErrorBoundary (M-4) and stabilize object identity by primitive values
  // so parent re-renders with inline `env` objects NEVER recreate HttpClient or wipe in-memory tokens.
  const resolvedEnv = injectedEnv ?? read_runtime_env_config(envSource);
  const { dataMode, apiBaseUrl, appTitle } = resolvedEnv;

  const stableEnv = useMemo<RuntimeEnvConfig>(
    () => ({ dataMode, apiBaseUrl, appTitle }),
    [dataMode, apiBaseUrl, appTitle],
  );

  const [internalQueryClient] = useState<QueryClient>(() => create_query_client());
  const queryClient = injectedQueryClient ?? internalQueryClient;

  // Keep mutable refs so HttpClient stays strictly singleton while clearing active QueryClient
  // and notifying AuthProvider on unexpected session invalidations.
  const queryClientRef = useRef<QueryClient>(queryClient);
  queryClientRef.current = queryClient;

  const invalidationListenersRef = useRef<Set<SessionInvalidationListener>>(new Set());

  const handleSessionInvalidated = useCallback(() => {
    // Abort any in-flight protected queries immediately WITHOUT synchronously calling `clear()`
    // while protected routes are still mounted (clearing while `useQuery` observers are subscribed
    // triggers immediate unauthenticated refetches -> 401 storms). `AuthProvider` deterministically
    // clears QueryClient right after React commits `unauthenticated` and unmounts protected routes.
    void queryClientRef.current.cancelQueries();
    for (const listener of invalidationListenersRef.current) {
      listener();
    }
  }, []);

  const subscribe_session_invalidation = useCallback(
    (listener: SessionInvalidationListener) => {
      invalidationListenersRef.current.add(listener);
      return () => {
        invalidationListenersRef.current.delete(listener);
      };
    },
    [],
  );

  // Synchronous client for injected instances, DI factory, or Live Mode (zero async overhead in Live).
  const syncClient = useMemo<OrduraApiClient | null>(() => {
    if (injectedApiClient) {
      return injectedApiClient;
    }
    if (apiClientFactory) {
      return apiClientFactory(handleSessionInvalidated);
    }
    if (dataMode === "live") {
      return create_live_api_client({
        apiBaseUrl,
        onSessionInvalidated: handleSessionInvalidated,
      });
    }
    return null;
  }, [injectedApiClient, apiClientFactory, dataMode, apiBaseUrl, handleSessionInvalidated]);

  // Dynamic async loader exclusively for Mock Mode so Live builds strip `@/mocks/*` completely (MAJ-2).
  const [mockClient, setMockClient] = useState<OrduraApiClient | null>(null);
  const [mockLoadError, setMockLoadError] = useState<Error | null>(null);

  useEffect(() => {
    if (syncClient !== null || dataMode !== "mock") {
      setMockClient(null);
      setMockLoadError(null);
      return;
    }

    let cancelled = false;
    setMockLoadError(null);

    void load_mock_api_client({
      onSessionInvalidated: handleSessionInvalidated,
    })
      .then((loadedClient) => {
        if (!cancelled) {
          setMockClient(loadedClient);
        }
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setMockLoadError(
            error instanceof Error ? error : new Error("Failed to initialize mock data client."),
          );
        }
      });

    return () => {
      cancelled = true;
    };
  }, [syncClient, dataMode, handleSessionInvalidated]);

  if (mockLoadError) {
    // Fail-closed into ErrorBoundary if mock mode is attempted in a Live-only production build.
    throw mockLoadError;
  }

  const client = syncClient ?? mockClient;

  const contextValue = useMemo(
    () => (client ? { client, env: stableEnv, subscribe_session_invalidation } : null),
    [client, stableEnv, subscribe_session_invalidation],
  );

  return (
    <DirectionProvider dir={DEFAULT_DIRECTION}>
      <QueryClientProvider client={queryClient}>
        {contextValue ? (
          <ApiClientContextProvider value={contextValue}>
            <AuthProvider>{children}</AuthProvider>
          </ApiClientContextProvider>
        ) : (
          <AuthLoadingScreen message="جارٍ تهيئة التطبيق..." />
        )}
      </QueryClientProvider>
    </DirectionProvider>
  );
}

export function AppProviders(props: AppProvidersProps) {
  return (
    <ThemeProvider>
      <ErrorBoundary>
        <ToastProvider>
          <AppProvidersInner {...props} />
        </ToastProvider>
      </ErrorBoundary>
    </ThemeProvider>
  );
}
