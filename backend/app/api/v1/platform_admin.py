"""
Read-only platform administration (`/api/v1/admin`), for `PLATFORM_SUPER_ADMIN` only.

It reads the tables that the database already opens to the platform context: restaurants, branches, users,
integrations and security events. Orders, sales and settlements stay closed to this role, and nothing here
returns names or emails of people, credentials, or signing keys.
"""
from collections import Counter, defaultdict

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db, require_roles
from backend.app.models.branch import Branch
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.partner_integration import Integration
from backend.app.models.security_audit_log import SecurityAuditLog
from backend.app.models.tenant import Tenant
from backend.app.models.user import User
from backend.app.schemas.platform_admin import (
    PlatformAuditEventDTO,
    PlatformBranchDTO,
    PlatformConnectedAppDTO,
    PlatformOverviewDTO,
    PlatformRestaurantDTO,
)

router = APIRouter(dependencies=[Depends(require_roles("PLATFORM_SUPER_ADMIN"))])


@router.get("/overview", response_model=PlatformOverviewDTO,
            summary="Restaurants, branches, connected apps and user counts")
async def get_platform_overview(db: AsyncSession = Depends(get_db)) -> PlatformOverviewDTO:
    tenants = (await db.scalars(select(Tenant).order_by(Tenant.name))).all()
    branches, apps, users = defaultdict(list), defaultdict(list), defaultdict(Counter)
    for row in await db.scalars(select(Branch).order_by(Branch.name)):
        branches[row.tenant_id].append(PlatformBranchDTO(
            id=row.id, name=row.name, code=row.code, district=row.district, is_active=row.is_active))
    for tenant_id, active, code, name in await db.execute(
            select(Integration.tenant_id, Integration.is_active, DeliveryPartner.code, DeliveryPartner.name)
            .join(DeliveryPartner, DeliveryPartner.id == Integration.source_id)
            .order_by(DeliveryPartner.code)):
        apps[tenant_id].append(PlatformConnectedAppDTO(source_code=code, source_name=name, is_active=active))
    for tenant_id, role, count in await db.execute(
            select(User.tenant_id, User.role, func.count())
            .where(User.is_active, User.tenant_id.is_not(None)).group_by(User.tenant_id, User.role)):
        users[tenant_id][role] = count
    return PlatformOverviewDTO(restaurants=[
        PlatformRestaurantDTO(
            id=t.id, name=t.name, is_active=t.is_active, created_at=t.created_at,
            branches=branches[t.id], apps=apps[t.id], active_users_by_role=dict(users[t.id]))
        for t in tenants])


@router.get("/audit-events", response_model=list[PlatformAuditEventDTO],
            summary="Latest security events across the platform")
async def list_platform_audit_events(limit: int = Query(default=50, ge=1, le=200),
                                     db: AsyncSession = Depends(get_db)) -> list[PlatformAuditEventDTO]:
    rows = await db.execute(
        select(SecurityAuditLog.id, SecurityAuditLog.created_at, SecurityAuditLog.action,
               SecurityAuditLog.status, Tenant.name)
        .outerjoin(Tenant, Tenant.id == SecurityAuditLog.tenant_id)
        # Every open browser refreshes its session every few minutes; that would hide the real events.
        .where(SecurityAuditLog.action != "TOKEN_REFRESH")
        .order_by(SecurityAuditLog.created_at.desc()).limit(limit))
    return [PlatformAuditEventDTO(id=i, created_at=at, action=action, status=status, restaurant_name=name)
            for i, at, action, status, name in rows]
