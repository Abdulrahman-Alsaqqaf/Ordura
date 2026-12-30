"""
ORDURA Restaurant Dashboard Read API Schemas & Query Contracts (Phase 2 — Slice 6).

Implements strict, immutable Pydantic v2 DTOs and query filter validation aligned 1-to-1
with physical SQLAlchemy models (`Branch`, `DeliveryPartner`, `Order`, `OrderItem`,
`OrderStatusHistory`) and approved Slice 6 decisions (`UD-P2-04 Option A`, `S6-D1..S6-D4`):

- `BranchSummaryDTO`: exact 6 fields matching `branches`.
- `OrderSummaryDTO`: exact 17 fields for paginated order listings.
- `OrderItemDTO`: exact 9 fields matching `order_items` (`item_description`, `quantity: int`,
  `options`; explicitly excludes `menu_item_id`, `tenant_id`, `order_id`).
- `OrderDetailDTO`: extends `OrderSummaryDTO` with 12 verified `orders` columns + `items`
  (explicitly excludes `raw_payload`, `source_extras`, `content_hash`, `content_hash_version`,
  `tenant_id`, `integration_id`).
- `OrderStatusHistoryEntryDTO`: exact 12 fields matching `order_status_history`.
- `OrderListFilterParams`: validated query parameters enforcing repeated `status` (no CSV),
  mutually exclusive `source_code` vs `source_id`, timezone-aware inclusive `placed_from`/`placed_to`,
  whitelisted `sort_by` (`placed_at`, `updated_at`, `total_amount`), and `sort_order` (`desc`, `asc`).
- All monetary `NUMERIC(14, 3)` values remain `Decimal` in Python memory and serialize to JSON
  as fixed 3-decimal strings (e.g. `"95.500"`).

Architectural Boundaries:
- Pure schema module: ZERO imports from SQLAlchemy, FastAPI, Starlette, adapters, or workers.
- Zero security-critical bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, Optional
import uuid

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    WithJsonSchema,
    field_validator,
    model_validator,
)

from backend.app.schemas.common import (
    CANONICAL_ORDER_STATUSES,
    CanonicalOrderStatus,
    IgnoredStatusReason,
    PaginatedResponse,
    StatusOrigin,
    TransitionKind,
    validate_iso_currency,
    validate_nonempty_trimmed_str,
    validate_numeric_14_3,
    validate_strict_int,
    validate_strict_utc_datetime,
)

# =============================================================================
# 1. Domain Constants, Roles & Principal Contract (`UD-P2-04`, `S6-D3`, `S6-D5`)
# =============================================================================

TENANT_DASHBOARD_ALLOWED_ROLES: frozenset[str] = frozenset(
    {
        "RESTAURANT_ADMIN",
        "BRANCH_SUPERVISOR",
        "CASHIER",
    }
)
TenantDashboardRole = Literal["RESTAURANT_ADMIN", "BRANCH_SUPERVISOR", "CASHIER"]

ORDER_SORT_FIELDS: tuple[str, ...] = (
    "placed_at",
    "updated_at",
    "total_amount",
)
ORDER_SORT_ORDERS: tuple[str, ...] = ("desc", "asc")

OrderSortBy = Literal["placed_at", "updated_at", "total_amount"]
OrderSortOrder = Literal["desc", "asc"]

MAX_ORDER_SEARCH_LENGTH: int = 128
MAX_SOURCE_CODE_LENGTH: int = 50


@dataclass(frozen=True)
class TenantDashboardPrincipal:
    """
    Immutable, DB-verified principal for Restaurant Dashboard Read APIs (`UD-P2-04`, `S6-D5`).

    Guarantees:
    - `role` is strictly `RESTAURANT_ADMIN` or `BRANCH_SUPERVISOR` (NEVER `PLATFORM_SUPER_ADMIN`).
    - `tenant_id` is a non-null `uuid.UUID` verified consistent between JWT and PostgreSQL `users`.
    - `assigned_branch_ids` is loaded from PostgreSQL `user_branch_assignments` within active RLS.
    """

    user_id: uuid.UUID
    tenant_id: uuid.UUID
    role: TenantDashboardRole
    email: str
    assigned_branch_ids: frozenset[uuid.UUID] = frozenset()

    def __post_init__(self) -> None:
        if self.role not in TENANT_DASHBOARD_ALLOWED_ROLES:
            raise ValueError(
                f"Invalid tenant dashboard role {self.role!r}; "
                f"allowed roles: {sorted(TENANT_DASHBOARD_ALLOWED_ROLES)}."
            )
        if not isinstance(self.user_id, uuid.UUID):
            raise ValueError("user_id must be a valid UUID.")
        if not isinstance(self.tenant_id, uuid.UUID):
            raise ValueError("tenant_id must be a valid UUID.")
        if not isinstance(self.email, str) or not self.email.strip():
            raise ValueError("email must be a non-empty string.")
        if not isinstance(self.assigned_branch_ids, frozenset):
            normalized = frozenset(self.assigned_branch_ids)
            for bid in normalized:
                if not isinstance(bid, uuid.UUID):
                    raise ValueError("All assigned_branch_ids entries must be UUIDs.")
            object.__setattr__(self, "assigned_branch_ids", normalized)
        else:
            for bid in self.assigned_branch_ids:
                if not isinstance(bid, uuid.UUID):
                    raise ValueError("All assigned_branch_ids entries must be UUIDs.")


# =============================================================================
# 2. Fixed 3-Decimal Monetary JSON Serialization (`NUMERIC(14, 3)` — `S6-D4`)
# =============================================================================


def _format_money_3dp(value: Decimal) -> str:
    return f"{value:.3f}"


def _format_optional_money_3dp(value: Optional[Decimal]) -> Optional[str]:
    if value is None:
        return None
    return f"{value:.3f}"


MoneyDecimal = Annotated[
    Decimal,
    PlainSerializer(_format_money_3dp, return_type=str, when_used="json"),
    WithJsonSchema(
        {
            "type": "string",
            "pattern": r"^\d{1,11}\.\d{3}$",
            "example": "95.500",
            "description": (
                "Exact NUMERIC(14, 3) monetary amount serialized as a fixed 3-decimal JSON string."
            ),
        },
        mode="serialization",
    ),
]

OptionalMoneyDecimal = Annotated[
    Optional[Decimal],
    PlainSerializer(_format_optional_money_3dp, return_type=Optional[str], when_used="json"),
    WithJsonSchema(
        {
            "anyOf": [
                {
                    "type": "string",
                    "pattern": r"^\d{1,11}\.\d{3}$",
                    "example": "80.000",
                },
                {"type": "null"},
            ],
            "description": (
                "Optional exact NUMERIC(14, 3) monetary amount serialized as a fixed "
                "3-decimal JSON string or null."
            ),
        },
        mode="serialization",
    ),
]


def _validate_signed_strict_int(value: Any, *, field_name: str) -> int:
    """Validates a strict integer (rejecting `bool` and `float`) allowing negative values."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{field_name}' must be an integer (bool and float are forbidden).")
    return value


