"""
Isolated Phase 0.5 Proof-of-Concept (PoC) Verification Gate on PostgreSQL 18.4.

Executes ONLY against an independent disposable PostgreSQL 18.4 cluster (port != 5432)
inside the explicitly allowlisted `ordura_poc_test` database using dedicated `poc_ordura_*`
non-superuser roles. NEVER connects to port 5432 or `ordura_dev`.

Covers MVP physical mechanisms required before Phase 2 schema/migrations:
- POC-04 (1-A): SUPERUSER bootstrap of `public` schema ownership to `poc_ordura_migrator`,
  atomic SECURITY DEFINER creation & future `CREATE OR REPLACE` via `SET LOCAL ROLE`,
  global/schema default privileges cleanup, zero PUBLIC EXECUTE, zero dangling GRANT OPTION
  or role memberships.
- POC-04 (2): `pg_temp` object-hijacking resistance via `SET search_path = pg_catalog, public, pg_temp`.
- POC-04 (3): Role privilege boundaries (`CREATE SCHEMA`/`CREATE TABLE`/`SET ROLE` denials).
- POC-01 (1): T45 direct SELECT denial on commercial Order Core tables for worker roles.
- POC-01 (2): Fail-closed FORCE RLS + NOBYPASSRLS on `poc_ordura_definer_order_core` functions
  including cross-tenant isolation between Tenant A and Tenant B.
- POC-01 (3): Narrow 4-key `poc_ordura_definer_releaser` interface (`fn_filter_existing_order_keys`).
- POC-01 (4): T2 atomicity, `L1 -> L2 -> L3 -> L4` lock ordering, full rollback on CAS=0,
  and atomic COMMIT with `raw_events` L4 state derivation on CAS=1.
- POC-03A (structural): `Intake` T1/T1r RLS policies, `MALFORMED_JSON` -> `REJECTED` invariant,
  and sequential + concurrent `IDM-5` (`UNIQUE(integration_id, signature_fingerprint)`) for T1 and T1r.
- POC-04 (4): Queue column/row hardening, `raw_payload` & `canonical_event` isolation,
  Lease/Heartbeat/Attempt-Token fencing, Reaper `LEASE_EXPIRED`, terminal job immutability,
  `IDM-7` orders immutability, `IN-2` raw payload immutability, and append-only `order_status_history`.
"""

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from typing import Dict
import uuid
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest
import pytest_asyncio

from backend.app.core.config import settings
from tests.db_guard import (
    assert_destructive_ops_allowed,
    assert_safe_live_db,
    assert_safe_test_db_name,
    assert_safe_test_db_url,
    build_isolated_db_url,
    get_allowed_poc_admin_users,
    get_expected_isolated_port,
)

POC_ROLE_PASSWORD = "poc_test_role_pw_only"

POC_ROLES = (
    "poc_ordura_migrator",
    "poc_ordura_definer_order_core",
    "poc_ordura_definer_releaser",
    "poc_ordura_app",
    "poc_ordura_worker_queue",
    "poc_ordura_worker_parse",
    "poc_ordura_worker_apply",
)


def _get_poc_superuser_dsn() -> str:
    """Builds and strictly validates the isolated `ordura_poc_test` asyncpg DSN."""
    expected_port = get_expected_isolated_port()
    admin_users = get_allowed_poc_admin_users()
    if os.environ.get("ORDURA_POC_DATABASE_URL", "").strip():
        url = os.environ["ORDURA_POC_DATABASE_URL"].strip()
    else:
        target_db = assert_safe_test_db_name(
            os.environ.get("ORDURA_POC_DB", "ordura_poc_test"),
            scope="poc",
        )
        url = build_isolated_db_url(
            settings.async_database_url,
            target_db,
            scope="poc",
            expected_port=expected_port,
            allowed_users=admin_users,
        )

    assert_safe_test_db_url(
        url,
        scope="poc",
        expected_port=expected_port,
        allowed_users=admin_users,
    )
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


def _build_role_dsn(base_dsn: str, role_name: str, password: str) -> str:
    expected_port = get_expected_isolated_port()
    parts = urlsplit(base_dsn)
    host_port = parts.netloc.split("@")[-1]
    new_netloc = f"{role_name}:{password}@{host_port}"
    dsn = urlunsplit((parts.scheme, new_netloc, parts.path, parts.query, parts.fragment))
    assert_safe_test_db_url(
        dsn,
        scope="poc",
        expected_port=expected_port,
        allowed_users={role_name},
    )
    return dsn


async def _connect_superuser() -> asyncpg.Connection:
    expected_port = get_expected_isolated_port()
    admin_users = get_allowed_poc_admin_users()
    dsn = _get_poc_superuser_dsn()
    conn = await asyncpg.connect(dsn, timeout=5)
    await assert_safe_live_db(
        conn,
        scope="poc",
        expected_port=expected_port,
        allowed_users=admin_users,
        allowed_current_users=admin_users,
    )
    return conn


async def _connect_role(role_name: str) -> asyncpg.Connection:
    expected_port = get_expected_isolated_port()
    base_dsn = _get_poc_superuser_dsn()
    dsn = _build_role_dsn(base_dsn, role_name, POC_ROLE_PASSWORD)
    conn = await asyncpg.connect(dsn, timeout=5)
    await assert_safe_live_db(
        conn,
        scope="poc",
        expected_port=expected_port,
        allowed_users={role_name},
        allowed_current_users={role_name},
    )
    return conn


BOOTSTRAP_SCHEMA_SQL = """
DROP FUNCTION IF EXISTS public.fn_t2_get_order_control_envelope(uuid, uuid, uuid, text) CASCADE;
DROP FUNCTION IF EXISTS public.fn_t2_insert_new_order(uuid, uuid, uuid, uuid, text, timestamptz, text, text, timestamptz, timestamptz, text, numeric, char, boolean, jsonb, text, text, text, integer, uuid, uuid) CASCADE;
DROP FUNCTION IF EXISTS public.fn_t2_record_status_event(uuid, uuid, text, text, text, integer, text, text, text, timestamptz, timestamptz, boolean, text, text, uuid, uuid) CASCADE;
DROP FUNCTION IF EXISTS public.fn_filter_existing_order_keys(jsonb) CASCADE;

DROP TABLE IF EXISTS public.order_status_history CASCADE;
DROP TABLE IF EXISTS public.order_items CASCADE;
DROP TABLE IF EXISTS public.orders CASCADE;
DROP TABLE IF EXISTS public.job_attempt_history CASCADE;
DROP TABLE IF EXISTS public.processing_jobs CASCADE;
DROP TABLE IF EXISTS public.raw_events CASCADE;
DROP TABLE IF EXISTS public.integrations CASCADE;
DROP TABLE IF EXISTS public.delivery_partners CASCADE;
DROP TABLE IF EXISTS public.branches CASCADE;
DROP TABLE IF EXISTS public.tenants CASCADE;

DROP FUNCTION IF EXISTS public.trg_fn_prevent_immutable_mutation() CASCADE;
DROP FUNCTION IF EXISTS public.trg_fn_prevent_immutable_truncate() CASCADE;
DROP FUNCTION IF EXISTS public.trg_fn_raw_events_payload_guard() CASCADE;
DROP FUNCTION IF EXISTS public.trg_fn_jobs_immutable_cols_guard() CASCADE;
DROP FUNCTION IF EXISTS public.trg_fn_jobs_state_transition_guard() CASCADE;
DROP FUNCTION IF EXISTS public.trg_fn_job_attempts_write_once_guard() CASCADE;
DROP FUNCTION IF EXISTS public.trg_fn_orders_immutable_cols_guard() CASCADE;
"""


