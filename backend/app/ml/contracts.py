"""
Pure Standard-Library Data Contracts & JSON Serializers for ORDURA AI Engine (`WS-4B`).

Architectural Guardrails:
- 100% Python standard library ONLY (zero `pandas`, `numpy`, `scikit-learn`, `pydantic`,
  `FastAPI`, or `SQLAlchemy` imports).
- Enforces strict multi-tenant boundary invariants at construction time (`tenant_id` match
  across every branch, menu item, order, and order item).
- Whole-integer Yemeni Rial (`YER`) monetary values preserved as exact `int`s.
- Zero bare `assert` statements (`python -O` / `F-16` safe).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, is_dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

PROFIT_MARGIN_DISCLAIMER: str = (
    "REV_006 schema does not contain item cost_price or COGS; Menu Intelligence v1 metrics "
    "reflect sales quantity, sales value (YER), trend momentum, basket co-occurrence, and "
    "cancellation rate strictly without cost or profit-margin assumptions."
)

VALID_GRANULARITIES: frozenset[str] = frozenset(
    {
        "BRANCH_DAILY_ORDERS",
        "BRANCH_DAILY_QUANTITY",
        "BRANCH_ITEM_DAILY_QUANTITY",
    }
)

VALID_MENU_TAGS: frozenset[str] = frozenset(
    {
        "BEST_SELLER",
        "GROWING",
        "DECLINING",
        "PERIODIC_WEEKEND",
        "LOW_DEMAND",
        "HIGH_VALUE_LOW_FREQ",
        "INSUFFICIENT_DATA",
    }
)

VALID_QUADRANTS: frozenset[str] = frozenset(
    {
        "STAR",
        "TRAFFIC_DRIVER",
        "HIGH_TICKET_NICHE",
        "UNDERPERFORMER",
        "INSUFFICIENT_DATA",
    }
)

VALID_PROMO_ACTIONS: frozenset[str] = frozenset(
    {
        "PROMOTION_REVIEW",
        "BUNDLE_OFFER",
        "VISIBILITY_CAMPAIGN",
        "NO_PROMO_NEEDED",
        "INSUFFICIENT_DATA",
    }
)


def _serialize_value(value: Any) -> Any:
    """Recursively converts pure dataclasses, dates, datetimes, tuples, and Decimals to JSON primitives."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        utc_dt = value.astimezone(timezone.utc)
        ms = utc_dt.microsecond // 1000
        return f"{utc_dt.strftime('%Y-%m-%dT%H:%M:%S')}.{ms:03d}Z"
    if isinstance(value, date):
        return value.isoformat()
    if is_dataclass(value) and not isinstance(value, type):
        return {k: _serialize_value(v) for k, v in asdict(value).items()}
    if isinstance(value, dict):
        return {str(k): _serialize_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_serialize_value(v) for v in value]
    raise TypeError(f"Unsupported type for JSON contract serialization: {type(value).__name__}")


def _require_nonempty_str(val: str, *, field_name: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"Field '{field_name}' must be a non-empty string.")
    return val


def _require_nonneg_int(val: int, *, field_name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        raise ValueError(f"Field '{field_name}' must be a non-negative integer, got {val!r}.")
    return val


# =============================================================================
# 1. Tenant-Scoped Analytics Input Records
# =============================================================================


@dataclass(frozen=True)
class BranchRecord:
    branch_id: str
    tenant_id: str
    name: str
    code: str
    city: str
    is_active: bool

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


@dataclass(frozen=True)
class PartnerRecord:
    source_id: str
    name: str
    code: str

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


@dataclass(frozen=True)
class MenuItemRecord:
    menu_item_id: str
    tenant_id: str
    internal_sku: str
    canonical_name_ar: str
    canonical_name_en: str | None
    category: str | None
    is_active: bool

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


@dataclass(frozen=True)
class OrderItemRecord:
    item_id: str
    tenant_id: str
    order_id: str
    line_no: int
    external_item_id: str | None
    item_name: str
    unit_price_yer: int
    quantity: int
    line_total_yer: int
    menu_item_id: str | None

    def __post_init__(self) -> None:
        _require_nonneg_int(self.unit_price_yer, field_name="unit_price_yer")
        _require_nonneg_int(self.line_total_yer, field_name="line_total_yer")
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, int) or self.quantity < 1:
            raise ValueError(f"OrderItemRecord.quantity must be >= 1, got {self.quantity!r}.")

    @property
    def is_unmapped(self) -> bool:
        return self.menu_item_id is None

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


