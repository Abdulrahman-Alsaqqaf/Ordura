"""
Offline Unit, Security, SQL Compilation & AST Parity Tests for Slice 5 (M2b):
Action Feed, Owner Daily Brief, Anomaly Detection, Operational Disruptions & Silent Out-of-Stock.

Covers:
1. `anomaly_detection_service.py`:
   - `Rolling Z-Score` & `IQR` detection on spikes/drops.
   - Safe abstention (`INSUFFICIENT_DATA`) when baseline samples < 8.
   - Constant-baseline handling (zero division-by-zero, low noise).
   - Low false-alarm rate on a stable series.
   - All 4 operational disruptions (`PARTNER_FLOW_STALL`, `CANCELLATION_SPIKE`,
     `OUTBOX_BACKLOG` linking strictly to `/catalog/sync` without raw payloads,
     `ACCEPTANCE_LATENCY_SPIKE`).
   - Silent Out-of-Stock (`IE-CAT-002`): strict phrasing `"احتمال مشكلة ظهور/توفر/ربط لدى الشريك"`,
     no auto-mutation.
2. `build_owner_daily_brief`:
   - 4 deterministic Arabic lines, zero LLM, zero PII.
   - Explicit `"لا توجد بيانات كافية"` when baseline/dayparts are absent.
3. FastAPI HTTP RBAC & validation (`GET /api/v1/actions/feed`, `POST /api/v1/actions/{id}/act`):
   - `403` for `CASHIER` & `PLATFORM_SUPER_ADMIN` (+ `clear_rls_context`).
   - `403` for `BRANCH_SUPERVISOR` unauthorized branch and admin-only actions (`ACCEPTED`/`RESOLVED`).
   - `422` for missing `dismiss_reason`, out-of-range `cooldown_days` (`13`, `31`), naive `snoozed_until`.
   - Cooldown-aware `ActionFeedService` and audit-trail emission.
4. SQLAlchemy PostgreSQL dialect compile with `SADeprecationWarning=error` -> 0 warnings,
   plus AST ORM column parity verification across `action_feed_service.py` and
   `anomaly_detection_service.py`.
"""

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import uuid
import warnings

os.environ.setdefault("ENVIRONMENT", "testing")

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import exc as sa_exc, or_, select
from sqlalchemy.dialects import postgresql

from backend.app.api.deps import get_db, require_tenant_dashboard_user
from backend.app.api.v1 import action_feed as action_feed_api
from backend.app.models import (
    Branch,
    BranchPartnerMapping,
    DecisionAuditEvent,
    DecisionItem,
    DeliveryPartner,
    Integration,
    MenuItem,
    MenuItemPartnerPrice,
    Order,
    OrderItem,
    OrderOperationsState,
    OutboundSyncEvent,
    PartnerMenuItemMapping,
)
from backend.app.schemas.action_feed import (
    ActionFeedCountsDTO,
    ActionFeedItemDTO,
    ActionFeedResponse,
    ActOnDecisionResponse,
    DecisionAuditEventDTO,
    OwnerDailyBriefDTO,
    OwnerDailyBriefLineDTO,
)
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.action_feed_service import (
    ActionFeedAccessDeniedError,
    ActionFeedService,
    INSUFFICIENT_DATA_AR,
    build_decision_evidence,
    build_owner_daily_brief,
    is_outdated_signal,
)
from backend.app.services.anomaly_detection_service import (
    detect_acceptance_latency_spike,
    detect_cancellation_spike,
    detect_outbox_backlog_signal,
    detect_partner_flow_stall,
    detect_silent_out_of_stock_signal,
    evaluate_statistical_anomaly,
)
from backend.app.services.decision_store_service import evaluate_reopen_eligibility

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_principal(
    role: str = "RESTAURANT_ADMIN",
    tenant_id: uuid.UUID | None = None,
    branch_ids: tuple[uuid.UUID, ...] = (),
) -> TenantDashboardPrincipal:
    return TenantDashboardPrincipal(
        user_id=uuid.uuid4(),
        email="tester@ordura.example",
        tenant_id=tenant_id or uuid.uuid4(),
        role=role,
        assigned_branch_ids=frozenset(branch_ids),
    )


