"""
ORDURA Idempotent Local Development Database Seeder (`DEF-06` — `ordura_dev @ 127.0.0.1:5432`).

Seeds 100% synthetic developer accounts, two isolated tenants (`Alpha` and `Beta`), branches,
branch supervisor assignments, mock delivery partners (`mock_partner_a`, `mock_partner_b`),
`SourceStatusMappingVersion v1`, `SourceConfig` (`UD-P2-05`), integrations, and store mappings
strictly into `ordura_dev @ 127.0.0.1:5432` as `ordura_app`.

Safety & Security Invariants (`DEF-06`, `T53`, `Slice 2 Auth Contract`):
- All synthetic user emails use `@ordura.example` (verified empirically against installed
  `pydantic.EmailStr`, `LoginRequest`, and `T53` hygiene checks — zero real mail providers
  and zero real PII).
- Guarded fail-closed by `scripts/dev_db_guard.py`:
  * Permits ONLY `ENVIRONMENT=development` (rejects `production`, `testing`, empty).
  * Permits ONLY `APP_DATABASE_URL` authenticating as `ordura_app` on loopback `5432/ordura_dev`.
  * Explicitly refuses isolated test port `15432` and `ordura_test`.
- Requires `ORDURA_DEV_SEED_PASSWORD` (>= 12 chars) strictly via environment variable.
  ZERO hardcoded passwords, and ZERO password/hash/DSN values printed to stdout/logs.
- 100% idempotent (`--dry-run` supported for zero-DB validation).
"""

from __future__ import annotations

import argparse
import asyncio
from copy import deepcopy
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
from typing import Any, Mapping, Optional, Sequence
import uuid

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import REQUIRED_APP_DB_ROLE, normalize_async_database_url
from backend.app.core.database import create_role_async_engine
from backend.app.core.rls import (
    SETTING_PLATFORM_ADMIN,
    set_config_param,
    set_platform_admin_context,
    set_tenant_context,
    switch_to_app_role,
)
from backend.app.core.security import hash_password
from scripts.dev_db_guard import (
    assert_safe_dev_db_url,
    assert_safe_live_dev_db,
    redact_dsn_text,
)
from scripts.seed_phase2_mvp_fixtures import (
    PARTNER_A_STATUS_MAPPINGS_V1,
    PARTNER_B_STATUS_MAPPINGS_V1,
    SYNTHETIC_EMAIL_DOMAIN,
    SYNTHETIC_FIXTURE_SPEC,
    _ensure_branch_mapping,
    _get_or_create_integration,
    _upsert_branch,
    _upsert_partner_and_source_config,
    _upsert_tenant,
    _upsert_user,
    validate_synthetic_fixture_hygiene,
)

DEV_SEED_PASSWORD_ENV: str = "ORDURA_DEV_SEED_PASSWORD"
DEV_SEED_MIN_PASSWORD_LEN: int = 12


@dataclass(frozen=True)
class SeededDevFixtures:
    """Sanitized identifier summary returned by `seed_dev_database` (zero secrets)."""

    email_domain: str
    super_admin_email: str
    alpha_admin_email: str
    alpha_supervisor_email: str
    beta_admin_email: str
    super_admin_id: uuid.UUID
    tenant_alpha_id: uuid.UUID
    branch_alpha_main_id: uuid.UUID
    branch_alpha_north_id: uuid.UUID
    alpha_admin_id: uuid.UUID
    alpha_sup_main_id: uuid.UUID
    tenant_beta_id: uuid.UUID
    branch_beta_central_id: uuid.UUID
    beta_admin_id: uuid.UUID
    partner_a_id: uuid.UUID
    partner_b_id: uuid.UUID
    int_alpha_a_id: uuid.UUID
    int_alpha_b_id: uuid.UUID
    int_beta_a_id: uuid.UUID


