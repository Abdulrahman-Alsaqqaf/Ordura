/**
 * Reserved Future Modules Boundary (F0 Foundation).
 * Analytics, Forecasting, and Platform Admin surfaces are deferred and not enabled in API v2.3.0.
 */
export const RESERVED_FUTURE_ROUTES = {
  analytics: "/analytics",
  forecasting: "/forecasting",
  platform_unavailable: "/platform-unavailable",
} as const;
