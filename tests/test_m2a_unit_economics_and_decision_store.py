"""
Offline Unit, Security, Migration & SQL Compilation Tests for Slice 4 (M2a):
`Migration 016` + Unit Economics & Margin Protection + Decision Store & Cooldown.

Covers:
1. Migration 016 structural, RLS (`is_platform_admin IS DISTINCT FROM 'true'`), least-privilege
   `GRANT`, `append-only` trigger pinned with `SET search_path = pg_catalog, public`, fail-closed
   `downgrade()`, and pure-additive guarantee (ZERO edits to existing tables 001..015).
2. `unit_economics_service.py`: pure `Decimal` math (`0.001`), cost precedence
   (`ITEM_COST -> ITEM_MARGIN_OVERRIDE -> CATEGORY_DEFAULT_MARGIN -> UNAVAILABLE`),
   commission precedence (`partner_commission_terms -> settlement_agreements / 100 -> UNAVAILABLE`),
   `delivery_fee` exclusion, `NEGATIVE_MARGIN`/`WEAK_MARGIN` alerts & read-only `Price Override`
   suggestions (zero mutation).
3. `decision_store_service.py`: mandatory `dismiss_reason`, `cooldown_days` `14..30`,
   suppression during cooldown with unchanged `evidence_hash`, reopening on material evidence
   change or expired cooldown, and append-only `decision_audit_events`.
4. FastAPI HTTP RBAC & validation: `403` for `CASHIER` & `PLATFORM_SUPER_ADMIN` (+ `clear_rls_context`),
   `403` for `BRANCH_SUPERVISOR` writes, `422` for naive timestamps / invalid bounds, exact
   Decimal-string JSON serialization for `RESTAURANT_ADMIN`.
5. PostgreSQL dialect SQL compilation with `SADeprecationWarning=error` -> 0 warnings, plus AST
   verification of SQLAlchemy ORM column references.
"""

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import uuid
import warnings