MIGRATOR_DDL_SQL = """
-- 1. Global & Schema Default Privileges Cleanup (ERD §9.2)
ALTER DEFAULT PRIVILEGES FOR ROLE poc_ordura_migrator REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

SET LOCAL ROLE poc_ordura_definer_order_core;
ALTER DEFAULT PRIVILEGES FOR ROLE poc_ordura_definer_order_core REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE poc_ordura_definer_order_core IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM PUBLIC;
RESET ROLE;

SET LOCAL ROLE poc_ordura_definer_releaser;
ALTER DEFAULT PRIVILEGES FOR ROLE poc_ordura_definer_releaser REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE poc_ordura_definer_releaser IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM PUBLIC;
RESET ROLE;

ALTER DEFAULT PRIVILEGES FOR ROLE poc_ordura_migrator IN SCHEMA public REVOKE ALL ON TABLES FROM PUBLIC, poc_ordura_app;
ALTER DEFAULT PRIVILEGES FOR ROLE poc_ordura_migrator IN SCHEMA public REVOKE ALL ON SEQUENCES FROM PUBLIC, poc_ordura_app;
ALTER DEFAULT PRIVILEGES FOR ROLE poc_ordura_migrator IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM PUBLIC, poc_ordura_app;

-- 2. MVP Core PoC Tables
CREATE TABLE public.tenants (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(150) NOT NULL,
    slug VARCHAR(100) UNIQUE NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE public.branches (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE RESTRICT,
    name VARCHAR(150) NOT NULL,
    code VARCHAR(50) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT true,
    CONSTRAINT uq_branches_tenant_id UNIQUE (tenant_id, id)
);

CREATE TABLE public.delivery_partners (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL,
    code VARCHAR(50) UNIQUE NOT NULL,
    adapter_name VARCHAR(50) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE public.integrations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE RESTRICT,
    source_id UUID NOT NULL REFERENCES public.delivery_partners(id) ON DELETE RESTRICT,
    is_active BOOLEAN NOT NULL DEFAULT true,
    CONSTRAINT uq_integrations_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_integrations_tenant_source_id UNIQUE (tenant_id, source_id, id)
);

CREATE TABLE public.raw_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE RESTRICT,
    source_id UUID NOT NULL REFERENCES public.delivery_partners(id) ON DELETE RESTRICT,
    integration_id UUID NOT NULL,
    raw_payload BYTEA NULL,
    payload_sha256 CHAR(64) NOT NULL,
    payload_size_bytes INTEGER NOT NULL,
    filtered_headers JSONB NOT NULL DEFAULT '{}'::jsonb,
    signature_fingerprint CHAR(64) NOT NULL,
    adapter_version VARCHAR(50) NULL,
    derived_state VARCHAR(20) NOT NULL,
    final_reason VARCHAR(64) NULL,
    succeeded_jobs_count INTEGER NOT NULL DEFAULT 0,
    rejected_jobs_count INTEGER NOT NULL DEFAULT 0,
    cancelled_jobs_count INTEGER NOT NULL DEFAULT 0,
    received_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    payload_purged_at TIMESTAMPTZ NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT fk_raw_events_integration FOREIGN KEY (tenant_id, source_id, integration_id)
        REFERENCES public.integrations(tenant_id, source_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_raw_events_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_raw_events_integration_sig UNIQUE (integration_id, signature_fingerprint),
    CONSTRAINT ck_raw_events_size CHECK (payload_size_bytes >= 0 AND payload_size_bytes <= 262144),
    CONSTRAINT ck_raw_events_payload_sha256_hex CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_raw_events_sig_fingerprint_hex CHECK (signature_fingerprint ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_raw_events_headers_obj CHECK (jsonb_typeof(filtered_headers) = 'object'),
    CONSTRAINT ck_raw_events_derived_state CHECK (derived_state IN ('RECEIVED', 'PARSED', 'NEEDS_REVIEW', 'SETTLED', 'REJECTED')),
    CONSTRAINT ck_raw_events_final_reason_coupling CHECK (
        (derived_state = 'REJECTED' AND final_reason IS NOT NULL AND btrim(final_reason) <> '')
        OR (derived_state <> 'REJECTED' AND final_reason IS NULL)
    ),
    CONSTRAINT ck_raw_events_job_counts_nonneg CHECK (
        succeeded_jobs_count >= 0 AND rejected_jobs_count >= 0 AND cancelled_jobs_count >= 0
    ),
    CONSTRAINT ck_raw_events_purge_sync CHECK ((raw_payload IS NULL) = (payload_purged_at IS NOT NULL))
);

CREATE TABLE public.processing_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE RESTRICT,
    source_id UUID NOT NULL REFERENCES public.delivery_partners(id) ON DELETE RESTRICT,
    integration_id UUID NOT NULL,
    raw_event_id UUID NOT NULL,
    job_type VARCHAR(20) NOT NULL,
    event_ordinal INTEGER NULL,
    state VARCHAR(24) NOT NULL,
    run_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    attempt_no INTEGER NOT NULL DEFAULT 0,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    replay_generation INTEGER NOT NULL DEFAULT 0,
    release_count SMALLINT NOT NULL DEFAULT 0,
    released_at TIMESTAMPTZ NULL,
    expires_at TIMESTAMPTZ NULL,
    attempt_token UUID NULL,
    locked_by VARCHAR(128) NULL,
    lease_expires_at TIMESTAMPTZ NULL,
    ordering_key VARCHAR(300) NULL,
    external_order_id VARCHAR(128) NULL,
    canonical_event JSONB NULL,
    adapter_version VARCHAR(50) NULL,
    mapping_version_used INTEGER NULL,
    last_outcome VARCHAR(64) NULL,
    reason_code VARCHAR(64) NULL,
    order_id UUID NULL,
    terminal_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT fk_jobs_integration FOREIGN KEY (tenant_id, source_id, integration_id)
        REFERENCES public.integrations(tenant_id, source_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_jobs_raw_event FOREIGN KEY (tenant_id, raw_event_id)
        REFERENCES public.raw_events(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_processing_jobs_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_jobs_job_type CHECK (job_type IN ('PARSE_RAW', 'APPLY_EVENT')),
    CONSTRAINT ck_jobs_state CHECK (state IN ('QUEUED', 'RUNNING', 'WAITING_FOR_ORDER', 'SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'CANCELLED')),
    CONSTRAINT ck_jobs_event_ordinal_by_type CHECK (
        (job_type = 'PARSE_RAW' AND event_ordinal IS NULL)
        OR (job_type = 'APPLY_EVENT' AND event_ordinal IS NOT NULL AND event_ordinal >= 0)
    ),
    CONSTRAINT ck_jobs_canonical_event_presence CHECK (
        (job_type = 'APPLY_EVENT' AND canonical_event IS NOT NULL AND jsonb_typeof(canonical_event) = 'object')
        OR (job_type = 'PARSE_RAW' AND canonical_event IS NULL)
    ),
    CONSTRAINT ck_jobs_counters_bounds CHECK (
        attempt_no >= 0 AND failed_attempts >= 0 AND failed_attempts <= 5 AND replay_generation >= 0 AND release_count IN (0, 1)
    ),
    CONSTRAINT ck_jobs_released_at_coupling CHECK (
        (release_count = 0 AND released_at IS NULL) OR (release_count = 1 AND released_at IS NOT NULL)
    ),
    CONSTRAINT ck_jobs_running_lease_fields CHECK (
        (state = 'RUNNING' AND attempt_token IS NOT NULL AND locked_by IS NOT NULL AND btrim(locked_by) <> '' AND lease_expires_at IS NOT NULL)
        OR (state <> 'RUNNING' AND attempt_token IS NULL AND locked_by IS NULL AND lease_expires_at IS NULL)
    ),
    CONSTRAINT ck_jobs_waiting_fields CHECK (
        (state = 'WAITING_FOR_ORDER' AND job_type = 'APPLY_EVENT' AND expires_at IS NOT NULL AND ordering_key IS NOT NULL)
        OR (state <> 'WAITING_FOR_ORDER' AND expires_at IS NULL)
    ),
    CONSTRAINT ck_jobs_apply_ordering_fields CHECK (
        (job_type = 'APPLY_EVENT' AND ordering_key IS NOT NULL AND btrim(ordering_key) <> '' AND external_order_id IS NOT NULL AND btrim(external_order_id) <> '')
        OR (job_type = 'PARSE_RAW' AND ordering_key IS NULL AND external_order_id IS NULL)
    ),
    CONSTRAINT ck_jobs_malformed_json_rejected CHECK (
        reason_code IS DISTINCT FROM 'MALFORMED_JSON' OR (job_type = 'PARSE_RAW' AND state = 'REJECTED')
    ),
    CONSTRAINT ck_jobs_last_outcome_values CHECK (
        last_outcome IS NULL OR last_outcome IN (
            'PARSE_SUCCEEDED', 'CREATED', 'UPDATED', 'DUPLICATE_IGNORED',
            'STATUS_APPLIED', 'STATUS_RECORDED_ONLY', 'ORDER_NOT_FOUND',
            'REJECTED_PARSE', 'REJECTED_INVALID', 'REJECTED_CONFLICT',
            'NEEDS_REVIEW', 'TRANSIENT_ERROR', 'MANUALLY_CANCELLED'
        )
    ),
    CONSTRAINT ck_jobs_terminal_at_coupling CHECK (
        (state IN ('SUCCEEDED', 'REJECTED', 'CANCELLED') AND terminal_at IS NOT NULL)
        OR (state NOT IN ('SUCCEEDED', 'REJECTED', 'CANCELLED') AND terminal_at IS NULL)
    ),
    CONSTRAINT ck_jobs_mapping_ver_pos CHECK (mapping_version_used IS NULL OR mapping_version_used >= 1)
);

CREATE UNIQUE INDEX uq_jobs_single_parse_raw ON public.processing_jobs (raw_event_id) WHERE job_type = 'PARSE_RAW';
CREATE UNIQUE INDEX uq_jobs_apply_event_ordinal ON public.processing_jobs (raw_event_id, event_ordinal) WHERE job_type = 'APPLY_EVENT';

CREATE TABLE public.job_attempt_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE RESTRICT,
    job_id UUID NOT NULL,
    attempt_no INTEGER NOT NULL,
    attempt_token UUID NOT NULL,
    worker_id VARCHAR(128) NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    finished_at TIMESTAMPTZ NULL,
    outcome VARCHAR(32) NULL,
    error_code VARCHAR(64) NULL,
    mapping_version_used INTEGER NULL,
    CONSTRAINT fk_attempts_job FOREIGN KEY (tenant_id, job_id)
        REFERENCES public.processing_jobs(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_attempts_job_attempt_no UNIQUE (job_id, attempt_no),
    CONSTRAINT ck_attempts_no_pos CHECK (attempt_no >= 1),
    CONSTRAINT ck_attempts_worker_nonempty CHECK (btrim(worker_id) <> ''),
    CONSTRAINT ck_attempts_outcome_values CHECK (
        outcome IS NULL OR outcome IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'WAITING', 'TRANSIENT_ERROR', 'LEASE_EXPIRED', 'LEASE_LOST')
    ),
    CONSTRAINT ck_attempts_finish_coupling CHECK (
        (outcome IS NULL AND finished_at IS NULL) OR (outcome IS NOT NULL AND finished_at IS NOT NULL AND finished_at >= started_at)
    ),
    CONSTRAINT ck_attempts_mapping_ver_pos CHECK (mapping_version_used IS NULL OR mapping_version_used >= 1)
);

CREATE UNIQUE INDEX uq_attempts_single_succeeded ON public.job_attempt_history (job_id) WHERE outcome = 'SUCCEEDED';

CREATE TABLE public.orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE RESTRICT,
    branch_id UUID NOT NULL,
    source_id UUID NOT NULL REFERENCES public.delivery_partners(id) ON DELETE RESTRICT,
    integration_id UUID NOT NULL,
    external_order_id VARCHAR(128) NOT NULL,
    placed_at TIMESTAMPTZ NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    status VARCHAR(32) NOT NULL,
    source_status_raw TEXT NULL,
    status_event_time TIMESTAMPTZ NOT NULL,
    status_received_at TIMESTAMPTZ NOT NULL,
    status_origin VARCHAR(16) NOT NULL,
    status_conflict BOOLEAN NOT NULL DEFAULT false,
    currency CHAR(3) NOT NULL,
    total_amount NUMERIC(14, 3) NOT NULL,
    content_hash CHAR(64) NOT NULL,
    content_hash_version SMALLINT NOT NULL DEFAULT 1,
    has_quality_warning BOOLEAN NOT NULL DEFAULT false,
    CONSTRAINT fk_orders_branch FOREIGN KEY (tenant_id, branch_id)
        REFERENCES public.branches(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_orders_integration FOREIGN KEY (tenant_id, source_id, integration_id)
        REFERENCES public.integrations(tenant_id, source_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_orders_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_orders_canonical_key UNIQUE (tenant_id, source_id, integration_id, external_order_id),
    CONSTRAINT ck_orders_ext_id_nonempty CHECK (btrim(external_order_id) <> ''),
    CONSTRAINT ck_orders_status_values CHECK (status IN ('NEW', 'PENDING_CONFIRMATION', 'PREPARING', 'READY', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')),
    CONSTRAINT ck_orders_status_origin_values CHECK (status_origin IN ('SOURCE', 'STAFF')),
    CONSTRAINT ck_orders_currency_iso CHECK (currency ~ '^[A-Z]{3}$'),
    CONSTRAINT ck_orders_amounts_nonneg CHECK (total_amount >= 0),
    CONSTRAINT ck_orders_content_hash_hex CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_orders_hash_version_pos CHECK (content_hash_version >= 1)
);

CREATE TABLE public.order_items (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE RESTRICT,
    order_id UUID NOT NULL,
    line_no INTEGER NOT NULL,
    item_name VARCHAR(255) NOT NULL,
    unit_price NUMERIC(14, 3) NOT NULL,
    quantity INTEGER NOT NULL,
    line_total NUMERIC(14, 3) NOT NULL,
    CONSTRAINT fk_order_items_order FOREIGN KEY (tenant_id, order_id)
        REFERENCES public.orders(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_order_items_order_line UNIQUE (order_id, line_no),
    CONSTRAINT ck_order_items_line_no_pos CHECK (line_no >= 1),
    CONSTRAINT ck_order_items_name_nonempty CHECK (btrim(item_name) <> ''),
    CONSTRAINT ck_order_items_quantity_pos CHECK (quantity > 0),
    CONSTRAINT ck_order_items_prices_nonneg CHECK (unit_price >= 0 AND line_total >= 0)
);

CREATE TABLE public.order_status_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE RESTRICT,
    order_id UUID NOT NULL,
    origin VARCHAR(16) NOT NULL,
    actor_user_id UUID NULL,
    status VARCHAR(32) NOT NULL,
    previous_status VARCHAR(32) NULL,
    source_status_raw TEXT NULL,
    mapping_version INTEGER NULL,
    external_event_id TEXT NULL,
    dedup_key TEXT NOT NULL,
    dedup_key_type VARCHAR(32) NOT NULL,
    event_time TIMESTAMPTZ NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    clock_skew_ms BIGINT NOT NULL,
    applied BOOLEAN NOT NULL,
    transition_kind VARCHAR(24) NULL,
    ignored_reason VARCHAR(40) NULL,
    raw_event_id UUID NULL,
    job_id UUID NULL,
    CONSTRAINT fk_osh_order FOREIGN KEY (tenant_id, order_id)
        REFERENCES public.orders(tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT uq_osh_tenant_order_dedup UNIQUE (tenant_id, order_id, dedup_key),
    CONSTRAINT ck_osh_origin_values CHECK (origin IN ('SOURCE', 'STAFF')),
    CONSTRAINT ck_osh_actor_origin CHECK ((origin = 'STAFF') = (actor_user_id IS NOT NULL)),
    CONSTRAINT ck_osh_status_values CHECK (status IN ('NEW', 'PENDING_CONFIRMATION', 'PREPARING', 'READY', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')),
    CONSTRAINT ck_osh_dedup_key_nonempty CHECK (btrim(dedup_key) <> ''),
    CONSTRAINT ck_osh_dedup_key_type CHECK (dedup_key_type IN ('EXTERNAL_EVENT_ID', 'FALLBACK_FINGERPRINT')),
    CONSTRAINT ck_osh_applied_outcome_coupling CHECK (
        (applied = true AND transition_kind IS NOT NULL AND ignored_reason IS NULL)
        OR (applied = false AND transition_kind IS NULL AND ignored_reason IS NOT NULL)
    )
);

-- 3. Physical Guards & Triggers
CREATE OR REPLACE FUNCTION public.trg_fn_prevent_immutable_mutation()
RETURNS TRIGGER LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'Append-only table % cannot be updated or deleted.', TG_TABLE_NAME;
END;
$$;

CREATE OR REPLACE FUNCTION public.trg_fn_prevent_immutable_truncate()
RETURNS TRIGGER LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'Append-only table % cannot be truncated.', TG_TABLE_NAME;
END;
$$;

CREATE TRIGGER trg_append_only_immutable
    BEFORE UPDATE OR DELETE ON public.order_status_history
    FOR EACH ROW EXECUTE FUNCTION public.trg_fn_prevent_immutable_mutation();

CREATE TRIGGER trg_prevent_immutable_truncate
    BEFORE TRUNCATE ON public.order_status_history
    FOR EACH STATEMENT EXECUTE FUNCTION public.trg_fn_prevent_immutable_truncate();

CREATE OR REPLACE FUNCTION public.trg_fn_raw_events_payload_guard()
RETURNS TRIGGER LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.source_id IS DISTINCT FROM OLD.source_id
       OR NEW.integration_id IS DISTINCT FROM OLD.integration_id
       OR NEW.payload_sha256 IS DISTINCT FROM OLD.payload_sha256
       OR NEW.payload_size_bytes IS DISTINCT FROM OLD.payload_size_bytes
       OR NEW.filtered_headers IS DISTINCT FROM OLD.filtered_headers
       OR NEW.signature_fingerprint IS DISTINCT FROM OLD.signature_fingerprint
       OR NEW.received_at IS DISTINCT FROM OLD.received_at THEN
        RAISE EXCEPTION 'Immutable columns on raw_events cannot be modified.';
    END IF;
    IF NEW.raw_payload IS DISTINCT FROM OLD.raw_payload THEN
        IF NOT (OLD.raw_payload IS NOT NULL AND NEW.raw_payload IS NULL AND NEW.payload_purged_at IS NOT NULL) THEN
            RAISE EXCEPTION 'IN-2: raw_payload is immutable and can only be purged to NULL.';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_raw_events_payload_guard
    BEFORE UPDATE ON public.raw_events
    FOR EACH ROW EXECUTE FUNCTION public.trg_fn_raw_events_payload_guard();

CREATE OR REPLACE FUNCTION public.trg_fn_jobs_immutable_cols_guard()
RETURNS TRIGGER LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.source_id IS DISTINCT FROM OLD.source_id
       OR NEW.integration_id IS DISTINCT FROM OLD.integration_id
       OR NEW.raw_event_id IS DISTINCT FROM OLD.raw_event_id
       OR NEW.job_type IS DISTINCT FROM OLD.job_type
       OR NEW.event_ordinal IS DISTINCT FROM OLD.event_ordinal
       OR NEW.ordering_key IS DISTINCT FROM OLD.ordering_key
       OR NEW.external_order_id IS DISTINCT FROM OLD.external_order_id
       OR NEW.canonical_event IS DISTINCT FROM OLD.canonical_event
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Immutable columns on processing_jobs cannot be modified.';
    END IF;
    IF OLD.adapter_version IS NOT NULL AND NEW.adapter_version IS DISTINCT FROM OLD.adapter_version THEN
        RAISE EXCEPTION 'adapter_version cannot be altered once recorded.';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_jobs_immutable_cols_guard
    BEFORE UPDATE ON public.processing_jobs
    FOR EACH ROW EXECUTE FUNCTION public.trg_fn_jobs_immutable_cols_guard();

CREATE OR REPLACE FUNCTION public.trg_fn_jobs_state_transition_guard()
RETURNS TRIGGER LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    v_active_token UUID;
BEGIN
    IF OLD.state IN ('SUCCEEDED', 'CANCELLED') THEN
        RAISE EXCEPTION 'LF-3: Terminal job state % cannot transition.', OLD.state;
    END IF;

    IF OLD.state = 'RUNNING' AND NEW.state = 'RUNNING' THEN
        IF OLD.lease_expires_at <= pg_catalog.clock_timestamp() THEN
            RAISE EXCEPTION 'LK-4: Cannot heartbeat an expired lease.';
        END IF;
        IF NEW.lease_expires_at <= OLD.lease_expires_at THEN
            RAISE EXCEPTION 'Heartbeat must extend lease_expires_at.';
        END IF;
        IF NEW.attempt_token IS DISTINCT FROM OLD.attempt_token
           OR NEW.locked_by IS DISTINCT FROM OLD.locked_by
           OR NEW.attempt_no IS DISTINCT FROM OLD.attempt_no
           OR NEW.failed_attempts IS DISTINCT FROM OLD.failed_attempts
           OR NEW.last_outcome IS DISTINCT FROM OLD.last_outcome
           OR NEW.reason_code IS DISTINCT FROM OLD.reason_code THEN
            RAISE EXCEPTION 'Heartbeat can only extend lease_expires_at.';
        END IF;
        RETURN NEW;
    END IF;

    IF OLD.state = 'QUEUED' AND NEW.state = 'RUNNING' THEN
        IF OLD.run_at > pg_catalog.clock_timestamp() THEN
            RAISE EXCEPTION 'Cannot claim job before run_at.';
        END IF;
        IF NEW.attempt_no <> OLD.attempt_no + 1 OR NEW.lease_expires_at <= pg_catalog.clock_timestamp() THEN
            RAISE EXCEPTION 'Invalid claim parameters.';
        END IF;
        RETURN NEW;
    END IF;

    IF OLD.state = 'RUNNING' THEN
        IF NEW.state IN ('SUCCEEDED', 'REJECTED', 'WAITING_FOR_ORDER') THEN
            v_active_token := NULLIF(pg_catalog.current_setting('ordura.active_attempt_token', true), '')::uuid;
            IF v_active_token IS NULL OR OLD.attempt_token IS DISTINCT FROM v_active_token THEN
                RAISE EXCEPTION 'LK-2: Fencing violation (attempt_token mismatch).';
            END IF;
            IF OLD.lease_expires_at <= pg_catalog.clock_timestamp() THEN
                RAISE EXCEPTION 'LK-2: Fencing violation (lease expired).';
            END IF;
            RETURN NEW;
        ELSIF NEW.state = 'NEEDS_REVIEW' THEN
            IF NEW.reason_code = 'RETRIES_EXHAUSTED' THEN
                IF NEW.failed_attempts <> OLD.failed_attempts + 1 OR NEW.failed_attempts <> 5 THEN
                    RAISE EXCEPTION 'LK-7: RETRIES_EXHAUSTED requires failed_attempts to increment to 5.';
                END IF;
                IF NEW.last_outcome IS NULL OR NEW.last_outcome IN (
                    'PARSE_SUCCEEDED', 'CREATED', 'UPDATED', 'DUPLICATE_IGNORED',
                    'STATUS_APPLIED', 'STATUS_RECORDED_ONLY', 'ORDER_NOT_FOUND',
                    'REJECTED_PARSE', 'REJECTED_INVALID', 'REJECTED_CONFLICT',
                    'TRANSIENT_ERROR', 'MANUALLY_CANCELLED'
                ) THEN
                    RAISE EXCEPTION 'RUNNING -> NEEDS_REVIEW (RETRIES_EXHAUSTED) requires last_outcome = NEEDS_REVIEW.';
                END IF;
                IF OLD.lease_expires_at >= pg_catalog.clock_timestamp() THEN
                    v_active_token := NULLIF(pg_catalog.current_setting('ordura.active_attempt_token', true), '')::uuid;
                    IF v_active_token IS NULL OR OLD.attempt_token IS DISTINCT FROM v_active_token THEN
                        RAISE EXCEPTION 'LK-2: Fencing violation (active lease requires matching attempt_token).';
                    END IF;
                END IF;
            ELSE
                v_active_token := NULLIF(pg_catalog.current_setting('ordura.active_attempt_token', true), '')::uuid;
                IF v_active_token IS NULL OR OLD.attempt_token IS DISTINCT FROM v_active_token THEN
                    RAISE EXCEPTION 'LK-2: Fencing violation (attempt_token mismatch).';
                END IF;
                IF OLD.lease_expires_at <= pg_catalog.clock_timestamp() THEN
                    RAISE EXCEPTION 'LK-2: Fencing violation (lease expired).';
                END IF;
            END IF;
            RETURN NEW;
        ELSIF NEW.state = 'QUEUED' THEN
            IF NEW.failed_attempts <> OLD.failed_attempts + 1 THEN
                RAISE EXCEPTION 'failed_attempts must increment by 1.';
            END IF;
            IF NEW.failed_attempts >= 5 THEN
                RAISE EXCEPTION 'LK-7: Jobs reaching 5 failed_attempts must transition to NEEDS_REVIEW (RETRIES_EXHAUSTED).';
            END IF;
            IF NEW.last_outcome IS NULL OR NEW.last_outcome IN (
                'PARSE_SUCCEEDED', 'CREATED', 'UPDATED', 'DUPLICATE_IGNORED',
                'STATUS_APPLIED', 'STATUS_RECORDED_ONLY', 'ORDER_NOT_FOUND',
                'REJECTED_PARSE', 'REJECTED_INVALID', 'REJECTED_CONFLICT',
                'NEEDS_REVIEW', 'MANUALLY_CANCELLED'
            ) THEN
                RAISE EXCEPTION 'RUNNING -> QUEUED requires last_outcome = TRANSIENT_ERROR.';
            END IF;
            IF NEW.reason_code = 'LEASE_EXPIRED' THEN
                IF OLD.lease_expires_at >= pg_catalog.clock_timestamp() THEN
                    RAISE EXCEPTION 'Reaper cannot expire an active lease.';
                END IF;
            ELSE
                v_active_token := NULLIF(pg_catalog.current_setting('ordura.active_attempt_token', true), '')::uuid;
                IF v_active_token IS NULL OR OLD.attempt_token IS DISTINCT FROM v_active_token THEN
                    RAISE EXCEPTION 'TF fencing violation: attempt_token mismatch.';
                END IF;
                IF OLD.lease_expires_at <= pg_catalog.clock_timestamp() THEN
                    RAISE EXCEPTION 'LK-2: Fencing violation (lease expired).';
                END IF;
            END IF;
            RETURN NEW;
        END IF;
    END IF;

    IF OLD.state = 'WAITING_FOR_ORDER' AND NEW.state = 'QUEUED' THEN
        IF OLD.release_count <> 0 OR NEW.release_count <> 1 THEN
            RAISE EXCEPTION 'Invalid Releaser transition.';
        END IF;
        RETURN NEW;
    END IF;

    IF OLD.state IN ('REJECTED', 'NEEDS_REVIEW') AND NEW.state IN ('QUEUED', 'CANCELLED') THEN
        RAISE EXCEPTION 'Manual TM transitions are deferred in MVP.';
    END IF;

    RAISE EXCEPTION 'Forbidden job transition from % to %.', OLD.state, NEW.state;
END;
$$;

CREATE TRIGGER trg_jobs_state_transition_guard
    BEFORE UPDATE ON public.processing_jobs
    FOR EACH ROW EXECUTE FUNCTION public.trg_fn_jobs_state_transition_guard();

CREATE OR REPLACE FUNCTION public.trg_fn_job_attempts_write_once_guard()
RETURNS TRIGGER LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    v_pj RECORD;
    v_active_token UUID;
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT state, attempt_no, attempt_token, locked_by, lease_expires_at
        INTO v_pj
        FROM public.processing_jobs
        WHERE tenant_id = NEW.tenant_id AND id = NEW.job_id;

        IF NOT FOUND OR v_pj.state <> 'RUNNING' OR v_pj.attempt_no <> NEW.attempt_no
           OR v_pj.attempt_token IS DISTINCT FROM NEW.attempt_token
           OR v_pj.locked_by IS DISTINCT FROM NEW.worker_id
           OR v_pj.lease_expires_at <= pg_catalog.clock_timestamp() THEN
            RAISE EXCEPTION 'Job attempt INSERT must match active RUNNING parent job.';
        END IF;
        RETURN NEW;
    END IF;

    IF OLD.outcome IS NOT NULL THEN
        RAISE EXCEPTION 'Closed job_attempt_history row is immutable.';
    END IF;

    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.job_id IS DISTINCT FROM OLD.job_id OR NEW.attempt_no IS DISTINCT FROM OLD.attempt_no
       OR NEW.attempt_token IS DISTINCT FROM OLD.attempt_token OR NEW.worker_id IS DISTINCT FROM OLD.worker_id
       OR NEW.started_at IS DISTINCT FROM OLD.started_at THEN
        RAISE EXCEPTION 'Immutable columns on job_attempt_history cannot change.';
    END IF;

    SELECT state, attempt_no, attempt_token, lease_expires_at, last_outcome, reason_code, failed_attempts
    INTO v_pj
    FROM public.processing_jobs
    WHERE tenant_id = OLD.tenant_id AND id = OLD.job_id;

    IF NEW.outcome = 'LEASE_EXPIRED' THEN
        IF NOT (
            (v_pj.state = 'RUNNING' AND v_pj.attempt_token = OLD.attempt_token AND v_pj.lease_expires_at < pg_catalog.clock_timestamp())
            OR (
                v_pj.attempt_no = OLD.attempt_no
                AND v_pj.attempt_token IS NULL
                AND (
                    (v_pj.state = 'QUEUED' AND v_pj.last_outcome = 'TRANSIENT_ERROR' AND v_pj.reason_code = 'LEASE_EXPIRED')
                    OR (v_pj.state = 'NEEDS_REVIEW' AND v_pj.last_outcome = 'NEEDS_REVIEW' AND v_pj.reason_code = 'RETRIES_EXHAUSTED' AND v_pj.failed_attempts = 5)
                )
            )
        ) THEN
            RAISE EXCEPTION 'LEASE_EXPIRED outcome requires expired parent lease or Reaper recovery.';
        END IF;
        RETURN NEW;
    END IF;

    v_active_token := NULLIF(pg_catalog.current_setting('ordura.active_attempt_token', true), '')::uuid;
    IF v_active_token IS NULL OR OLD.attempt_token IS DISTINCT FROM v_active_token THEN
        RAISE EXCEPTION 'Attempt close fencing violation: active_attempt_token mismatch.';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_job_attempts_write_once_guard
    BEFORE INSERT OR UPDATE ON public.job_attempt_history
    FOR EACH ROW EXECUTE FUNCTION public.trg_fn_job_attempts_write_once_guard();

CREATE OR REPLACE FUNCTION public.trg_fn_orders_immutable_cols_guard()
RETURNS TRIGGER LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.branch_id IS DISTINCT FROM OLD.branch_id
       OR NEW.source_id IS DISTINCT FROM OLD.source_id
       OR NEW.integration_id IS DISTINCT FROM OLD.integration_id
       OR NEW.external_order_id IS DISTINCT FROM OLD.external_order_id
       OR NEW.placed_at IS DISTINCT FROM OLD.placed_at
       OR NEW.currency IS DISTINCT FROM OLD.currency THEN
        RAISE EXCEPTION 'IDM-7: Immutable columns on orders cannot be modified.';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_orders_immutable_cols_guard
    BEFORE UPDATE ON public.orders
    FOR EACH ROW EXECUTE FUNCTION public.trg_fn_orders_immutable_cols_guard();

-- 4. Atomic SECURITY DEFINER Creation Protocol (ERD §9.5.أ)
GRANT CREATE ON SCHEMA public TO poc_ordura_definer_order_core;
SET LOCAL ROLE poc_ordura_definer_order_core;

CREATE OR REPLACE FUNCTION public.fn_t2_get_order_control_envelope(
    p_tenant_id UUID,
    p_source_id UUID,
    p_integration_id UUID,
    p_external_order_id TEXT
)
RETURNS TABLE (
    order_id UUID,
    status VARCHAR(32),
    status_event_time TIMESTAMPTZ,
    status_origin VARCHAR(16),
    status_conflict BOOLEAN,
    content_hash CHAR(64),
    has_quality_warning BOOLEAN
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    v_ctx UUID;
BEGIN
    v_ctx := NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid;
    IF v_ctx IS NULL OR v_ctx <> p_tenant_id THEN
        RAISE EXCEPTION 'Unauthorized tenant context for fn_t2_get_order_control_envelope';
    END IF;

    RETURN QUERY
    SELECT o.id, o.status, o.status_event_time, o.status_origin, o.status_conflict, o.content_hash, o.has_quality_warning
    FROM public.orders o
    WHERE o.tenant_id = p_tenant_id
      AND o.source_id = p_source_id
      AND o.integration_id = p_integration_id
      AND o.external_order_id = p_external_order_id
    FOR UPDATE;
END;
$$;

CREATE OR REPLACE FUNCTION public.fn_t2_insert_new_order(
    p_tenant_id UUID,
    p_branch_id UUID,
    p_source_id UUID,
    p_integration_id UUID,
    p_external_order_id TEXT,
    p_placed_at TIMESTAMPTZ,
    p_status TEXT,
    p_source_status_raw TEXT,
    p_status_event_time TIMESTAMPTZ,
    p_status_received_at TIMESTAMPTZ,
    p_currency TEXT,
    p_total_amount NUMERIC(14, 3),
    p_content_hash CHAR(64),
    p_has_quality_warning BOOLEAN,
    p_items JSONB,
    p_dedup_key TEXT,
    p_dedup_key_type TEXT,
    p_external_event_id TEXT,
    p_mapping_version INTEGER,
    p_raw_event_id UUID,
    p_job_id UUID
)
RETURNS TABLE (inserted BOOLEAN, order_id UUID)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    v_ctx UUID;
    v_order_id UUID;
    v_clock_skew_ms BIGINT;
BEGIN
    v_ctx := NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid;
    IF v_ctx IS NULL OR v_ctx <> p_tenant_id THEN
        RAISE EXCEPTION 'Unauthorized tenant context for fn_t2_insert_new_order';
    END IF;

    INSERT INTO public.orders (
        tenant_id, branch_id, source_id, integration_id, external_order_id,
        placed_at, status, source_status_raw, status_event_time, status_received_at,
        status_origin, currency, total_amount, content_hash, has_quality_warning
    ) VALUES (
        p_tenant_id, p_branch_id, p_source_id, p_integration_id, p_external_order_id,
        p_placed_at, p_status, p_source_status_raw, p_status_event_time, p_status_received_at,
        'SOURCE', p_currency, p_total_amount, p_content_hash, p_has_quality_warning
    )
    ON CONFLICT (tenant_id, source_id, integration_id, external_order_id) DO NOTHING
    RETURNING id INTO v_order_id;

    IF v_order_id IS NULL THEN
        SELECT o.id INTO v_order_id
        FROM public.orders o
        WHERE o.tenant_id = p_tenant_id
          AND o.source_id = p_source_id
          AND o.integration_id = p_integration_id
          AND o.external_order_id = p_external_order_id;
        RETURN QUERY SELECT false, v_order_id;
        RETURN;
    END IF;

    INSERT INTO public.order_items (
        tenant_id, order_id, line_no, item_name, unit_price, quantity, line_total
    )
    SELECT
        p_tenant_id,
        v_order_id,
        (item->>'line_no')::integer,
        item->>'item_name',
        (item->>'unit_price')::numeric(14, 3),
        (item->>'quantity')::integer,
        (item->>'line_total')::numeric(14, 3)
    FROM pg_catalog.jsonb_array_elements(p_items) AS item;

    v_clock_skew_ms := (EXTRACT(EPOCH FROM (p_status_received_at - p_status_event_time)) * 1000)::bigint;

    INSERT INTO public.order_status_history (
        tenant_id, order_id, origin, status, previous_status, source_status_raw,
        mapping_version, external_event_id, dedup_key, dedup_key_type,
        event_time, received_at, clock_skew_ms, applied, transition_kind,
        raw_event_id, job_id
    ) VALUES (
        p_tenant_id, v_order_id, 'SOURCE', p_status, NULL, p_source_status_raw,
        p_mapping_version, p_external_event_id, p_dedup_key, p_dedup_key_type,
        p_status_event_time, p_status_received_at, v_clock_skew_ms, true, 'NORMAL',
        p_raw_event_id, p_job_id
    )
    ON CONFLICT ON CONSTRAINT uq_osh_tenant_order_dedup DO NOTHING;

    RETURN QUERY SELECT true, v_order_id;
END;
$$;

CREATE OR REPLACE FUNCTION public.fn_t2_record_status_event(
    p_tenant_id UUID,
    p_order_id UUID,
    p_status TEXT,
    p_previous_status TEXT,
    p_source_status_raw TEXT,
    p_mapping_version INTEGER,
    p_external_event_id TEXT,
    p_dedup_key TEXT,
    p_dedup_key_type TEXT,
    p_event_time TIMESTAMPTZ,
    p_received_at TIMESTAMPTZ,
    p_applied BOOLEAN,
    p_transition_kind TEXT,
    p_ignored_reason TEXT,
    p_raw_event_id UUID,
    p_job_id UUID
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    v_ctx UUID;
    v_inserted UUID;
    v_clock_skew_ms BIGINT;
BEGIN
    v_ctx := NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid;
    IF v_ctx IS NULL OR v_ctx <> p_tenant_id THEN
        RAISE EXCEPTION 'Unauthorized tenant context for fn_t2_record_status_event';
    END IF;

    v_clock_skew_ms := (EXTRACT(EPOCH FROM (p_received_at - p_event_time)) * 1000)::bigint;

    INSERT INTO public.order_status_history (
        tenant_id, order_id, origin, status, previous_status, source_status_raw,
        mapping_version, external_event_id, dedup_key, dedup_key_type,
        event_time, received_at, clock_skew_ms, applied, transition_kind,
        ignored_reason, raw_event_id, job_id
    ) VALUES (
        p_tenant_id, p_order_id, 'SOURCE', p_status, p_previous_status, p_source_status_raw,
        p_mapping_version, p_external_event_id, p_dedup_key, p_dedup_key_type,
        p_event_time, p_received_at, v_clock_skew_ms, p_applied, p_transition_kind,
        p_ignored_reason, p_raw_event_id, p_job_id
    )
    ON CONFLICT ON CONSTRAINT uq_osh_tenant_order_dedup DO NOTHING
    RETURNING id INTO v_inserted;

    IF v_inserted IS NULL THEN
        RETURN false;
    END IF;

    IF p_applied THEN
        UPDATE public.orders
        SET status = p_status,
            source_status_raw = p_source_status_raw,
            status_event_time = p_event_time,
            status_received_at = p_received_at,
            status_origin = 'SOURCE',
            updated_at = pg_catalog.clock_timestamp()
        WHERE tenant_id = p_tenant_id AND id = p_order_id;
    END IF;

    RETURN true;
END;
$$;

REVOKE ALL ON FUNCTION public.fn_t2_get_order_control_envelope(uuid, uuid, uuid, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.fn_t2_insert_new_order(uuid, uuid, uuid, uuid, text, timestamptz, text, text, timestamptz, timestamptz, text, numeric, char, boolean, jsonb, text, text, text, integer, uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.fn_t2_record_status_event(uuid, uuid, text, text, text, integer, text, text, text, timestamptz, timestamptz, boolean, text, text, uuid, uuid) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION public.fn_t2_get_order_control_envelope(uuid, uuid, uuid, text) TO poc_ordura_worker_apply;
GRANT EXECUTE ON FUNCTION public.fn_t2_insert_new_order(uuid, uuid, uuid, uuid, text, timestamptz, text, text, timestamptz, timestamptz, text, numeric, char, boolean, jsonb, text, text, text, integer, uuid, uuid) TO poc_ordura_worker_apply;
GRANT EXECUTE ON FUNCTION public.fn_t2_record_status_event(uuid, uuid, text, text, text, integer, text, text, text, timestamptz, timestamptz, boolean, text, text, uuid, uuid) TO poc_ordura_worker_apply;

RESET ROLE;
REVOKE CREATE ON SCHEMA public FROM poc_ordura_definer_order_core;

-- Releaser Definer Function (4 key columns ONLY)
GRANT CREATE ON SCHEMA public TO poc_ordura_definer_releaser;
SET LOCAL ROLE poc_ordura_definer_releaser;

CREATE OR REPLACE FUNCTION public.fn_filter_existing_order_keys(p_keys JSONB)
RETURNS TABLE (
    tenant_id UUID,
    source_id UUID,
    integration_id UUID,
    external_order_id VARCHAR(128)
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
BEGIN
    RETURN QUERY
    SELECT o.tenant_id, o.source_id, o.integration_id, o.external_order_id
    FROM public.orders o
    JOIN pg_catalog.jsonb_to_recordset(p_keys) AS k(
        tenant_id UUID,
        source_id UUID,
        integration_id UUID,
        external_order_id TEXT
    )
      ON o.tenant_id = k.tenant_id
     AND o.source_id = k.source_id
     AND o.integration_id = k.integration_id
     AND o.external_order_id = k.external_order_id;
END;
$$;

REVOKE ALL ON FUNCTION public.fn_filter_existing_order_keys(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.fn_filter_existing_order_keys(jsonb) TO poc_ordura_worker_queue;

RESET ROLE;
REVOKE CREATE ON SCHEMA public FROM poc_ordura_definer_releaser;

-- 5. Clean-Slate Revoke & Least-Privilege Grants (ERD §9.3)
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM PUBLIC,
    poc_ordura_app, poc_ordura_worker_queue, poc_ordura_worker_parse, poc_ordura_worker_apply,
    poc_ordura_definer_order_core, poc_ordura_definer_releaser;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC,
    poc_ordura_app, poc_ordura_worker_queue, poc_ordura_worker_parse, poc_ordura_worker_apply,
    poc_ordura_definer_order_core, poc_ordura_definer_releaser;

GRANT SELECT ON public.tenants, public.branches, public.delivery_partners, public.integrations TO poc_ordura_app;
GRANT SELECT ON public.delivery_partners TO poc_ordura_worker_parse, poc_ordura_worker_apply;
GRANT SELECT, INSERT ON public.raw_events TO poc_ordura_app;
GRANT SELECT (id, tenant_id, source_id, integration_id, payload_sha256, payload_size_bytes, filtered_headers, signature_fingerprint, adapter_version, derived_state, final_reason, succeeded_jobs_count, rejected_jobs_count, cancelled_jobs_count, received_at, payload_purged_at, updated_at),
      UPDATE (derived_state, final_reason, succeeded_jobs_count, rejected_jobs_count, cancelled_jobs_count, updated_at)
      ON public.raw_events TO poc_ordura_worker_queue;
GRANT SELECT, UPDATE (adapter_version, derived_state, final_reason, succeeded_jobs_count, rejected_jobs_count, cancelled_jobs_count, updated_at)
      ON public.raw_events TO poc_ordura_worker_parse;
GRANT SELECT (id, tenant_id, derived_state, final_reason, succeeded_jobs_count, rejected_jobs_count, cancelled_jobs_count, updated_at),
      UPDATE (derived_state, final_reason, succeeded_jobs_count, rejected_jobs_count, cancelled_jobs_count, updated_at)
      ON public.raw_events TO poc_ordura_worker_apply;

GRANT SELECT, INSERT ON public.processing_jobs TO poc_ordura_app;
GRANT SELECT (id, tenant_id, source_id, integration_id, raw_event_id, job_type, event_ordinal, state, run_at, attempt_no, failed_attempts, replay_generation, release_count, released_at, expires_at, attempt_token, locked_by, lease_expires_at, ordering_key, external_order_id, adapter_version, mapping_version_used, last_outcome, reason_code, order_id, terminal_at, created_at, updated_at),
      UPDATE (state, run_at, attempt_no, failed_attempts, release_count, released_at, expires_at, attempt_token, locked_by, lease_expires_at, last_outcome, reason_code, updated_at)
      ON public.processing_jobs TO poc_ordura_worker_queue;
GRANT SELECT, INSERT, UPDATE (state, attempt_token, locked_by, lease_expires_at, adapter_version, last_outcome, reason_code, terminal_at, updated_at)
      ON public.processing_jobs TO poc_ordura_worker_parse;
GRANT SELECT, UPDATE (state, expires_at, attempt_token, locked_by, lease_expires_at, mapping_version_used, last_outcome, reason_code, order_id, terminal_at, updated_at)
      ON public.processing_jobs TO poc_ordura_worker_apply;

GRANT SELECT ON public.job_attempt_history TO poc_ordura_app;
GRANT SELECT, INSERT, UPDATE (finished_at, outcome, error_code) ON public.job_attempt_history TO poc_ordura_worker_queue;
GRANT SELECT, UPDATE (finished_at, outcome, error_code) ON public.job_attempt_history TO poc_ordura_worker_parse;
GRANT SELECT, UPDATE (finished_at, outcome, error_code, mapping_version_used) ON public.job_attempt_history TO poc_ordura_worker_apply;

-- Order Core grants: poc_ordura_worker_* have ZERO direct grants on Order Core tables (T45)
GRANT SELECT ON public.orders, public.order_items, public.order_status_history TO poc_ordura_app;
GRANT SELECT, INSERT, UPDATE ON public.orders TO poc_ordura_definer_order_core;
GRANT SELECT, INSERT, DELETE ON public.order_items TO poc_ordura_definer_order_core;
GRANT SELECT, INSERT ON public.order_status_history TO poc_ordura_definer_order_core;
GRANT SELECT (tenant_id, source_id, integration_id, external_order_id) ON public.orders TO poc_ordura_definer_releaser;

-- 6. ENABLE + FORCE RLS & Role-Specific Policies (ERD §9.4)
ALTER TABLE public.tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tenants FORCE ROW LEVEL SECURITY;
CREATE POLICY tenants_app_rls ON public.tenants FOR SELECT TO poc_ordura_app
    USING (id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);

ALTER TABLE public.branches ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.branches FORCE ROW LEVEL SECURITY;
CREATE POLICY branches_app_rls ON public.branches FOR SELECT TO poc_ordura_app
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);

ALTER TABLE public.delivery_partners ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.delivery_partners FORCE ROW LEVEL SECURITY;
CREATE POLICY dp_read_rls ON public.delivery_partners FOR SELECT TO poc_ordura_app, poc_ordura_worker_parse, poc_ordura_worker_apply USING (true);

ALTER TABLE public.integrations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.integrations FORCE ROW LEVEL SECURITY;
CREATE POLICY integrations_app_rls ON public.integrations FOR SELECT TO poc_ordura_app
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);

ALTER TABLE public.raw_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.raw_events FORCE ROW LEVEL SECURITY;
CREATE POLICY raw_events_app_select_rls ON public.raw_events FOR SELECT TO poc_ordura_app
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);
CREATE POLICY raw_events_app_insert_rls ON public.raw_events FOR INSERT TO poc_ordura_app
    WITH CHECK (
        tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid
        AND raw_payload IS NOT NULL
        AND payload_purged_at IS NULL
        AND ((derived_state = 'RECEIVED' AND final_reason IS NULL) OR (derived_state = 'REJECTED' AND final_reason = 'MALFORMED_JSON'))
    );
CREATE POLICY raw_events_queue_rls ON public.raw_events FOR ALL TO poc_ordura_worker_queue USING (true) WITH CHECK (true);
CREATE POLICY raw_events_parse_rls ON public.raw_events FOR ALL TO poc_ordura_worker_parse
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);
CREATE POLICY raw_events_apply_rls ON public.raw_events FOR ALL TO poc_ordura_worker_apply
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);

ALTER TABLE public.processing_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.processing_jobs FORCE ROW LEVEL SECURITY;
CREATE POLICY jobs_runtime_update_guard_restrictive_rls ON public.processing_jobs AS RESTRICTIVE FOR UPDATE
    TO poc_ordura_app, poc_ordura_worker_queue, poc_ordura_worker_parse, poc_ordura_worker_apply
    USING (state NOT IN ('SUCCEEDED', 'CANCELLED'))
    WITH CHECK (
        (state = 'RUNNING' AND attempt_token IS NOT NULL AND locked_by IS NOT NULL AND lease_expires_at IS NOT NULL)
        OR (state <> 'RUNNING' AND attempt_token IS NULL AND locked_by IS NULL AND lease_expires_at IS NULL)
    );
CREATE POLICY jobs_app_select_rls ON public.processing_jobs FOR SELECT TO poc_ordura_app
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);
CREATE POLICY jobs_app_insert_t1_rls ON public.processing_jobs FOR INSERT TO poc_ordura_app
    WITH CHECK (
        tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid
        AND job_type = 'PARSE_RAW' AND state = 'QUEUED' AND reason_code IS NULL AND last_outcome IS NULL
        AND terminal_at IS NULL AND attempt_no = 0 AND failed_attempts = 0 AND replay_generation = 0 AND release_count = 0
        AND event_ordinal IS NULL AND ordering_key IS NULL AND external_order_id IS NULL AND canonical_event IS NULL
        AND attempt_token IS NULL AND locked_by IS NULL AND lease_expires_at IS NULL AND expires_at IS NULL
        AND released_at IS NULL AND adapter_version IS NULL AND mapping_version_used IS NULL AND order_id IS NULL
    );
CREATE POLICY jobs_app_insert_t1r_rls ON public.processing_jobs FOR INSERT TO poc_ordura_app
    WITH CHECK (
        tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid
        AND job_type = 'PARSE_RAW' AND state = 'REJECTED' AND reason_code = 'MALFORMED_JSON'
        AND (last_outcome IS NULL OR last_outcome = 'REJECTED_PARSE') AND terminal_at IS NOT NULL
        AND attempt_no = 0 AND failed_attempts = 0 AND replay_generation = 0 AND release_count = 0
        AND event_ordinal IS NULL AND ordering_key IS NULL AND external_order_id IS NULL AND canonical_event IS NULL
        AND attempt_token IS NULL AND locked_by IS NULL AND lease_expires_at IS NULL AND expires_at IS NULL
        AND released_at IS NULL AND adapter_version IS NULL AND mapping_version_used IS NULL AND order_id IS NULL
    );
CREATE POLICY jobs_worker_queue_select_rls ON public.processing_jobs FOR SELECT TO poc_ordura_worker_queue USING (true);
CREATE POLICY jobs_worker_queue_lifecycle_update_rls ON public.processing_jobs FOR UPDATE TO poc_ordura_worker_queue
    USING (
        (state = 'QUEUED' AND run_at <= pg_catalog.clock_timestamp())
        OR (state = 'RUNNING')
        OR (state = 'WAITING_FOR_ORDER' AND (release_count = 0 OR expires_at < pg_catalog.clock_timestamp()))
    )
    WITH CHECK (state IN ('RUNNING', 'QUEUED', 'NEEDS_REVIEW') AND terminal_at IS NULL);
CREATE POLICY jobs_worker_parse_select_rls ON public.processing_jobs FOR SELECT TO poc_ordura_worker_parse
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);
CREATE POLICY jobs_worker_parse_insert_rls ON public.processing_jobs FOR INSERT TO poc_ordura_worker_parse
    WITH CHECK (
        tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid
        AND job_type = 'APPLY_EVENT' AND state = 'QUEUED' AND attempt_no = 0 AND failed_attempts = 0
        AND replay_generation = 0 AND release_count = 0 AND reason_code IS NULL AND terminal_at IS NULL
    );
CREATE POLICY jobs_worker_parse_update_rls ON public.processing_jobs FOR UPDATE TO poc_ordura_worker_parse
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid AND job_type = 'PARSE_RAW' AND state = 'RUNNING' AND lease_expires_at > pg_catalog.clock_timestamp())
    WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid AND job_type = 'PARSE_RAW' AND state IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW'));
CREATE POLICY jobs_worker_apply_select_rls ON public.processing_jobs FOR SELECT TO poc_ordura_worker_apply
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);
CREATE POLICY jobs_worker_apply_update_rls ON public.processing_jobs FOR UPDATE TO poc_ordura_worker_apply
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid AND job_type = 'APPLY_EVENT' AND state = 'RUNNING' AND lease_expires_at > pg_catalog.clock_timestamp())
    WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid AND job_type = 'APPLY_EVENT' AND state IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'WAITING_FOR_ORDER'));

ALTER TABLE public.job_attempt_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.job_attempt_history FORCE ROW LEVEL SECURITY;
CREATE POLICY jah_open_only_restrictive_rls ON public.job_attempt_history AS RESTRICTIVE FOR UPDATE
    TO poc_ordura_worker_queue, poc_ordura_worker_parse, poc_ordura_worker_apply
    USING (outcome IS NULL AND finished_at IS NULL)
    WITH CHECK (outcome IS NOT NULL AND finished_at IS NOT NULL);
CREATE POLICY jah_app_select_rls ON public.job_attempt_history FOR SELECT TO poc_ordura_app
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);
CREATE POLICY jah_queue_select_rls ON public.job_attempt_history FOR SELECT TO poc_ordura_worker_queue USING (true);
CREATE POLICY jah_queue_tc_insert_rls ON public.job_attempt_history FOR INSERT TO poc_ordura_worker_queue
    WITH CHECK (outcome IS NULL AND finished_at IS NULL AND error_code IS NULL AND mapping_version_used IS NULL);
CREATE POLICY jah_queue_close_rls ON public.job_attempt_history FOR UPDATE TO poc_ordura_worker_queue
    USING (outcome IS NULL)
    WITH CHECK (outcome IN ('TRANSIENT_ERROR', 'LEASE_LOST', 'LEASE_EXPIRED') AND finished_at IS NOT NULL);
CREATE POLICY jah_parse_select_rls ON public.job_attempt_history FOR SELECT TO poc_ordura_worker_parse
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);
CREATE POLICY jah_parse_close_rls ON public.job_attempt_history FOR UPDATE TO poc_ordura_worker_parse
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid AND outcome IS NULL)
    WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid AND outcome IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'LEASE_LOST') AND finished_at IS NOT NULL);
CREATE POLICY jah_apply_select_rls ON public.job_attempt_history FOR SELECT TO poc_ordura_worker_apply
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);
CREATE POLICY jah_apply_close_rls ON public.job_attempt_history FOR UPDATE TO poc_ordura_worker_apply
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid AND outcome IS NULL)
    WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid AND outcome IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'WAITING', 'LEASE_LOST') AND finished_at IS NOT NULL);

ALTER TABLE public.orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.orders FORCE ROW LEVEL SECURITY;
CREATE POLICY orders_app_select_rls ON public.orders FOR SELECT TO poc_ordura_app
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);
CREATE POLICY orders_definer_order_core_rls ON public.orders FOR ALL TO poc_ordura_definer_order_core
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);
CREATE POLICY orders_definer_releaser_keys_rls ON public.orders FOR SELECT TO poc_ordura_definer_releaser USING (true);

ALTER TABLE public.order_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.order_items FORCE ROW LEVEL SECURITY;
CREATE POLICY order_items_app_select_rls ON public.order_items FOR SELECT TO poc_ordura_app
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);
CREATE POLICY order_items_definer_order_core_rls ON public.order_items FOR ALL TO poc_ordura_definer_order_core
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);

ALTER TABLE public.order_status_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.order_status_history FORCE ROW LEVEL SECURITY;
CREATE POLICY osh_app_select_rls ON public.order_status_history FOR SELECT TO poc_ordura_app
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);
CREATE POLICY osh_definer_order_core_rls ON public.order_status_history FOR ALL TO poc_ordura_definer_order_core
    USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid);
"""


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def poc_env() -> Dict[str, uuid.UUID]:
    """
    Bootstraps isolated PoC roles, schema ownership, tables, triggers, RLS,
    and SECURITY DEFINER functions strictly inside `ordura_poc_test` on an
    independent PostgreSQL 18.4 instance (port != 5432).
    """
    expected_port = get_expected_isolated_port()
    admin_users = get_allowed_poc_admin_users()
    su_conn = await _connect_superuser()
    try:
        await assert_destructive_ops_allowed(
            su_conn,
            scope="poc",
            expected_port=expected_port,
            allowed_users=admin_users,
            allowed_current_users=admin_users,
            operation="PoC bootstrap & DDL setup",
        )

        for role in POC_ROLES:
            is_definer = "definer" in role
            login_clause = "NOLOGIN" if is_definer else f"LOGIN PASSWORD '{POC_ROLE_PASSWORD}'"
            await su_conn.execute(
                f"""
                DO $$
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
                        CREATE ROLE {role} WITH {login_clause}
                            NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT;
                    END IF;
                END $$;
                """
            )

        await su_conn.execute(
            "GRANT poc_ordura_definer_order_core, poc_ordura_definer_releaser "
            "TO poc_ordura_migrator WITH INHERIT FALSE, SET TRUE, ADMIN FALSE"
        )

        await su_conn.execute(BOOTSTRAP_SCHEMA_SQL)
        await su_conn.execute("GRANT CREATE ON DATABASE ordura_poc_test TO poc_ordura_migrator")
        await su_conn.execute("ALTER SCHEMA public OWNER TO poc_ordura_migrator")
        await su_conn.execute("REVOKE CREATE ON DATABASE ordura_poc_test FROM poc_ordura_migrator")

        await su_conn.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        await su_conn.execute(
            "REVOKE ALL ON SCHEMA public FROM poc_ordura_app, poc_ordura_worker_queue, "
            "poc_ordura_worker_parse, poc_ordura_worker_apply, "
            "poc_ordura_definer_order_core, poc_ordura_definer_releaser"
        )
        await su_conn.execute(
            "GRANT USAGE ON SCHEMA public TO poc_ordura_app, poc_ordura_worker_queue, "
            "poc_ordura_worker_parse, poc_ordura_worker_apply, "
            "poc_ordura_definer_order_core, poc_ordura_definer_releaser"
        )
    finally:
        await su_conn.close()

    mig_conn = await _connect_role("poc_ordura_migrator")
    try:
        async with mig_conn.transaction():
            await mig_conn.execute(MIGRATOR_DDL_SQL)
    finally:
        await mig_conn.close()

    ids = {
        "tenant_a_id": uuid.uuid4(),
        "tenant_b_id": uuid.uuid4(),
        "branch_a_id": uuid.uuid4(),
        "branch_b_id": uuid.uuid4(),
        "source_a_id": uuid.uuid4(),
        "integration_a_id": uuid.uuid4(),
        "integration_b_id": uuid.uuid4(),
    }
    su_conn = await _connect_superuser()
    try:
        async with su_conn.transaction():
            await su_conn.execute(
                "INSERT INTO public.tenants (id, name, slug) VALUES ($1, 'PoC Kitchen A', 'poc-a'), ($2, 'PoC Kitchen B', 'poc-b')",
                ids["tenant_a_id"],
                ids["tenant_b_id"],
            )
            await su_conn.execute(
                "INSERT INTO public.branches (id, tenant_id, name, code) VALUES ($1, $2, 'Branch A', 'BR-A'), ($3, $4, 'Branch B', 'BR-B')",
                ids["branch_a_id"],
                ids["tenant_a_id"],
                ids["branch_b_id"],
                ids["tenant_b_id"],
            )
            await su_conn.execute(
                "INSERT INTO public.delivery_partners (id, name, code, adapter_name) VALUES ($1, 'Mock Partner A', 'mock_a', 'partner_a')",
                ids["source_a_id"],
            )
            await su_conn.execute(
                "INSERT INTO public.integrations (id, tenant_id, source_id) VALUES ($1, $2, $3), ($4, $5, $3)",
                ids["integration_a_id"],
                ids["tenant_a_id"],
                ids["source_a_id"],
                ids["integration_b_id"],
                ids["tenant_b_id"],
            )
    finally:
        await su_conn.close()

    try:
        yield ids
    finally:
        teardown_conn = await _connect_superuser()
        try:
            await assert_destructive_ops_allowed(
                teardown_conn,
                scope="poc",
                expected_port=expected_port,
                allowed_users=admin_users,
                allowed_current_users=admin_users,
                operation="PoC teardown cleanup",
            )
            await teardown_conn.execute(BOOTSTRAP_SCHEMA_SQL)
            await teardown_conn.execute("ALTER SCHEMA public OWNER TO postgres")
            await teardown_conn.execute("GRANT USAGE, CREATE ON SCHEMA public TO PUBLIC")
        finally:
            await teardown_conn.close()