@dataclass(frozen=True)
class OrderRecord:
    order_id: str
    tenant_id: str
    branch_id: str
    source_id: str
    integration_id: str
    external_order_id: str
    placed_at_utc: datetime
    local_date: date
    status: str
    currency: str
    total_amount_yer: int
    subtotal_amount_yer: int
    discount_total_yer: int
    delivery_fee_yer: int
    tax_total_yer: int
    has_quality_warning: bool
    items: tuple[OrderItemRecord, ...]
    operational_status: str | None = None
    cashier_lifecycle: bool = False

    def __post_init__(self) -> None:
        _require_nonneg_int(self.total_amount_yer, field_name="total_amount_yer")
        _require_nonneg_int(self.subtotal_amount_yer, field_name="subtotal_amount_yer")
        _require_nonneg_int(self.discount_total_yer, field_name="discount_total_yer")
        _require_nonneg_int(self.delivery_fee_yer, field_name="delivery_fee_yer")
        _require_nonneg_int(self.tax_total_yer, field_name="tax_total_yer")
        for it in self.items:
            if it.tenant_id != self.tenant_id or it.order_id != self.order_id:
                raise ValueError(
                    f"Cross-tenant or mismatched order_id on order item {it.item_id} for order {self.order_id}."
                )

    @property
    def is_cancelled(self) -> bool:
        return self.status == "CANCELLED" or self.operational_status == "CANCELLED_EXCEPTION"

    @property
    def is_valid_demand(self) -> bool:
        return not self.is_cancelled and (
            not self.cashier_lifecycle or self.operational_status == "HANDED_TO_COURIER"
        )

    @property
    def total_item_quantity(self) -> int:
        return sum(it.quantity for it in self.items)

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