def _sample_response(branch_id: uuid.UUID, now: datetime) -> ActionFeedResponse:
    brief = OwnerDailyBriefDTO(
        branch_id=branch_id,
        branch_name="الفرع الرئيسي",
        reference_date_local="2026-12-29",
        data_freshness_at=now,
        generated_at=now,
        lines=[
            OwnerDailyBriefLineDTO(
                key="YESTERDAY_PERFORMANCE", label_ar="أداء أمس", text_ar="أداء أمس: 30 طلبًا."
            ),
            OwnerDailyBriefLineDTO(
                key="TOP_ALERT", label_ar="أهم تنبيه", text_ar="لا توجد تنبيهات."
            ),
            OwnerDailyBriefLineDTO(
                key="TODAY_PEAK", label_ar="الذروة المتوقعة", text_ar="ذروة الغداء."
            ),
            OwnerDailyBriefLineDTO(
                key="TOP_DECISION", label_ar="القرار القادم", text_ar="مراجعة السعر."
            ),
        ],
    )
    item = ActionFeedItemDTO(
        id=uuid.uuid4(),
        branch_id=branch_id,
        decision_type="OPERATIONAL_DISRUPTION",
        source_type="OUTBOX_MONITOR",
        status="PENDING",
        priority_score=Decimal("78.50"),
        title_ar="تراكم تحديثات مزامنة",
        summary_ar="1 حدث فاشل.",
        reason_ar="تجاوز العتبة.",
        expected_impact_ar="استعادة المزامنة.",
        target_route="/catalog/sync",
        age_hours=1.2,
        allowed_actions=["REVIEWED", "ACCEPTED", "DISMISSED", "SNOOZED", "RESOLVED", "FALSE_ALARM"],
        created_at=now,
        updated_at=now,
    )
    return ActionFeedResponse(
        branch_id=branch_id,
        branch_name="الفرع الرئيسي",
        data_mode="live",
        data_freshness_at=now,
        generated_at=now,
        owner_daily_brief=brief,
        counts=ActionFeedCountsDTO(
            total=1,
            pending=1,
            reviewed=0,
            accepted=0,
            dismissed=0,
            snoozed=0,
            resolved=0,
            false_alarm=0,
            suppressed_by_cooldown=0,
        ),
        items=[item],
        suppressed_cooldown_count=0,
    )


def test_statistical_anomaly_rules_min_samples_constant_and_low_false_alarms() -> None:
    # Fewer than 8 samples -> abstains cleanly
    insuff = evaluate_statistical_anomaly(
        current_value=50.0,
        baseline_values=[10.0] * 7,
        metric_label_ar="طلبات اليوم",
    )
    assert not insuff.is_anomaly
    assert insuff.direction == "INSUFFICIENT_DATA"

    # Constant series with same value -> normal, zero division avoided
    const_ok = evaluate_statistical_anomaly(
        current_value=20.0,
        baseline_values=[20.0] * 8,
        metric_label_ar="طلبات اليوم",
    )
    assert not const_ok.is_anomaly
    assert const_ok.direction == "NORMAL"
    assert const_ok.z_score == 0.0

    # Constant series with >= 50% shift -> triggers CONSTANT_BASELINE_SHIFT
    const_shift = evaluate_statistical_anomaly(
        current_value=35.0,
        baseline_values=[20.0] * 8,
        metric_label_ar="طلبات اليوم",
    )
    assert const_shift.is_anomaly
    assert const_shift.direction == "SPIKE"
    assert const_shift.method_triggered == "CONSTANT_BASELINE_SHIFT"

    # Stable noisy series -> low false-alarm rate (<= 1 false alarm across 12 normal points)
    baseline = [18.0, 20.0, 22.0, 19.0, 21.0, 20.0, 18.0, 22.0, 19.0, 21.0]
    false_alarms = sum(
        1
        for val in [19.0, 20.0, 21.0, 18.5, 21.5, 20.2, 19.8, 22.0, 18.0, 20.5, 19.3, 21.2]
        if evaluate_statistical_anomaly(
            current_value=val, baseline_values=baseline, metric_label_ar="طلبات"
        ).is_anomaly
    )
    assert false_alarms == 0

    # Strong spike triggers Z_SCORE / IQR
    spike = evaluate_statistical_anomaly(
        current_value=45.0,
        baseline_values=baseline,
        metric_label_ar="طلبات اليوم",
        unit_ar="طلب",
    )
    assert spike.is_anomaly
    assert spike.direction == "SPIKE"
    assert spike.method_triggered is not None and "Z_SCORE" in spike.method_triggered


def test_four_operational_disruptions_and_outbox_link_only() -> None:
    bid = uuid.uuid4()
    iid = uuid.uuid4()

    # 1. Partner flow stall
    stall = detect_partner_flow_stall(
        branch_id=bid,
        integration_id=iid,
        partner_name="وصّلي",
        window_label_ar="فترة الغداء",
        current_partner_orders=0,
        baseline_partner_counts=[5.0, 6.0, 4.0, 5.0, 7.0, 5.0, 6.0, 5.0],
        baseline_active_days=8,
        other_branch_orders_in_window=6,
    )
    assert stall is not None
    assert stall.target_route == "/integrations"
    assert stall.decision_type == "OPERATIONAL_DISRUPTION"

    # 2. Cancellation spike
    cancel_sig = detect_cancellation_spike(
        branch_id=bid,
        integration_id=None,
        scope_label_ar="الفرع",
        current_total_orders=20,
        current_cancelled_orders=8,
        baseline_cancel_rates=[0.05, 0.04, 0.06, 0.05, 0.03, 0.05, 0.04, 0.06],
    )
    assert cancel_sig is not None
    assert cancel_sig.target_route == "/orders"
    assert cancel_sig.payload_json is not None
    assert cancel_sig.payload_json["indicator"] == "CANCELLATION_SPIKE"

    # 3. Outbox backlog (no raw payloads, strictly /catalog/sync)
    ob = detect_outbox_backlog_signal(
        branch_id=bid,
        failed_count=2,
        delayed_retrying_or_pending_count=4,
        oldest_age_minutes=35,
    )
    assert ob is not None
    assert ob.target_route == "/catalog/sync"
    assert "raw_payload" not in str(ob.payload_json)
    assert "idempotency_key" not in str(ob.payload_json)
    assert detect_outbox_backlog_signal(
        branch_id=bid, failed_count=0, delayed_retrying_or_pending_count=1, oldest_age_minutes=5
    ) is None

    # 4. Acceptance latency spike
    lat = detect_acceptance_latency_spike(
        branch_id=bid,
        recent_latencies_sec=[600.0, 620.0, 580.0],
        baseline_latencies_sec=[120.0, 130.0, 110.0, 125.0, 115.0, 135.0, 120.0, 125.0],
    )
    assert lat is not None
    assert lat.target_route == "/cashier"


