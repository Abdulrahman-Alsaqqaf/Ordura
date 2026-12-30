"""Authenticated branch-scoped WS4 insights & Partner Commercial Scorecard endpoints."""
from __future__ import annotations

import asyncio
from collections import OrderedDict, defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, require_tenant_dashboard_user
from backend.app.core.rls import clear_rls_context
from backend.app.ml.contracts import (
    BranchRecord,
    MenuItemRecord,
    OrderItemRecord,
    OrderRecord,
    PartnerRecord,
    TenantAnalyticsDataset,
)
from backend.app.ml.item_insights import BASELINE_MODEL_NAME, summarize_branch_insights
from backend.app.models.branch_partner_mapping import BranchPartnerMapping
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.menu_models import MenuItem
from backend.app.models.order_models import Order, OrderItem
from backend.app.models.order_ops_models import OrderOperationsState
from backend.app.models.partner_integration import Integration
from backend.app.schemas.insights import (
    BranchDaypartInsightsResponse,
    BranchItemInsightsResponse,
    ForecastEvaluationSummaryDTO,
    PartnerCommercialScorecardResponse,
)
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.services.daypart_forecast_service import (
    DaypartForecastAccessDeniedError,
    DaypartForecastCapacityError,
    DaypartForecastService,
    default_daypart_forecast_service,
)
from backend.app.services.partner_scorecard_service import (
    PartnerScorecardAccessDeniedError,
    PartnerScorecardService,
    default_partner_scorecard_service,
)
from backend.app.services.permission_service import PermissionDeniedError, default_permission_service

router = APIRouter()
YEMEN_TIMEZONE = timezone(timedelta(hours=3))
ADEN = YEMEN_TIMEZONE
# One analysis runs at a time so the small API instance stays responsive. Others wait for their turn.
_capacity = asyncio.Semaphore(1)
_CAPACITY_WAIT_SECONDS = 25.0
# Finished reports by exact input (tenant and branch included), so an unchanged branch is analysed once.
_reports: OrderedDict[tuple, dict] = OrderedDict()
_MAX_REPORTS = 14


@asynccontextmanager
async def _analysis_turn():
    try:
        await asyncio.wait_for(_capacity.acquire(), _CAPACITY_WAIT_SECONDS)
    except TimeoutError:
        raise HTTPException(503, "Analytics busy", headers={"Retry-After": "5"}) from None
    try:
        yield
    finally:
        _capacity.release()


async def _cached_report(key: tuple, build) -> dict:
    if key in _reports:
        _reports.move_to_end(key)
        return _reports[key]
    report = _reports[key] = await asyncio.to_thread(build)
    while len(_reports) > _MAX_REPORTS:
        _reports.popitem(last=False)
    return report


def get_partner_scorecard_service() -> PartnerScorecardService:
    """FastAPI dependency returning active PartnerScorecardService (overridable in tests)."""
    return default_partner_scorecard_service


def get_daypart_forecast_service() -> DaypartForecastService:
    """FastAPI dependency returning active DaypartForecastService (overridable in tests)."""
    return default_daypart_forecast_service


def _build_eligible_item_insights_query(
    *,
    tenant_id: UUID,
    branch_id: UUID,
    start_dt: datetime,
    now_dt: datetime,
):
    """
    Builds the tenant/branch-scoped Live Item Insights query aligned with Daypart Forecasting,
    Partner Scorecard, and `training.scope()`:
    - Integration belongs to the exact same tenant and `Integration.is_active = true`.
    - Associated `DeliveryPartner.is_active = true`.
    - Active `BranchPartnerMapping` exists for exact `(tenant_id, integration_id, branch_id)`
      via `EXISTS` (never duplicates order rows even with multiple active mappings).
    - Preserves tenant, branch, currency (`YER`), non-cancelled, `HANDED_TO_COURIER`,
      date-window, and active `MenuItem` filters.
    """
    active_branch_link = (
        select(BranchPartnerMapping.id)
        .where(
            BranchPartnerMapping.tenant_id == Integration.tenant_id,
            BranchPartnerMapping.integration_id == Integration.id,
            BranchPartnerMapping.branch_id == branch_id,
            BranchPartnerMapping.is_active.is_(True),
        )
        .exists()
    )
    return (
        select(
            Order.id.label("id"),
            Order.placed_at.label("placed_at"),
            Order.source_id.label("source_id"),
            Order.integration_id.label("integration_id"),
            Order.status.label("status"),
            OrderItem.id.label("line_id"),
            OrderItem.line_no.label("line_no"),
            OrderItem.quantity.label("quantity"),
            OrderItem.unit_price.label("unit_price"),
            OrderItem.line_total.label("line_total"),
            MenuItem.id.label("menu_id"),
            MenuItem.internal_sku.label("internal_sku"),
            MenuItem.canonical_name_ar.label("canonical_name_ar"),
            MenuItem.category.label("category"),
        )
        .join(
            OrderOperationsState,
            (OrderOperationsState.tenant_id == Order.tenant_id)
            & (OrderOperationsState.order_id == Order.id),
        )
        .join(
            Integration,
            (Integration.tenant_id == Order.tenant_id)
            & (Integration.id == Order.integration_id),
        )
        .join(
            DeliveryPartner,
            DeliveryPartner.id == Integration.source_id,
        )
        .join(
            OrderItem,
            (OrderItem.tenant_id == Order.tenant_id)
            & (OrderItem.order_id == Order.id),
        )
        .join(
            MenuItem,
            (MenuItem.tenant_id == OrderItem.tenant_id)
            & (MenuItem.id == OrderItem.menu_item_id),
        )
        .where(
            Order.tenant_id == tenant_id,
            Order.branch_id == branch_id,
            Order.currency == "YER",
            Order.placed_at >= start_dt,
            Order.placed_at <= now_dt,
            OrderOperationsState.tenant_id == tenant_id,
            OrderOperationsState.operational_status == "HANDED_TO_COURIER",
            Order.status != "CANCELLED",
            Integration.tenant_id == tenant_id,
            Integration.is_active.is_(True),
            DeliveryPartner.is_active.is_(True),
            active_branch_link,
            OrderItem.tenant_id == tenant_id,
            MenuItem.tenant_id == tenant_id,
            MenuItem.is_active.is_(True),
        )
        .order_by(Order.placed_at.asc(), Order.id.asc(), OrderItem.line_no.asc())
        .limit(12001)
    )


