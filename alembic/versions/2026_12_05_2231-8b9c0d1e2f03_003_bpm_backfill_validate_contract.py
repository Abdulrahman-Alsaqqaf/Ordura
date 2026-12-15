"""003_bpm_backfill_validate_contract

Revision ID: 8b9c0d1e2f03
Revises: 7a8b9c0d1e02
Create Date: 2026-12-05 22:31:00.000000

ORDURA Phase 1 Database Foundation — Migration 003 (Backfill, Validate & Contract):
- MUST be invoked as a SEPARATE CLI step (`alembic upgrade 8b9c0d1e2f03`) ONLY AFTER
  `alembic upgrade 7a8b9c0d1e02` has committed, `scripts/inspect_bpm_backfill.py` has been
  reviewed, any `match_count > 1` overrides have been inserted into
  `public.migration_bpm_integration_overrides`, and Pre-003 Readiness Query passed (`F-01`).
- Runs deterministic pair-level `DISTINCT (tenant_id, source_id = delivery_partner_id)` backfill
  under `LOCK TABLE ... IN SHARE ROW EXCLUSIVE MODE` and temporary `TO ordura_migrator`
  backfill policies (`match_count = 0` -> single `Integration` with `bool_or(bpm.is_active)`;
  `match_count = 1` -> existing single `Integration`; `match_count > 1` -> explicit overrides ONLY,
  NEVER `LIMIT 1` or `MIN(id)`).
- Enforces mandatory `Validate` gate (`RAISE EXCEPTION` on any NULL `integration_id`, tenant/source
  mismatch, blank `external_store_id`, or duplicate `(integration_id, external_store_id)`), then
  executes `VALIDATE CONSTRAINT fk_bpm_integration`.
- Executes `Contract` in strict dependency order (`F-02`):
  `SET NOT NULL` -> add `uq_bpm_integration_store`, `ck_bpm_ext_store_nonempty`,
  `idx_bpm_integration_lookup` -> `DROP TABLE migration_bpm_integration_overrides` ->
  `DROP CONSTRAINT uq_bpm_id_tenant_partner` -> drop legacy `delivery_partner_id` constraints,
  indexes, and column -> tighten `bpm_tenant_isolation_policy` (remove `ordura.current_partner_id`)
  + add `bpm_worker_apply_select_rls` -> `DROP POLICY` both temporary backfill policies +
  in-transaction `ASSERT 0` backfill policies remain in `pg_policies`.
- Leaves `OD-02` (no `UNIQUE(branch_id, integration_id)`) and `OD-03` (no global
  `UNIQUE(source_id, external_store_id)`) strictly open.

Downgrade Contract (`003 -> 002`, `Plan v1.4 §4.4 أ`):
- Deterministically restores `delivery_partner_id` from `integrations.source_id`, restores
  001 constraints/indexes/policy, makes `integration_id` nullable, restores
  `uq_bpm_id_tenant_partner`, and recreates `public.migration_bpm_integration_overrides`
  **EMPTY** (prior override rows dropped at 003 completion are NOT restored; backfilled
  `integrations` rows are preserved).
"""

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8b9c0d1e2f03"
down_revision: Union[str, None] = "7a8b9c0d1e02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_CTX = "NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid"
IS_SUPER_ADMIN = "(pg_catalog.current_setting('ordura.is_platform_admin', true) = 'true')"

NON_OWNER_ROLES_CSV = (
    "ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply, "
    "ordura_definer_order_core, ordura_definer_releaser"
)