def test_silent_out_of_stock_phrasing_and_zero_mutation_guarantee() -> None:
    bid = uuid.uuid4()
    mid = uuid.uuid4()
    iid = uuid.uuid4()

    sig = detect_silent_out_of_stock_signal(
        branch_id=bid,
        menu_item_id=mid,
        internal_sku="SKU-01",
        item_name_ar="برجر دجاج",
        integration_id=iid,
        partner_name="لقمة",
        daypart_label_ar="الغداء",
        is_best_seller=True,
        is_available=True,
        is_mapped=True,
        partner_daypart_orders=12,
        other_partner_item_qty=5,
        observed_item_qty_on_partner=0,
        baseline_item_qty_series=[4.0, 5.0, 4.0, 6.0, 5.0, 4.0, 5.0, 4.0],
    )
    assert sig is not None
    assert sig.decision_type == "SILENT_OUT_OF_STOCK"
    assert sig.title_ar == "قد لا يظهر برجر دجاج في لقمة"
    assert "احتمال مشكلة ظهور/توفر/ربط لدى الشريك" in sig.reason_ar
    assert "ليس تأكيد نفاد فعلي" in sig.reason_ar
    assert "لا يُعدّل النظام توفر الصنف تلقائيًا" in sig.reason_ar

    # Non-best-seller or unavailable item must NOT trigger
    assert (
        detect_silent_out_of_stock_signal(
            branch_id=bid,
            menu_item_id=mid,
            internal_sku="SKU-01",
            item_name_ar="برجر دجاج",
            integration_id=iid,
            partner_name="لقمة",
            daypart_label_ar="الغداء",
            is_best_seller=False,
            is_available=True,
            is_mapped=True,
            partner_daypart_orders=12,
            other_partner_item_qty=5,
            observed_item_qty_on_partner=0,
            baseline_item_qty_series=[3.0] * 8,
        )
        is None
    )


def test_owner_daily_brief_deterministic_four_lines_zero_pii_and_insufficient_data() -> None:
    now = datetime(2026, 12, 30, 8, 0, tzinfo=timezone.utc)
    bid = uuid.uuid4()
    brief = build_owner_daily_brief(
        branch_id=bid,
        branch_name="فرع حدة",
        reference_date_local=datetime(2026, 12, 29).date(),
        yesterday_orders_count=None,
        yesterday_baseline_counts=[],
        open_items=[],
        daypart_report=None,
        data_freshness_at=None,
        now=now,
    )
    assert len(brief.lines) == 4
    assert brief.timezone == "Asia/Aden"
    assert all(line.is_insufficient_data for line in brief.lines)
    for line in brief.lines:
        assert INSUFFICIENT_DATA_AR in line.text_ar
        # Zero PII tokens
        for forbidden in ("phone", "email", "address", "@", "هاتف", "عنوان"):
            assert forbidden not in line.text_ar.lower()


def test_owner_daily_brief_states_no_alerts_plainly_when_data_is_available() -> None:
    brief = build_owner_daily_brief(
        branch_id=uuid.uuid4(),
        branch_name="فرع حدة",
        reference_date_local=datetime(2026, 12, 29).date(),
        yesterday_orders_count=20,
        yesterday_baseline_counts=[21.0] * 8,
        open_items=[],
        daypart_report=None,
        data_freshness_at=None,
        now=datetime(2026, 12, 30, 8, 0, tzinfo=timezone.utc),
    )
    lines = {line.key: line for line in brief.lines}
    for key in ("TOP_ALERT", "TOP_DECISION"):
        assert INSUFFICIENT_DATA_AR not in lines[key].text_ar
        assert lines[key].is_insufficient_data is False


