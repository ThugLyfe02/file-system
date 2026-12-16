-- Isolated PostgreSQL storage-boundary proof, not a replacement for the SQLite runtime.
-- Execute as schema owner (operator); database login identities are tenant-specific.
BEGIN;
CREATE SCHEMA fs_boundary;
REVOKE ALL ON SCHEMA fs_boundary FROM PUBLIC;
CREATE ROLE fs_tenant_reader NOLOGIN NOBYPASSRLS;
GRANT USAGE ON SCHEMA fs_boundary TO fs_tenant_reader;
CREATE TABLE fs_boundary.tenant_principals (
 login name PRIMARY KEY,
 tenant text NOT NULL CHECK (tenant ~ '^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$')
);
REVOKE ALL ON fs_boundary.tenant_principals FROM PUBLIC;
-- session_user is the authenticated database login; application-set GUCs are ignored.
CREATE FUNCTION fs_boundary.current_tenant() RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, fs_boundary
AS $$ SELECT tenant FROM fs_boundary.tenant_principals WHERE login = session_user $$;
REVOKE ALL ON FUNCTION fs_boundary.current_tenant() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fs_boundary.current_tenant() TO fs_tenant_reader;
CREATE TABLE fs_boundary.records (
 tenant text NOT NULL,
 collection text NOT NULL CHECK (collection IN ('memory','trust','budgets','calls','tasks','approvals')),
 key text NOT NULL,
 version bigint NOT NULL CHECK(version > 0),
 payload jsonb NOT NULL,
 PRIMARY KEY(tenant,collection,key,version)
);
ALTER TABLE fs_boundary.records ENABLE ROW LEVEL SECURITY;
ALTER TABLE fs_boundary.records FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_read ON fs_boundary.records
 FOR SELECT TO fs_tenant_reader USING (tenant = fs_boundary.current_tenant());
CREATE POLICY tenant_insert ON fs_boundary.records
 FOR INSERT TO fs_tenant_reader WITH CHECK (tenant = fs_boundary.current_tenant());
-- This proof intentionally exposes no UPDATE/DELETE or audit journal access.
GRANT SELECT,INSERT ON fs_boundary.records TO fs_tenant_reader;
COMMIT;
