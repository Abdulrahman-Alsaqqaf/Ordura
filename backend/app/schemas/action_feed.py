"""
Pydantic v2 Schemas for Slice 5 (M2b): Action Feed, Owner Daily Brief & Decision Actions.

Zero customer PII, zero secrets/tokens, zero raw webhook payloads, zero stock-purchase/HR suggestions.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator

DecisionStatusLiteral = Literal[
    "PENDING",
    "REVIEWED",
    "ACCEPTED",
    "DISMISSED",
    "SNOOZED",
    "RESOLVED",
    "FALSE_ALARM",
]
DismissReasonLiteral = Literal[
    "WEAK_MARGIN",
    "PARTNER_UNSUPPORTED",
    "NOT_SUITABLE",
    "ALREADY_PLANNED",
    "INSUFFICIENT_DATA",
    "OTHER",
]
AllowedDecisionAction = Literal[
    "PENDING",
    "REVIEWED",
    "ACCEPTED",
    "DISMISSED",
    "SNOOZED",
    "RESOLVED",
    "FALSE_ALARM",
]


class OwnerDailyBriefLineDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: Literal["YESTERDAY_PERFORMANCE", "TOP_ALERT", "TODAY_PEAK", "TOP_DECISION"]
    label_ar: str
    text_ar: str
    is_insufficient_data: bool = False


class OwnerBriefYesterdayDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    orders: int
    usual_orders: int


class OwnerBriefTodayDTO(BaseModel):
    """Orders placed so far today against what the forecast expects by this hour."""

    model_config = ConfigDict(extra="forbid")

    orders: int
    expected_so_far: int
    expected_total: int
    status: Literal["USUAL", "ABOVE", "BELOW"]


class OwnerBriefPeakDTO(BaseModel):
    """Busiest expected window; hours are `Asia/Aden` and `end_hour` is exclusive."""

    model_config = ConfigDict(extra="forbid")

    label_ar: str
    start_hour: int
    end_hour: int
    expected_orders: int
    dishes: list[str]


class OwnerDailyBriefDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_id: uuid.UUID
    branch_name: str
    reference_date_local: str
    timezone: Literal["Asia/Aden"] = "Asia/Aden"
    data_freshness_at: Optional[datetime] = None
    generated_at: datetime
    lines: list[OwnerDailyBriefLineDTO]
    # The same facts as values, absent when there is not enough data.
    yesterday: Optional[OwnerBriefYesterdayDTO] = None
    peak: Optional[OwnerBriefPeakDTO] = None
    today: Optional[OwnerBriefTodayDTO] = None
    # Never the demand anomaly: `yesterday` already says it.
    alert_ar: Optional[str] = None


class DecisionDishDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    quantity: Optional[float] = None


class DecisionAppDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    code: str
    orders: int
    expected: float


class DecisionHourDTO(BaseModel):
    """Orders placed before this hour of the day; `orders` is empty for hours that have not come."""

    model_config = ConfigDict(extra="forbid")

    hour: int
    expected: float
    orders: Optional[int] = None


class DecisionEvidenceDTO(BaseModel):
    """
    The numbers behind a decision, so the page can draw them instead of quoting a sentence.
    `current` against `usual` (or `total` for UNLINKED); for TODAY `usual` is what was expected by `at_hour`,
    `total` the forecast for the whole day and `projected` where the day may end. Hours are `Asia/Aden`, `end_hour` exclusive.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal[
        "ORDERS", "PARTNER_STOPPED", "CANCELLATIONS", "ACCEPTANCE", "UNSENT", "DISH_STOPPED", "PRICE", "UNLINKED",
        "PEAK", "DISCOUNT", "TODAY",
    ]
    current: Optional[float] = None
    usual: Optional[float] = None
    total: Optional[float] = None
    others: Optional[float] = None
    partner_name: Optional[str] = None
    partner_code: Optional[str] = None
    dishes: list[DecisionDishDTO] = Field(default_factory=list)
    start_hour: Optional[int] = None
    end_hour: Optional[int] = None
    oldest_minutes: Optional[int] = None
    at_hour: Optional[float] = None
    projected: Optional[float] = None
    apps: list[DecisionAppDTO] = Field(default_factory=list)
    hours: list[DecisionHourDTO] = Field(default_factory=list)


class ActionFeedItemDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    branch_id: uuid.UUID
    decision_type: str
    source_type: str
    status: DecisionStatusLiteral
    priority_score: Decimal
    title_ar: str
    summary_ar: str
    reason_ar: str
    expected_impact_ar: str
    target_route: str
    target_entity_type: Optional[str] = None
    target_entity_id: Optional[uuid.UUID] = None
    integration_id: Optional[uuid.UUID] = None
    data_freshness_at: Optional[datetime] = None
    dismiss_reason: Optional[DismissReasonLiteral] = None
    dismiss_note: Optional[str] = None
    cooldown_days: Optional[int] = None
    cooldown_until: Optional[datetime] = None
    snoozed_until: Optional[datetime] = None
    age_hours: float
    allowed_actions: list[AllowedDecisionAction]
    created_at: datetime
    updated_at: datetime
    last_acted_at: Optional[datetime] = None
    # M3 optional read-only promo recommendation metadata (zero PII, zero auto-mutation)
    engine_type: Optional[str] = None
    guardrail_status: Optional[str] = None
    rule_code: Optional[str] = None
    suggested_discount_pct: Optional[str] = None
    supported_partners: Optional[list[str]] = None
    unsupported_partners: Optional[list[str]] = None
    requires_human_approval: bool = True
    evidence: Optional[DecisionEvidenceDTO] = None

    @field_serializer("priority_score")
    def _ser_score(self, v: Decimal) -> str:
        return f"{v:.2f}"


class ActionFeedCountsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    pending: int
    reviewed: int
    accepted: int
    dismissed: int
    snoozed: int
    resolved: int
    false_alarm: int
    suppressed_by_cooldown: int


class ActionFeedResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_id: uuid.UUID
    branch_name: str
    timezone: Literal["Asia/Aden"] = "Asia/Aden"
    data_mode: Literal["live", "combined_training"]
    is_training_overlay: bool = False
    data_freshness_at: Optional[datetime] = None
    generated_at: datetime
    owner_daily_brief: OwnerDailyBriefDTO
    counts: ActionFeedCountsDTO
    items: list[ActionFeedItemDTO]
    suppressed_cooldown_count: int


class ActOnDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to_status: AllowedDecisionAction
    dismiss_reason: Optional[DismissReasonLiteral] = None
    cooldown_days: Optional[int] = Field(default=None, ge=14, le=30, strict=True)
    snoozed_until: Optional[datetime] = None
    note: Optional[str] = Field(default=None, max_length=1000)

    @field_validator("snoozed_until")
    @classmethod
    def _require_tz_aware(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v is not None and (v.tzinfo is None or v.utcoffset() is None):
            raise ValueError("'snoozed_until' must include an explicit timezone offset.")
        return v

    @model_validator(mode="after")
    def _validate_action_requirements(self) -> "ActOnDecisionRequest":
        if self.to_status == "DISMISSED" and self.dismiss_reason is None:
            raise ValueError("'dismiss_reason' is mandatory when dismissing a decision.")
        if self.to_status == "SNOOZED" and self.snoozed_until is None:
            raise ValueError("'snoozed_until' is mandatory when snoozing a decision.")
        return self


class DecisionAuditEventDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    decision_item_id: uuid.UUID
    action: str
    from_status: Optional[DecisionStatusLiteral] = None
    to_status: DecisionStatusLiteral
    dismiss_reason: Optional[DismissReasonLiteral] = None
    note: Optional[str] = None
    cooldown_days: Optional[int] = None
    cooldown_until: Optional[datetime] = None
    created_at: datetime


class ActOnDecisionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: ActionFeedItemDTO
    audit_event: DecisionAuditEventDTO