@dataclass(frozen=True)
class TenantAnalyticsDataset:
    """Strictly single-tenant dataset loaded via `AnalyticsDataLoader`."""

    tenant_id: str
    tenant_name: str
    tenant_slug: str
    branch_ids_filter: tuple[str, ...] | None
    start_local_date: date
    end_local_date: date
    branches: dict[str, BranchRecord]
    partners: dict[str, PartnerRecord]
    menu_items: dict[str, MenuItemRecord]
    orders: tuple[OrderRecord, ...]

    def __post_init__(self) -> None:
        _require_nonempty_str(self.tenant_id, field_name="tenant_id")
        if self.end_local_date < self.start_local_date:
            raise ValueError(
                f"end_local_date ({self.end_local_date}) cannot precede start_local_date ({self.start_local_date})."
            )
        allowed_branches = set(self.branch_ids_filter) if self.branch_ids_filter is not None else None
        for bid, b in self.branches.items():
            if b.tenant_id != self.tenant_id or b.branch_id != bid:
                raise ValueError(f"Tenant isolation violation on branch {bid}.")
            if allowed_branches is not None and bid not in allowed_branches:
                raise ValueError(f"Branch {bid} outside branch_ids_filter.")
        for mid, m in self.menu_items.items():
            if m.tenant_id != self.tenant_id or m.menu_item_id != mid:
                raise ValueError(f"Tenant isolation violation on menu item {mid}.")
        seen_ids = set()
        seen_keys = set()
        for order in self.orders:
            key = (order.source_id, order.integration_id, order.external_order_id)
            if order.order_id in seen_ids or key in seen_keys:
                raise ValueError("Duplicate order in tenant analytics input")
            seen_ids.add(order.order_id)
            seen_keys.add(key)
            if (len({line.item_id for line in order.items}) != len(order.items)
                    or len({line.line_no for line in order.items}) != len(order.items)):
                raise ValueError("Duplicate order line in tenant analytics input")
            if order.tenant_id != self.tenant_id:
                raise ValueError(f"Tenant isolation violation on order {order.order_id}.")
            if order.branch_id not in self.branches:
                raise ValueError(
                    f"Order {order.order_id} references unknown or unauthorized branch {order.branch_id}."
                )
            for item in order.items:
                if item.menu_item_id is not None and item.menu_item_id not in self.menu_items:
                    raise ValueError(
                        f"Order item {item.item_id} references menu_item_id {item.menu_item_id} "
                        f"outside tenant {self.tenant_id}."
                    )

    @property
    def valid_demand_orders(self) -> tuple[OrderRecord, ...]:
        return tuple(o for o in self.orders if o.is_valid_demand)

    @property
    def cancelled_orders(self) -> tuple[OrderRecord, ...]:
        return tuple(o for o in self.orders if o.is_cancelled)

    @property
    def total_order_item_rows(self) -> int:
        return sum(len(o.items) for o in self.orders)

    @property
    def unmapped_order_item_rows(self) -> int:
        return sum(1 for o in self.orders for it in o.items if it.is_unmapped)

    @property
    def unmapped_item_rate(self) -> float:
        total = self.total_order_item_rows
        return (self.unmapped_order_item_rows / total) if total > 0 else 0.0

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "tenant_name": self.tenant_name,
            "tenant_slug": self.tenant_slug,
            "branch_ids_filter": list(self.branch_ids_filter) if self.branch_ids_filter else None,
            "start_local_date": self.start_local_date.isoformat(),
            "end_local_date": self.end_local_date.isoformat(),
            "branch_count": len(self.branches),
            "menu_item_count": len(self.menu_items),
            "total_orders": len(self.orders),
            "valid_demand_orders": len(self.valid_demand_orders),
            "cancelled_orders": len(self.cancelled_orders),
            "total_order_item_rows": self.total_order_item_rows,
            "unmapped_order_item_rows": self.unmapped_order_item_rows,
            "unmapped_item_rate": round(self.unmapped_item_rate, 6),
        }


# =============================================================================
# 2. Daily Time-Series & Strictly Past-Only Feature Contracts
# =============================================================================


@dataclass(frozen=True)
class DailySeriesPoint:
    local_date: date
    value: int
    order_count: int
    item_quantity: int
    sales_value_yer: int
    cancelled_order_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


@dataclass(frozen=True)
class DailyDemandSeries:
    series_key: str
    granularity: str
    tenant_id: str
    branch_id: str
    branch_code: str
    menu_item_id: str | None
    internal_sku: str | None
    canonical_name_ar: str | None
    target_metric: str
    points: tuple[DailySeriesPoint, ...]

    def __post_init__(self) -> None:
        if self.granularity not in VALID_GRANULARITIES:
            raise ValueError(f"Unsupported granularity: {self.granularity!r}")
        for idx in range(1, len(self.points)):
            if self.points[idx].local_date <= self.points[idx - 1].local_date:
                raise ValueError(
                    f"Series {self.series_key} dates must be strictly increasing."
                )

    @property
    def history_span_days(self) -> int:
        return len(self.points)

    @property
    def active_demand_days(self) -> int:
        return sum(1 for p in self.points if p.value > 0)

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


@dataclass(frozen=True)
class FeatureRow:
    """Strictly past-only feature vector for predicting `target_date` (uses ONLY `t < target_date`)."""

    series_key: str
    tenant_id: str
    branch_id: str
    menu_item_id: str | None
    target_date: date
    day_of_week: int
    is_yemen_weekend: int
    month: int
    day_of_month: int
    lag_1: float
    lag_7: float
    lag_14: float
    lag_28: float
    rolling_mean_7: float
    rolling_mean_28: float
    rolling_std_7: float
    target_value: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