# =============================================================================
# POC-04 (1-A, 2, 3): Bootstrap, Atomic Definer Creation, pg_temp & Privileges
# =============================================================================

async def test_poc04_1a_bootstrap_schema_ownership_and_atomic_definer_creation(poc_env):
    su = await _connect_superuser()
    try:
        nspowner = await su.fetchval(
            "SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'public'"
        )
        assert nspowner == "poc_ordura_migrator"

        has_create_db = await su.fetchval(
            "SELECT has_database_privilege('poc_ordura_migrator', 'ordura_poc_test', 'CREATE')"
        )
        assert has_create_db is False

        # All PoC roles must be NOSUPERUSER NOBYPASSRLS NOINHERIT
        role_rows = await su.fetch(
            "SELECT rolname, rolsuper, rolbypassrls, rolinherit, rolcanlogin FROM pg_roles WHERE rolname LIKE 'poc_ordura_%'"
        )
        assert len(role_rows) == len(POC_ROLES)
        for rr in role_rows:
            assert rr["rolsuper"] is False
            assert rr["rolbypassrls"] is False
            assert rr["rolinherit"] is False
            if "definer" in rr["rolname"]:
                assert rr["rolcanlogin"] is False
            else:
                assert rr["rolcanlogin"] is True

        # Only poc_ordura_migrator holds SET-only non-inherited membership on definers
        members = await su.fetch(
            """
            SELECT r.rolname AS role_name, m.rolname AS member_name,
                   am.inherit_option, am.set_option, am.admin_option
            FROM pg_auth_members am
            JOIN pg_roles r ON r.oid = am.roleid
            JOIN pg_roles m ON m.oid = am.member
            WHERE r.rolname LIKE 'poc_ordura_%' OR m.rolname LIKE 'poc_ordura_%'
            ORDER BY r.rolname, m.rolname
            """
        )
        assert {
            (r["member_name"], r["role_name"], r["inherit_option"], r["set_option"], r["admin_option"])
            for r in members
        } == {
            ("poc_ordura_migrator", "poc_ordura_definer_order_core", False, True, False),
            ("poc_ordura_migrator", "poc_ordura_definer_releaser", False, True, False),
        }

        # Verify definer ownership, zero PUBLIC EXECUTE, and pg_temp last in search_path
        procs = await su.fetch(
            """
            SELECT p.oid,
                   p.proname,
                   pg_get_userbyid(p.proowner) AS owner,
                   p.prosecdef,
                   p.proconfig,
                   has_function_privilege('public', p.oid, 'EXECUTE') AS public_can_execute,
                   COALESCE((
                       SELECT COUNT(*)
                       FROM pg_catalog.aclexplode(p.proacl) AS a
                       WHERE a.grantee = 0
                   ), 0) AS public_acl_entries
            FROM pg_proc p
            JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public' AND p.proname IN (
                'fn_t2_get_order_control_envelope',
                'fn_t2_insert_new_order',
                'fn_t2_record_status_event',
                'fn_filter_existing_order_keys'
            )
            """
        )
        assert len(procs) == 4
        for proc in procs:
            assert proc["prosecdef"] is True
            assert "search_path=pg_catalog, public, pg_temp" in proc["proconfig"]
            assert proc["public_can_execute"] is False
            assert proc["public_acl_entries"] == 0
            if proc["proname"] == "fn_filter_existing_order_keys":
                assert proc["owner"] == "poc_ordura_definer_releaser"
                assert await su.fetchval(
                    "SELECT has_function_privilege('poc_ordura_worker_queue', $1::oid, 'EXECUTE')",
                    proc["oid"],
                ) is True
                assert await su.fetchval(
                    "SELECT has_function_privilege('poc_ordura_worker_apply', $1::oid, 'EXECUTE')",
                    proc["oid"],
                ) is False
            else:
                assert proc["owner"] == "poc_ordura_definer_order_core"
                assert await su.fetchval(
                    "SELECT has_function_privilege('poc_ordura_worker_apply', $1::oid, 'EXECUTE')",
                    proc["oid"],
                ) is True
                assert await su.fetchval(
                    "SELECT has_function_privilege('poc_ordura_worker_queue', $1::oid, 'EXECUTE')",
                    proc["oid"],
                ) is False

        # Verify pg_default_acl contains zero PUBLIC entries for our PoC roles
        default_acls = await su.fetch(
            """
            SELECT pg_get_userbyid(d.defaclrole) AS def_role,
                   COALESCE((
                       SELECT COUNT(*)
                       FROM pg_catalog.aclexplode(d.defaclacl) AS a
                       WHERE a.grantee = 0
                   ), 0) AS public_acl_entries
            FROM pg_default_acl d
            WHERE pg_get_userbyid(d.defaclrole) LIKE 'poc_ordura_%'
            """
        )
        assert len(default_acls) >= 3
        for da in default_acls:
            assert da["public_acl_entries"] == 0

        # No runtime or definer role retains CREATE on schema public
        for role in POC_ROLES:
            if role == "poc_ordura_migrator":
                continue
            assert (
                await su.fetchval(f"SELECT has_schema_privilege('{role}', 'public', 'CREATE')")
            ) is False
    finally:
        await su.close()

    # Verify future migration CREATE OR REPLACE compatibility with INHERIT FALSE (ERD §9.5.أ)
    mig = await _connect_role("poc_ordura_migrator")
    try:
        async with mig.transaction():
            await mig.execute("GRANT CREATE ON SCHEMA public TO poc_ordura_definer_releaser")
            await mig.execute("SET LOCAL ROLE poc_ordura_definer_releaser")
            await mig.execute(
                """
                CREATE OR REPLACE FUNCTION public.fn_filter_existing_order_keys(p_keys JSONB)
                RETURNS TABLE (
                    tenant_id UUID,
                    source_id UUID,
                    integration_id UUID,
                    external_order_id VARCHAR(128)
                )
                LANGUAGE plpgsql
                SECURITY DEFINER
                SET search_path = pg_catalog, public, pg_temp
                AS $$
                BEGIN
                    RETURN QUERY
                    SELECT o.tenant_id, o.source_id, o.integration_id, o.external_order_id
                    FROM public.orders o
                    JOIN pg_catalog.jsonb_to_recordset(p_keys) AS k(
                        tenant_id UUID,
                        source_id UUID,
                        integration_id UUID,
                        external_order_id TEXT
                    )
                      ON o.tenant_id = k.tenant_id
                     AND o.source_id = k.source_id
                     AND o.integration_id = k.integration_id
                     AND o.external_order_id = k.external_order_id;
                END;
                $$;
                """
            )
            await mig.execute("RESET ROLE")
            await mig.execute("REVOKE CREATE ON SCHEMA public FROM poc_ordura_definer_releaser")
    finally:
        await mig.close()