# =============================================================================
# 3. Read API Response DTOs (`S6-D1`, `S6-D4`)
# =============================================================================


class BranchSummaryDTO(BaseModel):
    """
    Authorized restaurant branch summary returned by `GET /api/v1/branches` (`S6-D1`).

    Matches physical columns of `public.branches` (`id`, `code`, `name`, `city`,
    `district`, `is_active`). Returns both active and inactive branches so historical
    orders remain attributable.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: uuid.UUID
    code: str
    name: str
    city: str
    district: Optional[str] = None
    is_active: bool

    @field_validator("code", mode="before")
    @classmethod
    def _val_code(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="code", max_length=50)

    @field_validator("name", mode="before")
    @classmethod
    def _val_name(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="name", max_length=150)

    @field_validator("city", mode="before")
    @classmethod
    def _val_city(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="city", max_length=100)


class OrderItemDTO(BaseModel):
    """
    Canonical order line-item snapshot returned inside `OrderDetailDTO.items` (`S6-D4`).

    Matches physical columns of `public.order_items` excluding internal `tenant_id`,
    `order_id`, and deferred `menu_item_id` (`B-3` / `OD-01`).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: uuid.UUID
    line_no: int = Field(..., ge=1)
    external_item_id: Optional[str] = None
    item_name: str
    item_description: Optional[str] = None
    unit_price: MoneyDecimal
    quantity: int = Field(..., ge=1)
    line_total: MoneyDecimal
    options: Optional[list[Any]] = None

    @field_validator("line_no", mode="before")
    @classmethod
    def _val_line_no(cls, v: Any) -> int:
        return validate_strict_int(v, field_name="line_no", min_value=1)

    @field_validator("quantity", mode="before")
    @classmethod
    def _val_quantity(cls, v: Any) -> int:
        return validate_strict_int(v, field_name="quantity", min_value=1)

    @field_validator("item_name", mode="before")
    @classmethod
    def _val_item_name(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="item_name", max_length=255)

    @field_validator("unit_price", mode="before")
    @classmethod
    def _val_unit_price(cls, v: Any) -> Decimal:
        return validate_numeric_14_3(v, field_name="unit_price", allow_negative=False)

    @field_validator("line_total", mode="before")
    @classmethod
    def _val_line_total(cls, v: Any) -> Decimal:
        return validate_numeric_14_3(v, field_name="line_total", allow_negative=False)

    @field_validator("options", mode="before")
    @classmethod
    def _val_options(cls, v: Any) -> Optional[list[Any]]:
        if v is None:
            return None
        if isinstance(v, tuple):
            return list(v)
        if not isinstance(v, list):
            raise ValueError("'options' must be a JSON array (list) or null.")
        return list(v)


