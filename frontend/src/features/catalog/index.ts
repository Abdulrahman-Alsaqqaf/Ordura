/**
 * Canonical Catalog Management & Partner Mappings Feature Module Boundary (API Contract v2.3.0).
 * - F3.2–F3.3: Canonical catalog menu items management (Create, Read, Partial Update, Activate/Deactivate).
 * - F4: Trusted stores discovery & Option A partner item mappings (no DELETE, no /unmapped-items).
 */
export const PARTNER_MATCH_METHODS = ["EXTERNAL_ID", "NORMALIZED_NAME"] as const;

export { catalog_query_keys } from "./catalog_query_keys";

export * from "./catalog_filters";
export * from "./catalog_item_schema";
export * from "./partner_mapping_filters";
export * from "./partner_mapping_schema";
export * from "./use_catalog_queries";