async def test_poc04_2_pg_temp_hijacking_resistance(poc_env):
    worker = await _connect_role("poc_ordura_worker_apply")
    try:
        async with worker.transaction():
            await worker.execute(
                "CREATE TEMP TABLE orders (id uuid, status text, status_event_time timestamptz, "
                "status_origin text, status_conflict boolean, content_hash char(64), has_quality_warning boolean)"
            )
            await worker.execute(
                "INSERT INTO pg_temp.orders VALUES ($1, 'CANCELLED', clock_timestamp(), 'SOURCE', true, repeat('f', 64), true)",
                uuid.uuid4(),
            )
            await worker.execute(
                "SELECT set_config('ordura.current_tenant_id', $1, true)",
                str(poc_env["tenant_a_id"]),
            )
            rows = await worker.fetch(
                "SELECT * FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                poc_env["tenant_a_id"],
                poc_env["source_a_id"],
                poc_env["integration_a_id"],
                "NON-EXISTENT-TEMP-HIJACK",
            )
            assert rows == []
    finally:
        await worker.close()


async def test_poc04_3_role_privilege_and_set_role_isolation(poc_env):
    mig = await _connect_role("poc_ordura_migrator")
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await mig.execute("CREATE SCHEMA rogue_schema")
    finally:
        await mig.close()

    for role in ("poc_ordura_app", "poc_ordura_worker_queue", "poc_ordura_worker_parse", "poc_ordura_worker_apply"):
        conn = await _connect_role(role)
        try:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.execute("CREATE TABLE public.rogue_tbl (x int)")
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.execute("CREATE FUNCTION public.rogue_fn() RETURNS int LANGUAGE sql AS 'SELECT 1'")
            for target in POC_ROLES:
                if target == role:
                    continue
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await conn.execute(f"SET ROLE {target}")
        finally:
            await conn.close()


