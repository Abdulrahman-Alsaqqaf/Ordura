-- Run after 001, before 002. Temporary operator access is transactional.
BEGIN;
SET LOCAL createrole_self_grant = '';
GRANT ordura_migrator TO postgres WITH INHERIT FALSE, SET TRUE, ADMIN FALSE GRANTED BY postgres;
SET LOCAL ROLE ordura_migrator;
DO $guard$
BEGIN
    IF session_user <> 'postgres' OR current_database() <> 'postgres'
       OR current_setting('server_version_num')::integer NOT BETWEEN 170000 AND 179999
       OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE oid = 10 AND rolname = 'supabase_admin' AND rolsuper)
       OR (SELECT array_agg(version_num::text) FROM public.alembic_version)
          IS DISTINCT FROM ARRAY['314d8a6057e6']::text[]
    THEN
        RAISE EXCEPTION 'Expected managed PostgreSQL 17 at migration 001.';
    END IF;
END
$guard$;
RESET ROLE;

-- CASCADE removes 001's dependent grant issued by ordura_migrator.
REVOKE ordura_app FROM ordura_migrator GRANTED BY postgres CASCADE;
DO $definers$
DECLARE
    role_name text;
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_auth_members
        WHERE roleid = 'ordura_app'::regrole AND member = 'ordura_migrator'::regrole
    ) THEN
        RAISE EXCEPTION 'Temporary 001 membership remains.';
    END IF;
    FOREACH role_name IN ARRAY ARRAY['ordura_definer_order_core', 'ordura_definer_releaser']
    LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname = role_name) THEN
            EXECUTE format(
                'CREATE ROLE %I NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION PASSWORD NULL',
                role_name
            );
        END IF;
        EXECUTE format(
            'GRANT %I TO ordura_migrator WITH INHERIT FALSE, SET TRUE, ADMIN FALSE GRANTED BY postgres',
            role_name
        );
    END LOOP;
END
$definers$;

SET LOCAL ROLE ordura_migrator;
GRANT USAGE ON SCHEMA public TO ordura_definer_order_core, ordura_definer_releaser;
REVOKE ALL ON public.alembic_version FROM PUBLIC, ordura_app, ordura_worker_queue,
    ordura_worker_parse, ordura_worker_apply, ordura_definer_order_core, ordura_definer_releaser,
    anon, authenticated, service_role;
RESET ROLE;
REVOKE ordura_migrator FROM postgres GRANTED BY postgres;
COMMIT;