def upgrade() -> None:
    # =========================================================================
    # 1. Pre-Flight Guard & Temporary Migrator Backfill Policies
    # =========================================================================
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 003 GUARD: Migration must run as ordura_migrator, got %', current_user;
            END IF;

            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';

            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 003 GUARD: Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;
        END $$;
        """
    )

    op.execute(
        """
        CREATE POLICY integrations_migrator_backfill_rls ON public.integrations
        FOR ALL TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true')
        WITH CHECK (pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true')
        """
    )
    op.execute(
        """
        CREATE POLICY bpm_migrator_backfill_rls ON public.branch_partner_mappings
        FOR ALL TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true')
        WITH CHECK (pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true')
        """
    )
    op.execute("SELECT pg_catalog.set_config('ordura.migration_backfill_active', 'true', true)")
    op.execute("LOCK TABLE public.integrations, public.branch_partner_mappings IN SHARE ROW EXCLUSIVE MODE")

    # =========================================================================
    # 2. Deterministic Pair-Level Backfill (DISTINCT (tenant_id, source_id))
    # =========================================================================
    op.execute(
        """
        DO $$
        DECLARE
            v_pair RECORD;
            v_match_count INTEGER;
            v_target_integration_id UUID;
        BEGIN
            FOR v_pair IN
                SELECT
                    bpm.tenant_id,
                    bpm.delivery_partner_id AS source_id,
                    bool_or(bpm.is_active) AS pair_is_active
                FROM public.branch_partner_mappings bpm
                WHERE bpm.integration_id IS NULL
                GROUP BY bpm.tenant_id, bpm.delivery_partner_id
                ORDER BY bpm.tenant_id, bpm.delivery_partner_id
            LOOP
                SELECT COUNT(*)
                INTO v_match_count
                FROM public.integrations i
                WHERE i.tenant_id = v_pair.tenant_id
                  AND i.source_id = v_pair.source_id;

                IF v_match_count = 0 THEN
                    INSERT INTO public.integrations (tenant_id, source_id, is_active)
                    VALUES (v_pair.tenant_id, v_pair.source_id, v_pair.pair_is_active)
                    RETURNING id INTO v_target_integration_id;

                    UPDATE public.branch_partner_mappings
                    SET integration_id = v_target_integration_id
                    WHERE tenant_id = v_pair.tenant_id
                      AND delivery_partner_id = v_pair.source_id
                      AND integration_id IS NULL;

                ELSIF v_match_count = 1 THEN
                    SELECT i.id
                    INTO v_target_integration_id
                    FROM public.integrations i
                    WHERE i.tenant_id = v_pair.tenant_id
                      AND i.source_id = v_pair.source_id;

                    UPDATE public.branch_partner_mappings
                    SET integration_id = v_target_integration_id
                    WHERE tenant_id = v_pair.tenant_id
                      AND delivery_partner_id = v_pair.source_id
                      AND integration_id IS NULL;

                ELSE
                    -- match_count > 1: STRICTLY use explicit overrides; NEVER LIMIT 1 or MIN(id)
                    UPDATE public.branch_partner_mappings bpm
                    SET integration_id = ov.target_integration_id
                    FROM public.migration_bpm_integration_overrides ov
                    JOIN public.integrations i
                      ON i.id = ov.target_integration_id
                     AND i.tenant_id = ov.tenant_id
                     AND i.source_id = ov.source_id
                    WHERE bpm.id = ov.bpm_id
                      AND bpm.tenant_id = v_pair.tenant_id
                      AND bpm.delivery_partner_id = v_pair.source_id
                      AND bpm.tenant_id = ov.tenant_id
                      AND bpm.delivery_partner_id = ov.source_id
                      AND bpm.integration_id IS NULL;
                END IF;
            END LOOP;
        END $$;
        """
    )

    # =========================================================================
    # 3. Mandatory Validate Gate (Aborts 003 cleanly while 002 stays committed!)
    # =========================================================================
    op.execute(
        """
        DO $$
        DECLARE
            v_null_count INTEGER;
            v_mismatch_count INTEGER;
            v_blank_store_count INTEGER;
            v_dup_store_count INTEGER;
        BEGIN
            SELECT COUNT(*)
            INTO v_null_count
            FROM public.branch_partner_mappings
            WHERE integration_id IS NULL;

            IF v_null_count > 0 THEN
                RAISE EXCEPTION
                    '003 VALIDATE GATE FAILED: % branch_partner_mappings row(s) still have integration_id IS NULL (unresolved match_count > 1 without override). Populate public.migration_bpm_integration_overrides and re-run 003.',
                    v_null_count;
            END IF;

            SELECT COUNT(*)
            INTO v_mismatch_count
            FROM public.branch_partner_mappings bpm
            JOIN public.integrations i ON i.id = bpm.integration_id
            WHERE bpm.tenant_id IS DISTINCT FROM i.tenant_id
               OR bpm.delivery_partner_id IS DISTINCT FROM i.source_id;

            IF v_mismatch_count > 0 THEN
                RAISE EXCEPTION
                    '003 VALIDATE GATE FAILED: % row(s) have tenant_id/source_id mismatch between branch_partner_mappings and integrations.',
                    v_mismatch_count;
            END IF;

            SELECT COUNT(*)
            INTO v_blank_store_count
            FROM public.branch_partner_mappings
            WHERE btrim(external_store_id) = '';

            IF v_blank_store_count > 0 THEN
                RAISE EXCEPTION
                    '003 VALIDATE GATE FAILED: % row(s) have blank external_store_id.',
                    v_blank_store_count;
            END IF;

            SELECT COUNT(*)
            INTO v_dup_store_count
            FROM (
                SELECT integration_id, external_store_id
                FROM public.branch_partner_mappings
                GROUP BY integration_id, external_store_id
                HAVING COUNT(*) > 1
            ) dup;

            IF v_dup_store_count > 0 THEN
                RAISE EXCEPTION
                    '003 VALIDATE GATE FAILED: % duplicate (integration_id, external_store_id) group(s) detected.',
                    v_dup_store_count;
            END IF;
        END $$;
        """
    )

    op.execute("ALTER TABLE public.branch_partner_mappings VALIDATE CONSTRAINT fk_bpm_integration")

    # =========================================================================
    # 4. Contract & Dependency-Ordered Cleanup (F-02; OD-02 & OD-03 kept open)
    # =========================================================================
    op.execute("ALTER TABLE public.branch_partner_mappings ALTER COLUMN integration_id SET NOT NULL")
    op.execute(
        "ALTER TABLE public.branch_partner_mappings "
        "ADD CONSTRAINT uq_bpm_integration_store UNIQUE (integration_id, external_store_id)"
    )
    op.execute(
        "ALTER TABLE public.branch_partner_mappings "
        "ADD CONSTRAINT ck_bpm_ext_store_nonempty CHECK (btrim(external_store_id) <> '')"
    )
    op.execute(
        "CREATE INDEX idx_bpm_integration_lookup "
        "ON public.branch_partner_mappings (tenant_id, integration_id, is_active)"
    )

    # Strict dependency order (F-02): drop overrides table FIRST, then temporary uq_bpm_id_tenant_partner SECOND
    op.execute("DROP TABLE public.migration_bpm_integration_overrides")
    op.execute("ALTER TABLE public.branch_partner_mappings DROP CONSTRAINT uq_bpm_id_tenant_partner")

    # Drop legacy 001 constraints, indexes, policies referencing delivery_partner_id, then drop the column
    op.execute("DROP POLICY bpm_tenant_isolation_policy ON public.branch_partner_mappings")
    op.execute("DROP INDEX IF EXISTS public.uq_branch_partner_active_tenant")
    op.execute("DROP INDEX IF EXISTS public.ix_branch_partner_mappings_delivery_partner_id")
    op.execute("ALTER TABLE public.branch_partner_mappings DROP CONSTRAINT IF EXISTS uq_branch_partner_external_store")
    op.execute("ALTER TABLE public.branch_partner_mappings DROP CONSTRAINT IF EXISTS uq_branch_partner_branch_partner")
    op.execute(
        """
        DO $$
        DECLARE
            v_fk_name TEXT;
        BEGIN
            SELECT con.conname
            INTO v_fk_name
            FROM pg_catalog.pg_constraint con
            JOIN pg_catalog.pg_class rel ON rel.oid = con.conrelid
            JOIN pg_catalog.pg_namespace nsp ON nsp.oid = rel.relnamespace
            JOIN pg_catalog.pg_attribute att ON att.attrelid = rel.oid AND att.attnum = ANY(con.conkey)
            WHERE nsp.nspname = 'public'
              AND rel.relname = 'branch_partner_mappings'
              AND con.contype = 'f'
              AND att.attname = 'delivery_partner_id'
            LIMIT 1;

            IF v_fk_name IS NOT NULL THEN
                EXECUTE format('ALTER TABLE public.branch_partner_mappings DROP CONSTRAINT %I', v_fk_name);
            END IF;
        END $$;
        """
    )
    op.execute("ALTER TABLE public.branch_partner_mappings DROP COLUMN delivery_partner_id")

    # Recreate tightened RLS policies on branch_partner_mappings (no ordura.current_partner_id)
    op.execute(
        f"""
        CREATE POLICY bpm_tenant_isolation_policy ON public.branch_partner_mappings
        FOR ALL TO ordura_app
        USING ({IS_SUPER_ADMIN} OR tenant_id = {TENANT_CTX})
        WITH CHECK ({IS_SUPER_ADMIN} OR tenant_id = {TENANT_CTX})
        """
    )
    op.execute(
        f"""
        CREATE POLICY bpm_worker_apply_select_rls ON public.branch_partner_mappings
        FOR SELECT TO ordura_worker_apply
        USING (tenant_id = {TENANT_CTX})
        """
    )

    # Drop temporary backfill policies and assert 0 remain before COMMIT
    op.execute("DROP POLICY integrations_migrator_backfill_rls ON public.integrations")
    op.execute("DROP POLICY bpm_migrator_backfill_rls ON public.branch_partner_mappings")

    op.execute(
        """
        DO $$
        DECLARE
            v_leftover_policies INTEGER;
        BEGIN
            SELECT COUNT(*)
            INTO v_leftover_policies
            FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND (
                  COALESCE(qual, '') LIKE '%migration_backfill_active%'
                  OR COALESCE(with_check, '') LIKE '%migration_backfill_active%'
              );

            IF v_leftover_policies > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 003 ASSERT: % temporary backfill policies remained after Contract.', v_leftover_policies;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    """
    Reverts Migration 003 -> 002 (`Plan v1.4 §4.4 أ`):
    - Deterministically repopulates `delivery_partner_id` from `integrations.source_id`.
    - Recreates `uq_bpm_id_tenant_partner` and `public.migration_bpm_integration_overrides`
      **EMPTY** (prior override rows dropped at 003 completion are NOT restored).
    - Preserves `integrations` rows created during backfill.
    """
    # 0. Pre-Flight Fail-Closed Role & Schema Ownership Guard (F-09)
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 003 DOWNGRADE GUARD (F-09): Downgrade must run as ordura_migrator, got %', current_user;
            END IF;

            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';

            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 003 DOWNGRADE GUARD (F-09): Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;
        END $$;
        """
    )

    # Temporary backfill policies for ordura_migrator (dropped before COMMIT; F-13 adds SELECT-only on delivery_partners for FK validation under FORCE RLS)
    op.execute(
        """
        CREATE POLICY integrations_migrator_backfill_rls ON public.integrations
        FOR ALL TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true')
        WITH CHECK (pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true')
        """
    )
    op.execute(
        """
        CREATE POLICY bpm_migrator_backfill_rls ON public.branch_partner_mappings
        FOR ALL TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true')
        WITH CHECK (pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true')
        """
    )
    op.execute(
        """
        CREATE POLICY dp_migrator_backfill_select_rls ON public.delivery_partners
        FOR SELECT TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true')
        """
    )
    op.execute("SELECT pg_catalog.set_config('ordura.migration_backfill_active', 'true', true)")
    op.execute("LOCK TABLE public.integrations, public.branch_partner_mappings IN SHARE ROW EXCLUSIVE MODE")

    # 1. Restore delivery_partner_id column deterministically from integrations.source_id
    op.execute("ALTER TABLE public.branch_partner_mappings ADD COLUMN delivery_partner_id UUID NULL")
    op.execute(
        """
        UPDATE public.branch_partner_mappings bpm
        SET delivery_partner_id = i.source_id
        FROM public.integrations i
        WHERE i.id = bpm.integration_id
          AND i.tenant_id = bpm.tenant_id
        """
    )
    op.execute("ALTER TABLE public.branch_partner_mappings ALTER COLUMN delivery_partner_id SET NOT NULL")
    op.execute(
        """
        ALTER TABLE public.branch_partner_mappings
        ADD CONSTRAINT branch_partner_mappings_delivery_partner_id_fkey
        FOREIGN KEY (delivery_partner_id)
        REFERENCES public.delivery_partners(id)
        ON DELETE RESTRICT
        """
    )
    op.execute(
        "CREATE INDEX ix_branch_partner_mappings_delivery_partner_id "
        "ON public.branch_partner_mappings (delivery_partner_id)"
    )

    # 2. Restore 001 uniqueness constraints & active single-branch partial unique index
    op.execute(
        "ALTER TABLE public.branch_partner_mappings "
        "ADD CONSTRAINT uq_branch_partner_external_store UNIQUE (delivery_partner_id, external_store_id)"
    )
    op.execute(
        "ALTER TABLE public.branch_partner_mappings "
        "ADD CONSTRAINT uq_branch_partner_branch_partner UNIQUE (branch_id, delivery_partner_id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_branch_partner_active_tenant "
        "ON public.branch_partner_mappings (tenant_id, delivery_partner_id) "
        "WHERE is_active = true"
    )

    # 3. Drop 003 Contract constraints/index and relax integration_id back to NULLABLE
    op.execute("DROP INDEX IF EXISTS public.idx_bpm_integration_lookup")
    op.execute("ALTER TABLE public.branch_partner_mappings DROP CONSTRAINT IF EXISTS ck_bpm_ext_store_nonempty")
    op.execute("ALTER TABLE public.branch_partner_mappings DROP CONSTRAINT IF EXISTS uq_bpm_integration_store")
    op.execute("ALTER TABLE public.branch_partner_mappings ALTER COLUMN integration_id DROP NOT NULL")

    # 4. Recreate temporary uq_bpm_id_tenant_partner and EMPTY migration_bpm_integration_overrides (F-02, F-04)
    op.execute(
        "ALTER TABLE public.branch_partner_mappings "
        "ADD CONSTRAINT uq_bpm_id_tenant_partner UNIQUE (id, tenant_id, delivery_partner_id)"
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
    op.execute(
        f"REVOKE ALL PRIVILEGES ON TABLE public.migration_bpm_integration_overrides FROM PUBLIC, {NON_OWNER_ROLES_CSV}"
    )

    # 5. Restore 001/002 RLS policies on branch_partner_mappings
    op.execute("DROP POLICY IF EXISTS bpm_worker_apply_select_rls ON public.branch_partner_mappings")
    op.execute("DROP POLICY IF EXISTS bpm_tenant_isolation_policy ON public.branch_partner_mappings")
    op.execute(
        """
        CREATE POLICY bpm_tenant_isolation_policy ON public.branch_partner_mappings
        FOR ALL TO ordura_app
        USING (
            (current_setting('ordura.is_platform_admin', true) = 'true')
            OR (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
            OR (delivery_partner_id = NULLIF(current_setting('ordura.current_partner_id', true), '')::uuid)
        )
        WITH CHECK (
            (current_setting('ordura.is_platform_admin', true) = 'true')
            OR (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
        )
        """
    )

    # 6. Drop temporary backfill policies (including delivery_partners SELECT policy, F-13) and assert 0 remain before COMMIT
    op.execute("DROP POLICY dp_migrator_backfill_select_rls ON public.delivery_partners")
    op.execute("DROP POLICY integrations_migrator_backfill_rls ON public.integrations")
    op.execute("DROP POLICY bpm_migrator_backfill_rls ON public.branch_partner_mappings")
    op.execute(
        """
        DO $$
        DECLARE
            v_leftover_policies INTEGER;
            v_dp_migrator_policies INTEGER;
        BEGIN
            SELECT COUNT(*)
            INTO v_leftover_policies
            FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND (
                  COALESCE(qual, '') LIKE '%migration_backfill_active%'
                  OR COALESCE(with_check, '') LIKE '%migration_backfill_active%'
                  OR (
                      tablename IN ('integrations', 'branch_partner_mappings', 'delivery_partners')
                      AND policyname IN (
                          'integrations_migrator_backfill_rls',
                          'bpm_migrator_backfill_rls',
                          'dp_migrator_backfill_select_rls'
                      )
                  )
              );

            IF v_leftover_policies > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 003 DOWNGRADE ASSERT (F-13): % temporary backfill policy/policies remained across integrations/branch_partner_mappings/delivery_partners.', v_leftover_policies;
            END IF;

            SELECT COUNT(*)
            INTO v_dp_migrator_policies
            FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND tablename = 'delivery_partners'
              AND 'ordura_migrator' = ANY(roles);

            IF v_dp_migrator_policies > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 003 DOWNGRADE ASSERT (F-13): % ordura_migrator policy/policies remained on delivery_partners.', v_dp_migrator_policies;
            END IF;
        END $$;
        """
    )