@router.get(
    "/items",
    response_model=BranchItemInsightsResponse,
    status_code=status.HTTP_200_OK,
    summary="Get branch-scoped item demand forecasts, menu intelligence, and MAE/WAPE evaluation",
)
async def item_insights(
    branch_id: UUID,
    include_training: bool = False,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
) -> BranchItemInsightsResponse:
    if principal.role not in {"RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"}:
        await clear_rls_context(db)
        raise HTTPException(403, "Restaurant dashboard role required")
    try:
        await default_permission_service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key="orders.read",
            branch_id=branch_id,
        )
    except PermissionDeniedError as exc:
        await clear_rls_context(db)
        raise HTTPException(403, "Branch access denied") from exc
    now_utc = datetime.now(timezone.utc)
    # Models only see complete days: a half-finished today would look like a collapse in demand.
    today = now_utc.astimezone(YEMEN_TIMEZONE).date()
    today_utc = datetime.combine(today, datetime.min.time(), YEMEN_TIMEZONE).astimezone(timezone.utc)
    end = today - timedelta(days=1)
    start = end - timedelta(days=179)
    start_utc = datetime.combine(start, datetime.min.time(), YEMEN_TIMEZONE).astimezone(timezone.utc)
    args = {"tenant": principal.tenant_id, "branch": branch_id}
    branch = (
        await db.execute(
            text(
                """
        SELECT name, code, city FROM branches
        WHERE tenant_id=:tenant AND id=:branch AND is_active
    """
            ),
            args,
        )
    ).mappings().one_or_none()
    if not branch:
        await clear_rls_context(db)
        raise HTTPException(403, "Branch access denied")
    async with _analysis_turn():
        eligible_stmt = _build_eligible_item_insights_query(
            tenant_id=principal.tenant_id,
            branch_id=branch_id,
            start_dt=start_utc,
            now_dt=today_utc - timedelta(microseconds=1),
        )
        rows = (await db.execute(eligible_stmt)).mappings().all()
        if len(rows) > 12000 or len({r["menu_id"] for r in rows}) > 150:
            raise HTTPException(422, "Branch exceeds interactive analysis capacity")
        archive = ()
        training_archive_bounds = None
        training_archive_end = None
        if include_training:
            from backend.app.services import training_history as training

            if await training.scope(db, principal, branch_id):
                archive = tuple(training.samples(principal.tenant_id).values())
                training_archive_bounds = training.archive_date_bounds()
                training_archive_end = training_archive_bounds[1]
        key = (
            str(principal.tenant_id), str(branch_id), tuple(branch.values()), end, training_archive_bounds,
            sha256(repr([tuple(row.values()) for row in rows]).encode()).digest(),
        )
        payload = await _cached_report(
            key,
            lambda: _analyze(
                rows, str(principal.tenant_id), str(branch_id), branch, start, end,
                archive, training_archive_end, training_archive_bounds,
            ),
        )
        return BranchItemInsightsResponse.model_validate(payload)


