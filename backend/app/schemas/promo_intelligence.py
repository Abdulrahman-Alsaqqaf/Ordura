"""
Pydantic v2 Schemas for Slice 6 (M3): Margin-Safe Promotions, Partner Capabilities,
Frozen Pre-Promo Baselines & Campaign Impact Evaluation (`ORD-IE-REQ-001 v0.3`).

Strict Guardrails:
- Exact `Decimal` monetary & ratio serialization (zero binary floats for money).
- Explicit conservative discount-bearer disclaimer (never mutates settlement contracts).
- Explicit causal disclaimer: estimated uplift, NOT causal proof (no A/B testing).
- Explicit `RULES_FIRST_V1` attribution (never labeled ML).
- Zero customer PII, zero secrets, zero raw payloads.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator

GuardrailStatus = Literal[
    "MARGIN_SAFE",
    "BLOCKED_NEGATIVE_MARGIN",
    "REVIEW_REQUIRED_MISSING_DATA",
]
PromoDiscountType = Literal["PERCENTAGE", "FIXED_AMOUNT"]
BaselineConfidenceStatus = Literal["OK", "INSUFFICIENT_DATA"]
ImpactEvaluationStatus = Literal["OK", "INSUFFICIENT_DATA", "BASELINE_NOT_FROZEN"]

CONSERVATIVE_BEARER_ASSUMPTION_AR = (
    "يُعامل الخصم تحفظيًا كأنه على حساب المطعم لغرض حاجز أمان الهامش فقط، "
    "دون تعديل عقد التسوية أو حسم الجهة المتحملة للخصم تجاريًا."
)
ESTIMATED_UPLIFT_DISCLAIMER_AR = (
    "زيادة مقدرة وليست أثرًا سببيًا مؤكدًا (بلا اختبارات A/B)؛ "
    "تعتمد المقارنة على لقطة التوقع الأساسي المجمّدة قبل العرض."
)


class PromoGuardrailPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    discount_type: PromoDiscountType
    discount_value: Decimal = Field(..., gt=Decimal("0"))
    currency: Optional[str] = Field(default="YER", min_length=3, max_length=3)
    item_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=50)
    integration_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=20)
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    branch_id: Optional[uuid.UUID] = None

    @field_validator("currency")
    @classmethod
    def _upper_iso(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip().upper()
        if len(cleaned) != 3 or not cleaned.isalpha():
            raise ValueError("'currency' must be a 3-letter ISO currency code.")
        return cleaned

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _require_tz(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v is not None and (v.tzinfo is None or v.utcoffset() is None):
            raise ValueError("Timestamps must include an explicit timezone offset.")
        return v

    @model_validator(mode="after")
    def _validate_bounds(self) -> "PromoGuardrailPreviewRequest":
        if self.discount_type == "PERCENTAGE" and self.discount_value > Decimal("100"):
            raise ValueError("Percentage discount cannot exceed 100.")
        if self.discount_type == "FIXED_AMOUNT" and not self.currency:
            raise ValueError("'currency' is required for FIXED_AMOUNT discounts.")
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValueError("'ends_at' must be after 'starts_at'.")
        return self


class PartnerPromoCapabilityDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    integration_id: uuid.UUID
    source_code: str
    source_name: str
    promotions_mode: str
    supports_scheduled_promos: bool
    capability_supported: bool
    reason_ar: str


class PromoGuardrailLineDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    menu_item_id: uuid.UUID
    internal_sku: str
    canonical_name_ar: str
    integration_id: uuid.UUID
    source_code: str
    source_name: str
    currency: str
    effective_price_yer: Decimal
    discount_amount_yer: Decimal
    discounted_price_yer: Decimal
    estimated_cost_yer: Optional[Decimal] = None
    cost_source: str
    commission_rate: Optional[Decimal] = None
    commission_source: str
    allocated_commission_yer: Optional[Decimal] = None
    post_discount_contribution_yer: Optional[Decimal] = None
    post_discount_margin_pct: Optional[Decimal] = None
    guardrail_status: GuardrailStatus
    capability_supported: bool
    missing_inputs: list[str]
    reason_ar: str

    @field_serializer(
        "effective_price_yer",
        "discount_amount_yer",
        "discounted_price_yer",
        "estimated_cost_yer",
        "allocated_commission_yer",
        "post_discount_contribution_yer",
    )
    def _ser_money(self, v: Optional[Decimal]) -> Optional[str]:
        return f"{v:.3f}" if v is not None else None

    @field_serializer("commission_rate")
    def _ser_rate(self, v: Optional[Decimal]) -> Optional[str]:
        return f"{v:.4f}" if v is not None else None

    @field_serializer("post_discount_margin_pct")
    def _ser_pct(self, v: Optional[Decimal]) -> Optional[str]:
        return f"{v:.2f}" if v is not None else None


class PromoGuardrailPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    guardrail_status: GuardrailStatus
    has_unsupported_partner: bool
    safe_count: int
    blocked_count: int
    review_required_count: int
    requires_human_approval: bool = True
    conservative_assumption_ar: str = CONSERVATIVE_BEARER_ASSUMPTION_AR
    partner_capabilities: list[PartnerPromoCapabilityDTO]
    items: list[PromoGuardrailLineDTO]
    evaluated_at: datetime


class FreezeBaselineRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_id: uuid.UUID
    integration_id: Optional[uuid.UUID] = None
    menu_item_id: Optional[uuid.UUID] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


class DailyBaselinePointDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date_local: str
    weekday: int
    expected_orders: Decimal
    expected_revenue_yer: Decimal
    expected_units: Decimal
    sample_days: int

    @field_serializer("expected_orders", "expected_units")
    def _ser_qty(self, v: Decimal) -> str:
        return f"{v:.3f}"

    @field_serializer("expected_revenue_yer")
    def _ser_rev(self, v: Decimal) -> str:
        return f"{v:.3f}"


class FrozenBaselineSnapshotDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    branch_id: uuid.UUID
    promotion_id: uuid.UUID
    integration_id: Optional[uuid.UUID] = None
    menu_item_id: Optional[uuid.UUID] = None
    baseline_model: str
    campaign_starts_at: datetime
    campaign_ends_at: datetime
    frozen_at: datetime
    baseline_orders_expected: Decimal
    baseline_revenue_yer_expected: Decimal
    baseline_units_expected: Decimal
    prior_weeks_reference: dict[str, object]
    daily_baseline: list[DailyBaselinePointDTO]
    data_freshness_at: Optional[datetime] = None
    confidence_status: BaselineConfidenceStatus
    notes: Optional[str] = None
    already_frozen: bool = False

    @field_serializer("baseline_orders_expected", "baseline_units_expected")
    def _ser_qty(self, v: Decimal) -> str:
        return f"{v:.3f}"

    @field_serializer("baseline_revenue_yer_expected")
    def _ser_rev(self, v: Decimal) -> str:
        return f"{v:.3f}"


class PromotionImpactResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    promotion_id: uuid.UUID
    promotion_title_ar: str
    branch_id: Optional[uuid.UUID] = None
    baseline_status: ImpactEvaluationStatus
    causal_disclaimer_ar: str = ESTIMATED_UPLIFT_DISCLAIMER_AR
    limitations_ar: list[str]
    campaign_starts_at: datetime
    campaign_ends_at: datetime
    comparison_through_utc: datetime
    is_campaign_ongoing: bool
    baseline_snapshot: Optional[FrozenBaselineSnapshotDTO] = None
    actual_orders_handed_over: Optional[int] = None
    actual_revenue_yer: Optional[Decimal] = None
    actual_units_sold: Optional[int] = None
    estimated_orders_uplift: Optional[Decimal] = None
    estimated_orders_uplift_pct: Optional[Decimal] = None
    estimated_revenue_uplift_yer: Optional[Decimal] = None
    estimated_revenue_uplift_pct: Optional[Decimal] = None
    estimated_units_uplift: Optional[Decimal] = None
    estimated_units_uplift_pct: Optional[Decimal] = None
    prior_weeks_comparison: Optional[dict[str, object]] = None
    evaluated_at: datetime

    @field_serializer("actual_revenue_yer", "estimated_revenue_uplift_yer")
    def _ser_rev(self, v: Optional[Decimal]) -> Optional[str]:
        return f"{v:.3f}" if v is not None else None

    @field_serializer("estimated_orders_uplift", "estimated_units_uplift")
    def _ser_qty(self, v: Optional[Decimal]) -> Optional[str]:
        return f"{v:.3f}" if v is not None else None

    @field_serializer(
        "estimated_orders_uplift_pct",
        "estimated_revenue_uplift_pct",
        "estimated_units_uplift_pct",
    )
    def _ser_pct(self, v: Optional[Decimal]) -> Optional[str]:
        return f"{v:.2f}" if v is not None else None
