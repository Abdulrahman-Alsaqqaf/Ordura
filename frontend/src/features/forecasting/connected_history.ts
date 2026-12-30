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

/** First and last dates of the simulated operation in `backend/app/data/sanaa_operations.json`. */
export const ARCHIVE_FIRST_DAY = "2026-07-02";
export const ARCHIVE_LAST_DAY = "2027-06-30";

const DAY_MS = 86_400_000;
const YEMEN_OFFSET_MS = 3 * 3_600_000;

function shift_days(iso: string, days: number): string {
  return new Date(Date.parse(`${iso}T00:00:00Z`) + days * DAY_MS).toISOString().slice(0, 10);
}

/** Same rule as `archive_date_bounds()` in the API: at most 180 complete days, ending yesterday in Yemen. */
export function archive_window(nowMs = Date.now()): { readonly start: string; readonly end: string } {
  const yesterday = new Date(nowMs + YEMEN_OFFSET_MS - DAY_MS).toISOString().slice(0, 10);
  const end = yesterday < ARCHIVE_LAST_DAY ? yesterday : ARCHIVE_LAST_DAY;
  const start = shift_days(end, -179);
  return { start: start > ARCHIVE_FIRST_DAY ? start : ARCHIVE_FIRST_DAY, end };
}

/** Whether the 180-day window ending on `throughIsoDate` includes any archive day. Invalid dates give `false`. */
export function does_180d_window_overlap_synthetic_archive(throughIsoDate: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(throughIsoDate) || Number.isNaN(Date.parse(`${throughIsoDate}T00:00:00Z`))) {
    return false;
  }
  return shift_days(throughIsoDate, -179) <= ARCHIVE_LAST_DAY && throughIsoDate >= ARCHIVE_FIRST_DAY;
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
