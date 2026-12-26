"""013_order_status_outbox_and_catalog_metadata

Revision ID: c9d01b221313
Revises: b8c90a111212
Create Date: 2026-12-26 19:25:00.000000

ORDURA S7.1 Remediation:
1. Durable Order Status Outbox: widens `outbound_sync_events` (`ck_ose_entity_type`,
   `ck_ose_operation`) and `partner_sync_states` (`ck_pss_entity_type`) to accept
   `'ORDER_STATUS'` / `'ORDER_STATUS_UPDATE'` so Cashier operational status transitions
   persist atomically in the same DB transaction as `order_operations_state` and flush
   via `outbound_sync_worker.py` with retry, exponential backoff + jitter, monotonic
   version ordering, Circuit Breaker, Dead Letter, and manual retry.
2. Central Catalog Display Metadata Ownership: creates `menu_item_display_metadata`
   (1-to-1 extension of `menu_items`, keeping `menu_items` at 16 columns so Migration 005
   column-level grants and `MenuItemDTO` stay untouched) owning `image_url`, `is_popular`,
   and `modifiers_json` under `ENABLE + FORCE RLS` + Composite FK.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "c9d01b221313"
down_revision: Union[str, Sequence[str], None] = "b8c90a111212"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ENTITY_TYPES_V12 = "('MENU_ITEM', 'PARTNER_PRICE', 'AVAILABILITY', 'PROMOTION')"
_ENTITY_TYPES_V13 = "('MENU_ITEM', 'PARTNER_PRICE', 'AVAILABILITY', 'PROMOTION', 'ORDER_STATUS')"
_OPERATIONS_V12 = (
    "('ITEM_UPSERT', 'PRICE_UPDATE', 'AVAILABILITY_UPDATE', 'PROMOTION_UPSERT', 'PROMOTION_EXPIRE')"
)
_OPERATIONS_V13 = (
    "('ITEM_UPSERT', 'PRICE_UPDATE', 'AVAILABILITY_UPDATE', "
    "'PROMOTION_UPSERT', 'PROMOTION_EXPIRE', 'ORDER_STATUS_UPDATE')"
)


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 013 GUARD (F-09): Upgrade must run as ordura_migrator, got %', current_user;
            END IF;
            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';
            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 013 GUARD (F-09): Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;
        END $$;
        """
    )

    # 1. Widen Outbox CHECK constraints for durable ORDER_STATUS outbound events
    op.drop_constraint("ck_ose_entity_type", "outbound_sync_events", type_="check")
    op.create_check_constraint(
        "ck_ose_entity_type",
        "outbound_sync_events",
        f"entity_type IN {_ENTITY_TYPES_V13}",
    )

    op.drop_constraint("ck_ose_operation", "outbound_sync_events", type_="check")
    op.create_check_constraint(
        "ck_ose_operation",
        "outbound_sync_events",
        f"operation IN {_OPERATIONS_V13}",
    )

    op.drop_constraint("ck_pss_entity_type", "partner_sync_states", type_="check")
    op.create_check_constraint(
        "ck_pss_entity_type",
        "partner_sync_states",
        f"entity_type IN {_ENTITY_TYPES_V13}",
    )

    # 2. Central catalog display metadata table (`image_url`, `is_popular`, `modifiers_json`)
    op.create_table(
        "menu_item_display_metadata",
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("menu_item_id", sa.UUID(), nullable=False),
        sa.Column("image_url", sa.String(length=500), nullable=True),
        sa.Column("is_popular", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "modifiers_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("updated_by_user_id", sa.UUID(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "menu_item_id"],
            ["menu_items.tenant_id", "menu_items.id"],
            name="fk_midm_menu_item",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("tenant_id", "menu_item_id", name="pk_menu_item_display_metadata"),
        sa.CheckConstraint(
            "image_url IS NULL OR btrim(image_url) <> ''",
            name="ck_midm_image_url_nonempty",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(modifiers_json) = 'array'",
            name="ck_midm_modifiers_array",
        ),
    )

    op.execute("ALTER TABLE public.menu_item_display_metadata ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.menu_item_display_metadata FORCE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.menu_item_display_metadata FROM PUBLIC")
    op.execute(
        """
        CREATE POLICY menu_item_display_metadata_tenant_rls ON public.menu_item_display_metadata
        FOR ALL TO ordura_app
        USING (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid)
        WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid)
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.menu_item_display_metadata TO ordura_app")


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 013 DOWNGRADE GUARD (F-09): Must run as ordura_migrator, got %', current_user;
            END IF;
        END $$;
        """
    )

    op.execute(
        "LOCK TABLE public.menu_item_display_metadata, public.outbound_sync_events, public.partner_sync_states IN ACCESS EXCLUSIVE MODE"
    )
    for tbl in (
        "menu_item_display_metadata",
        "outbound_sync_events",
        "partner_sync_states",
    ):
        op.execute(
            f"""
            CREATE POLICY {tbl}_mig13_dg_inspect ON public.{tbl}
            FOR SELECT TO ordura_migrator
            USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
            """
        )
    op.execute("SELECT pg_catalog.set_config('ordura.migration_downgrade_inspect', 'true', true)")

    op.execute(
        """
        DO $$
        DECLARE
            v_midm BIGINT;
            v_ose BIGINT;
            v_pss BIGINT;
        BEGIN
            SELECT COUNT(*) INTO v_midm FROM public.menu_item_display_metadata;
            IF v_midm > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 013 DOWNGRADE: menu_item_display_metadata is non-empty (% rows).', v_midm;
            END IF;
            SELECT COUNT(*) INTO v_ose FROM public.outbound_sync_events
            WHERE entity_type = 'ORDER_STATUS' OR operation = 'ORDER_STATUS_UPDATE';
            IF v_ose > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 013 DOWNGRADE: outbound_sync_events contains % ORDER_STATUS rows.', v_ose;
            END IF;
            SELECT COUNT(*) INTO v_pss FROM public.partner_sync_states
            WHERE entity_type = 'ORDER_STATUS';
            IF v_pss > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 013 DOWNGRADE: partner_sync_states contains % ORDER_STATUS rows.', v_pss;
            END IF;
        END $$;
        """
    )

    for tbl in ("outbound_sync_events", "partner_sync_states"):
        op.execute(f"DROP POLICY IF EXISTS {tbl}_mig13_dg_inspect ON public.{tbl}")

    op.execute("DROP POLICY IF EXISTS menu_item_display_metadata_mig13_dg_inspect ON public.menu_item_display_metadata")
    op.execute("DROP POLICY IF EXISTS menu_item_display_metadata_tenant_rls ON public.menu_item_display_metadata")
    op.execute("REVOKE ALL ON public.menu_item_display_metadata FROM ordura_app")
    op.drop_table("menu_item_display_metadata")

    op.drop_constraint("ck_pss_entity_type", "partner_sync_states", type_="check")
    op.create_check_constraint(
        "ck_pss_entity_type",
        "partner_sync_states",
        f"entity_type IN {_ENTITY_TYPES_V12}",
    )

    op.drop_constraint("ck_ose_operation", "outbound_sync_events", type_="check")
    op.create_check_constraint(
        "ck_ose_operation",
        "outbound_sync_events",
        f"operation IN {_OPERATIONS_V12}",
    )

    op.drop_constraint("ck_ose_entity_type", "outbound_sync_events", type_="check")
    op.create_check_constraint(
        "ck_ose_entity_type",
        "outbound_sync_events",
        f"entity_type IN {_ENTITY_TYPES_V12}",
    )
