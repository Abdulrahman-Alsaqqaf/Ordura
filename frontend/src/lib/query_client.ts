import { QueryClient } from "@tanstack/react-query";
import { is_abort_error, is_api_error } from "@/api/api_error";

const NON_RETRYABLE_STATUSES = new Set([400, 401, 403, 404, 409, 422, 429]);

export function create_query_client(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        gcTime: 5 * 60_000,
        refetchOnWindowFocus: false,
        retry: (failureCount, error) => {
          if (failureCount >= 1) {
            return false;
          }
          if (is_abort_error(error)) {
            return false;
          }
          if (is_api_error(error)) {
            if (error.code === "INVALID_RESPONSE") {
              return false;
            }
            if (error.status === null) {
              return error.code === "NETWORK_ERROR";
            }
            return !NON_RETRYABLE_STATUSES.has(error.status);
          }
          return false;
        },
      },
      mutations: {
        retry: false,
      },
    },
  });
}
