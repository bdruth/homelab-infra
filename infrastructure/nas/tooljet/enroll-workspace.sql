\set ON_ERROR_STOP on

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '15s';
SET LOCAL search_path = pg_catalog;

SELECT set_config('tooljet_enrollment.workspace_id', (:'workspace_id')::uuid::text, true) AS enrollment_workspace,
       set_config('tooljet_enrollment.authenticator', :'authenticator', true) AS enrollment_login
\gset

DO $enroll$
DECLARE
    workspace_id text := current_setting('tooljet_enrollment.workspace_id');
    authenticator_name text := current_setting('tooljet_enrollment.authenticator');
    workspace_role oid;
    authenticator_role oid;
BEGIN
    IF current_database() <> 'tooljet_db' THEN
        RAISE EXCEPTION 'Connect to the ToolJet workspace database, tooljet_db';
    END IF;

    SELECT oid INTO workspace_role
    FROM pg_roles
    WHERE rolname = 'user_' || workspace_id
      AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls);

    IF workspace_role IS NULL
       OR NOT EXISTS (
            SELECT FROM pg_namespace
            WHERE nspname = 'workspace_' || workspace_id
              AND has_schema_privilege(workspace_role, oid, 'USAGE')
       )
       OR EXISTS (SELECT FROM pg_auth_members WHERE member = workspace_role) THEN
        RAISE EXCEPTION 'Expected a provisioned, unprivileged ToolJet workspace role and schema';
    END IF;

    SELECT oid INTO authenticator_role
    FROM pg_roles
    WHERE rolname = authenticator_name
      AND rolcanlogin
      AND NOT (rolinherit OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls);

    IF authenticator_role IS NULL
       OR authenticator_role = workspace_role
       OR NOT has_schema_privilege(authenticator_role, 'postgrest', 'USAGE')
       OR NOT has_function_privilege(authenticator_role, 'postgrest.pre_config()', 'EXECUTE') THEN
        RAISE EXCEPTION 'Expected the restricted PostgREST authenticator with pre-config access';
    END IF;

    IF EXISTS (
        SELECT FROM pg_auth_members
        WHERE roleid = workspace_role
          AND member = authenticator_role
          AND (admin_option OR inherit_option OR NOT set_option)
    ) THEN
        RAISE EXCEPTION 'Review the existing workspace membership before enrolling it';
    END IF;

    EXECUTE format(
        'GRANT %I TO %I WITH ADMIN FALSE, INHERIT FALSE, SET TRUE',
        'user_' || workspace_id, authenticator_name
    );
END
$enroll$;

NOTIFY pgrst, 'reload schema';
COMMIT;
