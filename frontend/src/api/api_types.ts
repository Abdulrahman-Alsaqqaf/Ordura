/**
 * Derived API contract types sourced exclusively from the OpenAPI v2.4.0
 * generated schema (`./api_schema.generated.ts`).
 *
 * Do NOT manually redefine Backend DTO shapes here. Regenerate types via:
 *   npm run generate:types
 */
import type { components, paths } from "./api_schema.generated";

/* Health */
export type DatabaseHealth = components["schemas"]["DatabaseHealth"];
export type HealthResponse = components["schemas"]["HealthResponse"];

/* Authentication */
export type LoginRequest = components["schemas"]["LoginRequest"];
export type TokenResponse = components["schemas"]["TokenResponse"];
export type LogoutResponse = components["schemas"]["LogoutResponse"];
export type CurrentUserResponse = components["schemas"]["CurrentUserResponse"];

/* Branches & Active Integrations */
export type BranchSummaryDTO = components["schemas"]["BranchSummaryDTO"];
export type PlatformOverviewDTO = components["schemas"]["PlatformOverviewDTO"];
export type PlatformRestaurantDTO = components["schemas"]["PlatformRestaurantDTO"];
export type PlatformAuditEventDTO = components["schemas"]["PlatformAuditEventDTO"];
export type SalesGoalDTO = components["schemas"]["SalesGoalDTO"];
export type PasswordResetRequestDTO = components["schemas"]["PasswordResetRequestDTO"];
export type PartnerSettlementCyclesDTO = components["schemas"]["PartnerSettlementCyclesDTO"];
export type ActiveIntegrationSummaryDTO = components["schemas"]["ActiveIntegrationSummaryDTO"];

/* Orders */
export type OrderSummaryDTO = components["schemas"]["OrderSummaryDTO"];
export type OrderPartnerCountDTO = components["schemas"]["OrderPartnerCountDTO"];
export type OrderTrendPointDTO = components["schemas"]["OrderTrendPointDTO"];
export type OrderSummaryStatsDTO = components["schemas"]["OrderSummaryStatsDTO"];
export type OrderDetailDTO = components["schemas"]["OrderDetailDTO"];
export type OrderItemDTO = components["schemas"]["OrderItemDTO"];
export type OrderStatusHistoryEntryDTO = components["schemas"]["OrderStatusHistoryEntryDTO"];
export type PaginatedOrdersResponse = components["schemas"]["PaginatedResponse_OrderSummaryDTO_"];

/* Canonical Catalog & Partner Mappings */
export type MenuItemDTO = components["schemas"]["MenuItemDTO"];
export type MenuItemCreateRequest = components["schemas"]["MenuItemCreateRequest"];
export type MenuItemUpdateRequest = components["schemas"]["MenuItemUpdateRequest"];
export type PaginatedMenuItemsResponse = components["schemas"]["PaginatedResponse_MenuItemDTO_"];

export type TrustedStoreDTO = components["schemas"]["TrustedStoreDTO"];
export type PartnerMappingDTO = components["schemas"]["PartnerMappingDTO"];
export type PartnerMappingCreateRequest = components["schemas"]["PartnerMappingCreateRequest"];
export type PartnerMappingUpdateRequest = components["schemas"]["PartnerMappingUpdateRequest"];
export type PaginatedPartnerMappingsResponse =
  components["schemas"]["PaginatedResponse_PartnerMappingDTO_"];

/* Validation Errors */
export type ValidationErrorDTO = components["schemas"]["ValidationError"];
export type HTTPValidationErrorDTO = components["schemas"]["HTTPValidationError"];

/* M1 Insights, Catalog Mapping Health & Partner Commercial Scorecard */
export type ForecastEvaluationSummaryDTO =
  components["schemas"]["ForecastEvaluationSummaryDTO"];
export type ItemInsightDTO = components["schemas"]["ItemInsightDTO"];
export type BranchItemInsightsResponse =
  components["schemas"]["BranchItemInsightsResponse"];
export type UnmappedCatalogItemDTO = components["schemas"]["UnmappedCatalogItemDTO"];
export type BranchPartnerMappingHealthDTO =
  components["schemas"]["BranchPartnerMappingHealthDTO"];
export type UnlinkedOrderItemDTO = components["schemas"]["UnlinkedOrderItemDTO"];
export type CatalogMappingHealthResponse =
  components["schemas"]["CatalogMappingHealthResponse"];
export type UnsettledBalanceAgingDTO = components["schemas"]["UnsettledBalanceAgingDTO"];
export type PartnerScorecardRowDTO = components["schemas"]["PartnerScorecardRowDTO"];
export type ScorecardComparisonDriverDTO =
  components["schemas"]["ScorecardComparisonDriverDTO"];
export type PartnerCommercialScorecardResponse =
  components["schemas"]["PartnerCommercialScorecardResponse"];
