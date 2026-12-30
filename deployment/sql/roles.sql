-- Run once per database, as a PostgreSQL administrator, before the first production migration:
--   psql -v ON_ERROR_STOP=1 -1 -f deployment/sql/roles.sql
-- Safe to run again. Set passwords separately from the secret manager; never write them here.
DO $$
DECLARE
    role_name text;
    item record;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['pravi_migrator', 'pravi_app', 'pravi_jobs'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('CREATE ROLE %I LOGIN', role_name);
        END IF;
        EXECUTE format('ALTER ROLE %I NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS', role_name);
    END LOOP;

    -- An owner can switch off its own protections, so the runtime roles must never own anything.
    -- Only what is owned by someone else: changing an owner locks the table for everybody who uses the site.
    FOR item IN SELECT c.oid::regclass AS name FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND c.relowner <> 'pravi_migrator'::regrole
    LOOP
        EXECUTE format('ALTER TABLE %s OWNER TO pravi_migrator', item.name);
    END LOOP;
    FOR item IN SELECT p.oid::regprocedure AS name FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'public' AND p.proowner <> 'pravi_migrator'::regrole
            AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')
    LOOP
        EXECUTE format('ALTER FUNCTION %s OWNER TO pravi_migrator', item.name);
    END LOOP;
END $$;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO pravi_migrator;
GRANT USAGE ON SCHEMA public TO pravi_app, pravi_jobs;