def build_dev_seed_spec() -> dict[str, Any]:
    """
    Constructs the authoritative 100% synthetic local development fixture specification
    using `@ordura.example` developer identities validated by `T53`, `EmailStr`, and `LoginRequest`.
    """
    spec = deepcopy(dict(SYNTHETIC_FIXTURE_SPEC))
    spec["super_admin"] = {
        "email": f"dev.superadmin@{SYNTHETIC_EMAIL_DOMAIN}",
        "full_name": "Synthetic Dev Platform Super Admin",
        "role": "PLATFORM_SUPER_ADMIN",
    }
    spec["tenants"]["alpha"]["users"]["admin"] = {
        "email": f"dev.admin@{SYNTHETIC_EMAIL_DOMAIN}",
        "full_name": "Synthetic Dev Alpha Admin",
        "role": "RESTAURANT_ADMIN",
    }
    spec["tenants"]["alpha"]["users"]["sup_main"] = {
        "email": f"dev.supervisor@{SYNTHETIC_EMAIL_DOMAIN}",
        "full_name": "Synthetic Dev Alpha Supervisor",
        "role": "BRANCH_SUPERVISOR",
    }
    spec["tenants"]["beta"]["users"]["admin"] = {
        "email": f"dev.beta.admin@{SYNTHETIC_EMAIL_DOMAIN}",
        "full_name": "Synthetic Dev Beta Admin",
        "role": "RESTAURANT_ADMIN",
    }
    validate_synthetic_fixture_hygiene(spec)
    return spec


def resolve_dev_seed_inputs(
    *,
    env: Optional[Mapping[str, str]] = None,
) -> tuple[str, str, dict[str, Any]]:
    """
    Fail-closed pre-connection validator for `seed_dev_database.py`:
    1. Validates `ENVIRONMENT=development` and `APP_DATABASE_URL` (`ordura_app@loopback:5432/ordura_dev`).
    2. Validates `ORDURA_DEV_SEED_PASSWORD` (>= 12 chars) from environment only.
    3. Validates the complete synthetic developer fixture spec against `T53` + `EmailStr` + `LoginRequest`.
    """
    source_env = env if env is not None else os.environ
    raw_app_url = source_env.get("APP_DATABASE_URL")
    assert_safe_dev_db_url(
        raw_app_url,
        allowed_users={REQUIRED_APP_DB_ROLE},
        allow_maintenance_db=False,
        env=source_env,
    )
    async_app_url = normalize_async_database_url(str(raw_app_url))

    raw_pw = (source_env.get(DEV_SEED_PASSWORD_ENV) or "").strip()
    if len(raw_pw) < DEV_SEED_MIN_PASSWORD_LEN:
        raise RuntimeError(
            f"FAIL-CLOSED DEV SEED GUARD: '{DEV_SEED_PASSWORD_ENV}' must be set via "
            f"environment variable (>= {DEV_SEED_MIN_PASSWORD_LEN} chars; zero hardcoded passwords)."
        )

    spec = build_dev_seed_spec()
    return async_app_url, raw_pw, spec