# =============================================================================
# POC-01 (1..4): T45 Isolation, RLS Fail-Closed, Releaser 4-Key, T2 Atomicity
# =============================================================================

async def test_poc01_1_t45_worker_direct_select_denied(poc_env):
    for worker_role in ("poc_ordura_worker_apply", "poc_ordura_worker_queue", "poc_ordura_worker_parse"):
        conn = await _connect_role(worker_role)
        try:
            for tbl in ("orders", "order_items", "order_status_history"):
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await conn.fetch(f"SELECT * FROM public.{tbl}")
        finally:
            await conn.close()


async def test_poc01_2_definer_order_core_rls_fail_closed(poc_env):
    worker = await _connect_role("poc_ordura_worker_apply")
    now = datetime.now(timezone.utc)
    try:
        # 1. Absent tenant context -> raises authorization exception
        with pytest.raises(asyncpg.RaiseError):
            async with worker.transaction():
                await worker.fetch(
                    "SELECT * FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                    poc_env["tenant_a_id"],
                    poc_env["source_a_id"],
                    poc_env["integration_a_id"],
                    "ORD-A-RLS",
                )

        # 2. Mismatched tenant context -> raises authorization exception
        with pytest.raises(asyncpg.RaiseError):
            async with worker.transaction():
                await worker.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_b_id"]))
                await worker.fetch(
                    "SELECT * FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                    poc_env["tenant_a_id"],
                    poc_env["source_a_id"],
                    poc_env["integration_a_id"],
                    "ORD-A-RLS",
                )

        # 3. Create order under Tenant A, then verify Tenant B cannot read or append status to it
        async with worker.transaction():
            await worker.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
            ins = await worker.fetchrow(
                "SELECT * FROM public.fn_t2_insert_new_order($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21)",
                poc_env["tenant_a_id"], poc_env["branch_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"],
                "ORD-A-RLS", now, "NEW", "placed", now, now, "SAR", Decimal("45.000"), "c" * 64, False,
                json.dumps([{"line_no": 1, "item_name": "Wrap", "unit_price": "45.000", "quantity": 1, "line_total": "45.000"}]),
                "evt-rls-a-1", "EXTERNAL_EVENT_ID", "evt-rls-a-1", 1, uuid.uuid4(), uuid.uuid4(),
            )
            assert ins["inserted"] is True
            tenant_a_order_id = ins["order_id"]

        # Tenant B queries envelope -> 0 rows
        async with worker.transaction():
            await worker.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_b_id"]))
            b_rows = await worker.fetch(
                "SELECT * FROM public.fn_t2_get_order_control_envelope($1, $2, $3, $4)",
                poc_env["tenant_b_id"], poc_env["source_a_id"], poc_env["integration_b_id"], "ORD-A-RLS",
            )
            assert b_rows == []

        # Tenant B tries to append status event to Tenant A's order_id -> blocked by Composite FK + RLS
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with worker.transaction():
                await worker.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_b_id"]))
                await worker.fetchval(
                    "SELECT public.fn_t2_record_status_event($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16)",
                    poc_env["tenant_b_id"], tenant_a_order_id, "PREPARING", "NEW", "prep", 1,
                    "evt-x-tenant", "evt-x-tenant", "EXTERNAL_EVENT_ID", now, now, True, "NORMAL", None,
                    uuid.uuid4(), uuid.uuid4(),
                )
    finally:
        await worker.close()

    # 4. poc_ordura_app fail-closed RLS: absent context -> 0 rows, Tenant B -> 0 rows, Tenant A -> 1 row
    app_conn = await _connect_role("poc_ordura_app")
    try:
        async with app_conn.transaction():
            assert await app_conn.fetchval("SELECT COUNT(*) FROM public.orders WHERE id = $1", tenant_a_order_id) == 0
            assert await app_conn.fetchval("SELECT COUNT(*) FROM public.order_items WHERE order_id = $1", tenant_a_order_id) == 0
            assert await app_conn.fetchval("SELECT COUNT(*) FROM public.order_status_history WHERE order_id = $1", tenant_a_order_id) == 0

        async with app_conn.transaction():
            await app_conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_b_id"]))
            assert await app_conn.fetchval("SELECT COUNT(*) FROM public.orders WHERE id = $1", tenant_a_order_id) == 0
            assert await app_conn.fetchval("SELECT COUNT(*) FROM public.order_items WHERE order_id = $1", tenant_a_order_id) == 0
            assert await app_conn.fetchval("SELECT COUNT(*) FROM public.order_status_history WHERE order_id = $1", tenant_a_order_id) == 0

        async with app_conn.transaction():
            await app_conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
            assert await app_conn.fetchval("SELECT COUNT(*) FROM public.orders WHERE id = $1", tenant_a_order_id) == 1
            assert await app_conn.fetchval("SELECT COUNT(*) FROM public.order_items WHERE order_id = $1", tenant_a_order_id) == 1
            assert await app_conn.fetchval("SELECT COUNT(*) FROM public.order_status_history WHERE order_id = $1", tenant_a_order_id) == 1
    finally:
        await app_conn.close()


