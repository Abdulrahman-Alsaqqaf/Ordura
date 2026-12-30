"""017_promotion_baseline_snapshots

Revision ID: a3b45f661717
Revises: f2a34e551616
Create Date: 2026-12-30 00:02:00.000000

ORDURA Slice 6 (M3 — `ORD-IE-REQ-001 v0.3`, `IE-PRO-005`):
Pure additive migration introducing 1 immutable tenant-isolated table with ZERO modifications
to existing tables (`001..016`):
- `promotion_baseline_snapshots`: frozen pre-promo `SeasonalNaive(7)` baseline snapshot
  captured once per `(tenant_id, promotion_id)` BEFORE/AT promotion start so campaign impact
  evaluation never recalculates or contaminates the baseline with campaign-period sales.

Security & Reversibility:
- `ENABLE + FORCE ROW LEVEL SECURITY` and `REVOKE ALL FROM PUBLIC`.
- Strict `ordura_app` policy blocking `ordura.is_platform_admin = 'true'` (Migration 010/016).
- Strictly `SELECT, INSERT` grants for `ordura_app` (zero `UPDATE` or `DELETE` grants).
- Immutable `BEFORE UPDATE OR DELETE` trigger (`trg_fn_pbs_append_only`) pinned with
  `SET search_path = pg_catalog, public` (`Migration 015` rule).
- Fail-closed `downgrade()` requiring `ordura_migrator` and refusing to drop non-empty table.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "a3b45f661717"
down_revision: Union[str, Sequence[str], None] = "f2a34e551616"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CONFIDENCE_STATUSES_SQL = "('OK', 'INSUFFICIENT_DATA')"


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 017 GUARD (F-09): Upgrade must run as ordura_migrator, got %', current_user;
            END IF;
            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';
            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 017 GUARD (F-09): Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;
        END $$;
        """
    )

    op.create_table(
        "promotion_baseline_snapshots",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("branch_id", sa.UUID(), nullable=False),
        sa.Column("promotion_id", sa.UUID(), nullable=False),
        sa.Column("integration_id", sa.UUID(), nullable=True),
        sa.Column("menu_item_id", sa.UUID(), nullable=True),
        sa.Column(
            "baseline_model",
            sa.String(length=64),
            server_default=sa.text("'SeasonalNaive(7)'"),
            nullable=False,
        ),
        sa.Column("campaign_starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("campaign_ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "frozen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("frozen_by_user_id", sa.UUID(), nullable=False),
        sa.Column(
            "baseline_orders_expected",
            sa.Numeric(precision=12, scale=3),
            nullable=False,
        ),
        sa.Column(
            "baseline_revenue_yer_expected",
            sa.Numeric(precision=14, scale=3),
            nullable=False,
        ),
        sa.Column(
            "baseline_units_expected",
            sa.Numeric(precision=12, scale=3),
            nullable=False,
        ),
        sa.Column(
            "prior_weeks_reference_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "daily_baseline_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("data_freshness_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confidence_status", sa.String(length=32), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_pbs_branch",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "promotion_id"],
            ["promotions.tenant_id", "promotions.id"],
            name="fk_pbs_promotion",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_pbs_integration",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "menu_item_id"],
            ["menu_items.tenant_id", "menu_items.id"],
            name="fk_pbs_menu_item",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "frozen_by_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_pbs_frozen_by_user",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "promotion_id", name="uq_pbs_tenant_promotion"),
        sa.CheckConstraint("btrim(baseline_model) <> ''", name="ck_pbs_baseline_model_nonempty"),
        sa.CheckConstraint("campaign_ends_at > campaign_starts_at", name="ck_pbs_campaign_window"),
        sa.CheckConstraint(
            "baseline_orders_expected >= 0",
            name="ck_pbs_orders_nonneg",
        ),
        sa.CheckConstraint(
            "baseline_revenue_yer_expected >= 0",
            name="ck_pbs_revenue_nonneg",
        ),
        sa.CheckConstraint(
            "baseline_units_expected >= 0",
            name="ck_pbs_units_nonneg",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(prior_weeks_reference_json) = 'object'",
            name="ck_pbs_prior_weeks_object",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(daily_baseline_json) = 'array'",
            name="ck_pbs_daily_baseline_array",
        ),
        sa.CheckConstraint(
            f"confidence_status IN {_CONFIDENCE_STATUSES_SQL}",
            name="ck_pbs_confidence_status",
        ),
    )
    op.create_index(
        "ix_promotion_baseline_snapshots_tenant_id",
        "promotion_baseline_snapshots",
        ["tenant_id"],
    )
    op.create_index(
        "idx_pbs_tenant_branch_frozen",
        "promotion_baseline_snapshots",
        ["tenant_id", "branch_id", sa.text("frozen_at DESC")],
    )

    op.execute(
        """
        CREATE FUNCTION public.trg_fn_pbs_append_only()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            RAISE EXCEPTION 'promotion_baseline_snapshots is immutable (frozen baseline); % is forbidden.', TG_OP;
        END;
        $$;
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.trg_fn_pbs_append_only() FROM PUBLIC")
    op.execute(
        """
        CREATE TRIGGER trg_pbs_append_only
        BEFORE UPDATE OR DELETE ON public.promotion_baseline_snapshots
        FOR EACH ROW EXECUTE FUNCTION public.trg_fn_pbs_append_only()
        """
    )

    op.execute("ALTER TABLE public.promotion_baseline_snapshots ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.promotion_baseline_snapshots FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON TABLE public.promotion_baseline_snapshots FROM PUBLIC")
    op.execute("GRANT SELECT, INSERT ON TABLE public.promotion_baseline_snapshots TO ordura_app")
    op.execute(
        """
        CREATE POLICY promotion_baseline_snapshots_tenant_rls ON public.promotion_baseline_snapshots
        FOR ALL TO ordura_app
        USING (
            tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid
            AND pg_catalog.current_setting('ordura.is_platform_admin', true) IS DISTINCT FROM 'true'
        )
        WITH CHECK (
            tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid
            AND pg_catalog.current_setting('ordura.is_platform_admin', true) IS DISTINCT FROM 'true'
        )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 017 DOWNGRADE GUARD (F-09): Must run as ordura_migrator, got %', current_user;
            END IF;
        END $$;
        """
    )
    op.execute("LOCK TABLE public.promotion_baseline_snapshots IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """
        CREATE POLICY promotion_baseline_snapshots_mig17_dg_inspect ON public.promotion_baseline_snapshots
        FOR SELECT TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
        """
    )
    op.execute("SELECT pg_catalog.set_config('ordura.migration_downgrade_inspect', 'true', true)")
    op.execute(
        """
        DO $$
        DECLARE v_cnt BIGINT;
        BEGIN
            SELECT COUNT(*) INTO v_cnt FROM public.promotion_baseline_snapshots;
            IF v_cnt > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 017 DOWNGRADE: Refusing to drop non-empty table promotion_baseline_snapshots (% rows).', v_cnt;
            END IF;
        END $$;
        """
    )
    op.execute(
        "DROP POLICY IF EXISTS promotion_baseline_snapshots_mig17_dg_inspect ON public.promotion_baseline_snapshots"
    )
    op.execute(
        "DROP POLICY IF EXISTS promotion_baseline_snapshots_tenant_rls ON public.promotion_baseline_snapshots"
    )
    op.execute("REVOKE ALL ON TABLE public.promotion_baseline_snapshots FROM ordura_app")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_pbs_append_only ON public.promotion_baseline_snapshots"
    )
    op.execute("DROP FUNCTION IF EXISTS public.trg_fn_pbs_append_only()")
    op.drop_index("idx_pbs_tenant_branch_frozen", table_name="promotion_baseline_snapshots")
    op.drop_index(
        "ix_promotion_baseline_snapshots_tenant_id",
        table_name="promotion_baseline_snapshots",
    )
    op.drop_table("promotion_baseline_snapshots")
