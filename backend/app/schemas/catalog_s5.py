"""Pydantic v2 schemas for ORDURA Slice S5 (Categories, Base Price, Partner Overrides,
Apply to All + Force Override, Availability, Targeted Promotions & Audit Events)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_serializer

PartnerPriceSyncStatus = Literal[
    "LOCAL_SAVED",
    "PENDING",
    "PROCESSING",
    "SYNCED",
    "RETRYING",
    "FAILED",
    "UNMAPPED",
    "SUPERSEDED",
]
PromotionDiscountType = Literal["PERCENTAGE", "FIXED_AMOUNT"]
CatalogAuditEntityType = Literal[
    "CATEGORY", "MENU_ITEM", "PARTNER_PRICE", "BULK_PRICE_APPLY", "AVAILABILITY", "PROMOTION"
]
BulkPriceDecision = Literal["APPLY_UPDATE", "APPLY_CREATE", "SKIP_LOCKED_OVERRIDE", "SKIP_UNMAPPED"]


def _fmt3(val: Optional[Decimal]) -> Optional[str]:
    if val is None:
        return None
    return f"{val.quantize(Decimal('0.001'))}"


class MenuCategoryDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID
    name_ar: str
    name_en: Optional[str] = None
    sort_order: int
    is_active: bool
    created_at: datetime
    updated_at: datetime


class CreateMenuCategoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name_ar: str = Field(..., min_length=1, max_length=100)
    name_en: Optional[str] = Field(default=None, max_length=100)
    sort_order: int = Field(default=0, ge=0)
    is_active: bool = True


class UpdateMenuCategoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name_ar: Optional[str] = Field(default=None, min_length=1, max_length=100)
    name_en: Optional[str] = Field(default=None, max_length=100)
    sort_order: Optional[int] = Field(default=None, ge=0)
    is_active: Optional[bool] = None


class MenuItemPartnerPriceDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: Optional[uuid.UUID] = None
    menu_item_id: uuid.UUID
    integration_id: uuid.UUID
    source_code: str
    source_name: str
    is_mapped: bool
    override_price: Optional[Decimal] = None
    effective_price: Decimal
    currency: str
    is_override_locked: bool
    is_available: bool
    sync_status: PartnerPriceSyncStatus
    last_applied_base_version: Optional[int] = None
    partner_confirmed_version: Optional[int] = None
    last_synced_at: Optional[datetime] = None
    last_error_code: Optional[str] = None
    last_error_message: Optional[str] = None
    updated_at: Optional[datetime] = None

    @field_serializer("override_price", "effective_price")
    def _ser(self, val: Optional[Decimal]) -> Optional[str]:
        return _fmt3(val)


class MenuModifierOptionDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=64)
    nameAr: str = Field(..., min_length=1, max_length=150)
    priceDeltaMinor: int = Field(..., ge=0)
    group: Optional[Literal["size", "extra"]] = None


class MenuItemPricingDetailDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    internal_sku: str
    canonical_name_ar: str
    canonical_name_en: Optional[str] = None
    description_ar: Optional[str] = None
    description_en: Optional[str] = None
    category: Optional[str] = None
    category_id: Optional[uuid.UUID] = None
    image_url: Optional[str] = None
    is_popular: bool = False
    modifiers: list[MenuModifierOptionDTO] = Field(default_factory=list)
    base_price: Decimal
    currency: str
    is_active: bool
    is_available: bool
    catalog_version: int
    partner_prices: list[MenuItemPartnerPriceDTO] = Field(default_factory=list)
    updated_at: datetime

    @field_serializer("base_price")
    def _ser_base(self, val: Decimal) -> str:
        return f"{val.quantize(Decimal('0.001'))}"


class UpdateMenuItemPricingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_price: Optional[Decimal] = Field(default=None, ge=Decimal("0.000"))
    currency: Optional[str] = Field(default=None, min_length=3, max_length=3)
    description_ar: Optional[str] = Field(default=None, max_length=1000)
    description_en: Optional[str] = Field(default=None, max_length=1000)
    category_id: Optional[uuid.UUID] = None
    image_url: Optional[str] = Field(default=None, max_length=500)
    is_popular: Optional[bool] = None
    modifiers: Optional[list[MenuModifierOptionDTO]] = None
    reason: Optional[str] = Field(default=None, max_length=500)


class UpsertPartnerPriceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    override_price: Optional[Decimal] = Field(default=None, ge=Decimal("0.000"))
    currency: Optional[str] = Field(default=None, min_length=3, max_length=3)
    is_override_locked: bool = True
    is_available: bool = True
    reason: Optional[str] = Field(default=None, max_length=500)


class ToggleItemAvailabilityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_available: bool
    reason: Optional[str] = Field(default=None, max_length=500)


class BulkApplyPriceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    integration_ids: list[uuid.UUID] = Field(..., min_length=1)
    force_override: bool = False
    reason: Optional[str] = Field(default=None, max_length=500)


class BulkApplyPriceTargetPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    integration_id: uuid.UUID
    source_code: str
    source_name: str
    is_mapped: bool
    current_price: Optional[Decimal] = None
    proposed_price: Optional[Decimal] = None
    currency: str
    is_override_locked: bool
    decision: BulkPriceDecision
    message_ar: str

    @field_serializer("current_price", "proposed_price")
    def _ser(self, val: Optional[Decimal]) -> Optional[str]:
        return _fmt3(val)


class BulkApplyPriceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    menu_item_id: uuid.UUID
    base_price: Decimal
    currency: str
    force_override: bool
    applied_count: int = 0
    skipped_locked_count: int = 0
    skipped_unmapped_count: int = 0
    dry_run: bool
    targets: list[BulkApplyPriceTargetPreview] = Field(default_factory=list)

    @field_serializer("base_price")
    def _ser(self, val: Decimal) -> str:
        return f"{val.quantize(Decimal('0.001'))}"


class PromotionDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title_ar: str
    title_en: Optional[str] = None
    description_ar: Optional[str] = None
    discount_type: PromotionDiscountType
    discount_value: Decimal
    currency: Optional[str] = None
    starts_at: datetime
    ends_at: datetime
    is_active: bool
    version: int
    item_ids: list[uuid.UUID] = Field(default_factory=list)
    integration_ids: list[uuid.UUID] = Field(default_factory=list)
    sync_status: PartnerPriceSyncStatus = "LOCAL_SAVED"
    created_at: datetime
    updated_at: datetime

    @field_serializer("discount_value")
    def _ser(self, val: Decimal) -> str:
        return f"{val.quantize(Decimal('0.001'))}"


class CreatePromotionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title_ar: str = Field(..., min_length=1, max_length=150)
    title_en: Optional[str] = Field(default=None, max_length=150)
    description_ar: Optional[str] = Field(default=None, max_length=1000)
    discount_type: PromotionDiscountType
    discount_value: Decimal = Field(..., gt=Decimal("0.000"))
    currency: Optional[str] = Field(default=None, min_length=3, max_length=3)
    starts_at: datetime
    ends_at: datetime
    is_active: bool = True
    item_ids: list[uuid.UUID] = Field(default_factory=list)
    integration_ids: list[uuid.UUID] = Field(default_factory=list)


class UpdatePromotionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title_ar: Optional[str] = Field(default=None, min_length=1, max_length=150)
    title_en: Optional[str] = Field(default=None, max_length=150)
    description_ar: Optional[str] = Field(default=None, max_length=1000)
    discount_type: Optional[PromotionDiscountType] = None
    discount_value: Optional[Decimal] = Field(default=None, gt=Decimal("0.000"))
    currency: Optional[str] = Field(default=None, min_length=3, max_length=3)
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    is_active: Optional[bool] = None
    item_ids: Optional[list[uuid.UUID]] = None
    integration_ids: Optional[list[uuid.UUID]] = None


class CatalogAuditEventDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID
    entity_type: CatalogAuditEntityType
    entity_id: uuid.UUID
    action: str
    actor_user_id: uuid.UUID
    force_override: bool
    reason: Optional[str] = None
    before_snapshot: dict[str, Any] = Field(default_factory=dict)
    after_snapshot: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime
