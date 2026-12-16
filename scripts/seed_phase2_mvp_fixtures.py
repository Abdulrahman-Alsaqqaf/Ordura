"""
ORDURA Phase 2 Synthetic MVP Fixtures Seeder (`Phase 2 Plan §10`, `T53`, `UD-P2-05`).

Seeds 100% synthetic test entities strictly into the isolated `ordura_test` database
(port 15432, `ordura_app` role) protected by `tests/db_guard.py`:
- Platform Super Admin (`platform_super_admin@ordura.example`)
- Tenant Alpha (`Synthetic Restaurant Alpha`) with branches `ALP-RYD-01` & `ALP-RYD-02`,
  `alpha_admin` (`RESTAURANT_ADMIN`), and `alpha_sup_main` (`BRANCH_SUPERVISOR` -> `ALP-RYD-01`)
- Tenant Beta (`Synthetic Restaurant Beta`) with branch `BET-JED-01` and `beta_admin`
- Delivery Partners `mock_partner_a` & `mock_partner_b`
- `SourceStatusMappingVersion v1` + 7 `SourceStatusMappingEntry` rows per partner
- `SourceConfig` provisioned BEFORE any `raw_events` (`UD-P2-05 Option A`):
  * `mock_partner_a`: `VERSION`, `require_freshness_token=True`, `latest_snapshot_guaranteed=True`, `declared_timezone=None`
  * `mock_partner_b`: `UPDATED_AT`, `require_freshness_token=False`, `latest_snapshot_guaranteed=True`, `declared_timezone='Asia/Riyadh'`
- Integrations (`Int-Alpha-A`, `Int-Alpha-B`, `Int-Beta-A`) & `BranchPartnerMappings`

Safety Guardrails:
- NEVER runs against port 5432 or `ordura_dev`.
- Requires `ENVIRONMENT=testing`, `ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS=true`, validated
  `APP_DATABASE_URL` (`ordura_app` on isolated port `15432` / `ordura_test`), and passes
  live `assert_destructive_ops_allowed()` BEFORE any write SQL executes.
- Contains ZERO real customer PII and ZERO real partner credentials (`T53`).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import os
from typing import Any, Mapping, Optional
import uuid

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import REQUIRED_APP_DB_ROLE, validate_app_database_url
from backend.app.core.database import create_role_async_engine
from backend.app.core.rls import (
    SETTING_PLATFORM_ADMIN,
    set_config_param,
    set_platform_admin_context,
    set_tenant_context,
    switch_to_app_role,
)
from backend.app.core.security import hash_password
from backend.app.schemas.auth import LoginRequest
from tests.db_guard import (
    assert_destructive_ops_allowed,
    assert_safe_test_db_url,
    get_expected_isolated_port,
)

# =============================================================================
# 1. 100% Synthetic Fixture Specifications (Phase 2 Plan §10, T53 & DEF-06)
# =============================================================================

# RFC 2606 reserved synthetic example domain (`DEF-06`):
# - Empirically accepted by installed `email-validator >= 2.2.0`, `pydantic.EmailStr`,
#   `LoginRequest`, AND `T53` (whereas `.invalid` and `.test` are rejected by `EmailStr`).
# - Zero real email provider ownership.
SYNTHETIC_EMAIL_DOMAIN: str = "ordura.example"
_EMAIL_STR_ADAPTER: TypeAdapter[EmailStr] = TypeAdapter(EmailStr)

# Forbidden real-world vendor names / real email domains for T53 hygiene check
_FORBIDDEN_REAL_BRANDS: tuple[str, ...] = (
    "jahez",
    "hungerstation",
    "talabat",
    "deliveroo",
    "uber_eats",
    "ubereats",
    "careem",
    "toyou",
    "mrsool",
    "gmail.com",
    "outlook.com",
    "hotmail.com",
    "yahoo.com",
)

PARTNER_A_STATUS_MAPPINGS_V1: tuple[tuple[str, str], ...] = (
    ("ORDER_CREATED", "NEW"),
    ("STORE_ACCEPTED", "PENDING_CONFIRMATION"),
    ("KITCHEN_PREPARING", "PREPARING"),
    ("READY_FOR_COURIER", "READY"),
    ("COURIER_PICKED_UP", "OUT_FOR_DELIVERY"),
    ("DELIVERED_TO_CUSTOMER", "DELIVERED"),
    ("ORDER_CANCELLED", "CANCELLED"),
)

PARTNER_B_STATUS_MAPPINGS_V1: tuple[tuple[str, str], ...] = (
    ("10_NEW", "NEW"),
    ("20_CONFIRMED", "PENDING_CONFIRMATION"),
    ("30_COOKING", "PREPARING"),
    ("40_PACKED", "READY"),
    ("50_ON_WAY", "OUT_FOR_DELIVERY"),
    ("60_DROPPED_OFF", "DELIVERED"),
    ("99_VOIDED", "CANCELLED"),
)


@dataclass(frozen=True)
class SeededPhase2Fixtures:
    """Immutable catalog of synthetic UUIDs created/resolved by `seed_phase2_mvp_fixtures`."""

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


SYNTHETIC_FIXTURE_SPEC: Mapping[str, Any] = {
    "super_admin": {
        "email": f"platform_super_admin@{SYNTHETIC_EMAIL_DOMAIN}",
        "full_name": "Synthetic Platform Super Admin",
        "role": "PLATFORM_SUPER_ADMIN",
    },
    "tenants": {
        "alpha": {
            "name": "Synthetic Restaurant Alpha",
            "slug": "synthetic-restaurant-alpha",
            "branches": {
                "main": {"name": "Branch Alpha-Main", "code": "ALP-RYD-01", "city": "Riyadh"},
                "north": {"name": "Branch Alpha-North", "code": "ALP-RYD-02", "city": "Riyadh"},
            },
            "users": {
                "admin": {
                    "email": f"alpha_admin@{SYNTHETIC_EMAIL_DOMAIN}",
                    "full_name": "Synthetic Alpha Admin",
                    "role": "RESTAURANT_ADMIN",
                },
                "sup_main": {
                    "email": f"alpha_sup_main@{SYNTHETIC_EMAIL_DOMAIN}",
                    "full_name": "Synthetic Alpha Main Supervisor",
                    "role": "BRANCH_SUPERVISOR",
                },
            },
        },
        "beta": {
            "name": "Synthetic Restaurant Beta",
            "slug": "synthetic-restaurant-beta",
            "branches": {
                "central": {"name": "Branch Beta-Central", "code": "BET-JED-01", "city": "Jeddah"},
            },
            "users": {
                "admin": {
                    "email": f"beta_admin@{SYNTHETIC_EMAIL_DOMAIN}",
                    "full_name": "Synthetic Beta Admin",
                    "role": "RESTAURANT_ADMIN",
                },
            },
        },
    },
    "partners": {
        "mock_partner_a": {
            "name": "Synthetic Mock Partner A",
            "code": "mock_partner_a",
            "adapter_name": "mock_partner_a",
            "source_config": {
                "freshness_mode": "VERSION",
                "require_freshness_token": True,
                "latest_snapshot_guaranteed": True,
                "declared_timezone": None,
                "active_mapping_version": 1,
            },
            "status_mappings_v1": dict(PARTNER_A_STATUS_MAPPINGS_V1),
        },
        "mock_partner_b": {
            "name": "Synthetic Mock Partner B",
            "code": "mock_partner_b",
            "adapter_name": "mock_partner_b",
            "source_config": {
                "freshness_mode": "UPDATED_AT",
                "require_freshness_token": False,
                "latest_snapshot_guaranteed": True,
                "declared_timezone": "Asia/Riyadh",
                "active_mapping_version": 1,
            },
            "status_mappings_v1": dict(PARTNER_B_STATUS_MAPPINGS_V1),
        },
    },
    "store_mappings": {
        "int_alpha_a_main": "MOCK-A-STORE-101",
        "int_alpha_a_north": "MOCK-A-STORE-102",
        "int_alpha_b_main": "MOCK-B-OUTLET-202",
        "int_beta_a_central": "MOCK-A-STORE-909",
    },
}


# =============================================================================
# 2. Pure Fail-Closed Pre-Connect Guards & Synthetic Hygiene Validator (`T53`)
# =============================================================================


def assert_seed_env_and_url_guard(
    app_database_url: Optional[str],
    *,
    env: Optional[Mapping[str, str]] = None,
    expected_port: Optional[int] = None,
) -> str:
    """
    Fail-closed pre-connection guard validating:
    1. `ENVIRONMENT == 'testing'` (strictly forbids `production` and `development`).
    2. `ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS == 'true'`.
    3. `APP_DATABASE_URL` authenticates strictly as `ordura_app` on isolated `ordura_test`
       (never port 5432, never `ordura_dev`, never remote host).
    """
    source_env = env if env is not None else os.environ
    env_name = (source_env.get("ENVIRONMENT") or "").strip().lower()
    if env_name != "testing":
        raise RuntimeError(
            "FAIL-CLOSED SEED GUARD: Seeding is permitted ONLY when ENVIRONMENT='testing', "
            f"got ENVIRONMENT={env_name!r}."
        )
    if (source_env.get("ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS") or "").strip().lower() != "true":
        raise RuntimeError(
            "FAIL-CLOSED SEED GUARD: Seeding is DISABLED by default. "
            "Set ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS=true strictly inside an isolated test run."
        )

    validated_url = validate_app_database_url(app_database_url)
    target_port = expected_port if expected_port is not None else get_expected_isolated_port()
    assert_safe_test_db_url(
        validated_url,
        scope="functional",
        expected_port=target_port,
        allowed_users={REQUIRED_APP_DB_ROLE},
    )
    return validated_url


def validate_synthetic_fixture_hygiene(spec: Mapping[str, Any] = SYNTHETIC_FIXTURE_SPEC) -> None:
    """
    Pure `T53` + `DEF-06` hygiene guard proving all seed fixture definitions are 100% synthetic
    AND accepted by real `pydantic.EmailStr` and `LoginRequest`:
    - Zero real delivery brand names or personal email providers.
    - All synthetic user emails end with `@ordura.example` (RFC 2606 reserved synthetic domain).
    - Every synthetic user email passes `pydantic.EmailStr` and `LoginRequest` validation.
    - Both partners explicitly define `source_config` so configs exist prior to any raw event.
    """
    serialized_lower = json.dumps(spec, ensure_ascii=False).lower()
    for forbidden in _FORBIDDEN_REAL_BRANDS:
        if forbidden in serialized_lower:
            raise ValueError(
                f"T53 synthetic hygiene violation: forbidden real-world marker '{forbidden}' found."
            )

    emails = [
        spec["super_admin"]["email"],
        spec["tenants"]["alpha"]["users"]["admin"]["email"],
        spec["tenants"]["alpha"]["users"]["sup_main"]["email"],
        spec["tenants"]["beta"]["users"]["admin"]["email"],
    ]
    for email in emails:
        email_str = str(email)
        if not email_str.endswith(f"@{SYNTHETIC_EMAIL_DOMAIN}"):
            raise ValueError(
                f"T53 synthetic hygiene violation: email '{email_str}' must use '@{SYNTHETIC_EMAIL_DOMAIN}'."
            )
        try:
            _EMAIL_STR_ADAPTER.validate_python(email_str)
            LoginRequest(email=email_str, password="SyntheticValidationOnly!2026")
        except ValidationError as exc:
            raise ValueError(
                f"T53 / DEF-06 login-compatibility violation: synthetic email '{email_str}' "
                f"rejected by EmailStr/LoginRequest."
            ) from exc

    for partner_key in ("mock_partner_a", "mock_partner_b"):
        partner_cfg = spec["partners"][partner_key]
        if "source_config" not in partner_cfg:
            raise ValueError(
                f"UD-P2-05 violation: partner '{partner_key}' must declare source_config before intake."
            )


def build_synthetic_dev_credentials_json(
    fixtures: SeededPhase2Fixtures,
    *,
    alpha_a_secret: str,
    alpha_b_secret: str,
    beta_a_secret: str,
) -> str:
    """
    Constructs `DEV_MOCK_PARTNER_CREDENTIALS_JSON` mapping the 3 synthetic dev senders
    to their trusted `(tenant_id, integration_id, source_code, dev_secret)` bindings.
    Secrets MUST be supplied explicitly by the test harness / caller (zero hardcoded prod secrets).
    """
    for label, secret in (
        ("alpha_a_secret", alpha_a_secret),
        ("alpha_b_secret", alpha_b_secret),
        ("beta_a_secret", beta_a_secret),
    ):
        if not isinstance(secret, str) or not secret.strip():
            raise ValueError(f"Ephemeral test secret '{label}' must be a non-empty string.")

    payload = {
        "dev-sender-alpha-a": {
            "tenant_id": str(fixtures.tenant_alpha_id),
            "integration_id": str(fixtures.int_alpha_a_id),
            "source_code": "mock_partner_a",
            "dev_secret": alpha_a_secret,
        },
        "dev-sender-alpha-b": {
            "tenant_id": str(fixtures.tenant_alpha_id),
            "integration_id": str(fixtures.int_alpha_b_id),
            "source_code": "mock_partner_b",
            "dev_secret": alpha_b_secret,
        },
        "dev-sender-beta-a": {
            "tenant_id": str(fixtures.tenant_beta_id),
            "integration_id": str(fixtures.int_beta_a_id),
            "source_code": "mock_partner_a",
            "dev_secret": beta_a_secret,
        },
    }
    return json.dumps(payload, separators=(",", ":"))


# =============================================================================
# 3. Transactional Isolated Test Seeding (Protected by Live db_guard)
# =============================================================================


async def _upsert_tenant(session: AsyncSession, *, name: str, slug: str) -> uuid.UUID:
    res = await session.execute(
        text(
            """
            INSERT INTO public.tenants (name, slug, is_active)
            VALUES (:name, :slug, true)
            ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name
            RETURNING id
            """
        ),
        {"name": name, "slug": slug},
    )
    return uuid.UUID(str(res.scalar_one()))


async def _upsert_branch(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    name: str,
    code: str,
    city: str,
) -> uuid.UUID:
    res = await session.execute(
        text(
            """
            INSERT INTO public.branches (tenant_id, name, code, city, is_active)
            VALUES (:tenant_id, :name, :code, :city, true)
            ON CONFLICT (tenant_id, code) DO UPDATE SET name = EXCLUDED.name
            RETURNING id
            """
        ),
        {"tenant_id": tenant_id, "name": name, "code": code, "city": city},
    )
    return uuid.UUID(str(res.scalar_one()))


async def _upsert_user(
    session: AsyncSession,
    *,
    tenant_id: Optional[uuid.UUID],
    email: str,
    full_name: str,
    role: str,
    password_hash: str,
) -> uuid.UUID:
    existing = await session.execute(
        text("SELECT id FROM public.users WHERE lower(email) = lower(:email)"),
        {"email": email},
    )
    existing_id = existing.scalar_one_or_none()
    if existing_id is not None:
        return uuid.UUID(str(existing_id))

    res = await session.execute(
        text(
            """
            INSERT INTO public.users (tenant_id, email, hashed_password, full_name, role, is_active)
            VALUES (:tenant_id, :email, :hashed_password, :full_name, :role, true)
            RETURNING id
            """
        ),
        {
            "tenant_id": tenant_id,
            "email": email,
            "hashed_password": password_hash,
            "full_name": full_name,
            "role": role,
        },
    )
    return uuid.UUID(str(res.scalar_one()))


async def _upsert_partner_and_source_config(
    session: AsyncSession,
    *,
    name: str,
    code: str,
    adapter_name: str,
    freshness_mode: str,
    require_freshness_token: bool,
    latest_snapshot_guaranteed: bool,
    declared_timezone: Optional[str],
    status_mappings_v1: tuple[tuple[str, str], ...],
    published_by_user_id: uuid.UUID,
) -> uuid.UUID:
    # 1. DeliveryPartner
    res = await session.execute(
        text(
            """
            INSERT INTO public.delivery_partners (name, code, adapter_name, is_active)
            VALUES (:name, :code, :adapter_name, true)
            ON CONFLICT (code) DO UPDATE SET adapter_name = EXCLUDED.adapter_name
            RETURNING id
            """
        ),
        {"name": name, "code": code, "adapter_name": adapter_name},
    )
    partner_id = uuid.UUID(str(res.scalar_one()))

    # 2. SourceStatusMappingVersion v1 + Entries (Append-Only, idempotent ON CONFLICT DO NOTHING)
    await session.execute(
        text(
            """
            INSERT INTO public.source_status_mapping_versions (
                source_id, mapping_version, published_by_user_id, notes
            ) VALUES (:source_id, 1, :published_by, 'Synthetic Phase 2 MVP mapping v1')
            ON CONFLICT (source_id, mapping_version) DO NOTHING
            """
        ),
        {"source_id": partner_id, "published_by": published_by_user_id},
    )
    for raw_status, canonical_status in status_mappings_v1:
        await session.execute(
            text(
                """
                INSERT INTO public.source_status_mapping_entries (
                    source_id, mapping_version, source_status_raw, canonical_status
                ) VALUES (:source_id, 1, :raw_status, :canonical_status)
                ON CONFLICT (source_id, mapping_version, source_status_raw) DO NOTHING
                """
            ),
            {
                "source_id": partner_id,
                "raw_status": raw_status,
                "canonical_status": canonical_status,
            },
        )

    # 3. SourceConfig provisioned BEFORE any raw_events (`UD-P2-05 Option A`)
    existing_sc = await session.execute(
        text("SELECT id FROM public.source_configs WHERE source_id = :source_id"),
        {"source_id": partner_id},
    )
    if existing_sc.scalar_one_or_none() is None:
        await session.execute(
            text(
                """
                INSERT INTO public.source_configs (
                    source_id,
                    active_mapping_version,
                    freshness_mode,
                    require_freshness_token,
                    latest_snapshot_guaranteed,
                    declared_timezone
                ) VALUES (
                    :source_id,
                    1,
                    :freshness_mode,
                    :require_freshness_token,
                    :latest_snapshot_guaranteed,
                    :declared_timezone
                )
                """
            ),
            {
                "source_id": partner_id,
                "freshness_mode": freshness_mode,
                "require_freshness_token": require_freshness_token,
                "latest_snapshot_guaranteed": latest_snapshot_guaranteed,
                "declared_timezone": declared_timezone,
            },
        )
    return partner_id


async def _get_or_create_integration(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    source_id: uuid.UUID,
) -> uuid.UUID:
    existing = await session.execute(
        text(
            """
            SELECT id FROM public.integrations
            WHERE tenant_id = :tenant_id AND source_id = :source_id
            ORDER BY created_at ASC
            LIMIT 1
            """
        ),
        {"tenant_id": tenant_id, "source_id": source_id},
    )
    found = existing.scalar_one_or_none()
    if found is not None:
        return uuid.UUID(str(found))

    res = await session.execute(
        text(
            """
            INSERT INTO public.integrations (tenant_id, source_id, is_active)
            VALUES (:tenant_id, :source_id, true)
            RETURNING id
            """
        ),
        {"tenant_id": tenant_id, "source_id": source_id},
    )
    return uuid.UUID(str(res.scalar_one()))


async def _ensure_branch_mapping(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    branch_id: uuid.UUID,
    integration_id: uuid.UUID,
    external_store_id: str,
) -> None:
    await session.execute(
        text(
            """
            INSERT INTO public.branch_partner_mappings (
                tenant_id, branch_id, integration_id, external_store_id, is_active
            ) VALUES (:tenant_id, :branch_id, :integration_id, :external_store_id, true)
            ON CONFLICT (integration_id, external_store_id) DO NOTHING
            """
        ),
        {
            "tenant_id": tenant_id,
            "branch_id": branch_id,
            "integration_id": integration_id,
            "external_store_id": external_store_id,
        },
    )


async def seed_phase2_mvp_fixtures_on_session(
    session: AsyncSession,
    *,
    synthetic_user_password: str,
) -> SeededPhase2Fixtures:
    """
    Seeds the complete §10 synthetic fixture graph on an already-opened `ordura_app` session
    after passing live `assert_destructive_ops_allowed()` verification.
    """
    validate_synthetic_fixture_hygiene()
    if not synthetic_user_password or len(synthetic_user_password) < 12:
        raise ValueError("synthetic_user_password must be at least 12 characters.")

    pw_hash = hash_password(synthetic_user_password)

    async with session.begin():
        await switch_to_app_role(session)
        await assert_destructive_ops_allowed(
            session,
            scope="functional",
            allowed_users={REQUIRED_APP_DB_ROLE},
            allowed_current_users={REQUIRED_APP_DB_ROLE},
            operation="seed_phase2_mvp_fixtures",
        )

        # Platform-level entities require `ordura.is_platform_admin = 'true'`
        await set_platform_admin_context(session, enforce_role=False)

        sa_spec = SYNTHETIC_FIXTURE_SPEC["super_admin"]
        super_admin_id = await _upsert_user(
            session,
            tenant_id=None,
            email=sa_spec["email"],
            full_name=sa_spec["full_name"],
            role=sa_spec["role"],
            password_hash=pw_hash,
        )

        alpha_spec = SYNTHETIC_FIXTURE_SPEC["tenants"]["alpha"]
        tenant_alpha_id = await _upsert_tenant(
            session, name=alpha_spec["name"], slug=alpha_spec["slug"]
        )
        beta_spec = SYNTHETIC_FIXTURE_SPEC["tenants"]["beta"]
        tenant_beta_id = await _upsert_tenant(
            session, name=beta_spec["name"], slug=beta_spec["slug"]
        )

        # Delivery partners + status mappings v1 + SourceConfig BEFORE any raw_events (`UD-P2-05`)
        pa_spec = SYNTHETIC_FIXTURE_SPEC["partners"]["mock_partner_a"]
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

        pb_spec = SYNTHETIC_FIXTURE_SPEC["partners"]["mock_partner_b"]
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

        # Tenant Alpha branches, users, assignment, integrations & store mappings
        await set_tenant_context(session, tenant_alpha_id, enforce_role=False)
        branch_alpha_main_id = await _upsert_branch(
            session,
            tenant_id=tenant_alpha_id,
            **alpha_spec["branches"]["main"],
        )
        branch_alpha_north_id = await _upsert_branch(
            session,
            tenant_id=tenant_alpha_id,
            **alpha_spec["branches"]["north"],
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
        sm = SYNTHETIC_FIXTURE_SPEC["store_mappings"]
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

        # Tenant Beta branch, user, integration & store mapping
        await set_tenant_context(session, tenant_beta_id, enforce_role=False)
        branch_beta_central_id = await _upsert_branch(
            session,
            tenant_id=tenant_beta_id,
            **beta_spec["branches"]["central"],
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

    return SeededPhase2Fixtures(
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


async def run_seed_from_env() -> SeededPhase2Fixtures:
    """CLI entrypoint guarded fail-closed by `assert_seed_env_and_url_guard`."""
    safe_url = assert_seed_env_and_url_guard(os.environ.get("APP_DATABASE_URL"))
    synthetic_pw = (os.environ.get("ORDURA_SYNTHETIC_SEED_PASSWORD") or "").strip()
    if len(synthetic_pw) < 12:
        raise RuntimeError(
            "FAIL-CLOSED SEED GUARD: ORDURA_SYNTHETIC_SEED_PASSWORD must be set (>= 12 chars) "
            "via environment variable (no hardcoded passwords)."
        )
    engine = create_role_async_engine(safe_url, testing=True)
    try:
        from sqlalchemy.ext.asyncio import async_sessionmaker

        session_maker = async_sessionmaker(engine, expire_on_commit=False)
        async with session_maker() as session:
            return await seed_phase2_mvp_fixtures_on_session(
                session,
                synthetic_user_password=synthetic_pw,
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    fixtures = asyncio.run(run_seed_from_env())
    print(
        json.dumps(
            {
                "status": "SEEDED_ISOLATED_TEST_FIXTURES",
                "tenant_alpha_id": str(fixtures.tenant_alpha_id),
                "tenant_beta_id": str(fixtures.tenant_beta_id),
                "int_alpha_a_id": str(fixtures.int_alpha_a_id),
                "int_alpha_b_id": str(fixtures.int_alpha_b_id),
                "int_beta_a_id": str(fixtures.int_beta_a_id),
            },
            indent=2,
        )
    )
