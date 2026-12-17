-- Versioned extension of the standalone queue; no SQLite migration implied.
-- Dependencies are tenant-scoped, immutable, and only point to committed jobs.
BEGIN;
CREATE TABLE fs_queue.dependencies(
 tenant text NOT NULL,
 child text NOT NULL,
 parent text NOT NULL,
 PRIMARY KEY(tenant,child,parent),
 FOREIGN KEY(tenant,child) REFERENCES fs_queue.jobs(tenant,id),
 FOREIGN KEY(tenant,parent) REFERENCES fs_queue.jobs(tenant,id),
 CHECK(child<>parent)
);
CREATE INDEX dependency_parent ON fs_queue.dependencies(tenant,parent);
REVOKE ALL ON fs_queue.dependencies FROM PUBLIC,fs_queue_client;

CREATE FUNCTION fs_queue.enqueue_dag(job_id text,job_crew text,job_payload jsonb,parents text[] DEFAULT ARRAY[]::text[])
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,fs_queue AS $$
DECLARE a fs_queue.identities; existing fs_queue.jobs; created text; normalized text[]; old_parents text[];
BEGIN
 a:=fs_queue.actor('manager');
 IF parents IS NULL OR coalesce(array_ndims(parents),1)<>1 OR cardinality(parents)>100
    OR array_position(parents,NULL) IS NOT NULL OR job_id=ANY(parents)
    OR job_payload IS NULL THEN
   RAISE EXCEPTION 'invalid job specification' USING ERRCODE='22023';
 END IF;
 SELECT coalesce(array_agg(DISTINCT v ORDER BY v),ARRAY[]::text[]) INTO normalized FROM unnest(parents) AS u(v);
 IF cardinality(normalized)<>cardinality(parents) THEN
   RAISE EXCEPTION 'duplicate dependency' USING ERRCODE='22023';
 END IF;
 -- Only preexisting parents are eligible; no edge may be added to an existing child.
 IF EXISTS(SELECT 1 FROM unnest(normalized) AS u(v) WHERE NOT EXISTS(
     SELECT 1 FROM fs_queue.jobs j WHERE j.tenant=a.tenant AND j.id=u.v)) THEN
   RAISE EXCEPTION 'dependency unavailable' USING ERRCODE='22023';
 END IF;
 INSERT INTO fs_queue.jobs(tenant,id,crew,payload,state)
 VALUES(a.tenant,job_id,job_crew,job_payload,'queued')
 ON CONFLICT(tenant,id) DO NOTHING RETURNING id INTO created;
 IF created IS NULL THEN
   SELECT * INTO existing FROM fs_queue.jobs WHERE tenant=a.tenant AND id=job_id;
   SELECT coalesce(array_agg(parent ORDER BY parent),ARRAY[]::text[]) INTO old_parents
     FROM fs_queue.dependencies WHERE tenant=a.tenant AND child=job_id;
   IF NOT FOUND OR existing.id IS NULL OR existing.crew IS DISTINCT FROM job_crew
      OR existing.payload IS DISTINCT FROM job_payload OR old_parents IS DISTINCT FROM normalized THEN
     RAISE EXCEPTION 'job id bound to different specification' USING ERRCODE='23505';
   END IF;
   RETURN jsonb_build_object('id',job_id,'replayed',true,'state',existing.state);
 END IF;
 INSERT INTO fs_queue.dependencies(tenant,child,parent)
 SELECT a.tenant,job_id,v FROM unnest(normalized) AS u(v);
 INSERT INTO fs_queue.events(tenant,job,subject,kind,fence)
 VALUES(a.tenant,job_id,a.subject,'enqueue-dag',0);
 RETURN jsonb_build_object('id',job_id,'replayed',false,'state','queued');
END $$;

CREATE OR REPLACE FUNCTION fs_queue.claim(lease_seconds integer DEFAULT 30) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,fs_queue AS $$
DECLARE a fs_queue.identities; j fs_queue.jobs;
BEGIN
 a:=fs_queue.actor('worker');
 IF lease_seconds IS NULL OR lease_seconds NOT BETWEEN 1 AND 300 THEN
   RAISE EXCEPTION 'invalid lease' USING ERRCODE='22023';
 END IF;
 WITH expired AS (
   SELECT tenant,id FROM fs_queue.jobs WHERE tenant=a.tenant AND crew=a.crew
   AND state='running' AND lease_until<=clock_timestamp() AND attempts>=3
   ORDER BY id FOR UPDATE SKIP LOCKED
 ), changed AS (
   UPDATE fs_queue.jobs q SET state='failed',lease_until=NULL
   FROM expired e WHERE q.tenant=e.tenant AND q.id=e.id
   RETURNING q.id,q.fence
 )
 INSERT INTO fs_queue.events(tenant,job,subject,kind,fence)
 SELECT a.tenant,id,a.subject,'exhausted',fence FROM changed;
 -- Walk failed ancestry using UNION (deduplication bounds the recursion by jobs).
 -- Mutate only this worker's crew; failed/canceled ancestor state is terminal.
 WITH RECURSIVE poisoned(id) AS (
   SELECT id FROM fs_queue.jobs WHERE tenant=a.tenant AND state IN ('failed','canceled')
   UNION
   SELECT d.child FROM fs_queue.dependencies d JOIN poisoned p ON p.id=d.parent
   WHERE d.tenant=a.tenant
 ), doomed AS (
   SELECT q.tenant,q.id FROM fs_queue.jobs q JOIN poisoned p ON p.id=q.id
   WHERE q.tenant=a.tenant AND q.crew=a.crew AND q.state='queued'
   ORDER BY q.id FOR UPDATE OF q SKIP LOCKED
 ), changed AS (
   UPDATE fs_queue.jobs q SET state='failed'
   FROM doomed d WHERE q.tenant=d.tenant AND q.id=d.id RETURNING q.id,q.fence
 )
 INSERT INTO fs_queue.events(tenant,job,subject,kind,fence)
 SELECT a.tenant,id,a.subject,'dependency-blocked',fence FROM changed;
 SELECT * INTO j FROM fs_queue.jobs q
 WHERE q.tenant=a.tenant AND q.crew=a.crew AND
 (q.state='queued' OR (q.state='running' AND q.lease_until<=clock_timestamp())) AND q.attempts<3
 AND NOT EXISTS(
   SELECT 1 FROM fs_queue.dependencies d JOIN fs_queue.jobs parent
     ON parent.tenant=d.tenant AND parent.id=d.parent
   WHERE d.tenant=q.tenant AND d.child=q.id AND parent.state<>'complete'
 )
 ORDER BY q.created_at,q.id LIMIT 1 FOR UPDATE OF q SKIP LOCKED;
 IF NOT FOUND THEN RETURN NULL; END IF;
 UPDATE fs_queue.jobs SET owner=a.subject,state='running',fence=fence+1,
 attempts=attempts+1,lease_until=clock_timestamp()+make_interval(secs=>lease_seconds)
 WHERE tenant=a.tenant AND id=j.id RETURNING * INTO j;
 INSERT INTO fs_queue.events(tenant,job,subject,kind,fence)
 VALUES(a.tenant,j.id,a.subject,'claim',j.fence);
 RETURN jsonb_build_object('id',j.id,'fence',j.fence,'payload',j.payload,'lease_until',j.lease_until);
END $$;
REVOKE ALL ON FUNCTION fs_queue.enqueue_dag(text,text,jsonb,text[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fs_queue.enqueue_dag(text,text,jsonb,text[]) TO fs_queue_client;
COMMIT;
