-- Run as postgres in the Studio database. Existing public permissions are unchanged.
BEGIN;
SET LOCAL search_path = pg_catalog, pg_temp;
DO $install$
BEGIN
    IF current_user <> 'postgres' THEN
        RAISE EXCEPTION 'Use the database administrator for this installation';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_extension WHERE extname = 'vector') THEN
        -- A fresh, administrator-owned namespace is required. Fail on an existing name.
        CREATE SCHEMA studio_extensions AUTHORIZATION postgres;
        REVOKE ALL ON SCHEMA studio_extensions FROM PUBLIC;
        CREATE EXTENSION vector WITH SCHEMA studio_extensions VERSION '0.8.2';
    END IF;
    IF NOT EXISTS (
        SELECT FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace
        WHERE e.extname = 'vector' AND e.extversion = '0.8.2'
          AND e.extowner = 'postgres'::regrole AND n.nspowner = e.extowner
          AND n.nspname = 'studio_extensions'
    ) OR EXISTS (
        SELECT FROM pg_namespace n, aclexplode(n.nspacl) a
        WHERE n.nspname = 'studio_extensions' AND a.privilege_type = 'CREATE'
          AND a.grantee <> n.nspowner
    ) OR has_schema_privilege('studio_app', 'studio_extensions', 'CREATE') THEN
        RAISE EXCEPTION 'Check pgvector version, namespace, ownership and writer access';
    END IF;
    GRANT USAGE ON SCHEMA studio_extensions TO studio_app;
END
$install$;
COMMIT;