class OrderSummaryDTO(BaseModel):
    """
    Canonical order summary returned in `GET /api/v1/orders` (`PaginatedResponse[OrderSummaryDTO]`).

    Matches physical columns of `public.orders` joined with `public.branches` and
    `public.delivery_partners`, plus aggregated `items_count`. Strictly excludes
    `raw_payload`, `source_extras`, `content_hash`, `content_hash_version`, `tenant_id`,
    and `integration_id`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: uuid.UUID
    external_order_id: str
    source_id: uuid.UUID
    source_code: str
    source_name: str
    branch_id: uuid.UUID
    branch_code: str
    branch_name: str
    status: CanonicalOrderStatus
    placed_at: datetime
    status_event_time: datetime
    updated_at: datetime
    currency: str
    total_amount: MoneyDecimal
    delivery_fee: OptionalMoneyDecimal = None
    items_count: int = Field(..., ge=0)
    has_quality_warning: bool
    status_conflict: bool

    @field_validator("external_order_id", mode="before")
    @classmethod
    def _val_external_order_id(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="external_order_id", max_length=128)

    @field_validator("source_code", mode="before")
    @classmethod
    def _val_source_code(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="source_code", max_length=50)

    @field_validator("source_name", mode="before")
    @classmethod
    def _val_source_name(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="source_name", max_length=100)

    @field_validator("branch_code", mode="before")
    @classmethod
    def _val_branch_code(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="branch_code", max_length=50)

    @field_validator("branch_name", mode="before")
    @classmethod
    def _val_branch_name(cls, v: Any) -> str:
        return validate_nonempty_trimmed_str(v, field_name="branch_name", max_length=150)

    @field_validator("placed_at", "status_event_time", "updated_at", mode="before")
    @classmethod
    def _val_required_utc_ts(cls, v: Any, info: Any) -> datetime:
        return validate_strict_utc_datetime(v, field_name=str(info.field_name))

    @field_validator("currency", mode="before")
    @classmethod
    def _val_currency(cls, v: Any) -> str:
        return validate_iso_currency(v, field_name="currency")

    @field_validator("delivery_fee", mode="before")
    @classmethod
    def _val_delivery_fee(cls, v: Any) -> Optional[Decimal]:
        return None if v is None else validate_numeric_14_3(v, field_name="delivery_fee", allow_negative=False)

    @field_validator("total_amount", mode="before")
    @classmethod
    def _val_total_amount(cls, v: Any) -> Decimal:
        return validate_numeric_14_3(v, field_name="total_amount", allow_negative=False)

    @field_validator("items_count", mode="before")
    @classmethod
    def _val_items_count(cls, v: Any) -> int:
        return validate_strict_int(v, field_name="items_count", min_value=0)


class OrderDetailDTO(OrderSummaryDTO):
    """
    Full canonical order detail returned by `GET /api/v1/orders/{order_id}` (`S6-D4`).

    Extends `OrderSummaryDTO` with the 12 additional verified `public.orders` columns
    plus `items` ordered by `line_no ASC`. Strictly excludes `raw_payload`, `source_extras`,
    `content_hash`, `content_hash_version`, `tenant_id`, and `integration_id`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    received_at: datetime
    source_status_raw: Optional[str] = None
    status_received_at: datetime
    status_origin: StatusOrigin
    subtotal_amount: OptionalMoneyDecimal = None
    discount_total: OptionalMoneyDecimal = None
    tax_total: OptionalMoneyDecimal = None
    source_version: Optional[int] = None
    source_updated_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    cancel_reason_raw: Optional[str] = None
    items: list[OrderItemDTO] = Field(default_factory=list)

    @field_validator("received_at", "status_received_at", mode="before")
    @classmethod
    def _val_detail_required_utc_ts(cls, v: Any, info: Any) -> datetime:
        return validate_strict_utc_datetime(v, field_name=str(info.field_name))

    @field_validator("source_updated_at", "cancelled_at", mode="before")
    @classmethod
    def _val_detail_optional_utc_ts(cls, v: Any, info: Any) -> Optional[datetime]:
        if v is None:
            return None
        return validate_strict_utc_datetime(v, field_name=str(info.field_name))

    @field_validator(
        "subtotal_amount",
        "discount_total",
        "tax_total",
        mode="before",
    )
    @classmethod
    def _val_optional_money(cls, v: Any, info: Any) -> Optional[Decimal]:
        if v is None:
            return None
        return validate_numeric_14_3(v, field_name=str(info.field_name), allow_negative=False)

    @field_validator("source_version", mode="before")
    @classmethod
    def _val_source_version(cls, v: Any) -> Optional[int]:
        if v is None:
            return None
        return validate_strict_int(v, field_name="source_version", min_value=1)


