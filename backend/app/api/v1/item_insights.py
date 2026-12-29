"""Authenticated branch-scoped WS4 insights & Partner Commercial Scorecard endpoints."""
from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text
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
_capacity = asyncio.Semaphore(1)


def get_partner_scorecard_service() -> PartnerScorecardService:
    """FastAPI dependency returning active PartnerScorecardService (overridable in tests)."""
    return default_partner_scorecard_service


def get_daypart_forecast_service() -> DaypartForecastService:
    """FastAPI dependency returning active DaypartForecastService (overridable in tests)."""
    return default_daypart_forecast_service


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
    end = datetime.now(ADEN).date()
    start = end - timedelta(days=179)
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
    if _capacity.locked():
        raise HTTPException(503, "Analytics busy", headers={"Retry-After": "5"})
    async with _capacity:
        rows = (
            await db.execute(
                text(
                    """
            SELECT o.id, o.placed_at, o.source_id, o.integration_id, o.status,
                   i.id AS line_id, i.line_no, i.quantity, i.unit_price, i.line_total,
                   m.id AS menu_id, m.internal_sku, m.canonical_name_ar, m.category
            FROM orders o
            JOIN order_operations_states s ON s.order_id=o.id AND s.tenant_id=o.tenant_id
            JOIN order_items i ON i.order_id=o.id AND i.tenant_id=o.tenant_id
            JOIN menu_items m ON m.id=i.menu_item_id AND m.tenant_id=i.tenant_id
            WHERE o.tenant_id=:tenant AND o.branch_id=:branch AND o.currency='YER'
              AND o.placed_at >= :start AND o.placed_at <= :now
              AND s.operational_status='HANDED_TO_COURIER' AND o.status <> 'CANCELLED'
              AND m.is_active
            ORDER BY o.placed_at, o.id, i.line_no LIMIT 12001
        """
                ),
                {
                    **args,
                    "start": datetime.combine(start, datetime.min.time(), ADEN),
                    "now": datetime.now(ADEN),
                },
            )
        ).mappings().all()
        if len(rows) > 12000 or len({r["menu_id"] for r in rows}) > 150:
            raise HTTPException(422, "Branch exceeds interactive analysis capacity")
        archive = ()
        training_archive_end = None
        if include_training:
            from backend.app.services import training_history as training

            if await training.scope(db, principal, branch_id):
                archive = training.samples(principal.tenant_id).values()
                _, training_archive_end = training.archive_date_bounds()
        payload = await asyncio.to_thread(
            _analyze,
            rows,
            str(principal.tenant_id),
            str(branch_id),
            branch,
            start,
            end,
            archive,
            training_archive_end,
        )
        return BranchItemInsightsResponse.model_validate(payload)


def _analyze(rows, tenant, bid, branch, start, end, archive=(), training_archive_end=None):
    menu, partners, grouped = {}, {}, defaultdict(list)
    for r in rows:
        mid, source = str(r["menu_id"]), str(r["source_id"])
        menu[mid] = MenuItemRecord(
            mid, tenant, r["internal_sku"], r["canonical_name_ar"], None, r["category"], True
        )
        partners[source] = PartnerRecord(source, source, source)
        grouped[str(r["id"])].append(r)
    orders = []
    live_local_dates = set()
    live_order_ids = set()
    latest_live_local_date = None
    for oid, lines in grouped.items():
        first = lines[0]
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
        placed = first["placed_at"]
        local_date = placed.astimezone(YEMEN_TIMEZONE).date()
        live_local_dates.add(local_date)
        live_order_ids.add(oid)
        if latest_live_local_date is None or local_date > latest_live_local_date:
            latest_live_local_date = local_date
        orders.append(
            OrderRecord(
                oid,
                tenant,
                bid,
                str(first["source_id"]),
                str(first["integration_id"]),
                oid,
                placed.astimezone(timezone.utc),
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
    archive_max_local = None
    for row in archive:
        local = row.placed_at.astimezone(YEMEN_TIMEZONE).date()
        if archive_max_local is None or local > archive_max_local:
            archive_max_local = local
        if not start <= local <= end:
            continue
        oid, source = str(row.id), row.source_code
        # Temporal non-duplication rule: Live supersedes SIM on overlapping local dates.
        if local in live_local_dates or oid in live_order_ids:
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

    effective_archive_end = training_archive_end or archive_max_local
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
    if _capacity.locked():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Analytics busy",
            headers={"Retry-After": "5"},
        )
    async with _capacity:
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
