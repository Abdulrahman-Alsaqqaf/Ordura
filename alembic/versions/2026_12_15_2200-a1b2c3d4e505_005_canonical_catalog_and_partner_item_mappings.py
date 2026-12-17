"""005_canonical_catalog_and_partner_item_mappings

Revision ID: a1b2c3d4e505
Revises: 9c0d1e2f3a04
Create Date: 2026-12-15 22:00:00.000000

ORDURA Pre-Phase 3 Gate (Slice 1) — Forward Migration 005:
Canonical Menu Catalog & Conservative Partner Item Mapping Foundation
(`ORDURA_Decision_Freeze_Pre_Phase_3_v1.0.md §2, §4.6`).

1. Schema Additions:
   - Creates `public.menu_items` (9 columns):
     * Tenant-owned canonical menu catalog (`Arabic-First`: `canonical_name_ar` required,
       `canonical_name_en` optional; `internal_sku` unique per tenant).
     * Exposes `uq_menu_items_tenant_id UNIQUE (tenant_id, id)` for tenant-scoped Composite FKs.
   - Creates `public.partner_menu_item_mappings` (11 columns):
     * Conservative binding scope (NOT `(tenant_id, source_id, external_item_id)`):
       - Primary: `(tenant_id, integration_id, external_store_id, external_item_id)`
         when `external_item_id IS NOT NULL` (`match_method = 'EXTERNAL_ID'`).
       - Fallback: `(tenant_id, integration_id, external_store_id, normalized_name_key)`
         ONLY when `external_item_id IS NULL` (`match_method = 'NORMALIZED_NAME'`).
     * Does NOT duplicate `source_id` (`source_id` is derived authoritatively from `integrations`).
     * Enforces cross-tenant & trusted-store integrity using Migration 003's existing constraints:
       - `fk_pmim_integration`: `(tenant_id, integration_id) -> integrations(tenant_id, id)`
       - `fk_pmim_store_mapping`: `(integration_id, external_store_id) ->
         branch_partner_mappings(integration_id, external_store_id)` (backed by Migration 003's
         `uq_bpm_integration_store` + `fk_bpm_integration`, proving same-tenant trusted store
         membership without adding a redundant triple unique constraint on `branch_partner_mappings`).
       - `fk_pmim_menu_item`: `(tenant_id, menu_item_id) -> menu_items(tenant_id, id)`
   - Activates `public.order_items.menu_item_id`:
     * Adds `fk_order_items_menu_item`: Composite FK `(tenant_id, menu_item_id) ->
       menu_items(tenant_id, id) ON DELETE RESTRICT` (PostgreSQL default `MATCH SIMPLE`,
       keeping `menu_item_id` nullable for unmapped items).
     * Adds `idx_order_items_tenant_menu_item` on `(tenant_id, menu_item_id)` for analytics,
       backfill targeting, and `ON DELETE RESTRICT` reverse FK lookups.
   - Does NOT modify `public.order_content_revision_items` (remains Append-Only snapshot),
     does NOT modify `content_hash v1`, and does NOT recreate `ix_raw_events_source_id`
     (already created in frozen Migration 004; DEF-09 fixed ORM metadata parity only).

2. Index Justification Registry (Zero Speculative Indexes):
   - `ix_menu_items_tenant_id` (`menu_items(tenant_id)`):
     Tenant FK / RLS scan consistency across all tenant-scoped tables.
   - `idx_menu_items_tenant_active` (`menu_items(tenant_id, is_active)`):
     Restaurant catalog UI queries listing active/inactive menu items per tenant.
   - `ix_partner_menu_item_mappings_tenant_id` (`partner_menu_item_mappings(tenant_id)`):
     Tenant FK / RLS scan consistency.
   - `uq_pmim_scope_external_item_id` (PARTIAL UNIQUE on
     `(tenant_id, integration_id, external_store_id, external_item_id)`
     `WHERE external_item_id IS NOT NULL` — Option A, NO `is_active` filter):
     Enforces all-row uniqueness and serves primary `APPLY_EVENT` external-ID resolution lookup.
   - `uq_pmim_scope_normalized_name` (PARTIAL UNIQUE on
     `(tenant_id, integration_id, external_store_id, normalized_name_key)`
     `WHERE external_item_id IS NULL AND normalized_name_key IS NOT NULL` — Option A, NO `is_active` filter):
     Enforces all-row fallback uniqueness and serves deterministic normalized-name lookup.
   - `idx_pmim_integration_store` (`partner_menu_item_mappings(integration_id, external_store_id)`):
     Non-unique supporting index for `fk_pmim_store_mapping` `(integration_id, external_store_id)`
     reverse FK / `ON DELETE RESTRICT` lookups and store-scoped mapping queries.
   - `idx_pmim_tenant_menu_item` (`partner_menu_item_mappings(tenant_id, menu_item_id)`):
     Serves catalog reverse-lookup ("all partner mappings for a menu item") and
     `ON DELETE RESTRICT` FK enforcement on `menu_items(tenant_id, id)`.
   - `idx_order_items_tenant_menu_item` (`order_items(tenant_id, menu_item_id)`):
     Serves canonical-item analytics/forecasting queries, controlled backfill scans, and
     `ON DELETE RESTRICT` FK enforcement on `menu_items(tenant_id, id)`.

3. Mapping Behavior & Normalization Contract (Documented for Subsequent Slices — NOT Implemented Here):
   - Approved Option A Mapping Lifecycle (uniqueness covers ALL rows, without `is_active = true`):
     * `Unlink`: set `partner_menu_item_mappings.is_active = false`.
     * `Re-map`: update `menu_item_id` (and `is_active`) in place on the existing mapping row.
     * `Reactivate`: set `partner_menu_item_mappings.is_active = true`.
     * Inserting a second row for the same scope key is blocked even when the existing row is inactive.
   - Future `APPLY_EVENT` resolution queries MUST filter `partner_menu_item_mappings.is_active = true`.
   - `menu_items.is_active` controls catalog visibility/activity and does NOT alone halt matching
     of historical/incoming orders while the partner mapping itself remains active.
   - Priority goes strictly to `external_item_id` within `(tenant_id, integration_id, external_store_id)`.
   - Only when `external_item_id IS NULL` is an exact deterministic `normalized_name_key` match
     permitted within the same `(tenant_id, integration_id, external_store_id)` scope.
   - Zero fuzzy auto-matching (`manual approval` required for any future candidate suggestion).
   - Sizes (e.g., Small / Large) are distinct `menu_items` rows; modifiers/add-ons stay in
     `order_items.options` and are not auto-promoted to standalone menu items.
   - An unmapped item NEVER rejects or holds an order: `order_items.menu_item_id` stays `NULL`.
   - Resolution executes in `APPLY_EVENT` / apply-event layer — NEVER inside `PARSE_RAW` (`MP-1`).
   - Future controlled backfill may update `order_items.menu_item_id` under strict RLS;
     `order_content_revision_items` snapshots are Append-Only and MUST NEVER be modified retroactively.
   - Normalization Boundary: DB `btrim(...) <> ''` checks enforce baseline ASCII non-emptiness
     consistent with Migrations 001–004; complete normalization (Unicode NFC, non-ASCII whitespace,
     control/NUL character rejection, canonical Arabic/Latin key normalization) is the responsibility
     of the Application/Pydantic layer and future matching logic.

4. Least-Privilege Security, Column-Level Grants & RLS:
   - `ENABLE + FORCE ROW LEVEL SECURITY` on both `public.menu_items` and
     `public.partner_menu_item_mappings`.
   - `ordura_app`:
     * Table-level `SELECT` only + explicit Column-Level `INSERT` and `UPDATE` strictly on allowed
       business columns (NO `DELETE`, NO `INSERT`/`UPDATE` on `id`, `created_at`, `updated_at`,
       NO `UPDATE` on `tenant_id` or `partner_menu_item_mappings` scope identity columns;
       `trg_touch_updated_at` maintains `updated_at` automatically on `BEFORE UPDATE`).
     * Strict single-tenant RLS (`tenant_id = current_tenant_id`).
   - `ordura_worker_apply`: `SELECT` only on both catalog tables, strict single-tenant RLS
     (`tenant_id = current_tenant_id`); these are catalog lookup tables, NOT Order Core tables.
   - `ordura_worker_parse`, `ordura_worker_queue`, `ordura_definer_order_core`,
     `ordura_definer_releaser`, and `PUBLIC`: `REVOKE ALL` / zero privileges.
   - `T45` intact (4-layer Fail-Closed verification across all 5 Order Core tables & 3 worker roles:
     `pg_class.relacl`, `pg_attribute.attacl`, `has_table_privilege`, and `has_column_privilege`).

5. Fail-Closed Downgrade Contract (`005 -> 004`):
   - Refuses to drop `menu_items` / `partner_menu_item_mappings` or remove `fk_order_items_menu_item`
     if any row exists in `menu_items` or `partner_menu_item_mappings`, or if any `order_items` row
     has `menu_item_id IS NOT NULL`, triggering full transaction `ROLLBACK` with zero data loss
     and zero lingering temporary policies.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "a1b2c3d4e505"
down_revision: Union[str, None] = "9c0d1e2f3a04"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_CTX = "NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid"

NON_OWNER_ROLES_CSV = (
    "ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply, "
    "ordura_definer_order_core, ordura_definer_releaser"
)


def upgrade() -> None:
    # =========================================================================
    # 0. Pre-Flight Fail-Closed Guard (Role, Schema Ownership & Security Attrs)
    # =========================================================================
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
            v_bad_roles INTEGER;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 005 GUARD: Migration must run as ordura_migrator, got %', current_user;
            END IF;

            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';

            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 005 GUARD: Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;

            IF pg_catalog.has_database_privilege('ordura_migrator', current_database(), 'CREATE') THEN
                RAISE EXCEPTION 'FAIL-CLOSED 005 GUARD: ordura_migrator must NOT retain CREATE ON DATABASE.';
            END IF;

            SELECT COUNT(*)
            INTO v_bad_roles
            FROM pg_catalog.pg_roles
            WHERE rolname IN (
                'ordura_migrator',
                'ordura_app',
                'ordura_worker_queue',
                'ordura_worker_parse',
                'ordura_worker_apply'
            )
              AND (
                  rolsuper = true
                  OR rolbypassrls = true
                  OR rolinherit = true
                  OR rolcanlogin = false
              );

            IF v_bad_roles > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 005 GUARD: Invalid runtime/migrator role security attributes detected (%).', v_bad_roles;
            END IF;
        END $$;
        """
    )

    # =========================================================================
    # 1. Create `public.menu_items` (9 columns — Arabic-First Tenant Catalog)
    # =========================================================================
    op.create_table(
        "menu_items",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("internal_sku", sa.String(length=64), nullable=False),
        sa.Column("canonical_name_ar", sa.String(length=255), nullable=False),
        sa.Column("canonical_name_en", sa.String(length=255), nullable=True),
        sa.Column("category", sa.String(length=100), nullable=True),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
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
        sa.UniqueConstraint("tenant_id", "id", name="uq_menu_items_tenant_id"),
        sa.UniqueConstraint("tenant_id", "internal_sku", name="uq_menu_items_tenant_sku"),
        sa.CheckConstraint("btrim(internal_sku) <> ''", name="ck_menu_items_sku_nonempty"),
        sa.CheckConstraint(
            "btrim(canonical_name_ar) <> ''",
            name="ck_menu_items_name_ar_nonempty",
        ),
        sa.CheckConstraint(
            "canonical_name_en IS NULL OR btrim(canonical_name_en) <> ''",
            name="ck_menu_items_name_en_nonempty",
        ),
        sa.CheckConstraint(
            "category IS NULL OR btrim(category) <> ''",
            name="ck_menu_items_category_nonempty",
        ),
    )
    op.create_index(
        "ix_menu_items_tenant_id",
        "menu_items",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "idx_menu_items_tenant_active",
        "menu_items",
        ["tenant_id", "is_active"],
        unique=False,
    )

    # =========================================================================
    # 2. Create `public.partner_menu_item_mappings` (11 columns — Store/Integration Scoped)
    # =========================================================================
    op.create_table(
        "partner_menu_item_mappings",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("integration_id", sa.UUID(), nullable=False),
        sa.Column("external_store_id", sa.String(length=150), nullable=False),
        sa.Column("external_item_id", sa.String(length=128), nullable=True),
        sa.Column("normalized_name_key", sa.String(length=255), nullable=True),
        sa.Column("menu_item_id", sa.UUID(), nullable=False),
        sa.Column("match_method", sa.String(length=32), nullable=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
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
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name="fk_pmim_integration",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["integration_id", "external_store_id"],
            [
                "branch_partner_mappings.integration_id",
                "branch_partner_mappings.external_store_id",
            ],
            name="fk_pmim_store_mapping",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "menu_item_id"],
            ["menu_items.tenant_id", "menu_items.id"],
            name="fk_pmim_menu_item",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "btrim(external_store_id) <> ''",
            name="ck_pmim_ext_store_nonempty",
        ),
        sa.CheckConstraint(
            "match_method IN ('EXTERNAL_ID', 'NORMALIZED_NAME')",
            name="ck_pmim_match_method_values",
        ),
        sa.CheckConstraint(
            "(match_method = 'EXTERNAL_ID' "
            "AND external_item_id IS NOT NULL AND btrim(external_item_id) <> '' "
            "AND normalized_name_key IS NULL) "
            "OR (match_method = 'NORMALIZED_NAME' "
            "AND external_item_id IS NULL "
            "AND normalized_name_key IS NOT NULL AND btrim(normalized_name_key) <> '')",
            name="ck_pmim_match_key_coupling",
        ),
    )
    op.create_index(
        "ix_partner_menu_item_mappings_tenant_id",
        "partner_menu_item_mappings",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "uq_pmim_scope_external_item_id",
        "partner_menu_item_mappings",
        ["tenant_id", "integration_id", "external_store_id", "external_item_id"],
        unique=True,
        postgresql_where=sa.text("external_item_id IS NOT NULL"),
    )
    op.create_index(
        "uq_pmim_scope_normalized_name",
        "partner_menu_item_mappings",
        ["tenant_id", "integration_id", "external_store_id", "normalized_name_key"],
        unique=True,
        postgresql_where=sa.text("external_item_id IS NULL AND normalized_name_key IS NOT NULL"),
    )
    op.create_index(
        "idx_pmim_integration_store",
        "partner_menu_item_mappings",
        ["integration_id", "external_store_id"],
        unique=False,
    )
    op.create_index(
        "idx_pmim_tenant_menu_item",
        "partner_menu_item_mappings",
        ["tenant_id", "menu_item_id"],
        unique=False,
    )

    # =========================================================================
    # 3. Activate `public.order_items.menu_item_id` (Optional Composite FK + Analytical Index)
    #    - `menu_item_id` stays NULLABLE for unmapped items (default MATCH SIMPLE).
    #    - Does NOT modify `order_content_revision_items` or `content_hash v1`.
    # =========================================================================
    op.create_foreign_key(
        "fk_order_items_menu_item",
        "order_items",
        "menu_items",
        ["tenant_id", "menu_item_id"],
        ["tenant_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "idx_order_items_tenant_menu_item",
        "order_items",
        ["tenant_id", "menu_item_id"],
        unique=False,
    )

    # =========================================================================
    # 4. Attach Existing `trg_fn_touch_updated_at()` Trigger (`D15` — Zero New Functions)
    # =========================================================================
    for catalog_tbl in ("menu_items", "partner_menu_item_mappings"):
        op.execute(
            f"CREATE TRIGGER trg_touch_updated_at BEFORE UPDATE ON public.{catalog_tbl} "
            "FOR EACH ROW EXECUTE FUNCTION public.trg_fn_touch_updated_at()"
        )

    # =========================================================================
    # 5. Least-Privilege Column-Level Grants & ENABLE + FORCE RLS (`Remediation D`)
    #    - `ordura_app`:
    #        * Table-level `SELECT` only on both catalog tables.
    #        * Column-level `INSERT` / `UPDATE` strictly on allowed business columns
    #          (NO `DELETE`; NO mutation of `id`, `tenant_id` on UPDATE, `created_at`,
    #          `updated_at`, or `partner_menu_item_mappings` scope identity columns;
    #          defaults + `trg_touch_updated_at` manage system columns automatically).
    #    - `ordura_worker_apply`: `SELECT` only (catalog lookup tables, NOT Order Core).
    #    - `ordura_worker_parse`, `ordura_worker_queue`, `ordura_definer_*`, `PUBLIC`: NONE.
    # =========================================================================
    op.execute(
        f"REVOKE ALL PRIVILEGES ON TABLE public.menu_items, public.partner_menu_item_mappings "
        f"FROM PUBLIC, {NON_OWNER_ROLES_CSV}"
    )
    # `ordura_app` on `public.menu_items` (table SELECT + strict column-level INSERT/UPDATE)
    op.execute("GRANT SELECT ON public.menu_items TO ordura_app")
    op.execute(
        "GRANT INSERT ("
        "tenant_id, internal_sku, canonical_name_ar, canonical_name_en, category, is_active"
        ") ON public.menu_items TO ordura_app"
    )
    op.execute(
        "GRANT UPDATE ("
        "internal_sku, canonical_name_ar, canonical_name_en, category, is_active"
        ") ON public.menu_items TO ordura_app"
    )
    # `ordura_app` on `public.partner_menu_item_mappings` (table SELECT + strict column-level INSERT/UPDATE)
    op.execute("GRANT SELECT ON public.partner_menu_item_mappings TO ordura_app")
    op.execute(
        "GRANT INSERT ("
        "tenant_id, integration_id, external_store_id, external_item_id, "
        "normalized_name_key, menu_item_id, match_method, is_active"
        ") ON public.partner_menu_item_mappings TO ordura_app"
    )
    op.execute(
        "GRANT UPDATE (menu_item_id, is_active) "
        "ON public.partner_menu_item_mappings TO ordura_app"
    )
    # `ordura_worker_apply` SELECT-only on both catalog lookup tables (T45 unaffected)
    op.execute(
        "GRANT SELECT ON public.menu_items, public.partner_menu_item_mappings "
        "TO ordura_worker_apply"
    )

    for catalog_tbl in ("menu_items", "partner_menu_item_mappings"):
        op.execute(f"ALTER TABLE public.{catalog_tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{catalog_tbl} FORCE ROW LEVEL SECURITY")

    # Strict single-tenant fail-closed RLS on `public.menu_items` (NO DELETE policy)
    op.execute(
        f"CREATE POLICY menu_items_app_select_rls ON public.menu_items "
        f"FOR SELECT TO ordura_app USING (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY menu_items_app_insert_rls ON public.menu_items "
        f"FOR INSERT TO ordura_app WITH CHECK (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY menu_items_app_update_rls ON public.menu_items "
        f"FOR UPDATE TO ordura_app USING (tenant_id = {TENANT_CTX}) "
        f"WITH CHECK (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY menu_items_worker_apply_select_rls ON public.menu_items "
        f"FOR SELECT TO ordura_worker_apply USING (tenant_id = {TENANT_CTX})"
    )

    # Strict single-tenant fail-closed RLS on `public.partner_menu_item_mappings` (NO DELETE policy)
    op.execute(
        f"CREATE POLICY pmim_app_select_rls ON public.partner_menu_item_mappings "
        f"FOR SELECT TO ordura_app USING (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY pmim_app_insert_rls ON public.partner_menu_item_mappings "
        f"FOR INSERT TO ordura_app WITH CHECK (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY pmim_app_update_rls ON public.partner_menu_item_mappings "
        f"FOR UPDATE TO ordura_app USING (tenant_id = {TENANT_CTX}) "
        f"WITH CHECK (tenant_id = {TENANT_CTX})"
    )
    op.execute(
        f"CREATE POLICY pmim_worker_apply_select_rls ON public.partner_menu_item_mappings "
        f"FOR SELECT TO ordura_worker_apply USING (tenant_id = {TENANT_CTX})"
    )

    # =========================================================================
    # 6. In-Transaction Self-Assertion Before COMMIT
    #    (FORCE RLS, Table+Column Catalog ACLs, 4-Layer T45 [relacl/attacl/effective],
    #     Zero PUBLIC EXEC, Zero Non-Owner Schema CREATE)
    # =========================================================================
    op.execute(
        """
        DO $$
        DECLARE
            v_rls_missing INTEGER;
            v_bad_catalog_table_grants INTEGER;
            v_bad_catalog_col_grants INTEGER;
            v_forbidden_app_catalog_privs INTEGER;
            v_worker_order_core_relacl INTEGER;
            v_worker_order_core_attacl INTEGER;
            v_worker_order_core_eff_table INTEGER;
            v_worker_order_core_eff_col INTEGER;
            v_pub_exec_count INTEGER;
            v_non_owner_create_count INTEGER;
        BEGIN
            SELECT COUNT(*)
            INTO v_rls_missing
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relname IN ('menu_items', 'partner_menu_item_mappings')
              AND NOT (c.relrowsecurity = true AND c.relforcerowsecurity = true);

            IF v_rls_missing > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 005 ASSERT: Missing ENABLE + FORCE RLS on catalog table(s).';
            END IF;

            -- 6.1 Catalog table-level ACL: strictly SELECT-only for ordura_app & ordura_worker_apply
            SELECT COUNT(*)
            INTO v_bad_catalog_table_grants
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL pg_catalog.aclexplode(
                COALESCE(c.relacl, pg_catalog.acldefault('r', c.relowner))
            ) a
            WHERE n.nspname = 'public'
              AND c.relname IN ('menu_items', 'partner_menu_item_mappings')
              AND a.grantee <> c.relowner
              AND NOT (
                  a.grantee <> 0
                  AND pg_catalog.pg_get_userbyid(a.grantee) IN ('ordura_app', 'ordura_worker_apply')
                  AND a.privilege_type = 'SELECT'
                  AND a.is_grantable = false
              );

            IF v_bad_catalog_table_grants > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 005 ASSERT: Found % unauthorized table-level privilege(s) on catalog table(s).', v_bad_catalog_table_grants;
            END IF;

            -- 6.2 Catalog column-level ACL (`pg_attribute.attacl`): exact allowed INSERT/UPDATE columns for ordura_app only
            SELECT COUNT(*)
            INTO v_bad_catalog_col_grants
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_catalog.pg_attribute att ON att.attrelid = c.oid
            CROSS JOIN LATERAL pg_catalog.aclexplode(att.attacl) a
            WHERE n.nspname = 'public'
              AND c.relname IN ('menu_items', 'partner_menu_item_mappings')
              AND att.attnum > 0
              AND NOT att.attisdropped
              AND att.attacl IS NOT NULL
              AND a.grantee <> c.relowner
              AND NOT (
                  a.grantee <> 0
                  AND pg_catalog.pg_get_userbyid(a.grantee) = 'ordura_app'
                  AND a.is_grantable = false
                  AND (
                      (
                          c.relname = 'menu_items'
                          AND a.privilege_type = 'INSERT'
                          AND att.attname IN (
                              'tenant_id', 'internal_sku', 'canonical_name_ar',
                              'canonical_name_en', 'category', 'is_active'
                          )
                      )
                      OR (
                          c.relname = 'menu_items'
                          AND a.privilege_type = 'UPDATE'
                          AND att.attname IN (
                              'internal_sku', 'canonical_name_ar',
                              'canonical_name_en', 'category', 'is_active'
                          )
                      )
                      OR (
                          c.relname = 'partner_menu_item_mappings'
                          AND a.privilege_type = 'INSERT'
                          AND att.attname IN (
                              'tenant_id', 'integration_id', 'external_store_id',
                              'external_item_id', 'normalized_name_key',
                              'menu_item_id', 'match_method', 'is_active'
                          )
                      )
                      OR (
                          c.relname = 'partner_menu_item_mappings'
                          AND a.privilege_type = 'UPDATE'
                          AND att.attname IN ('menu_item_id', 'is_active')
                      )
                  )
              );

            IF v_bad_catalog_col_grants > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 005 ASSERT: Found % unauthorized column-level privilege(s) on catalog table(s).', v_bad_catalog_col_grants;
            END IF;

            -- 6.3 Effective check: ordura_app has ZERO DELETE and ZERO UPDATE on identity/system columns
            SELECT COUNT(*)
            INTO v_forbidden_app_catalog_privs
            FROM (
                SELECT 1
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public'
                  AND c.relname IN ('menu_items', 'partner_menu_item_mappings')
                  AND pg_catalog.has_table_privilege('ordura_app', c.oid, 'DELETE')
                UNION ALL
                SELECT 1
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_catalog.pg_attribute att ON att.attrelid = c.oid
                WHERE n.nspname = 'public'
                  AND att.attnum > 0
                  AND NOT att.attisdropped
                  AND (
                      (
                          c.relname = 'menu_items'
                          AND att.attname IN ('id', 'tenant_id', 'created_at', 'updated_at')
                          AND pg_catalog.has_column_privilege('ordura_app', c.oid, att.attnum, 'UPDATE')
                      )
                      OR (
                          c.relname = 'menu_items'
                          AND att.attname IN ('id', 'created_at', 'updated_at')
                          AND pg_catalog.has_column_privilege('ordura_app', c.oid, att.attnum, 'INSERT')
                      )
                      OR (
                          c.relname = 'partner_menu_item_mappings'
                          AND att.attname IN (
                              'id', 'tenant_id', 'integration_id', 'external_store_id',
                              'external_item_id', 'normalized_name_key', 'match_method',
                              'created_at', 'updated_at'
                          )
                          AND pg_catalog.has_column_privilege('ordura_app', c.oid, att.attnum, 'UPDATE')
                      )
                      OR (
                          c.relname = 'partner_menu_item_mappings'
                          AND att.attname IN ('id', 'created_at', 'updated_at')
                          AND pg_catalog.has_column_privilege('ordura_app', c.oid, att.attnum, 'INSERT')
                      )
                  )
            ) bad_app;

            IF v_forbidden_app_catalog_privs > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 005 ASSERT: ordura_app holds % forbidden DELETE/system-column privilege(s) on catalog tables.', v_forbidden_app_catalog_privs;
            END IF;

            -- 6.4 4-Layer Fail-Closed T45 Assertion across ALL 5 Order Core tables & ALL 3 worker roles
            --     (relacl + attacl + effective has_table_privilege + effective has_column_privilege)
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
                RAISE EXCEPTION 'FAIL-CLOSED 005 ASSERT (T45-RELACL): Found % direct worker/PUBLIC table ACL grant(s) on Order Core.', v_worker_order_core_relacl;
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
                RAISE EXCEPTION 'FAIL-CLOSED 005 ASSERT (T45-ATTACL): Found % direct worker/PUBLIC column ACL grant(s) on Order Core.', v_worker_order_core_attacl;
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
                RAISE EXCEPTION 'FAIL-CLOSED 005 ASSERT (T45-EFFECTIVE-TABLE): Found % effective worker table privilege(s) on Order Core.', v_worker_order_core_eff_table;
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
                RAISE EXCEPTION 'FAIL-CLOSED 005 ASSERT (T45-EFFECTIVE-COLUMN): Found % effective worker column privilege(s) on Order Core.', v_worker_order_core_eff_col;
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
                RAISE EXCEPTION 'FAIL-CLOSED 005 ASSERT: Found % PUBLIC EXECUTE grant(s) on public functions.', v_pub_exec_count;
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
                RAISE EXCEPTION 'FAIL-CLOSED 005 ASSERT: Found % non-owner CREATE grant(s) on schema public.', v_non_owner_create_count;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    """
    7-Step Fail-Closed Non-Destructive Downgrade (`005 -> 004`):
    - Strictly refuses to drop `partner_menu_item_mappings` or `menu_items` or remove
      `fk_order_items_menu_item` if any catalog row exists or any `order_items.menu_item_id`
      is populated, triggering full transaction `ROLLBACK` with zero data loss and zero
      lingering temporary policies.
    - NEVER disables `FORCE ROW LEVEL SECURITY`, NEVER uses `BYPASSRLS`, NEVER disables
      triggers, and NEVER touches `session_replication_role`.
    - Exact reverse of `upgrade()`, restoring the database to the exact `REV_004` (`9c0d1e2f3a04`)
      schema without touching `ix_raw_events_source_id` or `order_content_revision_items`.
    """
    # Step 1: F-09 Pre-Flight Fail-Closed Role & Schema Ownership Guard
    op.execute(
        """
        DO $$
        DECLARE
            v_schema_owner TEXT;
        BEGIN
            IF current_user <> 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 005 DOWNGRADE GUARD (F-09): Downgrade must run as ordura_migrator, got %', current_user;
            END IF;

            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_schema_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';

            IF v_schema_owner IS DISTINCT FROM 'ordura_migrator' THEN
                RAISE EXCEPTION 'FAIL-CLOSED 005 DOWNGRADE GUARD (F-09): Schema public must be owned by ordura_migrator, got %', v_schema_owner;
            END IF;
        END $$;
        """
    )

    # Step 2: Lock target tables in ACCESS EXCLUSIVE MODE to prevent concurrent writes
    op.execute(
        "LOCK TABLE public.order_items, public.partner_menu_item_mappings, "
        "public.menu_items IN ACCESS EXCLUSIVE MODE"
    )

    # Step 3: Temporary SELECT-only inspection policies scoped strictly TO ordura_migrator under FORCE RLS
    op.execute(
        """
        CREATE POLICY oi_migrator_downgrade_inspect_rls ON public.order_items
        FOR SELECT TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
        """
    )
    op.execute(
        """
        CREATE POLICY pmim_migrator_downgrade_inspect_rls ON public.partner_menu_item_mappings
        FOR SELECT TO ordura_migrator
        USING (pg_catalog.current_setting('ordura.migration_downgrade_inspect', true) = 'true')
        """
    )
    op.execute(
        """
        CREATE POLICY mi_migrator_downgrade_inspect_rls ON public.menu_items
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
            v_has_linked_order_items BOOLEAN;
            v_has_partner_mappings BOOLEAN;
            v_has_menu_items BOOLEAN;
        BEGIN
            v_has_linked_order_items := EXISTS (
                SELECT 1
                FROM public.order_items
                WHERE menu_item_id IS NOT NULL
            );
            v_has_partner_mappings := EXISTS (
                SELECT 1 FROM public.partner_menu_item_mappings
            );
            v_has_menu_items := EXISTS (
                SELECT 1 FROM public.menu_items
            );

            IF v_has_linked_order_items THEN
                RAISE EXCEPTION 'FAIL-CLOSED 005 DOWNGRADE GUARD: Cannot downgrade while public.order_items contains non-NULL menu_item_id links. Refusing destructive data loss.';
            END IF;

            IF v_has_partner_mappings THEN
                RAISE EXCEPTION 'FAIL-CLOSED 005 DOWNGRADE GUARD: Cannot downgrade while public.partner_menu_item_mappings contains rows. Refusing destructive data loss.';
            END IF;

            IF v_has_menu_items THEN
                RAISE EXCEPTION 'FAIL-CLOSED 005 DOWNGRADE GUARD: Cannot downgrade while public.menu_items contains rows. Refusing destructive data loss.';
            END IF;
        END $$;
        """
    )

    # Step 6: Clean Reverse DDL in Strict Dependency Order (Exact Mirror of upgrade())
    op.execute("DROP POLICY oi_migrator_downgrade_inspect_rls ON public.order_items")
    op.drop_index("idx_order_items_tenant_menu_item", table_name="order_items")
    op.drop_constraint("fk_order_items_menu_item", "order_items", type_="foreignkey")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_touch_updated_at ON public.partner_menu_item_mappings"
    )
    op.execute("DROP TRIGGER IF EXISTS trg_touch_updated_at ON public.menu_items")

    # Dropping empty child table first, then empty parent table (drops their indexes & policies)
    op.drop_table("partner_menu_item_mappings")
    op.drop_table("menu_items")

    # Step 7: Post-Downgrade In-Transaction Self-Assertion (Zero Temp Policies, 4-Layer T45, ACLs)
    op.execute(
        """
        DO $$
        DECLARE
            v_leftover_policies INTEGER;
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
                      'oi_migrator_downgrade_inspect_rls',
                      'pmim_migrator_downgrade_inspect_rls',
                      'mi_migrator_downgrade_inspect_rls'
                  )
              );

            IF v_leftover_policies > 0 THEN
                RAISE EXCEPTION 'FAIL-CLOSED 005 DOWNGRADE ASSERT: % temporary inspection policy/policies remained.', v_leftover_policies;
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
                RAISE EXCEPTION 'FAIL-CLOSED 005 DOWNGRADE ASSERT (T45-RELACL): Found % direct worker/PUBLIC table ACL grant(s) on Order Core.', v_worker_order_core_relacl;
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
                RAISE EXCEPTION 'FAIL-CLOSED 005 DOWNGRADE ASSERT (T45-ATTACL): Found % direct worker/PUBLIC column ACL grant(s) on Order Core.', v_worker_order_core_attacl;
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
                RAISE EXCEPTION 'FAIL-CLOSED 005 DOWNGRADE ASSERT (T45-EFFECTIVE-TABLE): Found % effective worker table privilege(s) on Order Core.', v_worker_order_core_eff_table;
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
                RAISE EXCEPTION 'FAIL-CLOSED 005 DOWNGRADE ASSERT (T45-EFFECTIVE-COLUMN): Found % effective worker column privilege(s) on Order Core.', v_worker_order_core_eff_col;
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
                RAISE EXCEPTION 'FAIL-CLOSED 005 DOWNGRADE ASSERT: Found % PUBLIC EXECUTE grant(s) after downgrade.', v_pub_exec_count;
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
                RAISE EXCEPTION 'FAIL-CLOSED 005 DOWNGRADE ASSERT: Found % non-owner CREATE grant(s) on schema public.', v_non_owner_create_count;
            END IF;
        END $$;
        """
    )
