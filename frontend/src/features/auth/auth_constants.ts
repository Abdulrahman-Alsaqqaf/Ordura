export const OFFICIAL_ROLES = [
  "RESTAURANT_ADMIN",
  "BRANCH_SUPERVISOR",
  "CASHIER",
  "PLATFORM_SUPER_ADMIN",
] as const;

export type OfficialRole = (typeof OFFICIAL_ROLES)[number];

export const auth_query_keys = {
  all: ["auth"] as const,
  current_user: () => [...auth_query_keys.all, "me"] as const,
} as const;