# =============================================================================
# 3. Forecasting & Rolling-Origin Evaluation Contracts
# =============================================================================


@dataclass(frozen=True)
class ForecastDayPoint:
    forecast_date: date
    predicted_value: float
    day_of_week: int
    is_yemen_weekend: bool

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


@dataclass(frozen=True)
class SeriesForecast:
    series_key: str
    granularity: str
    tenant_id: str
    branch_id: str
    branch_code: str
    menu_item_id: str | None
    internal_sku: str | None
    canonical_name_ar: str | None
    model_name: str
    horizon_days: int
    status: str  # "OK" or "INSUFFICIENT_DATA"
    insufficient_data_reason: str | None
    history_span_days: int
    active_demand_days: int
    forecast_total: float | None
    forecast_daily_avg: float | None
    points: tuple[ForecastDayPoint, ...]

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


@dataclass(frozen=True)
class MetricSummary:
    mae: float
    rmse: float
    wape: float
    total_actual: float
    total_predicted: float
    evaluated_points: int

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


@dataclass(frozen=True)
class FoldEvaluationResult:
    fold_id: int
    train_start_day: int
    train_end_day: int
    test_start_day: int
    test_end_day: int
    train_start_date: date
    train_end_date: date
    test_start_date: date
    test_end_date: date
    model_metrics: dict[str, MetricSummary]

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


@dataclass(frozen=True)
class ModelComparisonReport:
    tenant_id: str
    tenant_name: str
    granularity: str
    models_evaluated: tuple[str, ...]
    baseline_model: str
    folds: tuple[FoldEvaluationResult, ...]
    overall_metrics: dict[str, MetricSummary]
    per_branch_metrics: dict[str, dict[str, MetricSummary]]
    per_archetype_metrics: dict[str, dict[str, MetricSummary]] | None
    winner_model: str
    ml_recommended_over_baseline: bool
    winner_rationale: str

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


# =============================================================================
# 4. Menu Intelligence v1 Contracts
# =============================================================================


@dataclass(frozen=True)
class MenuItemIntelligenceCard:
    tenant_id: str
    branch_id: str | None
    branch_code: str | None
    menu_item_id: str
    internal_sku: str
    canonical_name_ar: str
    canonical_name_en: str | None
    category: str | None
    reference_unit_price_yer: int
    total_quantity_sold: int
    total_sales_value_yer: int
    avg_daily_demand: float
    order_frequency: float
    active_selling_days: int
    total_calendar_days: int
    first_60d_quantity: int
    prior_60d_quantity: int
    recent_60d_quantity: int
    recent_60d_vs_prior_60d_change_pct: float | None
    recent_60d_vs_first_60d_change_pct: float | None
    prior_30d_quantity: int
    recent_30d_quantity: int
    momentum_30d_change_pct: float | None
    forecasted_7d_demand: float | None
    demand_variability_cv: float
    weekend_lift_ratio: float
    peak_day_of_week: int | None
    peak_day_name_ar: str | None
    cancellation_rate: float
    data_sufficient: bool
    tags: tuple[str, ...]
    quadrant: str
    profit_margin_disclaimer: str = PROFIT_MARGIN_DISCLAIMER

    def __post_init__(self) -> None:
        if self.quadrant not in VALID_QUADRANTS:
            raise ValueError(f"Invalid Menu Intelligence quadrant: {self.quadrant!r}")
        for tag in self.tags:
            if tag not in VALID_MENU_TAGS:
                raise ValueError(f"Invalid Menu Intelligence tag: {tag!r}")

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


