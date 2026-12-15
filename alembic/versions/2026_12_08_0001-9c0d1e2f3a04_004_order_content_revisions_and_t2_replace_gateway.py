"""004_order_content_revisions_and_t2_replace_gateway

Revision ID: 9c0d1e2f3a04
Revises: 8b9c0d1e2f03
Create Date: 2026-12-08 00:01:00.000000

ORDURA Phase 2 (Slice 1) — Forward Migration 004 (`UD-P2-01` & `UD-P2-05 Approved Option A`):
- Pre-flight fail-closed guard verifying `ordura_migrator`, `public` schema owner,
  zero `CREATE ON DATABASE`, and hardened `ordura_definer_order_core` / `ordura_worker_apply`.
- Creates Append-Only canonical revision archive tables matching `Ingestion Pipeline §13.4`,
  `Canonical Order Model v1.1 §3-4`, and `ERD v0.1.6-draft Tables 23 & 24`:
  1. `public.order_content_revisions` (17 cols — NO `source_extras`, NO `notes`, `NUMERIC(14,3)`).
  2. `public.order_content_revision_items` (12 cols — preserves `item_description`, NO `notes`,
     `quantity INTEGER`, `NUMERIC(14,3)`).
- Enforces gapless revision numbering (`I10`) via `trg_ocr_enforce_gapless_sequence` under `L2`
  and protects both tables with `trg_append_only_immutable` + `trg_prevent_immutable_truncate`.
- Creates `ix_raw_events_source_id` and `trg_source_configs_timezone_immutable_guard`
  (`BEFORE INSERT OR UPDATE ON public.source_configs`, `SECURITY INVOKER`, null-safe
  `pg_catalog.current_setting('ordura.is_platform_admin', true) IS DISTINCT FROM 'true'`,
  `delivery_partners FOR UPDATE` serialization, `source_id` immutability — `UD-P2-05 Option A`).
- Surgically aligns `ck_osh_source_raw_mapping` on `public.order_status_history` to permit
  initial `NEW` rows (`previous_status IS NULL AND status = 'NEW' AND applied = true AND
  transition_kind = 'NORMAL'`) with `source_status_raw IS NULL AND mapping_version IS NULL`
  (`Canonical Order Model v1.1 §1 & §6`).
- Enables `ENABLE + FORCE RLS` and least-privilege grants (`T45` intact: `GRANT = NONE` for
  all worker roles across all 5 Order Core tables; grants `DELETE ON public.order_items`
  strictly to `ordura_definer_order_core`).
- Atomically assigns migration-time ownership (`ordura_definer_order_core`) and creates/updates
  `SECURITY DEFINER` T2 gateway functions (`SET search_path = pg_catalog, public, pg_temp`,
  ZERO `PUBLIC EXECUTE`, `EXECUTE` strictly to `ordura_worker_apply`, ZERO `SET ROLE` inside
  runtime function bodies):
  1. `public.fn_t2_get_order_control_envelope(uuid, uuid, uuid, text)` (14 non-commercial cols)
  2. `public.fn_t2_bump_order_freshness(...)` (null-safe `IDM-3`, zero `<`/`>` vs `NULL`)
  3. `public.fn_t2_archive_and_replace_order_content(...)` (null-safe `IDM-3`, `I10`, in-DB
     canonical archiving without `source_extras` and without exposing commercial cols to worker).
- Implements the approved 8-step Fail-Closed `downgrade()` (`004 -> 003`) under `ordura_migrator`
  with `FORCE RLS` intact (rejects populated revision tables or incompatible initial `osh` rows
  with full transaction `ROLLBACK` and zero lingering temporary policies).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "9c0d1e2f3a04"
down_revision: Union[str, None] = "8b9c0d1e2f03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_CTX = "NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid"

NON_OWNER_ROLES_CSV = (
    "ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply, "
    "ordura_definer_order_core, ordura_definer_releaser"
)
NON_ORDER_CORE_DEFINER_ROLES_CSV = (
    "ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply, "
    "ordura_definer_releaser"
)

BUMP_FRESHNESS_SIGNATURE = (
    "uuid, uuid, char, bigint, timestamptz, bigint, timestamptz"
)

ARCHIVE_REPLACE_SIGNATURE = (
    "uuid, uuid, uuid, timestamptz, text, char, bigint, timestamptz, integer, "
    "numeric, char, boolean, jsonb, uuid, uuid, "
    "bigint, timestamptz, numeric, numeric, numeric, numeric, jsonb"
)


def upgrade() -> None:
    # =========================================================================
    # 0. Pre-Flight Fail-Closed Guard (Role, Schema Ownership & Definer Setup)
    # =========================================================================
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
            v_bad_roles INTEGER;
            v_has_definer_membership BOOLEAN;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 004 GUARD: Migration must run as ordura_migrator, got %', current_user;
            END IF;

            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';

            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 004 GUARD: Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;

            IF pg_catalog.has_database_privilege('ordura_migrator', current_database(), 'CREATE') THEN
                RAISE EXCEPTION 'FAIL-CLOSED 004 GUARD: ordura_migrator must NOT retain CREATE ON DATABASE.';
            END IF;

            SELECT COUNT(*)
            INTO v_bad_roles
            FROM pg_catalog.pg_roles
            WHERE rolname IN ('ordura_migrator', 'ordura_definer_order_core', 'ordura_worker_apply')
              AND (
                  rolsuper = true
                  OR rolbypassrls = true
                  OR rolinherit = true
                  OR (rolname = 'ordura_definer_order_core' AND rolcanlogin = true)
                  OR (rolname <> 'ordura_definer_order_core' AND rolcanlogin = false)
              );

            IF v_bad_roles > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 004 GUARD: Invalid role security attributes detected (%).', v_bad_roles;
            END IF;

            SELECT EXISTS (
                SELECT 1
                FROM pg_catalog.pg_auth_members am
                JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
                JOIN pg_catalog.pg_roles m ON m.oid = am.member
                WHERE m.rolname = 'ordura_migrator'
                  AND r.rolname = 'ordura_definer_order_core'
                  AND am.inherit_option = false
                  AND am.set_option = true
                  AND am.admin_option = false
            )
            INTO v_has_definer_membership;

            IF NOT v_has_definer_membership THEN
                RAISE EXCEPTION 'FAIL-CLOSED 004 GUARD: Missing required migrator -> ordura_definer_order_core (SET TRUE, INHERIT FALSE) membership.';
            END IF;
        END $$;
        """
    )

    # =========================================================================
    # 1. Create Append-Only Order Content Revision Tables (`Pipeline §13.4`, `ERD §5.3`)
    # =========================================================================

    # 1.1 order_content_revisions (17 columns — NO source_extras, NO notes)
    op.create_table(
        "order_content_revisions",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("total_amount", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("subtotal_amount", sa.Numeric(precision=14, scale=3), nullable=True),
        sa.Column("discount_total", sa.Numeric(precision=14, scale=3), nullable=True),
        sa.Column("delivery_fee", sa.Numeric(precision=14, scale=3), nullable=True),
        sa.Column("tax_total", sa.Numeric(precision=14, scale=3), nullable=True),
        sa.Column("content_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("content_hash_version", sa.SmallInteger(), nullable=False),
        sa.Column("source_version", sa.BigInteger(), nullable=True),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("raw_event_id", sa.UUID(), nullable=True),
        sa.Column("job_id", sa.UUID(), nullable=True),
        sa.Column("replaced_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["orders.tenant_id", "orders.id"],
            name="fk_ocr_order",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_ocr_tenant_id"),
        sa.UniqueConstraint("order_id", "revision_no", name="uq_ocr_order_revision_no"),
        sa.CheckConstraint("revision_no >= 1", name="ck_ocr_revision_no_pos"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_ocr_currency_iso"),
        sa.CheckConstraint(
            "total_amount >= 0 "
            "AND (subtotal_amount IS NULL OR subtotal_amount >= 0) "
            "AND (discount_total IS NULL OR discount_total >= 0) "
            "AND (delivery_fee IS NULL OR delivery_fee >= 0) "
            "AND (tax_total IS NULL OR tax_total >= 0)",
            name="ck_ocr_amounts_nonneg",
        ),
        sa.CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="ck_ocr_content_hash_hex"),
        sa.CheckConstraint("content_hash_version >= 1", name="ck_ocr_hash_version_pos"),
        sa.CheckConstraint(
            "num_nonnulls(source_version, source_updated_at) <= 1",
            name="ck_ocr_freshness_exclusive",
        ),
        sa.CheckConstraint(
            "source_version IS NULL OR source_version >= 1",
            name="ck_ocr_source_version_pos",
        ),
    )
    op.create_index(
        "ix_order_content_revisions_tenant_id",
        "order_content_revisions",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "idx_ocr_tenant_order_rev",
        "order_content_revisions",
        ["tenant_id", "order_id", sa.literal_column("revision_no ASC")],
        unique=False,
    )

    # 1.2 order_content_revision_items (12 columns — preserves item_description, NO notes, quantity INT)
    op.create_table(
        "order_content_revision_items",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("revision_id", sa.UUID(), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["tenant_id", "revision_id"],
            ["order_content_revisions.tenant_id", "order_content_revisions.id"],
            name="fk_ocri_revision",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("revision_id", "line_no", name="uq_ocri_revision_line"),
        sa.CheckConstraint("line_no >= 1", name="ck_ocri_line_no_pos"),
        sa.CheckConstraint("btrim(item_name) <> ''", name="ck_ocri_name_nonempty"),
        sa.CheckConstraint(
            "external_item_id IS NULL OR btrim(external_item_id) <> ''",
            name="ck_ocri_ext_id_nonempty",
        ),
        sa.CheckConstraint("quantity > 0", name="ck_ocri_quantity_pos"),
        sa.CheckConstraint(
            "unit_price >= 0 AND line_total >= 0",
            name="ck_ocri_prices_nonneg",
        ),
        sa.CheckConstraint(
            "options IS NULL OR jsonb_typeof(options) = 'array'",
            name="ck_ocri_options_array",
        ),
    )
    op.create_index(
        "ix_order_content_revision_items_tenant_id",
        "order_content_revision_items",
        ["tenant_id"],
        unique=False,
    )

    # =========================================================================
    # 2. Triggers: Gapless Sequence (I10), Append-Only & Source Timezone Guard (UD-P2-05)
    # =========================================================================

    # 2.1 Gapless revision_no enforcement under parent orders FOR UPDATE (I10)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.trg_fn_ocr_enforce_gapless_sequence()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            v_expected_rev INTEGER;
        BEGIN
            PERFORM 1
            FROM public.orders o
            WHERE o.tenant_id = NEW.tenant_id
              AND o.id = NEW.order_id
            FOR UPDATE;

            IF NOT FOUND THEN
                RAISE EXCEPTION 'I10: Parent order (tenant_id=%, order_id=%) not found for revision insert.',
                    NEW.tenant_id, NEW.order_id;
            END IF;

            SELECT COALESCE(MAX(r.revision_no), 0) + 1
            INTO v_expected_rev
            FROM public.order_content_revisions r
            WHERE r.tenant_id = NEW.tenant_id
              AND r.order_id = NEW.order_id;

            IF NEW.revision_no IS DISTINCT FROM v_expected_rev THEN
                RAISE EXCEPTION 'I10: Gapless revision_no violation for order % (expected %, got %).',
                    NEW.order_id, v_expected_rev, NEW.revision_no;
            END IF;

            RETURN NEW;
        END;
        $$
        """
    )

    op.execute(
        "CREATE TRIGGER trg_ocr_enforce_gapless_sequence "
        "BEFORE INSERT ON public.order_content_revisions "
        "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_ocr_enforce_gapless_sequence()"
    )

    for rev_tbl in ("order_content_revisions", "order_content_revision_items"):
        op.execute(
            f"CREATE TRIGGER trg_append_only_immutable BEFORE UPDATE OR DELETE ON public.{rev_tbl} "
            "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_append_only_immutable()"
        )
        op.execute(
            f"CREATE TRIGGER trg_prevent_immutable_truncate BEFORE TRUNCATE ON public.{rev_tbl} "
            "FOR EACH STATEMENT EXECUTE FUNCTION public.trg_fn_prevent_immutable_truncate()"
        )

    # 2.2 Helper index on raw_events(source_id) & UD-P2-05 Timezone Immutability Guard (INSERT + UPDATE)
    op.execute("CREATE INDEX ix_raw_events_source_id ON public.raw_events (source_id)")

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.trg_fn_source_configs_timezone_immutable_guard()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF pg_catalog.current_setting('ordura.is_platform_admin', true)
                   IS DISTINCT FROM 'true' THEN
                    RAISE EXCEPTION 'Platform admin context required';
                END IF;

                PERFORM 1
                FROM public.delivery_partners dp
                WHERE dp.id = NEW.source_id
                FOR UPDATE;

                IF NOT FOUND THEN
                    RAISE EXCEPTION 'UD-P2-05: Delivery partner source_id % not found.', NEW.source_id;
                END IF;

                IF EXISTS (
                    SELECT 1
                    FROM public.raw_events re
                    WHERE re.source_id = NEW.source_id
                ) THEN
                    RAISE EXCEPTION 'UD-P2-05: Cannot insert source_configs for source_id % after raw_events already exist.',
                        NEW.source_id;
                END IF;

                RETURN NEW;
            END IF;

            -- TG_OP = 'UPDATE'
            IF NEW.source_id IS DISTINCT FROM OLD.source_id THEN
                RAISE EXCEPTION 'UD-P2-05: source_configs.source_id is immutable and cannot be changed.';
            END IF;

            IF NEW.declared_timezone IS DISTINCT FROM OLD.declared_timezone THEN
                IF pg_catalog.current_setting('ordura.is_platform_admin', true)
                   IS DISTINCT FROM 'true' THEN
                    RAISE EXCEPTION 'Platform admin context required';
                END IF;

                PERFORM 1
                FROM public.delivery_partners dp
                WHERE dp.id = OLD.source_id
                FOR UPDATE;

                IF NOT FOUND THEN
                    RAISE EXCEPTION 'UD-P2-05: Delivery partner source_id % not found.', OLD.source_id;
                END IF;

                IF EXISTS (
                    SELECT 1
                    FROM public.raw_events re
                    WHERE re.source_id = OLD.source_id
                ) THEN
                    RAISE EXCEPTION 'UD-P2-05: source_configs.declared_timezone is immutable for source_id % once any raw_event exists.',
                        OLD.source_id;
                END IF;
            END IF;

            RETURN NEW;
        END;
        $$
        """
    )

    op.execute(
        "CREATE TRIGGER trg_source_configs_timezone_immutable_guard "
        "BEFORE INSERT OR UPDATE ON public.source_configs "
        "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_source_configs_timezone_immutable_guard()"
    )

    # Explicitly revoke PUBLIC and non-owner EXECUTE on both new trigger functions
    op.execute(
        f"REVOKE ALL ON FUNCTION public.trg_fn_ocr_enforce_gapless_sequence() FROM PUBLIC, {NON_OWNER_ROLES_CSV}"
    )
    op.execute(
        f"REVOKE ALL ON FUNCTION public.trg_fn_source_configs_timezone_immutable_guard() FROM PUBLIC, {NON_OWNER_ROLES_CSV}"
    )

    # =========================================================================
    # 3. Surgical Alignment of ck_osh_source_raw_mapping (`v1.1 §1 & §6`)
    # =========================================================================
    op.execute(
        "ALTER TABLE public.order_status_history DROP CONSTRAINT ck_osh_source_raw_mapping"
    )
    op.execute(
        """
        ALTER TABLE public.order_status_history
        ADD CONSTRAINT ck_osh_source_raw_mapping CHECK (
            (
                origin = 'SOURCE'
                AND (
                    (source_status_raw IS NOT NULL AND btrim(source_status_raw) <> '' AND mapping_version IS NOT NULL AND mapping_version >= 1)
                    OR (source_status_raw IS NULL AND mapping_version IS NULL AND previous_status IS NULL AND status = 'NEW' AND applied = true AND transition_kind = 'NORMAL')
                )
            )
            OR (origin = 'STAFF' AND source_status_raw IS NULL AND mapping_version IS NULL)
        )
        """
    )

    # =========================================================================
    # 4. Least-Privilege Grants & ENABLE + FORCE RLS (`T45` Intact Across All 5 Order Core Tables)
    # =========================================================================
    op.execute(
        f"REVOKE ALL PRIVILEGES ON TABLE public.order_content_revisions, public.order_content_revision_items "
        f"FROM PUBLIC, {NON_OWNER_ROLES_CSV}"
    )
    op.execute(
        "GRANT SELECT ON public.order_content_revisions, public.order_content_revision_items TO ordura_app"
    )
    op.execute(
        "GRANT SELECT, INSERT ON public.order_content_revisions, public.order_content_revision_items "
        "TO ordura_definer_order_core"
    )
    # Narrow replacement privilege strictly to the Order Core definer owner (ZERO worker grants)
    op.execute("GRANT DELETE ON public.order_items TO ordura_definer_order_core")

    for rev_tbl in ("order_content_revisions", "order_content_revision_items"):
        op.execute(f"ALTER TABLE public.{rev_tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{rev_tbl} FORCE ROW LEVEL SECURITY")

    op.execute(
        f"CREATE POLICY ocr_app_select_rls ON public.order_content_revisions "
        f"FOR SELECT TO ordura_app USING (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY ocr_definer_order_core_rls ON public.order_content_revisions "
        f"FOR ALL TO ordura_definer_order_core "
        f"USING (tenant_id = {TENANT_CTX}) WITH CHECK (tenant_id = {TENANT_CTX})"
    )

    op.execute(
        f"CREATE POLICY ocri_app_select_rls ON public.order_content_revision_items "
        f"FOR SELECT TO ordura_app USING (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY ocri_definer_order_core_rls ON public.order_content_revision_items "
        f"FOR ALL TO ordura_definer_order_core "
        f"USING (tenant_id = {TENANT_CTX}) WITH CHECK (tenant_id = {TENANT_CTX})"
    )

    # =========================================================================
    # 5. Atomic Migration-Time Ownership Protocol for SECURITY DEFINER Gateway Functions
    #    (Owner: ordura_definer_order_core; EXECUTE strictly to ordura_worker_apply;
    #     ZERO SET ROLE / SET LOCAL ROLE inside any runtime function body)
    # =========================================================================
    op.execute("GRANT CREATE ON SCHEMA public TO ordura_definer_order_core")
    op.execute("SET LOCAL ROLE ordura_definer_order_core")

    # 5.1 Updated fn_t2_get_order_control_envelope (14 non-commercial control columns; T45 intact)
    op.execute("DROP FUNCTION public.fn_t2_get_order_control_envelope(uuid, uuid, uuid, text)")
    op.execute(
        """
        CREATE FUNCTION public.fn_t2_get_order_control_envelope(
            p_tenant_id UUID,
            p_source_id UUID,
            p_integration_id UUID,
            p_external_order_id TEXT
        )
        RETURNS TABLE (
            order_id UUID,
            branch_id UUID,
            placed_at TIMESTAMPTZ,
            currency CHAR(3),
            status VARCHAR(32),
            status_event_time TIMESTAMPTZ,
            status_received_at TIMESTAMPTZ,
            status_origin VARCHAR(16),
            status_conflict BOOLEAN,
            content_hash CHAR(64),
            has_quality_warning BOOLEAN,
            source_version BIGINT,
            source_updated_at TIMESTAMPTZ,
            current_revision_count INTEGER
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            v_ctx UUID;
            v_rec RECORD;
            v_rev_count INTEGER;
        BEGIN
            v_ctx := NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid;
            IF v_ctx IS NULL OR v_ctx <> p_tenant_id THEN
                RAISE EXCEPTION 'Unauthorized tenant context for fn_t2_get_order_control_envelope';
            END IF;

            SELECT
                o.id,
                o.branch_id,
                o.placed_at,
                o.currency,
                o.status,
                o.status_event_time,
                o.status_received_at,
                o.status_origin,
                o.status_conflict,
                o.content_hash,
                o.has_quality_warning,
                o.source_version,
                o.source_updated_at
            INTO v_rec
            FROM public.orders o
            WHERE o.tenant_id = p_tenant_id
              AND o.source_id = p_source_id
              AND o.integration_id = p_integration_id
              AND o.external_order_id = p_external_order_id
            FOR UPDATE;

            IF NOT FOUND THEN
                RETURN;
            END IF;

            -- Read revision count strictly AFTER acquiring L2 FOR UPDATE lock on parent order
            SELECT COALESCE(MAX(r.revision_no), 0)::integer
            INTO v_rev_count
            FROM public.order_content_revisions r
            WHERE r.tenant_id = p_tenant_id
              AND r.order_id = v_rec.id;

            RETURN QUERY
            SELECT
                v_rec.id,
                v_rec.branch_id,
                v_rec.placed_at,
                v_rec.currency,
                v_rec.status,
                v_rec.status_event_time,
                v_rec.status_received_at,
                v_rec.status_origin,
                v_rec.status_conflict,
                v_rec.content_hash,
                v_rec.has_quality_warning,
                v_rec.source_version,
                v_rec.source_updated_at,
                v_rev_count;
        END;
        $$
        """
    )

    # 5.2 New fn_t2_bump_order_freshness (Safe Bump on matching content_hash; zero NULL comparison)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.fn_t2_bump_order_freshness(
            p_tenant_id UUID,
            p_order_id UUID,
            p_expected_content_hash CHAR(64),
            p_expected_source_version BIGINT,
            p_expected_source_updated_at TIMESTAMPTZ,
            p_new_source_version BIGINT,
            p_new_source_updated_at TIMESTAMPTZ
        )
        RETURNS BOOLEAN
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            v_ctx UUID;
            v_order RECORD;
        BEGIN
            v_ctx := NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid;
            IF v_ctx IS NULL OR v_ctx <> p_tenant_id THEN
                RAISE EXCEPTION 'Unauthorized tenant context for fn_t2_bump_order_freshness';
            END IF;

            IF pg_catalog.num_nonnulls(p_new_source_version, p_new_source_updated_at) <> 1 THEN
                RAISE EXCEPTION 'fn_t2_bump_order_freshness requires exactly one non-null freshness token.';
            END IF;

            IF p_new_source_version IS NOT NULL AND p_new_source_version < 1 THEN
                RAISE EXCEPTION 'INVALID_FRESHNESS_TOKEN: source_version must be >= 1.';
            END IF;

            SELECT o.id, o.status, o.content_hash, o.source_version, o.source_updated_at
            INTO v_order
            FROM public.orders o
            WHERE o.tenant_id = p_tenant_id
              AND o.id = p_order_id
            FOR UPDATE;

            IF NOT FOUND THEN
                RETURN false;
            END IF;

            IF v_order.status IN ('DELIVERED', 'CANCELLED') THEN
                RETURN false;
            END IF;

            -- Null-safe optimistic check (IDM-3)
            IF v_order.content_hash IS DISTINCT FROM p_expected_content_hash
               OR v_order.source_version IS DISTINCT FROM p_expected_source_version
               OR v_order.source_updated_at IS DISTINCT FROM p_expected_source_updated_at THEN
                RETURN false;
            END IF;

            -- Monotonic check without any `<` or `>` comparison against NULL
            IF p_new_source_version IS NOT NULL THEN
                IF v_order.source_updated_at IS NOT NULL THEN
                    RAISE EXCEPTION 'FRESHNESS_MODE_MISMATCH: Cannot replace source_updated_at with source_version.';
                END IF;
                IF v_order.source_version IS NOT NULL AND p_new_source_version <= v_order.source_version THEN
                    RETURN false;
                END IF;
            ELSE
                IF v_order.source_version IS NOT NULL THEN
                    RAISE EXCEPTION 'FRESHNESS_MODE_MISMATCH: Cannot replace source_version with source_updated_at.';
                END IF;
                IF v_order.source_updated_at IS NOT NULL AND p_new_source_updated_at <= v_order.source_updated_at THEN
                    RETURN false;
                END IF;
            END IF;

            UPDATE public.orders
            SET source_version = p_new_source_version,
                source_updated_at = p_new_source_updated_at,
                updated_at = pg_catalog.clock_timestamp()
            WHERE tenant_id = p_tenant_id
              AND id = p_order_id;

            RETURN true;
        END;
        $$
        """
    )

    # SLICE5_RESPONSIBILITY (Gateway vs. T2 / Order Management boundary, Plan v1.7.0-draft):
    #   The gateway below is an ATOMIC ARCHIVE/REPLACE primitive only. Its checks are limited to
    #   Order Core data it may legally read: tenant ctx, immutable fields, final-order guard,
    #   stored-vs-incoming token type, IDM-3 null-safe expected-token match, gapless I10, and
    #   defense-in-depth monotonicity (reject older / equal incoming tokens, never `<`/`>` vs NULL).
    #   It does NOT, and CANNOT, verify source_configs.latest_snapshot_guaranteed,
    #   source_configs.freshness_mode or require_freshness_token: ordura_definer_order_core has no
    #   privilege on public.source_configs and none is added here. When stored token IS NULL, those
    #   rules (UNSAFE_SNAPSHOT_REPLACEMENT / FRESHNESS_MODE_MISMATCH / MISSING_FRESHNESS_TOKEN) belong
    #   to the Slice 5 decision tree (Steps 0-7) over the SourceConfigSnapshot, which MUST pass
    #   (including the TIME_ANOMALY check) BEFORE this gateway is ever invoked.
    # 5.3 New fn_t2_archive_and_replace_order_content (Atomic archive + replace, I10, IDM-3 null-safe, T45)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.fn_t2_archive_and_replace_order_content(
            p_tenant_id UUID,
            p_order_id UUID,
            p_expected_branch_id UUID,
            p_expected_placed_at TIMESTAMPTZ,
            p_expected_currency TEXT,
            p_expected_content_hash CHAR(64),
            p_expected_source_version BIGINT,
            p_expected_source_updated_at TIMESTAMPTZ,
            p_expected_revision_count INTEGER,
            p_total_amount NUMERIC,
            p_content_hash CHAR(64),
            p_has_quality_warning BOOLEAN,
            p_items JSONB,
            p_raw_event_id UUID,
            p_job_id UUID,
            p_new_source_version BIGINT DEFAULT NULL,
            p_new_source_updated_at TIMESTAMPTZ DEFAULT NULL,
            p_subtotal_amount NUMERIC DEFAULT NULL,
            p_discount_total NUMERIC DEFAULT NULL,
            p_delivery_fee NUMERIC DEFAULT NULL,
            p_tax_total NUMERIC DEFAULT NULL,
            p_source_extras JSONB DEFAULT NULL
        )
        RETURNS TABLE (
            replaced BOOLEAN,
            revision_no INTEGER
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            v_ctx UUID;
            v_order RECORD;
            v_current_rev_count INTEGER;
            v_next_rev_no INTEGER;
            v_revision_id UUID;
        BEGIN
            v_ctx := NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid;
            IF v_ctx IS NULL OR v_ctx <> p_tenant_id THEN
                RAISE EXCEPTION 'Unauthorized tenant context for fn_t2_archive_and_replace_order_content';
            END IF;

            IF p_items IS NULL OR pg_catalog.jsonb_typeof(p_items) <> 'array' OR pg_catalog.jsonb_array_length(p_items) < 1 THEN
                RAISE EXCEPTION 'fn_t2_archive_and_replace_order_content requires a non-empty JSON array of items.';
            END IF;

            -- UD-P2-07 Option A defense-in-depth: changed content replacement requires exactly one valid incoming freshness token
            IF p_new_source_version IS NULL AND p_new_source_updated_at IS NULL THEN
                RAISE EXCEPTION 'MISSING_FRESHNESS_TOKEN: fn_t2_archive_and_replace_order_content requires an incoming freshness token (UD-P2-07 Option A).';
            END IF;

            IF p_new_source_version IS NOT NULL AND p_new_source_updated_at IS NOT NULL THEN
                RAISE EXCEPTION 'INVALID_FRESHNESS_TOKEN: Cannot supply both source_version and source_updated_at.';
            END IF;

            IF p_new_source_version IS NOT NULL AND p_new_source_version < 1 THEN
                RAISE EXCEPTION 'INVALID_FRESHNESS_TOKEN: source_version must be >= 1.';
            END IF;

            -- Acquire L2 FOR UPDATE lock on parent order
            SELECT
                o.id,
                o.branch_id,
                o.placed_at,
                o.currency,
                o.status,
                o.total_amount,
                o.subtotal_amount,
                o.discount_total,
                o.delivery_fee,
                o.tax_total,
                o.content_hash,
                o.content_hash_version,
                o.source_version,
                o.source_updated_at
            INTO v_order
            FROM public.orders o
            WHERE o.tenant_id = p_tenant_id
              AND o.id = p_order_id
            FOR UPDATE;

            IF NOT FOUND THEN
                RETURN QUERY SELECT false, NULL::integer;
                RETURN;
            END IF;

            -- Immutable identity verification (IDM-7 / v1.1 §7 #2)
            IF v_order.branch_id IS DISTINCT FROM p_expected_branch_id
               OR v_order.placed_at IS DISTINCT FROM p_expected_placed_at
               OR v_order.currency IS DISTINCT FROM p_expected_currency::char(3) THEN
                RAISE EXCEPTION 'IMMUTABLE_FIELD_CONFLICT: Immutable order fields (branch_id, placed_at, currency) cannot change.';
            END IF;

            -- Final order protection (v1.1 §7 #3)
            IF v_order.status IN ('DELIVERED', 'CANCELLED') THEN
                RAISE EXCEPTION 'FINAL_ORDER_MODIFIED: Cannot replace content on final order status %.', v_order.status;
            END IF;

            -- Freshness mode consistency guard (v1.1 §7 #5; never mix VERSION and UPDATED_AT)
            IF (v_order.source_version IS NOT NULL AND p_new_source_updated_at IS NOT NULL)
               OR (v_order.source_updated_at IS NOT NULL AND p_new_source_version IS NOT NULL) THEN
                RAISE EXCEPTION 'FRESHNESS_MODE_MISMATCH: Cannot switch freshness token type on existing order.';
            END IF;

            -- Optimistic IDM-3 verification using null-safe IS NOT DISTINCT FROM (supports Step 5B stored=NULL)
            -- Strictly separates caller's expected stored token from the incoming replacement token.
            IF NOT (
                v_order.content_hash = p_expected_content_hash
                AND v_order.source_version IS NOT DISTINCT FROM p_expected_source_version
                AND v_order.source_updated_at IS NOT DISTINCT FROM p_expected_source_updated_at
            ) THEN
                RETURN QUERY SELECT false, NULL::integer;
                RETURN;
            END IF;

            -- Monotonic Freshness Guard (v1.1 §7 #6, #8, #9, #10 + UD-P2-07 Option A defense-in-depth):
            -- Strictly zero `<` or `>` comparison against NULL (Step 5B stored=NULL passes without NULL compare);
            -- when a stored token exists, direct SECURITY DEFINER calls can NEVER overwrite with older (<) or equal (=) tokens.
            IF p_new_source_version IS NOT NULL THEN
                IF v_order.source_version IS NOT NULL THEN
                    IF p_new_source_version < v_order.source_version THEN
                        RAISE EXCEPTION 'STALE_UPDATE: Incoming source_version (%) is older than stored source_version (%).',
                            p_new_source_version, v_order.source_version;
                    END IF;
                    IF p_new_source_version = v_order.source_version THEN
                        RAISE EXCEPTION 'FRESHNESS_TIE_CONFLICT: Incoming source_version (%) equals stored source_version (%) for changed content.',
                            p_new_source_version, v_order.source_version;
                    END IF;
                END IF;
            ELSE
                IF v_order.source_updated_at IS NOT NULL THEN
                    IF p_new_source_updated_at < v_order.source_updated_at THEN
                        RAISE EXCEPTION 'STALE_UPDATE: Incoming source_updated_at (%) is older than stored source_updated_at (%).',
                            p_new_source_updated_at, v_order.source_updated_at;
                    END IF;
                    IF p_new_source_updated_at = v_order.source_updated_at THEN
                        RAISE EXCEPTION 'FRESHNESS_TIE_CONFLICT: Incoming source_updated_at (%) equals stored source_updated_at (%) for changed content.',
                            p_new_source_updated_at, v_order.source_updated_at;
                    END IF;
                END IF;
            END IF;

            -- Verify gapless revision baseline under L2 lock (I10)
            SELECT COALESCE(MAX(r.revision_no), 0)::integer
            INTO v_current_rev_count
            FROM public.order_content_revisions r
            WHERE r.tenant_id = p_tenant_id
              AND r.order_id = p_order_id;

            IF v_current_rev_count IS DISTINCT FROM p_expected_revision_count THEN
                RETURN QUERY SELECT false, NULL::integer;
                RETURN;
            END IF;

            v_next_rev_no := v_current_rev_count + 1;

            -- 1) Archive previous canonical order content (STRICTLY NO source_extras per Pipeline §13.4)
            INSERT INTO public.order_content_revisions (
                tenant_id, order_id, revision_no,
                currency, total_amount, subtotal_amount, discount_total, delivery_fee, tax_total,
                content_hash, content_hash_version,
                source_version, source_updated_at,
                raw_event_id, job_id, replaced_at
            ) VALUES (
                p_tenant_id, p_order_id, v_next_rev_no,
                v_order.currency, v_order.total_amount, v_order.subtotal_amount,
                v_order.discount_total, v_order.delivery_fee, v_order.tax_total,
                v_order.content_hash, v_order.content_hash_version,
                v_order.source_version, v_order.source_updated_at,
                p_raw_event_id, p_job_id, pg_catalog.clock_timestamp()
            )
            RETURNING id INTO v_revision_id;

            -- 2) Archive previous order items strictly inside PostgreSQL (zero exposure to worker — T45)
            INSERT INTO public.order_content_revision_items (
                tenant_id, revision_id, line_no, external_item_id,
                item_name, item_description, unit_price, quantity, line_total,
                options, menu_item_id
            )
            SELECT
                oi.tenant_id,
                v_revision_id,
                oi.line_no,
                oi.external_item_id,
                oi.item_name,
                oi.item_description,
                oi.unit_price,
                oi.quantity,
                oi.line_total,
                oi.options,
                oi.menu_item_id
            FROM public.order_items oi
            WHERE oi.tenant_id = p_tenant_id
              AND oi.order_id = p_order_id
            ORDER BY oi.line_no ASC;

            -- 3) Update live order commercial & freshness fields (do NOT mutate status columns)
            UPDATE public.orders
            SET total_amount = p_total_amount,
                subtotal_amount = p_subtotal_amount,
                discount_total = p_discount_total,
                delivery_fee = p_delivery_fee,
                tax_total = p_tax_total,
                content_hash = p_content_hash,
                content_hash_version = 1,
                source_version = p_new_source_version,
                source_updated_at = p_new_source_updated_at,
                has_quality_warning = (has_quality_warning OR p_has_quality_warning),
                source_extras = p_source_extras,
                updated_at = pg_catalog.clock_timestamp()
            WHERE tenant_id = p_tenant_id
              AND id = p_order_id;

            -- 4) Atomically replace order_items with incoming canonical items
            DELETE FROM public.order_items
            WHERE tenant_id = p_tenant_id
              AND order_id = p_order_id;

            INSERT INTO public.order_items (
                tenant_id, order_id, line_no, external_item_id, item_name, item_description,
                unit_price, quantity, line_total, options, menu_item_id
            )
            SELECT
                p_tenant_id,
                p_order_id,
                (elem->>'line_no')::integer,
                NULLIF(elem->>'external_item_id', ''),
                elem->>'item_name',
                elem->>'item_description',
                (elem->>'unit_price')::numeric(14, 3),
                (elem->>'quantity')::integer,
                (elem->>'line_total')::numeric(14, 3),
                CASE WHEN elem ? 'options' AND pg_catalog.jsonb_typeof(elem->'options') = 'array' THEN elem->'options' ELSE NULL END,
                NULLIF(elem->>'menu_item_id', '')::uuid
            FROM pg_catalog.jsonb_array_elements(p_items) AS elem;

            RETURN QUERY SELECT true, v_next_rev_no;
        END;
        $$
        """
    )

    # Lock down ACLs immediately as owner before RESET ROLE
    op.execute(
        f"REVOKE ALL ON FUNCTION public.fn_t2_get_order_control_envelope(uuid, uuid, uuid, text) "
        f"FROM PUBLIC, {NON_ORDER_CORE_DEFINER_ROLES_CSV}"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.fn_t2_get_order_control_envelope(uuid, uuid, uuid, text) "
        "TO ordura_worker_apply"
    )

    op.execute(
        f"REVOKE ALL ON FUNCTION public.fn_t2_bump_order_freshness({BUMP_FRESHNESS_SIGNATURE}) "
        f"FROM PUBLIC, {NON_ORDER_CORE_DEFINER_ROLES_CSV}"
    )
    op.execute(
        f"GRANT EXECUTE ON FUNCTION public.fn_t2_bump_order_freshness({BUMP_FRESHNESS_SIGNATURE}) "
        "TO ordura_worker_apply"
    )

    op.execute(
        f"REVOKE ALL ON FUNCTION public.fn_t2_archive_and_replace_order_content({ARCHIVE_REPLACE_SIGNATURE}) "
        f"FROM PUBLIC, {NON_ORDER_CORE_DEFINER_ROLES_CSV}"
    )
    op.execute(
        f"GRANT EXECUTE ON FUNCTION public.fn_t2_archive_and_replace_order_content({ARCHIVE_REPLACE_SIGNATURE}) "
        "TO ordura_worker_apply"
    )

    op.execute("RESET ROLE")
    op.execute("REVOKE CREATE ON SCHEMA public FROM ordura_definer_order_core")

    # =========================================================================
    # 6. In-Transaction Self-Assertion Before COMMIT (Zero PUBLIC EXEC, Zero CREATE, T45, FORCE RLS)
    # =========================================================================
    op.execute(
        """
        DO $$
        DECLARE
            v_pub_exec_count INTEGER;
            v_non_owner_create_count INTEGER;
            v_rls_missing INTEGER;
            v_worker_order_core_grants INTEGER;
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
                RAISE EXCEPTION 'FAIL-CLOSED 004 ASSERT: Found % PUBLIC EXECUTE grant(s) on public functions.', v_pub_exec_count;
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
                RAISE EXCEPTION 'FAIL-CLOSED 004 ASSERT: Found % non-owner CREATE grant(s) on schema public.', v_non_owner_create_count;
            END IF;

            SELECT COUNT(*)
            INTO v_rls_missing
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relname IN ('order_content_revisions', 'order_content_revision_items')
              AND NOT (c.relrowsecurity = true AND c.relforcerowsecurity = true);

            IF v_rls_missing > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 004 ASSERT: Missing ENABLE + FORCE RLS on revision table(s).';
            END IF;

            SELECT COUNT(*)
            INTO v_worker_order_core_grants
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
            ) a
            WHERE n.nspname = 'public'
              AND c.relname IN (
                  'orders', 'order_items', 'order_status_history',
                  'order_content_revisions', 'order_content_revision_items'
              )
              AND (
                  a.grantee = 0
                  OR pg_catalog.pg_get_userbyid(a.grantee) IN (
                      'ordura_worker_queue', 'ordura_worker_parse', 'ordura_worker_apply'
                  )
              );

            IF v_worker_order_core_grants > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 004 ASSERT (T45): Found % direct worker table grant(s) on Order Core.', v_worker_order_core_grants;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    """
    8-Step Fail-Closed Downgrade (`004 -> 003`, `Plan v1.7.0-draft §11.5`):
    - Strictly refuses to drop populated revision tables (`order_content_revisions` or
      `order_content_revision_items`) or revert `ck_osh_source_raw_mapping` while incompatible
      SOURCE rows exist, triggering full transaction `ROLLBACK` with zero data loss and
      zero lingering temporary policies.
    - NEVER disables `FORCE ROW LEVEL SECURITY`, NEVER uses `BYPASSRLS`, NEVER disables
      triggers, and NEVER touches `session_replication_role`.
    """
    # Step 1: F-09 Pre-Flight Fail-Closed Role & Schema Ownership Guard
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 004 DOWNGRADE GUARD (F-09): Downgrade must run as ordura_migrator, got %', current_user;
            END IF;

            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';

            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 004 DOWNGRADE GUARD (F-09): Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;
        END $$;
        """
    )

    # Step 2: Lock target tables in ACCESS EXCLUSIVE MODE to prevent concurrent writes
    op.execute(
        "LOCK TABLE public.order_content_revisions, public.order_content_revision_items, "
        "public.order_status_history IN ACCESS EXCLUSIVE MODE"
    )

    # Step 3: Temporary read-only inspection policies scoped strictly TO ordura_migrator under FORCE RLS
    op.execute(
        """
        CREATE POLICY ocr_migrator_downgrade_inspect_rls ON public.order_content_revisions
        FOR SELECT TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
        """
    )
    op.execute(
        """
        CREATE POLICY ocri_migrator_downgrade_inspect_rls ON public.order_content_revision_items
        FOR SELECT TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
        """
    )
    op.execute(
        """
        CREATE POLICY osh_migrator_downgrade_inspect_rls ON public.order_status_history
        FOR SELECT TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
        """
    )

    # Step 4: Activate transaction-local inspection GUC (`is_local = true`)
    op.execute(
        "SELECT pg_catalog.set_config('ordura.migration_downgrade_inspect', 'true', true)"
    )

    # Step 5 & Step 6: Inspect each table independently under FORCE RLS -> Fail-Closed ROLLBACK if populated
    op.execute(
        """
        DO $$
        DECLARE
            v_has_revisions BOOLEAN;
            v_has_revision_items BOOLEAN;
            v_has_null_raw_initial_osh BOOLEAN;
        BEGIN
            v_has_revisions := EXISTS (SELECT 1 FROM public.order_content_revisions);
            v_has_revision_items := EXISTS (SELECT 1 FROM public.order_content_revision_items);
            v_has_null_raw_initial_osh := EXISTS (
                SELECT 1
                FROM public.order_status_history
                WHERE origin = 'SOURCE'
                  AND (source_status_raw IS NULL OR mapping_version IS NULL)
            );

            IF v_has_revisions THEN
                RAISE EXCEPTION 'FAIL-CLOSED 004 DOWNGRADE GUARD: Cannot downgrade while public.order_content_revisions contains archived data. Refusing destructive data loss.';
            END IF;

            IF v_has_revision_items THEN
                RAISE EXCEPTION 'FAIL-CLOSED 004 DOWNGRADE GUARD: Cannot downgrade while public.order_content_revision_items contains archived data. Refusing destructive data loss.';
            END IF;

            IF v_has_null_raw_initial_osh THEN
                RAISE EXCEPTION 'FAIL-CLOSED 004 DOWNGRADE GUARD: Cannot restore Migration 002 ck_osh_source_raw_mapping while public.order_status_history contains SOURCE rows with NULL source_status_raw or mapping_version.';
            END IF;
        END $$;
        """
    )

    # Step 7: Verified empty / compatible -> Cleanly revert all Migration 004 objects to exact 003 state
    # 7.1 Restore Migration 002 ck_osh_source_raw_mapping and immediately drop temporary osh policy
    op.execute(
        "ALTER TABLE public.order_status_history DROP CONSTRAINT ck_osh_source_raw_mapping"
    )
    op.execute(
        """
        ALTER TABLE public.order_status_history
        ADD CONSTRAINT ck_osh_source_raw_mapping CHECK (
            (origin = 'SOURCE' AND source_status_raw IS NOT NULL AND btrim(source_status_raw) <> ''
             AND mapping_version IS NOT NULL AND mapping_version >= 1)
            OR (origin = 'STAFF' AND source_status_raw IS NULL AND mapping_version IS NULL)
        )
        """
    )
    op.execute(
        "DROP POLICY osh_migrator_downgrade_inspect_rls ON public.order_status_history"
    )

    # 7.2 Drop source_configs timezone immutability trigger, function, and helper index
    op.execute(
        "DROP TRIGGER IF EXISTS trg_source_configs_timezone_immutable_guard ON public.source_configs"
    )
    op.execute(
        "DROP FUNCTION IF EXISTS public.trg_fn_source_configs_timezone_immutable_guard()"
    )
    op.execute("DROP INDEX IF EXISTS public.ix_raw_events_source_id")

    # 7.3 Revert SECURITY DEFINER gateway functions cleanly under migration-time owner protocol
    op.execute("GRANT CREATE ON SCHEMA public TO ordura_definer_order_core")
    op.execute("SET LOCAL ROLE ordura_definer_order_core")

    op.execute(
        f"DROP FUNCTION IF EXISTS public.fn_t2_archive_and_replace_order_content({ARCHIVE_REPLACE_SIGNATURE})"
    )
    op.execute(
        f"DROP FUNCTION IF EXISTS public.fn_t2_bump_order_freshness({BUMP_FRESHNESS_SIGNATURE})"
    )
    op.execute("DROP FUNCTION public.fn_t2_get_order_control_envelope(uuid, uuid, uuid, text)")
    op.execute(
        """
        CREATE FUNCTION public.fn_t2_get_order_control_envelope(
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
        f"REVOKE ALL ON FUNCTION public.fn_t2_get_order_control_envelope(uuid, uuid, uuid, text) "
        f"FROM PUBLIC, {NON_ORDER_CORE_DEFINER_ROLES_CSV}"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.fn_t2_get_order_control_envelope(uuid, uuid, uuid, text) "
        "TO ordura_worker_apply"
    )

    op.execute("RESET ROLE")
    op.execute("REVOKE CREATE ON SCHEMA public FROM ordura_definer_order_core")

    # 7.4 Revoke DELETE on order_items from definer owner and drop empty revision tables (dropping their temporary policies)
    op.execute("REVOKE DELETE ON public.order_items FROM ordura_definer_order_core")
    op.drop_table("order_content_revision_items")
    op.drop_table("order_content_revisions")
    op.execute("DROP FUNCTION IF EXISTS public.trg_fn_ocr_enforce_gapless_sequence()")

    # Step 8: Post-Downgrade In-Transaction Self-Assertion (Zero temporary policies, zero PUBLIC EXECUTE, zero CREATE)
    op.execute(
        """
        DO $$
        DECLARE
            v_leftover_policies INTEGER;
            v_pub_exec_count INTEGER;
            v_non_owner_create_count INTEGER;
        BEGIN
            SELECT COUNT(*)
            INTO v_leftover_policies
            FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND (
                  COALESCE(qual, '') LIKE '%migration_downgrade_inspect%'
                  OR COALESCE(with_check, '') LIKE '%migration_downgrade_inspect%'
                  OR policyname IN (
                      'ocr_migrator_downgrade_inspect_rls',
                      'ocri_migrator_downgrade_inspect_rls',
                      'osh_migrator_downgrade_inspect_rls'
                  )
              );

            IF v_leftover_policies > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 004 DOWNGRADE ASSERT: % temporary inspection policy/policies remained.', v_leftover_policies;
            END IF;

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
                RAISE EXCEPTION 'FAIL-CLOSED 004 DOWNGRADE ASSERT: Found % PUBLIC EXECUTE grant(s) after downgrade.', v_pub_exec_count;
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
                RAISE EXCEPTION 'FAIL-CLOSED 004 DOWNGRADE ASSERT: Found % non-owner CREATE grant(s) on schema public.', v_non_owner_create_count;
            END IF;
        END $$;
        """
    )
