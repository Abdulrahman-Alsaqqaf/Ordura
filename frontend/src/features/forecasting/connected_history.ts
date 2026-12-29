// Only training tenants can see the corresponding synthetic branch series.
const trainingScopes = new Map<string, { readonly slug: string; readonly branchId: string }>([
  ["1d52a8c4-babb-4448-9b08-e3809e6d7d3b", { slug: "sanaa-shaibani-golden", branchId: "17a07cc0-2bf1-4758-bf68-e5912b2a8958" }],
  ["e20d1e08-f443-4736-b5f9-ffbfd49dc45b", { slug: "sanaa-shawaya-altazaj", branchId: "f3270aeb-4dec-410a-978d-9a0902b66e80" }],
  ["a1987c53-c6bb-41b3-a3e3-b0fbbe577bb5", { slug: "sanaa-pastry-pioneer", branchId: "7f4507ba-7463-4701-a58a-8c879ca9e298" }],
  ["7f80690a-d626-4254-8d10-e0319b3ce5f6", { slug: "sanaa-almathaq-alraqi", branchId: "f88fbffc-0757-4550-bef1-c991cf22c769" }],
  ["31375579-1cb4-45f9-b8dd-7f66ed234691", { slug: "sanaa-castle", branchId: "2080949d-1e71-4adb-b134-4713a87b6010" }],
  ["b216eed7-467c-4446-a753-4558933f4781", { slug: "sanaa-hazem", branchId: "5c0d1910-5fcc-43f4-8e53-b8d6801c9c13" }],
  ["4b0d91b7-d91c-4278-bf20-d77c83dba08d", { slug: "sanaa-downtown", branchId: "6491de63-a612-436f-a7e6-95cc27ee8c23" }],
]);

export type InsightsDataSource = "combined" | "training" | "connected";

/**
 * Immutable Yemen-local (`Asia/Aden`) bounds of the Sanaa synthetic reference archive
 * (`demo_forecast.json`, 180 days: `2026-07-02` through `2026-12-28`, inclusive).
 * Kept lightweight here so Live builds never pull the static JSON archive into the main bundle.
 */
export const SYNTHETIC_ARCHIVE_START = "2026-07-02";
export const SYNTHETIC_ARCHIVE_END = "2026-12-28";

/**
 * Checks whether the 180-day local Yemen window ending on `throughIsoDate`
 * (`[through - 179 days, through]`, inclusive) intersects the immutable
 * Sanaa synthetic archive interval (`[2026-07-02, 2026-12-28]`, inclusive).
 * Fails closed (`false`) if `throughIsoDate` is not a valid `YYYY-MM-DD` date.
 */
export function does_180d_window_overlap_synthetic_archive(throughIsoDate: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(throughIsoDate)) {
    return false;
  }
  const endMs = Date.parse(`${throughIsoDate}T00:00:00Z`);
  if (Number.isNaN(endMs)) {
    return false;
  }
  const startIso = new Date(endMs - 179 * 86_400_000).toISOString().slice(0, 10);
  return startIso <= SYNTHETIC_ARCHIVE_END && throughIsoDate >= SYNTHETIC_ARCHIVE_START;
}

export function trainingSlug(user?: { tenant_id?: string | null; role: string } | null) {
  return user?.role === "RESTAURANT_ADMIN" && user.tenant_id
    ? trainingScopes.get(user.tenant_id)?.slug
    : undefined;
}

export function trainingBranchId(user?: { tenant_id?: string | null; role: string } | null) {
  return user?.role === "RESTAURANT_ADMIN" && user.tenant_id
    ? trainingScopes.get(user.tenant_id)?.branchId
    : undefined;
}

/**
 * Validates the `?source=` query parameter explicitly:
 * - Omitted (`null` or empty): keeps `"combined"` as default for scoped training admins.
 * - Valid explicit values (`"combined" | "training" | "connected"`): preserved verbatim.
 * - Any unknown URL value: fails closed to `"connected"` so unrecognized URL parameters
 *   never silently enable synthetic training overlay.
 */
export function resolve_insights_data_source(rawSource: string | null): {
  readonly source: InsightsDataSource;
  readonly invalidSourceRequested: boolean;
} {
  if (rawSource === null || rawSource === "") {
    return { source: "combined", invalidSourceRequested: false };
  }
  if (rawSource === "combined" || rawSource === "training" || rawSource === "connected") {
    return { source: rawSource, invalidSourceRequested: false };
  }
  return { source: "connected", invalidSourceRequested: true };
}