os.environ.setdefault("ENVIRONMENT", "testing")

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import exc as sa_exc, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from backend.app.api.deps import get_db, require_tenant_dashboard_user
from backend.app.api.v1 import unit_economics as ue_api
from backend.app.models import (
    Base,
    Branch,
    BranchPartnerMapping,
    CategoryMarginDefault,
    DecisionAuditEvent,
    DecisionItem,
    DeliveryPartner,
    Integration,
    ItemUnitEconomics,
    MenuCategory,
    MenuItem,
    MenuItemPartnerPrice,
    PartnerCommissionTerm,
    SettlementAgreement,
)
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.schemas.unit_economics import (
    CategoryMarginDefaultDTO,
    ItemPartnerContributionDTO,
    ItemUnitEconomicsDTO,
    PartnerCommissionTermDTO,
    UnitEconomicsOverviewResponse,
    UnitEconomicsPartnerSummaryDTO,
    UnitEconomicsSummaryDTO,
)
from backend.app.services.decision_store_service import (
    DecisionStoreService,
    DecisionValidationError,
    evaluate_reopen_eligibility,
)
from backend.app.services.unit_economics_service import (
    UnitEconomicsService,
    compute_item_partner_contribution,
    resolve_partner_commission,
    resolve_unit_cost,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
MIG_016_PATH = (
    REPO_ROOT
    / "alembic"
    / "versions"
    / "2026_12_30_0001-f2a34e551616_016_unit_economics_and_decision_store.py"
)
NEW_TABLES = (
    "partner_commission_terms",
    "category_margin_defaults",
    "item_unit_economics",
    "decision_items",
    "decision_audit_events",
)


def _load_mig_016_module():
    spec = importlib.util.spec_from_file_location("mig_016", MIG_016_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_016_rls_grants_search_path_downgrade_and_pure_additive() -> None:
    src = MIG_016_PATH.read_text(encoding="utf-8")
    assert "\r\n" not in src
    mod = _load_mig_016_module()
    assert mod.revision == "f2a34e551616"
    assert mod.down_revision == "e1f23d441515"

    # Pure additive: zero alterations to existing tables in 001..015
    for forbidden in ("alter_table", "add_column", "drop_column", "op.drop_table(\"menu_items\")"):
        assert forbidden not in src

    # All 5 tables registered in ORM metadata with tenant_id composite FKs
    for tbl_name in NEW_TABLES:
        assert tbl_name in Base.metadata.tables
        tbl = Base.metadata.tables[tbl_name]
        assert "tenant_id" in tbl.c
        assert any(
            fk.constraint is not None and "tenant_id" in [col.name for col in fk.constraint.columns]
            for fk in tbl.foreign_keys
        )

    # Strict Migration 010 RLS + GRANT + Migration 015 search_path + fail-closed downgrade
    assert "ENABLE ROW LEVEL SECURITY" in src
    assert "FORCE ROW LEVEL SECURITY" in src
    assert "REVOKE ALL ON TABLE public.{tbl} FROM PUBLIC" in src
    assert "pg_catalog.current_setting('ordura.is_platform_admin', true) IS DISTINCT FROM 'true'" in src
    assert '("partner_commission_terms", "SELECT, INSERT, UPDATE")' in src
    assert '("category_margin_defaults", "SELECT, INSERT, UPDATE")' in src
    assert '("item_unit_economics", "SELECT, INSERT, UPDATE")' in src
    assert '("decision_items", "SELECT, INSERT, UPDATE")' in src
    assert '("decision_audit_events", "SELECT, INSERT")' in src
    assert "GRANT SELECT, INSERT, UPDATE, DELETE" not in src
    assert "SET search_path = pg_catalog, public" in src
    assert "BEFORE UPDATE OR DELETE ON public.decision_audit_events" in src
    assert "current_user <> 'ordura_migrator'" in src
    assert "ordura.migration_downgrade_inspect" in src
    assert "FAIL-CLOSED 016 DOWNGRADE" in src

    # Compile CREATE TABLE DDL for all 5 tables on PostgreSQL dialect with 0 SADeprecationWarning
    dialect = postgresql.dialect()
    with warnings.catch_warnings():
        warnings.simplefilter("error", sa_exc.SADeprecationWarning)
        for tbl_name in NEW_TABLES:
            ddl = str(CreateTable(Base.metadata.tables[tbl_name]).compile(dialect=dialect))
            assert f"CREATE TABLE {tbl_name}" in ddl


def test_unit_cost_and_commission_precedence_with_decimal_safety() -> None:
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    price = Decimal("2000.000")

    # Cost precedence: ITEM_COST > ITEM_MARGIN_OVERRIDE > CATEGORY_DEFAULT_MARGIN > UNAVAILABLE
    c1 = resolve_unit_cost(
        eligible_item_price_yer=price,
        item_cost_yer=Decimal("1100.000"),
        item_margin_override_pct=Decimal("50.00"),
        category_default_margin_pct=Decimal("60.00"),
    )
    assert c1.cost_source == "ITEM_COST" and c1.estimated_cost_yer == Decimal("1100.000")

    c2 = resolve_unit_cost(
        eligible_item_price_yer=price,
        item_cost_yer=None,
        item_margin_override_pct=Decimal("40.00"),
        category_default_margin_pct=Decimal("60.00"),
    )
    assert c2.cost_source == "ITEM_MARGIN_OVERRIDE" and c2.estimated_cost_yer == Decimal("1200.000")

    c3 = resolve_unit_cost(
        eligible_item_price_yer=price,
        item_cost_yer=None,
        item_margin_override_pct=None,
        category_default_margin_pct=Decimal("35.00"),
    )
    assert c3.cost_source == "CATEGORY_DEFAULT_MARGIN" and c3.estimated_cost_yer == Decimal("1300.000")

    c4 = resolve_unit_cost(
        eligible_item_price_yer=price,
        item_cost_yer=None,
        item_margin_override_pct=None,
        category_default_margin_pct=None,
    )
    assert c4.cost_source == "UNAVAILABLE" and c4.estimated_cost_yer is None

    # Commission precedence: effective partner_commission_terms > settlement_agreements (/100) > UNAVAILABLE
    tid, iid = uuid.uuid4(), uuid.uuid4()
    expired_term = PartnerCommissionTerm(
        id=uuid.uuid4(),
        tenant_id=tid,
        integration_id=iid,
        commission_rate=Decimal("0.2000"),
        calculation_basis="RESTAURANT_SALES_EXCL_DELIVERY",
        effective_from=now - timedelta(days=60),
        effective_to=now - timedelta(days=10),
        created_at=now - timedelta(days=60),
        updated_at=now - timedelta(days=60),
    )
    active_term = PartnerCommissionTerm(
        id=uuid.uuid4(),
        tenant_id=tid,
        integration_id=iid,
        commission_rate=Decimal("0.1850"),
        calculation_basis="NET_AFTER_MERCHANT_DISCOUNT",
        effective_from=now - timedelta(days=5),
        effective_to=None,
        created_at=now - timedelta(days=5),
        updated_at=now - timedelta(days=5),
    )
    future_term = PartnerCommissionTerm(
        id=uuid.uuid4(),
        tenant_id=tid,
        integration_id=iid,
        commission_rate=Decimal("0.2500"),
        calculation_basis="RESTAURANT_SALES_EXCL_DELIVERY",
        effective_from=now + timedelta(days=5),
        effective_to=None,
        created_at=now,
        updated_at=now,
    )
    agreement = SettlementAgreement(
        tenant_id=tid,
        integration_id=iid,
        editor_id=uuid.uuid4(),
        rate=Decimal("15.00"),
        day=31,
        enabled=True,
        version=1,
        period_start=now - timedelta(days=15),
        period_end=now + timedelta(days=15),
    )

    rc_term = resolve_partner_commission(
        terms=[expired_term, active_term, future_term], agreement=agreement, as_of=now
    )
    assert rc_term.commission_source == "COMMISSION_TERMS"
    assert rc_term.commission_rate == Decimal("0.1850")
    assert rc_term.calculation_basis == "NET_AFTER_MERCHANT_DISCOUNT"

    rc_fallback = resolve_partner_commission(
        terms=[expired_term, future_term], agreement=agreement, as_of=now
    )
    assert rc_fallback.commission_source == "SETTLEMENT_AGREEMENT_FALLBACK"
    assert rc_fallback.commission_rate == Decimal("0.1500")
    assert rc_fallback.calculation_basis == "RESTAURANT_SALES_EXCL_DELIVERY"

    agreement.enabled = False
    rc_none = resolve_partner_commission(terms=[], agreement=agreement, as_of=now)
    assert rc_none.commission_source == "UNAVAILABLE" and rc_none.commission_rate is None


def test_contribution_alerts_and_price_override_suggestions() -> None:
    mid, iid = uuid.uuid4(), uuid.uuid4()

    # Negative margin with direct ITEM_COST -> exact target suggested price
    neg = compute_item_partner_contribution(
        menu_item_id=mid,
        internal_sku="SKU-NEG",
        canonical_name_ar="برجر فاخر",
        category_id=None,
        category_name_ar=None,
        integration_id=iid,
        source_code="mock_partner_a",
        source_name="وصّلي",
        currency="YER",
        eligible_item_price_yer=Decimal("1000.000"),
        price_source="PARTNER_OVERRIDE",
        resolved_cost=resolve_unit_cost(
            eligible_item_price_yer=Decimal("1000.000"),
            item_cost_yer=Decimal("900.000"),
            item_margin_override_pct=None,
            category_default_margin_pct=None,
        ),
        resolved_commission=resolve_partner_commission(
            terms=[
                PartnerCommissionTerm(
                    id=uuid.uuid4(),
                    tenant_id=uuid.uuid4(),
                    integration_id=iid,
                    commission_rate=Decimal("0.1500"),
                    calculation_basis="RESTAURANT_SALES_EXCL_DELIVERY",
                    effective_from=datetime(2026, 1, 1, tzinfo=timezone.utc),
                    effective_to=None,
                    created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                    updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                )
            ],
            agreement=None,
            as_of=datetime(2026, 12, 30, tzinfo=timezone.utc),
        ),
    )
    assert neg.estimation_status == "ESTIMATED"
    assert neg.allocated_partner_commission_yer == Decimal("150.000")
    assert neg.estimated_contribution_yer == Decimal("-50.000")
    assert neg.alert_level == "NEGATIVE_MARGIN"
    assert "excl. delivery_fee" in neg.formula_summary
    assert neg.price_override_suggestion is not None
    # 900 / (1 - 0.15 - 0.15) = 900 / 0.70 = 1285.714
    assert neg.price_override_suggestion.suggested_price_yer == Decimal("1285.714")

    # Weak margin (<10%) with NET_AFTER_MERCHANT_DISCOUNT
    weak = compute_item_partner_contribution(
        menu_item_id=mid,
        internal_sku="SKU-WEAK",
        canonical_name_ar="مندي دجاج",
        category_id=None,
        category_name_ar=None,
        integration_id=iid,
        source_code="mock_partner_b",
        source_name="لقمة",
        currency="YER",
        eligible_item_price_yer=Decimal("2000.000"),
        price_source="BASE_PRICE",
        merchant_discount_share_yer=Decimal("200.000"),
        resolved_cost=resolve_unit_cost(
            eligible_item_price_yer=Decimal("2000.000"),
            item_cost_yer=Decimal("1350.000"),
            item_margin_override_pct=None,
            category_default_margin_pct=None,
        ),
        resolved_commission=resolve_partner_commission(
            terms=[
                PartnerCommissionTerm(
                    id=uuid.uuid4(),
                    tenant_id=uuid.uuid4(),
                    integration_id=iid,
                    commission_rate=Decimal("0.2000"),
                    calculation_basis="NET_AFTER_MERCHANT_DISCOUNT",
                    effective_from=datetime(2026, 1, 1, tzinfo=timezone.utc),
                    effective_to=None,
                    created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                    updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                )
            ],
            agreement=None,
            as_of=datetime(2026, 12, 30, tzinfo=timezone.utc),
        ),
    )
    # commission base = 2000 - 200 = 1800 -> comm = 360 -> contrib = 2000 - 200 - 360 - 1350 = 90 (4.50%)
    assert weak.allocated_partner_commission_yer == Decimal("360.000")
    assert weak.estimated_contribution_yer == Decimal("90.000")
    assert weak.net_margin_pct == Decimal("4.50")
    assert weak.alert_level == "WEAK_MARGIN"
    assert weak.price_override_suggestion is not None

    # Percentage-based cost weak margin MUST NOT fabricate a suggested price
    pct_weak = compute_item_partner_contribution(
        menu_item_id=mid,
        internal_sku="SKU-PCT",
        canonical_name_ar="عصير طازج",
        category_id=None,
        category_name_ar=None,
        integration_id=iid,
        source_code="mock_partner_a",
        source_name="وصّلي",
        currency="YER",
        eligible_item_price_yer=Decimal("1000.000"),
        price_source="BASE_PRICE",
        resolved_cost=resolve_unit_cost(
            eligible_item_price_yer=Decimal("1000.000"),
            item_cost_yer=None,
            item_margin_override_pct=None,
            category_default_margin_pct=Decimal("20.00"),
        ),
        resolved_commission=resolve_partner_commission(
            terms=[
                PartnerCommissionTerm(
                    id=uuid.uuid4(),
                    tenant_id=uuid.uuid4(),
                    integration_id=iid,
                    commission_rate=Decimal("0.1500"),
                    calculation_basis="RESTAURANT_SALES_EXCL_DELIVERY",
                    effective_from=datetime(2026, 1, 1, tzinfo=timezone.utc),
                    effective_to=None,
                    created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                    updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                )
            ],
            agreement=None,
            as_of=datetime(2026, 12, 30, tzinfo=timezone.utc),
        ),
    )
    assert pct_weak.alert_level == "WEAK_MARGIN"
    assert pct_weak.price_override_suggestion is not None
    assert pct_weak.price_override_suggestion.suggested_price_yer is None

    # Missing inputs -> UNAVAILABLE (never fabricated)
    unavail = compute_item_partner_contribution(
        menu_item_id=mid,
        internal_sku="SKU-MISS",
        canonical_name_ar="صنف جديد",
        category_id=None,
        category_name_ar=None,
        integration_id=iid,
        source_code="mock_partner_a",
        source_name="وصّلي",
        currency="YER",
        eligible_item_price_yer=Decimal("1500.000"),
        price_source="BASE_PRICE",
        resolved_cost=resolve_unit_cost(
            eligible_item_price_yer=Decimal("1500.000"),
            item_cost_yer=None,
            item_margin_override_pct=None,
            category_default_margin_pct=None,
        ),
        resolved_commission=resolve_partner_commission(
            terms=[], agreement=None, as_of=datetime(2026, 12, 30, tzinfo=timezone.utc)
        ),
    )
    assert unavail.estimation_status == "UNAVAILABLE"
    assert unavail.estimated_contribution_yer is None
    assert set(unavail.missing_inputs) == {"COST_OR_MARGIN", "PARTNER_COMMISSION"}


@pytest.mark.asyncio
async def test_decision_store_cooldown_and_audit_trail() -> None:
    svc = DecisionStoreService()
    tid, bid, uid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    t0 = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)

    # Pure cooldown gate tests
    assert (
        evaluate_reopen_eligibility(
            current_status="DISMISSED",
            existing_evidence_hash="abc",
            new_evidence_hash="abc",
            cooldown_until=t0 + timedelta(days=10),
            snoozed_until=None,
            now=t0,
        )
        == "SUPPRESS_COOLDOWN"
    )
    assert (
        evaluate_reopen_eligibility(
            current_status="DISMISSED",
            existing_evidence_hash="abc",
            new_evidence_hash="xyz",
            cooldown_until=t0 + timedelta(days=10),
            snoozed_until=None,
            now=t0,
        )
        == "REOPEN_EVIDENCE_CHANGED"
    )
    assert (
        evaluate_reopen_eligibility(
            current_status="DISMISSED",
            existing_evidence_hash="abc",
            new_evidence_hash="abc",
            cooldown_until=t0 - timedelta(seconds=1),
            snoozed_until=None,
            now=t0,
        )
        == "REOPEN_AFTER_COOLDOWN"
    )

    class _FakeDb:
        def __init__(self) -> None:
            self.items: list[DecisionItem] = []
            self.audits: list[DecisionAuditEvent] = []

        def add(self, obj) -> None:
            if isinstance(obj, DecisionItem):
                if getattr(obj, "id", None) is None:
                    obj.id = uuid.uuid4()
                self.items.append(obj)
            elif isinstance(obj, DecisionAuditEvent):
                if getattr(obj, "id", None) is None:
                    obj.id = uuid.uuid4()
                self.audits.append(obj)

        async def flush(self) -> None:
            return None

        async def scalar(self, _stmt):
            return self.items[0] if self.items else None

    db = _FakeDb()

    # 1. Create
    created = await svc.upsert_decision_item(
        db,  # type: ignore[arg-type]
        tenant_id=tid,
        branch_id=bid,
        decision_type="WEAK_MARGIN",
        fingerprint_key="item-1:partner-a:weak-margin",
        evidence_hash="hash-v1",
        priority_score=Decimal("82.50"),
        title_ar="هامش ضعيف",
        summary_ar="ملخص أولي",
        source_type="UNIT_ECONOMICS",
        actor_user_id=uid,
        now=t0,
    )
    assert created.outcome == "CREATED"
    assert len(db.audits) == 1 and db.audits[0].action == "CREATED"

    # 2. Dismiss validation: reason required & cooldown strictly 14..30
    with pytest.raises(DecisionValidationError):
        await svc.act_on_decision(
            db,  # type: ignore[arg-type]
            tenant_id=tid,
            decision_item_id=created.item.id,
            actor_user_id=uid,
            to_status="DISMISSED",
            dismiss_reason=None,
            now=t0,
        )
    with pytest.raises(DecisionValidationError):
        await svc.act_on_decision(
            db,  # type: ignore[arg-type]
            tenant_id=tid,
            decision_item_id=created.item.id,
            actor_user_id=uid,
            to_status="DISMISSED",
            dismiss_reason="WEAK_MARGIN",
            cooldown_days=13,
            now=t0,
        )
    with pytest.raises(DecisionValidationError):
        await svc.act_on_decision(
            db,  # type: ignore[arg-type]
            tenant_id=tid,
            decision_item_id=created.item.id,
            actor_user_id=uid,
            to_status="DISMISSED",
            dismiss_reason="WEAK_MARGIN",
            cooldown_days=31,
            now=t0,
        )

    # 3. Valid dismissal with cooldown_days=20
    dismissed, audit = await svc.act_on_decision(
        db,  # type: ignore[arg-type]
        tenant_id=tid,
        decision_item_id=created.item.id,
        actor_user_id=uid,
        to_status="DISMISSED",
        dismiss_reason="WEAK_MARGIN",
        note="بانتظار مراجعة السعر",
        cooldown_days=20,
        now=t0,
    )
    assert dismissed.status == "DISMISSED"
    assert dismissed.cooldown_days == 20
    assert dismissed.cooldown_until == t0 + timedelta(days=20)
    assert audit.action == "STATUS_DISMISSED"

    # 4. Same evidence hash during cooldown -> SUPPRESSED_COOLDOWN
    suppressed = await svc.upsert_decision_item(
        db,  # type: ignore[arg-type]
        tenant_id=tid,
        branch_id=bid,
        decision_type="WEAK_MARGIN",
        fingerprint_key="item-1:partner-a:weak-margin",
        evidence_hash="hash-v1",
        priority_score=Decimal("82.50"),
        title_ar="هامش ضعيف",
        summary_ar="ملخص أولي",
        source_type="UNIT_ECONOMICS",
        actor_user_id=uid,
        now=t0 + timedelta(days=5),
    )
    assert suppressed.outcome == "SUPPRESSED_COOLDOWN"
    assert suppressed.item.status == "DISMISSED"
    assert len(db.audits) == 2

    # 5. Materially changed evidence hash during cooldown -> REOPENED
    reopened = await svc.upsert_decision_item(
        db,  # type: ignore[arg-type]
        tenant_id=tid,
        branch_id=bid,
        decision_type="WEAK_MARGIN",
        fingerprint_key="item-1:partner-a:weak-margin",
        evidence_hash="hash-v2-material",
        priority_score=Decimal("95.00"),
        title_ar="هامش سالب متفاقم",
        summary_ar="تفاقم العجز",
        source_type="UNIT_ECONOMICS",
        actor_user_id=uid,
        now=t0 + timedelta(days=6),
    )
    assert reopened.outcome == "REOPENED"
    assert reopened.item.status == "PENDING"
    assert reopened.item.cooldown_until is None
    assert db.audits[-1].action == "REOPEN_EVIDENCE_CHANGED"


def test_http_unit_economics_rbac_serialization_and_validation() -> None:
    tid, uid, mid, cid, iid = (uuid.uuid4() for _ in range(5))
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)

    # Confirm TenantDashboardPrincipal itself forbids PLATFORM_SUPER_ADMIN
    with pytest.raises(ValueError):
        TenantDashboardPrincipal(
            user_id=uid,
            tenant_id=tid,
            role="PLATFORM_SUPER_ADMIN",  # type: ignore[arg-type]
            email="platform@ordura.example",
            assigned_branch_ids=frozenset(),
        )

    sample_overview = UnitEconomicsOverviewResponse(
        branch_id=None,
        as_of=now,
        weak_margin_threshold_pct=Decimal("10.00"),
        target_margin_pct=Decimal("15.00"),
        summary=UnitEconomicsSummaryDTO(
            total_pairs=1,
            estimated_pairs=1,
            unavailable_pairs=0,
            negative_margin_count=0,
            weak_margin_count=0,
            healthy_count=1,
        ),
        partners=[
            UnitEconomicsPartnerSummaryDTO(
                integration_id=iid,
                source_code="mock_partner_a",
                source_name="وصّلي",
                effective_commission_rate=Decimal("0.1500"),
                effective_commission_rate_pct=Decimal("15.00"),
                commission_source="COMMISSION_TERMS",
                calculation_basis="RESTAURANT_SALES_EXCL_DELIVERY",
            )
        ],
        commission_terms=[],
        category_margin_defaults=[],
        item_unit_economics=[],
        contributions=[
            ItemPartnerContributionDTO(
                menu_item_id=mid,
                internal_sku="SKU-1",
                canonical_name_ar="مندي",
                integration_id=iid,
                source_code="mock_partner_a",
                source_name="وصّلي",
                currency="YER",
                eligible_item_price_yer=Decimal("3000.000"),
                price_source="BASE_PRICE",
                merchant_discount_share_yer=Decimal("0.000"),
                estimated_cost_yer=Decimal("1500.000"),
                cost_source="ITEM_COST",
                commission_rate=Decimal("0.1500"),
                commission_rate_pct=Decimal("15.00"),
                commission_source="COMMISSION_TERMS",
                calculation_basis="RESTAURANT_SALES_EXCL_DELIVERY",
                allocated_partner_commission_yer=Decimal("450.000"),
                estimated_contribution_yer=Decimal("1050.000"),
                net_margin_pct=Decimal("35.00"),
                estimation_status="ESTIMATED",
                missing_inputs=[],
                alert_level="HEALTHY",
                formula_summary="3000.000 - 0.000 - 450.000 - 1500.000 = 1050.000 YER (excl. delivery_fee)",
                price_override_suggestion=None,
            )
        ],
        alerts=[],
    )

    fake_service = SimpleNamespace(
        get_overview=AsyncMock(return_value=sample_overview),
        upsert_item_unit_economics=AsyncMock(
            return_value=ItemUnitEconomicsDTO(
                id=uuid.uuid4(),
                menu_item_id=mid,
                internal_sku="SKU-1",
                canonical_name_ar="مندي",
                estimated_cost_yer=Decimal("1500.000"),
                margin_override_pct=None,
                updated_at=now,
            )
        ),
        upsert_category_margin_default=AsyncMock(
            return_value=CategoryMarginDefaultDTO(
                id=uuid.uuid4(),
                category_id=cid,
                category_name_ar="الوجبات الرئيسية",
                default_margin_pct=Decimal("45.00"),
                updated_at=now,
            )
        ),
        create_commission_term=AsyncMock(
            return_value=PartnerCommissionTermDTO(
                id=uuid.uuid4(),
                integration_id=iid,
                source_code="mock_partner_a",
                source_name="وصّلي",
                commission_rate=Decimal("0.1500"),
                commission_rate_pct=Decimal("15.00"),
                calculation_basis="RESTAURANT_SALES_EXCL_DELIVERY",
                effective_from=now,
                effective_to=None,
                created_at=now,
                updated_at=now,
            )
        ),
    )

    def _build_client(principal_obj) -> TestClient:
        app = FastAPI()
        app.include_router(ue_api.router, prefix="/api/v1/unit-economics")

        async def _fake_db():
            db = AsyncMock()
            db.commit = AsyncMock()
            db.rollback = AsyncMock()
            yield db

        app.dependency_overrides[get_db] = _fake_db
        app.dependency_overrides[require_tenant_dashboard_user] = lambda: principal_obj
        app.dependency_overrides[ue_api.get_unit_economics_service] = lambda: fake_service
        return TestClient(app)

    with patch("backend.app.api.v1.unit_economics.clear_rls_context", new=AsyncMock()) as mock_clr, patch(
        "backend.app.api.v1.unit_economics.log_security_event", new=AsyncMock()
    ):
        # 1. CASHIER -> 403 on ALL 4 endpoints + clear_rls_context
        cashier = TenantDashboardPrincipal(
            user_id=uid, tenant_id=tid, role="CASHIER", email="c@o.test", assigned_branch_ids=frozenset()
        )
        cc = _build_client(cashier)
        assert cc.get("/api/v1/unit-economics/overview").status_code == 403
        assert cc.put(f"/api/v1/unit-economics/items/{mid}", json={"estimated_cost_yer": "100.000"}).status_code == 403
        assert cc.put(f"/api/v1/unit-economics/categories/{cid}", json={"default_margin_pct": "40.00"}).status_code == 403
        assert cc.post(
            "/api/v1/unit-economics/commission-terms",
            json={
                "integration_id": str(iid),
                "commission_rate": "0.1500",
                "effective_from": now.isoformat(),
            },
        ).status_code == 403
        assert mock_clr.await_count == 4

        # 2. PLATFORM_SUPER_ADMIN -> 403 on ALL 4 endpoints + clear_rls_context
        mock_clr.reset_mock()
        plat = SimpleNamespace(
            user_id=uid, tenant_id=None, role="PLATFORM_SUPER_ADMIN", email="p@o.test", assigned_branch_ids=frozenset()
        )
        pc = _build_client(plat)
        assert pc.get("/api/v1/unit-economics/overview").status_code == 403
        assert pc.put(f"/api/v1/unit-economics/items/{mid}", json={"estimated_cost_yer": "100.000"}).status_code == 403
        assert pc.put(f"/api/v1/unit-economics/categories/{cid}", json={"default_margin_pct": "40.00"}).status_code == 403
        assert pc.post(
            "/api/v1/unit-economics/commission-terms",
            json={
                "integration_id": str(iid),
                "commission_rate": "0.1500",
                "effective_from": now.isoformat(),
            },
        ).status_code == 403
        assert mock_clr.await_count == 4

        # 3. BRANCH_SUPERVISOR -> 200 read, 403 all writes
        sup = TenantDashboardPrincipal(
            user_id=uid,
            tenant_id=tid,
            role="BRANCH_SUPERVISOR",
            email="s@o.test",
            assigned_branch_ids=frozenset(),
        )
        sc = _build_client(sup)
        assert sc.get("/api/v1/unit-economics/overview").status_code == 200
        assert sc.put(f"/api/v1/unit-economics/items/{mid}", json={"estimated_cost_yer": "100.000"}).status_code == 403
        assert sc.put(f"/api/v1/unit-economics/categories/{cid}", json={"default_margin_pct": "40.00"}).status_code == 403
        assert sc.post(
            "/api/v1/unit-economics/commission-terms",
            json={
                "integration_id": str(iid),
                "commission_rate": "0.1500",
                "effective_from": now.isoformat(),
            },
        ).status_code == 403

        # 4. RESTAURANT_ADMIN -> 200/201 with exact Decimal-string serialization & 422 guards
        admin = TenantDashboardPrincipal(
            user_id=uid,
            tenant_id=tid,
            role="RESTAURANT_ADMIN",
            email="a@o.test",
            assigned_branch_ids=frozenset(),
        )
        ac = _build_client(admin)
        ov = ac.get("/api/v1/unit-economics/overview")
        assert ov.status_code == 200
        c0 = ov.json()["contributions"][0]
        assert c0["estimated_contribution_yer"] == "1050.000"
        assert c0["commission_rate"] == "0.1500"
        assert c0["net_margin_pct"] == "35.00"
        assert isinstance(c0["estimated_contribution_yer"], str)

        assert ac.put(f"/api/v1/unit-economics/items/{mid}", json={"estimated_cost_yer": "1500.000"}).status_code == 200
        assert ac.put(f"/api/v1/unit-economics/items/{mid}", json={}).status_code == 422
        assert ac.put(f"/api/v1/unit-economics/categories/{cid}", json={"default_margin_pct": "45.00"}).status_code == 200
        assert (
            ac.post(
                "/api/v1/unit-economics/commission-terms",
                json={
                    "integration_id": str(iid),
                    "commission_rate": "0.1500",
                    "effective_from": now.isoformat(),
                },
            ).status_code
            == 201
        )
        assert ac.get("/api/v1/unit-economics/overview?as_of=2026-12-30T10:00:00").status_code == 422
        assert (
            ac.post(
                "/api/v1/unit-economics/commission-terms",
                json={
                    "integration_id": str(iid),
                    "commission_rate": "1.5000",
                    "effective_from": now.isoformat(),
                },
            ).status_code
            == 422
        )


