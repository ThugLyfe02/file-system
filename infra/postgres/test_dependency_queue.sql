\set ON_ERROR_STOP on
BEGIN;
CREATE ROLE fs_dag_manager LOGIN NOBYPASSRLS IN ROLE fs_queue_client;
CREATE ROLE fs_dag_worker LOGIN NOBYPASSRLS IN ROLE fs_queue_client;
CREATE ROLE fs_dag_foreign LOGIN NOBYPASSRLS IN ROLE fs_queue_client;
INSERT INTO fs_queue.identities VALUES
 ('fs_dag_manager','dag','manager','manager','coordinate'),
 ('fs_dag_worker','dag','worker','worker','analyze'),
 ('fs_dag_foreign','elsewhere','manager','manager','coordinate');
SET SESSION AUTHORIZATION fs_dag_manager;
SELECT fs_queue.enqueue_dag('root','analyze','{}');
SELECT fs_queue.enqueue_dag('child','analyze','{"step":1}',ARRAY['root']);
SELECT fs_queue.enqueue_dag('grandchild','analyze','{}',ARRAY['child']);
DO $$ BEGIN
 IF (fs_queue.enqueue_dag('child','analyze','{"step":1}',ARRAY['root'])->>'replayed')::boolean IS DISTINCT FROM true THEN
   RAISE EXCEPTION 'missing idempotent replay';
 END IF;
 BEGIN
   PERFORM fs_queue.enqueue_dag('child','analyze','{"step":2}',ARRAY['root']);
   RAISE EXCEPTION 'accepted changed payload';
 EXCEPTION WHEN unique_violation THEN NULL;
 END;
 BEGIN
   PERFORM fs_queue.enqueue_dag('root','analyze','{}',ARRAY['grandchild']);
   RAISE EXCEPTION 'accepted dependency mutation';
 EXCEPTION WHEN unique_violation THEN NULL;
 END;
END $$;
SET SESSION AUTHORIZATION DEFAULT;
SET SESSION AUTHORIZATION fs_dag_foreign;
DO $$ BEGIN
 BEGIN
  PERFORM fs_queue.enqueue_dag('foreign-child','analyze','{}',ARRAY['root']);
  RAISE EXCEPTION 'cross-tenant parent accepted';
 EXCEPTION WHEN invalid_parameter_value THEN NULL;
 END;
END $$;
SET SESSION AUTHORIZATION DEFAULT;
SET SESSION AUTHORIZATION fs_dag_worker;
DO $$ DECLARE j jsonb; BEGIN
 j:=fs_queue.claim();
 IF j->>'id' IS DISTINCT FROM 'root' THEN RAISE EXCEPTION 'parent not first'; END IF;
 IF fs_queue.claim() IS NOT NULL THEN RAISE EXCEPTION 'child received before parent completion'; END IF;
 PERFORM fs_queue.finish('root',1,'{}');
 j:=fs_queue.claim();
 IF j->>'id' IS DISTINCT FROM 'child' THEN RAISE EXCEPTION 'child unavailable'; END IF;
 PERFORM fs_queue.finish('child',1,'{}',true);
 IF fs_queue.claim() IS NOT NULL THEN RAISE EXCEPTION 'failed ancestor ignored'; END IF;
 BEGIN
  PERFORM count(*) FROM fs_queue.dependencies;
  RAISE EXCEPTION 'raw dependencies exposed';
 EXCEPTION WHEN insufficient_privilege THEN NULL;
 END;
END $$;
SET SESSION AUTHORIZATION DEFAULT;
DO $$ BEGIN
 IF (SELECT state FROM fs_queue.jobs WHERE tenant='dag' AND id='grandchild') IS DISTINCT FROM 'failed' THEN
   RAISE EXCEPTION 'dependency failure not persisted';
 END IF;
 IF (SELECT count(*) FROM fs_queue.events WHERE tenant='dag' AND kind='enqueue-dag')<>3 THEN
   RAISE EXCEPTION 'duplicate enqueue event';
 END IF;
END $$;
ROLLBACK;
