"""
ORDURA Unified Action Feed & Owner Daily Brief Service (`Slice M2b`).

Implements `IE-REC-001/002/003` and `IE-BRIEF-001/002`:
- Aggregates explainable signals strictly inside tenant/branch RLS boundaries:
  1. Peak readiness recommendations (items + daypart window + expected qty ONLY — ZERO
     inventory purchase, recipe/ingredient, or HR/staffing suggestions).
  2. Statistical demand anomalies (`Rolling Z-Score` / `IQR`) & 4 operational disruptions.
  3. Silent Out-of-Stock (`IE-CAT-002`: framed as potential visibility/availability/mapping issue).
  4. Negative/Weak margin & `Price Override` alerts from `unit_economics_service.py`.
  5. Critical catalog mapping gaps from `catalog_mapping_health_service.py`.
- Passes every signal through `decision_store_service.upsert_decision_item` so dismissed
  items stay suppressed during their `14..30` day cooldown unless `evidence_hash` changes.
- Generates a deterministic 4-line Arabic **Owner Daily Brief** strictly from SQL/metrics
  and fixed templates (ZERO LLM, ZERO PII, explicit `"لا توجد بيانات كافية"` on gaps).
- NEVER modifies prices, promotions, `is_available`, orders, or settlements automatically.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import logging
import statistics
from typing import Any, Awaitable, Callable, Optional, Sequence, TypeVar
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from backend.app.ml.daypart_forecasting import (
    DAYPART_SPECS,
    YEMEN_TIMEZONE,
    classify_yemen_daypart,
)
from backend.app.models.branch import Branch
from backend.app.models.branch_partner_mapping import BranchPartnerMapping
from backend.app.models.catalog_pricing_models import MenuItemPartnerPrice
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.intelligence_models import DecisionItem
from backend.app.models.menu_models import MenuItem, PartnerMenuItemMapping
from backend.app.models.order_models import Order, OrderItem
from backend.app.models.order_ops_models import OrderOperationsState
from backend.app.models.outbound_sync_models import OutboundSyncEvent
from backend.app.models.partner_integration import Integration
from backend.app.schemas.action_feed import (
    ActionFeedCountsDTO,
    ActionFeedItemDTO,
    ActionFeedResponse,
    ActOnDecisionResponse,
    AllowedDecisionAction,
    DecisionAuditEventDTO,
    DecisionDishDTO,
    DecisionEvidenceDTO,
    OwnerBriefPeakDTO,
    OwnerBriefTodayDTO,
    OwnerBriefYesterdayDTO,
    OwnerDailyBriefDTO,
    OwnerDailyBriefLineDTO,
)
from backend.app.schemas.insights import (
    BranchDaypartInsightsResponse,
    DaypartForecastWindowDTO,
    DaypartTopItemDTO,
)
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services import training_history as training
from backend.app.services.anomaly_detection_service import (
    MIN_BASELINE_SAMPLES,
    OUTBOX_DELAY_MINUTES,
    DetectedActionSignal,
    compute_evidence_hash,
    detect_acceptance_latency_spike,
    detect_cancellation_spike,
    detect_outbox_backlog_signal,
    detect_partner_flow_stall,
    detect_silent_out_of_stock_signal,
    evaluate_statistical_anomaly,
)
from backend.app.services.catalog_mapping_health_service import (
    CatalogMappingHealthService,
    default_catalog_mapping_health_service,
)
from backend.app.services.daypart_forecast_service import (
    DaypartForecastAccessDeniedError,
    DaypartForecastService,
    default_daypart_forecast_service,
)
from backend.app.services.decision_store_service import (
    DecisionNotFoundError,
    DecisionStoreService,
    DecisionValidationError,
    default_decision_store_service,
)
from backend.app.services.unit_economics_service import (
    UnitEconomicsService,
    default_unit_economics_service,
)
from backend.app.services.today_pace_service import TodayPace, build_pace_signal, load_today_pace
from backend.app.services.promo_intelligence_service import (
    PromoIntelligenceService,
    default_promo_intelligence_service,
)

logger = logging.getLogger(__name__)
_T = TypeVar("_T")

INSUFFICIENT_DATA_AR = "لا توجد بيانات كافية"
ALLOWED_READ_ROLES: frozenset[str] = frozenset({"RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"})
CANCELLED_OPS_STATUSES: frozenset[str] = frozenset({"CANCELLED_EXCEPTION", "REJECTED"})
DAYPART_LABEL_BY_CODE: dict[str, str] = {spec.code: spec.label_ar for spec in DAYPART_SPECS}

# Signals that describe the state of things right now. Once the check no longer finds one, it is over.
LIVE_STATE_DECISION_TYPES: frozenset[str] = frozenset({"DEMAND_ANOMALY"})
LIVE_STATE_SOURCES: frozenset[str] = frozenset({"OUTBOX_MONITOR"})
# Any other signal is dropped a day after it was last seen.
OPEN_SIGNAL_MAX_AGE = timedelta(hours=24)
MAX_MARGIN_SIGNALS = 10
GOOD_NEWS_MAX_PRIORITY = 55.0

# PENDING puts a decision back on the list, to undo a tap.
ADMIN_ACTIONS: list[AllowedDecisionAction] = [
    "PENDING",
    "REVIEWED",
    "ACCEPTED",
    "DISMISSED",
    "SNOOZED",
    "RESOLVED",
    "FALSE_ALARM",
]
SUPERVISOR_ACTIONS: list[AllowedDecisionAction] = [
    "PENDING",
    "REVIEWED",
    "DISMISSED",
    "SNOOZED",
    "FALSE_ALARM",
]


class ActionFeedError(Exception):
    """Base error for Action Feed operations."""


class ActionFeedAccessDeniedError(ActionFeedError):
    """Raised when role or branch scope is denied (`403`)."""


class ActionFeedNotFoundError(ActionFeedError):
    """Raised when decision item is not found (`404`)."""


class ActionFeedValidationError(ActionFeedError):
    """Raised on invalid decision action inputs (`422`)."""


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_optional_utc(value: Optional[datetime | str]) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _ensure_utc(value)
    text = value.strip()
    if not text:
        return None
    try:
        return _ensure_utc(datetime.fromisoformat(text.replace("Z", "+00:00")))
    except ValueError:
        return None


def _forecast_daily_avg(
    obj: DaypartForecastWindowDTO | DaypartTopItemDTO,
    horizon_days: int = 7,
) -> Optional[float]:
    if obj.horizon_forecast_total is not None:
        return round(float(obj.horizon_forecast_total) / max(1, horizon_days), 2)
    if obj.seven_day_forecast_total is not None:
        return round(float(obj.seven_day_forecast_total) / 7.0, 2)
    if obj.next_day_forecast is not None:
        return round(float(obj.next_day_forecast), 2)
    return None


async def _run_isolated_subsignal(
    db: AsyncSession,
    name: str,
    factory: Callable[[], Awaitable[_T]],
    default: _T,
) -> _T:
    try:
        if isinstance(db, AsyncSession):
            async with db.begin_nested():
                return await factory()
        return await factory()
    except Exception as exc:
        logger.warning(
            "action_feed sub-signal '%s' skipped due to %s",
            name,
            type(exc).__name__,
        )
        return default


def _orders_ar(count: int) -> str:
    """Arabic counted noun: طلب واحد، طلبان، 3 طلبات، 18 طلبًا، 100 طلب."""
    if count == 0:
        return "لا طلبات"
    if count == 1:
        return "طلب واحد"
    if count == 2:
        return "طلبان"
    tail = count % 100
    if 3 <= tail <= 10:
        return f"{count} طلبات"
    return f"{count} طلبًا" if tail >= 11 else f"{count} طلب"


def _allowed_actions_for_role(role: str) -> list[AllowedDecisionAction]:
    if role == "RESTAURANT_ADMIN":
        return list(ADMIN_ACTIONS)
    return list(SUPERVISOR_ACTIONS)


def is_outdated_signal(
    row: DecisionItem, *, seen_ids: set[uuid.UUID], checked_sources: frozenset[str], now: datetime
) -> bool:
    """An undecided item whose cause is gone, such as updates that have since reached the apps."""
    payload = row.payload_json if isinstance(row.payload_json, dict) else {}
    if payload.get("indicator") == "TODAY_PACE" and row.status == "SNOOZED":
        # A reminder about a day that is over helps nobody.
        return payload.get("local_date") != now.astimezone(YEMEN_TIMEZONE).date().isoformat()
    if row.status != "PENDING" or row.id in seen_ids:
        return False
    if row.decision_type in LIVE_STATE_DECISION_TYPES or row.source_type in checked_sources:
        return True
    return row.updated_at is not None and now - _ensure_utc(row.updated_at) >= OPEN_SIGNAL_MAX_AGE


def _number(value: Any) -> Optional[float]:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def build_decision_evidence(
    row: DecisionItem,
    *,
    partner: Optional[tuple[str, str]] = None,
    dish_name: Optional[str] = None,
) -> Optional[DecisionEvidenceDTO]:
    """Reads the stored numbers of a signal. Returns nothing when they are not there."""
    payload = row.payload_json if isinstance(row.payload_json, dict) else {}
    indicator = payload.get("indicator")
    dishes = [DecisionDishDTO(name=dish_name)] if dish_name else []
    values: Optional[dict[str, Any]] = None

    if indicator == "TODAY_PACE":
        dishes = [DecisionDishDTO(**dish) for dish in payload.get("dishes") or []]
        values = {
            "kind": "TODAY",
            "current": payload.get("orders"),
            "usual": payload.get("expected_so_far"),
            "total": payload.get("expected_total"),
            "projected": payload.get("projected_total"),
            "at_hour": payload.get("hour"),
            "apps": payload.get("apps") or [],
            "hours": payload.get("curve") or [],
        }
    elif row.decision_type == "DEMAND_ANOMALY":
        values = {"kind": "ORDERS", "current": payload.get("orders"), "usual": payload.get("baseline_mean")}
    elif indicator == "PARTNER_FLOW_STALL":
        values = {
            "kind": "PARTNER_STOPPED",
            "current": 0,
            "usual": payload.get("baseline_avg_orders"),
            "others": payload.get("other_branch_orders"),
        }
    elif indicator == "CANCELLATION_SPIKE":
        values = {
            "kind": "CANCELLATIONS",
            "current": payload.get("current_rate_pct"),
            "usual": payload.get("baseline_mean_pct"),
        }
    elif indicator == "ACCEPTANCE_LATENCY_SPIKE":
        current, usual = _number(payload.get("current_avg_sec")), _number(payload.get("baseline_mean_sec"))
        if current is not None and usual is not None:
            values = {"kind": "ACCEPTANCE", "current": round(current / 60, 1), "usual": round(usual / 60, 1)}
    elif indicator == "OUTBOX_BACKLOG":
        values = {
            "kind": "UNSENT",
            "current": (_number(payload.get("failed_count")) or 0) + (_number(payload.get("delayed_count")) or 0),
            "oldest_minutes": payload.get("oldest_age_minutes"),
        }
    elif row.decision_type == "SILENT_OUT_OF_STOCK":
        values = {
            "kind": "DISH_STOPPED",
            "current": 0,
            "usual": payload.get("baseline_avg_qty"),
            "others": payload.get("other_partner_item_qty"),
        }
    elif row.decision_type in ("NEGATIVE_MARGIN", "WEAK_MARGIN"):
        values = {
            "kind": "PRICE",
            "current": payload.get("current_price_yer"),
            "total": payload.get("suggested_price_yer"),
        }
    elif row.decision_type == "MAPPING_GAP":
        values = {"kind": "UNLINKED", "current": payload.get("unmapped_count"), "total": payload.get("targeted_count")}
    elif row.decision_type == "PEAK_READINESS":
        dishes = [
            DecisionDishDTO(name=str(entry["name_ar"]), quantity=_number(entry.get("expected_daily_qty")))
            for entry in payload.get("top_items") or []
            if isinstance(entry, dict) and entry.get("name_ar")
        ]
        values = {
            "kind": "PEAK",
            "current": payload.get("expected_daily_orders"),
            "start_hour": payload.get("start_hour"),
            "end_hour": payload.get("end_hour"),
        }
    elif row.decision_type == "PROMO_RECOMMENDATION":
        values = {"kind": "DISCOUNT", "current": payload.get("suggested_discount_value")}

    if values is None or _number(values.get("current")) is None:
        return None
    for key in ("current", "usual", "total", "others"):
        if key in values:
            values[key] = _number(values[key])
    return DecisionEvidenceDTO(
        **values,
        partner_name=partner[0] if partner else None,
        partner_code=partner[1] if partner else None,
        dishes=dishes,
    )


def build_owner_daily_brief(
    *,
    branch_id: uuid.UUID,
    branch_name: str,
    reference_date_local: date,
    yesterday_orders_count: Optional[int],
    yesterday_baseline_counts: Sequence[float],
    open_items: Sequence[ActionFeedItemDTO],
    daypart_report: Optional[BranchDaypartInsightsResponse],
    data_freshness_at: Optional[datetime],
    now: datetime,
    today: Optional[TodayPace] = None,
) -> OwnerDailyBriefDTO:
    """
    Generates a deterministic 4-line Arabic Owner Daily Brief strictly from SQL/metrics
    and static templates (`IE-BRIEF-001/002`): ZERO LLM, ZERO PII, zero fabricated numbers.
    """
    # 1. Yesterday performance vs comparable baseline
    yesterday: Optional[OwnerBriefYesterdayDTO] = None
    if yesterday_orders_count is None or len(yesterday_baseline_counts) < MIN_BASELINE_SAMPLES:
        line1_text = (
            f"{INSUFFICIENT_DATA_AR} لمقارنة أداء يوم {reference_date_local.isoformat()} "
            "بمتوسط الأيام المماثلة."
        )
        line1_insuff = True
    else:
        baseline_avg = statistics.fmean(yesterday_baseline_counts)
        yesterday = OwnerBriefYesterdayDTO(orders=yesterday_orders_count, usual_orders=round(baseline_avg))
        if baseline_avg > 0:
            diff_pct = ((yesterday_orders_count - baseline_avg) / baseline_avg) * 100.0
            trend_word = "أعلى" if diff_pct >= 0 else "أقل"
            line1_text = (
                f"{_orders_ar(yesterday_orders_count)}، {trend_word} {abs(diff_pct):.0f}% "
                f"من المعتاد في مثل هذا اليوم ({round(baseline_avg)})."
                if abs(diff_pct) >= 1
                else f"{_orders_ar(yesterday_orders_count)}، كالمعتاد في مثل هذا اليوم."
            )
        else:
            line1_text = f"{_orders_ar(yesterday_orders_count)}."
        line1_insuff = False

    # 2. Top open financial or operational alert
    alert_candidates = [
        it
        for it in open_items
        if it.status in ("PENDING", "REVIEWED")
        and it.decision_type
        in ("NEGATIVE_MARGIN", "WEAK_MARGIN", "OPERATIONAL_DISRUPTION", "SILENT_OUT_OF_STOCK", "DEMAND_ANOMALY")
    ]
    alert_candidates.sort(key=lambda x: x.priority_score, reverse=True)
    alert_ar = next((it.title_ar for it in alert_candidates if it.decision_type != "DEMAND_ANOMALY"), None)
    if alert_candidates:
        top_alert = alert_candidates[0]
        line2_text = f"{top_alert.title_ar}."
        line2_insuff = False
    else:
        line2_insuff = yesterday_orders_count is None
        line2_text = (
            f"{INSUFFICIENT_DATA_AR} لتحديد التنبيهات."
            if line2_insuff
            else "لا توجد تنبيهات مالية أو تشغيلية حرجة."
        )

    # 3. Today's expected peak window & top items (no inventory/HR suggestions)
    peak: Optional[OwnerBriefPeakDTO] = None
    peak_window: Optional[DaypartForecastWindowDTO] = None
    peak_daily_avg: Optional[float] = None
    if daypart_report is not None:
        horizon_days = max(1, daypart_report.horizon_days)
        ok_windows: list[tuple[DaypartForecastWindowDTO, float]] = []
        for w in daypart_report.dayparts:
            if w.status != "OK":
                continue
            avg = _forecast_daily_avg(w, horizon_days)
            if avg is not None:
                ok_windows.append((w, avg))
        if ok_windows:
            peak_window, peak_daily_avg = max(ok_windows, key=lambda pair: pair[1])
    if peak_window is not None and peak_daily_avg is not None:
        peak = OwnerBriefPeakDTO(
            label_ar=peak_window.label_ar,
            start_hour=peak_window.start_hour_local,
            end_hour=(peak_window.end_hour_local + 1) % 24,
            expected_orders=max(1, round(peak_daily_avg)),
            dishes=[it.name for it in peak_window.top_items[:3]],
        )
        top_names = "، ".join(peak.dishes)
        items_clause = f". جهّز لها: {top_names}" if top_names else ""
        line3_text = (
            f"{peak_window.label_ar} ({peak_window.window_label_local})، "
            f"نحو {_orders_ar(max(1, round(peak_daily_avg)))}{items_clause}."
        )
        line3_insuff = False
    else:
        line3_text = f"{INSUFFICIENT_DATA_AR}."
        line3_insuff = True

    # 4. Top decision awaiting human action
    pending_decisions = [it for it in open_items if it.status == "PENDING"]
    pending_decisions.sort(key=lambda x: x.priority_score, reverse=True)
    if pending_decisions:
        top_dec = pending_decisions[0]
        line4_text = f"{top_dec.title_ar}."
        line4_insuff = False
    else:
        line4_insuff = not open_items and yesterday_orders_count is None
        line4_text = (
            f"{INSUFFICIENT_DATA_AR} لاقتراح توصيات."
            if line4_insuff
            else "لا توجد توصيات جديدة بانتظار قرارك."
        )

    return OwnerDailyBriefDTO(
        branch_id=branch_id,
        branch_name=branch_name,
        reference_date_local=reference_date_local.isoformat(),
        timezone="Asia/Aden",
        data_freshness_at=data_freshness_at,
        generated_at=_ensure_utc(now),
        lines=[
            OwnerDailyBriefLineDTO(
                key="YESTERDAY_PERFORMANCE",
                label_ar="أمس",
                text_ar=line1_text,
                is_insufficient_data=line1_insuff,
            ),
            OwnerDailyBriefLineDTO(
                key="TOP_ALERT",
                label_ar="انتبه إلى",
                text_ar=line2_text,
                is_insufficient_data=line2_insuff,
            ),
            OwnerDailyBriefLineDTO(
                key="TODAY_PEAK",
                label_ar="أكثر وقت زحمة اليوم",
                text_ar=line3_text,
                is_insufficient_data=line3_insuff,
            ),
            OwnerDailyBriefLineDTO(
                key="TOP_DECISION",
                label_ar="ينتظر قرارك",
                text_ar=line4_text,
                is_insufficient_data=line4_insuff,
            ),
        ],
        yesterday=yesterday,
        peak=peak,
        today=(
            OwnerBriefTodayDTO(
                orders=today.pace.orders,
                expected_so_far=round(today.pace.expected_so_far),
                expected_total=round(today.pace.expected_total),
                status=today.pace.status,
            )
            if today is not None
            else None
        ),
        alert_ar=alert_ar,
    )


def _to_item_dto(
    row: DecisionItem,
    *,
    role: str,
    now: datetime,
    data_freshness_at: Optional[datetime],
    partner: Optional[tuple[str, str]] = None,
    dish_name: Optional[str] = None,
) -> ActionFeedItemDTO:
    payload = row.payload_json if isinstance(row.payload_json, dict) else {}
    reason_ar = str(payload.get("reason_ar") or row.summary_ar)
    expected_impact_ar = str(
        payload.get("expected_impact_ar")
        or "يساعد هذا القرار في تحسين الجاهزية أو جودة الأداء التشغيلي والتجاري."
    )
    target_route = str(payload.get("target_route") or "/forecasting")
    created_utc = _ensure_utc(row.created_at) if row.created_at is not None else now
    age_hours = max(0.0, round((now - created_utc).total_seconds() / 3600.0, 1))
    sup_partners = payload.get("supported_partners")
    unsup_partners = payload.get("unsupported_partners")
    return ActionFeedItemDTO(
        id=row.id,
        branch_id=row.branch_id,
        decision_type=row.decision_type,
        source_type=row.source_type,
        status=row.status,  # type: ignore[arg-type]
        priority_score=row.priority_score,
        title_ar=row.title_ar,
        summary_ar=row.summary_ar,
        reason_ar=reason_ar,
        expected_impact_ar=expected_impact_ar,
        target_route=target_route,
        target_entity_type=row.target_entity_type,
        target_entity_id=row.target_entity_id,
        integration_id=row.integration_id,
        data_freshness_at=data_freshness_at,
        dismiss_reason=row.dismiss_reason,  # type: ignore[arg-type]
        dismiss_note=row.dismiss_note,
        cooldown_days=row.cooldown_days,
        cooldown_until=row.cooldown_until,
        snoozed_until=row.snoozed_until,
        age_hours=age_hours,
        allowed_actions=_allowed_actions_for_role(role),
        created_at=created_utc,
        updated_at=_ensure_utc(row.updated_at) if row.updated_at is not None else created_utc,
        last_acted_at=row.last_acted_at,
        engine_type=str(payload["engine_type"]) if payload.get("engine_type") else None,
        guardrail_status=str(payload["guardrail_status"]) if payload.get("guardrail_status") else None,
        rule_code=str(payload["rule_code"]) if payload.get("rule_code") else None,
        suggested_discount_pct=(
            str(payload["suggested_discount_value"])
            if payload.get("suggested_discount_value") is not None
            else None
        ),
        supported_partners=[str(x) for x in sup_partners] if isinstance(sup_partners, list) else None,
        unsupported_partners=[str(x) for x in unsup_partners] if isinstance(unsup_partners, list) else None,
        requires_human_approval=bool(payload.get("requires_human_approval", True)),
        evidence=build_decision_evidence(row, partner=partner, dish_name=dish_name),
    )


class ActionFeedService:
    """Unified tenant & branch RLS-scoped Action Feed & Owner Daily Brief service (`Slice M2b`)."""

    def __init__(
        self,
        *,
        decision_store: DecisionStoreService = default_decision_store_service,
        unit_economics: UnitEconomicsService = default_unit_economics_service,
        mapping_health: CatalogMappingHealthService = default_catalog_mapping_health_service,
        daypart_service: DaypartForecastService = default_daypart_forecast_service,
        promo_intelligence: PromoIntelligenceService = default_promo_intelligence_service,
    ) -> None:
        self._store = decision_store
        self._ue = unit_economics
        self._mh = mapping_health
        self._dp = daypart_service
        self._promo = promo_intelligence

    async def _assert_branch_access(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        branch_id: uuid.UUID,
    ) -> Branch:
        if principal.role not in ALLOWED_READ_ROLES:
            raise ActionFeedAccessDeniedError(
                "Action Feed is restricted to RESTAURANT_ADMIN and BRANCH_SUPERVISOR."
            )
        if principal.role == "BRANCH_SUPERVISOR" and branch_id not in principal.assigned_branch_ids:
            raise ActionFeedAccessDeniedError("Branch is outside assigned supervisor scope.")
        branch = await db.scalar(
            select(Branch).where(
                Branch.tenant_id == principal.tenant_id,
                Branch.id == branch_id,
                Branch.is_active.is_(True),
            )
        )
        if branch is None:
            raise ActionFeedAccessDeniedError("Branch not accessible or inactive.")
        return branch

    async def _collect_order_and_ops_signals(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        branch_id: uuid.UUID,
        now: datetime,
        principal: Optional[TenantDashboardPrincipal] = None,
        include_training: bool = False,
    ) -> tuple[list[DetectedActionSignal], Optional[int], list[float], Optional[datetime]]:
        signals: list[DetectedActionSignal] = []
        now_local = now.astimezone(YEMEN_TIMEZONE)
        today_local = now_local.date()
        yesterday_local = today_local - timedelta(days=1)
        start_local = today_local - timedelta(days=60)
        start_utc = datetime.combine(start_local, datetime.min.time(), YEMEN_TIMEZONE).astimezone(
            timezone.utc
        )

        # Active branch-mapped integrations via EXISTS (zero DISTINCT ON warning)
        bpm_exists = (
            select(BranchPartnerMapping.id)
            .where(
                BranchPartnerMapping.tenant_id == tenant_id,
                BranchPartnerMapping.branch_id == branch_id,
                BranchPartnerMapping.integration_id == Integration.id,
                BranchPartnerMapping.is_active.is_(True),
            )
            .exists()
        )
        integ_rows = (
            await db.execute(
                select(Integration.id, DeliveryPartner.name)
                .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
                .where(
                    Integration.tenant_id == tenant_id,
                    Integration.is_active.is_(True),
                    DeliveryPartner.is_active.is_(True),
                    bpm_exists,
                )
            )
        ).all()
        partner_name_by_id = {r.id: r.name for r in integ_rows}

        # Recent 60 days orders joined with operational states (NO customer PII queried!)
        order_rows = (
            await db.execute(
                select(
                    Order.id,
                    Order.integration_id,
                    Order.placed_at,
                    OrderOperationsState.operational_status,
                    OrderOperationsState.accepted_at,
                )
                .join(
                    OrderOperationsState,
                    (OrderOperationsState.tenant_id == Order.tenant_id)
                    & (OrderOperationsState.order_id == Order.id),
                )
                .where(
                    Order.tenant_id == tenant_id,
                    Order.branch_id == branch_id,
                    Order.placed_at >= start_utc,
                )
            )
        ).all()

        latest_freshness: Optional[datetime] = None
        daily_eligible: dict[date, int] = defaultdict(int)
        daily_partner_eligible: dict[tuple[uuid.UUID, date], int] = defaultdict(int)
        daily_partner_total: dict[tuple[uuid.UUID, date], int] = defaultdict(int)
        daily_partner_cancel: dict[tuple[uuid.UUID, date], int] = defaultdict(int)
        daily_total: dict[date, int] = defaultdict(int)
        daily_cancel: dict[date, int] = defaultdict(int)
        recent_latencies: list[float] = []
        baseline_latencies: list[float] = []
        current_daypart = classify_yemen_daypart(now)
        current_dp_partner_orders: dict[uuid.UUID, int] = defaultdict(int)
        # The current part of the day is not over, so the past is counted up to the same hour.
        same_hours_partner_orders: dict[tuple[uuid.UUID, date], int] = defaultdict(int)
        order_meta: dict[uuid.UUID, tuple[uuid.UUID, date, bool]] = {}

        def in_same_hours(placed: datetime) -> bool:
            return (
                classify_yemen_daypart(placed) == current_daypart
                and placed.astimezone(YEMEN_TIMEZONE).time() <= now_local.time()
            )

        cutoff_recent_latency = now - timedelta(hours=24)

        training_scope = None
        archive_bounds = None
        integration_id_by_code: dict[str, uuid.UUID] = {}
        if include_training and principal is not None and principal.role == "RESTAURANT_ADMIN":
            training_scope = await training.scope(db, principal, branch_id)
            if training_scope is not None:
                archive_bounds = training.archive_date_bounds()
                for code, partner_row in training_scope[1].items():
                    integration_id_by_code[code] = partner_row.integration_id

        for row in order_rows:
            placed_utc = _ensure_utc(row.placed_at)
            local_d = placed_utc.astimezone(YEMEN_TIMEZONE).date()
            if (
                training_scope is not None
                and archive_bounds is not None
                and not training.should_include_live_in_combined(local_d, archive_bounds)
            ):
                continue
            if latest_freshness is None or placed_utc > latest_freshness:
                latest_freshness = placed_utc
            same_hours = in_same_hours(placed_utc)
            is_cancelled = row.operational_status in CANCELLED_OPS_STATUSES

            daily_total[local_d] += 1
            daily_partner_total[(row.integration_id, local_d)] += 1
            if is_cancelled:
                daily_cancel[local_d] += 1
                daily_partner_cancel[(row.integration_id, local_d)] += 1
            else:
                daily_eligible[local_d] += 1
                daily_partner_eligible[(row.integration_id, local_d)] += 1
                order_meta[row.id] = (row.integration_id, local_d, same_hours)
                if same_hours:
                    same_hours_partner_orders[(row.integration_id, local_d)] += 1
                    if local_d == today_local:
                        current_dp_partner_orders[row.integration_id] += 1

            if row.accepted_at is not None:
                lat_sec = max(0.0, (_ensure_utc(row.accepted_at) - placed_utc).total_seconds())
                if placed_utc >= cutoff_recent_latency:
                    recent_latencies.append(lat_sec)
                else:
                    baseline_latencies.append(lat_sec)

        has_any_orders = bool(order_rows)
        overlay_active: set[Optional[uuid.UUID]] = set()
        if training_scope is not None:
            for sample in training.samples(tenant_id).values():
                placed_utc = _ensure_utc(sample.placed_at)
                local_d = placed_utc.astimezone(YEMEN_TIMEZONE).date()
                if local_d < start_local or local_d > today_local:
                    continue
                iid = integration_id_by_code.get(sample.source_code)
                if iid is None:
                    continue
                has_any_orders = True
                if latest_freshness is None or placed_utc > latest_freshness:
                    latest_freshness = placed_utc
                same_hours = in_same_hours(placed_utc)
                daily_total[local_d] += 1
                daily_eligible[local_d] += 1
                daily_partner_total[(iid, local_d)] += 1
                daily_partner_eligible[(iid, local_d)] += 1
                order_meta[sample.id] = (iid, local_d, same_hours)
                if same_hours:
                    same_hours_partner_orders[(iid, local_d)] += 1
                    if local_d == today_local:
                        current_dp_partner_orders[iid] += 1
            overlay_active = {
                integration_id_by_code.get(sample.source_code)
                for sample in training.visible_samples(tenant_id).values()
                if now - timedelta(hours=24) < _ensure_utc(sample.placed_at) <= now
                and _ensure_utc(sample.placed_at).astimezone(YEMEN_TIMEZONE).date() == today_local
                and classify_yemen_daypart(sample.placed_at) == current_daypart
            }

        # Comparable baseline dates (same weekday over prior 8 weeks excluding yesterday)
        yesterday_orders: Optional[int] = daily_eligible.get(yesterday_local, 0) if has_any_orders else None
        same_weekday_baseline = [
            float(daily_eligible.get(d, 0))
            for d in [yesterday_local - timedelta(days=7 * k) for k in range(1, 9)]
            if d >= start_local and d in daily_total
        ]

        # IE-AN-001: Branch yesterday demand anomaly
        if yesterday_orders is not None:
            anom = evaluate_statistical_anomaly(
                current_value=float(yesterday_orders),
                baseline_values=same_weekday_baseline,
                metric_label_ar="طلبات الفرع اليومية",
                unit_ar="طلب",
                counts=True,
            )
            if anom.is_anomaly:
                signals.append(
                    DetectedActionSignal(
                        decision_type="DEMAND_ANOMALY",
                        source_type="ANOMALY_DETECTOR",
                        fingerprint_key=f"anomaly:branch:{branch_id}:{yesterday_local.isoformat()}",
                        evidence_hash=compute_evidence_hash(
                            "branch_anom", branch_id, yesterday_local.isoformat(), anom.direction, yesterday_orders
                        ),
                        # A good day is worth knowing, not more urgent than an app that stopped sending orders.
                        priority_score=(
                            min(anom.severity_score, GOOD_NEWS_MAX_PRIORITY)
                            if anom.direction == "SPIKE"
                            else anom.severity_score
                        ),
                        title_ar=(
                            "طلبات أمس أكثر من المعتاد"
                            if anom.direction == "SPIKE"
                            else "طلبات أمس أقل من المعتاد"
                        ),
                        summary_ar=anom.explanation_ar,
                        reason_ar=anom.explanation_ar,
                        expected_impact_ar="راجع السبب مبكرًا واضبط التجهيز على الطلب الفعلي.",
                        target_route="/forecasting",
                        target_entity_type="BRANCH",
                        target_entity_id=branch_id,
                        payload_json={
                            "orders": yesterday_orders,
                            "direction": anom.direction,
                            "method": anom.method_triggered,
                            "z_score": anom.z_score,
                            "baseline_mean": anom.baseline_mean,
                        },
                    )
                )

        # IE-AN-002 #1: Partner flow stall
        total_today_dp = sum(current_dp_partner_orders.values())
        for iid, pname in partner_name_by_id.items():
            if iid in overlay_active:
                continue  # Its orders of today are in the overlay, so it has not stopped.
            p_baseline_dates = [
                d for d in sorted(daily_total) if d < today_local and d.weekday() == today_local.weekday()
            ]
            p_counts = [float(same_hours_partner_orders.get((iid, d), 0)) for d in p_baseline_dates]
            p_active_days = sum(
                1 for (p_id, _d), cnt in daily_partner_eligible.items() if p_id == iid and cnt > 0
            )
            stall = detect_partner_flow_stall(
                branch_id=branch_id,
                integration_id=iid,
                partner_name=pname,
                window_label_ar=f"فترة {DAYPART_LABEL_BY_CODE.get(current_daypart, current_daypart)}",
                current_partner_orders=current_dp_partner_orders.get(iid, 0),
                baseline_partner_counts=p_counts,
                baseline_active_days=p_active_days,
                other_branch_orders_in_window=total_today_dp - current_dp_partner_orders.get(iid, 0),
                local_date=today_local,
            )
            if stall is not None:
                signals.append(stall)

        # IE-AN-002 #2: Branch cancellation spike (yesterday vs prior days)
        y_total = daily_total.get(yesterday_local, 0)
        y_cancel = daily_cancel.get(yesterday_local, 0)
        baseline_cancel_rates = [
            daily_cancel.get(d, 0) / float(cnt)
            for d, cnt in daily_total.items()
            if d < yesterday_local and cnt >= 5
        ]
        cancel_sig = detect_cancellation_spike(
            branch_id=branch_id,
            integration_id=None,
            scope_label_ar="الفرع",
            current_total_orders=y_total,
            current_cancelled_orders=y_cancel,
            baseline_cancel_rates=baseline_cancel_rates,
        )
        if cancel_sig is not None:
            signals.append(cancel_sig)

        # IE-AN-002 #3: Outbox delayed/failed summary (ZERO technical payload details)
        delay_cutoff = now - timedelta(minutes=OUTBOX_DELAY_MINUTES)
        # A failed update that a newer one replaced can neither be sent again nor matters any more.
        newer = aliased(OutboundSyncEvent)
        replaced = (
            select(newer.id)
            .where(
                newer.tenant_id == OutboundSyncEvent.tenant_id,
                newer.integration_id == OutboundSyncEvent.integration_id,
                newer.entity_type == OutboundSyncEvent.entity_type,
                newer.entity_id == OutboundSyncEvent.entity_id,
                newer.catalog_version > OutboundSyncEvent.catalog_version,
            )
            .exists()
        )
        outbox_rows = (
            await db.execute(
                select(OutboundSyncEvent.sync_status, OutboundSyncEvent.created_at).where(
                    OutboundSyncEvent.tenant_id == tenant_id,
                    or_(
                        OutboundSyncEvent.branch_id == branch_id,
                        OutboundSyncEvent.branch_id.is_(None),
                    ),
                    OutboundSyncEvent.sync_status.in_(["FAILED", "RETRYING", "PENDING"]),
                    ~replaced,
                )
            )
        ).all()
        failed_cnt = 0
        delayed_cnt = 0
        oldest_dt: Optional[datetime] = None
        for ob_status, ob_created in outbox_rows:
            c_utc = _ensure_utc(ob_created)
            if ob_status == "FAILED":
                failed_cnt += 1
                if oldest_dt is None or c_utc < oldest_dt:
                    oldest_dt = c_utc
            elif c_utc <= delay_cutoff:
                delayed_cnt += 1
                if oldest_dt is None or c_utc < oldest_dt:
                    oldest_dt = c_utc
        oldest_age_min = (
            int(max(0.0, (now - oldest_dt).total_seconds() // 60)) if oldest_dt is not None else None
        )
        outbox_sig = detect_outbox_backlog_signal(
            branch_id=branch_id,
            failed_count=failed_cnt,
            delayed_retrying_or_pending_count=delayed_cnt,
            oldest_age_minutes=oldest_age_min,
        )
        if outbox_sig is not None:
            signals.append(outbox_sig)

        # IE-AN-002 #4: Abnormal acceptance latency
        latency_sig = detect_acceptance_latency_spike(
            branch_id=branch_id,
            recent_latencies_sec=recent_latencies,
            baseline_latencies_sec=baseline_latencies,
        )
        if latency_sig is not None:
            signals.append(latency_sig)

        # IE-CAT-002: Silent Out-of-Stock on BEST_SELLER mapped & available items
        if order_meta and partner_name_by_id:
            item_rows = (
                await db.execute(
                    select(
                        MenuItem.id,
                        MenuItem.internal_sku,
                        MenuItem.canonical_name_ar,
                        MenuItem.is_available,
                    ).where(MenuItem.tenant_id == tenant_id, MenuItem.is_active.is_(True))
                )
            ).all()
            item_map = {r.id: r for r in item_rows}
            pp_rows = (
                await db.scalars(
                    select(MenuItemPartnerPrice).where(MenuItemPartnerPrice.tenant_id == tenant_id)
                )
            ).all()
            pp_avail = {(p.menu_item_id, p.integration_id): p.is_available for p in pp_rows}
            branch_stores = (
                await db.execute(
                    select(BranchPartnerMapping.integration_id, BranchPartnerMapping.external_store_id).where(
                        BranchPartnerMapping.tenant_id == tenant_id,
                        BranchPartnerMapping.branch_id == branch_id,
                        BranchPartnerMapping.is_active.is_(True),
                    )
                )
            ).all()
            store_ids = sorted({r.external_store_id for r in branch_stores})
            active_mapped_pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
            if store_ids:
                pmim_rows = (
                    await db.execute(
                        select(PartnerMenuItemMapping.menu_item_id, PartnerMenuItemMapping.integration_id).where(
                            PartnerMenuItemMapping.tenant_id == tenant_id,
                            PartnerMenuItemMapping.external_store_id.in_(store_ids),
                            PartnerMenuItemMapping.is_active.is_(True),
                        )
                    )
                ).all()
                active_mapped_pairs = {(r.menu_item_id, r.integration_id) for r in pmim_rows}

            line_rows = (
                await db.execute(
                    select(OrderItem.order_id, OrderItem.menu_item_id, OrderItem.quantity).where(
                        OrderItem.tenant_id == tenant_id,
                        OrderItem.order_id.in_(list(order_meta.keys())),
                        OrderItem.menu_item_id.is_not(None),
                    )
                )
            ).all()
            item_total_qty: dict[uuid.UUID, int] = defaultdict(int)
            item_partner_day_qty: dict[tuple[uuid.UUID, uuid.UUID, date], int] = defaultdict(int)
            today_dp_item_partner_qty: dict[tuple[uuid.UUID, uuid.UUID], int] = defaultdict(int)
            for l_oid, l_mid, l_qty in line_rows:
                meta = order_meta.get(l_oid)
                if meta is None or l_mid is None:
                    continue
                iid, l_date, same_hours = meta
                item_total_qty[l_mid] += int(l_qty)
                if not same_hours:
                    continue
                item_partner_day_qty[(l_mid, iid, l_date)] += int(l_qty)
                if l_date == today_local:
                    today_dp_item_partner_qty[(l_mid, iid)] += int(l_qty)

            if item_total_qty:
                median_qty = float(statistics.median(item_total_qty.values()))
                best_seller_ids = {
                    mid for mid, q in item_total_qty.items() if median_qty > 0 and q >= 1.25 * median_qty
                }
                for mid in sorted(best_seller_ids, key=str):
                    meta_item = item_map.get(mid)
                    if meta_item is None or not meta_item.is_available:
                        continue
                    for iid, pname in partner_name_by_id.items():
                        if not pp_avail.get((mid, iid), True):
                            continue
                        if (mid, iid) not in active_mapped_pairs:
                            continue
                        other_qty = sum(
                            q
                            for (m_k, i_k), q in today_dp_item_partner_qty.items()
                            if m_k == mid and i_k != iid
                        )
                        baseline_series = [
                            float(item_partner_day_qty.get((mid, iid, d), 0))
                            for d in sorted(daily_total)
                            if d < today_local
                        ]
                        oos_sig = detect_silent_out_of_stock_signal(
                            branch_id=branch_id,
                            menu_item_id=mid,
                            internal_sku=meta_item.internal_sku,
                            item_name_ar=meta_item.canonical_name_ar,
                            integration_id=iid,
                            partner_name=pname,
                            daypart_label_ar=DAYPART_LABEL_BY_CODE.get(current_daypart, current_daypart),
                            is_best_seller=True,
                            is_available=True,
                            is_mapped=True,
                            partner_daypart_orders=current_dp_partner_orders.get(iid, 0),
                            other_partner_item_qty=other_qty,
                            observed_item_qty_on_partner=today_dp_item_partner_qty.get((mid, iid), 0),
                            baseline_item_qty_series=baseline_series,
                        )
                        if oos_sig is not None:
                            signals.append(oos_sig)

        return signals, yesterday_orders, same_weekday_baseline, latest_freshness

    async def get_action_feed(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        branch_id: uuid.UUID,
        status_filter: Optional[str] = None,
        decision_type_filter: Optional[str] = None,
        include_training: bool = False,
        now: Optional[datetime] = None,
    ) -> ActionFeedResponse:
        branch = await self._assert_branch_access(db, principal=principal, branch_id=branch_id)
        now_utc = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
        yesterday_local = now_utc.astimezone(YEMEN_TIMEZONE).date() - timedelta(days=1)

        signals, yesterday_orders, baseline_counts, order_freshness = (
            await self._collect_order_and_ops_signals(
                db,
                tenant_id=principal.tenant_id,
                branch_id=branch_id,
                now=now_utc,
                principal=principal,
                include_training=include_training,
            )
        )

        # Today so far against the forecast by this hour
        today_pace = await _run_isolated_subsignal(
            db,
            "today_pace",
            lambda: load_today_pace(
                db, principal=principal, branch_id=branch_id, include_training=include_training, now=now_utc
            ),
            None,
        )
        pace_signal = build_pace_signal(today_pace, branch_id=branch_id) if today_pace is not None else None
        if pace_signal is not None:
            signals.append(pace_signal)

        # (a) Daypart peak readiness signal (items + window + expected qty ONLY — NO stock/recipes/HR)
        async def _load_dayparts() -> Optional[BranchDaypartInsightsResponse]:
            try:
                return await self._dp.get_daypart_insights(
                    db,
                    principal=principal,
                    branch_id=branch_id,
                    horizon_days=7,
                    include_training=include_training,
                )
            except DaypartForecastAccessDeniedError:
                return None

        daypart_report: Optional[BranchDaypartInsightsResponse] = await _run_isolated_subsignal(
            db, "daypart_forecast", _load_dayparts, None
        )

        if daypart_report is not None:
            horizon_days = max(1, daypart_report.horizon_days)
            ok_windows: list[tuple[DaypartForecastWindowDTO, float]] = []
            for w in daypart_report.dayparts:
                if w.status != "OK":
                    continue
                avg = _forecast_daily_avg(w, horizon_days)
                if avg is not None:
                    ok_windows.append((w, avg))
            if ok_windows:
                peak, peak_avg = max(ok_windows, key=lambda pair: pair[1])
                top_item_entries: list[dict[str, Any]] = []
                top_item_labels: list[str] = []
                for it in peak.top_items[:3]:
                    it_avg = _forecast_daily_avg(it, horizon_days)
                    top_item_labels.append(
                        f"{it.name} (نحو {max(1, round(it_avg))})" if it_avg is not None else it.name
                    )
                    top_item_entries.append(
                        {"name_ar": it.name, "expected_daily_qty": it_avg}
                    )
                top_items_text = "، ".join(top_item_labels)
                signals.append(
                    DetectedActionSignal(
                        decision_type="PEAK_READINESS",
                        source_type="DAYPART_FORECAST",
                        fingerprint_key=f"peak:{branch_id}:{peak.daypart_code}",
                        evidence_hash=compute_evidence_hash(
                            "peak",
                            branch_id,
                            peak.daypart_code,
                            int(round(peak_avg)),
                        ),
                        priority_score=58.0,
                        title_ar=f"استعد لزحمة {peak.label_ar}",
                        summary_ar=(
                            f"المتوقع نحو {_orders_ar(max(1, round(peak_avg)))} في هذه الفترة"
                            + (f"، وأكثرها: {top_items_text}." if top_items_text else ".")
                        ),
                        # SeasonalNaive(7) repeats the last week, so its daily average is that week's.
                        reason_ar="الأرقام متوسط اليوم الواحد في آخر 7 أيام.",
                        expected_impact_ar="جهّز هذه الأصناف قبل بداية الفترة.",
                        target_route="/forecasting",
                        target_entity_type="BRANCH",
                        target_entity_id=branch_id,
                        payload_json={
                            "daypart_code": peak.daypart_code,
                            "start_hour": peak.start_hour_local,
                            "end_hour": (peak.end_hour_local + 1) % 24,
                            "expected_daily_orders": round(peak_avg, 2),
                            "top_items": top_item_entries,
                        },
                    )
                )

        # (d) Unit economics negative/weak margin alerts (read-only partner price suggestions)
        ue_overview = await _run_isolated_subsignal(
            db,
            "unit_economics",
            lambda: self._ue.get_overview(
                db, principal=principal, branch_id=branch_id, as_of=now_utc
            ),
            None,
        )
        names_by_pair = {
            (c.menu_item_id, c.integration_id): (c.canonical_name_ar, c.source_name)
            for c in (ue_overview.contributions if ue_overview is not None else ())
        }
        for alert in (ue_overview.alerts[:MAX_MARGIN_SIGNALS] if ue_overview is not None else ()):
            is_neg = alert.alert_level == "NEGATIVE_MARGIN"
            dish, app = names_by_pair.get((alert.menu_item_id, alert.integration_id), ("هذا الصنف", "التطبيق"))
            signals.append(
                DetectedActionSignal(
                    decision_type="NEGATIVE_MARGIN" if is_neg else "WEAK_MARGIN",
                    source_type="UNIT_ECONOMICS",
                    fingerprint_key=f"margin:{branch_id}:{alert.menu_item_id}:{alert.integration_id}",
                    evidence_hash=compute_evidence_hash(
                        "margin",
                        alert.menu_item_id,
                        alert.integration_id,
                        alert.alert_level,
                        str(alert.current_price_yer),
                    ),
                    priority_score=88.0 if is_neg else 71.0,
                    title_ar=f"{dish} يُباع بخسارة في {app}" if is_neg else f"ربح {dish} قليل في {app}",
                    summary_ar=(
                        "السعر الحالي لا يغطي تكلفة الصنف وعمولة التطبيق."
                        if is_neg
                        else "يبقى لك ربح قليل بعد تكلفة الصنف وعمولة التطبيق."
                    ),
                    reason_ar=alert.reason_ar,
                    expected_impact_ar="راجع السعر في هذا التطبيق، ولن يتغير إلا إذا غيّرته أنت.",
                    target_route="/catalog/pricing",
                    target_entity_type="MENU_ITEM",
                    target_entity_id=alert.menu_item_id,
                    integration_id=alert.integration_id,
                    payload_json={
                        "alert_level": alert.alert_level,
                        "current_price_yer": f"{alert.current_price_yer:.3f}",
                        "suggested_price_yer": (
                            f"{alert.suggested_price_yer:.3f}"
                            if alert.suggested_price_yer is not None
                            else None
                        ),
                    },
                )
            )

        # (e) Critical catalog mapping gaps (`IE-CAT-001`)
        mh_report = await _run_isolated_subsignal(
            db,
            "catalog_mapping_health",
            lambda: self._mh.get_mapping_health(
                db, principal=principal, branch_id=branch_id
            ),
            None,
        )
        for ch in (mh_report.channels if mh_report is not None else ()):
            if ch.unmapped_items_count > 0:
                signals.append(
                    DetectedActionSignal(
                        decision_type="MAPPING_GAP",
                        source_type="CATALOG_MAPPING_HEALTH",
                        fingerprint_key=f"mapping_gap:{branch_id}:{ch.partner_integration_id}",
                        evidence_hash=compute_evidence_hash(
                            "mapping",
                            branch_id,
                            ch.partner_integration_id,
                            ch.unmapped_items_count,
                        ),
                        priority_score=min(
                            82.0, round(60.0 + min(22.0, ch.unmapped_items_count * 2.5), 2)
                        ),
                        title_ar=f"أصناف غير مربوطة في {ch.partner_name} ({ch.unmapped_items_count})",
                        summary_ar=(
                            f"غير المربوط {ch.unmapped_items_count} من أصل {ch.targeted_active_items_count} "
                            f"من أصنافك في {ch.partner_name}."
                        ),
                        reason_ar="الصنف غير المربوط لا يصل سعره ولا توفره إلى التطبيق.",
                        expected_impact_ar="اربط هذه الأصناف حتى تصل تعديلاتك إليها.",
                        target_route="/catalog/mappings",
                        target_entity_type="INTEGRATION",
                        target_entity_id=ch.partner_integration_id,
                        integration_id=ch.partner_integration_id,
                        payload_json={
                            "unmapped_count": ch.unmapped_items_count,
                            "targeted_count": ch.targeted_active_items_count,
                        },
                    )
                )

        # (f) Rules-First v1 promotional recommendations guarded by Margin Guardrail & Capability Matrix (M3)
        promo_signals = await _run_isolated_subsignal(
            db,
            "promo_recommendations",
            lambda: self._promo.build_rules_first_promo_signals(
                db, principal=principal, branch_id=branch_id, now=now_utc
            ),
            [],
        )
        signals.extend(promo_signals)

        # Two pages opened together build the same signals. Without this lock both find a signal missing,
        # both insert it, and the second request fails on uq_decision_items_fingerprint.
        if signals:
            await db.execute(
                select(func.pg_advisory_xact_lock(func.hashtextextended(f"decision-feed:{branch_id}", 0)))
            )

        # Upsert all signals through DecisionStoreService (enforces Feedback Cooldown 14-30d)
        suppressed_count = 0
        seen_ids: set[uuid.UUID] = set()
        for sig in signals:
            enriched_payload = dict(sig.payload_json or {})
            enriched_payload["reason_ar"] = sig.reason_ar
            enriched_payload["expected_impact_ar"] = sig.expected_impact_ar
            enriched_payload["target_route"] = sig.target_route
            outcome = await self._store.upsert_decision_item(
                db,
                tenant_id=principal.tenant_id,
                branch_id=branch_id,
                decision_type=sig.decision_type,
                fingerprint_key=sig.fingerprint_key,
                evidence_hash=sig.evidence_hash,
                priority_score=Decimal(f"{sig.priority_score:.2f}"),
                title_ar=sig.title_ar,
                summary_ar=sig.summary_ar,
                source_type=sig.source_type,
                actor_user_id=principal.user_id,
                target_entity_type=sig.target_entity_type,
                target_entity_id=sig.target_entity_id,
                integration_id=sig.integration_id,
                payload_json=enriched_payload,
                now=now_utc,
            )
            seen_ids.add(outcome.item.id)
            if outcome.outcome in ("SUPPRESSED_COOLDOWN", "SUPPRESSED_SNOOZED"):
                suppressed_count += 1

        # A source that failed to load says nothing about whether its problems are over.
        checked_sources = set(LIVE_STATE_SOURCES)
        if ue_overview is not None and len(ue_overview.alerts) <= MAX_MARGIN_SIGNALS:
            checked_sources.add("UNIT_ECONOMICS")
        if mh_report is not None:
            checked_sources.add("CATALOG_MAPPING_HEALTH")

        # Load authoritative branch decision items
        all_rows = (
            await db.scalars(
                select(DecisionItem)
                .where(
                    DecisionItem.tenant_id == principal.tenant_id,
                    DecisionItem.branch_id == branch_id,
                )
                .order_by(DecisionItem.priority_score.desc(), DecisionItem.updated_at.desc())
            )
        ).all()
        all_rows = [
            r
            for r in all_rows
            if not is_outdated_signal(
                r, seen_ids=seen_ids, checked_sources=frozenset(checked_sources), now=now_utc
            )
        ]

        async def _load_names() -> tuple[dict[uuid.UUID, tuple[str, str]], dict[uuid.UUID, str]]:
            partner_ids = {r.integration_id for r in all_rows if r.integration_id is not None}
            dish_ids = {
                r.target_entity_id
                for r in all_rows
                if r.target_entity_type == "MENU_ITEM" and r.target_entity_id is not None
            }
            partner_rows = (
                await db.execute(
                    select(Integration.id, DeliveryPartner.name, DeliveryPartner.code)
                    .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
                    .where(Integration.tenant_id == principal.tenant_id, Integration.id.in_(partner_ids))
                )
            ).all()
            dish_rows = (
                await db.execute(
                    select(MenuItem.id, MenuItem.canonical_name_ar).where(
                        MenuItem.tenant_id == principal.tenant_id, MenuItem.id.in_(dish_ids)
                    )
                )
            ).all()
            return {r[0]: (r[1], r[2]) for r in partner_rows}, {r[0]: r[1] for r in dish_rows}

        partner_names, dish_names = await _run_isolated_subsignal(db, "decision_names", _load_names, ({}, {}))

        freshness = order_freshness or _parse_optional_utc(
            daypart_report.data_freshness_at if daypart_report is not None else None
        )
        all_dtos = [
            _to_item_dto(
                r,
                role=principal.role,
                now=now_utc,
                data_freshness_at=freshness,
                partner=partner_names.get(r.integration_id) if r.integration_id is not None else None,
                dish_name=dish_names.get(r.target_entity_id) if r.target_entity_id is not None else None,
            )
            for r in all_rows
        ]

        counts_map: dict[str, int] = defaultdict(int)
        for item in all_dtos:
            counts_map[item.status] += 1

        filtered = [
            it
            for it in all_dtos
            if (status_filter is None or it.status == status_filter)
            and (decision_type_filter is None or it.decision_type == decision_type_filter)
        ]

        brief = build_owner_daily_brief(
            branch_id=branch_id,
            branch_name=branch.name,
            reference_date_local=yesterday_local,
            yesterday_orders_count=yesterday_orders,
            yesterday_baseline_counts=baseline_counts,
            open_items=all_dtos,
            daypart_report=daypart_report,
            data_freshness_at=freshness,
            now=now_utc,
            today=today_pace,
        )

        is_overlay = bool(daypart_report and daypart_report.is_training_overlay)
        await db.commit()

        return ActionFeedResponse(
            branch_id=branch_id,
            branch_name=branch.name,
            timezone="Asia/Aden",
            data_mode="combined_training" if is_overlay else "live",
            is_training_overlay=is_overlay,
            data_freshness_at=freshness,
            generated_at=now_utc,
            owner_daily_brief=brief,
            counts=ActionFeedCountsDTO(
                total=len(all_dtos),
                pending=counts_map["PENDING"],
                reviewed=counts_map["REVIEWED"],
                accepted=counts_map["ACCEPTED"],
                dismissed=counts_map["DISMISSED"],
                snoozed=counts_map["SNOOZED"],
                resolved=counts_map["RESOLVED"],
                false_alarm=counts_map["FALSE_ALARM"],
                suppressed_by_cooldown=suppressed_count,
            ),
            items=filtered,
            suppressed_cooldown_count=suppressed_count,
        )

    async def act_on_decision(
        self,
        db: AsyncSession,
        *,
        principal: TenantDashboardPrincipal,
        decision_id: uuid.UUID,
        to_status: str,
        dismiss_reason: Optional[str],
        cooldown_days: Optional[int],
        snoozed_until: Optional[datetime],
        note: Optional[str],
        now: Optional[datetime] = None,
    ) -> ActOnDecisionResponse:
        if principal.role not in ALLOWED_READ_ROLES:
            raise ActionFeedAccessDeniedError(
                "Decision actions are restricted to RESTAURANT_ADMIN and BRANCH_SUPERVISOR."
            )
        now_utc = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
        existing = await db.scalar(
            select(DecisionItem).where(
                DecisionItem.tenant_id == principal.tenant_id,
                DecisionItem.id == decision_id,
            )
        )
        if existing is None:
            raise ActionFeedNotFoundError("Decision item not found.")
        if (
            principal.role == "BRANCH_SUPERVISOR"
            and existing.branch_id not in principal.assigned_branch_ids
        ):
            raise ActionFeedAccessDeniedError("Decision item belongs to an unauthorized branch.")
        if to_status not in _allowed_actions_for_role(principal.role):
            raise ActionFeedAccessDeniedError(
                f"Role {principal.role} cannot transition decision to {to_status}."
            )

        try:
            updated_item, audit = await self._store.act_on_decision(
                db,
                tenant_id=principal.tenant_id,
                decision_item_id=decision_id,
                actor_user_id=principal.user_id,
                to_status=to_status,
                dismiss_reason=dismiss_reason,
                note=note,
                cooldown_days=cooldown_days,
                snoozed_until=snoozed_until,
                now=now_utc,
            )
        except DecisionNotFoundError as exc:
            raise ActionFeedNotFoundError(str(exc)) from exc
        except DecisionValidationError as exc:
            raise ActionFeedValidationError(str(exc)) from exc

        return ActOnDecisionResponse(
            item=_to_item_dto(
                updated_item,
                role=principal.role,
                now=now_utc,
                data_freshness_at=None,
            ),
            audit_event=DecisionAuditEventDTO(
                id=audit.id,
                decision_item_id=audit.decision_item_id,
                action=audit.action,
                from_status=audit.from_status,  # type: ignore[arg-type]
                to_status=audit.to_status,  # type: ignore[arg-type]
                dismiss_reason=audit.dismiss_reason,  # type: ignore[arg-type]
                note=audit.note,
                cooldown_days=audit.cooldown_days,
                cooldown_until=audit.cooldown_until,
                created_at=_ensure_utc(audit.created_at) if audit.created_at is not None else now_utc,
            ),
        )


default_action_feed_service = ActionFeedService()
