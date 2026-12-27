-- Read-only diagnostic for a dedicated ORDURA candidate project.
-- Run in the Supabase SQL Editor. Do not treat a successful query as migration approval.
BEGIN READ ONLY;

SELECT current_database() AS database_name,
       current_user AS admin_role,
       current_setting('server_version_num')::integer AS server_version_num,
       admin.rolsuper AS is_superuser,
       admin.rolcreaterole AS can_create_roles,
       pg_get_userbyid(db.datdba) AS database_owner,
       (SELECT rolname FROM pg_catalog.pg_roles WHERE oid = 10 AND rolsuper) AS bootstrap_superuser,
       pg_get_userbyid(ns.nspowner) AS public_schema_owner
FROM pg_catalog.pg_roles AS admin
CROSS JOIN pg_catalog.pg_namespace AS ns
CROSS JOIN pg_catalog.pg_database AS db
WHERE admin.rolname = current_user AND ns.nspname = 'public' AND db.datname = current_database();

SELECT rolname, rolcanlogin, rolsuper, rolbypassrls, rolinherit,
       rolcreaterole, rolcreatedb, rolreplication
FROM pg_catalog.pg_roles
WHERE rolname LIKE 'ordura\_%' ESCAPE '\'
ORDER BY rolname;

SELECT parent.rolname AS granted_role, member.rolname AS member_role,
       pg_get_userbyid(membership.grantor) AS grantor, membership.admin_option,
       membership.inherit_option, membership.set_option
FROM pg_catalog.pg_auth_members AS membership
JOIN pg_catalog.pg_roles AS parent ON parent.oid = membership.roleid
JOIN pg_catalog.pg_roles AS member ON member.oid = membership.member
WHERE parent.rolname LIKE 'ordura\_%' ESCAPE '\'
   OR member.rolname LIKE 'ordura\_%' ESCAPE '\'
ORDER BY granted_role, member_role;

SELECT to_regclass('public.alembic_version') AS migration_table;

ROLLBACK;