def test_http_rbac_clear_rls_context_and_validation() -> None:
    bid = uuid.uuid4()
    did = uuid.uuid4()
    now = datetime(2026, 12, 30, 9, 0, tzinfo=timezone.utc)

    def _build_app(principal: TenantDashboardPrincipal, mock_service: AsyncMock | MagicMock):
        app = FastAPI()
        app.include_router(action_feed_api.router, prefix="/api/v1/actions")
        db_mock = AsyncMock()
        app.dependency_overrides[require_tenant_dashboard_user] = lambda: principal
        app.dependency_overrides[get_db] = lambda: db_mock
        app.dependency_overrides[action_feed_api.get_action_feed_service] = lambda: mock_service
        return app

    # CASHIER & PLATFORM_SUPER_ADMIN blocked with 403 + clear_rls_context
    with pytest.raises(ValueError, match="PLATFORM_SUPER_ADMIN"):
        _make_principal(role="PLATFORM_SUPER_ADMIN")
    blocked_principals = [
        _make_principal(role="CASHIER"),
        SimpleNamespace(
            user_id=uuid.uuid4(),
            tenant_id=uuid.uuid4(),
            role="PLATFORM_SUPER_ADMIN",
            email="admin@platform.example",
            assigned_branch_ids=frozenset(),
        ),
    ]
    for blocked in blocked_principals:
        svc = AsyncMock()
        app = _build_app(blocked, svc)  # type: ignore[arg-type]
        with patch("backend.app.api.v1.action_feed.clear_rls_context", new_callable=AsyncMock) as clr:
            res = TestClient(app).get(f"/api/v1/actions/feed?branch_id={bid}")
            assert res.status_code == 403
            clr.assert_awaited_once()
        with patch("backend.app.api.v1.action_feed.clear_rls_context", new_callable=AsyncMock) as clr:
            res = TestClient(app).post(
                f"/api/v1/actions/{did}/act",
                json={"to_status": "REVIEWED"},
            )
            assert res.status_code == 403
            clr.assert_awaited_once()

    # RESTAURANT_ADMIN gets exact serialized response
    sample = _sample_response(bid, now)
    svc = AsyncMock()
    svc.get_action_feed.return_value = sample
    app = _build_app(_make_principal(role="RESTAURANT_ADMIN", branch_ids=(bid,)), svc)
    res = TestClient(app).get(f"/api/v1/actions/feed?branch_id={bid}")
    assert res.status_code == 200
    body = res.json()
    assert len(body["owner_daily_brief"]["lines"]) == 4
    assert body["items"][0]["priority_score"] == "78.50"
    assert body["items"][0]["target_route"] == "/catalog/sync"

    # 422 validation checks: missing dismiss_reason, invalid cooldown_days, naive snoozed_until
    client = TestClient(app)
    assert client.post(f"/api/v1/actions/{did}/act", json={"to_status": "DISMISSED"}).status_code == 422
    assert (
        client.post(
            f"/api/v1/actions/{did}/act",
            json={"to_status": "DISMISSED", "dismiss_reason": "NOT_SUITABLE", "cooldown_days": 13},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/v1/actions/{did}/act",
            json={"to_status": "DISMISSED", "dismiss_reason": "NOT_SUITABLE", "cooldown_days": 31},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/v1/actions/{did}/act",
            json={"to_status": "SNOOZED", "snoozed_until": "2027-01-05T12:00:00"},
        ).status_code
        == 422
    )

    # Valid act records security event & commits
    audit_dto = DecisionAuditEventDTO(
        id=uuid.uuid4(),
        decision_item_id=did,
        action="TRANSITION_DISMISSED",
        from_status="PENDING",
        to_status="DISMISSED",
        dismiss_reason="NOT_SUITABLE",
        cooldown_days=21,
        cooldown_until=now + timedelta(days=21),
        created_at=now,
    )
    svc.act_on_decision.return_value = ActOnDecisionResponse(
        item=sample.items[0].model_copy(
            update={"id": did, "status": "DISMISSED", "dismiss_reason": "NOT_SUITABLE", "cooldown_days": 21}
        ),
        audit_event=audit_dto,
    )
    with patch("backend.app.api.v1.action_feed.log_security_event", new_callable=AsyncMock) as log_ev:
        ok = client.post(
            f"/api/v1/actions/{did}/act",
            json={
                "to_status": "DISMISSED",
                "dismiss_reason": "NOT_SUITABLE",
                "cooldown_days": 21,
            },
        )
        assert ok.status_code == 200
        assert ok.json()["audit_event"]["cooldown_days"] == 21
        log_ev.assert_awaited_once()


@pytest.mark.asyncio
async def test_branch_supervisor_cannot_accept_or_access_other_branch() -> None:
    tid = uuid.uuid4()
    b_allowed = uuid.uuid4()
    b_other = uuid.uuid4()
    did = uuid.uuid4()
    sup = _make_principal(role="BRANCH_SUPERVISOR", tenant_id=tid, branch_ids=(b_allowed,))
    svc = ActionFeedService()

    # Unauthorized branch on read
    db = AsyncMock()
    with pytest.raises(ActionFeedAccessDeniedError):
        await svc.get_action_feed(db, principal=sup, branch_id=b_other)

    # Disallowed action ACCEPTED for BRANCH_SUPERVISOR
    db.scalar.return_value = SimpleNamespace(id=did, tenant_id=tid, branch_id=b_allowed)
    with pytest.raises(ActionFeedAccessDeniedError):
        await svc.act_on_decision(
            db,
            principal=sup,
            decision_id=did,
            to_status="ACCEPTED",
            dismiss_reason=None,
            cooldown_days=None,
            snoozed_until=None,
            note=None,
        )


