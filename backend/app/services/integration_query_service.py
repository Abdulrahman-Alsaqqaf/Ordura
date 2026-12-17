"""
ORDURA Active Partner Integration Read Query Service (Pre-Phase 3 Gate — Slice 4).

Implements tenant-isolated, read-only lookup of active delivery partner integrations
powering `GET /api/v1/integrations/active`.

Security & Architectural Guardrails:
- Pure read-only service layer: ZERO `fastapi` or `starlette` imports, ZERO imports from
  `adapters`, `workers`, `intake_service`, or `order_management_service`.
- Explicitly enforces transaction-local single-tenant RLS context
  (`ordura.is_platform_admin = 'false'` and `ordura.current_tenant_id = str(principal.tenant_id)`)
  under direct `ordura_app` without ever executing `SET ROLE` or `SET LOCAL ROLE`.
- Explicit 5-column projection over `public.integrations` JOIN `public.delivery_partners` ONLY:
  NEVER joins `source_configs` or `partner_api_credentials`, NEVER selects `adapter_name`,
  `clock_skew_suspected`, credentials, or secret metadata, and NEVER serializes ORM entities.
- Requires both `integrations.is_active = true` AND `delivery_partners.is_active = true`.
- Deterministic ordering: `(delivery_partners.code ASC, integrations.id ASC)`.
- Zero bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

from typing import Any, Mapping
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.exceptions import OrduraDomainError
from backend.app.core.rls import (
    SETTING_PLATFORM_ADMIN,
    set_config_param,
    set_tenant_context,
    switch_to_app_role,
)
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.partner_integration import Integration
from backend.app.schemas.integration import ActiveIntegrationSummaryDTO
from backend.app.schemas.order import (
    TENANT_DASHBOARD_ALLOWED_ROLES,
    TenantDashboardPrincipal,
)


class IntegrationAccessDeniedError(OrduraDomainError):
    """Raised when a caller lacks tenant dashboard authorization for integration reads (HTTP 403)."""

    default_reason_code: str = "INTEGRATION_ACCESS_DENIED"


def _validate_principal(principal: TenantDashboardPrincipal) -> None:
    """Fail-closed role check guaranteeing only authorized tenant dashboard principals proceed."""
    if not isinstance(principal, TenantDashboardPrincipal):
        raise IntegrationAccessDeniedError(
            "Authenticated tenant dashboard principal is required."
        )
    if principal.role not in TENANT_DASHBOARD_ALLOWED_ROLES:
        raise IntegrationAccessDeniedError(
            "Operation not permitted. Required role: RESTAURANT_ADMIN, BRANCH_SUPERVISOR."
        )


async def _ensure_tenant_read_context(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    verify_role: bool = False,
) -> None:
    """
    Guarantees an active transaction with strict single-tenant RLS settings
    (`ordura.is_platform_admin = 'false'` and `ordura.current_tenant_id = str(tenant_id)`).
    NEVER executes `SET ROLE` or `SET LOCAL ROLE`.
    """
    if not db.in_transaction():
        await db.begin()
    if verify_role:
        await switch_to_app_role(db)
    await set_config_param(db, SETTING_PLATFORM_ADMIN, "false")
    await set_tenant_context(db, tenant_id, enforce_role=False)


def _row_to_active_integration_dto(row: Mapping[str, Any]) -> ActiveIntegrationSummaryDTO:
    """Maps an explicit SQL row projection into the allowlisted ActiveIntegrationSummaryDTO."""
    return ActiveIntegrationSummaryDTO(
        integration_id=row["integration_id"],
        source_id=row["source_id"],
        source_code=row["source_code"],
        source_name=row["source_name"],
        is_active=bool(row["is_active"]),
    )


class IntegrationQueryService:
    """
    Read-only query service for listing active tenant delivery partner integrations.
    All queries execute under `ordura_app` with strict transaction-local tenant RLS.
    """

    async def list_active_integrations(
        self,
        db: AsyncSession,
        principal: TenantDashboardPrincipal,
        *,
        verify_role: bool = False,
    ) -> list[ActiveIntegrationSummaryDTO]:
        """
        Lists all active integrations belonging strictly to `principal.tenant_id` whose
        referenced `delivery_partners` source is also active, ordered deterministically by
        `(delivery_partners.code ASC, integrations.id ASC)`.
        """
        _validate_principal(principal)
        await _ensure_tenant_read_context(db, principal.tenant_id, verify_role=verify_role)

        stmt = (
            select(
                Integration.id.label("integration_id"),
                Integration.source_id.label("source_id"),
                DeliveryPartner.code.label("source_code"),
                DeliveryPartner.name.label("source_name"),
                Integration.is_active.label("is_active"),
            )
            .select_from(Integration)
            .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
            .where(
                Integration.tenant_id == principal.tenant_id,
                Integration.is_active.is_(True),
                DeliveryPartner.is_active.is_(True),
            )
            .order_by(DeliveryPartner.code.asc(), Integration.id.asc())
        )

        rows = (await db.execute(stmt)).mappings().all()
        return [_row_to_active_integration_dto(row) for row in rows]


default_integration_query_service = IntegrationQueryService()

__all__ = [
    "IntegrationAccessDeniedError",
    "IntegrationQueryService",
    "default_integration_query_service",
]
