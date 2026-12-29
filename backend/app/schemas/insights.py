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


class BranchItemInsightsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    through: str
    orders: int
    data_freshness_at: Optional[str] = None
    evaluation: ForecastEvaluationSummaryDTO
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