async def seed_dev_fixtures_on_session(
    session: AsyncSession,
    *,
    dev_user_password: str,
    spec: Optional[Mapping[str, Any]] = None,
) -> SeededDevFixtures:
    """
    Idempotently seeds the synthetic developer dataset on an `ordura_app` session connected
    strictly to `ordura_dev @ 127.0.0.1:5432`.
    """
    active_spec = spec if spec is not None else build_dev_seed_spec()
    validate_synthetic_fixture_hygiene(active_spec)
    if not dev_user_password or len(dev_user_password) < DEV_SEED_MIN_PASSWORD_LEN:
        raise ValueError(
            f"dev_user_password must be at least {DEV_SEED_MIN_PASSWORD_LEN} characters."
        )

    pw_hash = hash_password(dev_user_password)

    async with session.begin():
        await switch_to_app_role(session)
        await assert_safe_live_dev_db(
            session,
            allowed_users={REQUIRED_APP_DB_ROLE},
            allow_maintenance_db=False,
        )

        await set_platform_admin_context(session, enforce_role=False)

        sa_spec = active_spec["super_admin"]
        super_admin_id = await _upsert_user(
            session,
            tenant_id=None,
            email=sa_spec["email"],
            full_name=sa_spec["full_name"],
            role=sa_spec["role"],
            password_hash=pw_hash,
        )

        alpha_spec = active_spec["tenants"]["alpha"]
        tenant_alpha_id = await _upsert_tenant(
            session, name=alpha_spec["name"], slug=alpha_spec["slug"]
        )
        beta_spec = active_spec["tenants"]["beta"]
        tenant_beta_id = await _upsert_tenant(
            session, name=beta_spec["name"], slug=beta_spec["slug"]
        )

        pa_spec = active_spec["partners"]["mock_partner_a"]
        partner_a_id = await _upsert_partner_and_source_config(
            session,
            name=pa_spec["name"],
            code=pa_spec["code"],
            adapter_name=pa_spec["adapter_name"],
            freshness_mode=pa_spec["source_config"]["freshness_mode"],
            require_freshness_token=pa_spec["source_config"]["require_freshness_token"],
            latest_snapshot_guaranteed=pa_spec["source_config"]["latest_snapshot_guaranteed"],
            declared_timezone=pa_spec["source_config"]["declared_timezone"],
            status_mappings_v1=PARTNER_A_STATUS_MAPPINGS_V1,
            published_by_user_id=super_admin_id,
        )

        pb_spec = active_spec["partners"]["mock_partner_b"]
        partner_b_id = await _upsert_partner_and_source_config(
            session,
            name=pb_spec["name"],
            code=pb_spec["code"],
            adapter_name=pb_spec["adapter_name"],
            freshness_mode=pb_spec["source_config"]["freshness_mode"],
            require_freshness_token=pb_spec["source_config"]["require_freshness_token"],
            latest_snapshot_guaranteed=pb_spec["source_config"]["latest_snapshot_guaranteed"],
            declared_timezone=pb_spec["source_config"]["declared_timezone"],
            status_mappings_v1=PARTNER_B_STATUS_MAPPINGS_V1,
            published_by_user_id=super_admin_id,
        )

        # Drop platform admin flag before tenant-scoped inserts so strict tenant RLS applies
        await set_config_param(session, SETTING_PLATFORM_ADMIN, "false")

        await set_tenant_context(session, tenant_alpha_id, enforce_role=False)
        branch_alpha_main_id = await _upsert_branch(
            session, tenant_id=tenant_alpha_id, **alpha_spec["branches"]["main"]
        )
        branch_alpha_north_id = await _upsert_branch(
            session, tenant_id=tenant_alpha_id, **alpha_spec["branches"]["north"]
        )
        alpha_admin_id = await _upsert_user(
            session,
            tenant_id=tenant_alpha_id,
            email=alpha_spec["users"]["admin"]["email"],
            full_name=alpha_spec["users"]["admin"]["full_name"],
            role=alpha_spec["users"]["admin"]["role"],
            password_hash=pw_hash,
        )
        alpha_sup_main_id = await _upsert_user(
            session,
            tenant_id=tenant_alpha_id,
            email=alpha_spec["users"]["sup_main"]["email"],
            full_name=alpha_spec["users"]["sup_main"]["full_name"],
            role=alpha_spec["users"]["sup_main"]["role"],
            password_hash=pw_hash,
        )
        await session.execute(
            text(
                """
                INSERT INTO public.user_branch_assignments (tenant_id, user_id, branch_id)
                VALUES (:tenant_id, :user_id, :branch_id)
                ON CONFLICT (user_id, branch_id) DO NOTHING
                """
            ),
            {
                "tenant_id": tenant_alpha_id,
                "user_id": alpha_sup_main_id,
                "branch_id": branch_alpha_main_id,
            },
        )
        int_alpha_a_id = await _get_or_create_integration(
            session, tenant_id=tenant_alpha_id, source_id=partner_a_id
        )
        int_alpha_b_id = await _get_or_create_integration(
            session, tenant_id=tenant_alpha_id, source_id=partner_b_id
        )
        sm = active_spec["store_mappings"]
        await _ensure_branch_mapping(
            session,
            tenant_id=tenant_alpha_id,
            branch_id=branch_alpha_main_id,
            integration_id=int_alpha_a_id,
            external_store_id=sm["int_alpha_a_main"],
        )
        await _ensure_branch_mapping(
            session,
            tenant_id=tenant_alpha_id,
            branch_id=branch_alpha_north_id,
            integration_id=int_alpha_a_id,
            external_store_id=sm["int_alpha_a_north"],
        )
        await _ensure_branch_mapping(
            session,
            tenant_id=tenant_alpha_id,
            branch_id=branch_alpha_main_id,
            integration_id=int_alpha_b_id,
            external_store_id=sm["int_alpha_b_main"],
        )

        await set_tenant_context(session, tenant_beta_id, enforce_role=False)
        branch_beta_central_id = await _upsert_branch(
            session, tenant_id=tenant_beta_id, **beta_spec["branches"]["central"]
        )
        beta_admin_id = await _upsert_user(
            session,
            tenant_id=tenant_beta_id,
            email=beta_spec["users"]["admin"]["email"],
            full_name=beta_spec["users"]["admin"]["full_name"],
            role=beta_spec["users"]["admin"]["role"],
            password_hash=pw_hash,
        )
        int_beta_a_id = await _get_or_create_integration(
            session, tenant_id=tenant_beta_id, source_id=partner_a_id
        )
        await _ensure_branch_mapping(
            session,
            tenant_id=tenant_beta_id,
            branch_id=branch_beta_central_id,
            integration_id=int_beta_a_id,
            external_store_id=sm["int_beta_a_central"],
        )

    return SeededDevFixtures(
        email_domain=SYNTHETIC_EMAIL_DOMAIN,
        super_admin_email=sa_spec["email"],
        alpha_admin_email=alpha_spec["users"]["admin"]["email"],
        alpha_supervisor_email=alpha_spec["users"]["sup_main"]["email"],
        beta_admin_email=beta_spec["users"]["admin"]["email"],
        super_admin_id=super_admin_id,
        tenant_alpha_id=tenant_alpha_id,
        branch_alpha_main_id=branch_alpha_main_id,
        branch_alpha_north_id=branch_alpha_north_id,
        alpha_admin_id=alpha_admin_id,
        alpha_sup_main_id=alpha_sup_main_id,
        tenant_beta_id=tenant_beta_id,
        branch_beta_central_id=branch_beta_central_id,
        beta_admin_id=beta_admin_id,
        partner_a_id=partner_a_id,
        partner_b_id=partner_b_id,
        int_alpha_a_id=int_alpha_a_id,
        int_alpha_b_id=int_alpha_b_id,
        int_beta_a_id=int_beta_a_id,
    )


