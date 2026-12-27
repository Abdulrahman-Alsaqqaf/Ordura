"""002_mvp_expand_schema_and_security

Revision ID: 7a8b9c0d1e02
Revises: 314d8a6057e6
Create Date: 2026-12-05 22:30:00.000000

ORDURA Phase 1 Database Foundation — Migration 002 (Expand):
- Enforces fail-closed pre-flight guard verifying Path A Bootstrap invariants
  (`ordura_migrator`, `public` owner, zero `CREATE ON DATABASE`, 7 least-privilege roles,
  only approved `SET TRUE / INHERIT FALSE` memberships). ZERO hardcoded passwords.
- Applies Global & Schema `ALTER DEFAULT PRIVILEGES` cleanup for `ordura_migrator`,
  `ordura_definer_order_core`, and `ordura_definer_releaser`.
- Hardens `public.prevent_audit_log_mutation()` (`SET search_path`, zero `PUBLIC EXECUTE`).
- Quarantines legacy `public.partner_api_credentials` (`GRANT = NONE`, `ENABLE + FORCE RLS`,
  0 policies — NO `DROP TABLE`).
- Creates all 10 new active MVP tables (`integrations`, `source_status_mapping_versions`,
  `source_status_mapping_entries`, `source_configs`, `raw_events`, `processing_jobs`,
  `job_attempt_history`, `orders`, `order_items`, `order_status_history`).
- Expands `public.branch_partner_mappings` non-destructively (`integration_id UUID NULL`,
  `fk_bpm_integration NOT VALID`, temporary `uq_bpm_id_tenant_partner` [F-02]) and creates
  `public.migration_bpm_integration_overrides` with dual physical composite FKs (`F-02`).
- Creates all 11 hardened trigger functions (`ordura_migrator`) and atomically creates the
  4 `SECURITY DEFINER` gateway functions (`ordura_definer_order_core` & `ordura_definer_releaser`)
  using `SET LOCAL ROLE` + temporary `CREATE ON SCHEMA public` revoked before `COMMIT`.
- Applies Blanket Clean-Slate `REVOKE` + explicit least-privilege Table/Column `GRANT`s +
  `ENABLE + FORCE RLS` policies (`ERD v0.1.6-draft §9.2–9.5`).

Downgrade Contract (`002 -> 001` -> State `S1`, `Plan v1.4 §4.4 ب`, `F-04`, `F-07`):
- WARNING: Dropping the 10 new MVP tables intentionally deletes any rows inside them.
- Restores post-Bootstrap/pre-002 state `S1` including exact `nspowner`, `relowner`,
  and `proowner` (`ordura_migrator`), while explicitly retaining the two declared security
  hardenings in ACL/`search_path` only (`pg_default_acl` for `migrator`/`definers` +
  `prevent_audit_log_mutation()` no `PUBLIC EXECUTE` and fixed `search_path`).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "7a8b9c0d1e02"
down_revision: Union[str, None] = "314d8a6057e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CANONICAL_STATUSES = (
    "('NEW', 'PENDING_CONFIRMATION', 'PREPARING', 'READY', "
    "'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')"
)

TENANT_CTX = "NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid"
IS_SUPER_ADMIN = "(pg_catalog.current_setting('ordura.is_platform_admin', true) = 'true')"

NON_OWNER_ROLES_CSV = (
    "ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply, "
    "ordura_definer_order_core, ordura_definer_releaser"
)
NON_ORDER_CORE_DEFINER_ROLES_CSV = (
    "ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply, "
    "ordura_definer_releaser"
)
NON_RELEASER_DEFINER_ROLES_CSV = (
    "ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply, "
    "ordura_definer_order_core"
)


def upgrade() -> None:
    # =========================================================================
    # 0. Pre-Flight Fail-Closed Bootstrap Guard (ZERO hardcoded passwords)
    # =========================================================================
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
            v_missing_roles INTEGER;
            v_bad_role_attrs INTEGER;
            v_bad_memberships INTEGER;
            v_managed_pg17 boolean :=
                pg_catalog.current_setting('ordura.managed_pg17_migrations', true) IS NOT DISTINCT FROM 'on'
                AND pg_catalog.current_database() = 'postgres'
                AND pg_catalog.current_setting('server_version_num')::integer BETWEEN 170000 AND 179999
                AND EXISTS (
                    SELECT 1 FROM pg_catalog.pg_roles
                    WHERE oid = 10 AND rolname = 'supabase_admin' AND rolsuper
                );
            v_expected_memberships INTEGER;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 002 GUARD: Migration must run as ordura_migrator, got %', current_user;
            END IF;

            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';

            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 002 GUARD: Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;

            IF pg_catalog.has_database_privilege('ordura_migrator', current_database(), 'CREATE') THEN
                RAISE EXCEPTION 'FAIL-CLOSED 002 GUARD: ordura_migrator must NOT retain CREATE ON DATABASE.';
            END IF;

            SELECT COUNT(*)
            INTO v_missing_roles
            FROM (
                VALUES
                    ('ordura_migrator'),
                    ('ordura_definer_order_core'),
                    ('ordura_definer_releaser'),
                    ('ordura_app'),
                    ('ordura_worker_queue'),
                    ('ordura_worker_parse'),
                    ('ordura_worker_apply')
            ) AS req(rname)
            WHERE NOT EXISTS (
                SELECT 1 FROM pg_catalog.pg_roles r WHERE r.rolname = req.rname
            );

            IF v_missing_roles > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 002 GUARD: Missing % required MVP PostgreSQL role(s). Run bootstrap_db_roles.py first.', v_missing_roles;
            END IF;

            SELECT COUNT(*)
            INTO v_bad_role_attrs
            FROM pg_catalog.pg_roles
            WHERE rolname IN (
                'ordura_migrator',
                'ordura_definer_order_core',
                'ordura_definer_releaser',
                'ordura_app',
                'ordura_worker_queue',
                'ordura_worker_parse',
                'ordura_worker_apply'
            )
            AND (
                rolsuper = true
                OR rolbypassrls = true
                OR rolinherit = true
                OR rolcreatedb = true
                OR rolcreaterole = true
                OR (rolname IN ('ordura_definer_order_core', 'ordura_definer_releaser') AND rolcanlogin = true)
                OR (rolname NOT IN ('ordura_definer_order_core', 'ordura_definer_releaser') AND rolcanlogin = false)
            );

            IF v_bad_role_attrs > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 002 GUARD: % MVP role(s) have invalid security attributes.', v_bad_role_attrs;
            END IF;

            SELECT COUNT(*)
            INTO v_bad_memberships
            FROM pg_catalog.pg_auth_members am
            JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
            JOIN pg_catalog.pg_roles m ON m.oid = am.member
            WHERE (
                r.rolname IN (
                    'ordura_migrator', 'ordura_definer_order_core', 'ordura_definer_releaser',
                    'ordura_app', 'ordura_worker_queue', 'ordura_worker_parse', 'ordura_worker_apply'
                )
                OR m.rolname IN (
                    'ordura_migrator', 'ordura_definer_order_core', 'ordura_definer_releaser',
                    'ordura_app', 'ordura_worker_queue', 'ordura_worker_parse', 'ordura_worker_apply'
                )
            )
            AND NOT (
                m.rolname = 'ordura_migrator'
                AND r.rolname IN ('ordura_definer_order_core', 'ordura_definer_releaser')
                AND am.inherit_option = false
                AND am.set_option = true
                AND am.admin_option = false
            )
              AND NOT (
                  v_managed_pg17
                  AND r.rolname IN (
                      'ordura_migrator', 'ordura_definer_order_core', 'ordura_definer_releaser',
                      'ordura_app', 'ordura_worker_queue', 'ordura_worker_parse', 'ordura_worker_apply'
                  )
                  AND m.rolname = 'postgres'
                  AND m.rolcreaterole
                  AND NOT m.rolsuper
                  AND am.grantor = 10
                  AND am.admin_option
                  AND NOT am.inherit_option
                  AND NOT am.set_option
              );

            IF v_bad_memberships > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 002 GUARD: Found % unauthorized role membership(s) in pg_auth_members.', v_bad_memberships;
            END IF;

            SELECT COUNT(*)
            INTO v_expected_memberships
            FROM pg_catalog.pg_auth_members am
            JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
            JOIN pg_catalog.pg_roles m ON m.oid = am.member
            WHERE m.rolname = 'ordura_migrator'
              AND r.rolname IN ('ordura_definer_order_core', 'ordura_definer_releaser')
              AND am.inherit_option = false
              AND am.set_option = true
              AND am.admin_option = false;

            IF v_expected_memberships <> 2 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 002 GUARD: Expected exactly 2 migrator->definer memberships, found %.', v_expected_memberships;
            END IF;
        END $$;
        """
    )

    # =========================================================================
    # 1. Global & Schema Default Privileges Cleanup (ERD §9.2 ثانياً)
    # =========================================================================
    op.execute("ALTER DEFAULT PRIVILEGES FOR ROLE ordura_migrator REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC")

    op.execute("SET LOCAL ROLE ordura_definer_order_core")
    op.execute("ALTER DEFAULT PRIVILEGES FOR ROLE ordura_definer_order_core REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC")
    op.execute("ALTER DEFAULT PRIVILEGES FOR ROLE ordura_definer_order_core IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM PUBLIC")
    op.execute("RESET ROLE")

    op.execute("SET LOCAL ROLE ordura_definer_releaser")
    op.execute("ALTER DEFAULT PRIVILEGES FOR ROLE ordura_definer_releaser REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC")
    op.execute("ALTER DEFAULT PRIVILEGES FOR ROLE ordura_definer_releaser IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM PUBLIC")
    op.execute("RESET ROLE")

    op.execute("ALTER DEFAULT PRIVILEGES FOR ROLE ordura_migrator IN SCHEMA public REVOKE ALL ON TABLES FROM PUBLIC, ordura_app")
    op.execute("ALTER DEFAULT PRIVILEGES FOR ROLE ordura_migrator IN SCHEMA public REVOKE ALL ON SEQUENCES FROM PUBLIC, ordura_app")
    op.execute("ALTER DEFAULT PRIVILEGES FOR ROLE ordura_migrator IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM PUBLIC, ordura_app")

    # Harden existing 001 audit trigger function (retained intentionally across 002->001 downgrade)
    op.execute("ALTER FUNCTION public.prevent_audit_log_mutation() SET search_path = pg_catalog, public, pg_temp")
    op.execute(f"REVOKE ALL ON FUNCTION public.prevent_audit_log_mutation() FROM PUBLIC, {NON_OWNER_ROLES_CSV}")

    # =========================================================================
    # 2. Create the 10 New Active MVP Tables (Ordered by Dependency)
    # =========================================================================

    # 2.1 integrations (IAM & Partner Mapping)
    op.create_table(
        "integrations",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("clock_skew_suspected", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_id"], ["delivery_partners.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_integrations_tenant_id"),
        sa.UniqueConstraint("tenant_id", "source_id", "id", name="uq_integrations_tenant_source_id"),
    )
    op.create_index("ix_integrations_tenant_id", "integrations", ["tenant_id"], unique=False)
    op.create_index("ix_integrations_source_id", "integrations", ["source_id"], unique=False)
    op.create_index("idx_integrations_tenant_source", "integrations", ["tenant_id", "source_id", "is_active"], unique=False)

    # 2.2 source_status_mapping_versions (Ingestion Module — Append-Only)
    op.create_table(
        "source_status_mapping_versions",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("mapping_version", sa.Integer(), nullable=False),
        sa.Column("published_by_user_id", sa.UUID(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["delivery_partners.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["published_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_id", "mapping_version", name="uq_ssm_versions_source_ver"),
        sa.CheckConstraint("mapping_version >= 1", name="ck_ssm_versions_ver_pos"),
    )
    op.create_index(
        "ix_source_status_mapping_versions_source_id",
        "source_status_mapping_versions",
        ["source_id"],
        unique=False,
    )

    # 2.3 source_status_mapping_entries (Ingestion Module — Append-Only)
    op.create_table(
        "source_status_mapping_entries",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("mapping_version", sa.Integer(), nullable=False),
        sa.Column("source_status_raw", sa.Text(), nullable=False),
        sa.Column("canonical_status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["source_id", "mapping_version"],
            ["source_status_mapping_versions.source_id", "source_status_mapping_versions.mapping_version"],
            name="fk_ssm_entries_version",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_id", "mapping_version", "source_status_raw", name="uq_ssm_entries_raw_status"),
        sa.CheckConstraint("mapping_version >= 1", name="ck_ssm_entries_ver_pos"),
        sa.CheckConstraint("btrim(source_status_raw) <> ''", name="ck_ssm_entries_raw_nonempty"),
        sa.CheckConstraint(f"canonical_status IN {CANONICAL_STATUSES}", name="ck_ssm_entries_canonical_status"),
    )

    # 2.4 source_configs (Ingestion Module)
    op.create_table(
        "source_configs",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("active_mapping_version", sa.Integer(), nullable=True),
        sa.Column("freshness_mode", sa.String(length=20), nullable=False),
        sa.Column("require_freshness_token", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("latest_snapshot_guaranteed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("declared_timezone", sa.String(length=64), nullable=True),
        sa.Column("max_future_skew_seconds", sa.Integer(), server_default=sa.text("300"), nullable=False),
        sa.Column("max_past_placed_skew_seconds", sa.Integer(), server_default=sa.text("300"), nullable=False),
        sa.Column("late_arrival_warn_seconds", sa.Integer(), server_default=sa.text("86400"), nullable=False),
        sa.Column("skew_monitor_window_size", sa.Integer(), server_default=sa.text("50"), nullable=False),
        sa.Column("skew_alert_upper_ms", sa.BigInteger(), server_default=sa.text("600000"), nullable=False),
        sa.Column("skew_alert_lower_ms", sa.BigInteger(), server_default=sa.text("-300000"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["delivery_partners.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["source_id", "active_mapping_version"],
            ["source_status_mapping_versions.source_id", "source_status_mapping_versions.mapping_version"],
            name="fk_source_configs_active_version",
            match="SIMPLE",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_id", name="uq_source_configs_source"),
        sa.CheckConstraint("active_mapping_version IS NULL OR active_mapping_version >= 1", name="ck_source_configs_active_ver_pos"),
        sa.CheckConstraint("freshness_mode IN ('VERSION', 'UPDATED_AT')", name="ck_source_configs_freshness_mode"),
        sa.CheckConstraint("declared_timezone IS NULL OR btrim(declared_timezone) <> ''", name="ck_source_configs_tz_nonempty"),
        sa.CheckConstraint(
            "max_future_skew_seconds >= 0 AND max_past_placed_skew_seconds >= 0 "
            "AND late_arrival_warn_seconds >= 0 AND skew_monitor_window_size >= 1 "
            "AND skew_alert_upper_ms > 0 AND skew_alert_lower_ms < 0",
            name="ck_source_configs_skew_bounds",
        ),
    )

    # 2.5 raw_events (Ingestion Module — 18 columns)
    op.create_table(
        "raw_events",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("integration_id", sa.UUID(), nullable=False),
        sa.Column("raw_payload", sa.LargeBinary(), nullable=True),
        sa.Column("payload_sha256", sa.CHAR(length=64), nullable=False),
        sa.Column("payload_size_bytes", sa.Integer(), nullable=False),
        sa.Column("filtered_headers", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("signature_fingerprint", sa.CHAR(length=64), nullable=False),
        sa.Column("adapter_version", sa.String(length=50), nullable=True),
        sa.Column("derived_state", sa.String(length=20), nullable=False),
        sa.Column("final_reason", sa.String(length=64), nullable=True),
        sa.Column("succeeded_jobs_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("rejected_jobs_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("cancelled_jobs_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("payload_purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_id"], ["delivery_partners.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id", "integration_id"],
            ["integrations.tenant_id", "integrations.source_id", "integrations.id"],
            name="fk_raw_events_integration",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_raw_events_tenant_id"),
        sa.UniqueConstraint("integration_id", "signature_fingerprint", name="uq_raw_events_integration_sig"),
        sa.CheckConstraint("payload_size_bytes >= 0 AND payload_size_bytes <= 262144", name="ck_raw_events_size"),
        sa.CheckConstraint("payload_sha256 ~ '^[0-9a-f]{64}$'", name="ck_raw_events_payload_sha256_hex"),
        sa.CheckConstraint("signature_fingerprint ~ '^[0-9a-f]{64}$'", name="ck_raw_events_sig_fingerprint_hex"),
        sa.CheckConstraint("jsonb_typeof(filtered_headers) = 'object'", name="ck_raw_events_headers_obj"),
        sa.CheckConstraint("derived_state IN ('RECEIVED', 'PARSED', 'NEEDS_REVIEW', 'SETTLED', 'REJECTED')", name="ck_raw_events_derived_state"),
        sa.CheckConstraint(
            "(derived_state = 'REJECTED' AND final_reason IS NOT NULL AND btrim(final_reason) <> '') "
            "OR (derived_state <> 'REJECTED' AND final_reason IS NULL)",
            name="ck_raw_events_final_reason_coupling",
        ),
        sa.CheckConstraint(
            "succeeded_jobs_count >= 0 AND rejected_jobs_count >= 0 AND cancelled_jobs_count >= 0",
            name="ck_raw_events_job_counts_nonneg",
        ),
        sa.CheckConstraint("(raw_payload IS NULL) = (payload_purged_at IS NOT NULL)", name="ck_raw_events_purge_sync"),
    )
    op.create_index("ix_raw_events_tenant_id", "raw_events", ["tenant_id"], unique=False)
    op.create_index(
        "idx_raw_events_purge_90d",
        "raw_events",
        ["received_at"],
        unique=False,
        postgresql_where=sa.text("raw_payload IS NOT NULL"),
    )

    # 2.6 processing_jobs (Ingestion Module — 29 columns)
    op.create_table(
        "processing_jobs",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("integration_id", sa.UUID(), nullable=False),
        sa.Column("raw_event_id", sa.UUID(), nullable=False),
        sa.Column("job_type", sa.String(length=20), nullable=False),
        sa.Column("event_ordinal", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("run_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("attempt_no", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("failed_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("replay_generation", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("release_count", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt_token", sa.UUID(), nullable=True),
        sa.Column("locked_by", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ordering_key", sa.String(length=300), nullable=True),
        sa.Column("external_order_id", sa.String(length=128), nullable=True),
        sa.Column("canonical_event", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("adapter_version", sa.String(length=50), nullable=True),
        sa.Column("mapping_version_used", sa.Integer(), nullable=True),
        sa.Column("last_outcome", sa.String(length=64), nullable=True),
        sa.Column("reason_code", sa.String(length=64), nullable=True),
        sa.Column("order_id", sa.UUID(), nullable=True),
        sa.Column("terminal_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_id"], ["delivery_partners.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id", "integration_id"],
            ["integrations.tenant_id", "integrations.source_id", "integrations.id"],
            name="fk_jobs_integration",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "raw_event_id"],
            ["raw_events.tenant_id", "raw_events.id"],
            name="fk_jobs_raw_event",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_processing_jobs_tenant_id"),
        sa.CheckConstraint("job_type IN ('PARSE_RAW', 'APPLY_EVENT')", name="ck_jobs_job_type"),
        sa.CheckConstraint(
            "state IN ('QUEUED', 'RUNNING', 'WAITING_FOR_ORDER', 'SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'CANCELLED')",
            name="ck_jobs_state",
        ),
        sa.CheckConstraint(
            "(job_type = 'PARSE_RAW' AND event_ordinal IS NULL) "
            "OR (job_type = 'APPLY_EVENT' AND event_ordinal IS NOT NULL AND event_ordinal >= 0)",
            name="ck_jobs_event_ordinal_by_type",
        ),
        sa.CheckConstraint(
            "(job_type = 'APPLY_EVENT' AND canonical_event IS NOT NULL AND jsonb_typeof(canonical_event) = 'object') "
            "OR (job_type = 'PARSE_RAW' AND canonical_event IS NULL)",
            name="ck_jobs_canonical_event_presence",
        ),
        sa.CheckConstraint(
            "attempt_no >= 0 AND failed_attempts >= 0 AND failed_attempts <= 5 "
            "AND replay_generation >= 0 AND release_count IN (0, 1)",
            name="ck_jobs_counters_bounds",
        ),
        sa.CheckConstraint(
            "(release_count = 0 AND released_at IS NULL) OR (release_count = 1 AND released_at IS NOT NULL)",
            name="ck_jobs_released_at_coupling",
        ),
        sa.CheckConstraint(
            "(state = 'RUNNING' AND attempt_token IS NOT NULL AND locked_by IS NOT NULL "
            "AND btrim(locked_by) <> '' AND lease_expires_at IS NOT NULL) "
            "OR (state <> 'RUNNING' AND attempt_token IS NULL AND locked_by IS NULL AND lease_expires_at IS NULL)",
            name="ck_jobs_running_lease_fields",
        ),
        sa.CheckConstraint(
            "(state = 'WAITING_FOR_ORDER' AND job_type = 'APPLY_EVENT' AND expires_at IS NOT NULL AND ordering_key IS NOT NULL) "
            "OR (state <> 'WAITING_FOR_ORDER' AND expires_at IS NULL)",
            name="ck_jobs_waiting_fields",
        ),
        sa.CheckConstraint(
            "(job_type = 'APPLY_EVENT' AND ordering_key IS NOT NULL AND btrim(ordering_key) <> '' "
            "AND external_order_id IS NOT NULL AND btrim(external_order_id) <> '') "
            "OR (job_type = 'PARSE_RAW' AND ordering_key IS NULL AND external_order_id IS NULL)",
            name="ck_jobs_apply_ordering_fields",
        ),
        sa.CheckConstraint(
            "reason_code IS DISTINCT FROM 'MALFORMED_JSON' OR (job_type = 'PARSE_RAW' AND state = 'REJECTED')",
            name="ck_jobs_malformed_json_rejected",
        ),
        sa.CheckConstraint(
            "last_outcome IS NULL OR last_outcome IN ("
            "'PARSE_SUCCEEDED', 'CREATED', 'UPDATED', 'DUPLICATE_IGNORED', "
            "'STATUS_APPLIED', 'STATUS_RECORDED_ONLY', 'ORDER_NOT_FOUND', "
            "'REJECTED_PARSE', 'REJECTED_INVALID', 'REJECTED_CONFLICT', "
            "'NEEDS_REVIEW', 'TRANSIENT_ERROR', 'MANUALLY_CANCELLED')",
            name="ck_jobs_last_outcome_values",
        ),
        sa.CheckConstraint(
            "(state IN ('SUCCEEDED', 'REJECTED', 'CANCELLED') AND terminal_at IS NOT NULL) "
            "OR (state NOT IN ('SUCCEEDED', 'REJECTED', 'CANCELLED') AND terminal_at IS NULL)",
            name="ck_jobs_terminal_at_coupling",
        ),
        sa.CheckConstraint("mapping_version_used IS NULL OR mapping_version_used >= 1", name="ck_jobs_mapping_ver_pos"),
    )
    op.create_index("ix_processing_jobs_tenant_id", "processing_jobs", ["tenant_id"], unique=False)
    op.create_index("uq_jobs_single_parse_raw", "processing_jobs", ["raw_event_id"], unique=True, postgresql_where=sa.text("job_type = 'PARSE_RAW'"))
    op.create_index("uq_jobs_apply_event_ordinal", "processing_jobs", ["raw_event_id", "event_ordinal"], unique=True, postgresql_where=sa.text("job_type = 'APPLY_EVENT'"))
    op.create_index("idx_jobs_claim_ready", "processing_jobs", ["run_at", "id"], unique=False, postgresql_where=sa.text("state = 'QUEUED'"))
    op.create_index("idx_jobs_reaper_expired", "processing_jobs", ["lease_expires_at"], unique=False, postgresql_where=sa.text("state = 'RUNNING'"))
    op.create_index(
        "idx_jobs_waiting_key",
        "processing_jobs",
        ["tenant_id", "source_id", "integration_id", "external_order_id", "id"],
        unique=False,
        postgresql_where=sa.text("state = 'WAITING_FOR_ORDER' AND release_count = 0"),
    )
    op.create_index("idx_jobs_sweeper_timeout", "processing_jobs", ["expires_at"], unique=False, postgresql_where=sa.text("state = 'WAITING_FOR_ORDER'"))
    op.create_index(
        "idx_jobs_purger_retention",
        "processing_jobs",
        ["raw_event_id", "terminal_at"],
        unique=False,
        postgresql_where=sa.text("state IN ('SUCCEEDED', 'REJECTED', 'CANCELLED')"),
    )

    # 2.7 job_attempt_history (Ingestion Module — 11 columns)
    op.create_table(
        "job_attempt_history",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("attempt_token", sa.UUID(), nullable=False),
        sa.Column("worker_id", sa.String(length=128), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.String(length=32), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("mapping_version_used", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["tenant_id", "job_id"], ["processing_jobs.tenant_id", "processing_jobs.id"], name="fk_attempts_job", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "attempt_no", name="uq_attempts_job_attempt_no"),
        sa.CheckConstraint("attempt_no >= 1", name="ck_attempts_no_pos"),
        sa.CheckConstraint("btrim(worker_id) <> ''", name="ck_attempts_worker_nonempty"),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'WAITING', 'TRANSIENT_ERROR', 'LEASE_EXPIRED', 'LEASE_LOST')",
            name="ck_attempts_outcome_values",
        ),
        sa.CheckConstraint(
            "(outcome IS NULL AND finished_at IS NULL) OR (outcome IS NOT NULL AND finished_at IS NOT NULL AND finished_at >= started_at)",
            name="ck_attempts_finish_coupling",
        ),
        sa.CheckConstraint("mapping_version_used IS NULL OR mapping_version_used >= 1", name="ck_attempts_mapping_ver_pos"),
    )
    op.create_index("ix_job_attempt_history_tenant_id", "job_attempt_history", ["tenant_id"], unique=False)
    op.create_index("uq_attempts_single_succeeded", "job_attempt_history", ["job_id"], unique=True, postgresql_where=sa.text("outcome = 'SUCCEEDED'"))

    # 2.8 orders (Order Core — 29 columns; NO customer_rating per B-2)
    op.create_table(
        "orders",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("branch_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("integration_id", sa.UUID(), nullable=False),
        sa.Column("external_order_id", sa.String(length=128), nullable=False),
        sa.Column("placed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_version", sa.BigInteger(), nullable=True),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("source_status_raw", sa.Text(), nullable=True),
        sa.Column("status_event_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status_received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status_origin", sa.String(length=16), nullable=False),
        sa.Column("status_conflict", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("total_amount", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("subtotal_amount", sa.Numeric(precision=14, scale=3), nullable=True),
        sa.Column("discount_total", sa.Numeric(precision=14, scale=3), nullable=True),
        sa.Column("delivery_fee", sa.Numeric(precision=14, scale=3), nullable=True),
        sa.Column("tax_total", sa.Numeric(precision=14, scale=3), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_reason_raw", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("content_hash_version", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("has_quality_warning", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("source_extras", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["tenant_id", "branch_id"], ["branches.tenant_id", "branches.id"], name="fk_orders_branch", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_id"], ["delivery_partners.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id", "integration_id"],
            ["integrations.tenant_id", "integrations.source_id", "integrations.id"],
            name="fk_orders_integration",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_orders_tenant_id"),
        sa.UniqueConstraint("tenant_id", "source_id", "integration_id", "external_order_id", name="uq_orders_canonical_key"),
        sa.CheckConstraint("btrim(external_order_id) <> ''", name="ck_orders_ext_id_nonempty"),
        sa.CheckConstraint(f"status IN {CANONICAL_STATUSES}", name="ck_orders_status_values"),
        sa.CheckConstraint("status_origin IN ('SOURCE', 'STAFF')", name="ck_orders_status_origin_values"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_orders_currency_iso"),
        sa.CheckConstraint("num_nonnulls(source_version, source_updated_at) <= 1", name="ck_orders_freshness_exclusive"),
        sa.CheckConstraint("source_version IS NULL OR source_version >= 1", name="ck_orders_source_version_pos"),
        sa.CheckConstraint(
            "total_amount >= 0 "
            "AND (subtotal_amount IS NULL OR subtotal_amount >= 0) "
            "AND (discount_total IS NULL OR discount_total >= 0) "
            "AND (delivery_fee IS NULL OR delivery_fee >= 0) "
            "AND (tax_total IS NULL OR tax_total >= 0)",
            name="ck_orders_amounts_nonneg",
        ),
        sa.CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="ck_orders_content_hash_hex"),
        sa.CheckConstraint("content_hash_version >= 1", name="ck_orders_hash_version_pos"),
        sa.CheckConstraint(
            "source_extras IS NULL OR (jsonb_typeof(source_extras) = 'object' AND octet_length(source_extras::text) <= 16384)",
            name="ck_orders_extras_obj_size",
        ),
    )
    op.create_index("ix_orders_tenant_id", "orders", ["tenant_id"], unique=False)
    op.create_index("idx_orders_tenant_branch_placed", "orders", ["tenant_id", "branch_id", sa.literal_column("placed_at DESC")], unique=False)
    op.create_index("idx_orders_tenant_source_status", "orders", ["tenant_id", "source_id", "status", sa.literal_column("placed_at DESC")], unique=False)

    # 2.9 order_items (Order Core — 12 columns; menu_item_id plain nullable UUID in MVP)
    op.create_table(
        "order_items",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("external_item_id", sa.String(length=128), nullable=True),
        sa.Column("item_name", sa.String(length=255), nullable=False),
        sa.Column("item_description", sa.Text(), nullable=True),
        sa.Column("unit_price", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("line_total", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("options", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("menu_item_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["tenant_id", "order_id"], ["orders.tenant_id", "orders.id"], name="fk_order_items_order", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("order_id", "line_no", name="uq_order_items_order_line"),
        sa.CheckConstraint("line_no >= 1", name="ck_order_items_line_no_pos"),
        sa.CheckConstraint("btrim(item_name) <> ''", name="ck_order_items_name_nonempty"),
        sa.CheckConstraint("external_item_id IS NULL OR btrim(external_item_id) <> ''", name="ck_order_items_ext_id_nonempty"),
        sa.CheckConstraint("quantity > 0", name="ck_order_items_quantity_pos"),
        sa.CheckConstraint("unit_price >= 0 AND line_total >= 0", name="ck_order_items_prices_nonneg"),
        sa.CheckConstraint("options IS NULL OR jsonb_typeof(options) = 'array'", name="ck_order_items_options_array"),
    )
    op.create_index("ix_order_items_tenant_id", "order_items", ["tenant_id"], unique=False)

    # 2.10 order_status_history (Order Core — 20 columns; Append-Only; raw_event_id & job_id without FK per D17)
    op.create_table(
        "order_status_history",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column("actor_user_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("previous_status", sa.String(length=32), nullable=True),
        sa.Column("source_status_raw", sa.Text(), nullable=True),
        sa.Column("mapping_version", sa.Integer(), nullable=True),
        sa.Column("external_event_id", sa.Text(), nullable=True),
        sa.Column("dedup_key", sa.Text(), nullable=False),
        sa.Column("dedup_key_type", sa.String(length=32), nullable=False),
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.Column("clock_skew_ms", sa.BigInteger(), nullable=False),
        sa.Column("applied", sa.Boolean(), nullable=False),
        sa.Column("transition_kind", sa.String(length=24), nullable=True),
        sa.Column("ignored_reason", sa.String(length=40), nullable=True),
        sa.Column("raw_event_id", sa.UUID(), nullable=True),
        sa.Column("job_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["tenant_id", "order_id"], ["orders.tenant_id", "orders.id"], name="fk_osh_order", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "order_id", "dedup_key", name="uq_osh_tenant_order_dedup"),
        sa.CheckConstraint("origin IN ('SOURCE', 'STAFF')", name="ck_osh_origin_values"),
        sa.CheckConstraint("(origin = 'STAFF') = (actor_user_id IS NOT NULL)", name="ck_osh_actor_origin"),
        sa.CheckConstraint(f"status IN {CANONICAL_STATUSES}", name="ck_osh_status_values"),
        sa.CheckConstraint(f"previous_status IS NULL OR previous_status IN {CANONICAL_STATUSES}", name="ck_osh_prev_status_values"),
        sa.CheckConstraint(
            "(origin = 'SOURCE' AND source_status_raw IS NOT NULL AND btrim(source_status_raw) <> '' "
            "AND mapping_version IS NOT NULL AND mapping_version >= 1) "
            "OR (origin = 'STAFF' AND source_status_raw IS NULL AND mapping_version IS NULL)",
            name="ck_osh_source_raw_mapping",
        ),
        sa.CheckConstraint("btrim(dedup_key) <> ''", name="ck_osh_dedup_key_nonempty"),
        sa.CheckConstraint("dedup_key_type IN ('EXTERNAL_EVENT_ID', 'FALLBACK_FINGERPRINT')", name="ck_osh_dedup_key_type"),
        sa.CheckConstraint(
            "(dedup_key_type = 'EXTERNAL_EVENT_ID' AND external_event_id IS NOT NULL AND btrim(external_event_id) <> '' AND dedup_key = external_event_id) "
            "OR (dedup_key_type = 'FALLBACK_FINGERPRINT' AND external_event_id IS NULL)",
            name="ck_osh_ext_event_id_coupling",
        ),
        sa.CheckConstraint("transition_kind IS NULL OR transition_kind IN ('NORMAL', 'SKIPPED_STATES')", name="ck_osh_transition_kind_values"),
        sa.CheckConstraint(
            "ignored_reason IS NULL OR ignored_reason IN ("
            "'TIME_ANOMALY', 'SAME_STATUS', 'ALREADY_FINAL', "
            "'CROSS_ORIGIN_FINAL_CONFLICT', 'BACKWARD_TRANSITION', 'OUT_OF_ORDER_EVENT')",
            name="ck_osh_ignored_reason_values",
        ),
        sa.CheckConstraint(
            "(applied = true AND transition_kind IS NOT NULL AND ignored_reason IS NULL) "
            "OR (applied = false AND transition_kind IS NULL AND ignored_reason IS NOT NULL)",
            name="ck_osh_applied_outcome_coupling",
        ),
    )
    op.create_index("ix_order_status_history_tenant_id", "order_status_history", ["tenant_id"], unique=False)
    op.create_index(
        "idx_osh_order_event_time",
        "order_status_history",
        ["tenant_id", "order_id", sa.literal_column("event_time ASC")],
        unique=False,
        postgresql_where=sa.text("applied = true"),
    )

    # =========================================================================
    # 3. Expand branch_partner_mappings & Create Hardened Overrides Table (F-02)
    # =========================================================================
    op.execute("ALTER TABLE public.branch_partner_mappings ADD COLUMN integration_id UUID NULL")
    op.execute(
        """
        ALTER TABLE public.branch_partner_mappings
        ADD CONSTRAINT fk_bpm_integration
        FOREIGN KEY (tenant_id, integration_id)
        REFERENCES public.integrations(tenant_id, id)
        MATCH SIMPLE ON DELETE RESTRICT NOT VALID
        """
    )
    op.execute(
        """
        ALTER TABLE public.branch_partner_mappings
        ADD CONSTRAINT uq_bpm_id_tenant_partner
        UNIQUE (id, tenant_id, delivery_partner_id)
        """
    )
    op.execute(
        """
        CREATE TABLE public.migration_bpm_integration_overrides (
            bpm_id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            source_id UUID NOT NULL,
            target_integration_id UUID NOT NULL,
            reviewed_by VARCHAR(150) NOT NULL CHECK (btrim(reviewed_by) <> ''),
            created_at TIMESTAMPTZ NOT NULL DEFAULT pg_catalog.clock_timestamp(),
            CONSTRAINT fk_mig_override_bpm_identity
                FOREIGN KEY (bpm_id, tenant_id, source_id)
                REFERENCES public.branch_partner_mappings(id, tenant_id, delivery_partner_id)
                ON DELETE CASCADE,
            CONSTRAINT fk_mig_override_target_integration
                FOREIGN KEY (tenant_id, source_id, target_integration_id)
                REFERENCES public.integrations(tenant_id, source_id, id)
                ON DELETE RESTRICT
        )
        """
    )

    # =========================================================================
    # 4. Create the 11 Hardened Trigger Functions (Owner: ordura_migrator)
    # =========================================================================

    # 4.1 Append-Only row guard
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.trg_fn_append_only_immutable()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        BEGIN
            RAISE EXCEPTION 'Append-only table % cannot be updated or deleted.', TG_TABLE_NAME;
        END;
        $$
        """
    )

    # 4.2 Append-Only statement TRUNCATE guard
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.trg_fn_prevent_immutable_truncate()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        BEGIN
            RAISE EXCEPTION 'Append-only table % cannot be truncated.', TG_TABLE_NAME;
        END;
        $$
        """
    )

    # 4.3 integrations immutable columns guard
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.trg_fn_integrations_immutable_cols_guard()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        BEGIN
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.source_id IS DISTINCT FROM OLD.source_id
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'Immutable columns on integrations (id, tenant_id, source_id, created_at) cannot be modified.';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )

    # 4.4 users tenant_id immutability guard
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.trg_fn_users_tenant_immutable_guard()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        BEGIN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
                RAISE EXCEPTION 'User tenant_id is immutable and cannot be changed.';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )

    # 4.5 raw_events payload & identity immutability guard (IN-2)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.trg_fn_raw_events_payload_guard()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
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
            IF OLD.adapter_version IS NOT NULL AND NEW.adapter_version IS DISTINCT FROM OLD.adapter_version THEN
                RAISE EXCEPTION 'raw_events.adapter_version cannot be altered once recorded.';
            END IF;
            IF NEW.raw_payload IS DISTINCT FROM OLD.raw_payload THEN
                IF NOT (OLD.raw_payload IS NOT NULL AND NEW.raw_payload IS NULL AND NEW.payload_purged_at IS NOT NULL) THEN
                    RAISE EXCEPTION 'IN-2: raw_payload is immutable and can only be purged once to NULL.';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )

    # 4.6 processing_jobs 11 immutable columns guard
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.trg_fn_jobs_immutable_cols_guard()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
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
                RAISE EXCEPTION 'processing_jobs.adapter_version cannot be altered once recorded.';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )

    # 4.7 processing_jobs role-bound & lease-fenced state transition guard (LF-3, LK-2, LK-4, LK-7)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.trg_fn_jobs_state_transition_guard()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            v_active_token UUID;
            v_actor TEXT := current_user;
        BEGIN
            IF OLD.state IN ('SUCCEEDED', 'CANCELLED') THEN
                RAISE EXCEPTION 'LF-3: Terminal job state % cannot transition.', OLD.state;
            END IF;

            -- 1. Heartbeat (HB): RUNNING -> RUNNING (ordura_worker_queue ONLY)
            IF OLD.state = 'RUNNING' AND NEW.state = 'RUNNING' THEN
                IF v_actor <> 'ordura_worker_queue' THEN
                    RAISE EXCEPTION 'Heartbeat is restricted to ordura_worker_queue, got %.', v_actor;
                END IF;
                IF OLD.lease_expires_at <= pg_catalog.clock_timestamp() THEN
                    RAISE EXCEPTION 'LK-4: Cannot heartbeat an expired lease.';
                END IF;
                IF NEW.lease_expires_at <= OLD.lease_expires_at THEN
                    RAISE EXCEPTION 'Heartbeat must extend lease_expires_at.';
                END IF;
                IF NEW.attempt_token IS DISTINCT FROM OLD.attempt_token
                   OR NEW.locked_by IS DISTINCT FROM OLD.locked_by
                   OR NEW.run_at IS DISTINCT FROM OLD.run_at
                   OR NEW.attempt_no IS DISTINCT FROM OLD.attempt_no
                   OR NEW.failed_attempts IS DISTINCT FROM OLD.failed_attempts
                   OR NEW.release_count IS DISTINCT FROM OLD.release_count
                   OR NEW.released_at IS DISTINCT FROM OLD.released_at
                   OR NEW.expires_at IS DISTINCT FROM OLD.expires_at
                   OR NEW.last_outcome IS DISTINCT FROM OLD.last_outcome
                   OR NEW.reason_code IS DISTINCT FROM OLD.reason_code THEN
                    RAISE EXCEPTION 'Heartbeat may only extend lease_expires_at and updated_at.';
                END IF;
                RETURN NEW;
            END IF;

            -- 2. Claim (TC): QUEUED -> RUNNING (ordura_worker_queue ONLY)
            IF OLD.state = 'QUEUED' AND NEW.state = 'RUNNING' THEN
                IF v_actor <> 'ordura_worker_queue' THEN
                    RAISE EXCEPTION 'Claim (TC) is restricted to ordura_worker_queue, got %.', v_actor;
                END IF;
                IF OLD.run_at > pg_catalog.clock_timestamp() THEN
                    RAISE EXCEPTION 'Cannot claim job before run_at.';
                END IF;
                IF NEW.attempt_no <> OLD.attempt_no + 1
                   OR NEW.lease_expires_at <= pg_catalog.clock_timestamp()
                   OR NEW.failed_attempts IS DISTINCT FROM OLD.failed_attempts
                   OR NEW.release_count IS DISTINCT FROM OLD.release_count
                   OR NEW.released_at IS DISTINCT FROM OLD.released_at THEN
                    RAISE EXCEPTION 'Invalid TC claim transition parameters.';
                END IF;
                RETURN NEW;
            END IF;

            -- 3. Transitions out of RUNNING
            IF OLD.state = 'RUNNING' THEN
                -- 3a. Normal completion / rejection / waiting (ordura_worker_parse for PARSE_RAW, ordura_worker_apply for APPLY_EVENT)
                IF NEW.state IN ('SUCCEEDED', 'REJECTED', 'WAITING_FOR_ORDER') THEN
                    IF OLD.job_type = 'PARSE_RAW' AND v_actor <> 'ordura_worker_parse' THEN
                        RAISE EXCEPTION 'PARSE_RAW completion restricted to ordura_worker_parse, got %.', v_actor;
                    END IF;
                    IF OLD.job_type = 'APPLY_EVENT' AND v_actor <> 'ordura_worker_apply' THEN
                        RAISE EXCEPTION 'APPLY_EVENT completion restricted to ordura_worker_apply, got %.', v_actor;
                    END IF;
                    v_active_token := NULLIF(pg_catalog.current_setting('ordura.active_attempt_token', true), '')::uuid;
                    IF v_active_token IS NULL OR OLD.attempt_token IS DISTINCT FROM v_active_token THEN
                        RAISE EXCEPTION 'LK-2: Fencing violation (attempt_token mismatch).';
                    END IF;
                    IF OLD.lease_expires_at <= pg_catalog.clock_timestamp() THEN
                        RAISE EXCEPTION 'LK-2: Fencing violation (lease expired).';
                    END IF;
                    RETURN NEW;

                -- 3b. RUNNING -> NEEDS_REVIEW (either worker review or queue RETRIES_EXHAUSTED)
                ELSIF NEW.state = 'NEEDS_REVIEW' THEN
                    IF NEW.reason_code = 'RETRIES_EXHAUSTED' THEN
                        IF v_actor <> 'ordura_worker_queue' THEN
                            RAISE EXCEPTION 'RETRIES_EXHAUSTED transition restricted to ordura_worker_queue, got %.', v_actor;
                        END IF;
                        IF NEW.failed_attempts <> OLD.failed_attempts + 1 OR NEW.failed_attempts <> 5 THEN
                            RAISE EXCEPTION 'LK-7: RETRIES_EXHAUSTED requires failed_attempts to increment to 5.';
                        END IF;
                        IF NEW.last_outcome IS DISTINCT FROM 'NEEDS_REVIEW' THEN
                            RAISE EXCEPTION 'RUNNING -> NEEDS_REVIEW (RETRIES_EXHAUSTED) requires last_outcome = NEEDS_REVIEW.';
                        END IF;
                        IF OLD.lease_expires_at >= pg_catalog.clock_timestamp() THEN
                            v_active_token := NULLIF(pg_catalog.current_setting('ordura.active_attempt_token', true), '')::uuid;
                            IF v_active_token IS NULL OR OLD.attempt_token IS DISTINCT FROM v_active_token THEN
                                RAISE EXCEPTION 'LK-2: Active lease RETRIES_EXHAUSTED requires matching attempt_token.';
                            END IF;
                        END IF;
                    ELSE
                        IF OLD.job_type = 'PARSE_RAW' AND v_actor <> 'ordura_worker_parse' THEN
                            RAISE EXCEPTION 'PARSE_RAW NEEDS_REVIEW restricted to ordura_worker_parse, got %.', v_actor;
                        END IF;
                        IF OLD.job_type = 'APPLY_EVENT' AND v_actor <> 'ordura_worker_apply' THEN
                            RAISE EXCEPTION 'APPLY_EVENT NEEDS_REVIEW restricted to ordura_worker_apply, got %.', v_actor;
                        END IF;
                        v_active_token := NULLIF(pg_catalog.current_setting('ordura.active_attempt_token', true), '')::uuid;
                        IF v_active_token IS NULL OR OLD.attempt_token IS DISTINCT FROM v_active_token THEN
                            RAISE EXCEPTION 'LK-2: Fencing violation (attempt_token mismatch).';
                        END IF;
                        IF OLD.lease_expires_at <= pg_catalog.clock_timestamp() THEN
                            RAISE EXCEPTION 'LK-2: Fencing violation (lease expired).';
                        END IF;
                    END IF;
                    RETURN NEW;

                -- 3c. RUNNING -> QUEUED (TF transient retry or Reaper expired lease — ordura_worker_queue ONLY)
                ELSIF NEW.state = 'QUEUED' THEN
                    IF v_actor <> 'ordura_worker_queue' THEN
                        RAISE EXCEPTION 'TF/Reaper requeue restricted to ordura_worker_queue, got %.', v_actor;
                    END IF;
                    IF NEW.failed_attempts <> OLD.failed_attempts + 1 THEN
                        RAISE EXCEPTION 'failed_attempts must increment by 1.';
                    END IF;
                    IF NEW.failed_attempts >= 5 THEN
                        RAISE EXCEPTION 'LK-7: Jobs reaching 5 failed_attempts must transition to NEEDS_REVIEW (RETRIES_EXHAUSTED).';
                    END IF;
                    IF NEW.last_outcome IS DISTINCT FROM 'TRANSIENT_ERROR' THEN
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

            -- 4. Releaser: WAITING_FOR_ORDER -> QUEUED (ordura_worker_queue ONLY)
            IF OLD.state = 'WAITING_FOR_ORDER' AND NEW.state = 'QUEUED' THEN
                IF v_actor <> 'ordura_worker_queue' THEN
                    RAISE EXCEPTION 'Releaser transition restricted to ordura_worker_queue, got %.', v_actor;
                END IF;
                IF OLD.release_count <> 0 OR NEW.release_count <> 1 OR NEW.released_at IS NULL THEN
                    RAISE EXCEPTION 'Invalid Releaser transition (WR-2/IDM-8).';
                END IF;
                RETURN NEW;
            END IF;

            -- 5. Sweeper: WAITING_FOR_ORDER -> NEEDS_REVIEW (ordura_worker_queue ONLY)
            IF OLD.state = 'WAITING_FOR_ORDER' AND NEW.state = 'NEEDS_REVIEW' THEN
                IF v_actor <> 'ordura_worker_queue' THEN
                    RAISE EXCEPTION 'Sweeper transition restricted to ordura_worker_queue, got %.', v_actor;
                END IF;
                IF OLD.expires_at >= pg_catalog.clock_timestamp() THEN
                    RAISE EXCEPTION 'Sweeper cannot expire WAITING_FOR_ORDER job before expires_at.';
                END IF;
                IF NEW.last_outcome IS DISTINCT FROM 'NEEDS_REVIEW' OR NEW.reason_code IS DISTINCT FROM 'WAITING_TIMEOUT' THEN
                    RAISE EXCEPTION 'Sweeper transition requires last_outcome=NEEDS_REVIEW and reason_code=WAITING_TIMEOUT.';
                END IF;
                RETURN NEW;
            END IF;

            IF OLD.state IN ('REJECTED', 'NEEDS_REVIEW') AND NEW.state IN ('QUEUED', 'CANCELLED') THEN
                RAISE EXCEPTION 'Manual TM transitions are deferred in MVP.';
            END IF;

            RAISE EXCEPTION 'Forbidden job transition from % to % by %.', OLD.state, NEW.state, v_actor;
        END;
        $$
        """
    )

    # 4.8 job_attempt_history parent-linked & write-once guard
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.trg_fn_job_attempts_write_once_guard()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            v_pj RECORD;
            v_active_token UUID;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF current_user <> 'ordura_worker_queue' THEN
                    RAISE EXCEPTION 'job_attempt_history INSERT restricted to ordura_worker_queue, got %.', current_user;
                END IF;
                SELECT state, attempt_no, attempt_token, locked_by, lease_expires_at
                INTO v_pj
                FROM public.processing_jobs
                WHERE tenant_id = NEW.tenant_id AND id = NEW.job_id;

                IF NOT FOUND
                   OR v_pj.state <> 'RUNNING'
                   OR v_pj.attempt_no <> NEW.attempt_no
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

            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.job_id IS DISTINCT FROM OLD.job_id
               OR NEW.attempt_no IS DISTINCT FROM OLD.attempt_no
               OR NEW.attempt_token IS DISTINCT FROM OLD.attempt_token
               OR NEW.worker_id IS DISTINCT FROM OLD.worker_id
               OR NEW.started_at IS DISTINCT FROM OLD.started_at THEN
                RAISE EXCEPTION 'Immutable columns on job_attempt_history cannot change.';
            END IF;

            SELECT state, attempt_no, attempt_token, lease_expires_at, last_outcome, reason_code, failed_attempts
            INTO v_pj
            FROM public.processing_jobs
            WHERE tenant_id = OLD.tenant_id AND id = OLD.job_id;

            IF NEW.outcome = 'LEASE_EXPIRED' THEN
                IF current_user <> 'ordura_worker_queue' THEN
                    RAISE EXCEPTION 'LEASE_EXPIRED attempt close restricted to ordura_worker_queue.';
                END IF;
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
        $$
        """
    )

    # 4.9 orders immutable columns guard (IDM-7)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.trg_fn_orders_immutable_cols_guard()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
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
        $$
        """
    )

    # 4.10 order_status_history actor tenant & role guard (ERD §6.2)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.trg_fn_osh_actor_tenant_guard()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            v_user RECORD;
        BEGIN
            IF NEW.origin = 'SOURCE' THEN
                RETURN NEW;
            END IF;

            SELECT role, tenant_id
            INTO v_user
            FROM public.users
            WHERE id = NEW.actor_user_id;

            IF NOT FOUND THEN
                RAISE EXCEPTION 'STAFF status history actor_user_id not found.';
            END IF;

            IF v_user.role = 'PLATFORM_SUPER_ADMIN' OR v_user.tenant_id IS NULL THEN
                RAISE EXCEPTION 'PLATFORM_SUPER_ADMIN cannot record origin=STAFF order status events.';
            END IF;

            IF v_user.tenant_id IS DISTINCT FROM NEW.tenant_id THEN
                RAISE EXCEPTION 'STAFF actor_user_id does not belong to order tenant_id.';
            END IF;

            RETURN NEW;
        END;
        $$
        """
    )

    # 4.11 touch updated_at with database clock (D15)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.trg_fn_touch_updated_at()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        BEGIN
            NEW.updated_at := pg_catalog.clock_timestamp();
            RETURN NEW;
        END;
        $$
        """
    )

    # Attach Triggers
    for append_only_tbl in (
        "source_status_mapping_versions",
        "source_status_mapping_entries",
        "order_status_history",
    ):
        op.execute(
            f"CREATE TRIGGER trg_append_only_immutable BEFORE UPDATE OR DELETE ON public.{append_only_tbl} "
            "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_append_only_immutable()"
        )

    for truncate_guard_tbl in (
        "security_audit_logs",
        "source_status_mapping_versions",
        "source_status_mapping_entries",
        "order_status_history",
    ):
        op.execute(
            f"CREATE TRIGGER trg_prevent_immutable_truncate BEFORE TRUNCATE ON public.{truncate_guard_tbl} "
            "FOR EACH STATEMENT EXECUTE FUNCTION public.trg_fn_prevent_immutable_truncate()"
        )

    op.execute(
        "CREATE TRIGGER trg_integrations_immutable_cols_guard BEFORE UPDATE ON public.integrations "
        "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_integrations_immutable_cols_guard()"
    )
    op.execute(
        "CREATE TRIGGER trg_users_tenant_immutable_guard BEFORE UPDATE OF tenant_id ON public.users "
        "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_users_tenant_immutable_guard()"
    )
    op.execute(
        "CREATE TRIGGER trg_raw_events_payload_guard BEFORE UPDATE ON public.raw_events "
        "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_raw_events_payload_guard()"
    )
    op.execute(
        "CREATE TRIGGER trg_jobs_immutable_cols_guard BEFORE UPDATE ON public.processing_jobs "
        "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_jobs_immutable_cols_guard()"
    )
    op.execute(
        "CREATE TRIGGER trg_jobs_state_transition_guard BEFORE UPDATE ON public.processing_jobs "
        "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_jobs_state_transition_guard()"
    )
    op.execute(
        "CREATE TRIGGER trg_job_attempts_write_once_guard BEFORE INSERT OR UPDATE ON public.job_attempt_history "
        "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_job_attempts_write_once_guard()"
    )
    op.execute(
        "CREATE TRIGGER trg_orders_immutable_cols_guard BEFORE UPDATE ON public.orders "
        "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_orders_immutable_cols_guard()"
    )
    op.execute(
        "CREATE TRIGGER trg_osh_actor_tenant_guard BEFORE INSERT ON public.order_status_history "
        "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_osh_actor_tenant_guard()"
    )

    for updated_at_tbl in (
        "tenants",
        "branches",
        "users",
        "delivery_partners",
        "integrations",
        "branch_partner_mappings",
        "source_configs",
        "raw_events",
        "processing_jobs",
        "orders",
    ):
        op.execute(
            f"CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON public.{updated_at_tbl} "
            "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_touch_updated_at()"
        )

    # =========================================================================
    # 5. Blanket Clean-Slate REVOKE (Tables, Sequences, Migrator Functions)
    # =========================================================================
    op.execute(f"REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM PUBLIC, {NON_OWNER_ROLES_CSV}")
    op.execute(f"REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC, {NON_OWNER_ROLES_CSV}")
    op.execute(f"REVOKE ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC, {NON_OWNER_ROLES_CSV}")

    # =========================================================================
    # 6. Explicit Least-Privilege Re-Grants (Plan v1.4 §6, ERD §9.3)
    # =========================================================================
    # IAM & Partner Mapping tables
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.tenants TO ordura_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.branches TO ordura_app")
    op.execute("GRANT SELECT ON public.branches TO ordura_worker_apply")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.users TO ordura_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON public.user_branch_assignments TO ordura_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.delivery_partners TO ordura_app")
    op.execute("GRANT SELECT ON public.delivery_partners TO ordura_worker_parse, ordura_worker_apply")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE (is_active, clock_skew_suspected, updated_at) "
        "ON public.integrations TO ordura_app"
    )
    op.execute(
        "GRANT SELECT (id, tenant_id, source_id, is_active) "
        "ON public.integrations TO ordura_worker_apply"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.branch_partner_mappings TO ordura_app")
    op.execute("GRANT SELECT ON public.branch_partner_mappings TO ordura_worker_apply")
    op.execute("GRANT SELECT, INSERT ON public.security_audit_logs TO ordura_app")

    # Source Mapping & Config tables
    op.execute("GRANT SELECT, INSERT ON public.source_status_mapping_versions TO ordura_app")
    op.execute("GRANT SELECT ON public.source_status_mapping_versions TO ordura_worker_apply")
    op.execute("GRANT SELECT, INSERT ON public.source_status_mapping_entries TO ordura_app")
    op.execute("GRANT SELECT ON public.source_status_mapping_entries TO ordura_worker_apply")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.source_configs TO ordura_app")
    op.execute("GRANT SELECT ON public.source_configs TO ordura_worker_apply")

    # raw_events (column-level isolation of raw_payload)
    op.execute("GRANT SELECT, INSERT ON public.raw_events TO ordura_app")
    op.execute(
        "GRANT SELECT ("
        "id, tenant_id, source_id, integration_id, payload_sha256, payload_size_bytes, "
        "filtered_headers, signature_fingerprint, adapter_version, derived_state, final_reason, "
        "succeeded_jobs_count, rejected_jobs_count, cancelled_jobs_count, received_at, "
        "payload_purged_at, updated_at"
        "), UPDATE ("
        "derived_state, final_reason, succeeded_jobs_count, rejected_jobs_count, "
        "cancelled_jobs_count, updated_at"
        ") ON public.raw_events TO ordura_worker_queue"
    )
    op.execute(
        "GRANT SELECT, UPDATE ("
        "adapter_version, derived_state, final_reason, succeeded_jobs_count, "
        "rejected_jobs_count, cancelled_jobs_count, updated_at"
        ") ON public.raw_events TO ordura_worker_parse"
    )
    op.execute(
        "GRANT SELECT ("
        "id, tenant_id, derived_state, final_reason, succeeded_jobs_count, "
        "rejected_jobs_count, cancelled_jobs_count, updated_at"
        "), UPDATE ("
        "derived_state, final_reason, succeeded_jobs_count, rejected_jobs_count, "
        "cancelled_jobs_count, updated_at"
        ") ON public.raw_events TO ordura_worker_apply"
    )

    # processing_jobs (29 cols; strict column-level isolation of canonical_event & immutable cols)
    op.execute("GRANT SELECT, INSERT ON public.processing_jobs TO ordura_app")
    op.execute(
        "GRANT SELECT ("
        "id, tenant_id, source_id, integration_id, raw_event_id, job_type, event_ordinal, "
        "state, run_at, attempt_no, failed_attempts, replay_generation, release_count, "
        "released_at, expires_at, attempt_token, locked_by, lease_expires_at, ordering_key, "
        "external_order_id, adapter_version, mapping_version_used, last_outcome, reason_code, "
        "order_id, terminal_at, created_at, updated_at"
        "), UPDATE ("
        "state, run_at, attempt_no, failed_attempts, release_count, released_at, expires_at, "
        "attempt_token, locked_by, lease_expires_at, last_outcome, reason_code, updated_at"
        ") ON public.processing_jobs TO ordura_worker_queue"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ("
        "state, attempt_token, locked_by, lease_expires_at, adapter_version, "
        "last_outcome, reason_code, terminal_at, updated_at"
        ") ON public.processing_jobs TO ordura_worker_parse"
    )
    op.execute(
        "GRANT SELECT, UPDATE ("
        "state, expires_at, attempt_token, locked_by, lease_expires_at, "
        "mapping_version_used, last_outcome, reason_code, order_id, terminal_at, updated_at"
        ") ON public.processing_jobs TO ordura_worker_apply"
    )

    # job_attempt_history (11 cols)
    op.execute("GRANT SELECT ON public.job_attempt_history TO ordura_app")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE (finished_at, outcome, error_code) "
        "ON public.job_attempt_history TO ordura_worker_queue"
    )
    op.execute(
        "GRANT SELECT, UPDATE (finished_at, outcome, error_code) "
        "ON public.job_attempt_history TO ordura_worker_parse"
    )
    op.execute(
        "GRANT SELECT, UPDATE (finished_at, outcome, error_code, mapping_version_used) "
        "ON public.job_attempt_history TO ordura_worker_apply"
    )

    # Order Core (T45: ZERO table/column grants to worker roles!)
    op.execute("GRANT SELECT ON public.orders, public.order_items, public.order_status_history TO ordura_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.orders TO ordura_definer_order_core")
    op.execute("GRANT SELECT, INSERT ON public.order_items TO ordura_definer_order_core")
    op.execute("GRANT SELECT, INSERT ON public.order_status_history TO ordura_definer_order_core")
    op.execute(
        "GRANT SELECT (tenant_id, source_id, integration_id, external_order_id) "
        "ON public.orders TO ordura_definer_releaser"
    )

    # Quarantined / Technical / Transitional tables explicitly remain GRANT = NONE for non-migrator roles.

    # =========================================================================
    # 7. Atomic SECURITY DEFINER Function Creation Protocol (ERD §9.5.أ)
    # =========================================================================

    # 7.1 ordura_definer_order_core (3 T2 Gateway Functions)
    op.execute("GRANT CREATE ON SCHEMA public TO ordura_definer_order_core")
    op.execute("SET LOCAL ROLE ordura_definer_order_core")

    op.execute(
        """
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
            status_received_at TIMESTAMPTZ,
            status_origin VARCHAR(16),
            status_conflict BOOLEAN,
            content_hash CHAR(64),
            has_quality_warning BOOLEAN,
            source_version BIGINT,
            source_updated_at TIMESTAMPTZ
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
            SELECT
                o.id,
                o.status,
                o.status_event_time,
                o.status_received_at,
                o.status_origin,
                o.status_conflict,
                o.content_hash,
                o.has_quality_warning,
                o.source_version,
                o.source_updated_at
            FROM public.orders o
            WHERE o.tenant_id = p_tenant_id
              AND o.source_id = p_source_id
              AND o.integration_id = p_integration_id
              AND o.external_order_id = p_external_order_id
            FOR UPDATE;
        END;
        $$
        """
    )

    op.execute(
        """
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
            p_total_amount NUMERIC,
            p_content_hash CHAR(64),
            p_has_quality_warning BOOLEAN,
            p_items JSONB,
            p_dedup_key TEXT,
            p_dedup_key_type TEXT,
            p_external_event_id TEXT,
            p_mapping_version INTEGER,
            p_raw_event_id UUID,
            p_job_id UUID,
            p_source_version BIGINT DEFAULT NULL,
            p_source_updated_at TIMESTAMPTZ DEFAULT NULL,
            p_subtotal_amount NUMERIC DEFAULT NULL,
            p_discount_total NUMERIC DEFAULT NULL,
            p_delivery_fee NUMERIC DEFAULT NULL,
            p_tax_total NUMERIC DEFAULT NULL,
            p_cancelled_at TIMESTAMPTZ DEFAULT NULL,
            p_cancel_reason_raw TEXT DEFAULT NULL,
            p_source_extras JSONB DEFAULT NULL
        )
        RETURNS TABLE (
            inserted BOOLEAN,
            order_id UUID
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            v_ctx UUID;
            v_order_id UUID;
            v_skew_ms BIGINT;
        BEGIN
            v_ctx := NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid;
            IF v_ctx IS NULL OR v_ctx <> p_tenant_id THEN
                RAISE EXCEPTION 'Unauthorized tenant context for fn_t2_insert_new_order';
            END IF;

            INSERT INTO public.orders (
                tenant_id, branch_id, source_id, integration_id, external_order_id,
                placed_at, source_version, source_updated_at,
                status, source_status_raw, status_event_time, status_received_at,
                status_origin, status_conflict, currency,
                total_amount, subtotal_amount, discount_total, delivery_fee, tax_total,
                cancelled_at, cancel_reason_raw,
                content_hash, content_hash_version, has_quality_warning, source_extras
            ) VALUES (
                p_tenant_id, p_branch_id, p_source_id, p_integration_id, p_external_order_id,
                p_placed_at, p_source_version, p_source_updated_at,
                p_status, p_source_status_raw, p_status_event_time, p_status_received_at,
                'SOURCE', false, p_currency::char(3),
                p_total_amount, p_subtotal_amount, p_discount_total, p_delivery_fee, p_tax_total,
                p_cancelled_at, p_cancel_reason_raw,
                p_content_hash, 1, p_has_quality_warning, p_source_extras
            )
            ON CONFLICT ON CONSTRAINT uq_orders_canonical_key DO NOTHING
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
                tenant_id, order_id, line_no, external_item_id, item_name, item_description,
                unit_price, quantity, line_total, options, menu_item_id
            )
            SELECT
                p_tenant_id,
                v_order_id,
                (elem->>'line_no')::integer,
                NULLIF(elem->>'external_item_id', ''),
                elem->>'item_name',
                elem->>'item_description',
                (elem->>'unit_price')::numeric(14, 3),
                (elem->>'quantity')::integer,
                (elem->>'line_total')::numeric(14, 3),
                CASE WHEN elem ? 'options' AND jsonb_typeof(elem->'options') = 'array' THEN elem->'options' ELSE NULL END,
                NULLIF(elem->>'menu_item_id', '')::uuid
            FROM pg_catalog.jsonb_array_elements(p_items) AS elem;

            v_skew_ms := (EXTRACT(EPOCH FROM (p_status_received_at - p_status_event_time)) * 1000)::bigint;

            INSERT INTO public.order_status_history (
                tenant_id, order_id, origin, actor_user_id, status, previous_status,
                source_status_raw, mapping_version, external_event_id, dedup_key, dedup_key_type,
                event_time, received_at, clock_skew_ms, applied, transition_kind, ignored_reason,
                raw_event_id, job_id
            ) VALUES (
                p_tenant_id, v_order_id, 'SOURCE', NULL, p_status, NULL,
                p_source_status_raw, p_mapping_version, p_external_event_id, p_dedup_key, p_dedup_key_type,
                p_status_event_time, p_status_received_at, v_skew_ms, true, 'NORMAL', NULL,
                p_raw_event_id, p_job_id
            )
            ON CONFLICT ON CONSTRAINT uq_osh_tenant_order_dedup DO NOTHING;

            RETURN QUERY SELECT true, v_order_id;
        END;
        $$
        """
    )

    op.execute(
        """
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
            p_job_id UUID,
            p_status_conflict BOOLEAN DEFAULT false,
            p_cancelled_at TIMESTAMPTZ DEFAULT NULL,
            p_cancel_reason_raw TEXT DEFAULT NULL
        )
        RETURNS BOOLEAN
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            v_ctx UUID;
            v_inserted_id UUID;
            v_skew_ms BIGINT;
        BEGIN
            v_ctx := NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid;
            IF v_ctx IS NULL OR v_ctx <> p_tenant_id THEN
                RAISE EXCEPTION 'Unauthorized tenant context for fn_t2_record_status_event';
            END IF;

            v_skew_ms := (EXTRACT(EPOCH FROM (p_received_at - p_event_time)) * 1000)::bigint;

            INSERT INTO public.order_status_history (
                tenant_id, order_id, origin, actor_user_id, status, previous_status,
                source_status_raw, mapping_version, external_event_id, dedup_key, dedup_key_type,
                event_time, received_at, clock_skew_ms, applied, transition_kind, ignored_reason,
                raw_event_id, job_id
            ) VALUES (
                p_tenant_id, p_order_id, 'SOURCE', NULL, p_status, p_previous_status,
                p_source_status_raw, p_mapping_version, p_external_event_id, p_dedup_key, p_dedup_key_type,
                p_event_time, p_received_at, v_skew_ms, p_applied, p_transition_kind, p_ignored_reason,
                p_raw_event_id, p_job_id
            )
            ON CONFLICT ON CONSTRAINT uq_osh_tenant_order_dedup DO NOTHING
            RETURNING id INTO v_inserted_id;

            IF v_inserted_id IS NULL THEN
                RETURN false;
            END IF;

            IF p_applied THEN
                UPDATE public.orders
                SET status = p_status,
                    source_status_raw = p_source_status_raw,
                    status_event_time = p_event_time,
                    status_received_at = p_received_at,
                    status_origin = 'SOURCE',
                    status_conflict = status_conflict OR p_status_conflict,
                    has_quality_warning = has_quality_warning OR (p_transition_kind = 'SKIPPED_STATES'),
                    cancelled_at = COALESCE(p_cancelled_at, cancelled_at),
                    cancel_reason_raw = COALESCE(p_cancel_reason_raw, cancel_reason_raw),
                    updated_at = pg_catalog.clock_timestamp()
                WHERE tenant_id = p_tenant_id AND id = p_order_id;
            ELSIF p_status_conflict THEN
                UPDATE public.orders
                SET status_conflict = true,
                    updated_at = pg_catalog.clock_timestamp()
                WHERE tenant_id = p_tenant_id AND id = p_order_id;
            END IF;

            RETURN true;
        END;
        $$
        """
    )

    op.execute(
        f"REVOKE ALL ON FUNCTION public.fn_t2_get_order_control_envelope(uuid, uuid, uuid, text) FROM PUBLIC, {NON_ORDER_CORE_DEFINER_ROLES_CSV}"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.fn_t2_get_order_control_envelope(uuid, uuid, uuid, text) TO ordura_worker_apply"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.fn_t2_insert_new_order("
        "uuid, uuid, uuid, uuid, text, timestamptz, text, text, timestamptz, timestamptz, "
        "text, numeric, char, boolean, jsonb, text, text, text, integer, uuid, uuid, "
        "bigint, timestamptz, numeric, numeric, numeric, numeric, timestamptz, text, jsonb"
        f") FROM PUBLIC, {NON_ORDER_CORE_DEFINER_ROLES_CSV}"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.fn_t2_insert_new_order("
        "uuid, uuid, uuid, uuid, text, timestamptz, text, text, timestamptz, timestamptz, "
        "text, numeric, char, boolean, jsonb, text, text, text, integer, uuid, uuid, "
        "bigint, timestamptz, numeric, numeric, numeric, numeric, timestamptz, text, jsonb"
        ") TO ordura_worker_apply"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.fn_t2_record_status_event("
        "uuid, uuid, text, text, text, integer, text, text, text, timestamptz, timestamptz, "
        "boolean, text, text, uuid, uuid, boolean, timestamptz, text"
        f") FROM PUBLIC, {NON_ORDER_CORE_DEFINER_ROLES_CSV}"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.fn_t2_record_status_event("
        "uuid, uuid, text, text, text, integer, text, text, text, timestamptz, timestamptz, "
        "boolean, text, text, uuid, uuid, boolean, timestamptz, text"
        ") TO ordura_worker_apply"
    )

    op.execute("RESET ROLE")
    op.execute("REVOKE CREATE ON SCHEMA public FROM ordura_definer_order_core")

    # 7.2 ordura_definer_releaser (4-Key Releaser Function)
    op.execute("GRANT CREATE ON SCHEMA public TO ordura_definer_releaser")
    op.execute("SET LOCAL ROLE ordura_definer_releaser")

    op.execute(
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
            JOIN (
                SELECT
                    (elem->>'tenant_id')::uuid AS tenant_id,
                    (elem->>'source_id')::uuid AS source_id,
                    (elem->>'integration_id')::uuid AS integration_id,
                    (elem->>'external_order_id')::varchar(128) AS external_order_id
                FROM pg_catalog.jsonb_array_elements(p_keys) AS elem
            ) k
              ON o.tenant_id = k.tenant_id
             AND o.source_id = k.source_id
             AND o.integration_id = k.integration_id
             AND o.external_order_id = k.external_order_id;
        END;
        $$
        """
    )

    op.execute(
        f"REVOKE ALL ON FUNCTION public.fn_filter_existing_order_keys(jsonb) FROM PUBLIC, {NON_RELEASER_DEFINER_ROLES_CSV}"
    )
    op.execute("GRANT EXECUTE ON FUNCTION public.fn_filter_existing_order_keys(jsonb) TO ordura_worker_queue")

    op.execute("RESET ROLE")
    op.execute("REVOKE CREATE ON SCHEMA public FROM ordura_definer_releaser")

    # =========================================================================
    # 8. ENABLE + FORCE RLS & Complete MVP Policies (ERD §9.4.1, Plan v1.4 §7)
    # =========================================================================

    # 8.1 Quarantine partner_api_credentials (0 policies = absolute Default-Deny)
    op.execute("ALTER TABLE public.partner_api_credentials ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.partner_api_credentials FORCE ROW LEVEL SECURITY")

    # 8.2 Harden existing 001 tables
    op.execute("ALTER TABLE public.delivery_partners ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.delivery_partners FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY dp_app_select_rls ON public.delivery_partners FOR SELECT TO ordura_app USING (true)")
    op.execute(f"CREATE POLICY dp_app_admin_insert_rls ON public.delivery_partners FOR INSERT TO ordura_app WITH CHECK ({IS_SUPER_ADMIN})")
    op.execute(f"CREATE POLICY dp_app_admin_update_rls ON public.delivery_partners FOR UPDATE TO ordura_app USING ({IS_SUPER_ADMIN}) WITH CHECK ({IS_SUPER_ADMIN})")
    op.execute("CREATE POLICY dp_worker_parse_select_rls ON public.delivery_partners FOR SELECT TO ordura_worker_parse USING (true)")
    op.execute("CREATE POLICY dp_worker_apply_select_rls ON public.delivery_partners FOR SELECT TO ordura_worker_apply USING (true)")

    op.execute(
        f"CREATE POLICY branches_worker_apply_select_rls ON public.branches "
        f"FOR SELECT TO ordura_worker_apply USING (tenant_id = {TENANT_CTX})"
    )

    op.execute("DROP POLICY audit_logs_insert_policy ON public.security_audit_logs")
    op.execute(
        f"""
        CREATE POLICY audit_logs_insert_policy ON public.security_audit_logs
        FOR INSERT TO ordura_app
        WITH CHECK (
            {IS_SUPER_ADMIN}
            OR ({TENANT_CTX} IS NOT NULL AND tenant_id = {TENANT_CTX})
            OR (
                {TENANT_CTX} IS NULL
                AND (
                    tenant_id IS NULL
                    OR (
                        NULLIF(pg_catalog.current_setting('ordura.auth_email', true), '') IS NOT NULL
                        AND EXISTS (
                            SELECT 1 FROM public.users u
                            WHERE LOWER(u.email) = LOWER(pg_catalog.current_setting('ordura.auth_email', true))
                              AND u.tenant_id = security_audit_logs.tenant_id
                        )
                    )
                )
            )
        )
        """
    )

    # 8.3 Enable & Force RLS on the 10 new tables
    for new_tbl in (
        "integrations",
        "source_status_mapping_versions",
        "source_status_mapping_entries",
        "source_configs",
        "raw_events",
        "processing_jobs",
        "job_attempt_history",
        "orders",
        "order_items",
        "order_status_history",
    ):
        op.execute(f"ALTER TABLE public.{new_tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{new_tbl} FORCE ROW LEVEL SECURITY")

    # integrations
    op.execute(
        f"CREATE POLICY integrations_app_isolation_rls ON public.integrations FOR ALL TO ordura_app "
        f"USING ({IS_SUPER_ADMIN} OR tenant_id = {TENANT_CTX}) "
        f"WITH CHECK ({IS_SUPER_ADMIN} OR tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY integrations_worker_apply_select_rls ON public.integrations FOR SELECT TO ordura_worker_apply "
        f"USING (tenant_id = {TENANT_CTX})"
    )

    # source_status_mapping_versions & entries & source_configs
    op.execute("CREATE POLICY ssmv_app_select_rls ON public.source_status_mapping_versions FOR SELECT TO ordura_app USING (true)")
    op.execute(f"CREATE POLICY ssmv_app_admin_insert_rls ON public.source_status_mapping_versions FOR INSERT TO ordura_app WITH CHECK ({IS_SUPER_ADMIN})")
    op.execute("CREATE POLICY ssmv_worker_apply_select_rls ON public.source_status_mapping_versions FOR SELECT TO ordura_worker_apply USING (true)")

    op.execute("CREATE POLICY ssme_app_select_rls ON public.source_status_mapping_entries FOR SELECT TO ordura_app USING (true)")
    op.execute(f"CREATE POLICY ssme_app_admin_insert_rls ON public.source_status_mapping_entries FOR INSERT TO ordura_app WITH CHECK ({IS_SUPER_ADMIN})")
    op.execute("CREATE POLICY ssme_worker_apply_select_rls ON public.source_status_mapping_entries FOR SELECT TO ordura_worker_apply USING (true)")

    op.execute("CREATE POLICY sc_app_select_rls ON public.source_configs FOR SELECT TO ordura_app USING (true)")
    op.execute(f"CREATE POLICY sc_app_admin_insert_rls ON public.source_configs FOR INSERT TO ordura_app WITH CHECK ({IS_SUPER_ADMIN})")
    op.execute(f"CREATE POLICY sc_app_admin_update_rls ON public.source_configs FOR UPDATE TO ordura_app USING ({IS_SUPER_ADMIN}) WITH CHECK ({IS_SUPER_ADMIN})")
    op.execute("CREATE POLICY sc_worker_apply_select_rls ON public.source_configs FOR SELECT TO ordura_worker_apply USING (true)")

    # raw_events
    op.execute(
        f"CREATE POLICY raw_events_app_select_rls ON public.raw_events FOR SELECT TO ordura_app "
        f"USING ({IS_SUPER_ADMIN} OR tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"""
        CREATE POLICY raw_events_app_insert_rls ON public.raw_events FOR INSERT TO ordura_app
        WITH CHECK (
            tenant_id = {TENANT_CTX}
            AND raw_payload IS NOT NULL
            AND payload_purged_at IS NULL
            AND (
                (derived_state = 'RECEIVED' AND final_reason IS NULL)
                OR (derived_state = 'REJECTED' AND final_reason = 'MALFORMED_JSON')
            )
        )
        """
    )
    op.execute("CREATE POLICY raw_events_worker_queue_select_rls ON public.raw_events FOR SELECT TO ordura_worker_queue USING (true)")
    op.execute(
        "CREATE POLICY raw_events_worker_queue_update_rls ON public.raw_events FOR UPDATE TO ordura_worker_queue "
        "USING (true) WITH CHECK (derived_state IN ('RECEIVED', 'PARSED', 'NEEDS_REVIEW', 'SETTLED', 'REJECTED'))"
    )
    op.execute(
        f"CREATE POLICY raw_events_worker_parse_select_rls ON public.raw_events FOR SELECT TO ordura_worker_parse "
        f"USING (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY raw_events_worker_parse_update_rls ON public.raw_events FOR UPDATE TO ordura_worker_parse "
        f"USING (tenant_id = {TENANT_CTX}) WITH CHECK (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY raw_events_worker_apply_select_rls ON public.raw_events FOR SELECT TO ordura_worker_apply "
        f"USING (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY raw_events_worker_apply_update_rls ON public.raw_events FOR UPDATE TO ordura_worker_apply "
        f"USING (tenant_id = {TENANT_CTX}) WITH CHECK (tenant_id = {TENANT_CTX})"
    )

    # processing_jobs (including AS RESTRICTIVE FOR UPDATE guard)
    op.execute(
        """
        CREATE POLICY jobs_runtime_update_guard_restrictive_rls ON public.processing_jobs
        AS RESTRICTIVE FOR UPDATE
        TO ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply
        USING (state NOT IN ('SUCCEEDED', 'CANCELLED'))
        WITH CHECK (
            (state = 'RUNNING' AND attempt_token IS NOT NULL AND locked_by IS NOT NULL AND lease_expires_at IS NOT NULL)
            OR (state <> 'RUNNING' AND attempt_token IS NULL AND locked_by IS NULL AND lease_expires_at IS NULL)
        )
        """
    )
    op.execute(
        f"CREATE POLICY jobs_app_select_rls ON public.processing_jobs FOR SELECT TO ordura_app "
        f"USING ({IS_SUPER_ADMIN} OR tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"""
        CREATE POLICY jobs_app_insert_t1_rls ON public.processing_jobs FOR INSERT TO ordura_app
        WITH CHECK (
            tenant_id = {TENANT_CTX}
            AND job_type = 'PARSE_RAW'
            AND state = 'QUEUED'
            AND reason_code IS NULL
            AND last_outcome IS NULL
            AND terminal_at IS NULL
            AND attempt_no = 0
            AND failed_attempts = 0
            AND replay_generation = 0
            AND release_count = 0
            AND event_ordinal IS NULL
            AND ordering_key IS NULL
            AND external_order_id IS NULL
            AND canonical_event IS NULL
            AND attempt_token IS NULL
            AND locked_by IS NULL
            AND lease_expires_at IS NULL
            AND expires_at IS NULL
            AND released_at IS NULL
            AND adapter_version IS NULL
            AND mapping_version_used IS NULL
            AND order_id IS NULL
        )
        """
    )
    op.execute(
        f"""
        CREATE POLICY jobs_app_insert_t1r_rls ON public.processing_jobs FOR INSERT TO ordura_app
        WITH CHECK (
            tenant_id = {TENANT_CTX}
            AND job_type = 'PARSE_RAW'
            AND state = 'REJECTED'
            AND reason_code = 'MALFORMED_JSON'
            AND (last_outcome IS NULL OR last_outcome = 'REJECTED_PARSE')
            AND terminal_at IS NOT NULL
            AND attempt_no = 0
            AND failed_attempts = 0
            AND replay_generation = 0
            AND release_count = 0
            AND event_ordinal IS NULL
            AND ordering_key IS NULL
            AND external_order_id IS NULL
            AND canonical_event IS NULL
            AND attempt_token IS NULL
            AND locked_by IS NULL
            AND lease_expires_at IS NULL
            AND expires_at IS NULL
            AND released_at IS NULL
            AND adapter_version IS NULL
            AND mapping_version_used IS NULL
            AND order_id IS NULL
        )
        """
    )
    op.execute("CREATE POLICY jobs_worker_queue_select_rls ON public.processing_jobs FOR SELECT TO ordura_worker_queue USING (true)")
    op.execute(
        """
        CREATE POLICY jobs_worker_queue_lifecycle_update_rls ON public.processing_jobs
        FOR UPDATE TO ordura_worker_queue
        USING (
            (state = 'QUEUED' AND run_at <= pg_catalog.clock_timestamp())
            OR (state = 'RUNNING')
            OR (state = 'WAITING_FOR_ORDER' AND (release_count = 0 OR expires_at < pg_catalog.clock_timestamp()))
        )
        WITH CHECK (
            state IN ('RUNNING', 'QUEUED', 'NEEDS_REVIEW')
            AND terminal_at IS NULL
        )
        """
    )
    op.execute(
        f"CREATE POLICY jobs_worker_parse_select_rls ON public.processing_jobs FOR SELECT TO ordura_worker_parse "
        f"USING (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"""
        CREATE POLICY jobs_worker_parse_insert_rls ON public.processing_jobs FOR INSERT TO ordura_worker_parse
        WITH CHECK (
            tenant_id = {TENANT_CTX}
            AND job_type = 'APPLY_EVENT'
            AND state = 'QUEUED'
            AND attempt_no = 0
            AND failed_attempts = 0
            AND replay_generation = 0
            AND release_count = 0
            AND reason_code IS NULL
            AND terminal_at IS NULL
        )
        """
    )
    op.execute(
        f"""
        CREATE POLICY jobs_worker_parse_update_rls ON public.processing_jobs FOR UPDATE TO ordura_worker_parse
        USING (
            tenant_id = {TENANT_CTX}
            AND job_type = 'PARSE_RAW'
            AND state = 'RUNNING'
            AND lease_expires_at > pg_catalog.clock_timestamp()
        )
        WITH CHECK (
            tenant_id = {TENANT_CTX}
            AND job_type = 'PARSE_RAW'
            AND state IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW')
        )
        """
    )
    op.execute(
        f"CREATE POLICY jobs_worker_apply_select_rls ON public.processing_jobs FOR SELECT TO ordura_worker_apply "
        f"USING (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"""
        CREATE POLICY jobs_worker_apply_update_rls ON public.processing_jobs FOR UPDATE TO ordura_worker_apply
        USING (
            tenant_id = {TENANT_CTX}
            AND job_type = 'APPLY_EVENT'
            AND state = 'RUNNING'
            AND lease_expires_at > pg_catalog.clock_timestamp()
        )
        WITH CHECK (
            tenant_id = {TENANT_CTX}
            AND job_type = 'APPLY_EVENT'
            AND state IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'WAITING_FOR_ORDER')
        )
        """
    )

    # job_attempt_history (including AS RESTRICTIVE FOR UPDATE guard)
    op.execute(
        """
        CREATE POLICY jah_open_only_restrictive_rls ON public.job_attempt_history
        AS RESTRICTIVE FOR UPDATE
        TO ordura_worker_queue, ordura_worker_parse, ordura_worker_apply
        USING (outcome IS NULL AND finished_at IS NULL)
        WITH CHECK (outcome IS NOT NULL AND finished_at IS NOT NULL)
        """
    )
    op.execute(
        f"CREATE POLICY jah_app_select_rls ON public.job_attempt_history FOR SELECT TO ordura_app "
        f"USING ({IS_SUPER_ADMIN} OR tenant_id = {TENANT_CTX})"
    )
    op.execute("CREATE POLICY jah_worker_queue_select_rls ON public.job_attempt_history FOR SELECT TO ordura_worker_queue USING (true)")
    op.execute(
        """
        CREATE POLICY jah_worker_queue_tc_insert_rls ON public.job_attempt_history FOR INSERT TO ordura_worker_queue
        WITH CHECK (outcome IS NULL AND finished_at IS NULL AND error_code IS NULL AND mapping_version_used IS NULL)
        """
    )
    op.execute(
        """
        CREATE POLICY jah_worker_queue_close_update_rls ON public.job_attempt_history FOR UPDATE TO ordura_worker_queue
        USING (outcome IS NULL)
        WITH CHECK (outcome IN ('TRANSIENT_ERROR', 'LEASE_LOST', 'LEASE_EXPIRED') AND finished_at IS NOT NULL)
        """
    )
    op.execute(
        f"CREATE POLICY jah_worker_parse_select_rls ON public.job_attempt_history FOR SELECT TO ordura_worker_parse "
        f"USING (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"""
        CREATE POLICY jah_worker_parse_close_update_rls ON public.job_attempt_history FOR UPDATE TO ordura_worker_parse
        USING (tenant_id = {TENANT_CTX} AND outcome IS NULL)
        WITH CHECK (tenant_id = {TENANT_CTX} AND outcome IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'LEASE_LOST') AND finished_at IS NOT NULL)
        """
    )
    op.execute(
        f"CREATE POLICY jah_worker_apply_select_rls ON public.job_attempt_history FOR SELECT TO ordura_worker_apply "
        f"USING (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"""
        CREATE POLICY jah_worker_apply_close_update_rls ON public.job_attempt_history FOR UPDATE TO ordura_worker_apply
        USING (tenant_id = {TENANT_CTX} AND outcome IS NULL)
        WITH CHECK (tenant_id = {TENANT_CTX} AND outcome IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'WAITING', 'LEASE_LOST') AND finished_at IS NOT NULL)
        """
    )

    # Order Core RLS (ordura_app SELECT, ordura_definer_order_core strict single-tenant, ordura_definer_releaser 4-key)
    op.execute(
        f"CREATE POLICY orders_app_select_rls ON public.orders FOR SELECT TO ordura_app "
        f"USING ({IS_SUPER_ADMIN} OR tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY orders_definer_order_core_rls ON public.orders FOR ALL TO ordura_definer_order_core "
        f"USING (tenant_id = {TENANT_CTX}) WITH CHECK (tenant_id = {TENANT_CTX})"
    )
    op.execute("CREATE POLICY orders_definer_releaser_keys_rls ON public.orders FOR SELECT TO ordura_definer_releaser USING (true)")

    op.execute(
        f"CREATE POLICY order_items_app_select_rls ON public.order_items FOR SELECT TO ordura_app "
        f"USING ({IS_SUPER_ADMIN} OR tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY order_items_definer_order_core_rls ON public.order_items FOR ALL TO ordura_definer_order_core "
        f"USING (tenant_id = {TENANT_CTX}) WITH CHECK (tenant_id = {TENANT_CTX})"
    )

    op.execute(
        f"CREATE POLICY osh_app_select_rls ON public.order_status_history FOR SELECT TO ordura_app "
        f"USING ({IS_SUPER_ADMIN} OR tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY osh_definer_order_core_rls ON public.order_status_history FOR ALL TO ordura_definer_order_core "
        f"USING (tenant_id = {TENANT_CTX}) WITH CHECK (tenant_id = {TENANT_CTX})"
    )

    # =========================================================================
    # 9. In-Transaction Self-Assertion before COMMIT (F-05, Schema CREATE)
    # =========================================================================
    op.execute(
        """
        DO $$
        DECLARE
            v_pub_exec_count INTEGER;
            v_non_owner_create_count INTEGER;
            v_backfill_policy_count INTEGER;
        BEGIN
            SELECT COUNT(*)
            INTO v_pub_exec_count
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))
            ) a
            WHERE n.nspname = 'public'
              AND a.grantee = 0
              AND a.privilege_type = 'EXECUTE';

            IF v_pub_exec_count > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 002 ASSERT: Found % PUBLIC EXECUTE grant(s) on public functions.', v_pub_exec_count;
            END IF;

            SELECT COUNT(*)
            INTO v_non_owner_create_count
            FROM pg_catalog.pg_namespace n
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(n.nspacl, pg_catalog.acldefault('n', n.nspowner))
            ) a
            WHERE n.nspname = 'public'
              AND a.privilege_type = 'CREATE'
              AND a.grantee <> n.nspowner;

            IF v_non_owner_create_count > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 002 ASSERT: Found % non-owner CREATE grant(s) on schema public.', v_non_owner_create_count;
            END IF;

            SELECT COUNT(*)
            INTO v_backfill_policy_count
            FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND (
                  COALESCE(qual, '') LIKE '%migration_backfill_active%'
                  OR COALESCE(with_check, '') LIKE '%migration_backfill_active%'
              );

            IF v_backfill_policy_count > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 002 ASSERT: Found % dangling migration_backfill_active policies.', v_backfill_policy_count;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    """
    Reverts Migration 002 precisely back to post-Bootstrap / pre-002 state `S1`
    (`Plan v1.4 §4.4 ب`, `F-04`, `F-07`).

    WARNING: Dropping the 10 new MVP tables intentionally deletes any data inside them.
    Explicitly retains the 2 declared security hardenings in ACL/`search_path` ONLY:
    (1) `pg_default_acl` revocations for `ordura_migrator` / `ordura_definer_*`, and
    (2) `prevent_audit_log_mutation()` fixed `search_path` + no `PUBLIC EXECUTE` (while
        preserving its exact `S1` owner `ordura_migrator`).
    """
    # 0. Pre-Flight Fail-Closed Role & Schema Ownership Guard (F-09)
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 002 DOWNGRADE GUARD (F-09): Downgrade must run as ordura_migrator, got %', current_user;
            END IF;

            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';

            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 002 DOWNGRADE GUARD (F-09): Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;
        END $$;
        """
    )

    # 1. Drop the 4 SECURITY DEFINER functions as their respective owners
    op.execute("SET LOCAL ROLE ordura_definer_order_core")
    op.execute("DROP FUNCTION IF EXISTS public.fn_t2_get_order_control_envelope(uuid, uuid, uuid, text)")
    op.execute(
        "DROP FUNCTION IF EXISTS public.fn_t2_insert_new_order("
        "uuid, uuid, uuid, uuid, text, timestamptz, text, text, timestamptz, timestamptz, "
        "text, numeric, char, boolean, jsonb, text, text, text, integer, uuid, uuid, "
        "bigint, timestamptz, numeric, numeric, numeric, numeric, timestamptz, text, jsonb)"
    )
    op.execute(
        "DROP FUNCTION IF EXISTS public.fn_t2_record_status_event("
        "uuid, uuid, text, text, text, integer, text, text, text, timestamptz, timestamptz, "
        "boolean, text, text, uuid, uuid, boolean, timestamptz, text)"
    )
    op.execute("RESET ROLE")

    op.execute("SET LOCAL ROLE ordura_definer_releaser")
    op.execute("DROP FUNCTION IF EXISTS public.fn_filter_existing_order_keys(jsonb)")
    op.execute("RESET ROLE")

    # 2. Revert branch_partner_mappings expansions & drop migration_bpm_integration_overrides
    op.execute("DROP TABLE IF EXISTS public.migration_bpm_integration_overrides")
    op.execute("ALTER TABLE public.branch_partner_mappings DROP CONSTRAINT IF EXISTS uq_bpm_id_tenant_partner")
    op.execute("ALTER TABLE public.branch_partner_mappings DROP CONSTRAINT IF EXISTS fk_bpm_integration")
    op.execute("ALTER TABLE public.branch_partner_mappings DROP COLUMN IF EXISTS integration_id")
    op.execute("DROP TRIGGER IF EXISTS trg_touch_updated_at ON public.branch_partner_mappings")

    # 3. Drop the 10 new MVP tables in strict reverse dependency order
    op.drop_table("order_status_history")
    op.drop_table("order_items")
    op.drop_table("orders")
    op.drop_table("job_attempt_history")
    op.drop_table("processing_jobs")
    op.drop_table("raw_events")
    op.drop_table("source_configs")
    op.drop_table("source_status_mapping_entries")
    op.drop_table("source_status_mapping_versions")
    op.drop_table("integrations")

    # 4. Revert Phase 1 table hardenings back to S1
    op.execute("ALTER TABLE public.partner_api_credentials NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.partner_api_credentials DISABLE ROW LEVEL SECURITY")

    op.execute("DROP TRIGGER IF EXISTS trg_prevent_immutable_truncate ON public.security_audit_logs")
    op.execute("DROP POLICY IF EXISTS audit_logs_insert_policy ON public.security_audit_logs")
    op.execute(
        """
        CREATE POLICY audit_logs_insert_policy ON public.security_audit_logs
        FOR INSERT
        TO ordura_app
        WITH CHECK (true)
        """
    )

    op.execute("DROP TRIGGER IF EXISTS trg_touch_updated_at ON public.delivery_partners")
    op.execute("DROP POLICY IF EXISTS dp_worker_apply_select_rls ON public.delivery_partners")
    op.execute("DROP POLICY IF EXISTS dp_worker_parse_select_rls ON public.delivery_partners")
    op.execute("DROP POLICY IF EXISTS dp_app_admin_update_rls ON public.delivery_partners")
    op.execute("DROP POLICY IF EXISTS dp_app_admin_insert_rls ON public.delivery_partners")
    op.execute("DROP POLICY IF EXISTS dp_app_select_rls ON public.delivery_partners")
    op.execute("ALTER TABLE public.delivery_partners NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.delivery_partners DISABLE ROW LEVEL SECURITY")

    op.execute("DROP POLICY IF EXISTS branches_worker_apply_select_rls ON public.branches")
    op.execute("DROP TRIGGER IF EXISTS trg_users_tenant_immutable_guard ON public.users")
    op.execute("DROP TRIGGER IF EXISTS trg_touch_updated_at ON public.users")
    op.execute("DROP TRIGGER IF EXISTS trg_touch_updated_at ON public.branches")
    op.execute("DROP TRIGGER IF EXISTS trg_touch_updated_at ON public.tenants")

    # 5. Drop the 11 trigger functions created by 002 (keep prevent_audit_log_mutation())
    for trg_fn in (
        "trg_fn_append_only_immutable",
        "trg_fn_prevent_immutable_truncate",
        "trg_fn_integrations_immutable_cols_guard",
        "trg_fn_users_tenant_immutable_guard",
        "trg_fn_raw_events_payload_guard",
        "trg_fn_jobs_immutable_cols_guard",
        "trg_fn_jobs_state_transition_guard",
        "trg_fn_job_attempts_write_once_guard",
        "trg_fn_orders_immutable_cols_guard",
        "trg_fn_osh_actor_tenant_guard",
        "trg_fn_touch_updated_at",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS public.{trg_fn}()")

    # 6. Restore exact S1 table grants on the 8 Phase 1 domain tables (keep alembic_version NONE)
    op.execute(f"REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM PUBLIC, {NON_OWNER_ROLES_CSV}")
    op.execute(f"REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC, {NON_OWNER_ROLES_CSV}")
    for p1_tbl in (
        "tenants",
        "branches",
        "users",
        "user_branch_assignments",
        "delivery_partners",
        "partner_api_credentials",
        "branch_partner_mappings",
        "security_audit_logs",
    ):
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{p1_tbl} TO ordura_app")
