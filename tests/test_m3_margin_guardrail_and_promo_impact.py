"""
Offline Unit, Security, Migration, SQL Compilation & AST Parity Tests for Slice 6 (M3):
`Migration 017` + Margin Guardrail + Partner Capability Matrix + Rules-First v1
+ Frozen Pre-Promo Baseline & Campaign Impact Evaluation (`ORD-IE-REQ-001 v0.3`).
"""

from __future__ import annotations

import ast
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import importlib.util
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
from sqlalchemy import exc as sa_exc, select
from sqlalchemy.dialects import postgresql

from backend.app.adapters.outbound.partner_b_outbound import PartnerBOutboundAdapter
from backend.app.adapters.outbound.registry import OutboundAdapterRegistry
from backend.app.api.deps import get_db, require_tenant_dashboard_user
from backend.app.api.v1 import promo_intelligence as promo_api
from backend.app.models import (
    Branch,
    BranchPartnerMapping,
    CategoryMarginDefault,
    DeliveryPartner,
    Integration,
    ItemUnitEconomics,
    MenuCategory,
    MenuItem,
    MenuItemPartnerPrice,
    Order,
    OrderItem,
    OrderOperationsState,
    PartnerCommissionTerm,
    Promotion,
    PromotionBaselineSnapshot,
    PromotionIntegration,
    PromotionItem,
    SettlementAgreement,
)
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.schemas.promo_intelligence import (
    CONSERVATIVE_BEARER_ASSUMPTION_AR,
    ESTIMATED_UPLIFT_DISCLAIMER_AR,
    FrozenBaselineSnapshotDTO,
    PromoGuardrailPreviewResponse,
    PromotionImpactResponse,
)
from backend.app.services.promo_intelligence_service import (
    PromoIntelligenceService,
    aggregate_guardrail_status,
    compute_margin_guardrail_line,
    compute_seasonal_naive_baseline,
    evaluate_partner_promo_capability,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
MIG_017_PATH = (
    REPO_ROOT
    / "alembic"
    / "versions"
    / "2026_12_30_0002-a3b45f661717_017_promotion_baseline_snapshots.py"
)


def _load_mig_017():
    spec = importlib.util.spec_from_file_location("mig_017", MIG_017_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_principal(role: str = "RESTAURANT_ADMIN", branch_ids: tuple[uuid.UUID, ...] = ()):
    if role == "PLATFORM_SUPER_ADMIN":
        return SimpleNamespace(
            user_id=uuid.uuid4(),
            tenant_id=uuid.uuid4(),
            role="PLATFORM_SUPER_ADMIN",
            email="platform@ordura.example",
            assigned_branch_ids=frozenset(),
        )
    return TenantDashboardPrincipal(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        role=role,
        email="user@ordura.example",
        assigned_branch_ids=frozenset(branch_ids),
    )


def test_migration_017_immutable_rls_grants_search_path_and_downgrade() -> None:
    src = MIG_017_PATH.read_text(encoding="utf-8")
    assert "\r\n" not in src
    mod = _load_mig_017()
    assert mod.revision == "a3b45f661717"
    assert mod.down_revision == "f2a34e551616"

    # Pure additive: zero alterations to existing 001..016 tables
    for forbidden in ("alter_table", "add_column", "drop_column"):
        assert forbidden not in src

    assert "ENABLE ROW LEVEL SECURITY" in src
    assert "FORCE ROW LEVEL SECURITY" in src
    assert "REVOKE ALL ON TABLE public.promotion_baseline_snapshots FROM PUBLIC" in src
    assert "GRANT SELECT, INSERT ON TABLE public.promotion_baseline_snapshots TO ordura_app" in src
    assert "GRANT SELECT, INSERT, UPDATE" not in src
    assert "DELETE ON TABLE" not in src
    assert "is_platform_admin', true) IS DISTINCT FROM 'true'" in src
    assert "SET search_path = pg_catalog, public" in src
    assert "BEFORE UPDATE OR DELETE ON public.promotion_baseline_snapshots" in src
    assert "uq_pbs_tenant_promotion" in src
    assert "Refusing to drop non-empty table promotion_baseline_snapshots" in src
    assert "ordura_migrator" in src


def test_margin_guardrail_three_states_and_conservative_bearer_assumption() -> None:
    # 1. MARGIN_SAFE: price 2000, 10% disc -> 1800, comm 15% of 2000 = 300, cost 1000 -> +500.000
    safe = compute_margin_guardrail_line(
        effective_price_yer=Decimal("2000.000"),
        item_currency="YER",
        discount_type="PERCENTAGE",
        discount_value=Decimal("10"),
        discount_currency="YER",
        item_cost_yer=Decimal("1000.000"),
        item_margin_override_pct=None,
        category_default_margin_pct=None,
        commission_rate=Decimal("0.1500"),
        commission_source="COMMISSION_TERMS",
        calculation_basis="RESTAURANT_SALES_EXCL_DELIVERY",
    )
    assert safe.guardrail_status == "MARGIN_SAFE"
    assert safe.discounted_price_yer == Decimal("1800.000")
    assert safe.allocated_commission_yer == Decimal("300.000")
    assert safe.post_discount_contribution_yer == Decimal("500.000")

    # 2. BLOCKED_NEGATIVE_MARGIN: 40% disc -> 1200, comm 300, cost 1000 -> -100.000
    blocked = compute_margin_guardrail_line(
        effective_price_yer=Decimal("2000.000"),
        item_currency="YER",
        discount_type="PERCENTAGE",
        discount_value=Decimal("40"),
        discount_currency="YER",
        item_cost_yer=Decimal("1000.000"),
        item_margin_override_pct=None,
        category_default_margin_pct=None,
        commission_rate=Decimal("0.1500"),
        commission_source="COMMISSION_TERMS",
        calculation_basis="RESTAURANT_SALES_EXCL_DELIVERY",
    )
    assert blocked.guardrail_status == "BLOCKED_NEGATIVE_MARGIN"
    assert blocked.post_discount_contribution_yer == Decimal("-100.000")

    # 3. REVIEW_REQUIRED_MISSING_DATA: missing cost & commission
    missing = compute_margin_guardrail_line(
        effective_price_yer=Decimal("2000.000"),
        item_currency="YER",
        discount_type="FIXED_AMOUNT",
        discount_value=Decimal("200.000"),
        discount_currency="YER",
        item_cost_yer=None,
        item_margin_override_pct=None,
        category_default_margin_pct=None,
        commission_rate=None,
        commission_source="UNAVAILABLE",
        calculation_basis=None,
    )
    assert missing.guardrail_status == "REVIEW_REQUIRED_MISSING_DATA"
    assert "COST_OR_MARGIN" in missing.missing_inputs
    assert "PARTNER_COMMISSION" in missing.missing_inputs

    # Aggregation precedence: BLOCKED overrides REVIEW and SAFE
    assert aggregate_guardrail_status([safe, missing]) == "REVIEW_REQUIRED_MISSING_DATA"
    assert aggregate_guardrail_status([safe, missing, blocked]) == "BLOCKED_NEGATIVE_MARGIN"
    assert aggregate_guardrail_status([safe]) == "MARGIN_SAFE"


def test_partner_capability_matrix_blocks_unsupported_and_scheduled() -> None:
    iid = uuid.uuid4()
    cap_a_sched = evaluate_partner_promo_capability(
        integration_id=iid,
        source_code="mock_partner_a",
        source_name="وصّلي",
        is_scheduled=True,
    )
    assert cap_a_sched.capability_supported is True
    assert cap_a_sched.promotions_mode == "NATIVE_PROMO_API"

    cap_b_sched = evaluate_partner_promo_capability(
        integration_id=iid,
        source_code="mock_partner_b",
        source_name="لقمة",
        is_scheduled=True,
    )
    assert cap_b_sched.capability_supported is True
    assert cap_b_sched.promotions_mode == "NATIVE_PROMO_API"

    class ManualPrices(PartnerBOutboundAdapter):
        @property
        def capabilities(self):
            return replace(
                super().capabilities, promotions_mode="PRICE_OVERRIDE_FALLBACK", supports_scheduled_promos=False
            )

    manual_registry = OutboundAdapterRegistry()
    manual_registry.register(ManualPrices())
    cap_manual_sched = evaluate_partner_promo_capability(
        integration_id=iid,
        source_code="mock_partner_b",
        source_name="شريك بلا جدولة",
        is_scheduled=True,
        registry=manual_registry,
    )
    assert cap_manual_sched.capability_supported is False

    cap_unknown = evaluate_partner_promo_capability(
        integration_id=iid,
        source_code="unknown_partner_x",
        source_name="شريك غير معروف",
        is_scheduled=False,
    )
    assert cap_unknown.capability_supported is False
    assert cap_unknown.promotions_mode == "UNSUPPORTED"


def test_seasonal_naive_baseline_excludes_campaign_period_and_detects_insufficient_data() -> None:
    start = datetime(2027, 1, 10, 0, 0, tzinfo=timezone.utc)
    end = datetime(2027, 1, 16, 20, 59, tzinfo=timezone.utc)  # 2027-01-16 23:59 Asia/Aden (exact 7 local days)

    # 21 prior days + 1 campaign-period POISON day (1000 orders) that MUST be ignored
    pre_days: dict[date, tuple[int, Decimal, int]] = {}
    for offset in range(1, 22):
        d = date(2027, 1, 10) - timedelta(days=offset)
        pre_days[d] = (5, Decimal("10000.000"), 10)
    pre_days[date(2027, 1, 11)] = (999, Decimal("9999999.000"), 9999)

    exp_o, exp_r, exp_u, daily_pts, prior_ref, conf = compute_seasonal_naive_baseline(
        campaign_starts_at=start,
        campaign_ends_at=end,
        pre_promo_daily_metrics=pre_days,
        data_freshness_at=start - timedelta(hours=2),
    )
    assert conf == "OK"
    assert exp_o == Decimal("35.000")  # 7 days * 5 orders (poison day strictly excluded!)
    assert exp_r == Decimal("70000.000")
    assert exp_u == Decimal("70.000")
    assert len(daily_pts) == 7
    assert prior_ref["observed_prior_days"] == 21

    # Sparse (< 14 days) -> INSUFFICIENT_DATA
    sparse = {date(2027, 1, 9) - timedelta(days=i): (4, Decimal("8000.000"), 8) for i in range(5)}
    _o, _r, _u, _pts, _ref, sparse_conf = compute_seasonal_naive_baseline(
        campaign_starts_at=start,
        campaign_ends_at=end,
        pre_promo_daily_metrics=sparse,
        data_freshness_at=None,
    )
    assert sparse_conf == "INSUFFICIENT_DATA"


@pytest.mark.asyncio
async def test_freeze_baseline_is_idempotent_and_never_recalculates() -> None:
    tid = uuid.uuid4()
    bid = uuid.uuid4()
    pid = uuid.uuid4()
    now = datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc)
    principal = TenantDashboardPrincipal(
        user_id=uuid.uuid4(),
        tenant_id=tid,
        role="RESTAURANT_ADMIN",
        email="owner@ordura.example",
        assigned_branch_ids=frozenset({bid}),
    )
    existing_snap = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tid,
        branch_id=bid,
        promotion_id=pid,
        integration_id=None,
        menu_item_id=None,
        baseline_model="SeasonalNaive(7)",
        campaign_starts_at=now + timedelta(days=1),
        campaign_ends_at=now + timedelta(days=8),
        frozen_at=now - timedelta(hours=1),
        baseline_orders_expected=Decimal("35.000"),
        baseline_revenue_yer_expected=Decimal("70000.000"),
        baseline_units_expected=Decimal("70.000"),
        prior_weeks_reference_json={"observed_prior_days": 21},
        daily_baseline_json=[],
        data_freshness_at=now - timedelta(hours=2),
        confidence_status="OK",
        notes=None,
    )
    db = AsyncMock()
    db.scalar.side_effect = [
        SimpleNamespace(id=bid, tenant_id=tid, is_active=True),
        SimpleNamespace(id=pid, tenant_id=tid, title_ar="عرض", starts_at=now + timedelta(days=1), ends_at=now + timedelta(days=8)),
        existing_snap,
    ]
    svc = PromoIntelligenceService()
    res = await svc.freeze_promotion_baseline(db, principal=principal, promotion_id=pid, branch_id=bid, now=now)
    assert res.already_frozen is True
    assert res.baseline_orders_expected == Decimal("35.000")
    db.add.assert_not_called()
    db.flush.assert_not_called()