def _analyze(
    rows,
    tenant,
    bid,
    branch,
    start,
    end,
    archive=(),
    training_archive_end=None,
    training_archive_bounds=None,
):
    from backend.app.services import training_history as training

    archive_list = tuple(archive)
    archive_bounds = training_archive_bounds
    if archive_bounds is None and archive_list:
        local_dates = [training.to_yemen_local_date(row.placed_at) for row in archive_list]
        archive_bounds = (
            min(local_dates),
            training_archive_end if training_archive_end is not None else max(local_dates),
        )

    in_window_archive = []
    if archive_bounds is not None:
        for row in archive_list:
            local = training.to_yemen_local_date(row.placed_at)
            if not (start <= local <= end):
                continue
            if not training.is_within_archive_bounds(local, archive_bounds):
                continue
            in_window_archive.append((row, local))

    training_overlay_active = bool(archive_bounds is not None and in_window_archive)

    grouped = defaultdict(list)
    for r in rows:
        grouped[str(r["id"])].append(r)

    menu, partners = {}, {}
    orders = []
    live_order_ids = set()
    latest_live_local_date = None
    for oid, lines in grouped.items():
        first = lines[0]
        placed = first["placed_at"]
        local_date = training.to_yemen_local_date(placed)
        # Deterministic non-overlapping temporal partition in combined mode:
        # SIM is authoritative within `[archive_start, archive_end]` (Yemen local dates, inclusive);
        # Live is included strictly outside that interval (Live inside archive stays available in `connected`).
        if training_overlay_active and not training.should_include_live_in_combined(
            local_date, archive_bounds
        ):
            continue
        for r in lines:
            mid, source = str(r["menu_id"]), str(r["source_id"])
            menu[mid] = MenuItemRecord(
                mid, tenant, r["internal_sku"], r["canonical_name_ar"], None, r["category"], True
            )
            partners[source] = PartnerRecord(source, source, source)
        items = tuple(
            OrderItemRecord(
                str(r["line_id"]),
                tenant,
                oid,
                r["line_no"],
                None,
                r["canonical_name_ar"],
                round(r["unit_price"]),
                r["quantity"],
                round(r["line_total"]),
                str(r["menu_id"]),
            )
            for r in lines
        )
        total = sum(i.line_total_yer for i in items)
        live_order_ids.add(oid)
        if latest_live_local_date is None or local_date > latest_live_local_date:
            latest_live_local_date = local_date
        placed_utc = (
            placed.astimezone(timezone.utc)
            if placed.tzinfo is not None
            else placed.replace(tzinfo=timezone.utc)
        )
        orders.append(
            OrderRecord(
                oid,
                tenant,
                bid,
                str(first["source_id"]),
                str(first["integration_id"]),
                oid,
                placed_utc,
                local_date,
                first["status"],
                "YER",
                total,
                total,
                0,
                0,
                0,
                False,
                items,
                "HANDED_TO_COURIER",
                True,
            )
        )
    # Keep a single series per SKU even when the connected catalog uses different UUIDs.
    by_sku = {m.internal_sku: mid for mid, m in menu.items()}
    if training_overlay_active:
        for row, local in in_window_archive:
            oid, source = str(row.id), row.source_code
            if oid in live_order_ids:
                continue
            partners.setdefault(source, PartnerRecord(source, source, source))
            lines = []
            for n, (m, qty) in enumerate(row.lines, 1):
                mid = by_sku.setdefault(m["sku"], m["id"])
                if mid not in menu:
                    menu[mid] = MenuItemRecord(mid, tenant, m["sku"], m["name"], None, m["category"], True)
                lines.append(
                    OrderItemRecord(
                        f"{oid}-{n}",
                        tenant,
                        oid,
                        n,
                        m["sku"],
                        m["name"],
                        m["price_yer"],
                        qty,
                        qty * m["price_yer"],
                        mid,
                    )
                )
            orders.append(
                OrderRecord(
                    oid,
                    tenant,
                    bid,
                    source,
                    source,
                    row.external_order_id,
                    row.placed_at,
                    local,
                    "DELIVERED",
                    "YER",
                    row.total_amount,
                    row.total_amount - 550,
                    0,
                    550,
                    0,
                    False,
                    tuple(lines),
                    "HANDED_TO_COURIER",
                    True,
                )
            )
    if not orders:
        empty_eval = ForecastEvaluationSummaryDTO(
            status="INSUFFICIENT_DATA",
            winning_model=BASELINE_MODEL_NAME,
            baseline_model=BASELINE_MODEL_NAME,
            mae=None,
            wape=None,
            baseline_mae=None,
            baseline_wape=None,
            beats_baseline=None,
            evaluated_points=0,
            confidence_level="INSUFFICIENT_DATA",
            insufficient_data_reason=(
                "لا توجد طلبات مسلّمة مرتبطة بأصناف نشطة خلال نافذة 180 يومًا."
            ),
            data_freshness_at=None,
            rationale="لا توجد بيانات كافية لتقييم النماذج.",
        )
        return {
            "through": end.isoformat(),
            "orders": 0,
            "data_freshness_at": None,
            "evaluation": empty_eval.model_dump(),
            "items": [],
        }

    effective_archive_end = archive_bounds[1] if training_overlay_active and archive_bounds is not None else None
    dataset = TenantAnalyticsDataset(
        tenant,
        branch["name"],
        tenant,
        (bid,),
        start,
        end,
        {bid: BranchRecord(bid, tenant, branch["name"], branch["code"], branch["city"], True)},
        partners,
        menu,
        tuple(orders),
    )
    summary = summarize_branch_insights(
        dataset,
        training_archive_end=effective_archive_end,
        latest_live_local_date=latest_live_local_date,
    )
    return {
        "through": end.isoformat(),
        "orders": len(orders),
        "data_freshness_at": summary["data_freshness_at"],
        "evaluation": summary["evaluation"],
        "includes_simulated_orders": training_overlay_active,
        "orders_forecast": summary["orders_forecast"],
        "items": summary["items"],
    }