async def test_poc01_3_releaser_narrow_4_key_interface(poc_env):
    su = await _connect_superuser()
    try:
        for col in ("tenant_id", "source_id", "integration_id", "external_order_id"):
            assert await su.fetchval(
                "SELECT has_column_privilege('poc_ordura_definer_releaser', 'public.orders', $1, 'SELECT')",
                col,
            ) is True
        for commercial_col in ("total_amount", "status", "content_hash", "currency"):
            assert await su.fetchval(
                "SELECT has_column_privilege('poc_ordura_definer_releaser', 'public.orders', $1, 'SELECT')",
                commercial_col,
            ) is False
    finally:
        await su.close()

    for denied_role in ("poc_ordura_worker_apply", "poc_ordura_app", "poc_ordura_worker_parse"):
        c = await _connect_role(denied_role)
        try:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await c.fetch("SELECT * FROM public.fn_filter_existing_order_keys('[]'::jsonb)")
        finally:
            await c.close()

    w_apply = await _connect_role("poc_ordura_worker_apply")
    try:
        now = datetime.now(timezone.utc)
        async with w_apply.transaction():
            await w_apply.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
            res = await w_apply.fetchrow(
                "SELECT * FROM public.fn_t2_insert_new_order($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21)",
                poc_env["tenant_a_id"],
                poc_env["branch_a_id"],
                poc_env["source_a_id"],
                poc_env["integration_a_id"],
                "ORD-REL-1",
                now,
                "NEW",
                "placed",
                now,
                now,
                "SAR",
                Decimal("120.000"),
                "a" * 64,
                False,
                json.dumps([{"line_no": 1, "item_name": "Meal", "unit_price": "120.000", "quantity": 1, "line_total": "120.000"}]),
                "evt-rel-1",
                "EXTERNAL_EVENT_ID",
                "evt-rel-1",
                1,
                uuid.uuid4(),
                uuid.uuid4(),
            )
            assert res["inserted"] is True
    finally:
        await w_apply.close()

    w_queue = await _connect_role("poc_ordura_worker_queue")
    try:
        keys_payload = json.dumps([
            {
                "tenant_id": str(poc_env["tenant_a_id"]),
                "source_id": str(poc_env["source_a_id"]),
                "integration_id": str(poc_env["integration_a_id"]),
                "external_order_id": "ORD-REL-1",
            },
            {
                "tenant_id": str(poc_env["tenant_b_id"]),
                "source_id": str(poc_env["source_a_id"]),
                "integration_id": str(poc_env["integration_b_id"]),
                "external_order_id": "ORD-MISSING",
            },
        ])
        rows = await w_queue.fetch("SELECT * FROM public.fn_filter_existing_order_keys($1::jsonb)", keys_payload)
        assert len(rows) == 1
        assert dict(rows[0]) == {
            "tenant_id": poc_env["tenant_a_id"],
            "source_id": poc_env["source_a_id"],
            "integration_id": poc_env["integration_a_id"],
            "external_order_id": "ORD-REL-1",
        }
    finally:
        await w_queue.close()


async def test_poc01_4_t2_atomicity_lock_order_and_cas_rollback(poc_env):
    app_conn = await _connect_role("poc_ordura_app")
    raw_id = uuid.uuid4()
    parse_job_id = uuid.uuid4()
    apply_job_id = uuid.uuid4()
    ext_order_id = f"ORD-T2-{uuid.uuid4().hex[:8]}"
    ordering_key = f"{poc_env['tenant_a_id']}:{poc_env['source_a_id']}:{poc_env['integration_a_id']}:{ext_order_id}"

    try:
        async with app_conn.transaction():
            await app_conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
            await app_conn.execute(
                """
                INSERT INTO public.raw_events (
                    id, tenant_id, source_id, integration_id, raw_payload,
                    payload_sha256, payload_size_bytes, signature_fingerprint, derived_state
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'RECEIVED')
                """,
                raw_id, poc_env["tenant_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"],
                b'{"order":"t2"}', hashlib.sha256(b'{"order":"t2"}').hexdigest(), 14,
                hashlib.sha256(str(raw_id).encode()).hexdigest(),
            )
            await app_conn.execute(
                """
                INSERT INTO public.processing_jobs (
                    id, tenant_id, source_id, integration_id, raw_event_id, job_type, state
                ) VALUES ($1,$2,$3,$4,$5,'PARSE_RAW','QUEUED')
                """,
                parse_job_id, poc_env["tenant_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"], raw_id,
            )
    finally:
        await app_conn.close()

    parse_conn = await _connect_role("poc_ordura_worker_parse")
    try:
        async with parse_conn.transaction():
            await parse_conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
            await parse_conn.execute(
                """
                INSERT INTO public.processing_jobs (
                    id, tenant_id, source_id, integration_id, raw_event_id,
                    job_type, event_ordinal, state, ordering_key, external_order_id, canonical_event
                ) VALUES ($1,$2,$3,$4,$5,'APPLY_EVENT',0,'QUEUED',$6,$7,$8::jsonb)
                """,
                apply_job_id, poc_env["tenant_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"],
                raw_id, ordering_key, ext_order_id, json.dumps({"kind": "ORDER_UPSERT"}),
            )
    finally:
        await parse_conn.close()

    q_conn = await _connect_role("poc_ordura_worker_queue")
    attempt_token = uuid.uuid4()
    try:
        async with q_conn.transaction():
            claimed = await q_conn.fetchrow(
                """
                UPDATE public.processing_jobs
                SET state = 'RUNNING',
                    attempt_no = attempt_no + 1,
                    attempt_token = $1,
                    locked_by = 'poc-worker-1',
                    lease_expires_at = pg_catalog.clock_timestamp() + interval '60 seconds',
                    updated_at = pg_catalog.clock_timestamp()
                WHERE id = $2 AND state = 'QUEUED' AND run_at <= pg_catalog.clock_timestamp()
                RETURNING id, attempt_no
                """,
                attempt_token, apply_job_id,
            )
            assert claimed is not None
            await q_conn.execute(
                """
                INSERT INTO public.job_attempt_history (tenant_id, job_id, attempt_no, attempt_token, worker_id)
                VALUES ($1,$2,$3,$4,'poc-worker-1')
                """,
                poc_env["tenant_a_id"], apply_job_id, claimed["attempt_no"], attempt_token,
            )
    finally:
        await q_conn.close()

    # 1. T2 with wrong attempt_token at Final CAS (L3) -> 0 rows -> full ROLLBACK -> zero Order Core rows
    a_conn = await _connect_role("poc_ordura_worker_apply")
    now = datetime.now(timezone.utc)
    wrong_token = uuid.uuid4()
    try:
        tx = a_conn.transaction(isolation="read_committed")
        await tx.start()
        try:
            await a_conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
            await a_conn.execute("SELECT set_config('ordura.active_attempt_token', $1, true)", str(wrong_token))
            await a_conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", ordering_key)
            ins = await a_conn.fetchrow(
                "SELECT * FROM public.fn_t2_insert_new_order($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21)",
                poc_env["tenant_a_id"], poc_env["branch_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"],
                ext_order_id, now, "NEW", "placed", now, now, "SAR", Decimal("50.000"), "b" * 64, False,
                json.dumps([{"line_no": 1, "item_name": "Burger", "unit_price": "50.000", "quantity": 1, "line_total": "50.000"}]),
                "evt-t2-1", "EXTERNAL_EVENT_ID", "evt-t2-1", 1, raw_id, apply_job_id,
            )
            assert ins["inserted"] is True
            cas_row = await a_conn.fetchrow(
                """
                UPDATE public.processing_jobs
                SET state = 'SUCCEEDED',
                    last_outcome = 'CREATED',
                    order_id = $1,
                    attempt_token = NULL,
                    locked_by = NULL,
                    lease_expires_at = NULL,
                    terminal_at = pg_catalog.clock_timestamp(),
                    updated_at = pg_catalog.clock_timestamp()
                WHERE id = $2 AND attempt_token = $3 AND state = 'RUNNING' AND lease_expires_at > pg_catalog.clock_timestamp()
                RETURNING id
                """,
                ins["order_id"], apply_job_id, wrong_token,
            )
            assert cas_row is None
            await tx.rollback()
        except Exception:
            await tx.rollback()
            raise
    finally:
        await a_conn.close()

    check_app = await _connect_role("poc_ordura_app")
    try:
        async with check_app.transaction():
            await check_app.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
            assert await check_app.fetchval("SELECT COUNT(*) FROM public.orders WHERE external_order_id = $1", ext_order_id) == 0
            assert await check_app.fetchval("SELECT derived_state FROM public.raw_events WHERE id = $1", raw_id) == "RECEIVED"
    finally:
        await check_app.close()

    # 2. T2 with valid attempt_token (L1 -> L2 -> L3 CAS=1 -> L4 derive -> COMMIT)
    a_conn = await _connect_role("poc_ordura_worker_apply")
    try:
        async with a_conn.transaction(isolation="read_committed"):
            await a_conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
            await a_conn.execute("SELECT set_config('ordura.active_attempt_token', $1, true)", str(attempt_token))
            # L1
            await a_conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", ordering_key)
            # L2
            ins = await a_conn.fetchrow(
                "SELECT * FROM public.fn_t2_insert_new_order($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21)",
                poc_env["tenant_a_id"], poc_env["branch_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"],
                ext_order_id, now, "NEW", "placed", now, now, "SAR", Decimal("50.000"), "b" * 64, False,
                json.dumps([{"line_no": 1, "item_name": "Burger", "unit_price": "50.000", "quantity": 1, "line_total": "50.000"}]),
                "evt-t2-1", "EXTERNAL_EVENT_ID", "evt-t2-1", 1, raw_id, apply_job_id,
            )
            # L3
            cas_row = await a_conn.fetchrow(
                """
                UPDATE public.processing_jobs
                SET state = 'SUCCEEDED',
                    last_outcome = 'CREATED',
                    order_id = $1,
                    attempt_token = NULL,
                    locked_by = NULL,
                    lease_expires_at = NULL,
                    terminal_at = pg_catalog.clock_timestamp(),
                    updated_at = pg_catalog.clock_timestamp()
                WHERE id = $2 AND attempt_token = $3 AND state = 'RUNNING' AND lease_expires_at > pg_catalog.clock_timestamp()
                RETURNING id
                """,
                ins["order_id"], apply_job_id, attempt_token,
            )
            assert cas_row is not None
            await a_conn.execute(
                """
                UPDATE public.job_attempt_history
                SET finished_at = pg_catalog.clock_timestamp(), outcome = 'SUCCEEDED', mapping_version_used = 1
                WHERE job_id = $1 AND attempt_token = $2
                """,
                apply_job_id, attempt_token,
            )
            # L4: lock raw_events row and update derived_state
            await a_conn.fetchval("SELECT id FROM public.raw_events WHERE id = $1 FOR UPDATE", raw_id)
            await a_conn.execute(
                """
                UPDATE public.raw_events
                SET derived_state = 'SETTLED', succeeded_jobs_count = 1, updated_at = pg_catalog.clock_timestamp()
                WHERE id = $1
                """,
                raw_id,
            )
    finally:
        await a_conn.close()

    check_app = await _connect_role("poc_ordura_app")
    try:
        async with check_app.transaction():
            await check_app.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
            assert await check_app.fetchval("SELECT COUNT(*) FROM public.orders WHERE external_order_id = $1", ext_order_id) == 1
            assert await check_app.fetchval("SELECT derived_state FROM public.raw_events WHERE id = $1", raw_id) == "SETTLED"
    finally:
        await check_app.close()


