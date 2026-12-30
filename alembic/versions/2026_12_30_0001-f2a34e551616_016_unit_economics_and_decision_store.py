"""016_unit_economics_and_decision_store

Revision ID: f2a34e551616
Revises: e1f23d441515
Create Date: 2026-12-30 00:01:00.000000

ORDURA Slice 4 (M2a — `ORD-IE-REQ-001 v0.3`):
Pure additive migration introducing 5 tenant-isolated tables with ZERO modifications
to existing tables (`001..015`):
1. `partner_commission_terms` (`IE-UE-001`): versioned effective-dated partner commission
   rate & calculation basis (`RESTAURANT_SALES_EXCL_DELIVERY`, `GROSS_INCLUDING_DELIVERY`,
   `NET_AFTER_MERCHANT_DISCOUNT`).
2. `category_margin_defaults` (`IE-UE-002`): default category estimated margin %.
3. `item_unit_economics` (`IE-UE-002`): item-level estimated cost (`YER`) or margin override %.
4. `decision_items` (`IE-AN-003`, `IE-FDB-001/002`): deduplicated decision/alert lifecycle
   store with dismissal reason and `14..30` day feedback cooldown window.
5. `decision_audit_events` (`append-only`): immutable audit trail for every decision action
   guarded by `trg_fn_dae_append_only()` pinned with `SET search_path = pg_catalog, public`.

Security & Reversibility:
- `ENABLE + FORCE ROW LEVEL SECURITY` and `REVOKE ALL FROM PUBLIC` on all 5 tables.
- Strict `ordura_app` policy blocking `ordura.is_platform_admin = 'true'` (Migration 010 pattern).
- Zero `DELETE` grant for `ordura_app`; `decision_audit_events` is strictly `SELECT, INSERT`.
- Fail-closed `downgrade()` requiring `ordura_migrator` and refusing to drop non-empty tables.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f2a34e551616"
down_revision: Union[str, Sequence[str], None] = "e1f23d441515"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CALC_BASES_SQL = (
    "('RESTAURANT_SALES_EXCL_DELIVERY', "
    "'GROSS_INCLUDING_DELIVERY', "
    "'NET_AFTER_MERCHANT_DISCOUNT')"
)
_DECISION_STATUSES_SQL = (
    "('PENDING', 'REVIEWED', 'ACCEPTED', 'DISMISSED', 'SNOOZED', 'RESOLVED', 'FALSE_ALARM')"
)
_DISMISS_REASONS_SQL = (
    "('WEAK_MARGIN', 'PARTNER_UNSUPPORTED', 'NOT_SUITABLE', "
    "'ALREADY_PLANNED', 'INSUFFICIENT_DATA', 'OTHER')"
)


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 016 GUARD (F-09): Upgrade must run as ordura_migrator, got %', current_user;
            END IF;
            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';
            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 016 GUARD (F-09): Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;
        END $$;
        """
    )

    # 1. partner_commission_terms (`IE-UE-001`)
    op.create_table(
        "partner_commission_terms",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("integration_id", sa.UUID(), nullable=False),
        sa.Column("commission_rate", sa.Numeric(precision=6, scale=4), nullable=False),
        sa.Column("calculation_basis", sa.String(length=48), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("updated_by_user_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_pct_integration",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "updated_by_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_pct_updated_by_user",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "commission_rate >= 0 AND commission_rate <= 1",
            name="ck_pct_rate_bounds",
        ),
        sa.CheckConstraint(
            f"calculation_basis IN {_CALC_BASES_SQL}",
            name="ck_pct_calculation_basis",
        ),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_to > effective_from",
            name="ck_pct_effective_window",
        ),
    )
    op.create_index(
        "ix_partner_commission_terms_tenant_id",
        "partner_commission_terms",
        ["tenant_id"],
    )
    op.create_index(
        "idx_pct_tenant_integration_effective",
        "partner_commission_terms",
        ["tenant_id", "integration_id", sa.text("effective_from DESC")],
    )

    # 2. category_margin_defaults (`IE-UE-002`)
    op.create_table(
        "category_margin_defaults",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("category_id", sa.UUID(), nullable=False),
        sa.Column("default_margin_pct", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("updated_by_user_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "category_id"],
            ["menu_categories.tenant_id", "menu_categories.id"],
            name="fk_cmd_category",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "updated_by_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_cmd_updated_by_user",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "category_id", name="uq_cmd_tenant_category"),
        sa.CheckConstraint(
            "default_margin_pct > 0 AND default_margin_pct < 100",
            name="ck_cmd_margin_pct_bounds",
        ),
    )
    op.create_index(
        "ix_category_margin_defaults_tenant_id",
        "category_margin_defaults",
        ["tenant_id"],
    )

    # 3. item_unit_economics (`IE-UE-002`)
    op.create_table(
        "item_unit_economics",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("menu_item_id", sa.UUID(), nullable=False),
        sa.Column("estimated_cost_yer", sa.Numeric(precision=12, scale=3), nullable=True),
        sa.Column("margin_override_pct", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("updated_by_user_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "menu_item_id"],
            ["menu_items.tenant_id", "menu_items.id"],
            name="fk_iue_menu_item",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "updated_by_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_iue_updated_by_user",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "menu_item_id", name="uq_iue_tenant_menu_item"),
        sa.CheckConstraint(
            "estimated_cost_yer IS NULL OR estimated_cost_yer >= 0",
            name="ck_iue_cost_nonneg",
        ),
        sa.CheckConstraint(
            "margin_override_pct IS NULL OR (margin_override_pct > 0 AND margin_override_pct < 100)",
            name="ck_iue_margin_pct_bounds",
        ),
        sa.CheckConstraint(
            "estimated_cost_yer IS NOT NULL OR margin_override_pct IS NOT NULL",
            name="ck_iue_cost_or_margin_present",
        ),
    )
    op.create_index(
        "ix_item_unit_economics_tenant_id",
        "item_unit_economics",
        ["tenant_id"],
    )

    # 4. decision_items (`IE-AN-003`, `IE-FDB-001/002`)
    op.create_table(
        "decision_items",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("branch_id", sa.UUID(), nullable=False),
        sa.Column("decision_type", sa.String(length=48), nullable=False),
        sa.Column("fingerprint_key", sa.String(length=200), nullable=False),
        sa.Column("evidence_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "priority_score",
            sa.Numeric(precision=6, scale=2),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("title_ar", sa.String(length=255), nullable=False),
        sa.Column("summary_ar", sa.Text(), nullable=False),
        sa.Column("source_type", sa.String(length=48), nullable=False),
        sa.Column("target_entity_type", sa.String(length=48), nullable=True),
        sa.Column("target_entity_id", sa.UUID(), nullable=True),
        sa.Column("integration_id", sa.UUID(), nullable=True),
        sa.Column(
            "payload_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'PENDING'"),
            nullable=False,
        ),
        sa.Column("dismiss_reason", sa.String(length=48), nullable=True),
        sa.Column("dismiss_note", sa.Text(), nullable=True),
        sa.Column("cooldown_days", sa.Integer(), nullable=True),
        sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("snoozed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_acted_by_user_id", sa.UUID(), nullable=True),
        sa.Column("last_acted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_di_branch",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_di_integration",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "last_acted_by_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_di_last_acted_by_user",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_decision_items_tenant_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "branch_id",
            "fingerprint_key",
            name="uq_decision_items_fingerprint",
        ),
        sa.CheckConstraint("btrim(decision_type) <> ''", name="ck_di_decision_type_nonempty"),
        sa.CheckConstraint("btrim(fingerprint_key) <> ''", name="ck_di_fingerprint_nonempty"),
        sa.CheckConstraint("btrim(evidence_hash) <> ''", name="ck_di_evidence_hash_nonempty"),
        sa.CheckConstraint("btrim(title_ar) <> ''", name="ck_di_title_ar_nonempty"),
        sa.CheckConstraint("btrim(summary_ar) <> ''", name="ck_di_summary_ar_nonempty"),
        sa.CheckConstraint("btrim(source_type) <> ''", name="ck_di_source_type_nonempty"),
        sa.CheckConstraint(
            "jsonb_typeof(payload_json) = 'object'",
            name="ck_di_payload_object",
        ),
        sa.CheckConstraint(f"status IN {_DECISION_STATUSES_SQL}", name="ck_di_status"),
        sa.CheckConstraint(
            f"dismiss_reason IS NULL OR dismiss_reason IN {_DISMISS_REASONS_SQL}",
            name="ck_di_dismiss_reason",
        ),
        sa.CheckConstraint(
            "status <> 'DISMISSED' OR dismiss_reason IS NOT NULL",
            name="ck_di_dismiss_requires_reason",
        ),
        sa.CheckConstraint(
            "cooldown_days IS NULL OR (cooldown_days >= 14 AND cooldown_days <= 30)",
            name="ck_di_cooldown_days_bounds",
        ),
    )
    op.create_index("ix_decision_items_tenant_id", "decision_items", ["tenant_id"])
    op.create_index(
        "idx_decision_items_queue",
        "decision_items",
        ["tenant_id", "branch_id", "status", "cooldown_until"],
    )

    # 5. decision_audit_events (`append-only`)
    op.create_table(
        "decision_audit_events",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("decision_item_id", sa.UUID(), nullable=False),
        sa.Column("actor_user_id", sa.UUID(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("from_status", sa.String(length=32), nullable=True),
        sa.Column("to_status", sa.String(length=32), nullable=False),
        sa.Column("dismiss_reason", sa.String(length=48), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("cooldown_days", sa.Integer(), nullable=True),
        sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "decision_item_id"],
            ["decision_items.tenant_id", "decision_items.id"],
            name="fk_dae_decision_item",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "actor_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_dae_actor_user",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("btrim(action) <> ''", name="ck_dae_action_nonempty"),
        sa.CheckConstraint(
            f"from_status IS NULL OR from_status IN {_DECISION_STATUSES_SQL}",
            name="ck_dae_from_status",
        ),
        sa.CheckConstraint(f"to_status IN {_DECISION_STATUSES_SQL}", name="ck_dae_to_status"),
        sa.CheckConstraint(
            f"dismiss_reason IS NULL OR dismiss_reason IN {_DISMISS_REASONS_SQL}",
            name="ck_dae_dismiss_reason",
        ),
        sa.CheckConstraint(
            "cooldown_days IS NULL OR (cooldown_days >= 14 AND cooldown_days <= 30)",
            name="ck_dae_cooldown_days_bounds",
        ),
    )
    op.create_index(
        "ix_decision_audit_events_tenant_id",
        "decision_audit_events",
        ["tenant_id"],
    )
    op.create_index(
        "idx_dae_tenant_decision_time",
        "decision_audit_events",
        ["tenant_id", "decision_item_id", sa.text("created_at DESC")],
    )

    # Append-only trigger pinned with `SET search_path = pg_catalog, public` (Migration 015 rule)
    op.execute(
        """
        CREATE FUNCTION public.trg_fn_dae_append_only()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            RAISE EXCEPTION 'decision_audit_events is append-only; % is forbidden.', TG_OP;
        END;
        $$;
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.trg_fn_dae_append_only() FROM PUBLIC")
    op.execute(
        """
        CREATE TRIGGER trg_dae_append_only
        BEFORE UPDATE OR DELETE ON public.decision_audit_events
        FOR EACH ROW EXECUTE FUNCTION public.trg_fn_dae_append_only()
        """
    )

    # ENABLE + FORCE RLS + least-privilege `ordura_app` grants (Migration 010 pattern)
    for tbl, grants in (
        ("partner_commission_terms", "SELECT, INSERT, UPDATE"),
        ("category_margin_defaults", "SELECT, INSERT, UPDATE"),
        ("item_unit_economics", "SELECT, INSERT, UPDATE"),
        ("decision_items", "SELECT, INSERT, UPDATE"),
        ("decision_audit_events", "SELECT, INSERT"),
    ):
        op.execute(f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{tbl} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON TABLE public.{tbl} FROM PUBLIC")
        op.execute(f"GRANT {grants} ON TABLE public.{tbl} TO ordura_app")
        op.execute(
            f"""
            CREATE POLICY {tbl}_tenant_rls ON public.{tbl}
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
                RAISE EXCEPTION 'FAIL-CLOSED 016 DOWNGRADE GUARD (F-09): Must run as ordura_migrator, got %', current_user;
            END IF;
        END $$;
        """
    )
    tables = (
        "decision_audit_events",
        "decision_items",
        "item_unit_economics",
        "category_margin_defaults",
        "partner_commission_terms",
    )
    op.execute(
        "LOCK TABLE " + ", ".join(f"public.{t}" for t in tables) + " IN ACCESS EXCLUSIVE MODE"
    )
    for tbl in tables:
        op.execute(
            f"""
            CREATE POLICY {tbl}_mig16_dg_inspect ON public.{tbl}
            FOR SELECT TO ordura_migrator
            USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
            """
        )
    op.execute("SELECT pg_catalog.set_config('ordura.migration_downgrade_inspect', 'true', true)")
    for tbl in tables:
        op.execute(
            f"""
            DO $$
            DECLARE v_cnt BIGINT;
            BEGIN
                SELECT COUNT(*) INTO v_cnt FROM public.{tbl};
                IF v_cnt > 0 THEN
                    RAISE EXCEPTION 'FAIL-CLOSED 016 DOWNGRADE: Refusing to drop non-empty table {tbl} (% rows).', v_cnt;
                END IF;
            END $$;
            """
        )
    for tbl in tables:
        op.execute(f"DROP POLICY IF EXISTS {tbl}_mig16_dg_inspect ON public.{tbl}")
        op.execute(f"DROP POLICY IF EXISTS {tbl}_tenant_rls ON public.{tbl}")
        op.execute(f"REVOKE ALL ON TABLE public.{tbl} FROM ordura_app")

    op.execute("DROP TRIGGER IF EXISTS trg_dae_append_only ON public.decision_audit_events")
    op.execute("DROP FUNCTION IF EXISTS public.trg_fn_dae_append_only()")

    op.drop_index("idx_dae_tenant_decision_time", table_name="decision_audit_events")
    op.drop_index("ix_decision_audit_events_tenant_id", table_name="decision_audit_events")
    op.drop_table("decision_audit_events")

    op.drop_index("idx_decision_items_queue", table_name="decision_items")
    op.drop_index("ix_decision_items_tenant_id", table_name="decision_items")
    op.drop_table("decision_items")

    op.drop_index("ix_item_unit_economics_tenant_id", table_name="item_unit_economics")
    op.drop_table("item_unit_economics")

    op.drop_index("ix_category_margin_defaults_tenant_id", table_name="category_margin_defaults")
    op.drop_table("category_margin_defaults")

    op.drop_index("idx_pct_tenant_integration_effective", table_name="partner_commission_terms")
    op.drop_index("ix_partner_commission_terms_tenant_id", table_name="partner_commission_terms")
    op.drop_table("partner_commission_terms")
