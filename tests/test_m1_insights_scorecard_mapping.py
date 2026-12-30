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

from fastapi import HTTPException
import pytest

from fastapi.testclient import TestClient

os.environ.setdefault("ENVIRONMENT", "testing")

from backend.app.api.deps import get_db, require_tenant_dashboard_user
from backend.app.core.database import engine as app_engine_proxy
from backend.app.main import app as fastapi_app
from backend.app.ml.contracts import (
    BranchRecord,
    DailySeriesPoint,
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


@pytest.fixture(autouse=True)
def _archive_clock(monkeypatch):
    """Freezes the simulated archive so that its last revealed day is 2026-12-28."""
    from backend.app.services import training_history as training

    monkeypatch.setattr(training, "yemen_today", lambda: date(2026, 12, 29))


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
    assert ev["winning_model"] in {"SeasonalNaive(7)", "MovingAverage(7)", "MovingAverage(28)", "YemenCalendarRidge"}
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


def test_item_insights_temporal_partition_preserves_sim_and_respects_connected_vs_combined() -> None:
    """
    Verifies Option 2 deterministic non-overlapping temporal partition in Item Insights:
    1. Expired training archive with ZERO live orders after 2026-12-28 -> abstains (`INSUFFICIENT_DATA`).
    2. Single Live order on 2026-12-28 (inside archive) MUST NOT discard SIM orders on 2026-12-28
       in combined mode, and MUST NOT suppress stale-archive abstention when evaluated on 2026-12-30.
    3. That same 2026-12-28 Live order REMAINS available in `connected` mode (`archive=()`).
    4. Live order outside archive (e.g. 2026-12-28T21:30:00Z -> 2026-12-29 Yemen) IS included in
       combined mode and advances `latest_live_local_date` beyond archive end.
    """
    from backend.app.api.v1.item_insights import _analyze
    from backend.app.services import training_history as training

    tid_str = "1d52a8c4-babb-4448-9b08-e3809e6d7d3b"
    _, bid_str = training.SCOPES[tid_str]
    archive = list(training.samples(uuid.UUID(tid_str)).values())
    archive_bounds = training.archive_date_bounds()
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
        training_archive_end=archive_bounds[1],
        training_archive_bounds=archive_bounds,
    )
    assert stale_report["evaluation"]["status"] == "INSUFFICIENT_DATA"
    assert stale_report["evaluation"]["confidence_level"] == "INSUFFICIENT_DATA"
    assert "2026-12-28" in (stale_report["evaluation"]["insufficient_data_reason"] or "")
    assert all(item["daily"] == [] for item in stale_report["items"])

    # 2. Single Live order on 2026-12-28 (inside archive) MUST preserve ALL SIM orders on 2026-12-28
    # (never discarding the day's SIM history) and MUST NOT double count or mark archive fresh!
    dec28_sim_count = sum(
        1 for r in archive if training.to_yemen_local_date(r.placed_at) == date(2026, 12, 28)
    )
    assert dec28_sim_count > 1

    def _make_live_row(placed_utc: datetime) -> dict:
        return {
            "id": uuid.uuid4(),
            "placed_at": placed_utc,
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

    live_dec28 = _make_live_row(datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc))  # 13:00 Yemen (inside)
    # Yemen midnight crossover: 2026-12-28T21:30Z == 2026-12-29 00:30 Yemen (OUTSIDE archive!)
    live_yemen_dec29 = _make_live_row(datetime(2026, 12, 28, 21, 30, tzinfo=timezone.utc))

    merged_within_bounds = _analyze(
        [live_dec28],
        tid_str,
        bid_str,
        branch,
        date(2026, 7, 2),
        date(2026, 12, 28),
        archive,
        training_archive_end=archive_bounds[1],
        training_archive_bounds=archive_bounds,
    )
    # Full SIM archive preserved verbatim; the single Dec 28 Live order neither discards SIM nor double-counts
    assert merged_within_bounds["orders"] == len(archive)

    # 3. Same Live order inside archive REMAINS available in explicit `connected` mode (`archive=()`)
    connected_only = _analyze(
        [live_dec28],
        tid_str,
        bid_str,
        branch,
        date(2026, 7, 2),
        date(2026, 12, 28),
        archive=(),
    )
    assert connected_only["orders"] == 1

    # 4. Combined on 2026-12-30 with Live order on Dec 28 (inside) + Live order on Yemen Dec 29 (outside):
    # keeps ALL in-window SIM rows + the 1 post-archive Live order (Yemen Dec 29), and advances freshness!
    in_window_sim_dec30 = sum(
        1
        for r in archive
        if date(2026, 7, 4) <= training.to_yemen_local_date(r.placed_at) <= date(2026, 12, 30)
    )
    merged_post_archive = _analyze(
        [live_dec28, live_yemen_dec29],
        tid_str,
        bid_str,
        branch,
        date(2026, 7, 4),
        date(2026, 12, 30),
        archive,
        training_archive_end=archive_bounds[1],
        training_archive_bounds=archive_bounds,
    )
    assert merged_post_archive["orders"] == in_window_sim_dec30 + 1
    assert merged_post_archive["data_freshness_at"] == "2026-12-28T21:30:00Z"
    # Post-archive Live order lifts stale-archive block
    assert "انتهت نافذة السجل التاريخي الاصطناعي" not in (
        merged_post_archive["evaluation"]["insufficient_data_reason"] or ""
    )