def test_http_rbac_validation_and_rules_first_non_causal_contract() -> None:
    bid = uuid.uuid4()
    pid = uuid.uuid4()
    mid = uuid.uuid4()
    iid = uuid.uuid4()
    now = datetime(2026, 12, 30, 9, 0, tzinfo=timezone.utc)

    def _build_app(principal, mock_service):
        app = FastAPI()
        app.include_router(promo_api.router, prefix="/api/v1/promotions")
        db_mock = AsyncMock()
        app.dependency_overrides[require_tenant_dashboard_user] = lambda: principal
        app.dependency_overrides[get_db] = lambda: db_mock
        app.dependency_overrides[promo_api.get_promo_intelligence_service] = lambda: mock_service
        return app

    # CASHIER & PLATFORM_SUPER_ADMIN blocked with 403 + clear_rls_context on all 3 endpoints
    for role in ("CASHIER", "PLATFORM_SUPER_ADMIN"):
        app = _build_app(_make_principal(role=role), AsyncMock())
        client = TestClient(app)
        with patch("backend.app.api.v1.promo_intelligence.clear_rls_context", new_callable=AsyncMock) as clr:
            assert client.post(
                "/api/v1/promotions/guardrail-preview",
                json={
                    "discount_type": "PERCENTAGE",
                    "discount_value": "10",
                    "item_ids": [str(mid)],
                    "integration_ids": [str(iid)],
                },
            ).status_code == 403
            clr.assert_awaited_once()
        with patch("backend.app.api.v1.promo_intelligence.clear_rls_context", new_callable=AsyncMock) as clr:
            assert client.post(
                f"/api/v1/promotions/{pid}/freeze-baseline",
                json={"branch_id": str(bid)},
            ).status_code == 403
            clr.assert_awaited_once()
        with patch("backend.app.api.v1.promo_intelligence.clear_rls_context", new_callable=AsyncMock) as clr:
            assert client.get(f"/api/v1/promotions/{pid}/impact").status_code == 403
            clr.assert_awaited_once()

    # BRANCH_SUPERVISOR blocked from freeze-baseline
    sup_app = _build_app(_make_principal(role="BRANCH_SUPERVISOR", branch_ids=(bid,)), AsyncMock())
    with patch("backend.app.api.v1.promo_intelligence.clear_rls_context", new_callable=AsyncMock) as clr:
        assert TestClient(sup_app).post(
            f"/api/v1/promotions/{pid}/freeze-baseline",
            json={"branch_id": str(bid)},
        ).status_code == 403
        clr.assert_awaited_once()

    # RESTAURANT_ADMIN 200 OK & 422 validation
    svc = AsyncMock()
    svc.preview_guardrail.return_value = PromoGuardrailPreviewResponse(
        guardrail_status="MARGIN_SAFE",
        has_unsupported_partner=False,
        safe_count=1,
        blocked_count=0,
        review_required_count=0,
        partner_capabilities=[],
        items=[],
        evaluated_at=now,
    )
    svc.get_promotion_impact.return_value = PromotionImpactResponse(
        promotion_id=pid,
        promotion_title_ar="عرض الغداء",
        branch_id=bid,
        baseline_status="BASELINE_NOT_FROZEN",
        causal_disclaimer_ar=ESTIMATED_UPLIFT_DISCLAIMER_AR,
        limitations_ar=[ESTIMATED_UPLIFT_DISCLAIMER_AR],
        campaign_starts_at=now,
        campaign_ends_at=now + timedelta(days=7),
        comparison_through_utc=now,
        is_campaign_ongoing=True,
        evaluated_at=now,
    )
    admin_app = _build_app(_make_principal(role="RESTAURANT_ADMIN", branch_ids=(bid,)), svc)
    client = TestClient(admin_app)
    res = client.post(
        "/api/v1/promotions/guardrail-preview",
        json={
            "discount_type": "PERCENTAGE",
            "discount_value": "10",
            "item_ids": [str(mid)],
            "integration_ids": [str(iid)],
        },
    )
    assert res.status_code == 200
    assert res.json()["conservative_assumption_ar"] == CONSERVATIVE_BEARER_ASSUMPTION_AR
    assert res.json()["requires_human_approval"] is True

    # Invalid percentage > 100 and naive datetime -> 422
    assert client.post(
        "/api/v1/promotions/guardrail-preview",
        json={
            "discount_type": "PERCENTAGE",
            "discount_value": "120",
            "item_ids": [str(mid)],
            "integration_ids": [str(iid)],
        },
    ).status_code == 422
    assert client.post(
        "/api/v1/promotions/guardrail-preview",
        json={
            "discount_type": "PERCENTAGE",
            "discount_value": "10",
            "item_ids": [str(mid)],
            "integration_ids": [str(iid)],
            "starts_at": "2027-01-01T10:00:00",
        },
    ).status_code == 422

    imp = client.get(f"/api/v1/promotions/{pid}/impact")
    assert imp.status_code == 200
    assert "زيادة مقدرة وليست أثرًا سببيًا مؤكدًا" in imp.json()["causal_disclaimer_ar"]


