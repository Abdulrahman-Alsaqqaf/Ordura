"""
Offline unit & API tests for Slice M1 (`IE-DF-001/005/006`, `IE-CAT-001`, `IE-PAR-001/002/003`).

Covers:
1. Forecast quality evaluation (`MAE`, `WAPE`, `winning_model`, `baseline_model='SeasonalNaive(7)'`,
   `beats_baseline`, `data_freshness_at`, `INSUFFICIENT_DATA`, strictly zero `MAPE`).
2. Catalog Mapping Health denominator accuracy (excludes inactive and non-targeted items)
   and tenant/branch/role isolation (`403` for `CASHIER` and unauthorized branch).
3. Partner Commercial Scorecard & Unsettled Balance Aging (`Decimal`, excludes delivery fees
   and cancelled orders, `unavailable` when agreement absent, aging buckets, comparison drivers,
   `training_excluded_from_aging=True`, and strict `403` for `CASHIER`).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import os
import uuid

from fastapi.testclient import TestClient

os.environ.setdefault("ENVIRONMENT", "testing")

from backend.app.api.deps import get_db, require_tenant_dashboard_user
from backend.app.core.database import engine as app_engine_proxy
from backend.app.main import app as fastapi_app
from backend.app.ml.contracts import (
    BranchRecord,
    MenuItemRecord,
    OrderItemRecord,
    OrderRecord,
    PartnerRecord,
    TenantAnalyticsDataset,
)
from backend.app.ml.item_insights import summarize_branch_insights
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.catalog_mapping_health_service import (
    BranchPartnerChannelLite,
    MenuItemRecordLite,
    PartnerPriceTargetLite,
    compute_mapping_health,
)
from backend.app.services.partner_scorecard_service import (
    OpenSettlementAgingSample,
    PartnerChannelInfo,
    ScorecardOrderSample,
    UnclaimedOrderAgingSample,
    compute_partner_scorecard,
    compute_unsettled_balance_aging,
)


def _make_180d_dataset(*, active_days: int = 180) -> TenantAnalyticsDataset:
    tenant_id = "11111111-1111-4111-8111-111111111111"
    branch_id = "22222222-2222-4222-8222-222222222222"
    partner_id = "33333333-3333-4333-8333-333333333333"
    item_id = "44444444-4444-4444-8444-444444444444"
    start = date(2026, 7, 2)
    end = start + timedelta(days=179)

    orders: list[OrderRecord] = []
    # Include deliberate zero-demand days (every 5th day skipped) to prove WAPE works where MAPE breaks
    for offset in range(180 - active_days, 180):
        if offset % 5 == 0 and active_days == 180:
            continue
        local_d = start + timedelta(days=offset)
        placed_utc = datetime(local_d.year, local_d.month, local_d.day, 10, 0, tzinfo=timezone.utc)
        qty = 4 + (offset % 7)
        oid = f"ord-{offset:03d}"
        line = OrderItemRecord(
            item_id=f"li-{offset:03d}",
            tenant_id=tenant_id,
            order_id=oid,
            line_no=1,
            external_item_id="SKU-MANDI",
            item_name="مندي دجاج",
            unit_price_yer=2500,
            quantity=qty,
            line_total_yer=qty * 2500,
            menu_item_id=item_id,
        )
        orders.append(
            OrderRecord(
                order_id=oid,
                tenant_id=tenant_id,
                branch_id=branch_id,
                source_id=partner_id,
                integration_id=partner_id,
                external_order_id=f"EXT-{offset:03d}",
                placed_at_utc=placed_utc,
                local_date=local_d,
                status="DELIVERED",
                currency="YER",
                total_amount_yer=qty * 2500 + 500,
                subtotal_amount_yer=qty * 2500,
                discount_total_yer=0,
                delivery_fee_yer=500,
                tax_total_yer=0,
                has_quality_warning=False,
                items=(line,),
                operational_status="HANDED_TO_COURIER",
                cashier_lifecycle=True,
            )
        )

    return TenantAnalyticsDataset(
        tenant_id,
        "مطعم اختبار",
        "test-rest",
        (branch_id,),
        start,
        end,
        {branch_id: BranchRecord(branch_id, tenant_id, "الفرع الرئيسي", "BR-01", "صنعاء", True)},
        {partner_id: PartnerRecord(partner_id, "وصّلي", "mock_partner_a")},
        {item_id: MenuItemRecord(item_id, tenant_id, "SKU-MANDI", "مندي دجاج", None, "الأرز", True)},
        tuple(orders),
    )


def test_summarize_branch_insights_emits_mae_wape_freshness_without_mape() -> None:
    ds = _make_180d_dataset(active_days=180)
    result = summarize_branch_insights(ds)

    ev = result["evaluation"]
    assert ev["status"] == "OK"
    assert ev["baseline_model"] == "SeasonalNaive(7)"
    assert ev["winning_model"] in {"SeasonalNaive(7)", "MovingAvg(7)", "MovingAvg(28)"}
    assert isinstance(ev["mae"], float) and ev["mae"] >= 0.0
    assert isinstance(ev["wape"], float) and ev["wape"] >= 0.0
    assert "mape" not in ev
    assert ev["evaluated_points"] > 0
    assert ev["data_freshness_at"] == "2026-12-28T10:00:00Z"
    assert ev["confidence_level"] in {"HIGH", "MEDIUM", "LOW"}
    assert ev["beats_baseline"] in {True, False}

    assert len(result["items"]) == 1
    item = result["items"][0]
    # Backward-compatible keys preserved
    for legacy_key in ("name", "sku", "model", "category", "daily", "sold", "recent", "prior", "advice", "action"):
        assert legacy_key in item
    # Additive IE-DF keys present without MAPE
    assert item["baseline_model"] == "SeasonalNaive(7)"
    assert item["winning_model"] == ev["winning_model"]
    assert isinstance(item["mae"], float)
    assert isinstance(item["wape"], float)
    assert "mape" not in item
    assert item["data_freshness_at"] == "2026-12-28T10:00:00Z"


def test_summarize_branch_insights_insufficient_data_on_sparse_history() -> None:
    ds = _make_180d_dataset(active_days=8)
    result = summarize_branch_insights(ds)

    ev = result["evaluation"]
    assert ev["status"] == "INSUFFICIENT_DATA"
    assert ev["winning_model"] == "SeasonalNaive(7)"
    assert ev["baseline_model"] == "SeasonalNaive(7)"
    assert ev["mae"] is None
    assert ev["wape"] is None
    assert ev["beats_baseline"] is None
    assert ev["confidence_level"] == "INSUFFICIENT_DATA"
    assert ev["insufficient_data_reason"]

    item = result["items"][0]
    assert item["confidence_level"] == "INSUFFICIENT_DATA"
    assert item["mae"] is None
    assert item["wape"] is None
    assert item["insufficient_data_reason"]


def test_mapping_health_excludes_inactive_and_untargeted_items_from_denominator() -> None:
    br_id = uuid.uuid4()
    int_a = uuid.uuid4()
    int_b = uuid.uuid4()

    item_mapped = MenuItemRecordLite(uuid.uuid4(), "SKU-1", "مندي دجاج", "الأرز", True)
    item_unmapped = MenuItemRecordLite(uuid.uuid4(), "SKU-2", "زربيان لحم", "الأرز", True)
    item_inactive = MenuItemRecordLite(uuid.uuid4(), "SKU-3", "صنف مؤرشف", "الأرز", False)
    item_only_b = MenuItemRecordLite(uuid.uuid4(), "SKU-4", "خاص بلقمة فقط", "مشويات", True)
    item_disabled_a = MenuItemRecordLite(uuid.uuid4(), "SKU-5", "معطل على وصلي", "مشويات", True)

    channels = [
        BranchPartnerChannelLite(
            branch_id=br_id,
            branch_code="BR-01",
            branch_name="فرع حدة",
            integration_id=int_a,
            source_code="mock_partner_a",
            partner_name="وصّلي",
            external_store_ids=("EXT-A-1",),
        )
    ]
    partner_prices = [
        # item_only_b explicitly targeted to Partner B only
        PartnerPriceTargetLite(menu_item_id=item_only_b.id, integration_id=int_b, is_available=True),
        # item_disabled_a explicitly disabled for Partner A
        PartnerPriceTargetLite(menu_item_id=item_disabled_a.id, integration_id=int_a, is_available=False),
    ]

    report = compute_mapping_health(
        channels=channels,
        menu_items=[item_mapped, item_unmapped, item_inactive, item_only_b, item_disabled_a],
        active_mapped_item_ids_by_channel={(br_id, int_a): frozenset({item_mapped.id})},
        partner_prices=partner_prices,
    )

    assert len(report.channels) == 1
    ch = report.channels[0]
    # Denominator includes ONLY item_mapped + item_unmapped (excludes inactive, partner-B-only, and disabled-on-A)
    assert ch.targeted_active_items_count == 2
    assert ch.mapped_items_count == 1
    assert ch.unmapped_items_count == 1
    assert ch.unmapped_rate == 0.5
    assert [u.sku for u in ch.unmapped_items] == ["SKU-2"]
    assert ch.unmapped_items[0].partner_integration_id == int_a
    assert ch.unmapped_items[0].partner_name == "وصّلي"


def test_partner_scorecard_decimal_and_unavailable_and_drivers() -> None:
    br_id = uuid.uuid4()
    int_a = uuid.uuid4()
    int_b = uuid.uuid4()
    now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)

    channels = [
        PartnerChannelInfo(int_a, "mock_partner_a", "وصّلي", Decimal("15.00")),
        PartnerChannelInfo(int_b, "mock_partner_b", "لقمة", None),
    ]
    # 6 eligible + 1 cancelled on Partner A (sales ex-delivery = 3000 each -> 18000.000)
    # 5 eligible + 2 cancelled on Partner B (sales ex-delivery = 4000 each -> 20000.000)
    samples = [
        *[ScorecardOrderSample(int_a, True, False, Decimal("3000.000")) for _ in range(6)],
        ScorecardOrderSample(int_a, False, True, Decimal("0.000")),
        *[ScorecardOrderSample(int_b, True, False, Decimal("4000.000")) for _ in range(5)],
        *[ScorecardOrderSample(int_b, False, True, Decimal("0.000")) for _ in range(2)],
    ]

    scorecard = compute_partner_scorecard(
        branch_id=br_id,
        branch_code="BR-01",
        branch_name="فرع حدة",
        days=30,
        window_start=date(2026, 11, 30),
        window_end=date(2026, 12, 29),
        data_mode="live",
        channels=channels,
        order_samples=samples,
        unclaimed_orders=[
            UnclaimedOrderAgingSample(int_a, Decimal("3000.000"), now - timedelta(days=20)),
        ],
        open_settlements=[],
        now_utc=now,
    )

    assert scorecard.training_excluded_from_aging is True
    assert scorecard.comparison_available is True
    driver_codes = {d.driver_code for d in scorecard.comparison_drivers}
    assert {"COMMISSION", "CANCELLATION_RATE", "AOV", "UNSETTLED_AGING"}.issubset(driver_codes)

    pa, pb = scorecard.partners
    assert pa.eligible_orders_count == 6
    assert pa.cancelled_orders_count == 1
    assert pa.cancellation_numerator == 1 and pa.cancellation_denominator == 7
    assert pa.restaurant_sales_yer == Decimal("18000.000")
    assert pa.aov_yer == Decimal("3000.000")
    assert pa.commission_status == "estimated"
    assert pa.commission_rate == Decimal("15.00")
    assert pa.estimated_commission_yer == Decimal("2700.000")
    assert pa.estimated_net_revenue_yer == Decimal("15300.000")

    assert pb.eligible_orders_count == 5
    assert pb.cancelled_orders_count == 2
    assert pb.cancellation_numerator == 2 and pb.cancellation_denominator == 7
    assert pb.restaurant_sales_yer == Decimal("20000.000")
    assert pb.aov_yer == Decimal("4000.000")
    # Zero fabricated commission when agreement is absent
    assert pb.commission_status == "unavailable"
    assert pb.commission_rate is None
    assert pb.estimated_commission_yer is None
    assert pb.estimated_net_revenue_yer is None


def test_unsettled_balance_aging_buckets_and_zero_double_count() -> None:
    int_a = uuid.uuid4()
    now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    unclaimed = [
        UnclaimedOrderAgingSample(int_a, Decimal("1000.000"), now - timedelta(days=3)),   # 0-7
        UnclaimedOrderAgingSample(int_a, Decimal("2000.000"), now - timedelta(days=10)),  # 8-15
        UnclaimedOrderAgingSample(int_a, Decimal("3000.000"), now - timedelta(days=20)),  # 16-30
        UnclaimedOrderAgingSample(int_a, Decimal("4000.000"), now - timedelta(days=40)),  # >30
    ]
    open_settlements = [
        OpenSettlementAgingSample(int_a, "PARTIALLY_PAID", Decimal("2500.500"), now - timedelta(days=12)),
        OpenSettlementAgingSample(int_a, "DRAFT", Decimal("1500.000"), now - timedelta(days=2)),
        # Settled & cancelled must be ignored even if passed
        OpenSettlementAgingSample(int_a, "SETTLED", Decimal("9999.000"), now - timedelta(days=50)),
        OpenSettlementAgingSample(int_a, "CANCELLED", Decimal("9999.000"), now - timedelta(days=50)),
    ]

    aging = compute_unsettled_balance_aging(
        unclaimed_orders=unclaimed,
        open_settlements=open_settlements,
        now_utc=now,
    )
    assert aging.bucket_0_7_days_yer == Decimal("2500.000")
    assert aging.bucket_8_15_days_yer == Decimal("4500.500")
    assert aging.bucket_16_30_days_yer == Decimal("3000.000")
    assert aging.bucket_over_30_days_yer == Decimal("4000.000")
    assert aging.total_unsettled_yer == Decimal("14000.500")
    assert aging.unclaimed_orders_count == 4
    assert aging.unclaimed_orders_amount_yer == Decimal("10000.000")
    assert aging.open_settlements_count == 2
    assert aging.draft_settlements_count == 1
    assert aging.partially_paid_settlements_count == 1
    assert aging.open_settlements_remaining_yer == Decimal("4000.500")


def test_http_endpoints_forbid_cashier_with_403_and_enforce_branch_scope() -> None:
    """Verifies FastAPI routes reject CASHIER with 403 on both new endpoints with zero DB I/O."""
    tenant_id = uuid.uuid4()
    branch_a = uuid.uuid4()
    branch_b = uuid.uuid4()

    class _DummyDb:
        async def execute(self, *_a, **_kw):
            return None

    async def _fake_db():
        yield _DummyDb()

    cashier_principal = TenantDashboardPrincipal(
        user_id=uuid.uuid4(),
        tenant_id=tenant_id,
        role="CASHIER",
        email="cashier@ordura.example",
        assigned_branch_ids=frozenset({branch_a}),
    )
    supervisor_principal = TenantDashboardPrincipal(
        user_id=uuid.uuid4(),
        tenant_id=tenant_id,
        role="BRANCH_SUPERVISOR",
        email="supervisor@ordura.example",
        assigned_branch_ids=frozenset({branch_a}),
    )

    try:
        fastapi_app.dependency_overrides[get_db] = _fake_db
        fastapi_app.dependency_overrides[require_tenant_dashboard_user] = lambda: cashier_principal
        client = TestClient(fastapi_app)

        r_score_cashier = client.get(
            "/api/v1/insights/partner-scorecard", params={"branch_id": str(branch_a)}
        )
        assert r_score_cashier.status_code == 403

        r_map_cashier = client.get(
            "/api/v1/catalog/mapping-health", params={"branch_id": str(branch_a)}
        )
        assert r_map_cashier.status_code == 403

        # BRANCH_SUPERVISOR requesting unassigned branch_b -> 403
        fastapi_app.dependency_overrides[require_tenant_dashboard_user] = lambda: supervisor_principal
        r_map_unassigned = client.get(
            "/api/v1/catalog/mapping-health", params={"branch_id": str(branch_b)}
        )
        assert r_map_unassigned.status_code == 403
    finally:
        fastapi_app.dependency_overrides.clear()

    assert app_engine_proxy.is_initialized is False


def test_item_insights_abstains_on_expired_archive_and_deduplicates_overlapping_live_dates() -> None:
    """Verifies item insights abstains when static archive is stale and avoids Live+SIM double counting."""
    from backend.app.api.v1.item_insights import _analyze
    from backend.app.services import training_history as training

    tid_str = "1d52a8c4-babb-4448-9b08-e3809e6d7d3b"
    _, bid_str = training.SCOPES[tid_str]
    archive = list(training.samples(uuid.UUID(tid_str)).values())
    branch = {"name": "سعوان", "code": "SANAA-01", "city": "صنعاء"}

    # 1. Expired training archive with ZERO live orders after 2026-12-28 -> abstains with INSUFFICIENT_DATA
    stale_report = _analyze(
        [],
        tid_str,
        bid_str,
        branch,
        date(2026, 7, 4),
        date(2026, 12, 30),
        archive,
        training_archive_end=date(2026, 12, 28),
    )
    assert stale_report["evaluation"]["status"] == "INSUFFICIENT_DATA"
    assert stale_report["evaluation"]["confidence_level"] == "INSUFFICIENT_DATA"
    assert "2026-12-28" in (stale_report["evaluation"]["insufficient_data_reason"] or "")
    assert all(item["daily"] == [] for item in stale_report["items"])

    # 2. Live order on 2026-12-28 supersedes SIM on 2026-12-28 (zero double counting)
    dec28_sim_count = sum(
        1
        for r in archive
        if r.placed_at.astimezone(timezone(timedelta(hours=3))).date() == date(2026, 12, 28)
    )
    assert dec28_sim_count > 0
    live_rows = [
        {
            "id": uuid.uuid4(),
            "placed_at": datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc),
            "source_id": uuid.uuid4(),
            "integration_id": uuid.uuid4(),
            "status": "DELIVERED",
            "line_id": uuid.uuid4(),
            "line_no": 1,
            "quantity": 2,
            "unit_price": Decimal("1200.000"),
            "line_total": Decimal("2400.000"),
            "menu_id": uuid.uuid4(),
            "internal_sku": "CHICKEN-BROAST",
            "canonical_name_ar": "بروست دجاج",
            "category": "البروست",
        }
    ]
    merged_report = _analyze(
        live_rows,
        tid_str,
        bid_str,
        branch,
        date(2026, 7, 2),
        date(2026, 12, 28),
        archive,
        training_archive_end=date(2026, 12, 28),
    )
    assert merged_report["orders"] == len(archive) - dec28_sim_count + 1
