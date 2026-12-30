"""
ORDURA Slice 6 (M3) Promotions Intelligence Endpoints (`/api/v1/promotions/*`).

Adds 3 RLS-isolated endpoints alongside existing S5 promotions routes (zero breaking changes):
- `POST /api/v1/promotions/guardrail-preview` (read/compute only — zero DB write)
- `POST /api/v1/promotions/{promotion_id}/freeze-baseline` (`RESTAURANT_ADMIN` only, idempotent)
- `GET  /api/v1/promotions/{promotion_id}/impact` (`Actual vs Frozen Pre-Promo Baseline`)

Strictly blocks `CASHIER` and `PLATFORM_SUPER_ADMIN` with `403` and calls `clear_rls_context(db)`.
"""

from __future__ import annotations

from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, log_security_event, require_tenant_dashboard_user
from backend.app.core.rls import clear_rls_context
from backend.app.schemas.order import TenantDashboardPrincipal
from backend.app.schemas.promo_intelligence import (
    FreezeBaselineRequest,
    FrozenBaselineSnapshotDTO,
    PromoGuardrailPreviewRequest,
    PromoGuardrailPreviewResponse,
    PromotionImpactResponse,
)
from backend.app.services.promo_intelligence_service import (
    PromoAccessDeniedError,
    PromoIntelligenceService,
    PromoNotFoundError,
    PromoValidationError,
    default_promo_intelligence_service,
)

router = APIRouter()


def get_promo_intelligence_service() -> PromoIntelligenceService:
    """FastAPI dependency returning active PromoIntelligenceService (overridable in tests)."""
    return default_promo_intelligence_service


def _meta(request: Request) -> tuple[Optional[str], Optional[str]]:
    return (request.client.host if request.client else None, request.headers.get("user-agent"))


async def _enforce_read_role(db: AsyncSession, principal: TenantDashboardPrincipal) -> None:
    if principal.role not in ("RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"):
        await clear_rls_context(db)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Promotions intelligence is restricted to RESTAURANT_ADMIN and BRANCH_SUPERVISOR.",
        )


@router.post(
    "/guardrail-preview",
    response_model=PromoGuardrailPreviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Preview conservative margin guardrail and partner capability matrix before creating a promotion",
    responses={
        401: {"description": "Missing or invalid Bearer JWT."},
        403: {"description": "Forbidden role (CASHIER/PLATFORM_SUPER_ADMIN) or unauthorized branch."},
        404: {"description": "Referenced items or integrations not found."},
    },
)
async def preview_promotion_guardrail(
    body: PromoGuardrailPreviewRequest,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: PromoIntelligenceService = Depends(get_promo_intelligence_service),
) -> PromoGuardrailPreviewResponse:
    await _enforce_role_or_clear(db, principal, ("RESTAURANT_ADMIN", "BRANCH_SUPERVISOR"))
    try:
        return await service.preview_guardrail(
            db,
            principal=principal,
            discount_type=body.discount_type,
            discount_value=body.discount_value,
            currency=body.currency,
            item_ids=body.item_ids,
            integration_ids=body.integration_ids,
            starts_at=body.starts_at,
            ends_at=body.ends_at,
            branch_id=body.branch_id,
        )
    except PromoAccessDeniedError as exc:
        await db.rollback()
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from None
    except PromoNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from None
    except PromoValidationError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from None


async def _enforce_role_or_clear(
    db: AsyncSession,
    principal: TenantDashboardPrincipal,
    allowed_roles: tuple[str, ...],
) -> None:
    if principal.role not in allowed_roles:
        await clear_rls_context(db)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Promotions intelligence requires role in {list(allowed_roles)}.",
        )


@router.post(
    "/{promotion_id}/freeze-baseline",
    response_model=FrozenBaselineSnapshotDTO,
    status_code=status.HTTP_200_OK,
    summary="Capture immutable Frozen Pre-Promo Baseline snapshot (idempotent, RESTAURANT_ADMIN only)",
    responses={
        401: {"description": "Missing or invalid Bearer JWT."},
        403: {"description": "Forbidden role (requires RESTAURANT_ADMIN)."},
        404: {"description": "Promotion not found."},
    },
)
async def freeze_promotion_baseline(
    promotion_id: uuid.UUID,
    body: FreezeBaselineRequest,
    request: Request,
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: PromoIntelligenceService = Depends(get_promo_intelligence_service),
) -> FrozenBaselineSnapshotDTO:
    await _enforce_role_or_clear(db, principal, ("RESTAURANT_ADMIN",))
    ip, ua = _meta(request)
    try:
        dto = await service.freeze_promotion_baseline(
            db,
            principal=principal,
            promotion_id=promotion_id,
            branch_id=body.branch_id,
            integration_id=body.integration_id,
            menu_item_id=body.menu_item_id,
            notes=body.notes,
        )
        if not dto.already_frozen:
            await log_security_event(
                db,
                tenant_id=principal.tenant_id,
                actor_type="USER",
                actor_id=str(principal.user_id),
                action="PROMOTION_BASELINE_FROZEN",
                resource_type="promotion_baseline_snapshot",
                resource_id=str(dto.id),
                status="SUCCESS",
                ip_address=ip,
                user_agent=ua,
                details={
                    "promotion_id": str(promotion_id),
                    "branch_id": str(body.branch_id),
                    "confidence_status": dto.confidence_status,
                },
            )
            await db.commit()
        return dto
    except PromoAccessDeniedError as exc:
        await db.rollback()
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from None
    except PromoNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from None
    except PromoValidationError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from None


@router.get(
    "/{promotion_id}/impact",
    response_model=PromotionImpactResponse,
    status_code=status.HTTP_200_OK,
    summary="Evaluate estimated campaign impact (Actual vs Frozen Pre-Promo Baseline, non-causal)",
    responses={
        401: {"description": "Missing or invalid Bearer JWT."},
        403: {"description": "Forbidden role (CASHIER/PLATFORM_SUPER_ADMIN) or unauthorized branch."},
        404: {"description": "Promotion not found."},
    },
)
async def get_promotion_impact(
    promotion_id: uuid.UUID,
    branch_id: Optional[uuid.UUID] = Query(default=None),
    principal: TenantDashboardPrincipal = Depends(require_tenant_dashboard_user),
    db: AsyncSession = Depends(get_db),
    service: PromoIntelligenceService = Depends(get_promo_intelligence_service),
) -> PromotionImpactResponse:
    await _enforce_read_role(db, principal)
    try:
        return await service.get_promotion_impact(
            db,
            principal=principal,
            promotion_id=promotion_id,
            branch_id=branch_id,
        )
    except PromoAccessDeniedError as exc:
        await db.rollback()
        await clear_rls_context(db)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from None
    except PromoNotFoundError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from None
