"""007_dynamic_permissions

Revision ID: c3d4e5f60707
Revises: b2c3d4e5f606
Create Date: 2026-12-26 00:01:00.000000

ORDURA Product Slice S1 (`ADR-008`): Dynamic Tenant & Branch-Scoped Permissions
layered cleanly ON TOP of `Custom Auth` (`Migrations 001–006`).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c3d4e5f60707"
down_revision: Union[str, Sequence[str], None] = "b2c3d4e5f606"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INITIAL_PERMISSIONS: tuple[tuple[str, str, str], ...] = (
    ("orders.read", "orders", "مشاهدة الطلبات وتفاصيلها وسجلها الزمني"),
    ("orders.accept", "orders", "قبول الطلبات الجديدة الواردة للمطعم"),
    ("orders.reject", "orders", "رفض الطلبات الجديدة أو إلغاء ما بعد القبول كحالة استثنائية"),
    ("orders.update_status", "orders", "تحديث حالة الطلب التشغيلية حتى التسليم للمندوب"),
    ("catalog.manage_prices", "catalog", "إدارة وتعديل أسعار الأصناف في الكتالوج"),
    ("catalog.manage_inventory", "catalog", "إدارة توفر الأصناف ومستويات المخزون"),
    ("catalog.manage_promotions", "catalog", "إنشاء وتعديل وإيقاف العروض والخصومات"),
    ("settlements.read", "settlements", "مراجعة سجلات وبيانات التسويات"),
    ("reports.read", "reports", "الاطلاع على التقارير والتحليلات التشغيلية"),
    ("users.manage", "admin", "إدارة مستخدمي المطعم وتعيين الفروع"),
    ("permissions.manage", "admin", "تخصيص الصلاحيات الديناميكية للمستخدمين والفروع"),
)


def upgrade() -> None:
    # F-09 pre-flight role & schema owner guard
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 007 GUARD (F-09): Upgrade must run as ordura_migrator, got %', current_user;
            END IF;
            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';
            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 007 GUARD (F-09): Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;
        END $$;
        """
    )

    op.create_table(
        "permissions",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("description_ar", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("btrim(key) <> ''", name="ck_permissions_key_nonempty"),
        sa.CheckConstraint("btrim(category) <> ''", name="ck_permissions_category_nonempty"),
        sa.CheckConstraint("btrim(description_ar) <> ''", name="ck_permissions_desc_nonempty"),
        sa.PrimaryKeyConstraint("key"),
    )

    op.create_table(
        "user_permissions",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("permission_key", sa.String(length=64), nullable=False),
        sa.Column("branch_id", sa.UUID(), nullable=True),
        sa.Column("is_granted", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("granted_by_user_id", sa.UUID(), nullable=True),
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
            ["tenant_id", "user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_user_permissions_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "branch_id"],
            ["branches.tenant_id", "branches.id"],
            name="fk_user_permissions_branch",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["permission_key"], ["permissions.key"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_permissions_tenant_id", "user_permissions", ["tenant_id"], unique=False)
    op.create_index(
        "idx_user_permissions_tenant_user",
        "user_permissions",
        ["tenant_id", "user_id"],
        unique=False,
    )
    op.create_index(
        "uq_user_perm_tenant_wide",
        "user_permissions",
        ["tenant_id", "user_id", "permission_key"],
        unique=True,
        postgresql_where=sa.text("branch_id IS NULL"),
    )
    op.create_index(
        "uq_user_perm_branch_scoped",
        "user_permissions",
        ["tenant_id", "user_id", "permission_key", "branch_id"],
        unique=True,
        postgresql_where=sa.text("branch_id IS NOT NULL"),
    )

    # Seed the 11 canonical permission keys idempotently
    for key, category, desc in INITIAL_PERMISSIONS:
        safe_key = key.replace("'", "''")
        safe_cat = category.replace("'", "''")
        safe_desc = desc.replace("'", "''")
        op.execute(
            f"INSERT INTO public.permissions (key, category, description_ar) "
            f"VALUES ('{safe_key}', '{safe_cat}', '{safe_desc}') "
            f"ON CONFLICT (key) DO NOTHING"
        )

    # ENABLE + FORCE RLS and least-privilege grants
    op.execute("ALTER TABLE public.permissions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.permissions FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.user_permissions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.user_permissions FORCE ROW LEVEL SECURITY")

    op.execute("REVOKE ALL ON TABLE public.permissions FROM PUBLIC")
    op.execute("REVOKE ALL ON TABLE public.user_permissions FROM PUBLIC")
    op.execute("GRANT SELECT ON TABLE public.permissions TO ordura_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.user_permissions TO ordura_app")

    # Read-only reference catalog policy for ordura_app (and migrator during seed/check)
    op.execute(
        """
        CREATE POLICY permissions_app_read_rls ON public.permissions
        FOR SELECT TO ordura_app
        USING (true)
        """
    )
    # Fail-closed single-tenant RLS on user_permissions
    op.execute(
        """
        CREATE POLICY user_permissions_tenant_rls ON public.user_permissions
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
                RAISE EXCEPTION 'FAIL-CLOSED 007 DOWNGRADE GUARD (F-09): Must run as ordura_migrator, got %', current_user;
            END IF;
        END $$;
        """
    )
    op.execute("LOCK TABLE public.user_permissions, public.permissions IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """
        CREATE POLICY up_migrator_downgrade_inspect_rls ON public.user_permissions
        FOR SELECT TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
        """
    )
    op.execute("SELECT pg_catalog.set_config('ordura.migration_downgrade_inspect', 'true', true)")
    op.execute(
        """
        DO $$
        DECLARE
            v_count BIGINT;
        BEGIN
            SELECT COUNT(*) INTO v_count FROM public.user_permissions;
            IF v_count > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 007 DOWNGRADE: Refusing to drop user_permissions with % row(s).', v_count;
            END IF;
        END $$;
        """
    )
    op.execute("DROP POLICY IF EXISTS up_migrator_downgrade_inspect_rls ON public.user_permissions")
    op.execute("DROP POLICY IF EXISTS user_permissions_tenant_rls ON public.user_permissions")
    op.execute("DROP POLICY IF EXISTS permissions_app_read_rls ON public.permissions")
    op.drop_index("uq_user_perm_branch_scoped", table_name="user_permissions")
    op.drop_index("uq_user_perm_tenant_wide", table_name="user_permissions")
    op.drop_index("idx_user_permissions_tenant_user", table_name="user_permissions")
    op.drop_index("ix_user_permissions_tenant_id", table_name="user_permissions")
    op.drop_table("user_permissions")
    op.drop_table("permissions")