@router.get(
    "/partner-scorecard",
    response_model=PartnerCommercialScorecardResponse,
    status_code=status.HTTP_200_OK,
    summary="Get branch-scoped partner commercial scorecard and unsettled balance aging",
    description=(
        "Compares active delivery partners within the exact same branch and local Asia/Aden "
        "window using pure Decimal arithmetic (excluding delivery fees and cancelled orders). "
        "Strictly restricted to RESTAURANT_ADMIN / authorized settlements.read users; "
        "CASHIER and PLATFORM_SUPER_ADMIN receive 403 Forbidden. Unsettled balance aging "
        "never mixes SIM training orders."
    ),
    responses={
        401: {"description": "Missing or invalid Bearer JWT."},
        403: {"description": "Forbidden role (CASHIER / PLATFORM_SUPER_ADMIN) or missing settlements.read."},
        422: {"description": "Invalid branch_id or days query parameter."},
    },
)
async def partner_scorecard(
    branch_id: UUID = Query(..., description="Target active branch UUID within authenticated tenant."),
    days: int = Query(default=30, ge=7, le=180, description="Lookback window in local Asia/Aden days."),
    include_training: bool = Query(
        default=False,
        description="Optional training overlay for commercial metrics only (never included in aging).",
    ),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: PartnerScorecardService = Depends(get_partner_scorecard_service),
) -> PartnerCommercialScorecardResponse:
    try:
        return await service.get_partner_scorecard(
            db,
            principal=principal,
            branch_id=branch_id,
            days=days,
            include_training=include_training,
        )
    except PartnerScorecardAccessDeniedError as exc:
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from None


@router.get(
    "/dayparts",
    response_model=BranchDaypartInsightsResponse,
    status_code=status.HTTP_200_OK,
    summary="Get branch-scoped Asia/Aden daypart demand forecasts and channel demand comparison",
    description=(
        "Computes 5 standard Asia/Aden operational daypart demand forecasts (MORNING, LUNCH, "
        "AFTERNOON, DINNER, LATE_NIGHT) using SeasonalNaive(7) with out-of-sample MAE/WAPE "
        "(never MAPE), explicit INACTIVE_WINDOW / INSUFFICIENT_DATA abstention, top items per "
        "daypart, and same-branch same-window delivery channel demand comparison. Strictly "
        "restricted to RESTAURANT_ADMIN and authorized BRANCH_SUPERVISOR with orders.read; "
        "CASHIER and PLATFORM_SUPER_ADMIN receive 403 Forbidden."
    ),
    responses={
        401: {"description": "Missing or invalid Bearer JWT."},
        403: {"description": "Forbidden role (CASHIER / PLATFORM_SUPER_ADMIN) or missing orders.read on branch."},
        422: {"description": "Invalid branch_id, horizon_days, or branch exceeds interactive capacity."},
        503: {"description": "Analytics busy; retry after short delay."},
    },
)
async def daypart_insights(
    branch_id: UUID = Query(..., description="Target active branch UUID within authenticated tenant."),
    horizon_days: int = Query(
        default=7,
        ge=1,
        le=14,
        description="Forecast horizon in days (1..14, default 7).",
    ),
    include_training: bool = Query(
        default=False,
        description="Optional read-only training overlay for authorized Sanaa training admins.",
    ),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: DaypartForecastService = Depends(get_daypart_forecast_service),
) -> BranchDaypartInsightsResponse:
    if principal.role not in {"RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"}:
        await clear_rls_context(db)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Daypart insights require RESTAURANT_ADMIN or BRANCH_SUPERVISOR role.",
        )
    async with _analysis_turn():
        try:
            return await service.get_daypart_insights(
                db,
                principal=principal,
                branch_id=branch_id,
                horizon_days=horizon_days,
                include_training=include_training,
            )
        except DaypartForecastAccessDeniedError as exc:
            await clear_rls_context(db)
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from None
        except DaypartForecastCapacityError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from None