# =============================================================================
# POC-03A (Structural): Intake T1/T1r RLS & Sequential + Concurrent IDM-5
# =============================================================================

async def test_poc03a_structural_intake_t1_t1r_rls_and_idm5(poc_env):
    app_conn = await _connect_role("poc_ordura_app")
    try:
        bad_raw = uuid.uuid4()
        async with app_conn.transaction():
            await app_conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
            await app_conn.execute(
                """
                INSERT INTO public.raw_events (
                    id, tenant_id, source_id, integration_id, raw_payload,
                    payload_sha256, payload_size_bytes, signature_fingerprint, derived_state
                ) VALUES ($1,$2,$3,$4,$5,$6,2,$7,'RECEIVED')
                """,
                bad_raw, poc_env["tenant_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"],
                b"{}", hashlib.sha256(b"{}").hexdigest(), hashlib.sha256(b"sig-bad-check").hexdigest(),
            )
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await app_conn.execute("SAVEPOINT sp1")
                await app_conn.execute(
                    """
                    INSERT INTO public.processing_jobs (
                        tenant_id, source_id, integration_id, raw_event_id,
                        job_type, event_ordinal, state, ordering_key, external_order_id, canonical_event
                    ) VALUES ($1,$2,$3,$4,'APPLY_EVENT',0,'QUEUED','k','o','{}'::jsonb)
                    """,
                    poc_env["tenant_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"], bad_raw,
                )
            await app_conn.execute("ROLLBACK TO SAVEPOINT sp1")

            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await app_conn.execute("SAVEPOINT sp2")
                await app_conn.execute(
                    """
                    INSERT INTO public.processing_jobs (
                        tenant_id, source_id, integration_id, raw_event_id,
                        job_type, state, reason_code
                    ) VALUES ($1,$2,$3,$4,'PARSE_RAW','QUEUED','MALFORMED_JSON')
                    """,
                    poc_env["tenant_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"], bad_raw,
                )
            await app_conn.execute("ROLLBACK TO SAVEPOINT sp2")

        # T1r (Malformed JSON) + sequential resend IDM-5 returns original raw_event_id
        t1r_sig = hashlib.sha256(b"t1r-malformed-unique-sig").hexdigest()
        t1r_bytes = b"{bad_json"

        async def send_t1r_once() -> uuid.UUID:
            c = await _connect_role("poc_ordura_app")
            try:
                async with c.transaction():
                    await c.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
                    inserted_id = await c.fetchval(
                        """
                        INSERT INTO public.raw_events (
                            tenant_id, source_id, integration_id, raw_payload,
                            payload_sha256, payload_size_bytes, signature_fingerprint, derived_state, final_reason
                        ) VALUES ($1,$2,$3,$4,$5,$6,$7,'REJECTED','MALFORMED_JSON')
                        ON CONFLICT (integration_id, signature_fingerprint) DO NOTHING
                        RETURNING id
                        """,
                        poc_env["tenant_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"],
                        t1r_bytes, hashlib.sha256(t1r_bytes).hexdigest(), len(t1r_bytes), t1r_sig,
                    )
                    if inserted_id is not None:
                        await c.execute(
                            """
                            INSERT INTO public.processing_jobs (
                                tenant_id, source_id, integration_id, raw_event_id,
                                job_type, state, reason_code, last_outcome, terminal_at
                            ) VALUES ($1,$2,$3,$4,'PARSE_RAW','REJECTED','MALFORMED_JSON','REJECTED_PARSE', pg_catalog.clock_timestamp())
                            """,
                            poc_env["tenant_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"], inserted_id,
                        )
                        return inserted_id
                    return await c.fetchval(
                        "SELECT id FROM public.raw_events WHERE integration_id = $1 AND signature_fingerprint = $2",
                        poc_env["integration_a_id"], t1r_sig,
                    )
            finally:
                await c.close()

        t1r_receipt_1 = await send_t1r_once()
        t1r_receipt_2 = await send_t1r_once()
        assert t1r_receipt_1 == t1r_receipt_2
        t1r_parallel = await asyncio.gather(*(send_t1r_once() for _ in range(5)))
        assert set(t1r_parallel) == {t1r_receipt_1}
    finally:
        await app_conn.close()

    # Concurrent IDM-5 deduplication on T1 (10 parallel submissions with identical signature_fingerprint)
    t1_sig = hashlib.sha256(b"concurrent-idm5-sig").hexdigest()
    t1_bytes = b'{"ok":true}'

    async def send_t1_once() -> uuid.UUID:
        c = await _connect_role("poc_ordura_app")
        try:
            async with c.transaction():
                await c.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
                inserted_id = await c.fetchval(
                    """
                    INSERT INTO public.raw_events (
                        tenant_id, source_id, integration_id, raw_payload,
                        payload_sha256, payload_size_bytes, signature_fingerprint, derived_state
                    ) VALUES ($1,$2,$3,$4,$5,$6,$7,'RECEIVED')
                    ON CONFLICT (integration_id, signature_fingerprint) DO NOTHING
                    RETURNING id
                    """,
                    poc_env["tenant_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"],
                    t1_bytes, hashlib.sha256(t1_bytes).hexdigest(), len(t1_bytes), t1_sig,
                )
                if inserted_id is not None:
                    await c.execute(
                        """
                        INSERT INTO public.processing_jobs (
                            tenant_id, source_id, integration_id, raw_event_id, job_type, state
                        ) VALUES ($1,$2,$3,$4,'PARSE_RAW','QUEUED')
                        """,
                        poc_env["tenant_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"], inserted_id,
                    )
                    return inserted_id
                return await c.fetchval(
                    "SELECT id FROM public.raw_events WHERE integration_id = $1 AND signature_fingerprint = $2",
                    poc_env["integration_a_id"], t1_sig,
                )
        finally:
            await c.close()

    receipts = await asyncio.gather(*(send_t1_once() for _ in range(10)))
    assert len(set(receipts)) == 1


# =============================================================================
# POC-04 (4): Queue Column Isolation, Lease/HB/Attempt Fencing & Immutability
# =============================================================================

