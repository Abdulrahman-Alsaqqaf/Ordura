"""
Pydantic v2 Schemas for Slice 4 (M2a): Unit Economics, Commission Terms & Margin Alerts.

All monetary values serialize strictly as fixed 3-decimal strings (`NUMERIC(14, 3)` / `Decimal`),
commission rates serialize as fixed 4-decimal strings (`0.0000..1.0000`), and margin percentages
serialize as fixed 2-decimal strings (`0.01..99.99`). Binary floats are never emitted for money.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator

CommissionCalculationBasis = Literal[
    "RESTAURANT_SALES_EXCL_DELIVERY",
    "GROSS_INCLUDING_DELIVERY",
    "NET_AFTER_MERCHANT_DISCOUNT",
]
CostSource = Literal[
    "ITEM_COST",
    "ITEM_MARGIN_OVERRIDE",
    "CATEGORY_DEFAULT_MARGIN",
    "UNAVAILABLE",
]
CommissionSource = Literal[
    "COMMISSION_TERMS",
    "SETTLEMENT_AGREEMENT_FALLBACK",
    "UNAVAILABLE",
]
EstimationStatus = Literal["ESTIMATED", "UNAVAILABLE"]
MarginAlertLevel = Literal["NEGATIVE_MARGIN", "WEAK_MARGIN", "HEALTHY", "UNAVAILABLE"]

UNIT_ECONOMICS_DISCLAIMER_AR = (
    "تقديرية لمساعدة القرار وليست ربحًا محاسبيًا نهائيًا. تُستبعد رسوم التوصيل دائمًا من مبيعات المطعم، "
    "ولا يُفترض تحمل أي خصم ترويجي غير مسجل."
)


def _fmt_money(val: Optional[Decimal]) -> Optional[str]:
    return f"{val:.3f}" if val is not None else None


def _fmt_rate(val: Optional[Decimal]) -> Optional[str]:
    return f"{val:.4f}" if val is not None else None


def _fmt_pct(val: Optional[Decimal]) -> Optional[str]:
    return f"{val:.2f}" if val is not None else None


def _check_decimal_scale(val: Optional[Decimal], max_scale: int, field_name: str) -> Optional[Decimal]:
    if val is None:
        return None
    if val.is_nan() or val.is_infinite():
        raise ValueError(f"'{field_name}' must be finite.")
    exp = val.as_tuple().exponent
    if isinstance(exp, int) and exp < -max_scale:
        raise ValueError(f"'{field_name}' supports at most {max_scale} decimal places.")
    return val


class UpsertItemUnitEconomicsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    estimated_cost_yer: Optional[Decimal] = Field(default=None, ge=Decimal("0"))
    margin_override_pct: Optional[Decimal] = Field(
        default=None, gt=Decimal("0"), lt=Decimal("100")
    )
    notes: Optional[str] = Field(default=None, max_length=1000)

    @field_validator("estimated_cost_yer")
    @classmethod
    def _validate_cost_scale(cls, v: Optional[Decimal]) -> Optional[Decimal]:
        return _check_decimal_scale(v, 3, "estimated_cost_yer")

    @field_validator("margin_override_pct")
    @classmethod
    def _validate_margin_scale(cls, v: Optional[Decimal]) -> Optional[Decimal]:
        return _check_decimal_scale(v, 2, "margin_override_pct")

    @model_validator(mode="after")
    def _require_at_least_one(self) -> "UpsertItemUnitEconomicsRequest":
        if self.estimated_cost_yer is None and self.margin_override_pct is None:
            raise ValueError(
                "At least one of 'estimated_cost_yer' or 'margin_override_pct' must be provided."
            )
        return self


class ItemUnitEconomicsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    menu_item_id: uuid.UUID
    internal_sku: str
    canonical_name_ar: str
    category_id: Optional[uuid.UUID] = None
    category_name_ar: Optional[str] = None
    estimated_cost_yer: Optional[Decimal] = None
    margin_override_pct: Optional[Decimal] = None
    notes: Optional[str] = None
    updated_at: datetime

    @field_serializer("estimated_cost_yer")
    def _ser_cost(self, v: Optional[Decimal]) -> Optional[str]:
        return _fmt_money(v)

    @field_serializer("margin_override_pct")
    def _ser_margin(self, v: Optional[Decimal]) -> Optional[str]:
        return _fmt_pct(v)


class UpsertCategoryMarginDefaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_margin_pct: Decimal = Field(gt=Decimal("0"), lt=Decimal("100"))
    notes: Optional[str] = Field(default=None, max_length=1000)

    @field_validator("default_margin_pct")
    @classmethod
    def _validate_scale(cls, v: Decimal) -> Decimal:
        checked = _check_decimal_scale(v, 2, "default_margin_pct")
        return checked  # type: ignore[return-value]


class CategoryMarginDefaultDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    category_id: uuid.UUID
    category_name_ar: str
    default_margin_pct: Decimal
    notes: Optional[str] = None
    updated_at: datetime

    @field_serializer("default_margin_pct")
    def _ser_margin(self, v: Decimal) -> str:
        return f"{v:.2f}"


class CreatePartnerCommissionTermRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    integration_id: uuid.UUID
    commission_rate: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))
    calculation_basis: CommissionCalculationBasis = "RESTAURANT_SALES_EXCL_DELIVERY"
    effective_from: datetime
    effective_to: Optional[datetime] = None
    notes: Optional[str] = Field(default=None, max_length=1000)

    @field_validator("commission_rate")
    @classmethod
    def _validate_rate_scale(cls, v: Decimal) -> Decimal:
        checked = _check_decimal_scale(v, 4, "commission_rate")
        return checked  # type: ignore[return-value]

    @field_validator("effective_from", "effective_to")
    @classmethod
    def _require_tz_aware(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v is not None and (v.tzinfo is None or v.utcoffset() is None):
            raise ValueError("Timestamps must include an explicit timezone offset.")
        return v

    @model_validator(mode="after")
    def _validate_window(self) -> "CreatePartnerCommissionTermRequest":
        if self.effective_to is not None and self.effective_to <= self.effective_from:
            raise ValueError("'effective_to' must be strictly after 'effective_from'.")
        return self


class PartnerCommissionTermDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    integration_id: uuid.UUID
    source_code: str
    source_name: str
    commission_rate: Decimal
    commission_rate_pct: Decimal
    calculation_basis: CommissionCalculationBasis
    effective_from: datetime
    effective_to: Optional[datetime] = None
    notes: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    @field_serializer("commission_rate")
    def _ser_rate(self, v: Decimal) -> str:
        return f"{v:.4f}"

    @field_serializer("commission_rate_pct")
    def _ser_rate_pct(self, v: Decimal) -> str:
        return f"{v:.2f}"


class PriceOverrideSuggestionDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    menu_item_id: uuid.UUID
    integration_id: uuid.UUID
    alert_level: Literal["NEGATIVE_MARGIN", "WEAK_MARGIN"]
    current_price_yer: Decimal
    suggested_price_yer: Optional[Decimal] = None
    target_margin_pct: Decimal
    reason_ar: str
    target_route: str = "/catalog/pricing"

    @field_serializer("current_price_yer", "suggested_price_yer")
    def _ser_money(self, v: Optional[Decimal]) -> Optional[str]:
        return _fmt_money(v)

    @field_serializer("target_margin_pct")
    def _ser_pct(self, v: Decimal) -> str:
        return f"{v:.2f}"


class ItemPartnerContributionDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    menu_item_id: uuid.UUID
    internal_sku: str
    canonical_name_ar: str
    category_id: Optional[uuid.UUID] = None
    category_name_ar: Optional[str] = None
    integration_id: uuid.UUID
    source_code: str
    source_name: str
    currency: str
    eligible_item_price_yer: Decimal
    price_source: Literal["PARTNER_OVERRIDE", "BASE_PRICE"]
    merchant_discount_share_yer: Decimal
    estimated_cost_yer: Optional[Decimal] = None
    cost_source: CostSource
    commission_rate: Optional[Decimal] = None
    commission_rate_pct: Optional[Decimal] = None
    commission_source: CommissionSource
    calculation_basis: Optional[CommissionCalculationBasis] = None
    allocated_partner_commission_yer: Optional[Decimal] = None
    estimated_contribution_yer: Optional[Decimal] = None
    net_margin_pct: Optional[Decimal] = None
    estimation_status: EstimationStatus
    missing_inputs: list[str]
    alert_level: MarginAlertLevel
    formula_summary: str
    price_override_suggestion: Optional[PriceOverrideSuggestionDTO] = None

    @field_serializer(
        "eligible_item_price_yer",
        "merchant_discount_share_yer",
        "estimated_cost_yer",
        "allocated_partner_commission_yer",
        "estimated_contribution_yer",
    )
    def _ser_money(self, v: Optional[Decimal]) -> Optional[str]:
        return _fmt_money(v)

    @field_serializer("commission_rate")
    def _ser_rate(self, v: Optional[Decimal]) -> Optional[str]:
        return _fmt_rate(v)

    @field_serializer("commission_rate_pct", "net_margin_pct")
    def _ser_pct(self, v: Optional[Decimal]) -> Optional[str]:
        return _fmt_pct(v)


class UnitEconomicsSummaryDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_pairs: int
    estimated_pairs: int
    unavailable_pairs: int
    negative_margin_count: int
    weak_margin_count: int
    healthy_count: int


class UnitEconomicsPartnerSummaryDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    integration_id: uuid.UUID
    source_code: str
    source_name: str
    effective_commission_rate: Optional[Decimal] = None
    effective_commission_rate_pct: Optional[Decimal] = None
    commission_source: CommissionSource
    calculation_basis: Optional[CommissionCalculationBasis] = None

    @field_serializer("effective_commission_rate")
    def _ser_rate(self, v: Optional[Decimal]) -> Optional[str]:
        return _fmt_rate(v)

    @field_serializer("effective_commission_rate_pct")
    def _ser_pct(self, v: Optional[Decimal]) -> Optional[str]:
        return _fmt_pct(v)


class UnitEconomicsOverviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_id: Optional[uuid.UUID] = None
    as_of: datetime
    weak_margin_threshold_pct: Decimal
    target_margin_pct: Decimal
    disclaimer_ar: str = UNIT_ECONOMICS_DISCLAIMER_AR
    summary: UnitEconomicsSummaryDTO
    partners: list[UnitEconomicsPartnerSummaryDTO]
    commission_terms: list[PartnerCommissionTermDTO]
    category_margin_defaults: list[CategoryMarginDefaultDTO]
    item_unit_economics: list[ItemUnitEconomicsDTO]
    contributions: list[ItemPartnerContributionDTO]
    alerts: list[PriceOverrideSuggestionDTO]

    @field_serializer("weak_margin_threshold_pct", "target_margin_pct")
    def _ser_pct(self, v: Decimal) -> str:
        return f"{v:.2f}"