class OrderStatusHistoryEntryDTO(BaseModel):
    """
    Append-only canonical status history entry returned by `GET /api/v1/orders/{order_id}/history`.

    Matches exact 12 fields specified in `Phase 2 Plan §7 (Slice 6)` verified against
    `public.order_status_history`. Ordered deterministically by
    `(event_time ASC, received_at ASC, id ASC)`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: uuid.UUID
    status: CanonicalOrderStatus
    previous_status: Optional[CanonicalOrderStatus] = None
    origin: StatusOrigin
    source_status_raw: Optional[str] = None
    mapping_version: Optional[int] = None
    event_time: datetime
    received_at: datetime
    clock_skew_ms: int
    applied: bool
    transition_kind: Optional[TransitionKind] = None
    ignored_reason: Optional[IgnoredStatusReason] = None

    @field_validator("event_time", "received_at", mode="before")
    @classmethod
    def _val_history_utc_ts(cls, v: Any, info: Any) -> datetime:
        return validate_strict_utc_datetime(v, field_name=str(info.field_name))

    @field_validator("mapping_version", mode="before")
    @classmethod
    def _val_mapping_version(cls, v: Any) -> Optional[int]:
        if v is None:
            return None
        return validate_strict_int(v, field_name="mapping_version", min_value=1)

    @field_validator("clock_skew_ms", mode="before")
    @classmethod
    def _val_clock_skew_ms(cls, v: Any) -> int:
        return _validate_signed_strict_int(v, field_name="clock_skew_ms")


# Explicit type alias for OpenAPI clarity
PaginatedOrdersResponse = PaginatedResponse[OrderSummaryDTO]


# =============================================================================
# 4. Validated Query Filter Contract (`GET /api/v1/orders` — `S6-D2`, `S6-D3`)
# =============================================================================


class OrderTrendPointDTO(BaseModel):
    """Single Yemen-local (`Asia/Aden`) bucket in `OrderSummaryStatsDTO.trend_series`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bucket_label: str
    orders_count: int = Field(..., ge=0)
    revenue_yer: MoneyDecimal


