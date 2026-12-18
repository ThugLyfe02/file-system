\set ON_ERROR_STOP on
BEGIN;
CREATE ROLE fs_q_manager LOGIN NOBYPASSRLS IN ROLE fs_queue_client;
CREATE ROLE fs_q_worker1 LOGIN NOBYPASSRLS IN ROLE fs_queue_client;
CREATE ROLE fs_q_worker2 LOGIN NOBYPASSRLS IN ROLE fs_queue_client;
CREATE ROLE fs_q_other LOGIN NOBYPASSRLS IN ROLE fs_queue_client;
INSERT INTO fs_queue.identities VALUES
 ('fs_q_manager','alpha','manager','manager','coordinate'),
 ('fs_q_worker1','alpha','worker1','worker','analyze'),
 ('fs_q_worker2','alpha','worker2','worker','analyze'),
 ('fs_q_other','beta','worker','worker','analyze');
SET SESSION AUTHORIZATION fs_q_manager;
SELECT fs_queue.enqueue('a','analyze','{"task":"one"}');
SELECT fs_queue.enqueue('b','analyze','{"task":"two"}');
SET SESSION AUTHORIZATION DEFAULT;
SET SESSION AUTHORIZATION fs_q_other;
DO $$BEGIN
 IF fs_queue.claim() IS NOT NULL THEN RAISE EXCEPTION 'cross-tenant claim'; END IF;
 BEGIN
  PERFORM fs_queue.enqueue('x','analyze','{}');
  RAISE EXCEPTION 'worker enqueued';
 EXCEPTION WHEN insufficient_privilege THEN NULL;
 END;
END$$;
SET SESSION AUTHORIZATION DEFAULT;
SET SESSION AUTHORIZATION fs_q_worker1;
DO $$DECLARE j jsonb; BEGIN
 j:=fs_queue.claim(30);
 IF (j->>'id') IS DISTINCT FROM 'a' OR (j->>'fence')::bigint IS DISTINCT FROM 1 THEN RAISE EXCEPTION 'claim mismatch'; END IF;
 PERFORM fs_queue.renew('a',1,40);
 BEGIN
  PERFORM fs_queue.finish('a',0,'{}');
  RAISE EXCEPTION 'stale fence accepted';
 EXCEPTION WHEN insufficient_privilege THEN NULL;
 END;
 BEGIN
  PERFORM count(*) FROM fs_queue.jobs;
  RAISE EXCEPTION 'raw queue accessible';
 EXCEPTION WHEN insufficient_privilege THEN NULL;
 END;
END$$;
SET SESSION AUTHORIZATION DEFAULT;
SET SESSION AUTHORIZATION fs_q_worker2;
DO $$DECLARE j jsonb; BEGIN
 j:=fs_queue.claim();
 IF (j->>'id') IS DISTINCT FROM 'b' THEN RAISE EXCEPTION 'duplicate claim'; END IF;
 BEGIN
  PERFORM fs_queue.finish('a',1,'{}');
  RAISE EXCEPTION 'wrong worker accepted';
 EXCEPTION WHEN insufficient_privilege THEN NULL;
 END;
 IF fs_queue.finish('b',1,'{"ok":true}')<>'complete' THEN RAISE EXCEPTION 'finish failed'; END IF;
END$$;
SET SESSION AUTHORIZATION DEFAULT;
SET SESSION AUTHORIZATION fs_q_manager;
SELECT fs_queue.cancel('a');
SET SESSION AUTHORIZATION DEFAULT;
SET SESSION AUTHORIZATION fs_q_worker1;
DO $$BEGIN
 BEGIN
  PERFORM fs_queue.finish('a',1,'{}');
  RAISE EXCEPTION 'canceled lease accepted';
 EXCEPTION WHEN insufficient_privilege THEN NULL;
 END;
END$$;
SET SESSION AUTHORIZATION DEFAULT;
ROLLBACK;
