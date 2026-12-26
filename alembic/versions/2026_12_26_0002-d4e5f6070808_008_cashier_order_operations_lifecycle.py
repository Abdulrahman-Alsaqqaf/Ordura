"""008_cashier_order_operations_lifecycle

Revision ID: d4e5f6070808
Revises: c3d4e5f60707
Create Date: 2026-12-26 00:02:00.000000

ORDURA Product Slice S2 (`ADR-008`): Decoupled Restaurant Order Operations Lifecycle
(`PENDING_RESTAURANT -> ACCEPTED -> PREPARING -> READY_FOR_PICKUP -> HANDED_TO_COURIER`,
plus `REJECTED` and post-accept `CANCELLED_EXCEPTION`) with optimistic `version` locking,
append-only timeline (`order_operation_events`), `idempotency_key`, and `ENABLE + FORCE RLS`.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "d4e5f6070808"
down_revision: Union[str, Sequence[str], None] = "c3d4e5f60707"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OPERATIONAL_STATUS_SQL_TUPLE = (
    "('PENDING_RESTAURANT', 'ACCEPTED', 'PREPARING', 'READY_FOR_PICKUP', "
    "'HANDED_TO_COURIER', 'REJECTED', 'CANCELLED_EXCEPTION')"
)


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 008 GUARD (F-09): Upgrade must run as ordura_migrator, got %', current_user;
            END IF;
            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';
            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 008 GUARD (F-09): Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;
        END $$;
        """
    )

    op.create_table(
        "order_operations_states",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("branch_id", sa.UUID(), nullable=False),
        sa.Column(
            "operational_status",
            sa.String(length=32),
            server_default=sa.text("'PENDING_RESTAURANT'"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("accept_deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("preparing_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("handed_to_courier_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_exception_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("last_actor_user_id", sa.UUID(), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["orders.tenant_id", "orders.id"],
            name="fk_oos_order",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_oos_branch",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "order_id", name="uq_oos_tenant_order"),
        sa.CheckConstraint(
            f"operational_status IN {OPERATIONAL_STATUS_SQL_TUPLE}",
            name="ck_oos_status_values",
        ),
        sa.CheckConstraint("version >= 1", name="ck_oos_version_pos"),
        sa.CheckConstraint(
            "(operational_status NOT IN ('REJECTED', 'CANCELLED_EXCEPTION')) "
            "OR (reason IS NOT NULL AND btrim(reason) <> '')",
            name="ck_oos_reason_required_on_cancel_reject",
        ),
    )
    op.create_index("ix_order_operations_states_tenant_id", "order_operations_states", ["tenant_id"])
    op.create_index(
        "idx_oos_queue_lookup",
        "order_operations_states",
        ["tenant_id", "branch_id", "operational_status", "accept_deadline_at"],
    )

    op.create_table(
        "order_operation_events",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("branch_id", sa.UUID(), nullable=False),
        sa.Column("from_status", sa.String(length=32), nullable=True),
        sa.Column("to_status", sa.String(length=32), nullable=False),
        sa.Column("actor_user_id", sa.UUID(), nullable=True),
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
            ["tenant_id", "order_id"],
            ["orders.tenant_id", "orders.id"],
            name="fk_ooe_order",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_ooe_branch",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            f"to_status IN {OPERATIONAL_STATUS_SQL_TUPLE}",
            name="ck_ooe_to_status_values",
        ),
        sa.CheckConstraint(
            f"from_status IS NULL OR from_status IN {OPERATIONAL_STATUS_SQL_TUPLE}",
            name="ck_ooe_from_status_values",
        ),
        sa.CheckConstraint("version_after >= 1", name="ck_ooe_version_after_pos"),
        sa.CheckConstraint(
            "(to_status NOT IN ('REJECTED', 'CANCELLED_EXCEPTION')) "
            "OR (reason IS NOT NULL AND btrim(reason) <> '')",
            name="ck_ooe_reason_required_on_cancel_reject",
        ),
    )
    op.create_index("ix_order_operation_events_tenant_id", "order_operation_events", ["tenant_id"])
    op.create_index(
        "uq_ooe_idempotency_key",
        "order_operation_events",
        ["tenant_id", "order_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "idx_ooe_order_timeline",
        "order_operation_events",
        ["tenant_id", "order_id", "occurred_at", "id"],
    )

    # Append-only immutability trigger on order_operation_events
    op.execute(
        """
        CREATE FUNCTION public.trg_fn_ooe_append_only()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'order_operation_events is append-only; % is forbidden.', TG_OP;
        END;
        $$;
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.trg_fn_ooe_append_only() FROM PUBLIC")
    op.execute(
        """
        CREATE TRIGGER trg_ooe_append_only
        BEFORE UPDATE OR DELETE ON public.order_operation_events
        FOR EACH ROW EXECUTE FUNCTION public.trg_fn_ooe_append_only()
        """
    )

    # ENABLE + FORCE RLS and least-privilege grants (worker roles get ZERO access)
    op.execute("ALTER TABLE public.order_operations_states ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.order_operations_states FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.order_operation_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.order_operation_events FORCE ROW LEVEL SECURITY")

    op.execute("REVOKE ALL ON TABLE public.order_operations_states FROM PUBLIC")
    op.execute("REVOKE ALL ON TABLE public.order_operation_events FROM PUBLIC")
    op.execute("GRANT SELECT, INSERT, UPDATE ON TABLE public.order_operations_states TO ordura_app")
    op.execute("GRANT SELECT, INSERT ON TABLE public.order_operation_events TO ordura_app")

    op.execute(
        """
        CREATE POLICY oos_tenant_rls ON public.order_operations_states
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
    op.execute(
        """
        CREATE POLICY ooe_tenant_rls ON public.order_operation_events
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
                RAISE EXCEPTION 'FAIL-CLOSED 008 DOWNGRADE GUARD (F-09): Must run as ordura_migrator, got %', current_user;
            END IF;
        END $$;
        """
    )
    op.execute("LOCK TABLE public.order_operation_events, public.order_operations_states IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """
        CREATE POLICY oos_migrator_downgrade_inspect_rls ON public.order_operations_states
        FOR SELECT TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
        """
    )
    op.execute(
        """
        CREATE POLICY ooe_migrator_downgrade_inspect_rls ON public.order_operation_events
        FOR SELECT TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
        """
    )
    op.execute("SELECT pg_catalog.set_config('ordura.migration_downgrade_inspect', 'true', true)")
    op.execute(
        """
        DO $$
        DECLARE
            v_oos BIGINT;
            v_ooe BIGINT;
        BEGIN
            SELECT COUNT(*) INTO v_oos FROM public.order_operations_states;
            SELECT COUNT(*) INTO v_ooe FROM public.order_operation_events;
            IF v_oos > 0 OR v_ooe > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 008 DOWNGRADE: Refusing to drop non-empty ops tables (states=%, events=%).', v_oos, v_ooe;
            END IF;
        END $$;
        """
    )
    op.execute("DROP POLICY IF EXISTS ooe_migrator_downgrade_inspect_rls ON public.order_operation_events")
    op.execute("DROP POLICY IF EXISTS oos_migrator_downgrade_inspect_rls ON public.order_operations_states")
    op.execute("DROP POLICY IF EXISTS ooe_tenant_rls ON public.order_operation_events")
    op.execute("DROP POLICY IF EXISTS oos_tenant_rls ON public.order_operations_states")
    op.execute("DROP TRIGGER IF EXISTS trg_ooe_append_only ON public.order_operation_events")
    op.execute("DROP FUNCTION IF EXISTS public.trg_fn_ooe_append_only()")
    op.drop_index("idx_ooe_order_timeline", table_name="order_operation_events")
    op.drop_index("uq_ooe_idempotency_key", table_name="order_operation_events")
    op.drop_index("ix_order_operation_events_tenant_id", table_name="order_operation_events")
    op.drop_table("order_operation_events")
    op.drop_index("idx_oos_queue_lookup", table_name="order_operations_states")
    op.drop_index("ix_order_operations_states_tenant_id", table_name="order_operations_states")
    op.drop_table("order_operations_states")
