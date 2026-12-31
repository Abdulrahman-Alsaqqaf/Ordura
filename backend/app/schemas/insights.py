"""
Pydantic v2 Response Contracts for Slice M1 Insights, Catalog Mapping Health,
and Partner Commercial Scorecard + Unsettled Balance Aging (`ORD-IE-REQ-001 v0.3`).

Strict Guarantees:
- Zero floating-point monetary fields (`Decimal` serialized as exact 3-decimal strings).
- Explicit `INSUFFICIENT_DATA` and `unavailable` states without fabricated numbers.
- Zero internal secrets, tokens, DSNs, or raw webhook payloads.
- Zero bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_serializer


ConfidenceLevel = Literal["HIGH", "MEDIUM", "LOW", "INSUFFICIENT_DATA"]
EvaluationStatus = Literal["OK", "INSUFFICIENT_DATA"]
DaypartCode = Literal["MORNING", "LUNCH", "AFTERNOON", "DINNER", "LATE_NIGHT"]
DaypartStatus = Literal["OK", "INSUFFICIENT_DATA", "INACTIVE_WINDOW"]
CommissionStatus = Literal["estimated", "unavailable"]
ScorecardDataMode = Literal["live", "combined_training"]
ComparisonDriverCode = Literal["COMMISSION", "CANCELLATION_RATE", "AOV", "UNSETTLED_AGING"]


def _ser_money(value: Optional[Decimal]) -> Optional[str]:
    if value is None:
        return None
    return f"{value.quantize(Decimal('0.001')):.3f}"


def _ser_rate(value: Optional[Decimal]) -> Optional[str]:
    if value is None:
        return None
    return f"{value.quantize(Decimal('0.01')):.2f}"


# =============================================================================
# 1. Forecast & Item Insights (`IE-DF-001/005/006`)
# =============================================================================


class ForecastEvaluationSummaryDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: EvaluationStatus
    winning_model: str
    baseline_model: str
    mae: Optional[float] = None
    wape: Optional[float] = None
    baseline_mae: Optional[float] = None
    baseline_wape: Optional[float] = None
    beats_baseline: Optional[bool] = None
    evaluated_points: int = 0
    confidence_level: ConfidenceLevel
    insufficient_data_reason: Optional[str] = None
    data_freshness_at: Optional[str] = None
    rationale: Optional[str] = None


class ItemInsightDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Existing backward-compatible fields
    name: str
    sku: str
    model: str
    category: str
    daily: list[float]
    sold: int
    recent: int
    prior: int
    advice: str
    action: str

    # Additive IE-DF-001/005/006 evaluation fields
    winning_model: str
    baseline_model: str
    mae: Optional[float] = None
    wape: Optional[float] = None
    beats_baseline: Optional[bool] = None
    data_freshness_at: Optional[str] = None
    confidence_level: ConfidenceLevel
    insufficient_data_reason: Optional[str] = None


class OrdersForecastDayDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: str
    expected: int
    low: int
    high: int


class OrdersBacktestDayDTO(BaseModel):
    """A past day the model had not seen when it predicted it."""

    model_config = ConfigDict(extra="forbid")

    date: str
    actual: int
    predicted: int


class DemandEffectDTO(BaseModel):
    """A learned calendar effect. `change` 0.2 means 20% more orders than an average day."""

    model_config = ConfigDict(extra="forbid")

    code: Literal[
        "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY",
        "PUBLIC_HOLIDAY", "EARLY_MONTH", "LATE_MONTH",
    ]
    change: float


class OrdersForecastDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    is_machine_learning: bool
    wape: float
    baseline_model: str
    baseline_wape: float
    evaluated_days: int
    days: list[OrdersForecastDayDTO]
    backtest: list[OrdersBacktestDayDTO] = Field(default_factory=list)
    effects: list[DemandEffectDTO] = Field(default_factory=list)


class BranchItemInsightsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    through: str
    orders: int
    data_freshness_at: Optional[str] = None
    evaluation: ForecastEvaluationSummaryDTO
    includes_simulated_orders: bool = Field(
        default=False,
        description="True when the figures include simulated (`SIM-`) orders, which are not real sales.",
    )
    orders_forecast: Optional[OrdersForecastDTO] = None
    items: list[ItemInsightDTO]


# =============================================================================
# 2. Catalog Mapping Health (`IE-CAT-001`, unblocks `OAD-07 A1`)
# =============================================================================


class UnmappedCatalogItemDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: uuid.UUID
    sku: str
    name: str
    category: Optional[str] = None
    partner_integration_id: uuid.UUID
    partner_name: str
    branch_id: uuid.UUID
    branch_name: str


class BranchPartnerMappingHealthDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_id: uuid.UUID
    branch_code: str
    branch_name: str
    partner_integration_id: uuid.UUID
    partner_source_code: str
    partner_name: str
    external_store_ids: list[str]
    targeted_active_items_count: int
    mapped_items_count: int
    unmapped_items_count: int
    unmapped_rate: float
    unmapped_items: list[UnmappedCatalogItemDTO]


class CatalogMappingHealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generated_at: datetime
    total_targeted_pairs: int
    total_mapped_pairs: int
    total_unmapped_pairs: int
    overall_unmapped_rate: float
    channels: list[BranchPartnerMappingHealthDTO]


class UnlinkedOrderItemDTO(BaseModel):
    """A dish an app sold that has no active link to the menu."""

    model_config = ConfigDict(extra="forbid")

    branch_id: uuid.UUID
    branch_name: str
    integration_id: uuid.UUID
    source_code: str
    partner_name: str
    external_store_id: str
    external_item_id: Optional[str] = None
    item_name: str
    unit_price: Decimal
    orders_count: int
    quantity: int
    last_ordered_at: datetime
    suggested_menu_item_id: Optional[uuid.UUID] = None


# =============================================================================
# 3. Partner Commercial Scorecard & Unsettled Balance Aging (`IE-PAR-001/002/003`)
# =============================================================================


class UnsettledBalanceAgingDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bucket_0_7_days_yer: Decimal = Field(default=Decimal("0.000"))
    bucket_8_15_days_yer: Decimal = Field(default=Decimal("0.000"))
    bucket_16_30_days_yer: Decimal = Field(default=Decimal("0.000"))
    bucket_over_30_days_yer: Decimal = Field(default=Decimal("0.000"))
    total_unsettled_yer: Decimal = Field(default=Decimal("0.000"))
    unclaimed_orders_count: int = 0
    unclaimed_orders_amount_yer: Decimal = Field(default=Decimal("0.000"))
    open_settlements_count: int = 0
    open_settlements_remaining_yer: Decimal = Field(default=Decimal("0.000"))
    draft_settlements_count: int = 0
    approved_settlements_count: int = 0
    partially_paid_settlements_count: int = 0

    @field_serializer(
        "bucket_0_7_days_yer",
        "bucket_8_15_days_yer",
        "bucket_16_30_days_yer",
        "bucket_over_30_days_yer",
        "total_unsettled_yer",
        "unclaimed_orders_amount_yer",
        "open_settlements_remaining_yer",
    )
    def _serialize_money(self, v: Decimal) -> str:
        return f"{v.quantize(Decimal('0.001')):.3f}"


class PartnerScorecardRowDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    partner_integration_id: uuid.UUID
    partner_source_code: str
    partner_name: str
    eligible_orders_count: int
    cancelled_orders_count: int
    cancellation_numerator: int
    cancellation_denominator: int
    cancellation_rate: Optional[float] = None
    restaurant_sales_yer: Decimal
    aov_yer: Optional[Decimal] = None
    commission_status: CommissionStatus
    commission_rate: Optional[Decimal] = None
    estimated_commission_yer: Optional[Decimal] = None
    estimated_net_revenue_yer: Optional[Decimal] = None
    unsettled_balance_aging: UnsettledBalanceAgingDTO

    @field_serializer(
        "restaurant_sales_yer",
        "aov_yer",
        "estimated_commission_yer",
        "estimated_net_revenue_yer",
    )
    def _serialize_money(self, v: Optional[Decimal]) -> Optional[str]:
        return _ser_money(v)

    @field_serializer("commission_rate")
    def _serialize_rate(self, v: Optional[Decimal]) -> Optional[str]:
        return _ser_rate(v)


class ScorecardComparisonDriverDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    driver_code: ComparisonDriverCode
    title_ar: str
    summary_ar: str


class PartnerCommercialScorecardResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_id: uuid.UUID
    branch_code: str
    branch_name: str
    currency: str = "YER"
    timezone: str = "Asia/Aden"
    days: int
    window_start: str
    window_end: str
    data_mode: ScorecardDataMode
    training_excluded_from_aging: bool = True
    generated_at: datetime
    comparison_available: bool
    comparison_insufficient_reason: Optional[str] = None
    comparison_drivers: list[ScorecardComparisonDriverDTO]
    partners: list[PartnerScorecardRowDTO]


# =============================================================================
# 4. Daypart Demand Forecasting & Channel Demand Comparison (`IE-DF-003/004`)
# =============================================================================


class DaypartForecastPointDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    forecast_date: str
    predicted_orders: float
    is_yemen_weekend: bool


class DaypartTopItemDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sku: str
    name: str
    category: Optional[str] = None
    observed_quantity: int
    active_days: int
    status: EvaluationStatus
    next_day_forecast: Optional[float] = None
    seven_day_forecast_total: Optional[float] = None
    horizon_forecast_total: Optional[float] = None
    mae: Optional[float] = None
    wape: Optional[float] = None
    insufficient_data_reason: Optional[str] = None


class DaypartForecastWindowDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    daypart_code: DaypartCode
    label_ar: str
    start_hour_local: int
    end_hour_local: int
    window_label_local: str
    status: DaypartStatus
    model_name: str
    observed_orders_count: int
    observed_order_share_pct: float
    active_days_count: int
    next_day_forecast: Optional[float] = None
    seven_day_forecast_total: Optional[float] = None
    horizon_forecast_total: Optional[float] = None
    mae: Optional[float] = None
    wape: Optional[float] = None
    evaluated_points: int = 0
    confidence_level: ConfidenceLevel
    insufficient_data_reason: Optional[str] = None
    data_freshness_at: Optional[str] = None
    daily_forecast: list[DaypartForecastPointDTO]
    top_items: list[DaypartTopItemDTO]


class ChannelDaypartMetricDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    daypart_code: DaypartCode
    label_ar: str
    orders_count: int
    partner_daypart_share_pct: float
    daypart_channel_share_pct: float
    avg_daily_orders: float


class ChannelDemandMetricDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    partner_integration_id: uuid.UUID
    partner_source_code: str
    partner_name: str
    orders_count: int
    order_share_pct: float
    active_days_count: int
    avg_daily_orders: float
    avg_active_day_orders: float
    peak_daypart_code: Optional[DaypartCode] = None
    peak_daypart_label_ar: Optional[str] = None
    daypart_breakdown: list[ChannelDaypartMetricDTO]


class ChannelComparisonSectionDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comparison_available: bool
    comparison_insufficient_reason: Optional[str] = None
    total_eligible_orders: int
    active_partners_count: int
    summary_insights_ar: list[str]
    channels: list[ChannelDemandMetricDTO]


class BranchDaypartInsightsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_id: uuid.UUID
    branch_code: str
    branch_name: str
    timezone: str = "Asia/Aden"
    operating_hours_source: Literal["OBSERVED_ORDERS"] = "OBSERVED_ORDERS"
    window_start: str
    window_end: str
    history_days: int
    horizon_days: int
    baseline_model: str = "SeasonalNaive(7)"
    data_mode: ScorecardDataMode
    is_training_overlay: bool
    total_eligible_orders: int
    data_freshness_at: Optional[str] = None
    generated_at: datetime
    dayparts: list[DaypartForecastWindowDTO]
    channel_comparison: ChannelComparisonSectionDTO
