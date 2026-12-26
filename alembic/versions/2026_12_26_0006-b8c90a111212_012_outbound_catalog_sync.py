"""012_outbound_catalog_sync

Revision ID: b8c90a111212
Revises: a7b809101111
Create Date: 2026-12-26 00:06:00.000000

ORDURA Product Slice S6 (`ADR-007` — Outbound Catalog Synchronization):
- `outbound_sync_events`: Transactional Outbox with `idempotency_key`, `correlation_id`,
  `catalog_version`, lease columns, sanitized error info, and partner ACK outcome.
- `partner_sync_states`: authoritative per `(tenant_id, integration_id, entity_type, entity_id)`
  status, `local_version`, `partner_confirmed_version`, last success, last error.
- `partner_circuit_breakers`: durable shared Circuit Breaker (`CLOSED | OPEN | HALF_OPEN`).
- `partner_sync_reconciliation_runs`: append-only Reconciliation audit records.
- Replaces `ck_mipp_sync_status` on `menu_item_partner_prices` to permit all S6 statuses.
- `ENABLE + FORCE RLS` on all 4 tables; `ordura_app` strictly single-tenant fail-closed (no DELETE);
  `ordura_worker_queue` granted strictly outbox/state/circuit-breaker access (zero business tables).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "b8c90a111212"
down_revision: Union[str, Sequence[str], None] = "a7b809101111"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SYNC_STATUS_S6 = "('PENDING', 'PROCESSING', 'SYNCED', 'RETRYING', 'FAILED', 'UNMAPPED', 'SUPERSEDED')"
_MIPP_STATUS_S6 = (
    "('LOCAL_SAVED', 'PENDING', 'PROCESSING', 'SYNCED', 'RETRYING', 'FAILED', 'UNMAPPED', 'SUPERSEDED')"
)
_ENTITY_TYPES = "('MENU_ITEM', 'PARTNER_PRICE', 'AVAILABILITY', 'PROMOTION')"
_OPERATIONS = (
    "('ITEM_UPSERT', 'PRICE_UPDATE', 'AVAILABILITY_UPDATE', 'PROMOTION_UPSERT', 'PROMOTION_EXPIRE')"
)


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 012 GUARD (F-09): Upgrade must run as ordura_migrator, got %', current_user;
            END IF;
            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';
            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 012 GUARD (F-09): Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;
        END $$;
        """
    )

    op.create_table(
        "outbound_sync_events",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("branch_id", sa.UUID(), nullable=True),
        sa.Column("integration_id", sa.UUID(), nullable=False),
        sa.Column("source_code", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.UUID(), nullable=False),
        sa.Column("operation", sa.String(length=32), nullable=False),
        sa.Column("catalog_version", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("correlation_id", sa.String(length=128), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("sync_status", sa.String(length=24), server_default=sa.text("'PENDING'"), nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("5"), nullable=False),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("locked_by", sa.String(length=128), nullable=True),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_http_status", sa.Integer(), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column("partner_ack_outcome", sa.String(length=48), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("superseded_by_event_id", sa.UUID(), nullable=True),
        sa.Column("created_by_user_id", sa.UUID(), nullable=True),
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
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_ose_branch",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_ose_integration",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "integration_id", "idempotency_key", name="uq_ose_idempotency"),
        sa.CheckConstraint(f"entity_type IN {_ENTITY_TYPES}", name="ck_ose_entity_type"),
        sa.CheckConstraint(f"operation IN {_OPERATIONS}", name="ck_ose_operation"),
        sa.CheckConstraint(f"sync_status IN {_SYNC_STATUS_S6}", name="ck_ose_sync_status"),
        sa.CheckConstraint("catalog_version >= 1", name="ck_ose_version_pos"),
        sa.CheckConstraint("attempt_count >= 0", name="ck_ose_attempt_nonneg"),
        sa.CheckConstraint("max_attempts >= 1", name="ck_ose_max_attempts_pos"),
        sa.CheckConstraint("btrim(idempotency_key) <> ''", name="ck_ose_idem_nonempty"),
        sa.CheckConstraint("btrim(correlation_id) <> ''", name="ck_ose_corr_nonempty"),
    )
    op.create_index("ix_outbound_sync_events_tenant_id", "outbound_sync_events", ["tenant_id"])
    op.create_index(
        "idx_ose_claim_due",
        "outbound_sync_events",
        ["sync_status", "next_attempt_at", "locked_until"],
    )
    op.create_index(
        "idx_ose_entity_version",
        "outbound_sync_events",
        ["tenant_id", "integration_id", "entity_type", "entity_id", sa.text("catalog_version DESC")],
    )
    op.create_index(
        "idx_ose_tenant_created",
        "outbound_sync_events",
        ["tenant_id", sa.text("created_at DESC")],
    )

    op.create_table(
        "partner_sync_states",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("integration_id", sa.UUID(), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.UUID(), nullable=False),
        sa.Column("sync_status", sa.String(length=24), server_default=sa.text("'PENDING'"), nullable=False),
        sa.Column("local_version", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("partner_confirmed_version", sa.BigInteger(), nullable=True),
        sa.Column("last_event_id", sa.UUID(), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_http_status", sa.Integer(), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_pss_integration",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "integration_id", "entity_type", "entity_id", name="uq_pss_entity_key"
        ),
        sa.CheckConstraint(f"entity_type IN {_ENTITY_TYPES}", name="ck_pss_entity_type"),
        sa.CheckConstraint(f"sync_status IN {_SYNC_STATUS_S6}", name="ck_pss_sync_status"),
        sa.CheckConstraint("local_version >= 1", name="ck_pss_local_ver_pos"),
        sa.CheckConstraint(
            "partner_confirmed_version IS NULL OR partner_confirmed_version >= 1",
            name="ck_pss_confirmed_ver_pos",
        ),
    )
    op.create_index("ix_partner_sync_states_tenant_id", "partner_sync_states", ["tenant_id"])
    op.create_index(
        "idx_pss_tenant_integration",
        "partner_sync_states",
        ["tenant_id", "integration_id", "sync_status"],
    )

    op.create_table(
        "partner_circuit_breakers",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("integration_id", sa.UUID(), nullable=False),
        sa.Column("state", sa.String(length=16), server_default=sa.text("'CLOSED'"), nullable=False),
        sa.Column("consecutive_failures", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("failure_threshold", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("recovery_timeout_seconds", sa.Integer(), server_default=sa.text("30"), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("open_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("half_open_probe_in_flight", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_pcb_integration",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "integration_id", name="uq_pcb_tenant_integration"),
        sa.CheckConstraint("state IN ('CLOSED', 'OPEN', 'HALF_OPEN')", name="ck_pcb_state"),
        sa.CheckConstraint("consecutive_failures >= 0", name="ck_pcb_failures_nonneg"),
        sa.CheckConstraint("failure_threshold >= 1", name="ck_pcb_threshold_pos"),
        sa.CheckConstraint("recovery_timeout_seconds >= 1", name="ck_pcb_recovery_pos"),
    )
    op.create_index("ix_partner_circuit_breakers_tenant_id", "partner_circuit_breakers", ["tenant_id"])

    op.create_table(
        "partner_sync_reconciliation_runs",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("integration_id", sa.UUID(), nullable=False),
        sa.Column("triggered_by_user_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("checked_items_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("drifted_items_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("checked_promotions_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("drifted_promotions_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "drifts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_psrr_integration",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("status IN ('COMPLETED', 'PARTIAL', 'FAILED')", name="ck_psrr_status"),
        sa.CheckConstraint("checked_items_count >= 0", name="ck_psrr_chk_items_nonneg"),
        sa.CheckConstraint("drifted_items_count >= 0", name="ck_psrr_drf_items_nonneg"),
        sa.CheckConstraint("checked_promotions_count >= 0", name="ck_psrr_chk_promos_nonneg"),
        sa.CheckConstraint("drifted_promotions_count >= 0", name="ck_psrr_drf_promos_nonneg"),
    )
    op.create_index(
        "ix_partner_sync_reconciliation_runs_tenant_id",
        "partner_sync_reconciliation_runs",
        ["tenant_id"],
    )
    op.create_index(
        "idx_psrr_tenant_created",
        "partner_sync_reconciliation_runs",
        ["tenant_id", sa.text("created_at DESC")],
    )

    # Expand ck_mipp_sync_status on menu_item_partner_prices without touching Migration 010
    op.drop_constraint("ck_mipp_sync_status", "menu_item_partner_prices", type_="check")
    op.create_check_constraint(
        "ck_mipp_sync_status",
        "menu_item_partner_prices",
        f"sync_status IN {_MIPP_STATUS_S6}",
    )

    # ENABLE + FORCE RLS + strict least-privilege grants
    for tbl in (
        "outbound_sync_events",
        "partner_sync_states",
        "partner_circuit_breakers",
        "partner_sync_reconciliation_runs",
    ):
        op.execute(f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{tbl} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON public.{tbl} FROM PUBLIC")
        op.execute(
            f"""
            CREATE POLICY {tbl}_tenant_rls ON public.{tbl}
            FOR ALL TO ordura_app
            USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid)
            WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid)
            """
        )

    op.execute("GRANT SELECT, INSERT, UPDATE ON public.outbound_sync_events TO ordura_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.partner_sync_states TO ordura_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.partner_circuit_breakers TO ordura_app")
    op.execute("GRANT SELECT, INSERT ON public.partner_sync_reconciliation_runs TO ordura_app")

    # Dedicated background queue worker access strictly on the 3 sync coordination tables
    # (ZERO grants on business tables, ZERO DELETE, ZERO ordura_app bypass!)
    for tbl in ("outbound_sync_events", "partner_sync_states", "partner_circuit_breakers"):
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON public.{tbl} TO ordura_worker_queue")
        op.execute(
            f"""
            CREATE POLICY {tbl}_worker_queue_rls ON public.{tbl}
            FOR ALL TO ordura_worker_queue
            USING (true)
            WITH CHECK (true)
            """
        )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 012 DOWNGRADE GUARD (F-09): Must run as ordura_migrator, got %', current_user;
            END IF;
        END $$;
        """
    )
    tables = (
        "partner_sync_reconciliation_runs",
        "partner_circuit_breakers",
        "partner_sync_states",
        "outbound_sync_events",
    )
    op.execute("LOCK TABLE " + ", ".join(f"public.{t}" for t in tables) + " IN ACCESS EXCLUSIVE MODE")
    for tbl in tables:
        op.execute(
            f"""
            CREATE POLICY {tbl}_mig_dg_inspect ON public.{tbl}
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
                    RAISE EXCEPTION 'FAIL-CLOSED 012 DOWNGRADE: Refusing to drop non-empty table {tbl} (% rows).', v_cnt;
                END IF;
            END $$;
            """
        )

    # Restore Migration 010 ck_mipp_sync_status fail-closed
    op.execute(
        """
        CREATE POLICY mipp_mig12_dg_inspect ON public.menu_item_partner_prices
        FOR SELECT TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
        """
    )
    op.execute(
        """
        DO $$
        DECLARE v_bad BIGINT;
        BEGIN
            SELECT COUNT(*) INTO v_bad FROM public.menu_item_partner_prices
            WHERE sync_status NOT IN ('LOCAL_SAVED', 'UNMAPPED');
            IF v_bad > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 012 DOWNGRADE: menu_item_partner_prices has % rows with S6 sync_status.', v_bad;
            END IF;
        END $$;
        """
    )
    op.execute("DROP POLICY IF EXISTS mipp_mig12_dg_inspect ON public.menu_item_partner_prices")
    op.drop_constraint("ck_mipp_sync_status", "menu_item_partner_prices", type_="check")
    op.create_check_constraint(
        "ck_mipp_sync_status",
        "menu_item_partner_prices",
        "sync_status IN ('LOCAL_SAVED', 'UNMAPPED')",
    )

    for tbl in ("outbound_sync_events", "partner_sync_states", "partner_circuit_breakers"):
        op.execute(f"DROP POLICY IF EXISTS {tbl}_worker_queue_rls ON public.{tbl}")
        op.execute(f"REVOKE ALL ON public.{tbl} FROM ordura_worker_queue")

    for tbl in tables:
        op.execute(f"DROP POLICY IF EXISTS {tbl}_mig_dg_inspect ON public.{tbl}")
        op.execute(f"DROP POLICY IF EXISTS {tbl}_tenant_rls ON public.{tbl}")
        op.execute(f"REVOKE ALL ON public.{tbl} FROM ordura_app")

    op.drop_index("idx_psrr_tenant_created", table_name="partner_sync_reconciliation_runs")
    op.drop_index("ix_partner_sync_reconciliation_runs_tenant_id", table_name="partner_sync_reconciliation_runs")
    op.drop_table("partner_sync_reconciliation_runs")

    op.drop_index("ix_partner_circuit_breakers_tenant_id", table_name="partner_circuit_breakers")
    op.drop_table("partner_circuit_breakers")

    op.drop_index("idx_pss_tenant_integration", table_name="partner_sync_states")
    op.drop_index("ix_partner_sync_states_tenant_id", table_name="partner_sync_states")
    op.drop_table("partner_sync_states")

    op.drop_index("idx_ose_tenant_created", table_name="outbound_sync_events")
    op.drop_index("idx_ose_entity_version", table_name="outbound_sync_events")
    op.drop_index("idx_ose_claim_due", table_name="outbound_sync_events")
    op.drop_index("ix_outbound_sync_events_tenant_id", table_name="outbound_sync_events")
    op.drop_table("outbound_sync_events")
