import { createContext, useContext } from "react";
import type { OrduraApiClient } from "@/api/api_client";
import type { RuntimeEnvConfig } from "@/lib/env_config";

export type SessionInvalidationListener = () => void;

export interface ApiClientContextValue {
  readonly client: OrduraApiClient;
  readonly env: RuntimeEnvConfig;
  readonly subscribe_session_invalidation: (
    listener: SessionInvalidationListener,
  ) => () => void;
}

const ApiClientContext = createContext<ApiClientContextValue | null>(null);

export const ApiClientContextProvider = ApiClientContext.Provider;

export function use_api_client(): OrduraApiClient {
  const ctx = useContext(ApiClientContext);
  if (!ctx) {
    throw new Error("use_api_client must be used within AppProviders.");
  }
  return ctx.client;
}

export function use_runtime_env(): RuntimeEnvConfig {
  const ctx = useContext(ApiClientContext);
  if (!ctx) {
    throw new Error("use_runtime_env must be used within AppProviders.");
  }
  return ctx.env;
}

export function use_session_invalidation_subscription(): (
  listener: SessionInvalidationListener,
) => () => void {
  const ctx = useContext(ApiClientContext);
  if (!ctx) {
    throw new Error("use_session_invalidation_subscription must be used within AppProviders.");
  }
  return ctx.subscribe_session_invalidation;
}
