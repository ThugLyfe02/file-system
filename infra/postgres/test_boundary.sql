\set ON_ERROR_STOP on
-- Disposable database only. Superuser uses SET SESSION AUTHORIZATION to exercise
-- policies as the real session identity without provisioning secrets.
BEGIN;
CREATE ROLE fs_test_alpha LOGIN NOBYPASSRLS IN ROLE fs_tenant_reader;
CREATE ROLE fs_test_beta LOGIN NOBYPASSRLS IN ROLE fs_tenant_reader;
CREATE ROLE fs_test_unknown LOGIN NOBYPASSRLS IN ROLE fs_tenant_reader;
INSERT INTO fs_boundary.tenant_principals VALUES ('fs_test_alpha','alpha'),('fs_test_beta','beta');
SET SESSION AUTHORIZATION fs_test_alpha;
INSERT INTO fs_boundary.records VALUES ('alpha','memory','a',1,'{"fixture":"alpha"}');
SET SESSION AUTHORIZATION DEFAULT;
SET SESSION AUTHORIZATION fs_test_beta;
INSERT INTO fs_boundary.records VALUES ('beta','memory','a',1,'{"fixture":"beta"}');
DO $$
BEGIN
 IF (SELECT count(*) FROM fs_boundary.records) <> 1 THEN
   RAISE EXCEPTION 'beta isolation failed';
 END IF;
 IF EXISTS (SELECT 1 FROM fs_boundary.records WHERE tenant='alpha') THEN
   RAISE EXCEPTION 'alpha leak';
 END IF;
 BEGIN
   INSERT INTO fs_boundary.records VALUES ('alpha','memory','forged',1,'{}');
   RAISE EXCEPTION 'cross-tenant INSERT allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL;
 END;
 BEGIN
   DELETE FROM fs_boundary.records;
   RAISE EXCEPTION 'DELETE allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL;
 END;
 BEGIN
   UPDATE fs_boundary.tenant_principals SET tenant='alpha';
   RAISE EXCEPTION 'principal mapping mutation allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL;
 END;
END $$;
-- A caller-controlled configuration variable must not change the tenant identity.
SET LOCAL app.tenant = 'alpha';
DO $$ BEGIN
 IF fs_boundary.current_tenant() <> 'beta' THEN
   RAISE EXCEPTION 'caller setting escaped tenant boundary';
 END IF;
END $$;
SET SESSION AUTHORIZATION DEFAULT;
SET SESSION AUTHORIZATION fs_test_unknown;
DO $$ BEGIN
 IF EXISTS (SELECT 1 FROM fs_boundary.records) THEN
   RAISE EXCEPTION 'unmapped user saw records';
 END IF;
END $$;
SET SESSION AUTHORIZATION DEFAULT;
ROLLBACK;