async def run_dev_seed(
    *,
    dry_run: bool = False,
    env: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """Executes dry-run validation or live idempotent seeding strictly against `ordura_dev:5432`."""
    async_app_url, dev_pw, spec = resolve_dev_seed_inputs(env=env)
    if dry_run:
        return {
            "status": "DRY_RUN_VALID",
            "target_database": "ordura_dev",
            "target_port": 5432,
            "role": REQUIRED_APP_DB_ROLE,
            "email_domain": SYNTHETIC_EMAIL_DOMAIN,
            "t53_hygiene_passed": True,
            "users_planned": [
                spec["super_admin"]["email"],
                spec["tenants"]["alpha"]["users"]["admin"]["email"],
                spec["tenants"]["alpha"]["users"]["sup_main"]["email"],
                spec["tenants"]["beta"]["users"]["admin"]["email"],
            ],
        }

    engine = create_role_async_engine(async_app_url, testing=True)
    try:
        session_maker = async_sessionmaker(engine, expire_on_commit=False)
        async with session_maker() as session:
            seeded = await seed_dev_fixtures_on_session(
                session,
                dev_user_password=dev_pw,
                spec=spec,
            )
            return {
                "status": "SEEDED_DEV_DATABASE",
                "target_database": "ordura_dev",
                "target_port": 5432,
                "email_domain": seeded.email_domain,
                "users_seeded": [
                    seeded.super_admin_email,
                    seeded.alpha_admin_email,
                    seeded.alpha_supervisor_email,
                    seeded.beta_admin_email,
                ],
                "tenant_alpha_id": str(seeded.tenant_alpha_id),
                "tenant_beta_id": str(seeded.tenant_beta_id),
            }
    finally:
        await engine.dispose()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python scripts/seed_dev_database.py",
        description=(
            "Idempotently seed 100% synthetic developer users and fixtures into "
            "ordura_dev @ 127.0.0.1:5432 (ENVIRONMENT=development ONLY)."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate ENVIRONMENT, dev URL guard, password env, T53, and EmailStr without DB connection.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        result = asyncio.run(run_dev_seed(dry_run=args.dry_run))
        print(json.dumps(result, indent=2))
        return 0
    except Exception as exc:
        print(
            json.dumps(
                {"status": "ERROR", "detail": redact_dsn_text(f"{type(exc).__name__}: {exc}")},
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
