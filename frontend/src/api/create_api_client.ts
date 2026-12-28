import type { DataMode } from "@/lib/env_config";
import type { OrduraApiClient } from "./api_client";
import { LiveApiClient } from "./live_api_client";

export interface CreateApiClientOptions {
  readonly dataMode: DataMode;
  readonly apiBaseUrl: string;
  readonly onSessionInvalidated?: () => void;
}

export interface CreateLiveApiClientOptions {
  readonly apiBaseUrl: string;
  readonly onSessionInvalidated?: () => void;
}

export interface LoadMockApiClientOptions {
  readonly onSessionInvalidated?: () => void;
}

/**
 * Synchronous factory for `LiveApiClient` (zero mock dependency in the Live call graph).
 */
export function create_live_api_client(options: CreateLiveApiClientOptions): OrduraApiClient {
  return new LiveApiClient({
    baseUrl: options.apiBaseUrl,
    onSessionInvalidated: options.onSessionInvalidated,
  });
}

/**
 * Build-time gated dynamic loader for `MockApiClient`.
 * When built with `VITE_DATA_MODE=live`, `__ORDURA_ENABLE_MOCK__` folds to `false` and
 * Vite/Rolldown eliminates the `@/mocks/*` graph completely from `dist/**` (MAJ-2).
 */
export async function load_mock_api_client(
  options: LoadMockApiClientOptions = {},
): Promise<OrduraApiClient> {
  if (!__ORDURA_ENABLE_MOCK__) {
    throw new Error(
      "Mock data mode is disabled in Live production builds (VITE_DATA_MODE=live).",
    );
  }

  const { MockApiClient } = await import("@/mocks/mock_api_client");
  const dataset = import.meta.env.PROD
    ? (await import("@/mocks/sanaa_seed")).create_sanaa_demo_dataset()
    : undefined;
  return new MockApiClient({
    dataset,
    onSessionInvalidated: options.onSessionInvalidated,
  });
}

/**
 * Single seam resolving `MockApiClient` vs `LiveApiClient` based strictly on
 * validated `dataMode` (`mock` | `live`).
 */
export async function create_api_client(
  options: CreateApiClientOptions,
): Promise<OrduraApiClient> {
  if (options.dataMode === "mock") {
    return load_mock_api_client({
      onSessionInvalidated: options.onSessionInvalidated,
    });
  }

  return create_live_api_client({
    apiBaseUrl: options.apiBaseUrl,
    onSessionInvalidated: options.onSessionInvalidated,
  });
}
