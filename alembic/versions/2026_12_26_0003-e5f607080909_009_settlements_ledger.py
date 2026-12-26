"""009_settlements_ledger

Revision ID: e5f607080909
Revises: d4e5f6070808
Create Date: 2026-12-26 00:03:00.000000

ORDURA Product Slice S4: Periodic Partner Settlements Ledger, Order Claims
(`uq_settlement_orders_active_order`), Append-Only Payments & Financial Audit Trail,
`ENABLE + FORCE RLS`, least-privilege `ordura_app` grants (ZERO worker access), and
3 new settlement permissions (`settlements.create`, `settlements.approve`,
`settlements.record_payment`) added cleanly on top of existing `settlements.read`.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "e5f607080909"
down_revision: Union[str, Sequence[str], None] = "d4e5f6070808"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SETTLEMENT_PERIOD_TYPES_SQL = "('MONTHLY', 'BIWEEKLY_15D', 'CUSTOM')"
SETTLEMENT_STATUSES_SQL = "('DRAFT', 'APPROVED', 'PARTIALLY_PAID', 'SETTLED', 'CANCELLED')"
SETTLEMENT_EVENT_TYPES_SQL = (
    "('SETTLEMENT_CREATED', 'SETTLEMENT_APPROVED', 'PAYMENT_RECORDED', 'SETTLEMENT_CANCELLED')"
)

NEW_SETTLEMENT_PERMISSIONS: tuple[tuple[str, str, str], ...] = (
    ("settlements.create", "settlements", "إنشاء مسودات التسويات وإلغاء المسودات غير المدفوعة"),
    ("settlements.approve", "settlements", "اعتماد التسويات للمدفوعات"),
    ("settlements.record_payment", "settlements", "تسجيل الدفعات الجزئية والكاملة للتسويات"),
)


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 009 GUARD (F-09): Upgrade must run as ordura_migrator, got %', current_user;
            END IF;
            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';
            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 009 GUARD (F-09): Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;
        END $$;
        """
    )

    # Seed 3 new settlement permission keys idempotently under FORCE RLS via a
    # strictly transaction-local, GUC-gated migrator policy (zero edits to Migration 007).
    op.execute(
        """
        CREATE POLICY permissions_mig_009_seed_rls ON public.permissions
        FOR ALL TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_009_seed', true) = 'true')
        WITH CHECK (pg_catalog.current_setting('ordura.migration_009_seed', true) = 'true')
        """
    )
    op.execute("SELECT pg_catalog.set_config('ordura.migration_009_seed', 'true', true)")
    for key, category, desc in NEW_SETTLEMENT_PERMISSIONS:
        safe_key = key.replace("'", "''")
        safe_cat = category.replace("'", "''")
        safe_desc = desc.replace("'", "''")
        op.execute(
            f"INSERT INTO public.permissions (key, category, description_ar) "
            f"VALUES ('{safe_key}', '{safe_cat}', '{safe_desc}') "
            f"ON CONFLICT (key) DO NOTHING"
        )
    op.execute("DROP POLICY IF EXISTS permissions_mig_009_seed_rls ON public.permissions")
    op.execute("SELECT pg_catalog.set_config('ordura.migration_009_seed', '', true)")

    op.create_table(
        "settlements",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("branch_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("integration_id", sa.UUID(), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("period_type", sa.String(length=24), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'DRAFT'"), nullable=False),
        sa.Column("orders_count", sa.Integer(), nullable=False),
        sa.Column("gross_sales_amount", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column(
            "partner_deductions_amount",
            sa.Numeric(precision=14, scale=3),
            server_default=sa.text("0.000"),
            nullable=False,
        ),
        sa.Column(
            "manual_adjustment_amount",
            sa.Numeric(precision=14, scale=3),
            server_default=sa.text("0.000"),
            nullable=False,
        ),
        sa.Column("due_amount", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column(
            "paid_amount",
            sa.Numeric(precision=14, scale=3),
            server_default=sa.text("0.000"),
            nullable=False,
        ),
        sa.Column("remaining_amount", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("difference_amount", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("created_by_user_id", sa.UUID(), nullable=False),
        sa.Column("approved_by_user_id", sa.UUID(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_reason", sa.Text(), nullable=True),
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
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_id"], ["delivery_partners.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_settlements_branch",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id", "integration_id"],
            ["integrations.tenant_id", "integrations.source_id", "integrations.id"],
            name="fk_settlements_integration",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_settlements_tenant_id"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_settlements_currency_iso"),
        sa.CheckConstraint(
            f"period_type IN {SETTLEMENT_PERIOD_TYPES_SQL}", name="ck_settlements_period_type"
        ),
        sa.CheckConstraint("period_end > period_start", name="ck_settlements_period_range"),
        sa.CheckConstraint(f"status IN {SETTLEMENT_STATUSES_SQL}", name="ck_settlements_status"),
        sa.CheckConstraint("orders_count > 0", name="ck_settlements_orders_count_pos"),
        sa.CheckConstraint("gross_sales_amount >= 0", name="ck_settlements_gross_nonneg"),
        sa.CheckConstraint("partner_deductions_amount >= 0", name="ck_settlements_deductions_nonneg"),
        sa.CheckConstraint("due_amount >= 0", name="ck_settlements_due_nonneg"),
        sa.CheckConstraint(
            "paid_amount >= 0 AND paid_amount <= due_amount", name="ck_settlements_paid_bounds"
        ),
        sa.CheckConstraint(
            "due_amount = gross_sales_amount - partner_deductions_amount + manual_adjustment_amount",
            name="ck_settlements_due_equation",
        ),
        sa.CheckConstraint(
            "remaining_amount = due_amount - paid_amount",
            name="ck_settlements_remaining_equation",
        ),
        sa.CheckConstraint(
            "difference_amount = due_amount - gross_sales_amount",
            name="ck_settlements_diff_equation",
        ),
        sa.CheckConstraint("version >= 1", name="ck_settlements_version_pos"),
        sa.CheckConstraint(
            "(status <> 'CANCELLED') OR (cancel_reason IS NOT NULL AND btrim(cancel_reason) <> '')",
            name="ck_settlements_cancel_reason",
        ),
        sa.CheckConstraint(
            "(status <> 'CANCELLED') OR (paid_amount = 0)",
            name="ck_settlements_cancel_unpaid_only",
        ),
    )
    op.create_index("ix_settlements_tenant_id", "settlements", ["tenant_id"])
    op.create_index(
        "uq_settlements_idempotency_key",
        "settlements",
        ["tenant_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "idx_settlements_lookup",
        "settlements",
        ["tenant_id", "branch_id", "integration_id", sa.text("period_start DESC")],
    )

    op.create_table(
        "settlement_orders",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("settlement_id", sa.UUID(), nullable=False),
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("branch_id", sa.UUID(), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("order_external_id", sa.String(length=128), nullable=False),
        sa.Column("order_total_amount", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("handed_to_courier_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "settlement_id"],
            ["settlements.tenant_id", "settlements.id"],
            name="fk_so_settlement",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["orders.tenant_id", "orders.id"],
            name="fk_so_order",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_so_branch",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("settlement_id", "order_id", name="uq_so_settlement_order"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_so_currency_iso"),
        sa.CheckConstraint("order_total_amount >= 0", name="ck_so_amount_nonneg"),
    )
    op.create_index("ix_settlement_orders_tenant_id", "settlement_orders", ["tenant_id"])
    op.create_index(
        "uq_settlement_orders_active_order",
        "settlement_orders",
        ["tenant_id", "order_id"],
        unique=True,
        postgresql_where=sa.text("is_active = true"),
    )
    op.create_index("idx_so_settlement", "settlement_orders", ["tenant_id", "settlement_id"])

    op.create_table(
        "settlement_payments",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("settlement_id", sa.UUID(), nullable=False),
        sa.Column("branch_id", sa.UUID(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("payment_reference", sa.String(length=128), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("recorded_by_user_id", sa.UUID(), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "settlement_id"],
            ["settlements.tenant_id", "settlements.id"],
            name="fk_sp_settlement",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_sp_branch",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("amount > 0", name="ck_sp_amount_pos"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_sp_currency_iso"),
    )
    op.create_index("ix_settlement_payments_tenant_id", "settlement_payments", ["tenant_id"])
    op.create_index(
        "uq_settlement_payments_idempotency",
        "settlement_payments",
        ["tenant_id", "settlement_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index("idx_sp_settlement", "settlement_payments", ["tenant_id", "settlement_id", "paid_at"])

    op.create_table(
        "settlement_audit_events",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("settlement_id", sa.UUID(), nullable=False),
        sa.Column("branch_id", sa.UUID(), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("from_status", sa.String(length=24), nullable=True),
        sa.Column("to_status", sa.String(length=24), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=3), nullable=True),
        sa.Column("actor_user_id", sa.UUID(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("version_after", sa.Integer(), nullable=False),
        sa.Column(
            "event_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "settlement_id"],
            ["settlements.tenant_id", "settlements.id"],
            name="fk_sae_settlement",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_sae_branch",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            f"event_type IN {SETTLEMENT_EVENT_TYPES_SQL}", name="ck_sae_event_type"
        ),
        sa.CheckConstraint(f"to_status IN {SETTLEMENT_STATUSES_SQL}", name="ck_sae_to_status"),
        sa.CheckConstraint(
            f"from_status IS NULL OR from_status IN {SETTLEMENT_STATUSES_SQL}",
            name="ck_sae_from_status",
        ),
        sa.CheckConstraint("version_after >= 1", name="ck_sae_version_after_pos"),
    )
    op.create_index("ix_settlement_audit_events_tenant_id", "settlement_audit_events", ["tenant_id"])
    op.create_index(
        "idx_sae_settlement_timeline",
        "settlement_audit_events",
        ["tenant_id", "settlement_id", "occurred_at", "id"],
    )

    # Append-only immutability triggers on payments and audit events
    op.execute(
        """
        CREATE FUNCTION public.trg_fn_sp_append_only()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'settlement_payments is append-only; % is forbidden.', TG_OP;
        END;
        $$;
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.trg_fn_sp_append_only() FROM PUBLIC")
    op.execute(
        """
        CREATE TRIGGER trg_sp_append_only
        BEFORE UPDATE OR DELETE ON public.settlement_payments
        FOR EACH ROW EXECUTE FUNCTION public.trg_fn_sp_append_only()
        """
    )
    op.execute(
        """
        CREATE FUNCTION public.trg_fn_sae_append_only()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'settlement_audit_events is append-only; % is forbidden.', TG_OP;
        END;
        $$;
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.trg_fn_sae_append_only() FROM PUBLIC")
    op.execute(
        """
        CREATE TRIGGER trg_sae_append_only
        BEFORE UPDATE OR DELETE ON public.settlement_audit_events
        FOR EACH ROW EXECUTE FUNCTION public.trg_fn_sae_append_only()
        """
    )

    # ENABLE + FORCE RLS and least-privilege grants (ZERO worker role access)
    for tbl, grants in (
        ("settlements", "SELECT, INSERT, UPDATE"),
        ("settlement_orders", "SELECT, INSERT, UPDATE"),
        ("settlement_payments", "SELECT, INSERT"),
        ("settlement_audit_events", "SELECT, INSERT"),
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
                RAISE EXCEPTION 'FAIL-CLOSED 009 DOWNGRADE GUARD (F-09): Must run as ordura_migrator, got %', current_user;
            END IF;
        END $$;
        """
    )
    op.execute(
        "LOCK TABLE public.settlement_audit_events, public.settlement_payments, "
        "public.settlement_orders, public.settlements IN ACCESS EXCLUSIVE MODE"
    )
    for tbl in ("settlements", "settlement_orders", "settlement_payments", "settlement_audit_events"):
        op.execute(
            f"""
            CREATE POLICY {tbl}_mig_dg_inspect ON public.{tbl}
            FOR SELECT TO ordura_migrator
            USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
            """
        )
    op.execute("SELECT pg_catalog.set_config('ordura.migration_downgrade_inspect', 'true', true)")
    op.execute(
        """
        DO $$
        DECLARE
            v_s BIGINT;
            v_so BIGINT;
            v_sp BIGINT;
            v_sae BIGINT;
        BEGIN
            SELECT COUNT(*) INTO v_s FROM public.settlements;
            SELECT COUNT(*) INTO v_so FROM public.settlement_orders;
            SELECT COUNT(*) INTO v_sp FROM public.settlement_payments;
            SELECT COUNT(*) INTO v_sae FROM public.settlement_audit_events;
            IF v_s > 0 OR v_so > 0 OR v_sp > 0 OR v_sae > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 009 DOWNGRADE: Refusing to drop non-empty settlement tables (s=%, so=%, sp=%, sae=%).', v_s, v_so, v_sp, v_sae;
            END IF;
        END $$;
        """
    )
    for tbl in ("settlement_audit_events", "settlement_payments", "settlement_orders", "settlements"):
        op.execute(f"DROP POLICY IF EXISTS {tbl}_mig_dg_inspect ON public.{tbl}")
        op.execute(f"DROP POLICY IF EXISTS {tbl}_tenant_rls ON public.{tbl}")

    op.execute("DROP TRIGGER IF EXISTS trg_sae_append_only ON public.settlement_audit_events")
    op.execute("DROP FUNCTION IF EXISTS public.trg_fn_sae_append_only()")
    op.execute("DROP TRIGGER IF EXISTS trg_sp_append_only ON public.settlement_payments")
    op.execute("DROP FUNCTION IF EXISTS public.trg_fn_sp_append_only()")

    op.drop_index("idx_sae_settlement_timeline", table_name="settlement_audit_events")
    op.drop_index("ix_settlement_audit_events_tenant_id", table_name="settlement_audit_events")
    op.drop_table("settlement_audit_events")

    op.drop_index("idx_sp_settlement", table_name="settlement_payments")
    op.drop_index("uq_settlement_payments_idempotency", table_name="settlement_payments")
    op.drop_index("ix_settlement_payments_tenant_id", table_name="settlement_payments")
    op.drop_table("settlement_payments")

    op.drop_index("idx_so_settlement", table_name="settlement_orders")
    op.drop_index("uq_settlement_orders_active_order", table_name="settlement_orders")
    op.drop_index("ix_settlement_orders_tenant_id", table_name="settlement_orders")
    op.drop_table("settlement_orders")

    op.drop_index("idx_settlements_lookup", table_name="settlements")
    op.drop_index("uq_settlements_idempotency_key", table_name="settlements")
    op.drop_index("ix_settlements_tenant_id", table_name="settlements")
    op.drop_table("settlements")

    op.execute(
        """
        CREATE POLICY permissions_mig_009_seed_rls ON public.permissions
        FOR DELETE TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_009_seed', true) = 'true')
        """
    )
    op.execute("SELECT pg_catalog.set_config('ordura.migration_009_seed', 'true', true)")
    op.execute(
        "DELETE FROM public.permissions WHERE key IN "
        "('settlements.create', 'settlements.approve', 'settlements.record_payment')"
    )
    op.execute("DROP POLICY IF EXISTS permissions_mig_009_seed_rls ON public.permissions")
    op.execute("SELECT pg_catalog.set_config('ordura.migration_009_seed', '', true)")