export type DaypartForecastPointDTO = components["schemas"]["DaypartForecastPointDTO"];
export type DaypartTopItemDTO = components["schemas"]["DaypartTopItemDTO"];
export type DaypartForecastWindowDTO = components["schemas"]["DaypartForecastWindowDTO"];
export type ChannelDaypartMetricDTO = components["schemas"]["ChannelDaypartMetricDTO"];
export type ChannelDemandMetricDTO = components["schemas"]["ChannelDemandMetricDTO"];
export type ChannelComparisonSectionDTO = components["schemas"]["ChannelComparisonSectionDTO"];
export type BranchDaypartInsightsResponse =
  components["schemas"]["BranchDaypartInsightsResponse"];

/* M2a Unit Economics, Commission Terms & Margin Protection */
export type UpsertItemUnitEconomicsRequest =
  components["schemas"]["UpsertItemUnitEconomicsRequest"];
export type ItemUnitEconomicsDTO = components["schemas"]["ItemUnitEconomicsDTO"];
export type UpsertCategoryMarginDefaultRequest =
  components["schemas"]["UpsertCategoryMarginDefaultRequest"];
export type CategoryMarginDefaultDTO =
  components["schemas"]["CategoryMarginDefaultDTO"];
export type CreatePartnerCommissionTermRequest =
  components["schemas"]["CreatePartnerCommissionTermRequest"];
export type PartnerCommissionTermDTO =
  components["schemas"]["PartnerCommissionTermDTO"];
export type PriceOverrideSuggestionDTO =
  components["schemas"]["PriceOverrideSuggestionDTO"];
export type ItemPartnerContributionDTO =
  components["schemas"]["ItemPartnerContributionDTO"];
export type UnitEconomicsSummaryDTO =
  components["schemas"]["UnitEconomicsSummaryDTO"];
export type UnitEconomicsPartnerSummaryDTO =
  components["schemas"]["UnitEconomicsPartnerSummaryDTO"];
export type UnitEconomicsOverviewResponse =
  components["schemas"]["UnitEconomicsOverviewResponse"];

/* M2b Action Feed, Owner Daily Brief & Decision Actions */
export type OwnerDailyBriefLineDTO =
  components["schemas"]["OwnerDailyBriefLineDTO"];
export type OwnerDailyBriefDTO = components["schemas"]["OwnerDailyBriefDTO"];
export type ActionFeedItemDTO = components["schemas"]["ActionFeedItemDTO"];
export type ActionFeedCountsDTO = components["schemas"]["ActionFeedCountsDTO"];
export type ActionFeedResponse = components["schemas"]["ActionFeedResponse"];
export type ActOnDecisionRequest =
  components["schemas"]["ActOnDecisionRequest"];
export type DecisionAuditEventDTO =
  components["schemas"]["DecisionAuditEventDTO"];
export type ActOnDecisionResponse =
  components["schemas"]["ActOnDecisionResponse"];

/* M3 Margin-Safe Promotions, Partner Capabilities & Frozen Baseline Impact */
export type PromoGuardrailPreviewRequest =
  components["schemas"]["PromoGuardrailPreviewRequest"];
export type PartnerPromoCapabilityDTO =
  components["schemas"]["PartnerPromoCapabilityDTO"];
export type PromoGuardrailLineDTO =
  components["schemas"]["PromoGuardrailLineDTO"];
export type PromoGuardrailPreviewResponse =
  components["schemas"]["PromoGuardrailPreviewResponse"];
export type FreezeBaselineRequest =
  components["schemas"]["FreezeBaselineRequest"];
export type DailyBaselinePointDTO =
  components["schemas"]["DailyBaselinePointDTO"];
export type FrozenBaselineSnapshotDTO =
  components["schemas"]["FrozenBaselineSnapshotDTO"];
export type PromotionImpactResponse =
  components["schemas"]["PromotionImpactResponse"];

/* Operation Query Parameter Contracts */
export type OrdersListQuery = NonNullable<
  paths["/api/v1/orders"]["get"]["parameters"]["query"]
> & { include_training?: boolean };
export type CatalogItemsListQuery = NonNullable<
  paths["/api/v1/catalog/items"]["get"]["parameters"]["query"]
>;
export type CatalogStoresListQuery = NonNullable<
  paths["/api/v1/catalog/stores"]["get"]["parameters"]["query"]
>;
export type CatalogMappingsListQuery = NonNullable<
  paths["/api/v1/catalog/mappings"]["get"]["parameters"]["query"]
>;

/* Derived Domain Literal Unions */
export type CanonicalOrderStatus = OrderSummaryDTO["status"];
export type OrderStatusOrigin = OrderDetailDTO["status_origin"];
export type OrderTransitionKind = NonNullable<OrderStatusHistoryEntryDTO["transition_kind"]>;
export type OrderIgnoredReason = NonNullable<OrderStatusHistoryEntryDTO["ignored_reason"]>;
export type PartnerMatchMethod = PartnerMappingDTO["match_method"];
export type OrdersSortBy = NonNullable<OrdersListQuery["sort_by"]>;
export type OrdersSortOrder = NonNullable<OrdersListQuery["sort_order"]>;
