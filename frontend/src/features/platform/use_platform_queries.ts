import { useQuery } from "@tanstack/react-query";
import { use_api_client } from "@/app/api_client_context";

/** Restaurants, branches, linked apps and user counts. The platform role never reads orders or sales. */
export function use_platform_overview() {
  const api = use_api_client();
  return useQuery({
    queryKey: ["platform", "overview"],
    queryFn: ({ signal }) => api.get_platform_overview!({ signal }),
    enabled: Boolean(api.get_platform_overview),
  });
}

export function use_platform_audit_events() {
  const api = use_api_client();
  return useQuery({
    queryKey: ["platform", "audit-events"],
    queryFn: ({ signal }) => api.list_platform_audit_events!({ signal }),
    enabled: Boolean(api.list_platform_audit_events),
  });
}