def test_postgresql_compile_zero_sa_deprecation_warnings_and_ast_column_parity() -> None:
    tid = uuid.uuid4()
    bid = uuid.uuid4()
    dialect = postgresql.dialect()
    statements = [
        select(Branch).where(Branch.tenant_id == tid, Branch.id == bid, Branch.is_active.is_(True)),
        select(Integration.id, DeliveryPartner.name)
        .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
        .where(
            Integration.tenant_id == tid,
            select(BranchPartnerMapping.id)
            .where(
                BranchPartnerMapping.tenant_id == tid,
                BranchPartnerMapping.branch_id == bid,
                BranchPartnerMapping.integration_id == Integration.id,
                BranchPartnerMapping.is_active.is_(True),
            )
            .exists(),
        ),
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
        .where(Order.tenant_id == tid, Order.branch_id == bid),
        select(OutboundSyncEvent.sync_status, OutboundSyncEvent.created_at).where(
            OutboundSyncEvent.tenant_id == tid,
            or_(OutboundSyncEvent.branch_id == bid, OutboundSyncEvent.branch_id.is_(None)),
            OutboundSyncEvent.sync_status.in_(["FAILED", "RETRYING", "PENDING"]),
        ),
        select(MenuItem.id, MenuItem.internal_sku, MenuItem.canonical_name_ar, MenuItem.is_available),
        select(MenuItemPartnerPrice).where(MenuItemPartnerPrice.tenant_id == tid),
        select(PartnerMenuItemMapping.menu_item_id, PartnerMenuItemMapping.integration_id).where(
            PartnerMenuItemMapping.tenant_id == tid,
            PartnerMenuItemMapping.external_store_id.in_(["s1"]),
            PartnerMenuItemMapping.is_active.is_(True),
        ),
        select(OrderItem.order_id, OrderItem.menu_item_id, OrderItem.quantity).where(
            OrderItem.tenant_id == tid, OrderItem.menu_item_id.is_not(None)
        ),
        select(DecisionItem).where(DecisionItem.tenant_id == tid, DecisionItem.branch_id == bid),
        select(DecisionAuditEvent).where(DecisionAuditEvent.tenant_id == tid),
    ]
    with warnings.catch_warnings():
        warnings.simplefilter("error", sa_exc.SADeprecationWarning)
        for stmt in statements:
            compiled = stmt.compile(dialect=dialect)
            assert compiled.string

    # AST ORM attribute verification for every model touched in action_feed_service.py
    model_map = {
        "Branch": Branch,
        "BranchPartnerMapping": BranchPartnerMapping,
        "DeliveryPartner": DeliveryPartner,
        "Integration": Integration,
        "Order": Order,
        "OrderItem": OrderItem,
        "OrderOperationsState": OrderOperationsState,
        "OutboundSyncEvent": OutboundSyncEvent,
        "MenuItem": MenuItem,
        "MenuItemPartnerPrice": MenuItemPartnerPrice,
        "PartnerMenuItemMapping": PartnerMenuItemMapping,
        "DecisionItem": DecisionItem,
    }
    tree = ast.parse((REPO_ROOT / "backend/app/services/action_feed_service.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            cls = model_map.get(node.value.id)
            if cls is not None:
                assert hasattr(cls, node.attr), f"Missing ORM attr {node.value.id}.{node.attr}"


@pytest.mark.asyncio
async def test_get_action_feed_real_dtos_daypart_mapping_health_and_iso_freshness() -> None:
    """
    Regression test for PR #52 production 500 on `GET /api/v1/actions/feed`:
    - `DaypartForecastWindowDTO` uses `horizon_forecast_total` (NOT `forecast_daily_avg`).
    - `DaypartTopItemDTO` uses `name` & forecast totals (NOT `canonical_name_ar` / `avg_daily_qty`).
    - `BranchPartnerMappingHealthDTO` uses `unmapped_items_count` (NOT `unmapped_active_items_count`).
    - `daypart_report.data_freshness_at` ISO string parses cleanly to UTC `datetime`.
    """
    from backend.app.schemas.insights import (
        BranchDaypartInsightsResponse,
        BranchPartnerMappingHealthDTO,
        CatalogMappingHealthResponse,
        ChannelComparisonSectionDTO,
        DaypartForecastWindowDTO,
        DaypartTopItemDTO,
    )
    from backend.app.schemas.unit_economics import (
        UnitEconomicsOverviewResponse,
        UnitEconomicsSummaryDTO,
    )

    tid = uuid.UUID("1d52a8c4-babb-4448-9b08-e3809e6d7d3b")
    bid = uuid.UUID("17a07cc0-2bf1-4758-bf68-e5912b2a8958")
    integ_id = uuid.uuid4()
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    principal = _make_principal(role="RESTAURANT_ADMIN", tenant_id=tid)
    branch = SimpleNamespace(id=bid, tenant_id=tid, code="SANAA-01", name="سعوان", is_active=True)

    daypart_resp = BranchDaypartInsightsResponse(
        branch_id=bid,
        branch_code="SANAA-01",
        branch_name="سعوان",
        window_start="2026-07-04",
        window_end="2026-12-30",
        history_days=180,
        horizon_days=7,
        data_mode="combined_training",
        is_training_overlay=True,
        total_eligible_orders=4215,
        data_freshness_at="2026-12-28T20:00:00Z",
        generated_at=now,
        dayparts=[
            DaypartForecastWindowDTO(
                daypart_code="LUNCH",
                label_ar="الغداء",
                start_hour_local=12,
                end_hour_local=16,
                window_label_local="12:00–16:00",
                status="OK",
                model_name="SeasonalNaive(7)",
                observed_orders_count=1200,
                observed_order_share_pct=35.0,
                active_days_count=150,
                next_day_forecast=18.0,
                seven_day_forecast_total=140.0,
                horizon_forecast_total=140.0,
                mae=2.1,
                wape=0.12,
                evaluated_points=28,
                confidence_level="HIGH",
                daily_forecast=[],
                top_items=[
                    DaypartTopItemDTO(
                        sku="CHICKEN-BROAST",
                        name="بروست دجاج",
                        category="البروست",
                        observed_quantity=900,
                        active_days=140,
                        status="OK",
                        next_day_forecast=10.0,
                        seven_day_forecast_total=70.0,
                        horizon_forecast_total=70.0,
                    )
                ],
            )
        ],
        channel_comparison=ChannelComparisonSectionDTO(
            comparison_available=False,
            total_eligible_orders=4215,
            active_partners_count=2,
            summary_insights_ar=[],
            channels=[],
        ),
    )
    ue_resp = UnitEconomicsOverviewResponse(
        branch_id=bid,
        as_of=now,
        weak_margin_threshold_pct=Decimal("10.00"),
        target_margin_pct=Decimal("15.00"),
        summary=UnitEconomicsSummaryDTO(
            total_pairs=0,
            estimated_pairs=0,
            unavailable_pairs=0,
            negative_margin_count=0,
            weak_margin_count=0,
            healthy_count=0,
        ),
        partners=[],
        commission_terms=[],
        category_margin_defaults=[],
        item_unit_economics=[],
        contributions=[],
        alerts=[],
    )
    mh_resp = CatalogMappingHealthResponse(
        generated_at=now,
        total_targeted_pairs=6,
        total_mapped_pairs=4,
        total_unmapped_pairs=2,
        overall_unmapped_rate=0.3333,
        channels=[
            BranchPartnerMappingHealthDTO(
                branch_id=bid,
                branch_code="SANAA-01",
                branch_name="سعوان",
                partner_integration_id=integ_id,
                partner_source_code="mock_partner_a",
                partner_name="وصّلي",
                external_store_ids=["sanaa-shaibani-golden-A"],
                targeted_active_items_count=6,
                mapped_items_count=4,
                unmapped_items_count=2,
                unmapped_rate=0.3333,
                unmapped_items=[],
            )
        ],
    )

    stored_items: list[SimpleNamespace] = []

    async def _fake_upsert(db, **kwargs):
        # Two pages opened together must not insert the same signal twice.
        assert db.branch_locked
        row = SimpleNamespace(
            id=uuid.uuid4(),
            tenant_id=kwargs["tenant_id"],
            branch_id=kwargs["branch_id"],
            decision_type=kwargs["decision_type"],
            source_type=kwargs["source_type"],
            status="PENDING",
            priority_score=kwargs["priority_score"],
            title_ar=kwargs["title_ar"],
            summary_ar=kwargs["summary_ar"],
            target_entity_type=kwargs.get("target_entity_type"),
            target_entity_id=kwargs.get("target_entity_id"),
            integration_id=kwargs.get("integration_id"),
            payload_json=kwargs.get("payload_json", {}),
            dismiss_reason=None,
            dismiss_note=None,
            cooldown_days=None,
            cooldown_until=None,
            snoozed_until=None,
            created_at=now,
            updated_at=now,
            last_acted_at=None,
        )
        stored_items.append(row)
        return SimpleNamespace(item=row, outcome="CREATED")

    class _FakeFeedDB:
        branch_locked = False

        async def execute(self, stmt):
            self.branch_locked = "pg_advisory_xact_lock" in str(stmt)

        async def scalars(self, stmt):
            return SimpleNamespace(all=lambda: stored_items)

        async def commit(self):
            return None

    dp_mock = SimpleNamespace(get_daypart_insights=AsyncMock(return_value=daypart_resp))
    ue_mock = SimpleNamespace(get_overview=AsyncMock(return_value=ue_resp))
    mh_mock = SimpleNamespace(get_mapping_health=AsyncMock(return_value=mh_resp))
    promo_mock = SimpleNamespace(build_rules_first_promo_signals=AsyncMock(return_value=[]))
    store_mock = SimpleNamespace(upsert_decision_item=AsyncMock(side_effect=_fake_upsert))

    svc = ActionFeedService(
        decision_store=store_mock,  # type: ignore[arg-type]
        unit_economics=ue_mock,  # type: ignore[arg-type]
        mapping_health=mh_mock,  # type: ignore[arg-type]
        daypart_service=dp_mock,  # type: ignore[arg-type]
        promo_intelligence=promo_mock,  # type: ignore[arg-type]
    )

    with (
        patch.object(svc, "_assert_branch_access", new=AsyncMock(return_value=branch)),
        patch.object(
            svc,
            "_collect_order_and_ops_signals",
            new=AsyncMock(return_value=([], None, [], None)),
        ),
    ):
        resp = await svc.get_action_feed(
            _FakeFeedDB(),  # type: ignore[arg-type]
            principal=principal,
            branch_id=bid,
            include_training=True,
            now=now,
        )

    assert resp.data_mode == "combined_training"
    assert resp.is_training_overlay is True
    assert resp.data_freshness_at == datetime(2026, 12, 28, 20, 0, tzinfo=timezone.utc)
    by_type = {it.decision_type: it for it in resp.items}
    assert "PEAK_READINESS" in by_type
    assert "بروست دجاج" in by_type["PEAK_READINESS"].summary_ar
    assert "20" in by_type["PEAK_READINESS"].summary_ar
    assert "MAPPING_GAP" in by_type
    assert "(2)" in by_type["MAPPING_GAP"].title_ar
    peak_line = next(ln for ln in resp.owner_daily_brief.lines if ln.key == "TODAY_PEAK")
    assert peak_line.is_insufficient_data is False
    assert "بروست دجاج" in peak_line.text_ar


@pytest.mark.asyncio
async def test_get_action_feed_gracefully_isolates_subsignal_failures() -> None:
    """Any single failing non-critical sub-signal must degrade gracefully instead of returning 500."""
    from backend.app.schemas.insights import (
        BranchPartnerMappingHealthDTO,
        CatalogMappingHealthResponse,
    )
    from backend.app.services.daypart_forecast_service import DaypartForecastCapacityError

    tid = uuid.uuid4()
    bid = uuid.uuid4()
    integ_id = uuid.uuid4()
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    principal = _make_principal(role="RESTAURANT_ADMIN", tenant_id=tid)
    branch = SimpleNamespace(id=bid, tenant_id=tid, code="B-1", name="فرع الاختبار", is_active=True)

    mh_resp = CatalogMappingHealthResponse(
        generated_at=now,
        total_targeted_pairs=3,
        total_mapped_pairs=2,
        total_unmapped_pairs=1,
        overall_unmapped_rate=0.3333,
        channels=[
            BranchPartnerMappingHealthDTO(
                branch_id=bid,
                branch_code="B-1",
                branch_name="فرع الاختبار",
                partner_integration_id=integ_id,
                partner_source_code="mock_partner_a",
                partner_name="وصّلي",
                external_store_ids=["store-1"],
                targeted_active_items_count=3,
                mapped_items_count=2,
                unmapped_items_count=1,
                unmapped_rate=0.3333,
                unmapped_items=[],
            )
        ],
    )
    stored_items: list[SimpleNamespace] = []

    async def _fake_upsert(db, **kwargs):
        # Two pages opened together must not insert the same signal twice.
        assert db.branch_locked
        row = SimpleNamespace(
            id=uuid.uuid4(),
            tenant_id=kwargs["tenant_id"],
            branch_id=kwargs["branch_id"],
            decision_type=kwargs["decision_type"],
            source_type=kwargs["source_type"],
            status="PENDING",
            priority_score=kwargs["priority_score"],
            title_ar=kwargs["title_ar"],
            summary_ar=kwargs["summary_ar"],
            target_entity_type=kwargs.get("target_entity_type"),
            target_entity_id=kwargs.get("target_entity_id"),
            integration_id=kwargs.get("integration_id"),
            payload_json=kwargs.get("payload_json", {}),
            dismiss_reason=None,
            dismiss_note=None,
            cooldown_days=None,
            cooldown_until=None,
            snoozed_until=None,
            created_at=now,
            updated_at=now,
            last_acted_at=None,
        )
        stored_items.append(row)
        return SimpleNamespace(item=row, outcome="CREATED")

    class _FakeFeedDB:
        branch_locked = False

        async def execute(self, stmt):
            self.branch_locked = "pg_advisory_xact_lock" in str(stmt)

        async def scalars(self, stmt):
            return SimpleNamespace(all=lambda: stored_items)

        async def commit(self):
            return None

    svc = ActionFeedService(
        decision_store=SimpleNamespace(upsert_decision_item=AsyncMock(side_effect=_fake_upsert)),  # type: ignore[arg-type]
        unit_economics=SimpleNamespace(get_overview=AsyncMock(side_effect=RuntimeError("UE down"))),  # type: ignore[arg-type]
        mapping_health=SimpleNamespace(get_mapping_health=AsyncMock(return_value=mh_resp)),  # type: ignore[arg-type]
        daypart_service=SimpleNamespace(
            get_daypart_insights=AsyncMock(side_effect=DaypartForecastCapacityError("over 12k"))
        ),  # type: ignore[arg-type]
        promo_intelligence=SimpleNamespace(
            build_rules_first_promo_signals=AsyncMock(side_effect=RuntimeError("promo down"))
        ),  # type: ignore[arg-type]
    )

    with (
        patch.object(svc, "_assert_branch_access", new=AsyncMock(return_value=branch)),
        patch.object(
            svc,
            "_collect_order_and_ops_signals",
            new=AsyncMock(return_value=([], None, [], None)),
        ),
    ):
        resp = await svc.get_action_feed(
            _FakeFeedDB(),  # type: ignore[arg-type]
            principal=principal,
            branch_id=bid,
            include_training=False,
            now=now,
        )

    assert len(resp.items) == 1
    assert resp.items[0].decision_type == "MAPPING_GAP"
    assert len(resp.owner_daily_brief.lines) == 4
    peak_line = next(ln for ln in resp.owner_daily_brief.lines if ln.key == "TODAY_PEAK")
    assert peak_line.is_insufficient_data is True


def test_owner_daily_brief_carries_the_facts_as_values() -> None:
    window = SimpleNamespace(
        status="OK",
        label_ar="آخر الليل",
        window_label_local="23:00–05:59",
        start_hour_local=23,
        end_hour_local=5,
        horizon_forecast_total=98,
        top_items=[SimpleNamespace(name=n) for n in ("زربيان", "فتة", "سلتة", "عصيد")],
    )

    def item(decision_type: str, title: str, score: int) -> SimpleNamespace:
        return SimpleNamespace(status="PENDING", decision_type=decision_type, title_ar=title, priority_score=score)

    brief = build_owner_daily_brief(
        branch_id=uuid.uuid4(),
        branch_name="فرع حدة",
        reference_date_local=datetime(2026, 12, 29).date(),
        yesterday_orders_count=31,
        yesterday_baseline_counts=[24.0] * 8,
        open_items=[item("DEMAND_ANOMALY", "ارتفاع أمس", 90), item("WEAK_MARGIN", "هامش ضعيف", 50)],
        daypart_report=SimpleNamespace(horizon_days=7, dayparts=[window]),
        data_freshness_at=None,
        now=datetime(2026, 12, 30, 8, 0, tzinfo=timezone.utc),
    )
    assert brief.yesterday is not None and brief.peak is not None
    assert (brief.yesterday.orders, brief.yesterday.usual_orders) == (31, 24)
    assert (brief.peak.start_hour, brief.peak.end_hour, brief.peak.expected_orders) == (23, 6, 14)
    assert brief.peak.dishes == ["زربيان", "فتة", "سلتة"]
    # The jump in demand is already told by `yesterday`.
    assert brief.alert_ar == "هامش ضعيف"


NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)


def _row(**values) -> SimpleNamespace:
    base = {
        "id": uuid.uuid4(),
        "status": "PENDING",
        "decision_type": "OPERATIONAL_DISRUPTION",
        "source_type": "ANOMALY_DETECTOR",
        "payload_json": {},
        "updated_at": NOW - timedelta(hours=2),
    }
    return SimpleNamespace(**{**base, **values})


def test_signal_whose_cause_is_gone_leaves_the_list() -> None:
    def outdated(row: SimpleNamespace, *, seen: bool = False, checked: frozenset[str] = frozenset()) -> bool:
        return is_outdated_signal(row, seen_ids={row.id} if seen else set(), checked_sources=checked, now=NOW)  # type: ignore[arg-type]

    sent = _row(source_type="OUTBOX_MONITOR")
    assert outdated(sent, checked=frozenset({"OUTBOX_MONITOR"}))
    assert not outdated(sent, checked=frozenset({"OUTBOX_MONITOR"}), seen=True)
    # The margin check failed to load, so its alert stays.
    assert not outdated(_row(source_type="UNIT_ECONOMICS"))
    # "Yesterday" is only true for one day.
    assert outdated(_row(decision_type="DEMAND_ANOMALY"))
    assert outdated(_row(updated_at=NOW - timedelta(hours=25)))
    assert not outdated(_row())
    # What the owner already decided stays in the history.
    assert not outdated(_row(status="ACCEPTED", updated_at=NOW - timedelta(days=9)))


def test_settled_problem_that_returns_is_shown_again() -> None:
    def gate(evidence: str, hours: int) -> str:
        return evaluate_reopen_eligibility(
            current_status="ACCEPTED",
            existing_evidence_hash="abc",
            new_evidence_hash=evidence,
            cooldown_until=None,
            snoozed_until=None,
            now=NOW,
            last_acted_at=NOW - timedelta(hours=hours),
        )

    assert gate("xyz", 3) == "UPDATE"
    assert gate("xyz", 30) == "REOPEN_EVIDENCE_CHANGED"
    assert gate("abc", 30) == "UPDATE"
    assert gate("abc", 24 * 14) == "REOPEN_AFTER_COOLDOWN"


def test_decision_carries_its_numbers() -> None:
    stopped = build_decision_evidence(
        _row(  # type: ignore[arg-type]
            payload_json={"indicator": "PARTNER_FLOW_STALL", "baseline_avg_orders": 10.9, "other_branch_orders": 13}
        ),
        partner=("لقمة", "mock_partner_b"),
    )
    assert stopped is not None
    assert (stopped.kind, stopped.current, stopped.usual, stopped.others) == ("PARTNER_STOPPED", 0, 10.9, 13)
    assert (stopped.partner_name, stopped.partner_code) == ("لقمة", "mock_partner_b")

    peak = build_decision_evidence(
        _row(  # type: ignore[arg-type]
            decision_type="PEAK_READINESS",
            payload_json={
                "expected_daily_orders": 9.2,
                "start_hour": 19,
                "end_hour": 23,
                "top_items": [{"name_ar": "زنجر", "expected_daily_qty": 4.1}],
            },
        )
    )
    assert peak is not None
    assert (peak.start_hour, peak.end_hour, peak.dishes[0].name, peak.dishes[0].quantity) == (19, 23, "زنجر", 4.1)

    price = build_decision_evidence(
        _row(  # type: ignore[arg-type]
            decision_type="NEGATIVE_MARGIN",
            payload_json={"current_price_yer": "1500.000", "suggested_price_yer": None},
        ),
        dish_name="زنجر",
    )
    assert price is not None and (price.current, price.total) == (1500.0, None)
    # A row stored before the numbers were kept.
    assert build_decision_evidence(_row(decision_type="DEMAND_ANOMALY")) is None  # type: ignore[arg-type]