class OrderPartnerCountDTO(BaseModel):
    """Per-partner share across ALL matching orders in `GET /api/v1/orders/summary`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_code: str
    source_name: str
    order_count: int = Field(..., ge=0)
    share_pct: float = Field(..., ge=0.0, le=100.0)
    revenue_yer: Optional[MoneyDecimal] = None
    # The same buckets as the overall series, for this company alone.
    trend_series: list[OrderTrendPointDTO] = Field(default_factory=list)


class OrderSummaryStatsDTO(BaseModel):
    """
    Full-dataset read-only dashboard aggregates returned by `GET /api/v1/orders/summary`.

    Computed across ALL matching orders (never capped to a 50-row page sample) under strict
    `ordura_app` `FORCE RLS` and branch-assignment isolation.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    total_orders: int = Field(..., ge=0)
    active_orders_count: int = Field(..., ge=0)
    attention_count: int = Field(..., ge=0)
    today_orders_count: int = Field(..., ge=0)
    today_revenue_yer: MoneyDecimal
    period_orders_count: int = Field(..., ge=0)
    period_revenue_yer: MoneyDecimal
    previous_orders_count: Optional[int] = Field(
        default=None,
        ge=0,
        description="Orders in the equal stretch before the period, up to the same clock time. Null when history is too short.",
    )
    previous_revenue_yer: Optional[MoneyDecimal] = None
    days: int = Field(..., ge=1, le=365)
    timezone: str = "Asia/Aden"
    status_counts: dict[str, int] = Field(default_factory=dict)
    partner_counts: list[OrderPartnerCountDTO] = Field(default_factory=list)
    trend_series: list[OrderTrendPointDTO] = Field(default_factory=list)
    data_mode: Literal["live", "combined_training"] = "live"


