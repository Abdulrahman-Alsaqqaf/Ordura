"""006_auth_sessions_and_refresh_rotation

Revision ID: b2c3d4e5f606
Revises: a1b2c3d4e505
Create Date: 2026-12-16 19:30:00.000000

ORDURA Pre-Phase 3 Gate (Slice 2) — Forward Migration 006:
Server-Side Auth Sessions, Atomic Refresh Token Rotation, Token Reuse Detection &
Pre-Tenant-Context `PLATFORM_SUPER_ADMIN` (`tenant_id IS NULL`) Gateway
(`ORDURA_Decision_Freeze_Pre_Phase_3_v1.0.md §3`).

1. Schema Additions (Zero Speculative Columns or Indexes):
   - Creates `public.auth_sessions` (13 columns):
     * Binds each refresh family (`family_id`) strictly to `user_id` (`users.id ON DELETE RESTRICT`).
     * `tenant_id` is EXPLICITLY NULLABLE (`tenants.id ON DELETE RESTRICT`) so `PLATFORM_SUPER_ADMIN`
       (`tenant_id IS NULL`) and tenant-scoped users are supported uniformly without NULL bugs.
     * Stores ONLY `csrf_token_hash` (CHAR(64) lowercase hex HMAC-SHA256) — NEVER raw CSRF tokens.
     * Exposes `uq_auth_sessions_id_family_user UNIQUE (id, family_id, user_id)` for strict
       3-column composite FK binding from `auth_refresh_tokens`.
   - Creates `public.auth_refresh_tokens` (13 columns):
     * Stores ONLY `jti_hash` and `token_hash` (CHAR(64) lowercase hex HMAC-SHA256) — NEVER raw
       refresh JWTs or raw JTIs.
     * Enforces max ONE active refresh token per family structurally via partial unique index
       `uq_art_active_per_family UNIQUE (family_id) WHERE status = 'ACTIVE'`.
     * Retains `CONSUMED` rows linked via `replaced_by_token_id` so presenting an already-consumed
       token revokes the entire session family atomically (`Token Reuse Detection`).

2. Index Justification Registry (Zero Speculative Indexes):
   - `uq_auth_sessions_family_id` (`auth_sessions(family_id)`):
     Row-level `FOR UPDATE` family locking during atomic refresh rotation & logout.
   - `uq_auth_sessions_id_family_user` (`auth_sessions(id, family_id, user_id)`):
     Referenced by composite FK `fk_art_session_family_user`.
   - `ix_auth_sessions_tenant_id` (`auth_sessions(tenant_id)`):
     Tenant FK / `ON DELETE RESTRICT` reverse lookup consistency.
   - `idx_auth_sessions_user_status` (`auth_sessions(user_id, status)`):
     Active session lookup per user and `ON DELETE RESTRICT` reverse FK lookup on `users.id`.
   - `idx_auth_sessions_active_expires` (`auth_sessions(expires_at) WHERE status = 'ACTIVE'`):
     Targeted active-session expiration maintenance without scanning revoked history.
   - `uq_art_jti_hash` (`auth_refresh_tokens(jti_hash)`):
     Enforces global JTI uniqueness and O(log n) lookup.
   - `uq_art_token_hash` (`auth_refresh_tokens(token_hash)`):
     Enforces refresh token hash uniqueness and exact token lookup.
   - `uq_art_active_per_family` (PARTIAL UNIQUE on `auth_refresh_tokens(family_id) WHERE status = 'ACTIVE'`):
     Structural database invariant guaranteeing at most ONE active refresh token per session family.
   - `idx_art_session_status` (`auth_refresh_tokens(session_id, status)`):
     Atomic revocation of active family tokens and reverse FK lookup on `auth_sessions`.

3. Pre-Tenant-Context Access Model (`PLATFORM_SUPER_ADMIN` + `ordura_definer_auth` + `FORCE RLS`):
   - `ENABLE + FORCE ROW LEVEL SECURITY` on both `public.auth_sessions` and `public.auth_refresh_tokens`.
   - `REVOKE ALL` on both tables from `PUBLIC`, `ordura_app`, `ordura_worker_queue`,
     `ordura_worker_parse`, `ordura_worker_apply`, `ordura_definer_order_core`, and
     `ordura_definer_releaser` (ZERO direct table reads/writes or bulk session scanning).
   - Dedicated `NOLOGIN` / `NOBYPASSRLS` role `ordura_definer_auth` (provisioned via
     `scripts/bootstrap_db_roles.py`, NOT dropped on downgrade) receives strictly minimal grants:
     * `SELECT` ONLY on `public.users` (scoped by `users_auth_gw_select_rls TO ordura_definer_auth`).
     * `SELECT, INSERT, UPDATE` (NO `DELETE`, NO `TRUNCATE`) on `public.auth_sessions` and
       `public.auth_refresh_tokens` (scoped by `TO ordura_definer_auth` RLS policies).
   - Creates 3 narrow `SECURITY DEFINER` gateway functions owned by `ordura_definer_auth`
     (atomic `GRANT CREATE ON SCHEMA public` -> `SET LOCAL ROLE ordura_definer_auth` ->
     `CREATE FUNCTION` -> `RESET ROLE` -> `REVOKE CREATE ON SCHEMA public`; pinned
     `SET search_path = pg_catalog, public, pg_temp`, `EXECUTE` granted strictly to `ordura_app`
     with `is_grantable = false`, ZERO `PUBLIC` / worker grants):
     1. `public.fn_auth_create_session(...)`
     2. `public.fn_auth_rotate_refresh_session(...)`
     3. `public.fn_auth_revoke_session(...)`
   - Because `ordura_definer_auth` has `NOBYPASSRLS` and all tables retain `FORCE ROW LEVEL SECURITY`,
     each gateway function activates transaction-local GUCs (`ordura.auth_gw_op`,
     `ordura.auth_gw_family_id`, `ordura.auth_gw_user_id`), operates strictly through single-row /
     single-family `TO ordura_definer_auth` RLS policies (including `users_auth_gw_select_rls` on
     `public.users` matched by `users.id = p_user_id` — working identically when
     `users.tenant_id IS NULL`), and clears all gateway GUCs before returning or on any exception.
   - `T45` remains 100% intact (4-layer Fail-Closed verification across all 5 Order Core tables
     & all 3 worker roles including PostgreSQL 18 `MAINTAIN`).

4. Fail-Closed Non-Destructive Downgrade Contract (`006 -> 005`):
   - Refuses to drop `auth_refresh_tokens` or `auth_sessions` if ANY row exists in either table,
     triggering full transaction `ROLLBACK` with zero data loss and zero lingering temporary policies.
   - Does NOT drop `ordura_definer_auth` (managed independently by `scripts/bootstrap_db_roles.py`).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "b2c3d4e5f606"
down_revision: Union[str, None] = "a1b2c3d4e505"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NON_OWNER_ROLES_CSV = (
    "ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply, "
    "ordura_definer_order_core, ordura_definer_releaser, ordura_definer_auth"
)
NON_AUTH_DEFINER_ROLES_CSV = (
    "ordura_migrator, ordura_app, ordura_worker_queue, ordura_worker_parse, "
    "ordura_worker_apply, ordura_definer_order_core, ordura_definer_releaser"
)


def upgrade() -> None:
    # =========================================================================
    # 0. Pre-Flight Fail-Closed Guard (Role, Schema Ownership, Definer & Memberships)
    # =========================================================================
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
            v_missing_roles INTEGER;
            v_bad_roles INTEGER;
            v_valid_auth_definer_membership INTEGER;
            v_stray_auth_definer_membership INTEGER;
            v_managed_pg17 boolean :=
                pg_catalog.current_setting('ordura.managed_pg17_migrations', true) IS NOT DISTINCT FROM 'on'
                AND pg_catalog.current_database() = 'postgres'
                AND pg_catalog.current_setting('server_version_num')::integer BETWEEN 170000 AND 179999
                AND EXISTS (
                    SELECT 1 FROM pg_catalog.pg_roles
                    WHERE oid = 10 AND rolname = 'supabase_admin' AND rolsuper
                );
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 GUARD: Migration must run as ordura_migrator, got %', current_user;
            END IF;

            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';

            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 GUARD: Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;

            IF pg_catalog.has_database_privilege('ordura_migrator', current_database(), 'CREATE') THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 GUARD: ordura_migrator must NOT retain CREATE ON DATABASE.';
            END IF;

            SELECT COUNT(*)
            INTO v_missing_roles
            FROM (
                VALUES
                    ('ordura_migrator'),
                    ('ordura_app'),
                    ('ordura_worker_queue'),
                    ('ordura_worker_parse'),
                    ('ordura_worker_apply'),
                    ('ordura_definer_order_core'),
                    ('ordura_definer_releaser'),
                    ('ordura_definer_auth')
            ) AS expected(rolname)
            LEFT JOIN pg_catalog.pg_roles r ON r.rolname = expected.rolname
            WHERE r.oid IS NULL;

            IF v_missing_roles > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 GUARD: Missing % required ORDURA role(s) (run bootstrap_db_roles.py --sync-definer-roles first).', v_missing_roles;
            END IF;

            SELECT COUNT(*)
            INTO v_bad_roles
            FROM pg_catalog.pg_roles
            WHERE rolname IN (
                'ordura_migrator',
                'ordura_app',
                'ordura_worker_queue',
                'ordura_worker_parse',
                'ordura_worker_apply',
                'ordura_definer_order_core',
                'ordura_definer_releaser',
                'ordura_definer_auth'
            )
              AND (
                  rolsuper = true
                  OR rolbypassrls = true
                  OR rolinherit = true
                  OR rolcreaterole = true
                  OR rolcreatedb = true
                  OR rolreplication = true
                  OR (
                      rolname IN ('ordura_definer_order_core', 'ordura_definer_releaser', 'ordura_definer_auth')
                      AND rolcanlogin = true
                  )
                  OR (
                      rolname NOT IN ('ordura_definer_order_core', 'ordura_definer_releaser', 'ordura_definer_auth')
                      AND rolcanlogin = false
                  )
              );

            IF v_bad_roles > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 GUARD: Invalid runtime/definer role security attributes detected (%).', v_bad_roles;
            END IF;

            SELECT COUNT(*)
            INTO v_valid_auth_definer_membership
            FROM pg_catalog.pg_auth_members am
            JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
            JOIN pg_catalog.pg_roles m ON m.oid = am.member
            WHERE r.rolname = 'ordura_definer_auth'
              AND m.rolname = 'ordura_migrator'
              AND am.inherit_option = false
              AND am.set_option = true
              AND am.admin_option = false;

            IF v_valid_auth_definer_membership <> 1 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 GUARD: ordura_migrator must hold exact SET-only (INHERIT FALSE, ADMIN FALSE) membership in ordura_definer_auth.';
            END IF;

            SELECT COUNT(*)
            INTO v_stray_auth_definer_membership
            FROM pg_catalog.pg_auth_members am
            JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
            JOIN pg_catalog.pg_roles m ON m.oid = am.member
            WHERE (r.rolname = 'ordura_definer_auth' OR m.rolname = 'ordura_definer_auth')
              AND NOT (
                  r.rolname = 'ordura_definer_auth'
                  AND m.rolname = 'ordura_migrator'
                  AND am.inherit_option = false
                  AND am.set_option = true
                  AND am.admin_option = false
              )
              AND NOT (
                  v_managed_pg17
                  AND r.rolname = 'ordura_definer_auth'
                  AND m.rolname = 'postgres'
                  AND m.rolcreaterole
                  AND NOT m.rolsuper
                  AND am.grantor = 10
                  AND am.admin_option
                  AND NOT am.inherit_option
                  AND NOT am.set_option
              );

            IF v_stray_auth_definer_membership > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 GUARD: Found % unauthorized role membership(s) involving ordura_definer_auth.', v_stray_auth_definer_membership;
            END IF;
        END $$;
        """
    )

    # =========================================================================
    # 1. Create `public.auth_sessions` (13 columns — Nullable `tenant_id`)
    # =========================================================================
    op.create_table(
        "auth_sessions",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("family_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column(
            "tenant_id",
            sa.UUID(),
            nullable=True,
            comment="NULL for PLATFORM_SUPER_ADMIN; populated for tenant-scoped users",
        ),
        sa.Column(
            "csrf_token_hash",
            sa.CHAR(length=64),
            nullable=False,
            comment="HMAC-SHA256 hex digest of session-bound CSRF token (never raw token)",
        ),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'ACTIVE'"),
            nullable=False,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=64), nullable=True),
        sa.Column("ip_address", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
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
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_auth_sessions_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_auth_sessions_tenant",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("family_id", name="uq_auth_sessions_family_id"),
        sa.UniqueConstraint("id", "family_id", "user_id", name="uq_auth_sessions_id_family_user"),
        sa.CheckConstraint("status IN ('ACTIVE', 'REVOKED')", name="ck_auth_sessions_status"),
        sa.CheckConstraint(
            "(status = 'ACTIVE' AND revoked_at IS NULL AND revoked_reason IS NULL) "
            "OR (status = 'REVOKED' AND revoked_at IS NOT NULL "
            "AND revoked_reason IS NOT NULL AND btrim(revoked_reason) <> '')",
            name="ck_auth_sessions_revocation",
        ),
        sa.CheckConstraint(
            "csrf_token_hash ~ '^[0-9a-f]{64}$'",
            name="ck_auth_sessions_csrf_hash_hex",
        ),
        sa.CheckConstraint("expires_at > created_at", name="ck_auth_sessions_expiry_order"),
    )
    op.create_index("ix_auth_sessions_tenant_id", "auth_sessions", ["tenant_id"], unique=False)
    op.create_index(
        "idx_auth_sessions_user_status",
        "auth_sessions",
        ["user_id", "status"],
        unique=False,
    )
    op.create_index(
        "idx_auth_sessions_active_expires",
        "auth_sessions",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )

    # =========================================================================
    # 2. Create `public.auth_refresh_tokens` (13 columns — Hashed Tokens Only)
    # =========================================================================
    op.create_table(
        "auth_refresh_tokens",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("family_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column(
            "tenant_id",
            sa.UUID(),
            nullable=True,
            comment="NULL for PLATFORM_SUPER_ADMIN; mirrors auth_sessions.tenant_id",
        ),
        sa.Column(
            "jti_hash",
            sa.CHAR(length=64),
            nullable=False,
            comment="HMAC-SHA256 hex digest of refresh JWT jti (never raw jti)",
        ),
        sa.Column(
            "token_hash",
            sa.CHAR(length=64),
            nullable=False,
            comment="HMAC-SHA256 hex digest of refresh JWT string (never raw token)",
        ),
        sa.Column("replaced_by_token_id", sa.UUID(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'ACTIVE'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["session_id", "family_id", "user_id"],
            ["auth_sessions.id", "auth_sessions.family_id", "auth_sessions.user_id"],
            name="fk_art_session_family_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_art_tenant",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["replaced_by_token_id"],
            ["auth_refresh_tokens.id"],
            name="fk_art_replaced_by",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("jti_hash", name="uq_art_jti_hash"),
        sa.UniqueConstraint("token_hash", name="uq_art_token_hash"),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'CONSUMED', 'REVOKED')",
            name="ck_art_status",
        ),
        sa.CheckConstraint(
            "(status = 'ACTIVE' AND consumed_at IS NULL AND revoked_at IS NULL "
            "AND replaced_by_token_id IS NULL) "
            "OR (status = 'CONSUMED' AND consumed_at IS NOT NULL AND revoked_at IS NULL) "
            "OR (status = 'REVOKED' AND revoked_at IS NOT NULL)",
            name="ck_art_lifecycle_state",
        ),
        sa.CheckConstraint("jti_hash ~ '^[0-9a-f]{64}$'", name="ck_art_jti_hash_hex"),
        sa.CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name="ck_art_token_hash_hex"),
        sa.CheckConstraint("expires_at > created_at", name="ck_art_expiry_order"),
        sa.CheckConstraint(
            "replaced_by_token_id IS NULL OR replaced_by_token_id <> id",
            name="ck_art_no_self_replace",
        ),
    )
    op.create_index(
        "uq_art_active_per_family",
        "auth_refresh_tokens",
        ["family_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index(
        "idx_art_session_status",
        "auth_refresh_tokens",
        ["session_id", "status"],
        unique=False,
    )

    # =========================================================================
    # 3. Attach Existing `trg_fn_touch_updated_at()` Trigger to `auth_sessions`
    # =========================================================================
    op.execute(
        "CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON public.auth_sessions "
        "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_touch_updated_at()"
    )

    # =========================================================================
    # 4. Least-Privilege Grants (`ordura_definer_auth` ONLY) & ENABLE + FORCE RLS
    #    - ZERO direct table privileges on `auth_sessions` / `auth_refresh_tokens`
    #      for `ordura_app`, all workers, Order Core / Releaser definers, and `PUBLIC`.
    #    - `ordura_definer_auth` receives strictly minimal DML (`SELECT, INSERT, UPDATE`
    #      on session tables; `SELECT` ONLY on `public.users`; NO `DELETE`/`TRUNCATE`).
    #    - Narrow `TO ordura_definer_auth` RLS policies strictly scoped by transaction-local
    #      gateway GUCs set and cleared inside the 3 `SECURITY DEFINER` gateway functions.
    #    - Narrow single-user `SELECT`-only policy `users_auth_gw_select_rls` on `public.users`
    #      (`TO ordura_definer_auth` ONLY) enabling authoritative DB user verification before
    #      `ordura.current_tenant_id` is set — including `PLATFORM_SUPER_ADMIN` (`tenant_id IS NULL`).
    # =========================================================================
    op.execute(
        f"REVOKE ALL PRIVILEGES ON TABLE public.auth_sessions, public.auth_refresh_tokens "
        f"FROM PUBLIC, {NON_OWNER_ROLES_CSV}"
    )
    op.execute("REVOKE ALL PRIVILEGES ON TABLE public.users FROM ordura_definer_auth")
    op.execute("GRANT SELECT ON TABLE public.users TO ordura_definer_auth")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON TABLE public.auth_sessions, public.auth_refresh_tokens "
        "TO ordura_definer_auth"
    )

    for auth_tbl in ("auth_sessions", "auth_refresh_tokens"):
        op.execute(f"ALTER TABLE public.{auth_tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{auth_tbl} FORCE ROW LEVEL SECURITY")

    # Single-user authoritative lookup policy on `public.users` (`TO ordura_definer_auth` ONLY)
    op.execute(
        """
        CREATE POLICY users_auth_gw_select_rls ON public.users
        FOR SELECT TO ordura_definer_auth
        USING (
            pg_catalog.current_setting('ordura.auth_gw_op', true) IN ('create', 'rotate', 'logout')
            AND id = NULLIF(pg_catalog.current_setting('ordura.auth_gw_user_id', true), '')::uuid
        )
        """
    )

    # Row-scoped policies on `public.auth_sessions` (`TO ordura_definer_auth` ONLY)
    # Note: PostgreSQL evaluates FOR SELECT policies on `INSERT ... RETURNING`, so `'create'`
    # is permitted strictly when BOTH `family_id` AND `user_id` match the gateway GUCs.
    op.execute(
        """
        CREATE POLICY auth_sessions_gw_select_rls ON public.auth_sessions
        FOR SELECT TO ordura_definer_auth
        USING (
            (
                pg_catalog.current_setting('ordura.auth_gw_op', true) IN ('rotate', 'logout')
                OR (
                    pg_catalog.current_setting('ordura.auth_gw_op', true) = 'create'
                    AND user_id = NULLIF(pg_catalog.current_setting('ordura.auth_gw_user_id', true), '')::uuid
                )
            )
            AND family_id = NULLIF(pg_catalog.current_setting('ordura.auth_gw_family_id', true), '')::uuid
        )
        """
    )
    op.execute(
        """
        CREATE POLICY auth_sessions_gw_insert_rls ON public.auth_sessions
        FOR INSERT TO ordura_definer_auth
        WITH CHECK (
            pg_catalog.current_setting('ordura.auth_gw_op', true) = 'create'
            AND user_id = NULLIF(pg_catalog.current_setting('ordura.auth_gw_user_id', true), '')::uuid
            AND family_id = NULLIF(pg_catalog.current_setting('ordura.auth_gw_family_id', true), '')::uuid
        )
        """
    )
    op.execute(
        """
        CREATE POLICY auth_sessions_gw_update_rls ON public.auth_sessions
        FOR UPDATE TO ordura_definer_auth
        USING (
            pg_catalog.current_setting('ordura.auth_gw_op', true) IN ('rotate', 'logout')
            AND family_id = NULLIF(pg_catalog.current_setting('ordura.auth_gw_family_id', true), '')::uuid
        )
        WITH CHECK (
            pg_catalog.current_setting('ordura.auth_gw_op', true) IN ('rotate', 'logout')
            AND family_id = NULLIF(pg_catalog.current_setting('ordura.auth_gw_family_id', true), '')::uuid
        )
        """
    )

    # Row-scoped policies on `public.auth_refresh_tokens` (`TO ordura_definer_auth` ONLY)
    # Note: PostgreSQL evaluates FOR SELECT policies on `INSERT ... RETURNING`, so `'create'`
    # is permitted strictly when BOTH `family_id` AND `user_id` match the gateway GUCs.
    op.execute(
        """
        CREATE POLICY auth_refresh_tokens_gw_select_rls ON public.auth_refresh_tokens
        FOR SELECT TO ordura_definer_auth
        USING (
            (
                pg_catalog.current_setting('ordura.auth_gw_op', true) IN ('rotate', 'logout')
                OR (
                    pg_catalog.current_setting('ordura.auth_gw_op', true) = 'create'
                    AND user_id = NULLIF(pg_catalog.current_setting('ordura.auth_gw_user_id', true), '')::uuid
                )
            )
            AND family_id = NULLIF(pg_catalog.current_setting('ordura.auth_gw_family_id', true), '')::uuid
        )
        """
    )
    op.execute(
        """
        CREATE POLICY auth_refresh_tokens_gw_insert_rls ON public.auth_refresh_tokens
        FOR INSERT TO ordura_definer_auth
        WITH CHECK (
            pg_catalog.current_setting('ordura.auth_gw_op', true) IN ('create', 'rotate')
            AND family_id = NULLIF(pg_catalog.current_setting('ordura.auth_gw_family_id', true), '')::uuid
            AND user_id = NULLIF(pg_catalog.current_setting('ordura.auth_gw_user_id', true), '')::uuid
        )
        """
    )
    op.execute(
        """
        CREATE POLICY auth_refresh_tokens_gw_update_rls ON public.auth_refresh_tokens
        FOR UPDATE TO ordura_definer_auth
        USING (
            pg_catalog.current_setting('ordura.auth_gw_op', true) IN ('rotate', 'logout')
            AND family_id = NULLIF(pg_catalog.current_setting('ordura.auth_gw_family_id', true), '')::uuid
        )
        WITH CHECK (
            pg_catalog.current_setting('ordura.auth_gw_op', true) IN ('rotate', 'logout')
            AND family_id = NULLIF(pg_catalog.current_setting('ordura.auth_gw_family_id', true), '')::uuid
        )
        """
    )

    # =========================================================================
    # 5. Atomic `SECURITY DEFINER` Auth Gateway Creation (`ERD §9.5.أ`)
    #    - Temporarily grants `CREATE ON SCHEMA public` to `ordura_definer_auth`,
    #      creates the 3 functions as `ordura_definer_auth` (`SET LOCAL ROLE`),
    #      resets role to `ordura_migrator`, and immediately revokes `CREATE`.
    #    - Pinned `SET search_path = pg_catalog, public, pg_temp` (`AC-DB-03`).
    #    - `EXECUTE` granted strictly to `ordura_app` (NO `PUBLIC`, NO workers,
    #      NO `WITH GRANT OPTION`).
    # =========================================================================
    op.execute("GRANT CREATE ON SCHEMA public TO ordura_definer_auth")
    op.execute("SET LOCAL ROLE ordura_definer_auth")
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE ordura_definer_auth "
        "REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE ordura_definer_auth IN SCHEMA public "
        "REVOKE ALL ON FUNCTIONS FROM PUBLIC"
    )

    # 5.1 fn_auth_create_session
    op.execute(
        """
        CREATE FUNCTION public.fn_auth_create_session(
            p_family_id UUID,
            p_user_id UUID,
            p_tenant_id UUID,
            p_csrf_token_hash CHAR(64),
            p_jti_hash CHAR(64),
            p_token_hash CHAR(64),
            p_expires_at TIMESTAMPTZ,
            p_ip_address INET,
            p_user_agent VARCHAR(255)
        )
        RETURNS TABLE (
            out_session_id UUID,
            out_token_id UUID,
            out_expires_at TIMESTAMPTZ
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            v_now TIMESTAMPTZ := pg_catalog.clock_timestamp();
            v_user RECORD;
            v_session_id UUID;
            v_token_id UUID;
        BEGIN
            IF p_family_id IS NULL
               OR p_user_id IS NULL
               OR p_csrf_token_hash IS NULL
               OR p_jti_hash IS NULL
               OR p_token_hash IS NULL
               OR p_expires_at IS NULL
               OR p_expires_at <= v_now THEN
                RAISE EXCEPTION 'Invalid arguments for fn_auth_create_session';
            END IF;

            PERFORM pg_catalog.set_config('ordura.auth_gw_op', 'create', true);
            PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', p_user_id::text, true);
            PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', p_family_id::text, true);

            SELECT u.id, u.tenant_id, u.role, u.is_active
            INTO v_user
            FROM public.users u
            WHERE u.id = p_user_id;

            IF NOT FOUND
               OR v_user.is_active IS NOT TRUE
               OR v_user.tenant_id IS DISTINCT FROM p_tenant_id
               OR NOT (
                   (v_user.role = 'PLATFORM_SUPER_ADMIN' AND v_user.tenant_id IS NULL)
                   OR (v_user.role <> 'PLATFORM_SUPER_ADMIN' AND v_user.tenant_id IS NOT NULL)
               ) THEN
                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                RAISE EXCEPTION 'Unauthorized session creation target user';
            END IF;

            INSERT INTO public.auth_sessions (
                family_id,
                user_id,
                tenant_id,
                csrf_token_hash,
                status,
                ip_address,
                user_agent,
                created_at,
                updated_at,
                expires_at
            ) VALUES (
                p_family_id,
                v_user.id,
                v_user.tenant_id,
                p_csrf_token_hash,
                'ACTIVE',
                p_ip_address,
                p_user_agent,
                v_now,
                v_now,
                p_expires_at
            )
            RETURNING id INTO v_session_id;

            INSERT INTO public.auth_refresh_tokens (
                session_id,
                family_id,
                user_id,
                tenant_id,
                jti_hash,
                token_hash,
                status,
                created_at,
                expires_at
            ) VALUES (
                v_session_id,
                p_family_id,
                v_user.id,
                v_user.tenant_id,
                p_jti_hash,
                p_token_hash,
                'ACTIVE',
                v_now,
                p_expires_at
            )
            RETURNING id INTO v_token_id;

            PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
            PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
            PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);

            RETURN QUERY SELECT v_session_id, v_token_id, p_expires_at;
        EXCEPTION
            WHEN OTHERS THEN
                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                RAISE;
        END;
        $$
        """
    )

    # 5.2 fn_auth_rotate_refresh_session
    op.execute(
        """
        CREATE FUNCTION public.fn_auth_rotate_refresh_session(
            p_family_id UUID,
            p_expected_user_id UUID,
            p_expected_role TEXT,
            p_expected_tenant_id UUID,
            p_presented_jti_hash CHAR(64),
            p_presented_token_hash CHAR(64),
            p_presented_csrf_hash CHAR(64),
            p_new_jti_hash CHAR(64),
            p_new_token_hash CHAR(64),
            p_new_expires_at TIMESTAMPTZ,
            p_ip_address INET,
            p_user_agent VARCHAR(255)
        )
        RETURNS TABLE (
            out_outcome VARCHAR(32),
            out_session_id UUID,
            out_token_id UUID,
            out_user_id UUID,
            out_tenant_id UUID,
            out_email VARCHAR(255),
            out_full_name VARCHAR(150),
            out_role VARCHAR(50),
            out_expires_at TIMESTAMPTZ
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            v_now TIMESTAMPTZ := pg_catalog.clock_timestamp();
            v_session RECORD;
            v_token RECORD;
            v_user RECORD;
            v_effective_expires_at TIMESTAMPTZ;
            v_new_token_id UUID;
        BEGIN
            IF p_family_id IS NULL
               OR p_expected_user_id IS NULL
               OR p_expected_role IS NULL
               OR p_presented_jti_hash IS NULL
               OR p_presented_token_hash IS NULL
               OR p_presented_csrf_hash IS NULL
               OR p_new_jti_hash IS NULL
               OR p_new_token_hash IS NULL
               OR p_new_expires_at IS NULL THEN
                RETURN QUERY SELECT
                    'INVALID_TOKEN'::varchar(32),
                    NULL::uuid, NULL::uuid, NULL::uuid, NULL::uuid,
                    NULL::varchar(255), NULL::varchar(150), NULL::varchar(50), NULL::timestamptz;
                RETURN;
            END IF;

            PERFORM pg_catalog.set_config('ordura.auth_gw_op', 'rotate', true);
            PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', p_family_id::text, true);
            PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', p_expected_user_id::text, true);

            -- Serialize concurrent refreshes for this family via row-level FOR UPDATE lock
            SELECT s.id, s.family_id, s.user_id, s.tenant_id, s.csrf_token_hash, s.status, s.expires_at
            INTO v_session
            FROM public.auth_sessions s
            WHERE s.family_id = p_family_id
            FOR UPDATE;

            IF NOT FOUND OR v_session.user_id <> p_expected_user_id THEN
                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RETURN QUERY SELECT
                    'INVALID_SESSION'::varchar(32),
                    NULL::uuid, NULL::uuid, NULL::uuid, NULL::uuid,
                    NULL::varchar(255), NULL::varchar(150), NULL::varchar(50), NULL::timestamptz;
                RETURN;
            END IF;

            SELECT t.id, t.status, t.expires_at
            INTO v_token
            FROM public.auth_refresh_tokens t
            WHERE t.session_id = v_session.id
              AND t.family_id = v_session.family_id
              AND t.jti_hash = p_presented_jti_hash
              AND t.token_hash = p_presented_token_hash
            FOR UPDATE;

            IF NOT FOUND THEN
                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RETURN QUERY SELECT
                    'INVALID_TOKEN'::varchar(32),
                    v_session.id, NULL::uuid, v_session.user_id, v_session.tenant_id,
                    NULL::varchar(255), NULL::varchar(150), NULL::varchar(50), NULL::timestamptz;
                RETURN;
            END IF;

            -- Server-side session-bound CSRF validation
            IF v_session.csrf_token_hash IS DISTINCT FROM p_presented_csrf_hash THEN
                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RETURN QUERY SELECT
                    'CSRF_MISMATCH'::varchar(32),
                    v_session.id, NULL::uuid, v_session.user_id, v_session.tenant_id,
                    NULL::varchar(255), NULL::varchar(150), NULL::varchar(50), NULL::timestamptz;
                RETURN;
            END IF;

            -- Token Reuse Detection: already-consumed validly-signed token revokes entire family
            IF v_token.status = 'CONSUMED' THEN
                UPDATE public.auth_sessions s
                SET status = 'REVOKED',
                    revoked_at = COALESCE(s.revoked_at, v_now),
                    revoked_reason = COALESCE(s.revoked_reason, 'TOKEN_REUSE_DETECTED')
                WHERE s.id = v_session.id
                  AND s.status = 'ACTIVE';

                UPDATE public.auth_refresh_tokens t
                SET status = 'REVOKED',
                    revoked_at = v_now
                WHERE t.session_id = v_session.id
                  AND t.status = 'ACTIVE';

                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RETURN QUERY SELECT
                    'TOKEN_REUSE_DETECTED'::varchar(32),
                    v_session.id, NULL::uuid, v_session.user_id, v_session.tenant_id,
                    NULL::varchar(255), NULL::varchar(150), NULL::varchar(50), NULL::timestamptz;
                RETURN;
            END IF;

            IF v_session.status <> 'ACTIVE' OR v_token.status <> 'ACTIVE' THEN
                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RETURN QUERY SELECT
                    'SESSION_REVOKED'::varchar(32),
                    v_session.id, NULL::uuid, v_session.user_id, v_session.tenant_id,
                    NULL::varchar(255), NULL::varchar(150), NULL::varchar(50), NULL::timestamptz;
                RETURN;
            END IF;

            IF v_session.expires_at <= v_now OR v_token.expires_at <= v_now THEN
                UPDATE public.auth_sessions s
                SET status = 'REVOKED',
                    revoked_at = v_now,
                    revoked_reason = 'EXPIRED'
                WHERE s.id = v_session.id
                  AND s.status = 'ACTIVE';

                UPDATE public.auth_refresh_tokens t
                SET status = 'REVOKED',
                    revoked_at = v_now
                WHERE t.session_id = v_session.id
                  AND t.status = 'ACTIVE';

                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RETURN QUERY SELECT
                    'SESSION_EXPIRED'::varchar(32),
                    v_session.id, NULL::uuid, v_session.user_id, v_session.tenant_id,
                    NULL::varchar(255), NULL::varchar(150), NULL::varchar(50), NULL::timestamptz;
                RETURN;
            END IF;

            -- Authoritative DB user verification (works with tenant_id IS NULL for PLATFORM_SUPER_ADMIN)
            SELECT u.id, u.tenant_id, u.email, u.full_name, u.role, u.is_active
            INTO v_user
            FROM public.users u
            WHERE u.id = v_session.user_id;

            IF NOT FOUND OR v_user.is_active IS NOT TRUE THEN
                UPDATE public.auth_sessions s
                SET status = 'REVOKED',
                    revoked_at = v_now,
                    revoked_reason = 'USER_INACTIVE'
                WHERE s.id = v_session.id
                  AND s.status = 'ACTIVE';

                UPDATE public.auth_refresh_tokens t
                SET status = 'REVOKED',
                    revoked_at = v_now
                WHERE t.session_id = v_session.id
                  AND t.status = 'ACTIVE';

                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RETURN QUERY SELECT
                    'USER_INACTIVE'::varchar(32),
                    v_session.id, NULL::uuid, v_session.user_id, v_session.tenant_id,
                    NULL::varchar(255), NULL::varchar(150), NULL::varchar(50), NULL::timestamptz;
                RETURN;
            END IF;

            -- NULL-safe claim & session consistency check (`IS DISTINCT FROM` handles tenant_id IS NULL)
            IF v_user.role IS DISTINCT FROM p_expected_role
               OR v_user.tenant_id IS DISTINCT FROM p_expected_tenant_id
               OR v_user.tenant_id IS DISTINCT FROM v_session.tenant_id
               OR NOT (
                   (v_user.role = 'PLATFORM_SUPER_ADMIN' AND v_user.tenant_id IS NULL)
                   OR (v_user.role <> 'PLATFORM_SUPER_ADMIN' AND v_user.tenant_id IS NOT NULL)
               ) THEN
                UPDATE public.auth_sessions s
                SET status = 'REVOKED',
                    revoked_at = v_now,
                    revoked_reason = 'CLAIM_DRIFT'
                WHERE s.id = v_session.id
                  AND s.status = 'ACTIVE';

                UPDATE public.auth_refresh_tokens t
                SET status = 'REVOKED',
                    revoked_at = v_now
                WHERE t.session_id = v_session.id
                  AND t.status = 'ACTIVE';

                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RETURN QUERY SELECT
                    'CLAIM_DRIFT'::varchar(32),
                    v_session.id, NULL::uuid, v_user.id, v_user.tenant_id,
                    v_user.email, v_user.full_name, v_user.role, NULL::timestamptz;
                RETURN;
            END IF;

            v_effective_expires_at := LEAST(p_new_expires_at, v_session.expires_at);
            IF v_effective_expires_at <= v_now THEN
                UPDATE public.auth_sessions s
                SET status = 'REVOKED',
                    revoked_at = v_now,
                    revoked_reason = 'EXPIRED'
                WHERE s.id = v_session.id
                  AND s.status = 'ACTIVE';

                UPDATE public.auth_refresh_tokens t
                SET status = 'REVOKED',
                    revoked_at = v_now
                WHERE t.session_id = v_session.id
                  AND t.status = 'ACTIVE';

                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RETURN QUERY SELECT
                    'SESSION_EXPIRED'::varchar(32),
                    v_session.id, NULL::uuid, v_user.id, v_user.tenant_id,
                    v_user.email, v_user.full_name, v_user.role, NULL::timestamptz;
                RETURN;
            END IF;

            -- Atomic rotation: consume old token -> insert replacement -> link replaced_by_token_id
            UPDATE public.auth_refresh_tokens t
            SET status = 'CONSUMED',
                consumed_at = v_now
            WHERE t.id = v_token.id;

            INSERT INTO public.auth_refresh_tokens (
                session_id,
                family_id,
                user_id,
                tenant_id,
                jti_hash,
                token_hash,
                status,
                created_at,
                expires_at
            ) VALUES (
                v_session.id,
                v_session.family_id,
                v_user.id,
                v_user.tenant_id,
                p_new_jti_hash,
                p_new_token_hash,
                'ACTIVE',
                v_now,
                v_effective_expires_at
            )
            RETURNING id INTO v_new_token_id;

            UPDATE public.auth_refresh_tokens t
            SET replaced_by_token_id = v_new_token_id
            WHERE t.id = v_token.id;

            UPDATE public.auth_sessions s
            SET ip_address = COALESCE(p_ip_address, s.ip_address),
                user_agent = COALESCE(p_user_agent, s.user_agent)
            WHERE s.id = v_session.id;

            PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
            PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
            PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);

            RETURN QUERY SELECT
                'ROTATED'::varchar(32),
                v_session.id,
                v_new_token_id,
                v_user.id,
                v_user.tenant_id,
                v_user.email,
                v_user.full_name,
                v_user.role,
                v_effective_expires_at;
        EXCEPTION
            WHEN OTHERS THEN
                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RAISE;
        END;
        $$
        """
    )

    # 5.3 fn_auth_revoke_session
    op.execute(
        """
        CREATE FUNCTION public.fn_auth_revoke_session(
            p_family_id UUID,
            p_expected_user_id UUID,
            p_presented_jti_hash CHAR(64),
            p_presented_token_hash CHAR(64),
            p_presented_csrf_hash CHAR(64),
            p_reason VARCHAR(64)
        )
        RETURNS TABLE (
            out_outcome VARCHAR(32),
            out_session_id UUID,
            out_user_id UUID,
            out_tenant_id UUID
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            v_now TIMESTAMPTZ := pg_catalog.clock_timestamp();
            v_session RECORD;
            v_token_exists BOOLEAN;
            v_effective_reason VARCHAR(64);
        BEGIN
            IF p_family_id IS NULL
               OR p_expected_user_id IS NULL
               OR p_presented_jti_hash IS NULL
               OR p_presented_token_hash IS NULL
               OR p_presented_csrf_hash IS NULL THEN
                RETURN QUERY SELECT
                    'INVALID_TOKEN'::varchar(32), NULL::uuid, NULL::uuid, NULL::uuid;
                RETURN;
            END IF;

            PERFORM pg_catalog.set_config('ordura.auth_gw_op', 'logout', true);
            PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', p_family_id::text, true);
            PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', p_expected_user_id::text, true);

            SELECT s.id, s.family_id, s.user_id, s.tenant_id, s.csrf_token_hash, s.status
            INTO v_session
            FROM public.auth_sessions s
            WHERE s.family_id = p_family_id
            FOR UPDATE;

            IF NOT FOUND OR v_session.user_id <> p_expected_user_id THEN
                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RETURN QUERY SELECT
                    'NOT_FOUND'::varchar(32), NULL::uuid, NULL::uuid, NULL::uuid;
                RETURN;
            END IF;

            v_token_exists := EXISTS (
                SELECT 1
                FROM public.auth_refresh_tokens t
                WHERE t.session_id = v_session.id
                  AND t.family_id = v_session.family_id
                  AND t.jti_hash = p_presented_jti_hash
                  AND t.token_hash = p_presented_token_hash
            );

            IF NOT v_token_exists THEN
                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RETURN QUERY SELECT
                    'INVALID_TOKEN'::varchar(32), v_session.id, v_session.user_id, v_session.tenant_id;
                RETURN;
            END IF;

            IF v_session.csrf_token_hash IS DISTINCT FROM p_presented_csrf_hash THEN
                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RETURN QUERY SELECT
                    'CSRF_MISMATCH'::varchar(32), v_session.id, v_session.user_id, v_session.tenant_id;
                RETURN;
            END IF;

            IF v_session.status = 'REVOKED' THEN
                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RETURN QUERY SELECT
                    'ALREADY_REVOKED'::varchar(32), v_session.id, v_session.user_id, v_session.tenant_id;
                RETURN;
            END IF;

            v_effective_reason := COALESCE(NULLIF(pg_catalog.btrim(p_reason), ''), 'LOGOUT');

            UPDATE public.auth_sessions s
            SET status = 'REVOKED',
                revoked_at = v_now,
                revoked_reason = v_effective_reason
            WHERE s.id = v_session.id
              AND s.status = 'ACTIVE';

            UPDATE public.auth_refresh_tokens t
            SET status = 'REVOKED',
                revoked_at = v_now
            WHERE t.session_id = v_session.id
              AND t.status = 'ACTIVE';

            PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
            PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
            PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);

            RETURN QUERY SELECT
                'REVOKED'::varchar(32), v_session.id, v_session.user_id, v_session.tenant_id;
        EXCEPTION
            WHEN OTHERS THEN
                PERFORM pg_catalog.set_config('ordura.auth_gw_op', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_family_id', '', true);
                PERFORM pg_catalog.set_config('ordura.auth_gw_user_id', '', true);
                RAISE;
        END;
        $$
        """
    )

    # Lock down EXECUTE strictly to `ordura_app` (ZERO PUBLIC, ZERO workers, ZERO other definers)
    for func_sig in (
        "public.fn_auth_create_session(uuid, uuid, uuid, character, character, character, timestamp with time zone, inet, character varying)",
        "public.fn_auth_rotate_refresh_session(uuid, uuid, text, uuid, character, character, character, character, character, timestamp with time zone, inet, character varying)",
        "public.fn_auth_revoke_session(uuid, uuid, character, character, character, character varying)",
    ):
        op.execute(
            f"REVOKE ALL ON FUNCTION {func_sig} FROM PUBLIC, {NON_AUTH_DEFINER_ROLES_CSV}"
        )
        op.execute(f"GRANT EXECUTE ON FUNCTION {func_sig} TO ordura_app")

    # Immediately return to `ordura_migrator` and revoke temporary schema CREATE
    op.execute("RESET ROLE")
    op.execute("REVOKE CREATE ON SCHEMA public FROM ordura_definer_auth")

    # =========================================================================
    # 6. In-Transaction Self-Assertion Before COMMIT
    #    (Definer Role & Membership, FORCE RLS, Exact Table/Column Grants, Exact Auth
    #     Gateway Ownership/Search-Path/EXECUTE Matrix, Exact TO ordura_definer_auth
    #     Policies, 4-Layer T45 incl. PG 18 MAINTAIN, Zero PUBLIC EXECUTE,
    #     Zero Non-Owner Schema CREATE)
    # =========================================================================
    op.execute(
        """
        DO $$
        DECLARE
            v_rls_missing INTEGER;
            v_bad_auth_table_grants INTEGER;
            v_bad_auth_col_grants INTEGER;
            v_bad_users_definer_grants INTEGER;
            v_auth_policy_count INTEGER;
            v_bad_auth_policies INTEGER;
            v_auth_func_count INTEGER;
            v_bad_auth_func_meta INTEGER;
            v_auth_app_exec_count INTEGER;
            v_bad_auth_func_exec INTEGER;
            v_worker_order_core_relacl INTEGER;
            v_worker_order_core_attacl INTEGER;
            v_worker_order_core_eff_table INTEGER;
            v_worker_order_core_eff_col INTEGER;
            v_pub_exec_count INTEGER;
            v_non_owner_create_count INTEGER;
        BEGIN
            -- 6.1 ENABLE + FORCE RLS on auth_sessions, auth_refresh_tokens, and users
            SELECT COUNT(*)
            INTO v_rls_missing
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relname IN ('auth_sessions', 'auth_refresh_tokens', 'users')
              AND NOT (c.relrowsecurity = true AND c.relforcerowsecurity = true);

            IF v_rls_missing > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT: Missing ENABLE + FORCE RLS on auth/user table(s).';
            END IF;

            -- 6.2 Table ACL on auth_sessions & auth_refresh_tokens: strictly SELECT/INSERT/UPDATE
            --     for ordura_definer_auth ONLY (ZERO ordura_app, ZERO workers, ZERO PUBLIC, ZERO DELETE)
            SELECT COUNT(*)
            INTO v_bad_auth_table_grants
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
            ) a
            WHERE n.nspname = 'public'
              AND c.relname IN ('auth_sessions', 'auth_refresh_tokens')
              AND a.grantee <> c.relowner
              AND NOT (
                  a.grantee <> 0
                  AND pg_catalog.pg_get_userbyid(a.grantee) = 'ordura_definer_auth'
                  AND a.privilege_type IN ('SELECT', 'INSERT', 'UPDATE')
                  AND a.is_grantable = false
              );

            IF v_bad_auth_table_grants > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT: Found % unauthorized non-owner table grant(s) on auth session table(s).', v_bad_auth_table_grants;
            END IF;

            -- 6.3 ZERO non-owner column ACL privileges on auth_sessions / auth_refresh_tokens
            SELECT COUNT(*)
            INTO v_bad_auth_col_grants
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_catalog.pg_attribute att ON att.attrelid = c.oid
            CROSS JOIN LATERAL pg_catalog.aclexplode(att.attacl) a
            WHERE n.nspname = 'public'
              AND c.relname IN ('auth_sessions', 'auth_refresh_tokens')
              AND att.attnum > 0
              AND NOT att.attisdropped
              AND att.attacl IS NOT NULL
              AND a.grantee <> c.relowner;

            IF v_bad_auth_col_grants > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT: Found % unauthorized non-owner column grant(s) on auth session table(s).', v_bad_auth_col_grants;
            END IF;

            -- 6.3b ordura_definer_auth holds strictly SELECT-only (non-grantable) on public.users
            SELECT COUNT(*)
            INTO v_bad_users_definer_grants
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
            ) a
            WHERE n.nspname = 'public'
              AND c.relname = 'users'
              AND a.grantee <> 0
              AND pg_catalog.pg_get_userbyid(a.grantee) = 'ordura_definer_auth'
              AND NOT (a.privilege_type = 'SELECT' AND a.is_grantable = false);

            IF v_bad_users_definer_grants > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT: ordura_definer_auth holds % unauthorized privilege(s) on public.users.', v_bad_users_definer_grants;
            END IF;

            -- 6.3c All 7 auth RLS policies must exist and target strictly ordura_definer_auth
            SELECT COUNT(*)
            INTO v_auth_policy_count
            FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND policyname IN (
                  'users_auth_gw_select_rls',
                  'auth_sessions_gw_select_rls',
                  'auth_sessions_gw_insert_rls',
                  'auth_sessions_gw_update_rls',
                  'auth_refresh_tokens_gw_select_rls',
                  'auth_refresh_tokens_gw_insert_rls',
                  'auth_refresh_tokens_gw_update_rls'
              );

            IF v_auth_policy_count <> 7 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT: Expected exact 7 auth RLS policies, found %.', v_auth_policy_count;
            END IF;

            SELECT COUNT(*)
            INTO v_bad_auth_policies
            FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND policyname IN (
                  'users_auth_gw_select_rls',
                  'auth_sessions_gw_select_rls',
                  'auth_sessions_gw_insert_rls',
                  'auth_sessions_gw_update_rls',
                  'auth_refresh_tokens_gw_select_rls',
                  'auth_refresh_tokens_gw_insert_rls',
                  'auth_refresh_tokens_gw_update_rls'
              )
              AND roles <> ARRAY['ordura_definer_auth']::name[];

            IF v_bad_auth_policies > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT: % auth RLS policy/policies do not target strictly ordura_definer_auth.', v_bad_auth_policies;
            END IF;

            -- 6.4 Auth gateway SECURITY DEFINER metadata: exact 3 functions owned by ordura_definer_auth
            --     with pinned search_path = pg_catalog, public, pg_temp
            SELECT COUNT(*)
            INTO v_auth_func_count
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public'
              AND p.proname IN (
                  'fn_auth_create_session',
                  'fn_auth_rotate_refresh_session',
                  'fn_auth_revoke_session'
              );

            IF v_auth_func_count <> 3 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT: Expected exact 3 auth gateway functions, found %.', v_auth_func_count;
            END IF;

            SELECT COUNT(*)
            INTO v_bad_auth_func_meta
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public'
              AND p.proname IN (
                  'fn_auth_create_session',
                  'fn_auth_rotate_refresh_session',
                  'fn_auth_revoke_session'
              )
              AND NOT (
                  p.prosecdef = true
                  AND pg_catalog.pg_get_userbyid(p.proowner) = 'ordura_definer_auth'
                  AND p.proconfig @> ARRAY['search_path=pg_catalog, public, pg_temp']::text[]
              );

            IF v_bad_auth_func_meta > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT: Auth gateway function metadata mismatch (%).', v_bad_auth_func_meta;
            END IF;

            -- 6.5 Auth gateway EXECUTE ACL: strictly ordura_app (non-grantable) on all 3 functions
            SELECT COUNT(*)
            INTO v_auth_app_exec_count
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))
            ) a
            WHERE n.nspname = 'public'
              AND p.proname IN (
                  'fn_auth_create_session',
                  'fn_auth_rotate_refresh_session',
                  'fn_auth_revoke_session'
              )
              AND a.grantee <> 0
              AND pg_catalog.pg_get_userbyid(a.grantee) = 'ordura_app'
              AND a.privilege_type = 'EXECUTE'
              AND a.is_grantable = false;

            IF v_auth_app_exec_count <> 3 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT: Expected ordura_app EXECUTE on all 3 auth gateway functions, found %.', v_auth_app_exec_count;
            END IF;

            SELECT COUNT(*)
            INTO v_bad_auth_func_exec
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))
            ) a
            WHERE n.nspname = 'public'
              AND p.proname IN (
                  'fn_auth_create_session',
                  'fn_auth_rotate_refresh_session',
                  'fn_auth_revoke_session'
              )
              AND a.grantee <> p.proowner
              AND NOT (
                  a.grantee <> 0
                  AND pg_catalog.pg_get_userbyid(a.grantee) = 'ordura_app'
                  AND a.privilege_type = 'EXECUTE'
                  AND a.is_grantable = false
              );

            IF v_bad_auth_func_exec > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT: Found % unauthorized EXECUTE grant(s) on auth gateway function(s).', v_bad_auth_func_exec;
            END IF;

            -- 6.6 4-Layer Fail-Closed T45 Assertion across ALL 5 Order Core tables & ALL 3 worker roles
            SELECT COUNT(*)
            INTO v_worker_order_core_relacl
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
            ) a
            WHERE n.nspname = 'public'
              AND c.relname IN (
                  'orders', 'order_items', 'order_status_history',
                  'order_content_revisions', 'order_content_revision_items'
              )
              AND (
                  a.grantee = 0
                  OR pg_catalog.pg_get_userbyid(a.grantee) IN (
                      'ordura_worker_queue', 'ordura_worker_parse', 'ordura_worker_apply'
                  )
              );

            IF v_worker_order_core_relacl > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT (T45-RELACL): Found % direct worker/PUBLIC table ACL grant(s) on Order Core.', v_worker_order_core_relacl;
            END IF;

            SELECT COUNT(*)
            INTO v_worker_order_core_attacl
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_catalog.pg_attribute att ON att.attrelid = c.oid
            CROSS JOIN LATERAL pg_catalog.aclexplode(att.attacl) a
            WHERE n.nspname = 'public'
              AND c.relname IN (
                  'orders', 'order_items', 'order_status_history',
                  'order_content_revisions', 'order_content_revision_items'
              )
              AND att.attnum > 0
              AND NOT att.attisdropped
              AND att.attacl IS NOT NULL
              AND (
                  a.grantee = 0
                  OR pg_catalog.pg_get_userbyid(a.grantee) IN (
                      'ordura_worker_queue', 'ordura_worker_parse', 'ordura_worker_apply'
                  )
              );

            IF v_worker_order_core_attacl > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT (T45-ATTACL): Found % direct worker/PUBLIC column ACL grant(s) on Order Core.', v_worker_order_core_attacl;
            END IF;

            SELECT COUNT(*)
            INTO v_worker_order_core_eff_table
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN (
                VALUES
                    ('ordura_worker_queue'),
                    ('ordura_worker_parse'),
                    ('ordura_worker_apply')
            ) AS w(rolname)
            CROSS JOIN (
                VALUES
                    ('SELECT'), ('INSERT'), ('UPDATE'), ('DELETE'),
                    ('TRUNCATE'), ('REFERENCES'), ('TRIGGER'), ('MAINTAIN')
            ) AS tp(priv)
            WHERE n.nspname = 'public'
              AND c.relname IN (
                  'orders', 'order_items', 'order_status_history',
                  'order_content_revisions', 'order_content_revision_items'
              )
              AND pg_catalog.has_table_privilege(w.rolname, c.oid, tp.priv);

            IF v_worker_order_core_eff_table > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT (T45-EFFECTIVE-TABLE): Found % effective worker table privilege(s) on Order Core.', v_worker_order_core_eff_table;
            END IF;

            SELECT COUNT(*)
            INTO v_worker_order_core_eff_col
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_catalog.pg_attribute att ON att.attrelid = c.oid
            CROSS JOIN (
                VALUES
                    ('ordura_worker_queue'),
                    ('ordura_worker_parse'),
                    ('ordura_worker_apply')
            ) AS w(rolname)
            CROSS JOIN (
                VALUES ('SELECT'), ('INSERT'), ('UPDATE'), ('REFERENCES')
            ) AS cp(priv)
            WHERE n.nspname = 'public'
              AND c.relname IN (
                  'orders', 'order_items', 'order_status_history',
                  'order_content_revisions', 'order_content_revision_items'
              )
              AND att.attnum > 0
              AND NOT att.attisdropped
              AND pg_catalog.has_column_privilege(w.rolname, c.oid, att.attnum, cp.priv);

            IF v_worker_order_core_eff_col > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT (T45-EFFECTIVE-COLUMN): Found % effective worker column privilege(s) on Order Core.', v_worker_order_core_eff_col;
            END IF;

            SELECT COUNT(*)
            INTO v_pub_exec_count
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))
            ) a
            WHERE n.nspname = 'public'
              AND a.grantee = 0
              AND a.privilege_type = 'EXECUTE';

            IF v_pub_exec_count > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT: Found % PUBLIC EXECUTE grant(s) on public functions.', v_pub_exec_count;
            END IF;

            SELECT COUNT(*)
            INTO v_non_owner_create_count
            FROM pg_catalog.pg_namespace n
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(n.nspacl, pg_catalog.acldefault('n', n.nspowner))
            ) a
            WHERE n.nspname = 'public'
              AND a.privilege_type = 'CREATE'
              AND a.grantee <> n.nspowner;

            IF v_non_owner_create_count > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 ASSERT: Found % non-owner CREATE grant(s) on schema public.', v_non_owner_create_count;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    """
    7-Step Fail-Closed Non-Destructive Downgrade (`006 -> 005`):
    - Refuses to drop `auth_refresh_tokens` or `auth_sessions` if ANY row exists in either table,
      triggering full transaction `ROLLBACK` with zero data loss and zero lingering temporary
      inspection policies.
    - NEVER disables `FORCE ROW LEVEL SECURITY`, NEVER uses `BYPASSRLS`, NEVER disables triggers,
      and NEVER touches `session_replication_role`.
    - Restores exact `REV_005` (`a1b2c3d4e505`) schema and function catalog.
    """
    # Step 1: F-09 Pre-Flight Fail-Closed Role & Schema Ownership Guard
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 DOWNGRADE GUARD (F-09): Downgrade must run as ordura_migrator, got %', current_user;
            END IF;

            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';

            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 DOWNGRADE GUARD (F-09): Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;
        END $$;
        """
    )

    # Step 2: Lock target auth session tables in ACCESS EXCLUSIVE MODE
    op.execute(
        "LOCK TABLE public.auth_refresh_tokens, public.auth_sessions IN ACCESS EXCLUSIVE MODE"
    )

    # Step 3: Temporary SELECT-only inspection policies scoped strictly TO ordura_migrator under FORCE RLS
    op.execute(
        """
        CREATE POLICY art_migrator_downgrade_inspect_rls ON public.auth_refresh_tokens
        FOR SELECT TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
        """
    )
    op.execute(
        """
        CREATE POLICY as_migrator_downgrade_inspect_rls ON public.auth_sessions
        FOR SELECT TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
        """
    )

    # Step 4: Activate transaction-local inspection GUC (`is_local = true`)
    op.execute(
        "SELECT pg_catalog.set_config('ordura.migration_downgrade_inspect', 'true', true)"
    )

    # Step 5: Fail-Closed Non-Destructive Inspection Guard (Refuse data loss!)
    op.execute(
        """
        DO $$
        DECLARE
            v_has_refresh_tokens BOOLEAN;
            v_has_sessions BOOLEAN;
        BEGIN
            v_has_refresh_tokens := EXISTS (SELECT 1 FROM public.auth_refresh_tokens);
            v_has_sessions := EXISTS (SELECT 1 FROM public.auth_sessions);

            IF v_has_refresh_tokens THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 DOWNGRADE GUARD: Cannot downgrade while public.auth_refresh_tokens contains rows. Refusing destructive data loss.';
            END IF;

            IF v_has_sessions THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 DOWNGRADE GUARD: Cannot downgrade while public.auth_sessions contains rows. Refusing destructive data loss.';
            END IF;
        END $$;
        """
    )

    # Step 6: Clean Reverse DDL in Strict Dependency Order (Exact Mirror of upgrade())
    #         Drops the 3 SECURITY DEFINER functions as their owner (`ordura_definer_auth`),
    #         then returns to `ordura_migrator`. Does NOT drop `ordura_definer_auth` role.
    op.execute("SET LOCAL ROLE ordura_definer_auth")
    op.execute(
        "DROP FUNCTION IF EXISTS public.fn_auth_revoke_session("
        "uuid, uuid, character, character, character, character varying)"
    )
    op.execute(
        "DROP FUNCTION IF EXISTS public.fn_auth_rotate_refresh_session("
        "uuid, uuid, text, uuid, character, character, character, character, character, "
        "timestamp with time zone, inet, character varying)"
    )
    op.execute(
        "DROP FUNCTION IF EXISTS public.fn_auth_create_session("
        "uuid, uuid, uuid, character, character, character, "
        "timestamp with time zone, inet, character varying)"
    )
    op.execute("RESET ROLE")

    op.execute("DROP POLICY IF EXISTS users_auth_gw_select_rls ON public.users")
    op.execute("REVOKE ALL PRIVILEGES ON TABLE public.users FROM ordura_definer_auth")
    op.execute("DROP TRIGGER IF EXISTS trg_touch_updated_at ON public.auth_sessions")

    op.drop_table("auth_refresh_tokens")
    op.drop_table("auth_sessions")

    # Step 7: Post-Downgrade In-Transaction Self-Assertion (Zero Temp Policies, Clean Users ACL,
    #         4-Layer T45 incl. PG 18 MAINTAIN, Zero PUBLIC EXEC, Zero Non-Owner Schema CREATE)
    op.execute(
        """
        DO $$
        DECLARE
            v_leftover_policies INTEGER;
            v_leftover_users_definer_grants INTEGER;
            v_worker_order_core_relacl INTEGER;
            v_worker_order_core_attacl INTEGER;
            v_worker_order_core_eff_table INTEGER;
            v_worker_order_core_eff_col INTEGER;
            v_pub_exec_count INTEGER;
            v_non_owner_create_count INTEGER;
        BEGIN
            SELECT COUNT(*)
            INTO v_leftover_policies
            FROM pg_catalog.pg_policies
            WHERE schemaname = 'public'
              AND (
                  COALESCE(qual, '') LIKE '%migration_downgrade_inspect%'
                  OR COALESCE(with_check, '') LIKE '%migration_downgrade_inspect%'
                  OR policyname IN (
                      'art_migrator_downgrade_inspect_rls',
                      'as_migrator_downgrade_inspect_rls',
                      'users_auth_gw_select_rls'
                  )
              );

            IF v_leftover_policies > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 DOWNGRADE ASSERT: % temporary/gateway policy/policies remained.', v_leftover_policies;
            END IF;

            SELECT COUNT(*)
            INTO v_leftover_users_definer_grants
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
            ) a
            WHERE n.nspname = 'public'
              AND c.relname = 'users'
              AND a.grantee <> 0
              AND pg_catalog.pg_get_userbyid(a.grantee) = 'ordura_definer_auth';

            IF v_leftover_users_definer_grants > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 DOWNGRADE ASSERT: ordura_definer_auth still holds % grant(s) on public.users.', v_leftover_users_definer_grants;
            END IF;

            SELECT COUNT(*)
            INTO v_worker_order_core_relacl
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
            ) a
            WHERE n.nspname = 'public'
              AND c.relname IN (
                  'orders', 'order_items', 'order_status_history',
                  'order_content_revisions', 'order_content_revision_items'
              )
              AND (
                  a.grantee = 0
                  OR pg_catalog.pg_get_userbyid(a.grantee) IN (
                      'ordura_worker_queue', 'ordura_worker_parse', 'ordura_worker_apply'
                  )
              );

            IF v_worker_order_core_relacl > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 DOWNGRADE ASSERT (T45-RELACL): Found % direct worker/PUBLIC table ACL grant(s) on Order Core.', v_worker_order_core_relacl;
            END IF;

            SELECT COUNT(*)
            INTO v_worker_order_core_attacl
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_catalog.pg_attribute att ON att.attrelid = c.oid
            CROSS JOIN LATERAL pg_catalog.aclexplode(att.attacl) a
            WHERE n.nspname = 'public'
              AND c.relname IN (
                  'orders', 'order_items', 'order_status_history',
                  'order_content_revisions', 'order_content_revision_items'
              )
              AND att.attnum > 0
              AND NOT att.attisdropped
              AND att.attacl IS NOT NULL
              AND (
                  a.grantee = 0
                  OR pg_catalog.pg_get_userbyid(a.grantee) IN (
                      'ordura_worker_queue', 'ordura_worker_parse', 'ordura_worker_apply'
                  )
              );

            IF v_worker_order_core_attacl > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 DOWNGRADE ASSERT (T45-ATTACL): Found % direct worker/PUBLIC column ACL grant(s) on Order Core.', v_worker_order_core_attacl;
            END IF;

            SELECT COUNT(*)
            INTO v_worker_order_core_eff_table
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN (
                VALUES
                    ('ordura_worker_queue'),
                    ('ordura_worker_parse'),
                    ('ordura_worker_apply')
            ) AS w(rolname)
            CROSS JOIN (
                VALUES
                    ('SELECT'), ('INSERT'), ('UPDATE'), ('DELETE'),
                    ('TRUNCATE'), ('REFERENCES'), ('TRIGGER'), ('MAINTAIN')
            ) AS tp(priv)
            WHERE n.nspname = 'public'
              AND c.relname IN (
                  'orders', 'order_items', 'order_status_history',
                  'order_content_revisions', 'order_content_revision_items'
              )
              AND pg_catalog.has_table_privilege(w.rolname, c.oid, tp.priv);

            IF v_worker_order_core_eff_table > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 DOWNGRADE ASSERT (T45-EFFECTIVE-TABLE): Found % effective worker table privilege(s) on Order Core.', v_worker_order_core_eff_table;
            END IF;

            SELECT COUNT(*)
            INTO v_worker_order_core_eff_col
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_catalog.pg_attribute att ON att.attrelid = c.oid
            CROSS JOIN (
                VALUES
                    ('ordura_worker_queue'),
                    ('ordura_worker_parse'),
                    ('ordura_worker_apply')
            ) AS w(rolname)
            CROSS JOIN (
                VALUES ('SELECT'), ('INSERT'), ('UPDATE'), ('REFERENCES')
            ) AS cp(priv)
            WHERE n.nspname = 'public'
              AND c.relname IN (
                  'orders', 'order_items', 'order_status_history',
                  'order_content_revisions', 'order_content_revision_items'
              )
              AND att.attnum > 0
              AND NOT att.attisdropped
              AND pg_catalog.has_column_privilege(w.rolname, c.oid, att.attnum, cp.priv);

            IF v_worker_order_core_eff_col > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 DOWNGRADE ASSERT (T45-EFFECTIVE-COLUMN): Found % effective worker column privilege(s) on Order Core.', v_worker_order_core_eff_col;
            END IF;

            SELECT COUNT(*)
            INTO v_pub_exec_count
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))
            ) a
            WHERE n.nspname = 'public'
              AND a.grantee = 0
              AND a.privilege_type = 'EXECUTE';

            IF v_pub_exec_count > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 DOWNGRADE ASSERT: Found % PUBLIC EXECUTE grant(s) after downgrade.', v_pub_exec_count;
            END IF;

            SELECT COUNT(*)
            INTO v_non_owner_create_count
            FROM pg_catalog.pg_namespace n
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(n.nspacl, pg_catalog.acldefault('n', n.nspowner))
            ) a
            WHERE n.nspname = 'public'
              AND a.privilege_type = 'CREATE'
              AND a.grantee <> n.nspowner;

            IF v_non_owner_create_count > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 006 DOWNGRADE ASSERT: Found % non-owner CREATE grant(s) on schema public.', v_non_owner_create_count;
            END IF;
        END $$;
        """
    )
