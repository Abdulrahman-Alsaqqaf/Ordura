"""011_cashier_role

Revision ID: a7b809101111
Revises: f6a708091010
Create Date: 2026-12-26 00:05:00.000000

ORDURA Parallel Track (Users & Dynamic Toggle Permissions — `v1.1 §5.3`):
Expands `public.users.ck_users_role` to permit the dedicated `CASHIER` role alongside
existing `PLATFORM_SUPER_ADMIN`, `RESTAURANT_ADMIN`, and `BRANCH_SUPERVISOR`.
Note: Does NOT reserve any revision for S6 Outbound Sync (S6 will take the next sequential
revision when initiated).
"""

from typing import Sequence, Union

from alembic import op

revision: str = "a7b809101111"
down_revision: Union[str, Sequence[str], None] = "f6a708091010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 011 GUARD (F-09): Upgrade must run as ordura_migrator, got %', current_user;
            END IF;
        END $$;
        """
    )
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.create_check_constraint(
        "ck_users_role",
        "users",
        "role IN ('PLATFORM_SUPER_ADMIN', 'RESTAURANT_ADMIN', 'BRANCH_SUPERVISOR', 'CASHIER')",
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 011 DOWNGRADE GUARD (F-09): Must run as ordura_migrator, got %', current_user;
            END IF;
        END $$;
        """
    )
    op.execute(
        """
        CREATE POLICY users_mig_011_dg_inspect ON public.users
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
            SELECT COUNT(*) INTO v_cnt FROM public.users WHERE role = 'CASHIER';
            IF v_cnt > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 011 DOWNGRADE: Refusing to narrow ck_users_role with % CASHIER user(s).', v_cnt;
            END IF;
        END $$;
        """
    )
    op.execute("DROP POLICY IF EXISTS users_mig_011_dg_inspect ON public.users")
    op.execute("SELECT pg_catalog.set_config('ordura.migration_downgrade_inspect', '', true)")
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.create_check_constraint(
        "ck_users_role",
        "users",
        "role IN ('PLATFORM_SUPER_ADMIN', 'RESTAURANT_ADMIN', 'BRANCH_SUPERVISOR')",
    )