@dataclass(frozen=True)
class BasketCoOccurrencePair:
    tenant_id: str
    branch_id: str | None
    anchor_menu_item_id: str
    anchor_sku: str
    anchor_name_ar: str
    companion_menu_item_id: str
    companion_sku: str
    companion_name_ar: str
    co_occurrence_orders: int
    anchor_orders: int
    companion_orders: int
    total_valid_orders: int
    support: float
    confidence: float
    lift: float

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


@dataclass(frozen=True)
class MenuIntelligenceReport:
    tenant_id: str
    tenant_name: str
    branch_ids_filter: tuple[str, ...] | None
    start_local_date: date
    end_local_date: date
    total_valid_orders: int
    total_cancelled_orders: int
    overall_cancellation_rate: float
    total_order_item_rows: int
    unmapped_item_count: int
    unmapped_item_rate: float
    item_cards: tuple[MenuItemIntelligenceCard, ...]
    branch_item_cards: tuple[MenuItemIntelligenceCard, ...]
    co_occurrence_pairs: tuple[BasketCoOccurrencePair, ...]
    profit_margin_disclaimer: str = PROFIT_MARGIN_DISCLAIMER

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


# =============================================================================
# 5. Smart Promotional Recommendations (`Rules-First v1`, `DEC-06` Aligned)
# =============================================================================


@dataclass(frozen=True)
class PromoRecommendation:
    recommendation_id: str
    engine_type: str
    tenant_id: str
    target_branch_id: str | None
    target_branch_code: str | None
    target_menu_item_id: str
    target_sku: str
    target_name_ar: str
    paired_menu_item_id: str | None
    paired_sku: str | None
    paired_name_ar: str | None
    action_type: str
    priority_score: float
    rule_code: str
    suggested_time_window: str
    reason_ar: str
    reason_en: str
    evidence_metrics: dict[str, Any]

    def __post_init__(self) -> None:
        if self.engine_type != "RULES_FIRST_V1":
            raise ValueError(
                f"PromoRecommendation.engine_type must be 'RULES_FIRST_V1', got {self.engine_type!r}."
            )
        if self.action_type not in VALID_PROMO_ACTIONS:
            raise ValueError(f"Invalid action_type: {self.action_type!r}")
        if self.priority_score < 0.0 or self.priority_score > 100.0:
            raise ValueError(
                f"priority_score must be in [0, 100], got {self.priority_score!r}."
            )

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


@dataclass(frozen=True)
class PromoRecommendationsReport:
    engine_type: str
    tenant_id: str
    tenant_name: str
    branch_ids_filter: tuple[str, ...] | None
    window_start_date: date
    window_end_date: date
    recommendations: tuple[PromoRecommendation, ...]
    profit_margin_disclaimer: str = PROFIT_MARGIN_DISCLAIMER

    def __post_init__(self) -> None:
        if self.engine_type != "RULES_FIRST_V1":
            raise ValueError(
                f"PromoRecommendationsReport.engine_type must be 'RULES_FIRST_V1', got {self.engine_type!r}."
            )

    def to_dict(self) -> dict[str, Any]:
        return _serialize_value(self)


__all__ = [
    "BasketCoOccurrencePair",
    "BranchRecord",
    "DailyDemandSeries",
    "DailySeriesPoint",
    "FeatureRow",
    "FoldEvaluationResult",
    "ForecastDayPoint",
    "MenuIntelligenceReport",
    "MenuItemIntelligenceCard",
    "MenuItemRecord",
    "MetricSummary",
    "ModelComparisonReport",
    "OrderItemRecord",
    "OrderRecord",
    "PROFIT_MARGIN_DISCLAIMER",
    "PartnerRecord",
    "PromoRecommendation",
    "PromoRecommendationsReport",
    "SeriesForecast",
    "TenantAnalyticsDataset",
    "VALID_GRANULARITIES",
    "VALID_MENU_TAGS",
    "VALID_PROMO_ACTIONS",
    "VALID_QUADRANTS",
]