def test_item_insights_query_enforces_active_branch_mapped_integrations_and_no_duplicates() -> None:
    """
    Finding 2 regression test:
    1. Compiles `_build_eligible_item_insights_query` with PostgreSQL dialect (ZERO SADeprecationWarning)
       and verifies tenant, active Integration, active DeliveryPartner, and EXISTS(BranchPartnerMapping).
    2. Executes the actual compiled SQL against an in-memory SQLite relational schema proving exclusion of:
       - Inactive integrations
       - Inactive delivery partners
       - Integrations without an active mapping to the requested branch (missing or inactive)
       - Active mappings belonging to another branch
       - Active mappings belonging to another tenant
       - Integrations belonging to another tenant
       AND inclusion of valid active branch-mapped integrations WITHOUT duplicate rows when 2 active
       mappings exist for the same `(tenant_id, integration_id, branch_id)`.
    3. Proves excluded recent orders CANNOT advance `latest_live_local_date` or defeat stale-archive abstention.
    """
    import sqlite3
    import warnings
    from sqlalchemy.dialects import postgresql, sqlite as sqlite_dialect
    from sqlalchemy.exc import SADeprecationWarning

    from backend.app.api.v1.item_insights import _analyze, _build_eligible_item_insights_query
    from backend.app.services import training_history as training

    tid_str = "1d52a8c4-babb-4448-9b08-e3809e6d7d3b"
    _, bid_str = training.SCOPES[tid_str]
    tenant_id = uuid.UUID(tid_str)
    other_tenant_id = uuid.uuid4()
    branch_id = uuid.UUID(bid_str)
    other_branch_id = uuid.uuid4()

    start_dt = datetime(2026, 7, 4, 0, 0, tzinfo=timezone.utc)
    now_dt = datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc)

    stmt = _build_eligible_item_insights_query(
        tenant_id=tenant_id,
        branch_id=branch_id,
        start_dt=start_dt,
        now_dt=now_dt,
    )

    # 1. PostgreSQL dialect compilation check (ZERO SADeprecationWarning)
    with warnings.catch_warnings():
        warnings.simplefilter("error", SADeprecationWarning)
        pg_sql = str(stmt.compile(dialect=postgresql.dialect())).replace("\n", " ")

    assert "JOIN integrations ON integrations.tenant_id = orders.tenant_id AND integrations.id = orders.integration_id" in pg_sql
    assert "JOIN delivery_partners ON delivery_partners.id = integrations.source_id" in pg_sql
    assert "integrations.is_active IS true" in pg_sql
    assert "delivery_partners.is_active IS true" in pg_sql
    assert "EXISTS (SELECT branch_partner_mappings.id" in pg_sql
    assert "branch_partner_mappings.tenant_id = integrations.tenant_id" in pg_sql
    assert "branch_partner_mappings.integration_id = integrations.id" in pg_sql
    assert "branch_partner_mappings.branch_id =" in pg_sql
    assert "branch_partner_mappings.is_active IS true" in pg_sql
    assert "orders.currency =" in pg_sql
    assert "menu_items.is_active IS true" in pg_sql

    # 2. Real relational execution against in-memory SQLite using the exact compiled SQLAlchemy statement
    compiled_sqlite = stmt.compile(dialect=sqlite_dialect.dialect())
    sql_text = str(compiled_sqlite)
    raw_params = compiled_sqlite.params

    def _adapt_param(val):
        if isinstance(val, uuid.UUID):
            return str(val)
        if isinstance(val, datetime):
            return val.astimezone(timezone.utc).isoformat()
        return val

    params = tuple(_adapt_param(raw_params[k]) for k in compiled_sqlite.positiontup)

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE delivery_partners (id TEXT PRIMARY KEY, code TEXT, name TEXT, is_active INTEGER);
        CREATE TABLE integrations (id TEXT PRIMARY KEY, tenant_id TEXT, source_id TEXT, is_active INTEGER);
        CREATE TABLE branch_partner_mappings (
            id TEXT PRIMARY KEY, tenant_id TEXT, branch_id TEXT, integration_id TEXT, is_active INTEGER
        );
        CREATE TABLE menu_items (
            id TEXT PRIMARY KEY, tenant_id TEXT, internal_sku TEXT, canonical_name_ar TEXT, category TEXT, is_active INTEGER
        );
        CREATE TABLE orders (
            id TEXT PRIMARY KEY, tenant_id TEXT, branch_id TEXT, source_id TEXT, integration_id TEXT,
            placed_at TEXT, status TEXT, currency TEXT
        );
        CREATE TABLE order_operations_states (
            id TEXT PRIMARY KEY, tenant_id TEXT, order_id TEXT, operational_status TEXT
        );
        CREATE TABLE order_items (
            id TEXT PRIMARY KEY, tenant_id TEXT, order_id TEXT, line_no INTEGER,
            quantity INTEGER, unit_price REAL, line_total REAL, menu_item_id TEXT
        );
        """
    )

    dp_active = str(uuid.uuid4())
    dp_inactive = str(uuid.uuid4())
    conn.execute("INSERT INTO delivery_partners VALUES (?, 'mock_partner_a', 'وصّلي', 1)", (dp_active,))
    conn.execute("INSERT INTO delivery_partners VALUES (?, 'mock_partner_x', 'معطّل', 0)", (dp_inactive,))

    menu_active = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO menu_items VALUES (?, ?, 'CHICKEN-BROAST', 'بروست دجاج', 'البروست', 1)",
        (menu_active, str(tenant_id)),
    )

    # Integrations covering EVERY positive & negative eligibility case
    int_valid = str(uuid.uuid4())          # Active integ + active partner + TWO active mappings on target branch
    int_inactive = str(uuid.uuid4())       # Inactive integration (is_active=0)
    int_bad_partner = str(uuid.uuid4())    # Active integration, INACTIVE delivery partner
    int_no_mapping = str(uuid.uuid4())     # Active integration, ZERO branch mappings
    int_inactive_map = str(uuid.uuid4())   # Active integration, ONLY inactive branch mapping
    int_other_branch = str(uuid.uuid4())   # Active integration, active mapping on OTHER branch
    int_other_tenant_map = str(uuid.uuid4())  # Active integration, active mapping tagged with OTHER tenant
    int_other_tenant = str(uuid.uuid4())   # Integration owned by OTHER tenant

    integrations_seed = [
        (int_valid, str(tenant_id), dp_active, 1),
        (int_inactive, str(tenant_id), dp_active, 0),
        (int_bad_partner, str(tenant_id), dp_inactive, 1),
        (int_no_mapping, str(tenant_id), dp_active, 1),
        (int_inactive_map, str(tenant_id), dp_active, 1),
        (int_other_branch, str(tenant_id), dp_active, 1),
        (int_other_tenant_map, str(tenant_id), dp_active, 1),
        (int_other_tenant, str(other_tenant_id), dp_active, 1),
    ]
    conn.executemany("INSERT INTO integrations VALUES (?, ?, ?, ?)", integrations_seed)

    mappings_seed = [
        # TWO active mappings for int_valid on the exact target branch -> must NOT duplicate order rows!
        (str(uuid.uuid4()), str(tenant_id), str(branch_id), int_valid, 1),
        (str(uuid.uuid4()), str(tenant_id), str(branch_id), int_valid, 1),
        # Active mapping for inactive integration (must still be excluded because integration is inactive)
        (str(uuid.uuid4()), str(tenant_id), str(branch_id), int_inactive, 1),
        # Active mapping for inactive delivery partner (must still be excluded)
        (str(uuid.uuid4()), str(tenant_id), str(branch_id), int_bad_partner, 1),
        # Inactive mapping on target branch
        (str(uuid.uuid4()), str(tenant_id), str(branch_id), int_inactive_map, 0),
        # Active mapping on ANOTHER branch
        (str(uuid.uuid4()), str(tenant_id), str(other_branch_id), int_other_branch, 1),
        # Active mapping on target branch_id but ANOTHER tenant_id
        (str(uuid.uuid4()), str(other_tenant_id), str(branch_id), int_other_tenant_map, 1),
        # Active mapping for another tenant's integration
        (str(uuid.uuid4()), str(other_tenant_id), str(branch_id), int_other_tenant, 1),
    ]
    conn.executemany("INSERT INTO branch_partner_mappings VALUES (?, ?, ?, ?, ?)", mappings_seed)

    def _insert_order(oid: str, integ_id: str, dp_id: str, placed_iso: str) -> None:
        conn.execute(
            "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, 'DELIVERED', 'YER')",
            (oid, str(tenant_id), str(branch_id), dp_id, integ_id, placed_iso),
        )
        conn.execute(
            "INSERT INTO order_operations_states VALUES (?, ?, ?, 'HANDED_TO_COURIER')",
            (str(uuid.uuid4()), str(tenant_id), oid),
        )
        conn.execute(
            "INSERT INTO order_items VALUES (?, ?, ?, 1, 2, 1200.0, 2400.0, ?)",
            (str(uuid.uuid4()), str(tenant_id), oid, menu_active),
        )

    # All invalid orders are placed on 2026-12-30 (AFTER archive end 2026-12-28!) to test staleness defense!
    recent_post_archive = "2026-12-30T10:00:00+00:00"
    oid_valid = str(uuid.uuid4())
    _insert_order(oid_valid, int_valid, dp_active, "2026-12-20T10:00:00+00:00")
    _insert_order(str(uuid.uuid4()), int_inactive, dp_active, recent_post_archive)
    _insert_order(str(uuid.uuid4()), int_bad_partner, dp_inactive, recent_post_archive)
    _insert_order(str(uuid.uuid4()), int_no_mapping, dp_active, recent_post_archive)
    _insert_order(str(uuid.uuid4()), int_inactive_map, dp_active, recent_post_archive)
    _insert_order(str(uuid.uuid4()), int_other_branch, dp_active, recent_post_archive)
    _insert_order(str(uuid.uuid4()), int_other_tenant_map, dp_active, recent_post_archive)
    _insert_order(str(uuid.uuid4()), int_other_tenant, dp_active, recent_post_archive)

    result_rows = [dict(r) for r in conn.execute(sql_text, params).fetchall()]
    conn.close()

    # ONLY the single valid active branch-mapped order is returned, ONCE (zero duplicates from 2 mappings)!
    assert len(result_rows) == 1
    assert result_rows[0]["id"] == oid_valid

    # 3. Feed actual filtered rows into `_analyze` on 2026-12-30 with the expired SIM archive:
    # Because ALL 2026-12-30 invalid/unmapped orders were excluded, `latest_live_local_date` is NOT
    # advanced to 2026-12-30 and stale-archive protection (`INSUFFICIENT_DATA`) remains strictly enforced!
    adapted_rows = [
        {
            **r,
            "placed_at": datetime.fromisoformat(r["placed_at"]),
            "unit_price": Decimal(str(r["unit_price"])),
            "line_total": Decimal(str(r["line_total"])),
        }
        for r in result_rows
    ]
    archive = list(training.samples(tenant_id).values())
    archive_bounds = training.archive_date_bounds()
    report = _analyze(
        adapted_rows,
        tid_str,
        bid_str,
        {"name": "سعوان", "code": "SANAA-01", "city": "صنعاء"},
        date(2026, 7, 4),
        date(2026, 12, 30),
        archive,
        training_archive_end=archive_bounds[1],
        training_archive_bounds=archive_bounds,
    )
    assert report["evaluation"]["status"] == "INSUFFICIENT_DATA"
    assert "2026-12-28" in (report["evaluation"]["insufficient_data_reason"] or "")
    assert all(item["daily"] == [] for item in report["items"])


def test_partner_scorecard_service_temporal_partition_aging_isolation_and_multi_integration(
    monkeypatch,
) -> None:
    """
    Verifies PartnerScorecardService end-to-end:
    1. Option 2 reconciliation: 1 Live order on 2026-12-28 (inside archive) does NOT discard SIM
       orders on Dec 28 in combined mode and is NOT mixed into combined commercial metrics;
       Live order outside archive (2026-12-30) IS included in combined commercial metrics.
    2. Explicit `connected` mode (`include_training=False`) retains the Dec 28 Live order.
    3. Unsettled Balance Aging remains 100% REAL PostgreSQL only (ZERO SIM rows ever enter aging,
       while real unclaimed orders — even from Dec 28 inside archive bounds — remain in aging!).
    4. Multiple active integrations for the same partner maintain exact per-integration attribution
       (and `training.scope()` fails closed on ambiguity so SIM is never misattributed).
    """
    import asyncio
    from types import SimpleNamespace
    from backend.app.services import partner_scorecard_service as pss_mod
    from backend.app.services import training_history as training
    from backend.app.services.permission_service import PermissionService

    tid_str = "1d52a8c4-babb-4448-9b08-e3809e6d7d3b"
    _, bid_str = training.SCOPES[tid_str]
    tid, bid = uuid.UUID(tid_str), uuid.UUID(bid_str)
    int_a, int_a2, int_b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    dp_a_id, dp_b_id = uuid.uuid4(), uuid.uuid4()

    principal = TenantDashboardPrincipal(
        user_id=uuid.uuid4(),
        tenant_id=tid,
        role="RESTAURANT_ADMIN",
        email="admin@shaibani.example",
        assigned_branch_ids=frozenset(),
    )

    fixed_now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)  # 30d window: 2026-12-01..2026-12-30

    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now.astimezone(tz) if tz is not None else fixed_now.replace(tzinfo=None)

    monkeypatch.setattr(pss_mod, "datetime", _FixedDatetime)

    class _AllowPerms(PermissionService):
        async def assert_has_permission(self, *args, **kwargs) -> None:
            return None

    class _FakeRes:
        def __init__(self, rows=None, scalar_val=None, scalars_list=None):
            self._rows = rows or []
            self._scalar = scalar_val
            self._scalars = scalars_list if scalars_list is not None else []

        def scalar_one_or_none(self):
            return self._scalar

        def scalars(self):
            return self

        def all(self):
            return self._scalars if self._scalars else self._rows

    def _make_ord(integ_id: uuid.UUID, placed_utc: datetime, subtotal: Decimal) -> tuple:
        ord_obj = SimpleNamespace(
            integration_id=integ_id,
            placed_at=placed_utc,
            status="DELIVERED",
            total_amount=subtotal + Decimal("500.000"),
            delivery_fee=Decimal("500.000"),
            subtotal_amount=subtotal,
            discount_total=Decimal("0.000"),
            tax_total=Decimal("0.000"),
        )
        ops_obj = SimpleNamespace(
            operational_status="HANDED_TO_COURIER",
            handed_to_courier_at=placed_utc + timedelta(minutes=25),
        )
        return ord_obj, ops_obj

    dec28_live = _make_ord(int_a, datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc), Decimal("3000.000"))
    dec30_live = _make_ord(int_b, datetime(2026, 12, 30, 9, 0, tzinfo=timezone.utc), Decimal("4500.000"))

    sim_30d_a = [
        r
        for r in training.samples(tid).values()
        if r.source_code == "mock_partner_a"
        and date(2026, 12, 1) <= training.to_yemen_local_date(r.placed_at) <= date(2026, 12, 30)
    ]
    sim_30d_b = [
        r
        for r in training.samples(tid).values()
        if r.source_code == "mock_partner_b"
        and date(2026, 12, 1) <= training.to_yemen_local_date(r.placed_at) <= date(2026, 12, 30)
    ]
    assert len(sim_30d_a) > 10 and len(sim_30d_b) > 10

    def _make_scorecard_db(*, include_training_scope_query: bool):
        queries = [
            # Q1: branch
            _FakeRes(scalar_val=SimpleNamespace(id=bid, code="SANAA-01", name="سعوان")),
            # Q2: active mapped channels
            _FakeRes(rows=[
                (SimpleNamespace(id=int_a), SimpleNamespace(code="mock_partner_a", name="وصّلي")),
                (SimpleNamespace(id=int_b), SimpleNamespace(code="mock_partner_b", name="لقمة")),
            ]),
            # Q3: settlement agreements
            _FakeRes(scalars_list=[]),
            # Q4: real orders in 30d window
            _FakeRes(rows=[dec28_live, dec30_live]),
        ]
        if include_training_scope_query:
            # Q5: training.scope partners query
            queries.append(
                _FakeRes(rows=[
                    SimpleNamespace(code="mock_partner_a", id=dp_a_id, name="وصّلي", integration_id=int_a),
                    SimpleNamespace(code="mock_partner_b", id=dp_b_id, name="لقمة", integration_id=int_b),
                ])
            )
        # Unclaimed real orders & open settlements (STRICTLY real PostgreSQL!)
        queries.extend([
            _FakeRes(rows=[dec28_live]),  # Real Dec 28 unclaimed order MUST stay in aging!
            _FakeRes(scalars_list=[]),
        ])
        exec_iter = iter(queries)

        class _DB:
            async def execute(self, stmt, *args, **kwargs):
                return next(exec_iter)

            async def scalar(self, stmt, *args, **kwargs):
                return SimpleNamespace(id=bid, code="SANAA-01", name="سعوان")

        return _DB()

    svc = pss_mod.PartnerScorecardService(permission_service=_AllowPerms())

    # 1. Combined mode: preserves ALL Dec 1..28 SIM orders (including Dec 28!), excludes Dec 28 Live
    # from commercial metrics, includes Dec 30 Live, and keeps Aging strictly real-only (Dec 28 Live = 3000 YER).
    sc_combined = asyncio.run(
        svc.get_partner_scorecard(
            _make_scorecard_db(include_training_scope_query=True),  # type: ignore[arg-type]
            principal=principal,
            branch_id=bid,
            days=30,
            include_training=True,
        )
    )
    assert sc_combined.data_mode == "combined_training"
    assert sc_combined.training_excluded_from_aging is True
    by_id = {p.partner_integration_id: p for p in sc_combined.partners}
    assert by_id[int_a].eligible_orders_count == len(sim_30d_a)  # Dec 28 Live did NOT drop SIM or double-count
    assert by_id[int_b].eligible_orders_count == len(sim_30d_b) + 1  # SIM + Dec 30 Live outside archive
    # Aging is 100% real-only: ONLY the 1 real unclaimed Dec 28 order (3000.000 YER), ZERO SIM!
    assert by_id[int_a].unsettled_balance_aging.unclaimed_orders_count == 1
    assert by_id[int_a].unsettled_balance_aging.total_unsettled_yer == Decimal("3000.000")
    assert by_id[int_b].unsettled_balance_aging.unclaimed_orders_count == 0
    assert by_id[int_b].unsettled_balance_aging.total_unsettled_yer == Decimal("0.000")

    # 2. Connected mode (`include_training=False`): Dec 28 Live order IS included in commercial metrics!
    sc_connected = asyncio.run(
        svc.get_partner_scorecard(
            _make_scorecard_db(include_training_scope_query=False),  # type: ignore[arg-type]
            principal=principal,
            branch_id=bid,
            days=30,
            include_training=False,
        )
    )
    assert sc_connected.data_mode == "live"
    by_id_conn = {p.partner_integration_id: p for p in sc_connected.partners}
    assert by_id_conn[int_a].eligible_orders_count == 1
    assert by_id_conn[int_a].restaurant_sales_yer == Decimal("3000.000")
    assert by_id_conn[int_b].eligible_orders_count == 1
    assert by_id_conn[int_b].restaurant_sales_yer == Decimal("4500.000")

    # 3. Multiple active integrations for the SAME partner (int_a & int_a2 both mock_partner_a):
    # training.scope fails closed (ambiguous) -> live mode, exact per-integration attribution preserved!
    dec30_a1 = _make_ord(int_a, datetime(2026, 12, 30, 8, 0, tzinfo=timezone.utc), Decimal("2000.000"))
    dec30_a2 = _make_ord(int_a2, datetime(2026, 12, 30, 9, 0, tzinfo=timezone.utc), Decimal("5000.000"))
    multi_exec = iter([
        _FakeRes(scalar_val=SimpleNamespace(id=bid, code="SANAA-01", name="سعوان")),
        _FakeRes(rows=[
            (SimpleNamespace(id=int_a), SimpleNamespace(code="mock_partner_a", name="وصّلي")),
            (SimpleNamespace(id=int_a2), SimpleNamespace(code="mock_partner_a", name="وصّلي")),
            (SimpleNamespace(id=int_b), SimpleNamespace(code="mock_partner_b", name="لقمة")),
        ]),
        _FakeRes(scalars_list=[]),
        _FakeRes(rows=[dec30_a1, dec30_a2]),
        # training.scope sees 2 active integrations for mock_partner_a -> fails closed (returns None)
        _FakeRes(rows=[
            SimpleNamespace(code="mock_partner_a", id=dp_a_id, name="وصّلي", integration_id=int_a),
            SimpleNamespace(code="mock_partner_a", id=dp_a_id, name="وصّلي", integration_id=int_a2),
            SimpleNamespace(code="mock_partner_b", id=dp_b_id, name="لقمة", integration_id=int_b),
        ]),
        _FakeRes(rows=[dec30_a2]),
        _FakeRes(scalars_list=[]),
    ])

    class _MultiDB:
        async def execute(self, stmt, *args, **kwargs):
            return next(multi_exec)

        async def scalar(self, stmt, *args, **kwargs):
            return SimpleNamespace(id=bid, code="SANAA-01", name="سعوان")

    sc_multi = asyncio.run(
        svc.get_partner_scorecard(
            _MultiDB(),  # type: ignore[arg-type]
            principal=principal,
            branch_id=bid,
            days=30,
            include_training=True,
        )
    )
    assert sc_multi.data_mode == "live"
    by_id_multi = {p.partner_integration_id: p for p in sc_multi.partners}
    assert by_id_multi[int_a].eligible_orders_count == 1
    assert by_id_multi[int_a].restaurant_sales_yer == Decimal("2000.000")
    assert by_id_multi[int_a2].eligible_orders_count == 1
    assert by_id_multi[int_a2].restaurant_sales_yer == Decimal("5000.000")
    assert by_id_multi[int_a2].unsettled_balance_aging.total_unsettled_yer == Decimal("5000.000")
    assert by_id_multi[int_a].unsettled_balance_aging.total_unsettled_yer == Decimal("0.000")


def test_http_item_insights_includes_training_only_when_scope_succeeds(monkeypatch) -> None:
    """Proves GET /api/v1/insights/items loads training archive ONLY when training.scope() succeeds."""
    from types import SimpleNamespace
    from backend.app.api.v1 import item_insights as item_insights_api
    from backend.app.services import training_history as training
    from backend.app.services.permission_service import PermissionService

    tid_str = "1d52a8c4-babb-4448-9b08-e3809e6d7d3b"
    _, bid_str = training.SCOPES[tid_str]
    tid, bid = uuid.UUID(tid_str), uuid.UUID(bid_str)

    fixed_now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)  # last complete day: 2026-12-28

    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now.astimezone(tz) if tz is not None else fixed_now.replace(tzinfo=None)

    monkeypatch.setattr(item_insights_api, "datetime", _FixedDatetime)

    class _AllowPerms(PermissionService):
        async def assert_has_permission(self, *args, **kwargs) -> None:
            return None

    monkeypatch.setattr(item_insights_api, "default_permission_service", _AllowPerms())

    class _FakeMappings:
        def __init__(self, rows=None, one=None):
            self._rows = rows or []
            self._one = one

        def one_or_none(self):
            return self._one

        def all(self):
            return self._rows

    class _FakeResult:
        def __init__(self, rows=None, one=None):
            self._rows = rows or []
            self._one = one

        def mappings(self):
            return _FakeMappings(rows=self._rows, one=self._one)

        def all(self):
            return self._rows

    def _make_db(*, valid_scope: bool):
        partner_rows = (
            [
                SimpleNamespace(code="mock_partner_a", id=uuid.uuid4(), name="وصّلي", integration_id=uuid.uuid4()),
                SimpleNamespace(code="mock_partner_b", id=uuid.uuid4(), name="لقمة", integration_id=uuid.uuid4()),
            ]
            if valid_scope
            else [
                SimpleNamespace(code="mock_partner_a", id=uuid.uuid4(), name="وصّلي", integration_id=uuid.uuid4()),
            ]
        )
        exec_iter = iter([
            _FakeResult(one={"name": "سعوان", "code": "SANAA-01", "city": "صنعاء"}),
            _FakeResult(rows=[]),  # Live orders query -> 0 eligible rows
            _FakeResult(rows=partner_rows),  # training.scope partners query
        ])

        class _DB:
            async def execute(self, stmt, *args, **kwargs):
                return next(exec_iter)

            async def scalar(self, stmt, *args, **kwargs):
                return SimpleNamespace(id=bid, code="SANAA-01", name="سعوان")

        return _DB()

    principal = TenantDashboardPrincipal(
        user_id=uuid.uuid4(),
        tenant_id=tid,
        role="RESTAURANT_ADMIN",
        email="admin@shaibani.example",
        assigned_branch_ids=frozenset(),
    )

    try:
        fastapi_app.dependency_overrides[require_tenant_dashboard_user] = lambda: principal
        client = TestClient(fastapi_app)

        # 1. Missing active mapping for second partner -> training.scope() fails -> 0 orders (NO training leaked)
        async def _db_invalid():
            yield _make_db(valid_scope=False)

        fastapi_app.dependency_overrides[get_db] = _db_invalid
        r_no_scope = client.get(
            "/api/v1/insights/items",
            params={"branch_id": bid_str, "include_training": "true"},
        )
        assert r_no_scope.status_code == 200
        assert r_no_scope.json()["orders"] == 0

        # 2. Valid branch-mapped scope -> training archive IS included cleanly
        async def _db_valid():
            yield _make_db(valid_scope=True)

        fastapi_app.dependency_overrides[get_db] = _db_valid
        r_with_scope = client.get(
            "/api/v1/insights/items",
            params={"branch_id": bid_str, "include_training": "true"},
        )
        assert r_with_scope.status_code == 200
        body = r_with_scope.json()
        assert body["orders"] == len(training.samples(tid))
        assert body["through"] == "2026-12-28"
        assert body["includes_simulated_orders"] is True
        assert r_no_scope.json()["includes_simulated_orders"] is False
        forecast = body["orders_forecast"]
        assert [d["date"] for d in forecast["days"]][0] == "2026-12-29" and len(forecast["days"]) == 7
        assert all(0 <= d["low"] <= d["expected"] <= d["high"] for d in forecast["days"])
        assert forecast["wape"] <= forecast["baseline_wape"]
        past = forecast["backtest"]
        assert len(past) == forecast["evaluated_days"] == 90 and past[-1]["date"] == "2026-12-28"
        shown_wape = sum(abs(d["actual"] - d["predicted"]) for d in past) / sum(d["actual"] for d in past)
        assert shown_wape == pytest.approx(forecast["wape"], abs=0.01)
        assert len(forecast["effects"]) >= 9
    finally:
        fastapi_app.dependency_overrides.clear()


def test_simulated_archive_rolls_with_the_clock_and_never_reveals_today_or_later(monkeypatch) -> None:
    from backend.app.services import training_history as training

    tid = uuid.UUID(next(iter(training.SCOPES)))
    seen = {}
    for today in (date(2026, 12, 29), date(2027, 2, 20)):
        monkeypatch.setattr(training, "yemen_today", lambda today=today: today)
        start, end = training.archive_date_bounds()
        assert (end - start).days == 179 and end == today - timedelta(days=1)
        rows = training.samples(tid)
        days = {training.to_yemen_local_date(r.placed_at) for r in rows.values()}
        assert min(days) >= start and max(days) == end
        seen[today] = rows
    old, new = seen.values()
    shared = [k for k, r in old.items() if training.to_yemen_local_date(r.placed_at) >= date(2026, 8, 24)]
    assert shared and all(new[k] == old[k] for k in shared)  # published days never change

    monkeypatch.setattr(training, "yemen_today", lambda: date(2027, 9, 1))
    assert training.archive_date_bounds()[1] == date(2027, 6, 30)


def test_live_order_stays_in_combined_view_after_its_day_joins_the_archive(monkeypatch) -> None:
    from backend.app.services import training_history as training

    monkeypatch.setattr(training, "yemen_today", lambda: date(2027, 1, 10))
    assert training.is_within_archive_bounds(date(2027, 1, 5)) is True
    assert training.should_include_live_in_combined(date(2027, 1, 5)) is True


def test_simulated_archive_file_matches_its_generator_and_declares_provenance() -> None:
    import json
    from backend.app.ml.synthetic.sanaa_operations import simulate_restaurant
    from backend.app.services import training_history as training

    data = json.loads(training.OPERATIONS_PATH.read_text("utf8"))
    assert data["provenance"]["synthetic"] is True
    menus = training._catalog()
    for branch in data["branches"]:
        days = simulate_restaurant(
            branch["slug"], item_count=len(menus[branch["slug"]]["items"]),
            start=date.fromisoformat(data["startDate"]), days=60, seed=data["provenance"]["seed"])
        assert [d.delivered for d in days] == branch["history"][:60]
        assert [",".join(d.tokens) for d in days] == branch["baskets"][:60]


def test_calendar_ridge_learns_weekly_and_early_month_pattern_without_future_values() -> None:
    from backend.app.ml import yemen_calendar as cal
    from backend.app.ml.calendar_regression import predict_calendar_ridge
    from backend.app.ml.contracts import DailySeriesPoint

    def demand(day: date) -> int:
        return 20 + 12 * (day.weekday() == 4) + 6 * cal.is_early_month(day)

    start = date(2026, 10, 15)
    days = [start + timedelta(days=i) for i in range(77)]
    points = [DailySeriesPoint(d, demand(d), demand(d), 0, 0) for d in days]
    predicted = predict_calendar_ridge(points, horizon_days=14)
    for step, value in enumerate(predicted, 1):
        actual = demand(days[-1] + timedelta(days=step))
        assert abs(value - actual) <= 0.12 * actual  # shrinkage keeps rare combinations slightly low
    with pytest.raises(ValueError):
        predict_calendar_ridge(points[:20], horizon_days=7)


def test_calendar_effects_recover_the_pattern_in_the_history() -> None:
    from backend.app.ml.calendar_regression import calendar_effects

    start = date(2026, 7, 2)
    days = [start + timedelta(days=i) for i in range(180)]
    points = [
        DailySeriesPoint(d, round(40 * (1.5 if d.weekday() == 3 else 1) * (1.2 if d.day <= 7 else 1)), 0, 0, 0)
        for d in days
    ]
    effects = dict(calendar_effects(points))
    assert max(effects, key=effects.get) == "THURSDAY" and effects["THURSDAY"] > 0.3
    assert 0.1 < effects["EARLY_MONTH"] < 0.25
    assert abs(effects["LATE_MONTH"]) < 0.05
    assert "PUBLIC_HOLIDAY" in effects


def test_insight_requests_wait_for_their_turn_and_reuse_a_finished_report(monkeypatch) -> None:
    import asyncio

    from backend.app.api.v1 import item_insights as api

    monkeypatch.setattr(api, "_reports", api.OrderedDict())
    runs = []

    def build():
        runs.append(1)
        return {"n": len(runs)}

    async def request(key):
        async with api._analysis_turn():
            return await api._cached_report(key, build)

    async def scenario():
        monkeypatch.setattr(api, "_capacity", asyncio.Semaphore(1))
        same = await asyncio.gather(*(request(("tenant-a",)) for _ in range(4)))
        assert same == [{"n": 1}] * 4
        assert await request(("tenant-b",)) == {"n": 2}
        monkeypatch.setattr(api, "_CAPACITY_WAIT_SECONDS", 0.01)
        async with api._analysis_turn():
            with pytest.raises(HTTPException) as busy:
                await request(("tenant-a",))
        assert busy.value.status_code == 503

    asyncio.run(scenario())


def test_no_discount_advice_agrees_with_the_recent_sales() -> None:
    from types import SimpleNamespace

    from backend.app.ml.promo_recommender import _organic_reason_ar

    def advice(recent: int, prior: int) -> str:
        return _organic_reason_ar(
            SimpleNamespace(canonical_name_ar="فتة", recent_30d_quantity=recent, prior_30d_quantity=prior)
        )

    assert "انخفضت" in advice(107, 157) and "مستقر" not in advice(107, 157)
    assert "مستقرة" in advice(150, 157)
    assert "ارتفعت" in advice(200, 157)
    assert "مستقرة" in advice(5, 0)