async def test_poc04_4_queue_lease_attempt_token_and_immutability_hardening(poc_env):
    q_conn = await _connect_role("poc_ordura_worker_queue")
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await q_conn.fetch("SELECT raw_payload FROM public.raw_events")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await q_conn.fetch("SELECT canonical_event FROM public.processing_jobs")
    finally:
        await q_conn.close()

    a_conn = await _connect_role("poc_ordura_worker_apply")
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await a_conn.fetch("SELECT raw_payload FROM public.raw_events")
    finally:
        await a_conn.close()

    app_conn = await _connect_role("poc_ordura_app")
    raw_id = uuid.uuid4()
    job_id = uuid.uuid4()
    ext_id = f"ORD-EXP-{uuid.uuid4().hex[:8]}"
    ordering_key = f"{poc_env['tenant_a_id']}:{poc_env['source_a_id']}:{poc_env['integration_a_id']}:{ext_id}"
    try:
        async with app_conn.transaction():
            await app_conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
            await app_conn.execute(
                """
                INSERT INTO public.raw_events (
                    id, tenant_id, source_id, integration_id, raw_payload,
                    payload_sha256, payload_size_bytes, signature_fingerprint, derived_state
                ) VALUES ($1,$2,$3,$4,$5,$6,2,$7,'RECEIVED')
                """,
                raw_id, poc_env["tenant_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"],
                b"{}", hashlib.sha256(b"{}").hexdigest(), hashlib.sha256(str(raw_id).encode()).hexdigest(),
            )
    finally:
        await app_conn.close()

    p_conn = await _connect_role("poc_ordura_worker_parse")
    try:
        async with p_conn.transaction():
            await p_conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
            await p_conn.execute(
                """
                INSERT INTO public.processing_jobs (
                    id, tenant_id, source_id, integration_id, raw_event_id,
                    job_type, event_ordinal, state, ordering_key, external_order_id, canonical_event
                ) VALUES ($1,$2,$3,$4,$5,'APPLY_EVENT',0,'QUEUED',$6,$7,'{"kind":"STATUS_CHANGE"}'::jsonb)
                """,
                job_id, poc_env["tenant_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"],
                raw_id, ordering_key, ext_id,
            )
        # Verify canonical_event and immutable columns cannot be mutated
        with pytest.raises((asyncpg.CheckViolationError, asyncpg.InsufficientPrivilegeError, asyncpg.RaiseError)):
            await p_conn.execute("UPDATE public.processing_jobs SET canonical_event = NULL WHERE id = $1", job_id)
        with pytest.raises((asyncpg.InsufficientPrivilegeError, asyncpg.RaiseError)):
            await p_conn.execute("UPDATE public.processing_jobs SET ordering_key = 'tampered' WHERE id = $1", job_id)
    finally:
        await p_conn.close()

    q_conn = await _connect_role("poc_ordura_worker_queue")
    stale_token = uuid.uuid4()
    try:
        async with q_conn.transaction():
            await q_conn.execute(
                """
                UPDATE public.processing_jobs
                SET state = 'RUNNING', attempt_no = 1, attempt_token = $1,
                    locked_by = 'stale-w', lease_expires_at = pg_catalog.clock_timestamp() + interval '0.15 seconds',
                    updated_at = pg_catalog.clock_timestamp()
                WHERE id = $2
                """,
                stale_token, job_id,
            )
            await q_conn.execute(
                "INSERT INTO public.job_attempt_history (tenant_id, job_id, attempt_no, attempt_token, worker_id) VALUES ($1,$2,1,$3,'stale-w')",
                poc_env["tenant_a_id"], job_id, stale_token,
            )

        await asyncio.sleep(0.25)

        # HB on expired lease returns 0 rows (LK-4)
        hb_row = await q_conn.fetchrow(
            """
            UPDATE public.processing_jobs
            SET lease_expires_at = pg_catalog.clock_timestamp() + interval '60 seconds',
                updated_at = pg_catalog.clock_timestamp()
            WHERE id = $1 AND attempt_token = $2 AND state = 'RUNNING' AND lease_expires_at > pg_catalog.clock_timestamp()
            RETURNING id
            """,
            job_id, stale_token,
        )
        assert hb_row is None

        # Even bypassing WHERE clause, trigger rejects HB on expired lease
        with pytest.raises(asyncpg.RaiseError, match="LK-4"):
            await q_conn.execute(
                """
                UPDATE public.processing_jobs
                SET lease_expires_at = pg_catalog.clock_timestamp() + interval '60 seconds',
                    updated_at = pg_catalog.clock_timestamp()
                WHERE id = $1
                """,
                job_id,
            )

        # Negative CHECK test (ERD §7.3 ck_jobs_last_outcome_values):
        # Storing 'LEASE_EXPIRED' in processing_jobs.last_outcome MUST be rejected by CHECK constraint!
        with pytest.raises(asyncpg.CheckViolationError) as bad_outcome_exc:
            async with q_conn.transaction():
                await q_conn.execute(
                    """
                    UPDATE public.processing_jobs
                    SET state = 'QUEUED',
                        failed_attempts = failed_attempts + 1,
                        attempt_token = NULL,
                        locked_by = NULL,
                        lease_expires_at = NULL,
                        last_outcome = 'LEASE_EXPIRED',
                        reason_code = 'LEASE_EXPIRED',
                        updated_at = pg_catalog.clock_timestamp()
                    WHERE id = $1 AND state = 'RUNNING' AND lease_expires_at < pg_catalog.clock_timestamp()
                    """,
                    job_id,
                )
        assert bad_outcome_exc.value.constraint_name == "ck_jobs_last_outcome_values"

        # Reaper recovers expired job per ERD §7.3 & Pipeline v0.3.1.1:
        # processing_jobs.last_outcome = 'TRANSIENT_ERROR', reason_code = 'LEASE_EXPIRED',
        # and job_attempt_history.outcome = 'LEASE_EXPIRED'.
        async with q_conn.transaction():
            reaped = await q_conn.fetchrow(
                """
                UPDATE public.processing_jobs
                SET state = 'QUEUED',
                    failed_attempts = failed_attempts + 1,
                    attempt_token = NULL,
                    locked_by = NULL,
                    lease_expires_at = NULL,
                    last_outcome = 'TRANSIENT_ERROR',
                    reason_code = 'LEASE_EXPIRED',
                    updated_at = pg_catalog.clock_timestamp()
                WHERE id = $1 AND state = 'RUNNING' AND lease_expires_at < pg_catalog.clock_timestamp()
                RETURNING id, state, failed_attempts, last_outcome, reason_code
                """,
                job_id,
            )
            assert reaped is not None
            assert reaped["state"] == "QUEUED"
            assert reaped["failed_attempts"] == 1
            assert reaped["last_outcome"] == "TRANSIENT_ERROR"
            assert reaped["reason_code"] == "LEASE_EXPIRED"
            await q_conn.execute(
                """
                UPDATE public.job_attempt_history
                SET finished_at = pg_catalog.clock_timestamp(), outcome = 'LEASE_EXPIRED'
                WHERE job_id = $1 AND attempt_token = $2 AND outcome IS NULL
                """,
                job_id, stale_token,
            )

        # Verify persisted attempt history outcome is 'LEASE_EXPIRED'
        attempt_row = await q_conn.fetchrow(
            "SELECT outcome, finished_at FROM public.job_attempt_history WHERE job_id = $1 AND attempt_no = 1",
            job_id,
        )
        assert attempt_row is not None
        assert attempt_row["outcome"] == "LEASE_EXPIRED"
        assert attempt_row["finished_at"] is not None

        # Closed job_attempt_history cannot be updated again
        closed_update = await q_conn.fetchrow(
            "UPDATE public.job_attempt_history SET outcome = 'SUCCEEDED' WHERE job_id = $1 AND attempt_no = 1 RETURNING id",
            job_id,
        )
        assert closed_update is None

        # Retries exhaustion (LK-7) & Reaper active-lease guard:
        # Prepare a job at failed_attempts = 4, claim 5th attempt with short lease,
        # prove active-lease Reaper rejection, then prove 5th expiry MUST transition to
        # state='NEEDS_REVIEW', last_outcome='NEEDS_REVIEW', reason_code='RETRIES_EXHAUSTED'
        # while closing job_attempt_history.outcome='LEASE_EXPIRED'.
        exhaust_job_id = uuid.uuid4()
        exhaust_ext_id = f"ORD-EXH-{uuid.uuid4().hex[:8]}"
        exhaust_key = f"{poc_env['tenant_a_id']}:{poc_env['source_a_id']}:{poc_env['integration_a_id']}:{exhaust_ext_id}"
        p_exh = await _connect_role("poc_ordura_worker_parse")
        try:
            async with p_exh.transaction():
                await p_exh.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
                await p_exh.execute(
                    """
                    INSERT INTO public.processing_jobs (
                        id, tenant_id, source_id, integration_id, raw_event_id,
                        job_type, event_ordinal, state, ordering_key, external_order_id, canonical_event
                    ) VALUES ($1,$2,$3,$4,$5,'APPLY_EVENT',1,'QUEUED',$6,$7,'{"kind":"STATUS_CHANGE"}'::jsonb)
                    """,
                    exhaust_job_id, poc_env["tenant_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"],
                    raw_id, exhaust_key, exhaust_ext_id,
                )
        finally:
            await p_exh.close()

        # Simulate 4 prior expired attempts cleanly via Reaper, then 5th expiry -> NEEDS_REVIEW (RETRIES_EXHAUSTED)
        su_exh = await _connect_superuser()
        try:
            # Also verify direct INSERT with last_outcome='LEASE_EXPIRED' is blocked by CHECK constraint
            with pytest.raises(asyncpg.CheckViolationError) as bad_ins_exc:
                await su_exh.execute(
                    """
                    INSERT INTO public.processing_jobs (
                        tenant_id, source_id, integration_id, raw_event_id,
                        job_type, event_ordinal, state, ordering_key, external_order_id, canonical_event, last_outcome
                    ) VALUES ($1,$2,$3,$4,'APPLY_EVENT',99,'QUEUED',$5,$6,'{"kind":"STATUS_CHANGE"}'::jsonb,'LEASE_EXPIRED')
                    """,
                    poc_env["tenant_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"],
                    raw_id, exhaust_key, exhaust_ext_id,
                )
            assert bad_ins_exc.value.constraint_name == "ck_jobs_last_outcome_values"
        finally:
            await su_exh.close()

        for attempt_idx in range(1, 5):
            tok = uuid.uuid4()
            async with q_conn.transaction():
                await q_conn.execute(
                    """
                    UPDATE public.processing_jobs
                    SET state = 'RUNNING', attempt_no = attempt_no + 1, attempt_token = $1,
                        locked_by = 'exh-w', lease_expires_at = pg_catalog.clock_timestamp() + interval '0.05 seconds',
                        updated_at = pg_catalog.clock_timestamp()
                    WHERE id = $2 AND state = 'QUEUED'
                    """,
                    tok, exhaust_job_id,
                )
                await q_conn.execute(
                    "INSERT INTO public.job_attempt_history (tenant_id, job_id, attempt_no, attempt_token, worker_id) VALUES ($1,$2,$3,$4,'exh-w')",
                    poc_env["tenant_a_id"], exhaust_job_id, attempt_idx, tok,
                )
            await asyncio.sleep(0.08)
            async with q_conn.transaction():
                await q_conn.execute(
                    """
                    UPDATE public.processing_jobs
                    SET state = 'QUEUED', failed_attempts = failed_attempts + 1,
                        attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                        last_outcome = 'TRANSIENT_ERROR', reason_code = 'LEASE_EXPIRED',
                        updated_at = pg_catalog.clock_timestamp()
                    WHERE id = $1 AND state = 'RUNNING' AND lease_expires_at < pg_catalog.clock_timestamp()
                    """,
                    exhaust_job_id,
                )
                await q_conn.execute(
                    "UPDATE public.job_attempt_history SET finished_at = pg_catalog.clock_timestamp(), outcome = 'LEASE_EXPIRED' WHERE job_id = $1 AND attempt_token = $2 AND outcome IS NULL",
                    exhaust_job_id, tok,
                )

        # 5th claim with short lease: first verify Reaper cannot expire an ACTIVE lease
        tok5 = uuid.uuid4()
        async with q_conn.transaction():
            await q_conn.execute(
                """
                UPDATE public.processing_jobs
                SET state = 'RUNNING', attempt_no = attempt_no + 1, attempt_token = $1,
                    locked_by = 'exh-w', lease_expires_at = pg_catalog.clock_timestamp() + interval '0.20 seconds',
                    updated_at = pg_catalog.clock_timestamp()
                WHERE id = $2 AND state = 'QUEUED'
                """,
                tok5, exhaust_job_id,
            )
            await q_conn.execute(
                "INSERT INTO public.job_attempt_history (tenant_id, job_id, attempt_no, attempt_token, worker_id) VALUES ($1,$2,5,$3,'exh-w')",
                poc_env["tenant_a_id"], exhaust_job_id, tok5,
            )

        # Active lease: Reaper cannot transition to NEEDS_REVIEW (RETRIES_EXHAUSTED) without worker token
        with pytest.raises(asyncpg.RaiseError, match="LK-2"):
            await q_conn.execute(
                """
                UPDATE public.processing_jobs
                SET state = 'NEEDS_REVIEW', failed_attempts = failed_attempts + 1,
                    attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                    last_outcome = 'NEEDS_REVIEW', reason_code = 'RETRIES_EXHAUSTED',
                    updated_at = pg_catalog.clock_timestamp()
                WHERE id = $1
                """,
                exhaust_job_id,
            )

        await asyncio.sleep(0.25)

        # After 5th lease expires: moving back to QUEUED at failed_attempts=5 MUST be rejected (LK-7)
        with pytest.raises(asyncpg.RaiseError, match="LK-7"):
            await q_conn.execute(
                """
                UPDATE public.processing_jobs
                SET state = 'QUEUED', failed_attempts = failed_attempts + 1,
                    attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                    last_outcome = 'TRANSIENT_ERROR', reason_code = 'LEASE_EXPIRED',
                    updated_at = pg_catalog.clock_timestamp()
                WHERE id = $1
                """,
                exhaust_job_id,
            )

        # Proper 5th expiry -> NEEDS_REVIEW with last_outcome='NEEDS_REVIEW' & reason_code='RETRIES_EXHAUSTED'
        async with q_conn.transaction():
            exh_row = await q_conn.fetchrow(
                """
                UPDATE public.processing_jobs
                SET state = 'NEEDS_REVIEW',
                    failed_attempts = failed_attempts + 1,
                    attempt_token = NULL,
                    locked_by = NULL,
                    lease_expires_at = NULL,
                    last_outcome = 'NEEDS_REVIEW',
                    reason_code = 'RETRIES_EXHAUSTED',
                    updated_at = pg_catalog.clock_timestamp()
                WHERE id = $1 AND state = 'RUNNING' AND lease_expires_at < pg_catalog.clock_timestamp()
                RETURNING state, failed_attempts, last_outcome, reason_code, terminal_at
                """,
                exhaust_job_id,
            )
            assert exh_row is not None
            assert exh_row["state"] == "NEEDS_REVIEW"
            assert exh_row["failed_attempts"] == 5
            assert exh_row["last_outcome"] == "NEEDS_REVIEW"
            assert exh_row["reason_code"] == "RETRIES_EXHAUSTED"
            assert exh_row["terminal_at"] is None
            await q_conn.execute(
                """
                UPDATE public.job_attempt_history
                SET finished_at = pg_catalog.clock_timestamp(), outcome = 'LEASE_EXPIRED'
                WHERE job_id = $1 AND attempt_token = $2 AND outcome IS NULL
                """,
                exhaust_job_id, tok5,
            )
    finally:
        await q_conn.close()

    # Stale worker with stale_token fails to complete job (0 rows)
    a_conn = await _connect_role("poc_ordura_worker_apply")
    try:
        async with a_conn.transaction():
            await a_conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
            await a_conn.execute("SELECT set_config('ordura.active_attempt_token', $1, true)", str(stale_token))
            stale_cas = await a_conn.fetchrow(
                """
                UPDATE public.processing_jobs
                SET state = 'SUCCEEDED', attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL, terminal_at = pg_catalog.clock_timestamp()
                WHERE id = $1 AND attempt_token = $2 AND state = 'RUNNING' AND lease_expires_at > pg_catalog.clock_timestamp()
                RETURNING id
                """,
                job_id, stale_token,
            )
            assert stale_cas is None
    finally:
        await a_conn.close()

    # Self-contained setup for immutability guards so this test is 100% order-independent:
    # Claim & succeed `job_id` cleanly, creating an Order + OrderStatusHistory row.
    q_conn = await _connect_role("poc_ordura_worker_queue")
    valid_token = uuid.uuid4()
    try:
        async with q_conn.transaction():
            claimed = await q_conn.fetchrow(
                """
                UPDATE public.processing_jobs
                SET state = 'RUNNING', attempt_no = attempt_no + 1, attempt_token = $1,
                    locked_by = 'fresh-w', lease_expires_at = pg_catalog.clock_timestamp() + interval '60 seconds',
                    updated_at = pg_catalog.clock_timestamp()
                WHERE id = $2 AND state = 'QUEUED'
                RETURNING id, attempt_no
                """,
                valid_token, job_id,
            )
            assert claimed is not None
            await q_conn.execute(
                "INSERT INTO public.job_attempt_history (tenant_id, job_id, attempt_no, attempt_token, worker_id) VALUES ($1,$2,$3,$4,'fresh-w')",
                poc_env["tenant_a_id"], job_id, claimed["attempt_no"], valid_token,
            )
    finally:
        await q_conn.close()

    a_conn = await _connect_role("poc_ordura_worker_apply")
    now = datetime.now(timezone.utc)
    try:
        async with a_conn.transaction():
            await a_conn.execute("SELECT set_config('ordura.current_tenant_id', $1, true)", str(poc_env["tenant_a_id"]))
            await a_conn.execute("SELECT set_config('ordura.active_attempt_token', $1, true)", str(valid_token))
            ins = await a_conn.fetchrow(
                "SELECT * FROM public.fn_t2_insert_new_order($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21)",
                poc_env["tenant_a_id"], poc_env["branch_a_id"], poc_env["source_a_id"], poc_env["integration_a_id"],
                ext_id, now, "NEW", "placed", now, now, "SAR", Decimal("75.000"), "d" * 64, False,
                json.dumps([{"line_no": 1, "item_name": "Salad", "unit_price": "75.000", "quantity": 1, "line_total": "75.000"}]),
                f"evt-imm-{ext_id}", "EXTERNAL_EVENT_ID", f"evt-imm-{ext_id}", 1, raw_id, job_id,
            )
            assert ins is not None and ins["inserted"] is True
            created_order_id = ins["order_id"]
            done_cas = await a_conn.fetchrow(
                """
                UPDATE public.processing_jobs
                SET state = 'SUCCEEDED', last_outcome = 'CREATED', order_id = $1,
                    attempt_token = NULL, locked_by = NULL, lease_expires_at = NULL,
                    terminal_at = pg_catalog.clock_timestamp(), updated_at = pg_catalog.clock_timestamp()
                WHERE id = $2 AND attempt_token = $3 AND state = 'RUNNING' AND lease_expires_at > pg_catalog.clock_timestamp()
                RETURNING id
                """,
                created_order_id, job_id, valid_token,
            )
            assert done_cas is not None
            await a_conn.execute(
                "UPDATE public.job_attempt_history SET finished_at = pg_catalog.clock_timestamp(), outcome = 'SUCCEEDED' WHERE job_id = $1 AND attempt_token = $2",
                job_id, valid_token,
            )
    finally:
        await a_conn.close()

    # Immutability guards (IN-2 raw_payload, IDM-7 orders, LF-3 terminal jobs, append-only order_status_history)
    su = await _connect_superuser()
    try:
        with pytest.raises(asyncpg.RaiseError, match="IN-2"):
            await su.execute("UPDATE public.raw_events SET raw_payload = $1 WHERE id = $2", b"mutated", raw_id)
        with pytest.raises(asyncpg.RaiseError, match="IDM-7"):
            await su.execute("UPDATE public.orders SET currency = 'USD' WHERE id = $1", created_order_id)
        with pytest.raises(asyncpg.RaiseError, match="LF-3"):
            await su.execute(
                "UPDATE public.processing_jobs SET state = 'QUEUED', terminal_at = NULL WHERE id = $1",
                job_id,
            )
        with pytest.raises(asyncpg.RaiseError):
            await su.execute("UPDATE public.order_status_history SET status = 'CANCELLED' WHERE order_id = $1", created_order_id)
        with pytest.raises(asyncpg.RaiseError):
            await su.execute("DELETE FROM public.order_status_history WHERE order_id = $1", created_order_id)
        with pytest.raises(asyncpg.RaiseError):
            await su.execute("TRUNCATE TABLE public.order_status_history")
    finally:
        await su.close()
