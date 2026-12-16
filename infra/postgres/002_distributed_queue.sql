-- Standalone multi-session queue reference. Separate from SQLite kernel state.
-- No raw table rights are granted to queue clients.
BEGIN;
CREATE SCHEMA fs_queue;
REVOKE ALL ON SCHEMA fs_queue FROM PUBLIC;
CREATE ROLE fs_queue_client NOLOGIN NOBYPASSRLS;
GRANT USAGE ON SCHEMA fs_queue TO fs_queue_client;
CREATE TABLE fs_queue.identities(
 login name PRIMARY KEY,
 tenant text NOT NULL CHECK (tenant ~ '^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$'),
 subject text NOT NULL CHECK (subject ~ '^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$'),
 role text NOT NULL CHECK(role IN ('manager','worker')),
 crew text NOT NULL CHECK(crew IN ('coordinate','communicate','operate','analyze','oversight')),
 UNIQUE(tenant,subject)
);
CREATE TABLE fs_queue.jobs(
 tenant text NOT NULL,
 id text NOT NULL CHECK(id ~ '^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$'),
 crew text NOT NULL CHECK(crew IN ('coordinate','communicate','operate','analyze','oversight')),
 payload jsonb NOT NULL CHECK(octet_length(payload::text)<=32000),
 state text NOT NULL CHECK(state IN ('queued','running','complete','failed','canceled')),
 owner text,
 fence bigint NOT NULL DEFAULT 0,
 attempts int NOT NULL DEFAULT 0,
 lease_until timestamptz,
 result jsonb,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant,id)
);
CREATE INDEX queue_claim ON fs_queue.jobs(tenant,crew,state,created_at,id);
CREATE TABLE fs_queue.events(
 sequence bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 tenant text NOT NULL, job text NOT NULL, subject text NOT NULL, kind text NOT NULL,
 fence bigint NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON ALL TABLES IN SCHEMA fs_queue FROM PUBLIC,fs_queue_client;
CREATE FUNCTION fs_queue.actor(expected_role text) RETURNS fs_queue.identities
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,fs_queue AS $$
DECLARE a fs_queue.identities;
BEGIN
 SELECT * INTO a FROM fs_queue.identities WHERE login=session_user;
 IF NOT FOUND OR a.role<>expected_role THEN
    RAISE EXCEPTION 'queue role denied' USING ERRCODE='42501';
 END IF;
 RETURN a;
END $$;
REVOKE ALL ON FUNCTION fs_queue.actor(text) FROM PUBLIC;
CREATE FUNCTION fs_queue.enqueue(job_id text,job_crew text,job_payload jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,fs_queue AS $$
DECLARE a fs_queue.identities;
BEGIN
 a:=fs_queue.actor('manager');
 INSERT INTO fs_queue.jobs(tenant,id,crew,payload,state)
 VALUES(a.tenant,job_id,job_crew,job_payload,'queued');
 INSERT INTO fs_queue.events(tenant,job,subject,kind,fence) VALUES(a.tenant,job_id,a.subject,'enqueue',0);
 RETURN job_id;
END $$;
CREATE FUNCTION fs_queue.claim(lease_seconds integer DEFAULT 30) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,fs_queue AS $$
DECLARE a fs_queue.identities; j fs_queue.jobs;
BEGIN
 a:=fs_queue.actor('worker');
 IF lease_seconds IS NULL OR lease_seconds NOT BETWEEN 1 AND 300 THEN
   RAISE EXCEPTION 'invalid lease' USING ERRCODE='22023';
 END IF;
 -- Exhaust only expired attempts within this worker's registered crew.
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
 SELECT * INTO j FROM fs_queue.jobs
 WHERE tenant=a.tenant AND crew=a.crew AND
 (state='queued' OR (state='running' AND lease_until<=clock_timestamp())) AND attempts<3
 ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED;
 IF NOT FOUND THEN RETURN NULL; END IF;
 UPDATE fs_queue.jobs SET owner=a.subject,state='running',fence=fence+1,
 attempts=attempts+1,lease_until=clock_timestamp()+make_interval(secs=>lease_seconds)
 WHERE tenant=a.tenant AND id=j.id RETURNING * INTO j;
 INSERT INTO fs_queue.events(tenant,job,subject,kind,fence)
 VALUES(a.tenant,j.id,a.subject,'claim',j.fence);
 RETURN jsonb_build_object('id',j.id,'fence',j.fence,'payload',j.payload,'lease_until',j.lease_until);
END $$;
CREATE FUNCTION fs_queue.renew(job_id text,job_fence bigint,lease_seconds integer DEFAULT 30) RETURNS timestamptz
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,fs_queue AS $$
DECLARE a fs_queue.identities; expiry timestamptz;
BEGIN
 a:=fs_queue.actor('worker');
 IF lease_seconds IS NULL OR lease_seconds NOT BETWEEN 1 AND 300 THEN
   RAISE EXCEPTION 'invalid lease' USING ERRCODE='22023';
 END IF;
 UPDATE fs_queue.jobs SET lease_until=greatest(lease_until,clock_timestamp()+make_interval(secs=>lease_seconds))
 WHERE tenant=a.tenant AND id=job_id AND owner=a.subject AND crew=a.crew AND state='running'
 AND fence=job_fence AND lease_until>clock_timestamp() RETURNING lease_until INTO expiry;
 IF NOT FOUND THEN RAISE EXCEPTION 'lease unavailable' USING ERRCODE='42501'; END IF;
 INSERT INTO fs_queue.events(tenant,job,subject,kind,fence) VALUES(a.tenant,job_id,a.subject,'renew',job_fence);
 RETURN expiry;
END $$;
CREATE FUNCTION fs_queue.finish(job_id text,job_fence bigint,job_result jsonb,failed boolean DEFAULT false) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,fs_queue AS $$
DECLARE a fs_queue.identities; final_state text;
BEGIN
 a:=fs_queue.actor('worker');
 IF failed IS NULL OR job_result IS NULL OR octet_length(job_result::text)>32000 THEN
   RAISE EXCEPTION 'invalid result' USING ERRCODE='22023';
 END IF;
 final_state:=CASE WHEN failed THEN 'failed' ELSE 'complete' END;
 UPDATE fs_queue.jobs SET state=final_state,result=job_result,lease_until=NULL
 WHERE tenant=a.tenant AND id=job_id AND owner=a.subject AND crew=a.crew AND state='running'
 AND fence=job_fence AND lease_until>clock_timestamp();
 IF NOT FOUND THEN RAISE EXCEPTION 'lease unavailable' USING ERRCODE='42501'; END IF;
 INSERT INTO fs_queue.events(tenant,job,subject,kind,fence) VALUES(a.tenant,job_id,a.subject,final_state,job_fence);
 RETURN final_state;
END $$;
CREATE FUNCTION fs_queue.cancel(job_id text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,fs_queue AS $$
DECLARE a fs_queue.identities; new_fence bigint;
BEGIN
 a:=fs_queue.actor('manager');
 UPDATE fs_queue.jobs SET state='canceled',lease_until=NULL,fence=fence+1
 WHERE tenant=a.tenant AND id=job_id AND state IN ('queued','running')
 RETURNING fence INTO new_fence;
 IF NOT FOUND THEN RAISE EXCEPTION 'job unavailable' USING ERRCODE='42501'; END IF;
 INSERT INTO fs_queue.events(tenant,job,subject,kind,fence) VALUES(a.tenant,job_id,a.subject,'cancel',new_fence);
 RETURN 'canceled';
END $$;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA fs_queue FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fs_queue.enqueue(text,text,jsonb),fs_queue.claim(integer),
 fs_queue.renew(text,bigint,integer),fs_queue.finish(text,bigint,jsonb,boolean),
 fs_queue.cancel(text) TO fs_queue_client;
COMMIT;
