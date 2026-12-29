"""Verify the 7 Sanaa training restaurants and idempotently enable their settlement agreements.

Usage (from repository root in a secure session with Supabase `ordura_app` DSN):
  Dry-run (default, rolls back all changes):
    python -m scripts.enable_sanaa_settlement_agreements
  Apply (persists missing/disabled training agreements without modifying existing enabled ones):
    python -m scripts.enable_sanaa_settlement_agreements --apply

Security guardrails:
- Connects strictly as `ordura_app.wkelgjokinaypkwumbyh` via the designated Frankfurt Session Pooler.
- Enforces single-tenant FORCE RLS (`set_tenant_context`) for all reads/writes on `settlement_agreements`.
- Never overwrites an already-enabled agreement's customized commission rate or billing day.
- Records `SETTLEMENT_AGREEMENT_CHANGED` in `security_audit_logs` for every created/enabled agreement.
- Never prints secrets or raw DSNs.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import os
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

if __name__ == "__main__":
    # Allow running this standalone CLI with only APP_DATABASE_URL set (no .env required).
    os.environ.setdefault("ENVIRONMENT", "development")

from backend.app.api.deps import log_security_event
from backend.app.core.config import validate_app_database_url
from backend.app.core.database import create_app_async_engine
from backend.app.core.rls import (
    SETTING_PLATFORM_ADMIN,
    assert_direct_app_role,
    set_config_param,
    set_platform_admin_context,
    set_tenant_context,
)
from backend.app.models.branch import Branch
from backend.app.models.delivery_partner import DeliveryPartner
from backend.app.models.partner_integration import Integration
from backend.app.models.settlement_agreement import SettlementAgreement
from backend.app.models.tenant import Tenant
from backend.app.models.user import User
from backend.app.services.permission_service import default_permission_service
from backend.app.services.settlement_automation import next_close
from backend.app.services.training_history import CODES, SCOPES

EXPECTED_PROD_POOLER = (
    "ordura_app.wkelgjokinaypkwumbyh",
    "aws-0-eu-central-1.pooler.supabase.com",
    5432,
    "postgres",
)

# Approved Sanaa training defaults (docs/development/agent_handoff_ar.md):
# - Wassali (mock_partner_a): 10.00%, month-end (day=31)
# - Luqmah  (mock_partner_b): 15.00%, 15th & month-end (day=0)
TRAINING_AGREEMENT_DEFAULTS: dict[str, tuple[Decimal, int]] = {
    "mock_partner_a": (Decimal("10.00"), 31),
    "mock_partner_b": (Decimal("15.00"), 0),
}


@dataclass(frozen=True)
class AgreementCheckResult:
    slug: str
    tenant_id: UUID
    branch_id: UUID
    source_code: str
    integration_id: UUID
    action: str  # ALREADY_ENABLED | WOULD_ENABLE | ENABLED
    rate: Decimal
    day: int
    version: int
    period_end: datetime


def validate_production_app_dsn(raw_dsn: str) -> str:
    """Fails closed unless APP_DATABASE_URL targets the designated ORDURA Supabase pooler."""
    dsn = validate_app_database_url(raw_dsn)
    url = make_url(dsn)
    if (url.username, url.host, url.port, url.database) != EXPECTED_PROD_POOLER:
        raise SystemExit(
            "This script requires the designated ORDURA production app role and Frankfurt pooler."
        )
    return dsn


async def verify_and_enable_agreements(
    session: AsyncSession,
    *,
    apply: bool,
    now_utc: datetime | None = None,
) -> list[AgreementCheckResult]:
    """Verifies all 7 Sanaa restaurants and idempotently enables missing/disabled agreements."""
    now = now_utc if now_utc is not None else datetime.now(timezone.utc)
    results: list[AgreementCheckResult] = []

    await assert_direct_app_role(session)
    await session.execute(text("SELECT pg_advisory_xact_lock(84197035642)"))

    for tid_str, (slug, bid_str) in SCOPES.items():
        tid = UUID(tid_str)
        bid = UUID(bid_str)

        # 1. Verify active tenant under read-only platform context, then drop platform admin immediately.
        await set_platform_admin_context(session, enforce_role=False)
        tenant = await session.scalar(select(Tenant).where(Tenant.id == tid))
        if tenant is None or not tenant.is_active:
            raise RuntimeError(f"Missing or inactive tenant for {slug} ({tid}).")

        await set_config_param(session, SETTING_PLATFORM_ADMIN, "false")
        await set_tenant_context(session, tid, enforce_role=False)

        # 2. Verify expected active branch.
        branch = await session.scalar(
            select(Branch).where(Branch.tenant_id == tid, Branch.id == bid, Branch.is_active.is_(True))
        )
        if branch is None:
            raise RuntimeError(f"Missing or inactive expected branch {bid} for {slug}.")

        # 3. Verify active RESTAURANT_ADMIN authorizer holding settlements.create.
        admin = await session.scalar(
            select(User)
            .where(
                User.tenant_id == tid,
                User.role == "RESTAURANT_ADMIN",
                User.is_active.is_(True),
            )
            .order_by(User.created_at.asc(), User.id.asc())
        )
        if admin is None:
            raise RuntimeError(f"No active RESTAURANT_ADMIN found for {slug}.")
        await default_permission_service.assert_has_permission(
            session,
            tenant_id=tid,
            user_id=admin.id,
            role=admin.role,
            assigned_branch_ids=[],
            permission_key="settlements.create",
            branch_id=bid,
        )

        # 4. Verify both active partner integrations (mock_partner_a & mock_partner_b).
        partner_rows = (
            await session.execute(
                select(DeliveryPartner.code, Integration.id.label("integration_id"))
                .join(Integration, Integration.source_id == DeliveryPartner.id)
                .where(
                    Integration.tenant_id == tid,
                    Integration.is_active.is_(True),
                    DeliveryPartner.code.in_(CODES),
                )
                .order_by(DeliveryPartner.code.asc(), Integration.id.asc())
            )
        ).all()
        by_code = {row.code: row.integration_id for row in partner_rows}
        if set(by_code.keys()) != set(CODES) or len(partner_rows) != len(CODES):
            raise RuntimeError(
                f"Expected active integrations for {CODES} in {slug}, found {sorted(by_code.keys())}."
            )

        # 5. Check and idempotently enable each channel's settlement agreement.
        for source_code in CODES:
            integ_id = by_code[source_code]
            default_rate, default_day = TRAINING_AGREEMENT_DEFAULTS[source_code]
            rule = await session.scalar(
                select(SettlementAgreement)
                .where(
                    SettlementAgreement.tenant_id == tid,
                    SettlementAgreement.integration_id == integ_id,
                )
                .with_for_update()
            )
            if rule is not None and rule.enabled:
                results.append(
                    AgreementCheckResult(
                        slug=slug,
                        tenant_id=tid,
                        branch_id=bid,
                        source_code=source_code,
                        integration_id=integ_id,
                        action="ALREADY_ENABLED",
                        rate=rule.rate,
                        day=rule.day,
                        version=rule.version,
                        period_end=rule.period_end,
                    )
                )
                continue

            next_end = next_close(now, default_day)
            if rule is None:
                rule = SettlementAgreement(
                    tenant_id=tid,
                    integration_id=integ_id,
                    editor_id=admin.id,
                    rate=default_rate,
                    day=default_day,
                    enabled=True,
                    version=1,
                    period_start=now,
                    period_end=next_end,
                )
                session.add(rule)
            else:
                rule.editor_id = admin.id
                rule.rate = default_rate
                rule.day = default_day
                rule.enabled = True
                rule.version += 1
                rule.period_start = now
                rule.period_end = next_end

            await session.flush()
            await log_security_event(
                session,
                tenant_id=tid,
                actor_type="USER",
                actor_id=str(admin.id),
                action="SETTLEMENT_AGREEMENT_CHANGED",
                resource_type="settlement_agreement",
                resource_id=str(integ_id),
                status="SUCCESS",
                details={
                    "integration_id": str(integ_id),
                    "source_code": source_code,
                    "rate": str(rule.rate),
                    "day": rule.day,
                    "enabled": True,
                    "version": rule.version,
                    "period_start": rule.period_start.isoformat(),
                    "period_end": rule.period_end.isoformat(),
                    "source": "scripts.enable_sanaa_settlement_agreements",
                },
            )
            results.append(
                AgreementCheckResult(
                    slug=slug,
                    tenant_id=tid,
                    branch_id=bid,
                    source_code=source_code,
                    integration_id=integ_id,
                    action="ENABLED" if apply else "WOULD_ENABLE",
                    rate=rule.rate,
                    day=rule.day,
                    version=rule.version,
                    period_end=rule.period_end,
                )
            )

    if apply:
        await session.commit()
    else:
        await session.rollback()
    return results


async def run_cli(*, apply: bool) -> None:
    dsn = validate_production_app_dsn(os.environ.get("APP_DATABASE_URL", ""))
    engine = create_app_async_engine(dsn)
    try:
        async with async_sessionmaker(engine)() as session:
            results = await verify_and_enable_agreements(session, apply=apply)
    finally:
        await engine.dispose()

    for r in results:
        print(
            f"{r.slug:24s} | {r.source_code:14s} | {r.action:15s} | "
            f"rate={r.rate}% | day={r.day:2d} | v{r.version} | end={r.period_end.date().isoformat()}"
        )
    already = sum(1 for r in results if r.action == "ALREADY_ENABLED")
    changed = len(results) - already
    mode_label = "Applied and committed" if apply else "Dry run rolled back"
    print(f"{mode_label}: verified {len(SCOPES)} restaurants ({len(results)} channels; already_enabled={already}, updated={changed}).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit newly enabled settlement agreements in ORDURA production.",
    )
    asyncio.run(run_cli(apply=parser.parse_args().apply))
