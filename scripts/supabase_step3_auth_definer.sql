-- Run after 005, before 006.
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
          IS DISTINCT FROM ARRAY['a1b2c3d4e505']::text[]
    THEN
        RAISE EXCEPTION 'Expected managed PostgreSQL 17 at migration 005.';
    END IF;
END
$guard$;
RESET ROLE;

DO $definer$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ordura_definer_auth') THEN
        CREATE ROLE ordura_definer_auth NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB
            NOCREATEROLE NOINHERIT NOREPLICATION PASSWORD NULL;
    END IF;
END
$definer$;
GRANT ordura_definer_auth TO ordura_migrator WITH INHERIT FALSE, SET TRUE, ADMIN FALSE GRANTED BY postgres;

SET LOCAL ROLE ordura_migrator;
GRANT USAGE ON SCHEMA public TO ordura_definer_auth;
REVOKE ALL ON public.alembic_version FROM ordura_definer_auth;
RESET ROLE;
REVOKE ordura_migrator FROM postgres GRANTED BY postgres;
COMMIT;
