"""010_catalog_pricing_and_promotions

Revision ID: f6a708091010
Revises: e5f607080909
Create Date: 2026-12-26 00:04:00.000000

ORDURA Product Slice S5 (`ADR-007`):
- `menu_categories` (structured categories, backward-compatible with `menu_items.category`)
- `menu_items` extensions (`description_ar/en`, `category_id`, `base_price`, `currency='YER'`,
  `is_available` decoupled from `is_active`, `catalog_version`) + updated `ordura_app` column GRANTs
- `menu_item_partner_prices` (`Partner Override`, `sync_status` strictly `LOCAL_SAVED | UNMAPPED`)
- `promotions`, `promotion_items`, `promotion_integrations` (ZERO discount-bearer column)
- `catalog_audit_events` (`append-only` trigger `trg_cae_append_only`)
- `ENABLE + FORCE RLS` and least-privilege grants on all 6 new tables (ZERO worker writes).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f6a708091010"
down_revision: Union[str, Sequence[str], None] = "e5f607080909"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 010 GUARD (F-09): Upgrade must run as ordura_migrator, got %', current_user;
            END IF;
            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';
            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 010 GUARD (F-09): Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;
        END $$;
        """
    )

    op.create_table(
        "menu_categories",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("name_ar", sa.String(length=100), nullable=False),
        sa.Column("name_en", sa.String(length=100), nullable=True),
        sa.Column("sort_order", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_menu_categories_tenant_id"),
        sa.UniqueConstraint("tenant_id", "name_ar", name="uq_menu_categories_tenant_name_ar"),
        sa.CheckConstraint("btrim(name_ar) <> ''", name="ck_menu_categories_name_ar_nonempty"),
        sa.CheckConstraint(
            "name_en IS NULL OR btrim(name_en) <> ''",
            name="ck_menu_categories_name_en_nonempty",
        ),
    )
    op.create_index("ix_menu_categories_tenant_id", "menu_categories", ["tenant_id"])
    op.create_index(
        "idx_menu_categories_tenant_sort",
        "menu_categories",
        ["tenant_id", "is_active", "sort_order"],
    )

    # Extend menu_items backward-compatibly (default YER, base_price=0.000, is_available=true)
    op.add_column("menu_items", sa.Column("description_ar", sa.Text(), nullable=True))
    op.add_column("menu_items", sa.Column("description_en", sa.Text(), nullable=True))
    op.add_column("menu_items", sa.Column("category_id", sa.UUID(), nullable=True))
    op.add_column(
        "menu_items",
        sa.Column(
            "base_price",
            sa.Numeric(precision=14, scale=3),
            server_default=sa.text("0.000"),
            nullable=False,
        ),
    )
    op.add_column(
        "menu_items",
        sa.Column(
            "currency",
            sa.CHAR(length=3),
            server_default=sa.text("'YER'"),
            nullable=False,
        ),
    )
    op.add_column(
        "menu_items",
        sa.Column("is_available", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.add_column(
        "menu_items",
        sa.Column(
            "catalog_version",
            sa.BigInteger(),
            server_default=sa.text("1"),
            nullable=False,
        ),
    )
    op.create_foreign_key(
        "fk_menu_items_category",
        "menu_items",
        "menu_categories",
        ["tenant_id", "category_id"],
        ["tenant_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint("ck_menu_items_base_price_nonneg", "menu_items", "base_price >= 0")
    op.create_check_constraint("ck_menu_items_currency_iso", "menu_items", "currency ~ '^[A-Z]{3}$'")
    op.create_check_constraint("ck_menu_items_version_pos", "menu_items", "catalog_version >= 1")
    op.create_index("idx_menu_items_tenant_available", "menu_items", ["tenant_id", "is_available"])

    # Extend column-level GRANTs for ordura_app on new menu_items columns (zero DELETE grant)
    op.execute(
        "GRANT INSERT (description_ar, description_en, category_id, base_price, currency, is_available, catalog_version) "
        "ON public.menu_items TO ordura_app"
    )
    op.execute(
        "GRANT UPDATE (description_ar, description_en, category_id, base_price, currency, is_available, catalog_version) "
        "ON public.menu_items TO ordura_app"
    )

    op.create_table(
        "menu_item_partner_prices",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("menu_item_id", sa.UUID(), nullable=False),
        sa.Column("integration_id", sa.UUID(), nullable=False),
        sa.Column("override_price", sa.Numeric(precision=14, scale=3), nullable=True),
        sa.Column(
            "currency",
            sa.CHAR(length=3),
            server_default=sa.text("'YER'"),
            nullable=False,
        ),
        sa.Column("is_override_locked", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("is_available", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "sync_status",
            sa.String(length=24),
            server_default=sa.text("'LOCAL_SAVED'"),
            nullable=False,
        ),
        sa.Column("last_applied_base_version", sa.BigInteger(), nullable=True),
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
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "menu_item_id"],
            ["menu_items.tenant_id", "menu_items.id"],
            name="fk_mipp_menu_item",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_mipp_integration",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "menu_item_id", "integration_id", name="uq_mipp_tenant_item_integration"
        ),
        sa.CheckConstraint(
            "override_price IS NULL OR override_price >= 0", name="ck_mipp_price_nonneg"
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_mipp_currency_iso"),
        sa.CheckConstraint("sync_status IN ('LOCAL_SAVED', 'UNMAPPED')", name="ck_mipp_sync_status"),
    )
    op.create_index("ix_menu_item_partner_prices_tenant_id", "menu_item_partner_prices", ["tenant_id"])
    op.create_index(
        "idx_mipp_tenant_integration",
        "menu_item_partner_prices",
        ["tenant_id", "integration_id"],
    )

    op.create_table(
        "promotions",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("title_ar", sa.String(length=150), nullable=False),
        sa.Column("title_en", sa.String(length=150), nullable=True),
        sa.Column("description_ar", sa.Text(), nullable=True),
        sa.Column("discount_type", sa.String(length=24), nullable=False),
        sa.Column("discount_value", sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by_user_id", sa.UUID(), nullable=False),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_promotions_tenant_id"),
        sa.CheckConstraint("btrim(title_ar) <> ''", name="ck_promotions_title_ar_nonempty"),
        sa.CheckConstraint(
            "discount_type IN ('PERCENTAGE', 'FIXED_AMOUNT')", name="ck_promotions_discount_type"
        ),
        sa.CheckConstraint("discount_value > 0", name="ck_promotions_discount_pos"),
        sa.CheckConstraint(
            "(discount_type <> 'PERCENTAGE') OR (discount_value <= 100.000)",
            name="ck_promotions_pct_max",
        ),
        sa.CheckConstraint(
            "(discount_type <> 'FIXED_AMOUNT') OR (currency IS NOT NULL AND currency ~ '^[A-Z]{3}$')",
            name="ck_promotions_fixed_currency",
        ),
        sa.CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'", name="ck_promotions_currency_iso"
        ),
        sa.CheckConstraint("ends_at > starts_at", name="ck_promotions_window"),
        sa.CheckConstraint("version >= 1", name="ck_promotions_version_pos"),
    )
    op.create_index("ix_promotions_tenant_id", "promotions", ["tenant_id"])
    op.create_index(
        "idx_promotions_tenant_window",
        "promotions",
        ["tenant_id", "is_active", "starts_at", "ends_at"],
    )

    op.create_table(
        "promotion_items",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("promotion_id", sa.UUID(), nullable=False),
        sa.Column("menu_item_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "promotion_id"],
            ["promotions.tenant_id", "promotions.id"],
            name="fk_promo_items_promotion",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "menu_item_id"],
            ["menu_items.tenant_id", "menu_items.id"],
            name="fk_promo_items_menu_item",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "promotion_id", "menu_item_id", name="uq_promo_items_pair"),
    )
    op.create_index("ix_promotion_items_tenant_id", "promotion_items", ["tenant_id"])

    op.create_table(
        "promotion_integrations",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("promotion_id", sa.UUID(), nullable=False),
        sa.Column("integration_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "promotion_id"],
            ["promotions.tenant_id", "promotions.id"],
            name="fk_promo_ints_promotion",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_promo_ints_integration",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "promotion_id", "integration_id", name="uq_promo_ints_pair"
        ),
    )
    op.create_index("ix_promotion_integrations_tenant_id", "promotion_integrations", ["tenant_id"])

    op.create_table(
        "catalog_audit_events",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.UUID(), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("actor_user_id", sa.UUID(), nullable=False),
        sa.Column("force_override", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "before_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "after_snapshot",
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
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "entity_type IN ('CATEGORY', 'MENU_ITEM', 'PARTNER_PRICE', 'BULK_PRICE_APPLY', 'AVAILABILITY', 'PROMOTION')",
            name="ck_cae_entity_type",
        ),
        sa.CheckConstraint("btrim(action) <> ''", name="ck_cae_action_nonempty"),
    )
    op.create_index("ix_catalog_audit_events_tenant_id", "catalog_audit_events", ["tenant_id"])
    op.create_index(
        "idx_cae_tenant_entity_time",
        "catalog_audit_events",
        ["tenant_id", "entity_type", "entity_id", sa.text("occurred_at DESC")],
    )
    op.create_index(
        "idx_cae_tenant_recent",
        "catalog_audit_events",
        ["tenant_id", sa.text("occurred_at DESC")],
    )

    op.execute(
        """
        CREATE FUNCTION public.trg_fn_cae_append_only()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'catalog_audit_events is append-only; % is forbidden.', TG_OP;
        END;
        $$;
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.trg_fn_cae_append_only() FROM PUBLIC")
    op.execute(
        """
        CREATE TRIGGER trg_cae_append_only
        BEFORE UPDATE OR DELETE ON public.catalog_audit_events
        FOR EACH ROW EXECUTE FUNCTION public.trg_fn_cae_append_only()
        """
    )

    # ENABLE + FORCE RLS + least-privilege ordura_app grants (ZERO worker writes)
    for tbl, grants in (
        ("menu_categories", "SELECT, INSERT, UPDATE"),
        ("menu_item_partner_prices", "SELECT, INSERT, UPDATE"),
        ("promotions", "SELECT, INSERT, UPDATE"),
        ("promotion_items", "SELECT, INSERT, DELETE"),
        ("promotion_integrations", "SELECT, INSERT, DELETE"),
        ("catalog_audit_events", "SELECT, INSERT"),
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
                RAISE EXCEPTION 'FAIL-CLOSED 010 DOWNGRADE GUARD (F-09): Must run as ordura_migrator, got %', current_user;
            END IF;
        END $$;
        """
    )
    tables = (
        "catalog_audit_events",
        "promotion_integrations",
        "promotion_items",
        "promotions",
        "menu_item_partner_prices",
        "menu_categories",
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
                    RAISE EXCEPTION 'FAIL-CLOSED 010 DOWNGRADE: Refusing to drop non-empty table {tbl} (% rows).', v_cnt;
                END IF;
            END $$;
            """
        )
    for tbl in tables:
        op.execute(f"DROP POLICY IF EXISTS {tbl}_mig_dg_inspect ON public.{tbl}")
        op.execute(f"DROP POLICY IF EXISTS {tbl}_tenant_rls ON public.{tbl}")

    op.execute("DROP TRIGGER IF EXISTS trg_cae_append_only ON public.catalog_audit_events")
    op.execute("DROP FUNCTION IF EXISTS public.trg_fn_cae_append_only()")

    op.drop_index("idx_cae_tenant_recent", table_name="catalog_audit_events")
    op.drop_index("idx_cae_tenant_entity_time", table_name="catalog_audit_events")
    op.drop_index("ix_catalog_audit_events_tenant_id", table_name="catalog_audit_events")
    op.drop_table("catalog_audit_events")

    op.drop_index("ix_promotion_integrations_tenant_id", table_name="promotion_integrations")
    op.drop_table("promotion_integrations")

    op.drop_index("ix_promotion_items_tenant_id", table_name="promotion_items")
    op.drop_table("promotion_items")

    op.drop_index("idx_promotions_tenant_window", table_name="promotions")
    op.drop_index("ix_promotions_tenant_id", table_name="promotions")
    op.drop_table("promotions")

    op.drop_index("idx_mipp_tenant_integration", table_name="menu_item_partner_prices")
    op.drop_index("ix_menu_item_partner_prices_tenant_id", table_name="menu_item_partner_prices")
    op.drop_table("menu_item_partner_prices")

    op.execute(
        "REVOKE INSERT (description_ar, description_en, category_id, base_price, currency, is_available, catalog_version) "
        "ON public.menu_items FROM ordura_app"
    )
    op.execute(
        "REVOKE UPDATE (description_ar, description_en, category_id, base_price, currency, is_available, catalog_version) "
        "ON public.menu_items FROM ordura_app"
    )
    op.drop_index("idx_menu_items_tenant_available", table_name="menu_items")
    op.drop_constraint("ck_menu_items_version_pos", "menu_items", type_="check")
    op.drop_constraint("ck_menu_items_currency_iso", "menu_items", type_="check")
    op.drop_constraint("ck_menu_items_base_price_nonneg", "menu_items", type_="check")
    op.drop_constraint("fk_menu_items_category", "menu_items", type_="foreignkey")
    for col in (
        "catalog_version",
        "is_available",
        "currency",
        "base_price",
        "category_id",
        "description_en",
        "description_ar",
    ):
        op.drop_column("menu_items", col)

    op.drop_index("idx_menu_categories_tenant_sort", table_name="menu_categories")
    op.drop_index("ix_menu_categories_tenant_id", table_name="menu_categories")
    op.drop_table("menu_categories")
