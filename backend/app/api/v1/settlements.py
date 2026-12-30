"""
ORDURA Periodic Partner Settlements Endpoints (`/api/v1/settlements` — Slice S4).

Exposes 9 tenant/branch-scoped financial endpoints enforcing:
- Dynamic permissions (`settlements.read`, `settlements.create`, `settlements.approve`,
  `settlements.record_payment`) under direct `ordura_app` `FORCE RLS`.
- Optimistic `version` locking, `idempotency_key`, overpayment rejection, and zero double-claim.
- `security_audit_logs` records for all financial mutations.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.exc import IntegrityError
from backend.app.models.partner_integration import Integration
from backend.app.models.settlement_agreement import SettlementAgreement as Agreement
from backend.app.services.settlement_automation import next_close
import math
from typing import Literal, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, log_security_event, require_tenant_dashboard_user
from backend.app.models.settlement_models import Settlement
from backend.app.schemas.common import PaginatedResponse
from backend.app.schemas.order import MoneyDecimal, TenantDashboardPrincipal
from backend.app.schemas.settlement import (
    ApproveSettlementRequest,
    CancelSettlementRequest,
    CreateSettlementRequest,
    EligibleOrdersPreviewResponse,
    RecordSettlementPaymentRequest,
    SettlementDetailDTO,
    SettlementMutationResponse,
    SettlementPeriodType,
    SettlementStatus,
    SettlementSummaryDTO,
)
from backend.app.services import training_history
from backend.app.services.permission_service import (
    OverrideRule,
    PermissionDeniedError,
    PermissionService,
    default_permission_service,
    evaluate_effective_permissions,
)
from backend.app.services.settlement_history import settlement_cycles
from backend.app.services.settlement_service import (
    SettlementBranchDeniedError,
    SettlementConflictError,
    SettlementNotFoundError,
    SettlementService,
    SettlementValidationError,
    default_settlement_service,
)

router = APIRouter()


def get_settlement_service() -> SettlementService:
    return default_settlement_service


def get_permission_service() -> PermissionService:
    return default_permission_service


def _meta(request: Request) -> tuple[Optional[str], Optional[str]]:
    return (request.client.host if request.client else None, request.headers.get("user-agent"))


async def _resolve_settlement_branch(
    db: AsyncSession, *, tenant_id: uuid.UUID, settlement_id: uuid.UUID
) -> uuid.UUID:
    bid = (
        await db.execute(
            select(Settlement.branch_id).where(
                Settlement.tenant_id == tenant_id,
                Settlement.id == settlement_id,
            )
        )
    ).scalar_one_or_none()
    if bid is None:
        raise SettlementNotFoundError("Settlement not found.")
    return bid


class AgreementInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    integration_id: uuid.UUID
    rate: Decimal = Field(ge=0, lt=100, decimal_places=2)
    day: int = Field(ge=0, le=31, strict=True)
    enabled: StrictBool
    version: int = Field(ge=0, strict=True)


class AgreementView(AgreementInput):
    period_start: datetime
    period_end: datetime


async def _authorize_agreements(db, principal):
    if principal.role != "RESTAURANT_ADMIN":
        raise HTTPException(403, "Restaurant administrator required")
    try:
        await default_permission_service.assert_has_permission(
            db, tenant_id=principal.tenant_id, user_id=principal.user_id,
            role=principal.role, assigned_branch_ids=principal.assigned_branch_ids,
            permission_key="settlements.create")
    except PermissionDeniedError as exc:
        raise HTTPException(403, "Missing settlement permission") from exc


@router.get("/agreements", response_model=list[AgreementView])
async def get_agreements(principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
                         db: AsyncSession = Depends(get_db)):
    await _authorize_agreements(db, principal)
    return (await db.scalars(select(Agreement).where(Agreement.tenant_id == principal.tenant_id))).all()


class SettlementCycleDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ends_on: date
    orders_count: int
    gross_amount: MoneyDecimal
    commission_amount: MoneyDecimal
    net_amount: MoneyDecimal
    is_paid: bool


class PartnerSettlementCyclesDTO(BaseModel):
    """Payout cycles of one delivery app, newest first, from simulated orders (`data_mode`)."""

    model_config = ConfigDict(extra="forbid")
    integration_id: uuid.UUID
    source_code: str
    source_name: str
    rate: Decimal
    data_mode: Literal["training"] = "training"
    cycles: list[SettlementCycleDTO]


@router.get("/history", response_model=list[PartnerSettlementCyclesDTO],
            summary="Past payout cycles of the simulated operation under the current agreements")
async def get_settlement_history(principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
                                 db: AsyncSession = Depends(get_db)):
    await _authorize_agreements(db, principal)
    found = await training_history.scope(db, principal)
    if not found:
        return []
    rules = {rule.integration_id: rule for rule in await db.scalars(select(Agreement).where(
        Agreement.tenant_id == principal.tenant_id, Agreement.enabled.is_(True)))}
    rows = training_history.samples(principal.tenant_id).values()
    return [
        PartnerSettlementCyclesDTO(
            integration_id=partner.integration_id, source_code=code, source_name=partner.name, rate=rule.rate,
            cycles=settlement_cycles(rows, source_code=code, rate=rule.rate, day=rule.day,
                                     today=training_history.yemen_today()))
        for code, partner in found[1].items()
        if (rule := rules.get(partner.integration_id))
    ]


@router.put("/agreements", response_model=AgreementView)
async def save_agreement(body: AgreementInput, request: Request,
                         principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
                         db: AsyncSession = Depends(get_db)):
    await _authorize_agreements(db, principal)
    tid = principal.tenant_id
    if not await db.scalar(select(Integration.id).where(
            Integration.id == body.integration_id, Integration.tenant_id == tid, Integration.is_active)):
        raise HTTPException(404, "Integration unavailable")
    rule = await db.scalar(select(Agreement).where(
        Agreement.tenant_id == tid, Agreement.integration_id == body.integration_id
    ).with_for_update())
    now = datetime.now(timezone.utc)
    if (rule.version if rule else 0) != body.version:
        raise HTTPException(409, "Agreement changed")
    if rule and rule.enabled and rule.period_end <= now and body.enabled:
        raise HTTPException(409, "Previous period pending")
    if not rule:
        rule = Agreement(tenant_id=tid, integration_id=body.integration_id)
        db.add(rule)
    if not rule.enabled:
        rule.period_start = now
    rule.version = body.version + 1
    rule.editor_id = principal.user_id
    rule.enabled, rule.day, rule.rate = body.enabled, body.day, body.rate
    rule.period_end = next_close(now, body.day)
    ip, ua = _meta(request)
    try:
        await db.flush()
        result = AgreementView.model_validate(rule, from_attributes=True)
        await log_security_event(
            db, tenant_id=tid, actor_type="USER", actor_id=str(principal.user_id),
            action="SETTLEMENT_AGREEMENT_CHANGED", resource_type="settlement_agreement",
            resource_id=str(body.integration_id), status="SUCCESS", ip_address=ip,
            user_agent=ua, details=result.model_dump(mode="json"))
        await db.commit()
        return result
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "Agreement conflict") from exc


@router.get(
    "/eligible-orders",
    response_model=EligibleOrdersPreviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Preview eligible HANDED_TO_COURIER orders for a settlement period",
)
async def preview_eligible_orders(
    branch_id: uuid.UUID = Query(...),
    integration_id: uuid.UUID = Query(...),
    period_start: datetime = Query(...),
    period_end: datetime = Query(...),
    currency: Optional[str] = Query(default=None, min_length=3, max_length=3),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: SettlementService = Depends(get_settlement_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> EligibleOrdersPreviewResponse:
    try:
        # Allowed for users holding settlements.read OR settlements.create on target branch
        try:
            await perm_service.assert_has_permission(
                db,
                tenant_id=principal.tenant_id,
                user_id=principal.user_id,
                role=principal.role,
                assigned_branch_ids=principal.assigned_branch_ids,
                permission_key="settlements.read",
                branch_id=branch_id,
            )
        except PermissionDeniedError:
            await perm_service.assert_has_permission(
                db,
                tenant_id=principal.tenant_id,
                user_id=principal.user_id,
                role=principal.role,
                assigned_branch_ids=principal.assigned_branch_ids,
                permission_key="settlements.create",
                branch_id=branch_id,
            )
        resolved_currency, items, gross = await service.preview_eligible_orders(
            db,
            tenant_id=principal.tenant_id,
            branch_id=branch_id,
            integration_id=integration_id,
            period_start=period_start,
            period_end=period_end,
            currency=currency,
        )
        excluded_cancelled = await service.count_excluded_cancelled_orders(
            db,
            tenant_id=principal.tenant_id,
            branch_id=branch_id,
            integration_id=integration_id,
            period_start=period_start,
            period_end=period_end,
            currency=currency,
        )
    except (PermissionDeniedError, SettlementBranchDeniedError) as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except SettlementValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return EligibleOrdersPreviewResponse(
        branch_id=branch_id,
        integration_id=integration_id,
        currency=resolved_currency,
        period_start=period_start,
        period_end=period_end,
        orders_count=len(items),
        excluded_cancelled_count=excluded_cancelled,
        gross_sales_amount=gross,
        items=items,
    )


@router.get(
    "",
    response_model=PaginatedResponse[SettlementSummaryDTO],
    status_code=status.HTTP_200_OK,
    summary="List partner settlements scoped by tenant and branch permissions",
)
async def list_settlements(
    branch_id: Optional[uuid.UUID] = Query(default=None),
    integration_id: Optional[uuid.UUID] = Query(default=None),
    status_filter: Optional[SettlementStatus] = Query(default=None, alias="status"),
    period_type: Optional[SettlementPeriodType] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: SettlementService = Depends(get_settlement_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> PaginatedResponse[SettlementSummaryDTO]:
    try:
        allowed_branches: Optional[list[uuid.UUID]] = None
        if branch_id is None and principal.role in ("BRANCH_SUPERVISOR", "CASHIER"):
            overrides = await perm_service.load_user_overrides(
                db, tenant_id=principal.tenant_id, user_id=principal.user_id
            )
            rules = [
                OverrideRule(
                    permission_key=r.permission_key,
                    branch_id=r.branch_id,
                    is_granted=r.is_granted,
                )
                for r in overrides
            ]
            allowed_branches = [
                bid
                for bid in principal.assigned_branch_ids
                if "settlements.read"
                in evaluate_effective_permissions(
                    role=principal.role,
                    assigned_branch_ids=principal.assigned_branch_ids,
                    overrides=rules,
                    branch_id=bid,
                )
            ]
            if not allowed_branches:
                raise PermissionDeniedError("Missing required permission: settlements.read")
        else:
            await perm_service.assert_has_permission(
                db,
                tenant_id=principal.tenant_id,
                user_id=principal.user_id,
                role=principal.role,
                assigned_branch_ids=principal.assigned_branch_ids,
                permission_key="settlements.read",
                branch_id=branch_id,
            )
            if principal.role in ("BRANCH_SUPERVISOR", "CASHIER"):
                allowed_branches = [branch_id] if branch_id is not None else list(principal.assigned_branch_ids)

        items, total = await service.list_settlements(
            db,
            tenant_id=principal.tenant_id,
            allowed_branch_ids=allowed_branches,
            branch_id=branch_id,
            integration_id=integration_id,
            status=status_filter,
            period_type=period_type,
            page=page,
            page_size=page_size,
        )
    except PermissionDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 0
    return PaginatedResponse[SettlementSummaryDTO](
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post(
    "",
    response_model=SettlementMutationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a DRAFT periodic settlement claiming eligible HANDED_TO_COURIER orders",
)
async def create_settlement(
    body: CreateSettlementRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: SettlementService = Depends(get_settlement_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> SettlementMutationResponse:
    ip, ua = _meta(request)
    try:
        await perm_service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key="settlements.create",
            branch_id=body.branch_id,
        )
        if (body.idempotency_key or "").strip().startswith("auto:"):
            raise HTTPException(422, "Reserved idempotency key")
        detail, is_replay = await service.create_settlement(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            branch_id=body.branch_id,
            integration_id=body.integration_id,
            period_type=body.period_type,
            period_start=body.period_start,
            period_end=body.period_end,
            currency=body.currency,
            partner_deductions_amount=body.partner_deductions_amount,
            manual_adjustment_amount=body.manual_adjustment_amount,
            notes=body.notes,
            idempotency_key=body.idempotency_key,
        )
        if not is_replay:
            await log_security_event(
                db,
                tenant_id=principal.tenant_id,
                actor_type="USER",
                actor_id=str(principal.user_id),
                action="SETTLEMENT_CREATED",
                resource_type="settlement",
                resource_id=str(detail.id),
                status="SUCCESS",
                ip_address=ip,
                user_agent=ua,
                details={
                    "branch_id": str(detail.branch_id),
                    "integration_id": str(detail.integration_id),
                    "orders_count": detail.orders_count,
                    "due_amount": str(detail.due_amount),
                },
            )
        await db.commit()
    except PermissionDeniedError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except SettlementNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except SettlementConflictError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except SettlementValidationError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return SettlementMutationResponse(
        settlement=detail,
        idempotent_replay=is_replay,
        metadata={"permission_checked": "settlements.create"},
    )


@router.get(
    "/{settlement_id}",
    response_model=SettlementDetailDTO,
    status_code=status.HTTP_200_OK,
    summary="Get settlement header, claimed orders, payments, and audit timeline",
)
async def get_settlement_detail(
    settlement_id: uuid.UUID,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: SettlementService = Depends(get_settlement_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> SettlementDetailDTO:
    try:
        branch_id = await _resolve_settlement_branch(
            db, tenant_id=principal.tenant_id, settlement_id=settlement_id
        )
        await perm_service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key="settlements.read",
            branch_id=branch_id,
        )
        return await service.get_settlement_detail(
            db, tenant_id=principal.tenant_id, settlement_id=settlement_id
        )
    except SettlementNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.post(
    "/{settlement_id}/approve",
    response_model=SettlementMutationResponse,
    status_code=status.HTTP_200_OK,
    summary="Approve a DRAFT settlement for payment recording",
)
async def approve_settlement(
    settlement_id: uuid.UUID,
    body: ApproveSettlementRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: SettlementService = Depends(get_settlement_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> SettlementMutationResponse:
    ip, ua = _meta(request)
    try:
        branch_id = await _resolve_settlement_branch(
            db, tenant_id=principal.tenant_id, settlement_id=settlement_id
        )
        await perm_service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key="settlements.approve",
            branch_id=branch_id,
        )
        detail, is_replay = await service.approve_settlement(
            db,
            tenant_id=principal.tenant_id,
            settlement_id=settlement_id,
            actor_user_id=principal.user_id,
            expected_version=body.expected_version,
            notes=body.notes,
            idempotency_key=body.idempotency_key,
        )
        if not is_replay:
            await log_security_event(
                db,
                tenant_id=principal.tenant_id,
                actor_type="USER",
                actor_id=str(principal.user_id),
                action="SETTLEMENT_APPROVED",
                resource_type="settlement",
                resource_id=str(detail.id),
                status="SUCCESS",
                ip_address=ip,
                user_agent=ua,
                details={"branch_id": str(branch_id), "version_after": detail.version},
            )
        await db.commit()
    except SettlementNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionDeniedError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except SettlementConflictError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return SettlementMutationResponse(
        settlement=detail,
        idempotent_replay=is_replay,
        metadata={"permission_checked": "settlements.approve"},
    )


@router.post(
    "/{settlement_id}/payments",
    response_model=SettlementMutationResponse,
    status_code=status.HTTP_200_OK,
    summary="Record a partial or full payment against an APPROVED/PARTIALLY_PAID settlement",
)
async def record_settlement_payment(
    settlement_id: uuid.UUID,
    body: RecordSettlementPaymentRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: SettlementService = Depends(get_settlement_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> SettlementMutationResponse:
    ip, ua = _meta(request)
    try:
        branch_id = await _resolve_settlement_branch(
            db, tenant_id=principal.tenant_id, settlement_id=settlement_id
        )
        await perm_service.assert_has_permission(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            role=principal.role,
            assigned_branch_ids=principal.assigned_branch_ids,
            permission_key="settlements.record_payment",
            branch_id=branch_id,
        )
        detail, is_replay = await service.record_payment(
            db,
            tenant_id=principal.tenant_id,
            settlement_id=settlement_id,
            actor_user_id=principal.user_id,
            expected_version=body.expected_version,
            amount=body.amount,
            payment_reference=body.payment_reference,
            notes=body.notes,
            paid_at=body.paid_at,
            idempotency_key=body.idempotency_key,
        )
        if not is_replay:
            await log_security_event(
                db,
                tenant_id=principal.tenant_id,
                actor_type="USER",
                actor_id=str(principal.user_id),
                action="SETTLEMENT_PAYMENT_RECORDED",
                resource_type="settlement",
                resource_id=str(detail.id),
                status="SUCCESS",
                ip_address=ip,
                user_agent=ua,
                details={
                    "branch_id": str(branch_id),
                    "amount": str(body.amount),
                    "status_after": detail.status,
                    "version_after": detail.version,
                },
            )
        await db.commit()
    except SettlementNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionDeniedError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except SettlementConflictError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except SettlementValidationError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return SettlementMutationResponse(
        settlement=detail,
        idempotent_replay=is_replay,
        metadata={"permission_checked": "settlements.record_payment"},
    )


@router.post(
    "/{settlement_id}/cancel",
    response_model=SettlementMutationResponse,
    status_code=status.HTTP_200_OK,
    summary="Cancel an unpaid DRAFT or APPROVED settlement and release claimed orders",
)
async def cancel_settlement(
    settlement_id: uuid.UUID,
    body: CancelSettlementRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: SettlementService = Depends(get_settlement_service),
    perm_service: PermissionService = Depends(get_permission_service),
) -> SettlementMutationResponse:
    ip, ua = _meta(request)
    try:
        branch_id = await _resolve_settlement_branch(
            db, tenant_id=principal.tenant_id, settlement_id=settlement_id
        )
        try:
            await perm_service.assert_has_permission(
                db,
                tenant_id=principal.tenant_id,
                user_id=principal.user_id,
                role=principal.role,
                assigned_branch_ids=principal.assigned_branch_ids,
                permission_key="settlements.approve",
                branch_id=branch_id,
            )
            checked_perm = "settlements.approve"
        except PermissionDeniedError:
            await perm_service.assert_has_permission(
                db,
                tenant_id=principal.tenant_id,
                user_id=principal.user_id,
                role=principal.role,
                assigned_branch_ids=principal.assigned_branch_ids,
                permission_key="settlements.create",
                branch_id=branch_id,
            )
            checked_perm = "settlements.create"

        detail, is_replay = await service.cancel_settlement(
            db,
            tenant_id=principal.tenant_id,
            settlement_id=settlement_id,
            actor_user_id=principal.user_id,
            expected_version=body.expected_version,
            reason=body.reason,
            idempotency_key=body.idempotency_key,
        )
        if not is_replay:
            await log_security_event(
                db,
                tenant_id=principal.tenant_id,
                actor_type="USER",
                actor_id=str(principal.user_id),
                action="SETTLEMENT_CANCELLED",
                resource_type="settlement",
                resource_id=str(detail.id),
                status="SUCCESS",
                ip_address=ip,
                user_agent=ua,
                details={
                    "branch_id": str(branch_id),
                    "reason": body.reason.strip(),
                    "version_after": detail.version,
                },
            )
        await db.commit()
    except SettlementNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionDeniedError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except SettlementConflictError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except SettlementValidationError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return SettlementMutationResponse(
        settlement=detail,
        idempotent_replay=is_replay,
        metadata={"permission_checked": checked_perm},
    )
