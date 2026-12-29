"""Close one elapsed Yemen billing window per agreement per pass."""
import asyncio
import calendar
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select, text

from backend.app.core.database import AsyncSessionLocal
from backend.app.core.rls import set_platform_admin_context, set_tenant_context
from backend.app.models.branch import Branch
from backend.app.models.partner_integration import Integration
from backend.app.models.settlement_agreement import SettlementAgreement as Agreement
from backend.app.models.tenant import Tenant
from backend.app.models.user import User
from backend.app.services.permission_service import default_permission_service
from backend.app.services.settlement_service import default_settlement_service

ADEN = timezone(timedelta(hours=3))
logger = logging.getLogger(__name__)


def next_close(start: datetime, day: int) -> datetime:
    """Exclusive midnight after day 1..31 (clamped), or after 15 and month-end for zero."""
    local = start.astimezone(ADEN).replace(hour=0, minute=0, second=0, microsecond=0)
    for _ in range(2):
        last = calendar.monthrange(local.year, local.month)[1]
        for cutoff in ([15, last] if not day else [min(day, last)]):
            if cutoff >= local.day:
                return local.replace(day=cutoff) + timedelta(days=1)
        local = local.replace(day=last) + timedelta(days=1)
    raise ValueError("Invalid settlement day")


def commission(amounts, rate: Decimal) -> Decimal:
    return sum(((amount * rate / 100).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
                for amount in amounts), Decimal("0.000"))


async def close_period(db, rule, now):
    if not rule.enabled or rule.period_end > now:
        return
    tid = rule.tenant_id
    editor = await db.scalar(select(User).where(
        User.tenant_id == tid, User.id == rule.editor_id, User.is_active,
        User.role == "RESTAURANT_ADMIN"))
    if not editor:
        raise ValueError("Inactive authorizer")
    await default_permission_service.assert_has_permission(
        db, tenant_id=tid, user_id=editor.id, role=editor.role,
        assigned_branch_ids=[], permission_key="settlements.create", branch_id=None)
    if not await db.scalar(select(Integration.id).where(
        Integration.tenant_id == tid, Integration.id == rule.integration_id, Integration.is_active)):
        return
    service = default_settlement_service
    for branch in (await db.scalars(select(Branch.id).where(Branch.tenant_id == tid))).all():
        await default_permission_service.assert_has_permission(
            db, tenant_id=tid, user_id=editor.id, role=editor.role,
            assigned_branch_ids=[], permission_key="settlements.create", branch_id=branch)
        period = dict(tenant_id=tid, branch_id=branch, integration_id=rule.integration_id,
                      period_start=rule.period_start, period_end=rule.period_end)
        rows = await service._load_eligible_rows(db, **period, currency=None)
        for currency in sorted({order.currency for order, _ in rows}):
            key = f"auto:{rule.integration_id.hex}:{branch.hex}:{int(rule.period_end.timestamp())}:{currency}"
            _, replay = await service.create_settlement(
                db, **period, actor_user_id=editor.id, currency=currency,
                period_type="MONTHLY" if rule.day else "BIWEEKLY_15D",
                partner_deductions_amount=Decimal(0), manual_adjustment_amount=Decimal(0),
                automatic_rate=rule.rate, idempotency_key=key,
                notes=f"مسودة تلقائية · عمولة {rule.rate}% لكل طلب · اتفاق رقم {rule.version}")
            if replay:
                raise RuntimeError("Unexpected existing automatic settlement")
    rule.period_start = rule.period_end
    rule.period_end = next_close(rule.period_start, rule.day)
    rule.version += 1


async def run_once():
    # Discover only tenant IDs in a separate, read-only transaction. Never use
    # platform context for financial data or writes.
    async with AsyncSessionLocal() as db, db.begin():
        await db.execute(text("SET TRANSACTION READ ONLY"))
        await set_platform_admin_context(db)
        tenants = (await db.scalars(select(Tenant.id).where(Tenant.is_active))).all()
    now = datetime.now(timezone.utc)
    for tid in tenants:
        async with AsyncSessionLocal() as db, db.begin():
            await set_tenant_context(db, tid)
            ids = (await db.scalars(select(Agreement.integration_id).where(
                Agreement.tenant_id == tid, Agreement.enabled, Agreement.period_end <= now))).all()
        for iid in ids:
            try:
                async with AsyncSessionLocal() as db, db.begin():
                    await set_tenant_context(db, tid)
                    rule = await db.scalar(select(Agreement).where(
                        Agreement.tenant_id == tid, Agreement.integration_id == iid
                    ).with_for_update(skip_locked=True))
                    if rule:
                        await close_period(db, rule, now)
            except Exception as exc:
                logger.error("Settlement close failed for %s (%s)", iid, type(exc).__name__)


async def run_forever(stop):
    while not stop.is_set():
        await run_once()
        try:
            await asyncio.wait_for(stop.wait(), timeout=300)
        except TimeoutError:
            pass
