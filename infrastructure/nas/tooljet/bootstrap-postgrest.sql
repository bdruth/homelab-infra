\set ON_ERROR_STOP on

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '15s';
SET LOCAL search_path = pg_catalog;
SET LOCAL password_encryption = 'scram-sha-256';

DO $bootstrap$
BEGIN
    IF current_database() <> 'tooljet_db'
       OR to_regprocedure('postgrest.pre_config()') IS NULL
       OR EXISTS (SELECT FROM pg_roles WHERE rolname = 'tooljet_postgrest') THEN
        RAISE EXCEPTION 'Expected the ToolJet workspace database, the pre-config function, and an unused authenticator name';
    END IF;
END
$bootstrap$;

CREATE ROLE tooljet_postgrest NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
\password tooljet_postgrest
GRANT CONNECT ON DATABASE tooljet_db TO tooljet_postgrest;
GRANT USAGE ON SCHEMA postgrest TO tooljet_postgrest;
GRANT EXECUTE ON FUNCTION postgrest.pre_config() TO tooljet_postgrest;
ALTER ROLE tooljet_postgrest LOGIN;
COMMIT;
