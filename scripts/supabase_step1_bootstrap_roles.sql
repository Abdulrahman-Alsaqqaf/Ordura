-- Dedicated Supabase PostgreSQL 17 project only. Run as postgres in SQL Editor.
-- Replace the five passwords with distinct URL-safe random values.
BEGIN;
SET LOCAL createrole_self_grant = '';

DO $bootstrap$
DECLARE
    role_name text;
    password_value text;
BEGIN
    IF current_database() <> 'postgres' OR session_user <> 'postgres'
       OR current_user <> 'postgres'
       OR current_setting('server_version_num')::integer NOT BETWEEN 170000 AND 179999
       OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE oid = 10 AND rolname = 'supabase_admin' AND rolsuper)
       OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = current_user AND rolcreaterole AND NOT rolsuper)
       OR NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = current_database() AND datdba = 'postgres'::regrole)
    THEN
        RAISE EXCEPTION 'Expected the PostgreSQL 17 Supabase project database and its managed owner.';
    END IF;
    IF to_regclass('public.alembic_version') IS NOT NULL THEN
        RAISE EXCEPTION 'An Alembic version table already exists. Use the stage for its current revision.';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
    ) THEN
        RAISE EXCEPTION 'Expected an empty public schema in a dedicated ORDURA project.';
    END IF;

    FOR role_name, password_value IN VALUES
        ('ordura_app', 'REPLACE_WITH_APP_PASSWORD'),
        ('ordura_migrator', 'REPLACE_WITH_MIGRATOR_PASSWORD'),
        ('ordura_worker_queue', 'REPLACE_WITH_QUEUE_PASSWORD'),
        ('ordura_worker_parse', 'REPLACE_WITH_PARSE_PASSWORD'),
        ('ordura_worker_apply', 'REPLACE_WITH_APPLY_PASSWORD')
    LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname = role_name) THEN
            IF password_value LIKE 'REPLACE\_WITH\_%' OR length(password_value) < 24 THEN
                RAISE EXCEPTION 'Replace the password placeholder for % with at least 24 characters.', role_name;
            END IF;
            EXECUTE format(
                'CREATE ROLE %I LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION PASSWORD %L',
                role_name, password_value
            );
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM pg_roles r JOIN pg_auth_members am ON am.roleid = r.oid
            WHERE r.rolname = role_name AND r.rolcanlogin AND NOT r.rolsuper
              AND NOT r.rolbypassrls AND NOT r.rolcreatedb AND NOT r.rolcreaterole
              AND NOT r.rolinherit AND NOT r.rolreplication
              AND am.member = 'postgres'::regrole AND am.grantor = 10 AND am.admin_option
              AND NOT am.inherit_option AND NOT am.set_option
        ) THEN
            RAISE EXCEPTION 'Role % lacks the expected managed bootstrap identity.', role_name;
        END IF;
    END LOOP;
END
$bootstrap$;

-- Temporary SET membership used only by the operator in this transaction.
GRANT ordura_migrator TO postgres WITH INHERIT FALSE, SET TRUE, ADMIN FALSE GRANTED BY postgres;
GRANT CREATE ON DATABASE postgres TO ordura_migrator;
DO $ownership$
DECLARE
    owner_name text;
BEGIN
    SELECT pg_get_userbyid(nspowner) INTO STRICT owner_name
    FROM pg_namespace WHERE nspname = 'public';
    IF owner_name = 'pg_database_owner' THEN
        ALTER SCHEMA public OWNER TO ordura_migrator;
    ELSIF owner_name <> 'ordura_migrator' THEN
        RAISE EXCEPTION 'Unexpected owner of public schema.';
    END IF;
END
$ownership$;
REVOKE CREATE ON DATABASE postgres FROM ordura_migrator;

SET LOCAL ROLE ordura_migrator;
REVOKE ALL ON SCHEMA public FROM PUBLIC, anon, authenticated, service_role;
GRANT USAGE ON SCHEMA public TO ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply;
ALTER DEFAULT PRIVILEGES REVOKE ALL ON FUNCTIONS FROM PUBLIC;
ALTER DEFAULT PRIVILEGES REVOKE ALL ON FUNCTIONS FROM anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES REVOKE ALL ON TABLES FROM anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES REVOKE ALL ON SEQUENCES FROM anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM anon, authenticated, service_role;
RESET ROLE;

REVOKE ordura_migrator FROM postgres GRANTED BY postgres;
GRANT CONNECT ON DATABASE postgres TO ordura_app, ordura_migrator, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply;
-- Frozen 001's self-grant requires ADMIN, without SET or INHERIT access.
GRANT ordura_app TO ordura_migrator WITH INHERIT FALSE, SET FALSE, ADMIN TRUE GRANTED BY postgres;
COMMIT;