def test_rules_first_promo_signals_exclude_blocked_negative_margin_and_never_claim_ml() -> None:
    svc_src = (REPO_ROOT / "backend/app/services/promo_intelligence_service.py").read_text(encoding="utf-8")
    assert "BLOCKED_NEGATIVE_MARGIN" in svc_src
    assert "RULES_FIRST_V1" in svc_src
    assert '"is_ml": False' in svc_src
    assert "تتطلب موافقة قبل النشر" in svc_src
    assert "generate_promo_recommendations" in svc_src


def test_postgresql_compile_zero_sa_deprecation_and_ast_orm_parity() -> None:
    tid = uuid.uuid4()
    bid = uuid.uuid4()
    pid = uuid.uuid4()
    dialect = postgresql.dialect()
    statements = [
        select(PromotionBaselineSnapshot).where(
            PromotionBaselineSnapshot.tenant_id == tid,
            PromotionBaselineSnapshot.promotion_id == pid,
        ),
        select(Promotion).where(Promotion.tenant_id == tid, Promotion.id == pid),
        select(PromotionItem.menu_item_id).where(PromotionItem.tenant_id == tid, PromotionItem.promotion_id == pid),
        select(PromotionIntegration.integration_id).where(
            PromotionIntegration.tenant_id == tid, PromotionIntegration.promotion_id == pid
        ),
        select(ItemUnitEconomics).where(ItemUnitEconomics.tenant_id == tid),
        select(CategoryMarginDefault).where(CategoryMarginDefault.tenant_id == tid),
        select(PartnerCommissionTerm).where(PartnerCommissionTerm.tenant_id == tid),
        select(SettlementAgreement).where(SettlementAgreement.tenant_id == tid, SettlementAgreement.enabled.is_(True)),
        select(Order.id, Order.placed_at, Order.subtotal_amount, Order.total_amount, Order.delivery_fee)
        .join(
            OrderOperationsState,
            (OrderOperationsState.tenant_id == Order.tenant_id)
            & (OrderOperationsState.order_id == Order.id),
        )
        .where(
            Order.tenant_id == tid,
            Order.branch_id == bid,
            OrderOperationsState.operational_status == "HANDED_TO_COURIER",
        ),
        select(OrderItem.order_id, OrderItem.quantity, OrderItem.line_total).where(OrderItem.tenant_id == tid),
    ]
    with warnings.catch_warnings():
        warnings.simplefilter("error", sa_exc.SADeprecationWarning)
        for stmt in statements:
            assert stmt.compile(dialect=dialect).string

    model_map = {
        "Branch": Branch,
        "BranchPartnerMapping": BranchPartnerMapping,
        "CategoryMarginDefault": CategoryMarginDefault,
        "DeliveryPartner": DeliveryPartner,
        "Integration": Integration,
        "ItemUnitEconomics": ItemUnitEconomics,
        "MenuCategory": MenuCategory,
        "MenuItem": MenuItem,
        "MenuItemPartnerPrice": MenuItemPartnerPrice,
        "Order": Order,
        "OrderItem": OrderItem,
        "OrderOperationsState": OrderOperationsState,
        "PartnerCommissionTerm": PartnerCommissionTerm,
        "Promotion": Promotion,
        "PromotionBaselineSnapshot": PromotionBaselineSnapshot,
        "PromotionIntegration": PromotionIntegration,
        "PromotionItem": PromotionItem,
        "SettlementAgreement": SettlementAgreement,
    }
    tree = ast.parse((REPO_ROOT / "backend/app/services/promo_intelligence_service.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            cls = model_map.get(node.value.id)
            if cls is not None:
                assert hasattr(cls, node.attr), f"Missing ORM attr {node.value.id}.{node.attr}"