def test_unit_economics_and_decision_sql_compile_and_orm_column_parity() -> None:
    tid, bid = uuid.uuid4(), uuid.uuid4()
    dialect = postgresql.dialect()
    bpm_exists = (
        select(BranchPartnerMapping.id)
        .where(
            BranchPartnerMapping.tenant_id == tid,
            BranchPartnerMapping.branch_id == bid,
            BranchPartnerMapping.integration_id == Integration.id,
            BranchPartnerMapping.is_active.is_(True),
        )
        .exists()
    )
    queries = [
        select(Branch.id).where(Branch.tenant_id == tid, Branch.id == bid, Branch.is_active.is_(True)),
        select(Integration.id, DeliveryPartner.code, DeliveryPartner.name)
        .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
        .where(Integration.tenant_id == tid, Integration.is_active.is_(True), DeliveryPartner.is_active.is_(True), bpm_exists),
        select(MenuItem).where(MenuItem.tenant_id == tid, MenuItem.is_active.is_(True)),
        select(MenuCategory).where(MenuCategory.tenant_id == tid),
        select(MenuItemPartnerPrice).where(MenuItemPartnerPrice.tenant_id == tid),
        select(CategoryMarginDefault).where(CategoryMarginDefault.tenant_id == tid),
        select(ItemUnitEconomics).where(ItemUnitEconomics.tenant_id == tid),
        select(PartnerCommissionTerm)
        .where(PartnerCommissionTerm.tenant_id == tid)
        .order_by(PartnerCommissionTerm.effective_from.desc(), PartnerCommissionTerm.created_at.desc()),
        select(SettlementAgreement).where(SettlementAgreement.tenant_id == tid),
        select(DecisionItem).where(
            DecisionItem.tenant_id == tid,
            DecisionItem.branch_id == bid,
            DecisionItem.fingerprint_key == "fp",
        ),
        select(DecisionAuditEvent).where(DecisionAuditEvent.tenant_id == tid),
    ]
    with warnings.catch_warnings():
        warnings.simplefilter("error", sa_exc.SADeprecationWarning)
        for stmt in queries:
            sql = str(stmt.compile(dialect=dialect))
            assert "SELECT" in sql

    # AST ORM column parity verification across both new services
    model_map = {
        "Branch": Branch,
        "BranchPartnerMapping": BranchPartnerMapping,
        "DeliveryPartner": DeliveryPartner,
        "Integration": Integration,
        "MenuItem": MenuItem,
        "MenuCategory": MenuCategory,
        "MenuItemPartnerPrice": MenuItemPartnerPrice,
        "CategoryMarginDefault": CategoryMarginDefault,
        "ItemUnitEconomics": ItemUnitEconomics,
        "PartnerCommissionTerm": PartnerCommissionTerm,
        "SettlementAgreement": SettlementAgreement,
        "DecisionItem": DecisionItem,
        "DecisionAuditEvent": DecisionAuditEvent,
    }
    for rel in (
        "backend/app/services/unit_economics_service.py",
        "backend/app/services/decision_store_service.py",
    ):
        tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in model_map:
                cls = model_map[node.value.id]
                assert hasattr(cls, node.attr), f"Missing ORM attribute {node.value.id}.{node.attr} in {rel}"
        assert ".distinct(" not in (REPO_ROOT / rel).read_text(encoding="utf-8")
