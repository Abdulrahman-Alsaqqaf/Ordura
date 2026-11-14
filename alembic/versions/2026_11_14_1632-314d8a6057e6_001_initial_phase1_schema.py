"""001_initial_phase1_schema

Revision ID: 314d8a6057e6
Revises: 
Create Date: 2026-11-14 16:32:53.248293

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '314d8a6057e6'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # =========================================================================
    # 1. Core Tables Creation (Ordered by dependency hierarchy)
    # =========================================================================

    # 1.1. Delivery Partners Catalog
    op.create_table(
        'delivery_partners',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('code', sa.String(length=50), nullable=False),
        sa.Column('adapter_name', sa.String(length=50), nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_delivery_partners_code'), 'delivery_partners', ['code'], unique=True)

    # 1.2. Tenants (Restaurants / Brands)
    op.create_table(
        'tenants',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('name', sa.String(length=150), nullable=False),
        sa.Column('slug', sa.String(length=100), nullable=False),
        sa.Column('commercial_registration', sa.String(length=50), nullable=True),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_tenants_slug'), 'tenants', ['slug'], unique=True)

    # 1.3. Branches (Geographical Locations)
    op.create_table(
        'branches',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('tenant_id', sa.UUID(), nullable=False),
        sa.Column('name', sa.String(length=150), nullable=False),
        sa.Column('code', sa.String(length=50), nullable=False),
        sa.Column('city', sa.String(length=100), nullable=False),
        sa.Column('district', sa.String(length=100), nullable=True),
        sa.Column('latitude', sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column('longitude', sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column('phone', sa.String(length=30), nullable=True),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tenant_id', 'code', name='uq_branches_tenant_code'),
        # Crucial composite unique constraint referenced by composite foreign keys
        sa.UniqueConstraint('tenant_id', 'id', name='uq_branches_tenant_id')
    )
    op.create_index('idx_branches_tenant_lookup', 'branches', ['tenant_id', 'is_active'], unique=False)
    op.create_index(op.f('ix_branches_tenant_id'), 'branches', ['tenant_id'], unique=False)

    # 1.4. Partner API Credentials (M2M Webhooks)
    op.create_table(
        'partner_api_credentials',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('delivery_partner_id', sa.UUID(), nullable=False),
        sa.Column('key_prefix', sa.String(length=16), nullable=False),
        sa.Column('hashed_secret', sa.String(length=128), nullable=False),
        sa.Column('pepper_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('is_revoked', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
        sa.Column('rotated_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint('is_revoked = false OR revoked_at IS NOT NULL', name='ck_partner_credentials_revocation'),
        sa.ForeignKeyConstraint(['delivery_partner_id'], ['delivery_partners.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_partner_cred_lookup', 'partner_api_credentials', ['key_prefix', 'is_active', 'is_revoked'], unique=False)
    op.create_index(op.f('ix_partner_api_credentials_delivery_partner_id'), 'partner_api_credentials', ['delivery_partner_id'], unique=False)
    op.create_index(op.f('ix_partner_api_credentials_key_prefix'), 'partner_api_credentials', ['key_prefix'], unique=True)

    # 1.5. Security Audit Logs (Immutable Governance Trail)
    # ondelete='RESTRICT' ensures audit rows are never silently deleted or mutated
    op.create_table(
        'security_audit_logs',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('tenant_id', sa.UUID(), nullable=True),
        sa.Column('actor_type', sa.String(length=50), nullable=False),
        sa.Column('actor_id', sa.String(length=100), nullable=False),
        sa.Column('ip_address', postgresql.INET(), nullable=True),
        sa.Column('user_agent', sa.String(length=255), nullable=True),
        sa.Column('action', sa.String(length=100), nullable=False),
        sa.Column('resource_type', sa.String(length=100), nullable=False),
        sa.Column('resource_id', sa.String(length=100), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
        sa.CheckConstraint("status IN ('SUCCESS', 'FAILURE', 'WARNING')", name='ck_audit_status'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_audit_actor_action', 'security_audit_logs', ['actor_id', 'action', sa.literal_column('created_at DESC')], unique=False)
    op.create_index('idx_audit_tenant_created', 'security_audit_logs', ['tenant_id', sa.literal_column('created_at DESC')], unique=False)
    op.create_index(op.f('ix_security_audit_logs_tenant_id'), 'security_audit_logs', ['tenant_id'], unique=False)

    # 1.6. Users (Multi-Tenant & Super Admin)
    op.create_table(
        'users',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('tenant_id', sa.UUID(), nullable=True),
        sa.Column('email', sa.String(length=255), nullable=False),
        sa.Column('hashed_password', sa.String(length=255), nullable=False),
        sa.Column('full_name', sa.String(length=150), nullable=False),
        sa.Column('phone', sa.String(length=30), nullable=True),
        sa.Column('role', sa.String(length=50), nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
        sa.CheckConstraint("((role = 'PLATFORM_SUPER_ADMIN' AND tenant_id IS NULL) OR (role != 'PLATFORM_SUPER_ADMIN' AND tenant_id IS NOT NULL))", name='ck_users_tenant_role'),
        sa.CheckConstraint("role IN ('PLATFORM_SUPER_ADMIN', 'RESTAURANT_ADMIN', 'BRANCH_SUPERVISOR')", name='ck_users_role'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        # Crucial composite unique constraint referenced by user_branch_assignments
        sa.UniqueConstraint('tenant_id', 'id', name='uq_users_tenant_id')
    )
    op.create_index('idx_users_tenant_role', 'users', ['tenant_id', 'role'], unique=False)
    op.create_index(op.f('ix_users_tenant_id'), 'users', ['tenant_id'], unique=False)
    op.create_index('uq_users_lower_email', 'users', [sa.literal_column('lower(email)')], unique=True)

    # 1.7. Branch Partner Mappings (External Store to Internal Branch)
    op.create_table(
        'branch_partner_mappings',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('tenant_id', sa.UUID(), nullable=False),
        sa.Column('branch_id', sa.UUID(), nullable=False),
        sa.Column('delivery_partner_id', sa.UUID(), nullable=False),
        sa.Column('external_store_id', sa.String(length=150), nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
        sa.ForeignKeyConstraint(['delivery_partner_id'], ['delivery_partners.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['tenant_id', 'branch_id'], ['branches.tenant_id', 'branches.id'], name='fk_branch_partner_branch', ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('branch_id', 'delivery_partner_id', name='uq_branch_partner_branch_partner'),
        # Store ID Reusability Ban: external_store_id can NEVER be reused for the same partner
        sa.UniqueConstraint('delivery_partner_id', 'external_store_id', name='uq_branch_partner_external_store')
    )
    op.create_index('idx_bpm_branch_lookup', 'branch_partner_mappings', ['branch_id', 'is_active'], unique=False)
    op.create_index(op.f('ix_branch_partner_mappings_delivery_partner_id'), 'branch_partner_mappings', ['delivery_partner_id'], unique=False)
    op.create_index(op.f('ix_branch_partner_mappings_tenant_id'), 'branch_partner_mappings', ['tenant_id'], unique=False)
    # MVP Rule: Exactly ONE active branch per restaurant per partner
    op.create_index('uq_branch_partner_active_tenant', 'branch_partner_mappings', ['tenant_id', 'delivery_partner_id'], unique=True, postgresql_where=sa.text('is_active = true'))

    # 1.8. User Branch Assignments (Composite FK Guardrails)
    op.create_table(
        'user_branch_assignments',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('tenant_id', sa.UUID(), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('branch_id', sa.UUID(), nullable=False),
        sa.Column('assigned_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id', 'branch_id'], ['branches.tenant_id', 'branches.id'], name='fk_user_branch_branch', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['tenant_id', 'user_id'], ['users.tenant_id', 'users.id'], name='fk_user_branch_user', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'branch_id', name='uq_user_branch_assignment')
    )
    op.create_index('idx_user_branch_branch', 'user_branch_assignments', ['branch_id'], unique=False)
    op.create_index('idx_user_branch_user', 'user_branch_assignments', ['user_id'], unique=False)

    # =========================================================================
    # 2. Setup Dedicated Application Role (ordura_app) - Single Statement Executions
    # =========================================================================
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ordura_app') THEN
                CREATE ROLE ordura_app WITH LOGIN PASSWORD 'ordura_app_dev_secure'
                    NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
            END IF;
        END $$;
        """
    )
    op.execute("GRANT ordura_app TO CURRENT_USER")
    op.execute("GRANT USAGE ON SCHEMA public TO ordura_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO ordura_app")
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO ordura_app")
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO ordura_app")

    # =========================================================================
    # 3. Append-Only Trigger for security_audit_logs - Single Statement Executions
    # =========================================================================
    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'Security audit log entries are immutable and cannot be updated or deleted.';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_security_audit_logs_immutable
        BEFORE UPDATE OR DELETE ON security_audit_logs
        FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation();
        """
    )

    # =========================================================================
    # 4. PostgreSQL Row-Level Security (RLS) Policies - Single Statement Executions
    # =========================================================================

    # 4.1. tenants RLS
    op.execute("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tenants FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenants_tenant_isolation_policy ON tenants
        FOR ALL
        TO ordura_app
        USING (
            (current_setting('ordura.is_platform_admin', true) = 'true')
            OR
            (id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
        )
        WITH CHECK (
            (current_setting('ordura.is_platform_admin', true) = 'true')
        )
        """
    )

    # 4.2. branches RLS
    op.execute("ALTER TABLE branches ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE branches FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY branches_tenant_isolation_policy ON branches
        FOR ALL
        TO ordura_app
        USING (
            (current_setting('ordura.is_platform_admin', true) = 'true')
            OR
            (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
        )
        WITH CHECK (
            (current_setting('ordura.is_platform_admin', true) = 'true')
            OR
            (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
        )
        """
    )

    # 4.3. users RLS (includes ordura.auth_email for login deadlock solution)
    op.execute("ALTER TABLE users ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE users FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY users_tenant_isolation_policy ON users
        FOR ALL
        TO ordura_app
        USING (
            (current_setting('ordura.is_platform_admin', true) = 'true')
            OR
            (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
            OR
            (
                NULLIF(current_setting('ordura.auth_email', true), '') IS NOT NULL
                AND
                LOWER(email) = LOWER(current_setting('ordura.auth_email', true))
            )
        )
        WITH CHECK (
            (current_setting('ordura.is_platform_admin', true) = 'true')
            OR
            (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
        )
        """
    )

    # 4.4. user_branch_assignments RLS
    op.execute("ALTER TABLE user_branch_assignments ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE user_branch_assignments FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY uba_tenant_isolation_policy ON user_branch_assignments
        FOR ALL
        TO ordura_app
        USING (
            (current_setting('ordura.is_platform_admin', true) = 'true')
            OR
            (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
        )
        WITH CHECK (
            (current_setting('ordura.is_platform_admin', true) = 'true')
            OR
            (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
        )
        """
    )

    # 4.5. branch_partner_mappings RLS (includes ordura.current_partner_id for Webhook mapping)
    op.execute("ALTER TABLE branch_partner_mappings ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE branch_partner_mappings FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY bpm_tenant_isolation_policy ON branch_partner_mappings
        FOR ALL
        TO ordura_app
        USING (
            (current_setting('ordura.is_platform_admin', true) = 'true')
            OR
            (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
            OR
            (
                delivery_partner_id = NULLIF(current_setting('ordura.current_partner_id', true), '')::uuid
            )
        )
        WITH CHECK (
            (current_setting('ordura.is_platform_admin', true) = 'true')
            OR
            (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
        )
        """
    )

    # 4.6. security_audit_logs RLS (unrestricted INSERT for auditability, strict SELECT)
    op.execute("ALTER TABLE security_audit_logs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE security_audit_logs FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY audit_logs_select_policy ON security_audit_logs
        FOR SELECT
        TO ordura_app
        USING (
            (current_setting('ordura.is_platform_admin', true) = 'true')
            OR
            (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
        )
        """
    )
    op.execute(
        """
        CREATE POLICY audit_logs_insert_policy ON security_audit_logs
        FOR INSERT
        TO ordura_app
        WITH CHECK (true)
        """
    )


def downgrade() -> None:
    # =========================================================================
    # 1. Drop RLS Policies (Single Statement Executions)
    # =========================================================================
    op.execute("DROP POLICY IF EXISTS audit_logs_insert_policy ON security_audit_logs")
    op.execute("DROP POLICY IF EXISTS audit_logs_select_policy ON security_audit_logs")
    op.execute("DROP POLICY IF EXISTS bpm_tenant_isolation_policy ON branch_partner_mappings")
    op.execute("DROP POLICY IF EXISTS uba_tenant_isolation_policy ON user_branch_assignments")
    op.execute("DROP POLICY IF EXISTS users_tenant_isolation_policy ON users")
    op.execute("DROP POLICY IF EXISTS branches_tenant_isolation_policy ON branches")
    op.execute("DROP POLICY IF EXISTS tenants_tenant_isolation_policy ON tenants")

    # =========================================================================
    # 2. Disable RLS on Tables
    # =========================================================================
    op.execute("ALTER TABLE IF EXISTS security_audit_logs DISABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE IF EXISTS branch_partner_mappings DISABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE IF EXISTS user_branch_assignments DISABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE IF EXISTS users DISABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE IF EXISTS branches DISABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE IF EXISTS tenants DISABLE ROW LEVEL SECURITY")

    # =========================================================================
    # 3. Drop Audit Log Trigger & Function
    # =========================================================================
    op.execute("DROP TRIGGER IF EXISTS trg_security_audit_logs_immutable ON security_audit_logs")
    op.execute("DROP FUNCTION IF EXISTS prevent_audit_log_mutation()")

    # =========================================================================
    # 4. Revoke Application Role Privileges
    # =========================================================================
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE USAGE, SELECT ON SEQUENCES FROM ordura_app")
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM ordura_app")
    op.execute("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM ordura_app")
    op.execute("REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM ordura_app")
    op.execute("REVOKE USAGE ON SCHEMA public FROM ordura_app")
    op.execute("REVOKE ordura_app FROM CURRENT_USER")

    # =========================================================================
    # 5. Drop Tables in Reverse Dependency Order
    # =========================================================================
    op.drop_index('idx_user_branch_user', table_name='user_branch_assignments')
    op.drop_index('idx_user_branch_branch', table_name='user_branch_assignments')
    op.drop_table('user_branch_assignments')

    op.drop_index('uq_branch_partner_active_tenant', table_name='branch_partner_mappings', postgresql_where=sa.text('is_active = true'))
    op.drop_index(op.f('ix_branch_partner_mappings_tenant_id'), table_name='branch_partner_mappings')
    op.drop_index(op.f('ix_branch_partner_mappings_delivery_partner_id'), table_name='branch_partner_mappings')
    op.drop_index('idx_bpm_branch_lookup', table_name='branch_partner_mappings')
    op.drop_table('branch_partner_mappings')

    op.drop_index('uq_users_lower_email', table_name='users')
    op.drop_index(op.f('ix_users_tenant_id'), table_name='users')
    op.drop_index('idx_users_tenant_role', table_name='users')
    op.drop_table('users')

    op.drop_index(op.f('ix_security_audit_logs_tenant_id'), table_name='security_audit_logs')
    op.drop_index('idx_audit_tenant_created', table_name='security_audit_logs')
    op.drop_index('idx_audit_actor_action', table_name='security_audit_logs')
    op.drop_table('security_audit_logs')

    op.drop_index(op.f('ix_partner_api_credentials_key_prefix'), table_name='partner_api_credentials')
    op.drop_index(op.f('ix_partner_api_credentials_delivery_partner_id'), table_name='partner_api_credentials')
    op.drop_index('idx_partner_cred_lookup', table_name='partner_api_credentials')
    op.drop_table('partner_api_credentials')

    op.drop_index(op.f('ix_branches_tenant_id'), table_name='branches')
    op.drop_index('idx_branches_tenant_lookup', table_name='branches')
    op.drop_table('branches')

    op.drop_index(op.f('ix_tenants_slug'), table_name='tenants')
    op.drop_table('tenants')

    op.drop_index(op.f('ix_delivery_partners_code'), table_name='delivery_partners')
    op.drop_table('delivery_partners')