class OrderListFilterParams(BaseModel):
    """
    Validated query filter & pagination parameters for `GET /api/v1/orders` (`S6-D2`, `S6-D3`).

    Enforces:
    - `statuses`: repeated canonical status values ONLY (CSV strings rejected).
    - `source_code` and `source_id`: mutually exclusive alternatives (providing both fails).
    - `placed_from` and `placed_to`: timezone-aware `TIMESTAMPTZ` normalized to UTC,
      inclusive bounds (`placed_from <= placed_to`).
    - `search`: trimmed substring for `external_order_id` (max 128 chars; blank -> `None`).
    - `sort_by`: strictly `{"placed_at", "updated_at", "total_amount"}`.
    - `sort_order`: strictly `{"desc", "asc"}`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
    statuses: tuple[CanonicalOrderStatus, ...] = ()
    branch_id: Optional[uuid.UUID] = None
    source_code: Optional[str] = None
    source_id: Optional[uuid.UUID] = None
    search: Optional[str] = None
    placed_from: Optional[datetime] = None
    placed_to: Optional[datetime] = None
    has_quality_warning: Optional[bool] = None
    status_conflict: Optional[bool] = None
    sort_by: OrderSortBy = "placed_at"
    sort_order: OrderSortOrder = "desc"

    @field_validator("page", mode="before")
    @classmethod
    def _val_page(cls, v: Any) -> int:
        return validate_strict_int(v, field_name="page", min_value=1)

    @field_validator("page_size", mode="before")
    @classmethod
    def _val_page_size(cls, v: Any) -> int:
        val = validate_strict_int(v, field_name="page_size", min_value=1)
        if val > 100:
            raise ValueError("'page_size' must be <= 100.")
        return val

    @field_validator("statuses", mode="before")
    @classmethod
    def _val_statuses(cls, v: Any) -> tuple[str, ...]:
        if v is None:
            return ()
        if isinstance(v, (str, bytes)):
            raise ValueError(
                "'status' must be supplied as repeated query parameters; CSV values are not supported."
            )
        if not isinstance(v, (list, tuple)):
            raise ValueError("'statuses' must be a sequence of canonical order status strings.")
        allowed = set(CANONICAL_ORDER_STATUSES)
        deduped: list[str] = []
        seen: set[str] = set()
        for item in v:
            if not isinstance(item, str) or item not in allowed:
                raise ValueError(
                    f"Invalid status value {item!r}. Allowed statuses: {list(CANONICAL_ORDER_STATUSES)}."
                )
            if item not in seen:
                seen.add(item)
                deduped.append(item)
        return tuple(deduped)

    @field_validator("source_code", mode="before")
    @classmethod
    def _val_source_code(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        return validate_nonempty_trimmed_str(
            v,
            field_name="source_code",
            max_length=MAX_SOURCE_CODE_LENGTH,
        )

    @field_validator("search", mode="before")
    @classmethod
    def _val_search(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("'search' must be a string.")
        if "\x00" in v:
            raise ValueError("'search' must not contain NUL bytes.")
        cleaned = v.strip()
        if not cleaned:
            return None
        if len(cleaned) > MAX_ORDER_SEARCH_LENGTH:
            raise ValueError(
                f"'search' exceeds maximum length of {MAX_ORDER_SEARCH_LENGTH} characters."
            )
        return cleaned

    @field_validator("placed_from", "placed_to", mode="before")
    @classmethod
    def _val_placed_bounds(cls, v: Any, info: Any) -> Optional[datetime]:
        if v is None:
            return None
        return validate_strict_utc_datetime(v, field_name=str(info.field_name))

    @model_validator(mode="after")
    def _val_cross_fields(self) -> "OrderListFilterParams":
        if self.source_code is not None and self.source_id is not None:
            raise ValueError(
                "'source_code' and 'source_id' are mutually exclusive; provide at most one."
            )
        if (
            self.placed_from is not None
            and self.placed_to is not None
            and self.placed_from > self.placed_to
        ):
            raise ValueError("'placed_from' must be less than or equal to 'placed_to'.")
        return self


__all__ = [
    "TENANT_DASHBOARD_ALLOWED_ROLES",
    "TenantDashboardRole",
    "TenantDashboardPrincipal",
    "ORDER_SORT_FIELDS",
    "ORDER_SORT_ORDERS",
    "OrderSortBy",
    "OrderSortOrder",
    "MAX_ORDER_SEARCH_LENGTH",
    "MAX_SOURCE_CODE_LENGTH",
    "MoneyDecimal",
    "OptionalMoneyDecimal",
    "BranchSummaryDTO",
    "OrderItemDTO",
    "OrderSummaryDTO",
    "OrderPartnerCountDTO",
    "OrderTrendPointDTO",
    "OrderSummaryStatsDTO",
    "OrderDetailDTO",
    "OrderStatusHistoryEntryDTO",
    "PaginatedResponse",
    "PaginatedOrdersResponse",
    "OrderListFilterParams",
]
